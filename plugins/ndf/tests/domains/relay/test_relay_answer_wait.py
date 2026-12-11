"""`ndf relay answer` の回答の待ち（`--require-cache`・`--withdraw`・試行の ID のパース）。ラッパーの質問の扱いは test_relay_wrapper_question にある（#5151）。"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest
from ndf import identity
from ndf.contracts import limits
from ndf.domains.relay import cli, registry, signals, signals_attempts, wrapper
from relay_children import open_question

# --- 返送の直前のキャッシュの確かめと試行の ID（#5151 の Task 10） ---

NOW = 1_795_000_000.0


def _record_reply(p, at: float, **usage) -> None:
    """子の会話の記録に、時刻 `at` の応答 1 つ（キャッシュの使用量 `usage`）を書く。"""
    path = p.w._transcript(p.sec)
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.fromtimestamp(at, timezone.utc).isoformat().replace("+00:00", "Z")
    split = {"ephemeral_1h_input_tokens": usage.get("w1h", 0), "ephemeral_5m_input_tokens": usage.get("w5m", 0)}
    use = {
        "input_tokens": 1,
        "output_tokens": 1,
        "cache_read_input_tokens": usage.get("read", 0),
        "cache_creation_input_tokens": sum(split.values()),
        "cache_creation": split,
    }
    msg = {"id": "m1", "model": "claude-opus-5-5", "content": [{"type": "text", "text": "x"}], "usage": use}
    path.write_text(json.dumps({"type": "assistant", "timestamp": stamp, "message": msg}) + "\n", encoding="utf-8")


def _ask(p, attempt: str = "a1", require_cache: bool = True) -> None:
    open_question(p)
    assert signals_attempts.write_answer(p.w.dir, "Q", "回答", 0.1, attempt, require_cache) == "written"
    p.w.wall = wrapper.WallClock(now=lambda: NOW)


def test_write_answer_carries_the_attempt_and_require_cache_and_keeps_only_an_entered_result(tmp_path):
    d = tmp_path / "w"
    d.mkdir()
    payload = {"tool_use_id": "Q", "tool_input": {"questions": []}}
    assert signals.write_question(d / signals.QUESTION_FILE, "s", payload, 0.1)
    assert signals_attempts.write_answer(d, "Q", "回答", 0.1, "a1", True) == "written"
    got = signals.read_answer_signal(d)
    assert (got["attempt"], got["require_cache"]) == ("a1", True)
    assert signals_attempts.write_answer_result(d, "Q", "cache-expired", "失効", "a1")
    assert signals_attempts.write_answer(d, "Q", "回答", 0.1, "a2") == "written"
    assert signals.read_answer_result(d) is None  # cache-expired の後の要求は、前の結果を消して書く
    assert signals.read_answer_signal(d)["require_cache"] is False
    assert signals_attempts.write_answer_result(d, "Q", "entered", "", "a2")
    assert signals_attempts.write_answer(d, "Q", "回答", 0.1, "a3") == "written"
    assert signals.read_answer_result(d)["attempt"] == "a2"  # entered は残す


def test_a_fresh_cache_lets_the_answer_stop_the_child_and_drops_the_request_under_the_lock(patrol):
    p = patrol()
    _record_reply(p, NOW - 100, w1h=300)
    _ask(p)
    assert p.w._stop_for_answer(p.sec, "Q") == "stopped"
    assert not (p.w.dir / signals.ANSWER_FILE).exists()  # 排他の中で消してから止めた
    assert not p.sec.child.alive


def test_a_fresh_cache_resumes_with_the_attempt_carried_to_the_result(patrol):
    p = patrol()
    _record_reply(p, NOW - 100, w1h=300)
    _ask(p, "a7")
    assert p.look().kind == "answer"
    assert len(p.spawn.calls) == 2 and p.spawn.calls[1][0][-1] == "回答"
    assert p.w.section.answering == "Q" and p.w.section.answering_attempt == "a7"


@pytest.mark.parametrize(
    "usage",
    [{"w5m": 300}, {"w1h": 300, "at": NOW - 3600}, {"read": 300}, {}, None],
    ids=["five-minutes", "one-hour-expired", "read-only-no-write", "not-cached", "no-record"],
)
def test_an_expired_or_unknown_cache_keeps_the_child_and_the_question_and_writes_cache_expired(patrol, usage):
    p = patrol()
    if usage is not None:
        _record_reply(p, usage.pop("at", NOW - 100), **usage)
    _ask(p, "a1")
    assert p.look().kind == "answer"
    assert len(p.spawn.calls) == 1 and p.sec.child.alive
    assert signals.question_present(p.w.dir) and not (p.w.dir / signals.ANSWER_FILE).exists()
    got = signals.read_answer_result(p.w.dir)
    assert (got["tool_use_id"], got["result"], got["attempt"]) == ("Q", "cache-expired", "a1")
    assert p.w.section.answering is None


def test_an_answer_without_require_cache_does_not_look_at_the_cache(patrol):
    p = patrol()
    _record_reply(p, NOW - 100, w5m=300)
    _ask(p, require_cache=False)
    assert p.look().kind == "answer"
    assert len(p.spawn.calls) == 2


def test_a_request_held_by_the_lock_is_checked_again_when_it_is_taken_up(patrol, hold_lock):
    p = patrol()
    _record_reply(p, NOW - 100, w1h=300)
    _ask(p)
    fd = hold_lock(p.w.dir / signals.STOP_LOCK)
    try:
        assert p.look().kind == "answer"
    finally:
        os.close(fd)
    assert signals.read_answer_result(p.w.dir) is None and (p.w.dir / signals.ANSWER_FILE).exists()
    _record_reply(p, NOW - 3600, w1h=300)  # 待つ間に失効した
    assert p.look().kind == "answer"
    assert len(p.spawn.calls) == 1 and signals.read_answer_result(p.w.dir)["result"] == "cache-expired"


def test_a_request_withdrawn_after_it_was_read_does_not_stop_the_child(patrol):
    p = patrol()
    _record_reply(p, NOW - 100, w1h=300)
    _ask(p, "a1")
    drawn = []
    p.look(between=lambda: drawn.append(signals_attempts.withdraw_answer(p.w.dir, "Q", "a1", 0.1)))
    assert drawn == ["withdrawn"]
    assert len(p.spawn.calls) == 1 and p.sec.child.alive and signals.read_answer_result(p.w.dir) is None


def test_withdraw_answer_tells_withdrawn_settled_taken_and_busy(tmp_path, hold_lock):
    d = tmp_path / "w"
    d.mkdir()
    payload = {"tool_use_id": "Q", "tool_input": {"questions": []}}
    assert signals.write_question(d / signals.QUESTION_FILE, "s", payload, 0.1)
    assert signals_attempts.write_answer(d, "Q", "回答", 0.1, "a1") == "written"
    assert (
        signals_attempts.withdraw_answer(d, "Q", "other", 0.1) == "withdrawn"
    )  # 取られていない試行は入力されない。別の試行の要求は消さない
    assert (d / signals.ANSWER_FILE).exists()
    fd = hold_lock(d / signals.STOP_LOCK)
    try:
        assert signals_attempts.withdraw_answer(d, "Q", "a1", 0.0) == "busy"
    finally:
        os.close(fd)
    assert signals_attempts.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn" and not (d / signals.ANSWER_FILE).exists()
    assert signals_attempts.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"  # もう一度実行しても取り下げた結果を返す
    assert signals_attempts.write_answer(d, "Q", "回答", 0.1, "a2") == "written"
    assert signals_attempts.withdraw_answer(d, "Q", "a1", 0.1) == "withdrawn"  # 次の試行の要求を書いた後も変わらない
    signals_attempts.write_attempt(d, "Q", "a2", "taken")  # ラッパーが要求を取った後（SSOT に taken を書いてから要求を消す）
    (d / signals.ANSWER_FILE).unlink()
    assert signals_attempts.withdraw_answer(d, "Q", "a2", 0.1) == "taken"
    assert signals_attempts.write_answer_result(d, "Q", "failed", "x", "a2")
    assert signals_attempts.withdraw_answer(d, "Q", "a2", 0.1) == "settled"


def test_the_wrapper_state_names_the_answer_features(patrol):
    p = patrol()
    assert registry.read_state(p.w.dir)["answer_features"] == ["attempt", "require_cache", "withdraw"]


@pytest.fixture
def asked_wrapper(monkeypatch, hold_lock):
    """動いているラッパー `lane-1`（錠を持つ）と、そこで開いている質問 Q。"""
    monkeypatch.delenv("NDF_RELAY_PLAN", raising=False)
    monkeypatch.delenv("NDF_ORGANIZER_DIR", raising=False)
    d = registry.wrapper_dir(identity.load().state_dir, "lane-1")
    fd = hold_lock(d / registry.LOCK_FILE)
    payload = {"tool_use_id": "Q", "tool_input": {"questions": [{"question": "Q"}]}}
    assert signals.write_question(d / signals.QUESTION_FILE, "s", payload, 0.1)
    yield d
    os.close(fd)


ASK = ["answer", "lane-1", "--tool-use-id", "Q", "--line", "回答: 青"]


def _wrapper_state(d: Path, **extra) -> None:
    registry.write_state(d, {"name": "lane-1", **extra})


def _wrapper_replies(monkeypatch, d: Path, result: str) -> None:
    """要求を見た最初の待ちで、ラッパーの代わりに同じ試行の結果を書く。"""

    def reply(seconds):
        got = signals.read_answer_signal(d)
        assert signals_attempts.write_answer_result(d, "Q", result, "d", got["attempt"])

    monkeypatch.setattr(cli.time, "sleep", reply)


def _no_wait(monkeypatch) -> None:
    monkeypatch.setattr(limits, "value", lambda name, key, real=limits.value: 0.0 if key == "answer_seconds" else real(name, key))


@pytest.mark.parametrize(
    "state",
    [None, {}, {"answer_features": ["attempt"]}, {"answer_features": "require_cache"}],
    ids=["no-state", "no-features", "old", "bad-shape"],
)
def test_require_cache_to_a_wrapper_without_the_feature_is_unsupported_and_writes_nothing(asked_wrapper, capsys, last_result, state):
    if state is not None:
        _wrapper_state(asked_wrapper, **state)
    assert cli.main([*ASK, "--require-cache"]) != 0
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "unsupported"
    assert not (asked_wrapper / signals.ANSWER_FILE).exists()


def test_require_cache_to_a_broken_state_file_is_unsupported(asked_wrapper, capsys, last_result):
    (asked_wrapper / registry.STATE_FILE).write_text("{", encoding="utf-8")
    assert cli.main([*ASK, "--require-cache"]) != 0
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "unsupported"
    assert not (asked_wrapper / signals.ANSWER_FILE).exists()


def test_require_cache_is_written_into_the_request_and_cache_expired_is_returned(asked_wrapper, monkeypatch, capsys, last_result):
    _wrapper_state(asked_wrapper, answer_features=["attempt", "require_cache", "withdraw"])
    seen = []
    real = signals_attempts.write_answer

    def spy(*args):
        seen.append(args[4:])
        return real(*args)

    monkeypatch.setattr(cli.signals_attempts, "write_answer", spy)
    _wrapper_replies(monkeypatch, asked_wrapper, "cache-expired")
    assert cli.main([*ASK, "--require-cache"]) != 0
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "cache_expired"
    assert len(seen) == 1 and len(seen[0][0]) == 32 and seen[0][1] is True


def test_a_plain_answer_right_after_cache_expired_waits_for_its_own_attempt(asked_wrapper, monkeypatch, capsys, last_result):
    assert signals_attempts.write_answer_result(asked_wrapper, "Q", "cache-expired", "前の試行", "old")
    _wrapper_replies(monkeypatch, asked_wrapper, "entered")
    assert cli.main(ASK) == 0
    assert last_result(capsys.readouterr().out)["status"] == "ok"


def test_a_result_of_another_attempt_is_not_read_as_this_result(asked_wrapper, monkeypatch, capsys, last_result):
    _no_wait(monkeypatch)
    real = signals_attempts.write_answer

    def write_then_foreign(*args):
        got = real(*args)
        assert signals_attempts.write_answer_result(asked_wrapper, "Q", "entered", "", "someone-else")
        return got

    monkeypatch.setattr(cli.signals_attempts, "write_answer", write_then_foreign)
    assert cli.main(ASK) != 0
    out = last_result(capsys.readouterr().out)
    assert out["cause"]["kind"] == "pending" and len(out["cause"]["instance"]) == 32


@pytest.mark.parametrize("features", [list(signals_attempts.ANSWER_FEATURES), None], ids=["new", "old"])
def test_withdraw_removes_a_pending_request_only_on_a_wrapper_that_supports_it(asked_wrapper, monkeypatch, capsys, last_result, features):
    if features is not None:
        _wrapper_state(asked_wrapper, answer_features=features)
    _no_wait(monkeypatch)
    assert cli.main(ASK) != 0
    drawn = ["answer", "lane-1", "--tool-use-id", "Q", "--withdraw", last_result(capsys.readouterr().out)["cause"]["instance"]]
    for _ in range(2):  # もう一度実行しても同じ結果を返す
        out = last_result((cli.main(drawn), capsys.readouterr().out)[1])
        assert out["metrics"] == {"withdraw": "withdrawn"} if features else out["cause"]["kind"] == "unsupported"
    assert (asked_wrapper / signals.ANSWER_FILE).exists() is (features is None)  # 古いラッパーの要求は消さない


def test_cache_expired_does_not_drop_a_request_of_the_next_attempt(patrol):
    # 失効の結果の記録と要求の削除は排他の中で済むので、排他を放した後に書かれた次の試行の要求は残る
    p = patrol()
    _record_reply(p, NOW - 3600, w1h=300)
    _ask(p, "a1")
    real = p.w._stop_for_answer

    def then_next(sec, tool_use_id):
        got = real(sec, tool_use_id)
        assert signals_attempts.write_answer(p.w.dir, "Q", "回答", 0.1, "a2") == "written"
        return got

    p.w._stop_for_answer = then_next
    assert p.look().kind == "answer"
    assert signals.read_answer_signal(p.w.dir)["attempt"] == "a2"


def test_a_closed_question_drops_only_the_request_of_the_same_attempt(patrol):
    p = patrol()
    _ask(p, "a1", require_cache=False)
    p.sec.answer = signals.read_answer_signal(p.w.dir)
    assert signals_attempts.write_answer(p.w.dir, "Q", "回答", 0.1, "a2") == "written"
    assert p.w._stop_for_answer(p.sec, "Q") == "withdrawn"  # 読んだ試行の要求は別の試行へ替わった
    assert signals.read_answer_signal(p.w.dir)["attempt"] == "a2"
    p.w._answer_failed("Q", "閉じた", "a1")
    assert signals.read_answer_signal(p.w.dir)["attempt"] == "a2" and signals.read_answer_result(p.w.dir) is None


def test_an_answer_that_could_not_take_the_lock_is_transient_without_an_attempt(asked_wrapper, monkeypatch, capsys, last_result):
    monkeypatch.setattr(cli.signals_attempts, "write_answer", lambda *args: "busy")
    assert cli.main(ASK) != 0
    out = last_result(capsys.readouterr().out)
    assert out["cause"]["kind"] == "transient" and not out["cause"].get("instance")


@pytest.mark.parametrize("features, kind", [(None, "ok"), (list(signals_attempts.ANSWER_FEATURES), "pending")], ids=["old", "new"])
def test_a_result_without_an_attempt_is_read_only_from_an_old_wrapper(asked_wrapper, monkeypatch, capsys, last_result, features, kind):
    # 試行の ID に対応しない旧いラッパー（answer_features が無い）は、結果に試行の ID を書かない
    if features is not None:
        _wrapper_state(asked_wrapper, answer_features=features)
    _no_wait(monkeypatch)
    real = signals_attempts.write_answer

    def write_then_bare(*args):
        got = real(*args)
        assert signals_attempts.write_answer_result(asked_wrapper, "Q", "entered", "", None)
        return got

    monkeypatch.setattr(cli.signals_attempts, "write_answer", write_then_bare)
    cli.main(ASK)
    out = last_result(capsys.readouterr().out)
    assert (out["status"] if kind == "ok" else out["cause"]["kind"]) == kind


@pytest.mark.parametrize("previous", ["a0", None], ids=["with-attempt", "without-attempt"])
def test_an_old_wrapper_result_is_read_after_a_previous_result_could_not_be_dropped(
    asked_wrapper, monkeypatch, capsys, last_result, previous
):
    # 試行の ID に対応しない旧いラッパー（answer_features が無い）は、今回の結果も試行の ID 無しで書く
    assert signals_attempts.write_answer_result(asked_wrapper, "Q", "failed", "前", previous)
    real = signals.drop

    def fail(directory, name):
        if name == signals.ANSWER_RESULT_FILE:
            raise OSError("消せない")
        real(directory, name)

    monkeypatch.setattr(signals, "drop", fail)
    _wrapper_replies_bare(monkeypatch, asked_wrapper, "entered")
    assert (cli.main(ASK) == 0) is (previous is not None)
    out = last_result(capsys.readouterr().out)
    if previous is not None:  # 前の結果は試行の ID が違うので読まず、旧いラッパーが書いた今回の結果を読む
        assert out["status"] == "ok"
    else:  # 前の結果と今回の結果を見分けられないので、要求を書かずにやり直しを求める
        assert out["cause"]["kind"] == "transient" and signals.read_answer_signal(asked_wrapper) is None


def _wrapper_replies_bare(monkeypatch, d: Path, result: str) -> None:
    """要求を見た最初の待ちで、旧いラッパーの代わりに試行の ID の無い結果を書く。"""

    def reply(seconds):
        assert signals.read_answer_signal(d) is not None
        assert signals_attempts.write_answer_result(d, "Q", result, "d", None)

    monkeypatch.setattr(cli.time, "sleep", reply)
