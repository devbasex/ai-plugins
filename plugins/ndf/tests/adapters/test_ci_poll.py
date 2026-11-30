"""間隔を伸ばす待ちのループ（`ndf.adapters.ci.poll`。#4795）。偽の時計で進め、本物の時間を待たない。"""

from __future__ import annotations

from ndf.adapters import ci
from ndf.contracts import limits


class Clock:
    def __init__(self) -> None:
        self.now, self.slept = 0.0, []

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def test_poll_stretches_the_interval_while_the_value_stays_the_same() -> None:
    policy = limits.policy("test-triage.check-wait")
    clock = Clock()
    value, done = ci.poll(lambda: "same", lambda _v: False, 10_000.0, lambda: clock.now, clock.sleep)
    assert (value, done) == ("same", False)
    assert clock.slept[0] == policy.interval and clock.slept[1] > clock.slept[0]
    assert max(clock.slept) <= float(policy.max_interval)


def test_poll_reads_once_more_at_the_deadline_and_stops_when_settled() -> None:
    clock = Clock()
    reads: list[float] = []

    def read() -> float:
        reads.append(clock.now)
        return clock.now

    _, done = ci.poll(read, lambda _v: False, 25.0, lambda: clock.now, clock.sleep)
    assert not done and reads[-1] == 25.0 and sum(clock.slept) == 25.0
    clock = Clock()
    value, done = ci.poll(lambda: clock.now, lambda v: v >= 10, 1_000.0, lambda: clock.now, clock.sleep)
    assert done and value >= 10
