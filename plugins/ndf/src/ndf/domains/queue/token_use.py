"""健全さの見張りの `token-use`（#7275）の集計: AI を使った先ごとの、直近の期間と前の期間のトークンの量・割合。AI は呼ばない。

材料は、計画の履歴（`history`）・`ndf run` の記録（`history_report.run_parts`）・メインディレクトリの会話の記録（`token_talks`）である。
量は入力・キャッシュの書き込み・出力の和で、キャッシュの読み取りを除く（`spend.main_tokens`）。どの記録もこのマシンのものだけで、
会話の記録は Claude Code が片付けた分を数えられない。人との会話も数えない。

`ndf run` のコーディングと文書を書く工程（`MAIN_STEPS`）と、工程に分けられない分は本筋とし、比べる相手として並べるだけにする。
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import NamedTuple, Optional

from ndf.contracts import limits
from ndf.domains.hooks import queue_watch
from ndf.domains.queue import discover_run, events, history, history_report, proposal_run, token_talks, verify_run
from ndf.domains.relay import observe
from ndf.domains.run import spend

POLICY = "queue.token-use"
# 見るものの ID と、`--status` のリポジトリの項目のキー
ITEM, KEY = "token-use", "token_use"
VERIFY, DOCS = "verify", "doc-patrol"
# 使った先 → 人が読む名前（いつも並べる先）
NAMES = {
    history.JUDGE: "計画の判断",
    history.REFEREE: "レフェリーの捌き",
    events.STOCKTAKE: "棚卸し",
    discover_run.TOOL: "課題発見",
    VERIFY: "確かめ",
    DOCS: "文書の巡回",
    token_talks.BUTLER: "バトラーと受け付け",
    token_talks.WAKE: "見張りの知らせで起きるオーガナイザーの応答",
    history.HEALTH: "健全さの見張り",
    history.DEPENDENCY: "依存の巡回",
}
# 使った先 → 人が読む名前（使った記録があるときだけ並べる先）
_NAMES_IF_USED = {history.ASK_FIRST_READ: "初見の確かめ", proposal_run.KEY: "Vision への提案"}
# 計画の履歴の処理の種類のうち、使った先と名前の違うもの
_KINDS = {verify_run.TOOL: VERIFY, history.USAGE: VERIFY, history.DOC_PATROL: DOCS, history.ASK_DRAFT: token_talks.BUTLER}
# 本筋の工程: コードかテストか文書を書く AI と、工程に分けて残していない分
MAIN_STEPS = frozenset(
    {"write_tests", "build", "fix", "fix_commit", "resolve", "docs", "write_design", "read_guides", "fix_docs", history_report.UNSPLIT}
)
RUN_HEAD = f"{history.RUN}."


class Use(NamedTuple):
    """AI を使った 1 回。`tokens` は読めた量で、読めなければ `unread` が真。"""

    at: datetime
    source: str
    tokens: int
    unread: bool = False


class Source(NamedTuple):
    """使った先 1 つの、直近の期間と前の期間の量・割合（%）・回数。`growth` は増え方の割合（比べられなければ None）。"""

    id: str
    name: str
    main: bool
    tokens: int
    share: float
    calls: int
    unread: int
    last_tokens: int
    last_share: float
    last_calls: int
    growth: Optional[float]


def period() -> timedelta:
    """数える期間の長さ。"""
    return timedelta(seconds=limits.seconds(POLICY))


def is_main(source: str) -> bool:
    return source.removeprefix(RUN_HEAD) in MAIN_STEPS if source.startswith(RUN_HEAD) else False


def source_name(source: str) -> str:
    names = {**NAMES, **_NAMES_IF_USED}
    return names[source] if source in names else f"ndf run の工程 {source.removeprefix(RUN_HEAD)}"


def talk_folder(main: Path) -> Path:
    """メインディレクトリで動いた会話の記録の保存先。"""
    return observe.transcripts_dir(os.environ, main.resolve())


def uses(main: Path, since: datetime) -> list[Use]:
    """`since` から後に、リポジトリ `main` が AI を使った記録。"""
    plan = [r for r in history.read(queue_watch.queue_folder(), since) if r["repo"] == str(main)]
    done = [*history_report.plan_parts(plan), *history_report.run_parts_since(main, since)]
    out = [
        Use(
            datetime.fromisoformat(p.at),
            _KINDS[p.kind] if p.kind in _KINDS else p.kind,
            spend.main_tokens(p.usage),
            bool(p.usage[spend.TOKENS][spend.UNREAD]),
        )
        for p in done
        if p.usage is not None
    ]
    for path in token_talks.recent_talks(talk_folder(main), since):
        for turn in token_talks.turns(path):
            if turn.source is not None and turn.at is not None and turn.at >= since:
                out.append(Use(turn.at, turn.source, spend.main_tokens({spend.TOKENS: turn.total().as_dict()})))
    return out


def by_source(found: Iterable[Use], now: datetime) -> list[Source]:
    """使った先ごとの集計（直近の量の多い順）。"""
    start = now - period()
    first = start - period()
    began = first + timedelta(seconds=limits.value(POLICY, "interval"))
    recent, past = list[Use](), list[Use]()
    for use in found:
        if first <= use.at <= now:
            (recent if use.at >= start else past).append(use)
    whole, whole_past = (sum(u.tokens for u in rows) for rows in (recent, past))
    out = []
    for name in dict.fromkeys([*NAMES, *sorted({u.source for u in (*recent, *past)})]):
        mine, before = ([u for u in rows if u.source == name] for rows in (recent, past))
        tokens, last = _token_sum(mine), _token_sum(before)
        covered = last > 0 and min(u.at for u in before) < began
        out.append(
            Source(
                name, source_name(name), is_main(name), tokens, _of_whole(tokens, whole), len(mine), sum(u.unread for u in mine),
                last, _of_whole(last, whole_past), len(before), tokens / last - 1 if covered else None,
            )
        )  # fmt: skip
    return sorted(out, key=lambda s: -s.tokens)


def _token_sum(rows: Sequence[Use]) -> int:
    return sum(u.tokens for u in rows)


def _of_whole(tokens: int, whole: int) -> float:
    return round(tokens / whole * 100, 1) if whole else 0.0
