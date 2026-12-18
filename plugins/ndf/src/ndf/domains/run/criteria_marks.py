"""Issue の受け入れ条件の行のチェック（#6457）: 確かめたと回答した条件を本文の `- [x]` に写し、AI が何も変えなかった Issue を閉じてよいかを決める。

確かめた条件とテストは、コードを書く工程の回答の承認の材料の受け入れ条件（`material.answered_criteria` の `met`・`test`）から読む。
PR の本文の「確かめたこと」は、同じ回答が受け入れ条件ごとに書く。条件の文は、空白・句読点・末尾の括弧書きの違いを除いて照らす。
見るのは本文の `## 受け入れ条件` の章のチェックボックスの行だけで、ほかの章（`## 着手の条件` など）の行は変えない。
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf.core.issue_sections import HEADING

# 受け入れ条件の章の、チェックの付いていない行（字下げなし）
_OPEN = re.compile(r"^- \[ \](?=\s)\s*(\S.*?)\s*$")
_BOX = re.compile(r"^\s*(?:[-*]\s+)?(?:\[[ xX]\]\s*)?")
# 照らすときに除く、末尾の括弧書き（「（単体テスト）」など）と、空白・記号
_TAIL = re.compile(r"\s*[（(][^（）()]*[）)]\s*$")
_NOISE = re.compile(r"[\s`*_、。，．,.・:：;；!！?？「」『』（）()]+")


def _comparable(text: str) -> str:
    """条件の文を照らす形。行頭のチェックボックスと、末尾の括弧書き・空白・記号を除く。"""
    return _NOISE.sub("", _TAIL.sub("", _BOX.sub("", text.strip())))


def tested_criteria(rows: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """受け入れ条件ごとの可否 `rows`（`material.answered_criteria`）のうち、満たしたと回答してテストの名前のあるもの（照らす形 → テストの名前）。"""
    return {_comparable(r["criterion"]): r["test"] for r in rows if r["met"] and r["test"]}


def _open_rows(lines: Sequence[str]) -> list[tuple[int, str]]:
    """本文の行 `lines` のうち、`## 受け入れ条件` の章のチェックの付いていない行の (添字, 文)。"""
    rows, inside = [], False
    for i, line in enumerate(lines):
        if line.startswith(("# ", "## ")):
            inside = line.strip() == HEADING
            continue
        found = _OPEN.match(line) if inside else None
        if found:
            rows.append((i, found[1]))
    return rows


def open_criteria(body: str) -> list[str]:
    """本文の `## 受け入れ条件` の章の、チェックの付いていない条件の文（上から）。"""
    return [text for _, text in _open_rows(body.split("\n"))]


def checked_body(body: str, done: Mapping[str, str]) -> Optional[str]:
    """本文の受け入れ条件のうち、確かめた条件 `done`（`tested_criteria`）に当たる行の先頭を `- [x]` にした本文。変える行が無ければ None。"""
    lines = body.split("\n")
    hits = [i for i, text in _open_rows(lines) if _comparable(text) in done]
    for i in hits:
        lines[i] = lines[i].replace("- [ ]", "- [x]", 1)
    return "\n".join(lines) if hits else None


def left_criteria(body: str, done: Mapping[str, str], unmet: Sequence[str]) -> list[str]:
    """確かめた条件 `done` で満たされない条件: 本文のチェックの無い条件のうち `done` に無いものと、AI が満たせないと回答した `unmet`。"""
    return [*(text for text in open_criteria(body) if _comparable(text) not in done), *unmet]


def grounds(body: str, done: Mapping[str, str], pull: str) -> str:
    """AI が何も変えなかった Issue を閉じる根拠の章。マージ済みの PR `pull` と、チェックを付けた条件ごとの確かめたテスト。"""
    rows = "\n".join(f"- {text}: {done[_comparable(text)]}" for text in open_criteria(body) if _comparable(text) in done)
    return (
        "## ndf run が閉じた理由（受け入れ条件が実装とテストで満たされている）\n\n"
        f"流し直した ndf run の AI は何も変えなかった。実装はマージ済みの {pull} にあり、受け入れ条件はテストで確かめた:\n\n{rows}"
    )
