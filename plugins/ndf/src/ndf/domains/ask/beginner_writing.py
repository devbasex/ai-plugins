"""人へ届く文の書き方の指示を、段階の行から作る（#6701。設計は docs/ndf/detail/beginner-mode.md の「AI への指示」）。

型は `contracts/beginner/writing.json` が持ち、ここは段階の行・言い換えの辞書・漢字の表の値を入れるだけで、段階の名前で分岐しない。
hook から読むので、標準ライブラリだけを使う。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ndf.domains.ask.beginner_stage import kanji_until, read_table


def writing_text(row: Mapping[str, Any]) -> str:
    """段階の行 `row` の書き方の指示。"""
    form = read_table("writing")
    kanji = kanji_until(read_table("kanji")["rows"], row["kanji"])
    lines = [
        form["style"],
        None if row["sentence_max"] is None else form["sentence"].format(sentence_max=row["sentence_max"]),
        form["terms"][row["terms"]].format(words="、".join(_written_words(row["terms"]))),
        form["question"][row["question"]],
        form["records"],
        form["kanji"].format(kanji=kanji),
    ]
    return "\n".join([form["head"].format(stage=row["stage"]), *(f"- {line}" for line in lines if line is not None)])


def _written_words(terms: str) -> list[str]:
    """辞書の語を、段階の書き方で書いた例。語を残さない書き方なら、どの語の言い換えかを前に添える。"""
    data = read_table("plain-words")
    use, form = data["forms"][terms]["use"], data["forms"][terms]["form"]
    shown = form if "{word}" in form else f"{{word}} → {form}"
    return [shown.format(plain=word[use], word=word["word"]) for word in data["words"] if use in word]
