"""登録簿の読み直し（`registry.settled`）: 起動したラッパーがバージョンを記録するまで読み直し、期限で諦める（#4575 の決定 7）。

時計と眠りを差し替える。時計は進めるだけの偽物で、眠らない。
"""

from __future__ import annotations

from ndf.contracts import limits
from ndf.domains.relay import hub_decide, registry

VERSION = "11.0.0-dev.4"


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def _reads(*answers):
    """呼ぶたびに `answers` を順に返す読み（尽きたら最後を返す）と、呼ばれた回数。"""
    calls = []

    def read():
        calls.append(1)
        return list(answers[min(len(calls) - 1, len(answers) - 1)])

    return read, calls


R = hub_decide.Running


def _unrecorded(got):
    return any(r.version is None for r in got)


def test_4575_settled_reads_again_until_the_version_is_recorded():
    read, calls = _reads([R("t2", None)], [R("t2", VERSION)])
    clock = Clock()
    got = registry.settled(read, 5.0, clock, clock.sleep, _unrecorded)
    assert got == [R("t2", VERSION)] and len(calls) == 2


def test_4575_settled_gives_up_at_the_deadline_with_the_last_read():
    read, calls = _reads([R("t2", None)])
    clock = Clock()
    got = registry.settled(read, 0.5, clock, clock.sleep, _unrecorded)
    assert got == [R("t2", None)] and clock.now >= 0.5
    assert len(calls) == 1 + round(0.5 / limits.value(registry.VERSION_WAIT, "interval"))
