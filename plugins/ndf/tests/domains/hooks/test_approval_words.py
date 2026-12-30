"""人の「承認する」「マージして」の文への案内（#7655）: 会話の文では承認にならないことと、今の設定で承認できる所を届ける。"""

from __future__ import annotations

import json
import subprocess

import pytest
from strategy_fixture import section

from ndf.core import settings
from ndf.domains.hooks import queue_watch, tables
from ndf.domains.hooks.guards import approval_words

from ._hooks import advise_text, boom, call_entry, sample
from .test_transfer import _front

EXAMPLES = tables.load(approval_words.PHRASES)["examples"]
HEAD = "【ndf-approval】"
LIMIT = 300


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.delenv("NDF_RELAY_ROLE", raising=False)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".ndf").mkdir()
    return tmp_path


def _write(repo, phase="production", **over):
    strategy = section("web-trunk")
    strategy["approval"]["via"], strategy["merge"]["actor"] = over.get("via", "gate"), over.get("actor", "ndf")
    (repo / ".ndf" / "project.json").write_text(json.dumps({"version": 1, "phase": phase, "branch_strategy": strategy}), encoding="utf-8")


def _said(cwd, prompt="承認する", session="s1"):
    payload = sample("claude", "UserPromptSubmit", cwd, prompt=prompt, session_id=session)
    text = advise_text(call_entry("claude", "UserPromptSubmit", payload)) or ""
    return "\n".join(line for line in text.splitlines() if line.startswith(HEAD))


@pytest.mark.parametrize("wrap", [str, _front], ids=["端末", "フロント"])
@pytest.mark.parametrize(("text", "shown"), [*((t, True) for t in EXAMPLES["shown"]), *((t, False) for t in EXAMPLES["hidden"])])
def test_表の例の文は_端末でもフロントでも_意思の文にだけ出す(repo, wrap, text, shown):
    assert bool(_said(repo, wrap(text))) is shown


@pytest.mark.parametrize("screen_window", [False, True], ids=["端末", "フロント"])
@pytest.mark.parametrize(
    ("over", "cli", "screen"),
    [
        ({}, "AI が材料を見せて出す質問への回答", "フロントの承認待ちの行"),
        ({"via": "review"}, "GitHub の PR の Approve", "GitHub の PR の Approve"),
        ({"actor": "human"}, "GitHub の PR のマージ", "GitHub の PR のマージ"),
        ({"phase": "initial"}, "設定では承認を待たない", "設定では承認を待たない"),
    ],
    ids=["ゲート", "レビュー", "人のマージ", "承認なし"],
)
def test_会話では承認にならないことと_今の設定で承認できる所が_上限の内で届く(repo, monkeypatch, screen_window, over, cli, screen):
    if screen_window:
        monkeypatch.setenv("NDF_ASK_SCREEN", "1")
    _write(repo, **over)
    text = _said(repo)
    assert f"承認できる所: {screen if screen_window else cli}" in text
    assert "会話の文だけでは承認にならない" in text and "「会話で送れば進む」と案内しない" in text
    assert "Skill approval-settings" in text and len(text) <= LIMIT


def test_レビューで受ける設定では_作成者は承認できないことと代わりの値を_スキーマの説明から届ける(repo, monkeypatch):
    _write(repo, via="review")
    text = _said(repo)
    assert "作成者は自分の PR を承認できない" in text and "merge.actor を human" in text
    monkeypatch.setattr(settings, "choices_of", lambda key: {"review": "説明を替えた"})
    assert "説明を替えた" in _said(repo, session="s2")


def test_同じ会話で同じ文は_1_回だけ出し_設定が変われば出し_別の会話でも出す(repo):
    _write(repo)
    assert _said(repo) and not _said(repo) and not _said(repo, "マージして")
    _write(repo, actor="human")
    assert "GitHub の PR のマージ" in _said(repo)
    assert not _said(repo)
    assert _said(repo, session="s2")


@pytest.mark.parametrize("body", ["{", '{"branch_strategy": {}}', '{"branch_strategy": 1}', '{"phase": "early", "branch_strategy": null}'])
def test_設定を読めなければ_確かめるコマンドを届ける(repo, body):
    (repo / ".ndf" / "project.json").write_text(body, encoding="utf-8")
    assert "`ndf project approval` で確かめる" in _said(repo)


def test_通信もプロセスの起動もせずに届く(repo, monkeypatch):
    """計画（`ndf supervisor`）の動いていない会話でも、設定のファイルだけから届く。"""
    monkeypatch.setattr(subprocess, "Popen", boom)
    assert "AI が材料を見せて出す質問への回答" in _said(repo)


def test_NDF_の知らせ_NDF_が起動した_AI_の会話_NDF_の設定の無いリポジトリでは出ない(repo, monkeypatch):
    assert not _said(repo, _front(queue_watch.WAKE_TEXT.format(result="承認する")))
    for name, value in (("NDF_AI_CHILD", "1"), ("NDF_RELAY_ROLE", "worker"), ("NDF_RELAY_ROLE", "referee")):
        with monkeypatch.context() as env:
            env.setenv(name, value)
            assert not _said(repo)
    (repo / ".ndf").rmdir()
    assert not _said(repo)
