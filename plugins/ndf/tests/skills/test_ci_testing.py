"""CI のテストのテンプレート（tdd-cycle の assets）: シャードの割り当て・件数の突き合わせと、2 本のワークフローの構造（#5455）。"""

from __future__ import annotations

import importlib.util
import json

import pytest
from ruamel.yaml import YAML

from ndf import identity

ASSETS = identity.ROOT / "skills" / "tdd-cycle" / "assets"
WORKFLOWS = {
    form: YAML(typ="safe").load((ASSETS / "workflows" / f"ndf-ci-test-{form}.yml").read_text(encoding="utf-8"))
    for form in ("services", "compose")
}

_spec = importlib.util.spec_from_file_location("ci_test_shard", ASSETS / "ci" / "shard.py")
shard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(shard)

TESTS = {"tests/test_a.py": ["test_1[x::y]", "test_2"], "tests/test_b.py": ["test_1"], "tests/test_new.py": ["test_1"]}


@pytest.fixture
def work(tmp_path):
    lines = [f"{f}::{name}" for f, names in TESTS.items() for name in names]
    (tmp_path / "collected.txt").write_text("\n".join([*lines, "", "4 tests collected in 0.01s"]), encoding="utf-8")
    (tmp_path / "seconds.json").write_text(json.dumps({"tests/test_a.py": 9, "tests/test_b.py": 1}), encoding="utf-8")
    (tmp_path / "junit").mkdir()
    return tmp_path


def _assign(work, capsys, total: int, index: int) -> list[str]:
    args = ["assign", "--collected", str(work / "collected.txt"), "--total", str(total), "--index", str(index)]
    assert shard.main([*args, "--seconds", str(work / "seconds.json")]) == 0
    return capsys.readouterr().out.splitlines()


def _run(work, index: int, files: list[str]) -> None:
    """シャードが `files` を走らせて残す JUnit XML を書く。"""
    cases = "".join(f'<testcase file="{f}" name="t" time="0.5"/>' for f in files for _ in TESTS[f])
    (work / "junit" / f"junit-{index}.xml").write_text(f"<testsuites><testsuite>{cases}</testsuite></testsuites>", encoding="utf-8")


def _check(work) -> int:
    return shard.main(["check", "--collected", str(work / "collected.txt"), "--junit", str(work / "junit")])


def test_heavy_files_go_first_to_the_emptiest_shard() -> None:
    files = ["a", "b", "c", "d", "new"]
    owner = shard.assign_files(files, 2, {"a": 5, "b": 4, "c": 3, "d": 2})
    assert owner == {"a": 0, "b": 1, "new": 1, "c": 0, "d": 1}  # new は中央値 3.5
    assert shard.assign_files(files[::-1], 2, {"a": 5, "b": 4, "c": 3, "d": 2}) == owner


def test_without_seconds_files_are_split_evenly() -> None:
    assert shard.assign_files(["a", "b", "c", "d"], 2, {}) == {"a": 0, "b": 1, "c": 0, "d": 1}


def test_a_new_test_file_reaches_a_shard_and_the_counts_match(work, capsys) -> None:
    """表に無いファイルもちょうど 1 つのシャードに入る。持ち分の無いシャードがあっても件数は合う。"""
    parts = [_assign(work, capsys, 5, i) for i in range(5)]
    assert sorted(sum(parts, [])) == sorted(TESTS) and [] in parts
    for i, files in enumerate(parts):
        if files:
            _run(work, i, files)
    assert _check(work) == 0
    assert capsys.readouterr().out == "collected=4 ran=4 diff=0\n"


def test_a_test_file_no_shard_ran_stops_the_ci(work, capsys) -> None:
    _run(work, 0, ["tests/test_a.py", "tests/test_b.py"])
    assert _check(work) == 1
    got = capsys.readouterr()
    assert got.out == "collected=4 ran=3 diff=1\n" and got.err == "tests/test_new.py: collected=1 ran=0\n"


def test_seconds_table_is_rebuilt_from_junit_and_read_by_assign(work, capsys) -> None:
    _run(work, 0, ["tests/test_a.py"])
    _run(work, 1, ["tests/test_b.py"])
    assert shard.main(["seconds", "--junit", str(work / "junit"), "--out", str(work / "seconds.json")]) == 0
    assert shard.read_seconds(work / "seconds.json") == {"tests/test_a.py": 1.0, "tests/test_b.py": 0.5}


@pytest.mark.parametrize("broken", ["collected", "junit", "file"])
def test_unreadable_input_is_an_input_error(work, capsys, broken) -> None:
    _run(work, 0, list(TESTS))
    if broken == "collected":
        (work / "collected.txt").write_text("no tests collected\n", encoding="utf-8")
    else:
        (work / "junit" / "junit-0.xml").write_text(
            {"junit": "<testsuites>", "file": '<a><testcase name="t"/></a>'}[broken], encoding="utf-8"
        )
    assert _check(work) == 2
    assert capsys.readouterr().err.startswith("ci-test-shard: ")


def test_index_out_of_range_is_an_input_error(work) -> None:
    assert shard.main(["assign", "--collected", str(work / "collected.txt"), "--total", "2", "--index", "2"]) == 2


@pytest.mark.parametrize("form", WORKFLOWS)
def test_the_required_check_is_one_job_that_fails_unless_all_succeed(form) -> None:
    jobs = WORKFLOWS[form]["jobs"]
    gate = jobs["ci-test"]
    assert gate["name"] == "ci-test" and gate["if"] == "always()" and gate["needs"] == ["plan", "test"]
    assert 'test "$PLAN" = success && test "$TEST" = success' in gate["steps"][0]["run"]
    assert jobs["test"]["strategy"]["matrix"]["shard"] == "${{ fromJSON(needs.plan.outputs.shards) }}"


def test_two_forms_differ_only_in_how_the_database_starts() -> None:
    services, compose = (WORKFLOWS[form]["jobs"] for form in ("services", "compose"))
    assert (services["plan"], services["ci-test"]) == (compose["plan"], compose["ci-test"])
    s, c = dict(services["test"]), dict(compose["test"])
    assert {name: v["ports"] for name, v in s.pop("services").items()} == {"db": ["5432:5432"], "cache": ["6379:6379"]}
    up = [step for step in c["steps"] if "docker compose up -d --wait" in step.get("run", "")]
    assert len(up) == 1
    c["steps"] = [step for step in c["steps"] if step not in up]
    assert s == c
