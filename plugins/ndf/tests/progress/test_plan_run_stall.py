"""止まりの知らせの中身（#4036 の受け入れ条件 4）。判定の材料は値で渡し、時刻はテストが決める。"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import psutil
import pytest

from ndf.domains.relay import observe, procinfo
from ndf.progress import lane, plan, store
from ndf.progress.lane import launch, liveness
from ndf.progress.lane.types import LaneRow
from ndf.progress.plan import run, run_decide
from plan_decls import REPO
from proc_fakes import fake_mac
from plan_decls import decl as _decl
from plan_decls import doc as _doc
from ndf.progress.plan.run_decide import LANE_STALLED, RunState, Stall

ALIVE = {"name": "w-a", "running": True, "state": "running", "reason": None}
GONE = {"name": "w-b", "running": False, "state": "stopped", "reason": None}
IDLE_WAIT = {"tool": "progress", "status": "ok", "summary": "次に流すのは工程 実装"}
ROWS = {"a": [LaneRow("r1", {}, "running", sprint_id="s1")], "b": [LaneRow("r1", {}, "running", sprint_id="s2")]}
MOVED = {"a": "2026-11-23T00:00:00+00:00", "b": "2026-11-23T00:01:00+00:00"}


def _found(activity):
    return liveness.Probes(
        wrapper_name=lambda name: f"w-{name}",
        wrappers=lambda: {"w-a": ALIVE, "w-b": GONE},
        sprint=lambda _sid: IDLE_WAIT,
        activity=lambda name: activity if name == "a" else None,
    )


def test_an_idle_conductor_stall_carries_its_moved_time_and_no_background():
    quiet = liveness.Activity(turn_done=True, moved=1000.0, background=0)
    got = run._judge(ROWS, run_decide.RUNNING, _found(quiet), MOVED)
    by_lane = {s[0]: s for s in got.stalls}
    assert by_lane["a"][1].endswith(liveness.IDLE_CONDUCTOR) and by_lane["a"][3:] == (1000.0, "r1", 0)
    # 活動を見ずに決まる止まり（ended）は今までどおりの記録の時刻と None
    assert by_lane["b"][3:] == (MOVED["b"], "r1", None)


def test_a_stall_without_a_recorded_time_has_none():
    got = run._judge({"b": ROWS["b"]}, run_decide.RUNNING, _found(None), {})
    assert got.stalls[0][3] is None and got.stalls[0][5] is None


def test_a_unix_moved_time_becomes_iso_in_the_lane_stalled_request():
    report = run_decide._stall_report(RunState(), Stall("a", "stall:a/r1:idle_conductor", "理由", 0.0, "r1", 0))
    facts = dict(report.facts)
    assert report.kind == LANE_STALLED
    assert facts["moved"] == "1970-01-01T00:00:00+00:00" and facts["background"] == 0
    assert "1970-01-01T00:00:00+00:00" in report.detail


def test_an_iso_moved_time_and_an_unknown_background_pass_through():
    facts = dict(run_decide._stall_report(RunState(), Stall("b", "k", "理由", MOVED["b"], "r1")).facts)
    assert facts["moved"] == MOVED["b"] and facts["background"] is None


def test_a_five_item_stall_from_an_older_snapshot_still_reads():
    old = Stall(*["b", "k", "理由", MOVED["b"], "r1"])
    assert old.background is None
    report = run_decide._stall_report(RunState(), old)
    assert dict(report.facts)["background"] is None


# --- 活動を読む（`ndf relay ls` の行をコピーする） ---------------------------------------------------------


def _row(turn_done=True, moved=1000.0, background=0):
    return {"name": "w", "running": True, "state": "running", "turn_done": turn_done, "moved": moved, "background": background}


def test_lane_activity_copies_the_relay_row():
    assert run.lane_activity(_row()) == liveness.Activity(True, 1000.0, 0)
    assert run.lane_activity(_row(background=None)) == liveness.Activity(True, 1000.0, None)


@pytest.mark.parametrize("row", [None, _row(turn_done=None), {"name": "w", "running": True}], ids=["unlisted", "unread", "older-relay"])
def test_lane_activity_is_none_when_the_row_has_no_activity(row):
    """一覧に無い・活動を読めない・活動を載せない古いバージョンのラッパーの行は、活動を読まない（判定は今までどおり）。"""
    assert run.lane_activity(row) is None


def test_lanes_status_shows_an_idle_conductor_through_the_run_probes(opened, monkeypatch):
    """`ndf lanes status` の経路（`plan.status` に `run.probes` を渡す）で、何もしていない conductor が止まりと出る。"""
    with store.transaction(opened) as conn:
        pid = plan.create_plan(conn, REPO, _doc(_decl("a", [[1]])), True)
        view, _ = lane.read_plan(conn, pid)
        sid = store.create_machine(conn, ("sprint", REPO, "a-r1"), view.lanes["a"].machine_id, None, [])
        lane.start_row(conn, pid, "a", "r1", sid)
    name = launch.wrapper_name(REPO, view.name, "a")
    monkeypatch.setattr(launch, "wrappers", lambda run=None, activity=False: {name: {**_row(moved=0.0), "name": name}})
    monkeypatch.setattr(launch, "sprint_wait", lambda sprint_id, run=None: IDLE_WAIT)
    with store.transaction(opened) as conn:
        out = plan.status(conn, pid, datetime.now(UTC), run.probes(REPO, view.name))
    got = out["items"][0]["liveness"]
    assert got["kind"] == liveness.IDLE_CONDUCTOR and got["stall"] and got["background"] == 0 and got["moved_at"] == 0.0
    assert out["metrics"]["stalled"] == 1


# --- 実ファイルから読んだ活動で判定する（`observe.conductor_activity` → 一覧の行 → `lane_activity` → `judge`） -------


def _said(at, uuid=None):
    row = {"type": "assistant", "timestamp": at, "message": {"role": "assistant", "stop_reason": "end_turn", "content": []}}
    return row if uuid is None else {**row, "uuid": uuid}


def _jsonl(path, *rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def _stamp(text):
    return datetime.fromisoformat(text).timestamp()


CONDUCTOR_AT = "2026-11-23T00:00:00+00:00"


@pytest.fixture
def mac(tmp_path, monkeypatch):
    """`/proc` の無い macOS の経路（psutil の返りの差し替え。#5138 の受け入れ条件 5）。`/proc` を読めば無いディレクトリで失敗する。"""
    monkeypatch.setattr(procinfo, "PROC", tmp_path / "no-proc")
    return fake_mac(monkeypatch)


def _judged(tmp_path, mac, tasks, *, subagent_at=None, live=0, seen_at=None, now_after=0.0, reply="r0"):
    """会話の記録・活動の記録を一時ディレクトリに、プロセスの一覧を psutil の差し替えに組み、conductor の最後の応答から `now_after` 秒後に判定する。

    conductor は macOS のネイティブインストールの claude（名前がバージョン・起動引数を読めない）にする。
    """
    environ = {"CLAUDE_CONFIG_DIR": str(tmp_path / "cfg")}
    cwd = Path("/w")
    transcript = observe.transcript_path(environ, cwd, "sid")
    _jsonl(transcript, _said(CONDUCTOR_AT, "r0"))
    if subagent_at is not None:
        _jsonl(observe.subagent_transcript_path(transcript, "a1"), _said(subagent_at))
    wrapper = tmp_path / "wrap"
    wrapper.mkdir()
    (wrapper / "activity.json").write_text(
        json.dumps({"at": CONDUCTOR_AT, "session_id": "sid", "reply": reply, "tasks": tasks}), encoding="utf-8"
    )
    mac(10, ppid=1, name="python3", cmdline=["ndf"])
    mac(11, ppid=10, name="2.1.332", exe="/Users/u/.local/share/claude/versions/2.1.332", cmdline=psutil.AccessDenied)
    for n in range(live):
        mac(20 + n, ppid=11, name="bash", cmdline=SHELL)
    now = _stamp(CONDUCTOR_AT) + now_after
    look = observe.Look(now, 1 << 16, procinfo.children_map)
    row = {"name": "w", "running": True, "state": "running", "session_id": "sid", "cwd": str(cwd), "pid": 10}
    paths = {"transcript": str(transcript)}
    if seen_at is not None:  # 前の読み直し
        observe.conductor_activity({**row, **paths}, wrapper, replace(look, now=_stamp(seen_at)))
    seen = observe.conductor_activity({**row, **paths}, wrapper, look)
    return liveness.judge(RUN_ROW, liveness.SPRINT_IDLE, row, True, run.lane_activity({**row, **seen}), now)


SHELL = ["/bin/bash", "-c", "source /home/u/.claude/shell-snapshots/snapshot-bash-1-x.sh && eval 'sleep 45'"]
RUN_ROW = LaneRow("r1", {}, "running", sprint_id="s1")
SUBAGENT = [{"id": "a1", "type": "subagent"}]
SHELL_TASK = [{"id": "b1", "type": "shell"}]


def test_a_conductor_idle_after_its_subagent_finished_is_a_stall(tmp_path, mac):
    """lracct の形: バックグラウンドのサブエージェントが終わり、そこから閾値を過ぎた（受け入れ条件 1・決定 2）。"""
    later = "2026-11-23T00:01:00+00:00"
    got = _judged(tmp_path, mac, SUBAGENT, subagent_at=later, now_after=60 + liveness.idle_after())
    assert got.kind == liveness.IDLE_CONDUCTOR and got.moved_at == _stamp(later)


def test_a_conductor_idle_after_its_shell_finished_is_a_stall(tmp_path, mac):
    """バックグラウンドのシェルの終わりを最初に確かめた時刻から閾値を過ぎた（受け入れ条件 1 のシェルの取りこぼし）。"""
    got = _judged(tmp_path, mac, SHELL_TASK, seen_at="2026-11-23T00:02:00+00:00", now_after=120 + liveness.idle_after())
    assert got.kind == liveness.IDLE_CONDUCTOR


def test_5138_a_lane_whose_listed_shells_all_ended_without_proc_is_a_stall(tmp_path, mac):
    """#5138 の受け入れ条件 5: `/proc` の無い macOS で一覧のシェル 2 つがすべて終わり、応答を終えて 10 分を過ぎたレーンは止まり。"""
    got = _judged(tmp_path, mac, SHELL_TASK * 2, seen_at="2026-11-23T00:02:00+00:00", now_after=120 + liveness.idle_after())
    assert liveness.idle_after() == 600
    assert got.kind == liveness.IDLE_CONDUCTOR


def test_5138_a_lane_whose_process_list_cannot_be_read_stays_alive(tmp_path, mac, monkeypatch):
    """#5138 の受け入れ条件 6: プロセスの一覧の全体を読めなければ `background` は None で、閾値を過ぎても動いている（`alive`）。"""

    def denied(attrs=None):
        raise psutil.AccessDenied()

    monkeypatch.setattr(procinfo.psutil, "process_iter", denied)
    assert _judged(tmp_path, mac, [], now_after=10 * liveness.idle_after()).kind == liveness.ALIVE


def test_a_long_shell_that_just_finished_is_not_a_stall(tmp_path, mac):
    """conductor の最後の応答から閾値を過ぎていても、終わったばかりのシェルがあれば止まりにしない（PR 4325 の r1-6）。"""
    assert _judged(tmp_path, mac, SHELL_TASK, now_after=10 * liveness.idle_after()).kind == liveness.ALIVE


def test_a_long_subagent_that_just_finished_is_not_a_stall(tmp_path, mac):
    """conductor の最後の応答は 30 分前でも、サブエージェントの最後の応答が 1 分前なら止まりにしない。"""
    got = _judged(tmp_path, mac, SUBAGENT, subagent_at="2026-11-23T00:29:00+00:00", now_after=1800)
    assert got.kind == liveness.ALIVE


@pytest.mark.parametrize(
    "given",
    [
        {"tasks": SHELL_TASK, "live": 1},  # 生きているシェルが残る（受け入れ条件 2）
        {"tasks": SUBAGENT},  # 会話の記録を読めないサブエージェントは走っているとみなす
        {"tasks": [], "reply": "r-prev"},  # 前の Stop の空の一覧だけ（同じ秒に書かれていても応答が違う）
    ],
    ids=["live-shell", "unread-subagent", "previous-stop"],
)
def test_a_conductor_with_running_or_unproven_work_stays_alive_past_the_threshold(tmp_path, mac, given):
    tasks = given.pop("tasks")
    assert _judged(tmp_path, mac, tasks, now_after=10 * liveness.idle_after(), **given).kind == liveness.ALIVE
