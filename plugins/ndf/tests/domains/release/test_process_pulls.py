"""工程の PR の見分け（`process_pulls`・`names_decide.fits_branch_form`。#5133）。"""

from __future__ import annotations

import json

import pytest

from ndf.domains.release import names_decide, process_pulls as pp
from ndf.domains.release.process_pulls import Kind


def _sec(branch="release/v{version}", base="develop", production="main"):
    release = {} if branch is None else {"branch": branch}
    return {"release": release, "branches": {"base": base, "production": production}}


def _text(sec):
    return json.dumps({"branch_strategy": sec})


@pytest.mark.parametrize(
    "head,sections,want",
    [
        ("fix/typo", [_sec()], Kind.OUTSIDE),
        ("sprint/5133-x", [None], Kind.PROCESS),
        ("design/issue-1", [], Kind.PROCESS),
        ("release/v11.2.2", [_sec()], Kind.PROCESS),
        ("release/vX", [_sec()], Kind.PROCESS),
        ("develop", [_sec()], Kind.PROCESS),
        ("main", [_sec(base="main", production="main")], Kind.OUTSIDE),
        ("release/v11.2.2", [_sec("rel-{version}"), _sec()], Kind.PROCESS),
        ("fix/typo", [], Kind.UNDECIDED),
        ("fix/typo", [None], Kind.UNDECIDED),
        ("fix/typo", [{"release": [], "branches": {}}], Kind.UNDECIDED),
        ("fix/typo", [None, _sec()], Kind.UNDECIDED),
        ("fix/typo", [_sec(), None], Kind.UNDECIDED),
        ("release/v1.0.0", [None, _sec()], Kind.PROCESS),
        # `release.branch` を読めなくても、読める `branches.base` が head と同じなら工程の PR
        ("develop", [_sec(branch=3)], Kind.PROCESS),
        ("fix/typo", [_sec(branch=3)], Kind.UNDECIDED),
    ],
)
def test_classify(head, sections, want):
    assert pp.classify(head, sections) is want


def test_judge_skips_history_when_now_is_process():
    def boom():
        raise AssertionError("history を呼んではいけない")

    assert pp.judge("release/v1.0.0", _text(_sec()), boom) is Kind.PROCESS


def test_judge_reads_history_when_outside():
    assert pp.judge("fix/x", _text(_sec()), lambda: []) is Kind.OUTSIDE
    assert pp.judge("release/v1.0.0", _text(_sec("rel-{version}")), lambda: [_text(_sec())]) is Kind.PROCESS


def test_judge_reads_history_when_now_is_unreadable():
    """今の設定の書式を読めなくても、履歴の読めたバージョンで工程の名前に合えば工程の PR とする。"""
    broken = _text(_sec(branch=3))
    assert pp.judge("release/v1.0.0", broken, lambda: [_text(_sec())]) is Kind.PROCESS
    assert pp.judge("release/v1.0.0", broken, lambda: None) is Kind.UNDECIDED


def test_judge_history_unreadable_is_undecided():
    assert pp.judge("fix/x", _text(_sec()), lambda: None) is Kind.UNDECIDED
    assert pp.judge("fix/x", _text(_sec()), lambda: ["{broken"]) is Kind.UNDECIDED


def test_prefixes_from_progress_table():
    assert pp.prefixes() == ("sprint/", "design/")


@pytest.mark.parametrize(
    "fmt,name,want",
    [
        ("release/v{version}", "release/v1.2.3", True),
        ("release/v{version}", "release/vX", True),
        ("release/v{version}", "release/v", False),
        ("{plugin}/v{version}", "/v1", True),
        ("rel.{version}", "relx1", False),
        ("rel.{version}", "rel.1", True),
    ],
)
def test_fits_branch_form(fmt, name, want):
    assert names_decide.fits_branch_form(fmt, name) is want
