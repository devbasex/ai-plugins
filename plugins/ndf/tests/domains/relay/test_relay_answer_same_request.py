"""`answer.json` が「同じ質問・同じ試行の要求」かの比べ方（I-003 の前に今の振る舞いを固定する）。

ラッパーの `_request_kept`・`_settle_locked` と `signals_attempts.withdraw_answer` は、どれも `answer.json` の `tool_use_id` と
`attempt` を、手元の質問の ID と試行の ID に比べる。試行の ID が無い要求（古い CLI が書いた要求）は `attempt` を None と読む。
3 か所で一致の判定が同じであることを、同じ組み合わせの表で確かめる。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.relay import signals, signals_attempts

_MISSING = object()

# (answer.json の tool_use_id, answer.json の attempt, 手元の質問の ID, 手元の試行の ID, 同じ要求か)
# attempt が _MISSING なら answer.json に attempt のキーを書かない
CASES = [
    pytest.param("Q", "a1", "Q", "a1", True, id="same"),
    pytest.param("Q", "a2", "Q", "a1", False, id="other-attempt"),
    pytest.param("R", "a1", "Q", "a1", False, id="other-question"),
    pytest.param("Q", _MISSING, "Q", "a1", False, id="request-without-attempt"),
    pytest.param("Q", None, "Q", "a1", False, id="request-with-null-attempt"),
    pytest.param("Q", 1, "Q", "1", False, id="non-string-attempt"),
]
# 手元の試行の ID が None の比べ方（ラッパーが古い CLI の要求を読んだ場合）。取り下げは試行の ID を必ず持つので含めない
LEGACY = [
    pytest.param("Q", _MISSING, "Q", None, True, id="legacy-both-without-attempt"),
    pytest.param("Q", None, "Q", None, True, id="legacy-null-attempt"),
    pytest.param("Q", "a1", "Q", None, False, id="legacy-against-attempted-request"),
    pytest.param("R", _MISSING, "Q", None, False, id="legacy-other-question"),
]


def _request(d: Path, qid: str, attempt: Any) -> dict[str, Any]:
    """`answer.json` を直に書く（write_answer は試行の ID を文字列に限るので、欠けた・型の違う要求を作れない）。"""
    body: dict[str, Any] = {"tool_use_id": qid, "line": "回答", "at": "2026-12-11T00:00:00Z"}
    if attempt is not _MISSING:
        body["attempt"] = attempt
    signals.replace_json(d / signals.ANSWER_FILE, body)
    got = signals.read_answer_signal(d)
    assert got is not None
    return got


def _asked(qid: str, attempt: Optional[str]) -> dict[str, Any]:
    asked: dict[str, Any] = {"tool_use_id": qid, "line": "回答"}
    if attempt is not None:
        asked["attempt"] = attempt
    return asked


@pytest.mark.parametrize("file_qid, file_attempt, qid, attempt, same", CASES + LEGACY)
def test_request_kept_compares_the_question_and_the_attempt(patrol, file_qid, file_attempt, qid, attempt, same):
    p = patrol()
    before = _request(p.w.dir, file_qid, file_attempt)
    assert p.w._request_kept(_asked(qid, attempt)) == ("kept" if same else "withdrawn")
    assert signals.read_answer_signal(p.w.dir) == before  # 取り下げの記録が無ければ、一致してもしなくても要求は残る


def test_request_kept_is_withdrawn_without_a_request(patrol):
    p = patrol()
    assert p.w._request_kept(_asked("Q", "a1")) == "withdrawn"
    assert p.w._request_kept(_asked("Q", None)) == "withdrawn"


@pytest.mark.parametrize("file_qid, file_attempt, qid, attempt, same", CASES + LEGACY)
def test_settle_locked_drops_and_settles_only_the_same_request(patrol, file_qid, file_attempt, qid, attempt, same):
    p = patrol()
    before = _request(p.w.dir, file_qid, file_attempt)
    p.w._settle_locked(qid, "failed", "閉じた", attempt)
    if same:
        assert not (p.w.dir / signals.ANSWER_FILE).exists()
        result = signals.read_answer_result(p.w.dir)
        assert result is not None
        assert (result["tool_use_id"], result["result"], result["attempt"]) == (qid, "failed", attempt)
        if attempt is not None:  # 試行の ID が無い要求は SSOT を書かない
            assert signals_attempts.attempt_state(p.w.dir, qid, attempt) == "failed"
        else:
            assert not (p.w.dir / signals_attempts.ANSWER_ATTEMPTS_DIR).exists() or not list(
                (p.w.dir / signals_attempts.ANSWER_ATTEMPTS_DIR).iterdir()
            )
    else:
        assert signals.read_answer_signal(p.w.dir) == before
        assert signals.read_answer_result(p.w.dir) is None
        if attempt is not None:
            assert signals_attempts.attempt_state(p.w.dir, qid, attempt) is None


def test_settle_locked_does_nothing_without_a_request(patrol):
    p = patrol()
    p.w._settle_locked("Q", "failed", "閉じた", "a1")
    assert signals.read_answer_result(p.w.dir) is None and signals_attempts.attempt_state(p.w.dir, "Q", "a1") is None


@pytest.mark.parametrize("file_qid, file_attempt, qid, attempt, same", CASES)
def test_withdraw_answer_drops_only_the_same_request(tmp_path, file_qid, file_attempt, qid, attempt, same):
    d = tmp_path / "w"
    d.mkdir()
    before = _request(d, file_qid, file_attempt)
    assert signals_attempts.withdraw_answer(d, qid, attempt, 0.1) == "withdrawn"
    if same:  # 同じ要求は取り下げを SSOT に記録してから消す
        assert not (d / signals.ANSWER_FILE).exists()
        assert signals_attempts.attempt_state(d, qid, attempt) == "withdrawn"
    else:  # SSOT が無く同じ要求も無い試行は、記録せずに withdrawn を返し、別の要求を消さない
        assert signals.read_answer_signal(d) == before
        assert signals_attempts.attempt_state(d, qid, attempt) is None


@pytest.mark.parametrize("file_qid, file_attempt, qid, attempt, same", CASES)
def test_withdraw_answer_with_an_unreadable_record_depends_on_the_same_request(tmp_path, file_qid, file_attempt, qid, attempt, same):
    # SSOT が読めないとき、同じ要求が残っていれば書き直して取り下げ、残っていなければ確定したか分からないので taken
    d = tmp_path / "w"
    d.mkdir()
    before = _request(d, file_qid, file_attempt)
    path = d / signals_attempts.ANSWER_ATTEMPTS_DIR / f"{attempt}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text("{", encoding="utf-8")
    got = signals_attempts.withdraw_answer(d, qid, attempt, 0.1)
    if same:
        assert got == "withdrawn" and not (d / signals.ANSWER_FILE).exists()
        assert signals_attempts.attempt_state(d, qid, attempt) == "withdrawn"
    else:
        assert got == "taken" and signals.read_answer_signal(d) == before
