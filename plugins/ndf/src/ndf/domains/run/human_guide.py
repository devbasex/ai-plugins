"""人がする確認の行（`human:`）に添える、手順と行える場所の形（#7055）。

1 行の中に、決まった見出しで書く:

    human: 一覧の件数を見る 【開く所】 https://… 【すること】 絞り込みを押す 【よい状態】 件数が減る 【行える場所】 スマートフォン

1 行に収めるのは、着手の条件が 1 行に 1 つで、PR の本文・まとめの Issue・質問のどれへ写しても手順が行と一緒に動くためである。
行える場所が「特定の OS の実機」なら、続けて OS を決まった語（`OSES`）で書く。確かめる手順がテスト手順書にあれば、行える場所の前に
`【テスト手順書】 docs/app/test-procedure/list.md#一覧の件数を見る` の形で、パスと見出しを書く（#7248）。
見出しの前後の空白は、URL の自動リンクが次の見出しを巻き込まないために置く。手順の無い行は、今までどおり文だけの行として読む。
"""

from __future__ import annotations

import re
from typing import NamedTuple, Optional

from ndf import contracts

# 手順を書かせる AI の回答の形
SCHEMA = "human_rows.schema.json"
_FIELDS = contracts.load_json(f"workflow/run/{SCHEMA}")["properties"]["rows"]["items"]["properties"]
# 行える場所。手の空いた時に行いやすい順に、回答の形が持つ
PLACES: tuple[str, ...] = tuple(_FIELDS["place"]["enum"])
# OS の語。これも回答の形が持つ（null は、OS を決めない行える場所の値）
OSES: tuple[str, ...] = tuple(os for os in _FIELDS["os"]["enum"] if os is not None)
# OS の語が必ず必要な行える場所
OS_PLACE = "特定の OS の実機"
_OPEN, _DO, _GOOD, _PLACE = "【開く所】", "【すること】", "【よい状態】", "【行える場所】"
_PROCEDURE = "【テスト手順書】"
# 手順の見出し。人がする確認の行と、テスト手順書（`guides`）で同じものを使う
HEADINGS = (_OPEN, _DO, _GOOD)
# 行の形（AI の指示に載せる）
FORM = (
    f"human: 人がすること {_OPEN} 開く画面の URL か場所 {_DO} 行う操作 {_GOOD} 何が出ればよいか "
    f"{_PLACE} {'・'.join(PLACES)} のどれか 1 つ（{OS_PLACE}なら、続けて「: {OSES[0]}」のように {'・'.join(OSES)} のどれか 1 つを必ず書く。"
    f"その後に「: 補足」を書いてよい。確かめる手順がテスト手順書にあれば、{_PLACE} の前に「{_PROCEDURE} リポジトリの根からのパス.md#見出し」を書く）"
)
# 後ろに続いてよいのは、元の Issue と PR・済んだことの記録の（…）だけ
_READ = re.compile(
    rf"^(?P<what>.*?)\s*{_OPEN}\s*(?P<open_at>\S.*?)\s*{_DO}\s*(?P<do>\S.*?)\s*{_GOOD}\s*(?P<good>(?=\S)(?:(?!{_PROCEDURE}).)+?)\s*"
    rf"(?:{_PROCEDURE}\s*(?P<procedure>[^\s#]+\.md#\S.*?)\s*)?"
    rf"{_PLACE}\s*(?P<place>{'|'.join(map(re.escape, PLACES))})"
    rf"(?:(?<={re.escape(OS_PLACE)}):\s*(?P<os>{'|'.join(OSES)})(?=\s*(?::|（|$)))?(?:\s*:\s*(?P<detail>[^（）]*[^（）\s]))?\s*(?:（.*)?$"
)
# 補足に使えない文字。後ろに添える（#<Issue>・PR #<PR>）と見分けられなくなる
_BRACKETS = str.maketrans("（）", "  ")
_LABEL = re.compile(rf"\s*(?:{'|'.join((_OPEN, _DO, _GOOD, _PROCEDURE, _PLACE))})")


class Guide(NamedTuple):
    """手順（開く所・すること・よい状態）と、行える場所（`PLACES` の 1 つ）とその補足（待つ場面など）・OS（`OSES` の 1 つ）・テスト手順書の場所（`パス#見出し`）。"""

    open_at: str
    do: str
    good: str
    place: str
    detail: Optional[str] = None
    os: Optional[str] = None
    procedure: Optional[str] = None

    @property
    def where(self) -> str:
        """行える場所・OS・補足をつないだ、行に書く文。"""
        return ": ".join(p for p in (self.place, self.os, self.detail) if p)


def read_guide(text: str) -> Optional[Guide]:
    """行の文 `text` の手順と行える場所。1 つでも欠けていれば None。"""
    found = _READ.match(" ".join(text.split()))
    return None if found is None else Guide(**{k: found[k] for k in Guide._fields})


def is_complete(text: str) -> bool:
    """行の文 `text` に手順と行える場所があり、OS の必要な行える場所なら OS もあるか。"""
    guide = read_guide(text)
    return guide is not None and (guide.place != OS_PLACE or guide.os is not None)


def without_guide(text: str) -> str:
    """行の文 `text` の、手順の見出しより前（何を確かめるか）。"""
    return _LABEL.split(text, maxsplit=1)[0]


def with_guide(text: str, guide: Guide) -> str:
    """行の文 `text` に手順と行える場所を添えた文。書きかけの手順は置き換える。"""
    where = guide._replace(detail=guide.detail and guide.detail.translate(_BRACKETS)).where
    procedure = "" if guide.procedure is None else f"{_PROCEDURE} {guide.procedure} "
    row = f"{without_guide(text)} {_OPEN} {guide.open_at} {_DO} {guide.do} {_GOOD} {guide.good} {procedure}{_PLACE} {where}"
    return " ".join(row.split())
