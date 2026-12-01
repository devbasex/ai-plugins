"""実地の記録と確かめる対象の形（#3692 の設計の I1〜I4）を確かめる。"""

from __future__ import annotations

import copy

import pytest

from parity import table


@pytest.fixture(scope="module")
def features():
    return table.load("features")


def _targets():
    return {
        "version": 1,
        "from_version": "11.0.13",
        "defects": [{"issue": 3858, "viewpoint": "レーンの最初の入力"}],
        "features": ["codex-host"],
    }


def _passed(row_id):
    return {
        "row": row_id,
        "result": "passed",
        "at": "2026-12-01T00:00:00Z",
        "ndf": "11.0.63",
        "runtime": "claude",
        "lane": "lorg",
        "pr": 5026,
        "evidence": "https://github.com/devbasex/ai-plugins/pull/5026",
    }


def _records(features):
    row_id = features["rows"][0]["id"]
    failed = {
        **_passed(row_id),
        "result": "failed",
        "reason": "入力待ちで止まった",
        "issue": 3862,
        "pr": None,
        "evidence": "field/local-logs.md#lorg",
    }
    del failed["row"]
    failed["defect"] = 3858
    not_run = {"feature": "codex-host", "result": "not_run", "at": "2026-12-01T00:00:00Z", "reason": "使う機会が無い"}
    runs = {**_passed(row_id), "evidence": "field/runs.md#run-1"}
    return {"p9-run.json": {"version": 1, "observations": [_passed(row_id), failed, not_run, runs]}}


def _errors(features, change):
    records = _records(features)
    targets = _targets()
    change(records["p9-run.json"]["observations"], targets)
    return table.field_errors(records, targets, features)


def test_valid_records_and_targets_have_no_errors(features):
    assert table.field_errors(_records(features), _targets(), features) == []


@pytest.mark.parametrize(
    "evidence",
    ["https://github.com/devbasex/ai-plugins/issues/3692#issuecomment-1", "field/local-logs.md", "field/runs.md#run-12"],
)
def test_each_kind_of_evidence_is_accepted(features, evidence):
    def change(obs, _):
        obs[0]["evidence"] = evidence

    assert _errors(features, change) == []


def _set(key, value):
    def change(obs, _):
        obs[0][key] = value

    return change


def _drop(key, index=0):
    def change(obs, _):
        del obs[index][key]

    return change


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(_set("defect", 3858), id="two_targets"),
        pytest.param(_drop("row"), id="no_target"),
        pytest.param(_drop("lane"), id="passed_without_lane"),
        pytest.param(_drop("ndf"), id="passed_without_ndf"),
        pytest.param(_drop("evidence"), id="passed_without_evidence"),
        pytest.param(_drop("issue", 1), id="failed_without_issue_or_fix_pr"),
        pytest.param(_drop("reason", 1), id="failed_without_reason"),
        pytest.param(_drop("reason", 2), id="not_run_without_reason"),
        pytest.param(_set("evidence", "/home/someone/log.txt"), id="local_path_evidence"),
        pytest.param(_set("evidence", "https://github.com/other/repo/pull/1"), id="other_repo_evidence"),
        pytest.param(_set("evidence", "field/runs.md"), id="runs_without_anchor"),
        pytest.param(_set("at", "2026-12-01 00:00:00"), id="at_shape"),
        pytest.param(_set("ndf", "11.0"), id="ndf_shape"),
        pytest.param(_set("runtime", "kiro"), id="unknown_runtime"),
        pytest.param(_set("pr", 0), id="pr_zero"),
        pytest.param(_set("unknown", 1), id="unknown_key"),
        pytest.param(lambda _, t: t.update({"from_version": "11"}), id="targets_from_version_shape"),
        pytest.param(lambda _, t: t["features"].append("codex-host"), id="targets_duplicate_feature"),
    ],
)
def test_shape_errors_are_reported(features, change):
    assert _errors(features, change)


def test_failed_with_fix_pr_only_is_accepted(features):
    def change(obs, _):
        del obs[1]["issue"]
        obs[1]["fix_pr"] = 5030

    assert _errors(features, change) == []


@pytest.mark.parametrize(
    "change",
    [
        pytest.param(_set("row", "entrypoint:scripts/no-such.py"), id="unknown_row"),
        pytest.param(lambda obs, _: obs[1].update({"defect": 1}), id="defect_not_in_targets"),
        pytest.param(lambda obs, _: obs[2].update({"feature": "no-such-feature"}), id="feature_not_in_targets"),
    ],
)
def test_reference_errors_are_reported(features, change):
    errs = _errors(features, change)
    assert errs and errs[0].startswith("p9-run.json")


def test_shape_error_names_the_file(features):
    errs = _errors(features, _drop("lane"))
    assert errs and all(e.startswith("p9-run.json") for e in errs)


def test_targets_shape_error_names_targets(features):
    errs = _errors(features, lambda _, t: t.pop("features"))
    assert errs and all(e.startswith("targets") for e in errs)


def test_inputs_are_not_changed(features):
    records, targets = _records(features), _targets()
    before = copy.deepcopy((records, targets))
    table.field_errors(records, targets, features)
    assert (records, targets) == before
