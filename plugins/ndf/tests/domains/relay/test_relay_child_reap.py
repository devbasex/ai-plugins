"""子を強制終了して終わりを確かめる手順のコントラクト（#5331 の決定 1・2・7、受け入れ条件 1・2・4。#5329）。

macOS では、終わりかけの子が端末を閉じるとき、マスター側で出力が読まれるのを待って終了の途中に残る。偽の子はその形を
パイプで写す: 読み口を `fd` に持ち、書き口のデータが読み切られるまで `isalive()` が真で、`terminate(force=True)` では終わらない。
時計は呼ぶたびに少し進む偽物で、眠り（`time.sleep`）は時計を進めるだけにする。本物の時間も本物の擬似端末の子も使わない（決定 7）。
"""

from __future__ import annotations

import os
import select
import time
import types

import pytest

from ndf.contracts import limits
from ndf.domains.relay import launch_target, wrapper_stop

TICK = 0.05
ROUNDS = 100_000  # 偽の時計と偽の子を呼ぶ回数の上限。手順が回り続けたら落として抜ける


class Clock:
    """呼ぶたびに `step` 秒進む偽の時計。`sleep` は眠った秒だけ進める。"""

    def __init__(self, now: float = 100.0, step: float = 0.001):
        self.now, self.step, self.calls = now, step, 0

    def __call__(self) -> float:
        self.calls += 1
        assert self.calls <= ROUNDS, "時計を読む回数が上限を超えた: 待ちが終わらない"
        self.now += self.step
        return self.now

    def sleep(self, seconds: float) -> None:
        assert seconds >= 0, seconds  # 負の秒は本物の time.sleep で ValueError になる
        self.now += seconds


class Jumping(Clock):
    """期限までは `JUMPS` 回の読み取りで進み、期限を過ぎた後は 1 回に `TICK / 2` 秒ずつ進む偽の時計。

    パイプを毎回書き足す子では `select` がすぐ返り、`sleep` で時刻が進まない。1 回に少しずつ進む `Clock` では、期限の
    数秒を進めるだけで数千回の読み捨てになるので、期限までは大きく進め、猶予（`2 × tick` 秒）は数回に分けて進める。"""

    JUMPS = 3

    def __init__(self, deadline: float, now: float = 100.0):
        super().__init__(now, step=TICK / 2)
        self.deadline, self.jump = deadline, max(0.0, deadline - now) / self.JUMPS

    def __call__(self) -> float:
        if self.now < self.deadline:
            self.calls += 1
            self.now = min(self.now + self.jump, self.deadline)
            return self.now
        return super().__call__()


class Draining:
    """書き口のデータが読み切られるまで生き続ける偽の子（macOS で出力の排出を待つ子）。

    `refills` 回までは、読み切られるたびに書き足して生き続ける（読み捨てが続いても終わりを確かめ続けるかを縛る）。
    `refills` が None なら読み切られても書き足し続け、最後まで終わらない。`eof` なら書き口を閉じて始める（読むと EOF）。
    `ends_after` を渡せば、時計がその時刻を過ぎたら終わる（EOF の後の眠りで終わる子）。
    """

    def __init__(self, refills=0, eof=False, clock=None, ends_after=None, delay=None):
        self.fd, self._w = os.pipe()
        os.set_blocking(self._w, False)
        self.refills, self.drains, self.calls = refills, 0, 0
        self.clock, self.ends_after = clock, ends_after
        self.pid = 4242
        self.written: list[bytes] = []
        self.terminated: list[object] = []  # terminate を打った時の delayafterterminate
        if delay is not None:
            self.delayafterterminate = delay
        if eof:
            os.close(self._w)
            self._w = -1
        else:
            os.write(self._w, b"x" * 100)

    def _unread(self) -> bool:
        return bool(select.select([self.fd], [], [], 0)[0])

    def isalive(self) -> bool:
        self.calls += 1
        assert self.calls <= ROUNDS, "isalive の回数が上限を超えた: 待ちが終わらない"
        if self.ends_after is not None:
            return self.clock.now < self.ends_after
        if self._unread():
            return True
        self.drains += 1
        if self.refills is not None and self.drains > self.refills:
            return False
        os.write(self._w, b"y" * 10)
        return True

    def terminate(self, force=False):
        assert force
        self.terminated.append(getattr(self, "delayafterterminate", None))
        return False  # SIGKILL を送っても終了の途中に残る

    def write(self, data):
        self.written.append(data)

    def close(self):
        for fd in (self.fd, self._w):
            if fd >= 0:
                os.close(fd)


@pytest.fixture
def clock(monkeypatch):
    """偽の時計。眠りはこの時計を進めるだけにする（`child_reap.time.sleep` は `time.sleep` そのもの）。"""
    c = Clock()
    monkeypatch.setattr(time, "sleep", c.sleep)
    return c


@pytest.fixture
def children():
    made: list[Draining] = []

    def make(**kw) -> Draining:
        made.append(Draining(**kw))
        return made[-1]

    yield make
    for child in made:
        child.close()


def stop(clock: Clock, child, deadline=None) -> bool:
    """ラッパーの `_stop_child` を、偽の時計と `tick` だけを持つ最小の手順で呼ぶ（`_pump` などの手は持たせない）。"""
    steps = wrapper_stop.StopSteps.__new__(wrapper_stop.StopSteps)
    steps.clock, steps.s = clock, types.SimpleNamespace(tick=TICK)
    return steps._stop_child(types.SimpleNamespace(child=child), deadline)


# ---------------------------------------------------------------- 受け入れ条件 1: ラッパーの停止


@pytest.mark.parametrize("past", [False, True], ids=["deadline-ahead", "deadline-passed"])
def test_stop_child_drains_master_until_child_ends(clock, children, past):
    """読まれるまで生き続ける子を、期限の前でも期限を過ぎてからでも読み捨てて止める。読んだ分は端末へ写さない。"""
    child = children()
    deadline = clock.now - 1 if past else None
    assert stop(clock, child, deadline) is True
    assert child.drains == 1 and child.written == []


def test_grace_keeps_checking_while_output_keeps_coming(clock, children):
    """最後の確かめの猶予の間、select がすぐ返り続けても、子が終わった時点で真を返す（回数で使い切らない）。"""
    child = children(refills=3)
    assert stop(clock, child, clock.now - 1) is True
    assert child.drains == 4


@pytest.mark.parametrize("past", [False, True], ids=["deadline-ahead", "deadline-passed"])
def test_child_that_never_ends_is_reported_after_grace(monkeypatch, children, past):
    """読んでも終わらない子は偽（今と同じ）。期限を過ぎてから `2 × tick` 秒の猶予が尽きる前には返さない。

    時計は期限までを数回で進める `Jumping` で、期限を進めるための読み捨てを数回に抑える。"""
    start = 100.0
    deadline = start - 1 if past else start + limits.seconds("relay.child-exit")
    clock = Jumping(deadline, start)
    monkeypatch.setattr(time, "sleep", clock.sleep)
    child = children(refills=None)
    assert stop(clock, child, deadline) is False
    assert clock.now >= max(start, deadline) + 2 * TICK
    assert child.drains > 2 and child.written == []
    assert clock.calls <= Jumping.JUMPS + 2 * TICK / clock.step + 3  # 期限と猶予を数回の読み取りで進めた


def test_eof_then_sleep_until_child_ends(clock, children):
    """猶予の初めに EOF を読んだら、以後は眠って待ち、眠りの後に終わった子で真を返す。"""
    child = children(eof=True, clock=clock, ends_after=clock.now + TICK / 2)
    assert stop(clock, child, clock.now - 1) is True


def test_delay_after_terminate_shrinks_to_zero_past_deadline(clock, children):
    """期限を過ぎてから止めると、terminate の間の delayafterterminate は 0、呼んだ後は元の値に戻る。"""
    child = children(delay=0.1)
    assert stop(clock, child, clock.now - 1) is True
    assert child.terminated == [0.0] and child.delayafterterminate == 0.1


def test_child_ended_by_terminate_is_stopped(clock):
    """terminate で終わる子は真（今と同じ）。すでに終わった子にはシグナルを送らない。"""
    ended = types.SimpleNamespace(isalive=lambda: False, terminate=lambda force=False: pytest.fail("signal sent"))
    assert stop(clock, ended) is True
    alive = iter([True, False])
    killed = types.SimpleNamespace(isalive=lambda: next(alive), terminate=lambda force=False: True)
    assert stop(clock, killed) is True


# ---------------------------------------------------------------- 受け入れ条件 2: 起動の関所の停止


def test_gate_reaped_drains_master(monkeypatch, clock, children):
    """起動の関所の `_reaped` も同じ子を読み捨てて止める（`ChildLeft` にならない）。時計は偽物で、本物の 5 秒を待たない。"""
    monkeypatch.setattr(launch_target, "time", types.SimpleNamespace(monotonic=clock, sleep=clock.sleep))
    child = children()
    assert launch_target._reaped(child) is True
    assert child.drains == 1 and child.written == []
