"""Issue の承認の質問（区分 `ndf-supervisor:issue-approval`。#7643）: 本人のほかの人が書いた題と本文を、NDF に流してよいかを本人に問う。

質問は NDF（`run.issue_admission`）だけが組み、`ndf ask open` では受けない。回答は人だけが記録し、AI の中で動くコマンドからは受けない。
オーガナイザーは形を直して人へ出せるが、何を承認するかを表す項目と、スクリプトが調べた事実は変えられない。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Optional

from ndf.domains.ask.summary import BACKGROUND, HAPPENS_NEXT, MATERIALS, TARGET

SOURCE = "ndf-supervisor:issue-approval"
APPROVE, REJECT = "承認する", "却下する"
HUMAN_ONLY = "Issue の承認は本人だけが回答する。AI の中で動くコマンドからは受けない（人の回答を待つ）"
NDF_ONLY = f"区分 {SOURCE} の質問は NDF だけが出す"
# 質問が持つ、承認する Issue と内容の項目（`ask.schema.json` の `issue_approval`）と、その中のスクリプトが調べた事実の行
KEY, FACTS = "issue_approval", "facts"
# オーガナイザーが直せる項目。分かったこと・対象は、下の `forward_refusal` が中身も見る。ほかの項目は、同じ値でだけ受ける
_MAY_CHANGE = frozenset((BACKGROUND, HAPPENS_NEXT, MATERIALS, TARGET, "blocked", "changes_if", "findings"))


def forward_refusal(question: Mapping[str, Any], reshaped: Mapping[str, Any]) -> Optional[str]:
    """形を直した質問 `reshaped` が、承認の中身を変えていれば断る理由。ほかの区分の質問か、変えていなければ None。"""
    if question["source"] != SOURCE:
        return None
    changed = [name for name in reshaped if name not in _MAY_CHANGE and (name not in question or reshaped[name] != question[name])]
    if reshaped[TARGET]["title"] != question[TARGET]["title"]:
        changed.append("target/title")
    if any(fact not in reshaped["findings"] for fact in question[KEY][FACTS]):
        changed.append("findings（スクリプトが調べた事実の行）")
    return f"Issue の承認の質問では変えられない項目を変えている: {'・'.join(changed)}" if changed else None
