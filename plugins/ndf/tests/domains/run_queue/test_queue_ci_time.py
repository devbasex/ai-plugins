"""`ndf supervisor` の CI の時間の見張り（`ci_time`。#6484）: 直近の中央値が上限の割合を超えたジョブを 1 つの Issue にし、同じジョブでは
重ねて起票せず、時間切れの取り消しを失敗と分けて数える。外の口は `test_queue_plan` の偽物を使う。"""

from __future__ import annotations

from typing import Any

from ndf.domains.queue import ci_jobs, ci_time, shape
from ndf.domains.release import ndf_settings

from .test_queue_plan import LIMITS, MAIN, Fake

WORKFLOW = """
on: push
jobs:
  e2e:
    name: e2e
    timeout-minutes: 15
    strategy:
      matrix:
        shard: [1, 2]
  lint:
    runs-on: ubuntu-latest
"""


class Timed(Fake):
    def limits(self, main: str) -> dict[str, Any]:
        return {**LIMITS, ci_time.RATIO: ndf_settings.QUEUE_DEFAULTS[ci_time.RATIO]}


def _row(minutes: float, conclusion: str = "success", job: str = "e2e (1)") -> dict[str, Any]:
    return {"workflow": "CI", "job": job, "seconds": minutes * 60, "conclusion": conclusion, "limit": 15}


def _job(name: str, start: str, end: str, conclusion: str = "success", runner: Any = "GitHub Actions 1") -> dict[str, Any]:
    return {
        "name": name,
        "started_at": f"2026-12-18T{start}:00Z",
        "completed_at": f"2026-12-18T{end}:00Z",
        "conclusion": conclusion,
        "runner_name": runner,
    }


def test_ワークフローの上限を_マトリクスのジョブにも当て_書かなければ既定の上限にする() -> None:
    assert ci_jobs.job_minutes(WORKFLOW, "e2e (2)") == 15
    assert ci_jobs.job_minutes(WORKFLOW, "lint") == ci_jobs.DEFAULT_MINUTES
    assert ci_jobs.job_minutes(WORKFLOW, "deploy") is None
    rows = ci_jobs.job_rows({"name": "CI"}, [_job("e2e (1)", "10:00", "10:11"), _job("lint", "10:00", "10:00", "skipped")], WORKFLOW)
    assert rows == [{"workflow": "CI", "job": "e2e (1)", "seconds": 660.0, "conclusion": "success", "limit": 15}]


def test_呼ばれるワークフローのジョブの上限は_呼ばれる側の本文から読む() -> None:
    caller = "on: schedule\njobs:\n  all:\n    name: All tests\n    uses: ./.github/workflows/ci.yml\n"
    files = {".github/workflows/main.yml": caller, ".github/workflows/ci.yml": WORKFLOW}

    class Hub:
        def files_at(self, commits: list[str], path: str) -> list[tuple[str]]:
            return [(files[path],)]

        def run_jobs(self, run_id: int) -> list[dict[str, Any]]:
            return [_job("All tests / e2e (1)", "10:00", "10:11")]

    run = {"id": 1, "workflow_id": 9, "name": "Main", "path": ".github/workflows/main.yml@main", "head_sha": "c1"}
    [got] = ci_jobs.read_job_rows(Hub(), [run])
    assert (got["job"], got["seconds"], got["limit"]) == ("All tests / e2e (1)", 660.0, 15)


def test_ランナーが付かないまま終わったジョブは_所要にも時間切れにも失敗にも数えない() -> None:
    # ランナーの待機のまま 26 分後に取り消された（`started_at` は作られた時刻）
    rows = ci_jobs.job_rows({"name": "CI"}, [_job("e2e (1)", "10:23", "10:49", "cancelled", runner=None)], WORKFLOW)
    assert rows == [] and ci_time.slow_jobs(rows, 0.0) == []


def test_上限に達する前に取り消されたジョブは_時間切れにも中央値にも数えない() -> None:
    jobs = [_job("e2e (1)", "10:00", "10:14", "cancelled")] + [_job("e2e (1)", "10:00", "10:03")] * 2
    [slow] = ci_time.slow_jobs(ci_jobs.job_rows({"name": "CI"}, jobs, WORKFLOW), 0.0)
    assert (slow["runs"], slow["median"], slow["timeouts"]) == (2, 180.0, 0)


def test_ランナーが付き上限に達したジョブは_今までどおり時間切れと数える() -> None:
    jobs = [_job("e2e (1)", "10:00", "10:15", "cancelled"), _job("e2e (1)", "10:00", "10:03")]
    [slow] = ci_time.slow_jobs(ci_jobs.job_rows({"name": "CI"}, jobs, WORKFLOW), 0.667)
    assert (slow["timeouts"], slow["failures"]) == (1, 0)


def test_既定の割合は上限の_3_分の_2() -> None:
    slow = ci_time.slow_jobs([_row(10.1)] * 5, ndf_settings.QUEUE_DEFAULTS[ci_time.RATIO])
    fast = ci_time.slow_jobs([_row(9.9)] * 5, ndf_settings.QUEUE_DEFAULTS[ci_time.RATIO])
    assert [s["job"] for s in slow] == ["e2e (1)"] and fast == []


def test_中央値は直近の回だけで取り_割合は設定で変えられる() -> None:
    rows = [_row(11), _row(11), _row(11), _row(4), _row(4), _row(14), _row(14)]  # 新しい順。直近 5 回の中央値は 11 分
    assert ci_time.slow_jobs(rows, 0.7)[0]["median"] == 660
    assert ci_time.slow_jobs(rows, 0.8) == []


def test_時間切れの取り消しは失敗と分けて数え_中央値が低くても知らせる() -> None:
    rows = [_row(15.2, "cancelled"), _row(3, "cancelled"), _row(5, "failure"), _row(4), _row(4)]  # 2 回目は人の取り消し
    [slow] = ci_time.slow_jobs(rows, 0.667)
    assert (slow["timeouts"], slow["failures"]) == (1, 1)


def test_上限に近いジョブを_1_つ起票し_同じジョブでは重ねて起票せず本文を直す() -> None:
    world = Timed([])
    world.ci = {"run": 7, "branch": "main", "jobs": [_row(11), _row(12, "cancelled"), _row(11), _row(3, job="lint")]}
    entry = shape.new_entry()
    ci_time.watch_ci_time(world, MAIN, entry)
    ci_time.watch_ci_time(world, MAIN, entry)  # 同じ実行は読み直さない
    world.ci = {**world.ci, "run": 8}
    ci_time.watch_ci_time(world, MAIN, entry)  # 新しい実行でも、開いた Issue があれば本文を直すだけ
    assert [c for c in world.calls if c[0] == "umbrella"] == [("umbrella", "CI のジョブ CI / e2e (1) の所要時間が時間切れの上限に近い")]
    [(_name, number, section)] = [c for c in world.calls if c[0] == "rewrite"]
    assert number == 900 and "| CI / e2e (1) | 3 | 11.0 分 | 15 分 | 0 | 0 |" in section
    assert entry["ci_time"] == {"run": 8, "issues": {"CI / e2e (1)": 900}}


def test_1_回の読み取りで多くのジョブが当たれば_Issue_を_1_つにまとめる() -> None:
    world = Timed([])
    world.ci = {"run": 7, "branch": "main", "jobs": [_row(15.5, "cancelled", job=f"e2e ({i})") for i in range(1, 20)]}
    entry = shape.new_entry()
    ci_time.watch_ci_time(world, MAIN, entry)
    assert [c for c in world.calls if c[0] == "umbrella"] == [("umbrella", "CI の 19 件のジョブの所要時間が時間切れの上限に近い")]
    assert set(entry["ci_time"]["issues"].values()) == {900} and len(entry["ci_time"]["issues"]) == 19


def test_起票した_Issue_が閉じていれば起票し直す() -> None:
    world = Timed([])
    world.ci = {"run": 8, "branch": "main", "jobs": [_row(11)]}
    world.closed.add(900)
    entry = {**shape.new_entry(), "ci_time": {"run": 7, "issues": {"CI / e2e (1)": 900}}}
    ci_time.watch_ci_time(world, MAIN, entry)
    assert [c[0] for c in world.calls] == ["umbrella"]


def test_現状固定_読めなければ_標準エラーへ出し_次の間隔で同じ実行を読み直す(capsys: Any) -> None:
    world = Timed([])
    world.ci = {"run": 8, "branch": "main", "jobs": [_row(11)]}
    entry = shape.new_entry()

    def broken(main: str, title: str, body: str) -> int:
        raise RuntimeError("届かない")

    world.umbrella = broken  # type: ignore[method-assign]
    ci_time.watch_ci_time(world, MAIN, entry)
    assert entry["ci_time"] is None and "CI の所要時間を見張れない: RuntimeError: 届かない" in capsys.readouterr().err
