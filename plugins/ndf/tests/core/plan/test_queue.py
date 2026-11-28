"""キューの判断（queue_decide）: 前提・再開の前置き・触るファイルの重なり・同時に流す組（RF5a・N2b）。"""

from __future__ import annotations

import pytest

from ndf.core.plan import queue_decide
from ndf.core.plan.queue_decide import Queued, blocked_reason, contains, overlaps, resume_prelude, waves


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


# --- 同じステップの停止の回数（#2468） ---


def test_next_stop_counts_up_on_the_same_step_and_restarts_on_another():
    first = queue_decide.next_stop(None, "stopped", "check_failed", "build")
    assert first == {"step": "build", "count": 1}
    second = queue_decide.next_stop(first, "stopped", "check_failed", "build")
    assert second == {"step": "build", "count": 2}
    assert queue_decide.next_stop(second, "stopped", "check_failed", "test") == {"step": "test", "count": 1}


def test_next_stop_clears_on_ok():
    assert queue_decide.next_stop({"step": "build", "count": 1}, "ok", None, None) is None


@pytest.mark.parametrize(
    ("status", "kind", "step"),
    [
        ("gate", None, "build"),
        (None, None, None),
        ("stopped", "check_failed", None),
        ("stopped", "repeated_stop", "build"),
        ("stopped", "precondition", None),
    ],
)
def test_next_stop_keeps_the_previous_for_non_stops(status, kind, step):
    previous = {"step": "build", "count": 1}
    assert queue_decide.next_stop(previous, status, kind, step) == previous
    assert queue_decide.next_stop(None, status, kind, step) is None


def test_next_stop_counts_a_precondition_stop_of_a_launched_step():
    """起動したステップが返す precondition（例: PR のマージ可否を取れない conflict-check）は数える。"""
    previous = {"step": "conflict-check", "count": 1}
    assert queue_decide.next_stop(previous, "stopped", "precondition", "conflict-check") == {"step": "conflict-check", "count": 2}


def test_next_stop_does_not_count_the_same_run_twice():
    """子が終わった回の停止の結果を返し直しても、同じ回（run）は 1 回しか数えない。"""
    first = queue_decide.next_stop(None, "stopped", "check_failed", "build", "r0")
    assert first == {"step": "build", "count": 1, "run": "r0"}
    assert queue_decide.next_stop(first, "stopped", "check_failed", "build", "r0") == first
    assert queue_decide.next_stop(first, "stopped", "check_failed", "build", "r1") == {"step": "build", "count": 2, "run": "r1"}


def test_refused_repeat_returns_the_step_at_the_limit():
    assert queue_decide.refused_repeat({"stop": {"step": "build", "count": 2}}, 2) == "build"
    assert queue_decide.refused_repeat({"stop": {"step": "build", "count": 1}}, 2) is None
    assert queue_decide.refused_repeat({"status": "stopped"}, 2) is None
