"""#2944: `claude -p` の起動へ選んだ値を当てる部品（`--effort`・拒否の判定・子の環境）。

実際の子プロセスは使わない。拒否の判定は実際の出力の形の見本で縛る。
"""

from __future__ import annotations

import copy
import json
import os

import pytest

from ndf.adapters import claude, run_log

# 実測の形（2026-11-27、Claude Code 2.1.332 を `--model no-such-model-xyz` で起動した結果。終了コード 1）。判定に要らない欄の一部は省いた
REFUSED = {
    "type": "result",
    "subtype": "success",
    "is_error": True,
    "api_error_status": 404,
    "api_error_type": "not_found_error",
    "terminal_reason": "api_error",
    "duration_api_ms": 0,
    "num_turns": 1,
    "result": "There's an issue with the selected model (no-such-model-xyz). It may not exist or you may not have access to it.",
    "session_id": "00000000-0000-4000-8000-000000000000",  # 作り物の値（実測の値は残さない）
    "total_cost_usd": 0,
    "usage": {
        "input_tokens": 0,
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": 0,
        "output_tokens": 0,
        "service_tier": "standard",
        "iterations": [],
    },
    "modelUsage": {},
}


def _parsed(payload: dict) -> claude.ClaudeReply:
    return claude.parse_reply(json.dumps(payload))


def test_the_measured_refusal_is_a_model_refusal_that_names_where_to_fix() -> None:
    got = _parsed(REFUSED)
    assert got.failure is claude.Failure.MODEL_REFUSED and "NDF_LAUNCH" in got.error


@pytest.mark.parametrize(
    "change",
    [
        lambda p: p["usage"].pop("output_tokens"),  # 欄の欠けを 0 とみなさない
        lambda p: p["usage"].update(input_tokens=3),
        lambda p: p.pop("modelUsage"),
        lambda p: p.update(modelUsage={"claude-sonnet-5-5": {}}),
        lambda p: p.update(api_error_status=500),
    ],
)
def test_a_refusal_needs_all_four_conditions(change) -> None:
    payload = copy.deepcopy(REFUSED)
    change(payload)
    assert _parsed(payload).failure is None


def test_a_usage_limit_is_not_a_model_refusal() -> None:
    assert _parsed({**REFUSED, "api_error_status": 429}).failure is claude.Failure.USAGE_LIMIT


def test_effort_goes_to_the_arguments_only_when_chosen() -> None:
    call = claude.ClaudeCall("規則", claude.Permission.JUDGE, model="sonnet", effort="high")
    assert claude.claude_args(call)[-4:] == ["--model", "sonnet", "--effort", "high"]
    assert "--effort" not in claude.claude_args(claude.ClaudeCall("規則"))


def test_child_env_drops_names_given_as_none(monkeypatch) -> None:
    monkeypatch.setenv("NDF_TEST_DROP", "1")
    env = run_log.child_process_env({"NDF_TEST_DROP": None, "NDF_TEST_ABSENT": None, "NDF_TEST_SET": "v"})
    assert "NDF_TEST_DROP" not in env and "NDF_TEST_ABSENT" not in env and env["NDF_TEST_SET"] == "v"


def test_overlay_env_restores_the_environment_after_an_error(monkeypatch) -> None:
    monkeypatch.setenv("NDF_TEST_KEEP", "前")
    monkeypatch.delenv("NDF_TEST_NEW", raising=False)
    with pytest.raises(RuntimeError), run_log.overlay_env({"NDF_TEST_KEEP": None, "NDF_TEST_NEW": "後"}):
        assert "NDF_TEST_KEEP" not in os.environ and os.environ["NDF_TEST_NEW"] == "後"
        raise RuntimeError
    assert os.environ["NDF_TEST_KEEP"] == "前" and "NDF_TEST_NEW" not in os.environ
