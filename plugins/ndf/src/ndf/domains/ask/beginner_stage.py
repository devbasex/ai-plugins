"""いまの利用者のビギナーモードの段階の行（`contracts/beginner/stages.json`）を返す。

段階は設定 `beginner.stage`、使うかはフィーチャートグル `features.beginner_mode` で決まる。使う側は行の値（`guard` など）を読み、
段階の名前で分岐しない。hook からも読むので、標準ライブラリだけを使う。
"""

from __future__ import annotations

import json
from typing import Any, Optional

from ndf import place_paths
from ndf.core.settings import Settings

KEY, FEATURE = "beginner.stage", "beginner_mode"


def stage_row(opened: Settings, *, in_hook: bool = False) -> Optional[dict[str, Any]]:
    """段階の行。フラグが Off か、段階を決めていなければ None。"""
    if not opened.feature(FEATURE, in_hook=in_hook):
        return None
    stage = opened.resolve(KEY).value
    rows = json.loads((place_paths.CONTRACTS_DIR / "beginner" / "stages.json").read_text(encoding="utf-8"))["stages"]
    return next((row for row in rows if row["stage"] == stage), None)
