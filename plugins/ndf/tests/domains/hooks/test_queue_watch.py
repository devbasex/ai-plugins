"""計画の見張り（`hooks/queue_watch.py`）: 窓口の会話の Stop で起床の hook が `ndf supervisor --wait` を張る（#6162）。

`--wait` の起動は差し替えの Popen で置き換え、実際には待たない。
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from ndf.domains.hooks import queue_watch, rewake
from ndf.domains.relay import queue_window as window
from ndf.domains.relay import signals

SID = "0f0e0d0c-0b0a-4908-8706-050403020100"
OTHER = "1f0e0d0c-0b0a-4908-8706-050403020100"
LAUNCH = "a" * 32


class FakeWait:
    """差し替えの `ndf supervisor --wait`。`out` が None の間は戻らない（`communicate` が時間切れを上げる）。"""

    def __init__(self, out=None, during=None):
        self.out, self.during, self.argv, self.killed = out, during, None, False

    def __call__(self, argv, cwd):
        self.argv, self.cwd = argv, cwd
        return self

    def communicate(self, timeout=None):
        if self.during:
            self.during()
        if self.out is None:
            raise subprocess.TimeoutExpired(self.argv, timeout)
        return self.out, None

    def poll(self):
        return None if self.out is None and not self.killed else 0

    def kill(self):
        self.killed = True

    def wait(self):
        return 0


def result_of(last: int, woke_by: str = "event") -> str:
    return json.dumps({"tool": "queue", "result": "ok", "summary": "人に問う: #1", "metrics": {"woke_by": woke_by, "last_seq": last}})


@pytest.fixture
def world(tmp_path, monkeypatch):
    relay = tmp_path / "relay"
    relay.mkdir()
    signals.set_launch(relay, LAUNCH, rewake=True, claude_version="2.1.330")
    folder = tmp_path / "queue"
    folder.mkdir()
    monkeypatch.setattr(queue_watch, "queue_folder", lambda: folder)
    monkeypatch.setattr(queue_watch.limits, "seconds", lambda *_: 0)
    return {"relay": relay, "folder": folder}


def stop(world, tasks=(), session=SID, mode="1") -> tuple:
    env = {"NDF_RELAY_REWAKE": mode, "NDF_RELAY_DIR": str(world["relay"]), "NDF_RELAY_LAUNCH": LAUNCH, "NDF_RELAY_SESSION": session}
    path = world["relay"].parent / "transcript.jsonl"
    path.write_text("", encoding="utf-8")
    payload = {"session_id": session, "transcript_path": str(path), "last_assistant_message": "報告した", "background_tasks": list(tasks)}
    err = io.StringIO()
    code = rewake.run(["entry.py", "claude", "Stop", "rewake"], io.StringIO(json.dumps(payload)), err, env)
    return code, err.getvalue()


def use_wait(monkeypatch, fake: FakeWait) -> FakeWait:
    monkeypatch.setattr(queue_watch, "_open_wait", fake)
    return fake


def test_window_conversation_wakes_on_event_with_the_wait_result(world, monkeypatch, tmp_path):
    """待ちを張らずに止まった窓口の会話が、次の事象で起き、`--wait` の結果を受け取る。"""
    window.claim(world["folder"], SID, tmp_path, 4)
    fake = use_wait(monkeypatch, FakeWait(result_of(7)))
    code, err = stop(world)
    assert code == 2
    assert fake.argv[1:] == ["supervisor", "--wait", "--after", "4"]
    assert fake.cwd == str(tmp_path)
    assert "人に問う: #1" in err and '"last_seq": 7' in err


def test_after_continues_from_the_previous_wait(world, monkeypatch, tmp_path):
    """次の見張りは、前に会話へ渡した結果の最後の番号から待つ。同じ会話が `ndf supervisor` をもう一度実行しても戻らない。"""
    window.claim(world["folder"], SID, tmp_path, 4)
    use_wait(monkeypatch, FakeWait(result_of(7)))
    stop(world)
    window.claim(world["folder"], SID, tmp_path, 9)
    fake = use_wait(monkeypatch, FakeWait(result_of(8)))
    assert stop(world)[0] == 2
    assert fake.argv[-1] == "7"
    assert window.read_window(world["folder"])["after"] == 8


def test_wake_keeps_what_was_told_and_hands_only_report_material(world, monkeypatch, tmp_path):
    """伝えたものは窓口の記録に残し、起床の文には判断の使用量・次のコマンド・識別子を載せない（#8003）。"""
    window.claim(world["folder"], SID, tmp_path, 4)
    got = json.loads(result_of(7))
    told = {"running": ["/r#5"], "asks": ["ask|/r#1"]}
    got["metrics"] |= {"told": told, "usd": 0.5, "output_tokens": 10}
    use_wait(monkeypatch, FakeWait(json.dumps({**got, "next": {"argv": ["ndf", "supervisor", "--wait", "--after", "7"]}})))
    code, err = stop(world)
    handed = json.loads(err.splitlines()[1])
    assert code == 2 and "next" not in handed and handed["metrics"] == {"woke_by": "event", "last_seq": 7}
    kept = window.told_at(world["folder"], 7)
    assert {k: kept[k] for k in told} == told and "at" in kept
    assert window.told_at(world["folder"], 6) is None


def test_unreadable_result_does_not_wake_nor_advance(world, monkeypatch, tmp_path):
    window.claim(world["folder"], SID, tmp_path, 4)
    use_wait(monkeypatch, FakeWait("壊れた出力"))
    assert stop(world) == (0, "")
    assert window.read_window(world["folder"])["after"] == 4


# 別のプロセスで窓口の記録の無い会話の Stop を流し、読み込んだ口を出す（argv: 計画の保存先・中継の保存先・transcript）
_FRESH = """
import io, json, sys
from pathlib import Path
from ndf.domains.hooks import queue_watch, rewake
folder, relay, path = sys.argv[1:4]
queue_watch.queue_folder = lambda: Path(folder)
env = {"NDF_RELAY_REWAKE": "1", "NDF_RELAY_DIR": relay, "NDF_RELAY_LAUNCH": "%s", "NDF_RELAY_SESSION": "%s"}
payload = {"session_id": "%s", "transcript_path": path, "background_tasks": []}
code = rewake.run([], io.StringIO(json.dumps(payload)), io.StringIO(), env)
print(json.dumps([code, sorted(m for m in sys.modules if m.split(".")[0] in ("dbos", "sqlalchemy", "githubkit", "httpx"))]))
""" % (LAUNCH, SID, SID)


def test_no_window_skips_wait_github_and_db(world, monkeypatch):
    """窓口の記録の無い会話は、`--wait` を起動せず、GitHub と計画の記録（DBOS）の口を読み込まずに抜ける。"""
    fake = use_wait(monkeypatch, FakeWait(result_of(1)))
    assert stop(world) == (0, "")
    assert fake.argv is None
    path = world["relay"].parent / "transcript.jsonl"
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    argv = [sys.executable, "-c", _FRESH, str(world["folder"]), str(world["relay"]), str(path)]
    out = subprocess.run(argv, capture_output=True, text=True, check=True, env=env).stdout
    assert json.loads(out) == [0, []]


def test_window_moved_to_another_conversation(world, monkeypatch, tmp_path):
    window.claim(world["folder"], SID, tmp_path, 0)
    window.claim(world["folder"], OTHER, tmp_path, 0)
    fake = use_wait(monkeypatch, FakeWait(result_of(1)))
    assert stop(world) == (0, "")
    assert fake.argv is None


def test_leave_releases_only_own_window(world, monkeypatch, tmp_path):
    window.claim(world["folder"], SID, tmp_path, 0)
    assert window.leave_window(world["folder"], OTHER) is False
    assert window.leave_window(world["folder"], SID) is True
    fake = use_wait(monkeypatch, FakeWait(result_of(1)))
    assert stop(world) == (0, "")
    assert fake.argv is None


def test_stopped_plan_closes_the_window_after_telling(world, monkeypatch, tmp_path, capsys):
    """スーパーバイザーが居ないと `--wait` が返したら、知らせを渡し、窓口を外して次の Stop から見張りを付けない。"""
    from ndf.domains.queue import cli, wait

    window.claim(world["folder"], SID, tmp_path, 3)
    gone = wait.Seen({"repos": {}, "events": []}, [], 3, 3, wait.GONE)
    monkeypatch.setattr(cli.wait, "wait_events", lambda *_: gone)
    cli._wait_and_report(world["folder"], 3)
    assert json.loads(capsys.readouterr().out)["metrics"]["woke_by"] == wait.GONE
    assert window.read_window(world["folder"]) is None
    fake = use_wait(monkeypatch, FakeWait(result_of(1)))
    assert stop(world) == (0, "")
    assert fake.argv is None


def _hand_wait(monkeypatch, folder, last):
    """手で打った `ndf supervisor --wait` が、最後の番号 `last` まで読んだ結果を返す。"""
    from ndf.domains.queue import cli, wait

    seen = wait.Seen({"repos": {}, "events": []}, [], 0, last, wait.EVENT)
    monkeypatch.setattr(cli.wait, "wait_events", lambda *_: seen)
    monkeypatch.setattr(cli.wait, "wait_result", lambda *_: {"metrics": {"last_seq": last}})
    cli._wait_and_report(folder, 0)


def test_window_conversation_s_own_wait_moves_the_window_after(world, monkeypatch, tmp_path):
    """窓口の会話が手で打った `--wait` が戻ったら、後で付く見張りはその後から待つ（渡し済みの事象を読み直さない。#6535）。"""
    window.claim(world["folder"], SID, tmp_path, 0)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SID)
    _hand_wait(monkeypatch, world["folder"], 777)
    assert window.read_window(world["folder"])["after"] == 777
    fake = use_wait(monkeypatch, FakeWait(result_of(780)))
    assert stop(world)[0] == 2
    assert fake.argv[1:] == ["supervisor", "--wait", "--after", "777"]


@pytest.mark.parametrize("session", [OTHER, None])
def test_wait_outside_the_window_conversation_keeps_the_window_after(world, monkeypatch, tmp_path, session):
    """窓口でない会話・会話の外で打った `--wait` は、窓口の番号を変えない（#6535）。"""
    window.claim(world["folder"], SID, tmp_path, 4)
    if session is None:
        monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    else:
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", session)
    _hand_wait(monkeypatch, world["folder"], 777)
    assert window.read_window(world["folder"])["after"] == 4


def test_window_after_never_moves_back(world, monkeypatch, tmp_path):
    """窓口の番号は、今より小さい番号の結果（前から待った手の `--wait`・hook の渡し）で戻らない（#6535）。"""
    window.claim(world["folder"], SID, tmp_path, 777)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SID)
    _hand_wait(monkeypatch, world["folder"], 700)
    window.move_after(world["folder"], SID, 500)
    assert window.read_window(world["folder"])["after"] == 777


def test_gone_result_is_still_handed_after_the_window_closed(world, monkeypatch, tmp_path):
    window.claim(world["folder"], SID, tmp_path, 3)
    use_wait(monkeypatch, FakeWait(result_of(3, "gone"), during=lambda: window.close_window(world["folder"], 3, 3)))
    code, err = stop(world)
    assert code == 2 and '"woke_by": "gone"' in err


def test_wake_adds_the_command_line_for_an_event(world, monkeypatch, tmp_path):
    """`--wait` の結果に承認ゲートが出たら、起床の文にオーガナイザーの目録のコマンドを 1 行で添える（#6510）。"""
    window.claim(world["folder"], SID, tmp_path, 4)
    got = json.loads(result_of(5))
    got["items"] = [{"kind": "issue", "name": "#1", "result": "asking", "approval": {"pr": "https://github.com/o/r/pull/2"}}]
    use_wait(monkeypatch, FakeWait(json.dumps(got)))
    code, err = stop(world)
    assert code == 2
    assert err.splitlines()[-1].startswith("【ndf-organizer】承認ゲートが出た: `ndf supervisor --status`")


def test_wake_without_an_event_adds_no_command_line(world, monkeypatch, tmp_path):
    window.claim(world["folder"], SID, tmp_path, 4)
    use_wait(monkeypatch, FakeWait(result_of(5)))
    assert "【ndf-organizer】" not in stop(world)[1]


@pytest.mark.parametrize("name", ["supervisor", "queue"])  # 旧い名前は前のバージョンが張った待ち（#6327）
def test_own_background_wait_prevents_a_second_wait(world, monkeypatch, tmp_path, name):
    window.claim(world["folder"], SID, tmp_path, 0)
    fake = use_wait(monkeypatch, FakeWait(result_of(1)))
    assert stop(world, tasks=[{"type": "shell", "command": f"ndf {name} --wait --after 3"}]) == (0, "")
    assert fake.argv is None


def test_window_moving_during_the_wait_stops_it_without_waking(world, monkeypatch, tmp_path):
    window.claim(world["folder"], SID, tmp_path, 0)
    fake = use_wait(monkeypatch, FakeWait(None, during=lambda: window.claim(world["folder"], OTHER, tmp_path, 0)))
    assert stop(world) == (0, "")
    assert fake.killed


def test_second_watch_in_the_same_conversation_is_not_started(world, monkeypatch, tmp_path):
    window.claim(world["folder"], SID, tmp_path, 0)
    w = queue_watch.watch_of(world["relay"], LAUNCH, SID, [])
    fake = use_wait(monkeypatch, FakeWait(result_of(1)))
    with queue_watch.watching(w) as got:
        assert got
        assert stop(world) == (0, "")
    assert fake.argv is None


def test_claim_from_queue_command(monkeypatch, tmp_path):
    """`ndf supervisor` は打った会話を窓口に書き、会話の外で打ったなら変えない。"""
    from ndf.domains.queue import cli

    monkeypatch.setattr(cli.wait, "first_unread", lambda _folder: 5)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SID)
    monkeypatch.setenv("NDF_RELAY_REWAKE", "1")
    cli._claim_window(tmp_path, Path("/repo"))
    assert window.read_window(tmp_path) | {"at": 0} == {"session": SID, "cwd": "/repo", "after": 5, "at": 0, "watched": True}
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID")
    cli._claim_window(tmp_path, Path("/other"))
    assert window.read_window(tmp_path)["cwd"] == "/repo"


def test_claim_without_the_registration_warns_that_no_watch_attaches(monkeypatch, tmp_path):
    """起床の hook の登録の無い会話（一覧に無いバージョンの子）を窓口にすると、見張りが付かないと返す（#6180）。"""
    from ndf.domains.queue import cli

    monkeypatch.setattr(cli.wait, "first_unread", lambda _folder: 0)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SID)
    monkeypatch.delenv("NDF_RELAY_REWAKE", raising=False)
    assert cli._claim_window(tmp_path, Path("/repo")) == [cli.NO_WATCH]
    monkeypatch.setenv("NDF_RELAY_REWAKE", "1")
    assert cli._claim_window(tmp_path, Path("/repo")) == []
    monkeypatch.setenv("NDF_RELAY_REWAKE", signals.WATCH_ONLY)  # 一覧に無いバージョンの子にも見張りは付く（#6506）
    assert cli._claim_window(tmp_path, Path("/repo")) == []
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID")
    assert cli._claim_window(tmp_path, Path("/repo")) == []


# ---------------------------------------------------------------- 一覧に無いバージョンの子（#6506）


def test_window_conversation_on_an_unlisted_version_wakes_on_event(world, monkeypatch, tmp_path):
    """キャッシュの起床を測っていないバージョンの子（登録が見張りだけ）でも、窓口の会話は計画の事象で起きる。"""
    signals.set_launch(world["relay"], LAUNCH, rewake=False, claude_version="2.1.346")
    window.claim(world["folder"], SID, tmp_path, 4)
    fake = use_wait(monkeypatch, FakeWait(result_of(7)))
    code, err = stop(world, mode=signals.WATCH_ONLY)
    assert code == 2 and fake.argv[1:] == ["supervisor", "--wait", "--after", "4"]
    assert '"last_seq": 7' in err and window.read_window(world["folder"])["after"] == 7
    assert not list(world["relay"].glob(f"{signals.KEEP_PREFIX}*"))  # キャッシュの起床の状態は書かない


@pytest.mark.parametrize("mode", ["", "0"])
def test_child_without_the_registration_gets_no_watch(world, monkeypatch, tmp_path, mode):
    window.claim(world["folder"], SID, tmp_path, 4)
    fake = use_wait(monkeypatch, FakeWait(result_of(7)))
    assert stop(world, mode=mode) == (0, "")
    assert fake.argv is None


def test_status_tells_that_the_window_conversation_has_no_watch(monkeypatch, tmp_path):
    """見張りの付かない窓口の会話であることが `ndf supervisor --status` から分かる（#6506）。"""
    from ndf.domains.queue import cli, status

    monkeypatch.setattr(cli.wait, "first_unread", lambda _folder: 0)
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: None)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SID)
    monkeypatch.delenv("NDF_RELAY_REWAKE", raising=False)
    cli._claim_window(tmp_path, Path("/repo"))
    got = status.state_result("supervisor", tmp_path, None)
    assert got["metrics"]["window"] == {"session": SID, "watched": False}
    assert "計画の見張り" in got["summary"] and SID in got["summary"]
    monkeypatch.setenv("NDF_RELAY_REWAKE", signals.WATCH_ONLY)
    cli._claim_window(tmp_path, Path("/repo"))
    got = status.state_result("supervisor", tmp_path, None)
    assert got["metrics"]["window"] == {"session": SID, "watched": True} and SID not in got["summary"]


def test_take_over_records_whether_the_new_conversation_is_watched(tmp_path):
    window.claim(tmp_path, SID, tmp_path, 3, True)
    assert window.take_over(tmp_path, OTHER, lambda: [SID], False)
    row = {"session": OTHER, "cwd": str(tmp_path), "after": 3, "at": 0, "watched": False, "former": [SID]}
    assert window.read_window(tmp_path) | {"at": 0} == row
