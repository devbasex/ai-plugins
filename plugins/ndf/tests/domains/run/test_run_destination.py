"""`ndf run` の宛て先のブランチの設定から引く値（#5872 の現状固定）: 本番ブランチ・検証ブランチ・マージの方式。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from strategy_fixture import section

from ndf.domains.run import destination, flow

from .conftest import git
from .test_run import Fake


def _job(main: Path) -> flow.Job:
    folder = main / ".ndf/run"
    folder.mkdir(exist_ok=True)
    return flow.Job.open(7, folder, main, Fake(main))


def test_ブランチ戦略の設定が無ければ本番は宛て先そのもので_検証ブランチは無く_マージの方式は選ばない(repo: Path) -> None:
    job = _job(repo)
    destination.ref(job)
    assert (destination.production(job), destination.verify_targets(job), destination.merge_commit(job)) == ("main", [], None)


def test_ブランチ戦略の設定があれば宛て先のブランチの設定から本番と検証ブランチとマージの方式を引く(repo: Path) -> None:
    strategy = section("web-develop")  # branches.base が develop、本番は main
    strategy["branches"]["verify"] = [{"branch": "qa/epsilon", "deploy": "deploy-qa.yml"}]
    project = json.loads((repo / ".ndf/project.json").read_text())
    (repo / ".ndf/project.json").write_text(json.dumps({**project, "branch_strategy": strategy}))
    git(repo, "commit", "-qam", "develop の始め")
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/develop")
    job = _job(repo)
    assert destination.ref(job) == "origin/develop"
    assert (destination.production(job), destination.verify_targets(job), destination.merge_commit(job)) == (
        "main",
        ["qa/epsilon"],
        "merge",
    )


def test_宛て先の設定は無いときだけ空に倒れ_有るのに読めなければ止まる(repo: Path) -> None:
    assert destination.project_at(repo, "origin/main")["test"]["suites"][0]["name"] == "l"
    with pytest.raises(destination.Failed, match="読めない"):  # ref が無い
        destination.project_at(repo, "origin/無い")
    (repo / ".ndf/project.json").write_text("{壊れた")
    git(repo, "commit", "-qam", "壊れた設定")
    with pytest.raises(destination.Failed, match="JSON でない"):
        destination.project_at(repo, "HEAD")
    git(repo, "rm", "-q", ".ndf/project.json")
    git(repo, "commit", "-qm", "設定を消す")
    assert destination.project_at(repo, "HEAD") == {}
