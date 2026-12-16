"""Issue の本文から、承認の前にマージしないと求める文を読む（#6334）。

ラベル `ndf: approve-before-merge` を付け忘れても、本文か受け入れ条件に書いた求めで承認を待つためである。
読み違えても承認を 1 回多く待つだけなので、引用や説明の文も区別せず、求めに読める形があれば真にする。
読めるのは日本語と英語だけで、ほかの言語ではラベルを付ける。
"""

from __future__ import annotations

import re
from typing import Optional

# 文の途中の改行。見出し・箇条書き・表・引用・空行の前の改行は区切りとして残す
_SOFT_BREAK = re.compile(r"\n(?!\s*(?:[-*+#|>]|\d+[.)]|\n|$))")
_ASKS = re.compile(
    "|".join(
        (
            # 承認の前に（承認なしで）マージしない
            r"承認[^\n]{0,60}マージ[^\n]{0,6}(?:ない|ません|せず|禁止|不可)",
            r"マージ[^\n]{0,6}(?:ない|ません|せず|禁止|不可)[^\n]{0,30}承認",
            # 承認を得るまで・得てから・得た後にマージする。「承認の後のマージ」は出来事の説明に多いので当てない
            r"承認[^\n]{0,12}(?:まで|てから|後(?!の)|たら|待っ|待つ)[^\n]{0,40}マージ",
            # マージの前に承認を得る
            r"マージ[^\n]{0,6}前[^\n]{0,30}承認",
            r"マージ[^\n]{0,30}承認[^\n]{0,6}待[つっ]",
            r"\b(?:not|never|don['’]t|no)\b[^\n]{0,40}\bmerg[^\n]{0,60}\b(?:until|before|without|unless)\b[^\n]{0,60}\bapprov",
            r"\bmerg[^\n]{0,30}\b(?:after|once|when)\b[^\n]{0,60}\bapprov",
            r"\bapprov\w*\s[^\n]{0,60}\b(?:before|prior to)\b[^\n]{0,30}\bmerg",
            r"\bbefore\b[^\n]{0,30}\bmerg[^\n]{0,60}\bapprov",
            # 人の承認そのものを求める、まだ満たしていない条件（例「- [ ] オーナーが承認している」）
            r"^\s*[-*+] \[ \] [^\n]{0,60}承認(?:している|した|済み(?:である)?|を(?:得|受け)(?:ている|た))[。.]?\s*$",
            r"^\s*[-*+] \[ \] [^\n]{0,60}\b(?:has|have|is|are) (?:been )?approved(?: (?:it|this|the [^\n]{1,30}))?[.]?\s*$",
        )
    ),
    re.IGNORECASE | re.MULTILINE,
)


def asks_approval(body: Optional[str]) -> bool:
    """本文 `body` が、承認の前にマージしないことを求めているか。本文が無ければ偽。"""
    if not body:
        return False
    return _ASKS.search(_SOFT_BREAK.sub(" ", body.replace("\r\n", "\n"))) is not None
