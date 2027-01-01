"""前のバージョンの NDF の計画が人へ聞いている行の記録 `refs/ndf/asks` を読む（#7902）。

今のバージョンは、質問してよい計画を受け持ち（`owners`）だけで決め、この記録へは書かない。前のバージョンの計画が混ざっている間だけ、
その計画が聞いている Issue を見分けるために読み、期限内の行が無くなれば `owners` が消す。次のメジャーバージョンで、この読み取りも消す。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from typing import NamedTuple, Optional

from ndf.domains.run import lock, ref_notes

REF = f"refs/{ref_notes.NAMESPACE}/asks"


class Row(NamedTuple):
    """行 1 つを聞いている計画: Issue の番号・マシンの名前・期限。"""

    number: int
    machine: str
    until: datetime


class OldAsks(NamedTuple):
    """読んだ記録。`sha` は ref が指すコミット。"""

    sha: str
    rows: Sequence[Row]

    def is_over(self, now: datetime) -> bool:
        """期限内の行が無いか。"""
        return all(row.until <= now for row in self.rows)

    def machine_asking(self, number: int, me: str, now: datetime) -> Optional[str]:
        """Issue `number` の行を人へ聞いている、ほかのマシンの名前。同じ名前のマシンの行は、更新する前の自分の行とみなす。"""
        return next((r.machine for r in self.rows if r.number == number and r.machine != me and r.until > now), None)


def parse_asks(note: Optional[ref_notes.Note]) -> Optional[OldAsks]:
    """記録 `note` にある行。記録が無ければ None。読めない形の記録は、期限の切れたものとして扱う。"""
    if note is None:
        return None
    try:
        found = json.loads(note.text.partition("\n")[2]).items()
        return OldAsks(note.sha, [Row(int(name.partition(":")[0]), str(row[1]), lock.instant(row[2])) for name, row in found])
    except (ValueError, TypeError, AttributeError, IndexError, KeyError):
        return OldAsks(note.sha, [])
