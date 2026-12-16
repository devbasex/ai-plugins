"""相手役（読むだけの AI）を並べて起動し、決まった形の一覧を受け取る（#6129）。

- 席の選び方は `participants.review_seats`（ランタイムの表の既定の席と `.ndf/runtimes.json` の `allowed`。足りない席は Claude Code で埋める）
- 学習に使わない設定と確かめられない相手役は、起動せずに Claude Code の席へ替える
- Claude Code の席は `ai.call_ai` を読むだけの Tool で呼び、回答の形をスキーマで縛る。ほかの相手役は `participants.review_launch` で
  起動し、出力の最後の JSON から一覧を読む
- 結果を返さなかった席（止まった・時間切れ・形が違う）は外して、返した席だけで続ける。v11 で相手役の停止が収束ループを止めたためである
"""

from __future__ import annotations

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters import agents
from ndf.contracts import limits
from ndf.core.converge import participants
from ndf.domains.run.ai import Failed, Launch, call_ai
from ndf.domains.run.spend import Spend


class Question(NamedTuple):
    """相手役への質問。`key` は返す一覧の名前、`schema` は Claude Code の席の回答の形。"""

    prompt: str
    key: str
    schema: str


class Read(NamedTuple):
    """1 席の結果。`items` は返した一覧（返さなければ None）、`note` は返さなかった理由。"""

    seat: str
    items: Optional[list[dict[str, Any]]]
    note: str = ""
    spent: Spend = Spend()


def choose(main: Path, requested: Sequence[str]) -> tuple[str, ...]:
    """席の名前の並び。起動を断られる相手役は Claude Code の席へ替える。名指しの誤りは `participants.UnknownParticipant`。"""
    names = list(participants.review_seats(requested, participants.declared_allowed(main)).names)
    refused = participants.refused_runtimes([s for s in names if not participants.is_claude_seat(s)])
    for i, seat in enumerate(names):
        if seat in refused:
            names[i] = participants.free_seat(names)
    return tuple(dict.fromkeys(names))


def ask(seats: Sequence[str], question: Question, tree: Path, logs: Path, tag: str) -> list[Read]:
    """`seats` を並べて起動し、席ごとの結果を席の順に返す。

    相手役は作業場所 `tree` と記録のフォルダ `logs`（指示が指す差分を置く）を読める。相手役の出力は `logs` の `<tag>-<席>` の名前で残す。"""
    seconds = limits.seconds(participants.REVIEW_TIMEOUT)

    def one(seat: str) -> Read:
        if participants.is_claude_seat(seat):
            return _claude(seat, question, tree, logs, seconds)
        return _other(seat, question, tree, logs / f"{tag}-{seat}", seconds)

    with ThreadPoolExecutor(max_workers=max(1, len(seats))) as pool:
        return list(pool.map(one, seats))


def _claude(seat: str, question: Question, tree: Path, logs: Path, seconds: float) -> Read:
    try:
        answer, spent, _ = call_ai(question.prompt, tree, seconds, question.schema, Launch(None, participants.READ_TOOLS, (tree, logs)))
    except Failed as exc:
        return Read(seat, None, exc.reason, exc.spent)
    return Read(seat, answer[question.key], spent=spent)


def _other(seat: str, question: Question, tree: Path, stem: Path, seconds: float) -> Read:
    spec = participants.review_launch(seat, tree, question.prompt, stem, seconds)
    status = agents.run_agent(spec)
    if status.state != agents.AgentState.DONE:
        return Read(seat, None, f"{status.state}: {status.shown}")
    found = participants.listed_of(participants.answer_text(seat, spec.paths.out), question.key)
    return Read(seat, found, "" if found is not None else f"出力の最後に {question.key} の JSON が無い")


def answered(reads: Sequence[Read]) -> list[tuple[str, list[dict[str, Any]]]]:
    """一覧を返した席の名前と一覧。"""
    return [(r.seat, r.items) for r in reads if r.items is not None]


def missing(reads: Sequence[Read]) -> list[str]:
    """結果を返さなかった席と理由の文。"""
    return [f"{r.seat}: {r.note}" for r in reads if r.items is None]
