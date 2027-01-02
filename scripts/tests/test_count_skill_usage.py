"""`scripts/count-skill-usage.py` を小さな合成の記録で確かめる（#8114）。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "count-skill-usage.py"
SECRET = "本文の秘密 /home/taro/secret.txt"


def _at(days_ago: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _auto(call: str, skill: str, days_ago: int = 1) -> dict[str, Any]:
    used = {"type": "tool_use", "id": call, "name": "Skill", "input": {"skill": skill, "args": SECRET}}
    blocks = [{"type": "text", "text": SECRET}, used]
    return {"type": "assistant", "uuid": f"u-{call}", "timestamp": _at(days_ago), "message": {"content": blocks}}


def _said(uuid: str, text: str) -> dict[str, Any]:
    return {"type": "user", "uuid": uuid, "timestamp": _at(1), "message": {"content": text}}


def _record(home: Path, name: str, *rows: dict[str, Any]) -> None:
    path = home / "projects" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")


def _count(tmp_path: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "CLAUDE_CONFIG_DIR": str(tmp_path / "claude"), "NDF_USAGE_DAYS": "30"}
    return subprocess.run([sys.executable, str(SCRIPT)], cwd=tmp_path, env=env, capture_output=True, text=True, check=False)


def _unused(tmp_path: Path) -> dict[str, Any]:
    return json.loads((tmp_path / ".ndf/tmp/unused-features.json").read_text(encoding="utf-8"))


@pytest.fixture
def home(tmp_path: Path) -> Path:
    return tmp_path / "claude"


def test_自動と明示の起動を_子のエージェントの記録も含めて数える(tmp_path: Path, home: Path) -> None:
    command = "<command-message>ndf:pr</command-message>\n<command-name>/ndf:pr</command-name>"
    _record(home, "p/a.jsonl", _auto("1", "ndf:pr"), _said("2", command), _auto("3", "other:pr"))
    _record(home, "p/a/subagents/b.jsonl", _auto("4", "ndf:pr"))
    assert "| pr | 3 | 2 | 1 |" in _count(tmp_path).stdout


def test_期間の外と_写された同じ起動と_引用した印は数えない(tmp_path: Path, home: Path) -> None:
    quoted = _said("3", "次の印を説明して: <command-name>/ndf:pr</command-name>")
    _record(home, "p/a.jsonl", _auto("1", "ndf:pr"), _auto("2", "ndf:pr", days_ago=31), quoted)
    _record(home, "p/resumed.jsonl", _auto("1", "ndf:pr"))
    assert "| pr | 1 | 1 | 0 |" in _count(tmp_path).stdout


def test_続けて流すと_使われない機能の数を毎回数え直す(tmp_path: Path, home: Path) -> None:
    _record(home, "p/a.jsonl", _auto("1", "ndf:pr"))
    _count(tmp_path)
    first = _unused(tmp_path)
    _record(home, "p/b.jsonl", _auto("2", "ndf:release"))
    _count(tmp_path)
    second = _unused(tmp_path)
    assert first["unused"] == first["total"] - 1 == second["unused"] + 1
    assert "release" in first["names"] and "release" not in second["names"]


def test_会話の本文とファイルのパスを出さない(tmp_path: Path, home: Path) -> None:
    _record(home, "p/a.jsonl", _auto("1", "ndf:pr"), _auto("2", f"ndf:{SECRET}"))
    done = _count(tmp_path)
    written = (tmp_path / ".ndf/tmp/unused-features.json").read_text(encoding="utf-8")
    assert done.returncode == 0
    assert not any(word in f"{done.stdout}{done.stderr}{written}" for word in ("本文の秘密", "taro", str(tmp_path)))


def test_記録が無ければ落ち_前の回の数を残さない(tmp_path: Path, home: Path) -> None:
    _record(home, "p/a.jsonl", _auto("1", "ndf:pr"))
    _count(tmp_path)
    (home / "projects/p/a.jsonl").unlink()
    assert _count(tmp_path).returncode == 1
    assert not (tmp_path / ".ndf/tmp/unused-features.json").exists()
