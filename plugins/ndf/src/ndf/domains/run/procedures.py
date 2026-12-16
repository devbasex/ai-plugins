"""`ndf run` のモード（開発方法論の 5 つの軸の値の組）と、その値から組み立てる手続きと工程（#6033）。

手続きは目的（G1〜G6）ごとの表としてデータ（`contracts/workflow/run/procedures.json`）が持ち、工程の並びは `steps.json` が持つ。
ここは表を上から引いて、当たった手続き（`steps_for`）と、その手続きのために流す工程の定義（`workflow_of`）を返すだけにする。
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.core import json_pointer
from ndf.domains.release.record_decide import glob_matches

# 軸の名前から値への組
Mode = dict[str, str]
USERS, IMPACT, ACCOUNTABILITY, SPEC_CHANGE, TIMING = "users", "impact", "accountability", "spec_change", "timing"
INITIAL, PRODUCTION = "initial", "production"
APPLIES = "applies"
BEFORE, ROUTINE = "before", "routine"
# リポジトリが設定する変更管理の設定の位置（`.ndf/project.json`）
SECTION = "/change_control"


class Procedure(NamedTuple):
    """その変更に掛ける手続き 1 つ。`left` は `ndf run` が行わず人に残すもの、`steps` は流す工程の id と重ねる値。"""

    purpose: str
    id: str
    label: str
    do: str
    left: bool
    steps: Mapping[str, Mapping[str, Any]]


def procedure_table() -> dict[str, Any]:
    return contracts.load_json("workflow/run/procedures.json")


def all_steps() -> dict[str, Any]:
    """すべての工程の定義。同時に進める数・AI に許す Tool・集計の最終工程など、工程のほかの値はどのモードでも同じ。"""
    return contracts.load_json("workflow/run/steps.json")


def decided(**values: Optional[str]) -> Mode:
    """軸の値の組。渡さない・None の軸は「分からないとき」の値にする。定型に載せられない影響なら、時期は事前にする。"""
    data = procedure_table()
    mode = {name: values.get(name) or axis["unknown"] for name, axis in data["axes"].items()}
    if mode[TIMING] == ROUTINE and mode[IMPACT] not in data["routine_impacts"]:
        mode[TIMING] = BEFORE
    return mode


def of_record(mode: Any, users: Optional[str] = None) -> Mode:
    """記録の `mode`。モードを 1 つの名前で持っていたバージョンの記録は値の組に読み替える。読めなければ ValueError。

    名前は利用者を持たない（prototype のほかは）ので、`users`（宛て先のフェーズ）で埋める。無ければ分からないときの値になる。"""
    data = procedure_table()
    if isinstance(mode, str) and mode in data["names"]:
        return decided(**{USERS: users, **data["names"][mode]})
    if isinstance(mode, dict) and all(mode.get(name) in axis["values"] for name, axis in data["axes"].items()):
        return mode
    raise ValueError(f"モード {mode} を読めない")


def mode_text(mode: Mapping[str, str]) -> str:
    """人が読むモードの 1 行（例: 利用者=作る人だけ・影響=通常）。

    利用者が初期開発なら、影響と仕様の変化は判定せず「分からないとき」の値を持つだけなので、載せずに判定していないと書く
    （載せると、文言だけの変更でも重大な変更に見える）。"""
    unjudged = (IMPACT, SPEC_CHANGE) if mode.get(USERS) == INITIAL else ()
    axes = procedure_table()["axes"]
    shown = [f"{axis['label']}={axis['values'][mode[name]]['label']}" for name, axis in axes.items() if name not in unjudged]
    if unjudged:
        shown.append(f"{'と'.join(axes[name]['label'] for name in unjudged)}は初期開発なので判定しない")
    return "・".join(shown)


def axis_choices(axis: str) -> str:
    """AI の指示に載せる、軸の値と選ぶ条件の箇条書き（重い順）。"""
    return "\n".join(f"- {name}（{v['label']}）: {v['when']}" for name, v in procedure_table()["axes"][axis]["values"].items())


def heavier_on_axis(axis: str, now: str, given: str) -> str:
    """軸 `axis` の 2 つの値のうち重い方（`values` は重い順に並ぶ）。"""
    order = list(procedure_table()["axes"][axis]["values"])
    return min(now, given, key=order.index)


def _matches_axes(when: Mapping[str, Sequence[str]], mode: Mapping[str, str]) -> bool:
    return all(mode[axis] in values for axis, values in when.items())


def steps_for(mode: Mapping[str, str]) -> Iterator[Procedure]:
    """モード `mode` の変更に掛ける手続きを、目的の順に返す。"""
    for purpose, row in procedure_table()["purposes"].items():
        for p in row["procedures"]:
            case = next((c for c in p["cases"] if _matches_axes(c["when"], mode)), None)
            if case is not None and case["do"] is not None:
                yield Procedure(purpose, p["id"], p["label"], case["do"], "left" in case, case["steps"] if "steps" in case else {})


def left_to_people(mode: Mapping[str, str]) -> list[str]:
    """`ndf run` が行わず、人に残る手続きの 1 行ずつ（承認の材料に載せる）。"""
    return [f"{p.purpose} {p.label}: {p.do}" for p in steps_for(mode) if p.left]


def workflow_of(mode: Mapping[str, str]) -> dict[str, Any]:
    """モード `mode` の工程の定義。手続きが選んだ工程と、工程の `when` が当たる工程だけを、`steps.json` の順に残す。

    `order` は残さなかった工程も含む並びで、見直しで消えた工程の次に進む工程を決めるのに使う。"""
    base = all_steps()
    overlays: dict[str, dict[str, Any]] = {}
    for procedure in steps_for(mode):
        for step, values in procedure.steps.items():
            overlays.setdefault(step, {}).update(values)
    steps = [
        {**s, **(overlays[s["id"]] if s["id"] in overlays else {})}
        for s in base["steps"]
        if s["id"] in overlays or ("when" in s and _matches_axes(s["when"], mode))
    ]
    return {**base, "steps": steps, "order": [s["id"] for s in base["steps"]]}


def step_after(workflow: Mapping[str, Any], step: str) -> Optional[str]:
    """工程 `step` の次に流す工程。`step` がこの定義に残っていなくても、並びの位置で決める。最後なら None。"""
    order = workflow["order"]
    after = set(order[order.index(step) + 1 :])
    return next((s["id"] for s in workflow["steps"] if s["id"] in after), None)


def change_control(project: Mapping[str, Any], key: str) -> list[Any]:
    """`.ndf/project.json` の中身 `project` の変更管理の設定のうち、一覧の項目 `key`。無ければ空。"""
    return list(json_pointer.value_of(project, f"{SECTION}/{key}", []))


def touched_controls(project: Mapping[str, Any], files: Sequence[str]) -> list[str]:
    """変えるファイル `files` に当たる、説明責任のある所の統制の名前（設定の順）。設定が無ければ空。"""
    return [r["control"] for r in change_control(project, "accountability") if any(glob_matches(g, f) for g in r["paths"] for f in files)]
