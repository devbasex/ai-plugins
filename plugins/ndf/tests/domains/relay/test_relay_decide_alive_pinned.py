"""現状固定: 動いている子の手（`switch_decide.decide` の文脈の上限・止まり・バックグラウンドの作業の組み合わせ。#6753）。

期待値は今の実装の出力を写したもの（仕様からの値ではない）。`_alive` の構造を直すときに、手が変わらないことを確かめる。
"""

from __future__ import annotations

import dataclasses
import hashlib
import itertools

import pytest

from ndf.domains.relay import switch_decide
from ndf.domains.relay.switch_decide import Background

AT = "2026-11-22T03:19:34+00:00"
BACKGROUNDS = {
    "unknown": None,
    "idle": Background(0, "stop", AT, 0),
    "watching": Background(0, "stop", AT, 1),
    "working": Background(2, "stop", AT, 1),
    "started": Background(1, "start", AT, 0),
}
BASE = switch_decide.SectionState(
    question=False, next_block=None, child_alive=True, child_exit=None, quiet_seconds=5.0, stall_seconds=100.0, context_limit=1000
)


def _state(over: bool, quiet: bool, asked: bool, stalled: bool, background: str, waited: bool, awaiting: bool, spin: bool):
    idle = 200.0 if stalled else (10.0 if quiet else 1.0)
    return dataclasses.replace(
        BASE,
        idle_seconds=idle,
        context_tokens=2000 if over else 10,
        handover_asked=asked,
        background=BACKGROUNDS[background],
        background_limit=60.0,
        background_waited=60.0 if waited else 0.0,
        awaiting_input=awaiting,
        spin=spin,
    )


CASES = [
    # (over, quiet, asked, stalled, background, waited, awaiting, spin) → (kind, busy, 理由の頭)
    ((True, True, False, False, "working", True, False, False), ("handover", None, "文脈の量 2000 が上限 1000 を超えた。")),
    ((True, True, False, False, "unknown", True, False, True), ("spin", None, "文脈の量 2000 が上限 1000 を超えた。")),
    ((True, True, False, False, "working", False, False, False), ("wait_background", None, "バックグラウンドの作業")),
    ((False, True, False, True, "started", False, False, False), ("wait_background", None, "")),
    ((True, True, False, False, "watching", True, False, False), ("handover", "zero", "文脈の量 2000 が上限 1000 を超えた")),
    ((True, True, False, False, "idle", False, False, False), ("handover", "zero", "文脈の量 2000 が上限 1000 を超えた")),
    ((False, True, False, True, "watching", False, False, False), ("wait_background", None, "監視 1 件")),
    ((False, True, False, True, "idle", False, True, False), ("active", None, "")),
    ((True, True, False, True, "unknown", False, True, False), ("restart", "none_running", "子の出力が 200 秒止まっている")),
    ((False, True, False, True, "idle", False, False, False), ("restart", "none_running", "子の出力が 200 秒止まっている")),
    ((False, True, False, True, "unknown", False, False, True), ("spin", "none_running", "子の出力が 200 秒止まっている")),
    ((True, True, False, False, "unknown", False, False, False), ("wait_background", None, "")),
    ((True, False, False, False, "idle", False, False, False), ("active", None, "")),
    ((True, True, True, False, "unknown", False, False, False), ("active", None, "")),
]


@pytest.mark.parametrize(("args", "want"), CASES)
def test_alive_step_pinned(args, want):
    step = switch_decide.decide(_state(*args))
    assert (step.kind, step.busy) == want[:2]
    assert step.reason.startswith(want[2])


def test_alive_all_combinations_pinned():
    """全ての組み合わせの手（種類・理由・送る 1 行・busy・spun）を並べた要約が、今の実装と同じ。"""
    rows = []
    for args in itertools.product(
        [True, False], [True, False], [True, False], [True, False], BACKGROUNDS, [True, False], [True, False], [True, False]
    ):
        step = switch_decide.decide(_state(*args))
        rows.append(f"{args}:{tuple(step)}")
    assert len(rows) == 640
    assert hashlib.sha256("\n".join(rows).encode()).hexdigest() == "e27ea5025624a1e9cf1bb4c7352a0de1b14ad48ba0cfd41f8b45902befebee5b"
