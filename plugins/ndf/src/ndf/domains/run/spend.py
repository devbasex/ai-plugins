"""AI の呼び出しの使用量: トークンの量と、API の単価で換算した額・従量で払った額（#6351）。

サブスクリプション（Max などの月額のコントラクト）のアカウントでは、API の単価で換算したドルは払う額と合わず、量の感覚がつかめない。そこで人が読む報告は
トークンの量で出し、ドルは従量の接続（API キー・Bedrock）で実際に払った分だけを出す。機械が読む `usd`（換算の額）は残す。

キャッシュの読み取りは量が桁違いに多く、足すと実感と合わないので、入力・キャッシュの書き込み・出力の和とは分けて出す。
トークンの量を読めなかった呼び出し（止めた・期限切れ）は 0 と見せず、件数を数えて「読めた範囲」と分かるようにする。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Optional

from ndf.adapters.claude import MODEL_TOKEN_FIELDS
from ndf.domains.records.usage_decide import Usage, usage_of

# 記録の `tokens` の、トークンの量を読めなかった呼び出しの数の項目（ほかの項目は `Usage` の名前）
UNREAD = "unread"
# 記録・結果の使用量の項目の名前: 換算の額・そのうち見込みで数えた額・従量の接続で払った額・トークンの量・人が読む 1 行
USD, ESTIMATED, PAID, TOKENS, USED = "usd", "usd_estimated", "usd_metered", "tokens", "used"
# 呼び出し 1 回の記録の、応答の回数の項目（#7196）
TURNS = "turns"


@dataclass(frozen=True)
class Spend:
    """AI の呼び出し 1 回以上の使用量。

    `usd` は API の単価で換算した額（機械が読む `usd`）、`estimated_usd` はそのうち額を読めずに見込みで数えた分、
    `metered_usd` はそのうち従量の接続で実際に払った分。`tokens` は読めた呼び出しのトークンの量、`unread` は読めなかった呼び出しの数、
    `turns` は読めた応答の回数（`claude -p` の結果の `num_turns`）。"""

    usd: float = 0.0
    estimated_usd: float = 0.0
    metered_usd: float = 0.0
    tokens: Usage = field(default_factory=Usage)
    unread: int = 0
    turns: int = 0

    def __add__(self, other: Spend) -> Spend:
        return Spend(
            self.usd + other.usd,
            self.estimated_usd + other.estimated_usd,
            self.metered_usd + other.metered_usd,
            self.tokens.plus(other.tokens),
            self.unread + other.unread,
            self.turns + other.turns,
        )

    def tokens_record(self) -> dict[str, int]:
        """記録の `tokens` の値（入力・出力・キャッシュの書き込み・キャッシュの読み取り・読めなかった呼び出しの数）。"""
        return {**self.tokens.as_dict(), UNREAD: self.unread}

    def fields(self) -> dict[str, Any]:
        """結果の metrics の使用量の項目（換算の額 `usd`・従量の接続で払った額 `usd_metered`・トークンの量 `tokens`）。"""
        return {USD: round(self.usd, 4), PAID: round(self.metered_usd, 4), TOKENS: self.tokens_record()}

    def line(self) -> str:
        """人が読む 1 行（`used_line`）。"""
        return used_line(self.fields())


def of_reply(reply: Any, metered: bool) -> Spend:
    """`claude -p` の回答 1 つ（`claude.ClaudeReply`）の使用量。`metered` は従量の接続で起動したか。

    トークンは結果の `modelUsage`（サブエージェントのモデルの分も含む）を、無ければ `usage` を読む。起動したのにどちらも
    読めなければ、読めなかった呼び出しに数える。起動しなかった呼び出しは何も数えない。"""
    tokens = _models_total(reply.model_usage)
    if tokens is None:
        tokens = usage_of(reply.usage)
    paid = reply.cost if metered else 0.0
    turns = 0 if reply.turns is None else reply.turns
    if tokens is None:
        return Spend(reply.cost, 0.0, paid, Usage(), int(bool(reply.launched)), turns)
    return Spend(reply.cost, 0.0, paid, tokens, turns=turns)


def session_total(reply: Any) -> dict[str, Any]:
    """続ける会話の呼び出しの回答 `reply` が持つ、会話の始まりからの累計（換算の額と、`modelUsage` のトークンの量）。

    `claude -p --resume` の結果の `total_cost_usd`・`modelUsage` は会話の累計である（`claude.ClaudeReply`）。次の呼び出しが `since` で引く。"""
    spent = of_reply(reply, False)
    return {USD: spent.usd, TOKENS: spent.tokens.as_dict()}


def since(spent: Spend, before: Optional[Mapping[str, Any]]) -> Spend:
    """会話を続けた呼び出しの使用量 `spent`（会話の累計）から、前の呼び出しまでの累計 `before`（`session_total`）を引いた、この呼び出しの分（#6565）。

    `before` が None なら、新しく始めた会話なので `spent` のまま。差は負にしない。"""
    if before is None:
        return spent
    usd = float(before[USD])
    paid = max(spent.metered_usd - usd, 0.0) if spent.metered_usd else 0.0
    return Spend(
        max(spent.usd - usd, 0.0), spent.estimated_usd, paid, spent.tokens.minus(Usage(**before[TOKENS])), spent.unread, spent.turns
    )


def _models_total(models: Optional[Mapping[str, Any]]) -> Optional[Usage]:
    """`modelUsage` のモデルごとの量の和。モデルが無ければ None。項目の名前は `inputTokens` → `input_tokens` と読み替える。"""
    rows = [] if models is None else [r for r in models.values() if isinstance(r, Mapping)]
    if not rows:
        return None
    total = Usage()
    for row in rows:
        total = total.plus(Usage(**{_snake(k): int(row[k]) for k in MODEL_TOKEN_FIELDS if isinstance(row.get(k), int)}))
    return total


def _snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def summed(records: Iterable[Optional[Mapping[str, Any]]]) -> dict[str, int]:
    """記録の `tokens` の並びの和（続けて流したときの累計にも使う）。None は前のバージョンが書いた項目の無い記録で、0 と数える。"""
    total: dict[str, int] = Spend().tokens_record()
    for record in records:
        if record is not None:
            total = {k: total[k] + int(record[k]) for k in total}
    return total


def charged(data: Optional[Mapping[str, Any]], spent: Spend) -> dict[str, Any]:
    """記録 `data` の使用量の項目へ `spent` を足した値。`data` が None なら、まだ AI を呼んでいない記録の値（`spent` だけ）。"""
    base: Mapping[str, Any] = {USD: 0.0, ESTIMATED: 0.0, PAID: 0.0, TOKENS: None} if data is None else data
    return {
        USD: round(base[USD] + spent.usd, 4),
        ESTIMATED: round(base[ESTIMATED] + spent.estimated_usd, 4),
        PAID: round(base[PAID] + spent.metered_usd, 4),
        TOKENS: summed([base[TOKENS], spent.tokens_record()]),
    }


def call_record(spent: Spend, at: str) -> dict[str, Any]:
    """AI の呼び出し 1 回の記録（時刻・換算の額・トークンの量・応答の回数）。応答の回数を読めなければ None（#7196）。"""
    return {"at": at, USD: round(spent.usd, 4), TOKENS: spent.tokens_record(), TURNS: None if spent.turns == 0 else spent.turns}


# 記録の使用量の項目（`charged` が足し、もう一度流すときも引き継いで累計にする）
RECORDED = tuple(charged(None, Spend()))


def total(rows: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """使用量の項目を持つ行（Issue の記録・結果の行・判断の事象）の合計と、人が読む 1 行。"""
    listed = list(rows)
    paid = round(sum(r[PAID] for r in listed), 4)
    tokens = summed(r[TOKENS] for r in listed)
    return {USD: round(sum(r[USD] for r in listed), 4), PAID: paid, TOKENS: tokens, USED: used_line({PAID: paid, TOKENS: tokens})}


def main_tokens(row: Mapping[str, Any]) -> int:
    """行の入力・キャッシュの書き込み・出力の和（キャッシュの読み取りを除く量）。"""
    got = _tokens_of(row)
    return got.input_tokens + got.cache_creation_input_tokens + got.output_tokens


def new_read(row: Mapping[str, Any]) -> int:
    """行の、AI に新しく読ませた量（入力とキャッシュの書き込みの和。キャッシュの読み取りを除く。#7196）。"""
    got = _tokens_of(row)
    return got.input_tokens + got.cache_creation_input_tokens


def _tokens_of(row: Mapping[str, Any]) -> Usage:
    got = usage_of(row[TOKENS])
    if got is None:
        raise ValueError(f"使用量の行に {TOKENS} が無い")
    return got


def short_count(count: int) -> str:
    """トークンの量の短い書き方（1.8M・42M・950k・120）。"""
    for size, unit in ((1_000_000, "M"), (1_000, "k")):
        if count >= size:
            value = count / size
            return f"{value:.0f}{unit}" if value >= 10 else f"{value:.1f}{unit}"
    return str(count)


def tokens_cell(row: Mapping[str, Any]) -> str:
    """表のトークンの列: 入力・キャッシュの書き込み・出力の和。量を読めなかった呼び出しがあれば件数を添える（例: `1.8M（読めない呼び出し 1 件を除く）`）。"""
    unread = int(row[TOKENS][UNREAD])
    return short_count(main_tokens(row)) + (f"（読めない呼び出し {unread} 件を除く）" if unread else "")


def cache_cell(row: Mapping[str, Any]) -> str:
    """表のキャッシュの読み取りの列。"""
    return short_count(_tokens_of(row).cache_read_input_tokens)


def paid_cell(row: Mapping[str, Any]) -> Optional[str]:
    """表の従量の費用の列。従量の接続で払っていなければ None（空のセル）。"""
    return f"${row[PAID]:.2f}" if row[PAID] else None


def used_line(row: Mapping[str, Any]) -> str:
    """人が読む使用量の 1 行。例: `1.8M トークン（ほかにキャッシュの読み取り 42M）`。

    従量の接続で払った額があれば `・従量の費用 $0.12` を、トークンの量を読めなかった呼び出しがあれば、その件数と
    読めた範囲の量であることを添える。"""
    line = f"{short_count(main_tokens(row))} トークン（ほかにキャッシュの読み取り {cache_cell(row)}）"
    if row[PAID]:
        line += f"・従量の費用 ${row[PAID]:.2f}"
    if int(row[TOKENS][UNREAD]):
        line += f"・読めた範囲（トークンを読めなかった呼び出し {int(row[TOKENS][UNREAD])} 件を除く）"
    return line
