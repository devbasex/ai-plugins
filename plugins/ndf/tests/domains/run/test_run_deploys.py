"""`ndf run` の本番へのデプロイの見届け（#6014）: 設定のデプロイが通るまで Issue を閉じず、落ちたら止まる。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from strategy_fixture import section

from ndf.adapters.github_create import Assignees
from ndf.domains.run import deploys

from .conftest import git
from .test_run import Fake, drive

ROW = {"target": "本番", "kind": "auto", "trigger": "main へのマージ", "versioned": False, "result": {"workflow": "deploy.yml"}}
OK = {"status": "completed", "conclusion": "success"}
NG = {"status": "completed", "conclusion": "failure"}


class DeployFake(Fake):
    """マージで作業ブランチを本物の main へ入れ、別の PR と一緒に 1 回の push で届いたことにする（マージキューの形）。"""

    def __init__(self, main: Path, conclusion: dict) -> None:
        super().__init__(main)
        self.conclusion = conclusion
        self.asked: list[tuple[str, str, str]] = []

    def create_pr(self, branch: str, base: str, title: str, body: str, assignees: Assignees) -> int:
        self.calls.append("pr")
        self.bodies.append(body)
        return 70

    def merge(self, pr: int, head: str, *_: Any) -> None:
        self.calls.append("merge")
        _land(self.main, head)

    def pull_reader(self) -> Any:
        before, merged, after = git(self.main, "rev-list", "--first-parent", "--reverse", "-3", "origin/main").split()

        def runs(workflow: str, branch: str, commit: str, timeout: float) -> list[dict]:
            self.asked.append((workflow, branch, commit))
            return [self.conclusion] if commit == after else []

        return SimpleNamespace(
            pull=lambda number: SimpleNamespace(number=number, base_ref="main", merge_sha=merged),
            pull_commit_count=lambda number: 1,
            branch_activity=lambda branch: iter([{"before": before, "after": after}]),
            workflow_runs=runs,
        )


def _land(main: Path, head: str) -> None:
    tree = git(main, "rev-parse", f"{head}^{{tree}}").strip()
    merged = git(main, "commit-tree", tree, "-p", "origin/main", "-p", head, "-m", "PR 70").strip()
    other = git(main, "commit-tree", tree, "-p", merged, "-m", "同じ push で入った別の PR").strip()
    git(main, "push", "-q", "origin", f"{other}:refs/heads/main")


def _with_delivery(main: Path, **row: Any) -> None:
    project = json.loads((main / ".ndf/project.json").read_text())
    strategy = section("web-trunk")
    strategy["release"]["deliveries"] = [{**ROW, **row}]
    project["branch_strategy"] = strategy
    (main / ".ndf/project.json").write_text(json.dumps(project))
    git(main, "commit", "-qam", "届け先の設定")
    git(main, "push", "-q", "origin", "HEAD:refs/heads/main")


def test_本番へマージした後のデプロイが落ちたら_Issue_を閉じずに止まり_通れば続きから終わる(repo: Path) -> None:
    _with_delivery(repo)
    outside = DeployFake(repo, NG)
    data = drive(repo, outside)
    assert (data["status"], data["step"]) == ("stopped", "deploy")
    assert "本番（deploy.yml" in data["reason"] and "CD の結果が失敗（failure）" in data["reason"]
    assert outside.calls[-1] == "merge" and "Closes" not in outside.bodies[0]  # マージで Issue を閉じない
    again = DeployFake(repo, OK)
    assert drive(repo, again)["status"] == "done"
    assert again.calls == ["close"]
    assert again.asked[0][:2] == ("deploy.yml", "main")


@pytest.mark.parametrize(("paths", "status"), [(["lib/**"], "done"), (["a.txt"], "stopped")])
def test_paths_のある届け先は_変えたファイルが当たるときだけ待つ(repo: Path, paths: list[str], status: str) -> None:
    _with_delivery(repo, paths=paths)
    assert drive(repo, DeployFake(repo, NG))["status"] == status


@pytest.mark.parametrize(("code", "status"), [(0, "done"), (1, "stopped")])
def test_結果をコマンドで読む届け先も待つ(repo: Path, code: int, status: str) -> None:
    _with_delivery(repo, result={"command": f"test -f a.txt && exit {code}"})
    assert drive(repo, DeployFake(repo, OK))["status"] == status


def _awaited(release: dict, bumped: bool) -> list[str]:
    strategy = SimpleNamespace(section={"release": release}, production="main")
    return [r["target"] for r in deploys.awaited(strategy, bumped)]  # type: ignore[arg-type]


def test_待つのは本番へ自動で届いて結果を読める届け先だけ() -> None:
    rows = [
        ROW,
        {**ROW, "target": "バージョンあり", "versioned": True},
        {**ROW, "target": "手動", "kind": "manual"},
        {**ROW, "target": "開発", "channel": "base"},
        {**ROW, "target": "別のブランチ", "branch": "release"},
        {**ROW, "target": "読めない", "result": None},
        {**ROW, "target": "Release", "versioned": True, "publishes_release": True},
    ]
    assert _awaited({"deliveries": rows, "github_release": True}, bumped=False) == ["本番"]
    assert _awaited({"deliveries": rows, "github_release": True}, bumped=True) == ["本番", "バージョンあり"]
    cd = {"cd": {"workflow": "cd.yml"}}
    assert _awaited({**cd, "github_release": False}, bumped=True) == ["CD"]
    assert _awaited({**cd, "github_release": True}, bumped=True) == []  # Release ができたことで確かめる
    assert _awaited({"cd": None, "github_release": False}, bumped=True) == []
