"""工程の効き目の評価の、問題の選び方・費用の見積もり・結果の表（#6826）。"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location("pipeline_benchmark", Path(__file__).parents[1] / "pipeline_benchmark.py")
pb = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(pb)


def _instances(n: int, day: str) -> list[dict]:
    return [{"instance_id": f"repo__{day}-{i:03d}", "created_at": f"{day}T00:00:00+00:00"} for i in range(n)]


def _row(form: str, resolved: bool, usd: float, seconds: float = 60.0, failure: str | None = None) -> dict:
    return {"instance_id": "x", "form": form, "resolved": resolved, "usd": usd, "seconds": seconds, "failure": failure}


def _write(path: Path, rows: list[dict]) -> Path:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


def test_select_is_reproducible_and_skips_problems_before_cutoff(tmp_path, capsys):
    path = _write(tmp_path / "i.jsonl", _instances(5, "2026-01-01") + _instances(20, "2026-08-01"))
    args = ["select", "--instances", str(path), "--after", "2026-06-30", "--count", "4", "--seed", "7"]

    assert pb.main(args) == 0
    first = capsys.readouterr().out.split()
    pb.main(args)
    again = capsys.readouterr().out.split()

    assert first == again
    assert len(set(first)) == 4
    assert all("2026-08-01" in i for i in first)


def test_select_refuses_more_problems_than_the_pool():
    with pytest.raises(ValueError):
        pb.select(_instances(3, "2026-08-01"), pb.date(2026, 6, 30), 4, 1)


def test_estimate_over_threshold_asks_for_cost_approval(tmp_path, capsys):
    results = _write(
        tmp_path / "r.jsonl",
        [
            _row("single", True, 0.5),
            _row("single", False, 1.5, failure="tests_failed"),
            _row("standard", True, 4.0),
            _row("standard", True, 6.0),
        ],
    )
    ask = tmp_path / "ask.json"
    ask.write_text(json.dumps({"version": 1, "cost": {"threshold_usd": 500}}), encoding="utf-8")

    code = pb.main(["estimate", "--results", str(results), "--count", "100", "--ask", str(ask)])
    out = json.loads(capsys.readouterr().out)

    assert out["total_usd"] == 600.0  # (1.0 + 5.0) × 100
    assert out["upper_usd"] == 750.0  # (1.5 + 6.0) × 100
    assert code == pb.NEEDS_APPROVAL


def test_estimate_within_threshold_proceeds_and_missing_setting_means_zero(tmp_path, capsys):
    results = _write(tmp_path / "r.jsonl", [_row("light", True, 1.0)])
    ask = tmp_path / "ask.json"
    ask.write_text(json.dumps({"version": 1, "cost": {"threshold_usd": 100}}), encoding="utf-8")

    assert pb.main(["estimate", "--results", str(results), "--count", "10", "--ask", str(ask)]) == 0
    assert pb.main(["estimate", "--results", str(results), "--count", "10", "--ask", str(tmp_path / "none.json")]) == pb.NEEDS_APPROVAL
    capsys.readouterr()


def test_report_lists_score_cost_time_and_failure_kinds_per_form(tmp_path, capsys):
    rows = [
        _row("single", False, 0.4, 30, "no_patch"),
        _row("single", True, 0.6, 50),
        _row("standard", False, 5.0, 900, "stopped"),
        _row("standard", False, 7.0, 1100, "stopped"),
    ]
    assert pb.main(["report", "--results", str(_write(tmp_path / "r.jsonl", rows))]) == 0
    out = capsys.readouterr().out

    single = next(line for line in out.splitlines() if line.startswith(f"| {pb.FORMS['single']} | 2 |"))
    assert "| 1 | 50% |" in single
    stopped = [line for line in out.splitlines() if line.startswith(f"| {pb.FORMS['standard']} |")][-1]
    cells = [c.strip() for c in stopped.strip("|").split("|")][1:]
    assert dict(zip(pb.FAILURES, cells))["stopped"] == "2"


def test_leaked_problems_are_counted_as_a_kind_but_not_scored(tmp_path, capsys):
    rows = [_row("single", True, 1.0), _row("single", False, 9.0, failure="leak"), _row("light", False, 2.0, failure="leak")]
    pb.main(["report", "--results", str(_write(tmp_path / "r.jsonl", rows))])
    out = capsys.readouterr().out.splitlines()

    assert any(line.startswith(f"| {pb.FORMS['single']} | 1 | 1 | 100% |") for line in out)
    assert any(line.startswith(f"| {pb.FORMS['light']} | 0 | 0 |") for line in out)
    assert [line.rstrip(" |")[-1] for line in out[-2:]] == ["1", "1"]


def test_wilson_interval_is_wider_with_fewer_problems():
    small = pb.wilson(3, 5)
    large = pb.wilson(60, 100)
    assert small[1] - small[0] > large[1] - large[0]
    assert small[0] < 0.6 < small[1]


def test_unknown_form_or_failure_is_rejected():
    with pytest.raises(ValueError):
        pb.report([_row("big-model", True, 1.0)])
    with pytest.raises(ValueError):
        pb.report([_row("single", False, 1.0, failure="other")])
