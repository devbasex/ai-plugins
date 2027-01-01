"""端末の会話の `AskUserQuestion` で人が提案ごとに選んだものを記録する guard `setting-answer`（#7895）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ask_forms import ASKED

from ndf.core import places
from ndf.domains.ask import cli, proposal_ask, store, window

from ._hooks import SAMPLES, call_entry, read_sample

FORM = {
    **ASKED,
    "findings": ["調べた"],
    "evidence": [{"kind": "file", "ref": "a.py:1", "excerpt": "x", "clipped": False, "redacted": False}],
    "recommendation": {"option": "全部後で", "reason": "急ぐものが無い"},
}
ITEMS = [proposal_ask.Item(title, ["根拠: 使われていない"]) for title in ("画面を消す", "検索を足す", "通知をまとめる")]


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Claude Code の端末の会話が開いているリポジトリ。"""
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    monkeypatch.chdir(root)
    monkeypatch.setenv("CLAUDECODE", "1")
    return root


def _asked(repo: Path) -> tuple[str, dict[str, Any]]:
    got = window.of({"CLAUDECODE": "1"}, repo).ask(proposal_ask.with_items(FORM, ITEMS))
    assert got.item is not None
    return got.item["id"], got.metrics["ask_user_question"]


def _answer(repo: Path, given: dict[str, Any], *picked: str) -> None:
    """人が、並んだ質問に順に `picked` と回答した。聞く前の guard も通ることを確かめる。"""
    data = read_sample(SAMPLES / "claude/2.1.358/PostToolUse.json", repo)
    before = {**data, "hook_event_name": "PreToolUse", "tool_input": given}
    del before["tool_response"]
    assert call_entry("claude", "PreToolUse", before) is None
    answers = {row["question"]: said for row, said in zip(given["questions"], picked)}
    call_entry(
        "claude", "PostToolUse", {**data, "tool_input": given, "tool_response": {"questions": given["questions"], "answers": answers}}
    )


def _kept(repo: Path, ident: str) -> dict[str, Any]:
    return store.present_question(places.prepare("ndf-ask", repo), ident)


def _picks(repo: Path, ident: str) -> list[tuple[str, str]]:
    return [(c["choice"], c["reason"]) for c in _kept(repo, ident)["answer"]["choices"]]


def test_one_call_asks_every_proposal_and_keeps_each_choice(repo: Path) -> None:
    ident, given = _asked(repo)
    assert len(given["questions"]) == 3
    _answer(repo, given, "1 作る", "2 後で", "作らない: 使う人がいる")
    assert _picks(repo, ident) == [("作る", None), ("後で", None), ("作らない", "使う人がいる")]


@pytest.mark.parametrize("picked", [("1 作る", "2 後で"), ("1 作る", "2 後で", "考えておく"), ("1 作る", "2 後で", "1 作る")])
def test_a_short_or_unreadable_answer_keeps_the_question_waiting(repo: Path, picked: tuple[str, ...]) -> None:
    ident, given = _asked(repo)
    _answer(repo, given, *picked)
    assert _kept(repo, ident)["state"] == "waiting"


def test_a_question_the_ai_reworded_is_not_recorded(repo: Path) -> None:
    ident, given = _asked(repo)
    given["questions"][0]["question"] = "進めてよいか"
    _answer(repo, given, "1 作る", "2 作る", "3 作る")
    assert _kept(repo, ident)["state"] == "waiting"


def test_a_choose_one_user_is_asked_one_proposal_per_call(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """会話の外の計画が出した質問も、`ndf ask show` が返す入力で 1 件ずつ聞ける。"""
    monkeypatch.setenv("NDF_BEGINNER_STAGE", "grade3")
    monkeypatch.setenv("NDF_FEATURE_BEGINNER_MODE", "1")
    ident = window.put_question(proposal_ask.with_items(FORM, ITEMS), repo, repo)["id"]
    for at in range(3):
        cli.main(["show", ident])
        given = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["metrics"]["ask_user_question"]
        assert len(given["questions"]) == 1
        _answer(repo, given, given["questions"][0]["options"][at]["label"])
    assert [choice for choice, _ in _picks(repo, ident)] == ["作る", "後で", "作らない"]
    assert _kept(repo, ident)["delivered_at"] is None
