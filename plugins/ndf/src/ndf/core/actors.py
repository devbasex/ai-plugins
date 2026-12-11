"""回答した者の形（工程の承認ゲートの `ndf answer --by` と、プランの承認待ちの `ndf plan next --by` が共有する）。"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Optional

# 人・conductor・organizer・サービス（`service:<主体>`）
ACTORS = re.compile(r"^(human|conductor|organizer|service):[A-Za-z0-9._@/-]+$|^(human|conductor|organizer)$")
# 利用者が直に回答たときの値
HUMAN = "human"


def invalid_message(by: str) -> str:
    """回答した者の形が違うときの文面。"""
    return f"回答した者 {by} の形が違う（human・conductor・organizer か service:<主体>）"


def relay_plan(env: Mapping[str, str]) -> Optional[str]:
    """計画のレーンの会話が持つ並列開発計画の名前（中継のハブが `spawn --plan` の値を環境へ入れる）。レーンでなければ None。"""
    return env.get("NDF_RELAY_PLAN")


# レーンの conductor がターンを終えてよいことを示す文（#5350 の決定 2）。自分では進められない待ちに入った NDF のコマンドが
# 結果の要約の末尾に置き、レーンの `/goal` の終わりの条件と hook の `stop-wait` も同じ文を読む（hook が読めるのでここに置く）
TURN_END = "応答を終える（耐久ワークフローが起動し直す）"


def ending_turn(summary: str) -> str:
    """要約の末尾にターンを終える文（`TURN_END`）を足した文。"""
    return f"{summary}。{TURN_END}"
