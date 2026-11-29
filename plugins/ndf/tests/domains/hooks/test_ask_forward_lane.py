"""質問の guard `ask-forward` の、レーンの会話とレーンでない会話の扱い（#4304）。"""

from __future__ import annotations

import pytest

from ndf.domains.relay import signals

from ._hooks import LAUNCH, call_entry, records, sample

QUESTIONS = [{"question": "どちらで進めるか", "header": "進め方", "options": [], "multiSelect": False}]


@pytest.fixture(autouse=True)
def _not_a_lane(monkeypatch):
    """テストを流す人が計画のレーンでも、レーンでない会話にする（`NDF_ORGANIZER_DIR` は conftest が消す）。"""
    monkeypatch.delenv("NDF_RELAY_PLAN", raising=False)


@pytest.mark.parametrize("under_relay", [True, False], ids=["relay", "outside"])
def test_a_question_without_a_source_passes_outside_a_lane(tmp_path, monkeypatch, under_relay):
    # 退行テスト: レーンでない会話の区分（metadata.source）の無い質問は通し、中継の下なら質問を書く
    relay = tmp_path / "relay"
    relay.mkdir()
    if under_relay:
        signals.set_launch(relay, LAUNCH)
        monkeypatch.setenv("NDF_RELAY_DIR", str(relay))
        monkeypatch.setenv("NDF_RELAY_LAUNCH", LAUNCH)
    payload = sample("claude", "PreToolUse", tmp_path, tool_name="AskUserQuestion", tool_input={"questions": QUESTIONS})

    assert call_entry("claude", "PreToolUse", payload) is None

    assert records()[-1]["notes"]["forwarded"] == (["relay"] if under_relay else [])
    assert signals.question_present(relay) == under_relay
