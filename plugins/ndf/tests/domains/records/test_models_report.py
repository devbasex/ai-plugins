"""#2944: `ndf models report`（使用量ログの集計）。

使用量ログの行は、usage.schema.json の形の見本で作り、書く前に形を確かめる。
集計（`report_rows`）は直接呼び、CLI は `main([...])` の結果 JSON を確かめる。
"""

from __future__ import annotations

import json
import os
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from ndf import cli
from ndf.adapters import repo_ident
from ndf.contracts import internal
from ndf.domains.records import jsonl, usage
from ndf.domains.records import models_cli as mo

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
SINCE = datetime(2026, 11, 1, tzinfo=UTC)
UNTIL = datetime(2026, 11, 30, 23, 59, tzinfo=UTC)


def _at(when: datetime) -> str:
    return when.astimezone(UTC).isoformat(timespec="microseconds")  # 記録の時刻は UTC（common.schema.json の time）


def _row(lid: str, when: datetime = NOW, cost: float | None = 1.0, **fields) -> dict:
    """worker の impl の起動 1 回（リクエスト 1 件の 1 回目で、成功）。"""
    row = {"at": _at(when), "caller": "claude-p", "usage": {"input_tokens": 10, "output_tokens": 5,
           "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}, "launch_id": lid, "session_id": f"s-{lid}",
           "session_seq": 0, "layer": "worker", "name": "impl", "runtime": "claude", "request_id": lid, "request_try": 1,
           "seconds": 10.0, "outcome": "ok"}  # fmt: skip
    if cost is not None:
        row["session_cost_usd"] = cost
    return internal.write_record("usage", {**row, **fields})


def _report(usage_rows, stage=None, since=SINCE, end=UNTIL) -> list[dict]:
    return mo.report_rows(usage_rows, mo.Span(since, end), stage)


def _launches(items: list[dict], **key) -> dict:
    (found,) = [i for i in items if i["kind"] == "launch_group" and all(i.get(k) == v for k, v in key.items())]
    return found


def test_a_launch_logged_twice_is_counted_once():
    one = _launches(_report([_row("l1"), _row("l1")]), stage="impl")
    assert (one["launch_count"], one["cost_usd"], one["requests"], one["success_rate"]) == (1, 1.0, 1, 1.0)
    assert one["tokens"]["input_tokens"] == 10 and one["seconds"] == 10.0


def test_a_launch_of_unknown_cost_is_counted_but_not_added():
    one = _launches(_report([_row("l1"), _row("l2", cost=None)]), stage="impl")
    assert (one["launch_count"], one["cost_usd"], one["unpriced_launches"]) == (2, 1.0, 1)


@pytest.mark.parametrize(
    ("requested", "actual", "mismatched"),
    [
        ("sonnet", "claude-sonnet-5-5", 0),  # 別名の指定は、実際の ID の区切った部分にあれば指定どおり
        ("claude-sonnet-5-5", "claude-sonnet-5-5", 0),
        ("sonnet", "claude-opus-4-8", 1),  # 別の系統
        ("claude-sonnet-5", "claude-sonnet-5-5", 1),  # 完全な ID の指定は同じ値だけが一致する
        ("son", "claude-sonnet-5-5", 1),  # 部分の一部は別名でない
    ],
)
def test_a_launch_whose_actual_model_differs_from_the_requested_one_is_counted(requested, actual, mismatched):
    one = _launches(_report([_row("l1", requested_model=requested, model=actual)]), requested_model=requested)
    assert one["mismatched"] == mismatched


def test_a_request_switched_to_the_base_counts_as_a_success_of_the_base():
    refused = _row("l1", outcome="stopped", effort="high", assign_id="a1", request_id="q", model_refused=True)
    base = _row("l2", request_id="q", request_try=2)
    items = _report([refused, base])  # 使用量ログだけで区分が決まる
    assert (_launches(items, effort=None)["requests"], _launches(items, effort=None)["success_rate"]) == (1, 1.0)
    assert (_launches(items, effort="high")["launch_count"], _launches(items, effort="high")["requests"]) == (1, 0)


def test_a_request_whose_launches_were_all_refused_is_a_failure_of_the_last_launch():
    refused = _row("l1", outcome="stopped", effort="high", assign_id="a1", model_refused=True)
    one = _launches(_report([refused]), effort="high")
    assert (one["requests"], one["success_rate"]) == (1, 0.0)


def test_only_the_refused_launch_is_left_out_of_a_request_sharing_the_assignment():
    refused = _row("l1", request_id="q", outcome="stopped", effort="high", assign_id="a1", model_refused=True)
    rows = [refused, _row("l2", request_id="q", request_try=2, outcome="stopped", assign_id="a1", effort="low")]
    one = _launches(_report([*rows, _row("l3", request_id="q", request_try=3)]), effort="low")
    assert (one["requests"], one["success_rate"]) == (1, 1.0)


def test_a_launch_in_the_last_second_of_the_last_day_is_in_the_period():
    since, end = mo.jst_span(date(2026, 11, 30), date(2026, 11, 30))
    assert end - since == timedelta(days=1)
    rows = [_row("l1", end - timedelta(microseconds=500_000)), _row("l2", end)]
    assert _launches(_report(rows, since=since, end=end), stage="impl")["launch_count"] == 1


def test_a_gate_is_left_out_of_the_success_rate():
    one = _launches(_report([_row("l1"), _row("l2", outcome="gate"), _row("l3", outcome="stopped")]), stage="impl")
    assert (one["requests"], one["success_rate"]) == (2, 0.5)


def test_a_step_with_a_second_attempt_is_a_retry_of_the_first_attempt_values():
    rows = [_row("l1", run_id="r", step="impl", attempt=1, effort="high"), _row("l2", run_id="r", step="impl", attempt=2)]
    rows.append(_row("l3", run_id="r", step="test", attempt=1))
    items = _report(rows)
    assert (_launches(items, effort="high")["steps"], _launches(items, effort="high")["retry_rate"]) == (1, 1.0)
    assert (_launches(items, effort=None)["steps"], _launches(items, effort=None)["retry_rate"]) == (1, 0.0)


def test_a_request_over_the_start_of_the_period_falls_in_the_period_of_its_last_launch():
    before = _row("l1", SINCE - timedelta(hours=1), outcome="invalid", request_id="q")
    one = _launches(_report([before, _row("l2", request_id="q", request_try=2)]), stage="impl")
    assert (one["launch_count"], one["requests"], one["success_rate"]) == (1, 1, 1.0)


def test_launches_are_broken_down_by_mode_and_filtered_by_stage():
    items = _report([_row("l1", mode="light"), _row("l2", mode="full"), _row("l3", name="fix")], stage="impl")
    assert sorted(i["mode"] for i in items if i["kind"] == "launch_group") == ["full", "light"]


# --- CLI ---


@pytest.fixture
def repo(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setattr(repo_ident, "repo_key", lambda root: os.path.realpath(root))
    monkeypatch.delenv("NDF_USAGE_DIR", raising=False)
    root = tmp_path / "repo"
    (root / ".git").mkdir(parents=True)
    monkeypatch.chdir(root)
    return root


ARGV = ["models", "report", "--since", "2026-11-01", "--until", "2026-11-30"]


def test_report_without_records_says_so(repo, capsys, last_result):
    assert cli.main(ARGV) == 0
    got = last_result(capsys.readouterr().out)
    assert (got["status"], got["items"]) == ("ok", []) and "記録なし" in got["summary"]


def test_a_since_after_until_is_an_error(repo, capsys, last_result):
    assert cli.main(["models", "report", "--since", "2026-11-30", "--until", "2026-11-01"]) != 0
    got = last_result(capsys.readouterr().out)
    assert got["status"] != "ok" and "--since" in json.dumps(got, ensure_ascii=False)


def test_report_sums_the_usage_log_without_the_experiment_records(repo, capsys, last_result, tmp_path, monkeypatch):
    monkeypatch.setenv("NDF_USAGE_DIR", str(tmp_path / "usage"))
    path = usage.usage_log_path()
    path.parent.mkdir(parents=True)
    for row in (_row("a", cost=1.0), _row("b", cost=2.0, outcome="stopped"), _row("c", name="fix")):
        jsonl.append(path, row, kind="usage")
    (path.parent / "launch-experiments-2026-11.jsonl").write_text('{"kind": "assign"}\n', encoding="utf-8")
    assert cli.main([*ARGV, "--stage", "impl"]) == 0
    got = last_result(capsys.readouterr().out)
    (item,) = got["items"]
    assert (item["kind"], item["launch_count"], item["cost_usd"], item["success_rate"]) == ("launch_group", 2, 3.0, 0.5)
    assert set(got["metrics"]) == {"usage_rows", "broken_rows", "repo"} and got["metrics"]["usage_rows"] == 3


def test_report_counts_the_past_rows_that_carry_an_assignment(repo, capsys, last_result, tmp_path, monkeypatch):
    """割り付けを受けた過去の起動の行（出所 `experiment`・`unit`・`assign_id`・`charge_to`）を、壊れた行にせず集計に入れる。"""
    monkeypatch.setenv("NDF_USAGE_DIR", str(tmp_path / "usage"))
    path = usage.usage_log_path()
    path.parent.mkdir(parents=True)
    source = {"model_source": "experiment", "effort_source": "experiment", "requested_model": "sonnet", "effort": "high"}
    past = [_row("a", unit="run-1:impl", assign_id="a-1", **source), _row("b", cost=2.0, charge_to="a-1", **source)]
    path.write_text("".join(json.dumps(r) + "\n" for r in past), encoding="utf-8")
    assert cli.main([*ARGV, "--stage", "impl"]) == 0
    got = last_result(capsys.readouterr().out)
    (item,) = got["items"]
    assert (item["requested_model"], item["launch_count"], item["cost_usd"], item["success_rate"]) == ("sonnet", 2, 3.0, 1.0)
    assert (got["metrics"]["usage_rows"], got["metrics"]["broken_rows"]) == (2, 0)


@pytest.mark.parametrize(("stage", "stages"), [([], ["impl"]), (["--stage", "judge"], [])])
def test_report_reads_the_past_rows_of_the_removed_judge_layer(repo, capsys, last_result, tmp_path, monkeypatch, stage, stages):
    """前のバージョンが書いた層 `judge` の行は、壊れた行にせず読み、工程の無い行として区分に入れない（#7905）。"""
    monkeypatch.setenv("NDF_USAGE_DIR", str(tmp_path / "usage"))
    path = usage.usage_log_path()
    path.parent.mkdir(parents=True)
    judged = {"layer": "judge", "name": "ask", "request_id": "q"}
    past = [_row("a", outcome="invalid", **judged), _row("b", outcome="valid", **{**judged, "request_try": 2}), _row("c")]
    path.write_text("".join(json.dumps(r) + "\n" for r in past), encoding="utf-8")
    assert cli.main([*ARGV, *stage]) == 0
    got = last_result(capsys.readouterr().out)
    assert [i["stage"] for i in got["items"]] == stages
    assert (got["metrics"]["usage_rows"], got["metrics"]["broken_rows"]) == (3, 0)
