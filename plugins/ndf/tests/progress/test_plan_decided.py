"""レーンが自分で決めた質問の記録（`ndf lanes decided`。#4304）。"""

from __future__ import annotations

import json

import pytest

from ndf.contracts import causes
from plan_cli_calls import run_cli, sprint_of_lane, write_plan_file
from plan_decls import decl, doc

# `start` が切り離して起動する `lanes keep` を起動せずに記録する
pytestmark = pytest.mark.usefixtures("detached")


def _start(capsys, tmp_path):
    run_cli(capsys, "start", write_plan_file(tmp_path / "plan.json", doc(decl("a", [[1]]), rules=["develop へ出す"])))


def test_cli_decided_records_the_question_choice_and_reason_of_the_lane(repo, capsys, tmp_path):
    _start(capsys, tmp_path)
    sid = sprint_of_lane(repo, "a", "r1")
    run_cli(capsys, "row", "start", "p6", "a", "r1", "--sprint", sid)
    questions = tmp_path / "q.json"
    questions.write_text(json.dumps([{"question": "名前をどうするか"}]), encoding="utf-8")
    code, out = run_cli(capsys, "decided", sid, "--questions", str(questions), "--choice", "A", "--reason", "推奨")
    assert code == 0 and out["status"] == "ok"
    _, status = run_cli(capsys, "status", "p6")
    assert status["metrics"]["decided"] == [
        {"lane": "a", "row": "r1", "questions": [{"question": "名前をどうするか"}], "choice": "A", "reason": "推奨"}
    ]


def test_cli_decided_refuses_without_a_lane_row_and_shows_what_to_do(repo, capsys, tmp_path):
    _start(capsys, tmp_path)
    questions = tmp_path / "q.json"
    questions.write_text("[]", encoding="utf-8")
    code, out = run_cli(capsys, "decided", "nothing", "--questions", str(questions), "--choice", "A", "--reason", "推奨")
    assert code == causes.exit_code("refused")
    assert "ndf relay denials-reset" in out["cause"]["detail"]
