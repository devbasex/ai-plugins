"""別のセッションへの引き継ぎの案内（#7600）: 頼みの文にだけ Skill を 1 行で示し、手順の SSOT が目録・Skill・引継ぎ文書から指される。"""

from __future__ import annotations

import subprocess

import pytest

from ndf.domains.hooks import organizer, queue_watch, tables
from ndf.domains.hooks.guards import transfer
from ndf.domains.relay import keep_cache

from ._hooks import advise_text, call_entry, sample

EXAMPLES = tables.load(transfer.PHRASES)["examples"]
ASK = "別のセッションへ引き継いで"
# フロントの文が届いた UserPromptSubmit の `prompt`（Claude Code 2.1.358 の使い捨ての会話で採った形。文は作り物に置き換えた。
# フロントの hook は届いた文を加工せずに標準エラーへ書いて終了コード 2 で終わり、command の値は hook の事象で変わる）
FRONT = (
    "<task-notification>\n<summary>Stop hook feedback</summary>\n</task-notification>\n<system-reminder>\n"
    'Stop hook blocking error from command "{command}": {text}\n\n</system-reminder>'
)
TASK_DONE = (
    "<task-notification>\n<task-id>b000</task-id>\n<status>completed</status>\n"
    '<summary>Background command "{text}" completed (exit code 0)</summary>\n</task-notification>'
)


def _front(text: str, command: str = "Stop") -> str:
    return FRONT.format(command=command, text=text)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """NDF の設定を持つリポジトリ。会話の役は無い。"""
    monkeypatch.delenv("NDF_RELAY_ROLE", raising=False)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".ndf").mkdir()
    return tmp_path


def _shown(cwd, prompt: str) -> int:
    """この入力で、会話へ入った案内の数。"""
    return (advise_text(call_entry("claude", "UserPromptSubmit", sample("claude", "UserPromptSubmit", cwd, prompt=prompt))) or "").count(
        transfer.TEXT
    )


@pytest.mark.parametrize("wrap", [str, _front], ids=["端末", "フロント"])
@pytest.mark.parametrize(("text", "times"), [*((t, 1) for t in EXAMPLES["shown"]), *((t, 0) for t in EXAMPLES["hidden"])])
def test_表の例の文は_端末でもフロントでも_頼みにだけ_1_回示す(repo, wrap, text, times) -> None:
    assert _shown(repo, wrap(text)) == times


@pytest.mark.parametrize(
    "prompt",
    [
        f"お疲れさまです。\n{ASK}。新しいセッションを作って続けて！",
        _front(f"1 行目\n{ASK}\n3 行目", "SessionStart:startup"),
        f"{_front(ASK)}\n{_front(ASK)}",
    ],
    ids=["端末の複数の文", "フロントの複数行", "フロントの文が 2 つ"],
)
def test_頼みがほかの文と一緒に届いても_1_つの入力に_1_回だけ示す(repo, prompt) -> None:
    assert _shown(repo, prompt) == 1


def test_渡す先と動きが別の文にあれば示さない(repo) -> None:
    assert _shown(repo, "新しいセッションを開いた。この作業を続けて") == 0


@pytest.mark.parametrize(
    "prompt",
    [
        _front(queue_watch.WAKE_TEXT.format(result='{"title": "別のセッションへ引き継ぐ"}\n' + ASK)),
        queue_watch.WAKE_TEXT.format(result=ASK),
        _front(keep_cache.WAKE_TEXT.format(k=1, n_max=3)),
        TASK_DONE.format(text=ASK),
    ],
    ids=["計画の知らせ", "端末に入った計画の知らせ", "起床の知らせ", "裏の作業の知らせ"],
)
def test_NDF_の知らせと裏の作業の知らせでは示さない(repo, prompt) -> None:
    assert _shown(repo, prompt) == 0


@pytest.mark.parametrize(("name", "value"), [("NDF_AI_CHILD", "1"), ("NDF_RELAY_ROLE", "worker"), ("NDF_RELAY_ROLE", "referee")])
def test_NDF_が起動した_AI_の会話では示さない(repo, monkeypatch, name, value) -> None:
    monkeypatch.setenv(name, value)
    assert _shown(repo, ASK) == 0


def test_NDF_の設定を持たないリポジトリでは示さない(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("NDF_RELAY_ROLE", raising=False)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    assert _shown(tmp_path, ASK) == 0


@pytest.mark.parametrize("screen", [False, True], ids=["端末", "フロント"])
def test_目録の引き継ぎの行は_どちらの窓口でもセッションの始めに出る(repo, monkeypatch, screen) -> None:
    if screen:
        monkeypatch.setenv("NDF_ASK_SCREEN", "1")
    row = organizer.catalog()["commands"]["transfer"]
    text = advise_text(call_entry("claude", "SessionStart", sample("claude", "SessionStart", repo, source="startup")))
    assert f"- {row['when']}: `/ndf:{transfer.SKILL}`" in text


@pytest.mark.parametrize(
    "path",
    [
        "session-transfer/SKILL.md",
        "restart/SKILL.md",
        "development-workflow/references/handoff.md",
        "development-workflow/organizer-commands.json",
    ],
)
def test_手順の_SSOT_が_Skill_と目録と引継ぎ文書から指されている(path) -> None:
    skills = tables.PLUGIN_ROOT / "skills"
    assert (skills / "development-workflow/references/session-transfer.md").is_file()
    assert "session-transfer.md" in (skills / path).read_text(encoding="utf-8")
