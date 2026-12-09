"""画面モックの判定（`ndf.domains.records.screen_mock_rules`。#5459 の詳細設計の「画面モックの判定」）。

判定は文字列だけを受け、git と GitHub を使わない。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from types import SimpleNamespace

import git_sandbox
import pytest

from ndf.core.plan import inputs_decide
from ndf.domains.records import cli, files, screen_mock
from ndf.domains.records import screen_mock_rules as sm

# 今の `.ndf/design.json` の形（代表のリポジトリの設定だけ。画面モックの検査は無効）
CURRENT = {
    "version": 1,
    "representative_repos": {
        "kinds": ["Web サービス", "モバイルアプリ", "業務文書だけ"],
        "paths": ["plugins/ndf/**", ".claude-plugin/marketplace.json"],
        "redline": "P2",
    },
}


# --- settings_of ---------------------------------------------------------------------------------


@pytest.mark.parametrize("text", [None, json.dumps(CURRENT, ensure_ascii=False)])
def test_settings_of_is_none_without_the_file_or_the_screen_mock_key(text):
    assert sm.settings_of(text) is None


def test_settings_of_returns_the_patterns_in_the_written_order():
    doc = {**CURRENT, "screen_mock": {"paths": ["src/pages/**/*", "src/**/*.vue"]}}

    assert sm.settings_of(json.dumps(doc)) == ("src/pages/**/*", "src/**/*.vue")


@pytest.mark.parametrize(
    "text",
    [
        "{",
        '{"version": 1, "version": 1}',
        json.dumps({"version": 1, "screen_mock": {}}),
        json.dumps({"version": 1, "screen_mock": {"paths": []}}),
        json.dumps({"version": 1, "screen_mock": {"paths": ["src/**", 1]}}),
        json.dumps({"version": 1, "screen_mock": {"paths": [""]}}),
        json.dumps({"version": 1, "screen_mock": {"paths": ["src/**"], "other": True}}),
        json.dumps({"version": 1, "screen_mock": ["src/**"]}),
    ],
)
def test_settings_of_refuses_an_unreadable_or_misshaped_setting(text):
    with pytest.raises(sm.MockError, match=r"\.ndf/design\.json"):
        sm.settings_of(text)


# --- 判定の部品 ----------------------------------------------------------------------------------

FOLDER = "issues/5459"
HEAD = "0123abcd"
PATTERNS = ("src/pages/**/*",)


def _design(section: str = "", files: str = "`plugins/ndf/src/ndf/cli.py`", issue: int = 5459) -> str:
    """「設計の結果」の表と、任意の「画面モック」のセクションを持つ設計書の本文。"""
    head = f"| {inputs_decide.ISSUE_COLUMN} | {inputs_decide.HANDLING_COLUMN} | 統合先 | {inputs_decide.FILES_COLUMN} |"
    results = f"{inputs_decide.RESULTS_HEADING}\n\n{head}\n| --- | --- | --- | --- |\n| #{issue} | 直す | — | {files} |\n"
    mock = f"\n## 画面モック\n\n{section}\n" if section else ""
    return f"# 設計\n\n{results}{mock}"


def _units(*files: str) -> str:
    return json.dumps({"version": 1, "issues": [5459], "tasks": [{"id": "T1", "files": list(files)}]})


def _folder(designs=None, units=(), mock=()) -> sm.Folder:
    if designs is None:
        designs = {f"{FOLDER}/design.md": _design()}
    return sm.Folder(FOLDER, designs, tuple(units), tuple(f"{FOLDER}/mock/{name}" for name in mock))


def _rules(found) -> list[tuple[str, str]]:
    return [(item["rule"], item["name"]) for item in found]


# --- mock_section ----------------------------------------------------------------------------------


def test_mock_section_splits_images_and_note_lines_in_the_written_order():
    text = _design(
        "![一覧・空・スマホ](./mock/list--empty--mobile.png)\n"
        "測定の外れ: list--empty — 文中のリンクのため 44px にしない\n"
        "![一覧・空・PC](./mock/list--empty--pc.png)\n"
        "撮れない: Chromium を動かせない"
    )

    got = sm.mock_section(text, FOLDER)

    assert got == sm.Section(
        images=(
            sm.Image("一覧・空・スマホ", "./mock/list--empty--mobile.png", f"{FOLDER}/mock/list--empty--mobile.png"),
            sm.Image("一覧・空・PC", "./mock/list--empty--pc.png", f"{FOLDER}/mock/list--empty--pc.png"),
        ),
        notes=("測定の外れ: list--empty — 文中のリンクのため 44px にしない", "撮れない: Chromium を動かせない"),
        unchanged=False,
    )


def test_mock_section_is_none_without_the_section():
    assert sm.mock_section(_design(), FOLDER) is None


def test_mock_section_does_not_read_image_lines_in_a_code_block():
    text = _design("```markdown\n![例](./mock/a.png)\n```\n画面を変えない: 文言だけ")

    got = sm.mock_section(text, FOLDER)

    assert got == sm.Section(images=(), notes=("画面を変えない: 文言だけ",), unchanged=True)


@pytest.mark.parametrize("target", ["../other/mock/a.png", "mock/a.png", "./mock/sub/a.png", "https://example.com/a.png"])
def test_mock_section_gives_no_path_to_an_image_outside_the_mock_folder(target):
    got = sm.mock_section(_design(f"![外]({target})"), FOLDER)

    assert got is not None
    assert got.images == (sm.Image("外", target, None),)


# --- touched_files -------------------------------------------------------------------------------------


def test_touched_files_joins_the_design_results_and_the_unit_files():
    designs = {f"{FOLDER}/design.md": _design(files="`src/pages/list.vue::List`<br>`src/api.py`")}

    got = sm.touched_files(designs, [5459], [_units("./src/pages/edit.vue", "src/api.py::get")])

    assert got == frozenset({"src/pages/list.vue", "src/api.py", "src/pages/edit.vue"})


def test_touched_files_leaves_out_rows_of_another_issue():
    designs = {f"{FOLDER}/design.md": _design(files="`src/pages/list.vue`", issue=9999)}

    assert sm.touched_files(designs, [5459], []) == frozenset()


# --- judge（テスト設計の 13・14・15・16） ----------------------------------------------------------


def test_judge_finds_a_missing_mock_folder_when_a_touched_file_hits_a_pattern():
    folder = _folder(units=[_units("src/pages/list.vue")])

    got = sm.judge([folder], PATTERNS, "")

    assert _rules(got.items) == [("screen_mock_missing", f"{FOLDER}/mock/")]
    assert got.warnings == ()


def test_judge_finds_a_missing_design_when_a_touched_file_hits_a_pattern():
    folder = _folder(designs={}, units=[_units("src/pages/list.vue")])

    got = sm.judge([folder], PATTERNS, "")

    assert _rules(got.items) == [("screen_design_missing", FOLDER)]


def test_judge_finds_a_mock_folder_without_html_or_png():
    folder = _folder(units=[_units("src/pages/list.vue")], mock=["tokens.css", "list--empty.html"])

    got = sm.judge([folder], PATTERNS, "")

    assert [item["rule"] for item in got.items] == ["screen_mock_incomplete"]
    assert got.items[0]["name"].startswith(f"{FOLDER}/mock/")
    assert "PNG" in got.items[0]["name"]


def test_judge_names_the_png_no_one_points_to():
    section = "![一覧・空・スマホ](./mock/list--empty--mobile.png)"
    mock = ["list--empty.html", "list--empty--mobile.png", "list--empty--pc.png"]
    folder = _folder(designs={f"{FOLDER}/design.md": _design(section)}, mock=mock)

    got = sm.judge([folder], PATTERNS, "")

    assert _rules(got.items) == [("screen_mock_unreferenced", f"{FOLDER}/mock/list--empty--pc.png")]
    assert got.images == (sm.Image("一覧・空・スマホ", "./mock/list--empty--mobile.png", f"{FOLDER}/mock/list--empty--mobile.png"),)


def test_judge_accepts_a_png_pointed_to_only_outside_the_section_of_the_pr_body():
    section = "![一覧・空・スマホ](./mock/list--empty--mobile.png)"
    mock = ["list--empty.html", "list--empty--mobile.png", "list--empty--pc.png"]
    folder = _folder(designs={f"{FOLDER}/design.md": _design(section)}, mock=mock)
    outside = f"## 決めたこと\n\n![PC](../blob/{HEAD}/{FOLDER}/mock/list--empty--pc.png?raw=true)\n"

    got = sm.judge([folder], PATTERNS, outside)

    assert got.items == ()


def test_judge_finds_an_image_line_whose_png_is_absent():
    section = "![一覧](./mock/list--gone--pc.png)\n![外](../x.png)"
    folder = _folder(designs={f"{FOLDER}/design.md": _design(section)}, mock=["list--empty.html", "list--empty--pc.png"])

    got = sm.judge([folder], PATTERNS, f"{FOLDER}/mock/list--empty--pc.png")

    assert _rules(got.items) == [("screen_mock_broken", "./mock/list--gone--pc.png"), ("screen_mock_broken", "../x.png")]
    assert got.images == ()


def test_judge_passes_a_design_that_does_not_touch_the_screens():
    folder = _folder(units=[_units("src/api.py")])

    got = sm.judge([folder], PATTERNS, "")

    assert got == sm.Verdict((), (), (), ())


def test_judge_does_not_apply_the_rules_to_a_design_that_states_it_keeps_the_screens():
    section = "画面を変えない: 内部の名前だけを変える"
    folder = _folder(designs={f"{FOLDER}/design.md": _design(section)}, units=[_units("src/pages/list.vue")], mock=["a--b--pc.png"])

    got = sm.judge([folder], PATTERNS, "")

    assert got == sm.Verdict((), ("画面を変えない: 内部の名前だけを変える",), (), ())


def test_judge_moves_the_same_findings_to_warnings_when_the_check_is_off():
    section = "![一覧](./mock/list--gone--pc.png)"
    folder = _folder(designs={f"{FOLDER}/design.md": _design(section)}, units=[_units("src/pages/list.vue")])

    on = sm.judge([folder], PATTERNS, "")
    off = sm.judge([folder], None, "")

    assert off.items == ()
    assert off.warnings == on.items
    assert _rules(off.warnings) == [("screen_mock_missing", f"{FOLDER}/mock/"), ("screen_mock_broken", "./mock/list--gone--pc.png")]


def test_judge_does_not_treat_a_hit_as_a_screen_change_when_the_check_is_off():
    folder = _folder(designs={}, units=[_units("src/pages/list.vue")])

    assert sm.judge([folder], None, "") == sm.Verdict((), (), (), ())


# --- block_of・mock_outputs ---------------------------------------------------------------------

VERDICT = sm.Verdict(
    images=(
        sm.Image("一覧・空・スマホ", "./mock/l--e--mobile.png", f"{FOLDER}/mock/l--e--mobile.png"),
        sm.Image("一覧・空・PC", "./mock/l--e--pc.png", f"{FOLDER}/mock/l--e--pc.png"),
    ),
    notes=("測定の外れ: l--e — 文中のリンク",),
    items=(),
    warnings=(),
)


def test_block_of_lists_a_heading_and_an_image_per_image_in_the_written_order():
    got = sm.block_of(VERDICT, HEAD)

    assert got == (
        "### 一覧・空・スマホ\n\n"
        f"![一覧・空・スマホ](../blob/{HEAD}/{FOLDER}/mock/l--e--mobile.png?raw=true)\n\n"
        "### 一覧・空・PC\n\n"
        f"![一覧・空・PC](../blob/{HEAD}/{FOLDER}/mock/l--e--pc.png?raw=true)\n\n"
        "測定の外れ: l--e — 文中のリンク"
    )


def test_block_of_is_empty_without_anything_to_show():
    assert sm.block_of(sm.Verdict((), (), (), ()), HEAD) == ""


def test_mock_outputs_carries_the_images_and_notes():
    got = sm.mock_outputs(VERDICT, True, "o/r", HEAD)

    assert got == {
        "enabled": True,
        "repo": "o/r",
        "head": HEAD,
        "images": [
            {"alt": "一覧・空・スマホ", "path": f"{FOLDER}/mock/l--e--mobile.png"},
            {"alt": "一覧・空・PC", "path": f"{FOLDER}/mock/l--e--pc.png"},
        ],
        "notes": ["測定の外れ: l--e — 文中のリンク"],
    }


# --- body_with・outside_of・_span（テスト設計の 11・I4） --------------------------------------------

SIGNED = "## 目的\n\n直す\n\nモード: standard\n\n## 決めたこと\n\n- 1 つ\n\n<!-- I want to review in Japanese. -->\n\n🤖 Generated with [Claude Code](https://claude.com/claude-code)\n"
BLOCK = sm.block_of(VERDICT, HEAD)


def test_body_with_inserts_before_the_signature_after_the_decisions():
    got = sm.body_with(SIGNED, BLOCK)

    assert got.index("## 決めたこと") < got.index("## 画面モック") < got.index("<!-- I want to review")
    assert f"## 画面モック\n\n{BLOCK}\n\n<!-- I want" in got
    assert sm.outside_of(got) == SIGNED


def test_body_with_gives_the_same_body_when_run_twice():
    once = sm.body_with(SIGNED, BLOCK)

    assert sm.body_with(once, BLOCK) == once


def test_body_with_replaces_only_the_section():
    body = "## 目的\r\n\r\n直す\r\n\r\n## 画面モック\r\n\r\n古い\r\n\r\n## 次\r\n\r\n残す\r\n"

    got = sm.body_with(body, BLOCK)

    assert sm.outside_of(got) == sm.outside_of(body) == "## 目的\r\n\r\n直す\r\n\r\n## 次\r\n\r\n残す\r\n"
    assert "古い" not in got
    assert BLOCK.replace("\n", "\r\n") in got
    assert sm.body_with(got, BLOCK) == got


def test_body_with_appends_to_the_end_without_a_signature():
    got = sm.body_with("## 目的\n\n直す", BLOCK)

    assert got == f"## 目的\n\n直す\n\n## 画面モック\n\n{BLOCK}\n"
    assert sm.body_with(got, BLOCK) == got


def test_body_with_removes_the_section_with_an_empty_block():
    once = sm.body_with(SIGNED, BLOCK)

    assert sm.body_with(once, "") == SIGNED
    assert sm.body_with(SIGNED, "") == SIGNED


def test_outside_of_keeps_the_body_without_the_section():
    assert sm.outside_of(SIGNED) == SIGNED


@pytest.mark.parametrize(
    ("lines", "span"),
    [
        (["a", "## 画面モック", "x", "## 次"], (1, 3)),
        (["## 画面モック", "x", "```", "## 中", "```", "y"], (0, 6)),
        (["## 画面モック", "x", "", "🤖 Generated with"], (0, 3)),
        (["## 画面モック", "x", "モード: standard"], (0, 2)),
        (["```", "## 画面モック", "```"], None),
        (["## 目的"], None),
    ],
)
def test_span_ends_at_the_next_heading_marker_or_signature(lines, span):
    assert sm._span(lines) == span


# --- コマンド（`screen_mock`・`cli`。git の一時リポジトリと GitHub の偽物） --------------------------------

SETTINGS = json.dumps({"version": 1, "screen_mock": {"paths": ["src/pages/**/*"]}})
IMAGE = "![一覧](./mock/list.png)"
PR_NUMBER = 7


class _Hub:
    """GitHub の偽物。PR の本文・head と、本文の書き込み（PATCH）の回数を持つ。"""

    repo = "o/r"

    def __init__(self, body: str = "## 目的\n\n直す\n", head: str = "") -> None:
        self.body, self.head = body, head
        self.reads = self.writes = self.other = 0
        self.patched: list[str] = []

    def pull(self, number: int) -> SimpleNamespace:
        assert number == PR_NUMBER
        self.reads += 1
        return SimpleNamespace(number=number, head_sha=self.head, base_ref="main", body=self.body)

    def rest(self, method: str, path: str, payload=None, params=None, headers=None):
        assert (method, path) == ("PATCH", f"/repos/o/r/issues/{PR_NUMBER}")
        self.writes += 1
        self.patched.append(payload["body"])
        self.body = payload["body"]
        return {"html_url": "https://example.test/pr"}

    def visibilities(self, repos):
        self.other += 1
        return {r: "PRIVATE" for r in repos}


def _commit_tree(root: Path, files_: dict[str, "str | bytes | None"]) -> str:
    for rel, data in files_.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, bytes):
            path.write_bytes(data)
        else:
            path.write_text(data, encoding="utf-8")
    git_sandbox.sh(root, "add", "-A")
    git_sandbox.sh(root, "commit", "-q", "-m", "c", identity=True)
    return git_sandbox.sh(root, "rev-parse", "HEAD", strip=True)


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    root = tmp_path / "repo"
    git_sandbox.sh(tmp_path, "init", "-q", "-b", "main", str(root))
    return root


def _screen_files(*, png: bool = True, html: bool = True, settings: "str | None" = SETTINGS, section: str = IMAGE) -> dict:
    out: dict = {
        "issues/5459/design.md": _design(section, files="`src/pages/list.vue`"),
        "issues/5459/mock/list.html": "<html></html>" if html else None,
        "issues/5459/mock/list.png": b"\x89PNG" if png else None,
    }
    if settings is not None:
        out[files.relpath(sm.SETTINGS_ID)] = settings
    return {k: v for k, v in out.items() if v is not None}


def _inputs(root: Path, head: str, **change) -> dict:
    return {"worktree": str(root), "issues": [5459], "reviewed": {"repo": "o/r", "pr": PR_NUMBER, "head": head, "base": "main"}, **change}


def _hubs(hub: _Hub, seen: "list[str] | None" = None):
    def hub_of(repo: str) -> _Hub:
        if seen is not None:
            seen.append(repo)
        return hub

    return hub_of


def test_by_review_puts_the_images_in_the_body_pointing_at_the_reviewed_head(repo: Path):
    head = _commit_tree(repo, _screen_files())
    hub = _Hub(head=head)

    out = screen_mock.by_review(_inputs(repo, head), _hubs(hub))

    assert out["status"] == "ok"
    assert hub.writes == 1
    assert f"![一覧](../blob/{head}/issues/5459/mock/list.png?raw=true)" in hub.body
    assert sm.outside_of(hub.body).rstrip() == "## 目的\n\n直す"
    shown = out["outputs"]["screen_mock"]
    assert (shown["enabled"], shown["repo"], shown["head"]) == (True, "o/r", head)
    assert shown["images"] == [{"alt": "一覧", "path": "issues/5459/mock/list.png"}]


def test_by_review_does_not_write_the_body_again_when_it_already_has_the_section(repo: Path):
    head = _commit_tree(repo, _screen_files())
    hub = _Hub(head=head)
    screen_mock.by_review(_inputs(repo, head), _hubs(hub))

    screen_mock.by_review(_inputs(repo, head), _hubs(hub))

    assert hub.writes == 1


def test_by_review_never_calls_github_when_the_check_is_off_and_there_is_nothing_to_show(repo: Path):
    head = _commit_tree(repo, {"issues/5459/design.md": _design(files="`src/pages/list.vue`")})
    seen: list[str] = []

    out = screen_mock.by_review(_inputs(repo, head), _hubs(_Hub(head=head), seen))

    assert seen == []
    assert out["status"] == "ok"
    assert out["outputs"]["screen_mock"] == {"enabled": False, "repo": "o/r", "head": head, "images": [], "notes": []}


def test_by_review_stops_with_approval_stale_before_writing_when_the_pr_head_moved(repo: Path):
    head = _commit_tree(repo, _screen_files())
    hub = _Hub(head="f" * 40)

    out = screen_mock.by_review(_inputs(repo, head), _hubs(hub))

    assert (out["status"], out["cause"]["kind"]) == ("stopped", "approval_stale")
    assert hub.writes == 0


def test_by_review_stops_without_the_reviewed_target(repo: Path):
    head = _commit_tree(repo, _screen_files())
    held = _inputs(repo, head)
    del held["reviewed"]

    out = screen_mock.by_review(held, _hubs(_Hub(head=head)))

    assert (out["status"], out["cause"]["kind"]) == ("stopped", "precondition")


def test_by_review_writes_the_body_before_it_stops_for_a_lack(repo: Path):
    # PNG はあるが HTML が無い設計: 画像は本文に載せ、そのうえで不足を返す（承認する人が画像を見られる）
    head = _commit_tree(repo, _screen_files(html=False))
    hub = _Hub(head=head)

    out = screen_mock.by_review(_inputs(repo, head), _hubs(hub))

    assert (out["status"], out["cause"]["kind"]) == ("stopped", "check_failed")
    assert _rules(out["items"]) == [("screen_mock_incomplete", "issues/5459/mock/（HTML が無い）")]
    assert hub.writes == 1 and "list.png" in hub.body


def test_by_review_names_the_png_nobody_points_to(repo: Path):
    head = _commit_tree(repo, {**_screen_files(), "issues/5459/mock/other.png": b"\x89PNG"})

    out = screen_mock.by_review(_inputs(repo, head), _hubs(_Hub(head=head)))

    assert (out["status"], out["cause"]["kind"]) == ("stopped", "check_failed")
    assert _rules(out["items"]) == [("screen_mock_unreferenced", "issues/5459/mock/other.png")]


def test_by_review_stops_when_the_mock_folder_is_missing(repo: Path):
    head = _commit_tree(repo, {"issues/5459/design.md": _design(files="`src/pages/list.vue`"), files.relpath(sm.SETTINGS_ID): SETTINGS})

    out = screen_mock.by_review(_inputs(repo, head), _hubs(_Hub(head=head)))

    assert _rules(out["items"]) == [("screen_mock_missing", "issues/5459/mock/")]


def test_by_review_reports_the_lacks_as_warnings_when_the_check_is_off(repo: Path):
    head = _commit_tree(repo, _screen_files(html=False, settings=None))
    hub = _Hub(head=head)

    out = screen_mock.by_review(_inputs(repo, head), _hubs(hub))

    assert out["status"] == "ok"
    assert any("screen_mock_incomplete" in w for w in out["warnings"])
    assert hub.writes == 1


def test_by_review_stops_on_a_misshaped_setting(repo: Path):
    head = _commit_tree(repo, _screen_files(settings="{"))

    out = screen_mock.by_review(_inputs(repo, head), _hubs(_Hub(head=head)))

    assert (out["status"], out["cause"]["kind"]) == ("stopped", "precondition")


def test_by_review_withholds_a_secret_in_the_block_only(repo: Path):
    secret = "ghp_" + "a" * 36
    head = _commit_tree(repo, _screen_files(section=f"![{secret}](./mock/list.png)"))
    body = "## 目的\n\n人が書いた文 ghp_" + "b" * 36 + "\n"
    hub = _Hub(body=body, head=head)

    out = screen_mock.by_review(_inputs(repo, head), _hubs(hub))

    assert secret not in hub.body
    assert sm.outside_of(hub.body).rstrip() == body.rstrip()
    assert out["warnings"]


def test_read_matches_a_folder_by_any_number_in_its_name(repo: Path):
    head = _commit_tree(
        repo,
        {
            "issues/4336-5459/design.md": _design(files="`a`"),
            "issues/4336-5459/mock/a.png": b"x",
            "issues/545/design.md": _design(files="`b`"),
            "issues/54599/design.md": _design(files="`c`"),
        },
    )

    patterns, folders = screen_mock._read_commit(repo, head, [5459])

    assert patterns is None
    assert [f.path for f in folders] == ["issues/4336-5459"]
    assert folders[0].mock == ("issues/4336-5459/mock/a.png",)
    assert list(folders[0].designs) == ["issues/4336-5459/design.md"]


def test_read_leaves_out_the_detail_design_and_reads_the_unit_file(repo: Path):
    head = _commit_tree(
        repo,
        {
            "issues/5459/design.md": _design(),
            "issues/5459/design-detail.md": _design(files="`z`"),
            "issues/5459/plan.units.json": json.dumps(
                {
                    "version": 1,
                    "issues": [5459],
                    "tasks": [{"id": "T1", "title": "t", "files": ["src/pages/a.vue"], "lines": 10, "criteria": ["5459:1"], "after": []}],
                    "units": [{"name": "u", "tasks": ["T1"], "after": []}],
                }
            ),
        },
    )

    _, folders = screen_mock._read_commit(repo, head, [5459])

    assert list(folders[0].designs) == ["issues/5459/design.md"]
    assert len(folders[0].unit_files) == 1


def test_mock_paths_returns_regular_files_only(repo: Path):
    (repo / "issues/5459/mock").mkdir(parents=True)
    (repo / "issues/5459/mock/real.png").write_bytes(b"x")
    (repo / "issues/5459/mock/link.png").symlink_to("real.png")
    head = _commit_tree(repo, {"issues/5459/mock/real.html": "x"})

    got = screen_mock._mock_paths(screen_mock.Git(repo), head, "issues/5459")

    assert got == ("issues/5459/mock/real.html", "issues/5459/mock/real.png")


def test_mock_paths_is_empty_without_the_folder(repo: Path):
    head = _commit_tree(repo, {"a.txt": "x"})

    assert screen_mock._mock_paths(screen_mock.Git(repo), head, "issues/5459") == ()


def test_by_pr_reads_the_current_pr_head_and_writes_the_body(repo: Path):
    head = _commit_tree(repo, _screen_files())
    hub = _Hub(head=head)

    out = screen_mock.by_pr(repo, PR_NUMBER, [5459], hub)

    assert out["status"] == "ok" and hub.writes == 1
    assert f"../blob/{head}/issues/5459/mock/list.png?raw=true" in hub.body


def test_by_pr_stops_without_writing_when_the_head_commit_is_not_here(repo: Path):
    _commit_tree(repo, _screen_files())
    hub = _Hub(head="e" * 40)

    out = screen_mock.by_pr(repo, PR_NUMBER, [5459], hub)

    assert (out["status"], out["cause"]["kind"]) == ("stopped", "precondition")
    assert "git fetch" in out["summary"]
    assert hub.writes == 0


def test_by_pr_removes_a_section_left_in_the_body_when_nothing_is_left_to_show(repo: Path):
    head = _commit_tree(repo, {"issues/5459/design.md": _design()})
    hub = _Hub(body="## 目的\n\n直す\n\n## 画面モック\n\n### 古い\n\n![古い](../blob/x/y.png?raw=true)\n", head=head)

    out = screen_mock.by_pr(repo, PR_NUMBER, [5459], hub)

    assert out["status"] == "ok"
    assert hub.body == "## 目的\n\n直す\n\n"


def _args(*argv: str) -> argparse.Namespace:
    return cli._parser().parse_args(["design", "mock", *argv])


def test_the_command_takes_design_gate_or_pr_with_issues():
    assert _args("--design-gate").design_gate is True
    got = _args("--pr", "7", "--issue", "5459", "--issue", "5460")
    assert (got.pr, got.issue) == (7, [5459, 5460])
    for bad in ([], ["--design-gate", "--pr", "7", "--issue", "1"]):
        with pytest.raises(SystemExit):
            _args(*bad)


def test_the_pr_form_without_an_issue_is_invalid(repo: Path):
    out = cli._design_mock(_args("--pr", "7"), repo)

    assert (out["status"], out["cause"]["kind"]) == ("stopped", "invalid")


def test_design_mock_stops_with_invalid_for_a_malformed_stage_input(repo: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NDF_STAGE_INPUT", "{")

    out = cli._design_mock(_args("--design-gate"), repo)

    assert (out["status"], out["cause"]["kind"]) == ("stopped", "invalid")


def test_design_mock_stops_with_input_missing_when_a_key_is_absent(repo: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NDF_STAGE_INPUT", json.dumps({"issues": [5459], "worktree": str(repo), "mode": "standard"}))

    out = cli._design_mock(_args("--design-gate"), repo)

    assert (out["status"], out["cause"]["kind"]) == ("stopped", "input_missing")


def test_design_mock_runs_the_gate_from_the_stage_input(repo: Path, monkeypatch: pytest.MonkeyPatch):
    head = _commit_tree(repo, {"issues/5459/design.md": _design()})
    held = {**_inputs(repo, head), "branch": "sprint/x", "mode": "standard"}
    monkeypatch.setenv("NDF_STAGE_INPUT", json.dumps(held))
    monkeypatch.setattr(cli, "_repo_hub", lambda repo_: pytest.fail("GitHub を呼んではいけない"))

    out = cli._design_mock(_args("--design-gate"), repo)

    assert out["status"] == "ok" and out["outputs"]["screen_mock"]["enabled"] is False
