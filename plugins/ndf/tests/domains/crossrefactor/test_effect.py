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
    assert effect_decide.totals(items) == {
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
    assert effect.measure(work, "lib/a.py", "Other.start") == {"complexity": 1, "length": 2}
    assert effect.measure(work, "lib/a.py", "stop") == {"complexity": 1, "length": 2}


def test_class_and_unknown_names_are_unmeasured(work):
    assert effect.measure(work, "lib/a.py", "Runner") is None
    assert effect.measure(work, "lib/a.py", "Nowhere.start") is None


def test_other_languages_are_matched_by_the_last_part_of_the_name(work):
    (work / "a.cpp").write_text("int A::foo(int x) {\n  if (x) return 1;\n  return 2;\n}\n", encoding="utf-8")
    (work / "a.ts").write_text("class A {\n  foo(x: number) {\n    return x ? 1 : 2\n  }\n}\n", encoding="utf-8")
    assert effect.measure(work, "a.cpp", "A::foo") == {"complexity": 2, "length": 4}
    assert effect.measure(work, "a.ts", "A.foo") == {"complexity": 2, "length": 3}


def test_unreadable_files_are_unmeasured(work):
    (work / "run.sh").write_text("foo() {\n  echo 1\n}\n", encoding="utf-8")
    (work / "broken.py").write_text("def a(:\n", encoding="utf-8")
    (work / "latin.py").write_bytes(b"def a():\n    return '\xe9'\n")
    for path in ("run.sh", "broken.py", "latin.py", "missing.py", "lib"):
        assert effect.functions(work, path) is None
        assert effect.measure(work, path, "foo") is None


def test_duplicate_must_be_in_the_workspace(work):
    (work / "run.sh").write_text("foo() {\n  echo 1\n}\n", encoding="utf-8")
    assert effect.exists(work, {"path": "lib/a.py"})
    assert effect.exists(work, {"path": "lib/a.py", "symbol": "Runner"})
    assert effect.exists(work, {"path": "lib/a.py", "symbol": "scale.twice"})
    assert effect.exists(work, {"path": "run.sh"})
    assert not effect.exists(work, {"path": "lib/a.py", "symbol": "gone"})
    assert not effect.exists(work, {"path": "lib/gone.py"})
    assert not effect.exists(work / "lib", {"path": "../run.sh"})
    assert not effect.exists(work / "lib", {"path": str(work / "run.sh")})


def test_counterpart_in_other_languages_must_be_declared(work):
    (work / "a.ts").write_text("// gone\nclass A {\n  foo(x: number) {\n    return called(x)\n  }\n}\n", encoding="utf-8")
    (work / "run.sh").write_text("foo() {\n  echo 1\n}\n", encoding="utf-8")
    (work / "a.cpp").write_text("int A::foo(int x) {\n  return x;\n}\n", encoding="utf-8")
    assert effect.exists(work, {"path": "a.ts", "symbol": "foo"})
    assert effect.exists(work, {"path": "a.cpp", "symbol": "A.foo"})
    assert not effect.exists(work, {"path": "a.cpp", "symbol": "B.foo"})
    assert not effect.exists(work, {"path": "a.ts", "symbol": "A.foo"})  # 所有するクラスを読めない
    assert not effect.exists(work, {"path": "a.ts", "symbol": "gone"})
    assert not effect.exists(work, {"path": "a.ts", "symbol": "called"})
    assert not effect.exists(work, {"path": "run.sh", "symbol": "foo"})


@pytest.mark.parametrize("ref", [{}, {"path": ""}, {"path": 1}, {"path": "lib/a.py", "symbol": 1}, {"path": "a\0b"}])
def test_malformed_duplicate_does_not_exist(work, ref):
    assert not effect.exists(work, ref)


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


@pytest.fixture
def record(tmp_path, monkeypatch):
    """`before` から `after`（None は消したファイル）への変更を測る。前後の中身は Git アダプターの応答を差し替えて渡す。"""

    def run(before, after, **over):
        texts = {
            f"{side}:{path}": text.encode() for side, files in (("old", before), ("new", after)) for path, text in files.items() if text
        }
        monkeypatch.setattr(effect.Git, "blobs", lambda self, *ids: [texts[i] for i in ids])
        monkeypatch.setattr(
            effect.Git,
            "tree_entries",
            lambda self, commit, path: [("100644", "blob", f"old:{path}", path)] if path in before else [],
        )
        changes = [
            ("D" if text is None else "M" if path in before else "A", path, ("100644", f"old:{path}"), ("100644", f"new:{path}"))
            for path, text in after.items()
        ]
        one = item(**{"path": "lib/b.py", "symbol": "big", "effect": {"kinds": ["length"], "before": None}, **over})
        effect.record_after(tmp_path, one, changes, "head")
        return one["effect"]

    return run


SHORT = "def big(n):\n    return 1\n"
LONG_TEST = "def test_big():\n" + "    assert 1\n" * 50


def test_values_come_from_the_start_and_the_head_of_the_item(gitwork):
    """実際の Git で、改行を含むパス・改名・足したテストを 1 回で確かめる。"""
    start = gitwork.make({"lib/a\nb.py": "x = 1\n", "lib/b.py": BEFORE})
    (gitwork.work / "lib/b.py").unlink()
    head = gitwork.commit({"lib/a\nb.py": "x = 1\ny = 2\n", "lib/日本.py": BEFORE, "tests/test_b.py": LONG_TEST})
    one = item(path="lib/b.py", symbol="big", effect={"kinds": ["length"], "before": {"complexity": 9, "length": 90}})
    gitwork.write({"lib/日本.py": "x = 1\n" * 90})  # 検証の後の未コミットの編集は測らない
    effect.record_after(gitwork.work, one, effect.Git(gitwork.work).raw_diff(start, head), head)
    value = {"complexity": 3, "length": 6}
    assert one["effect"] == {"kinds": ["length"], "before": value, "after": value, "files_lines": {"before": 7, "after": 8}}


def test_after_includes_the_extracted_function_but_not_the_added_tests(record):
    after = (
        "def big(n):\n    return part(n) if n else 0\n\n\ndef part(n):\n    if n > 1:\n        return 2\n    return 1\n\n\n"
        "def untouched():\n    return 1\n"
    )
    got = record({"lib/b.py": BEFORE}, {"lib/b.py": after, "tests/test_b.py": LONG_TEST})
    assert got["after"] == {"complexity": 2, "length": 4}
    assert got["files_lines"] == {"before": 6, "after": 12}


def test_planned_value_is_replaced_by_the_value_at_the_start(record):
    planned = {"kinds": ["length"], "before": {"complexity": 30, "length": 300}}
    assert record({"lib/b.py": BEFORE}, {"lib/b.py": SHORT}, effect=planned)["before"] == {"complexity": 3, "length": 6}
    assert record({"lib/b.py": BEFORE}, {}, effect=planned)["before"] == {"complexity": 3, "length": 6}


def test_moved_target_is_measured_but_moved_neighbours_are_not(record):
    neighbour = "def wide():\n" + "    print(1)\n" * 30
    assert record({"lib/b.py": BEFORE + neighbour}, {"lib/b.py": None, "lib/c.py": BEFORE + neighbour})["after"] == {
        "complexity": 3,
        "length": 6,
    }


def test_new_function_is_counted_while_its_namesake_stays(record):
    wide = "def wide():\n" + "    print(1)\n" * 30
    before = {"lib/b.py": BEFORE, "lib/c.py": "def wide():\n    return 1\n"}
    got = record(before, {"lib/b.py": SHORT + wide, "lib/c.py": before["lib/c.py"] + "x = 1\n"})
    assert got["after"] == {"complexity": 1, "length": 31}


def test_one_lost_definition_excuses_only_one_added_function(record):
    small, wide = "def part():\n    return 1\n", "def part():\n" + "    print(1)\n" * 30
    got = record({"lib/b.py": BEFORE, "lib/c.py": small}, {"lib/b.py": SHORT + wide, "lib/c.py": None, "lib/d.py": small})
    assert got["after"] == {"complexity": 1, "length": 31}


def test_namesake_with_another_body_is_not_a_move(record):
    small, wide = "def part():\n    return 1\n", "def part():\n" + "    print(1)\n" * 30
    got = record({"lib/b.py": BEFORE, "lib/c.py": small}, {"lib/b.py": SHORT + wide, "lib/c.py": None})
    assert got["after"] == {"complexity": 1, "length": 31}


TS_OLD = 'describe("g", () => {\n  it("a", () => {\n    const x = run(1)\n    expect(x).toBe(1)\n  })\n})\n'
TS_NEW = """describe("g", () => {
  it("a", () => {
    expect(run(1)).toBe(1)
  })
  test.each([[1, 2]])("b (", (n) => {
    expect(other(n)).toBe(`)`) // )
  })
  it("c", () => expect(last()).toBe(3))
})
"""


@pytest.mark.parametrize("target", ["lib/b.py", "tests/b.test.ts"])
def test_callbacks_added_to_an_existing_test_file_do_not_count(record, target):
    files = {"lib/b.py": BEFORE, "tests/b.test.ts": TS_OLD}
    got = record(files, {"lib/b.py": SHORT, "tests/b.test.ts": TS_NEW}, path=target)
    assert got["files_lines"] == {"before": 12, "after": 7}


def test_tests_added_to_the_target_file_do_not_count_but_renamed_ones_do(record):
    old = {"tests/test_b.py": BEFORE + "def test_a():\n    x = big(1)\n    assert x\n"}
    new = {"tests/test_b.py": SHORT + "def test_one():\n    x = big(1)\n    assert x\ndef test_two():\n    assert big(2) == 2\n"}
    assert record(old, new, path="tests/test_b.py")["files_lines"] == {"before": 9, "after": 5}


def test_helper_extracted_in_a_test_file_is_measured(record):
    old = "def test_a():\n    assert 1\n"
    helper = "def build(n):\n    if n:\n        return 1\n    return 0\n"
    got = record({"lib/b.py": BEFORE, "tests/test_b.py": old}, {"lib/b.py": SHORT, "tests/test_b.py": helper + old})
    assert got["after"] == {"complexity": 2, "length": 4}


def test_existing_tests_count_but_tests_added_to_them_do_not(record):
    old_test = "def test_a():\n    x = 1\n    assert x\n"
    new_test = "def test_a():\n    assert 1\n\n\n@deco(\n    1,\n)\ndef test_new():\n    assert 1\n"
    got = record({"lib/b.py": BEFORE, "tests/test_b.py": old_test}, {"lib/b.py": SHORT, "tests/test_b.py": new_test})
    assert got["files_lines"] == {"before": 9, "after": 6}


def test_split_or_renamed_tests_are_not_added_tests(record):
    tests = {"tests/test_b.py": "def test_a():\n    assert 1\n" + LONG_TEST}
    split = {"tests/test_b.py": "def test_a():\n    assert 1\n", "tests/test_c.py": LONG_TEST}
    assert record(tests, split)["files_lines"] == {"before": 53, "after": 53}
    assert record({"tests/b.test.js": "it(1)\n"}, {"tests/b.test.js": None, "tests/c.test.js": "it(1)\n"})["files_lines"] == {
        "before": 1,
        "after": 1,
    }


def test_test_target_is_measured_without_other_added_tests(record):
    after = {"tests/test_b.py": SHORT, "tests/helpers.py": "def part():\n    return 1\n", "tests/test_new.py": LONG_TEST}
    got = record({"tests/test_b.py": BEFORE}, after, path="tests/test_b.py")
    assert got["after"] == {"complexity": 1, "length": 2}
    assert got["files_lines"] == {"before": 6, "after": 4}


def test_unmeasured_language_still_records_the_lines(record):
    got = record({"run.sh": "foo() {\n  echo 1\n}\n"}, {"run.sh": "foo() { echo 1; }\n"}, path="run.sh", symbol="foo")
    assert got == {"kinds": ["length"], "before": None, "after": None, "files_lines": {"before": 3, "after": 1}}
