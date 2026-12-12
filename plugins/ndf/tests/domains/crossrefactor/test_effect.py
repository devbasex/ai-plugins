"""#4879: 項目の効き目（対象の関数の複雑度と行数、変えたファイルの行数）の測定と、選ぶ前に当てる基準。"""

from __future__ import annotations

import pytest

from ndf.domains.crossrefactor import effect, effect_decide

FLOOR = {"complexity": 5, "length": 20}
SMALL = {"complexity": 4, "length": 19}
SOURCE = """def deco(f):
    return f


@deco
def scale(n):
    def twice(x):
        if x:
            return x * 2
        return 0
    if n:
        return twice(n)
    return 0


class Runner:
    def start(self):
        for i in range(3):
            if i:
                print(i)

    def stop(self):
        return 0


class Other:
    def start(self):
        return 1
"""


def item(**over):
    return {"path": "lib/a.py", "symbol": "scale", "title": "分ける", "technique": "extract", "effect_kinds": ["complexity"], **over}


def screened(one, before, duplicate_ok=False, rejected=(), require_kind=True):
    return effect_decide.screen(one, before, duplicate_ok, rejected, require_kind, FLOOR)


# --- effect_floor ---


def test_floor_is_the_policy_when_the_project_declares_nothing():
    assert effect_decide.effect_floor({}) == FLOOR


def test_project_replaces_only_the_declared_key():
    assert effect_decide.effect_floor({"refactor": {"effect_floor": {"length": 8}}}) == {"complexity": 5, "length": 8}


# --- screen ---


@pytest.mark.parametrize("before", [{"complexity": 5, "length": 1}, {"complexity": 1, "length": 20}, None])
def test_item_at_the_floor_or_unmeasured_is_kept(before):
    assert screened(item(), before) is None


def test_small_target_is_skipped():
    assert "複雑度 4" in screened(item(effect_kinds=["complexity", "length"]), SMALL)


@pytest.mark.parametrize("kinds", [None, [], ["naming"], "complexity", [["complexity"]]])
def test_item_without_a_known_kind_is_skipped(kinds):
    assert screened(item(effect_kinds=kinds), None) == effect_decide.NO_KIND


def test_duplication_needs_an_existing_counterpart():
    dup = item(effect_kinds=["duplication"])
    assert screened(dup, SMALL, duplicate_ok=True) is None
    assert screened(dup, {"complexity": 9, "length": 90}) == effect_decide.NO_DUPLICATE


def test_other_kinds_are_judged_when_the_counterpart_is_missing():
    both = item(effect_kinds=["duplication", "length"])
    assert screened(both, {"complexity": 1, "length": 20}) is None
    assert "複雑度 4" in screened(both, SMALL)


def test_proposals_used_as_items_are_judged_only_by_the_measured_values():
    bare = item(effect_kinds=None)
    assert screened(bare, {"complexity": 5, "length": 1}, require_kind=False) is None
    assert screened(bare, None, require_kind=False) is None
    assert "複雑度 4" in screened(bare, SMALL, require_kind=False)


@pytest.mark.parametrize("require_kind", [True, False])
def test_rejected_item_needs_an_answer(require_kind):
    past = [{"path": "lib/a.py", "symbol": "scale", "technique": "extract", "reason": "テストが落ちた"}]
    got = screened(item(), None, rejected=past, require_kind=require_kind)
    assert "テストが落ちた" in got
    assert screened(item(answers_rejection=" "), None, rejected=past, require_kind=require_kind) == got
    assert screened(item(answers_rejection="先にテストを足す"), None, rejected=past, require_kind=require_kind) is None
    assert screened(item(technique="inline"), None, rejected=past, require_kind=require_kind) is None


# --- after_of / totals ---


def test_after_is_the_largest_of_each_value():
    assert effect_decide.after_of({"complexity": 2, "length": 30}, [{"complexity": 6, "length": 9}]) == {"complexity": 6, "length": 30}


def test_after_remains_when_the_target_disappeared():
    assert effect_decide.after_of(None, [{"complexity": 3, "length": 9}]) == {"complexity": 3, "length": 9}
    assert effect_decide.after_of(None, []) is None


def test_totals_count_only_adopted_and_measured_items():
    def one(status, before, after, lines):
        return {"status": status, "effect": {"kinds": [], "before": before, "after": after, "files_lines": lines}}

    items = [
        one("adopted", {"complexity": 9, "length": 40}, {"complexity": 4, "length": 15}, {"before": 100, "after": 90}),
        one("adopted", None, {"complexity": 4, "length": 15}, {"before": 10, "after": 12}),
        one("reverted", {"complexity": 9, "length": 40}, {"complexity": 4, "length": 15}, {"before": 1, "after": 1}),
        {"status": "adopted"},
    ]
    assert effect_decide.effect_totals(items) == {
        "measured": 1,
        "before": {"complexity": 9, "length": 40, "files_lines": 110},
        "after": {"complexity": 4, "length": 15, "files_lines": 102},
    }


# --- functions / measure / exists ---


@pytest.fixture
def work(tmp_path):
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib/a.py").write_text(SOURCE, encoding="utf-8")
    return tmp_path


def test_python_functions_carry_their_class_and_outer_function(work):
    assert effect.functions(work, "lib/a.py") == {
        "deco": {"complexity": 1, "length": 2},
        "scale": {"complexity": 2, "length": 8},
        "scale.twice": {"complexity": 2, "length": 4},
        "Runner.start": {"complexity": 3, "length": 4},
        "Runner.stop": {"complexity": 1, "length": 2},
        "Other.start": {"complexity": 1, "length": 2},
    }


def test_measure_finds_the_method_of_the_named_class(work):
    assert effect.measure_symbol(work, "lib/a.py", "Other.start") == {"complexity": 1, "length": 2}
    assert effect.measure_symbol(work, "lib/a.py", "stop") == {"complexity": 1, "length": 2}


def test_class_and_unknown_names_are_unmeasured(work):
    assert effect.measure_symbol(work, "lib/a.py", "Runner") is None
    assert effect.measure_symbol(work, "lib/a.py", "Nowhere.start") is None


def test_other_languages_are_matched_by_the_last_part_of_the_name(work):
    (work / "a.cpp").write_text("int A::foo(int x) {\n  if (x) return 1;\n  return 2;\n}\n", encoding="utf-8")
    (work / "a.ts").write_text("class A {\n  foo(x: number) {\n    return x ? 1 : 2\n  }\n}\n", encoding="utf-8")
    assert effect.measure_symbol(work, "a.cpp", "A::foo") == {"complexity": 2, "length": 4}
    assert effect.measure_symbol(work, "a.ts", "A.foo") == {"complexity": 2, "length": 3}


def test_unreadable_files_are_unmeasured(work):
    (work / "run.sh").write_text("foo() {\n  echo 1\n}\n", encoding="utf-8")
    (work / "broken.py").write_text("def a(:\n", encoding="utf-8")
    (work / "latin.py").write_bytes(b"def a():\n    return '\xe9'\n")
    for path in ("run.sh", "broken.py", "latin.py", "missing.py", "lib"):
        assert effect.functions(work, path) is None
        assert effect.measure_symbol(work, path, "foo") is None


def test_duplicate_must_be_in_the_workspace(work):
    (work / "run.sh").write_text("foo() {\n  echo 1\n}\n", encoding="utf-8")
    assert effect.peer_exists(work, {"path": "lib/a.py"})
    assert effect.peer_exists(work, {"path": "lib/a.py", "symbol": "Runner"})
    assert effect.peer_exists(work, {"path": "lib/a.py", "symbol": "scale.twice"})
    assert effect.peer_exists(work, {"path": "run.sh", "symbol": "foo"})
    assert not effect.peer_exists(work, {"path": "run.sh", "symbol": "fo"})
    assert not effect.peer_exists(work, {"path": "lib/a.py", "symbol": "gone"})
    assert not effect.peer_exists(work, {"path": "lib/gone.py"})
    assert not effect.peer_exists(work / "lib", {"path": "../run.sh"})
    assert not effect.peer_exists(work / "lib", {"path": str(work / "run.sh")})


@pytest.mark.parametrize("ref", [{}, {"path": ""}, {"path": 1}, {"path": "lib/a.py", "symbol": 1}, {"path": "a\0b"}])
def test_malformed_duplicate_does_not_exist(work, ref):
    assert not effect.peer_exists(work, ref)


# --- screen_items / record_after ---


def test_items_get_the_value_before_the_change(work):
    (work / "run.sh").write_text("foo() {\n  echo 1\n}\n", encoding="utf-8")
    items = [
        item(),
        item(path="run.sh", symbol="foo"),
        item(symbol="Runner.start", effect_kinds=["duplication"], duplicate_of={"path": "lib/a.py", "symbol": "Other.start"}),
        item(symbol="Runner.stop", effect_kinds=["duplication"], duplicate_of="lib/a.py"),
    ]
    kept, skipped = effect.screen_items(work, items, [], True, FLOOR)
    assert [(i["symbol"], i["effect"]) for i in kept] == [
        ("foo", {"kinds": ["complexity"], "before": None}),
        ("Runner.start", {"kinds": ["duplication"], "before": {"complexity": 3, "length": 4}}),
    ]
    assert [i["symbol"] for i in skipped] == ["scale", "Runner.stop"]
    assert "複雑度 2" in skipped[0]["reason"]
    assert skipped[1]["reason"] == effect_decide.NO_DUPLICATE


BEFORE = "def big(n):\n    if n:\n        if n > 1:\n            return 2\n        return 1\n    return 0\n"


def record(gitwork, base, after):
    start = gitwork.make(base)
    gitwork.commit({k: v for k, v in after.items() if v is not None})
    for path in (k for k, v in after.items() if v is None):
        gitwork.git("rm", "-q", path)
        gitwork.git("commit", "-q", "-m", "remove")
    one = item(path="lib/b.py", symbol="big", start=start, effect={"kinds": ["complexity"], "before": {"complexity": 3, "length": 6}})
    effect.record_after(gitwork.work, one)
    return one["effect"]


def test_after_includes_the_extracted_function_but_not_the_added_tests(gitwork):
    after = (
        "def big(n):\n    return part(n) if n else 0\n\n\ndef part(n):\n    if n > 1:\n        return 2\n    return 1\n\n\n"
        "def untouched():\n    return 1\n"
    )
    long_test = "def test_big():\n" + "    assert 1\n" * 50
    got = record(gitwork, {"lib/b.py": BEFORE}, {"lib/b.py": after, "tests/test_b.py": long_test})
    assert got["kinds"] == ["complexity"]
    assert got["before"] == {"complexity": 3, "length": 6}
    assert got["after"] == {"complexity": 2, "length": 4}
    assert got["files_lines"] == {"before": 6, "after": 12}


def test_renamed_target_is_measured_as_an_added_function(gitwork):
    moved = {"lib/b.py": None, "lib/日本.py": BEFORE.replace("big", "other")}
    got = record(gitwork, {"lib/b.py": BEFORE, "lib/keep.py": "x = 1\n"}, moved)
    assert got["after"] == {"complexity": 3, "length": 6}
    assert got["files_lines"] == {"before": 6, "after": 6}


def test_moved_target_is_measured_but_moved_neighbours_are_not(gitwork):
    neighbour = "def wide():\n" + "    print(1)\n" * 30
    got = record(gitwork, {"lib/b.py": BEFORE + neighbour, "lib/keep.py": "x = 1\n"}, {"lib/b.py": None, "lib/c.py": BEFORE + neighbour})
    assert got["after"] == {"complexity": 3, "length": 6}


def test_only_added_tests_leave_the_lines_at_zero(gitwork):
    got = record(gitwork, {"lib/b.py": BEFORE}, {"tests/test_b.py": "def test_big():\n    assert 1\n"})
    assert got["after"] == {"complexity": 3, "length": 6}
    assert got["files_lines"] == {"before": 0, "after": 0}


def test_existing_functions_of_changed_files_are_not_counted_as_added(gitwork):
    files = {"lib/b.py": BEFORE, "lib/c.py": BEFORE.replace("big", "large")}
    got = record(gitwork, files, {"lib/b.py": "def big(n):\n    return 1\n", "lib/c.py": files["lib/c.py"] + "x = 1\n"})
    assert got["after"] == {"complexity": 1, "length": 2}


def test_unmeasured_language_still_records_the_lines(gitwork):
    start = gitwork.make({"run.sh": "foo() {\n  echo 1\n}\n"})
    gitwork.commit({"run.sh": "foo() { echo 1; }\n"})
    one = item(path="run.sh", symbol="foo", start=start, effect={"kinds": ["length"], "before": None})
    effect.record_after(gitwork.work, one)
    assert one["effect"] == {"kinds": ["length"], "before": None, "after": None, "files_lines": {"before": 3, "after": 1}}


def test_change_to_a_test_file_itself_is_measured(gitwork):
    start = gitwork.make({"tests/test_b.py": BEFORE})
    gitwork.commit({"tests/test_b.py": "def big(n):\n    return 1\n"})
    one = item(path="tests/test_b.py", symbol="big", start=start, effect={"kinds": ["length"], "before": None})
    effect.record_after(gitwork.work, one)
    assert one["effect"]["after"] == {"complexity": 1, "length": 2}
    assert one["effect"]["files_lines"] == {"before": 6, "after": 2}
