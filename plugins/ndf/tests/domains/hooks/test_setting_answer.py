"""端末の会話の `AskUserQuestion` で人が選んだ設定の値を記録する guard `setting-answer`（#7665）。

入力は Claude Code 2.1.358 の PostToolUse の実物（`samples/claude/2.1.358/PostToolUse.json`）の形を使い、質問の中身だけを
`ndf ask open` が返したものへ替える。
"""

from __future__ import annotations

import builtins
import io
import json
import os
import socket
import subprocess
from pathlib import Path
from typing import Any, Optional

import pytest
from ask_forms import FOUR, OUTPUT

from ndf.core import places
from ndf.domains.ask import cli as ask_cli
from ndf.domains.ask import setting_choice, store

from ._hooks import SAMPLES, boom, call_entry, read_sample

SAMPLE = SAMPLES / "claude/2.1.358/PostToolUse.json"
KEY = "project.phase"


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Claude Code の端末の会話が開いているリポジトリ。"""
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    (root / "a.py").write_text("one\n", encoding="utf-8")
    monkeypatch.chdir(root)
    monkeypatch.setenv("CLAUDECODE", "1")
    return root


@pytest.fixture
def asked(repo: Path, capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    """AI が `ndf ask open` で出した質問の結果。推奨は「変える」。"""
    given = {
        "source": setting_choice.SOURCE,
        "question": "段階をどうするか",
        "blocked": "設定を書けない",
        "findings": ["使う人が増えた"],
        "evidence": [OUTPUT],
        **FOUR,
        "options": [{"label": n, "changes": f"{n}と承認の動きが決まる"} for n in ("変える", "今のまま")],
        "recommendation": {"option": "変える", "reason": "使われ方に合うため"},
        "setting": {"key": KEY, "writes": [{"option": "変える", "value": "early"}]},
    }
    path = repo.parent / "q.json"
    path.write_text(json.dumps(given, ensure_ascii=False), encoding="utf-8")
    ask_cli.main(["open", "--language", "ja", "--file", str(path)])
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def _answered(repo: Path, asked: dict[str, Any], picked: str) -> dict[str, Any]:
    """返された入力をそのまま渡し、人が `picked` と回答した PostToolUse の入力。"""
    data = read_sample(SAMPLE, repo)
    given = asked["metrics"]["ask_user_question"]
    answers = {given["questions"][0]["question"]: picked}
    data["tool_input"] = {**given, "answers": answers}
    data["tool_response"] = {**data["tool_response"], "questions": given["questions"], "answers": answers}
    return data


def _said(out: Optional[dict[str, Any]]) -> str:
    assert out is not None
    return str(out["hookSpecificOutput"]["additionalContext"])


def _kept(repo: Path, asked: dict[str, Any]) -> dict[str, Any]:
    return store.present_question(places.prepare("ndf-ask", repo), asked["items"][0]["id"])


def _claim(repo: Path, asked: dict[str, Any], value: str) -> Any:
    return setting_choice.claim_choice(repo, KEY, {"value": value}, asked["items"][0]["id"], {"CLAUDECODE": "1"})


def test_the_value_a_human_chose_is_recorded_and_can_be_written(repo: Path, asked: dict[str, Any]) -> None:
    ident = asked["items"][0]["id"]
    assert f"--choice {ident}" in _said(call_entry("claude", "PostToolUse", _answered(repo, asked, "変える（推奨）")))
    kept = _kept(repo, asked)
    assert (kept["state"], kept["answer"]["option"], kept["answer"]["note"]) == ("answered", "変える", None)
    assert kept["delivered_at"] is not None
    with pytest.raises(setting_choice.Refused):
        _claim(repo, asked, "production")
    assert _claim(repo, asked, "early") is not None


def test_an_answer_outside_the_options_is_kept_as_a_note_and_writes_nothing(repo: Path, asked: dict[str, Any]) -> None:
    call_entry("claude", "PostToolUse", _answered(repo, asked, "来週に決める"))
    answer = _kept(repo, asked)["answer"]
    assert (answer["option"], answer["note"]) == (None, "来週に決める")
    with pytest.raises(setting_choice.Refused):
        _claim(repo, asked, "early")


@pytest.mark.parametrize("changed", ["question", "description"])
def test_a_question_the_ai_reworded_is_not_recorded(repo: Path, asked: dict[str, Any], changed: str) -> None:
    """人が読んだ文が残した質問と違えば、選んだ値と書く値が同じとは言えない。"""
    row = asked["metrics"]["ask_user_question"]["questions"][0]
    if changed == "question":
        row["question"] = "進めてよいか"
    else:
        row["options"][0]["description"] = "何も変わらない"
    assert "ndf ask answer" in _said(call_entry("claude", "PostToolUse", _answered(repo, asked, "変える（推奨）")))
    assert _kept(repo, asked)["state"] == "waiting"


@pytest.mark.parametrize("response", [None, "変える", {}, {"answers": []}, {"answers": {"別の質問": "変える（推奨）"}}])
def test_a_response_without_the_human_choice_is_not_recorded(repo: Path, asked: dict[str, Any], response: Any) -> None:
    """AI が入力の `answers` に書いた文は、`tool_response` に無ければ回答にしない。"""
    data = {**_answered(repo, asked, "変える（推奨）"), "tool_response": response}
    assert "ndf ask answer" in _said(call_entry("claude", "PostToolUse", data))
    assert _kept(repo, asked)["state"] == "waiting"


def test_an_input_with_an_answer_written_by_the_ai_is_stopped_before_asking(repo: Path, asked: dict[str, Any]) -> None:
    before = {**_answered(repo, asked, "変える（推奨）"), "hook_event_name": "PreToolUse"}
    del before["tool_response"]
    out = call_entry("claude", "PreToolUse", before)
    assert out is not None and out["hookSpecificOutput"]["permissionDecision"] == "deny"
    before["tool_input"] = asked["metrics"]["ask_user_question"]
    assert call_entry("claude", "PreToolUse", before) is None


@pytest.mark.parametrize("env", [{"NDF_AI_CHILD": "1"}, {"CLAUDE_CODE_ENTRYPOINT": "sdk-cli"}])
def test_an_answer_of_a_run_without_a_human_is_not_recorded(
    repo: Path, asked: dict[str, Any], monkeypatch: pytest.MonkeyPatch, env: dict[str, str]
) -> None:
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    call_entry("claude", "PostToolUse", _answered(repo, asked, "変える（推奨）"))
    assert _kept(repo, asked)["state"] == "waiting"


def test_an_answer_recorded_in_the_human_terminal_stays(repo: Path, asked: dict[str, Any]) -> None:
    folder = places.prepare("ndf-ask", repo)
    store.settle(folder, asked["items"][0]["id"], store.ANSWERED, {"option": "今のまま", "note": None, "by": None})
    call_entry("claude", "PostToolUse", _answered(repo, asked, "変える（推奨）"))
    assert _kept(repo, asked)["answer"]["option"] == "今のまま"


def test_the_guard_calls_no_command_no_network_and_reads_no_repository_files(
    repo: Path, asked: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    """GitHub も AI も、外部コマンドか通信でしか呼べない。リポジトリの中で読むのは `.git` と `.ndf` だけ。"""
    data = _answered(repo, asked, "変える（推奨）")
    touched: list[Path] = []

    def watched(real: Any) -> Any:
        def call(path: Any = ".", *args: Any, **kwargs: Any) -> Any:
            if isinstance(path, (str, os.PathLike)):
                touched.append(Path(os.path.abspath(path)))
            return real(path, *args, **kwargs)

        return call

    for module, name in ((io, "open"), (builtins, "open"), (os, "open"), (os, "listdir"), (os, "scandir")):
        monkeypatch.setattr(module, name, watched(getattr(module, name)))
    for name in ("run", "Popen"):
        monkeypatch.setattr(subprocess, name, boom)
    monkeypatch.setattr(socket, "socket", boom)
    assert "--choice" in _said(call_entry("claude", "PostToolUse", data))
    inside = {path.relative_to(repo).parts[:1] for path in touched if path.is_relative_to(repo)}
    assert touched and inside <= {(".git",), (".ndf",)}
