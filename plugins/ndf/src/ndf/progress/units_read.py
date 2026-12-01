"""工程「実装」の単位の経路が、実装計画と設定を読んで単位の並びの材料を作る。

`ndf.progress.units_invoke` が開始前の確かめで使う（`units_invoke` の行数の上限のため分けた）。`units_invoke` を読み込まない。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple

from ndf.adapters.git import Git
from ndf.contracts import facts
from ndf.core.issue_docs import plan_issues
from ndf.core.plan import units_files
from ndf.core.plan.review_units_decide import PlanDoc, Unit, has_units
from ndf.progress import refactor_values

# 単位の PR で待つチェックの設定のキー（`workflow` の下。書かなければ `ci.required_checks` を読む。#4369 の決定 13）
UNIT_CHECKS = "unit_required_checks"


class Seen(NamedTuple):
    """コミット 1 つの、スプリントの課題の実装計画と、単位のファイルがあるか。"""

    plans: list[PlanDoc]
    unit_files: bool

    def has_units(self) -> bool:
        return self.unit_files or any(has_units(p.text) for p in self.plans)


def is_sprint_plan(path: str, issues: Sequence[int]) -> bool:
    """スプリントの課題の実装計画のパスか（名前の番号のどれかがスプリントの課題）。"""
    return bool(plan_issues(path) & set(issues))


def plans_at(g: Git, commit: str, issues: Sequence[int]) -> Seen:
    """コミットにあるスプリントの課題の実装計画と、単位のファイルがあるか。"""
    names = [
        p for p in g.run("ls-tree", "-z", "--name-only", commit, "--", f"{facts.value('locations', 'issues', 'path')}/").split("\0") if p
    ]
    paths = [p for p in names if is_sprint_plan(p, issues)]
    blobs = g.blobs(*(f"{commit}:{p}" for p in paths)) if paths else []
    plans = [PlanDoc(p, plan_issues(p), b.decode("utf-8")) for p, b in zip(paths, blobs) if b is not None]
    return Seen(plans, bool(units_files.paths_naming(names, issues)))


def uncommitted(g: Git, issues: Sequence[int]) -> list[str]:
    """変更・削除がコミットされていないか、追跡されていない、スプリントの課題の実装計画と単位のファイルのパス。"""
    changed = g.status_paths()
    return sorted({p for p in changed if is_sprint_plan(p, issues)} | units_files.paths_naming(changed, issues))


def worktree_plans(root: Path, paths: Sequence[str]) -> list[PlanDoc]:
    """worktree にある未コミットの実装計画（削除されたものは読まない）。"""
    found = (p for p in paths if plan_issues(p) and (root / p).is_file())
    return [PlanDoc(p, plan_issues(p), (root / p).read_text(encoding="utf-8")) for p in found]


def unit_ci(project: Mapping[str, Any], branch: str) -> dict[str, Any]:
    """単位の PR で待つチェックと、それを読んだ設定のキー（決定 13）。`workflow.unit_required_checks` が無ければ `ci.required_checks`。"""
    workflow = project["workflow"] if isinstance(project.get("workflow"), Mapping) else {}
    if UNIT_CHECKS in workflow:
        return {"base": branch, "required": list(workflow[UNIT_CHECKS]), "key": f"workflow.{UNIT_CHECKS}"}
    section, key = refactor_values.REQUIRED_CHECKS
    ci = project[section] if isinstance(project.get(section), Mapping) else {}
    held = ci[key] if key in ci else []
    return {"base": branch, "required": list(held) if isinstance(held, list) else [], "key": ".".join(refactor_values.REQUIRED_CHECKS)}


def unit_json(unit: Unit) -> dict[str, Any]:
    return {
        **unit._asdict(),
        "tasks": list(unit.tasks),
        "criteria": [list(c) for c in unit.criteria],
        "after": list(unit.after),
        "task_ids": [list(t) for t in unit.task_ids],
        "digests": [list(d) for d in unit.digests],
        "touches": list(unit.touches),
    }


def unit_from(u: Mapping[str, Any]) -> Unit:
    """`unit_json` が書いた形の単位。前のバージョンが書いた形に無いキーは空にする。"""
    return Unit(
        **{
            **u,
            "tasks": tuple(u["tasks"]),
            "criteria": tuple((int(i), int(n)) for i, n in u["criteria"]),
            "after": tuple(u["after"] if "after" in u else ()),
            "task_ids": tuple((str(t), int(i)) for t, i in (u["task_ids"] if "task_ids" in u else ())),
            "digests": tuple((int(i), str(d)) for i, d in (u["digests"] if "digests" in u else [])),
            "touches": tuple(str(t) for t in (u["touches"] if "touches" in u else ())),
        }
    )
