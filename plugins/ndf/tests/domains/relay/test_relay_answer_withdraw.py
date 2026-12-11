"""回答の要求の取り下げと、試行ごとの SSOT（#5151）。

取り下げとラッパーの確定は、どちらも要求を消す前に試行の SSOT（`answer-attempts/<試行の ID>.json`）へ書く。SSOT は
ラッパーの再起動の後も残るので、同じ取り下げをもう一度実行すれば同じ結果を返す。取り下げの記録は次の試行の要求で消す。SSOT の無い試行は、ラッパーが要求を取って
いないので入力されない。
"""

from __future__ import annotations

from pathlib import Path

import pytest
from ndf.domains.relay import signals, signals_attempts


def _question(d: Path, qid: str, session_id: str = "s", launch=signals.UNCHECKED) -> None:
    signals.drop(d, signals.QUESTION_FILE)
    payload = {"tool_use_id": qid, "tool_input": {"questions": [{"question": qid}]}}
    assert signals.write_question(d / signals.QUESTION_FILE, session_id, payload, 0.1, launch=launch)


def _asked(d: Path, qid: str, attempt: str) -> None:
    assert signals_attempts.write_answer(d, qid, "回答", 0.1, attempt) == "written"


def _taken(d: Path, qid: str, attempt: str) -> None:
    """ラッパーが要求を取った状態（SSOT に taken を書いてから要求を消す）。"""
    signals_attempts.write_attempt(d, qid, attempt, "taken")
    signals.drop(d, signals.ANSWER_FILE)


def _broken(d: Path, attempt: str) -> None:
    path = d / signals_attempts.ANSWER_ATTEMPTS_DIR / f"{attempt}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text("{", encoding="utf-8")


def test_a_withdrawal_is_kept_after_another_question_is_withdrawn(tmp_path):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    assert signals_attempts.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"
    _question(d, "R")
    _asked(d, "R", "b1")
    assert signals_attempts.withdraw_answer(d, "R", "b1", 0.1) == "withdrawn"
    assert signals_attempts.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"  # 別の質問の取り下げで上書きされない


def test_the_next_request_drops_only_the_withdrawals_without_reading_the_settled_records(tmp_path, monkeypatch):
    """r14-1: 次の要求は取り下げの目印だけを見て消す。確定した試行の SSOT は読まずに残す。"""
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a0")
    _taken(d, "Q", "a0")
    _asked(d, "Q", "a1")
    assert signals_attempts.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"
    read = []
    real = signals.read_or_empty

    def counted(path: Path) -> dict:
        if path.parent.name == signals_attempts.ANSWER_ATTEMPTS_DIR:
            read.append(path.stem)
        return real(path)

    monkeypatch.setattr(signals, "read_or_empty", counted)
    _asked(d, "Q", "a2")
    assert read == ["a1"]  # 確定した試行（a0）の SSOT は読まない
    assert signals_attempts.attempt_state(d, "Q", "a1") is None and signals_attempts.attempt_state(d, "Q", "a0") == "taken"
    assert not list((d / signals_attempts.ANSWER_WITHDRAWALS_DIR).iterdir())
    read.clear()
    _asked(d, "Q", "a3")
    assert read == []  # 取り下げが無ければ SSOT を 1 件も読まない


def test_a_request_left_after_the_record_is_dropped_by_the_next_withdrawal(tmp_path):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    assert signals_attempts.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"
    _asked(d, "Q", "a1")  # 記録の後に要求を消せずに終わった状態
    assert signals_attempts.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"
    assert not (d / signals.ANSWER_FILE).exists()


def test_a_withdrawal_that_cannot_be_recorded_keeps_the_request_and_is_busy(tmp_path, monkeypatch):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")

    def fail(*args, **kwargs):
        raise OSError("書けない")

    monkeypatch.setattr(signals_attempts, "write_attempt", fail)
    assert signals_attempts.withdraw_answer(d, "Q", "a1", 0.1) == "busy"
    assert signals.read_answer_signal(d)["attempt"] == "a1" and signals_attempts.answer_withdrawn(d, "Q", "a1") is False


def test_a_withdrawal_whose_mark_cannot_be_made_is_busy_and_the_retry_is_cleared_by_the_next_request(tmp_path, monkeypatch):
    """r15-1: 目印を置けなければ取り下げを確定させない。もう一度実行した取り下げの記録は、次の要求で片付く。"""
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    real = signals_attempts._mark_withdrawn

    def fail(*args, **kwargs):
        raise OSError("置けない")

    monkeypatch.setattr(signals_attempts, "_mark_withdrawn", fail)
    assert signals_attempts.withdraw_answer(d, "Q", "a1", 0.1) == "busy"
    assert signals_attempts.attempt_state(d, "Q", "a1") is None and signals.read_answer_signal(d)["attempt"] == "a1"
    monkeypatch.setattr(signals_attempts, "_mark_withdrawn", real)
    assert signals_attempts.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"
    _asked(d, "Q", "a2")
    assert signals_attempts.attempt_state(d, "Q", "a1") is None  # 取り下げの記録は片付けの対象から漏れない


def test_the_wrapper_does_not_enter_a_request_whose_withdrawal_is_recorded(patrol):
    p = patrol()
    _question(p.w.dir, "Q", p.sec.session_id, p.sec.launch)
    _asked(p.w.dir, "Q", "a1")
    assert signals_attempts.withdraw_answer(p.w.dir, "Q", "a1", 0.1) == "withdrawn"
    _asked(p.w.dir, "Q", "a1")  # 記録の後に要求を消せずに終わった状態
    p.look()
    assert len(p.spawn.calls) == 1 and p.sec.child.alive
    assert not (p.w.dir / signals.ANSWER_FILE).exists() and signals.read_answer_result(p.w.dir) is None


def test_the_wrapper_holds_a_request_while_its_record_is_unreadable(patrol):
    p = patrol()
    _question(p.w.dir, "Q", p.sec.session_id, p.sec.launch)
    _asked(p.w.dir, "Q", "a1")
    _broken(p.w.dir, "a1")
    assert signals_attempts.answer_withdrawn(p.w.dir, "Q", "a1") is None
    p.look()
    assert len(p.spawn.calls) == 1 and p.sec.child.alive  # 取り下げ済みかもしれない要求は入力しない
    assert (p.w.dir / signals.ANSWER_FILE).exists() and signals.read_answer_result(p.w.dir) is None
    assert signals_attempts.withdraw_answer(p.w.dir, "Q", "a1", 0.1) == "withdrawn"  # 取り下げは SSOT を書き直して確定する
    assert signals_attempts.answer_withdrawn(p.w.dir, "Q", "a1") is True


def test_the_wrapper_start_drops_a_withdrawn_request_and_keeps_the_records(tmp_path):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    assert signals_attempts.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"
    _asked(d, "Q", "a1")  # 記録の後に要求を消せずに終わった状態
    signals_attempts.forget_withdrawn(d)
    assert not (d / signals.ANSWER_FILE).exists()
    assert signals_attempts.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"  # 再起動の後も同じ結果
    _asked(d, "Q", "a2")
    signals_attempts.forget_withdrawn(d)
    assert (d / signals.ANSWER_FILE).exists()  # 取り下げていない要求は残す


def test_the_next_request_clears_the_withdrawal_records_of_earlier_attempts(tmp_path):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    assert signals_attempts.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"
    _asked(d, "Q", "a0")
    _taken(d, "Q", "a0")  # 取り下げでない記録は残す
    _asked(d, "Q", "a2")  # 次の試行の要求で、前の試行の取り下げは役目を終える
    assert signals_attempts.attempt_state(d, "Q", "a1") is None and signals_attempts.attempt_state(d, "Q", "a0") == "taken"
    assert signals_attempts.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"  # 消した後も同じ結果
    assert signals.read_answer_signal(d)["attempt"] == "a2"


def test_the_wrapper_start_keeps_a_request_whose_record_is_unreadable(tmp_path):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    _broken(d, "a1")
    signals_attempts.forget_withdrawn(d)  # 取り下げていないかもしれない回答を失わない
    assert (d / signals.ANSWER_FILE).exists() and signals_attempts.answer_withdrawn(d, "Q", "a1") is None


def test_the_wrapper_keeps_a_request_of_a_closed_question_while_its_record_is_unreadable(patrol):
    p = patrol()
    _question(p.w.dir, "Q", "前の実行")  # 再起動の前の子の質問（セッションが違い、今の子のものでない）
    _asked(p.w.dir, "Q", "a1")
    _broken(p.w.dir, "a1")
    p.look()
    assert signals.read_answer_signal(p.w.dir)["line"] == "回答"  # 取り下げていないかもしれない回答の本文を残す
    assert signals.read_answer_result(p.w.dir) is None
    assert signals_attempts.withdraw_answer(p.w.dir, "Q", "a1", 0.1) == "withdrawn"


def test_the_old_request_stays_unwithdrawn_when_the_new_request_cannot_be_written(tmp_path, monkeypatch):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    assert signals_attempts.write_answer_result(d, "Q", "failed", "x", "a0")
    real = signals.replace_json

    def fail(path, data):  # 新しい要求を保存する所で止まった状態
        if path.name == signals.ANSWER_FILE:
            raise OSError("書けない")
        real(path, data)

    monkeypatch.setattr(signals, "replace_json", fail)
    with pytest.raises(OSError):
        signals_attempts.write_answer(d, "Q", "新しい回答", 0.1, "a2")
    assert (
        signals.read_answer_signal(d)["attempt"] == "a1" and signals_attempts.answer_withdrawn(d, "Q", "a1") is False
    )  # 前の要求は処理される
    signals_attempts.forget_withdrawn(d)
    assert signals.read_answer_signal(d)["attempt"] == "a1"  # 再起動しても前の要求の本文を失わない
    assert signals.read_answer_result(d)["attempt"] == "a0"  # 新しい要求を確定するまで前の結果を残す
    assert signals_attempts.withdraw_answer(d, "Q", "a0", 0.1) == "settled"


@pytest.mark.parametrize("previous, written", [("a0", "written"), (None, "stale")], ids=["with-attempt", "old-wrapper"])
def test_a_previous_result_that_cannot_be_dropped(tmp_path, monkeypatch, previous, written):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    assert signals_attempts.write_answer_result(d, "Q", "failed", "x", previous)
    real = signals.drop

    def fail(directory, name):
        if name == signals.ANSWER_RESULT_FILE:
            raise OSError("消せない")
        real(directory, name)

    monkeypatch.setattr(signals, "drop", fail)
    assert signals_attempts.write_answer(d, "Q", "回答", 0.1, "a1") == written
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
    assert signals_attempts.answer_withdrawn(d, "Q", "a2") is False
    for _ in range(2):  # 結果の来ない taken を返さない。もう一度実行しても同じ結果
        assert signals_attempts.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"
    assert signals.read_answer_signal(d)["attempt"] == "a2"  # 次の試行の要求は消さない


def test_a_taken_attempt_is_taken_and_an_unreadable_one_without_the_request_is_taken(tmp_path):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    _taken(d, "Q", "a1")
    assert signals_attempts.withdraw_answer(d, "Q", "a1", 0.1) == "taken"  # 結果を待つ
    _broken(d, "a1")
    assert signals_attempts.withdraw_answer(d, "Q", "a1", 0.1) == "taken"  # 確定したか分からないので結果を待たせる


@pytest.mark.parametrize("result", ["failed", "cache-expired", "entered"])
def test_a_settled_attempt_stays_settled_after_the_next_answer_and_a_restart(tmp_path, result):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    _taken(d, "Q", "a1")
    assert signals_attempts.write_answer_result(d, "Q", result, "x", "a1")
    assert signals_attempts.withdraw_answer(d, "Q", "a1", 0.1) == "settled"
    _asked(d, "Q", "a2")
    _taken(d, "Q", "a2")
    assert signals_attempts.write_answer_result(d, "Q", "failed", "y", "a2")  # 前の結果を消すか上書きした後
    signals_attempts.forget_withdrawn(d)  # ラッパーの再起動
    assert signals_attempts.withdraw_answer(d, "Q", "a1", 0.1) == "settled"  # もう一度実行しても同じ結果
    assert signals_attempts.attempt_result(d, "Q", "a1")["result"] == result


def test_a_result_is_not_published_when_its_record_cannot_be_written(tmp_path, monkeypatch):
    d = tmp_path / "w"
    d.mkdir()
    _question(d, "Q")
    _asked(d, "Q", "a1")
    _taken(d, "Q", "a1")

    def fail(*args, **kwargs):
        raise OSError("書けない")

    monkeypatch.setattr(signals_attempts, "write_attempt", fail)
    assert not signals_attempts.write_answer_result(d, "Q", "entered", "", "a1")
    assert signals.read_answer_result(d) is None  # SSOT に無い確定を公開しない


# --- 処理中の回答の見分け（#5151 の r7）---------------------------------------------------------------


def test_the_wrapper_state_reads_only_the_state_and_the_attempt_is_checked_apart(tmp_path, monkeypatch):
    # 状態（`wrapper.json`）の読み取りは試行の記録を読まない。処理中かは `taking` が指す試行の記録で別に確かめる
    from ndf.domains.relay import leave_probe, registry

    resolved = []
    monkeypatch.setattr(leave_probe, "wrapper_directory", lambda wrapper: (resolved.append(wrapper), tmp_path)[1])
    taking = {"tool_use_id": "Q", "attempt": "a1"}
    registry.write_state(tmp_path, {"pid": 7, registry.CHILD_PID: 8, registry.TAKING: taking})
    read = []
    real = signals_attempts.attempt_state
    monkeypatch.setattr(signals_attempts, "attempt_state", lambda *a: (read.append(a[2]), real(*a))[1])
    got = leave_probe.wrapper_state("w")
    assert got[:3] == (7, 8, ("Q", "a1")) and got.child == (7, 8) and read == []
    assert not leave_probe.attempt_taken("w", got)  # 記録がまだ無い（`taken` を書く前）
    signals_attempts.write_attempt(tmp_path, "Q", "a1", "taken")
    assert leave_probe.attempt_taken("w", got)
    signals_attempts.write_attempt(tmp_path, "Q", "a1", "entered")
    assert not leave_probe.attempt_taken("w", got)
    assert resolved == ["w"]  # 保存先は状態を読んだときの 1 回だけ求める
    # 次の実行は `taking` の無い状態を書き直すので、前の実行が取ったまま終わった試行は状態に残らない
    registry.write_state(tmp_path, {"pid": 7, registry.CHILD_PID: None, registry.TAKING: None})
    assert leave_probe.wrapper_state("w").taking is None


def test_replacing_a_file_does_not_follow_a_link_at_a_temporary_name(tmp_path, monkeypatch):
    # 状態の書き込みは、一時の名前を新しく作ってから置き換える。予測できる一時の名前のリンクの先を切り詰めない
    import os

    from ndf.domains.relay import registry

    victim = tmp_path / "利用者のファイル"
    victim.write_text("keep")
    (tmp_path / f".{registry.STATE_FILE}.{os.getpid()}.tmp").symlink_to(victim)
    registry.write_state(tmp_path, {"pid": 7})
    assert victim.read_text() == "keep" and registry.read_state(tmp_path)["pid"] == 7
