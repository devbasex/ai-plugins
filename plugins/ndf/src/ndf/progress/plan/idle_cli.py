"""サブコマンド `ndf lanes idle`: 空いた時間にやることの一覧を作り直す・調整する・出す（`refresh`・`set`・`show`）。

`ndf lanes` のエントリポイント（`cli`）から責務で分けた。書き手は `idle.caller_actor` が決め、事象の `actors` が断る。
"""

from __future__ import annotations

import argparse
import os
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from ndf.adapters import github
from ndf.adapters.git import Git
from ndf.contracts import result
from ndf.progress import lane, model, store
from ndf.progress.plan import TOOL, idle, plan_id, run


def _idle_refresh(a: argparse.Namespace, where: run.Where, pid: str, st: store.Store) -> dict[str, Any]:
    actor = idle.caller_actor(os.environ)
    model.check_writer("plan", "idle_listed", actor)

    def source_of() -> idle.Source:
        # 作り直すときだけ組む。使い回すときに git と gh を起動しない（#4088 の決定 24・I20）
        git = Git(where.cwd)
        base = lane.base_ref_of(where.cwd)
        return idle.Source(github.GitHub(git.remote_repo(base.remote), github.client()), git, base)

    return idle.relist(st, pid, source_of, a.milestone, actor, lambda: datetime.now(UTC))


def _idle_set(a: argparse.Namespace, _where: run.Where, pid: str, st: store.Store) -> dict[str, Any]:
    how, issue = next((h, getattr(a, h)) for h in idle.HOWS if getattr(a, h) is not None)
    with store.transaction(st) as conn:
        idle.adjust(conn, pid, issue, how, a.reason, idle.caller_actor(os.environ))
    return result.result(TOOL, result.OK, f"計画 {a.plan} の一覧の課題 #{issue} を {how} にした", metrics={"issue": issue, "how": how})


def _idle_show(a: argparse.Namespace, where: run.Where, pid: str, st: store.Store) -> dict[str, Any]:
    with store.transaction(st) as conn:
        view, rows = lane.read_view(conn, pid)
    return idle.show_of(pid, view, rows, run.probes(where.repo, a.plan).wrappers())


_IDLE: dict[str, Callable[[argparse.Namespace, run.Where, str, store.Store], dict[str, Any]]] = {
    "refresh": _idle_refresh,
    "set": _idle_set,
    "show": _idle_show,
}


def cmd_idle(a: argparse.Namespace, where: run.Where) -> dict[str, Any]:
    """空いた時間にやることの一覧（`refresh`・`set`・`show`）。書き手は `idle.caller_actor` が決め、事象の `actors` が断る。"""
    with store.open_store(where.url, where.root) as st:
        with store.transaction(st) as conn:
            pid = plan_id(where.repo, a.plan)
            lane.read_plan(conn, pid)
        out = _IDLE[a.idle_action](a, where, pid, st)
        if st.warnings:
            out.setdefault("warnings", []).extend(st.warnings)
    return out


def add_parser(sub: Any) -> None:
    idle_sub = sub.add_parser("idle", help="空いた時間にやることの一覧（オーガナイザー）").add_subparsers(dest="idle_action", required=True)
    rf = idle_sub.add_parser("refresh")
    rf.add_argument("plan")
    rf.add_argument("--milestone", type=int, action="append", default=[], help="足して読むマイルストーンの番号")
    st = idle_sub.add_parser("set")
    st.add_argument("plan")
    how = st.add_mutually_exclusive_group(required=True)
    for name in idle.HOWS:
        how.add_argument(f"--{name}", type=int, help="課題の番号")
    st.add_argument("--reason", required=True)
    idle_sub.add_parser("show").add_argument("plan")
