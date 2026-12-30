"""設定の組み合わせごとの、Issue の PR と版上げの PR の承認の待ち（#7649）。設計書 `issues/7649/design.md` の 148 通りの表を固定する。

止める側の関数（`gate`・`release`・`destination`）を、設定だけを差し替えて呼ぶ。承認の判定を移しても、この表は変わらない。
"""

from __future__ import annotations

import itertools
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from strategy_fixture import section

from ndf.core import branch_strategy
from ndf.domains.run import destination, gate, on_github, release, release_route
from ndf.domains.run.release_base import ApprovalWaiting

GATE, REVIEW, MERGE, NONE = "gate", "review", "merge", "none"
PHASES = ("initial", "early", "production", None)
MARKS = (None, True, False)  # 本番の環境の `approval`（None は書いていない）
VIAS, ACTORS, TARGETS = (GATE, REVIEW), ("ndf", "human"), ("production_pr", "release_pr")


def project_of(phase: Optional[str], strategy: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    return {**({} if phase is None else {"phase": phase}), **({} if strategy is None else {"branch_strategy": strategy})}


def strategy_of(kind: str, mark: Optional[bool], via: str, actor: str, target: str = "release_pr") -> dict[str, Any]:
    """代表の種類 `kind` の設定に、承認とマージの項目を入れたもの。"""
    found = section(kind)
    found["deploy_environments"] = [{"name": "prod", "role": "production", "channel": "production"}]
    if mark is not None:
        found["deploy_environments"][0]["approval"] = mark
    found["approval"] = {"target": target, "via": via}
    found["merge"]["actor"] = actor
    if found["release_strategy"] == "trunk":
        found["sprint"]["integrate"] = "release" if target == "production_pr" else "check"
    assert branch_strategy.validate(found) == []
    return found


class _Sent(Exception):
    """NDF がマージを送った。"""


@pytest.fixture
def waits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """設定から、Issue の PR の待ちと、版上げの PR の待ち（設定が無ければ None）を、止める側の関数で求める関数。"""

    def held(run: Any, pull: Any, version: str, route: dict[str, Any]) -> ApprovalWaiting:
        return ApprovalWaiting({"what": "", "pr": "p", on_github.KEY: {"wait": route["waits_for"], "how": ""}})

    def sent(*args: Any, **named: Any) -> None:
        raise _Sent

    monkeypatch.setattr(release, "_held_on_github", held)
    monkeypatch.setattr(release, "_pull_material", lambda *args: {"what": "", "pr": "p"})
    monkeypatch.setattr(release_route, "needs_guardian", lambda run: False)
    monkeypatch.setattr(release, "_approval_bots", lambda run, pull: ())
    monkeypatch.setattr(on_github, "head_reviewed", lambda *args, **named: False)
    monkeypatch.setattr(on_github, "send_merge", sent)
    monkeypatch.setattr(release.places, "prepare", lambda kind, root: tmp_path)
    monkeypatch.setattr(release.places, "resolve", lambda kind, root: tmp_path)

    def found(project: dict[str, Any]) -> tuple[str, Optional[str]]:
        strategy = branch_strategy.of_project(project) if "branch_strategy" in project else None
        monkeypatch.setattr(destination, "project_at", lambda main, at: project)
        monkeypatch.setattr(branch_strategy, "load_at_ref", lambda *args: strategy)
        base = "main" if strategy is None else strategy.base
        job: Any = SimpleNamespace(main=tmp_path, data={"remote": "origin", "base": base})
        issue = MERGE if destination.merges_by_human(job) else gate._setting_wait(job, {}) or NONE
        if strategy is None:
            return issue, None
        run: Any = SimpleNamespace(strategy=strategy, tip="t", target="main", hub=None, git=SimpleNamespace(workdir=lambda: tmp_path))
        pull: Any = SimpleNamespace(number=1, head_sha="h")
        try:
            release._hold_for_approval(run, "patch", "1.0.0", pull, False)
            release._land_pull(run, pull, "1.0.0", "merge")
        except ApprovalWaiting as stop:
            note = stop.approval.get(on_github.KEY)
            return issue, GATE if note is None else note["wait"]
        except _Sent:
            return issue, NONE
        raise AssertionError("マージも承認待ちもしていない")

    return found


@pytest.mark.parametrize("phase", PHASES)
def test_ブランチ戦略が無ければ_初期開発のほかは_Issue_の_PR_が承認で止まる(waits: Any, phase: Optional[str]) -> None:
    assert waits(project_of(phase)) == (NONE if phase == "initial" else GATE, None)


@pytest.mark.parametrize(("mark", "phase", "target"), list(itertools.product(MARKS, PHASES, TARGETS)))
def test_開発と本番のブランチが同じ形の承認の待ち(waits: Any, mark: Optional[bool], phase: Optional[str], target: str) -> None:
    needed = phase != "initial" if mark is None else mark
    for via, actor in itertools.product(VIAS, ACTORS):
        at_release = via if needed else NONE
        at_issue = at_release if target == "production_pr" else NONE
        want = (MERGE, MERGE) if actor == "human" else (at_issue, at_release)
        assert waits(project_of(phase, strategy_of("plugin", mark, via, actor, target))) == want, (via, actor)


@pytest.mark.parametrize(("mark", "phase"), list(itertools.product(MARKS, PHASES)))
def test_開発と本番のブランチが別の形は_どのフェーズでも版上げの_PR_で承認を待つ(
    waits: Any, mark: Optional[bool], phase: Optional[str]
) -> None:
    for via, actor in itertools.product(VIAS, ACTORS):
        want = (MERGE, MERGE) if actor == "human" else (NONE, via)
        assert waits(project_of(phase, strategy_of("web-develop", mark, via, actor))) == want, (via, actor)
