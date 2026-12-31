"""会話の始めの設定の案内（#7655）: 段階かブランチ戦略が無いリポジトリにだけ、無い設定・今の扱い・使う Skill を 1 回届ける。"""

from __future__ import annotations

import json
import subprocess

import pytest
from strategy_fixture import section

from ndf.domains.hooks import organizer, phase_watch, tables
from ndf.domains.hooks.guards import settings_missing

from ._hooks import advise_text, boom, call_entry, sample

LIMIT = 200


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.delenv("NDF_RELAY_ROLE", raising=False)
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / ".ndf").mkdir()
    # 段階の自動設定の判定は始めない（判定の間に案内を見送る動きは test_phase_setup が確かめる。#7756）
    monkeypatch.setattr(phase_watch, "begin_if_due", lambda *a: None)
    return tmp_path


def _write(repo, project, declined=()):
    (repo / ".ndf" / "project.json").write_text(json.dumps({"version": 1, **project}), encoding="utf-8")
    rows = {i: {"state": "declined", "reason": "使わない", "ndf_version": None} for i in declined}
    (repo / ".ndf" / "upgrades.json").write_text(json.dumps({"version": 1, "items": rows}), encoding="utf-8")


def _start(cwd, source="startup", runtime="claude"):
    return advise_text(call_entry(runtime, "SessionStart", sample(runtime, "SessionStart", cwd, source=source))) or ""


def _lines(text):
    return [line for line in text.splitlines() if line.startswith(settings_missing.HEAD)]


STRATEGY = {"branch_strategy": section("web-trunk")}


@pytest.mark.parametrize("runtime", ["claude", "codex"])
@pytest.mark.parametrize("source", ["startup", "clear"])
@pytest.mark.parametrize(
    ("project", "said", "unsaid"),
    [
        (None, ["phase（段階）", "branch_strategy", "運用中と同じ扱い", "承認で止まる", "使う Skill: ndf-setup"], []),
        (STRATEGY, ["phase（段階）", "運用中と同じ扱い", "使う Skill: ndf-setup"], ["branch_strategy"]),
        ({"phase": "initial"}, ["branch_strategy", "既定のブランチ", "使う Skill: release-settings"], ["phase"]),
    ],
    ids=["両方が無い", "段階だけが無い", "ブランチ戦略だけが無い"],
)
def test_無い設定と今の扱いと使う_Skill_が_上限の内で_1_回届く(repo, runtime, source, project, said, unsaid):
    if project is not None:
        _write(repo, project)
    (line,) = _lines(_start(repo, source, runtime))
    assert all(word in line for word in said) and not any(word in line for word in unsaid)
    assert len(line) <= LIMIT


@pytest.mark.parametrize(
    ("via", "actor", "said"),
    [("review", "ndf", "GitHub の PR の承認で止まる"), ("gate", "human", "人がマージするまで止まる")],
)
def test_段階だけが無いときの今の扱いは_ブランチ戦略の値で決まる(repo, via, actor, said):
    strategy = section("web-trunk")
    strategy["approval"]["via"], strategy["merge"]["actor"] = via, actor
    _write(repo, {"branch_strategy": strategy})
    (line,) = _lines(_start(repo))
    assert said in line and len(line) <= LIMIT


@pytest.mark.parametrize(
    ("project", "declined"),
    [
        ({"phase": "initial", **STRATEGY}, []),
        ({}, ["phase", "branch-strategy"]),
        ({"phase": "early"}, ["branch-strategy"]),
        (STRATEGY, ["phase"]),
    ],
    ids=["設定が済んだ", "両方を行わない", "ブランチ戦略を行わない", "段階を行わない"],
)
def test_設定が済んだか_行わないと記録したリポジトリでは出ない(repo, project, declined):
    _write(repo, project, declined)
    assert _lines(_start(repo)) == []


def test_片方だけを行わないと記録したら_もう片方だけを案内する(repo):
    _write(repo, {}, ["phase"])
    (line,) = _lines(_start(repo))
    assert "branch_strategy" in line and "phase" not in line


@pytest.mark.parametrize("source", ["resume", "compact"])
def test_再開と圧縮の後では出ない(repo, source):
    assert _lines(_start(repo, source)) == []


def test_ndf_の設定の無いリポジトリでは出ない(repo):
    (repo / ".ndf").rmdir()
    assert _lines(_start(repo)) == []


@pytest.mark.parametrize(("name", "value"), [("NDF_AI_CHILD", "1"), *(("NDF_RELAY_ROLE", r) for r in ("worker", "referee", "butler"))])
def test_NDF_が起動した_AI_の会話では出ない(repo, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    assert _lines(_start(repo)) == []


def test_目録に設定の見直しとリリースの行があり_2_行は_300_字を超えない(repo):
    rows = {r["name"]: r for r in organizer.catalog_rows(repo, {})}
    assert rows["settings"]["command"] == "ndf project approval"
    assert rows["release"]["command"].startswith("ndf run --release")
    added = organizer.session_text([rows["settings"], rows["release"]]).removeprefix(organizer.SESSION_HEAD)
    assert len(added) <= 300
    text = _start(repo)
    assert all(line in text for line in added.strip().splitlines())


@pytest.mark.parametrize("event", ["PreToolUse", "PostToolUse"])
def test_案内の_guard_は_ツールの前後では呼ばれず_プロセスの起動も通信もしない(repo, monkeypatch, event):
    """GitHub と AI の呼び出し・リポジトリ全体の読み取り（`git ls-files` など）は、どれもプロセスか通信を通る。"""
    import socket

    guards = {g["name"]: g["events"] for g in tables.guards()}
    assert event not in guards["settings-missing"] + guards["approval-words"]
    monkeypatch.setattr(subprocess, "Popen", boom)
    monkeypatch.setattr(socket.socket, "connect", boom)
    ran = {"tool_name": "Bash", "tool_input": {"command": "ls"}, "tool_response": {"stdout": "承認する", "stderr": ""}}
    assert call_entry("claude", event, sample("claude", event, repo, **ran)) is None
