"""`ndf supervisor` の計画の履歴（`history`）と、バージョンと処理の種類ごとの集計（`history_report`・`--report`。#6642）。"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.core import places
from ndf.domains.queue import cli, discover_run, history, history_report, plan, shape, starts, stocktake, verify_cycle
from ndf.domains.run import flow, record, spend, upgrade
from ndf.domains.run.ai import Failed

from .test_queue_plan import MAIN, Fake, _close, _quick_rest, answer  # noqa: F401 自動で使う fixture も持ち込む

USED = spend.Spend(0.2).fields()
NOW = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
ALL = datetime(2000, 1, 1, tzinfo=timezone.utc)


def _rows(folder: Path) -> list[dict[str, Any]]:
    return history.read(folder, ALL)


def _brief(row: dict[str, Any]) -> tuple[Any, ...]:
    return row["kind"], row["event"], row["name"], row["ok"]


def test_判断と_ndf_run_の起動が時刻とバージョン付きで_1_件ずつ残り_要望の文は残らない(tmp_path: Path) -> None:
    plan.turn(tmp_path, Fake([answer(queue=[1, 2])]), [MAIN])
    rows = _rows(tmp_path)
    assert [_brief(r) for r in rows] == [
        ("judge", "end", None, True),
        ("run", "launch", "#1", True),
        ("run", "launch", "#2", True),
    ]
    assert all(r["version"] == upgrade.OWN_VERSION and r["repo"] == MAIN and datetime.fromisoformat(r["at"]).tzinfo for r in rows)
    assert (rows[0]["reason"], rows[0]["usage"]["usd"]) == ("初めての判断", 0.5) and rows[0]["seconds"] is not None
    assert history.judge_reason(["出来事: 人の要望: 合言葉を使って #3 を流す", "経過 24 時間"]) == "出来事: 人の要望・経過 24 時間"


def test_失敗した判断と起動は_理由と使った量つきで残る(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1])])
    real, tries = world.judge, iter([True, False])

    def judge(*args: Any) -> Any:
        if next(tries):
            raise Failed("時間の上限\n本文の続き", spent=spend.Spend(0.3))
        return real(*args)

    def launch(main: str, number: int) -> None:
        raise OSError("token=abcdefgh12345678 で起動できない")

    world.judge, world.launch = judge, launch  # type: ignore[method-assign]
    plan.turn(tmp_path, world, [MAIN])
    plan.turn(tmp_path, world)
    failed = [r for r in _rows(tmp_path) if not r["ok"]]
    assert [_brief(r)[:3] for r in failed] == [("judge", "end", None), ("run", "launch", "#1")]
    assert (failed[0]["error"], failed[0]["usage"]["usd"]) == ("Failed: 時間の上限", 0.3)  # 2 行目からは残さない
    assert failed[1]["error"] and "abcdefgh12345678" not in failed[1]["error"]  # 秘密は伏せる


class Children(Fake):
    """棚卸し・課題発見・確かめ・版上げの起動を受け、`ended` にした後に結果を返す外の口。"""

    def __init__(self) -> None:
        super().__init__([answer() for _ in range(6)], concurrency=9)
        self.ended = False

    def _busy(self, *_args: Any) -> bool:
        return not self.ended

    stocktaking = discovering = verifying = releasing = _busy

    def stocktake(self, main: str, since: str, ranks: Sequence[int] = ()) -> None: ...

    def discover(self, main: str) -> None: ...

    def verify(self, main: str, number: int) -> None: ...

    def head(self, main: str) -> str:
        return "c1"

    def versioned(self, main: str) -> bool:
        return True

    def discover_record(self, main: str) -> dict[str, Any]:
        return {"at": datetime.now(timezone.utc).isoformat(), "empty": 0}  # 直前に流したので、最短の間隔の中で呼ばない

    def discover_timing(self, main: str) -> discover_run.Timing:
        return discover_run.Timing(0, float("inf"), float("inf"))

    def stocktake_result(self, main: str) -> dict[str, Any]:
        return {**stocktake.empty_result("v1"), "error": "棚卸しが止まった", **USED}

    def discover_result(self, main: str) -> dict[str, Any]:
        return {"filed": [], "dropped": [], "private": 0, "error": None, "summary": "済み"}  # 使用量を持たない結果

    def verify_result(self, main: str, number: int) -> Optional[dict[str, Any]]:
        return {"state": "finished", "results": [], "retry_at": None, **USED}

    def release_result(self, main: str) -> dict[str, Any]:
        return {"state": "failed", "reason": "CI が落ちた"}


STARTS = [(0, stocktake.KIND), (0, "discover"), (7, verify_cycle.KIND), (0, "patch"), (0, starts.APPROVE_RELEASE)]


def test_棚卸しと確かめと課題発見と版上げの起動と終わりが_1_件ずつ残り_終わりは起動した時のバージョンを持つ(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = Children()
    monkeypatch.setitem(plan._ctx, "world", world)
    monkeypatch.setitem(plan._ctx, "folder", tmp_path)
    for number, kind in STARTS:
        assert plan.queue_start_run(MAIN, number, kind, "v1") is None
    entry = {**shape.new_entry(), shape.STOCKTAKE_RUN: {"state": shape.RUNNING, "since": "v1", "why": ""}}
    entry.update(
        {shape.DISCOVER_RUN: {"state": shape.RUNNING, "at": record.now()}, shape.RELEASE_RUN: shape.release_row("patch", shape.RUNNING)}
    )
    run = {"issue": 7, "environment": "e", "rows": [], "state": shape.RUNNING, "retry_at": None, "tries": 0}
    entry[shape.VERIFY] = {**verify_cycle.new_verify(), "runs": [run]}
    launched = _rows(tmp_path)
    assert [_brief(r) for r in launched] == [
        ("stocktake", "launch", None, True),
        ("discover", "launch", None, True),
        ("verify", "launch", "#7", True),
        ("release", "launch", None, True),
        ("release", "launch", None, True),
    ]
    monkeypatch.setattr(history.upgrade, "OWN_VERSION", "99.0.0")  # 起動した後に NDF が新しくなった
    world.ended = True
    state, _ = plan.queue_observe({**shape.initial(), "repos": {MAIN: entry}})
    ends = {r["kind"]: r for r in _rows(tmp_path) if r["event"] == history.END}
    assert len(_rows(tmp_path)) == len(launched) + 4
    assert {k: r["error"] for k, r in ends.items()} == {
        "stocktake": "棚卸しが止まった", "discover": None, "verify": None, "release": "CI が落ちた",
    }  # fmt: skip
    assert all(r["version"] == launched[0]["version"] and r["seconds"] is not None for r in ends.values())
    assert (ends["verify"]["usage"], ends["discover"]["usage"]["tokens"]["unread"], ends["release"]["usage"]) == (USED, 1, None)
    assert history.ENDED not in state["repos"][MAIN]  # 計画の記録には残さない


@pytest.mark.parametrize("kind", ["judge", "referee", "verify_usage", "doc_patrol", "health", "stopping_bug"])
def test_起動の行を持たない種類の終わりは_過去の履歴のファイルを読まずに_置いた項目のまま書く(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    for day in ("2026-01-01", "2026-01-02"):
        past = _row("run", "end", "1.0.0", at=f"{day}T00:00:00+00:00")
        history.private_rows.write_row(tmp_path / history.FOLDER / f"{day}.jsonl", past)
    opened: list[Path] = []
    with monkeypatch.context() as patch:
        patch.setattr(history.private_rows, "whole_rows", lambda path: opened.append(path) or [])
        history.write_ended(tmp_path, MAIN, {history.ENDED: [history.Row(kind, history.END, "#3", 1.5, "起点", None, USED)]})
    assert opened == []  # 履歴は既定で 90 日分残るので、読む回数そのものが仕様（#7492）
    row = _rows(tmp_path)[-1]
    assert _brief(row) == (kind, "end", "#3", True)
    assert (row["version"], row["seconds"], row["reason"], row["usage"]) == (upgrade.OWN_VERSION, 1.5, "起点", USED)


def test_残す日数を過ぎた日のファイルは_周を始めると消える(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(history, "keep_days", lambda: 3)
    today = datetime.now(timezone.utc)
    names = [f"{today - timedelta(days=d):%Y-%m-%d}.jsonl" for d in (5, 4, 2)]
    (tmp_path / history.FOLDER).mkdir()
    for name in names:
        (tmp_path / history.FOLDER / name).touch(0o600)
    plan.turn(tmp_path, Fake([answer()]), [MAIN])
    left = {p.name for p in (tmp_path / history.FOLDER).iterdir()}
    assert names[2] in left and not left & set(names[:2])


def _time(step: str, minute: int, ok: bool = True, version: str = "1.0.0", **more: Any) -> dict[str, Any]:
    start = NOW + timedelta(minutes=minute)
    return {
        "step": step, "start": start.isoformat(), "end": (start + timedelta(seconds=30)).isoformat(), "ok": ok, "version": version, **more,
    }  # fmt: skip


def test_流し直しが引き継いだ工程を_1_回だけ数え_承認待ちと省いた工程は失敗と回数に入れない() -> None:
    fails = [_time("pr", n, ok=False) for n in range(32)]
    turns = [{"times": fails[: n + 1]} for n in range(32)]  # 回ごとの記録は、前の回までの失敗をすべて持つ
    turns.append({"times": [_time("pr", 40, version="1.1.0"), _time("merge", 41, ok=False, held=True), _time("docs", 42, skipped=True)]})
    rows = {(r["version"], r["name"]): r for r in history_report.rows_by_version(history_report.run_parts(turns))}
    assert {k: (r["count"], r["failed"], r["seconds"]) for k, r in rows.items()} == {
        ("1.0.0", "run.pr"): (32, 32, 960),
        ("1.1.0", "run.pr"): (1, 0, 30),
        ("1.0.0", "run.merge"): (1, 0, 30),
    }


def test_工程の使用量はバージョンごとに分け_分けられない前の記録の分は_unsplit_に出す() -> None:
    times = [_time("build", 0, step_spent=spend.charged(None, spend.Spend(0.5))), _time("build", 1, version="1.1.0")]
    data = {**flow.first_record(1), **spend.charged(None, spend.Spend(2.0)), "times": times}
    rows = {
        (r["version"], r["name"]): (r["count"], r["usd"]) for r in history_report.rows_by_version(history_report.run_parts([data, data]))
    }
    assert rows == {("1.0.0", "run.build"): (1, 0.5), ("1.1.0", "run.build"): (1, 0), ("1.1.0", "run.unsplit"): (0, 1.5)}


def _row(kind: str, event: str, version: str, **more: Any) -> dict[str, Any]:
    base = {
        "at": NOW.isoformat(),
        "version": version,
        "kind": kind,
        "event": event,
        "ok": True,
        "seconds": 10.0,
        "usage": None,
        "error": None,
    }
    return {**base, **more}


def test_子は起動を回数に_終わりを所要と失敗と使用量に数え_判断と突き合わせは終わりの行で数える() -> None:
    rows = [
        _row("stocktake", "launch", "1.0.0"),
        _row("stocktake", "end", "1.0.0", seconds=60.0, ok=False, error="止まった", usage=USED),
        _row("stocktake", "launch", "1.0.0", ok=False, error="起動できない", at=(NOW - timedelta(days=1)).isoformat()),
        _row("judge", "end", "1.0.0", usage=USED),
        _row("judge", "end", "1.1.0", usage=USED),
        _row(history.USAGE, "end", "1.1.0", ok=False, error="AI が失敗した", usage=USED),
    ]
    got = history_report.rows_by_version(history_report.plan_parts(rows))
    assert [(r["version"], r["name"], r["count"], r["failed"], r["seconds"], r["usd"], r["last_error"]) for r in got] == [
        ("1.0.0", "judge", 1, 0, 10.0, 0.2, None),
        ("1.0.0", "stocktake", 2, 2, 60.0, 0.2, "止まった"),
        ("1.1.0", "judge", 1, 0, 10.0, 0.2, None),
        ("1.1.0", history.USAGE, 1, 1, 10.0, 0.2, "AI が失敗した"),  # 利用の記録の突き合わせも、終わりの行で数える（#6966）
    ]


def test_report_は履歴と_ndf_run_の全部の回を期間で絞って出す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    main = tmp_path / "main"
    main.mkdir()
    monkeypatch.setattr(cli.places, "main_dir", lambda _cwd: main)
    runs = places.resolve("ndf-run", main)
    now = datetime.now(timezone.utc)
    recent = {**_time("pr", 0, ok=False), "start": now.isoformat(), "end": now.isoformat()}
    old = {**recent, "start": (now - timedelta(days=9)).isoformat(), "end": (now - timedelta(days=9)).isoformat()}
    job = flow.Job(3, runs, main, None, flow.first_record(3))  # type: ignore[arg-type]
    for times in ([old], [old, recent], []):  # 最後は、始めから流し直して工程の記録が空になった回
        job.data = {**job.data, "times": times}
        record.run_turn(job, None)
    record.stop_dbos()
    history.write(places.prepare("ndf-queue", main), str(main), history.Row(history.JUDGE, history.END, seconds=4, usage=USED))
    assert cli.main(["--report", "--days", "7"]) == 0
    got = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert [(i["name"], i["count"], i["failed"]) for i in got["items"]] == [("run.pr", 1, 1), ("judge", 1, 0)]
    assert (got["metrics"]["days"], [k["name"] for k in got["metrics"]["by_kind"]]) == (7, ["judge", "run.pr"])


def test_report_は提案と課題発見の回数と費用を分け_前の形の提案の行は課題発見に数える(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli.places, "main_dir", lambda _cwd: tmp_path)
    folder = places.prepare("ndf-queue", tmp_path)
    for kind, reason, usd in [
        ("discover", "discover", 0.25),
        ("discover", "proposals", 0.5),  # 前の形の提案の回: 課題発見と同じ種類で、名前が空
        ("proposals", "proposals", 2.0),
    ]:
        history.write(folder, str(tmp_path), history.Row(kind, history.LAUNCH, None, 1.0, reason))
        history.write(folder, str(tmp_path), history.Row(kind, history.END, None, 60.0, usage=spend.Spend(usd).fields()))
    assert cli.main(["--report", "--days", "7"]) == 0
    got = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    want = [("discover", 2, 0.75), ("proposals", 1, 2.0)]
    assert [(r["name"], r["count"], r["usd"]) for r in got["items"]] == want
    assert [(r["name"], r["count"], r["usd"]) for r in got["metrics"]["by_kind"]] == want


def test_工程の使用量は記録の工程にも残る(tmp_path: Path) -> None:
    job = flow.Job(3, tmp_path, tmp_path, None, {**flow.first_record(3), "times": [_time("build", 0)]})  # type: ignore[arg-type]
    job.charge(spend.Spend(0.5))
    job.charge(spend.Spend(0.25))
    assert (job.data["times"][0][flow.STEP_SPENT]["usd"], job.data["usd"]) == (0.75, 0.75)
