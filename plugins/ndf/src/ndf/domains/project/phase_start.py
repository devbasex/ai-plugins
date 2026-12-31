"""段階（`phase`）の自動設定と見直しを行う裏の処理と、計画の始まりから待って呼ぶ口（#7756）。

hook は `phase_watch.begin_if_due` で切り離して起動し（引数はメインディレクトリ）、`ndf run` と `ndf supervisor` は `settle_for_plan` を待つ。
どちらも同じ判定と書き込み（`ndf.domains.project.phase_setup`）を通り、結果を見張りの記録へ書いて、次の hook が会話へ渡す。
hook の経路では import しない（通信のアダプターを読むため）。
"""

from __future__ import annotations

import hashlib
import time
from pathlib import Path
from typing import Any, Optional

from ndf import identity
from ndf.adapters.git import Git
from ndf.contracts import limits
from ndf.core import settings, upgrades
from ndf.core.approval_wait import INITIAL
from ndf.domains.hooks import phase_watch
from ndf.domains.hooks.guards import settings_missing
from ndf.domains.project import phase_judge, phase_setup
from ndf.domains.project.phase_setup import Hub

PLAN_LIMIT = "project.phase-wait"


def settle_in_background(main: Path, state_dir: Path, now: float, hub: Hub = Hub()) -> None:
    """裏の処理の 1 回。どう終わっても、動いているとみなす時刻を消す。"""
    path = phase_watch.phase_record_path(state_dir, main)
    changes: dict[str, Any] = {}
    try:
        deadline = time.monotonic() + limits.seconds("project.phase-facts")
        project = upgrades.folder_repo(main).project()
        if phase_watch.PHASE in project:
            changes = _review(main, project, deadline, now, hub)
        else:
            changes = _set_up(main, phase_watch.watch_record(path), deadline, now, hub)
    finally:
        phase_watch.merge_record(path, {"running_until": 0, **changes}, limits.seconds("phase-setup.save-lock"))


def _set_up(main: Path, state: dict[str, Any], deadline: float, now: float, hub: Hub) -> dict[str, Any]:
    if state["hold"] == phase_watch.WAITING and state["refs"] == _pushed_refs(main, deadline):
        return {}  # 利用者の push がまだ済んでいない
    look = phase_setup.look_and_set_up(main, deadline, hub)
    changes = _record_changes(main, look, deadline, now)
    if changes and state["owed"]:
        changes["owed"] = False
        if changes["judged"] and (text := _owed_text(main)):
            changes["notice"] = text
    return changes


def _record_changes(main: Path, look: phase_setup.Look, deadline: float, now: float) -> dict[str, Any]:
    """判定と書き込みの結果から、見張りの記録へ重ねる項目。"""
    got = look.attempt
    if got.busy:
        return {}  # 書いている処理が、結果を記録へ残す
    behind = look.elsewhere or (got.written is not None and phase_watch.PHASE not in upgrades.folder_repo(main).project())
    waits = ((phase_watch.WAITING, got.waiting is not None), (phase_watch.PULLED, got.pulled), (phase_watch.BEHIND, behind))
    hold = next((name for name, on in waits if on), None)
    changes = {
        "hold": hold,
        "refs": _pushed_refs(main, deadline) if hold == phase_watch.WAITING else None,
        "judged": hold is None and got.written is None,
    }
    if got.notice is not None:  # 無いときは書かない（まだ渡していない知らせを消さない）
        changes["notice"] = got.notice
    if look.judged.verdict != phase_judge.UNKNOWN and (look.judged.verdict != phase_judge.NEW or got.why is None):
        changes["next_at"] = now + limits.seconds("phase-setup.daily")
    return changes


def _pushed_refs(main: Path, deadline: float) -> str:
    """push で変わる追跡参照と、空のリモートで待つ理由になる設定のファイルの有無のハッシュ。手元だけを見る。"""
    seen = Git(main, deadline=deadline).ref_rows("%(refname) %(objectname)", "refs/remotes").stdout
    return hashlib.sha256(f"{seen}\n{(main / phase_setup.PATH).exists()}".encode()).hexdigest()


def _owed_text(main: Path) -> str:
    """`settings-missing` が見送った案内。NDF の設定の無いリポジトリでは空。"""
    if not (main / settings.SETTINGS_DIR).is_dir():
        return ""
    return settings_missing.missing_text(upgrades.folder_repo(main))


def _review(main: Path, project: dict[str, Any], deadline: float, now: float, hub: Hub) -> dict[str, Any]:
    """自動で書いた `initial` が残っていて、公開の跡が見つかれば、見直しを 1 回だけ案内する。"""
    changes: dict[str, Any] = {"hold": None, "refs": None, "owed": False, "next_at": now + limits.seconds("phase-setup.daily")}
    by_ndf = phase_setup.written_by_ndf(main, deadline) if project[phase_watch.PHASE] == INITIAL else False
    if by_ndf is None:
        return changes
    if not by_ndf:
        return {**changes, "reviewed": True}
    notice = phase_setup.review_notice(main, deadline, hub)
    return {**changes, "reviewed": True, "notice": notice} if notice is not None else changes


def settle_for_plan(main: Path, hub: Hub = Hub()) -> list[str]:
    """`ndf run` と `ndf supervisor` の始めに、宛て先の設定を読む前に待って呼ぶ。結果の `warnings` に載せる文を返す。

    上限を過ぎるか、どこで失敗しても、書かずに今の扱いで進める。"""
    try:
        if phase_watch.PHASE in upgrades.folder_repo(main).project():
            return []
        deadline = time.monotonic() + limits.seconds(PLAN_LIMIT)
        look = phase_setup.look_and_set_up(main, deadline, hub)
        path = phase_watch.phase_record_path(identity.load().state_dir, main)
        changes = _record_changes(main, look, time.monotonic() + limits.seconds(PLAN_LIMIT), time.time())
        if changes:
            phase_watch.merge_record(path, changes, limits.seconds("phase-setup.save-lock"))
    except Exception as exc:  # noqa: BLE001 外部コマンド: どの失敗でも、計画は止めずに今の扱いで進めて知らせる
        return [f"段階の自動設定に失敗したので、段階の設定が無いときと同じ扱いで進める: {exc}"]
    got = look.attempt
    if got.notice is not None:
        return [got.notice]
    said = _unwritten_reason(look)
    return [f"段階を自動で書かず、段階の設定が無いときと同じ扱いで進める: {said}"] if said is not None else []


def _unwritten_reason(look: phase_setup.Look) -> Optional[str]:
    """計画へ知らせる、段階を書かなかった理由。中身があるか対象外のリポジトリでは None。"""
    if look.judged.verdict == phase_judge.UNKNOWN:
        return look.judged.reason
    got = look.attempt
    return f"利用者の push を待つ（{got.waiting}）" if got.waiting is not None else got.why


def main(argv: list[str]) -> int:
    settle_in_background(Path(argv[0]), identity.load().state_dir, time.time())
    return 0
