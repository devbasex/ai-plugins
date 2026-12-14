"""`ndf run` の記録の退避（`retention`）: 期間を過ぎた Issue の実行を消しても `--report` の値は変わらず、流している Issue は残す（#5889）。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ndf.domains.run import flow, procedures, record, report, retention

from .test_run import Fake, drive

LATER = datetime.now(timezone.utc) + timedelta(days=365)


class _Job:
    """記録だけを持つ作業（`record.Job`）。"""

    def __init__(self, number: int, folder: Path, data: dict[str, Any]):
        self.number, self.folder, self.data = number, folder, data

    def save(self, **values: Any) -> None:
        self.data.update(values)
        record.write_event(self.data)


def test_期間より古い記録が周ごとに消え_report_の集計の値は変わらない(repo: Path) -> None:
    folder = repo / ".ndf/run"
    assert drive(repo, Fake(repo))["status"] == "done"
    record.stop_dbos()
    until = procedures.all_steps()["lead_until"]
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
