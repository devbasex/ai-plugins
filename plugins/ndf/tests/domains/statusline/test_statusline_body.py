"""statusline の本体（`statusline.sh`）が、GNU と BSD のどちらの `stat` でも更新の時刻を読む（#7124）。

本体は bash なので同じプロセスでは呼べない。`stat`・`date`・`claude` を偽物に替えて描画する。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from ndf.domains.statusline import settings

# 偽の `stat` が受け付ける引数。もう一方の書き方では失敗する
STAT_ARGS = {"gnu": "-c %Y", "bsd": "-f %m"}


class Statusline:
    def __init__(self, root: Path, stat_args: str):
        self.now = int(time.time())
        self.cache = root / "auth.json"
        self.calls = root / "claude-calls"
        self.transcript = root / "session.jsonl"
        self.bin = root / "bin"
        self.bin.mkdir()
        real_date = shutil.which("date")
        self._command("stat", f'[ "$1 $2" = "{stat_args}" ] || exit 1\nexec "{real_date}" -r "$3" +%s')
        self._command("date", f'[ "$1" = +%s ] && {{ echo {self.now}; exit; }}\nexec "{real_date}" "$@"')
        self.log_in("first@example.com")
        self.env = {
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
            "HOME": str(root),
            "NDF_CONTEXT_DIR": str(root / "context"),
            "NDF_STATUSLINE_AUTH_CACHE": str(self.cache),
        }

    def _command(self, name: str, body: str) -> None:
        path = self.bin / name
        path.write_text(f"#!/bin/bash\n{body}\n", encoding="utf-8")
        path.chmod(0o755)

    def log_in(self, email: str) -> None:
        status = json.dumps({"loggedIn": True, "email": email})
        self._command("claude", f'echo "$*" >> "{self.calls}"\necho \'{status}\'')

    def set_age(self, path: Path, seconds: int) -> None:
        os.utime(path, (self.now - seconds, self.now - seconds))

    def add_idle_subagent(self, label: str, age: int) -> None:
        """最後の行が `tool_use` も `end_turn` も含まない assistant である記録を置く。"""
        record = self.transcript.with_suffix("") / "subagents" / f"agent-{label}.jsonl"
        record.parent.mkdir(parents=True, exist_ok=True)
        message = {"model": "m", "usage": {"input_tokens": 1000}, "content": [{"type": "text", "text": "x"}]}
        record.write_text(json.dumps({"type": "assistant", "message": message}) + "\n", encoding="utf-8")
        record.with_suffix(".meta.json").write_text(json.dumps({"description": label}), encoding="utf-8")
        self.set_age(record, age)

    def render(self) -> str:
        data = {"transcript_path": str(self.transcript), "context_window": {"total_input_tokens": 1000}}
        return subprocess.run(
            ["bash", str(settings.BODY_SOURCE)],
            input=json.dumps(data),
            env=self.env,
            capture_output=True,
            text=True,
            check=True,
        ).stdout

    def claude_calls(self) -> list[str]:
        return self.calls.read_text(encoding="utf-8").splitlines()


@pytest.fixture(params=STAT_ARGS)
def statusline(request, tmp_path) -> Statusline:
    return Statusline(tmp_path, STAT_ARGS[request.param])


def test_auth_status_runs_once_within_60_seconds(statusline):
    first = statusline.render()
    statusline.set_age(statusline.cache, 59)
    second = statusline.render()
    assert "first@example.com" in first
    assert second == first
    assert statusline.claude_calls() == ["auth status"]


def test_auth_status_is_refreshed_after_60_seconds(statusline):
    statusline.render()
    statusline.set_age(statusline.cache, 60)
    statusline.log_in("second@example.com")
    assert "second@example.com" in statusline.render()
    assert statusline.claude_calls() == ["auth status"] * 2
    assert json.loads(statusline.cache.read_text(encoding="utf-8"))["email"] == "second@example.com"


def test_idle_subagent_is_hidden_after_30_seconds(statusline):
    statusline.add_idle_subagent("old", 30)
    statusline.add_idle_subagent("new", 29)
    out = statusline.render()
    assert "new 1k" in out
    assert "old" not in out
