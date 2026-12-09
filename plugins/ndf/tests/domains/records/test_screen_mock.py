"""画面モックのコマンド（`ndf.domains.records.screen_mock`・`cli`）。

判定の部品は test_screen_mock_rules.py が見る。ここは git の一時リポジトリと GitHub の偽物で動かす。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from types import SimpleNamespace

import git_sandbox
import pytest

from ndf.domains.records import cli, files, screen_mock
from ndf.domains.records import screen_mock_rules as sm

from ._screen_mock_designs import FOLDER
from ._screen_mock_designs import design as _design
from ._screen_mock_designs import rules as _rules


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
        f"{FOLDER}/design.md": _design(section, files="`src/pages/list.vue`"),
        f"{FOLDER}/mock/list.html": "<html></html>" if html else None,
        f"{FOLDER}/mock/list.png": b"\x89PNG" if png else None,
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
    assert shown["images"] == [{"alt": "一覧", "path": f"{FOLDER}/mock/list.png"}]


def test_by_review_does_not_write_the_body_again_when_it_already_has_the_section(repo: Path):
    head = _commit_tree(repo, _screen_files())
    hub = _Hub(head=head)
    screen_mock.by_review(_inputs(repo, head), _hubs(hub))

    screen_mock.by_review(_inputs(repo, head), _hubs(hub))

    assert hub.writes == 1


def test_by_review_never_calls_github_when_the_check_is_off_and_there_is_nothing_to_show(repo: Path):
    head = _commit_tree(repo, {f"{FOLDER}/design.md": _design(files="`src/pages/list.vue`")})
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
    assert _rules(out["items"]) == [("screen_mock_incomplete", f"{FOLDER}/mock/（HTML が無い）")]
    assert hub.writes == 1 and "list.png" in hub.body


def test_by_review_names_the_png_nobody_points_to(repo: Path):
    head = _commit_tree(repo, {**_screen_files(), f"{FOLDER}/mock/other.png": b"\x89PNG"})

    out = screen_mock.by_review(_inputs(repo, head), _hubs(_Hub(head=head)))

    assert (out["status"], out["cause"]["kind"]) == ("stopped", "check_failed")
    assert _rules(out["items"]) == [("screen_mock_unreferenced", f"{FOLDER}/mock/other.png")]


def test_by_review_stops_when_the_mock_folder_is_missing(repo: Path):
    head = _commit_tree(repo, {f"{FOLDER}/design.md": _design(files="`src/pages/list.vue`"), files.relpath(sm.SETTINGS_ID): SETTINGS})

    out = screen_mock.by_review(_inputs(repo, head), _hubs(_Hub(head=head)))

    assert _rules(out["items"]) == [("screen_mock_missing", f"{FOLDER}/mock/")]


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
            f"{FOLDER}/design.md": _design(),
            f"{FOLDER}/design-detail.md": _design(files="`z`"),
            f"{FOLDER}/plan.units.json": json.dumps(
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

    assert list(folders[0].designs) == [f"{FOLDER}/design.md"]
    assert len(folders[0].unit_files) == 1


def test_mock_paths_returns_regular_files_only(repo: Path):
    (repo / f"{FOLDER}/mock").mkdir(parents=True)
    (repo / f"{FOLDER}/mock/real.png").write_bytes(b"x")
    (repo / f"{FOLDER}/mock/link.png").symlink_to("real.png")
    head = _commit_tree(repo, {f"{FOLDER}/mock/real.html": "x"})

    got = screen_mock._mock_paths(screen_mock.Git(repo), head, "issues/5459")

    assert got == (f"{FOLDER}/mock/real.html", f"{FOLDER}/mock/real.png")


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
    head = _commit_tree(repo, {f"{FOLDER}/design.md": _design()})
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
    head = _commit_tree(repo, {f"{FOLDER}/design.md": _design()})
    held = {**_inputs(repo, head), "branch": "sprint/x", "mode": "standard"}
    monkeypatch.setenv("NDF_STAGE_INPUT", json.dumps(held))
    monkeypatch.setattr(cli, "_repo_hub", lambda repo_: pytest.fail("GitHub を呼んではいけない"))

    out = cli._design_mock(_args("--design-gate"), repo)

    assert out["status"] == "ok" and out["outputs"]["screen_mock"]["enabled"] is False


def test_design_mock_stops_with_invalid_when_the_stage_input_is_absent(repo: Path, monkeypatch: pytest.MonkeyPatch):
    # design mock には --machine が無いので、要約は --machine を案内しない
    monkeypatch.delenv("NDF_STAGE_INPUT", raising=False)
    monkeypatch.setattr(screen_mock, "by_review", lambda *a, **k: pytest.fail("入力が無いのに確かめた"))

    out = cli._design_mock(_args("--design-gate"), repo)

    assert (out["status"], out["cause"]["kind"]) == ("stopped", "invalid")
    assert out["summary"] == "工程の入力（環境変数 NDF_STAGE_INPUT の JSON object）が無い"


def test_design_mock_names_the_unreadable_json_in_its_summary(repo: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("NDF_STAGE_INPUT", "{")
    monkeypatch.setattr(screen_mock, "by_review", lambda *a, **k: pytest.fail("読めない入力で確かめた"))

    out = cli._design_mock(_args("--design-gate"), repo)

    assert out["summary"] == "工程の入力（環境変数 NDF_STAGE_INPUT）を JSON として読めない"


@pytest.mark.parametrize("raw", ["[1, 2]", "5459", '"x"', "null"])
def test_design_mock_stops_with_invalid_for_json_that_is_not_an_object(repo: Path, monkeypatch: pytest.MonkeyPatch, raw: str):
    monkeypatch.setenv("NDF_STAGE_INPUT", raw)
    monkeypatch.setattr(screen_mock, "by_review", lambda *a, **k: pytest.fail("形の違う入力で確かめた"))

    out = cli._design_mock(_args("--design-gate"), repo)

    assert (out["status"], out["cause"]["kind"]) == ("stopped", "invalid")
    assert out["summary"].startswith("工程の入力（環境変数 NDF_STAGE_INPUT）の形が合わない: ")


def test_design_mock_passes_the_checked_stage_input_to_the_review(repo: Path, monkeypatch: pytest.MonkeyPatch):
    head = _commit_tree(repo, {f"{FOLDER}/design.md": _design()})
    held = {**_inputs(repo, head), "branch": "sprint/x", "mode": "standard"}
    monkeypatch.setenv("NDF_STAGE_INPUT", json.dumps(held))
    seen: list = []
    monkeypatch.setattr(screen_mock, "by_review", lambda inputs, hub: seen.append((inputs, hub)) or {"status": "ok"})

    assert cli._design_mock(_args("--design-gate"), repo) == {"status": "ok"}
    assert seen == [(held, cli._repo_hub)]
