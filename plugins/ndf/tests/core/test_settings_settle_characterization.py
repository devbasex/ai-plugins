"""`settle` の重ね方ごとの今の出力（#6762 の現状固定テスト。構造を変える前の振る舞いを記録する）。"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from ndf.core import settings as st


def _with(merge: str, schema: dict[str, Any] | None = None) -> st.Definition:
    found = st.definition("worktree.disk.free_floor_gib")
    found = replace(found, rules=replace(found.rules, merge=merge, default_from=None))
    return replace(found, schema={**found.schema, "default": 10, **(schema or {})})


def _shape(got: st.Resolved) -> tuple[Any, ...]:
    return (got.value, got.scope, got.path, [(u.written.scope, u.written.value, u.reason) for u in got.unused], got.merged)


W = [st.Written("user", 5, "u.json"), st.Written("pc", 20, "pc.json"), st.Written("repo", 10, "r.json")]


@pytest.mark.parametrize(
    ("merge", "expected"),
    [
        ("override", (10, "repo", "r.json", [("pc", 20, "overridden"), ("user", 5, "overridden"), ("default", 10, "overridden")], ())),
        ("pc_first", (20, "pc", "pc.json", [("repo", 10, "overridden"), ("user", 5, "overridden"), ("default", 10, "overridden")], ())),
        ("min", (5, "user", "u.json", [("repo", 10, "larger"), ("pc", 20, "larger"), ("default", 10, "overridden")], ())),
        ("max", (20, "pc", "pc.json", [("repo", 10, "smaller"), ("user", 5, "smaller"), ("default", 10, "overridden")], ())),
    ],
)
def test_settle_picks_one_written_value_by_the_merge_rule(merge: str, expected: tuple[Any, ...]):
    assert _shape(st.settle(_with(merge), W)) == expected


def test_settle_without_written_values_uses_the_default():
    assert _shape(st.settle(_with("min"), [])) == (10, "default", None, [], ())


def test_settle_without_a_default_lists_no_default_as_unused():
    found = replace(_with("override"), schema={k: v for k, v in _with("override").schema.items() if k != "default"})
    assert _shape(st.settle(found, [])) == (None, "default", None, [], ())
    assert _shape(st.settle(found, W[:1])) == (5, "user", "u.json", [], ())


def test_settle_min_with_an_enum_compares_by_the_order_of_the_choices():
    found = _with("min", {"enum": ["c", "b", "a"]})
    got = st.settle(found, [st.Written("pc", "a", "p"), st.Written("repo", "b", "r")])
    assert _shape(got) == ("b", "repo", "r", [("pc", "a", "larger"), ("default", 10, "overridden")], ())


def test_settle_pc_first_without_a_pc_value_takes_the_last_one():
    got = st.settle(_with("pc_first"), [st.Written("user", 1, "u"), st.Written("repo", 2, "r")])
    assert _shape(got) == (2, "repo", "r", [("user", 1, "overridden"), ("default", 10, "overridden")], ())


def test_settle_deep_merges_and_lists_the_scopes_only_when_more_than_one():
    found = _with("deep")
    one = st.settle(found, [st.Written("repo", {"a": 1}, "r")])
    assert _shape(one) == ({"a": 1}, "repo", "r", [("default", 10, "overridden")], ())
    two = st.settle(found, [st.Written("repo", {"a": {"x": 1}, "b": 2}, "r"), st.Written("local", {"a": {"y": 2}}, "l")])
    assert _shape(two) == ({"a": {"x": 1, "y": 2}, "b": 2}, "local", "l", [("default", 10, "overridden")], ("repo", "local"))
