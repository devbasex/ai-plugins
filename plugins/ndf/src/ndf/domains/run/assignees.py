"""番号を挙げて流す Issue の担当者（#7115）と、対象の抽出条件の外か（#7178）。担当者がいなければ本人を付け、ほかの人の担当か条件の外なら、
流す前にそのことを知らせる。

どちらでも流すのは止めない。読み書きは管理先のアダプター（`trackers.Tracker`）の口だけで行う。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, Optional

from ndf.domains.run.trackers import Tracker


def take_charge(tracker: Tracker, number: int) -> Optional[str]:
    """Issue `number` に担当者がいなければ本人を付ける。ほかの人だけが担当している（付け替えない）か、対象の抽出条件の外なら、
    知らせる文を返す。"""
    held = tracker.assignees(number)
    if not held:
        tracker.assign_me(number)
    return _with_target(tracker, number, _others_note(held, tracker.my_id()) if held else None)


def notes_before_run(open_tracker: Callable[[], Tracker], numbers: Sequence[int]) -> list[str]:
    """Issue `numbers` のうち、ほかの人だけが担当しているか、対象の抽出条件の外にあるものを知らせる文。読めなければ、流すのを止めずにそのことを知らせる。担当者は変えない。"""
    if not numbers:
        return []
    try:
        tracker = open_tracker()
        me = tracker.my_id()
        notes = [(n, _with_target(tracker, n, _others_note(tracker.assignees(n), me))) for n in numbers]
    except Exception as exc:  # noqa: BLE001 ネットワーク: 管理先のどの失敗でも、流すのは止めずに知らせる
        return [f"流す Issue の担当者と対象の範囲を読めず、確かめずに進めた: {type(exc).__name__}: {exc}"]
    return [f"{tracker.ref(n)} {note}" for n, note in notes if note is not None]


def _with_target(tracker: Tracker, number: int, others: Optional[str]) -> Optional[str]:
    """担当者を知らせる文 `others` に、対象の抽出条件の外であることを足した 1 行。どちらも無ければ None。"""
    outside = (
        "は対象のチケットの抽出条件（issues.redmine.filter）の外だが、番号の名指しなので流す" if tracker.outside_target(number) else None
    )
    notes = [note for note in (others, outside) if note is not None]
    return "。また、".join(notes) if notes else None


def _others_note(held: Sequence[Mapping[str, Any]], me: Optional[int]) -> Optional[str]:
    """担当者 `held` に本人 `me` がいなければ、知らせる文。担当者がいないか、本人が含まれれば None。"""
    if not held or me in [a["id"] for a in held]:
        return None
    unread = "。本人を管理先から読めないので、ほかの人の担当とみなす" if me is None else ""
    return f"は {'・'.join(a['login'] for a in held)} が担当している。担当者を変えずに流す{unread}"
