"""同じ `decide:` の行を、2 つの計画が別々に人へ聞かないための、聞いている計画の記録（#7853）。

同じリポジトリの計画は、マシンも clone も別のことがあるので、リモートの隠れた git ref `refs/ndf/asks` に 1 つだけ記録を持ち、共有する。

- 聞く前に、行に自分を書く。読んだ記録がそのまま残っているときだけ書けるので、同時に聞き始めても通るのは 1 つの計画だけである
- 回答を待つ間は、期限の残りが半分を切ったら延ばす。期限は Issue のロックと同じ上限の設定 `run.lock` の秒
- 聞いた計画が止まれば期限が切れ、ほかの計画が聞き直せる
- 回答が済んでも外さず、期限で外れるのに任せる。外すと、済む前の本文を読んだ計画が、済んだ行をもう一度聞くためである

ref は公開されることがあるので、行の文と手元のパスは書かず、短いハッシュにする。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Collection, Iterable, Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters import git
from ndf.contracts import limits
from ndf.domains.queue import ask_overlap
from ndf.domains.queue.decisions import Key
from ndf.domains.run import lock, ref_notes
from ndf.domains.run.start_conditions import same_text

REF = f"refs/{ref_notes.NAMESPACE}/asks"
_WRITE_TRIES = 3


class Claim(NamedTuple):
    """行 1 つを聞いている計画。`owner` は計画の識別値、`machine` はマシンの名前、`until` は期限（UTC の ISO 8601）。"""

    owner: str
    machine: str
    until: str

    def left(self, now: datetime) -> timedelta:
        return datetime.fromisoformat(self.until) - now


def _short_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _name_in_record(key: Key) -> str:
    return f"{key[0]}:{_short_hash(same_text(key[1]))}"


def _claims_in(text: str) -> dict[str, Claim]:
    """記録の文にある行ごとの計画。読めない記録は、ロックと同じく期限の切れたものとして扱い、聞き直せるようにする。"""
    try:
        found = {name: Claim(*row) for name, row in json.loads(text.partition("\n")[2]).items()}
        for claim in found.values():
            claim.left(datetime.now(timezone.utc))
    except (ValueError, TypeError, AttributeError):
        return {}
    return found


def _with_mine(claims: Mapping[str, Claim], mine: Claim, names: Iterable[str], now: datetime) -> dict[str, Claim]:
    """期限の切れた行を除き、ほかの計画が聞いていない `names` を自分のものにした記録。期限が半分より多く残る自分の行は、そのまま残す。"""
    live = {name: claim for name, claim in claims.items() if claim.left(now) > timedelta(0)}
    half = mine.left(now) / 2
    renewed = {n: mine for n in names if n not in live or (live[n].owner == mine.owner and live[n].left(now) < half)}
    return {**live, **renewed}


def claim_asks(repo: Path, keys: Collection[Key], now: Optional[datetime] = None) -> dict[Key, str]:
    """決めることの行 `keys` を、この計画が人へ聞くと書く。ほかの計画が聞いている行（行 → マシンの名前）を返す。読み書きできなければ `NoteError`。"""
    main, remote = git.Git(repo).main_and_remote()
    g, now = git.Git(main), now or datetime.now(timezone.utc)
    until = now + timedelta(seconds=limits.seconds(lock.LIMIT))
    mine = Claim(_short_hash(f"{lock.machine()}\n{main}"), lock.machine(), until.isoformat())
    names = {key: _name_in_record(key) for key in keys}
    for _ in range(_WRITE_TRIES):
        note = ref_notes.fetch_notes(g, remote, REF).get("")
        before = {} if note is None else _claims_in(note.text)
        after = _with_mine(before, mine, names.values(), now)
        # 書くたびに違う値を題に添える（同じ中身のコミットが同じ SHA になり、2 つ目の push も通るのを防ぐ）
        message = f"{ref_notes.NAMESPACE} asks {uuid.uuid4().hex}\n{json.dumps(after)}"
        if all(before.get(n) == after[n] for n in names.values()) or ref_notes.write_unless_moved(
            g, remote, REF, message, "" if note is None else note.sha
        ):
            return {key: after[n].machine for key, n in names.items() if after[n].owner != mine.owner}
    raise ref_notes.NoteError(f"{REF} を {_WRITE_TRIES} 回続けてほかの計画が先に書いた")


class SharedAskOps:
    """`ndf supervisor` の外の口（`world.World`）のうち、人へ聞いている行を計画どうしで共有する口。`World` が継ぐ。"""

    def claim_asks(self, main: str, keys: Collection[Key]) -> dict[Key, str]:
        """行 `keys` をこの計画が人へ聞くと書き、ほかの計画が聞いている行を返す（`claim_asks`）。"""
        return claim_asks(Path(main), keys)

    def written_answer(self: Any, main: str, number: int, condition: str) -> Optional[dict[str, Any]]:
        """Issue `number` の本文に写った、行 `condition` への人の回答（`ask_overlap.answer_in`）。"""
        return ask_overlap.answer_in(self._issues(main).body(number), condition)
