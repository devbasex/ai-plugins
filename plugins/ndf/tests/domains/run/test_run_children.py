"""#5882: `ndf run` が起動した子の組を Issue ごとに記録し、本体が kill された後も前の回の子を残さない。"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest
from ndf import process_group
from ndf.adapters import claude
from ndf.core.json_files import write_json
from ndf.domains.run import advance, children, flow, lock, report, stops
from ndf.domains.run.outside import Outside


def _records(folder: Path, number: int) -> list[Path]:
    return sorted(children.issue_folder(folder, number).glob(f"*{children.SUFFIX}"))


def _wait_for(check, seconds: float = 20.0) -> None:
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, "待ち切れない"
        time.sleep(0.05)


def _orphan(folder: Path, number: int) -> subprocess.Popen:
    """前の回が落ちて残した子（新しいセッションの sleep）と、その記録を作る。"""
    proc = subprocess.Popen(["sleep", "60"], start_new_session=True)
    write_json(
        children.issue_folder(folder, number) / f"{proc.pid}{children.SUFFIX}",
        {"pid": proc.pid, "host": socket.gethostname(), "started": 0},
    )
    return proc


def test_AI_は新しい組で起動し_組は呼び出しの間だけ記録される(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder, seen = tmp_path / "run", []

    def fake_call(args, prompt, seconds, cwd, options):
        options.started(4242)
        seen.append((options.new_group, [json.loads(p.read_text())["pid"] for p in _records(folder, 7)]))
        answer = {"findings": []}
        return type("Reply", (), {"ok": True, "answer": answer, "cost": 0.1, "raw": "", "error": None, "account": None})()

    monkeypatch.setattr(claude, "call_claude", fake_call)
    with children.owned_by_issue(folder, 7):
        Outside(tmp_path, "o/r", "Read").review("p", tmp_path, {"seconds": 1}, "workflow/run/review.schema.json")
    assert seen == [(True, [4242])]
    assert _records(folder, 7) == []


def test_前の回の記録に残る組を止め_ほかの_Issue_の子は止めない(tmp_path: Path) -> None:
    folder = tmp_path / "run"
    mine, other = _orphan(folder, 7), _orphan(folder, 8)
    try:
        assert children.stop_recorded(folder, 7) == [mine.pid]
        mine.wait(timeout=10)  # テストでは自分の子なので回収する（本番では前の回の親が落ちて引き取られている）
        assert not process_group.group_alive(mine.pid) and _records(folder, 7) == []
        assert other.poll() is None and len(_records(folder, 8)) == 1
    finally:
        process_group.stop_detached_group(other.pid)
        other.wait(timeout=10)


def test_別のホストの記録は止めずに断り_cli_は止まりにする(tmp_path: Path) -> None:
    folder = tmp_path / "run"
    write_json(children.issue_folder(folder, 7) / f"1{children.SUFFIX}", {"pid": 1, "host": "elsewhere", "started": 0})
    job = flow.Job(7, folder, tmp_path, Outside(tmp_path, "o/r", "Read"), flow.first_record(7))
    assert advance._stop_previous_children([job], folder) == []
    assert job.data["status"] == flow.STOPPED and "elsewhere" in job.data["reason"]
    # Issue の記録は落ちた（lost）のままでも、`ndf run --status` は止まりと理由を出す（#6184）
    lost = {**flow.first_record(7), "status": flow.RUNNING, "pid": 1, "host": "elsewhere", "updated_at": "2026-12-14T23:55:00+00:00"}
    notes = stops.read(folder, [7])
    assert notes[7]["kind"] == stops.FOREIGN_CHILD and notes[7]["host"] == "elsewhere"
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(report, "issue_records", lambda _folder, numbers: [lost])
        (row,) = report.progress_rows(folder, [7], notes)
    assert (row["result"], row["reason"]) == (flow.STOPPED, job.data["reason"])


def test_作り直す前のコンテナの子の記録は_マシンの名前が同じなら消して_Issue_を続ける(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "run"
    monkeypatch.setenv(lock.MACHINE_ENV, "ai-plugins-dev-1")  # 作り直しの前後で同じ値に固定したマシンの名前（#6140）
    monkeypatch.setattr(children.socket, "gethostname", lambda: "daa2909ab3a8")  # 作り直す前のコンテナ
    with children.owned_by_issue(folder, 7), children.launches() as started:
        started(3350648)
        left = _records(folder, 7)[0].read_bytes()  # コンテナと一緒に本体が消え、記録だけが残る
    children.issue_folder(folder, 7).joinpath(f"3350648{children.SUFFIX}").write_bytes(left)
    monkeypatch.setattr(children.socket, "gethostname", lambda: "83ba146cf5f3")  # 作り直した後のコンテナ
    job = flow.Job(7, folder, tmp_path, Outside(tmp_path, "o/r", "Read"), flow.first_record(7))
    assert advance._stop_previous_children([job], folder) == [job]
    assert _records(folder, 7) == [] and stops.read(folder, [7]) == {}


# 本体の代わり: 検査のコマンド（sleep）を Issue 7 の子として起動し、SIGTERM・SIGHUP の処理の中で待つ
_BODY = textwrap.dedent(
    """
    import sys
    from pathlib import Path
    from ndf.domains.run import children
    from ndf.domains.run.outside import Outside
    folder = Path(sys.argv[1])
    with children.handling_signals(), children.owned_by_issue(folder, 7):
        Outside(folder, "o/r", "Read").command("sleep 60", folder, 120)
    """
)


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGKILL])
def test_本体を_kill_しても_起動し直した後に前の回の子が残らない(tmp_path: Path, sig: signal.Signals) -> None:
    folder = tmp_path / "run"
    folder.mkdir()
    body = subprocess.Popen(
        [sys.executable, "-c", _BODY, str(folder)], env={**os.environ, "PYTHONPATH": str(Path(children.__file__).parents[3])}
    )
    _wait_for(lambda: bool(_records(folder, 7)))
    child = json.loads(_records(folder, 7)[0].read_text())["pid"]
    os.kill(body.pid, sig)
    assert body.wait(timeout=30) == -sig
    try:
        if sig == signal.SIGTERM:  # SIGTERM は本体が子を止めてから終わる
            _wait_for(lambda: not process_group.group_alive(child))
        children.stop_recorded(folder, 7)  # 起動し直した回の始まり（SIGKILL の子はここで拾う）
        assert not process_group.group_alive(child)
        assert _records(folder, 7) == []
    finally:
        process_group.stop_detached_group(child)
        _wait_for(lambda: not process_group.group_alive(child))
        children.sweep_scratch(folder)  # SIGKILL の本体が残した一時領域をテストの後に残さない
