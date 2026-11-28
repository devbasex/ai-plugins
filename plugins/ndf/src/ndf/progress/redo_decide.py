"""作り直しの要否、ブランチの名前、移すコミットを決める（#4520 の決定 8）。ファイルも外部コマンドも読まない。

マージ済みの設計を開き直すと、その PR は開き直せないので、現在のベースから作った作業場所で設計の工程だけを流す。
記録は事象 `redo_recorded` で、同じ開き直しの番号を持つ最新の payload が今の値である。
"""

from __future__ import annotations

import hashlib
from collections.abc import Collection, Mapping, Sequence
from typing import Any, Optional

from ndf.progress import model, rebuild_values, stages

# 作り直し用の作業場所で流す工程（定義の id）。設計・詳細設計・ドキュメント再構成・ドキュメントレビュー
DESIGN_STAGE_IDS = (*rebuild_values.KINDS, "design-detail", "document-review")
# 作り直しの記録の事象の種類
REDO_EVENT = "redo_recorded"


def design_names(snap: stages.Snapshot) -> list[str]:
    """設計の工程の名前。"""
    return [s.name for s in snap.stages if s.id in DESIGN_STAGE_IDS]


def reopen_number(events: Sequence[model.Event], names: Collection[str], rev: int) -> Optional[int]:
    """開き直しの番号（設計の工程の直近の開き直しの事象の番号）。開き直していなければ None。"""
    found = None
    for ev in events:
        d = ev.draft
        if d.kind == stages.REOPENED_EVENT and d.rev == rev and d.row_key in names:
            found = ev.seq
    return found


def redo_records(events: Sequence[model.Event], rev: int) -> dict[int, dict[str, Any]]:
    """開き直しの番号 → 作り直しの記録の今の値（番号の古い順）。"""
    out: dict[int, dict[str, Any]] = {}
    for ev in events:
        d = ev.draft
        if d.kind == REDO_EVENT and d.rev == rev and d.payload is not None:
            out[d.payload["redo"]] = dict(d.payload)
    return out


def current(events: Sequence[model.Event], names: Collection[str], rev: int) -> Optional[dict[str, Any]]:
    """直近の開き直しの作り直しの記録（不要の記録を含む）。開き直していないか、まだ決めていなければ None。"""
    number = reopen_number(events, names, rev)
    return None if number is None else redo_records(events, rev).get(number)


def pr_at_reopen(events: Sequence[model.Event], rev: int, number: int, initial: Mapping[str, Any]) -> Optional[int]:
    """開き直し `number` の時点の `design_pr`（それより前の記録にある最後の値）。"""
    found = initial[stages.DESIGN_PR] if stages.DESIGN_PR in initial else None
    for ev in events:
        d = ev.draft
        if ev.seq >= number or d.kind != stages.OUTPUTS_EVENT or d.rev != rev or d.payload is None:
            continue
        outputs = d.payload["outputs"]
        found = outputs[stages.DESIGN_PR] if stages.DESIGN_PR in outputs else found
    return found if isinstance(found, int) else None


def redo_needed(recorded: Optional[Mapping[str, Any]], pr_merged: bool) -> bool:
    """作り直すか。開き直しの時点の `design_pr` がマージ済みで、記録（不要の記録を含む）がまだ無いときだけ真。"""
    return recorded is None and pr_merged


def branch_name(issue: int, machine_id: str, generation: int) -> str:
    """作り直し用のブランチの名前。"""
    short = hashlib.sha256(machine_id.encode()).hexdigest()[:8]
    return f"{model.branch_prefix('design')}{issue}-redo-{short}-{generation}"


def commits_to_move(branch_commits: Sequence[str], merged_heads: Sequence[str], applied: Collection[str]) -> list[str]:
    """作業場所のコミット（古い順）のうち、マージされておらず、まだ移していないもの。

    最後にマージした PR の HEAD までは移さない。HEAD が並びに無ければ（マージコミットでベースに入った）、並びのすべてが対象。
    """
    after = 0
    for head in merged_heads:
        if head in branch_commits:
            after = max(after, list(branch_commits).index(head) + 1)
    return [c for c in branch_commits[after:] if c not in applied]


def moved_marker(commit: str) -> str:
    """`git cherry-pick -x` がコミットメッセージに残す、移した元のコミットの行。"""
    return f"(cherry picked from commit {commit})"
