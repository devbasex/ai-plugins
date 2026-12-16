"""`ndf supervisor` の記録の DB は、周を重ねても終わった周を直近の数だけ残し、周の数と大きさが上限で止まる（#6234）。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from ndf.domains.queue import events, plan
from ndf.domains.run import record

from .test_queue_plan import MAIN, Fake, _close, _quick_rest, answer  # noqa: F401 フィクスチャも使う

KEPT = 3
# 周ごとに計画の全体を書く表（2026-12-16 の実機で太っていた表）
TABLES = ("workflow_events_history", "operation_outputs", "workflow_input", "workflow_output", "workflow_events")


def _footprint(folder: Path) -> tuple[list[str], dict[str, int], int]:
    """残っている周の ID・表ごとの行の数・使っている（空きでない）バイト数。"""
    with sqlite3.connect(folder / record.FILE) as db:
        found = db.execute("SELECT workflow_uuid FROM workflow_status WHERE workflow_uuid LIKE 'queue-cycle-%'")
        cycles = sorted((r[0] for r in found), key=lambda i: int(i.removeprefix(plan.PREFIX)))
        rows = {t: db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}  # noqa: S608 表の名前は定数
        size = db.execute("PRAGMA page_size").fetchone()[0]
        used = (db.execute("PRAGMA page_count").fetchone()[0] - db.execute("PRAGMA freelist_count").fetchone()[0]) * size
    return cycles, rows, used


def test_周を重ねても記録に残る周の数と_DB_の大きさは上限で止まり_計画は続く(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = plan.limits.value
    quick = {plan.LIMIT: 0.05, plan.KEEP: KEPT, plan.JUDGE_INTERVAL: 0}
    monkeypatch.setattr(plan.limits, "value", lambda name, key: quick[name] if name in quick else real(name, key))
    # 計画に残す事象（500 件）と判断（20 件）の上限を小さくし、計画の大きさが早く止まるようにする
    monkeypatch.setattr(events, "KEPT", KEPT)
    monkeypatch.setattr(plan, "KEPT", KEPT)
    world = Fake([answer() for _ in range(40)], lines=1200)  # 毎周、変更の量が起点を超えて判断し、周を終える
    plan.turn(tmp_path, world, [MAIN])
    for _ in range(2 * KEPT + 2):
        plan.turn(tmp_path, world)
    cycles, rows, used = _footprint(tmp_path)
    for _ in range(2 * KEPT + 2):
        state = plan.turn(tmp_path, world)
    later_cycles, later_rows, later_used = _footprint(tmp_path)
    assert len(cycles) == len(later_cycles) == KEPT + 1  # 直近の KEPT 件と、いま終えた周
    assert later_cycles[-1] == f"{plan.PREFIX}{4 * KEPT + 5}"  # 番号は消した後も続く
    assert later_rows == rows  # 周ごとに計画を書く表の行は増えない
    assert later_used <= used * 1.1  # 消した周の場所を使い回し、DB の大きさも止まる
    assert state["cycle"] == 4 * KEPT + 5 and state["repos"][MAIN]["last"] is not None  # 前の周の計画を引き継いで続く
    assert plan.last_cycle(tmp_path).turn == 4 * KEPT + 5
