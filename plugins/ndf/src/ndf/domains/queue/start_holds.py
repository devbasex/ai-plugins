"""計画が新しい Issue と課題発見を始めない、このマシンの理由: ディスクの空きの不足（#6751）と、手元の検査の待ち（#8212）。

休みの読み直しのたびに確かめ、理由を計画のリポジトリの項目（`disk`・`checks_busy`）に残す。流している `ndf run` と続きは止めない。
検査の待ちは、今まさに待っている検査のうち、いちばん長い待ちで数える。流れている仕事を終わらせる方が、待ちは早く減る。
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.domains.queue.shape import CHECKS_BUSY, DISK
from ndf.testing import check_waits, slots
from ndf.testing import limits as test_limits


def checks_busy(main: str) -> Optional[str]:
    """検査の待ちが設定の長さ（`resources.checks.hold_starts_seconds`）を超えて続いていれば理由、超えていなければ None。"""
    waited = check_waits.longest_wait_seconds(slots.slots_location())
    limit = test_limits.load_hold_starts_seconds(Path(main))
    if waited <= limit:
        return None
    return f"検査の待ちが {int(waited // 60)} 分続いていて、上限の {limit} 秒を超えたので、新しい Issue と課題発見を始めない。"


def hold_reasons(world: Any, main: str, entry: Mapping[str, Any]) -> dict[str, Optional[str]]:
    """始めない理由を、計画の項目ごとに返す（無ければ None）。`entry` は前の周の項目で、始めなくなったときだけ標準エラーで知らせる。"""
    return {**_disk(world, main, entry), **_checks_busy(world, main, entry)}


def _disk(world: Any, main: str, entry: Mapping[str, Any]) -> dict[str, Optional[str]]:
    """空きの不足の理由。確かめられなければ空（計画の値を変えない）。"""
    try:
        low = world.disk_low(main)
    except Exception as exc:  # noqa: BLE001 ファイル: 空きの設定を読めなくても計画は止めず、次の読み直しで確かめ直す
        print(f"{main} のディスクの空きを確かめられない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return {}
    if low and low != entry.get(DISK):
        print(f"{main} のディスクの空きが足りない: {low}", file=sys.stderr, flush=True)
    return {DISK: low}


def _checks_busy(world: Any, main: str, entry: Mapping[str, Any]) -> dict[str, Optional[str]]:
    """検査の待ちの理由。確かめられなければ None にし、前の周に止めていても始める。"""
    try:
        why = world.checks_busy(main)
    except Exception as exc:  # noqa: BLE001 ファイル: 待ちの記録か設定を読めないときは、待ちが無いとして新しい Issue を始める
        print(f"{main} の検査の待ちを確かめられない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return {CHECKS_BUSY: None}
    if why and not entry.get(CHECKS_BUSY):  # 続いた分は周ごとに変わるので、始めなくなったときだけ知らせる
        print(f"{main}: {why}", file=sys.stderr, flush=True)
    return {CHECKS_BUSY: why}
