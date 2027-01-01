"""版上げの行（#7043）: 手で始めた版上げも計画が始めた版上げも、`ndf run --status` と `ndf supervisor --status` に同じ形の 1 行で出る。"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable
from datetime import datetime
from types import SimpleNamespace
from typing import Any, Optional

import pytest

from ndf.contracts import result
from ndf.core import places
from ndf.domains.queue import release_run, shape, status
from ndf.domains.run import cli as run_cli
from ndf.domains.run import lock, queue_slot, release_held, release_progress, release_sync
from ndf.domains.run import release as run_release

from .test_run_release import _develop_to_main, made  # noqa: F401 fixture も持ち込む

LAUNCHED = shape.release_row("patch", shape.RUNNING)


@pytest.fixture
def seen(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> SimpleNamespace:  # noqa: F811
    """版上げの行を 2 つの `--status` から読む口。`entry` は計画のリポジトリの値。"""
    monkeypatch.delenv(queue_slot.ENV, raising=False)
    monkeypatch.chdir(made.work)
    entry = shape.new_entry()

    def run_rows(*numbers: str) -> list[dict[str, Any]]:
        assert run_cli.main(["--status", *numbers]) == 0
        return [i for i in json.loads(capsys.readouterr().out.strip().splitlines()[-1])["items"] if i["kind"] == "release"]

    def queue_rows() -> list[dict[str, Any]]:
        rows = [i for i in status._repo_items(str(made.work), entry, []) if i["kind"] == "release"]
        result.emit(result.result("supervisor", result.OK, "版上げの行", items=rows))  # 結果のスキーマに合うかを `_checked_emit` が確かめる
        return rows

    folder = places.prepare("ndf-run", made.work)
    return SimpleNamespace(made=made, entry=entry, run=run_rows, queue=queue_rows, folder=folder)


def _watch(seen: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, module: Any, name: str, rows: dict[str, Any]) -> None:
    """版上げが関数 `name` を行っている間の、2 つの `--status` の行を `rows` に写す。"""
    real: Callable[..., Any] = getattr(module, name)

    def call(*args: Any, **kwargs: Any) -> Any:
        rows.setdefault(name, (seen.run(), seen.queue()))
        return real(*args, **kwargs)

    monkeypatch.setattr(module, name, call)


STEPS = {
    "_open_bump_pull": ("open_pr", None),
    "_await_ci": ("wait_ci", 9),
    "_land_pull": ("merge", 9),
    "_await_release": ("publish", 9),
    "_await_deploys": ("wait_deploy", 9),
    "sync_pull": ("sync_back", 9),
}


@pytest.mark.parametrize("by_plan", [False, True])
def test_版上げの行が始めてから終わるまでステップを進めながら_1_行だけ出る(
    seen: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, by_plan: bool
) -> None:
    _develop_to_main(seen.made)
    with pytest.raises(run_release.ApprovalWaiting):
        run_release.release("patch", seen.made.work)
    if by_plan:
        monkeypatch.setenv(queue_slot.ENV, "1")
        release_run.note_started(seen.folder, os.getpid())
        seen.entry[shape.RELEASE_RUN] = LAUNCHED
    rows: dict[str, Any] = {}
    for name in STEPS:
        _watch(seen, monkeypatch, release_sync if name == "sync_pull" else run_release, name, rows)
    # 承認まで進んだ PR を閉じ、作るところから流し直す
    seen.made.hub.prs.clear()
    record = seen.folder / release_held.APPROVAL_FILE
    record.write_text(json.dumps({"pr": 9, "head": "a" * 40, "approved": True}), encoding="utf-8")
    run_release.release("patch", seen.made.work)
    assert {name: [(r["step"], r["pr"]) for r in ran] for name, (ran, _) in rows.items()} == {n: [want] for n, want in STEPS.items()}
    for ran, queued in rows.values():
        (one,), (other,) = ran, queued
        same = ("name", "result", "step", "pr", "version", "started_at")
        assert [one[k] for k in same] == [other[k] for k in same]
        assert (one["name"], one["result"]) == ("patch", "running") and datetime.fromisoformat(one["started_at"]).tzinfo is not None
    assert seen.run() == []  # 出し終えたら消える
    assert [r["result"] for r in seen.queue()] == (["running"] if by_plan else [])  # 計画の行は、次の周が結果を読むまで今までと同じ


def test_承認待ちと失敗は_動いているままにせず_理由と一緒に出る(seen: SimpleNamespace) -> None:
    _develop_to_main(seen.made)
    with pytest.raises(run_release.ApprovalWaiting):
        run_release.release("patch", seen.made.work)
    (row,) = seen.run()
    assert (row["result"], row["step"], row["pr"], row["version"]) == ("waiting", "wait_approval", 9, "1.2.4")
    assert row["approval"]["pr"].endswith("/pull/9") and seen.run("7") == []  # Issue を指したときは出さない
    (held,) = seen.queue()
    assert (held["result"], held["step"]) == ("approval_held", "wait_approval")
    # 計画が拾って問えば、同じ版上げを 2 行にしない
    seen.entry[shape.RELEASE_RUN] = shape.release_row("patch", shape.WAITING, "承認するか", approval=row["approval"])
    (asked,) = seen.queue()
    assert (asked["result"], asked["pr"], asked["started_at"]) == ("asking", 9, row["started_at"])
    seen.entry.update({shape.RELEASE_RUN: None, shape.RELEASE_STOP: {"until": None, "evidence": "まだ早い"}})
    assert seen.queue() == []  # 人が「まだ出さない」と回答した
    seen.entry[shape.RELEASE_STOP] = None
    seen.made.hub.conclusion = "failure"
    with pytest.raises(run_release.ReleaseError):
        run_release.release("patch", seen.made.work)
    (failed,), (stuck,) = seen.run(), seen.queue()
    assert (failed["result"], failed["step"], stuck["result"], stuck["reason"]) == ("stopped", "wait_ci", "stuck", failed["reason"])
    assert "test" in failed["reason"] and "approval" not in failed


def _killed(seen: SimpleNamespace, by_plan: bool, started_at: Optional[str] = None) -> None:
    """CI を待つ途中でプロセスが消えた版上げの記録を残す。"""
    path = seen.folder / release_progress.RECORD
    with release_progress.recording(seen.folder, "patch"):
        release_progress.note_moved(seen.folder, step=release_progress.WAIT_CI, pr=9)
        found = json.loads(path.read_text(encoding="utf-8"))
    dead = subprocess.Popen(["true"])
    dead.wait()
    found |= {"pid": dead.pid, "by_queue": by_plan} | ({"started_at": started_at} if started_at else {})
    path.write_text(json.dumps(found), encoding="utf-8")


@pytest.mark.parametrize("by_plan", [False, True])
def test_プロセスが消えた版上げは_動いているまま残らない(seen: SimpleNamespace, by_plan: bool) -> None:
    if by_plan:
        release_run.note_started(seen.folder, os.getpid())
        seen.entry[shape.RELEASE_RUN] = LAUNCHED
    _killed(seen, by_plan)
    (row,), (stuck,) = seen.run(), seen.queue()
    assert (row["result"], row["step"], row["pr"]) == ("lost", "wait_ci", 9)
    assert (stuck["result"], stuck["step"], stuck["pr"]) == ("stuck", "wait_ci", 9)
    assert row["reason"] == stuck["reason"] and "消えた" in row["reason"]


def test_計画が始めたばかりの版上げに_前の版上げの止まりを出さない(seen: SimpleNamespace) -> None:
    _killed(seen, True, "2026-12-01T00:00:00+00:00")
    assert seen.queue() == []  # 計画が片付けた前の版上げを、手で始めたものとして出さない
    release_run.note_started(seen.folder, os.getpid())
    seen.entry[shape.RELEASE_RUN] = LAUNCHED
    (row,) = seen.queue()
    assert (row["result"], row["step"], row["pr"], row["started_at"], row["reason"]) == ("running", None, None, None, None)


def test_issue_7740_同じマシンの別のプロセスが版上げを進めていれば_断る理由にそのオーナーを書く(seen: SimpleNamespace) -> None:
    with lock.hold_release(seen.made.work), release_progress.recording(seen.folder, "minor"):
        with pytest.raises(lock.Busy, match=f"別のプロセスが版上げを進めている（プロセス {os.getpid()}・minor・.*手で起動）"):
            run_release.release("patch", seen.made.work)


def test_issue_7740_承認を待つ記録の先頭を読む(seen: SimpleNamespace) -> None:
    assert release_held.asked_head(seen.folder) is None
    _develop_to_main(seen.made, "early")
    with pytest.raises(run_release.ApprovalWaiting) as waiting:
        run_release.release("patch", seen.made.work)
    assert release_held.asked_head(seen.folder) == waiting.value.approval["head"]
