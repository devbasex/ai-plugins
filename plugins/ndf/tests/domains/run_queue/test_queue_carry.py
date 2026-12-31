"""`ndf supervisor --export`・`--import`（`carry`）: 計画と確かめの記録を読み戻した先で続ける（#7123）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from carried_records import move, rows, run_supervisor
from ndf.core import durable, places
from ndf.domains.queue import plan, verify_run
from ndf.domains.run import plan_identity, record

from .test_queue_cli import repo  # noqa: F401 fixture を持ち込む
from .test_queue_plan import Fake as World
from .test_queue_plan import _close, answer  # noqa: F401 自動で使う fixture も持ち込む
from .test_queue_verify_cycle import RESTART, STATUS, _verify_issues
from .test_queue_verify_cycle import Outside as VerifyOutside


def _judged(queue: Path, root: Path, n: int) -> dict[str, Any]:
    """流すスロットの無い計画を、要望を届けて 1 周だけ回す。"""
    last = plan.last_cycle(queue)
    if last is not None:  # 終わった周へ届いたメッセージは、次の周が始めに読む
        with durable.records_reader(record.database_url(queue)) as client:
            client.send(last.workflow_id, {"kind": "request", "repo": str(root), "text": f"要望 {n}", "at": record.now()}, plan.TOPIC)
    return plan.turn(queue, World([answer(queue=[3, 1])], concurrency=0), [str(root)])


def test_計画は待機中の_Issue_を持ったまま続き_確かめは待つステップの続きから流れる(
    repo: Path,  # noqa: F811
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    queue = places.prepare("ndf-queue", repo)
    for n in range(4):
        _judged(queue, repo, n)
    verify = verify_run.verify_folder(repo)
    steps = [{"kind": "wait", "seconds": 0, "cap": 1}, {"kind": "wait", "seconds": 3600, "cap": 7200}]
    outside = VerifyOutside(_verify_issues(), [*steps, {"kind": "ai", "do": "見る", "rows": [RESTART, STATUS]}])
    for _ in range(3):
        verify_run.run_verify(verify, 201, outside)

    got = move(repo, tmp_path / "carried.sqlite", capsys)

    assert [r["record"] for r in got["metrics"]["records"]] == ["queue", "verify"]
    found = plan.last_cycle(queue)
    assert found is not None and found.data is not None
    assert (found.turn, found.data["repos"][str(repo)]["queue"]) == (4, [3, 1])
    assert len(rows(queue / record.FILE)) == 2
    assert len(rows(verify / record.FILE)) == 1
    verify_run.run_verify(verify, 201, outside)
    assert outside.planned == 1  # 手順の AI を呼び直さない
    assert [r[0] for r in rows(verify / record.FILE)] == ["verify-201-3", "verify-201-4"]
    record.stop_dbos()
    assert _judged(queue, repo, 5)["cycle"] == 5


def test_計画の識別値は一緒に運ばれ_移した先で先に作られていても_同じ計画として続く(
    repo: Path,  # noqa: F811
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    queue = places.prepare("ndf-queue", repo)
    _judged(queue, repo, 0)
    me, out, kept = plan_identity.current(repo), tmp_path / "carried.sqlite", queue / plan_identity.FILE
    record.stop_dbos()
    got = run_supervisor(capsys, "--export", str(out))
    assert "plan" in [r["record"] for r in got["metrics"]["records"]]
    for made in queue.glob(f"{record.FILE}*"):
        made.unlink()
    kept.unlink()
    assert plan_identity.current(repo) != me  # 読み戻す前に打ったコマンドが作った
    for _ in range(2):  # 途中で落ちた後のように、もう一度打っても同じ
        got = run_supervisor(capsys, "--import", str(out))
        assert got["status"] == "ok", got
        assert plan_identity.current(repo) == me


def test_別の計画の記録が先にあれば_識別値も置き換えずに断る(
    repo: Path,  # noqa: F811
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    queue, out = places.prepare("ndf-queue", repo), tmp_path / "carried.sqlite"
    _judged(queue, repo, 0)
    plan_identity.current(repo)
    record.stop_dbos()
    assert run_supervisor(capsys, "--export", str(out))["status"] == "ok"
    (queue / plan_identity.FILE).unlink()
    other = plan_identity.current(repo)
    _judged(queue, repo, 1)
    record.stop_dbos()
    assert run_supervisor(capsys, "--import", str(out))["status"] != "ok"
    assert plan_identity.current(repo) == other
