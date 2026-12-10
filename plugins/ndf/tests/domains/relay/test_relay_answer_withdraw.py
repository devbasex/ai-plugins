"""回答の要求の取り下げと、試行ごとの SSOT（#5151）。

取り下げとラッパーの確定は、どちらも要求を消す前に試行の SSOT（`answer-attempts/<試行の ID>.json`）へ書く。SSOT は
ラッパーの再起動の後も残るので、同じ取り下げをもう一度実行すれば同じ結果を返す。取り下げの記録は次の試行の要求で消す。SSOT の無い試行は、ラッパーが要求を取って
いないので入力されない。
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


def _taken(d: Path, qid: str, attempt: str) -> None:
    """ラッパーが要求を取った状態（SSOT に taken を書いてから要求を消す）。"""
    signals.write_attempt(d, qid, attempt, "taken")
    signals.drop(d, signals.ANSWER_FILE)


def _broken(d: Path, attempt: str) -> None:
    path = d / signals.ANSWER_ATTEMPTS_DIR / f"{attempt}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text("{", encoding="utf-8")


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


def test_the_next_request_drops_only_the_withdrawals_without_reading_the_settled_records(tmp_path, monkeypatch):
    """r14-1: 次の要求は取り下げの目印だけを見て消す。確定した試行の SSOT は読まずに残す。"""
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a0")
    _taken(d, "Q", "a0")
    _asked(d, "Q", "a1")
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"
    read = []
    real = signals.read_or_empty

    def counted(path: Path) -> dict:
        if path.parent.name == signals.ANSWER_ATTEMPTS_DIR:
            read.append(path.stem)
        return real(path)

    monkeypatch.setattr(signals, "read_or_empty", counted)
    _asked(d, "Q", "a2")
    assert read == ["a1"]  # 確定した試行（a0）の SSOT は読まない
    assert signals.attempt_state(d, "Q", "a1") is None and signals.attempt_state(d, "Q", "a0") == "taken"
    assert not list((d / signals.ANSWER_WITHDRAWALS_DIR).iterdir())
    read.clear()
    _asked(d, "Q", "a3")
    assert read == []  # 取り下げが無ければ SSOT を 1 件も読まない


def test_a_request_left_after_the_record_is_dropped_by_the_next_withdrawal(tmp_path):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"
    _asked(d, "Q", "a1")  # 記録の後に要求を消せずに終わった状態
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"
    assert not (d / signals.ANSWER_FILE).exists()


def test_a_withdrawal_that_cannot_be_recorded_keeps_the_request_and_is_busy(tmp_path, monkeypatch):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")

    def fail(*args, **kwargs):
        raise OSError("書けない")

    monkeypatch.setattr(signals, "write_attempt", fail)
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "busy"
    assert signals.read_answer_signal(d)["attempt"] == "a1" and signals.answer_withdrawn(d, "Q", "a1") is False


def test_a_withdrawal_whose_mark_cannot_be_made_is_busy_and_the_retry_is_cleared_by_the_next_request(tmp_path, monkeypatch):
    """r15-1: 目印を置けなければ取り下げを確定させない。もう一度実行した取り下げの記録は、次の要求で片付く。"""
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    real = signals._mark_withdrawn

    def fail(*args, **kwargs):
        raise OSError("置けない")

    monkeypatch.setattr(signals, "_mark_withdrawn", fail)
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "busy"
    assert signals.attempt_state(d, "Q", "a1") is None and signals.read_answer_signal(d)["attempt"] == "a1"
    monkeypatch.setattr(signals, "_mark_withdrawn", real)
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"
    _asked(d, "Q", "a2")
    assert signals.attempt_state(d, "Q", "a1") is None  # 取り下げの記録は片付けの対象から漏れない


def test_the_wrapper_does_not_enter_a_request_whose_withdrawal_is_recorded(patrol):
    p = patrol()
    _question(p.w.dir, "Q", p.sec.session_id, p.sec.launch)
    _asked(p.w.dir, "Q", "a1")
    assert signals.withdraw_answer(p.w.dir, "Q", "a1", 0.1) == "withdrawn"
    _asked(p.w.dir, "Q", "a1")  # 記録の後に要求を消せずに終わった状態
    p.look()
    assert len(p.spawn.calls) == 1 and p.sec.child.alive
    assert not (p.w.dir / signals.ANSWER_FILE).exists() and signals.read_answer_result(p.w.dir) is None


def test_the_wrapper_holds_a_request_while_its_record_is_unreadable(patrol):
    p = patrol()
    _question(p.w.dir, "Q", p.sec.session_id, p.sec.launch)
    _asked(p.w.dir, "Q", "a1")
    _broken(p.w.dir, "a1")
    assert signals.answer_withdrawn(p.w.dir, "Q", "a1") is None
    p.look()
    assert len(p.spawn.calls) == 1 and p.sec.child.alive  # 取り下げ済みかもしれない要求は入力しない
    assert (p.w.dir / signals.ANSWER_FILE).exists() and signals.read_answer_result(p.w.dir) is None
    assert signals.withdraw_answer(p.w.dir, "Q", "a1", 0.1) == "withdrawn"  # 取り下げは SSOT を書き直して確定する
    assert signals.answer_withdrawn(p.w.dir, "Q", "a1") is True


def test_the_wrapper_start_drops_a_withdrawn_request_and_keeps_the_records(tmp_path):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"
    _asked(d, "Q", "a1")  # 記録の後に要求を消せずに終わった状態
    signals.forget_withdrawn(d)
    assert not (d / signals.ANSWER_FILE).exists()
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"  # 再起動の後も同じ結果
    _asked(d, "Q", "a2")
    signals.forget_withdrawn(d)
    assert (d / signals.ANSWER_FILE).exists()  # 取り下げていない要求は残す


def test_the_next_request_clears_the_withdrawal_records_of_earlier_attempts(tmp_path):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"
    _asked(d, "Q", "a0")
    _taken(d, "Q", "a0")  # 取り下げでない記録は残す
    _asked(d, "Q", "a2")  # 次の試行の要求で、前の試行の取り下げは役目を終える
    assert signals.attempt_state(d, "Q", "a1") is None and signals.attempt_state(d, "Q", "a0") == "taken"
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"  # 消した後も同じ結果
    assert signals.read_answer_signal(d)["attempt"] == "a2"


def test_the_wrapper_start_keeps_a_request_whose_record_is_unreadable(tmp_path):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    _broken(d, "a1")
    signals.forget_withdrawn(d)  # 取り下げていないかもしれない回答を失わない
    assert (d / signals.ANSWER_FILE).exists() and signals.answer_withdrawn(d, "Q", "a1") is None


def test_the_wrapper_keeps_a_request_of_a_closed_question_while_its_record_is_unreadable(patrol):
    p = patrol()
    _question(p.w.dir, "Q", "前の実行")  # 再起動の前の子の質問（セッションが違い、今の子のものでない）
    _asked(p.w.dir, "Q", "a1")
    _broken(p.w.dir, "a1")
    p.look()
    assert signals.read_answer_signal(p.w.dir)["line"] == "回答"  # 取り下げていないかもしれない回答の本文を残す
    assert signals.read_answer_result(p.w.dir) is None
    assert signals.withdraw_answer(p.w.dir, "Q", "a1", 0.1) == "withdrawn"


def test_the_old_request_stays_unwithdrawn_when_the_new_request_cannot_be_written(tmp_path, monkeypatch):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    assert signals.write_answer_result(d, "Q", "failed", "x", "a0")
    real = signals.replace_json

    def fail(path, data):  # 新しい要求を保存する所で止まった状態
        if path.name == signals.ANSWER_FILE:
            raise OSError("書けない")
        real(path, data)

    monkeypatch.setattr(signals, "replace_json", fail)
    with pytest.raises(OSError):
        signals.write_answer(d, "Q", "新しい回答", 0.1, "a2")
    assert signals.read_answer_signal(d)["attempt"] == "a1" and signals.answer_withdrawn(d, "Q", "a1") is False  # 前の要求は処理される
    signals.forget_withdrawn(d)
    assert signals.read_answer_signal(d)["attempt"] == "a1"  # 再起動しても前の要求の本文を失わない
    assert signals.read_answer_result(d)["attempt"] == "a0"  # 新しい要求を確定するまで前の結果を残す
    assert signals.withdraw_answer(d, "Q", "a0", 0.1) == "settled"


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
    assert signals.answer_withdrawn(d, "Q", "a2") is False
    for _ in range(2):  # 結果の来ない taken を返さない。もう一度実行しても同じ結果
        assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"
    assert signals.read_answer_signal(d)["attempt"] == "a2"  # 次の試行の要求は消さない


def test_a_taken_attempt_is_taken_and_an_unreadable_one_without_the_request_is_taken(tmp_path):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    _taken(d, "Q", "a1")
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "taken"  # 結果を待つ
    _broken(d, "a1")
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "taken"  # 確定したか分からないので結果を待たせる


@pytest.mark.parametrize("result", ["failed", "cache-expired", "entered"])
def test_a_settled_attempt_stays_settled_after_the_next_answer_and_a_restart(tmp_path, result):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    _taken(d, "Q", "a1")
    assert signals.write_answer_result(d, "Q", result, "x", "a1")
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "settled"
    _asked(d, "Q", "a2")
    _taken(d, "Q", "a2")
    assert signals.write_answer_result(d, "Q", "failed", "y", "a2")  # 前の結果を消すか上書きした後
    signals.forget_withdrawn(d)  # ラッパーの再起動
    assert signals.withdraw_answer(d, "Q", "a1", 0.1) == "settled"  # もう一度実行しても同じ結果
    assert signals.attempt_result(d, "Q", "a1")["result"] == result


def test_a_result_is_not_published_when_its_record_cannot_be_written(tmp_path, monkeypatch):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    _taken(d, "Q", "a1")

    def fail(*args, **kwargs):
        raise OSError("書けない")

    monkeypatch.setattr(signals, "write_attempt", fail)
    assert not signals.write_answer_result(d, "Q", "entered", "", "a1")
    assert signals.read_answer_result(d) is None  # SSOT に無い確定を公開しない


# --- 処理中の試行の目印の片付け（#5151 の r4-1）---------------------------------------------------------------


def test_clearing_the_taken_marks_does_not_follow_a_link_to_another_directory(tmp_path):
    # 目印の保存先が別のディレクトリへのリンクなら、リンク先の利用者のファイルを消さず、目印も置かない
    import pytest

    from ndf.domains.relay import wrapper_answer

    wrapper, elsewhere = tmp_path / "wrapper", tmp_path / "elsewhere"
    wrapper.mkdir()
    elsewhere.mkdir()
    attempt = "a" * 32
    signals.write_attempt(wrapper, "Q", attempt, "entered")
    kept = elsewhere / attempt
    kept.touch()
    (wrapper / signals.ANSWER_TAKEN_DIR).symlink_to(elsewhere, target_is_directory=True)
    wrapper_answer.clear_taken(wrapper)
    wrapper_answer.drop_mark(wrapper, attempt)
    with pytest.raises(OSError):
        wrapper_answer.place_mark(wrapper, "b" * 32)
    assert kept.exists() and not (elsewhere / ("b" * 32)).exists()


def test_clearing_the_taken_marks_removes_only_the_marks_ndf_placed(tmp_path):
    # 消すのは、試行の記録が残っている試行の、空の通常ファイルの目印だけ。名前が試行の ID の形でも、記録の無いものは利用者のファイル
    from ndf.domains.relay import wrapper_answer

    marks = tmp_path / signals.ANSWER_TAKEN_DIR
    marks.mkdir()
    placed, written, folder = "a" * 32, "c" * 32, "b" * 32
    for attempt in (placed, written, folder):
        signals.write_attempt(tmp_path, "Q", attempt, "entered")
    (marks / placed).touch()
    (marks / "notes").touch()  # 試行の ID の形だが記録が無い
    (marks / written).write_text("利用者のファイル")  # 空でない
    (marks / folder).mkdir()
    (marks / "not an attempt.txt").write_text("x")
    wrapper_answer.clear_taken(tmp_path)
    assert sorted(p.name for p in marks.iterdir()) == sorted([folder, written, "notes", "not an attempt.txt"])


def test_a_mark_that_is_a_link_is_not_followed(tmp_path):
    # 同名の目印がリンクなら、リンク先の時刻も中身も変えずに要求を取らない
    import os

    import pytest

    from ndf.domains.relay import wrapper_answer

    target = tmp_path / "利用者のファイル"
    target.write_text("x")
    os.utime(target, (1, 1))
    marks = tmp_path / "wrapper" / signals.ANSWER_TAKEN_DIR
    marks.mkdir(parents=True)
    (marks / ("a" * 32)).symlink_to(target)
    with pytest.raises(OSError):
        wrapper_answer.place_mark(tmp_path / "wrapper", "a" * 32)
    assert target.stat().st_mtime == 1 and target.read_text() == "x"
    assert wrapper_answer.place_mark(tmp_path / "wrapper", "b" * 32) is True
    assert wrapper_answer.place_mark(tmp_path / "wrapper", "b" * 32) is False
