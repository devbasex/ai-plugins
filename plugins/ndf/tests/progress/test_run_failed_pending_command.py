"""続きを打つ `recover` のコマンド（`run_failed.pending_command`）と、続け方の選択肢のコマンドの今の振る舞い（#5120）。

両者は同じ組み立て（`_recover_cmd`）を通る。組み立ての引数を状態機械の ID・工程・停止の番号に絞る前に、出るコマンドを固定する。
"""

from __future__ import annotations

import pytest

from ndf.contracts import result, review_gaps
from ndf.progress import run_failed

ENTRY = result.ENTRY
TOOL = run_failed.TOOL


def _answered(**over: object) -> dict:
    base = {"stop": 3, "choice": "extend", "value": 5, "by": "takemi", "via": "chat", "answer_id": "a-1", "answer": "上げる"}
    return {**base, **over}


def test_pending_command_carries_every_recorded_value_in_order() -> None:
    got = run_failed.pending_command("m-1", "design", _answered(to="plan"))
    head = [ENTRY, TOOL, "recover", "m-1", "design", "--stop", "3", "--choice", "extend"]
    tail = ["--value=5", "--to=plan", "--answer=上げる", "--by=takemi", "--via=chat", "--answer-id=a-1"]
    assert got == {"argv": [*head, *tail]}


def test_pending_command_drops_missing_and_empty_values_and_has_no_ask() -> None:
    answered = {"stop": "7", "choice": "cancel", "by": "u", "via": "lane", "value": None, "answer": "", "answer_id": None}
    got = run_failed.pending_command("m", "s", answered)
    assert got == {"argv": [ENTRY, TOOL, "recover", "m", "s", "--stop", "7", "--choice", "cancel", "--by=u", "--via=lane"]}
    assert "ask" not in got


def test_pending_command_keeps_dash_leading_values_in_one_argument() -> None:
    got = run_failed.pending_command("m", "s", _answered(answer="--force", value=None, answer_id=None))
    assert "--answer=--force" in got["argv"]


def test_pending_command_quotes_machine_ids_with_spaces_for_the_shell() -> None:
    got = run_failed.pending_command("sprint a;b", "s", _answered(value=None, answer=None, answer_id=None))
    assert run_failed.shell(got).split(" recover ")[1].startswith("'sprint a;b' s --stop 3 --choice extend")


@pytest.mark.parametrize("missing", ["stop", "choice", "by", "via"])
def test_pending_command_requires_the_core_keys(missing: str) -> None:
    answered = _answered()
    del answered[missing]
    with pytest.raises(KeyError):
        run_failed.pending_command("m", "s", answered)


def _stop(earlier: dict) -> run_failed.Stop:
    gaps = [{"kind": review_gaps.GAP_NO_EXTENSION, "name": "extension_rounds>=2", "reason": "使い切った"}]
    return run_failed.Stop("m-1", "review", 4, "design-pr-review", gaps, run_failed.Restart(True), True, True, earlier)


def test_choice_commands_share_the_recover_prefix_and_ask_for_the_answer() -> None:
    out = run_failed.recovery_of(_stop({"plan": ("plan", "review")}))
    head = [ENTRY, TOOL, "recover", "m-1", "review", "--stop", "4", "--choice"]
    commands = [c["command"] for c in out["choices"]]
    assert commands == [
        {"argv": [*head, "extend"], "ask": ["value", "answer", "by", "via", "answer-id"]},
        {"argv": [*head, "reopen", "--to", "plan"], "ask": ["answer", "by", "via", "answer-id"]},
        {"argv": [*head, "cancel"], "ask": ["answer", "by", "via", "answer-id"]},
    ]
