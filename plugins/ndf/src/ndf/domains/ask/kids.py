"""キッズモードの子どものセッションの指示を、設定 `kids.stage`（段）と `kids.kanji`（使ってよい字の表）から作る（#7509・#7512）。

設計は docs/ndf/detail/beginner-mode.md の「子どものセッションの指示」。段ごとの決まりと文の型は `contracts/kids/writing.json`、
どの段にも同じ守りの指示（#7513）は `contracts/kids/safety.json` が持つ。
ここは値を入れるだけで、段の名前で分岐しない。
hook から読むので、標準ライブラリだけを使う。
"""

from __future__ import annotations

import json
from typing import Optional

from ndf import place_paths
from ndf.core.settings import Settings, definition, shape_error
from ndf.domains.ask.beginner_stage import kanji_until, read_table

STAGE, KANJI = "kids.stage", "kids.kanji"


def stage_refusal(opened: Settings) -> Optional[str]:
    """段か、段があるときの字の表に、受けられない値が書いてあればその理由。

    `Settings.resolve` は環境変数の形の違う値を無視するが、無視すると大人向けの文が子どもに届くので、ここで断る。"""
    wrong = _wrong_value(opened, STAGE)
    if wrong is None and opened.resolve(STAGE).value is not None:
        wrong = _wrong_value(opened, KANJI)
    return wrong


def _wrong_value(opened: Settings, key: str) -> Optional[str]:
    found = definition(key)
    for one in opened.written(found):
        wrong = shape_error(one.value, found.schema) if one.scope in found.rules.scopes else None
        if wrong is not None:
            return f"{one.path} の {key} の値 {str(one.value)[:40]!r} は受けられない（{wrong}）"
    return None


def child_instructions(opened: Settings) -> str:
    """子どものセッションの指示。段が無ければ空。"""
    stage = opened.resolve(STAGE).value
    if stage is None:
        return ""
    form, safety = _table("writing"), _table("safety")
    row = next(r for r in form["stages"] if r["stage"] == stage)
    kanji = opened.resolve(KANJI).value or kanji_until(read_table("kanji")["rows"], row["kanji"])
    lines = [
        form["tone"].format(tone=row["tone"]),
        form["sentence"].format(sentence=row["sentence"]),
        form["reading"],
        form["as_is"],
        form["build"],
        form["quiet"],
        form["support"].format(support=row["support"]),
        *([row["support_meaning"]] if row["support_meaning"] else []),
        *form["manner"],
        form["kanji"].format(kanji=kanji),
    ]
    head = form["head"].format(stage=stage, label=row["label"])
    guards = (one["rule"] for one in safety["rules"])
    return "\n".join([head, *(f"- {line}" for line in lines), safety["head"], *(f"- {line}" for line in guards)])


def _table(name: str) -> dict:
    return json.loads((place_paths.CONTRACTS_DIR / "kids" / f"{name}.json").read_text(encoding="utf-8"))
