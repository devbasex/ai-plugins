"""回答の要求の取り下げの記録（#5151）。

取り下げは質問と試行の ID の組で記録し、次の試行や別の質問の取り下げの後でも、同じ取り下げをもう一度実行すれば `withdrawn` を返す。
記録の後に要求を消せずに残っても、ラッパーは記録のある試行を入力しない。
"""

from __future__ import annotations

from pathlib import Path

import pytest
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


def test_the_wrapper_holds_a_request_while_the_withdrawal_record_is_unreadable(patrol):
    p = patrol()
    _question(p.w.dir, "Q", p.sec.session_id, p.sec.launch)
    _asked(p.w.dir, "Q", "a1")
    (p.w.dir / signals.ANSWER_WITHDRAWN_FILE).write_text("{", encoding="utf-8")
    assert signals.answer_withdrawn(p.w.dir, "Q", "a1") is None
    p.look()
    assert len(p.spawn.calls) == 1 and p.sec.child.alive  # 取り下げ済みかもしれない要求は入力しない
    assert (p.w.dir / signals.ANSWER_FILE).exists() and signals.read_answer_result(p.w.dir) is None
    assert signals.withdraw_answer(p.w.dir, "Q", "a1", 0.1) == "withdrawn"  # 取り下げは記録を作り直して確定する
    assert signals.answer_withdrawn(p.w.dir, "Q", "a1") is True


def test_a_new_request_rebuilds_an_unreadable_withdrawal_record(tmp_path):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    (d / signals.ANSWER_WITHDRAWN_FILE).write_text("[]", encoding="utf-8")
    _asked(d, "Q", "a2")
    assert signals.answer_withdrawn(d, "Q", "a2") is False


def test_the_wrapper_start_drops_a_withdrawn_request_and_the_records(tmp_path):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"
    _asked(d, "Q", "a1")  # 記録の後に要求を消せずに終わった状態
    signals.forget_withdrawn(d)
    assert not (d / signals.ANSWER_FILE).exists() and not (d / signals.ANSWER_WITHDRAWN_FILE).exists()
    _asked(d, "Q", "a2")
    signals.forget_withdrawn(d)
    assert (d / signals.ANSWER_FILE).exists()  # 取り下げていない要求は残す


def test_the_wrapper_start_keeps_the_request_and_an_unreadable_record(tmp_path):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    (d / signals.ANSWER_WITHDRAWN_FILE).write_text("{", encoding="utf-8")
    signals.forget_withdrawn(d)  # 取り下げていないかもしれない回答を失わない
    assert (d / signals.ANSWER_FILE).exists() and signals.answer_withdrawn(d, "Q", "a1") is None


def test_an_unreadable_record_stays_when_the_new_request_cannot_be_written(tmp_path, monkeypatch):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    (d / signals.ANSWER_WITHDRAWN_FILE).write_text("{", encoding="utf-8")

    def fail(path, data):
        raise OSError("書けない")

    monkeypatch.setattr(signals, "replace_json", fail)
    with pytest.raises(OSError):
        signals.write_answer(d, "Q", "回答", 0.1, "a2")
    assert signals.read_answer_signal(d)["attempt"] == "a1" and signals.answer_withdrawn(d, "Q", "a1") is None


def test_the_wrapper_keeps_a_request_of_a_closed_question_while_the_record_is_unreadable(patrol):
    p = patrol()
    _question(p.w.dir, "Q", "前の実行")  # 再起動の前の子の質問（セッションが違い、今の子のものでない）
    _asked(p.w.dir, "Q", "a1")
    (p.w.dir / signals.ANSWER_WITHDRAWN_FILE).write_text("{", encoding="utf-8")
    p.look()
    assert signals.read_answer_signal(p.w.dir)["line"] == "回答"  # 取り下げていないかもしれない回答の本文を残す
    assert signals.read_answer_result(p.w.dir) is None
    assert signals.withdraw_answer(p.w.dir, "Q", "a1", 0.1) == "withdrawn"


def test_an_old_request_and_its_result_stay_when_the_request_is_not_replaced_after_the_record_is_rebuilt(tmp_path, monkeypatch):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    assert signals.write_answer_result(d, "Q", "failed", "x", "a0")
    (d / signals.ANSWER_WITHDRAWN_FILE).write_text("{", encoding="utf-8")
    real = signals.replace_json

    def fail(path, data):  # 記録を作り直した後、要求を置き換える前に止まった状態
        if path.name == signals.ANSWER_FILE:
            raise OSError("書けない")
        real(path, data)

    monkeypatch.setattr(signals, "replace_json", fail)
    with pytest.raises(OSError):
        signals.write_answer(d, "Q", "新しい回答", 0.1, "a2")
    assert signals.read_answer_signal(d)["attempt"] == "a1" and signals.answer_withdrawn(d, "Q", "a1") is None  # 元の要求は入力しない
    assert signals.read_answer_result(d)["attempt"] == "a0"  # 新しい要求を確定するまで前の結果を残す
    assert signals.withdraw_answer(d, "Q", "a0", 0.1) == "settled"
    signals.forget_withdrawn(d)  # 次の起動も、取り下げたか分からない要求と記録を残す
    assert signals.read_answer_signal(d)["attempt"] == "a1" and signals.answer_withdrawn(d, "Q", "a1") is None
    assert sorted(x.name for x in d.iterdir() if x.name.startswith(".")) == []  # バックアップのファイルを作らない


def test_a_new_request_over_an_unreadable_record_is_entered_and_the_old_one_is_not(tmp_path):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    (d / signals.ANSWER_WITHDRAWN_FILE).write_text("{", encoding="utf-8")
    _asked(d, "Q", "a2")
    assert signals.answer_withdrawn(d, "Q", "a2") is False and signals.answer_withdrawn(d, "Q", "a1") is None
    assert signals.withdraw_answer(d, "Q", "a2", 0.1) == "withdrawn" and signals.answer_withdrawn(d, "Q", "a2") is True
    signals.forget_withdrawn(d)
    assert not (d / signals.ANSWER_WITHDRAWN_FILE).exists()


@pytest.mark.parametrize("previous, written", [("a0", "written"), (None, "stale")], ids=["with-attempt", "old-wrapper"])
def test_a_previous_result_that_cannot_be_dropped(tmp_path, monkeypatch, previous, written):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    assert signals.write_answer_result(d, "Q", "failed", "x", previous)
    real = signals.drop

    def fail(directory, name):
        if name == signals.ANSWER_RESULT_FILE:
            raise OSError("消せない")
        real(directory, name)

    monkeypatch.setattr(signals, "drop", fail)
    assert signals.write_answer(d, "Q", "回答", 0.1, "a1") == written
    if written == "written":  # 試行の ID が違う前の結果は残ってもパースできるので、要求を確定する
        assert signals.read_answer_signal(d)["attempt"] == "a1"
    else:  # 旧いラッパーの今回の結果と見分けられないので、要求を書かない
        assert signals.read_answer_signal(d) is None
    assert signals.read_answer_result(d)["attempt"] == previous


def test_a_request_replaced_before_the_wrapper_takes_it_is_withdrawn(tmp_path):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    _asked(d, "Q", "a2")  # ラッパーが取る前に回答をもう一度実行した
    assert signals.answer_withdrawn(d, "Q", "a1") is True and signals.answer_withdrawn(d, "Q", "a2") is False
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"  # 結果の来ない taken を返さない
    assert signals.read_answer_signal(d)["attempt"] == "a2"  # 次の試行の要求は消さない


def test_a_request_replaced_over_an_unreadable_record_is_withdrawn_by_its_attempt(tmp_path):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    (d / signals.ANSWER_WITHDRAWN_FILE).write_text("{", encoding="utf-8")
    _asked(d, "Q", "a2")
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"
    assert signals.answer_withdrawn(d, "Q", "a1") is True and signals.read_answer_signal(d)["attempt"] == "a2"


@pytest.mark.parametrize("result", ["failed", "cache-expired", "entered"])
def test_a_settled_attempt_stays_settled_after_the_next_answer(tmp_path, result):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    signals.drop(d, signals.ANSWER_FILE)  # ラッパーが要求を取った
    assert signals.write_answer_result(d, "Q", result, "x", "a1")
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "settled"
    _asked(d, "Q", "a2")
    signals.drop(d, signals.ANSWER_FILE)
    assert signals.write_answer_result(d, "Q", "failed", "y", "a2")  # 前の結果を消すか上書きした後
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "settled"  # もう一度実行しても同じ結果
    signals.forget_withdrawn(d)
    assert not (d / signals.ANSWER_SETTLED_FILE).exists()  # 前の実行の記録はラッパーの起動の始めに消す
