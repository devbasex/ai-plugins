"""画面モックの判定（`ndf.domains.records.screen_mock_rules`。#5459 の詳細設計の「画面モックの判定」）。

判定は文字列だけを受け、git と GitHub を使わない。
"""

from __future__ import annotations

import json

import pytest

from ndf.core.plan import inputs_decide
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
