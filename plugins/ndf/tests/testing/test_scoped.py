"""現状固定: 設定の suite 1 件の解釈（`scoped.suite_of`）を、`ndf route test --failed-from`（`scoped.scoped_runs`）と
cross-refactoring の検証（`verify.suites`）の両方の呼び手から通す（I-012）。

dict でない要素・`scope_command` の型違いと `{paths}` の欠け・`paths` の省略・型違い・空の並びの扱いを、今の振る舞いの
まま記録する。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ndf.domains.crossrefactor import verify
from ndf.testing import scoped

UNUSABLE = [
    "not a suite",
    None,
    3,
    {"name": "int-command", "scope_command": 5},
    {"name": "no-slot", "scope_command": "pytest -q"},
]


def _runs(suites, files):
    runs, rest = scoped.scoped_runs(suites, files)
    return [(r.suite, r.command, r.files) for r in runs], rest


def test_scoped_runs_skips_elements_that_are_not_dicts_or_cannot_take_paths():
    suites = [*UNUSABLE, {"name": "py", "scope_command": "pt {paths}", "paths": ["tests"]}]
    assert _runs(suites, ["tests/a.py", "other.py"]) == ([("py", "pt tests/a.py", ("tests/a.py",))], ["other.py"])


def test_scoped_runs_reads_omitted_or_non_list_paths_as_the_whole_and_an_empty_list_as_nothing():
    suites = [
        {"name": "empty", "scope_command": "e {paths}", "paths": []},
        {"name": "text", "scope_command": "s {paths}", "paths": "web"},
    ]
    assert _runs(suites, ["web/x.ts", "b.py"]) == ([("text", "s web/x.ts b.py", ("web/x.ts", "b.py"))], [])
    assert _runs([{"name": "all", "scope_command": "a {paths}"}], ["z/y.py"]) == ([("all", "a z/y.py", ("z/y.py",))], [])


def test_verify_suites_reads_the_same_ndf_settings_the_same_way(tmp_path: Path):
    suites = [
        *UNUSABLE,
        {"name": "empty", "kind": "lint", "scope_command": "e {paths}", "paths": []},
        {"name": "text", "scope_command": "s {paths}", "paths": "web"},
        {"name": "mixed", "scope_command": "o {paths}", "paths": ["a", 1]},
        {"name": "all", "scope_command": "a {paths}"},
    ]
    (tmp_path / ".ndf").mkdir()
    (tmp_path / ".ndf" / "project.json").write_text(json.dumps({"test": {"suites": suites}}), encoding="utf-8")
    found = [(s.name, s.template, s.paths, s.test) for s in verify.suites(tmp_path)]
    assert found == [
        ("empty", "e {paths}", (), False),
        ("text", "s {paths}", (".",), True),
        ("mixed", "o {paths}", ("a", "1"), True),
        ("all", "a {paths}", (".",), True),
    ]


# --- 静的解析の suite の選び方（#5007） ---------------------------------------------------------


def _lint(name: str, **extra):
    return {"name": name, "kind": "lint", "command": f"run {name}", **extra}


def _lint_names(test):
    return [s.name for s in scoped.lint_suites(test)]


def test_lint_suites_returns_only_lint_suites_in_the_declared_order_with_their_commands():
    # #5007 の条件 2・決定 2: 打つコマンドは suite の command で決まる。scope_command は読まない。kind を省いた suite はテスト
    suites = [
        _lint("b", scope_command="run b {paths}"),
        {"name": "unit", "kind": "test", "command": "pytest"},
        {"name": "implicit", "command": "make test"},
        _lint("a"),
    ]
    got = scoped.lint_suites({"suites": suites})
    assert got == [scoped.LintSuite("b", "run b"), scoped.LintSuite("a", "run a")]


def test_lint_suites_follows_the_ndf_settings_when_a_suite_is_added_or_removed():
    # #5007 の条件 2: 設定の suite を 1 本足すか外すと、打つコマンドもそれに合わせて変わる
    assert _lint_names({"suites": [_lint("a")]}) == ["a"]
    assert _lint_names({"suites": [_lint("a"), _lint("b")]}) == ["a", "b"]
    assert _lint_names({"suites": [_lint("b")]}) == ["b"]


@pytest.mark.parametrize(
    "broken",
    [
        None,
        "not a suite",
        3,
        {"kind": "lint", "command": "x"},
        {"name": "", "kind": "lint", "command": "x"},
        {"name": 1, "kind": "lint", "command": "x"},
        {"name": "n", "kind": "lint"},
        {"name": "n", "kind": "lint", "command": ""},
        {"name": "n", "kind": "lint", "command": ["x"]},
        {"name": "n", "kind": "lint", "scope_command": "x {paths}"},
    ],
)
def test_lint_suites_does_not_read_an_element_of_the_wrong_shape(broken):
    assert _lint_names({"suites": [broken, _lint("ok")]}) == ["ok"]


@pytest.mark.parametrize("test", [{}, {"suites": []}, {"suites": None}, {"suites": "ruff"}, {"suites": {"name": "x"}}])
def test_lint_suites_is_empty_without_a_list_of_suites(test):
    assert scoped.lint_suites(test) == []


def test_lint_suites_leaves_out_the_suites_left_to_ci():
    # 決定 9: lint_ci_only_suites に名前のある suite は push の前に打たない。止めない suite にも挙げていても打たない
    test = {"suites": [_lint("a"), _lint("slow")], "lint_ci_only_suites": ["slow"], "lint_advisory_suites": ["slow"]}
    assert _lint_names(test) == ["a"]
    assert _lint_names({"suites": [_lint("slow")], "lint_ci_only_suites": ["slow"]}) == []


@pytest.mark.parametrize("ci_only", [None, "slow", {"slow": True}, 3, [], [None, 3, ""]])
def test_lint_suites_ignores_a_ci_only_list_of_the_wrong_shape(ci_only):
    test = {"suites": [_lint("a"), _lint("slow")], "lint_ci_only_suites": ci_only}
    assert _lint_names(test) == ["a", "slow"]


def test_scoped_runs_gives_a_runner_only_the_files_it_collects_and_leaves_the_rest():
    """runner の集める名前が表 `test-files` にあれば、その名前のファイルだけを suite へ入れる（#5239）。"""
    suites = [{"name": "py", "runner": "pytest", "scope_command": "pt {paths}"}]
    files = ["tests/runtime-smoke/adapters/codex.sh", "tests/test_a.py", "tests/b_test.py"]
    assert _runs(suites, files) == (
        [("py", "pt tests/test_a.py tests/b_test.py", ("tests/test_a.py", "tests/b_test.py"))],
        ["tests/runtime-smoke/adapters/codex.sh"],
    )


def test_scoped_runs_keeps_giving_an_unknown_runner_every_file_in_its_paths():
    suites = [{"name": "sh", "runner": "bats", "scope_command": "b {paths}"}]
    assert _runs(suites, ["tests/x.sh", "tests/test_a.py"]) == (
        [("sh", "b tests/x.sh tests/test_a.py", ("tests/x.sh", "tests/test_a.py"))],
        [],
    )
