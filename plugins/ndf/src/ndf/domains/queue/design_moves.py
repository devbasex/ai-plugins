"""`ndf supervisor` が、条件待ちの Issue の作る前の承認を、求めるものだけにする。本文の書き換えは `run.design_move` が行う。

- 設計の承認を待つ Issue を要求の承認に置き換える（#7077）。フィーチャートグル `features.design_first` が On なら、設計を先に作った Issue は置き換えない
- マージの直後に本文へ書けなかった設計の承認の行を補う（#7801）
- 設計書か画面モックを先に作るかの判定で必要でなくなった承認を取り下げる（#7278）。取り下げた Issue は次のサイクルで流れ、`ndf run` が判定し直す
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ndf.core import approval_route, branch_strategy, settings
from ndf.domains.queue import decisions, start_waits
from ndf.domains.queue.settle_release import collect_failure
from ndf.domains.queue.shape import WAITS, issue_name, taken_elsewhere, verifying_issues
from ndf.domains.run import design_first, design_move, destination, requirement_gate

if TYPE_CHECKING:
    from ndf.domains.queue.world import World


def restore_lost(world: World, main: str, entry: Mapping[str, Any]) -> None:
    """確かめ待ちの Issue のうち、設計の PR をマージしたのに承認の行が本文に無いものへ、行を補う（#7801）。条件待ちを読む前に行い、
    同じサイクルで承認の質問にする。流れている Issue は `ndf run` が自分で書くので除く。書けない Issue があれば、ほかを済ませてから例外にする。"""
    errors: list[str] = []
    for number in sorted(verifying_issues(entry) - {*entry["running"], *taken_elsewhere(entry)}):
        with collect_failure(errors, f"{issue_name(entry, number)} の設計の承認の行を補えない"):
            world.restore_design_rows(main, number)
    if errors:
        raise RuntimeError(" / ".join(errors))


def replace_designs(world: World, main: str, entry: dict[str, Any]) -> None:
    """設計の承認を待つ Issue を要求の承認に置き換え、出した設計の承認の質問を取り下げる。

    同じ判断を 2 つ問わないよう、置き換えられなかった行もこのサイクルでは質問にしない。本文は次のサイクルで読み直すので、置き換えた Issue は
    そこで流れて、`ndf run` が要求の承認の材料をまとめる。置き換えられない Issue があれば、ほかを済ませてから例外にする。
    設計書か画面モックを先に作るかの判定が働くなら、置き換えるのは先に作らないと判定した Issue だけである。判定の無い Issue も、承認を待つ設計があるので先に作った側に置く。"""
    asked = decisions.waiting_designs(main)
    found = [(w, [c for c in start_waits.decisions_of(w) if decisions.names_design(c["text"])]) for w in entry[WAITS]]
    rows = [(row, designs) for row, designs in found if designs or row["issue"] in asked]
    if not rows:
        return
    if _judges_first(main):
        rows = [(row, designs) for row, designs in rows if row[start_waits.FIRST] is False]
    errors: list[str] = []
    for row, designs in rows:
        number = row["issue"]
        for condition in designs:
            condition["met"] = True
        row["updated_at"] = None
        with collect_failure(errors, f"{issue_name(entry, number)} の設計の承認を要求の承認に置き換えられない"):
            _retract(main, asked, number, design_move.REPLACED)
            world.replace_design(main, number)
    if errors:
        raise RuntimeError(" / ".join(errors))


def withdraw_unneeded(world: World, main: str, entry: dict[str, Any]) -> None:
    """設計書か画面モックを先に作るかの判定で必要でなくなった作る前の承認を本文から取り下げ、出した質問も取り下げる（#7278）。判定のトグルが Off なら何もしない。

    取り下げた行はこのサイクルでは質問にせず、次のサイクルで本文を読み直して流す。取り下げられない Issue があれば、ほかを済ませてから例外にする。"""
    if not any(any(gone) for w in entry[WAITS] for gone in w[start_waits.UNNEEDED]):
        return
    if not _judges_first(main):
        return
    initial = not approval_route.guarded(branch_strategy.project_phase(destination.config_in(Path(main))))
    designs, requirements = decisions.waiting_designs(main), decisions.waiting_requirements(main)
    errors: list[str] = []
    for row in entry[WAITS]:
        number, gone = row["issue"], design_move.Approvals(*row[start_waits.UNNEEDED][initial])
        if not any(gone):
            continue
        for condition in start_waits.decisions_of(row):
            named = decisions.names_design(condition["text"]), requirement_gate.is_requirement(condition["text"])
            condition["met"] = (gone.design and named[0]) or (gone.requirement and named[1])
        row["updated_at"] = None
        with collect_failure(errors, f"{issue_name(entry, number)} の必要でなくなった承認を取り下げられない"):
            if gone.design:
                _retract(main, designs, number, requirement_gate.WITHDRAWN)
            if gone.requirement:
                _retract(main, requirements, number, requirement_gate.WITHDRAWN)
            world.withdraw_approvals(main, number, gone)
    if errors:
        raise RuntimeError(" / ".join(errors))


def _judges_first(main: str) -> bool:
    """メインディレクトリ `main` のリポジトリで、設計書か画面モックを先に作るかの判定のフィーチャートグルが On か。"""
    return bool(settings.Settings(Path(main), Path(main), os.environ).feature(design_first.KEY))


def _retract(main: str, asked: Mapping[int, Sequence[str]], number: int, why: str) -> None:
    """Issue `number` の回答を待っている質問 `asked`（番号 → ID）を取り下げる。"""
    for ident in asked[number] if number in asked else ():
        decisions.retract_decision(main, ident, why)
