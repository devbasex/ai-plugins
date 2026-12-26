"""`ndf run` の結果 JSON（進めた Issue の行・要約・リリースの成否・`--detach` の起動）の現状固定テスト（#5990）。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from ndf.adapters import github
from ndf.contracts import causes, exit_codes
from ndf.domains.run import advance, detach, flow, release
from ndf.domains.run import cli as run_cli
from ndf.domains.run.spend import Spend

# サブスクリプションのアカウントだけで流した Issue の使用量（トークンを読めた呼び出しが無い）
NOTHING = {"usd_estimated": 0.0, "usd_metered": 0.0, "tokens": Spend().tokens_record()}
NOTHING_TEXT = Spend().line()
# 結果の metrics の使用量の合計（換算の額の後に足す項目）
NO_TOTAL = {"usd_metered": 0.0, "tokens": Spend().tokens_record(), "used": NOTHING_TEXT}


def _job(number: int, status: str, **data: Any) -> Any:
    job = SimpleNamespace(number=number, name=f"#{number}", restarted=None, data={"status": status, "usd": 0.5, **NOTHING, **data})
    job.save, job.ticket = job.data.update, lambda: None
    return job


def _row(number: int, result: str, **extra: Any) -> dict[str, Any]:
    used = {**NOTHING, "used": NOTHING_TEXT}
    return {"kind": "issue", "name": f"#{number}", "result": result, "pr": None, "usd": 0.5, **used, "docs": None, "mode": None, **extra}


@pytest.fixture
def run(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> Any:
    """`jobs` を進め終えたことにして `ndf run` を打ち、終了コードと結果 JSON を返す。"""
    monkeypatch.chdir(repo)
    monkeypatch.setattr(run_cli, "_sweep", lambda main: ["残した worktree"])
    monkeypatch.setattr(run_cli, "_prune", lambda main: [])
    monkeypatch.setattr(flow, "keep", lambda job: None)

    def go(jobs: list[Any], *argv: str) -> tuple[int, dict[str, Any]]:
        monkeypatch.setattr(advance, "run_all", lambda *_args: jobs)
        code = run_cli.main([*(str(j.number) for j in jobs), *argv])
        return code, json.loads(capsys.readouterr().out.strip().splitlines()[-1])

    return go


@pytest.mark.ndf_bad_result  # items の disk を結果のスキーマ（contracts）がまだ持たない。今の出力をそのまま固定する
def test_止まった_Issue_があれば_種類ごとの行と足りないものを返し_リリースしない(run: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(release, "release", lambda *_args: pytest.fail("止まった Issue があればリリースしない"))
    monkeypatch.delenv("NDF_ASK_SCREEN", raising=False)
    stopped = {"step": "check", "reason": "検査が落ちた"}
    jobs = [
        _job(1, flow.DONE),
        _job(2, flow.CLOSED),
        _job(3, flow.STOPPED, **stopped, disk={"free": 1}),
        _job(4, flow.WAITING, step="approve_merge", reason="待つ", approval={"what": "本番"}),
    ]
    code, out = run(jobs, "--release", "patch")
    assert code == exit_codes.code_of("incomplete")
    # 承認待ちは、フロントの無い会話の窓口（cli）が AskUserQuestion で問う入力を添える（#6487）
    asked = out["items"][3].pop("ask")
    assert (asked["window"], asked["ask_user_question"]["metadata"]) == ("cli", {"source": "ndf-gate:2"})
    assert out["items"] == [
        _row(1, flow.DONE),
        _row(2, flow.CLOSED),
        _row(3, flow.STOPPED, **stopped, worktree=None, disk={"free": 1}),
        _row(4, flow.WAITING, step="approve_merge", reason="待つ", worktree=None, approval={"what": "本番"}),
    ]
    assert out["metrics"] == {"done": 1, "stopped": 2, flow.CLOSED: 1, "usd": 2.0, **NO_TOTAL}
    assert out["gaps"] == [
        {"kind": "check", "name": "#3", "reason": "検査が落ちた"},
        {"kind": "approve_merge", "name": "#4", "reason": "待つ"},
    ]
    assert out["warnings"] == ["残した worktree"]
    assert out["cause"]["detail"].startswith("4 件のうち 2 件が止まった。")


def test_終われば残った条件と閉じていた件数を要約に書き_リリースを_1_度だけ行う(run: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    levels: list[str] = []
    monkeypatch.setattr(release, "release", lambda level, *_args: levels.append(level) or {"version": "1.2.4"})
    jobs = [_job(1, flow.DONE), _job(2, flow.DONE, unmet=["実機で確かめる"]), _job(3, flow.CLOSED)]
    code, out = run(jobs, "--release", "minor")
    assert code == 0
    assert out["items"][1] == _row(2, flow.PARTIAL, unmet=["実機で確かめる"])
    assert out["metrics"] == {
        "done": 2, "stopped": 0, flow.CLOSED: 1, "usd": 1.5, **NO_TOTAL, "partial": 1, "release": {"version": "1.2.4"}
    }  # fmt: skip
    assert out["summary"] == (
        "2 件の Issue をマージした（うち 1 件は満たしていない受け入れ条件が残り、Issue を開いたまま残した。残りは items の unmet）"
        "（ほかに 1 件は Issue が閉じているので流していない）"
    )
    assert "release" not in run(jobs, "--release", "minor")[1]["metrics"] and levels == ["minor"]


@pytest.mark.parametrize(
    ("jobs", "detail"),
    [([], "リリースに失敗した: 届かない"), ([_job(1, flow.DONE)], "1 件の Issue をマージしたが、リリースに失敗した: 届かない")],
)
def test_リリースに失敗したら_マージした_Issue_の結果を添えて止まる(
    run: Any, monkeypatch: pytest.MonkeyPatch, jobs: list[Any], detail: str
) -> None:
    def broken(*_args: Any) -> None:
        raise RuntimeError("届かない")

    monkeypatch.setattr(release, "release", broken)
    code, out = run(jobs, "--release", "patch")
    assert (code, out["cause"]["detail"]) == (causes.exit_code("unknown"), detail)
    assert len(out["items"]) == len(jobs) and "release" not in out["metrics"] and "gaps" not in out


def test_issue_6622_やり直しを使い切った_5xx_は停止理由_transient_で返り_ほかの失敗は_unknown_のまま(
    run: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    for status, kind in ((503, "transient"), (422, "unknown")):

        def broken(*_args: Any, status: int = status) -> None:
            raise github.GitHubError("届かない", status)

        monkeypatch.setattr(release, "release", broken)
        code, out = run([], "--release", "patch")
        assert (code, out["cause"]["kind"]) == (causes.exit_code(kind), kind)


@pytest.mark.ndf_bad_result  # items の session の行 を結果のスキーマ（contracts）がまだ持たない。今の出力をそのまま固定する
def test_detach_は起動したセッションの行を返し_起動できなければ理由で止まる(run: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(detach, "tmux_missing", lambda environ: None)
    monkeypatch.setattr(detach, "start_detached", lambda *_args, **_kw: detach.Launched("始めた", detach.Session("ndf-run-a-1", [7])))
    code, out = run([SimpleNamespace(number=7)], "--detach")
    session = {"server": "ndf-run-a-1", "session": "ndf-run-a-1", "attach": "tmux -L ndf-run-a-1 attach -t =ndf-run-a-1"}
    assert (code, out["summary"], out["metrics"]) == (0, "始めた", {"issues": 1})
    assert out["items"] == [{"kind": "session", "name": "ndf-run-a-1", "result": "started", **session}]
    monkeypatch.setattr(detach, "start_detached", lambda *_args, **_kw: detach.Launched("作れない"))
    code, out = run([SimpleNamespace(number=7)], "--detach")
    assert (code, out["cause"]["detail"], out["items"]) == (exit_codes.code_of("precondition"), "作れない", [])


def test_新しいバージョンのために止まった_Issue_があれば_起動し直す終了コードで返しリリースしない(
    run: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(release, "release", lambda *_args: pytest.fail("起動し直すまでリリースしない"))
    moved = {"from": "1.0.0", "to": "1.0.1", "entrypoint": "/new/bin/ndf"}
    code, out = run([_job(1, flow.STOPPED, step="check", reason="新しいバージョン", relaunch=moved)], "--release", "patch")
    assert code == causes.exit_code("relaunch")
    assert out["metrics"] == {"done": 0, "stopped": 1, flow.CLOSED: 0, "usd": 0.5, **NO_TOTAL, "relaunch": moved}
    assert "gaps" not in out and out["cause"]["detail"].startswith("NDF の新しいバージョン 1.0.1 がある（動いているのは 1.0.0）")
