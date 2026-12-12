"""終わり方の語と確かめの行（`core/converge/ending`）。cross-review の責了が同じ語を使う。"""

from __future__ import annotations

from ndf.core.converge import ending
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import report_decide as rep


def test_words_and_labels() -> None:
    assert (ending.COMPLETED, ending.SIGNED_OFF, ending.WITHDRAWN) == ("completed", "signed_off", "withdrawn")
    assert ending.LABEL == {"completed": "完了", "signed_off": "責了", "withdrawn": "見送り"}


def test_check_run_has_three_keys() -> None:
    assert ending.check_run("unit", "pytest -q", True) == {"suite": "unit", "command": "pytest -q", "passed": True}


def test_cross_review_shares_the_signed_off_word() -> None:
    assert fin.SIGNED_OFF == ending.SIGNED_OFF


def test_cross_review_test_runs_use_check_run() -> None:
    tests = {"runs": [{"suite": "s", "command": "c", "passed": True}, {"suite": "t", "command": "d"}]}
    assert rep._test_runs(tests) == [ending.check_run("s", "c", True), ending.check_run("t", "d", False)]
