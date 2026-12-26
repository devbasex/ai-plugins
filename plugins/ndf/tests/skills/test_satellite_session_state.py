"""satellite の、コンテナへ送り込む状態読み（assets/session_state.py）のテスト。"""

import importlib.util
import json
import os
import subprocess
from pathlib import Path

import pytest

ASSETS = Path(__file__).parents[2] / "skills" / "satellite" / "assets"
spec = importlib.util.spec_from_file_location("satellite_session_state", ASSETS / "session_state.py")
state = importlib.util.module_from_spec(spec)
spec.loader.exec_module(state)

CWD = "/work/acme_app"
LONG = "済みました。" * 30


def say(kind, text, at="2026-01-02T03:04:05Z"):
    return {"type": kind, "timestamp": at, "message": {"content": [{"type": "text", "text": text}]}}


def conversation(home, name, *rows, mtime):
    path = home / ".claude/projects/-work-acme-app" / f"{name}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    # 最後の行は、書いている途中で切れている
    path.write_text("\n".join(json.dumps(r) for r in rows) + '\n{"type": "assi')
    os.utime(path, (mtime, mtime))


def test_snap_prefers_the_organizer_and_keeps_the_last_report(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    conversation(
        tmp_path,
        "organizer",
        say("user", ".ndf/handoff/organizer-app.md の続きから"),
        say("assistant", LONG + "123456789012"),
        say("assistant", "見ます。"),
        mtime=1,
    )
    conversation(tmp_path, "newer", say("user", "別の相談"), say("assistant", "別の報告" * 50), mtime=2)
    replies = {
        "supervisor": {
            "metrics": {"state": "running"},
            "items": [{"repo": "acme/app", "name": "#7", "result": "stuck"}, {"repo": "acme/app", "name": "#8", "result": "queued"}],
        },
        "ask": {"items": [{"id": "0123456789ab", "question": "消して\nよいか"}]},
    }
    monkeypatch.setattr(state, "ndf", lambda name, *_: replies[name])
    out = state.snap(CWD)
    assert out[:3] == ["計画 running", "Issue app#7 stuck", "質問 01234567 消して よいか"]
    assert out[3].startswith("報告 03:04 済みました。") and "123456789012" not in out[3]
    assert len(out) == 4


def test_snap_says_so_when_ndf_cannot_be_read(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))

    def missing(*_):
        raise FileNotFoundError("ndf")

    monkeypatch.setattr(state, "ndf", missing)
    assert state.snap(CWD) == ["読めない 計画 ndf", "読めない 質問 ndf"]


@pytest.mark.parametrize(
    ("code", "stdout", "stderr", "reason"),
    [
        (1, "", "Traceback\nPlaceError: 保存先が無い\n", "PlaceError: 保存先が無い"),
        (1, '{"status": "stopped", "summary": "止まった", "items": [], "metrics": {}}\n', "起動の知らせ\n", "止まった"),
        (127, "", "", "終了コード 127（出力なし）"),
    ],
)
def test_snap_gives_the_last_line_of_the_failure(tmp_path, monkeypatch, code, stdout, stderr, reason):
    monkeypatch.setenv("HOME", str(tmp_path))
    done = subprocess.CompletedProcess(["ndf"], code, stdout, stderr)
    monkeypatch.setattr(state.subprocess, "run", lambda *_, **__: done)
    assert state.snap(CWD) == [f"読めない 計画 {reason}", f"読めない 質問 {reason}"]


def test_talk_shows_the_end_of_the_newest_conversation(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    tool = {
        "type": "assistant",
        "timestamp": "2026-01-02T03:04:06Z",
        "message": {"content": [{"type": "tool_use", "name": "Bash", "input": {"command": "ls"}}]},
    }
    conversation(tmp_path, "one", say("user", "古い文"), say("user", "見て"), tool, mtime=1)
    assert state.talk(CWD, 2) == ["会話 one.jsonl", "03:04:05 user: 見て", "03:04:06   $ Bash ls"]
