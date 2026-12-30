"""引き渡し（`ndf supervisor --transfer`。#7593）の、Issue の本文の章: 渡した内容を、別の clone の計画が読む形で残す。

人が読む行と、機械が読む 1 行（`MARK`）を持つ。受け取る側が使うのは機械の行の、形を確かめた番号・時刻・マシンの名前だけである。
本文は人も書き換えられるので、承認の状態は章に持たず、受け取る側が管理先から読み直す。
渡す Issue の残らない章は、取り消したものとして読む。
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime
from typing import Any, Optional

from ndf.core import issue_body
from ndf.domains.run.ref_notes import NAMESPACE

HEADING = "## ndf supervisor の引き渡し"
MARK = f"{NAMESPACE}:transfer"
SECTION_FORMAT = 1
_LINE = re.compile(rf"^<!-- {MARK} (\{{.*\}}) -->[ \t]*$", re.MULTILINE)
_MACHINE = re.compile(r"[^\r\n<>]{1,253}")
_NO_NOTE = "無し"
# 章の機械の行と、結果の JSON の項目: 受け取り
RECEIVED = "received"
# 章の機械の行の項目: `kept` のうち、元でないマシンが終わらせるもの
KEPT_BY = "kept_by"


class Unreadable(Exception):
    """章の機械の行の形が違う。"""


@dataclass(frozen=True)
class Section:
    """章の中身。`issues` は渡す Issue、`kept` は受け取る側で流さない Issue、`held` は人の保留を保つ Issue、`giver` は元のマシン、
    `received` は受け取り（マシンの名前と時刻。まだなら None）、`kept_by` は `kept` のうち元でないマシンが終わらせる Issue → そのマシン。"""

    issues: tuple[int, ...]
    kept: tuple[int, ...]
    held: tuple[int, ...]
    giver: str
    at: str
    received: Optional[dict[str, str]] = None
    kept_by: dict[int, str] = field(default_factory=dict)

    def finishers(self) -> dict[int, str]:
        """受け取る側で流さない Issue → 終わらせるマシン。"""
        return {**dict.fromkeys(self.kept, self.giver), **self.kept_by}

    def receive(self, machine: str, at: str) -> Section:
        return replace(self, received={"machine": machine, "at": at})

    def without(self, numbers: Sequence[int]) -> Section:
        """渡すのをやめた `numbers` を外した章。人の保留は渡す Issue の分だけを残す。"""
        return replace(self, issues=tuple(n for n in self.issues if n not in numbers), held=tuple(n for n in self.held if n not in numbers))


def _issues_in(value: Any) -> tuple[int, ...]:
    if not isinstance(value, list) or any(type(n) is not int or n < 1 for n in value):
        raise Unreadable(f"番号の並びの形が違う: {value!r}")
    return tuple(value)


def _zoned_time(value: Any) -> str:
    """タイムゾーンのある ISO 8601 の時刻。"""
    if datetime.fromisoformat(value).tzinfo is None:
        raise Unreadable(f"タイムゾーンの無い時刻: {value}")
    return str(value)


def _machine(value: Any) -> str:
    if _MACHINE.fullmatch(value) is None:
        raise Unreadable(f"マシンの名前の形が違う: {value!r}")
    return str(value)


def _finishers_in(value: Any) -> dict[int, str]:
    if not isinstance(value, dict):
        raise Unreadable(f"終わらせるマシンの形が違う: {value!r}")
    return {int(n): _machine(name) for n, name in value.items()}


def read_section(body: Optional[str]) -> Optional[Section]:
    """本文の章。無ければ None、機械の行が無いか形が違えば `Unreadable`。"""
    text = issue_body.section_text(body, HEADING)
    if text is None:
        return None
    found = _LINE.search(text)
    if found is None:
        raise Unreadable("機械が読む行が無い")
    try:
        got = json.loads(found[1])
        if got["v"] != SECTION_FORMAT:
            raise Unreadable(f"章の形のバージョン {got['v']} を読めない。NDF を更新してから打つ")
        taken = got[RECEIVED]
        received = None if taken is None else {"machine": _machine(taken["machine"]), "at": _zoned_time(taken["at"])}
        issues, kept, held = (_issues_in(got[key]) for key in ("issues", "kept", "held"))
        kept_by = _finishers_in(got[KEPT_BY]) if KEPT_BY in got else {}  # 前のバージョンが書いた章には項目が無い
        return Section(issues, kept, held, _machine(got["from"]), _zoned_time(got["at"]), received, kept_by)
    except (KeyError, TypeError, ValueError) as exc:
        raise Unreadable(f"機械が読む行の形が違う: {type(exc).__name__}: {exc}") from exc


def kept_note(body: Optional[str]) -> Optional[str]:
    """章の「伝えること」。章を書き直すときに引き継ぐ。無ければ None。"""
    text = issue_body.section_text(body, HEADING)
    found = None if text is None else re.search(r"^- 伝えること: (.*)$", text, re.MULTILINE)
    return None if found is None or found[1] == _NO_NOTE else found[1].strip()


def _minute(at: str) -> str:
    return f"{datetime.fromisoformat(at):%Y-%m-%d %H:%M} UTC"


def _status_text(section: Section) -> str:
    if not section.issues:
        return "取り消した"
    if section.received is not None:
        return f"{section.received['machine']} が受け取った（{_minute(section.received['at'])}）"
    return f"渡し終えた（{_minute(section.at)}）"


def section_body(section: Section, lead: int, note: Optional[str], mark: str) -> str:
    """章の本文。`lead` は章を書く Issue、`mark` は番号の前に付ける記号（`tracker.mark_of`）。"""

    def names(numbers: Sequence[int]) -> str:
        return " ".join(f"{mark}{n}" for n in numbers) or "無し"

    fields = asdict(section)
    row = {"v": SECTION_FORMAT, **{k: list(fields[k]) for k in ("issues", "kept", "held")}}
    row |= {"from": section.giver, "at": section.at, RECEIVED: section.received, KEPT_BY: section.kept_by}
    others = " ".join(f"{mark}{n}（{machine}）" for n, machine in section.kept_by.items())
    lines = [
        f"- 状態: {_status_text(section)}",
        f"- 渡す Issue: {names(section.issues)}",
        f"- 元のセッションが終わらせる Issue（受け取る側で流さない）: {names([n for n in section.kept if n not in section.kept_by])}",
        *([f"- ほかのセッションが終わらせる Issue（かっこの中のマシンだけで流す）: {others}"] if others else []),
        *([f"- 人の保留のまま渡す Issue: {names(section.held)}"] if section.held else []),
        f"- 受け取る操作: `ndf supervisor --receive {lead}`",
        f"- 伝えること: {' '.join(note.split()) if note else _NO_NOTE}",
    ]
    return f"{HEADING}\n\n" + "\n".join(lines) + f"\n\n<!-- {MARK} {json.dumps(row, ensure_ascii=False)} -->\n"
