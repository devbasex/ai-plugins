from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

from ndf.testing import records


def _at(seconds: float) -> str:
    """記録の行の時刻（UTC の ISO 8601、秒まで）。実装の整形に頼らず作る。"""
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat(timespec="seconds")


def _counts(directory: Path, since: float, **options) -> dict[str, object]:
    """全体の回数と秒の項目だけの集計（種類・suite ごとと割合は下のテストが見る）。"""
    return {
        key: value
        for key, value in records.report(directory, since, **options).items()
        if not isinstance(value, list) and "ratio" not in key
    }


def test_records_drop_old_and_excess_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(records, "keep_rows", lambda: 5)
    now = time.time()
    old = {"at": _at(now - 31 * 86400), "result": "finished"}
    recent = {"at": _at(now - 60), "result": "finished"}
    (tmp_path / records.EVENTS_FILE).write_text("\n".join(json.dumps(r) for r in [old] + [recent] * 5) + "\n")
    records.append_event(tmp_path, {"at": _at(now), "result": "gave_up"}, now=now)
    rows = records.read_events(tmp_path)
    assert len(rows) == 5 and rows[-1]["result"] == "gave_up" and old not in rows


def test_report_counts_and_never_lets_the_oom_increase_go_negative(tmp_path):
    now = time.time()
    rows = [
        {"at": _at(now - 9 * 86400), "waited_seconds": 99, "result": "gave_up", "oom_kill": 0},  # 期間の外
        {"at": _at(now - 300), "waited_seconds": 4, "result": "finished", "oom_kill": 5},
        {"at": _at(now - 200), "waited_seconds": 0, "result": "memory_stopped", "oom_kill": 7},
        {"at": _at(now - 100), "waited_seconds": 6, "result": "gave_up", "oom_kill": 1},  # 再起動で減った
    ]
    (tmp_path / records.EVENTS_FILE).write_text("".join(json.dumps(r) + "\n" for r in rows))
    got = _counts(tmp_path, 7 * 86400, now=now, current_oom=3)
    assert got == {
        "runs": 3,
        "waited_runs": 2,
        "waited_seconds": 10.0,
        "memory_stopped": 1,
        "gave_up": 1,
        "light_runs": 0,
        "oom_kill_increase": 4,
    }


# --- 現状固定テスト（report の経路: 記録が無い・読めない行・期間の境・並べ替え・OOM の数でない値） ---


def test_report_without_records_counts_zero(tmp_path):
    expected = {
        "runs": 0,
        "waited_runs": 0,
        "waited_seconds": 0,
        "memory_stopped": 0,
        "gave_up": 0,
        "light_runs": 0,
        "oom_kill_increase": 0,
    }
    assert _counts(tmp_path, 86400, now=1000.0) == expected
    # 記録が無ければ今の回数だけでは増分にならない
    assert _counts(tmp_path, 86400, now=1000.0, current_oom=5) == expected


def _write_rows(directory: Path, rows: list[dict], tail: str = "") -> None:
    (directory / records.EVENTS_FILE).write_text("".join(json.dumps(r) + "\n" for r in rows) + tail)


def test_report_skips_unreadable_rows_sorts_by_time_and_ignores_non_integer_oom(tmp_path):
    now = 1_800_000_000.0
    iso = _at
    rows = [
        {"at": iso(now - 100), "waited_seconds": 0.04, "result": "finished", "oom_kill": 4},
        {"at": iso(now - 300), "waited_seconds": 0.03, "result": "finished", "oom_kill": 2},  # 書いた順でなく時刻の順に並べる
        {"at": "broken", "waited_seconds": 50, "result": "gave_up"},  # 読めない時刻は数えない
        {"waited_seconds": 50, "result": "gave_up"},  # 時刻の無い行は数えない
        {"at": iso(now - 50), "waited_seconds": None, "result": "memory_stopped", "oom_kill": True},  # 真偽値は回数でない
        {"at": iso(now - 40), "result": "interrupted", "oom_kill": "9"},  # 文字列は回数でない
        {"at": iso(now - 3600), "waited_seconds": 1, "result": "gave_up", "oom_kill": 1},  # 期間の境はちょうどで含む
        {"at": iso(now + 10), "waited_seconds": 2, "result": "gave_up", "oom_kill": 10},  # 先の時刻も含む
    ]
    _write_rows(tmp_path, rows, tail="not json\n[1]\n")
    whole = {"runs": 6, "waited_runs": 4, "waited_seconds": 3.1, "memory_stopped": 1, "gave_up": 2, "light_runs": 0, "oom_kill_increase": 9}
    assert _counts(tmp_path, 3600, now=now) == whole
    assert _counts(tmp_path, 3600, now=now, current_oom=True) == whole  # 今の回数も真偽値なら数えない
    # 境を 1 秒縮めると境の行が外れ、今の回数（7）が並びの最後に付く（10 → 7 は負なので足さない）
    assert _counts(tmp_path, 3599, now=now, current_oom=7) == {
        "runs": 5,
        "waited_runs": 3,
        "waited_seconds": 2.1,
        "memory_stopped": 1,
        "gave_up": 1,
        "light_runs": 0,
        "oom_kill_increase": 8,
    }


# --- 種類・suite ごとの集計と、時間の割合（#8210） ---

NOW = 1_800_000_000.0


def _ran(kind: str, ago: float, ran: float, cpus: int, **more) -> dict:
    """`ago` 秒前に始まり、`ran` 秒流れた検査。割り当ての上限は 6。"""
    started = NOW - ago
    return {"at": _at(started + ran), "kind": kind, "started_at": started, "ran_seconds": ran, "cpus": cpus, "limit": 6, **more}


def test_report_sums_runs_cpu_and_waits_for_each_kind_and_suite(tmp_path):
    rows = [
        _ran("whole", 900, 100, 4, suites=["unit"], cpu_seconds=300.5, waited_seconds=60),
        _ran("direct", 700, 10, 4, suites=["unit"], cpu_seconds=None, waited_seconds=0),  # コンテナの中で動いた
        _ran("light", 600, 5, 1, suites=["unit"], cpu_seconds=4, waited_seconds=1),
        _ran("lint", 500, 20, 1, suites=["eslint", "typecheck"], cpu_seconds=30, waited_seconds=2),
        {"at": _at(NOW - 50), "kind": "lint", "suites": ["eslint"], "waited_seconds": 100, "result": "gave_up"},
        {"at": _at(NOW - 40), "kind": "light", "waited_seconds": 0},  # 前のバージョンの記録
    ]
    _write_rows(tmp_path, rows)
    got = records.report(tmp_path, 1000, now=NOW)
    assert got["kinds"] == [
        {"kind": "light-test", "runs": 2, "cpu_seconds": 4, "unmeasured_runs": 1, "waited_seconds": 1},
        {"kind": "lint", "runs": 2, "cpu_seconds": 30, "unmeasured_runs": 1, "waited_seconds": 102},
        {"kind": "test-run", "runs": 2, "cpu_seconds": 300.5, "unmeasured_runs": 1, "waited_seconds": 60},
    ]
    assert got["suites"] == [
        {"suite": "eslint", "runs": 2, "cpu_seconds": 30, "unmeasured_runs": 1, "waited_seconds": 102},
        {"suite": "typecheck", "runs": 1, "cpu_seconds": 30, "unmeasured_runs": 0, "waited_seconds": 2},
        {"suite": "unit", "runs": 3, "cpu_seconds": 304.5, "unmeasured_runs": 1, "waited_seconds": 61},
    ]


def test_report_gives_the_share_of_time_at_the_limit_and_with_waits(tmp_path):
    rows = [
        # 4 + 1 + 1 で上限の 6 に達するのは、800 秒前から 700 秒前までと、期間の初めの 100 秒
        _ran("whole", 900, 200, 4),
        _ran("lint", 800, 200, 1, waited_seconds=50),
        _ran("light", 850, 200, 1, waited_seconds=100),  # 待ちの 850〜800 秒前は、上の待ちと重なるので 1 回だけ数える
        _ran("lint", 1100, 200, 6),
    ]
    _write_rows(tmp_path, rows)
    got = records.report(tmp_path, 1000, now=NOW)
    assert (got["full_ratio"], got["waiting_ratio"]) == (0.2, 0.15)
    assert records.report(tmp_path / "none", 1000, now=NOW)["full_ratio"] == 0
