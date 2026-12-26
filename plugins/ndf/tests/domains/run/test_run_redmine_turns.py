"""マージの順番の待機・衝突・即時修正の文の番号（#7151）: Redmine のチケットは `#R番号`、GitHub の Issue と PR は `#番号` と書く。"""

from __future__ import annotations

import json
import os
import socket
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from ndf import process_start
from ndf.domains.run import collide, flow, order, quickfix, record, report

from .test_run import Fake
from .test_run_order import _swap_sleep

FILES = ["a.txt"]
PRIMARY = pytest.mark.parametrize(("primary", "mark"), [("redmine", "#R"), ("github", "#")])


def _main(root: Path, primary: str) -> Path:
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / ".ndf").mkdir()
    (root / ".ndf/project.json").write_text(json.dumps({"issues": {"primary": primary}}), encoding="utf-8")
    return root


def _job(main: Path, number: int, **values: object) -> flow.Job:
    """`main` の作業 `number` の、`values` を書いた記録。"""
    folder = main / ".ndf/run"
    folder.mkdir(exist_ok=True)
    job = flow.Job.open(number, folder, main, Fake(main))
    job.data.update(values)
    flow.keep(job)
    return job


def _held(main: Path, number: int, **values: object) -> flow.Job:
    """マージの順番を押さえて流れている作業 `number`。"""
    me = {"pid": os.getpid(), "start": process_start.recorded_start(os.getpid())}
    return _job(main, number, status="running", hold={**me, "files": FILES, "since": "2026-12-13T00:00:00+00:00"}, **values)


@PRIMARY
def test_順番の待機の知らせと状態は_チケットと即時修正の_PR_を書き分ける(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], primary: str, mark: str
) -> None:
    main = _main(tmp_path, primary)
    _held(main, 3)
    _held(main, 5, **{record.QUICK_FIX: {"branch": "fix/x"}})
    pid = os.getpid()
    me = {"pid": pid, "pid_start": process_start.recorded_start(pid), "host": socket.gethostname()}
    waiting = _job(main, 7, status="running", **me)
    shown: list[dict] = []

    def sleep(_seconds: float) -> None:  # 1 回待つ間に、状態を読んでから先の 2 件がマージされる
        flow.keep(waiting)
        shown.extend(report.progress_rows(waiting.folder, [7]))
        for number in (3, 5):
            _job(main, number, status="done", hold=None)

    _swap_sleep(monkeypatch, sleep)
    order.wait_turn(waiting, FILES, 60, 5)
    assert f"変えたファイルの重なる {mark}3・#5 を先にマージさせる" in capsys.readouterr().err
    assert f"{mark}3・#5 のマージを待っている" in shown[0]["reason"]
    assert shown[0]["name"] == "#7" and shown[0]["waiting"]["issues"] == [3, 5]  # 機械が読む値は変えない


@PRIMARY
def test_衝突を試せない相手の番号は_管理先の書き方で出る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], primary: str, mark: str
) -> None:
    job = _job(_main(tmp_path, primary), 7, worktree=str(tmp_path), remote="origin", base="main")

    def broken(_shas: object) -> set[str]:
        raise collide.GitError("読めない")

    git = SimpleNamespace(fetch_branch_or_raise=lambda *_a: None, rev_parse=lambda ref: ref, missing_objects=broken)
    monkeypatch.setattr(collide, "Git", lambda _tree: git)
    assert collide.apart(job)({3: {order.HEAD: "a" * 40}}) == set()
    assert f"{mark}3 と衝突するかを試せない" in capsys.readouterr().err


@PRIMARY
def test_チケットとして流した番号を即時修正に渡すと_チケットの番号で断る(tmp_path: Path, primary: str, mark: str) -> None:
    main = _main(tmp_path, primary)
    job = _job(main, 7, status="done")
    with pytest.raises(quickfix.Refused, match=f"^{mark}7 は Issue として"):
        quickfix.take_pull(main, job.outside, 7)
