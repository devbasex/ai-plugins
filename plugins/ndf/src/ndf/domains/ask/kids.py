"""キッズモードの子どものセッションの指示を、設定 `kids.stage`（段）と `kids.kanji`（使ってよい字の表）から作る（#7509・#7512）。

設計は docs/ndf/detail/beginner-mode.md の「子どものセッションの指示」。段ごとの決まりと文の型は `contracts/kids/writing.json`、
どの段にも同じ守りの指示（#7513）は `contracts/kids/safety.json` が持つ。
ここは値を入れるだけで、段の名前で分岐しない。
hook から読むので、標準ライブラリだけを使う。

子どものセッションの質問と承認の宛て先（子どもか見守る人か）も、ここだけが決める（#7510。同じ文書の「承認の受け持ち」）。子どもに出してよい区分は
`contracts/kids/audience.json` が持ち、そこに無いものはすべて見守る人宛てにする。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, Optional

from ndf import place_paths
from ndf.core.settings import Settings, definition, shape_error
from ndf.domains.ask.beginner_stage import kanji_until, read_table

STAGE, KANJI = "kids.stage", "kids.kanji"
# 質問と承認の行が宛て先を持つ項目の名前と、その値
AUDIENCE, CHILD, GUARDIAN = "audience", "child", "guardian"
# 子どもの作品の中で戻せること（マージする・前のバージョンに戻す・やり直す）の質問の区分
OWN_WORK = "ndf-ask:own-work"
GUARDIAN_ONLY = "見守る人宛ての承認なので、見守る人の回答だけを受ける（見守る人の回答は `--guardian` を付けて、AI の外から渡す）"


def stage_refusal(opened: Settings) -> Optional[str]:
    """段か、段があるときの字の表に、受けられない値が書いてあればその理由。

    `Settings.resolve` は環境変数の形の違う値を無視するが、無視すると大人向けの文が子どもに届くので、ここで断る。"""
    wrong = _wrong_value(opened, STAGE)
    if wrong is None and opened.resolve(STAGE).value is not None:
        wrong = _wrong_value(opened, KANJI)
    return wrong


def is_child_session(opened: Settings) -> bool:
    """子どものセッションか。受けられない段の値が書いてあるときも、大人のセッションとして扱わない。"""
    return opened.resolve(STAGE).value is not None or _wrong_value(opened, STAGE) is not None


def may_ask_child(source: Optional[str]) -> bool:
    """区分 `source`（無ければ None）の質問を子どもに出してよいか。"""
    return source in _contract("audience")["child_sources"]


def audience_of(opened: Settings, source: Optional[str]) -> Optional[str]:
    """区分 `source` の質問の宛て先。子どものセッションでなければ None。"""
    if not is_child_session(opened):
        return None
    return CHILD if may_ask_child(source) else GUARDIAN


def is_for_guardian(row: Mapping[str, Any]) -> bool:
    """質問か承認の行が見守る人宛てか。"""
    return row.get(AUDIENCE) == GUARDIAN


def _contract(name: str) -> dict[str, Any]:
    return json.loads((place_paths.CONTRACTS_DIR / "kids" / f"{name}.json").read_text(encoding="utf-8"))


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
    form, safety = _contract("writing"), _contract("safety")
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
        form["asking"],
        form["kanji"].format(kanji=kanji),
    ]
    head = form["head"].format(stage=stage, label=row["label"])
    guards = (one["rule"] for one in safety["rules"])
    return "\n".join([head, *(f"- {line}" for line in lines), safety["head"], *(f"- {line}" for line in guards)])
