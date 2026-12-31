"""リポジトリの分離の案内（#7704・#7727）: 移し始めた会話へ、人の文とコマンドのどちらかで 1 回だけ Skill を示す。"""

from __future__ import annotations

import json
import subprocess

import pytest

from ndf.domains.hooks import organizer, tables
from ndf.domains.hooks.guards import repo_split

from ._hooks import advise_text, bash, call_entry, deny_reason, sample
from .test_transfer import _front

EXAMPLES = tables.load(repo_split.PHRASES)["examples"]
ASK = "決済の機能を別のリポジトリへ切り出して"
CREATE = "gh repo create example/pay --private"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.delenv("NDF_RELAY_ROLE", raising=False)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".ndf").mkdir()
    return tmp_path


def _said(cwd, prompt=ASK, session="s1") -> int:
    payload = sample("claude", "UserPromptSubmit", cwd, prompt=prompt, session_id=session)
    return (advise_text(call_entry("claude", "UserPromptSubmit", payload)) or "").count(repo_split.TEXT)


def _ran(cwd, command=CREATE, session="s1", runtime="claude", **override) -> int:
    payload = {**bash(cwd, command, runtime), "session_id": session, **override}
    out = call_entry(runtime, "PreToolUse", payload)
    assert deny_reason(out) is None
    return (advise_text(out) or "").count(repo_split.TEXT)


def _cases(kind):
    return [(text, times) for name, times in (("shown", 1), ("hidden", 0)) for text in EXAMPLES[kind][name]]


@pytest.mark.parametrize("wrap", [str, _front], ids=["端末", "フロント"])
@pytest.mark.parametrize(("text", "times"), _cases("prompts"))
def test_人の文は_機能を移す頼みにだけ示す(repo, wrap, text, times):
    assert _said(repo, wrap(text)) == times


@pytest.mark.parametrize("runtime", ["claude", "codex"])
@pytest.mark.parametrize(("command", "times"), _cases("commands"))
def test_コマンドは_リポジトリの作成と追加と切り出しにだけ_止めずに示す(repo, runtime, command, times):
    assert _ran(repo, command, runtime=runtime) == times


@pytest.mark.parametrize(("kind", "times"), [("project_create", 1), ("repository_add", 1), ("secret_move", 0)])
def test_先に書いた案のファイルは_作成と追加の案にだけ示す(repo, kind, times):
    (repo / "plan.json").write_text(json.dumps({"changes": [{"kind": kind}]}), encoding="utf-8")
    assert _ran(repo, "nd-settings plan --file plan.json") == times


@pytest.mark.parametrize("first", [_said, _ran], ids=["人の文が先", "コマンドが先"])
def test_同じ会話の_2_回目は_人の文でもコマンドでも出ず_別の会話では出る(repo, first):
    assert first(repo) == 1
    assert (_said(repo), _ran(repo), _ran(repo, "git submodule add https://github.com/example/pay")) == (0, 0, 0)
    assert first(repo, session="s2") == 1


def test_ほかの_guard_が止めた呼び出しでは_1_回を使わない(repo):
    stopped = bash(repo, f'rm -rf "$DIR"; {CREATE}')
    assert deny_reason(call_entry("claude", "PreToolUse", {**stopped, "session_id": "s1"}))
    assert _ran(repo) == 1


@pytest.mark.parametrize(("name", "value"), [("NDF_AI_CHILD", "1"), *(("NDF_RELAY_ROLE", r) for r in ("secretary", "worker", "referee"))])
def test_NDF_が起動した_AI_の会話では出ない(repo, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    assert (_said(repo), _ran(repo)) == (0, 0)


def test_NDF_の設定の無いリポジトリでは出ない(repo):
    (repo / ".ndf").rmdir()
    assert (_said(repo), _ran(repo)) == (0, 0)


def test_Bash_でないツールと_当たらないコマンドでは_設定を調べない(repo, monkeypatch):
    monkeypatch.setattr(organizer, "uses_ndf", lambda *_: pytest.fail("調べた"))
    assert _ran(repo, tool_name="Monitor") == 0
    assert _ran(repo, "ls") == 0


def test_案内は_200_字まで():
    assert len(repo_split.TEXT) <= 200
