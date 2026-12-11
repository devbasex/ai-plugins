"""write_denied の質問の取り出し（ID・本文・区分）の振る舞い。write_question と同じ取り出しであることを固定する。"""

import json

from ndf.domains.relay import signals, signals_denial


def _denied(tmp_path, payload):
    assert signals_denial.write_denied(tmp_path, "L1", "s1", payload, "理由", 0.1)
    return json.loads((tmp_path / signals_denial.DENIED_FILE).read_text(encoding="utf-8"))


def test_denied_takes_id_questions_and_source_from_the_payload(tmp_path):
    questions = [{"question": "どちら？"}]
    payload = {"tool_use_id": "tu1", "tool_input": {"questions": questions, "metadata": {"source": "gate"}}}
    data = _denied(tmp_path, payload)
    assert data["tool_use_id"] == "tu1"
    assert data["questions"] == questions
    assert data["source"] == "gate"
    assert (data["launch"], data["session_id"], data["reason"]) == ("L1", "s1", "理由")


def test_denied_without_tool_input_has_null_fields(tmp_path):
    data = _denied(tmp_path, {})
    assert data["tool_use_id"] is None
    assert data["questions"] is None
    assert data["source"] is None


def test_denied_ignores_non_dict_tool_input(tmp_path):
    data = _denied(tmp_path, {"tool_use_id": "t", "tool_input": "x"})
    assert data["questions"] is None
    assert data["source"] is None


def test_denied_matches_write_question_extraction(tmp_path):
    payload = {"tool_use_id": "tu2", "tool_input": {"questions": [{"q": 1}], "metadata": {"source": "s"}}}
    qpath = tmp_path / "q.json"
    assert signals.write_question(qpath, "s1", payload, 0.1)
    q = json.loads(qpath.read_text(encoding="utf-8"))
    d = _denied(tmp_path, payload)
    for key in ("tool_use_id", "questions", "source"):
        assert d[key] == q[key]
