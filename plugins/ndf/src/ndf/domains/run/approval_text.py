"""Issue の本文から、承認の前にマージしないと求める文を読む（#6334）。

ラベル `ndf: approve-before-merge` を付け忘れても、本文か受け入れ条件に書いた求めで承認を待つためである。
引用や説明の文も区別せず、求めに読める形があれば当てる。読めるのは日本語と英語だけで、ほかの言語ではラベルを付ける。
ただし「承認の後にマージした」のような済んだ出来事の記録は当てない。承認は先頭のコミットに結び付くので、誤読は衝突を解くたびの
聞き直しになる（#6359）。誤読を読んだ人が見分けられるよう、当たった文を返す。
この Issue と別の番号を名指しした文（例「リリースの PR #12 は利用者の承認を待っているので、マージしない」）は、その番号についての文なので当てない。
求めの後に打ち消しの文（例「この Issue への指示ではない。無効とする」）があれば、それより前の求めを当てない。誤読を本文の追記で直せるようにするためである（#6390）。
"""

from __future__ import annotations

import re
from typing import Optional

# 文の途中の改行。見出し・箇条書き・表・引用・空行の前の改行は区切りとして残す
_SOFT_BREAK = re.compile(r"\n(?!\s*(?:[-*+#|>]|\d+[.)]|\n|$))")
# マージが済んだことを書く語尾（例「マージした」「マージ済み」「マージも済んだ」）
_DONE_NOT = r"(?![をもは]?(?:した(?!い)|しました|済|された|されて|してい))"
_ASKS = re.compile(
    "|".join(
        (
            # 承認の前に（承認なしで）マージしない
            r"承認[^\n]{0,60}マージ[^\n]{0,6}(?:ない|ません|せず|禁止|不可)",
            r"マージ[^\n]{0,6}(?:ない|ません|せず|禁止|不可)[^\n]{0,30}承認",
            # 承認を得るまで・得てから・得た後にマージする。「承認の後のマージ」と「マージした」「マージ済み」は出来事の記録なので当てない
            r"承認[^\n]{0,12}(?:まで|てから|後(?!の)|たら|待っ|待つ)[^\n]{0,40}マージ" + _DONE_NOT,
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

# マージの前に決めることを求める `decide:` の行。「マージ前の値」のような、判断の時期でない言い方は当てない
_BEFORE_MERGE = re.compile(
    r"マージ(?:する|の|より)?前(?:に|まで|の(?:判断|承認|確認))|\bbefore\b[^\n]{0,30}\bmerg",
    re.IGNORECASE,
)

# 番号の名指し: `#12` と、Issue か PR の URL の末尾の番号
_NUMBERS = re.compile(r"#(\d+)|/(?:pull|issues)/(\d+)")
# 前の求めを打ち消す文（例「この Issue への指示ではない。無効とする」）
_ANNULS = re.compile(
    r"(?:指示|求め|指定)では(?:ない|ありません)|無効(?:とする|にする|とします|にします)"
    r"|\b(?:is|are) not (?:an )?instructions?\b|\bdisregard\b",
    re.IGNORECASE,
)


def _names_other(line: str, number: int) -> bool:
    """行が、この Issue `number` と別の番号を名指ししているか。"""
    return any(int(a or b) != number for a, b in _NUMBERS.findall(line))


def asks_before_merge(row: str) -> bool:
    """作った AI が残した `decide:` の行の文 `row` が、マージの前の判断を求めているか（#7958）。"""
    return bool(_BEFORE_MERGE.search(row) or _ASKS.search(row))


def without_asks(text: str, number: int) -> str:
    """`text` から、Issue `number` の承認の前にマージしないと求める文を除いた文。求めが無ければそのまま（#6587）。"""
    if asking_line(text, number) is None:
        return text
    kept = []
    for line in _SOFT_BREAK.sub(" ", text.replace("\r\n", "\n")).split("\n"):
        if asking_line(line, number) is not None:
            line = "".join(s for s in re.split(r"(?<=。)", line) if asking_line(s, number) is None)
            if not line.strip() or asking_line(line, number) is not None:  # 文の境をまたぐ求めは、行ごと除く
                continue
        kept.append(line)
    return "\n".join(kept).strip()


def asking_line(body: Optional[str], number: int) -> Optional[str]:
    """Issue `number` の本文 `body` のうち、承認の前にマージしないことを求めている行（前後の空白を除く）。求めが無いか本文が無ければ None。
    別の番号を名指しした行は当てず、打ち消しの文があればそれより前の求めを当てない（#6390）。"""
    if not body:
        return None
    asked: Optional[str] = None
    for line in _SOFT_BREAK.sub(" ", body.replace("\r\n", "\n")).split("\n"):
        if _ANNULS.search(line):
            asked = None
        elif asked is None and _ASKS.search(line) and not _names_other(line, number):
            asked = line.strip()
    return asked
