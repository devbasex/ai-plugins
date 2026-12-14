"""`ndf run` の検証ブランチ: 作業ブランチのコミットを検証ブランチへ移して PR を出し、デプロイを待ってから本番へマージする。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import pytest
from ndf.domains.run import flow, steps
from ndf.domains.run.outside import Failed, Outside
from strategy_fixture import section

from .conftest import git
from .test_run import Fake


class VerifyFake(Fake):
    """検証ブランチの PR とデプロイの待ちも差し替える。`deploy_errors` はデプロイの待ちで上げる例外。"""

    def __init__(self, main: Path, origin: Path):
        super().__init__(main)
        self.origin = origin
        self.picked: dict[str, list[str]] = {}
        self.deploy_errors: list[Exception] = []

    def create_pr(self, branch: str, base: str, title: str, body: str) -> int:
        if base == "main":
            return super().create_pr(branch, base, title, body)
        self.calls.append(f"pr {base}")
        self.picked[base] = git(self.origin, "log", "--format=%s%n%b", f"{base}..{branch}").split()
        assert "Refs #7" in body and "Closes" not in body  # 検証ブランチのマージで Issue を閉じない
        return 80

    def merge(self, pr: int, head: str, checks: object, seconds: float, interval: float, method: Optional[str] = None) -> None:
        if pr == 80:
            self.calls.append("merge qa")
            return
        super().merge(pr, head, checks, seconds, interval, method)

    def required_checks(self, branch: str) -> list[str]:
        return ["qa-ci"]

    def await_deploy(self, workflow: str, branch: str, pr: int, seconds: float, interval: float) -> str:
        self.calls.append(f"deploy {workflow}")
        if self.deploy_errors:
            raise self.deploy_errors.pop(0)
        return "https://github.com/o/r/actions/runs/1"


def _with_verify(main: Path, origin: Path) -> None:
    """carmo-system-console と同じ形: main へ出し、検証ブランチ qa/epsilon へも出してデプロイを待つ。"""
    project = json.loads((main / ".ndf/project.json").read_text())
    strategy = section("web-trunk")
    strategy["branches"]["verify"] = [{"branch": "qa/epsilon", "deploy": "deploy-qa.yml"}]
    project |= {"branch_strategy": strategy, "phase": "initial"}  # 本番へのマージの承認は test_run_merge_approval.py で確かめる
    (main / ".ndf/project.json").write_text(json.dumps(project))
    git(main, "commit", "-qam", "検証ブランチの設定")
    git(main, "push", "-q", "origin", "HEAD:refs/heads/main", "HEAD:refs/heads/qa/epsilon")


@pytest.mark.parametrize("mode", ["hotfix", "light"])
def test_軽いモードも検証ブランチへ入れて確かめてから_main_へマージする(repo: Path, tmp_path: Path, mode: str) -> None:
    origin = tmp_path / "origin.git"
    _with_verify(repo, origin)
    outside = VerifyFake(repo, origin)
    (repo / ".ndf/run").mkdir(exist_ok=True)
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    flow.drive(job, flow.load(mode), steps.ACTIONS)
    assert job.data["status"] == "done", job.data.get("reason")
    assert outside.calls[-5:] == ["pr qa/epsilon", "merge qa", "deploy deploy-qa.yml", "merge", "close"]


def drive_standard(main: Path, outside: Fake) -> dict:
    folder = main / ".ndf/run"
    folder.mkdir(exist_ok=True)
    job = flow.Job.open(7, folder, main, outside)
    job.data.setdefault("mode_files", [])  # モードを決める工程が残す値
    flow.drive(job, flow.load("standard"), steps.ACTIONS)
    if (job.data["status"], job.data["step"]) == ("waiting", "approve_design"):
        flow.answer(job, True)  # 設計の承認は検証ブランチの工程より前にある
        job = flow.Job.open(7, folder, main, outside)
        flow.drive(job, flow.load("standard"), steps.ACTIONS)
    return job.data


def test_standard_は検証ブランチへ_cherry_pick_の_PR_を出しデプロイを待ってから_main_へマージする(repo: Path, tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    _with_verify(repo, origin)
    outside = VerifyFake(repo, origin)
    data = drive_standard(repo, outside)
    assert data["status"] == "done", data.get("reason")
    assert outside.calls == ["ask", "ask", "check", "review", "pr", "pr qa/epsilon", "merge qa", "deploy deploy-qa.yml", "merge", "close"]
    assert outside.picked["qa/epsilon"] == ["題", "Refs", "#7"]  # 作業ブランチのコミットだけを移す（main の設定のコミットは移さない）
    assert data["verify"]["qa/epsilon"] == {
        "branch": "run/7-for-qa-epsilon", "head": data["verify"]["qa/epsilon"]["head"], "pr": 80, "merged": True,
        "deploy": "https://github.com/o/r/actions/runs/1",
    }  # fmt: skip
    assert outside.bases == ["main"]
    assert not git(origin, "branch", "--list", "run/7-for-qa-epsilon")  # 短命ブランチはマージの後に消す
    assert not (repo / ".worktrees/run/7-for-qa-epsilon").exists()


def test_デプロイが落ちたら理由を残して止まり_再実行でデプロイの待ちから続ける(repo: Path, tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    _with_verify(repo, origin)
    outside = VerifyFake(repo, origin)
    outside.deploy_errors = [Failed("qa/epsilon のデプロイ（deploy-qa.yml）が通らない（failure）: https://x")]
    data = drive_standard(repo, outside)
    assert (data["status"], data["step"]) == ("stopped", "verify")
    assert "通らない（failure）" in data["reason"]
    assert "merge" not in outside.calls  # 本番へはマージしない
    again = VerifyFake(repo, origin)
    assert drive_standard(repo, again)["status"] == "done"
    assert again.calls == ["deploy deploy-qa.yml", "merge", "close"]


def test_検証ブランチへの_cherry_pick_が衝突したら止まる(repo: Path, tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    _with_verify(repo, origin)
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", "-b", "qa/epsilon", str(origin), str(other))
    (other / "a.txt").write_text("qa だけの変更\n")
    git(other, "commit", "-qam", "qa だけ")
    git(other, "push", "-q")
    outside = VerifyFake(repo, origin)
    data = drive_standard(repo, outside)
    assert (data["status"], data["step"]) == ("stopped", "verify")
    assert "qa/epsilon の上へ作業ブランチのコミットを移すと衝突した" in data["reason"]
    assert not (repo / ".worktrees/run/7-for-qa-epsilon").exists()


def test_デプロイの待ちはマージのコミットの実行が終わるまで読み直し_落ちたら理由を返す(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from ndf.domains.run import outside as outside_mod

    asked: list[tuple[str, str, str]] = []

    def hub_of(*reads: list[dict]) -> SimpleNamespace:
        rows = iter(reads)
        return SimpleNamespace(
            pull=lambda pr: SimpleNamespace(merge_sha="m1"),
            workflow_runs=lambda w, b, c: asked.append((w, b, c)) or next(rows),
        )

    out = Outside(Path("."), "o/r", "Read")
    monkeypatch.setattr(outside_mod.time, "sleep", lambda s: None)
    done = {"status": "completed", "conclusion": "success", "html_url": "https://ok"}
    monkeypatch.setattr(out, "_hub", lambda: hub_of([], [{**done, "status": "in_progress"}], [done]))
    assert out.await_deploy("deploy-qa.yml", "qa/epsilon", 80, 60, 1) == "https://ok"
    assert asked == [("deploy-qa.yml", "qa/epsilon", "m1")] * 3
    monkeypatch.setattr(out, "_hub", lambda: hub_of([{**done, "conclusion": "failure", "html_url": "https://ng"}]))
    with pytest.raises(Failed, match="通らない（failure）: https://ng"):
        out.await_deploy("deploy-qa.yml", "qa/epsilon", 80, 60, 1)
