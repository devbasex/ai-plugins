"""回答した者の形（工程の承認ゲートの `ndf answer --by` と、プランの承認待ちの `ndf plan next --by` が共有する）。"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Optional

from ndf.contracts import facts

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


def from_lane(env: Mapping[str, str]) -> bool:
    """レーンの環境か（並列開発計画のレーンか、外のオーガナイザーのレーン）。レーンの環境からは回答できない。"""
    return bool(relay_plan(env) or env.get(facts.value("locations", "organizer", "env")))
