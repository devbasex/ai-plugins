"""提案の台帳（#7960。設計は issues/7895/design.md の「提案の台帳」）: Vision への提案と、その回答・作った Issue・効き目の記録。

リモートの隠れた git ref `refs/ndf/proposals` に JSON を 1 つだけ持ち、ほかの PC と共有する。読んだときから変わっていないときだけ書ける。
状態の記録（`events`）は足すだけで書き換えず、今の状態は最後の記録から読む。提案の本文と根拠の中身は書かない（公開リポジトリではだれでも読める）。
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from enum import StrEnum, auto
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import git
from ndf.domains.run import ref_notes

REF = f"refs/{ref_notes.NAMESPACE}/proposals"
# ほかの PC が先に書いていたとき、読み直して書く回数
_WRITE_TRIES = 3


class State(StrEnum):
    """提案の状態: 回答待ち・後で・作らない・作る（Issue はまだ）・Issue にした・期待した変化が出た・出なかった・測れなかった・
    出なかったので直すか消す提案を出した。"""

    ASKED = auto()
    LATER = auto()
    DECLINED = auto()
    CHOSEN = auto()
    FILED = auto()
    EFFECTIVE = auto()
    INEFFECTIVE = auto()
    UNMEASURED = auto()
    FOLLOWED = auto()


@dataclass(frozen=True)
class Proposal:
    """提案 1 件の記録。`key` は重なりを見分けるキー、`vision` は効く Vision の文の要約値と先頭、`measure` は測り方と提案の時の値と期待する変化、
    `origin` は効き目の無かった元の Issue の番号、`issue` は作った Issue の番号、`events` は状態の記録（`state`・`at`・`reason`・測った値 `value` など。古い順）。"""

    id: str
    key: str
    title: str
    kind: str
    vision: dict[str, Any]
    measure: dict[str, Any]
    events: list[dict[str, Any]]
    origin: Optional[int] = None
    issue: Optional[int] = None

    @property
    def state(self) -> str:
        return str(self.events[-1]["state"])

    @property
    def reason(self) -> Optional[str]:
        """最後の記録の理由。書いていなければ None。"""
        return self.events[-1].get("reason")

    def with_event(self, event: Mapping[str, Any], issue: Optional[int] = None) -> Proposal:
        """状態の記録 `event` を足した提案。`issue` は作った Issue の番号（渡さなければ今のまま）。"""
        return replace(self, events=[*self.events, dict(event)], issue=self.issue if issue is None else issue)


@dataclass(frozen=True)
class Ledger:
    """提案の台帳の全体。`sha` は ref が指すコミット（まだ無ければ空）。"""

    sha: str = ""
    proposals: tuple[Proposal, ...] = ()

    def in_state(self, state: str) -> list[Proposal]:
        """今の状態が `state` の提案。"""
        return [p for p in self.proposals if p.state == state]


def read_ledger(main: Path) -> Ledger:
    """リモートの提案の台帳。まだ無ければ空の提案の台帳、読めなければ `NoteError`。"""
    top, remote = git.Git(main).main_and_remote()
    note = ref_notes.fetch_notes(git.Git(top), remote, REF).get("")
    if note is None:
        return Ledger()
    try:
        rows = tuple(Proposal(**row) for row in json.loads(note.text.partition("\n")[2]))
    except (ValueError, TypeError) as exc:
        raise ref_notes.NoteError(f"提案の台帳 {note.sha} を読み取れない: {exc}") from exc
    return Ledger(note.sha, rows)


def write_ledger(main: Path, seen: Ledger, proposals: Sequence[Proposal]) -> Optional[Ledger]:
    """提案の台帳が読んだとき（`seen`）のままなら `proposals` に置き換えて返す。ほかの PC が先に書いていれば None、書けなければ `NoteError`。
    `seen` の提案を消すか、残した状態の記録を変える書き込みは `ValueError`。"""
    kept = {p.id: p.events for p in proposals}
    for old in seen.proposals:
        if old.id not in kept or kept[old.id][: len(old.events)] != old.events:
            raise ValueError(f"提案 {old.id} の状態の記録は、足すだけで、消したり変えたりできない")
    top, remote = git.Git(main).main_and_remote()
    # 同じ時刻に同じ中身を書くとコミットも同じになり、2 つ目の push も通ってしまうので、書くたびに違う値を題に添える
    body = json.dumps([asdict(p) for p in proposals], ensure_ascii=False)
    message = f"{ref_notes.NAMESPACE} proposals {uuid.uuid4().hex}\n{body}"
    sha = ref_notes.write_unless_moved(git.Git(top), remote, REF, message, seen.sha)
    return None if sha is None else Ledger(sha, tuple(proposals))


def note_effect(main: Path, issue: int, state: State, reason: str, value: Optional[float] = None) -> None:
    """提案から作った Issue `issue` の効き目 `state` を、理由と測った値とともに提案の台帳へ足す（#7962）。効き目を待つ提案が無ければ
    （もう書いたか、提案から作っていない）何もしない。公開されるので、`reason` に見たものの中身を書かない。書けなければ `NoteError`。"""
    event = {"state": state, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "reason": reason, "value": value}
    for _ in range(_WRITE_TRIES):
        seen = read_ledger(main)
        waiting = {p.id for p in seen.in_state(State.FILED) if p.issue == issue}
        if not waiting or write_ledger(main, seen, [p.with_event(event) if p.id in waiting else p for p in seen.proposals]):
            return
    raise ref_notes.NoteError("ほかの計画が続けて提案の台帳を書いた")
