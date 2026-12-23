"""`ndf run` の記録の退避（`retention`）: 期間を過ぎた Issue の実行を消しても `--report` の値は変わらず、流している Issue は残す（#5889）。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ndf.domains.run import ab_decide, flow, record, report, retention, talks

from .test_run import Fake, drive

LATER = datetime.now(timezone.utc) + timedelta(days=365)


class _Job:
    """記録だけを持つ作業（`record.Job`）。"""

    def __init__(self, number: int, folder: Path, data: dict[str, Any]):
        self.number, self.folder, self.data = number, folder, data

    def save(self, **values: Any) -> None:
        self.data.update(values)
        record.write_event(self.data)

    def restore(self, data: dict[str, Any]) -> None:
        self.data = data


def test_期間より古い記録が周ごとに消え_report_の集計の値は変わらない(repo: Path) -> None:
    folder = repo / ".ndf/run"
    assert drive(repo, Fake(repo))["status"] == "done"
    record.stop_dbos()
    until = flow.load("prototype")["lead_until"]
    before = report.rows(folder, until)
    assert retention.prune(folder) == []  # 期間の内は消さない
    assert retention.prune(folder, now=LATER) == [7]
    assert record._latest_runs(folder) == {}  # DBOS の実行は消えた
    assert report.rows(folder, until) == before
    assert report.medians(report.rows(folder, until)) == report.medians(before)
    assert retention.prune(folder, now=LATER) == []  # 次の周では消すものが無い
    assert flow.Job.open(7, folder, repo, Fake(repo)).data["status"] == "done"  # 同じ Issue を開くと退避した記録から続く


def test_流している_Issue_の記録は期間を過ぎても消さない(repo: Path) -> None:
    folder = repo / ".ndf/run"
    folder.mkdir(parents=True, exist_ok=True)
    for number, state in ((8, flow.RUNNING), (9, flow.WAITING), (10, flow.STOPPED)):
        record.run_turn(_Job(number, folder, {**flow.first_record(number), "status": state}), None)
    record.stop_dbos()
    assert retention.prune(folder, now=LATER) == [10]  # 止まって終わった Issue だけを退避する
    assert sorted(record._latest_runs(folder)) == [8, 9]
    assert {n: d["status"] for n, d in record.read_all(folder).items()} == {8: "running", 9: "waiting", 10: "stopped"}


# --- 前の形の記録（`talk_calls` の無い記録。#6623） ----------------------------------

ENDED = "2026-01-01T00:00:00+00:00"


def _done(number: int, **values: Any) -> dict[str, Any]:
    """終わった Issue の記録（会話のキーが閉じている）。"""
    return {**flow.first_record(number), "status": "done", "times": [{"step": "build", "start": ENDED, "end": ENDED}], **values}


def _talk(transcript: Path, **values: Any) -> dict[str, Any]:
    transcript.parent.mkdir(parents=True, exist_ok=True)
    transcript.write_text("{}\n", encoding="utf-8")
    return {
        "step": "build",
        "key": "run:o/r:1",
        "form": "resume",
        "session": "s",
        "at": ENDED,
        "usd": 1.0,
        "transcript": str(transcript),
        **values,
    }


def _write(folder: Path, records: dict[int, dict[str, Any]]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for number, data in records.items():
        record.run_turn(_Job(number, folder, data), None)
    record.stop_dbos()


def test_talk_calls_の無い記録が混ざっても_期間を過ぎた会話の記録が消え_Issue_の記録が退避される(repo: Path, tmp_path: Path) -> None:
    folder = repo / ".ndf/run"
    old = _done(20)
    del old["talk_calls"]  # 会話の呼び出しの項目を足す前の形
    transcript = tmp_path / "t" / "s.jsonl"
    _write(folder, {20: old, 21: _done(21, talk_calls=[_talk(transcript)])})
    dropped = retention.drop_talks(folder, LATER)
    assert dropped == retention.Dropped([transcript], {})
    assert not transcript.exists()
    assert retention.prune(folder, now=LATER, keep=dropped.failed) == [20, 21]
    assert sorted(record.archived(folder)) == [20, 21]


def test_1_件の_Issue_の片付けの失敗は_ほかの_Issue_を止めず_失敗した_Issue_は退避しない(repo: Path, tmp_path: Path) -> None:
    folder = repo / ".ndf/run"
    broken = {k: v for k, v in _talk(tmp_path / "b" / "s.jsonl").items() if k != "session"}  # 読めない呼び出しの記録
    transcript = tmp_path / "t" / "s.jsonl"
    _write(folder, {30: _done(30, talk_calls=[broken]), 31: _done(31, talk_calls=[_talk(transcript)])})
    dropped = retention.drop_talks(folder, LATER)
    assert dropped.paths == [transcript] and not transcript.exists()
    assert list(dropped.failed) == [30]
    assert retention.prune(folder, now=LATER, keep=dropped.failed) == [31]  # 会話の記録を指せなくなるので 30 は残す
    assert sorted(record._latest_runs(folder)) == [30]


def test_talk_calls_を読むほかの所は_前の形の記録を会話の無い記録として読む() -> None:
    old = _done(40)
    del old["talk_calls"]
    assert talks.calls_of(old) == []
    assert ab_decide.measures(old)["calls"] == 0
    assert talks.judge_rows([{"repo": "o/r"}]) == []
