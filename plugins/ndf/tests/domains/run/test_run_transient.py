"""一時的な失敗を `ndf run` の中でリトライし、止まりから再開までの時間を記録して集計する（#6068）。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf.adapters.git import GitError
from ndf.adapters.github import GitHubError
from ndf.domains.run import cli as run_cli
from ndf.domains.run import flow, halt, report
from ndf.domains.run.outside import Failed, Outside

from .test_run import Fake, drive

REF_RACE = "git push が失敗（終了コード 1）: error: cannot lock ref 'refs/heads/run/7': is at aaa but expected bbb"


@pytest.fixture(autouse=True)
def _no_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    real = flow.limits.value
    monkeypatch.setattr(flow.limits, "value", lambda name, key: 0 if (name, key) == (flow.TRANSIENT, "interval") else real(name, key))


@pytest.mark.parametrize(
    "passing",
    [
        GitError(REF_RACE),
        GitError("git fetch が失敗（終了コード 128）: fatal: unable to access 'https://x/': The requested URL returned error: 502"),
        GitHubError("Bad gateway", status=502),
        GitHubError("届かない", unreached=True),
        Failed("#70 が merge queue から外れた", "記録", transient=True),
    ],
)
def test_一時的な失敗は_1_回の実行の中で同じ工程をリトライし_AI_に直させない(repo: Path, passing: Exception) -> None:
    outside = Fake(repo)
    outside.merge_errors = [passing, passing]
    data = drive(repo, outside)
    assert (data["status"], data["repairs"]) == ("done", 0)
    assert outside.calls == ["ask", "check", "pr", "merge", "merge", "merge", "close"]


def test_一時的な失敗が決まった回数を超えて残れば_理由を残して止まる(repo: Path) -> None:
    outside = Fake(repo)
    outside.merge_errors = [GitHubError("Bad gateway", status=502)] * 9
    data = drive(repo, outside)
    assert (data["status"], data["step"], data["reason"]) == ("stopped", "merge", "GitHubError: Bad gateway")
    assert outside.calls.count("merge") == flow.limits.value(flow.TRANSIENT, "attempts")


@pytest.mark.parametrize("lasting", [GitHubError("権限が無い", status=403), GitError("git push が失敗: ! [rejected] (non-fast-forward)")])
def test_リトライしても通らない失敗は_すぐに止まる(repo: Path, lasting: Exception) -> None:
    outside = Fake(repo)
    outside.merge_errors = [lasting]
    assert drive(repo, outside)["status"] == "stopped"
    assert outside.calls.count("merge") == 1


def test_リトライを待つ間も人の_stop_で止まる(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    outside = Fake(repo)

    def merge(*_args: Any) -> None:
        outside.calls.append("merge")
        halt.request(repo / ".ndf/run", 7)
        raise GitHubError("Bad gateway", status=502)

    monkeypatch.setattr(outside, "merge", merge)
    assert drive(repo, outside)["status"] == halt.USER_STOP
    assert outside.calls.count("merge") == 1


@pytest.mark.parametrize(("branch", "transient"), [(None, True), ("gh-readonly-queue/main/pr-70-abc", False)])
def test_merge_queue_から外れたとき_落ちた実行が無ければ一時的な失敗とする(branch: Optional[str], transient: bool) -> None:
    runs = [{"head_branch": branch, "html_url": "https://x/1"}] if branch else []
    hub: Any = SimpleNamespace(
        merge_queue_place=lambda pr: None, pull=lambda pr: SimpleNamespace(merged=False), failed_runs=lambda event: runs
    )
    with pytest.raises(Failed) as got:
        Outside(Path("."), "o/r", "Read")._await_queue(hub, 70, 60, 1)
    assert got.value.transient is transient
    assert ("https://x/1" in str(got.value.log)) is not transient


def test_止まりから再開までの時間の中央値が_report_に出る(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    clock = iter(["2026-12-14T00:00:00+00:00", "2026-12-14T00:01:40+00:00", "2026-12-14T01:00:00+00:00", "2026-12-14T01:05:00+00:00"])
    outside = Fake(repo)
    outside.merge_errors = [Failed("1 回目"), Failed("2 回目")]
    real = {name: getattr(flow, name) for name in ("_record_stop", "_resume_fields")}

    def at_clock(name: str) -> Any:
        def call(job: flow.Job, *rest: Any) -> Any:
            if name == "_resume_fields" and job.data["stopped_at"] is None:
                return real[name](job)
            with monkeypatch.context() as patch:
                fixed = next(clock)
                patch.setattr(flow, "now", lambda: fixed)
                return real[name](job, *rest)

        return call

    for name in real:
        monkeypatch.setattr(flow, name, at_clock(name))
    assert drive(repo, outside)["resumes"] == []  # 止まったままの分は数えない
    drive(repo, outside)
    data = drive(repo, outside)
    assert (data["status"], data["stopped_at"], [r["step"] for r in data["resumes"]]) == ("done", None, ["merge", "merge"])
    monkeypatch.chdir(repo)
    assert run_cli.main(["--report"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["items"][0]["resume_seconds"] == [100, 300]
    assert (out["metrics"]["resumes"], out["metrics"]["resume_seconds_median"]) == (2, 200)


def test_再開が無ければ中央値は空になる() -> None:
    assert report.resume_medians([{"resume_seconds": []}]) == {"resumes": 0, "resume_seconds_median": None}
