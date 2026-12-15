"""回答した者の形（承認の記録が持つ値）。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Optional

# 利用者が直に回答たときの値
HUMAN = "human"


def relay_plan(env: Mapping[str, str]) -> Optional[str]:
    """計画のレーンの会話が持つ並列開発計画の名前（中継のハブが `spawn --plan` の値を環境へ入れる）。レーンでなければ None。"""
    return env.get("NDF_RELAY_PLAN")


# レーンの conductor がターンを終えてよいことを示す文（#5350 の決定 2）。自分では進められない待ちに入った NDF のコマンドが
# 結果の要約の末尾に置き、レーンの `/goal` の終わりの条件と hook の `stop-wait` も同じ文を読む（hook が読めるのでここに置く）
TURN_END = "応答を終える（耐久ワークフローが起動し直す）"
