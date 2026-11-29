"""マシン全体の稼働中のレーンの数の上限（#3097・#2999・#3989）。数え方と判定は値で、別のリポジトリの計画は一時のリポジトリの
ステートマシン（SQLite）で確かめる。どれも回数と状態で判定し、時間で区切らない。"""

from __future__ import annotations

import contextlib
import subprocess
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime

import pytest

from ndf import identity
from ndf.contracts import named_cap
from ndf.core import durable
from ndf.progress import command, lane, plan, store
from ndf.progress.lane import launch, liveness, machine
from ndf.progress.plan import run_decide
from ndf.progress.plan.run_decide import Done, Launch, Observe, Policy, RunState, Sleep
from plan_decls import REPO, decl, doc


def _row(running=True, plan_name="q1", cwd="/other", role=launch.ROLE):
    return {"running": running, "role": role, "plan": plan_name, "cwd": cwd}


OTHER = machine.PlanLanes("plan:other", (("o-a", False), ("o-b", True), ("o-c", False)))
OWN = machine.PlanLanes("plan:own", (("w-a", False), ("w-b", False)))


def test_count_adds_each_live_lane_and_each_running_wrapper_once_but_not_the_lane_to_launch():
    """稼働中のレーン（実行中の行を持つ）と動いているラッパーを 1 本ずつ数える。起動するレーン自身は数えない（受け入れ条件 5）。"""
    listed = {"o-a": _row(), "o-c": _row(running=False), "w-a": _row(plan_name="p6", cwd="/own")}
    got = machine.count([OTHER, OWN], listed, "w-a")
    assert got.total == 2 and got.lanes == ("o-a", "o-b") and got.unreadable == ()


def test_count_takes_wrappers_of_any_role_and_wrappers_outside_the_registry():
    """オーガナイザーのような計画に無いラッパーも、登録簿に無く錠だけを持つラッパーも 1 本と数える（受け入れ条件 7）。"""
    listed = {"org": {"name": "org", "running": True, "role": "organizer"}, "bare": {"name": "bare", "running": True, "registered": False}}
    assert machine.count([OWN], listed, "w-a") == machine.Count(2, ("bare", "org"), (), frozenset({"bare", "org"}))


def test_a_live_lane_whose_wrapper_stopped_keeps_its_seat():
    own = machine.PlanLanes("plan:own", (("w-a", True),))
    assert machine.count([own], {}, "w-b").total == 1
    assert machine.count([own], {}, "w-a").total == 0


def test_admit_counts_the_lane_to_launch_as_one():
    """数えた本数 + 1 が上限以内なら起動し、ちょうど上限なら待つ（受け入れ条件 5）。"""
    assert machine.admit(5, 6) and not machine.admit(6, 6)
    assert machine.admit(0, 1) and not machine.admit(1, 1)
    wait = machine.waiting(machine.RULE, machine.Count(6, ("o-a",), ()), 6)
    assert wait["ok"] is False and wait["waiting"] == {"reason": "machine-lanes", "machine_lanes": 6, "cap": 6, "unreadable": []}
    assert machine.waiting(machine.LOCK, None, None)["waiting"] == {"reason": "lock", "machine_lanes": None, "cap": None, "unreadable": []}


def test_an_unreadable_plan_is_named_and_its_running_wrappers_counted_once():
    broken = machine.PlanLanes("/other:q1", (("z", True),), readable=False)
    listed = {"x-1": _row(), "x-2": _row(), "x-3": _row(running=False), "z": _row()}
    got = machine.count([broken], listed, "")
    assert got.total == 3 and got.unreadable == ("/other:q1",)


def test_discover_lists_each_plan_of_the_conductor_wrappers_once():
    listed = {"a": _row(), "b": _row(), "c": _row(plan_name="q2"), "d": _row(plan_name="q3", cwd="/x", role="organizer")}
    assert [(str(c), p) for c, p in machine.discover(listed)] == [("/other", "q1"), ("/other", "q2")]


# --- 別のリポジトリの計画と索引 ------------------------------------------------------------------------


@pytest.fixture
def other_repo(tmp_path):
    """別のリポジトリ（origin を持つ）に計画 q1 を作り、レーン a の行を実行中にする。"""
    path = tmp_path / "other"
    path.mkdir()
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "remote", "add", "origin", "https://example.invalid/o/other"], check=True)
    root = command.store_root_of(path)
    root.mkdir(parents=True, exist_ok=True)
    durable.prepare_store(root)
    with store.open_store(store.default_url(root), root) as st, store.transaction(st) as conn:
        repo = command.repo_id(path, st.root)
        pid = plan.create_plan(conn, repo, {**doc(decl("a", [[1]]), decl("b", [[2]], touches=("src/b",))), "name": "q1"}, True)
        view, _ = lane.read_plan(conn, pid)
        sid = store.create_machine(conn, ("sprint", repo, "a-r1"), view.lanes["a"].machine_id, None, [])
        lane.start_row(conn, pid, "a", "r1", sid)
    yield path, repo, pid
    durable.release_store(root)


def test_machine_count_reads_the_plan_of_another_repository_from_its_checkout(other_repo):
    """登録簿に載る別のリポジトリの計画を、そのチェックアウトのステートマシンから読んで数える。"""
    path, repo, _ = other_repo
    listed = {launch.wrapper_name(repo, "q1", "a"): _row(running=False, cwd=str(path))}
    got = machine.machine_count(OWN, listed, "w-a")
    assert got.total == 1 and got.unreadable == ()
    # ステートマシンの DB の無いチェックアウトの計画は読めないとして、動いているラッパーを 1 本と数える
    gone = {"z": _row(cwd=str(path.parent / "nowhere"))}
    got = machine.machine_count(OWN, gone, "w-a")
    assert got.total == 1 and len(got.unreadable) == 1


def test_a_plan_whose_wrappers_all_stopped_is_found_from_the_index(other_repo):
    """回答待ちの行を持つ計画 A のラッパーが止まって登録簿から消えても、索引から A を読んで数える（受け入れ条件 8）。"""
    path, _, pid = other_repo
    assert machine.machine_count(OWN, {}, "w-a").total == 0
    machine.index_plan(machine.PlanPlace(pid, str(path), "q1"))
    machine.index_plan(machine.PlanPlace(pid, str(path), "q1"))
    assert machine.indexed() == [machine.PlanPlace(pid, str(path), "q1")]
    assert machine.machine_count(OWN, {}, "w-a").total == 1
    machine.unindex_plan(pid)
    machine.unindex_plan(pid)
    assert machine.indexed() == [] and machine.machine_count(OWN, {}, "w-a").total == 0


def test_a_plan_listed_from_two_checkouts_is_read_once(other_repo, monkeypatch):
    """別の作業ディレクトリから再開した計画が、旧い登録簿の行と索引の両方に載っても、ステートマシンは 1 回だけ読む。"""
    path, repo, pid = other_repo
    moved = path.parent / "moved"
    moved.symlink_to(path)
    reads = []
    real = machine.read_view
    monkeypatch.setattr(machine, "read_view", lambda conn, plan_id: reads.append(plan_id) or real(conn, plan_id))
    listed = {launch.wrapper_name(repo, "q1", "a"): _row(running=False, cwd=str(path))}
    plans = machine.machine_plans(OWN, listed, [machine.PlanPlace(pid, str(moved), "q1")])
    assert [p.key for p in plans] == [OWN.key, pid] and reads == [pid]
    # 索引の行が自分の計画なら、所在も解かずに飛ばす
    resolved = []
    monkeypatch.setattr(machine, "read_lanes", lambda *a: resolved.append(a))
    assert machine.machine_plans(OWN, {}, [machine.PlanPlace(OWN.key, str(moved), "p6")]) == [OWN] and resolved == []


def test_unreadable_index_files_are_skipped(tmp_path):
    root = identity.load().state_dir / machine.INDEX_PATH
    root.mkdir(parents=True)
    (root / "broken.json").write_text("{", encoding="utf-8")
    assert machine.indexed() == []


# --- 起動の排他と同時の判定 ---------------------------------------------------------------------------


def _all_listed(monkeypatch):
    monkeypatch.setattr(machine, "machine_plans", lambda own, table: [own])


def _place(plan_id="plan:own"):
    return machine.PlanPlace(plan_id, "/own", "p6")


def test_the_admission_hands_every_live_lane_to_the_hub_whatever_its_wrapper_does():
    """実行中の行を持つレーンの名前を、ラッパーの生死にかかわらず起動の手へ渡す（ハブが動いているラッパーとの和集合を数える。
    許可の後にラッパーだけが止まっても数え落とさない。#3989 の決定 3・7）。"""
    own = machine.PlanLanes("plan:own", (("w-a", False), ("w-b", True), ("w-c", True)))
    seen = []
    go = lambda held: seen.append(held) or {"ok": True, "detail": "起動した"}  # noqa: E731
    named_cap.write(identity.load().state_dir, 6)
    listed = {"w-c": _row(plan_name="p6", cwd="/own"), "org": {"name": "org", "running": True, "role": "organizer"}}
    assert machine.admitted(own, "w-a", lambda: listed, go, machine.PlanPlace("plan:own", "/own", "p6"))["ok"]
    assert machine.admitted(own, "w-a", lambda: None, go, machine.PlanPlace("plan:own", "/own", "p6"))["ok"]
    assert seen == [("w-b", "w-c"), ("w-b", "w-c")]


def _lock(record, busy=False):
    """起動の排他（`machine.admit_lock`）の偽。オーナーがいる間（`busy` なら常に）入ろうとすると待たずに `LockBusy` を上げ、
    入れたら出入りを `record` へ `lock-in`・`lock-out` として積む。"""
    held = False

    @contextlib.contextmanager
    def admit_lock(_seconds, clock=None):
        nonlocal held
        if busy or held:
            raise machine.LockBusy("偽の錠にオーナーがいる")
        held = True
        record("lock-in")
        try:
            yield
        finally:
            held = False
            record("lock-out")

    return admit_lock


PIDS = {"pa": "plan:w-a", "pb": "plan:w-b", "pc": "plan:w-c"}


def test_two_plans_admitting_at_once_count_inside_the_lock_and_do_not_pass_the_cap(monkeypatch, no_wait_no_child):
    """別の 2 つの計画の起動の許可が同時に求められても、一覧の取得・数え上げ・上限の判定・索引・起動の手を起動の排他の中で
    打つので、起動した後の稼働中の数が上限を超えない（#3989 の受け入れ条件 8・#4217）。A が排他を持つ間（A の起動の手の中）に
    B を打ち、B は数えずに lock で待つ。"""
    named_cap.write(identity.load().state_dir, 3)
    shared = {"o-a": _row()}
    events_by_attempt, active_attempts, wrappers_after_attempt, results = {}, [], {}, {}

    def record(event):
        events_by_attempt[active_attempts[-1]].append(event)

    def recorded(event, real):
        def call(*a, **k):
            record(event)
            return real(*a, **k)

        return call

    monkeypatch.setattr(machine, "admit_lock", _lock(record))
    for event, name in (("count", "count"), ("over_cap", "over_cap"), ("index", "index_plan")):
        monkeypatch.setattr(machine, name, recorded(event, getattr(machine, name)))

    # 索引の計画を読むと Git を子のプロセスで打つので、レーンの無い読める計画にする（本数は共有の一覧のラッパーで数える）
    def read_lanes(cwd, plan, skip=()):
        if PIDS.get(plan) in skip:
            return None
        return machine.PlanLanes(PIDS.get(plan, f"{cwd}:{plan}"))

    monkeypatch.setattr(machine, "read_lanes", read_lanes)

    def attempt(label, wrapper, plan_name, inside=None):
        def listed():
            record("listed")
            return dict(shared)

        def go(_held):
            record("go")
            shared[wrapper] = _row(plan_name=plan_name, cwd="/own")
            # 起動したラッパーを足した後の本数で確かめる（3 本の状態で起動を許す誤りは 4 本で落ちる）
            assert len(shared) <= 3, sorted(shared)
            if inside is not None:
                inside()
            return {"ok": True, "detail": "起動した"}

        active_attempts.append(label)
        events_by_attempt[label] = []
        try:
            pid = PIDS[plan_name]
            results[label] = machine.admitted(machine.PlanLanes(pid), wrapper, listed, go, machine.PlanPlace(pid, "/own", plan_name))
        finally:
            active_attempts.pop()
        wrappers_after_attempt[label] = set(shared)

    attempt("A", "w-a", "pa", inside=lambda: attempt("B-first", "w-b", "pb"))
    attempt("B-again", "w-b", "pb")
    attempt("C", "w-c", "pc")

    # A が排他を持つ間の B は数えずに lock で待つ（一覧・数え上げ・上限の判定・索引・起動の手のどれも打たない）
    assert results["B-first"]["waiting"] == {"reason": "lock", "machine_lanes": None, "cap": None, "unreadable": []}
    assert results["B-first"]["ok"] is False and events_by_attempt["B-first"] == []
    # 試行ごとの結果と、その試行を終えた直後の一覧。どの試行の後も上限 3 以下
    assert wrappers_after_attempt == {
        "B-first": {"o-a", "w-a"},
        "A": {"o-a", "w-a"},
        "B-again": {"o-a", "w-a", "w-b"},
        "C": {"o-a", "w-a", "w-b"},
    }
    assert all(len(names) <= 3 for names in wrappers_after_attempt.values())
    assert results["A"]["ok"] is True and results["B-again"]["ok"] is True
    assert results["C"]["waiting"] == {"reason": machine.RULE, "machine_lanes": 3, "cap": 3, "unreadable": []}
    assert {p.plan_id for p in machine.indexed()} == {"plan:w-a", "plan:w-b"}
    # 計画ごとの呼び出しの順。数え上げ・上限の判定・索引・起動の手が 1 つでも排他の外へ出れば順が変わる
    admitted_calls = ["lock-in", "listed", "count", "over_cap", "index", "go", "lock-out"]
    assert events_by_attempt["A"] == admitted_calls and events_by_attempt["B-again"] == admitted_calls
    assert events_by_attempt["C"] == ["lock-in", "listed", "count", "over_cap", "lock-out"]


def test_a_busy_lock_makes_the_admission_wait_without_counting(monkeypatch, no_wait_no_child):
    """起動の排他を取れなければ、上限も一覧も読まず、数えず、索引も起動の手も打たずに lock で待つ（#3989 の受け入れ条件 9・#4217）。"""
    hits = Counter()

    def counted(name, value=None):
        def call(*_a, **_k):
            hits[name] += 1
            return value

        return call

    monkeypatch.setattr(machine, "admit_lock", _lock(lambda _event: None, busy=True))
    for name in ("cap", "count", "over_cap", "index_plan"):
        monkeypatch.setattr(machine, name, counted(name))
    got = machine.admitted(machine.PlanLanes("plan:own"), "w-a", counted("listed", {}), counted("go", {"ok": True}), _place())
    assert isinstance(got, dict)
    assert {k: v for k, v in got.items() if k != "detail"} == {
        "ok": False,
        "waiting": {"reason": "lock", "machine_lanes": None, "cap": None, "unreadable": []},
    }
    assert hits == Counter()


def test_an_unreadable_list_decides_by_the_own_plan_alone(monkeypatch):
    own = machine.PlanLanes("plan:own", (("w-b", True),))
    go = lambda _held: {"ok": True, "detail": "起動した"}  # noqa: E731
    named_cap.write(identity.load().state_dir, 2)
    assert machine.admitted(own, "w-a", lambda: None, go, _place())["ok"]
    named_cap.write(identity.load().state_dir, 1)
    held = machine.admitted(own, "w-a", lambda: None, go, _place())
    assert held["waiting"]["reason"] == machine.OBSERVE and held["waiting"]["machine_lanes"] == 1


@pytest.mark.parametrize("env", [{"NDF_RELAY_MAX_NAMED": "0.5"}, {}])
def test_a_broken_cap_is_a_final_failure_and_not_an_exception(monkeypatch, env):
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    if not env:
        (identity.load().state_dir / "relay" / "hub").mkdir(parents=True, exist_ok=True)
        named_cap.path(identity.load().state_dir).write_text("[]", encoding="utf-8")
    got = machine.admitted(machine.PlanLanes("plan:own"), "w-a", lambda: {}, lambda _held: {"ok": True, "detail": ""}, _place())
    assert got["ok"] is False and got["final"] is True and "waiting" not in got


def test_a_new_cap_takes_effect_on_the_next_admission_in_the_same_process(monkeypatch):
    """マシンの設定を書くと、同じプロセスの次の判定から新しい値を使う。下げても動いているラッパーには何もしない（受け入れ条件 10）。"""
    _all_listed(monkeypatch)
    listed = {"o-a": _row(), "o-b": _row()}
    go = lambda _held: {"ok": True, "detail": "起動した"}  # noqa: E731
    named_cap.write(identity.load().state_dir, 2)
    assert machine.admitted(machine.PlanLanes("plan:own"), "w-a", lambda: listed, go, _place())["waiting"]["cap"] == 2
    named_cap.write(identity.load().state_dir, 3)
    assert machine.admitted(machine.PlanLanes("plan:own"), "w-a", lambda: listed, go, _place())["ok"]
    named_cap.write(identity.load().state_dir, 1)
    assert machine.admitted(machine.PlanLanes("plan:own"), "w-a", lambda: listed, go, _place())["waiting"]["cap"] == 1
    assert set(listed) == {"o-a", "o-b"}


def test_the_hub_refusal_after_admission_comes_back_as_a_wait():
    """許可の後にハブが本数で断った結果（`refusal: max-named`）は、起動の手の待ちになる（受け入れ条件 7）。"""
    out = '{"tool": "relay", "status": "stopped", "summary": "3 本が動いており上限 2 本を超える", "cause": {"kind": "refused"}, "items": [{"refusal": "max-named", "running": 3, "cap": 2}]}'
    got = launch.read_spawn(out + "\n", "", 1)
    assert got == {
        "ok": False,
        "waiting": {"reason": "machine-lanes", "machine_lanes": 3, "cap": 2, "unreadable": []},
        "detail": "3 本が動いており上限 2 本を超える",
    }
    other = '{"tool": "relay", "status": "stopped", "summary": "バージョンが違う", "items": []}'
    assert "waiting" not in launch.read_spawn(other, "", 1)


# --- 耐久ワークフローの判断と status ------------------------------------------------------------------


def _step(pol, state, done):
    nxt = run_decide.decide(pol, state, done)
    return nxt.act, nxt.state


def test_a_launch_held_by_the_machine_cap_is_not_a_failure_and_is_tried_again():
    pol = Policy(poll=30.0, attempts=2)
    snap = run_decide.with_stalls(run_decide.snapshot("running", False, [("a", "r1")], []), [])
    act, state = _step(pol, RunState(), Done(Observe(), snap))
    held = machine.waiting(machine.RULE, machine.Count(6, (), ()), 6)
    act, state = _step(pol, state, Done(act, held))
    assert act == Sleep(30.0) and state.count("a/r1") == 0 and state.failed == () and state.launched == ()
    assert state.unreported == ()
    act, state = _step(pol, state, Done(Observe(), snap))
    assert act == Launch("a", "r1")


def test_waiting_lanes_start_in_plan_order_once_a_seat_frees(monkeypatch):
    """上限 1・稼働中 1・待ち 2 で、稼働中が終わった後の周に並びの先の 1 本だけが起動する（受け入れ条件 6）。"""
    pol = Policy(poll=30.0, attempts=2)
    listed = {"busy": _row()}
    named_cap.write(identity.load().state_dir, 1)
    _all_listed(monkeypatch)
    launched = []

    def perform(act):
        if isinstance(act, Launch):

            def go(_held):
                listed[act.lane] = _row(plan_name="p6", cwd="/own")
                launched.append(act.lane)
                return {"ok": True, "detail": "起動した"}

            return machine.admitted(machine.PlanLanes("plan:own"), act.lane, lambda: dict(listed), go, _place())
        return None

    snap = run_decide.with_stalls(run_decide.snapshot("running", False, [("a", "r1"), ("b", "r1")], []), [])
    state, act = RunState(), Observe()
    for _ in range(4):
        act, state = _step(pol, state, Done(act, snap if isinstance(act, Observe) else perform(act)))
        if isinstance(act, Sleep):
            break
    assert launched == [] and state.failed == ()
    del listed["busy"]
    act = Observe()
    for _ in range(4):
        act, state = _step(pol, state, Done(act, snap if isinstance(act, Observe) else perform(act)))
        if isinstance(act, Sleep):
            break
    assert launched == ["a"]


def _status(opened, monkeypatch, decls, listed, reads=None):
    with store.transaction(opened) as conn:
        pid = plan.create_plan(conn, REPO, doc(*decls), True)
    found = liveness.Probes(wrapper_name=lambda name: f"w-{name}", wrappers=lambda: listed, sprint=lambda sid: None)

    def read_lanes(cwd, plan_name, skip=()):
        if reads is not None:
            reads.append((cwd, plan_name))
        return machine.PlanLanes(f"{cwd}:{plan_name}", readable=False)

    monkeypatch.setattr(machine, "read_lanes", read_lanes)
    with store.transaction(opened) as conn:
        return plan.status(conn, pid, datetime.now(UTC), found)


def test_status_shows_a_lane_waiting_for_the_machine_and_the_machine_summary(opened, monkeypatch):
    """起動を待っているレーンの行に理由・数・上限が、集計にマシンの稼働中の数と上限が載る（受け入れ条件 9）。"""
    listed = {f"x-{i}": _row() for i in range(6)}
    out = _status(opened, monkeypatch, [decl("a", [[1]])], listed)
    (item,) = out["items"]
    assert item["machine_wait"] == {"reason": "machine-lanes", "machine_lanes": 6, "cap": 6, "unreadable": ["/other:q1"]}
    assert out["metrics"]["machine"] == {"lanes": 6, "cap": 6, "unreadable": ["/other:q1"], "others": True, "error": None}


def test_status_without_a_wakeable_lane_reads_no_other_plan(opened, monkeypatch):
    reads = []
    listed = {f"x-{i}": _row() for i in range(2)}
    with store.transaction(opened) as conn:
        pid = plan.create_plan(conn, REPO, doc(decl("a", [[1]])), True)
        plan.pause_plan(conn, pid, "区切り")
    found = liveness.Probes(wrapper_name=lambda name: f"w-{name}", wrappers=lambda: listed, sprint=lambda sid: None)
    monkeypatch.setattr(machine, "read_lanes", lambda *a, **k: reads.append(a))
    with store.transaction(opened) as conn:
        out = plan.status(conn, pid, datetime.now(UTC), found)
    assert reads == [] and "machine_wait" not in out["items"][0]
    assert out["metrics"]["machine"]["lanes"] == 2 and out["metrics"]["machine"]["others"] is False


def test_status_reads_the_other_plans_once_for_all_wakeable_lanes(opened, monkeypatch):
    """起動できるレーンが複数あっても、ほかの計画は status 1 回で 1 計画 1 度だけ読む（処理の回数）。"""
    reads = []
    listed = {"x-0": _row(), "y-0": _row(plan_name="q2")}
    out = _status(
        opened, monkeypatch, [decl("a", [[1]]), decl("b", [[2]], touches=("src/b",)), decl("c", [[3]], touches=("src/c",))], listed, reads
    )
    assert len(out["items"]) == 3 and len(reads) == 2


def test_status_names_the_lock_and_the_unreadable_list(opened, monkeypatch):
    with machine.admit_lock(1.0):
        out = _status(opened, monkeypatch, [decl("a", [[1]])], {})
    assert out["items"][0]["machine_wait"] == {"reason": "lock", "machine_lanes": None, "cap": None, "unreadable": []}


LOCK_WAIT = {"reason": "lock", "machine_lanes": None, "cap": None, "unreadable": []}


def _view_rows(opened, decls, pause=False):
    with store.transaction(opened) as conn:
        pid = plan.create_plan(conn, REPO, doc(*decls), True)
        if pause:
            plan.pause_plan(conn, pid, "区切り")
        return lane.read_view(conn, pid)


THREE = [decl("a", [[1]]), decl("b", [[2]], touches=("src/b",)), decl("c", [[3]], touches=("src/c",))]


def test_machine_waits_without_the_lock_makes_every_wakeable_lane_wait_for_it_without_counting_each(opened, monkeypatch):
    """起動の排他を取れなければ、起動できるレーンをどれも lock の待ちにし、レーンごとには数えない。集計は数えて上限も載せる。"""
    view, rows = _view_rows(opened, THREE)
    monkeypatch.setattr(machine, "read_lanes", lambda cwd, plan_name, skip=(): machine.PlanLanes(f"{cwd}:{plan_name}", readable=False))
    real, skips = machine.count, []
    monkeypatch.setattr(machine, "count", lambda found, table, skip: skips.append(skip) or real(found, table, skip))
    waits, summary = plan.machine_waits(view, rows, {"x-0": _row()}, False)
    assert waits == {"a": LOCK_WAIT, "b": LOCK_WAIT, "c": LOCK_WAIT}
    assert skips == [""]
    assert summary == {"lanes": 1, "cap": 6, "unreadable": ["/other:q1"], "others": True, "error": None}


def test_machine_waits_without_the_lock_and_an_unreadable_list_still_waits_for_the_lock(opened):
    """一覧を読めなくても、排他を取れなければ自分の計画で数えた待ち（observe）でなく lock の待ちにする。"""
    view, rows = _view_rows(opened, THREE[:2])
    waits, summary = plan.machine_waits(view, rows, None, False)
    assert waits == {"a": LOCK_WAIT, "b": LOCK_WAIT}
    assert summary == {"lanes": 0, "cap": 6, "unreadable": [], "others": False, "error": None}


def test_machine_waits_without_the_lock_and_without_a_wakeable_lane_has_no_wait(opened):
    view, rows = _view_rows(opened, THREE[:1], pause=True)
    waits, summary = plan.machine_waits(view, rows, {"x-0": _row()}, False)
    assert waits == {} and summary == {"lanes": 1, "cap": 6, "unreadable": [], "others": False, "error": None}


def test_machine_waits_with_a_broken_cap_reports_the_cap_before_the_lock(opened, monkeypatch):
    """上限を読めなければ、排他を取れなくても待ちを載せず、集計の cap を null・error に文を載せる。"""
    view, rows = _view_rows(opened, THREE[:1])
    path = named_cap.path(identity.load().state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("broken", encoding="utf-8")
    waits, summary = plan.machine_waits(view, rows, {}, False)
    assert waits == {}
    assert summary["cap"] is None and "マシンの設定" in summary["error"]
    assert {k: summary[k] for k in ("lanes", "unreadable", "others")} == {"lanes": 0, "unreadable": [], "others": True}


def test_machine_waits_with_the_lock_counts_each_wakeable_lane_skipping_itself(opened, monkeypatch):
    """排他を取れれば、起動できるレーンごとに自分のラッパーを除いて数え、上限に当たるレーンだけを待ちにする。"""
    view, rows = _view_rows(opened, THREE[:2])
    named_cap.write(identity.load().state_dir, 2)
    real, skips = machine.count, []
    monkeypatch.setattr(machine, "count", lambda found, table, skip: skips.append(skip) or real(found, table, skip))
    monkeypatch.setattr(machine, "machine_plans", lambda own, table: [own])
    a = launch.wrapper_name(str(view.repo), view.name, "a")
    b = launch.wrapper_name(str(view.repo), view.name, "b")
    listed = {"x-0": _row(), a: _row(plan_name=view.name, cwd=str(view.repo))}
    waits, summary = plan.machine_waits(view, rows, listed, True)
    assert skips == ["", a, b]
    assert waits == {"b": {"reason": "machine-lanes", "machine_lanes": 2, "cap": 2, "unreadable": []}}
    assert summary == {"lanes": 2, "cap": 2, "unreadable": [], "others": True, "error": None}


def test_status_with_an_unreadable_list_waits_by_the_own_plan(opened, monkeypatch):
    named_cap.write(identity.load().state_dir, 1)
    with store.transaction(opened) as conn:
        pid = plan.create_plan(conn, REPO, doc(decl("a", [[1]]), decl("b", [[2]], touches=("src/b",))), True)
        view, _ = lane.read_plan(conn, pid)
        sid = store.create_machine(conn, ("sprint", REPO, "a-r1"), view.lanes["a"].machine_id, None, [])
        lane.start_row(conn, pid, "a", "r1", sid)
    found = liveness.Probes(wrapper_name=lambda name: f"w-{name}", wrappers=lambda: None, sprint=lambda sid: None)
    with store.transaction(opened) as conn:
        out = plan.status(conn, pid, datetime.now(UTC), found)
    b = next(i for i in out["items"] if i["lane"] == "b")
    assert b["machine_wait"]["reason"] == "observe" and b["machine_wait"]["machine_lanes"] == 1


def test_status_with_a_broken_cap_still_shows_the_plan(opened, monkeypatch):
    path = named_cap.path(identity.load().state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("broken", encoding="utf-8")
    out = _status(opened, monkeypatch, [decl("a", [[1]])], {})
    assert out["status"] == "ok" and "machine_wait" not in out["items"][0]
    assert out["metrics"]["machine"]["cap"] is None and "マシンの設定" in out["metrics"]["machine"]["error"]


def test_cap_reads_the_machine_setting_before_the_env_of_the_relay_hub(monkeypatch):
    assert machine.cap({}) == 6
    assert machine.cap({"NDF_RELAY_MAX_NAMED": "9"}) == 9
    named_cap.write(identity.load().state_dir, 4)
    assert machine.cap({"NDF_RELAY_MAX_NAMED": "9"}) == 4
    named_cap.write(identity.load().state_dir, None)
    with pytest.raises(named_cap.NamedCapError):
        machine.cap({"NDF_RELAY_MAX_NAMED": "0"})


# --- #4575: 同じ計画のレーンだけで上限に達したことを待ちの理由に載せる（決定 6・受け入れ条件 13） -------------------------


def test_4575_a_cap_filled_by_the_own_plan_alone_says_it_holds_until_the_cap_is_raised(monkeypatch):
    """3 レーンが実行中でラッパーが無い計画で上限を 2 にすると、どのレーンの待ちも own_only で、理由に起動できるようになる条件が載る。"""
    _all_listed(monkeypatch)
    own = machine.PlanLanes("plan:own", (("w-a", True), ("w-b", True), ("w-c", True)))
    named_cap.write(identity.load().state_dir, 2)
    for lane_wrapper in ("w-a", "w-b", "w-c"):
        got = machine.admitted(own, lane_wrapper, lambda: {}, lambda _held: {"ok": True, "detail": ""}, _place())
        assert got["waiting"]["own_only"] is True and got["waiting"]["reason"] == machine.RULE
        assert got["waiting"]["action"] == machine.RAISE_CAP and got["waiting"]["need_cap"] == 3
        assert "（数えた 2 本はどれもこの計画のレーン。" in got["detail"]
        assert "上限を 3 以上へ引き上げるまで起動できない" in got["detail"]


def _split(own, listed, skip, cap):
    """自分の計画 `own` だけを数えて、レーン `skip` の起動の内訳と対処を求める。"""
    return machine.own_only_split(machine.count([own], listed, skip), cap, own, listed)


def _seat(name, seat):
    """ラッパーが動いていない、計画 p6 のレーン `name` の登録簿の行（席 `seat`）。"""
    return {**_row(running=False, plan_name="p6", cwd="/own"), "name": name, "seat": seat}


def test_4575_the_own_only_detail_says_to_wait_when_the_lanes_without_a_wrapper_fit_the_cap():
    """上限 2 で、ラッパーが作業中のレーン 1 本とラッパーが動いていないレーン 1 本を数えたら、作業中のレーンが終えるのを待てばよい。"""
    own = machine.PlanLanes("plan:own", (("w-a", True), ("w-b", True), ("w-x", True)), plan="p6")
    parts = _split(own, {"w-a": _row(plan_name="p6", cwd="/own")}, "w-x", 2)
    got = machine.own_only_detail(parts, 2, 2)
    assert parts.action == machine.WAIT and parts.free == 1
    assert "ラッパーが作業中のレーン: w-a。" in got and "ラッパーも席も無く実行中の作業を持つレーン: w-b。" in got
    assert got.endswith("作業中のレーンか続きの起動が予定されたレーンのうち 1 本が作業を終えると起動できる）")


def test_4575_the_own_only_detail_says_to_raise_the_cap_when_the_lanes_without_a_wrapper_still_fill_it():
    """上限 1 で、作業中 1 本とラッパーが消えた 2 本を数えたら、作業中の 1 本が終えても残り 2 本が稼働中に数え続けられるので、上限を 3 以上にする。"""
    own = machine.PlanLanes("plan:own", (("w-a", True), ("w-b", True), ("w-c", True), ("w-x", True)), plan="p6")
    parts = _split(own, {"w-a": _row(plan_name="p6", cwd="/own")}, "w-x", 1)
    got = machine.own_only_detail(parts, 3, 1)
    assert (parts.action, parts.need_cap) == (machine.RAISE_CAP, 3)
    assert "ラッパーも席も無く実行中の作業を持つレーン: w-b, w-c。" in got
    assert "起動の許可が要る 2 本とこのレーンで上限 1 を超えるので、上限を 3 以上へ引き上げるまで起動できない" in got


def test_4575_a_lane_registered_before_seats_counts_as_seated_like_the_hub():
    """席を書く前のバージョンの登録（`seat` のキーが無い）は、役と計画が同じならハブが続きの起動を通すので席が残るレーンに数える。
    `seat` が null の登録は席が無い（#4575 の決定 6）。"""
    own = machine.PlanLanes("plan:own", (("w-a", True), ("w-b", True)), seats=(("w-b", "lane-b:r1"),), plan="p6", due=("w-b",))
    old = {k: v for k, v in _seat("w-b", None).items() if k != "seat"}
    assert _split(own, {"w-b": old}, "w-a", 1).action == machine.WAIT
    assert _split(own, {"w-b": _seat("w-b", None)}, "w-a", 1).need_cap == 2
    assert _split(own, {"w-b": {**old, "plan": "q9"}}, "w-a", 1).need_cap == 2


def test_4575_a_stalled_lane_without_a_seat_needs_the_admission_so_the_cap_must_be_raised():
    """上限 2 で a が待ち、b が停止状態で席が無く、c にラッパーも席も無ければ、b の復旧も起動の許可で a と c に塞がれるので、
    復旧ではなく上限を 3 以上へ引き上げる。"""
    own = machine.PlanLanes("plan:own", (("w-a", True), ("w-b", True), ("w-c", True)), plan="p6")
    parts = _split(own, {"w-b": {**_row(plan_name="p6", cwd="/own"), "state": "stalled", "seat": None}}, "w-a", 2)
    assert (parts.stuck, parts.bare, parts.action, parts.need_cap) == (("w-b",), ("w-c",), machine.RAISE_CAP, 3)


def test_4575_a_seated_lane_without_a_scheduled_launch_needs_a_resume_not_a_wait():
    """上限 1 で、席が残るがラッパーが消えた b に続きの起動が予定されていなければ、待っても稼働中の数は減らないので再開が要る。
    回答の後の next を待つなど起動が予定されていれば待てばよい。"""
    seats = (("w-b", "lane-b:r1"),)
    listed = {"w-b": _seat("w-b", "lane-b:r1")}
    idle = _split(machine.PlanLanes("plan:own", (("w-a", True), ("w-b", True)), seats=seats, plan="p6"), listed, "w-a", 1)
    due = _split(machine.PlanLanes("plan:own", (("w-a", True), ("w-b", True)), seats=seats, plan="p6", due=("w-b",)), listed, "w-a", 1)
    assert (idle.idle, idle.action) == (("w-b",), machine.RECOVER)
    assert (due.due, due.action) == (("w-b",), machine.WAIT)


def test_4575_the_reason_says_how_many_slots_must_free():
    """上限 1 を作業中の b と席が残る c が占めれば、稼働中のレーンが 2 本減る必要があり、そのことを理由に書く。"""
    own = machine.PlanLanes(
        "plan:own", (("w-a", True), ("w-b", True), ("w-c", True)), seats=(("w-c", "lane-c:r1"),), plan="p6", due=("w-c",)
    )
    parts = _split(own, {"w-b": _row(plan_name="p6", cwd="/own"), "w-c": _seat("w-c", "lane-c:r1")}, "w-a", 1)
    got = machine.own_only_detail(parts, 2, 1)
    assert (parts.free, parts.action) == (2, machine.WAIT)
    assert "起動には稼働中のレーンがあと 2 本減る必要がある。" in got and got.endswith("のうち 2 本が作業を終えると起動できる）")


def test_4575_a_lane_whose_seat_remains_frees_the_cap_so_the_cap_need_not_be_raised(monkeypatch):
    """上限 2 で、席の無い a が待ち、ラッパーの無い b と c を数えても、b に登録簿の席が残れば b は上限の判定を経ずに再開でき、
    終えれば稼働中の数が減るので、上限の引き上げを求めず待てばよいと書く。"""
    _all_listed(monkeypatch)
    seats = (("w-b", "lane-b:r1"), ("w-c", "lane-c:r1"))
    own = machine.PlanLanes("plan:own", (("w-a", True), ("w-b", True), ("w-c", True)), seats=seats, plan="p6", due=("w-b",))
    named_cap.write(identity.load().state_dir, 2)
    listed = {"w-b": _seat("w-b", "lane-b:r1")}
    got = machine.admitted(own, "w-a", lambda: listed, lambda _held: {"ok": True, "detail": ""}, _place())
    assert got["waiting"]["own_only"] is True and got["waiting"]["action"] == machine.WAIT and "need_cap" not in got["waiting"]
    assert (
        "席が残り、続きの起動が予定されているレーン: w-b。" in got["detail"]
        and "ラッパーも席も無く実行中の作業を持つレーン: w-c。" in got["detail"]
    )
    assert "引き上げ" not in got["detail"] and got["detail"].endswith("のうち 1 本が作業を終えると起動できる）")


def test_4575_a_seat_of_another_row_does_not_let_the_lane_resume_without_the_cap():
    """登録簿の席が実行中の行の席と違えば、続きの起動は断られるので、席が残るレーンに数えない。"""
    own = machine.PlanLanes("plan:own", (("w-a", True), ("w-b", True)), seats=(("w-b", "lane-b:r2"),), plan="p6")
    parts = _split(own, {"w-b": _seat("w-b", "lane-b:r1")}, "w-a", 1)
    assert parts.bare == ("w-b",) and (parts.action, parts.need_cap) == (machine.RAISE_CAP, 2)


def test_4575_a_scheduled_lane_refused_by_another_seat_shows_the_mismatch_instead_of_raising_the_cap():
    """上限 1 で a が待ち、動いている b の続きの起動が予定されていても、登録簿に別の行の席が残れば、ハブは `no-seat` を添えずに
    断り起動の許可へ進まないので、置き換えが要るレーンに数えず、登録の食い違いとして書く。b は食い違いを解くまで枠を占めるので、
    対象の無い復旧を求めず、食い違いを解くか上限を 2 以上へ引き上げると書く。"""
    own = machine.PlanLanes("plan:own", (("w-a", True), ("w-b", True)), seats=(("w-b", "lane-b:r2"),), plan="p6", due=("w-b",))
    listed = {"w-b": {**_row(plan_name="p6", cwd="/own"), "name": "w-b", "seat": "lane-b:r1"}}
    parts = _split(own, listed, "w-a", 1)
    got = machine.own_only_detail(parts, 1, 1)
    assert (parts.foreign, parts.blocked, parts.working, parts.action, parts.need_cap) == (("w-b",), (), (), machine.RESOLVE_SEAT, 2)
    assert "上限を変えても起動できず登録の食い違いを確かめる必要があるレーン: w-b。" in got
    assert "登録を実行中の作業の席に戻せば、そのレーンは上限の判定を経ずに続きを起動できるので、上限を変えなくても" in got
    assert "登録の席を空にした場合は、そのレーンも起動の許可が要るレーンに変わる。次の対処は修正後の内訳で決まるので、" in got
    assert "別の席が残るレーンをすべて空にした場合は、上限を 2 以上へ引き上げるまで起動できない。" in got
    # 有効な席に戻せば、b は作業中に数えられ、上限を変えずに待てばよい
    valid = _split(own, {"w-b": {**listed["w-b"], "seat": "lane-b:r2"}}, "w-a", 1)
    assert (valid.foreign, valid.working, valid.action, valid.need_cap) == ((), ("w-b",), machine.WAIT, None)
    # 席が空の登録は、ハブが `no-seat` を添えて断り許可から打ち直すので、置き換えが要るレーンに数え、上限の引き上げが要る
    empty = _split(own, {"w-b": {**listed["w-b"], "seat": None}}, "w-a", 1)
    assert (empty.foreign, empty.blocked, empty.action, empty.need_cap) == ((), ("w-b",), machine.RAISE_CAP, 2)


def test_4575_a_lane_with_another_seat_that_still_fits_the_cap_is_waited_for():
    """上限 2 で a が待ち、b に別の席が残り、c が作業中なら、b を足しても上限に収まるので、`resolve-seat` でなく待てばよい。"""
    own = machine.PlanLanes(
        "plan:own", (("w-a", True), ("w-b", True), ("w-c", True)), seats=(("w-b", "lane-b:r2"),), plan="p6", due=("w-b",)
    )
    listed = {"w-b": _seat("w-b", "lane-b:r1"), "w-c": {**_row(plan_name="p6", cwd="/own"), "name": "w-c"}}
    parts = _split(own, listed, "w-a", 2)
    assert (parts.foreign, parts.working, parts.action, parts.need_cap) == (("w-b",), ("w-c",), machine.WAIT, None)


def test_4575_a_used_up_continuing_launch_refused_by_another_seat_is_not_called_working():
    """実行中の計画で、b の回答の後の起動が別の席の確かめで断られて打ち直しの回数を使い切れば、b は予定から外れるが、続きの入力は
    届いていないので、ラッパーが動いていても作業中に数えず、登録の食い違いとして書く。中止を打ち直さないレーンには載せない。"""
    own = machine.PlanLanes("plan:own", (("w-a", True), ("w-b", True)), seats=(("w-b", "lane-b:r2"),), plan="p6", spent=("w-b",))
    listed = {"w-b": {**_seat("w-b", "lane-b:r1"), "running": True}}
    parts = _split(own, listed, "w-a", 1)
    got = machine.own_only_detail(parts, 1, 1)
    assert (parts.foreign, parts.spent, parts.working, parts.action, parts.need_cap) == (("w-b",), (), (), machine.RESOLVE_SEAT, 2)
    assert got.endswith(
        "先に登録の食い違いを解き、その後に「起動に失敗した」のリクエスト（区切りで止めた計画では再開した後に開く）を "
        "`ndf lanes request close` で閉じると、耐久ワークフローが続きの起動を打ち直す）"
    )


def test_4575_a_used_up_continuing_launch_whose_seat_is_fixed_waits_for_the_request_to_be_closed():
    """実行中の計画で、続きの起動を使い切った b の登録を有効な席に戻しても、「起動に失敗した」のリクエストを閉じるまで打ち直されないので、
    ラッパーが動いていても作業中に数えず、待つのでなく、リクエストを閉じる操作を案内する。席を空にした場合は、閉じた後の打ち直しも
    起動の許可を通るので、上限の引き上げが要る。"""
    own = machine.PlanLanes("plan:own", (("w-a", True), ("w-b", True)), seats=(("w-b", "lane-b:r2"),), plan="p6", spent=("w-b",))
    valid = _split(own, {"w-b": {**_seat("w-b", "lane-b:r2"), "running": True}}, "w-a", 1)
    got = machine.own_only_detail(valid, 1, 1)
    assert (valid.reopen, valid.foreign, valid.working, valid.action, valid.need_cap) == (("w-b",), (), (), machine.RECOVER, None)
    assert "「起動に失敗した」のリクエストを閉じるまで打ち直されないレーン: w-b。" in got
    assert "レーン w-b の「起動に失敗した」のリクエストを閉じて続きの起動を打ち直させる必要がある。" in got
    assert got.endswith(
        "。続きの起動を使い切ったレーン w-b は、「起動に失敗した」のリクエストを `ndf lanes request close` で閉じると、"
        "耐久ワークフローが続きの起動を打ち直す。リクエストが開いていれば、計画を止めたまま閉じてよい。区切りで止めた計画で"
        "リクエストがまだ書かれていなければ、再開した後に開く）"
    )
    empty = _split(own, {"w-b": {**_seat("w-b", None), "running": True}}, "w-a", 1)
    assert (empty.reopen, empty.working, empty.action, empty.need_cap) == (("w-b",), (), machine.RAISE_CAP, 2)


def test_4575_a_final_continuing_failure_is_not_told_to_be_retried_by_closing_the_request():
    """実行中の計画で、b の続きの起動が打ち直しても起動できない失敗で止まれば、リクエストを閉じても打ち直されず、この版では原因を
    除いても起動し直せない。上限 1 で a の起動を塞ぐのが席の残る b だけでも、復旧や再開では枠が空かないので、`recover` でなく
    a の起動に要る上限 2 への引き上げを案内し、閉じる案内も再開の指示もしない。"""
    own = machine.PlanLanes(
        "plan:own",
        (("w-a", True), ("w-b", True)),
        seats=(("w-b", "lane-b:r2"),),
        plan="p6",
        spent=("w-b",),
        final=("w-b",),
        names=(("w-a", "a"), ("w-b", "b")),
        keys=(("w-b", "next:s2:1", "req:3"),),
    )
    parts = _split(own, {"w-b": {**_seat("w-b", "lane-b:r2"), "running": True}}, "w-a", 1)
    got = machine.own_only_detail(parts, 1, 1)
    assert (parts.final, parts.reopen, parts.working, parts.action, parts.need_cap) == (("w-b",), (), (), machine.RAISE_CAP, 2)
    assert "リクエストを閉じて続きの起動を打ち直させる" not in got and "再開を指示する" not in got
    assert "上限を 2 以上へ引き上げるまで起動できない" in got
    assert got.endswith(
        "。続きの起動が打ち直しても同じになる失敗で止まったレーン w-b（計画のレーン b・起動のキー next:s2:1・リクエスト req:3） は、"
        "リクエストを閉じても打ち直されない。リクエストが開いていれば、計画を止めたまま理由を読んで原因を除く。区切りで止めた計画で"
        "リクエストがまだ書かれていなければ、再開した後に開く。原因を除いても、今の `ndf lanes run` の間は打ち直されない。この版の "
        "`ndf lanes start` は実行中の計画を断り、区切りで止めた計画を再開しても前の起動の記録は残る。前の起動の記録を忘れて起動し直す"
        "再開の指示は、`ndf lanes start` が実行中の計画に再開の指示を書く版で使える）"
    )


def test_4575_the_request_to_close_is_named_by_the_lane_in_the_plan_the_launch_key_and_the_request_id():
    """続きの起動を使い切ったレーンの、閉じるリクエストの案内には、ラッパーの名前に計画上のレーンの名前・打ち直す起動のキー・
    リクエストの ID を添える。同じレーンに古い `/goal` の失敗のリクエストが開いていても、閉じる対象を取り違えないためである。
    リクエストがまだ書かれていなければそう書き、閉じていれば閉じたリクエストと書いて、記録した理由を読む場所を添える。"""
    own = machine.PlanLanes(
        "plan:own",
        (("w-a", True), ("w-b", True)),
        seats=(("w-b", "lane-b:r2"),),
        plan="p6",
        spent=("w-b",),
        names=(("w-a", "a"), ("w-b", "b")),
        keys=(("w-b", "next:s2:1", "req:4"),),
    )
    parts = _split(own, {"w-b": {**_seat("w-b", "lane-b:r2"), "running": True}}, "w-a", 1)
    got = machine.own_only_detail(parts, 1, 1)
    assert "レーン w-b（計画のレーン b・起動のキー next:s2:1・リクエスト req:4） の「起動に失敗した」のリクエストを閉じて" in got
    unopened = replace(own, keys=(("w-b", "next:s2:1", ""),))
    got = machine.own_only_detail(_split(unopened, {"w-b": {**_seat("w-b", "lane-b:r2"), "running": True}}, "w-a", 1), 1, 1)
    assert "w-b（計画のレーン b・起動のキー next:s2:1・リクエストはまだ書かれていない）" in got
    shut = replace(own, closed=("req:4",))
    got = machine.own_only_detail(_split(shut, {"w-b": {**_seat("w-b", "lane-b:r2"), "running": True}}, "w-a", 1), 1, 1)
    assert "w-b（計画のレーン b・起動のキー next:s2:1・閉じたリクエスト req:4）" in got
    assert (
        "`ndf --output-format=json lanes status p6 --request <ID>` を実行し、`metrics.closed_requests` の同じ ID の行の `detail` で読む）"
        in got
    )


def test_4575_the_lanes_of_a_plan_give_the_open_request_of_the_used_up_launch_and_not_an_older_one():
    """`lanes_of` は、使い切った起動のキーを中身に持つ開いたリクエストの ID を添える。同じレーンの古い `/goal` の失敗のリクエストは
    選ばず、閉じたリクエストも選ばない。"""
    spec = lane.LaneSpec(name="b", machine_id="lane-b", kind="sprint", touches=("src/b",))
    requests = {
        "req:1": lane.Request("req:1", "b", {"kind": "launch_failed", "launch": "goal:s2"}, "レーン b を起動できない"),
        "req:2": lane.Request("req:2", "b", {"kind": "launch_failed", "launch": "next:s2:1"}, "レーン b を起動できない", closed="閉じた"),
        "req:3": lane.Request("req:3", "b", {"kind": "launch_failed", "launch": "next:s2:1"}, "レーン b を起動できない"),
    }
    view = lane.PlanView(
        machine_id="plan:own",
        name="p6",
        state="running",
        rules=(),
        formats={},
        ndf_version=None,
        lanes={"b": spec},
        requests=requests,
        repo=REPO,
    )
    own = machine.lanes_of(view, {"b": []}, spent=("b",), keys=(("b", "next:s2:1"),))
    assert own.keys == ((launch.view_wrapper(view, "b"), "next:s2:1", "req:3"),) and own.closed == ()


def test_4575_the_lanes_of_a_plan_give_the_closed_request_when_no_request_of_the_launch_is_open():
    """使い切った起動のキーのリクエストが閉じたものだけなら、その ID を添えて閉じたリクエストに数え、まだ書かれていないと書かない。
    照合する起動のキーが無ければ、リクエストを選ばない。"""
    spec = lane.LaneSpec(name="b", machine_id="lane-b", kind="sprint", touches=("src/b",))
    requests = {
        "req:2": lane.Request("req:2", "b", {"kind": "launch_failed", "launch": "next:s2:1"}, "上限の設定を読めない", closed="閉じた"),
    }
    view = lane.PlanView(
        machine_id="plan:own",
        name="p6",
        state="running",
        rules=(),
        formats={},
        ndf_version=None,
        lanes={"b": spec},
        requests=requests,
        repo=REPO,
    )
    own = machine.lanes_of(view, {"b": []}, spent=("b",), final=("b",), keys=(("b", "next:s2:1"),))
    assert own.keys == ((launch.view_wrapper(view, "b"), "next:s2:1", "req:2"),) and own.closed == ("req:2",)
    assert (machine.lanes_of(view, {"b": []}).keys, machine.lanes_of(view, {"b": []}).closed) == ((), ())


def test_4575_the_lanes_of_a_plan_do_not_give_a_past_closed_request_for_a_failure_not_reported_yet():
    """閉じて打ち直した起動が区切りで止めた計画で再び失敗し、知らせがまだ書かれていなければ（`pending`）、同じキーの前の失敗の
    閉じたリクエストを選ばず、ID を空（まだ書かれていない）にして、閉じたリクエストにも数えない。"""
    spec = lane.LaneSpec(name="b", machine_id="lane-b", kind="sprint", touches=("src/b",))
    requests = {
        "req:2": lane.Request("req:2", "b", {"kind": "launch_failed", "launch": "next:s2:1"}, "レーン b を起動できない", closed="閉じた"),
    }
    view = lane.PlanView(
        machine_id="plan:own",
        name="p6",
        state="paused",
        rules=(),
        formats={},
        ndf_version=None,
        lanes={"b": spec},
        requests=requests,
        repo=REPO,
    )
    own = machine.lanes_of(view, {"b": []}, spent=("b",), keys=(("b", "next:s2:1"),), pending=("next:s2:1",))
    assert own.keys == ((launch.view_wrapper(view, "b"), "next:s2:1", ""),) and own.closed == ()


def test_4575_a_final_lane_with_another_seat_keeps_its_slot_after_the_seat_is_restored():
    """上限 2 で a が待ち、b にラッパーも席も無く、c が打ち直しても同じになる失敗で止まったうえで別の席も残るなら、c の席を戻しても
    c は起動し直せず枠を占め続ける。そのため c は起動の許可が要る本数に入り、対処は `resolve-seat` でなく上限 3 への `raise-cap` になる。"""
    own = machine.PlanLanes(
        "plan:own",
        (("w-a", True), ("w-b", True), ("w-c", True)),
        seats=(("w-c", "lane-c:r2"),),
        plan="p6",
        spent=("w-c",),
        final=("w-c",),
    )
    parts = _split(own, {"w-c": {**_seat("w-c", "lane-c:r1"), "running": True}}, "w-a", 2)
    got = machine.own_only_detail(parts, 2, 2)
    assert (parts.foreign, parts.clash_final, parts.held, parts.action, parts.need_cap) == (("w-c",), ("w-c",), 0, machine.RAISE_CAP, 3)
    assert "登録の食い違いを確かめる必要があるレーンのうち w-c は、続きの起動が打ち直しても同じになる失敗でも止まっており" in got
    assert "上限を 3 以上へ引き上げるまで起動できない" in got


def test_4575_an_old_goal_failure_is_not_applied_after_the_next_of_the_same_work_started():
    """b の `/goal` の入れ直しが打ち直しても起動できない失敗で止まった後、回答の後の next を打ち直して起動でき、`row_resumed` で
    b が回答の後の続きを待つ作業から外れても、古い `/goal` の失敗で b を使い切ったと数えない。上限 1 で a が待つとき、b は作業中に
    数えられ、対処は待てば進む `wait` になる。"""
    pol = Policy(poll=5, attempts=1)
    running = [("a", "r1", "s1"), ("b", "r1", "s2")]
    snap = run_decide.Snapshot.of(run_decide.snapshot("running", False, [], running, [], [("a", "r1", "s1", 1)]))
    history = (
        run_decide.LaunchTry("b", "r1", "goal:s2", False, "上限の設定を読めない"),
        run_decide.LaunchTry("b", "r1", "next:s2:1", True, "起動した"),
    )
    state = RunState(snapshot=snap, failed=("goal:s2",), final=("goal:s2",), history=history)
    (act,) = run_decide._candidates(state, pol)
    assert act == Launch("a", "r1", resume="s1", seq=1) and (act.spent, act.final, act.keys) == ((), (), ())
    own = machine.PlanLanes(
        "plan:own", (("w-a", True), ("w-b", True)), seats=(("w-b", "lane-b:r1"),), plan="p6", spent=act.spent, final=act.final
    )
    parts = _split(own, {"w-b": {**_seat("w-b", "lane-b:r1"), "running": True}}, "w-a", 1)
    assert (parts.working, parts.final, parts.action) == (("w-b",), (), machine.WAIT)


def test_4575_closing_the_request_of_a_seatless_used_up_lane_is_not_offered_to_free_the_cap():
    """上限 2 で a が待ち、b は席が残るが続きの起動が予定されず、c は席が無く続きの起動を使い切ったとき、c のリクエストを閉じても
    c の打ち直しは a と起動を塞ぎ合うので、稼働中の数を減らす操作の選択肢にはリクエストを閉じることを含めず、b の再開を含める。"""
    own = machine.PlanLanes(
        "plan:own", (("w-a", True), ("w-b", True), ("w-c", True)), seats=(("w-b", "lane-b:r1"),), plan="p6", spent=("w-c",)
    )
    parts = _split(own, {"w-b": _seat("w-b", "lane-b:r1")}, "w-a", 2)
    got = machine.own_only_detail(parts, 2, 2)
    assert (parts.idle, parts.reopen, parts.seated_reopen, parts.action) == (("w-b",), ("w-c",), (), machine.RECOVER)
    assert "席が残るレーンを再開する必要がある。" in got and "リクエストを閉じて続きの起動を打ち直させる" not in got


def test_4575_a_lane_with_another_seat_is_named_with_its_lane_in_the_plan():
    """登録簿に別の席が残るレーンは、ラッパーの名前に計画上のレーンの名前を添えて載せる（`ndf lanes status` の行を探せるように）。"""
    own = machine.PlanLanes(
        "plan:own",
        (("w-a", True), ("w-b", True)),
        seats=(("w-b", "lane-b:r2"),),
        plan="p6",
        due=("w-b",),
        names=(("w-a", "a"), ("w-b", "b")),
    )
    parts = _split(own, {"w-b": _seat("w-b", "lane-b:r1")}, "w-a", 1)
    assert "上限を変えても起動できず登録の食い違いを確かめる必要があるレーン: w-b（計画のレーン b）。" in machine.own_only_detail(
        parts, 1, 1
    )


def test_4575_a_stalled_wrapper_whose_seat_remains_and_whose_launch_is_scheduled_is_waited_for():
    """上限 1 で a が待ち、b のラッパーが停止状態でも、席が残り続きの起動が予定されていれば、ハブは席を確かめるときにラッパーの稼働を
    見ずに置き換えるので、復旧を求めず待てばよい。"""
    own = machine.PlanLanes("plan:own", (("w-a", True), ("w-b", True)), seats=(("w-b", "lane-b:r1"),), plan="p6", due=("w-b",))
    listed = {"w-b": {**_row(plan_name="p6", cwd="/own"), "name": "w-b", "state": "stalled", "seat": "lane-b:r1"}}
    parts = _split(own, listed, "w-a", 1)
    assert (parts.due, parts.stalled, parts.action) == (("w-b",), (), machine.WAIT)


def test_4575_a_stalled_wrapper_is_not_called_working_and_needs_recovery(monkeypatch):
    """上限 2 で、停止状態のラッパーが錠を持つレーン 1 本とラッパーの無いレーン 1 本を数えたら、作業中とは書かず、
    停止状態のレーンの復旧が要ると書く。"""
    _all_listed(monkeypatch)
    own = machine.PlanLanes("plan:own", (("w-a", True), ("w-b", True), ("w-c", True)), seats=(("w-b", "lane-b:r1"),), plan="p6")
    named_cap.write(identity.load().state_dir, 2)
    listed = {"w-b": {**_row(plan_name="p6", cwd="/own"), "state": "stalled", "seat": "lane-b:r1"}}
    got = machine.admitted(own, "w-a", lambda: listed, lambda _held: {"ok": True, "detail": ""}, _place())
    assert got["waiting"]["action"] == machine.RECOVER
    assert (
        "ラッパーが作業中のレーン: なし。" in got["detail"] and "復旧すれば上限の判定を経ずに続きを起動できるレーン: w-b。" in got["detail"]
    )
    assert got["detail"].endswith(
        "停止状態のレーンを復旧するか、作業の無いラッパーを止めるか、席が残るレーンを再開する必要がある。"
        "作業を終えたレーンと止めた作業の無いラッパーが、あわせて 1 本になると起動できる）"
    )


def test_4575_a_lane_of_another_plan_in_the_count_is_not_own_only(monkeypatch):
    _all_listed(monkeypatch)
    own = machine.PlanLanes("plan:own", (("w-a", True), ("w-b", True)))
    named_cap.write(identity.load().state_dir, 2)
    got = machine.admitted(own, "w-a", lambda: {"o-a": _row()}, lambda _held: {"ok": True, "detail": ""}, _place())
    assert "own_only" not in got["waiting"] and "どれもこの計画のレーン" not in got["detail"]


def test_4575_an_unreadable_list_does_not_say_own_only():
    own = machine.PlanLanes("plan:own", (("w-a", True), ("w-b", True)))
    named_cap.write(identity.load().state_dir, 1)
    got = machine.admitted(own, "w-a", lambda: None, lambda _held: {"ok": True, "detail": ""}, _place())
    assert got["waiting"]["reason"] == machine.OBSERVE and "own_only" not in got["waiting"]


def test_4575_the_wait_values_ignore_which_lanes_fill_the_cap():
    """理由・本数・上限・対処が同じなら、内訳の名前が入れ替わっても比べる値は同じで、対処が変われば違う。"""
    got = machine.Count(2, ("w-b", "w-c"), ())
    one = machine.waiting(machine.RULE, got, 2, machine.Split(("w-b",), (), (), (), (), ("w-c",), 1, machine.WAIT))
    two = machine.waiting(machine.RULE, got, 2, machine.Split(("w-c",), (), (), (), (), ("w-b",), 1, machine.WAIT))
    raised = machine.waiting(machine.RULE, got, 2, machine.Split((), (), (), (), (), ("w-b", "w-c"), 1, machine.RAISE_CAP, 3))
    assert one["detail"] != two["detail"]
    assert machine.wait_values(one["waiting"]) == machine.wait_values(two["waiting"])
    assert machine.wait_values(one["waiting"]) != machine.wait_values(raised["waiting"])


def test_4575_a_stalled_wrapper_without_a_running_row_is_stopped_not_counted_for_the_cap():
    """上限 1 で a が待ち、b の前の行が完了して次の行が未着手で、停止状態のラッパーだけが枠を占めれば、b のラッパーを止めるだけで
    枠が空くので、上限の引き上げを求めず、作業の無いラッパーとして書く。"""
    own = machine.PlanLanes("plan:own", (("w-a", True), ("w-b", False)), plan="p6")
    parts = _split(own, {"w-b": {**_row(plan_name="p6", cwd="/own"), "state": "stalled", "seat": None}}, "w-a", 1)
    got = machine.own_only_detail(parts, 1, 1)
    assert (parts.stray, parts.stuck, parts.action, parts.need_cap) == (("w-b",), (), machine.RECOVER, None)
    assert "ラッパーを止めるだけで枠が空くレーン: w-b。" in got
    # 止めた時点で 1 本空くので、ほかの作業の完了を待つとは書かない（文末の全体で確かめる）
    assert got.endswith(
        "作業中のレーンと続きの起動が予定されたレーンだけでは 1 本空かないので、停止状態のレーンを復旧するか、作業の無いラッパーを止めるか、"
        "席が残るレーンを再開する必要がある。作業を終えたレーンと止めた作業の無いラッパーが、あわせて 1 本になると起動できる）"
    )
    assert "本が作業を終えると起動できる" not in got


def test_4575_running_wrappers_that_need_a_replacement_to_get_the_cancel_are_not_called_working():
    """上限 1 で、回答待ちの a と b のラッパーがともに動いたまま席が空の計画を中止すると、どちらの中止の入力も起動の許可を通した
    置き換えでしか届かず、互いに塞ぎ合うので、待つのではなく上限を 2 以上へ引き上げると書く（a と b のどちらの起動でも同じ）。"""
    own = machine.PlanLanes("plan:own", (("w-a", True), ("w-b", True)), plan="p6", due=("w-a", "w-b"), cancelled=True)
    listed = {name: {**_row(plan_name="p6", cwd="/own"), "name": name, "seat": None} for name in ("w-a", "w-b")}
    for lane_wrapper, other in (("w-a", "w-b"), ("w-b", "w-a")):
        parts = _split(own, listed, lane_wrapper, 1)
        got = machine.own_only_detail(parts, 1, 1)
        assert (parts.working, parts.blocked, parts.action, parts.need_cap) == ((), (other,), machine.RAISE_CAP, 2)
        assert "ラッパーが作業中のレーン: なし。" in got and f"置き換える必要があるレーン: {other}。" in got
        assert "起動の許可が要る 1 本とこのレーンで上限 1 を超えるので、上限を 2 以上へ引き上げるまで起動できない）" in got


def test_4575_a_running_wrapper_whose_seat_remains_still_works_through_its_continuing_launch():
    """席が残るラッパーは、続きの起動が予定されていても上限の判定を経ずに置き換えられるので、作業中に数え、待てばよい。"""
    own = machine.PlanLanes("plan:own", (("w-a", True), ("w-b", True)), seats=(("w-b", "lane-b:r1"),), plan="p6", due=("w-a", "w-b"))
    listed = {"w-b": {**_row(plan_name="p6", cwd="/own"), "name": "w-b", "seat": "lane-b:r1"}}
    parts = _split(own, listed, "w-a", 1)
    assert (parts.working, parts.blocked, parts.action) == (("w-b",), (), machine.WAIT)


def test_4575_a_cancel_that_used_up_its_attempts_is_counted_for_raising_the_cap():
    """中止した計画で、上限 1 を b が占め、b の中止の起動が打ち直しの回数を使い切れば、b はこの `ndf lanes run` の間は中止を
    打ち直されず、中止した計画は再開もできないので、上限を 2 以上へ引き上げ、終わった後に `ndf lanes run` を打ち直すと書く。
    b のラッパーが動いていても、席が残っていても同じで、作業中とは書かない。リクエストを閉じる・再開するとは案内しない。"""
    seats = (("w-b", "lane-b:r1"),)
    own = machine.PlanLanes(
        "plan:own", (("w-a", True), ("w-b", True)), seats=seats, plan="p6", due=("w-a",), cancelled=True, spent=("w-b",)
    )
    rested = _seat("w-b", "lane-b:r1")
    for row in (rested, {**rested, "running": True}, {**rested, "running": True, "seat": None}):
        parts = _split(own, {"w-b": row}, "w-a", 1)
        got = machine.own_only_detail(parts, 1, 1)
        assert (parts.spent, parts.working, parts.idle, parts.action, parts.need_cap) == (("w-b",), (), (), machine.RAISE_CAP, 2)
        assert "この `ndf lanes run` が終わるまで中止を打ち直さないレーン: w-b。" in got
        assert got.endswith(
            "上限を 2 以上へ引き上げるまで起動できない。中止の起動を使い切ったレーンは、現在の `ndf lanes run` が "
            "`cancel_failed` で終わった後に、`ndf lanes run p6` を打ち直すと中止を試し直す）"
        )
        assert "再開" not in got


def test_4575_a_lane_with_another_seat_fills_the_cap_raised_for_the_lanes_needing_the_admission():
    """上限 1 で a が中止を待ち、b に別の席が残り、c にラッパーも席も無ければ、上限を 2 にしても b と c が枠を占めるので、要る上限は
    b も足した 3 で、食い違いを解けば 2 で足りると書く。"""
    own = machine.PlanLanes(
        "plan:own",
        (("w-a", True), ("w-b", True), ("w-c", True)),
        seats=(("w-b", "lane-b:r2"),),
        plan="p6",
        due=("w-a", "w-b"),
        cancelled=True,
    )
    parts = _split(own, {"w-b": _seat("w-b", "lane-b:r1")}, "w-a", 1)
    got = machine.own_only_detail(parts, 2, 1)
    assert (parts.foreign, parts.bare, parts.action, parts.need_cap) == (("w-b",), ("w-c",), machine.RAISE_CAP, 3)
    assert "登録簿に別の作業の席が残る 1 本も合わせて、上限を 3 以上へ引き上げるまで起動できない。" in got
    assert "登録を実行中の作業の席に戻せば、そのレーンは上限の判定を経ずに続きを起動できるので、要る上限は 2 になる。" in got
    assert "登録の席を空にした場合は、そのレーンも起動の許可が要るレーンに変わるので、要る上限は 3 のままである" in got
    # 席を空にすると b は起動の許可が要るレーンに移るだけで、要る上限は 3 のまま
    empty = _split(own, {"w-b": _seat("w-b", None)}, "w-a", 1)
    assert (empty.foreign, empty.bare, empty.action, empty.need_cap) == ((), ("w-b", "w-c"), machine.RAISE_CAP, 3)


def test_4575_the_wait_values_change_when_a_lane_with_another_seat_also_uses_up_its_cancel():
    """上限 1 で a が中止を待ち、b に別の席が残り、c にラッパーも席も無いとき、b の中止の起動が使い切られても対処と要る上限は
    同じだが、打ち直す前に食い違いを解く案内に変わるので、比べる値も変わる。"""
    seats = (("w-b", "lane-b:r2"),)
    lanes = (("w-a", True), ("w-b", True), ("w-c", True))
    before = machine.PlanLanes("plan:own", lanes, seats=seats, plan="p6", due=("w-a", "w-b"), cancelled=True)
    after = machine.PlanLanes("plan:own", lanes, seats=seats, plan="p6", due=("w-a",), cancelled=True, spent=("w-b",))
    listed = {"w-b": _seat("w-b", "lane-b:r1")}
    got = machine.count([before], listed, "w-a")
    one, two = (machine.waiting(machine.RULE, got, 1, _split(own, listed, "w-a", 1)) for own in (before, after))
    assert (one["waiting"]["action"], one["waiting"]["need_cap"]) == (two["waiting"]["action"], two["waiting"]["need_cap"])
    assert machine.wait_values(one["waiting"]) != machine.wait_values(two["waiting"])
    assert "打ち直す前に登録の食い違いを解く必要がある" in two["detail"]


def test_4575_a_spent_cancel_whose_registry_holds_another_seat_keeps_both_facts():
    """中止の起動を使い切った b の登録簿に別の席が残れば、打ち直さないことと別の席が残ることの両方を書き、打ち直しても断られるので
    先に食い違いを解くよう書く。打ち直しで試し直せるとは書かない。"""
    own = machine.PlanLanes(
        "plan:own", (("w-a", True), ("w-b", True)), seats=(("w-b", "lane-b:r2"),), plan="p6", due=("w-a",), cancelled=True, spent=("w-b",)
    )
    parts = _split(own, {"w-b": _seat("w-b", "lane-b:r1")}, "w-a", 1)
    got = machine.own_only_detail(parts, 1, 1)
    assert (parts.spent, parts.foreign, parts.action, parts.need_cap) == (("w-b",), ("w-b",), machine.RAISE_CAP, 2)
    assert "中止を打ち直さないレーン: w-b。" in got and "登録の食い違いを確かめる必要があるレーン: w-b。" in got
    assert "`ndf lanes run p6` を打ち直しても中止が席の確かめで断られる。打ち直す前に登録の食い違いを解く必要がある。" in got
    assert "リクエスト" not in got


def test_4575_a_spent_cancel_is_guided_even_when_the_others_are_waited_for():
    """上限 2 で a が中止を待ち、b は中止の起動を使い切って別の席が残り、c は有効な席で中止の起動が予定されていれば、対処は待つだが、
    b を打ち直す前に食い違いを解く案内も書く。"""
    own = machine.PlanLanes(
        "plan:own",
        (("w-a", True), ("w-b", True), ("w-c", True)),
        seats=(("w-b", "lane-b:r2"), ("w-c", "lane-c:r1")),
        plan="p6",
        due=("w-a", "w-c"),
        cancelled=True,
        spent=("w-b",),
    )
    listed = {"w-b": _seat("w-b", "lane-b:r1"), "w-c": _seat("w-c", "lane-c:r1")}
    parts = _split(own, listed, "w-a", 2)
    got = machine.own_only_detail(parts, 2, 2)
    assert (parts.spent, parts.foreign, parts.clash, parts.due, parts.action) == (("w-b",), ("w-b",), ("w-b",), ("w-c",), machine.WAIT)
    assert "1 本が作業を終えると起動できる。中止の起動を使い切った" in got
    # 食い違いを解いても今の `ndf lanes run` の間は打ち直さないので、打ち直す時期も書く
    assert got.endswith(
        "打ち直す前に登録の食い違いを解く必要がある。解いた後も、現在の `ndf lanes run` が "
        "`cancel_failed` で終わった後に、`ndf lanes run p6` を打ち直すと中止を試し直す）"
    )


def test_4575_the_wait_values_change_when_the_lanes_in_both_groups_change():
    """上限 1 で a が中止を待ち、b が中止の起動を使い切り、c に別の席が残る状態から、b にも別の席が残り、c の席を空にすると、
    別の席が残る本数と使い切った本数はどちらも 1 で、対処と要る上限も同じだが、両方に載る本数が変わるので比べる値は変わる。"""
    lanes = (("w-a", True), ("w-b", True), ("w-c", True))
    own = machine.PlanLanes(
        "plan:own", lanes, seats=(("w-b", "lane-b:r2"), ("w-c", "lane-c:r2")), plan="p6", due=("w-a", "w-c"), cancelled=True, spent=("w-b",)
    )
    before = {"w-b": _seat("w-b", "lane-b:r2"), "w-c": _seat("w-c", "lane-c:r1")}
    after = {"w-b": _seat("w-b", "lane-b:r1"), "w-c": _seat("w-c", None)}
    one, two = (
        machine.waiting(machine.RULE, machine.count([own], listed, "w-a"), 1, _split(own, listed, "w-a", 1)) for listed in (before, after)
    )
    keys = ("action", "need_cap", "foreign_lanes", "spent_lanes")
    assert [one["waiting"][k] for k in keys] == [two["waiting"][k] for k in keys] == [machine.RAISE_CAP, 3, 1, 1]
    assert (one["waiting"]["clash_lanes"], two["waiting"]["clash_lanes"]) == (0, 1)
    assert machine.wait_values(one["waiting"]) != machine.wait_values(two["waiting"])


def test_4575_the_split_reuses_the_running_wrappers_the_count_judged(monkeypatch):
    """内訳はラッパーの稼働を数えたときの判定から引き継ぎ、一覧の行を判定し直さない。"""
    seen = Counter()
    real = liveness.wrapper_running

    def judged(row):
        seen[row["name"]] += 1
        return real(row)

    monkeypatch.setattr(liveness, "wrapper_running", judged)
    own = machine.PlanLanes("plan:own", (("w-a", True), ("w-b", True), ("w-c", True)), plan="p6")
    listed = {name: {**_row(plan_name="p6", cwd="/own"), "name": name} for name in ("w-b", "w-c")}
    held = machine.over_cap(machine.count([own], listed, "w-a"), 1, True, own, listed)
    assert held is not None and held["waiting"]["own_only"] is True
    assert seen == Counter({"w-b": 1, "w-c": 1})
