"""モデルと effort の選択肢の表（`model_choice.table`）の、同梱の値の一部を替えたもの。"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from ndf.adapters import model_choice as mc

# 差し替える前の、同梱の表を読む処理
BUNDLED = mc.table


def overlaid(experiments: Mapping[str, Any]) -> mc.Table:
    """同梱の表に、書いたキー（`enabled`・`allocation`・`stages` の工程とランタイムの `arms`）だけを重ねる。"""
    base = BUNDLED()
    arms = {stage: dict(by) for stage, by in base.arms.items()}
    for stage, spec in experiments.get("stages", {}).items():
        arms[stage].update({runtime: tuple(a) for runtime, a in spec["arms"].items()})
    allocation = {**base.allocation, **experiments.get("allocation", {})}
    return replace(base, enabled=experiments.get("enabled", base.enabled), allocation=allocation, arms=arms)
