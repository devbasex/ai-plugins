"""`ndf supervisor --status` の `metrics.comparisons`（#7865）: 動いている A/B テストの、形ごとの数と進み具合。"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.adapters import private_rows
from ndf.contracts import result
from ndf.domains.queue import judge_compare, judge_compare_decide, observe, plan, shape, status
from ndf.domains.run.talk_form_decide import FRESH, RESUME, SECRETARY

from .test_queue_plan import Fake

ARMS = tuple(judge_compare_decide.FORMS)


class Board:
    """リポジトリ 1 つの設定・判断の比べ方の記録・計画の項目を持ち、周が数えてから `--status` を読むところまでを通す。"""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        self.main, self.folder = tmp_path / "main", tmp_path / "queue"
        (self.main / ".ndf").mkdir(parents=True)
        self.entry = shape.new_entry()
        self.monkeypatch, self.world = monkeypatch, Fake([])
        self.world.judge_counts = judge_compare.count_more
        self.rows_file = self.folder / judge_compare.FOLDER / judge_compare.ROWS
        monkeypatch.setattr(judge_compare.queue_window, "folder_of", lambda _state_dir: self.folder)

    def set(self, judge: str = FRESH, run: str = FRESH, count: int = 2) -> None:
        told = {"version": 1, "queue": {"judge_talk": judge, "judge_compare_count": count}, "run": {"talk": run}}
        (self.main / ".ndf/settings.json").write_text(json.dumps(told), encoding="utf-8")

    def keep(self, judgment: str, arms: Sequence[str] = ARMS, repo: Optional[str] = None, **errors: str) -> None:
        for arm in arms:
            row = {"judgment": judgment, "repo": repo or str(self.main), "arm": arm, "seconds": 9.0, "usd": 1.5, "error": errors.get(arm)}
            private_rows.write_row(self.rows_file, row)

    def cycle(self, run_rows: Sequence[dict[str, Any]] = ()) -> None:
        self.world.run_rows = lambda main: list(run_rows)
        observe.observe_repo(self.world, str(self.main), self.entry, None)
        self.entry = json.loads(json.dumps(self.entry))  # 計画の記録は JSON として残る

    def status(self) -> list[dict[str, Any]]:
        state = {**shape.initial(), "repos": {str(self.main): self.entry}}
        self.monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, state))
        got = status.state_result("supervisor", self.folder, None)
        result.emit(got)  # 結果のスキーマに合うかを `conftest` が確かめる
        rows: list[dict[str, Any]] = got["metrics"]["comparisons"]
        return rows


@pytest.fixture
def board(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Board:
    return Board(tmp_path, monkeypatch)


def _run_row(arm: Optional[str], state: str = "done", usd: float = 1.0) -> dict[str, Any]:
    return {"arm": arm, "result": state, "usd": usd, "capped": False, "calls": 1, "fallbacks": 0}


def test_判断の比べ方は_目標に届くまで_形ごとの数と失敗を載せる(board: Board) -> None:
    board.set(judge="compare", count=3)
    board.keep("j1")
    board.keep("j2", resume="Failed: 落ちた")
    board.keep("j3", ARMS[:2])  # 記録がそろっていない
    board.keep("other", repo="/other")
    board.cycle()
    assert board.status() == [
        {
            "target": "judge",
            "repo": str(board.main),
            "goal": 3,
            "done": 2,
            "arms": [{"arm": arm, "count": 2, "failed": int(arm == RESUME), "stopped": False} for arm in ARMS],
        }
    ]
    board.keep("j3", ARMS[2:])
    board.cycle()
    assert board.status() == []  # 目標に届いた


def test_ab_は_目標を_null_にして_群ごとの_Issue_の数と_途中でやめた群を載せる(board: Board) -> None:
    board.set(run="ab")
    rows = [*[_run_row(FRESH)] * 10, *[_run_row(RESUME, usd=9.0)] * 9, _run_row(RESUME, "stopped", 9.0), _run_row(None)]
    board.cycle(rows)
    assert board.status() == [
        {
            "target": "run",
            "repo": str(board.main),
            "goal": None,
            "done": 20,
            "arms": [
                {"arm": FRESH, "count": 10, "failed": 0, "stopped": False},
                {"arm": RESUME, "count": 10, "failed": 1, "stopped": True},
                {"arm": SECRETARY, "count": 0, "failed": 0, "stopped": False},
            ],
        }
    ]


def test_比べていなければ空の並びで_設定を戻すと次の周を待たずに空になる(board: Board) -> None:
    board.set()
    assert board.status() == []  # まだ周が数えていない計画でも項目はある
    board.set(judge="compare", run="ab")
    board.keep("j1")
    board.cycle([_run_row(FRESH)])
    assert [row["target"] for row in board.status()] == ["judge", "run"]
    board.set()
    assert board.status() == []


def test_記録は増えた分だけを読んで足し_status_は記録を読まない(board: Board) -> None:
    board.set(judge="compare", count=9)
    board.keep("j1")
    board.keep("j2", ARMS[:3])
    board.cycle()
    read = board.rows_file.read_bytes()
    board.rows_file.write_bytes(b"x" * (len(read) - 1) + b"\n")  # 読み終えた所を読み直せば、数が減る
    board.keep("j2", ARMS[3:])
    board.keep("j3")
    board.cycle()
    board.cycle()  # 増えていなければ、数は変わらない
    board.rows_file.unlink()
    (row,) = board.status()
    assert (row["done"], [arm["count"] for arm in row["arms"]]) == (3, [3] * len(ARMS))


def test_形ごとの成績の値は載せない(board: Board) -> None:
    board.set(judge="compare", run="ab")
    board.keep("j1")
    board.cycle([_run_row(FRESH)])
    for row in board.status():
        assert set(row) == {"target", "repo", "goal", "done", "arms"}
        assert all(set(arm) == {"arm", "count", "failed", "stopped"} for arm in row["arms"])
