"""`AnswerSteps._note_answer` の分岐ごとの振る舞い（I-006 のリファクタリングの前に今の振る舞いを固定する）。

回答の 1 行で続けた子について、見回りごとに `entered`・`failed` を書くか、まだ書かずに待つかを、子の状態ごとに確かめる。
書くときは `sec.answering` を消し、結果を SSOT・`answer-result.json`・`log.jsonl` の 3 か所へ同じ試行の ID で残す。
"""

from __future__ import annotations

import pytest
from ndf.domains.relay import signals, signals_attempts, wrapper_answer
from relay_children import rows_of

ATTEMPT = "a" * 32


def _answering(p, attempt=ATTEMPT, held=None):
    p.sec.answering, p.sec.answering_attempt, p.sec.held = "Q", attempt, held


def _written(p):
    """`answer-result.json`・試行の SSOT・`log.jsonl` の answer_result の行。"""
    got = signals.read_answer_result(p.w.dir)
    result = None if got is None else (got["tool_use_id"], got["result"], got["detail"], got["attempt"])
    ssot = signals_attempts.attempt_result(p.w.dir, "Q", ATTEMPT)
    ssot = None if ssot is None else (ssot["result"], ssot["detail"])
    rows = [(r["tool_use_id"], r["result"], r["reason"], r["attempt"]) for r in rows_of(p.w, "answer_result")]
    return result, ssot, rows


def test_nothing_is_written_without_an_answer_in_flight(patrol):
    p = patrol()
    p.busy(0)
    p.sec.must_end = True
    for alive in (True, False):
        p.w._note_answer(p.sec, alive)
    assert signals.read_answer_result(p.w.dir) is None and rows_of(p.w, "answer_result") == []
    assert p.sec.answering is None


def test_a_live_child_without_its_record_keeps_waiting(patrol):
    # 起動の記録がまだ無く、子が生きていれば何も書かず次の見回りで読み直す
    p = patrol()
    _answering(p)
    p.w._note_answer(p.sec, True)
    assert _written(p) == (None, None, [])
    assert (p.sec.answering, p.sec.answering_attempt) == ("Q", ATTEMPT)


def test_a_live_child_with_a_held_line_keeps_waiting_even_with_its_record(patrol):
    p = patrol()
    _answering(p, held=[b"held"])
    p.busy(0)
    p.w._note_answer(p.sec, True)
    assert _written(p) == (None, None, [])
    assert p.sec.answering == "Q"


def test_the_record_without_a_held_line_is_entered(patrol):
    p = patrol()
    _answering(p)
    p.busy(0)
    p.w._note_answer(p.sec, True)
    entered = ("Q", "entered", wrapper_answer.ENTERED, ATTEMPT)
    assert _written(p) == (entered, ("entered", wrapper_answer.ENTERED), [entered])
    assert p.sec.answering is None
    # 試行の ID は消さない（次の回答が上書きする）
    assert p.sec.answering_attempt == ATTEMPT


def test_entered_wins_over_a_child_that_has_already_ended(patrol):
    # 起動の記録があれば、同じ見回りで子が終わっていても entered にする
    p = patrol()
    _answering(p)
    p.busy(0)
    p.w._note_answer(p.sec, False)
    assert signals.read_answer_result(p.w.dir)["result"] == "entered"
    assert p.sec.answering is None


def test_a_child_that_ends_before_its_record_is_failed_as_ended_early(patrol):
    p = patrol()
    _answering(p)
    p.w._note_answer(p.sec, False)
    failed = ("Q", "failed", wrapper_answer.ENDED_EARLY, ATTEMPT)
    assert _written(p) == (failed, ("failed", wrapper_answer.ENDED_EARLY), [failed])
    assert p.sec.answering is None


def test_a_child_that_ends_while_the_line_is_held_is_failed_as_ended_early(patrol):
    p = patrol()
    _answering(p, held=[b"held"])
    p.busy(0)
    p.w._note_answer(p.sec, False)
    got = signals.read_answer_result(p.w.dir)
    assert (got["result"], got["detail"]) == ("failed", wrapper_answer.ENDED_EARLY)
    assert p.sec.answering is None


@pytest.mark.parametrize("alive", [True, False])
@pytest.mark.parametrize("held", [None, [b"held"]])
def test_a_child_that_must_end_is_failed_as_not_typed_before_any_other_branch(patrol, alive, held):
    # 止める必要が立った子は、起動の記録があっても・終わっていても「入力する前に止めた」で failed にする
    p = patrol()
    _answering(p, held=held)
    p.busy(0)
    p.sec.must_end = True
    p.w._note_answer(p.sec, alive)
    failed = ("Q", "failed", wrapper_answer.NOT_TYPED, ATTEMPT)
    assert _written(p) == (failed, ("failed", wrapper_answer.NOT_TYPED), [failed])
    assert p.sec.answering is None


def test_an_answer_without_an_attempt_writes_only_the_result_file(patrol):
    # 試行の ID の無い要求（古い CLI）は SSOT を書かず、attempt を None で残す
    p = patrol()
    _answering(p, attempt=None)
    p.busy(0)
    p.w._note_answer(p.sec, True)
    got = signals.read_answer_result(p.w.dir)
    assert (got["tool_use_id"], got["result"], got["attempt"]) == ("Q", "entered", None)
    assert [r["attempt"] for r in rows_of(p.w, "answer_result")] == [None]
    assert not (p.w.dir / signals_attempts.ANSWER_ATTEMPTS_DIR / f"{ATTEMPT}.json").exists()


def test_the_answer_is_settled_once(patrol):
    # 結果を書いた後の見回りは何も書かない（answering を消したので）
    p = patrol()
    _answering(p)
    p.busy(0)
    p.w._note_answer(p.sec, True)
    p.w._note_answer(p.sec, False)
    assert len(rows_of(p.w, "answer_result")) == 1
    assert signals.read_answer_result(p.w.dir)["result"] == "entered"


def test_answering_is_cleared_even_when_the_result_cannot_be_written(patrol, monkeypatch):
    # SSOT を書けなくても（`_answer_result` が偽でも）answering は消し、log.jsonl の行は残す
    p = patrol()
    _answering(p)
    monkeypatch.setattr(signals_attempts, "write_answer_result", lambda *args, **kwargs: False)
    p.w._note_answer(p.sec, False)
    assert p.sec.answering is None
    assert [(r["result"], r["reason"]) for r in rows_of(p.w, "answer_result")] == [("failed", wrapper_answer.ENDED_EARLY)]
    assert signals.read_answer_result(p.w.dir) is None
