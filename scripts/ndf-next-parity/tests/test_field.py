"""実地の記録と確かめる対象の形（#3692 の設計の I1〜I4）を確かめる。"""

from __future__ import annotations

import copy
import json

import pytest

from parity import table
from parity.field import report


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


# 一覧のコマンド（parity/field/report.py）


def _obs(target, key, result, at="2026-12-01T00:00:00Z", ndf="11.0.63", **more):
    if result == "not_run":
        return {target: key, "result": result, "at": at, "reason": "使う機会が無い", **more}
    base = {
        target: key,
        "result": result,
        "at": at,
        "ndf": ndf,
        "runtime": "claude",
        "lane": "lorg",
        "pr": 5026,
        "evidence": "https://github.com/devbasex/ai-plugins/pull/5026",
    }
    if result == "failed":
        base |= {"reason": "入力待ちで止まった", "issue": 3862}
    return base | more


def _write_field(path, observations, targets=None):
    (path / "records").mkdir(parents=True, exist_ok=True)
    (path / "targets.json").write_text(json.dumps(targets or _targets(), ensure_ascii=False), encoding="utf-8")
    (path / "records" / "p9-run.json").write_text(json.dumps({"version": 1, "observations": observations}), encoding="utf-8")
    return path


def test_load_reads_records_in_file_name_order(tmp_path):
    field = _write_field(tmp_path, [])
    (field / "records" / "a.json").write_text('{"version": 1, "observations": []}', encoding="utf-8")
    targets, records = report.load(field)
    assert targets == _targets()
    assert list(records) == ["a.json", "p9-run.json"]


def test_load_without_records_dir_gives_no_records(tmp_path):
    (tmp_path / "targets.json").write_text(json.dumps(_targets()), encoding="utf-8")
    assert report.load(tmp_path) == (_targets(), {})


@pytest.mark.parametrize("content", [None, "{", b"\xff\xfe"], ids=["missing", "syntax", "not_utf8"])
def test_load_names_the_unreadable_file(tmp_path, content):
    if isinstance(content, str):
        (tmp_path / "targets.json").write_text(content, encoding="utf-8")
    elif content is not None:
        (tmp_path / "targets.json").write_bytes(content)
    with pytest.raises(ValueError, match="targets.json"):
        report.load(tmp_path)


def test_repository_targets_and_records_are_valid(features):
    targets, records = report.load()
    assert table.field_errors(records, targets, features) == []
    assert report.version_errors(targets, records) == []


@pytest.mark.parametrize(
    ("ndf", "result", "expected"),
    [
        ("11.0.13", "passed", False),
        ("11.1.0", "failed", False),
        ("11.0.9", "passed", True),
        ("11.0.12", "failed", True),
        ("11.00.1", "passed", True),
        ("11.0.9", "not_run", False),
    ],
    ids=["same", "newer", "older_as_number", "older_failed", "not_semver", "old_not_run_is_fine"],
)
def test_version_errors(ndf, result, expected):
    observation = _obs("feature", "codex-host", result, ndf=ndf)
    if result == "not_run":
        observation["ndf"] = ndf
    errs = report.version_errors(_targets(), {"p9-run.json": {"version": 1, "observations": [observation]}})
    assert bool(errs) is expected
    assert all(e.startswith("p9-run.json") for e in errs)


def test_entries_cover_every_row_feature_and_defect(features):
    row_id = features["rows"][0]["id"]
    records = {"r.json": {"version": 1, "observations": [_obs("row", row_id, "passed")]}}
    found = report.entries(_targets(), records, features)
    assert [e.key for e in found if e.target == "row"] == [r["id"] for r in features["rows"]]
    assert [e.key for e in found if e.target == "feature"] == ["codex-host"]
    assert [e.key for e in found if e.target == "defect"] == [3858]
    by_key = {e.key: e for e in found}
    assert len(by_key[row_id].observations) == 1
    assert by_key["codex-host"].observations == ()
    assert {e.key for e in found if e.non_regression} == {r["id"] for r in features["rows"] if r["kind"] == "non-regression"}
    not_built = next(r for r in features["rows"] if "not_built" in r)
    assert by_key[not_built["id"]].not_built == not_built["not_built"]


def _key(o):
    return (o["result"], o["at"])


@pytest.mark.parametrize(
    ("observations", "since", "expected"),
    [
        ([("failed", "2026-11-20T00:00:00Z"), ("passed", "2026-11-21T00:00:00Z")], None, ("passed", "2026-11-21T00:00:00Z")),
        ([("passed", "2026-11-20T00:00:00Z"), ("not_run", "2026-11-25T00:00:00Z")], None, ("passed", "2026-11-20T00:00:00Z")),
        ([("not_run", "2026-11-20T00:00:00Z"), ("not_run", "2026-11-25T00:00:00Z")], None, ("not_run", "2026-11-25T00:00:00Z")),
        ([("passed", "2026-11-20T00:00:00Z"), ("failed", "2026-11-20T00:00:00Z")], None, ("failed", "2026-11-20T00:00:00Z")),
        ([], None, None),
    ],
    ids=["newer_passed_wins", "not_run_does_not_cancel_passed", "only_not_run", "same_at_prefers_failed", "nothing"],
)
def test_latest(observations, since, expected):
    picked = report.latest([_obs("feature", "codex-host", r, at=at) for r, at in observations], since)
    assert (picked and _key(picked)) == expected


def test_latest_since_compares_versions_as_numbers():
    old = _obs("defect", 3858, "passed", ndf="11.0.9")
    same = _obs("defect", 3858, "failed", ndf="11.0.13", at="2026-11-19T00:00:00Z")
    assert report.latest([old], "11.0.13") is None
    assert report.latest([old, same], "11.0.13") is same
    assert report.latest([_obs("defect", 3858, "not_run")], "11.0.13") is None


def _entry(target="row", key="hook:x", observations=(), non_regression=False, not_built=None, label=None):
    return report.Entry(target, key, label or str(key), non_regression, not_built, tuple(observations))


def test_render_keeps_failed_numbers_after_a_later_pass():
    failed = _obs("row", "hook:x", "failed", at="2026-11-20T00:00:00Z", fix_pr=5030)
    passed = _obs("row", "hook:x", "passed", at="2026-11-21T00:00:00Z", pr=None)
    text = report.render([_entry(observations=[failed, passed])])
    line = next(row for row in text.splitlines() if row.startswith("| hook:x"))
    assert "通った" in line and "#3862" in line and "#5030" in line


def test_render_labels_results_per_target():
    text = report.render(
        [
            _entry("defect", 3858, [_obs("defect", 3858, "passed")], label="#3858 レーンの最初の入力"),
            _entry("feature", "codex-host", label="codex-host"),
            _entry("row", "skill:x", not_built="作らない理由"),
        ]
    )
    assert "再び起きない" in text
    assert "記録なし" in text
    not_built = next(row for row in text.splitlines() if row.startswith("| skill:x"))
    assert "未実行" in not_built and "作らない理由" in not_built


def test_render_escapes_cells():
    text = report.render([_entry(label="a|b\nc", observations=[_obs("row", "hook:x", "passed", pr=None)])])
    line = next(row for row in text.splitlines() if row.startswith("| a"))
    assert "a\\|b c" in line
    assert "—" in line


def test_main_without_options_prints_the_list(capsys):
    assert report.main([]) == 0
    out = capsys.readouterr().out
    assert "non-regression:1" in out and "codex-host" in out


@pytest.mark.parametrize(
    "observations",
    [
        pytest.param([{"feature": "codex-host", "result": "failed", "at": "2026-12-01T00:00:00Z"}], id="shape"),
        pytest.param([_obs("feature", "codex-host", "passed", ndf="11.0.9")], id="older_than_from_version"),
    ],
)
def test_main_stops_on_shape_errors_without_the_list(tmp_path, capsys, observations):
    assert report.main([], field=_write_field(tmp_path, observations)) == 2
    out, err = capsys.readouterr()
    assert out == "" and "p9-run.json" in err


def test_main_stops_on_unreadable_file(tmp_path, capsys):
    assert report.main([], field=tmp_path) == 2
    assert "targets.json" in capsys.readouterr().err


# 欠けの判定（--final-version）

FINAL = "11.1.0"


def _gaps(*entries):
    return report.gaps(list(entries), FINAL)


def test_gaps_are_empty_when_everything_is_confirmed():
    assert (
        _gaps(
            _entry(observations=[_obs("row", "hook:x", "failed")]),
            _entry(key="non-regression:1", non_regression=True, observations=[_obs("row", "non-regression:1", "passed", ndf=FINAL)]),
            _entry("feature", "codex-host", [_obs("feature", "codex-host", "not_run")]),
            _entry("defect", 3858, [_obs("defect", 3858, "failed", ndf=FINAL)]),
            _entry(key="skill:x", not_built="作らない理由"),
        )
        == []
    )


@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        pytest.param(_entry(key="hook:x"), ["条件1"], id="row_without_record"),
        pytest.param(_entry("feature", "codex-host"), ["条件1"], id="feature_without_record"),
        pytest.param(_entry(key="non-regression:1", non_regression=True), ["条件1", "条件2"], id="non_regression_without_record"),
        pytest.param(
            _entry(key="non-regression:1", non_regression=True, observations=[_obs("row", "non-regression:1", "not_run")]),
            ["条件2"],
            id="non_regression_only_not_run",
        ),
        pytest.param(
            _entry(key="non-regression:1", non_regression=True, observations=[_obs("row", "non-regression:1", "failed", ndf=FINAL)]),
            ["条件2"],
            id="non_regression_failed_with_issue",
        ),
        pytest.param(
            _entry(key="non-regression:1", non_regression=True, observations=[_obs("row", "non-regression:1", "passed", ndf="11.0.63")]),
            ["条件2"],
            id="non_regression_only_older_passed",
        ),
        pytest.param(_entry("defect", 3858, [_obs("defect", 3858, "passed", ndf="11.0.63")]), ["条件3"], id="defect_only_older"),
        pytest.param(_entry("defect", 3858), ["条件3"], id="defect_without_record"),
    ],
)
def test_gaps_report_each_missing_condition(entry, expected):
    found = _gaps(entry)
    assert [g.split(":")[0] for g in found] == expected
    assert all(str(entry.key) in g for g in found)


def test_gaps_compare_versions_as_numbers():
    defect = _entry("defect", 3858, [_obs("defect", 3858, "passed", ndf="11.0.13")])
    assert report.gaps([defect], "11.0.9") == []
    assert report.gaps([defect], "11.0.13") == []


def _complete_field(path, features):
    observations = [_obs("row", r["id"], "passed", ndf=FINAL) for r in features["rows"]]
    observations += [_obs("feature", f, "passed", ndf=FINAL) for f in _targets()["features"]]
    observations += [_obs("defect", d["issue"], "passed", ndf=FINAL) for d in _targets()["defects"]]
    return _write_field(path, observations)


def test_main_final_version_without_gaps_is_zero(tmp_path, capsys, features):
    assert report.main(["--final-version", FINAL], field=_complete_field(tmp_path, features)) == 0
    assert capsys.readouterr().err == ""


def test_main_final_version_with_gaps_is_one(tmp_path, capsys):
    assert report.main(["--final-version", FINAL], field=_write_field(tmp_path, [])) == 1
    out, err = capsys.readouterr()
    assert "## 対応表の行" in out
    lines = err.splitlines()
    assert any(line.startswith("条件1: non-regression:1") for line in lines)
    assert any(line.startswith("条件2: non-regression:1") for line in lines)
    assert any(line.startswith("条件3: #3858") for line in lines)


@pytest.mark.parametrize("value", ["v11.1.0", "11.1", "11.1.0-rc.1", "11.01.0"])
def test_main_rejects_final_version_shape(value, capsys):
    with pytest.raises(SystemExit) as stop:
        report.main(["--final-version", value])
    assert stop.value.code == 2
