"""`ndf supervisor` の判断のうち、AI に問うことが材料にあるかを決める（#7473）。

- 指示（`workflow/queue/judge.md`）の `<!-- need: 名前 -->` の行の次の項目は、その判断の材料が無ければ指示から除く（`needed_only`）。
  名前と、材料があるかの決まりは `NEEDS` が持つ
- バージョンを出す判断を問わない間は、リリースの材料（`RELEASE_MATERIALS`）も渡さない（`asked_only`。#7501）
- AI を呼ばずに済ませる判断は `judge_skip` が決める
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any

from ndf.domains.queue import start_waits, theme_files, themes
from ndf.domains.queue.judge_materials import ENVIRONMENTS, UNCHANGED, release_disabled
from ndf.domains.queue.shape import (
    APPROVALS,
    ESCALATED,
    HOLDS,
    RELEASE_STOP,
    REPEATED,
    STOCKTAKE_PENDING,
    THEMES,
    WAITS,
)

_ITEM = re.compile(r"^<!-- need: (\w+) -->\n(\d+\. .*\n(?:   .*\n)*)", re.MULTILINE)
_OMITTED = "番号の抜けた項目は、判断の材料が無いので指示を省いた。その項目の回答の欄は、空の配列・null・false のうち形に合うものにする。\n"
_HEAD = "判断と、材料にする値:\n\n"


# 材料の、「まだ出さない」に添えた条件が満ちず、前の判断の後の変更も起点の量に届かないことを示す項目（`settle_release.stop_marks`）
RELEASE_QUIET = "release_quiet"
# 材料の、「まだ出さない」に添えた条件が満ちたことを示す項目（この判断が、もう一度出すかを決める）
STOP_MET = "release_stop_met"
# バージョンを出す判断だけが読む材料
UNRELEASED = "unreleased"
RELEASE_MATERIALS = (UNRELEASED, "downstream")


def may_release(told: Mapping[str, Any]) -> bool:
    """バージョンを出す判断が計画に効くか。版上げの PR を作らないリポジトリと、人の「まだ出さない」が条件なしで残る間・条件付きで残り変更が
    少ない間（`RELEASE_QUIET`）は、要望が無ければ効かない。"""
    stop = told["plan"][RELEASE_STOP]
    return bool(told["wishes"]) or not (release_disabled(told) or RELEASE_QUIET in told or (stop is not None and stop["until"] is None))


# 指示の項目の名前 → 材料（`judge_diff.changed` の後のもの）に、その判断で見るものがあるか
NEEDS: Mapping[str, Callable[[Mapping[str, Any]], bool]] = {
    "to_settle": lambda told: any(told["plan"][key] for key in ("stuck", ESCALATED, REPEATED)) or bool(told["ndf_faults"]),
    "release": may_release,
    "wish": lambda told: bool(told["wishes"]),
    "replies": lambda told: bool(told["wishes"] or told["plan"][APPROVALS] or told["plan"][HOLDS]),
    "ndf_bugs": lambda told: bool(told["ndf_faults"] or told["foreign"]),
    "decide": lambda told: any(map(start_waits.decisions_of, told["plan"][WAITS])),
    "to_check": lambda told: bool(told[ENVIRONMENTS]) and any(map(start_waits.human_work_of, told["plan"][WAITS])),
    "stocktake_left": lambda told: bool(told["plan"][STOCKTAKE_PENDING]),
    "themes": lambda told: bool(told[THEMES] or told[themes.UNKNOWN] or THEMES in told[UNCHANGED]),
    "clashes": lambda told: bool(told[theme_files.UNKNOWN]),
}


def needed_only(prompt: str, told: Mapping[str, Any]) -> str:
    """指示 `prompt` から、材料 `told` に見るものが無い判断の項目を除いた文。計画の行を持たない材料なら、項目を除かない。"""
    whole = "plan" not in told
    out = _ITEM.sub(lambda item: item[2] if whole or NEEDS[item[1]](told) else "", prompt)
    return out if len(out) == len(_ITEM.sub(r"\2", prompt)) else out.replace(_HEAD, _HEAD + _OMITTED, 1)


def asked_only(told: Mapping[str, Any]) -> dict[str, Any]:
    """材料 `told` から、問わない判断だけが読む材料（リリースの材料）を除いたもの。"""
    hidden = RELEASE_MATERIALS if "plan" in told and not may_release(told) else ()
    return {key: value for key, value in told.items() if key not in hidden}
