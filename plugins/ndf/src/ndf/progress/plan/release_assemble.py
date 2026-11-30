"""まとめたリリースの組み立ての判断（#4304 の詳細設計の「まとめたリリースの組み立て」）。

計画の記録（`lane.PlanView`）と観測の値から、まとめたリリースの進みと次の 1 つを決める。どの関数も外を呼ばない。
進みの語は `PHASES`、組み立ての次の 1 つは `next_assembly`、承認の後の次の 1 つは `next_settle` が返す。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf.core import branch_strategy
from ndf.progress import lane
from ndf.progress.lane.types import RELEASE_STUCK
from ndf.progress.plan import RELEASE_KIND, RELEASE_LEVELS, RELEASE_READY

# スナップショットの `release.phase` の語
NONE, ASSEMBLING, READY, ANSWERED = "none", "assembling", "ready", "answered"
SETTLING, STUCK, LEFTOVER = "settling", "stuck", "leftover"
PHASES = (NONE, ASSEMBLING, READY, ANSWERED, SETTLING, STUCK, LEFTOVER)
# 組み立てのプランのテンプレート（`contracts/templates/lanes-release.json`）
TEMPLATE = "lanes-release"
# 却下の後に削除できなかったブランチを知らせるリクエストの種類
RELEASE_LEFTOVER = "release_leftover"
# 組み直すときに指定できる上げる桁（`ndf lanes request close --level`）
LEVELS = RELEASE_LEVELS
APPROVED, REJECTED = "approved", "rejected"


def assemblable(section: Mapping[str, Any]) -> Optional[str]:
    """ブランチ戦略の設定（`.ndf/project.json` の `branch_strategy`。スキーマを通った値）が組み立ての対象でなければ、その理由を返す。

    対象でないリポジトリでは、今の手順（`parallel.md` の「まとめたリリース」）のままオーガナイザーが進める。
    """
    s = branch_strategy.Strategy(dict(section))
    checks = (
        (s.section["release"]["cd"] is not None, "CD の workflow（release.cd.workflow）が無い"),
        (s.section["approval"]["target"] != "production_pr", "承認の対象（approval.target）が版上げの PR でない"),
        (s.approval_via == "gate", "承認を証跡で取らない（approval.via が gate でない）"),
        (s.merge_actor != "human", "マージするのが NDF でない（merge.actor が human）"),
        (s.release_strategy != "release_branch", "リリース方式が release_branch で、集めるスプリントブランチの指定が要る"),
        (s.has_version_number, "バージョン番号を持たない（release.version_store.kind が none）"),
    )
    return next((reason for ok, reason in checks if not ok), None)


def targets(view: lane.PlanView) -> list[str]:
    """開いたリリースのリクエストのうち、結果の記録（`release_recorded`）が無いもののキー。"""
    return [r.key for r in view.open_requests() if r.body.get("kind") == RELEASE_KIND and r.release is None]


def _of_kind(view: lane.PlanView, kind: str) -> list[lane.Request]:
    return [r for r in view.requests.values() if r.body.get("kind") == kind]


def _open_of(view: lane.PlanView, kind: str) -> Optional[lane.Request]:
    return next((r for r in _of_kind(view, kind) if r.closed is None), None)


def _phase(name: str, batch: Sequence[str], ready: Optional[str] = None) -> dict[str, Any]:
    return {"phase": name, "batch": list(batch), "ready": ready}


def phase(view: lane.PlanView) -> dict[str, Any]:
    """計画の記録から、スナップショットの `release`（`phase`・`batch`・`ready`）を作る。

    `batch` は、`none` のときだけ組み立ての対象（`targets`）で、ほかは最後の開始の記録の並び。`ready` は開いた
    `release_ready` のキー（止まりでは中身の `ready`）。
    """
    started = view.assemblies[-1] if view.assemblies else None
    batch = list(started["batch"]) if started is not None else []
    if (stuck := _open_of(view, RELEASE_STUCK)) is not None:
        return _phase(STUCK, batch, stuck.body.get("ready"))
    if (left := _open_of(view, RELEASE_LEFTOVER)) is not None:
        return _phase(LEFTOVER, batch, left.body.get("ready"))
    if (ready := _open_of(view, RELEASE_READY)) is not None:
        if ready.answer is None:
            return _phase(READY, batch, ready.key)
        done = all(view.requests[k].release is not None for k in batch if k in view.requests)
        return _phase(SETTLING if done else ANSWERED, batch, ready.key)
    if started is not None:
        ended = [r for k in (RELEASE_READY, RELEASE_STUCK) for r in _of_kind(view, k) if r.body.get("generation") == started["generation"]]
        if not ended:
            return _phase(ASSEMBLING, batch)
    return _phase(NONE, targets(view))


def level_of(view: lane.PlanView, batch: Sequence[str]) -> Optional[str]:
    """まとめたリクエスト `batch` に対して直前に指定された桁（`release_ready` を閉じたときの `--level`）。無ければ None。

    並びの 1 つでも重なる `release_ready` を見る。組み直しで対象が増えても、指定した桁を保つためである。
    """
    wanted = set(batch)
    levels = [r.level for r in _of_kind(view, RELEASE_READY) if r.level and wanted & set(r.body["batch"])]
    return levels[-1] if levels else None


def recorded_head(base: str, pushes: Sequence[tuple[str, str]]) -> str:
    """組み立ての時点の HEAD `base` と、プランのステップの（作ったコミット, その親）の並びから、計画が記録する HEAD。

    親が直前の値と同じコミットだけで進め、親の違うコミットに当たったら、それより後ろも読まない。
    ブランチの今の HEAD で置き換えると、ほかの人が積んだコミットを確かめないまま削除できてしまうためである。
    """
    head = base
    for commit, parent in pushes:
        if parent != head:
            break
        head = commit
    return head


def next_assembly(seen: Mapping[str, Any]) -> str:
    """組み立ての次の 1 つ（`cleanup`・`start`・`wait`・`ready`・`stuck`）。

    `seen` の項目: `unsettled`（前の版上げの PR かブランチの記録があり、片付いていない）・`started`（この世代のプランを
    起動した）・`status`（プランの結果の `status`。流れている間は None）。
    """
    if seen["unsettled"]:
        return "cleanup"
    if not seen["started"]:
        return "start"
    if seen["status"] is None:
        return "wait"
    return "ready" if seen["status"] == "ok" else "stuck"


def next_settle(seen: Mapping[str, Any]) -> str:
    """承認の後の次の 1 つ（`merge`・`wait`・`stuck`・`record`・`close`・`cleanup`・`done`）。

    `seen` の項目: `open`（`release_ready` が開いている）・`answer`（回答の語。記録が無ければ None）・`dispatched`
    （有効な `release_dispatched` がある）・`landed`（版上げの PR がマージされ、リリース記録がそろった）・`runs_done`
    （起動した実行が一覧にあり、すべて終わった）・`to_record`（`release_recorded` の無いリクエストがある）。
    回答の記録が無い間は、マージへも記録へも進まない（I10）。
    """
    if not seen["open"]:
        return "done"
    answer = seen["answer"]
    if answer not in (APPROVED, REJECTED):
        return "wait"
    if seen["to_record"]:
        if answer == REJECTED or seen["landed"]:
            return "record"
    else:
        return "close" if answer == APPROVED else "cleanup"
    if not seen["dispatched"]:
        return "merge"
    return "stuck" if seen["runs_done"] else "wait"
