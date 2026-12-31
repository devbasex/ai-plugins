"""Issue の承認の質問（区分 `ndf-supervisor:issue-approval`。#7643）: 本人のほかの人が書いた題と本文を、NDF に流してよいかを本人に問う。

質問は NDF（`run.issue_admission`）だけが組み、`ndf ask open` では受けない。回答は人だけが記録し、AI の中で動くコマンドからは受けない。
オーガナイザーは形を直して人へ出せるが、何を承認するかを表す項目と、スクリプトが調べた事実は変えられない。
同じ区分で、ほかの人のコメントを開発に使ってよいか（`COMMENTS` の項目を持つ質問。#7682）と、取り入れた文のある Issue の、守りのファイルに
触れる変更をマージしてよいか（`GUARD` の項目を持つ質問。#7683）も問う。
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from typing import Any, Optional

from ndf.domains.ask.summary import BACKGROUND, BLOCKED, HAPPENS_NEXT, MATERIALS, SUBJECT, TARGET

SOURCE = "ndf-supervisor:issue-approval"
APPROVE, REJECT = "承認する", "却下する"
# コメントの質問の選択肢
PASS_ALL, PASS_SOME, PASS_NONE = "すべて渡す", "一部だけ渡す", "渡さない"
SOME_FORM = "渡すコメントの番号だけを、`1,3` のように区切って書く"
HUMAN_ONLY = "Issue の承認は本人だけが回答する。AI の中で動くコマンドからは受けない（人の回答を待つ）"
NDF_ONLY = f"区分 {SOURCE} の質問は NDF だけが出す"
# 質問が持つ、承認する Issue と内容の項目（`ask.schema.json` の `issue_approval`）と、その中のスクリプトが調べた事実の行
KEY, FACTS = "issue_approval", "facts"
# コメントの質問が、上の項目の代わりに持つ項目（`ask.schema.json` の `issue_comments`）と、その中のコメントの列（質問に書いた番号の順）
COMMENTS, ROWS = "issue_comments", "comment_rows"
# 守りのファイルの変更の質問が、上の項目の代わりに持つ項目（`ask.schema.json` の `issue_guard`）
GUARD = "issue_guard"
# オーガナイザーが直せる項目。分かったこと・対象は、下の `forward_refusal` が中身も見る。ほかの項目は、同じ値でだけ受ける
_MAY_CHANGE = frozenset((*SUBJECT, BACKGROUND, HAPPENS_NEXT, MATERIALS, TARGET, BLOCKED, "changes_if", "findings"))
_NUMBERS = re.compile(r"\d+番?(?:(?:\s*[,、・と]\s*|\s+)\d+番?)*", re.ASCII)


def asked_item(question: Mapping[str, Any]) -> Mapping[str, Any]:
    """この区分の質問が持つ、問う対象の項目（題と本文か、コメントか、守りのファイルの変更）。"""
    found: Mapping[str, Any] = question[next(key for key in (KEY, COMMENTS, GUARD) if key in question)]
    return found


def passed_numbers(question: Mapping[str, Any], option: Optional[str], note: Optional[str]) -> Optional[frozenset[int]]:
    """コメントの質問への回答が、開発に渡すと決めた番号。「一部だけ渡す」の文が番号だけでなければ None（「2 は渡さない」を 2 と読まない）。"""
    every = frozenset(range(1, len(question[COMMENTS][ROWS]) + 1))
    if option != PASS_SOME:
        return every if option == PASS_ALL else frozenset()
    text = unicodedata.normalize("NFKC", "" if note is None else note).strip()
    found = frozenset(map(int, re.findall(r"\d+", text))) if _NUMBERS.fullmatch(text) else frozenset()
    return found if found and found <= every else None


def unread_numbers(question: Mapping[str, Any], option: str, note: Optional[str]) -> Optional[str]:
    """コメントの質問への、番号を読めない回答を断る理由。ほかの質問か、読めるなら None。"""
    if COMMENTS not in question or passed_numbers(question, option, note) is not None:
        return None
    return f"「{PASS_SOME}」は、--note に{SOME_FORM}（質問にある番号は 1〜{len(question[COMMENTS][ROWS])}）"


def forward_refusal(question: Mapping[str, Any], reshaped: Mapping[str, Any]) -> Optional[str]:
    """形を直した質問 `reshaped` が、承認の中身を変えていれば断る理由。ほかの区分の質問か、変えていなければ None。"""
    if question["source"] != SOURCE:
        return None
    changed = [name for name in reshaped if name not in _MAY_CHANGE and (name not in question or reshaped[name] != question[name])]
    if reshaped[TARGET]["title"] != question[TARGET]["title"]:
        changed.append("target/title")
    if any(fact not in reshaped["findings"] for fact in asked_item(question)[FACTS]):
        changed.append("findings（スクリプトが調べた事実の行）")
    return f"Issue の承認の質問では変えられない項目を変えている: {'・'.join(changed)}" if changed else None
