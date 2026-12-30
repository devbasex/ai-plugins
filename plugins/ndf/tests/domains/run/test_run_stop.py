"""#5874: `ndf run --stop <番号>` で流している Issue を止める。ほかの Issue は続き、もう一度実行すると止まった工程から続く。"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf import process_group, process_start
from ndf.domains.queue import person_holds
from ndf.domains.run import advance, children, detach, flow, halt, scratch
from ndf.domains.run import cli as run_cli
from ndf.domains.run import stop as stop_mod
from ndf.domains.run.outside import Outside

from .test_run import Fake, _with_phase


def _wait_for(check, seconds: float = 30.0) -> None:
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, "待ち切れない"
        time.sleep(0.05)


class Slow(Fake):
    """#7 の検査は本物の子（sleep）を起動して止められるまで待ち、#8 の検査は `release` まで待ってから通る。"""

    def __init__(self, main: Path, release: threading.Event):
        super().__init__(main)
        self.release = release

    def command(self, command: str, worktree: Path, seconds: float, env: Optional[dict] = None) -> Optional[str]:
        if worktree.name == "7":
            return Outside.command(self, "sleep 60", worktree, 120, env)
        assert self.release.wait(60)
        return super().command(command, worktree, seconds, env)


def _areas(folder: Path, number: int) -> list[Path]:
    """Issue `number` の一時領域（記録から読む）。並行して進むほかの Issue は工程の終わりに記録を消すので、その記録は読まない（#6346）。"""
    records = (folder / scratch.FOLDER).glob(f"{scratch.PREFIX}{number}-*.json")
    return [Path(json.loads(r.read_text())["path"]) for r in records]


def _results(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """出した結果 JSON を順に溜める。DBOS は最初に起動したときの標準エラーへログを書くので、テストごとに閉じる capsys を使わない。"""
    seen: list[dict] = []
    emit = run_cli.result.emit
    monkeypatch.setattr(run_cli.result, "emit", lambda obj, **kw: (seen.append(obj), emit(obj, **kw))[1])
    return seen


def test_2_件のうち_1_件を止めると子が残らず_もう_1_件は最後まで進み_もう一度実行すると止まった工程から続く(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_phase(repo, "initial")
    monkeypatch.chdir(repo)
    release = threading.Event()
    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: Slow(main, release))
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda self: "o/r")
    folder, results = repo / ".ndf/run", _results(monkeypatch)
    got: dict[str, list[flow.Job]] = {}
    runner = threading.Thread(target=lambda: got.setdefault("jobs", advance.run_all([7, 8], 2, repo)))
    runner.start()
    try:
        _wait_for(lambda: any(children.issue_folder(folder, 7).glob(f"*{children.SUFFIX}")))
        [record] = children.issue_folder(folder, 7).glob(f"*{children.SUFFIX}")
        child = json.loads(record.read_text())["pid"]
        [area] = _areas(folder, 7)
        # 本番では --stop は別のプロセスから打つ。テストは同じプロセスなので、動いている記録を別のプロセスのものとみなす
        with monkeypatch.context() as patched:
            patched.setattr(run_cli.report, "busy_elsewhere", lambda data: data.get("status") == flow.RUNNING)
            assert run_cli._stop_issues([7], repo) == 0  # main は抜けるときに記録の DB を閉じるので、流している途中は中を呼ぶ
        out = results[-1]
        [item] = out["items"]
        assert (out["status"], item["result"], item["children"]) == ("ok", halt.USER_STOP, [child])
        assert not process_group.group_alive(child) and not area.exists()  # 止めた Issue の一時領域も残らない（#5970）
        assert run_cli._progress([], repo) == 0  # 人が止めたことが種類の値で分かる
        status = {i["name"]: i for i in results[-1]["items"]}
        assert (status["#7"]["result"], status["#7"]["step"], status["#8"]["result"]) == (halt.USER_STOP, "check", flow.RUNNING)
    finally:
        release.set()
        runner.join(timeout=60)
    jobs = {j.number: j.data for j in got["jobs"]}
    assert (jobs[7]["status"], jobs[8]["status"]) == (halt.USER_STOP, flow.DONE)
    assert not halt.requested(folder, 7)
    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: Fake(main))
    [again] = advance.run_all([7], None, repo)
    assert again.data["status"] == flow.DONE
    steps = [t["step"] for t in again.data["times"]]
    assert steps.count("prepare") == 1 and steps.count("build") == 1  # 済んだ工程はやり直さず、止まった check から続く
    assert steps[-12:] == [
        "check", "need_review", "review", "docs", "read_guides", "check_docs", "review_docs", "pr", "approve_merge", "merge", "deploy", "close",
    ]  # fmt: skip


def test_動いていない番号を渡しても何もせず_not_running_で知らせる(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder, results = repo / ".ndf/run", _results(monkeypatch)
    folder.mkdir(parents=True)
    done = flow.Job.open(7, folder, repo, Fake(repo))
    done.data.update(status=flow.DONE, step=None)
    flow.keep(done)
    monkeypatch.chdir(repo)
    assert run_cli.main(["--stop", "7", "99"]) == 0
    out = results[-1]
    assert [(i["name"], i["result"]) for i in out["items"]] == [("#7", halt.NOT_RUNNING), ("#99", halt.NOT_RUNNING)]
    assert out["metrics"]["stopped_by_user"] == 0
    assert not (folder / halt.FOLDER).exists()
    assert run_cli.main(["--status", "7"]) == 0
    assert results[-1]["items"][0]["result"] == flow.DONE  # 記録を変えない
    with pytest.raises(SystemExit):
        run_cli.main(["--stop"])


def test_別のホストの記録は落ちたものとみなし_止めず_not_running_で知らせる(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder, results = repo / ".ndf/run", _results(monkeypatch)
    folder.mkdir(parents=True)
    busy = flow.Job.open(7, folder, repo, Fake(repo))
    busy.data.update(status=flow.RUNNING, step="build", host="other-host", pid=1, pid_start=process_start.recorded_start(1))
    flow.keep(busy)
    monkeypatch.chdir(repo)
    assert run_cli.main(["--stop", "7"]) == 0
    out = results[-1]
    assert [(i["name"], i["result"]) for i in out["items"]] == [("#7", halt.NOT_RUNNING)]
    assert out["metrics"] == {"issues": 1, halt.USER_STOP: 0}
    assert not halt.requested(folder, 7)  # 求めを書かない


def test_止める求めのある_Issue_の子は起動した直後に止める(tmp_path: Path) -> None:
    folder = tmp_path / "run"
    halt.request(folder, 7)
    with children.owned_by_issue(folder, 7):
        out = Outside(tmp_path, "o/r", "Read").command("sleep 60", tmp_path, 30)
    assert out is not None and list(children.issue_folder(folder, 7).glob(f"*{children.SUFFIX}")) == []


def test_繰り返しが起動し直す回はマーカーから外した_Issue_を進めない(tmp_path: Path) -> None:
    mark = tmp_path / "mark.json"
    assert detach.still_listed(mark, [7, 8]) == [7, 8]  # マーカーが無ければそのまま
    mark.write_text(json.dumps({"issues": [8]}))
    assert detach.still_listed(mark, [7, 8]) == [8]


@pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux が無い")
def test_stop_closes_emptied_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TMUX_TMPDIR", str(tmp_path))
    monkeypatch.delenv("TMUX", raising=False)
    exe = tmp_path / "fake-ndf"
    exe.write_text("#!/bin/sh\nsleep 60\n")
    exe.chmod(0o755)
    monkeypatch.setattr(detach.identity, "entrypoint", lambda _root: exe)
    main, folder = tmp_path / "repo", tmp_path / "rec"
    main.mkdir()
    got = detach.start_detached(["7", "8"], [7, 8], main, folder, dict(os.environ))
    assert got.session is not None
    name = got.session.name
    [left] = detach.drop_issue(folder, os.environ, 7)
    assert left.issues == [8] and [s.issues for s in detach.sessions(folder, os.environ)] == [[8]]
    [left] = detach.drop_issue(folder, os.environ, 8)
    assert left.issues == []
    assert detach.close_emptied(folder, os.environ, name, time.monotonic())  # 待ちの上限を過ぎていれば、残ったセッションを閉じる
    assert not detach.server(os.environ, name).has(name) and not (folder / detach.FOLDER / f"{name}.json").exists()


def test_中断の求めで止まった_Issue_は_人の_stop_と違う理由を記録し_人の求めを書き換えない(repo: Path) -> None:
    folder = repo / ".ndf/run"
    folder.mkdir(parents=True)
    halt.request(folder, 8)
    for number, reason in ((7, halt.PAUSE_REASON), (8, halt.REASON)):
        job = flow.Job.open(number, folder, repo, Fake(repo))
        halt.request_pause(folder, number)
        flow._record_stop(job, halt.Halted())
        assert (job.data["status"], job.data["reason"]) == (halt.USER_STOP, reason)
        assert not halt.requested(folder, number)


def test_保留の求めで工程の境目に止まった_Issue_は_作業場所とブランチと_PR_と記録が残り_止まった工程から続く(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _with_phase(repo, "initial")
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda self: "o/r")
    folder, held = repo / ".ndf/run", Fake(repo)
    create = held.create_pr

    def create_then_hold(*args: Any) -> int:
        person_holds.ask_stop(folder, [7])  # PR を作っている間に、人が ndf supervisor --hold 7 を打った
        return create(*args)

    monkeypatch.setattr(held, "create_pr", create_then_hold)
    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: held)
    [job] = advance.run_all([7], None, repo)
    assert (job.data["status"], job.data["reason"], job.data["step"]) == (halt.USER_STOP, halt.HOLD_REASON, "approve_merge")
    assert Path(job.data["worktree"]).is_dir() and job.data["pr"] == held.next_pr
    branches = subprocess.run(["git", "branch", "--list", job.data["branch"]], cwd=repo, check=True, capture_output=True, text=True)
    assert job.data["branch"] in branches.stdout
    monkeypatch.setattr(held, "create_pr", create)
    [again] = advance.run_all([7], None, repo)
    steps = [t["step"] for t in again.data["times"]]
    assert (again.data["status"], steps.count("build"), steps.count("pr")) == (flow.DONE, 1, 1)


def test_止める求めは書いた側を残し_止まりの記録と状態に出す(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = repo / ".ndf/run"
    folder.mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "s-1")
    monkeypatch.setattr(halt.sys, "argv", ["ndf", "run", "--stop", "7"])
    halt.request(folder, 7)
    job = flow.Job.open(7, folder, repo, Fake(repo))
    flow._record_stop(job, halt.Halted())
    by = {"command": "ndf run --stop 7", "pid": os.getpid(), "session": "s-1"}
    assert (job.data["status"], job.data["reason"], job.data["halted_by"]) == (halt.USER_STOP, halt.REASON, by)
    assert run_cli.report.status_row(job.data)["halted_by"] == by


@pytest.mark.parametrize("content", [None, "{壊れた", json.dumps({"issue": 7, "at": 0, "reason": halt.REASON})])
def test_書いた側の分からない求めで止まると_人が止めたと記録しない(repo: Path, content: Optional[str]) -> None:
    folder = repo / ".ndf/run"
    (folder / halt.FOLDER).mkdir(parents=True)
    if content is not None:  # None は求めが消えた後に止まりを記録する場合
        (folder / halt.FOLDER / "7.json").write_text(content, encoding="utf-8")
    job = flow.Job.open(7, folder, repo, Fake(repo))
    flow._record_stop(job, halt.Halted())
    assert (job.data["status"], job.data["reason"], job.data["halted_by"]) == (flow.STOPPED, halt.UNKNOWN_REASON, None)
    assert not halt.requested(folder, 7)


def _frozen_records(monkeypatch: pytest.MonkeyPatch, pid: int, numbers: list[int]) -> None:
    """Issue `numbers` を、工程の境目に来ないプロセス `pid` が merge の工程で流している記録にし、止まりを待たない。"""
    records = [
        {**flow.first_record(n), "issue": n, "status": flow.RUNNING, "step": "merge", "updated_at": "2026-12-17T19:32:00+00:00",
         "pid": pid, "pid_start": process_start.recorded_start(pid), "host": socket.gethostname()}
        for n in numbers
    ]  # fmt: skip
    monkeypatch.setattr(
        stop_mod.report, "issue_records", lambda folder, wanted=(): [r for r in records if not wanted or r["issue"] in wanted]
    )
    monkeypatch.setattr(stop_mod.halt, "wait_end", time.monotonic)


def test_待ちの上限までに工程の境目に来ないプロセスは終わらせ_lost_と最後に記録が変わった時刻を返す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    frozen = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        _frozen_records(monkeypatch, frozen.pid, [1023])
        items, _notes = stop_mod.stop_issues(tmp_path, [1023], {})
        assert frozen.wait(10) is not None  # 終わった
    finally:
        frozen.kill()
        frozen.wait()
    [item] = items
    assert item["result"] == run_cli.report.LOST and "2026-12-17T19:32:00+00:00" in item["reason"] and "merge" in item["reason"]
    assert not halt.requested(tmp_path, 1023)


def test_止めない_Issue_も流すプロセスは終わらせず_求めを残す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    frozen = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        _frozen_records(monkeypatch, frozen.pid, [1023, 1045])
        items, _notes = stop_mod.stop_issues(tmp_path, [1023], {})
        assert frozen.poll() is None  # 1045 を道連れにしない
    finally:
        frozen.kill()
        frozen.wait()
    assert [i["result"] for i in items] == [halt.REQUESTED]
    assert halt.requested(tmp_path, 1023)


def test_止めた理由を添えると_止める求めに残り_stop_が無ければ受け取らない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _frozen_records(monkeypatch, os.getpid(), [7, 8])  # 8 も流すプロセスなので終わらせない
    monkeypatch.setattr(stop_mod.report, "busy_elsewhere", lambda data: True)
    monkeypatch.chdir(repo)
    assert run_cli.main(["--stop", "7", "--reason", "#50 の直しを\n待つ"]) == 0
    asked = halt.read(repo / ".ndf/run", 7)
    assert asked is not None and asked["reason"] == f"{halt.REASON}。止めた理由: #50 の直しを 待つ"
    with pytest.raises(SystemExit):
        run_cli.main(["7", "--reason", "#50 を待つ"])
