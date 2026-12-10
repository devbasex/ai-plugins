"""単位のファイルの読み書き（`ndf.core.plan.units_files`）のテスト（docs/specifications/ndf-review-units-file-and-design-gate.md の「単位のファイル」と「コマンド `ndf plan units`」）。"""

from __future__ import annotations

import json
import os
import struct
from pathlib import Path

import git_sandbox
import pytest
import strategy_fixture

from ndf import cli as ndf_cli
from ndf.adapters import github
from ndf.adapters.git import Git
from ndf.core.plan import cli, review_units_decide
from ndf.core.plan import units_decide as ud
from ndf.core.plan import units_files as uf
from ndf.progress import design_record, units_criteria, units_invoke

from . import _plan_helpers as H

LIMITS = ud.Limits(target=400, max=1000)
# 旧版の render が「並列と直列」の表に実際に書いた 3 列目の見出し。実装の定数から作らず、旧版の出力のまま固定する
PREVIOUS_PARALLEL_HEAD = "並列に流れる単位（依存が無く、触るファイルが重ならない）"


def _task(tid: str, *, lines: int = 10, files=(), after=(), criteria=(), **extra):
    return {
        "id": tid,
        "title": f"作業 {tid}",
        "files": list(files),
        "lines": lines,
        "criteria": list(criteria),
        "after": list(after),
        **extra,
    }


def _unit(name: str, *tasks: str, after=(), **extra):
    return {"name": name, "tasks": list(tasks), "after": list(after), **extra}


def _doc(issues=(7,), tasks=None, units=None):
    tasks = tasks if tasks is not None else [_task("T1")]
    units = units if units is not None else [_unit("A", *(t["id"] for t in tasks))]
    return {"version": 1, "issues": list(issues), "tasks": tasks, "units": units}


def _put(root: Path, name: str, content) -> str:
    path = root / "issues" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False), encoding="utf-8")
    return f"issues/{name}"


def _units(root: Path, key: str, **doc) -> str:
    doc.setdefault("issues", [int(n) for n in key.split("-")])
    return _put(root, f"{key}/plan.units.json", _doc(**doc))


def _design(root: Path, key: str, *rows: str) -> None:
    table = "\n".join(["| 課題 | 扱い | 統合先 |", "| --- | --- | --- |", *rows])
    _put(root, f"{key}/design.md", f"# 設計\n\n## 設計の結果\n\n{table}\n")


def _plan(*numbers: int) -> str:
    tasks = "".join(f"### Task {n}: 作業 {n}\n\n本文。\n\n" for n in numbers)
    return f"# 実装計画\n\n## タスク分解\n\n{tasks}## リスクと対処\n\n無し\n"


# --- find・load ------------------------------------------------------------------------------


def test_find_looks_up_issues_by_the_numbers_in_the_name(tmp_path):
    joined = _units(tmp_path, "7-8")
    other = _units(tmp_path, "78")
    tree = uf.Tree(tmp_path)

    assert uf.find_paths(tree, [7, 8]) == {7: joined, 8: joined}
    assert uf.find_paths(tree, [78]) == {78: other}
    assert uf.find_paths(tree, [9]) == {}


def test_find_refuses_one_issue_in_two_files(tmp_path):
    _units(tmp_path, "7")
    _units(tmp_path, "7-8")

    with pytest.raises(uf.UnitsFileError) as stopped:
        uf.find_paths(uf.Tree(tmp_path), [7])

    assert "#7" in str(stopped.value)


def test_load_parses_a_file_that_matches_the_schema(tmp_path):
    path = _units(tmp_path, "7", tasks=[_task("T1", lines=5, criteria=["7:1"])])

    got = uf.load(uf.Tree(tmp_path), path)

    assert got.path == path
    assert got.issues == (7,)
    assert got.tasks[0].criteria == ("7:1",)


@pytest.mark.parametrize(
    "content, word",
    [
        ("{\n  壊れた", "2 行目"),
        (_doc(tasks=[{k: v for k, v in _task("T1").items() if k != "lines"}]), "タスク T1"),
        (_doc(tasks=[_task("T1", files=["plugins/"])]), "タスク T1"),
        (_doc(units=[_unit("A", "T1", "T1")]), "units/0/tasks"),
        ({**_doc(), "order": 1}, "additionalProperties"),
        (_doc(issues=(8,)), "ファイル名の番号"),
    ],
)
def test_load_refuses_a_broken_file_with_its_name_and_place(tmp_path, content, word):
    path = _put(tmp_path, "7/plan.units.json", content)

    with pytest.raises(uf.UnitsFileError) as stopped:
        uf.load(uf.Tree(tmp_path), path)

    assert path in str(stopped.value)
    assert word in str(stopped.value)


def test_load_refuses_a_missing_path_a_directory_and_a_symlink(tmp_path):
    real = _units(tmp_path, "7")
    (tmp_path / "issues" / "8" / "plan.units.json").mkdir(parents=True)
    (tmp_path / "issues" / "9").mkdir()
    (tmp_path / "issues" / "9" / "plan.units.json").symlink_to(tmp_path / real)
    tree = uf.Tree(tmp_path)

    for number, word in ((8, "ディレクトリ"), (9, "シンボリックリンク"), (10, "無い")):
        with pytest.raises(uf.UnitsFileError) as stopped:
            uf.load(tree, f"issues/{number}/plan.units.json")
        assert word in str(stopped.value)


def test_commit_tree_reads_the_commit_and_not_the_working_tree(tmp_path):
    root = H.make_repo(tmp_path / "repo")
    path = _units(root, "7")
    (root / "issues" / "8").mkdir()
    (root / "issues" / "8" / "plan.units.json").symlink_to("../7/plan.units.json")
    git_sandbox.sh(root, "add", "issues", identity=True)
    git_sandbox.sh(root, "commit", "-q", "-m", "units", identity=True)
    (root / path).write_text("壊れた", encoding="utf-8")
    _units(root, "9")
    tree = uf.Tree(root, "HEAD")

    assert uf.find_paths(tree, [7, 9]) == {7: path}
    assert uf.load(tree, path).issues == (7,)
    with pytest.raises(uf.UnitsFileError) as stopped:
        uf.load(tree, "issues/8/plan.units.json")
    assert "シンボリックリンク" in str(stopped.value)


def _layout(root: Path) -> None:
    """番号を持たない直下の文書・Issue のディレクトリの中の文書・その下の階層・番号でないディレクトリを置く。"""
    _put(root, "memo.txt", "issues\n")
    _put(root, "7/plan.md", _plan(1))
    _put(root, "7-8/plan.units.json", _doc(issues=(7, 8)))
    _put(root, "7/sub/deep.md", "深い\n")
    _put(root, "ai-dev-guideline/x.md", "番号でない\n")
    (root / "issues" / "9").mkdir()
    (root / "issues" / "linked").symlink_to(root / "issues" / "7")


def test_listing_goes_down_one_level_into_each_issue_directory_of_the_working_tree(tmp_path):
    _layout(tmp_path)
    (tmp_path / "issues" / "10").symlink_to(tmp_path / "issues" / "7")

    got = set(uf.Tree(tmp_path).listing())

    assert got == {
        "issues/memo.txt",
        "issues/7",
        "issues/7/plan.md",
        "issues/7/sub",
        "issues/7-8",
        "issues/7-8/plan.units.json",
        "issues/9",
        "issues/ai-dev-guideline",
        "issues/linked",
        "issues/10",
    }


def test_listing_of_a_commit_has_the_same_entries_as_the_working_tree(tmp_path):
    root = H.make_repo(tmp_path / "repo")
    _layout(root)
    (root / "issues" / "10").symlink_to(root / "issues" / "7")
    (root / "issues" / "9" / "keep").write_text("x\n", encoding="utf-8")
    git_sandbox.sh(root, "add", "-A", identity=True)
    git_sandbox.sh(root, "commit", "-q", "-m", "docs", identity=True)

    got = uf.Tree(root, "HEAD").listing()

    assert set(got) == {
        "issues/memo.txt",
        "issues/7",
        "issues/7/plan.md",
        "issues/7/sub",
        "issues/7-8",
        "issues/7-8/plan.units.json",
        "issues/9",
        "issues/9/keep",
        "issues/ai-dev-guideline",
        "issues/linked",
        "issues/10",
    }
    assert got["issues/7/plan.md"][1] == "blob" and got["issues/7"][1] == "tree"
    assert uf.find_paths(uf.Tree(root, "HEAD"), [7, 8]) == {7: "issues/7-8/plan.units.json", 8: "issues/7-8/plan.units.json"}


def test_listing_without_the_folder_is_empty(tmp_path):
    assert uf.Tree(tmp_path).listing() == {}


# --- limits_of -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "project, expected",
    [
        ({}, (400, 1000)),
        ({"workflow": {}}, (400, 1000)),
        ({"workflow": {"review_units": {"target_lines": 200}}}, (200, 1000)),
        ({"workflow": {"review_units": {"max_lines": 3000}}}, (400, 3000)),
        ({"workflow": {"review_units": {"target_lines": 5, "max_lines": 6}}}, (5, 6)),
    ],
)
def test_limits_of_prefers_the_declaration_over_the_defaults(project, expected):
    assert uf.limits_of(project) == ud.Limits(*expected)


@pytest.mark.parametrize(
    "declared, word",
    [
        ({"target_lines": 1000}, "workflow.review_units"),
        ({"target_lines": 500, "max_lines": 500}, "500"),
        ({"max_lines": "1000"}, "max_lines"),
        ({"target_lines": 0}, "target_lines"),
        ({"limit": 1}, "limit"),
    ],
)
def test_limits_of_refuses_a_wrong_declaration(declared, word):
    with pytest.raises(uf.UnitsFileError) as stopped:
        uf.limits_of({"workflow": {"review_units": declared}})

    assert word in str(stopped.value)


# --- collect・check --------------------------------------------------------------------------


def test_collect_sorts_issues_into_files_omitted_excluded_and_missing(tmp_path):
    path = _units(tmp_path, "7")
    _design(tmp_path, "8-9", "| #8 | マージする | #7 |", "| #9 | 閉じる | 無し |")
    _design(tmp_path, "10", "| #10 | 実装する | 無し |")

    got = uf.collect(uf.Tree(tmp_path), [7, 8, 9, 10, 11], [11])

    assert [f.path for f in got.files] == [path]
    assert got.omitted == (11,)
    assert got.excluded == (8, 9)
    assert got.missing == (10,)


def test_collect_ignores_the_detail_design_for_handlings(tmp_path):
    _put(tmp_path, "8/design-detail.md", "## 設計の結果\n\n| 課題 | 扱い |\n| --- | --- |\n| #8 | 閉じる |\n")

    got = uf.collect(uf.Tree(tmp_path), [8], [])

    assert got.excluded == ()
    assert got.missing == (8,)


def test_check_treats_an_omitted_issue_as_one_unit_without_size_findings(tmp_path):
    got = uf.check(uf.Tree(tmp_path), [7, 8], [7, 8], LIMITS, {7: 1, 8: 1}, False)

    assert got.missing == ()
    assert [v.name for v in got.judgement.views] == ["issue-7", "issue-8"]
    assert got.judgement.violations == () and got.judgement.warnings == ()


def test_check_reports_a_missing_file_and_still_judges_the_rest(tmp_path):
    _units(tmp_path, "7", tasks=[_task("T1", lines=1001)])

    got = uf.check(uf.Tree(tmp_path), [7, 8], [], LIMITS, {7: 1, 8: 1}, False)

    assert got.missing == (8,)
    assert [v.rule for v in got.judgement.violations] == ["U6"]
    assert got.task_gaps == () and got.stale_tables == ()


def test_check_applies_the_given_limits(tmp_path):
    _units(tmp_path, "7", tasks=[_task("T1", lines=30)])
    limits = uf.limits_of({"workflow": {"review_units": {"target_lines": 10, "max_lines": 20}}})

    got = uf.check(uf.Tree(tmp_path), [7], [], limits, {7: 0}, False)

    assert [v.rule for v in got.judgement.violations] == ["U6"]


def test_check_docs_passes_after_the_tables_are_rendered(tmp_path):
    _units(tmp_path, "7", tasks=[_task("T1"), _task("T2")])
    tree = uf.Tree(tmp_path)
    _put(tmp_path, "7/plan.md", _plan(1, 2))
    before = uf.check(tree, [7], [], LIMITS, {7: 0}, True)
    _put(tmp_path, "7/plan.md", uf.render_tables(_plan(1, 2), before.judgement.views))

    after = uf.check(tree, [7], [], LIMITS, {7: 0}, True)

    assert before.stale_tables == ("issues/7/plan.md",)
    assert after.stale_tables == () and after.task_gaps == ()


def test_check_docs_reports_a_hand_edited_table(tmp_path):
    _units(tmp_path, "7")
    tree = uf.Tree(tmp_path)
    views = uf.check(tree, [7], [], LIMITS, {7: 0}, False).judgement.views
    rendered = uf.render_tables(_plan(1), views)
    _put(tmp_path, "7/plan.md", rendered.replace("| A | Task 1 |", "| A | Task 1・2 |"))

    assert uf.check(tree, [7], [], LIMITS, {7: 0}, True).stale_tables == ("issues/7/plan.md",)


def test_check_docs_passes_a_table_with_the_parallel_heading_of_the_previous_version(tmp_path):
    _units(tmp_path, "7")
    tree = uf.Tree(tmp_path)
    views = uf.check(tree, [7], [], LIMITS, {7: 0}, False).judgement.views
    rendered = uf.render_tables(_plan(1), views)
    _put(tmp_path, "7/plan.md", rendered.replace(f"| {uf._PARALLEL_HEAD[2]} |", f"| {PREVIOUS_PARALLEL_HEAD} |"))

    assert uf.check(tree, [7], [], LIMITS, {7: 0}, True).stale_tables == ()


def test_check_docs_passes_a_rendered_plan_that_quotes_the_previous_parallel_heading(tmp_path):
    _units(tmp_path, "7")
    tree = uf.Tree(tmp_path)
    views = uf.check(tree, [7], [], LIMITS, {7: 0}, False).judgement.views
    quote = "```\n| " + " | ".join((*uf._PARALLEL_HEAD[:2], PREVIOUS_PARALLEL_HEAD, uf._PARALLEL_HEAD[3])) + " |\n```\n"
    _put(tmp_path, "7/plan.md", uf.render_tables(_plan(1) + quote, views))

    assert uf.check(tree, [7], [], LIMITS, {7: 0}, True).stale_tables == ()


def test_check_docs_reports_tasks_on_one_side_and_duplicate_headings(tmp_path):
    _units(tmp_path, "7", tasks=[_task("T1"), _task("T3")])
    _put(tmp_path, "7/plan.md", _plan(1, 2, 2) + "```\n### Task 9: 例\n```\n")

    gaps = uf.check(uf.Tree(tmp_path), [7], [], LIMITS, {7: 0}, True).task_gaps

    assert gaps == (uf.TaskGap("issues/7/plan.md", duplicated=("T2",), only_plan=("T2",), only_units=("T3",)),)


def test_check_docs_reports_a_units_file_without_its_plan(tmp_path):
    _units(tmp_path, "7")

    got = uf.check(uf.Tree(tmp_path), [7], [], LIMITS, {7: 0}, True)

    assert got.task_gaps == (uf.TaskGap("issues/7/plan.md", duplicated=(), only_plan=(), only_units=("T1",)),)


# --- render_tables・differs ------------------------------------------------------------------


def _two_files():
    first = ud.parse(
        _doc(
            tasks=[_task("T1", lines=3, criteria=["7:2", "7:1"]), _task("T2", lines=4), _task("T3", lines=5)],
            units=[
                _unit("形", "T1", "T2", actual_lines=12),
                _unit("読む|側", "T3", after=[{"unit": "形", "reason": "形を読む"}]),
            ],
        ),
        "issues/7/plan.units.json",
    )
    second = ud.parse(
        _doc(issues=(8,), units=[_unit("形", "T1", after=[{"unit": "形", "issue": 7, "reason": "共有の型"}])]),
        "issues/8/plan.units.json",
    )
    return first, ud.judge([first, second], LIMITS, {7: 2, 8: 0}).views


def _rows(text: str, heading: str) -> list[str]:
    section = text.split(f"## {heading}\n", 1)[1].split("\n## ", 1)[0]
    return [line for line in section.split("\n") if line.startswith("|")][2:]


def test_render_tables_writes_both_tables_for_the_units_of_the_file():
    first, views = _two_files()

    text = uf.render_tables(_plan(1, 2, 3), views, first.path)

    assert _rows(text, "レビューの単位") == [
        "| 形 | Task 1・2 | 7:1・7:2 | 7 | 1 | 無し | 1 | 12 |",
        "| 読む\\|側 | Task 3 | 無し | 5 | 2 | 形（形を読む） | 2 |  |",
    ]
    assert _rows(text, "並列と直列") == [
        "| 1 | 形 | 形: 無し | 無し |",
        "| 2 | 読む\\|側 | 読む\\|側: 形（#8） | 形 → 読む\\|側: 形を読む |",
    ]
    assert text.index("## タスク分解") < text.index("## レビューの単位") < text.index("## 並列と直列") < text.index("## リスクと対処")


def test_render_tables_names_a_dependency_in_another_file_with_its_issue():
    _, views = _two_files()

    text = uf.render_tables(_plan(1), views, "issues/8/plan.units.json")

    assert _rows(text, "レビューの単位") == ["| 形 | Task 1 | 無し | 10 | 2 | 形（#7。共有の型） | 3 |  |"]
    assert _rows(text, "並列と直列") == ["| 2 | 形 | 形: 読む\\|側（#7） | 形（#7） → 形: 共有の型 |"]


def test_render_tables_is_stable_and_keeps_the_prose_around_the_tables():
    first, views = _two_files()
    plan = (
        "# 実装計画\n\n## レビューの単位\n\n前の説明。\n\n| 単位 | 含むタスク | 満たす受け入れ条件 | 実際の行数 |\n"
        "| --- | --- | --- | --- |\n| 形 | Task 1 | 無し | 999 |\n\n後の説明。\n\n"
        "| 別の表 |\n| --- |\n| 残る |\n\n## 並列と直列\n\n## 完了の定義\n\n- [ ] 済\n"
    )

    once = uf.render_tables(plan, views, first.path)

    assert uf.render_tables(once, views, first.path) == once
    assert "999" not in once and "| 12 |" in once
    for kept in ("前の説明。\n\n| 単位 |", "後の説明。\n\n| 別の表 |\n| --- |\n| 残る |", "## 完了の定義\n\n- [ ] 済\n"):
        assert kept in once
    assert once.count("## レビューの単位") == 1 and once.count("## 並列と直列") == 1


def test_render_tables_keeps_other_tables_when_there_is_no_generated_table():
    first, views = _two_files()
    note = "| 単位 | 備考 |\n| --- | --- |\n| 形 | 残る |"
    plan = f"# 実装計画\n\n## レビューの単位\n\n{note}\n\n## 並列と直列\n\n### 補足\n\n{note}\n"

    once = uf.render_tables(plan, views, first.path)

    assert once.count(note) == 2
    assert once.index("| 単位 | 含むタスク |") < once.index(note)
    assert once.index("| 実行順 |") < once.index("### 補足")
    assert uf.render_tables(once, views, first.path) == once


def test_render_tables_leaves_units_that_touch_the_same_file_out_of_the_parallel_column():
    unit_file = ud.parse(
        _doc(tasks=[_task("T1", files=["a.py"]), _task("T2", files=["a.py"])], units=[_unit("A", "T1"), _unit("B", "T2")]),
        "issues/7/plan.units.json",
    )

    text = uf.render_tables(_plan(1, 2), ud.judge([unit_file], LIMITS, {7: 0}).views)

    assert _rows(text, "並列と直列") == ["| 1 | A、B | A: 無し<br>B: 無し | 無し |"]


def test_render_tables_puts_units_changing_separate_functions_in_the_parallel_column():
    unit_file = ud.parse(
        _doc(tasks=[_task("T1", files=["a.py::f"]), _task("T2", files=["a.py::g"])], units=[_unit("A", "T1"), _unit("B", "T2")]),
        "issues/7/plan.units.json",
    )

    text = uf.render_tables(_plan(1, 2), ud.judge([unit_file], LIMITS, {7: 0}).views)

    assert _rows(text, "並列と直列") == ["| 1 | A、B | A: B<br>B: A | 無し |"]


def test_the_reader_picks_the_generated_table_after_a_note_table():
    first, views = _two_files()
    note = "| 単位 | 備考 |\n| --- | --- |\n| 形 | 残る |"
    units = "| 単位 | 含むタスク | 満たす受け入れ条件 |\n| --- | --- | --- |\n| 旧 | Task 1 | 無し |"
    plan = _plan(1, 2, 3) + f"\n## レビューの単位\n\n{note}\n\n{units}\n"

    once = uf.render_tables(plan, views, first.path)
    read = review_units_decide.lineup([review_units_decide.PlanDoc("p", frozenset({7}), once)], {7: 2}, [7])

    assert [u.name for u in read] == ["形", "読む|側"]


def test_render_tables_keeps_an_omitted_issue_out_of_the_parallel_column():
    unit_file = ud.parse(_doc(), "issues/7/plan.units.json")
    views = ud.judge([unit_file, ud.single(8)], LIMITS, {7: 0, 8: 0}).views

    assert _rows(uf.render_tables(_plan(1), views, unit_file.path), "並列と直列") == ["| 1 | A | A: 無し | 無し |"]
    assert _rows(uf.render_tables(_plan(1), views), "並列と直列") == ["| 1 | A、issue-8 | A: 無し<br>issue-8: 無し | 無し |"]


def test_read_refuses_a_path_outside_the_repository(tmp_path):
    outside = _units(tmp_path, "7")
    tree = uf.Tree(tmp_path / "repo")

    for path in (str(tmp_path / outside), f"../{outside}"):
        with pytest.raises(uf.UnitsFileError) as stopped:
            uf.load(tree, path)
        assert "相対パス" in str(stopped.value)


def test_load_does_not_copy_the_content_into_a_schema_error(tmp_path):
    path = _put(tmp_path, "7/plan.units.json", {"token-key": "s3cret", **_doc(tasks=[_task("s3cret", lines="s3cret")])})

    with pytest.raises(uf.UnitsFileError) as stopped:
        uf.load(uf.Tree(tmp_path), path)

    assert "s3cret" not in str(stopped.value) and "token-key" not in str(stopped.value)


def test_differs_ignores_only_the_actual_lines_and_the_path():
    base = ud.parse(_doc(tasks=[_task("T1"), _task("T2")], units=[_unit("A", "T1"), _unit("B", "T2")]), "a")
    written = base._replace(path="b", units=(base.units[0]._replace(actual_lines=5), base.units[1]))

    assert uf.differs(base, written) is False
    assert uf.differs(base, base._replace(units=base.units[::-1])) is True
    assert uf.differs(base, base._replace(tasks=(base.tasks[0]._replace(lines=11), base.tasks[1]))) is True


# --- ndf plan units ----------------------------------------------------------------------------

_BODY = "## 受け入れ条件\n\n- [ ] 1. 一\n- [ ] 2. 二\n"


class _Hub:
    """課題の本文を返す GitHub の代わり。`asked` に読んだ課題の番号を残す。"""

    def __init__(self, error: Exception | None = None) -> None:
        self.asked: list[list[int]] = []
        self.error = error

    def nodes(self, numbers, node, fields):
        if self.error is not None:
            raise self.error
        self.asked.append(sorted(numbers))
        return {n: {"body": _BODY} if node == "issue" else {} for n in numbers}


@pytest.fixture
def hub(monkeypatch):
    made = _Hub()
    monkeypatch.setattr(cli, "_hub", lambda root: made)
    monkeypatch.delenv("NDF_STAGE_INPUT", raising=False)
    return made


def _requirements(root: Path, issue: int, count: int = 2) -> None:
    """条件を `count` 件持つ、課題の要求仕様書を作業場所に置く。"""
    rows = "".join(f"- [ ] {n}. 条件 {n}\n" for n in range(1, count + 1))
    head = f"# 要求仕様書\n\n元の Issue: https://github.com/o/r/issues/{issue}\n\n"
    _put(root, f"{issue}/requirements.md", f"{head}## 受け入れ条件\n\n{rows}")


@pytest.fixture
def work(tmp_path, monkeypatch) -> Path:
    root = H.make_repo(tmp_path / "repo")
    git_sandbox.sh(root, "remote", "add", "origin", "https://github.com/o/r.git")
    strategy_fixture.write(root, "plugin")
    for issue in (7, 8, 9):
        _requirements(root, issue)
    monkeypatch.chdir(root)
    return root


def _run(capsys, *argv: str) -> tuple[int, dict]:
    code = cli.main(["units", *argv], requirement_counts=units_criteria.requirement_counts)
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    return code, out


def _kinds(out: dict, kind: str) -> list[dict]:
    return [item for item in out["items"] if item["kind"] == kind]


def _two_units(root: Path, first: int = 10, second: int = 10) -> None:
    _units(
        root,
        "7",
        tasks=[_task("T1", lines=first, files=["a.py"], criteria=["7:1"]), _task("T2", lines=second, files=["b.py"], after=["T1"])],
        units=[_unit("A", "T1"), _unit("B", "T2", after=[{"unit": "A", "reason": "形を使う"}])],
    )


def test_cli_check_returns_one_item_per_unit(hub, work, capsys):
    _two_units(work)

    code, out = _run(capsys, "check", "--issue", "7")

    assert (code, out["status"]) == (0, "ok")
    assert _kinds(out, "unit")[1] == {
        "kind": "unit",
        "name": "B",
        "file": "issues/7/plan.units.json",
        "order": 2,
        "merge": 2,
        "after": [{"file": "issues/7/plan.units.json", "unit": "A", "reason": "形を使う"}],
        "issues": [7],
        "tasks": [{"id": "T2", "issue": 7}],
        "criteria": [],
        "lines": 10,
        "touches": ["b.py"],
    }
    assert out["metrics"] == {"units": 2, "violations": 0, "warnings": 0}
    assert hub.asked == []


def test_cli_check_warns_over_the_target_and_stops_over_the_max(hub, work, capsys):
    _units(work, "7", tasks=[_task("T1", lines=300), _task("T2", lines=300)])

    code, out = _run(capsys, "check", "--issue", "7")

    assert (code, out["status"], len(out["warnings"])) == (0, "ok", 1)
    [split] = _kinds(out, "split")
    assert [u["tasks"] for u in split["units"]] == [["T1"], ["T2"]]

    _units(work, "7", tasks=[_task("T1", lines=900), _task("T2", lines=200)])
    code, out = _run(capsys, "check", "--issue", "7")

    assert (out["status"], out["cause"]["kind"]) == ("stopped", "invalid")
    assert code != 0
    assert [v["rule"] for v in _kinds(out, "violation")] == ["U6"]
    assert len(_kinds(out, "split")) == 1 and _kinds(out, "unit") == []


def test_cli_check_takes_the_limits_from_the_declaration(hub, work, capsys):
    _two_units(work)
    _declare(work, {"review_units": {"target_lines": 5, "max_lines": 8}})

    _, out = _run(capsys, "check", "--issue", "7")

    assert [v["rule"] for v in _kinds(out, "violation")] == ["U6", "U6"]


def _declare(root: Path, workflow: dict) -> None:
    strategy_fixture.write(root, "plugin", {"workflow": workflow})


def test_cli_check_stops_on_a_missing_file_unless_omitted(hub, work, capsys):
    _two_units(work)

    _, out = _run(capsys, "check", "--issue", "7", "--issue", "8")
    [lack] = _kinds(out, "violation")
    assert (lack["rule"], "#8" in lack["reason"]) == ("missing", True)

    _, out = _run(capsys, "check", "--issue", "7", "--issue", "8", "--omitted", "8")
    omitted = [u for u in _kinds(out, "unit") if u["name"] == "issue-8"]
    assert (out["status"], omitted[0]["file"], omitted[0]["lines"], omitted[0]["tasks"]) == ("ok", "", None, [{"id": "T1", "issue": 8}])


def test_cli_render_writes_the_tables_and_then_passes_the_docs_check(hub, work, capsys):
    _two_units(work)
    plan = work / "issues" / "7/plan.md"
    plan.write_text(_plan(1, 2), encoding="utf-8")

    _, out = _run(capsys, "check", "--issue", "7", "--docs")
    assert [v["rule"] for v in _kinds(out, "violation")] == ["tables"]
    assert plan.read_text(encoding="utf-8") == _plan(1, 2)

    code, out = _run(capsys, "render", "--issue", "7")
    written = plan.read_text(encoding="utf-8")
    assert (code, out["status"]) == (0, "ok")
    assert "## レビューの単位" in written and "## 並列と直列" in written

    _, again = _run(capsys, "check", "--issue", "7", "--docs")
    assert again["status"] == "ok"


def test_cli_docs_check_reports_the_tasks_on_one_side_only(hub, work, capsys):
    _two_units(work)
    (work / "issues" / "7/plan.md").write_text(_plan(1, 3), encoding="utf-8")

    _, out = _run(capsys, "render", "--issue", "7")

    [gap] = _kinds(out, "violation")
    assert gap["rule"] == "tasks" and "T3" in gap["reason"] and "T2" in gap["reason"]


def test_cli_check_reads_the_stage_input(hub, work, capsys, tmp_path, monkeypatch):
    _two_units(work)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NDF_STAGE_INPUT", json.dumps({"issues": [7, 8], "plan_omitted": [8], "worktree": str(work)}))

    _, out = _run(capsys, "check")

    assert out["status"] == "ok"
    assert sorted(u["name"] for u in _kinds(out, "unit")) == ["A", "B", "issue-8"]


@pytest.mark.parametrize("given", ["{", "[]", json.dumps({"issues": []}), json.dumps({"issues": ["7"]})])
def test_cli_check_refuses_a_broken_stage_input(hub, work, capsys, monkeypatch, given):
    monkeypatch.setenv("NDF_STAGE_INPUT", given)

    _, out = _run(capsys, "check")

    assert out["cause"]["kind"] == "invalid"


def test_cli_check_of_named_files_reads_every_referred_issue(hub, work, capsys):
    path = _units(work, "7", tasks=[_task("T1", criteria=["9:2"])])

    _, out = _run(capsys, "check", path, "--mode", "legacy-refactor")

    assert out["status"] == "ok"
    assert hub.asked == [[7, 9]]


@pytest.mark.parametrize("command", [("check",), ("render",)])
def test_cli_counts_the_criteria_of_the_requirements_doc(hub, work, capsys, command):
    # Issue の本文（`_BODY`）の条件は 2 件で、要求仕様書の条件は 3 件。要求仕様書はコミットもベースブランチへの反映もしていない
    _requirements(work, 7, 3)
    _units(work, "7", tasks=[_task("T1", criteria=["7:3"])])
    _put(work, "7/plan.md", _plan(1))

    _, out = _run(capsys, *command, "--issue", "7")

    assert (out["status"], hub.asked) == ("ok", [])


def test_cli_check_of_named_files_counts_from_the_requirements_docs(hub, work, capsys):
    _requirements(work, 9, 3)
    path = _units(work, "7", tasks=[_task("T1", criteria=["9:3"])])

    _, out = _run(capsys, "check", path)

    assert (out["status"], hub.asked) == ("ok", [])


@pytest.mark.parametrize("given", ["argument", "stage_input"])
def test_cli_check_counts_the_issue_body_in_legacy_refactor(hub, work, capsys, monkeypatch, given):
    _requirements(work, 7, 3)
    _units(work, "7", tasks=[_task("T1", criteria=["7:3"])])
    if given == "argument":
        argv = ["check", "--issue", "7", "--mode", "legacy-refactor"]
    else:
        monkeypatch.setenv("NDF_STAGE_INPUT", json.dumps({"issues": [7], "worktree": str(work), "mode": "legacy-refactor"}))
        argv = ["check"]

    _, out = _run(capsys, *argv)

    assert [v["rule"] for v in _kinds(out, "violation")] == ["U2"]
    assert hub.asked == [[7]]


def test_ndf_plan_units_counts_from_the_requirements_doc(hub, work, capsys):
    # エントリポイント（`ndf plan …`）が、要求仕様書を読む部品を渡す
    _two_units(work)

    code = ndf_cli.main(["plan", "units", "check", "--issue", "7"])

    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (code, out["status"], hub.asked) == (0, "ok", [])


def test_cli_check_stops_without_the_requirements_doc(hub, work, capsys):
    _two_units(work)
    (work / "issues" / "7/requirements.md").unlink()
    git_sandbox.sh(work, "update-ref", "refs/remotes/origin/main", "HEAD")

    _, out = _run(capsys, "check", "--issue", "7")

    assert (out["status"], out["cause"]["kind"], hub.asked) == ("stopped", "incomplete", [])
    assert "--mode legacy-refactor" in out["cause"]["detail"]


@pytest.mark.parametrize("argv", [[], ["--issue", "7", "issues/7/plan.units.json"], ["../outside.units.json"]])
def test_cli_check_refuses_targets_it_cannot_decide(hub, work, capsys, argv):
    _, out = _run(capsys, "check", *argv)

    assert out["cause"]["kind"] == "invalid"


@pytest.mark.parametrize(("unreached", "kind"), [(True, "transient"), (False, "precondition")])
def test_cli_check_stops_with_the_github_failure_and_no_violation(hub, work, capsys, unreached, kind):
    _two_units(work)
    hub.error = github.GitHubError("読めない", unreached=unreached)

    _, out = _run(capsys, "check", "--issue", "7", "--mode", "legacy-refactor")

    assert (out["cause"]["kind"], out["items"]) == (kind, [])


# --- 承認の前の確かめ（--design-gate） ----------------------------------------------------------


def _commit(root: Path) -> str:
    git_sandbox.sh(root, "add", "-A", identity=True)
    git_sandbox.sh(root, "commit", "-q", "-m", "units", identity=True)
    return Git(root).run("rev-parse", "HEAD").strip()


@pytest.fixture
def reviewed(hub, work, monkeypatch) -> dict:
    """単位をコミットした作業場所と、そのコミットをレビューしたという `outputs.reviewed`。"""
    _two_units(work)
    _design(work, "7", "| #7 | 実装する | — |")
    _put(work, "7/plan.md", _plan(1, 2))
    for path, text in uf.rendered(uf.Tree(work), [7], [], LIMITS).items():
        (work / path).write_text(text.after, encoding="utf-8")
    held = {"repo": "o/r", "pr": 12, "head": _commit(work), "base": "main"}
    _stage(monkeypatch, work, reviewed=held)
    return held


def _stage(monkeypatch, work: Path, **extra) -> None:
    held = {"issues": [7], "worktree": str(work), "branch": "sprint/7", **extra}
    monkeypatch.setenv("NDF_STAGE_INPUT", json.dumps({k: v for k, v in held.items() if v is not None}))


def _snapshot(root: Path) -> dict:
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file() and ".git" not in p.parts}


def test_cli_design_gate_returns_the_units_of_the_reviewed_commit(reviewed, work, capsys):
    (work / "issues" / "7/plan.units.json").write_text("壊れた", encoding="utf-8")
    # コミットしていない条件の足し引きは数えない
    _requirements(work, 7, 5)
    before = _snapshot(work)

    _, out = _run(capsys, "check", "--design-gate")

    assert out["status"] == "ok"
    assert out["outputs"] == {
        "design_units": {
            "head": reviewed["head"],
            "branch": "sprint/7",
            "issues": [7],
            "handling": {"7": {"handling": "実装する", "into": None}},
            "omitted": [],
            "limits": {"target": 400, "max": 1000},
            "criteria": {"7": 2},
            "units": _kinds(out, "unit"),
        }
    }
    # 承認の記録は 2 つの出力からそのまま組める
    assert design_record.build(reviewed, out["outputs"]["design_units"])["review"] == reviewed
    assert _snapshot(work) == before


@pytest.mark.parametrize(
    ("change", "kind"),
    [
        ("head", "approval_stale"),
        ("no_branch", "precondition"),
        ("other_pr", "refused"),
        ("null", "precondition"),
        ("none", "precondition"),
    ],
)
def test_cli_design_gate_returns_no_design_units_when_it_stops(reviewed, work, capsys, monkeypatch, change, kind):
    if change == "head":
        git_sandbox.sh(work, "commit", "-q", "--allow-empty", "-m", "next", identity=True)
    elif change == "no_branch":
        _stage(monkeypatch, work, reviewed=reviewed, branch=None)
    elif change == "other_pr":
        _stage(monkeypatch, work, reviewed=reviewed, design_pr=13)
    elif change == "null":
        monkeypatch.setenv("NDF_STAGE_INPUT", json.dumps({"issues": [7], "worktree": str(work), "reviewed": None}))
    else:
        _stage(monkeypatch, work)

    _, out = _run(capsys, "check", "--design-gate")

    assert out["cause"]["kind"] == kind
    assert "outputs" not in out


def test_cli_design_gate_compares_the_plan_without_docs(reviewed, work, capsys, monkeypatch):
    (work / "issues" / "7/plan.md").write_text(_plan(1, 2), encoding="utf-8")
    _stage(monkeypatch, work, reviewed={**reviewed, "head": _commit(work)})

    _, out = _run(capsys, "check", "--design-gate")

    assert out["cause"]["kind"] == "invalid"
    assert "outputs" not in out


def test_cli_design_gate_names_the_review_launch_setting(reviewed, work, capsys, monkeypatch):
    _declare(work, {"launch": {"review": ["my-review"]}})
    _stage(monkeypatch, work)

    _, out = _run(capsys, "check", "--design-gate")

    assert "workflow.launch.review" in out["cause"]["detail"] and "--follow-base" in out["cause"]["detail"]


@pytest.mark.parametrize("extra", [("--issue", "7"), ("issues/7/plan.units.json",), ("--mode", "standard")])
def test_cli_design_gate_takes_only_the_stage_input(reviewed, capsys, extra):
    _, out = _run(capsys, "check", "--design-gate", *extra)

    assert out["cause"]["kind"] == "invalid"


def _make_read_only(path: Path) -> None:
    if os.geteuid() == 0:
        pytest.skip("root は読み取り専用のファイルにも書ける")
    path.chmod(0o444)


def _add_acl(path: Path) -> None:
    # POSIX ACL（形式 2）: 所有者 rw-、uid 65534 は拒否、グループ r--、mask r--、その他 r--
    entries = [(0x01, 6, 0xFFFFFFFF), (0x02, 0, 65534), (0x04, 4, 0xFFFFFFFF), (0x10, 4, 0xFFFFFFFF), (0x20, 4, 0xFFFFFFFF)]
    acl = struct.pack("<I", 2) + b"".join(struct.pack("<HHI", *entry) for entry in entries)
    try:
        os.setxattr(path, "system.posix_acl_access", acl)
    except (AttributeError, OSError):
        pytest.skip("POSIX ACL を持てない OS かファイルシステム")


@pytest.mark.parametrize(
    ("protect", "error"), [(_make_read_only, PermissionError), (_add_acl, cli._UnitsStopped)], ids=["read_only", "acl"]
)
def test_render_changes_no_plan_when_one_of_them_cannot_be_replaced(tmp_path, protect, error):
    plans = []
    for issue in ("7", "8"):
        _units(tmp_path, issue)
        plans.append(tmp_path / _put(tmp_path, f"{issue}/plan.md", _plan(1)))
    protect(plans[1])
    before = sorted((tmp_path / "issues").iterdir())

    with pytest.raises(error):
        cli._render(cli._Targets(tmp_path, (7, 8), (), ()))
    assert [plan.read_text(encoding="utf-8") for plan in plans] == [_plan(1), _plan(1)]
    assert sorted((tmp_path / "issues").iterdir()) == before


def test_render_keeps_a_plan_edited_after_it_was_read(tmp_path, monkeypatch):
    _units(tmp_path, "7")
    plan = tmp_path / _put(tmp_path, "7/plan.md", _plan(1))
    rendered = uf.rendered

    def render_then_edit(*args):
        texts = rendered(*args)
        plan.write_text(_plan(1) + "追記\n", encoding="utf-8")
        return texts

    monkeypatch.setattr(uf, "rendered", render_then_edit)

    with pytest.raises(cli._UnitsStopped):
        cli._render(cli._Targets(tmp_path, (7,), (), ()))
    assert plan.read_text(encoding="utf-8") == _plan(1) + "追記\n"


@pytest.mark.parametrize("swapped", ["issues/7", "issues"])
def test_render_does_not_follow_a_directory_replaced_by_a_link(tmp_path, monkeypatch, swapped):
    """読んだ後に Issue のディレクトリか `issues/` を、同じ本文の計画を持つ外のディレクトリへのリンクに差し替えても、外を書き換えない。"""
    _units(tmp_path, "7")
    _put(tmp_path, "7/plan.md", _plan(1))
    outside = tmp_path / "outside"
    rendered = uf.rendered

    def render_then_swap(*args):
        texts = rendered(*args)
        (tmp_path / swapped).rename(outside)
        (tmp_path / swapped).symlink_to(outside, target_is_directory=True)
        return texts

    monkeypatch.setattr(uf, "rendered", render_then_swap)

    with pytest.raises(cli._UnitsStopped) as stopped:
        cli._render(cli._Targets(tmp_path, (7,), (), ()))
    assert "symlink" in str(stopped.value)
    plan = outside / ("plan.md" if swapped == "issues/7" else "7/plan.md")
    assert plan.read_text(encoding="utf-8") == _plan(1)


_PLAN_WITH_TASKS = "# 計画\n\n## タスク分解\n\n### Task 1: 再現テスト\n\n本文 1\n\n### Task 2: 直し\n\n本文 2\n"


def _plan_unit(plan: str) -> review_units_decide.Unit:
    return review_units_decide.Unit("A", 7, plan, (1, 2), (), False)


def test_task_texts_reads_a_legacy_plan_of_the_approval_under_the_migrated_path(tmp_path):
    """移行の前に承認したコミットでも、移した後のパスのユニットから Task の本文を読む（#5484）。"""
    root = H.make_repo(tmp_path / "repo")
    _put(root, "issue-7-plan.md", _PLAN_WITH_TASKS)
    approved = _commit(root)
    (root / "issues" / "7").mkdir()
    git_sandbox.sh(root, "mv", "issues/issue-7-plan.md", "issues/7/plan.md", identity=True)
    _commit(root)

    got = units_invoke.approved_texts(root, approved, [_plan_unit("issues/7/plan.md")])

    assert got == {review_units_decide.unit_key(7, "A"): ["### Task 1: 再現テスト\n\n本文 1", "### Task 2: 直し\n\n本文 2"]}


def test_task_texts_prefers_the_new_path_when_the_commit_has_both(tmp_path):
    root = H.make_repo(tmp_path / "repo")
    _put(root, "issue-7-plan.md", "# 旧\n\n## タスク分解\n")
    _put(root, "7/plan.md", _PLAN_WITH_TASKS)
    commit = _commit(root)

    got = units_invoke.approved_texts(root, commit, [_plan_unit("issues/7/plan.md")])

    assert len(got[review_units_decide.unit_key(7, "A")]) == 2
