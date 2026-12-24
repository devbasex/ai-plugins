"""`ndf run` の検証ブランチ: 作業ブランチのコミットを検証ブランチへ移して PR を出し、デプロイを待ってから本番へマージする。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Optional

import pytest
from ndf.adapters.github_create import Assignees
from ndf.domains.release import delivery_confirm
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

    def create_pr(self, branch: str, base: str, title: str, body: str, assignees: Assignees) -> int:
        if base == "main":
            return super().create_pr(branch, base, title, body, assignees)
        self.calls.append(f"pr {base}")
        self.picked[base] = git(self.origin, "log", "--format=%s%n%b", f"{base}..{branch}").split()
        assert body.startswith("Issue: https://github.com/o/r/issues/7\n\n")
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
    flow.drive(job, flow.load("standard"), steps.ACTIONS)
    return job.data


def test_standard_は検証ブランチへ_cherry_pick_の_PR_を出しデプロイを待ってから_main_へマージする(repo: Path, tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    _with_verify(repo, origin)
    outside = VerifyFake(repo, origin)
    data = drive_standard(repo, outside)
    assert data["status"] == "done", data.get("reason")
    assert outside.calls == [
        "ask",
        "ask",
        "check",
        "review",
        "ask",
        "pr",
        "pr qa/epsilon",
        "merge qa",
        "deploy deploy-qa.yml",
        "merge",
        "close",
    ]
    assert (
        outside.picked["qa/epsilon"] == ["題", "Refs", "#7"] * 2
    )  # テストと実装のコミット。作業ブランチのコミットだけを移す（main の設定のコミットは移さない）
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


def test_検証ブランチのデプロイを待つ間に落ちても_再開でマージ済みの_PR_を作り直さずデプロイの待ちから続ける(
    repo: Path, tmp_path: Path
) -> None:
    import multiprocessing
    import os
    import signal

    from ndf.domains.run import record

    origin = tmp_path / "origin.git"
    _with_verify(repo, origin)

    class Killed(VerifyFake):
        def await_deploy(self, workflow: str, branch: str, pr: int, seconds: float, interval: float) -> str:
            os.kill(os.getpid(), signal.SIGKILL)  # 検証ブランチへの PR をマージした後、デプロイを待つ間にプロセスが落ちる
            raise AssertionError

    child = multiprocessing.get_context("fork").Process(target=drive_standard, args=(repo, Killed(repo, origin)))
    child.start()
    child.join(60)
    assert child.exitcode == -signal.SIGKILL
    left = record.read(repo / ".ndf/run", 7)
    assert (left["step"], left["verify"]["qa/epsilon"]["merged"]) == ("verify", True)
    again = VerifyFake(repo, origin)
    data = drive_standard(repo, again)
    assert data["status"] == "done", data.get("reason")
    assert again.calls == ["deploy deploy-qa.yml", "merge", "close"]  # 検証ブランチへの PR を作り直さず、マージもし直さない
    assert data["verify"]["qa/epsilon"]["pr"] == 80


def _change(main: Path, name: str, text: str, *branches: str) -> None:
    """ファイル `name` を `text` にしたコミットを、リモートのブランチ `branches` のそれぞれの先頭へ足す。"""
    for branch in branches:
        git(main, "fetch", "-q", "origin")
        git(main, "checkout", "-q", "--detach", f"origin/{branch}")
        (main / name).write_text(text)
        git(main, "add", name)  # 記録の DB（.ndf/run）を含めない
        git(main, "commit", "-qm", f"{branch} の {name}")
        git(main, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")
    git(main, "checkout", "-q", "main")


def _set_verify(main: Path, origin: Path, **row: object) -> None:
    """検証ブランチ qa/epsilon の設定へ `row` を足して main へ入れる。"""
    _with_verify(main, origin)
    path = main / ".ndf/project.json"
    project = json.loads(path.read_text())
    project["branch_strategy"]["branches"]["verify"][0] |= row
    path.write_text(json.dumps(project))
    git(main, "commit", "-qam", "検証ブランチごとの設定")
    git(main, "push", "-q", "origin", "HEAD:refs/heads/main")


def _contains(origin: Path, base: str, head: str) -> bool:
    return git(origin, "merge-base", base, head).strip() == git(origin, "rev-parse", base).strip()


@pytest.mark.parametrize("include", [True, False])
def test_ベースブランチをマージする設定なら_検証ブランチへの_PR_の先頭がベースブランチの先頭を含む(
    repo: Path, tmp_path: Path, include: bool
) -> None:
    origin = tmp_path / "origin.git"
    _set_verify(repo, origin, include_base=include)
    _change(repo, "qa.txt", "検証ブランチだけ\n", "qa/epsilon")
    outside = VerifyFake(repo, origin)
    data = drive_standard(repo, outside)
    assert data["status"] == "done", data.get("reason")
    head = data["verify"]["qa/epsilon"]["head"]
    assert _contains(origin, "main", head) is include
    assert _contains(origin, "qa/epsilon", head)
    assert "qa.txt" not in git(origin, "ls-tree", "--name-only", outside.heads[-1])  # 作業ブランチには検証ブランチを混ぜない


def test_ベースブランチのマージが衝突したら_短命ブランチを捨て_相手のブランチを示して止まる(repo: Path, tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    _set_verify(repo, origin, include_base=True)
    _change(repo, "b.txt", "qa\n", "qa/epsilon")
    _change(repo, "b.txt", "main\n", "main")
    data = drive_standard(repo, VerifyFake(repo, origin))
    assert (data["status"], data["step"]) == ("stopped", "verify")
    assert "qa/epsilon へ main をマージすると衝突した" in data["reason"] and "b.txt" in data["reason"]
    assert not (repo / ".worktrees/run/7-for-qa-epsilon").exists()
    assert not git(repo, "branch", "--list", "run/7-for-qa-epsilon")
    assert not git(origin, "branch", "--list", "run/7-for-qa-epsilon")
    work = Path(data["worktree"])
    assert git(work, "rev-parse", "HEAD") == git(origin, "rev-parse", "run/7")  # 作業ブランチは PR に出したまま
    assert not git(work, "status", "--porcelain")


def test_ベースブランチが進んで検証ブランチへの_PR_が落ちたら_もう一度の実行でマージし直す(repo: Path, tmp_path: Path) -> None:
    origin = tmp_path / "origin.git"
    _set_verify(repo, origin, include_base=True)

    class Fallen(VerifyFake):
        def merge(self, pr: int, *args: object) -> None:  # type: ignore[override]
            if pr == 80:
                raise Failed("#80 の CI が 1 件落ちた", "main を含まない")
            super().merge(pr, *args)  # type: ignore[arg-type]

    data = drive_standard(repo, Fallen(repo, origin))
    assert (data["status"], data["step"]) == ("stopped", "verify")
    _change(repo, "new.txt", "進んだ\n", "main")
    again = drive_standard(repo, VerifyFake(repo, origin))
    assert again["status"] == "done", again.get("reason")
    assert "new.txt" in git(origin, "ls-tree", "--name-only", again["verify"]["qa/epsilon"]["head"])


class CommandFake(VerifyFake):
    """検証ブランチへの PR を origin へマージし、結果を読むコマンドは本物の部品で実行させる。"""

    def merge(self, pr: int, head: str, *args: object) -> None:  # type: ignore[override]
        if pr == 80:
            git(self.origin, "update-ref", "refs/heads/qa/epsilon", head)
        super().merge(pr, head, *args)  # type: ignore[arg-type]

    def pull_reader(self) -> SimpleNamespace:  # type: ignore[override]
        return SimpleNamespace(pull=lambda pr: SimpleNamespace(merge_sha=git(self.origin, "rev-parse", "qa/epsilon").strip()))


def test_検証ブランチのデプロイの結果をコマンドで読み_落ちたら止まり_もう一度の実行で待ちから続く(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    origin, state = tmp_path / "origin.git", tmp_path / "state"
    state.write_text("1")
    monkeypatch.setenv("QA_STATE", str(state))
    monkeypatch.setenv("QA_OTHER", "渡さない")
    command = 'test "$(git rev-parse HEAD)" = {revision} && test -z "$QA_OTHER" || exit 9; exit $(cat "$QA_STATE")'
    _set_verify(repo, origin, deploy={"command": command, "env": ["QA_STATE"], "timeout_seconds": 60})
    data = drive_standard(repo, CommandFake(repo, origin))
    assert (data["status"], data["step"]) == ("stopped", "verify")
    assert "qa/epsilon へマージしたが" in data["reason"] and "CD の結果が失敗（failure）" in data["reason"]
    state.write_text("0")
    again = CommandFake(repo, origin)
    data = drive_standard(repo, again)
    assert data["status"] == "done", data.get("reason")
    assert again.calls == ["merge", "close"]  # 検証ブランチへの PR を出し直さず、マージもし直さない
    assert "成功を返した" in data["verify"]["qa/epsilon"]["deploy"]


def test_検証ブランチのデプロイの結果を読むコマンドが上限の秒までに終わらなければ_理由を示して止まる(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = iter(range(0, 10_000, 100))
    monkeypatch.setattr(
        delivery_confirm.Reach.__new__, "__defaults__", (None, lambda: float(next(clock)), lambda s: None, subprocess.run, None)
    )
    origin = tmp_path / "origin.git"
    _set_verify(repo, origin, deploy={"command": "exit 75", "timeout_seconds": 350})
    data = drive_standard(repo, CommandFake(repo, origin))
    assert (data["status"], data["step"]) == ("stopped", "verify")
    assert "待ちの上限（350 秒）に当たった" in data["reason"]
