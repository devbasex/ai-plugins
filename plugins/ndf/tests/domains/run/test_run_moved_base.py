"""#7022: `ndf run` を続けるとき、GitHub で移した PR の宛て先と、リモートから消えた宛て先に、記録の宛て先を合わせる。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from strategy_fixture import section

from ndf.domains.run import advance, destination, flow, gate, on_github, outcome
from ndf.domains.run import cli as run_cli
from ndf.domains.run.outside import Answer, Behind, Failed, Outside

from .conftest import git
from .test_run import Fake, drive, run_with_mode
from .test_run_lost_merge import Vanished

real_pull_base = Outside.pull_base  # conftest が差し替える前の実装


class Moved(Fake):
    """GitHub の PR の宛て先を `target` として返す。None なら、マージせずに閉じた PR。"""

    target: Optional[str] = "develop"

    def pull_base(self, pr: int) -> Optional[str]:
        return self.target


def _commit_strategy(main: Path, name: str, branch: str, phase: str = "initial") -> None:
    """ブランチ戦略とフェーズをメインディレクトリの設定に書き、リモートの `branch` へ push する。"""
    path = main / ".ndf/project.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "phase": phase, "branch_strategy": section(name)}))
    git(main, "commit", "-qam", f"設定 {name}")
    git(main, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")


def _close_develop(main: Path, phase: str = "initial") -> None:
    """設定を main だけの形に変えて main へ入れ、リモートの develop を消す。"""
    _commit_strategy(main, "web-trunk", "main", phase)
    git(main, "push", "-q", "origin", "--delete", "develop")


@pytest.fixture
def develop(repo: Path) -> Path:
    _commit_strategy(repo, "web-develop", "develop")
    return repo


def test_続けるときに_PR_の宛て先に合わせ_マージ先のマージと衝突の解消と_PR_のマージを新しい宛て先で行う(
    develop: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    outside = Moved(develop)
    outside.merge_errors = [Failed("CI が落ちた")]
    stopped = drive(develop, outside)
    assert (stopped["status"], stopped["step"], stopped["base"]) == ("stopped", "merge", "develop")
    _close_develop(develop)
    (develop / "a.txt").write_text("main の行\n")  # 新しい宛て先でだけ衝突する
    git(develop, "commit", "-qam", "main の変更")
    git(develop, "push", "-q", "origin", "HEAD:refs/heads/main")

    outside.target, outside.merge_errors = "main", [Behind("衝突")]
    data = drive(develop, outside)
    assert (data["status"], data["base"], data["conflicts"]) == ("done", "main", 1)
    [move] = data["base_moves"]
    assert (move["from"], move["to"], move["step"]) == ("develop", "main", "merge")
    assert "宛て先を develop から main に変えた" in capsys.readouterr().err
    assert "main をマージすると衝突した" in outside.prompts[-1]  # 衝突を解く AI に渡すマージ先
    git(tmp_path / "origin.git", "merge-base", "--is-ancestor", "main", outside.heads[-1])  # マージした先頭が main を含む


def test_宛て先を変えたことを結果の_items_に出し_変えなければ出さない(develop: Path) -> None:
    outside = Moved(develop)
    outside.merge_errors = [Failed("CI が落ちた")] * 2
    drive(develop, outside)

    def item() -> dict[str, Any]:
        drive(develop, outside)
        return outcome.job_item(flow.Job.open(7, develop / ".ndf/run", develop, outside))

    assert "base_moves" not in item()
    outside.target = "main"
    assert [m["to"] for m in item()["base_moves"]] == ["main"]


def test_マージの工程で落ちた実行を流し直しても_PR_の宛て先に合わせる(develop: Path) -> None:
    class Dies(Moved):
        def merge(self, *args: Any, **kwargs: Any) -> None:
            raise Vanished()

    with pytest.raises(Vanished):
        drive(develop, Dies(develop))
    _close_develop(develop)
    outside = Moved(develop)
    outside.target = "main"
    data = drive(develop, outside)
    assert (data["status"], data["base"], outside.calls) == ("done", "main", ["merge", "close"])


@pytest.mark.parametrize("closed", [False, True])
def test_PR_が無いか閉じていて_記録の宛て先がリモートに無ければ_今の設定の宛て先で_PR_を出す(develop: Path, closed: bool) -> None:
    outside = Moved(develop)
    real = outside.ask

    def blocked(*args: Any, **kwargs: Any) -> Answer:
        raise Failed("AI が落ちた")

    if closed:
        outside.merge_errors = [Failed("CI が落ちた")]
    else:
        outside.ask = blocked  # type: ignore[method-assign]
    assert run_with_mode(develop, outside)["base"] == "develop"
    _close_develop(develop)
    outside.ask, outside.target = real, None  # type: ignore[method-assign]
    if closed:  # 閉じた PR の続きを、実装からやり直して新しい PR にする
        outside.finished = {70}
        outside.next_pr = 71
        flow.redo_build(flow.Job.open(7, develop / ".ndf/run", develop, outside), "やり直す")
    data = run_with_mode(develop, outside)
    assert (data["status"], data["base"], outside.bases[-1]) == ("done", "main", "main")
    assert data["base_moves"][0]["reason"] == "develop がリモートに無い"


def test_PR_が無くても_記録の宛て先がリモートにあれば_設定が変わっても変えない(develop: Path) -> None:
    outside = Moved(develop)
    real = outside.ask

    def blocked(*args: Any, **kwargs: Any) -> Answer:
        raise Failed("AI が落ちた")

    outside.ask = blocked  # type: ignore[method-assign]
    drive(develop, outside)
    _commit_strategy(develop, "web-trunk", "main")
    outside.ask = real  # type: ignore[method-assign]
    data = drive(develop, outside)
    assert (data["status"], outside.bases, "base_moves" in data) == ("done", ["develop"], False)


def test_承認の無い宛て先から本番へ移した_PR_は_マージの前に承認を求める(repo: Path) -> None:
    _commit_strategy(repo, "web-develop", "develop", "production")
    outside = Moved(repo)
    outside.issue_text = {"title": "文言を直す", "body": "画面の文言だけを変える"}
    outside.merge_errors = [Failed("CI が落ちた")]
    assert run_with_mode(repo, outside)["step"] == "merge"  # develop へは承認を待たない
    strategy = section("web-trunk")
    strategy["deploy_environments"] = [{"name": "production", "role": "production", "channel": "production", "approval": True}]
    path = repo / ".ndf/project.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "branch_strategy": strategy}))
    git(repo, "commit", "-qam", "main だけにする")
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/main")
    git(repo, "push", "-q", "origin", "--delete", "develop")

    outside.target = "main"
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"], outside.calls.count("merge")) == ("waiting", "approve_merge", 1)
    assert "develop から main" in data["approval"]["reask"]
    flow.answer(flow.Job.open(7, repo / ".ndf/run", repo, outside), True)
    assert run_with_mode(repo, outside)["status"] == "done"


def test_CI_の失敗を直す間に残した承認も_宛て先を変えたら引き継がずに聞き直す(develop: Path) -> None:
    outside = Moved(develop)
    outside.merge_errors = [Failed("CI が落ちた")]
    drive(develop, outside)
    job = flow.Job.open(7, develop / ".ndf/run", develop, outside)
    head = git(job.tree, "rev-parse", "HEAD").strip()
    job.save(merge_approved_head=head)
    gate.keep_approval(job, head)
    assert job.data[flow.KEPT_APPROVAL] == head
    outside.target = "main"
    destination.follow_moved(job)
    assert (job.data["base"], job.data["merge_approved_head"], job.data[flow.KEPT_APPROVAL]) == ("main", None, None)
    with pytest.raises(flow.Unapproved, match="develop から main"):
        gate.hold_to_approved(job, head)


def test_レビューで承認する設定の本番へ移した_PR_は_前の宛て先への承認でマージせず_移した後の承認を待つ(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _commit_strategy(repo, "web-develop", "develop", "production")
    outside = Moved(repo)
    outside.issue_text = {"title": "文言を直す", "body": "画面の文言だけを変える"}
    outside.merge_errors = [Failed("CI が落ちた")]
    assert run_with_mode(repo, outside)["step"] == "merge"
    strategy = section("web-trunk")
    strategy["approval"] |= {"via": "review"}
    path = repo / ".ndf/project.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "branch_strategy": strategy}))
    git(repo, "commit", "-qam", "main だけにする")
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/main")

    head = git(repo / ".worktrees/run/7", "rev-parse", "HEAD").strip()
    review = {"state": "APPROVED", "user": {"login": "boss"}, "commit_id": head, "submitted_at": "2000-01-01T00:00:00Z"}
    pull = SimpleNamespace(number=70, merged=False, state="open", head_sha=head)
    hub = SimpleNamespace(
        pull=lambda pr: pull,
        reviews=lambda pr: [review],
        permission=lambda login: "write",
        repository=lambda query, variables: {"pullRequest": {"reviewDecision": "APPROVED"}},
    )
    monkeypatch.setattr(outside, "_hub", lambda: hub)
    outside.target = "main"
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"], outside.calls.count("merge")) == ("waiting", "approve_merge", 1)
    note = data["approval"]["on_github"]
    assert note["since"] == data["base_moves"][-1]["at"]
    assert not on_github.settled(hub, note)  # ndf supervisor も続きを流さない
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    monkeypatch.chdir(repo)
    monkeypatch.setattr(run_cli, "_sweep", lambda main: [])
    monkeypatch.setattr(run_cli, "_prune", lambda main: [])
    monkeypatch.setattr(advance, "run_all", lambda *_args: [job])
    assert run_cli.main(["7"]) != 0  # 出す結果を fixture `_checked_emit` がスキーマに照らす

    review["submitted_at"] = "2999-01-01T00:00:00Z"
    assert on_github.settled(hub, note)
    assert run_with_mode(repo, outside)["status"] == "done"


@pytest.mark.parametrize(("state", "merged", "base"), [("open", False, "main"), ("closed", True, "main"), ("closed", False, None)])
def test_PR_の宛て先は_開いているかマージ済みの_PR_からだけ読む(
    monkeypatch: pytest.MonkeyPatch, state: str, merged: bool, base: Optional[str]
) -> None:
    out = Outside(Path("."), "o/r", "Read")
    pull = SimpleNamespace(state=state, merged=merged, base_ref="main")
    monkeypatch.setattr(out, "_hub", lambda: SimpleNamespace(pull=lambda pr: pull))
    assert real_pull_base(out, 70) == base
