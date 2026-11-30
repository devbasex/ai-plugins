"""起動のキーの形（`next:` / `cancel:` / `goal:` / `recover:`）と、それを読む `_of_work`・`_observe` の振る舞いを固定する（I-002）。"""

from __future__ import annotations

import pytest

from ndf.progress.plan import run_decide
from ndf.progress.plan.run_decide import Launch, LaunchTry, Observe, Policy, RunState


@pytest.mark.parametrize(
    ("act", "key"),
    [
        (Launch("a", "r1"), "a/r1"),
        (Launch("a", "r1", halt=True), "halt:a/r1"),
        (Launch("a", "r1", cancel="s1"), "cancel:s1"),
        (Launch("a", "r1", resume="s1", seq=7), "next:s1:7"),
        (Launch("a", "r1", resume="s1"), "next:s1:0"),
        (Launch("a", "r1", goal="s1"), "goal:s1"),
        # 再開の指示による起動し直しは、goal を持つときだけ recover: になり、ほかは指示の無い起動と同じキー
        (Launch("a", "r1", goal="s1", recovery=True), "recover:s1"),
        (Launch("a", "r1", cancel="s1", recovery=True), "cancel:s1"),
        (Launch("a", "r1", resume="s1", seq=3, recovery=True), "next:s1:3"),
        (Launch("a", "r1", recovery=True), "a/r1"),
    ],
)
def test_launch_key_shapes(act: Launch, key: str) -> None:
    assert act.key == key


@pytest.mark.parametrize(
    ("act", "key"),
    [
        # 優先は halt → goal → cancel → resume の順
        (Launch("a", "r1", halt=True, goal="s1", cancel="s2", resume="s3", seq=1), "halt:a/r1"),
        (Launch("a", "r1", goal="s1", cancel="s2", resume="s3", seq=1), "goal:s1"),
        (Launch("a", "r1", goal="s1", cancel="s2", recovery=True), "recover:s1"),
        (Launch("a", "r1", cancel="s2", resume="s3", seq=1), "cancel:s2"),
    ],
)
def test_launch_key_precedence(act: Launch, key: str) -> None:
    assert act.key == key


def test_prefix_constants() -> None:
    assert (run_decide.NEXT_PREFIX, run_decide.CANCEL_PREFIX, run_decide.GOAL_PREFIX, run_decide.RECOVER_PREFIX) == (
        "next:",
        "cancel:",
        "goal:",
        "recover:",
    )
    assert run_decide.CONTINUE_PREFIXES == ("next:", "goal:", "recover:")


@pytest.mark.parametrize("key", ["next:s1:0", "next:s1:12", "cancel:s1", "goal:s1", "recover:s1"])
def test_of_work_matches_continuation_keys_of_the_sprint(key: str) -> None:
    assert run_decide._of_work(key, "s1")


@pytest.mark.parametrize(
    "key",
    [
        "a/r1",
        "halt:a/r1",
        "next:s10:1",
        "next:s1",
        "cancel:s10",
        "goal:s10",
        "recover:s10",
        "goal:s2",
        "stall:a/r1:ended",
        "cancel:s1:1",
    ],
)
def test_of_work_rejects_other_keys(key: str) -> None:
    assert not run_decide._of_work(key, "s1")


def test_of_work_agrees_with_launch_key_for_every_continuation() -> None:
    for act in (
        Launch("a", "r1", cancel="s1"),
        Launch("a", "r1", resume="s1", seq=4),
        Launch("a", "r1", goal="s1"),
        Launch("a", "r1", goal="s1", recovery=True),
        Launch("a", "r1", cancel="s1", recovery=True),
    ):
        assert run_decide._of_work(act.key, "s1")
        assert not run_decide._of_work(act.key, "s2")


def _tries(*keys_ok: tuple[str, bool]) -> tuple[LaunchTry, ...]:
    return tuple(LaunchTry("a", "r1", k, ok, "") for k, ok in keys_ok)


def test_observe_lists_goal_sprints_that_used_up_their_relaunches() -> None:
    policy = Policy(poll=0, attempts=2)
    history = _tries(("goal:s1", True), ("goal:s1", True), ("goal:s2", True), ("goal:s3", False), ("goal:s3", False))
    act = run_decide._observe(RunState(history=history, handled=("w1:1",)), policy)
    assert act == Observe(spent=("s1",), settled=("w1:1",))


def test_observe_keeps_history_order_and_ignores_non_goal_keys() -> None:
    policy = Policy(poll=0, attempts=1)
    history = _tries(
        ("goal:s2", True),
        ("recover:s9", True),
        ("next:s8:1", True),
        ("cancel:s7", True),
        ("a/r1", True),
        ("goal:s1", True),
        ("goal:s2", True),
    )
    assert run_decide._observe(RunState(history=history), policy) == Observe(spent=("s2", "s1"), settled=())


def test_observe_counts_a_failed_goal_key_as_spent() -> None:
    policy = Policy(poll=0, attempts=5)
    state = RunState(history=_tries(("goal:s1", False)), failed=("goal:s1",))
    assert run_decide._observe(state, policy).spent == ("s1",)


def test_observe_does_not_count_recover_tries_against_goal() -> None:
    policy = Policy(poll=0, attempts=1)
    state = RunState(history=_tries(("recover:s1", True), ("recover:s1", True)), failed=("recover:s1",))
    assert run_decide._observe(state, policy) == Observe()
