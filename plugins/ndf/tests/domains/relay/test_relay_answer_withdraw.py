"""回答の要求の取り下げの記録（#5151）。

取り下げは質問と試行の ID の組で記録し、次の試行や別の質問の取り下げの後でも、同じ取り下げをもう一度実行すれば `withdrawn` を返す。
記録の後に要求を消せずに残っても、ラッパーは記録のある試行を入力しない。
"""

from __future__ import annotations

from pathlib import Path

from ndf.domains.relay import signals


def _question(d: Path, qid: str, session_id: str = "s", launch=signals.UNCHECKED) -> None:
    signals.drop(d, signals.QUESTION_FILE)
    payload = {"tool_use_id": qid, "tool_input": {"questions": [{"question": qid}]}}
    assert signals.write_question(d / signals.QUESTION_FILE, session_id, payload, 0.1, launch=launch)


def _asked(d: Path, qid: str, attempt: str) -> None:
    assert signals.write_answer(d, qid, "回答", 0.1, attempt) == "written"


def test_a_withdrawal_is_kept_after_another_question_is_withdrawn(tmp_path):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"
    _question(d, "R")
    _asked(d, "R", "b1")
    assert signals.withdraw_answer(d, "R", "b1", 0.1) == "withdrawn"
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"  # 別の質問の取り下げで上書きされない
    assert signals.withdraw_answer(d, "R", "a1", 0.1) == "taken"  # 質問と試行の組で見る


def test_a_request_left_after_the_record_is_dropped_by_the_next_withdrawal(tmp_path):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"
    _asked(d, "Q", "a1")  # 記録の後に要求を消せずに終わった状態
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"
    assert not (d / signals.ANSWER_FILE).exists()


def test_the_wrapper_does_not_enter_a_request_whose_withdrawal_is_recorded(patrol):
    p = patrol()
    _question(p.w.dir, "Q", p.sec.session_id, p.sec.launch)
    _asked(p.w.dir, "Q", "a1")
    assert signals.withdraw_answer(p.w.dir, "Q", "a1", 0.1) == "withdrawn"
    _asked(p.w.dir, "Q", "a1")  # 記録の後に要求を消せずに終わった状態
    p.look()
    assert len(p.spawn.calls) == 1 and p.sec.child.alive
    assert not (p.w.dir / signals.ANSWER_FILE).exists() and signals.read_answer_result(p.w.dir) is None
