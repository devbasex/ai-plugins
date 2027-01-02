"""`ndf run` の AI が直接読んだ Skill の記録（`skill_reads`。#8193）。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pytest

from ndf.adapters import claude, private_rows
from ndf.core import places
from ndf.domains.relay import observe
from ndf.domains.run import account, ai, pulse, skill_files
from ndf.domains.run.outside import ANSWER_SCHEMA

ROOT = skill_files.root()
ANSWER = {"summary": "s", "pr_title": "t", "blocked": None, "unmet": [], "unmet_code": False, "approval_material": None}


def _used(name: str, ago: Optional[timedelta] = None, **given: str) -> dict[str, Any]:
    """Tool の呼び出しの行。`ago` が無ければ、時刻は `_run` の子が呼び出しの間に付ける（前に付けると、呼び出しの開始より古くなる）。"""
    at = None if ago is None else (datetime.now(timezone.utc) - ago).isoformat()
    block = {"type": "tool_use", "id": "1", "name": name, "input": given}
    return {"type": "assistant", "timestamp": at, "message": {"content": [{"type": "text", "text": "読む"}, block]}}


def _run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *rows: dict[str, Any], sub: str = "", own: bool = False) -> list[list[str]]:
    """子の AI が会話の記録に `rows`（`sub` があればサブエージェントの記録）を残した呼び出しの後の、読んだ Skill の記録。"""
    work, config = tmp_path / "work", tmp_path / "config"
    work.mkdir()

    def child(argv: Any, prompt: str, timeout: float, cwd: Path, options: claude.LaunchOptions) -> claude.ClaudeReply:
        talk = observe.transcript_path({"CLAUDE_CONFIG_DIR": str(config)}, cwd.resolve(), argv[argv.index("--session-id") + 1])
        path = talk.with_suffix("") / sub if sub else talk
        path.parent.mkdir(parents=True, exist_ok=True)
        now = datetime.now(timezone.utc).isoformat()
        path.write_text("".join(json.dumps({**row, "timestamp": row["timestamp"] or now}) + "\n" for row in rows), encoding="utf-8")
        return claude.ClaudeReply(True, ANSWER, "{}", 0.0, launched=True)

    monkeypatch.setattr(account, "pick_account", lambda *a, **k: None)
    monkeypatch.setattr(claude, "call_claude", child)
    session = claude.Session("7d3f4a52-0000-4000-8000-000000000001", False) if own else None
    with pulse.watch_step(lambda: None):
        ai.call_ai("q", work, 60, ANSWER_SCHEMA, ai.Launch(None, "Read", env={"CLAUDE_CONFIG_DIR": str(config)}, session=session))
    return [row["skills"] for row in private_rows.whole_rows(places.file_path("skill-reads", work))]


@pytest.mark.parametrize(
    ("tool", "given"),
    [
        ("Read", {"file_path": f"{ROOT}/design/references/security.md"}),
        ("Bash", {"command": f"sed -n 1,40p {ROOT}/design/SKILL.md"}),
        ("Bash", {"command": f'S={ROOT}; for f in a; do cat "$S/design/references/$f.md"; done'}),
        ("Bash", {"command": f"cd {ROOT} && cat design/references/security.md"}),
    ],
    ids=["read", "bash", "variable", "cd"],
)
def test_直接読んだ_Skill_の名前を_会話の記録を消した後も残す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, given: dict[str, str]
) -> None:
    assert _run(tmp_path, monkeypatch, _used(tool, **given)) == [["design"]]
    assert not list((tmp_path / "config").rglob("*.jsonl"))


def test_サブエージェントが読んだ分も_1_回の呼び出しの_1_行にまとめる(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [_used("Read", file_path=f"{ROOT}/{name}/SKILL.md") for name in ("tdd-cycle", "design", "design")]
    assert _run(tmp_path, monkeypatch, *rows, sub="subagents/agent-1.jsonl") == [["design", "tdd-cycle"]]


def test_続ける会話では_この呼び出しより前に読んだ分を数え直さない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = _used("Read", ago=timedelta(hours=1), file_path=f"{ROOT}/design/SKILL.md")
    assert _run(tmp_path, monkeypatch, before, _used("Read", file_path=f"{ROOT}/release/SKILL.md"), own=True) == [["release"]]


def test_指示に挙がっただけ_作業場所の同じ名前の_Skill_一覧しただけは残さない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    asked = {"type": "user", "timestamp": "2999-01-01T00:00:00Z", "message": {"content": f"{ROOT}/design/SKILL.md を読む"}}
    edited = _used("Read", file_path="/work/other/ndf/skills/design/SKILL.md")
    listed = _used("Bash", command=f"ls {ROOT}/design/SKILL.md")
    assert _run(tmp_path, monkeypatch, asked, edited, listed) == []


def test_記録を書けなくても_AI_の回答は返す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(private_rows, "write_row", lambda *_: (_ for _ in ()).throw(OSError("空きが無い")))
    assert _run(tmp_path, monkeypatch, _used("Read", file_path=f"{ROOT}/design/SKILL.md")) == []
    assert "空きが無い" in capsys.readouterr().err
