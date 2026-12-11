"""重さの 3 つの軸のテスト用の値（#5271）。相手役は重さを書かず、軸を書く。重さは表（`severity_decide`）が決める。"""

from __future__ import annotations

from typing import Any

from ndf.domains.crossreview import severity_decide

# 表のとおりに決まる軸の値。critical は戻せない損失、major は主な流れの誤り、minor は稀な場合、nit は表現だけ
_AXES: dict[str, dict[str, Any]] = {
    "critical": {"effect": "loss", "where": "main", "defenses": 0, "repro": "落ちるテスト", "design_fault": "contradicts"},
    "major": {"effect": "wrong", "where": "main", "defenses": 0, "repro": "落ちるテスト", "design_fault": "contradicts"},
    "minor": {"effect": "wrong", "where": "rare", "defenses": 0},
    "nit": {"effect": "wording", "where": "main", "defenses": 0},
}

# 設計 PR でない起動の重さの材料
CTX = severity_decide.Context(severity_decide.load_severity_table(), False)
# 設計 PR の重さの材料
DESIGN_CTX = severity_decide.Context(severity_decide.load_severity_table(), True)


def axes(severity: str | None) -> dict[str, Any]:
    """表を引くと `severity` の重さになる軸と証拠の値（相手役の指摘に足す）。`None` なら軸を書かない指摘。"""
    return {} if severity is None else dict(_AXES[severity])
