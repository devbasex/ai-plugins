"""配分の値を初期値と設定から決める判断（#3617 の受け入れ条件 12・I9）。"""

from __future__ import annotations

import json

import pytest

from ndf import identity
from ndf.domains.crossrefactor import allocation_decide, allocation_history_decide

DEFAULTS = identity.ROOT / "skills/cross-refactoring/data/allocation-defaults.json"


def _defaults() -> dict:
    return json.loads(DEFAULTS.read_text(encoding="utf-8"))


def test_initial_file_is_marked_initial() -> None:
    assert _defaults()["initial"] is True


def test_without_ndf_settings_uses_initial_values() -> None:
    got = allocation_decide.decide(_defaults(), None)
    assert got == {k: v["minutes"] for k, v in _defaults()["values"].items()}


def test_declared_value_wins_and_omitted_kinds_keep_initial() -> None:
    got = allocation_decide.decide(_defaults(), {"allocation_minutes": {"test": 9}})
    assert got["test"] == 9
    assert got["fix"] == _defaults()["values"]["fix"]["minutes"]


def test_ndf_settings_without_allocation_keeps_initial() -> None:
    assert allocation_decide.decide(_defaults(), {"size_unit_seconds": 60}) == allocation_decide.decide(_defaults(), None)


@pytest.mark.parametrize(
    ("defaults", "declared"),
    [
        ({"values": {"test": {"minutes": 1}}}, None),
        ({"initial": True, "values": {"test": {"minutes": 0}}}, None),
        ({"initial": True, "values": {"test": {"minutes": 1}}}, {"allocation_minutes": {"unknown": 1}}),
        ({"initial": True, "values": {"test": {"minutes": 1}}}, {"allocation_minutes": {"test": -1}}),
    ],
)
def test_broken_inputs_stop(defaults: dict, declared: dict | None) -> None:
    with pytest.raises(allocation_decide.AllocationError):
        allocation_decide.decide(defaults, declared)


def _run(kinds: dict, verify=(0, 0), fix=(0, 0), **extra) -> dict:
    return {
        "kind": "run",
        "kinds": kinds,
        "verify": {"items": verify[0], "seconds": verify[1]},
        "fix": {"launches": fix[0], "seconds": fix[1]},
        **extra,
    }


def test_table_without_history_is_the_decided_values() -> None:
    values = allocation_decide.decide(_defaults(), {"allocation_minutes": {"structure": 4}})
    got = allocation_history_decide.build_table([], values)
    assert got == {
        "source": "defaults",
        "test": values["test"],
        "verify": values["verify"],
        "fix": values["fix"],
        "structure": 4.0,
        "kinds": {},
    }


def test_table_from_history_uses_run_rows_only_and_falls_back_per_kind() -> None:
    values = allocation_decide.decide(_defaults(), None)
    rows = [
        _run({"test": {"count": 2, "seconds": 240}, "structure/extract_function": {"count": 1, "seconds": 300}}, verify=(4, 120)),
        {"kind": "init_test", "seconds": 9999},
        _run({"structure/inline": {"count": 3, "seconds": 180}}),
    ]
    got = allocation_history_decide.build_table(rows, values)
    assert got["source"] == "history"
    assert got["test"] == 2.0 and got["verify"] == 0.5 and got["fix"] == values["fix"]
    assert got["kinds"] == {"structure/extract_function": 5.0, "structure/inline": 1.0}
    assert got["structure"] == 2.0  # (300 + 180) 秒 ÷ 4 件
    assert allocation_history_decide.item_estimate(got, "inline", True) == {"test": 2.0, "implement": 1.0}
    assert allocation_history_decide.item_estimate(got, "rename", False) == {"test": 0.0, "implement": 2.0}


def test_table_reads_only_the_latest_window_of_rows_that_have_the_kind() -> None:
    rows = [_run({"test": {"count": 1, "seconds": 6000}})] + [
        _run({"test": {"count": 1, "seconds": 60}}) for _ in range(allocation_history_decide.WINDOW)
    ]
    assert allocation_history_decide.build_table(rows, allocation_decide.decide(_defaults(), None))["test"] == 1.0


def test_run_row_counts_only_adopted_items() -> None:
    state = {
        "pr": 7,
        "items": [
            {"status": "adopted", "technique": "inline", "seconds": {"test": 30, "implement": 90}},
            {"status": "reverted", "technique": "inline", "seconds": {"test": 30, "implement": 90}},
            {"status": "adopted", "seconds": {"implement": 10}},
        ],
        "fix_stats": {"launches": 2, "seconds": 50},
        "verify_stats": {"items": 3, "seconds": 12},
    }
    row = allocation_history_decide.run_row(state, "2026-11-17T00:00:00+00:00")
    assert row["kinds"] == {
        "test": {"count": 1, "seconds": 30.0},
        "structure/inline": {"count": 1, "seconds": 90.0},
        "structure/unknown": {"count": 1, "seconds": 10.0},
    }
    assert row["fix"] == {"launches": 2.0, "seconds": 50.0} and row["verify"] == {"items": 3.0, "seconds": 12.0}
    assert allocation_history_decide.build_table([row], allocation_decide.decide(_defaults(), None))["test"] == 0.5


def test_rejected_row_keeps_the_target_the_reason_and_the_pr() -> None:
    item = {"path": "a.py", "symbol": "f", "technique": "inline", "title": "t", "tier": 1}
    assert allocation_history_decide.rejected_row(item, "テストが落ちた", 7, "T") == {
        "schema": 2,
        "kind": "rejected",
        "at": "T",
        "pr": 7,
        "path": "a.py",
        "symbol": "f",
        "technique": "inline",
        "reason": "テストが落ちた",
    }
    assert allocation_history_decide.rejected_row({}, "r", 1, "T")["technique"] == "unknown"


def _effect(before: dict, after: dict) -> dict:
    return {"before": before, "after": after}


def test_outcome_row_counts_items_effect_and_the_base_merge() -> None:
    state = {
        "pr": 7,
        "merges": [{"source": "pr_head", "commit": "c"}, {"source": "base", "commit": "d"}],
        "items": [
            {"status": "adopted", "effect": _effect({"complexity": 8, "length": 40}, {"complexity": 3, "length": 15})},
            {"status": "adopted", "effect": _effect({"complexity": 6}, {"complexity": 4})},
            {"status": "adopted"},
            {"status": "reverted", "effect": _effect({"complexity": 99}, {"complexity": 1})},
        ],
    }
    row = allocation_history_decide.outcome_row(state, "11.4.6", "completed", "T")
    assert row["kind"] == "outcome" and row["version"] == "11.4.6" and row["result"] == "completed"
    assert row["pr"] == 7 and row["base_merged"] is True and row["items"] == 3
    assert row["effect"] == {"measured": 2, "before": {"complexity": 14.0, "length": 40.0}, "after": {"complexity": 7.0, "length": 15.0}}


def test_outcome_row_sums_only_metrics_measured_on_both_sides() -> None:
    state = {
        "items": [
            {"status": "adopted", "effect": _effect({"complexity": 8, "length": 40}, {"complexity": 3})},
            {"status": "adopted", "effect": _effect({"complexity": 5, "length": None}, {"length": 10})},
        ]
    }
    row = allocation_history_decide.outcome_row(state, "11.4.6", "completed", "T")
    assert row["effect"] == {"measured": 1, "before": {"complexity": 8.0}, "after": {"complexity": 3.0}}


def test_outcome_row_without_merges_or_items() -> None:
    row = allocation_history_decide.outcome_row({}, None, "pr_ci_failed", "T")
    assert row["base_merged"] is False and row["items"] == 0 and row["version"] is None
    assert row["effect"] == {"measured": 0, "before": {}, "after": {}}


def test_summarize_groups_outcome_rows_by_version() -> None:
    state = {"items": [{"status": "adopted", "effect": _effect({"length": 30}, {"length": 10})}]}
    rows = [
        allocation_history_decide.outcome_row(state, "11.4.5", "completed", "T1"),
        _run({}),
        allocation_history_decide.rejected_row({}, "r", 1, "T"),
        allocation_history_decide.outcome_row(state, "11.4.6", "completed", "T2"),
        allocation_history_decide.outcome_row({}, "11.4.5", "withdrawn", "T3"),
        allocation_history_decide.outcome_row({}, None, "signed_off", "T4"),
    ]
    got = allocation_history_decide.summarize(rows)
    assert [g["version"] for g in got] == ["11.4.5", "11.4.6", "不明"]
    first = got[0]
    assert first["runs"] == 2 and first["results"] == {"completed": 1, "withdrawn": 1} and first["items"] == 1
    assert first["effect"] == {"measured": 1, "before": {"length": 30.0}, "after": {"length": 10.0}}
    assert got[2]["results"] == {"signed_off": 1}


def test_summarize_without_rows_is_empty() -> None:
    assert allocation_history_decide.summarize([]) == []
    assert allocation_history_decide.summarize([_run({})]) == []


def test_table_ignores_rejected_and_outcome_rows() -> None:
    values = allocation_decide.decide(_defaults(), None)
    rows = [allocation_history_decide.outcome_row({}, "1", "completed", "T"), allocation_history_decide.rejected_row({}, "r", 1, "T")]
    assert allocation_history_decide.build_table(rows, values)["source"] == "defaults"
