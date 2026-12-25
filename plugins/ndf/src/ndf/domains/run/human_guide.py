"""人がする確認の行（`human:`）に添える、手順と行える場所の形（#7055）。

1 行の中に、決まった見出しで書く:

    human: 一覧の件数を見る 【開く所】 https://… 【すること】 絞り込みを押す 【よい状態】 件数が減る 【行える場所】 スマートフォン

1 行に収めるのは、着手の条件が 1 行に 1 つで、PR の本文・まとめの Issue・質問のどれへ写しても手順が行と一緒に動くためである。
見出しの前後の空白は、URL の自動リンクが次の見出しを巻き込まないために置く。手順の無い行は、今までどおり文だけの行として読む。
"""

from __future__ import annotations

import re
from typing import NamedTuple, Optional

from ndf import contracts

# 手順を書かせる AI の回答の形
SCHEMA = "human_rows.schema.json"
# 行える場所。手の空いた時に行いやすい順に、回答の形が持つ
PLACES: tuple[str, ...] = tuple(contracts.load_json(f"workflow/run/{SCHEMA}")["properties"]["rows"]["items"]["properties"]["place"]["enum"])
_OPEN, _DO, _GOOD, _PLACE = "【開く所】", "【すること】", "【よい状態】", "【行える場所】"
# 手順の見出し。人がする確認の行と、テスト手順書（`guides`）で同じものを使う
HEADINGS = (_OPEN, _DO, _GOOD)
# 行の形（AI の指示に載せる）
FORM = (
    f"human: 人がすること {_OPEN} 開く画面の URL か場所 {_DO} 行う操作 {_GOOD} 何が出ればよいか "
    f"{_PLACE} {'・'.join(PLACES)} のどれか 1 つ（続けて「: 補足」を書いてよい）"
)
# 後ろに続いてよいのは、元の Issue と PR・済んだことの記録の（…）だけ
_READ = re.compile(
    rf"^(?P<what>.*?)\s*{_OPEN}\s*(?P<open_at>\S.*?)\s*{_DO}\s*(?P<do>\S.*?)\s*{_GOOD}\s*(?P<good>\S.*?)\s*"
    rf"{_PLACE}\s*(?P<place>{'|'.join(map(re.escape, PLACES))})(?::\s*(?P<detail>[^（）]*[^（）\s]))?\s*(?:（.*)?$"
)
# 補足に使えない文字。後ろに添える（#<Issue>・PR #<PR>）と見分けられなくなる
_BRACKETS = str.maketrans("（）", "  ")
_LABEL = re.compile(rf"\s*(?:{'|'.join((_OPEN, _DO, _GOOD, _PLACE))})")


class Guide(NamedTuple):
    """手順（開く所・すること・よい状態）と、行える場所（`PLACES` の 1 つ）とその補足（OS の名前・待つ場面など）。"""

    open_at: str
    do: str
    good: str
    place: str
    detail: Optional[str] = None


def read_guide(text: str) -> Optional[Guide]:
    """行の文 `text` の手順と行える場所。1 つでも欠けていれば None。"""
    found = _READ.match(" ".join(text.split()))
    return None if found is None else Guide(**{k: found[k] for k in Guide._fields})


def without_guide(text: str) -> str:
    """行の文 `text` の、手順の見出しより前（何を確かめるか）。"""
    return _LABEL.split(text, maxsplit=1)[0]


def with_guide(text: str, guide: Guide) -> str:
    """行の文 `text` に手順と行える場所を添えた文。書きかけの手順は置き換える。"""
    place = guide.place if not guide.detail else f"{guide.place}: {guide.detail.translate(_BRACKETS)}"
    row = f"{without_guide(text)} {_OPEN} {guide.open_at} {_DO} {guide.do} {_GOOD} {guide.good} {_PLACE} {place}"
    return " ".join(row.split())
