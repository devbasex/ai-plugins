"""外へ渡す文から、人に見せてはいけないものを形で見つける（#6298）。

非公開のリポジトリで考えたことを、ほかのプロジェクトの Issue などへ渡す前に当てる。分け方は次の 2 つである。

| 扱い | 種類 |
| --- | --- |
| 渡せない（`cannot_pass`） | 内輪の名前（渡された一覧の名前）・URL・パス・秘密の形 |
| 人が決める（`human_decides`） | 金額・割合・メールアドレス・敬称の付いた名前 |

見つけるのは形だけで、`UNDETECTABLE` の種類（だれのことか分かる言い回しなど）は見つけられない。結果にもそう書く。

見つけた所は行・列・長さで返し、見つけた文字列そのものは返さない（文と名前の一覧を結果やログへ写さないため）。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import NamedTuple

from ndf.adapters.secret_lines import ASSIGNED_SECRET, SECRET_VALUE

BLOCKED = "cannot_pass"
HUMAN = "human_decides"

INTERNAL_NAME = "internal_name"
URL = "url"
PATH = "local_path"
SECRET = "secret"
AMOUNT = "amount"
RATIO = "percentage"
EMAIL = "email"
HONORIFIC_NAME = "honorific_name"

# 種類 → 扱い。並びは重なったときに残す順（先の種類が後の種類の当たりを覆う）
HANDLING: dict[str, str] = {
    SECRET: BLOCKED,
    URL: BLOCKED,
    INTERNAL_NAME: BLOCKED,
    EMAIL: HUMAN,
    PATH: BLOCKED,
    AMOUNT: HUMAN,
    RATIO: HUMAN,
    HONORIFIC_NAME: HUMAN,
}

_NUMBER = r"\d[\d,]*(?:\.\d+)?"
# 種類 → 形（内輪の名前は渡された一覧から組むのでここに無い）
PATTERNS: dict[str, tuple[re.Pattern[str], ...]] = {
    SECRET: (SECRET_VALUE, ASSIGNED_SECRET),
    URL: (re.compile(r"\b(?:https?|ssh|git|ftp)://[^\s<>()\"'、。）]+|\bgit@[\w.-]+:[\w./-]+", re.ASCII),),
    EMAIL: (re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b", re.ASCII),),
    # 根（`/`・`~/`・`./`・`../`）から 2 段以上のパスと、ドライブ文字から始まるパス
    PATH: (re.compile(r"(?<![\w/.:~-])(?:~|\.{1,2})?/[\w.@-]+(?:/[\w.@-]+)+/?|\b[A-Za-z]:\\[^\s\"'<>|]+", re.ASCII),),
    AMOUNT: (
        re.compile(rf"[¥￥$€£]\s?{_NUMBER}"),
        re.compile(rf"{_NUMBER}\s?(?:[千万億兆]+円|円|ドル|ユーロ|(?:USD|JPY|EUR)\b)"),
    ),
    RATIO: (re.compile(rf"{_NUMBER}\s?(?:%|％|パーセント|割)"),),
    # 漢字・カタカナ・ローマ字の名前に敬称が付いたもの。ひらがなの「みなさん」などは拾わない
    HONORIFIC_NAME: (
        re.compile(r"[一-鿿ァ-ヶー]{1,10}(?:さん|さま|様|氏|殿|くん|君|ちゃん|先生)"),
        re.compile(r"[A-Za-z]{2,20}(?:さん|さま|様|氏|殿|くん|ちゃん|先生)"),
        re.compile(r"\b(?:Mr|Mrs|Ms|Dr|Prof)\.?\s[A-Z][a-z]+"),
    ),
}

# 形では見つけられない種類（結果に必ず書く）。種類 → 何か
UNDETECTABLE: dict[str, str] = {
    "identifying_phrase": "だれのことか分かる言い回し（役職・出来事・関係から人や会社を言い当てる文）",
    "unlisted_name": "渡された一覧に無い内輪の名前・略称・言い換え",
    "context_meaning": "文の組み合わせで初めて分かる内輪の事情",
}


class Hit(NamedTuple):
    kind: str
    start: int
    end: int


def names_from(text: str) -> list[str]:
    """名前の一覧のファイルの中身（1 行に 1 つ。空行と `#` の行は読まない）から名前を取り出す。"""
    rows = (row.strip() for row in text.splitlines())
    return [row for row in rows if row and not row.startswith("#")]


def _name_hits(text: str, names: Iterable[str]) -> list[Hit]:
    """一覧の名前の当たり（大文字と小文字を区別しない）。"""
    hits = []
    for name in names:
        hits += [Hit(INTERNAL_NAME, m.start(), m.end()) for m in re.finditer(re.escape(name), text, re.IGNORECASE)]
    return hits


def _pattern_hits(text: str) -> list[Hit]:
    return [Hit(kind, m.start(), m.end()) for kind, pats in PATTERNS.items() for pat in pats for m in pat.finditer(text)]


def _drop_covered(hits: Sequence[Hit]) -> list[Hit]:
    """先に残した当たりと重なる当たりを外す。`HANDLING` の並びの先の種類、同じ種類なら長い方を残す
    （URL の中のパス、メールアドレスの中の名前、長い名前の中の短い名前など）。"""
    order = list(HANDLING)
    kept: list[Hit] = []
    for hit in sorted(hits, key=lambda h: (order.index(h.kind), h.start - h.end, h.start)):
        if all(hit.end <= k.start or k.end <= hit.start for k in kept):
            kept.append(hit)
    return sorted(kept, key=lambda h: (h.start, order.index(h.kind)))


def _position(text: str, offset: int) -> tuple[int, int]:
    """文字の位置 → (行, 列)。どちらも 1 から数える。"""
    line = text.count("\n", 0, offset) + 1
    return line, offset - (text.rfind("\n", 0, offset) + 1) + 1


def find(text: str, names: Iterable[str]) -> list[dict[str, object]]:
    """見つけた所を、種類・扱い・行・列・長さで並べる。見つけた文字列は返さない。"""
    out = []
    for hit in _drop_covered(_name_hits(text, names) + _pattern_hits(text)):
        line, column = _position(text, hit.start)
        out.append({"kind": hit.kind, "handling": HANDLING[hit.kind], "line": line, "column": column, "length": hit.end - hit.start})
    return out


def undetectable() -> list[dict[str, str]]:
    """結果の `metrics.undetectable` に置く、見つけられない種類の並び。"""
    return [{"kind": kind, "what": what} for kind, what in UNDETECTABLE.items()]
