"""後を継ぐ見守りプロセス（`--succeed`）・`start` の起動の順序・知らせの書き込みの混雑（#5550 の決定 7）。時間も子も本物を使わない。"""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest
from plan_keep_kit import PLAN, _Child, _done, _failure, _Kit, _stopped

from ndf.progress.plan import keep, keep_decide
from ndf.progress.plan.keep_decide import Policy

POLICY = Policy(seconds=5, max_seconds=30, attempts=5, stable_seconds=600)
OWN = "1.0.0"


@pytest.fixture
def kit(tmp_path, monkeypatch):
    monkeypatch.setattr(keep.launch, "OWN_VERSION", OWN)
    monkeypatch.setattr(keep, "policy", lambda: POLICY)
    where = SimpleNamespace(cwd=tmp_path)
    monkeypatch.setattr(keep.plan_run, "record_dir", lambda cwd, plan: tmp_path / "rec")
    return where, lambda children, **kw: _Kit(tmp_path, children, **kw)


def _failing(plan=PLAN):
    return _Child([1], _stopped("workflow_failed", _failure(workflow=keep.plan_run.workflow_id(plan))))


def test_5550_a_start_before_the_notice_keeps_the_keeper_running_and_the_next_child_starts(kit):
    where, make = kit
    fake = make([_failing(), _Child([0], _done("completed"))])
    fake.open_script = [7]
    got = keep.run(where, PLAN, fake.ports())
    # 知らせを開かず、起動し直しの待ちも置かずに次の子を起動する。目印は始まるときの番号（3）で、返された番号（7）に進む
    assert got["outcome"] == "completed" and fake.downs == [] and fake.sleeps == []
    assert fake.open_args == [(keep.plan_run.workflow_id(PLAN), False, 3)]


def test_5550_the_marker_moves_to_the_number_returned_by_the_start_that_came_first(kit):
    where, make = kit
    fake = make([_failing(), _failing()])
    fake.open_script = [7]
    got = keep.run(where, PLAN, fake.ports())
    assert got["outcome"] == "gave_up" and len(fake.downs) == 1
    assert [a[2] for a in fake.open_args] == [3, 7]


def test_5550_a_busy_notice_write_is_retried_by_the_same_keeper_without_starting_a_child(kit):
    where, make = kit
    fake = make([_failing()])
    fake.open_script = ["busy", "busy"]
    got = keep.run(where, PLAN, fake.ports())
    # 子は 1 本だけで、知らせは 1 件だけ開く。間隔は store_busy の値（30 秒から 2 倍）
    assert got["outcome"] == "gave_up" and len(fake.downs) == 1 and fake.sleeps == [30, 60]
    assert len(fake.open_args) == 3 and len({a for a in fake.open_args}) == 1


def test_5550_a_long_busy_spell_keeps_retrying_at_the_cap_without_overflowing(kit):
    where, make = kit
    fake = make([_failing()])
    # 倍率 2 の累乗が浮動小数の上限を超える回数（1024 回目以降）まで混雑が続いても、頭打ちの間隔で試し直し続ける
    fake.open_script = ["busy"] * 1100
    got = keep.run(where, PLAN, fake.ports())
    assert got["outcome"] == "gave_up" and len(fake.downs) == 1
    assert fake.sleeps[:3] == [30, 60, 120] and set(fake.sleeps[2:]) == {120} and len(fake.sleeps) == 1100


def test_5550_a_start_during_the_busy_retry_keeps_the_keeper_and_starts_the_next_child(kit):
    where, make = kit
    fake = make([_failing(), _Child([0], _done("completed"))])
    fake.open_script = ["busy", 9]
    got = keep.run(where, PLAN, fake.ports())
    assert got["outcome"] == "completed" and fake.downs == [] and fake.sleeps == [30]
    # 試し直しは同じ目印（始まるときの番号）で書き、返された番号が次の目印になる
    assert [a[2] for a in fake.open_args] == [3, 3]


def test_5550_a_give_up_without_a_workflow_uses_the_marker_and_the_notice_carries_the_keeper_pid(kit):
    where, make = kit
    fake = make([_Child([1], _stopped("store_busy"))] * 5)
    got = keep.run(where, PLAN, fake.ports())
    assert got["outcome"] == "gave_up"
    (down,) = fake.downs
    assert down["keeper_pid"] == os.getpid() and fake.open_args == [(None, False, 3)]


def test_5550_a_rerun_failure_asks_the_open_check_with_rerun(kit):
    where, make = kit
    failure = _failure(workflow=keep.plan_run.workflow_id(PLAN), rerun=True)
    fake = make([_Child([1], _stopped("workflow_failed", failure))])
    keep.run(where, PLAN, fake.ports())
    assert fake.open_args == [(keep.plan_run.workflow_id(PLAN), True, 3)]


def _plan_in(root, tmp_path):
    from ndf.progress import store
    from ndf.progress import plan as table
    from plan_decls import REPO
    from plan_decls import decl as _decl
    from plan_decls import doc as _doc

    url = store.default_url(root)
    with store.open_store(url, root) as st, store.transaction(st) as conn:
        pid = table.create_plan(conn, REPO, _doc(_decl("a", [[1]])), True)
    return keep.plan_run.Where(root, url, REPO, tmp_path), _doc(_decl("a", [[1]]))["name"], pid


def _resume(where, pid, failed=(), rerun=()):
    from ndf.progress import plan as table
    from ndf.progress import store

    with store.open_store(where.url, where.root) as st, store.transaction(st) as conn:
        table.start_plan(conn, pid, None, failed, rerun)
        return max(e.seq for e in store.read_events(conn, pid))


BODY = {"kind": keep_decide.RUN_DOWN, "gave_up": True, "cause": "other"}


def test_5550_the_notice_opens_only_when_no_start_with_the_workflow_came_first(root, tmp_path):
    where, plan, pid = _plan_in(root, tmp_path)
    # 何も渡さなければ必ず開く。別の実行の ID だけの `plan_resumed` では開く
    _resume(where, pid, failed=["other-run"])
    assert isinstance(keep._open_run_down(where, plan, BODY, "理由"), str)
    assert isinstance(keep._open_run_down(where, plan, BODY, "理由", keep.StartCheck(workflow="wf-1")), str)
    seq = _resume(where, pid, failed=["wf-1"])
    # その ID を `failed` に持つ `plan_resumed` があれば開かず、最後の事象の番号を返す
    assert keep._open_run_down(where, plan, BODY, "理由", keep.StartCheck(workflow="wf-1")) == seq


def test_5550_a_rerun_notice_needs_the_workflow_in_rerun_to_be_held_back(root, tmp_path):
    where, plan, pid = _plan_in(root, tmp_path)
    _resume(where, pid, failed=["wf-1"])
    assert isinstance(keep._open_run_down(where, plan, BODY, "理由", keep.StartCheck(workflow="wf-1", rerun=True)), str)
    seq = _resume(where, pid, failed=["wf-1"], rerun=["wf-1"])
    assert keep._open_run_down(where, plan, BODY, "理由", keep.StartCheck(workflow="wf-1", rerun=True)) == seq


def test_5550_the_notice_without_a_workflow_is_held_back_only_by_a_start_after_the_marker(root, tmp_path):
    where, plan, pid = _plan_in(root, tmp_path)
    before = _resume(where, pid)
    assert isinstance(keep._open_run_down(where, plan, BODY, "理由", keep.StartCheck(since=before)), str)
    after = _resume(where, pid)
    assert keep._open_run_down(where, plan, BODY, "理由", keep.StartCheck(since=before)) == after
    # 返した番号を目印にすれば、同じシグナルでは抑えられない
    assert isinstance(keep._open_run_down(where, plan, BODY, "理由", keep.StartCheck(since=after)), str)


def test_5550_the_notice_write_takes_the_plan_lock_before_reading(root, tmp_path, monkeypatch):
    where, plan, _ = _plan_in(root, tmp_path)
    order = []
    real_lock, real_read = keep.lane.lock_plan, keep.lane.read_plan
    monkeypatch.setattr(keep.lane, "lock_plan", lambda conn, pid: (order.append("lock"), real_lock(conn, pid))[1])
    monkeypatch.setattr(keep.lane, "read_plan", lambda conn, pid: (order.append("read"), real_read(conn, pid))[1])
    keep._open_run_down(where, plan, BODY, "理由")
    assert order[:2] == ["lock", "read"]


def test_5550_run_down_told_returns_the_last_event_number_with_the_same_read(root, tmp_path):
    where, plan, pid = _plan_in(root, tmp_path)
    assert keep._run_down_told(where, plan)[0] is False
    last = _resume(where, pid)
    assert keep._run_down_told(where, plan) == (False, last)


# --- 後継の排他 -------------------------------------------------------------------------------------------------------


def _clocked():
    """時間が `sleep` で進む偽の口（`hold_lock_until` 用）。"""
    now = [0.0]
    ports = keep.Ports(sleep=lambda s: now.__setitem__(0, now[0] + s), clock=lambda: now[0])
    return ports, now


def test_5550_hold_lock_until_takes_the_lock_after_two_failures(tmp_path, monkeypatch):
    ports, now = _clocked()
    calls = []
    monkeypatch.setattr(keep, "hold_lock", lambda record, fd=None: calls.append(now[0]) or (None if len(calls) < 3 else "lock"))
    assert keep.hold_lock_until(tmp_path, 30, 1, ports) == "lock"
    assert calls == [0.0, 1.0, 2.0]


def test_5550_hold_lock_until_tries_once_more_at_the_limit_and_then_gives_none(tmp_path, monkeypatch):
    ports, now = _clocked()
    calls = []
    monkeypatch.setattr(keep, "hold_lock", lambda record, fd=None: calls.append(now[0]))
    assert keep.hold_lock_until(tmp_path, 3, 1, ports) is None
    assert calls == [0.0, 1.0, 2.0, 3.0]


def test_5550_hold_lock_until_hands_a_lock_fd_over_to_hold_lock(tmp_path, monkeypatch):
    ports, _ = _clocked()
    seen = []
    monkeypatch.setattr(keep, "hold_lock", lambda record, fd=None: seen.append(fd) or "lock")
    keep.hold_lock_until(tmp_path, 3, 1, ports, 9)
    assert seen == [9]


def test_5550_holder_reads_the_pid_of_the_keep_lock(tmp_path):
    assert keep.holder(tmp_path) is None
    (tmp_path / keep.KEEP_LOCK).write_text("abc")
    assert keep.holder(tmp_path) is None
    (tmp_path / keep.KEEP_LOCK).write_text("4321")
    assert keep.holder(tmp_path) == 4321


def test_5550_the_successor_record_is_marked_cleared_by_its_own_lineage_only_and_dropped_when_the_process_is_gone(tmp_path):
    assert keep.waiting_successor(tmp_path, lambda pid: True) is None
    keep.mark_successor(tmp_path, 501)
    assert keep.waiting_successor(tmp_path, lambda pid: True) == 501
    keep.clear_successor(tmp_path, {502})
    assert (tmp_path / keep.SUCCEED_FILE).exists()
    # 動いていない後継の記録は消して None
    assert keep.waiting_successor(tmp_path, lambda pid: False) is None
    assert not (tmp_path / keep.SUCCEED_FILE).exists()
    # ランチャーの pid（501）は、後継の自分（502）の祖先として照らして消す
    keep.mark_successor(tmp_path, 501)
    keep.clear_successor(tmp_path, {502, 501})
    assert not (tmp_path / keep.SUCCEED_FILE).exists()


def test_5550_the_lineage_holds_the_own_pid_and_the_parent_that_launched_it():
    assert {os.getpid(), os.getppid()} <= keep.lineage()


def test_5550_a_failed_successor_write_leaves_no_temporary_file(tmp_path, monkeypatch):
    def broken(src, dst):
        raise OSError("書けない")

    monkeypatch.setattr(keep.os, "replace", broken)
    with pytest.raises(OSError):
        keep.mark_successor(tmp_path, 501)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("body", ["", "x", "[1]", '{"pid": "a"}', "{}"])
def test_5550_a_broken_successor_record_reads_as_none(tmp_path, body):
    (tmp_path / keep.SUCCEED_FILE).write_text(body)
    assert keep.waiting_successor(tmp_path, lambda pid: True) is None


def test_5550_succession_serializes_two_callers_on_a_file_that_is_never_replaced(tmp_path):
    inode = []
    for _ in range(2):
        with keep.succession(tmp_path):
            keep.mark_successor(tmp_path, 7)
            inode.append((tmp_path / keep.SUCCEED_LOCK).stat().st_ino)
    assert inode[0] == inode[1]
    # 排他を持つ間は、別の開き方では取れない
    import fcntl

    with keep.succession(tmp_path), (tmp_path / keep.SUCCEED_LOCK).open("a+") as other:
        with pytest.raises(BlockingIOError):
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)


def test_5550_the_succeed_wait_limits_come_from_the_settings():
    assert (keep.limits.seconds(keep.SUCCEED_LIMITS), keep.limits.value(keep.SUCCEED_LIMITS, "interval")) == (30, 1)


def test_5550_detach_adds_succeed_only_when_asked(tmp_path, monkeypatch):
    argvs = []

    class _Proc:
        pid = 5

    monkeypatch.setattr(keep.launch, "entry", lambda: Path("/own/bin/ndf"))
    monkeypatch.setattr(keep.subprocess, "Popen", lambda argv, **kw: argvs.append(argv) or _Proc())
    monkeypatch.setattr(keep.plan_run, "record_dir", lambda cwd, plan: tmp_path / "rec")
    keep.detach("p6", tmp_path, {})
    keep.detach("p6", tmp_path, {}, succeed=True)
    assert argvs[0][-3:] == ["lanes", "keep", "p6"] and argvs[1][-1] == "--succeed"


def test_5550_a_succeeding_keeper_waits_for_the_lock_and_clears_its_record_before_starting_a_child(kit, tmp_path, monkeypatch):
    where, make = kit
    record = tmp_path / "rec"
    # `start` が書くのはランチャーの pid で、後継の自分の pid とは違う（ここでは親の pid をランチャーに見立てる）
    keep.mark_successor(record, os.getppid())
    fake = make([_Child([0], _done("completed"))])
    seen = []
    real_spawn = fake.ports().spawn
    ports = fake.ports()
    ports = keep.Ports(
        **{
            **ports.__dict__,
            "spawn": lambda argv, cwd, log: (seen.append((record / keep.SUCCEED_FILE).exists()), real_spawn(argv, cwd, log))[1],
        }
    )
    held = keep.hold_lock(record)
    waits = []
    ports = keep.Ports(**{**ports.__dict__, "sleep": lambda s: (waits.append(s), held.close() if len(waits) == 2 else None)[0]})
    assert keep.run(where, PLAN, ports, succeed=True)["outcome"] == "completed"
    assert waits == [1, 1] and seen == [False]


def test_5550_a_succeeding_keeper_clears_its_record_inside_the_same_succession_that_takes_the_lock(kit, tmp_path, monkeypatch):
    where, make = kit
    record = tmp_path / "rec"
    keep.mark_successor(record, os.getppid())
    inside = []
    real_hold = keep.hold_lock

    def hold(rec, fd=None):
        import fcntl

        # 排他を取る瞬間に `succession` を持っている（`start` と `ensure` は記録と排他を食い違って読まない）
        with (rec / keep.SUCCEED_LOCK).open("a+") as other, pytest.raises(BlockingIOError):
            fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
        inside.append(True)
        return real_hold(rec, fd)

    monkeypatch.setattr(keep, "hold_lock", hold)
    fake = make([_Child([0], _done("completed"))])
    assert keep.run(where, PLAN, fake.ports(), succeed=True)["outcome"] == "completed"
    assert inside == [True] and not (record / keep.SUCCEED_FILE).exists()


def test_5550_a_succeeding_keeper_that_cannot_take_the_lock_clears_only_its_record_and_ends_as_already(kit, tmp_path, monkeypatch):
    where, make = kit
    record = tmp_path / "rec"
    held = keep.hold_lock(record)
    keep.mark_successor(record, os.getppid())
    ports, _ = _clocked()
    fake = make([])
    ports = keep.Ports(**{**fake.ports().__dict__, "sleep": ports.sleep, "clock": ports.clock})
    assert keep.run(where, PLAN, ports, succeed=True) == {"outcome": "already"}
    assert not (record / keep.SUCCEED_FILE).exists()
    keep.mark_successor(record, max(keep.lineage()) + 1)
    assert keep.run(where, PLAN, ports, succeed=True) == {"outcome": "already"}
    assert (record / keep.SUCCEED_FILE).exists()
    held.close()


def test_5550_a_keeper_without_succeed_does_not_wait_for_the_lock(kit, tmp_path):
    where, make = kit
    held = keep.hold_lock(tmp_path / "rec")
    fake = make([])
    assert keep.run(where, PLAN, fake.ports()) == {"outcome": "already"} and fake.sleeps == []
    held.close()


# --- start の見守りプロセスの起動（決定 7 の順序）-----------------------------------------------------------------------


class _Start:
    """`_detach_keep` を打つ場。排他は本物のファイルで、起動とプロセスの有無だけ偽にする。"""

    def __init__(self, tmp_path, monkeypatch):
        from ndf.progress.plan import cli

        self.cli, self.record = cli, tmp_path / "rec"
        self.where = SimpleNamespace(cwd=tmp_path)
        self.launched, self.running = [], set()
        self.fail_next = False
        monkeypatch.setattr(cli.run, "record_dir", lambda cwd, plan: self.record)
        monkeypatch.setattr(keep, "save_start", lambda record, cwd, environ: None)
        monkeypatch.setattr(keep, "detach", self._detach)
        monkeypatch.setattr(keep, "_pid_alive", lambda pid: pid in self.running)

    def _detach(self, plan, cwd, env, succeed=False):
        if self.fail_next:
            self.fail_next = False
            raise OSError("起動できない")
        pid = 9000 + len(self.launched)
        self.launched.append((pid, succeed))
        self.running.add(pid)
        return pid

    def start(self, down_keeper=None):
        out = {"metrics": {"plan": "p6"}}
        self.cli._detach_keep(SimpleNamespace(down_keeper=down_keeper), out, self.where)
        return out["metrics"]["keep_pid"]


@pytest.fixture
def start(tmp_path, monkeypatch):
    return _Start(tmp_path, monkeypatch)


def test_5550_start_launches_a_normal_keeper_when_none_is_running(start):
    assert start.start() == 9000 and start.launched == [(9000, False)]


def test_5550_start_does_not_launch_when_a_healthy_keeper_runs_or_the_notice_is_not_its_own(start):
    held = keep.hold_lock(start.record)
    # (1) 知らせが無い・知らせを書いたのが今の排他のオーナーでないなら、正常に動いているので起動しない
    assert start.start() is None and start.start(down_keeper=os.getpid() + 1) is None
    assert start.launched == []
    held.close()


def test_5550_start_after_the_notice_commit_launches_one_successor_even_when_started_twice(start):
    held = keep.hold_lock(start.record)
    # (2) 知らせのコミットの後で、前の見守りプロセスが排他を放す前
    assert start.start(down_keeper=os.getpid()) == 9000
    assert start.start(down_keeper=os.getpid()) is None
    assert start.launched == [(9000, True)]
    held.close()


def test_5550_start_between_the_old_keepers_release_and_the_successors_take_does_not_launch(start):
    held = keep.hold_lock(start.record)
    start.start(down_keeper=os.getpid())
    held.close()
    # (3) 前の見守りプロセスが排他を放した後、後継が取る前
    assert start.start(down_keeper=os.getpid()) is None and start.launched == [(9000, True)]


def test_5550_start_after_the_successor_took_the_lock_does_not_launch_and_leaves_no_record(start):
    held = keep.hold_lock(start.record)
    start.start(down_keeper=os.getpid())
    held.close()
    # 後継が排他を取り、自分の記録を消す。排他に書く pid（9100。Python）は、記録したランチャーの pid（9000）と違う
    successor = keep.hold_lock(start.record)
    successor.seek(0)
    successor.truncate(0)
    successor.write("9100")
    successor.flush()
    keep.clear_successor(start.record, {9100, 9000})
    assert start.start(down_keeper=os.getpid()) is None and start.launched == [(9000, True)]
    assert not (start.record / keep.SUCCEED_FILE).exists()
    # 引き継いだ見守りプロセス（9100）が次の知らせを書いて終わる途中の `start` は、次の後継を起動する
    assert start.start(down_keeper=9100) == 9001 and start.launched == [(9000, True), (9001, True)]
    successor.close()


def test_5550_a_failed_launch_after_the_notice_is_retried_by_the_next_start(start):
    from ndf.progress.plan.cli import KeepStartError

    held = keep.hold_lock(start.record)
    start.fail_next = True
    with pytest.raises(KeepStartError):
        start.start(down_keeper=os.getpid())
    # 後継の記録は書かれず、もう一度打った `start` が同じ比べ方で起動する
    assert not (start.record / keep.SUCCEED_FILE).exists()
    assert start.start(down_keeper=os.getpid()) == 9000 and start.launched == [(9000, True)]
    held.close()


def test_5550_a_successor_that_died_leaves_a_record_that_start_clears_and_launches_again(start):
    held = keep.hold_lock(start.record)
    start.start(down_keeper=os.getpid())
    start.running.clear()
    assert start.start(down_keeper=os.getpid()) == 9001 and start.launched == [(9000, True), (9001, True)]
    held.close()


def test_5550_the_latest_run_down_keeper_pid_is_read_from_closed_notices_too():
    old = SimpleNamespace(body={"kind": keep_decide.RUN_DOWN, "gave_up": True, "keeper_pid": 11})
    new = SimpleNamespace(body={"kind": keep_decide.RUN_DOWN, "gave_up": True, "keeper_pid": 22})
    told = SimpleNamespace(body={"kind": keep_decide.RUN_DOWN, "gave_up": False})
    ask = SimpleNamespace(body={"kind": "question"})
    assert keep.last_keeper_pid(SimpleNamespace(requests={"1": old, "2": new, "3": told, "4": ask})) == 22
    assert keep.last_keeper_pid(SimpleNamespace(requests={"3": told, "4": ask})) is None
    assert (
        keep.last_keeper_pid(SimpleNamespace(requests={"1": SimpleNamespace(body={"kind": keep_decide.RUN_DOWN, "gave_up": True})})) is None
    )
