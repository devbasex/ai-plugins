"""番号を挙げて流す Issue の担当者（#7115）。担当者がいなければ本人を付け、ほかの人の担当なら、流す前にそのことを知らせる。

どちらでも流すのは止めない。読み書きは管理先のアダプター（`trackers.Tracker`）の口だけで行う。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, Optional

from ndf.domains.run.trackers import Tracker


def take_charge(tracker: Tracker, number: int) -> Optional[str]:
    """Issue `number` に担当者がいなければ本人を付ける。ほかの人だけが担当していれば、付け替えずに知らせる文を返す。"""
    held = tracker.assignees(number)
    if not held:
        tracker.assign_me(number)
        return None
    return _others_note(held, tracker.my_id())


def notes_before_run(open_tracker: Callable[[], Tracker], numbers: Sequence[int]) -> list[str]:
    """Issue `numbers` のうち、ほかの人だけが担当しているものを知らせる文。読めなければ、流すのを止めずにそのことを知らせる。担当者は変えない。"""
    if not numbers:
        return []
    try:
        tracker = open_tracker()
        me = tracker.my_id()
        notes = [(n, _others_note(tracker.assignees(n), me)) for n in numbers]
    except Exception as exc:  # noqa: BLE001 ネットワーク: 管理先のどの失敗でも、流すのは止めずに知らせる
        return [f"流す Issue の担当者を読めず、確かめずに進めた: {type(exc).__name__}: {exc}"]
    return [f"{tracker.ref(n)} {note}" for n, note in notes if note is not None]


def _others_note(held: Sequence[Mapping[str, Any]], me: Optional[int]) -> Optional[str]:
    """担当者 `held` に本人 `me` がいなければ、知らせる文。担当者がいないか、本人が含まれれば None。"""
    if not held or me in [a["id"] for a in held]:
        return None
    unread = "。本人を管理先から読めないので、ほかの人の担当とみなす" if me is None else ""
    return f"は {'・'.join(a['login'] for a in held)} が担当している。担当者を変えずに流す{unread}"
