"""いまの利用者のビギナーモードの段階の行（`contracts/beginner/stages.json`）を返す。

段階は設定 `beginner.stage`、使うかはフィーチャートグル `features.beginner_mode` で決まる。使う側は行の値（`guard` など）を読み、
段階の名前で分岐しない。hook からも読むので、標準ライブラリだけを使う。
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf import place_paths
from ndf.core.settings import Settings

KEY, FEATURE = "beginner.stage", "beginner_mode"
# 質問の形が「選ぶだけ」の段階で、1 つの質問に置ける選択肢の数
LEAST_OPTIONS, MOST_OPTIONS = 2, 3


def read_table(name: str) -> dict[str, Any]:
    """ビギナーモードのデータ `contracts/beginner/<name>.json`。"""
    return json.loads((place_paths.CONTRACTS_DIR / "beginner" / f"{name}.json").read_text(encoding="utf-8"))


def stage_row(opened: Settings, *, in_hook: bool = False) -> Optional[dict[str, Any]]:
    """段階の行。フラグが Off か、段階を決めていなければ None。"""
    return decided_row(opened) if opened.feature(FEATURE, in_hook=in_hook) else None


def decided_row(opened: Settings) -> Optional[dict[str, Any]]:
    """フラグが On の利用者の段階の行。段階を決めていなければ None。フラグは呼ぶ側が先に引く（`ndf run` は値を工程の記録に残すため、自分で引く）。"""
    stage = opened.resolve(KEY).value
    return next((row for row in read_table("stages")["stages"] if row["stage"] == stage), None)


def is_choose_one(row: Optional[Mapping[str, Any]]) -> bool:
    """段階の行の質問の形が「選ぶだけ・1 回に 1 つ」か。段階が無ければ偽。"""
    return row is not None and row["question"] == "choose_one"


def is_beginner(row: Optional[Mapping[str, Any]]) -> bool:
    """段階の行がビギナーモードのものか（キッズモードでない）。段階が無ければ偽。"""
    return row is not None and row["mode"] == "beginner"


def kanji_until(rows: Sequence[Mapping[str, Any]], last: str) -> str:
    """漢字の表の行 `rows` の、先頭から `last` の行までの漢字の全部。"""
    end = next(i for i, row in enumerate(rows) if row["id"] == last)
    return "".join(row["chars"] for row in rows[: end + 1])
