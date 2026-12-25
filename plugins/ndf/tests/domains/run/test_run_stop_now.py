"""#6425: `ndf run --stop --now <番号>`（緊急停止）は、工程の中で固まった `ndf run` を工程の境目を待たずに、子ごと止める。
もう一度実行すると、途中の工程の記録を捨てて、止めた工程の頭からやり直す。作業場所の未コミットの変更は残す。"""

from __future__ import annotations

import errno
import json
import multiprocessing
import subprocess
import time
from pathlib import Path
from typing import Optional

import psutil
import pytest
from ndf import process_group
from ndf.domains.run import advance, children, flow, halt, record, report, stops
from ndf.domains.run import cli as run_cli
from ndf.domains.run import stop as run_stop
from ndf.domains.run.outside import Outside

from .test_run import Fake, _with_phase
from .test_run_stop import _results, _wait_for


class Hung(Fake):
    """検査の工程で固まる。`ai` なら AI と同じく新しい組の子（`sleep`）と、gh と同じく同じ組の子を起動して待ち、偽なら子を持たずに待つ。"""

    def __init__(self, main: Path, ai: bool):
        super().__init__(main)
        self.ai = ai

    def command(self, command: str, worktree: Path, seconds: float, env: Optional[dict] = None) -> Optional[str]:
        (worktree / "left.txt").write_text("未コミットの変更\n")
        if not self.ai:
            time.sleep(600)
            return None
        same_group = subprocess.Popen(["sleep", "600"])
        (worktree / "gh.pid").write_text(str(same_group.pid))
        return Outside.command(self, "sleep 600", worktree, 900, env)


def _gone(pid: int) -> bool:
    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


def _break_wait(monkeypatch: pytest.MonkeyPatch, pid: int) -> None:
    """プロセス `pid` の終わりを待つと、`pidfd_open` の失敗と同じ `OSError` を投げる（#7082）。"""
    wait = psutil.Process.wait

    def broken(self: psutil.Process, timeout: Optional[float] = None) -> Optional[int]:
        if self.pid == pid:
            raise OSError(errno.EINVAL, "Invalid argument")
        return wait(self, timeout)

    monkeypatch.setattr(psutil.Process, "wait", broken)


@pytest.mark.parametrize(
    ("ai", "broken_wait"),
    [(False, False), (True, False), (True, True)],
    ids=["子が無く待っている", "AI が動いている", "止めた子の終わりを待てない"],
)
def test_固まった_ndf_run_を緊急停止すると子も残らず_もう一度実行すると止めた工程の頭から続く(
    repo: Path, monkeypatch: pytest.MonkeyPatch, ai: bool, broken_wait: bool
) -> None:
    _with_phase(repo, "initial")
    monkeypatch.chdir(repo)
    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: Hung(main, ai))
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda self: "o/r")
    monkeypatch.setattr(run_stop, "NOW", "procs.stop-tree")  # SIGTERM から SIGKILL までの猶予を短くする
    folder, results = repo / ".ndf/run", _results(monkeypatch)
    record.stop_dbos()  # 記録の DB を開いたまま fork しない
    child = multiprocessing.get_context("fork").Process(target=advance.run_all, args=([7], None, repo))
    child.start()
    try:

        def hung() -> bool:
            try:
                found = report.issue_records(folder, [7])
            except Exception:  # noqa: BLE001 ファイル: 子が記録の DB の表を作り終える前は読めない
                return False
            ready = bool(found) and found[0].get("step") == "check" and found[0].get("status") == flow.RUNNING
            tree = Path(found[0]["worktree"]) if ready else None
            return tree is not None and (tree / "left.txt").exists() and (not ai or (tree / "gh.pid").exists())

        _wait_for(hung, 60)
        [data] = report.issue_records(folder, [7])
        tree = Path(data["worktree"])
        _wait_for(lambda: not ai or any(children.issue_folder(folder, 7).glob(f"*{children.SUFFIX}")))
        recorded = [json.loads(p.read_text())["pid"] for p in children.issue_folder(folder, 7).glob(f"*{children.SUFFIX}")]
        same_group = [int((tree / "gh.pid").read_text())] if ai else []
        if broken_wait:
            _break_wait(monkeypatch, same_group[0])
        assert run_cli.main(["--stop", "--now", "7"]) == 0
    finally:
        child.join(30)
        if psutil.pid_exists(child.pid) and not _gone(child.pid):
            child.kill()
    [item] = results[-1]["items"]
    assert (item["result"], item["step"]) == (halt.USER_STOP, "check")
    assert _gone(child.pid)  # 本体が止まった
    assert all(not process_group.group_alive(pid) for pid in recorded)  # AI と検査の組も残らない
    assert all(_gone(pid) for pid in same_group)  # 同じ組の子（gh など）も残らない
    asked = json.loads((folder / halt.FOLDER / "7.json").read_text())
    assert (asked["now"], asked["step"], asked["reason"]) == (True, "check", halt.NOW_REASON)  # halts に緊急停止と工程と時刻
    assert isinstance(asked["at"], float)
    assert (tree / "left.txt").exists()  # 作業場所の未コミットの変更は残す

    assert run_cli.main(["--status", "7"]) == 0  # 緊急停止の理由と止めた工程が出る
    [row] = results[-1]["items"]
    assert (row["result"], row["reason"], row["step"]) == (halt.USER_STOP, halt.NOW_REASON, "check")
    assert (row["stop"]["kind"], row["stop"]["step"]) == (stops.EMERGENCY, "check")

    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: Fake(main))
    [again] = advance.run_all([7], None, repo)
    assert again.data["status"] == flow.DONE
    steps = [t["step"] for t in again.data["times"]]
    assert steps.count("prepare") == 1 and steps.count("build") == 1  # 済んだ工程はやり直さない
    stopped, *_ = [t for t in again.data["times"] if t["step"] == "check"]
    assert stopped["ok"] is False and stopped["end"] is not None  # 止めた工程の時刻は閉じ、頭からやり直した
    assert steps.count("check") == 2 and steps[-12:] == [
        "check",
        "need_review",
        "review",
        "docs",
        "read_guides",
        "check_docs",
        "review_docs",
        "pr",
        "approve_merge",
        "merge",
        "deploy",
        "close",
    ]
    assert record._latest_runs(folder, [7])[7].workflow_id != f"{record.PREFIX}7-1"  # 途中の工程の実行は流し直さずに捨てた
    assert not halt.requested(folder, 7) and stops.read(folder, [7]) == {}


def test_動いていない番号の緊急停止は何もせず_not_running_で知らせる(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder, results = repo / ".ndf/run", _results(monkeypatch)
    folder.mkdir(parents=True)
    monkeypatch.chdir(repo)
    assert run_cli.main(["--stop", "--now", "7"]) == 0
    assert [(i["name"], i["result"]) for i in results[-1]["items"]] == [("#7", halt.NOT_RUNNING)]
    assert not halt.requested(folder, 7) and stops.read(folder) == {}
    with pytest.raises(SystemExit):
        run_cli.main(["--now", "7"])  # --now は --stop と一緒に渡す


def test_止める求めを書き直しても最初に求めた時刻は残る(tmp_path: Path) -> None:
    assert halt.requested_since(tmp_path, 7) is None
    halt.request(tmp_path, 7)
    first = halt.requested_since(tmp_path, 7)
    halt.request(tmp_path, 7, halt.NOW_REASON, now=True, step="merge")
    assert halt.requested_since(tmp_path, 7) == first
    halt.withdraw_request(tmp_path, 7)
    assert halt.requested_since(tmp_path, 7) is None
