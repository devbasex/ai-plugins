"""工程の基準の組（`model_choice.bases`）の、同梱の値の一部を替えたもの。"""

from __future__ import annotations

from collections.abc import Mapping

from ndf.adapters import model_choice as mc

# 差し替える前の、同梱の表を読む処理
BUNDLED = mc.bases


def based(changes: Mapping[str, Mapping[str, Mapping[str, str]]]) -> dict[str, dict[str, Mapping[str, str]]]:
    """同梱の基準の組に、書いた工程とランタイムの組だけを重ねる。"""
    return {stage: {**by, **changes.get(stage, {})} for stage, by in BUNDLED().items()}
