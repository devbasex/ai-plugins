"""キューの判断（queue_decide）: 前提・再開の前置き・触るファイルの重なり・同時に流す組（RF5a・N2b）。"""

from __future__ import annotations

import pytest

from ndf.core.plan.queue_decide import Queued, blocked_reason, contains, overlaps, resume_prelude, split_symbol, waves


def test_blocked_reason_is_none_when_every_dep_is_ok():
    assert blocked_reason("b", ["a"], ["a", "b"], {"a": "ok"}) is None


@pytest.mark.parametrize(
    ("queued", "results", "expected"),
    [
        (["b", "a"], {}, "前提のプラン a の結果が無い（後ろにある）"),
        (["b"], {}, "前提のプラン a が見つからない"),
        (["a", "b"], {"a": "gate"}, "前提のプランが完了でない: a（gate）"),
    ],
)
def test_blocked_reason_names_the_dep(queued, results, expected):
    assert blocked_reason("b", ["a"], queued, results) == expected


def test_resume_prelude_keeps_the_always_steps_before_the_start():
    order = ["deep-due", "base-sync", "impl", "retro"]
    assert resume_prelude(order, "retro") == ("deep-due", "base-sync")
    assert resume_prelude(order, "base-sync") == ("deep-due",)
    assert resume_prelude(order, "deep-due") == ()


def test_resume_prelude_runs_the_guard_before_any_later_start():
    # #3702 の決定 12: 打ち直しで途中のステップから流すときも、実装のプランの確かめは毎回通す
    assert resume_prelude(["guard", "work", "ci"], "ci") == ("guard",)
    assert resume_prelude(["guard", "work", "ci"], "guard") == ()


def test_resume_prelude_refuses_an_unknown_start():
    with pytest.raises(ValueError):
        resume_prelude(["a"], "b")


def test_a_plan_without_touches_overlaps_every_plan():
    """触るファイルの設定の無いプランは、同時に流す別のプランと重なるものとして直列にする（#2165）。"""
    assert overlaps(None, ["x.py"])
    assert overlaps(["x.py"], None)
    assert waves([Queued("a", None), Queued("b", ("y.py",))]) == [["a"], ["b"]]


@pytest.mark.parametrize(
    ("a", "b", "hit"),
    [
        ("src/a.py", "./src/a.py", True),
        ("src/", "src/a.py", False),
        ("src/a.py", "src/", False),
        ("src/", "src/", False),
        ("src/a.py", "src/ab.py", False),
    ],
)
def test_contains_matches_the_same_file_only(a, b, hit):
    """重なるのは同じファイルの設定どうしだけで、ディレクトリの設定は数えない（#1811）。"""
    assert contains(a, b) is hit


def test_a_test_directory_does_not_serialize_plans_touching_other_files():
    """#1811 の再現の手順の 3 つの組: ディレクトリの設定では直列にせず、同じファイルの設定だけ直列にする。"""
    a = Queued("a", ("plugins/x/tests/", "a.py"))
    assert waves([a, Queued("b", ("plugins/x/tests/test_b.py", "b.py"))]) == [["a", "b"]]
    assert waves([a, Queued("b", ("plugins/x/tests/", "b.py"))]) == [["a", "b"]]
    assert waves([Queued("a", ("lib/x.py", "lib/")), Queued("b", ("lib/x.py",))]) == [["a"], ["b"]]


def test_waves_put_disjoint_plans_together_and_respect_needs():
    items = [
        Queued("a", ("src/a.py",)),
        Queued("b", ("src/b.py",)),
        Queued("c", ("src/a.py",)),
        Queued("d", ("docs/d.md",), needs=("b",)),
    ]
    assert waves(items) == [["a", "b"], ["c", "d"]]


@pytest.mark.parametrize(
    "a,b,expected",
    [
        ("a.py::f", "a.py::g", False),
        ("a.py::f", "a.py::f", True),
        ("a.py::C", "a.py::C.m", True),
        ("a.py::C.m", "a.py::C", True),
        ("a.py::C", "a.py::Cx", False),
        ("a.py", "a.py::f", True),
        ("a.py::", "a.py::f", True),
        ("./src/a.py::f", "src/a.py::f", True),
        ("a.py::f", "b.py::f", False),
        ("tests/", "tests/::f", False),
    ],
)
def test_values_with_names_overlap_only_when_the_names_cross(a, b, expected):
    assert contains(a, b) is expected
    assert contains(b, a) is expected


def test_split_symbol_cuts_at_the_first_separator():
    assert split_symbol("a.py::C.m") == ("a.py", "C.m")
    assert split_symbol("a.py::") == ("a.py", None)
    assert split_symbol("a.py") == ("a.py", None)


def test_two_plans_changing_separate_functions_of_one_file_share_a_wave():
    items = [Queued("a", ("m.py::f",)), Queued("b", ("m.py::g",)), Queued("c", ("m.py",))]
    assert waves(items) == [["a", "b"], ["c"]]
