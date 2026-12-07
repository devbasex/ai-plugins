"""`after` の参照の解決（#4550）: 作業の名前で指した `after` を行のキーへ置き換え、中止した行を指す値を案内付きで断る。

計画のステートマシン（`ndf.progress.plan`）のレーンの追加・変更が、保存済みの計画（`PlanView`）と行から読む。書き込みは持たない。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Optional

from ndf.progress import lane


def resolve_after(
    refs: Sequence[str], works: Mapping[str, Mapping[str, str]], gone: Optional[Mapping[str, Mapping[str, str]]] = None
) -> tuple[list[str], list[str]]:
    """`after` のうち作業のレーン（`works` のレーン → 作業の名前 → 行のキー）を指す `<レーン>/<作業の名前>` を行のキーへ置き換える。

    作業のレーンでは `/` の後ろを常に作業の名前として読む（行のキーでは指せない）。ほかのレーンを指す値とレーン全体を指す値は
    そのまま残す。`gone`（レーン → 中止した行の作業の名前 → 案内の文）に当たる値は、中止した行を指すので断り、案内を添える。
    置き換えた並びと誤りを返す。
    """
    out, errs = [], []
    for ref in refs:
        name, _, rest = ref.partition("/")
        key = works[name].get(rest) if rest and name in works else None
        hint = gone[name].get(rest) if rest and gone is not None and name in gone else None
        if hint is not None and key is None:
            errs.append(f"after の先 {ref} は中止した行を指す。{hint}（I21）")
        elif rest and name in works and key is None:
            errs.append(f"after の先 {ref} がレーンの作業に無い（I21）")
        out.append(ref if key is None else f"{name}/{key}")
    return out, errs


def works_by_lane(view: lane.PlanView, rows: lane.Lanes) -> dict[str, dict[str, str]]:
    """保存済みの、スプリント実行計画を指すレーンごとの、中止していない行の作業の名前 → 行のキー。

    中止した行は after を満たしたとみなされるので、名前で指せる先から外す（`--replace` で移した作業を元のレーンの名前で
    指すと、移した先の作業を待たずに起動するため。#4550）。
    """
    pointing = [name for name, spec in view.lanes.items() if spec.sprint_plan is not None]
    return {name: {r.work: r.key for r in rows[name] if r.work is not None and r.state != lane.CANCELLED} for name in pointing}


def gone_works(view: lane.PlanView, rows: lane.Lanes) -> dict[str, dict[str, str]]:
    """スプリント実行計画を指すレーンごとの、中止した行の作業の名前 → 案内の文。

    同じ課題の集まりを持つ終わっていない作業の行が別のレーンにあれば（`--replace` で移した先）、その `<レーン>/<作業の名前>` を案内する。
    """
    pointing = _pointing_lanes(view)
    out: dict[str, dict[str, str]] = {}
    for name in pointing:
        for r in rows[name]:
            if r.work is None or r.state != lane.CANCELLED:
                continue
            moved = _moved_to(r, name, pointing, rows)
            out.setdefault(name, {})[r.work] = f"作業は {', '.join(moved)} へ移したので、そちらを指す" if moved else "この作業は中止した"
    return out


def _pointing_lanes(view: lane.PlanView) -> list[str]:
    """スプリント実行計画を指すレーンの名前（計画の並びの順）。"""
    return [name for name, spec in view.lanes.items() if spec.sprint_plan is not None]


def _moved_to(row: lane.LaneRow, name: str, pointing: Sequence[str], rows: lane.Lanes) -> list[str]:
    """中止した行 `row`（レーン `name`）の作業の移し先。同じ課題の集まりを持つ終わっていない作業の行の `<レーン>/<作業の名前>`。"""
    return [f"{n}/{m.work}" for n in pointing if n != name for m in rows[n] if m.work is not None and m.live and m.issues() == row.issues()]
