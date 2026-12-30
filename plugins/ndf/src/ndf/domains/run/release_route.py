"""版上げ（`ndf run --release`）の承認の要否と、承認かマージの待ちで止まった停止理由の道筋（`approval_route`。#7649）。

設定のほかに、人が要望で求めた承認と、見守る人の承認（子どものセッション。#7510）も見る。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

from ndf.core import approval_route, places
from ndf.domains.ask import kids, window
from ndf.domains.run import destination
from ndf.domains.run.release_base import ReleaseError, Run

# 人が要望で、次の版上げの承認を求めたことを示すファイル（`ndf run` の記録の保存先に置く。#7037）
ASKED_FILE = "release-approval-asked"


def asked_file(run: Run) -> Path:
    """人が要望で求めた、次の版上げの承認を示すファイル（`release.ask_approval` が作る）。"""
    return places.resolve("ndf-run", run.git.workdir()) / ASKED_FILE


def needs_guardian(run: Run) -> bool:
    """リリースの承認が見守る人宛てか（子どものセッション。#7510）。"""
    return window.gate_audience(window.RELEASE, run.git.workdir()) == kids.GUARDIAN


def needs_approval(run: Run) -> bool:
    """本番へ出す前に承認が必要か。人が要望で求めた（`ask_approval`）か、子どものセッションか、元の先頭の設定が求める（`approval_route.production_guarded`）。"""
    return _asked_by_person(run) is not None or approval_route.production_guarded(_tip_project(run))


def _asked_by_person(run: Run) -> Optional[str]:
    """設定によらず承認を求める、人の側の理由。無ければ None。"""
    if asked_file(run).is_file():
        return "人が次の版上げの前に承認を求めた"
    return "子どものセッションのリリースには見守る人の承認が必要な" if needs_guardian(run) else None


def _tip_project(run: Run) -> dict[str, Any]:
    """元の先頭の `.ndf/project.json` の中身。"""
    try:
        return destination.project_at(run.git.workdir(), run.tip)
    except destination.Failed as exc:  # 読めない設定を「承認なし」と取り違えない
        raise ReleaseError(str(exc)) from exc


def route(run: Run) -> dict[str, Any]:
    """版上げが承認かマージの待ちで止まるときの、停止理由の道筋（`approval_route`）。人のマージの設定は、人の求めより先に効く。"""
    asked = _asked_by_person(run)
    if asked is None or approval_route.human_merges(run.strategy):
        return approval_route.release_route(_tip_project(run))
    return approval_route.person_route(approval_route.received_at(run.strategy), asked)


def stable_route(run: Run) -> dict[str, Any]:
    """stable を出す承認（`_release_stable`）の道筋。この形は、フェーズと環境の設定によらず、いつも承認を待つ。"""
    asked = _asked_by_person(run)
    if asked is not None:
        return approval_route.person_route(approval_route.GATE, asked)
    key = f"{approval_route.STRATEGY}.release.version_form"
    return approval_route.always_route(key, run.strategy.version_form, "stable のリリースは、いつも承認を待つ")
