"""自動要約で子の会話の ID が変わっても、起動の ID で次のセグメントのマーカーを照らし、新しい会話の ID を追う（#6212）。

Claude Code の自動要約の後、会話の記録は新しい会話の ID のファイルへ移り、Stop の hook はその ID で書く。起動の ID は変わらない。
"""

from __future__ import annotations

import io
import time

import pytest

from ndf.domains.relay import accounts, observe, registry, signals, wrapper
from ndf.domains.relay.account_decide import Usage
from relay_children import LIMIT_LINE, FakeChild, Spawner, clock_ticks, log_rows, make_settings, put_usages, register, rows_of

MOVED = "ab5811f5-0000-4000-8000-000000000001"


def compacted(child: FakeChild, block: str | None = None, launch: str | None = None) -> FakeChild:
    """起動の後に自動要約が起きた子。Stop の hook の代わりに、新しい会話の ID で活動の記録と（`block` があれば）マーカーを書く。

    `launch` を渡すとマーカーにその起動の ID を書く（前の起動のマーカーを作る）。
    """

    def started(directory, _session_id, own):
        assert signals.write_activity(directory, [], MOVED, None, own, child.pid)
        if block is not None:
            assert signals.write_next(directory, MOVED, block, True, 0.1, launch or own)

    child.started = started
    return child


def run(tmp_path, children, prepare=None, record=True, **changes):
    s = make_settings(tmp_path, **changes)
    spawn, out = Spawner(children, record=record), io.BytesIO()
    w = wrapper.Wrapper(s, spawn=spawn, clock=clock_ticks(), out=out)
    if prepare:
        prepare(w.dir, s.state_dir)
    try:
        ended = w.run("最初の 1 行")
    finally:
        for c in spawn.made + spawn.children:
            c.close()
    return ended, spawn, w, out.getvalue().decode()


def test_a_marker_from_a_compacted_session_of_the_same_launch_switches(tmp_path):
    ended, spawn, w, _ = run(tmp_path, [compacted(FakeChild([], None), "/goal 次"), FakeChild([], 0)])
    (first, first_env), (second, _) = spawn.calls
    assert len(spawn.calls) == 2 and second[-1] == "/goal 次" and ended.cause == ""
    assert first[2] != MOVED and "stale_next" not in [r["kind"] for r in log_rows(w)]
    assert [(r["from"], r["to"]) for r in rows_of(w, "session_moved")] == [(first[2], MOVED)]


def test_a_marker_of_an_earlier_launch_is_dropped_with_both_ids_and_a_line(tmp_path):
    old = "0" * 32
    ended, spawn, w, out = run(tmp_path, [compacted(FakeChild([], 0), "/goal 古い", launch=old)])
    assert len(spawn.calls) == 1 and signals.read_next(w.dir) is None
    (_, env), (row,) = spawn.calls[0], rows_of(w, "stale_next")
    assert (row["mark_launch"], row["mark_session_id"]) == (old, MOVED)
    assert (row["launch"], row["session_id"]) == (env["NDF_RELAY_LAUNCH"], MOVED)
    assert old in row["reason"] and "次のセグメントのマーカーを捨てた" in out


def test_a_resume_after_compaction_starts_from_the_moved_session(tmp_path):
    def prepare(d, state):
        store = register(tmp_path, "team", "main")
        put_usages(store, [Usage("team", 50.0, 50.0, None, None, False), Usage("main", 5.0, 5.0, None, None, False)], time.time() - 3600)
        accounts.use(state, "team")
        moved = observe.transcript_path(make_settings(tmp_path).environ, tmp_path, MOVED)  # 自動要約で移った会話の記録
        moved.parent.mkdir(parents=True, exist_ok=True)
        moved.touch()

    ended, spawn, w, _ = run(tmp_path, [compacted(FakeChild([LIMIT_LINE], None)), FakeChild([], 0)], prepare)
    (_, _), (second, _) = spawn.calls
    # 上限で別のアカウントへ替えるときは --resume せず、移った会話の記録を読む新しい会話で始める（#6653）
    assert second[1] == "--session-id" and f"前の会話 {MOVED} " in second[-1] and ended.cause == ""
    assert registry.read_state(w.dir)["session_id"] == second[2]


@pytest.mark.parametrize("pid", [None, 999])
def test_7709_an_activity_written_by_another_claude_with_the_same_launch_does_not_move_the_session(tmp_path, pid):
    child = FakeChild([], None)
    child.started = lambda directory, _session, own: signals.write_activity(directory, [], MOVED, None, own, pid)
    _, spawn, w, _ = run(tmp_path, [child, FakeChild([], 0)], stall=300.0)
    (first, _), (second, _) = spawn.calls
    assert rows_of(w, "session_moved") == []
    assert second[1:3] == ["--resume", first[2]]


def test_7709_a_restart_goes_back_from_an_unrecorded_session_to_the_recorded_one(tmp_path):
    _, spawn, w, _ = run(tmp_path, [compacted(FakeChild([], None)), FakeChild([], 0)], stall=300.0)
    (first, _), (second, _) = spawn.calls
    assert [(r["from"], r["to"]) for r in rows_of(w, "session_moved")] == [(first[2], MOVED), (MOVED, first[2])]
    assert second[1:3] == ["--resume", first[2]]


def test_7709_a_restart_with_no_recorded_session_starts_the_same_id_as_a_new_session(tmp_path):
    _, spawn, w, _ = run(tmp_path, [compacted(FakeChild([], None)), FakeChild([], 0)], record=False, stall=300.0)
    second = spawn.calls[1][0]
    assert second[1:3] == ["--session-id", MOVED]
