"""解析の記録（`.ndf/analysis/project.json`）の形・旧い形のキーの取り除き・読み込み（#4516）。"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from ndf import contracts
from ndf.domains.project import analysis_record, check
from ndf.domains.project.items import value_digest
from ndf.domains.records import files

RECORD = {
    "version": analysis_record.RECORD_VERSION,
    "analyzer": check.ANALYZER,
    "inputs": {"pyproject.toml": "3634277f"},
    "branches": {"head": "main", "present": ["main"]},
    "written_digest": "9f2c41aa" * 8,
}
OLD_CI = {
    "provider": "github-actions",
    "workflows": [{"path": ".github/workflows/ci.yml", "jobs": 1, "wall_seconds": 9.0}],
    "required_checks": ["pytest"],
}
OLD_DOC = {
    "version": 1,
    "languages": [{"name": "python", "frameworks": [], "files": 9}],
    "test_duration": {"measured": [{"seconds": 1.0}]},
    "ci": OLD_CI,
    "analysis": {"analyzer": 3, "at": "2026-11-19T01:44:55+00:00", "inputs": {}, "branches": {}, "written": {"languages": "x"}},
}


# ---------------------------------------------------------------- strip_item


def test_strip_item_takes_the_workflows_and_the_provider_out_of_ci():
    got, names = analysis_record.strip_item("ci", OLD_CI)
    assert got == {"required_checks": ["pytest"]}
    assert names == ["ci.provider", "ci.workflows"]
    assert "provider" in OLD_CI  # 入力を書き換えない


@pytest.mark.parametrize(
    "key,value",
    [
        ("ci", {"required_checks": ["pytest"]}),
        ("ci", {"unknown": "時間切れ"}),
        ("ci", "形の違う値"),
        ("test", {"suites": [], "workflows": []}),
        ("materials", [{"files": 3}]),
    ],
)
def test_strip_item_leaves_values_without_old_keys(key, value):
    assert analysis_record.strip_item(key, value) == (value, [])


def test_strip_item_keeps_an_empty_ci_when_the_old_ci_had_no_required_checks():
    assert analysis_record.strip_item("ci", {"provider": "github-actions", "workflows": []}) == ({}, ["ci.provider", "ci.workflows"])


# ---------------------------------------------------------------- strip_legacy


def test_strip_legacy_takes_the_old_keys_out():
    before = copy.deepcopy(OLD_DOC)
    got, names = analysis_record.strip_legacy(OLD_DOC)
    assert names == [
        "languages",
        "test_duration",
        "ci.provider",
        "ci.workflows",
        "analysis.analyzer",
        "analysis.at",
        "analysis.inputs",
        "analysis.branches",
    ]
    assert got == {"version": 1, "ci": {"required_checks": ["pytest"]}, "analysis": {"written": {"languages": "x"}}}
    assert OLD_DOC == before


def test_strip_legacy_takes_the_five_unread_items_out_even_when_their_shape_is_wrong():
    keys = ["languages", "services", "checks", "ndf_policies", "instructions"]
    got, names = analysis_record.strip_legacy({"version": 1, **{k: "形の違う値" for k in keys}})
    assert (got, names) == ({"version": 1}, keys)
    assert contracts.schema_errors(got, check.SCHEMA) == []


def test_strip_legacy_keeps_the_issue_store_that_cross_review_reads():
    """cross-review の起票は `issues.primary` を読む（#3780）ので、解析の書き出しで消さない。"""
    doc = {"version": 1, "issues": {"primary": "github", "others": ["markdown"]}}
    got, names = analysis_record.strip_legacy(doc)
    assert (got, names) == (doc, [])
    assert contracts.schema_errors(got, check.SCHEMA) == []


def test_strip_legacy_takes_the_issue_store_the_old_analysis_wrote_out():
    """旧版の解析が書いて人が直していない `issues` は起票の許可ではないので、旧い形に数えて取り除く（#3780）。"""
    issues = {"primary": "github", "others": []}
    doc = {"version": 1, "issues": issues, "analysis": {"written": {"issues": value_digest(issues)}}}
    got, names = analysis_record.strip_legacy(doc)
    assert (got, names) == ({"version": 1, "analysis": {"written": {"issues": value_digest(issues)}}}, ["issues"])
    edited = {**doc, "issues": {"primary": "github", "others": ["markdown"]}}
    assert analysis_record.strip_legacy(edited)[1] == []


def test_strip_legacy_leaves_a_new_settings_as_it_is():
    new = {"version": 1, "test": {"suites": []}, "ci": {}, "materials": {"unknown": "回答が無い"}, "analysis": {"written": {}}}
    got, names = analysis_record.strip_legacy(new)
    assert names == [] and got == new


def test_strip_legacy_of_an_old_settings_without_written_and_required_checks_fits_the_schema():
    old = {
        "version": 1,
        "ci": {"provider": "github-actions", "workflows": []},
        "analysis": {"analyzer": 3, "at": "x", "inputs": {}, "branches": {}},
    }
    got, _ = analysis_record.strip_legacy(old)
    assert got == {"version": 1, "ci": {}, "analysis": {}}
    assert contracts.schema_errors(got, check.SCHEMA) == []


def test_strip_legacy_leaves_an_analysis_that_is_not_an_object():
    got, names = analysis_record.strip_legacy({"version": 1, "analysis": "壊れた値"})
    assert got == {"version": 1, "analysis": "壊れた値"} and names == []


# ---------------------------------------------------------------- load


def _put(main: Path, text: str | bytes) -> None:
    path = files.path(main, "project-analysis")
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text, encoding="utf-8")


@pytest.mark.parametrize("record", [RECORD, {**RECORD, "pending": True}])
def test_load_returns_a_record_that_fits_the_shape(tmp_path, record):
    _put(tmp_path, json.dumps(record))
    assert analysis_record.load(tmp_path) == (record, None)


def test_load_of_a_missing_record_gives_the_reason(tmp_path):
    assert analysis_record.load(tmp_path) == (None, "解析の記録が無い")


@pytest.mark.parametrize(
    "text,head",
    [
        ("{", "解析の記録が読めない: "),
        ("[]", "解析の記録が読めない: "),
        (b'{"version": "\xff"}', "解析の記録が読めない: UTF-8 として読めない（位置 "),
        (json.dumps({**RECORD, "at": "2026-11-19T01:44:55+00:00"}), "解析の記録が形に合わない: "),
        (json.dumps({k: v for k, v in RECORD.items() if k != "written_digest"}), "解析の記録が形に合わない: "),
        (json.dumps({**RECORD, "pending": False}), "解析の記録が形に合わない: "),
    ],
)
def test_load_of_an_unreadable_record_gives_the_reason(tmp_path, text, head):
    _put(tmp_path, text)
    record, why = analysis_record.load(tmp_path)
    assert record is None and why is not None and why.startswith(head)


# ---------------------------------------------------------------- written_digest


def _doc(written: dict, **rest) -> dict:
    return {"version": 1, **rest, "analysis": {"written": written}}


def test_written_digest_does_not_depend_on_the_key_order():
    a = _doc({"test": "1", "ci": "2"})
    b = _doc({"ci": "2", "test": "1"})
    assert analysis_record.written_digest(a) == analysis_record.written_digest(b) == value_digest({"test": "1", "ci": "2"})


@pytest.mark.parametrize("doc", [None, {"version": 1}, {"version": 1, "analysis": {}}, {"version": 1, "analysis": "x"}])
def test_written_digest_without_written_is_the_one_of_an_empty_object(doc):
    assert analysis_record.written_digest(doc) == value_digest({})


def test_written_digest_ignores_values_outside_written():
    a = _doc({"test": "1"}, materials={})
    b = _doc({"test": "1"}, materials={"failures": ["x"]}, branch_strategy={"kind": "trunk"})
    assert analysis_record.written_digest(a) == analysis_record.written_digest(b)


def test_written_digest_changes_with_one_written_value():
    assert analysis_record.written_digest(_doc({"test": "1"})) != analysis_record.written_digest(_doc({"test": "2"}))
