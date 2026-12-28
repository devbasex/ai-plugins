"""`ndf supervisor` の判断のうち、AI に問うことが材料にあるかを決める（#7473）。

- 指示（`workflow/queue/judge.md`）の `<!-- need: 名前 -->` の行の次の項目は、その判断の材料が無ければ指示から除く（`needed_only`）。
  名前と、材料があるかの決まりは `NEEDS` が持つ
- 起点がキューが空いたことだけで、流せる候補も捌くものも無ければ、キューは空のままと決まるので、AI を呼ばない（`nothing_to_judge`）
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any

from ndf.domains.queue import start_waits, theme_files, themes, trigger
from ndf.domains.queue.events import STOCKTAKE
from ndf.domains.queue.judge_materials import ENVIRONMENTS, UNCHANGED, release_disabled
from ndf.domains.queue.pairs import PAIRS
from ndf.domains.queue.shape import (
    APPROVALS,
    ESCALATED,
    HOLDS,
    RELEASE_STOP,
    REPEATED,
    STOCKTAKE_PENDING,
    THEMES,
    VERIFYING,
    WAITS,
)

_ITEM = re.compile(r"^<!-- need: (\w+) -->\n(\d+\. .*\n(?:   .*\n)*)", re.MULTILINE)
_OMITTED = "番号の抜けた項目は、判断の材料が無いので指示を省いた。その項目の回答の欄は、空の配列・null・false のうち形に合うものにする。\n"
_HEAD = "判断と、材料にする値:\n\n"


def _may_release(told: Mapping[str, Any]) -> bool:
    """バージョンを出す判断が計画に効くか。版上げの PR を作らないリポジトリと、人の「まだ出さない」が条件なしで残る間は、要望が無ければ効かない。"""
    stop = told["plan"][RELEASE_STOP]
    return bool(told["wishes"]) or not (release_disabled(told) or (stop is not None and stop["until"] is None))


# 指示の項目の名前 → 材料（`judge_diff.changed` の後のもの）に、その判断で見るものがあるか
NEEDS: Mapping[str, Callable[[Mapping[str, Any]], bool]] = {
    "to_settle": lambda told: any(told["plan"][key] for key in ("stuck", ESCALATED, REPEATED)) or bool(told["ndf_faults"]),
    "release": _may_release,
    "wish": lambda told: bool(told["wishes"]),
    "replies": lambda told: bool(told["wishes"] or told["plan"][APPROVALS] or told["plan"][HOLDS]),
    "ndf_bugs": lambda told: bool(told["ndf_faults"] or told["foreign"]),
    "decide": lambda told: any(map(start_waits.decisions_of, told["plan"][WAITS])),
    "to_check": lambda told: bool(told[ENVIRONMENTS]),
    "stocktake_left": lambda told: bool(told["plan"][STOCKTAKE_PENDING]),
    "themes": lambda told: bool(told[THEMES] or told[themes.UNKNOWN] or THEMES in told[UNCHANGED]),
    "clashes": lambda told: bool(told[theme_files.UNKNOWN]),
}


def needed_only(prompt: str, told: Mapping[str, Any]) -> str:
    """指示 `prompt` から、材料 `told` に見るものが無い判断の項目を除いた文。計画の行を持たない材料なら、項目を除かない。"""
    whole = "plan" not in told
    out = _ITEM.sub(lambda item: item[2] if whole or NEEDS[item[1]](told) else "", prompt)
    return out if len(out) == len(_ITEM.sub(r"\2", prompt)) else out.replace(_HEAD, _HEAD + _OMITTED, 1)


def _has_candidate(materials: Mapping[str, Any]) -> bool:
    """材料の Issue に、キューへ入れれば流せるものがあるか。条件待ち・確かめ待ち・流している・人へ問うている・子を持つ Issue は、入れても流れない。"""
    plan = materials["plan"]
    still = {row["issue"] for row in (*plan[WAITS], *materials[VERIFYING], *plan["asks"])} | set(plan["running"])
    return any(i["number"] not in still and not i["sub_issues"]["total"] for i in materials["issues"])


def nothing_to_judge(materials: Mapping[str, Any], told: Mapping[str, Any]) -> bool:
    """起点がキューが空いたことだけで、AI に問うことが無いか。`told` は材料 `materials` のうち前の判断から変わった分。

    変わった Issue・条件待ち・確かめ待ちの行が 1 つでもあれば、閉じる・依存を足すなどの判断が要り得るので偽。"""
    if "plan" not in materials or materials["reasons"] != [trigger.event_reason(trigger.QUEUE_FREED)] or materials[STOCKTAKE]:
        return False
    changed = (told["issues"], told[VERIFYING], told["plan"][WAITS], told["plan"]["stuck"], told.get(PAIRS))
    asked = ("release", "wish", "stocktake_left", "clashes")
    return not (any(changed) or told[themes.UNKNOWN] or any(NEEDS[name](told) for name in asked) or _has_candidate(materials))
