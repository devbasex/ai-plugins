"""サブリポジトリ（個人設定 `queue.sub_repository`）で、Issue を流してよい必要な理由の行（#7104）。

サブリポジトリの `ndf supervisor` は、本文に次のどちらかの 1 行がある Issue だけを、流してよい範囲の中とみなす。

- `必要な理由: 要望`（後ろに文が続いてもよい）: オーナー（人）が求めた
- `必要な理由: owner/repo#番号`（Issue の URL・Redmine のチケットの `#R番号` も可）: メインリポジトリのその Issue に必要である。
  `#番号` だけの行は、このリポジトリの Issue を指すので理由とみなさない

流した Issue から分かれた Issue と、その確かめが起票した Issue には、元の Issue の理由を写す（`copied_reason`）。
分けた残りの Issue には、サブリポジトリでなくても、元の Issue に行があれば写す（`split`。#7296）。
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Optional, Protocol

from ndf.core import tracker

# NDF が理由を書く本文の章。`## ndf supervisor` で始め、人の書き換えと見分ける（`leftover.NDF_HEADINGS`）
HEADING = "## ndf supervisor が流す理由"
# オーナー（人）が求めた理由
WISH = "要望"
_LINE = re.compile(r"^[ \t]*(?:[-*][ \t]+)?必要な理由[ \t]*[:：][ \t]*(\S.*?)[ \t\r]*$", re.MULTILINE)
_VALID = re.compile(rf"{WISH}|.*(?:[\w.-]+/[\w.-]+#|/issues/|{tracker.TICKET_MARK_FORMS})\d")


class _Bodies(Protocol):
    def body(self, number: int) -> str: ...

    def put_in_body(self, number: int, heading: str, section: str) -> None: ...


def reason_of(body: Optional[str]) -> Optional[str]:
    """本文の必要な理由。行が無いか、要望でもメインの Issue の番号でもなければ None。"""
    lines = [] if body is None else _LINE.findall(body)
    return next((found for found in lines if _VALID.match(found)), None)


def reason_section(reason: str) -> str:
    """本文に足す、必要な理由の章。"""
    return f"{HEADING}\n\n必要な理由: {reason}\n"


def copied_reason(issues: _Bodies, origins: Iterable[int]) -> str:
    """元の Issue `origins` の理由を写した文。理由の行の無い元の Issue は、人が `ndf run` を打ったなど、もう流したものなので要望とする。
    `origins` が空なら、人が名指しした Issue 自身の理由。"""
    found = [reason_of(issues.body(n)) or f"{WISH}（流した #{n} から）" for n in origins]
    return "・".join(dict.fromkeys(found)) or WISH


def give(issues: _Bodies, number: int, origins: Iterable[int]) -> None:
    """Issue `number` の本文に、元の Issue `origins` から写した必要な理由を書く。もう理由があれば変えない。"""
    if reason_of(issues.body(number)) is None:
        issues.put_in_body(number, HEADING, reason_section(copied_reason(issues, origins)))


def give_wished(issues: _Bodies, number: int, source: str) -> None:
    """Issue `number` の本文に、オーナーが設定などで求めたもの（`source`）から出た起票であることを、必要な理由として書く。もう理由があれば変えない。"""
    if reason_of(issues.body(number)) is None:
        issues.put_in_body(number, HEADING, reason_section(f"{WISH}（{source}）"))
