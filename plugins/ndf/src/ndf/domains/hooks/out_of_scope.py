"""範囲外の Issue の決まり（見つけたその場で、すぐ直す・起票する・範囲に入れる・何もしないを決める）を、役ごとに渡す（#7568）。

決まりの文の SSOT は `contracts/workflow/out_of_scope.md` の 1 つで、どの役にも `rule_text` で読んだ同じ文を渡す。

| 役 | 渡し方 |
| --- | --- |
| オーガナイザー・バトラー | SessionStart の hook（`hooks.guards.organizer`）が会話へ入れる |
| ワーカー | コードを書く工程とレビューの工程の指示の `{out_of_scope_rule}`（`run.skill_files`） |
| レフェリー | 設定 `SETTING` が真のときだけ、判断の指示の末尾に足す（`referee_section`） |

ワーカーとレフェリーは起票せず、見つけたものを回答の `KEY` の行（`what`・`where`・`why`・`action`）で返し、オーガナイザーが起票するかを決める。
hook が読むので、標準ライブラリと `ndf.identity` だけを使う。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ndf import identity

RULE_FILE = "contracts/workflow/out_of_scope.md"
# ワーカーとレフェリーの回答・`ndf run` の記録・計画の事象で、見つけた範囲外の Issue を表す語
KEY = "out_of_scope"
# レフェリーの指示に決まりを入れるかの設定のキー
SETTING = "queue.judge_out_of_scope"
_REFEREE_NOTE = "この判断では、直しも起票もしない。決めたことは回答の out_of_scope に書く（起票するかはオーガナイザーが決める）。"


def rule_text() -> str:
    """決まりの文（末尾の改行を除く）。"""
    return (identity.load().root / RULE_FILE).read_text(encoding="utf-8").strip()


def referee_section() -> str:
    """レフェリーの指示の末尾に足す文。設定を読まないので、決まりのありとなしを比べる呼び出しも同じ文を足せる。"""
    return f"\n\n{rule_text()}\n\n{_REFEREE_NOTE}\n"


def found_in(told: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
    """AI の回答か `ndf run` の記録 `told` にある、見つけた範囲外の Issue。欄が無い・null（書かない工程と前のバージョン）なら空。"""
    rows = told.get(KEY)
    return () if rows is None else tuple(rows)


def shown_line(row: Mapping[str, Any]) -> str:
    """見つけた 1 件を、オーガナイザーが読む 1 行にする。"""
    text = f"{row['action']}: {row['what']}（見つけた場所: {row['where']}。範囲外とした理由: {row['why']}）"
    return " ".join(text.split())
