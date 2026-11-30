"""レーンの触る場所の観測（#4295）。締め切りは時計・接続・スレッドを差し替えて確かめ、実時間の待ちを入れない。"""

from __future__ import annotations

import fcntl
import json
import threading
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from ndf.core import durable
from ndf.progress import lane, model, plan, store, store_deadline
from ndf.progress.plan import run_decide, touches
from ndf.progress.plan import touches_decide as decide
from plan_decls import REPO
from plan_decls import decl as _decl
from plan_decls import doc as _doc

# --- 観測の DB の操作の締め切り -------------------------------------------------------------


class Clock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch):
    found = Clock()
    monkeypatch.setattr(store_deadline, "time", SimpleNamespace(monotonic=found))
    return found


@pytest.fixture
def sqlite_url(root):
    url = store.default_url(root)
    durable.prepare_store(root)
    store.open_store(url, root).close()
    return url


def _machine(conn, name="s1"):
    return store.create_machine(
        conn, ("sprint", "r", name), None, {"stages": []}, [model.EventDraft("created", "conductor", "実装", rev=1)]
    )


def _pragmas(monkeypatch):
    """接続に打った busy_timeout の値（ミリ秒）を打った順に集める。"""
    seen: list[int] = []
    original = store._sqlite_engine

    def recording(path, until=None):
        engine = original(path, until)

        @sa.event.listens_for(engine, "connect")
        def _read(raw, _record):
            seen.append(raw.execute("PRAGMA busy_timeout").fetchone()[0])

        return engine

    monkeypatch.setattr(store, "_sqlite_engine", recording)
    return seen


def test_sqlite_connections_get_the_remaining_time_as_busy_timeout(root, sqlite_url, clock, monkeypatch):
    seen = _pragmas(monkeypatch)
    with store.open_existing(sqlite_url, root, deadline=clock.now + 10) as st:
        clock.now += 4

        def body(conn):
            return _machine(conn)

        assert store.run_within(st, body, clock.now + 3)
    assert seen == [10_000, 3_000]


def test_a_passed_deadline_starts_nothing(root, sqlite_url, clock):
    with pytest.raises(store.StoreBusy):
        store.open_existing(sqlite_url, root, deadline=clock.now)
    with store.open_existing(sqlite_url, root, deadline=clock.now + 10) as st:
        ran = []
        with pytest.raises(store.StoreBusy):
            store.run_within(st, ran.append, clock.now - 1)
    assert not ran


@pytest.mark.parametrize("target", ["state", "db"])
def test_an_exclusive_lock_is_not_waited_for(root, sqlite_url, clock, target):
    durable.release_store(root)
    path = durable.locks.store_lock_path(root) if target == "state" else root / f"{store.DB_NAME}.lock"
    with open(path, "a") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        with pytest.raises(store.StoreBusy):
            store.open_existing(sqlite_url, root, deadline=clock.now + 10)


def _can_lock_exclusively(root) -> bool:
    with open(durable.locks.store_lock_path(root), "a") as handle:
        return durable.locks.try_flock(handle, fcntl.LOCK_EX)


def test_a_peer_store_lock_is_released_on_close(root, sqlite_url):
    durable.release_store(root)
    with store.open_existing(sqlite_url, root, keep=False):
        assert not _can_lock_exclusively(root)
    assert _can_lock_exclusively(root)


def test_an_own_store_lock_stays_after_a_peer_style_read(root, sqlite_url):
    durable.release_store(root)
    store.open_existing(sqlite_url, root).close()
    store.open_existing(sqlite_url, root, keep=False).close()
    assert not _can_lock_exclusively(root)
    durable.release_store(root)


def test_budget_grows_with_the_postgresql_hosts(root):
    assert store.budget(store.default_url(root), 2) == 2
    assert store.budget("postgresql://u@h1:5432/db", 2) == 6
    assert store.budget("postgresql://u@h1:5432,h2:5432/db", 2) == 10
    assert store.budget("postgresql://u@/db?host=h1&host=h2", 2) == 10


def test_deadline_timeouts_are_busy_only_for_bounded_operations():
    shown = SimpleNamespace(engine=sa.create_engine("sqlite://"))
    timeout = type("ConnectionTimeout", (Exception,), {})("t")
    canceled = type("QueryCanceled", (Exception,), {"sqlstate": "57014"})("c")
    for orig in (timeout, canceled):
        with pytest.raises(store.StoreBusy), store._translated(shown, bounded=True):
            raise sa.exc.OperationalError("q", None, orig)
    with pytest.raises(store.StoreUnreachable), store._translated(shown):
        raise sa.exc.OperationalError("q", None, timeout)


# --- PostgreSQL の使い捨てのスレッド（接続とソケットは偽物） -------------------------------------


@pytest.fixture
def threads(monkeypatch):
    """置き去りの数えを空にし、取り消しの後の猶予を 0 にする。テストの終わりに止めた偽物を放す。"""
    for name in ("_abandoned", "_cancelling", "_killing"):
        monkeypatch.setattr(store_deadline, name, {})
    monkeypatch.setattr(store_deadline, "GRACE", 0)
    release = threading.Event()
    yield release
    release.set()


class FakeRaw:
    """置き去りになる接続。`cancelled` は取り消しを受けた回数。"""

    def __init__(self):
        self.cancelled = 0
        self.pgconn = SimpleNamespace(socket=-1)

    def cancel_safe(self, timeout):
        self.cancelled += 1


def _stuck(release: threading.Event, raw: FakeRaw):
    """接続を覚えた後、`release` まで戻らない操作。"""

    def work():
        store_deadline._current.op.session = store_deadline.Session(raw, {"application_name": "m"}, "h", "10.0.0.2", 5432, 77)
        release.wait()

    return work


def _short() -> float:
    return store_deadline.time.monotonic() + 0.05


def _settle(key="k"):
    for running in (store_deadline._cancelling, store_deadline._killing):
        if key in running:
            running[key].join(1)


def _terminating(monkeypatch, answer):
    sent: list = []

    class Conn:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, sql, params):
            sent.append(params)
            return SimpleNamespace(fetchone=lambda: answer)

    def connect(**params):
        sent.append(params)
        return Conn()

    monkeypatch.setattr(store_deadline, "_kill_connection", connect)
    return sent


def test_a_stuck_operation_is_cancelled_and_its_session_terminated(monkeypatch, threads):
    sent, raw = _terminating(monkeypatch, (True,)), FakeRaw()
    with pytest.raises(store_deadline.Expired):
        store_deadline.run("k", _stuck(threads, raw), _short())
    _settle()
    params, target = sent
    assert raw.cancelled == 1 and target == (77, "m")
    assert (params["hostaddr"], params["port"], params["connect_timeout"]) == ("10.0.0.2", 5432, 2)
    assert {"keepalives", "tcp_user_timeout", "options"} <= set(params)
    # 終了を確かめたので次の操作は始まり、それも置き去りになると 3 本目は始めない
    with pytest.raises(store_deadline.Expired):
        store_deadline.run("k", _stuck(threads, raw), _short())
    ran = []
    with pytest.raises(store_deadline.Expired, match="残っている"):
        store_deadline.run("k", lambda: ran.append(1), _short())
    assert not ran


@pytest.mark.parametrize("answer", [(False,), None])
def test_an_unconfirmed_termination_is_logged_and_blocks_the_peer(monkeypatch, threads, caplog, answer):
    _terminating(monkeypatch, answer)
    with pytest.raises(store_deadline.Expired):
        store_deadline.run("k", _stuck(threads, FakeRaw()), _short())
    _settle()
    assert "確かめられない" in caplog.text
    with pytest.raises(store_deadline.Expired, match="残っている"):
        store_deadline.run("k", lambda: None, _short())


def test_a_hanging_cancel_does_not_hold_the_caller_or_the_termination(monkeypatch, threads):
    sent, raw = _terminating(monkeypatch, (True,)), FakeRaw()
    raw.cancel_safe = lambda timeout: threads.wait()
    with pytest.raises(store_deadline.Expired):
        store_deadline.run("k", _stuck(threads, raw), _short())
    store_deadline._killing["k"].join(1)
    assert sent[-1] == (77, "m")


def test_a_result_and_an_error_come_back_to_the_caller(threads):
    assert store_deadline.run("k", lambda: 3, _short() + 5) == 3
    with pytest.raises(ValueError, match="x"):
        store_deadline.run("k", lambda: (_ for _ in ()).throw(ValueError("x")), _short() + 5)


def test_no_statement_or_commit_is_sent_after_the_deadline(tmp_path, clock, threads):
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'x.sqlite'}")
    with engine.begin() as conn:
        conn.exec_driver_sql("CREATE TABLE t (v INTEGER)")
    store_deadline.guard_statements(engine)

    def work():
        with engine.begin() as conn:
            conn.exec_driver_sql("INSERT INTO t VALUES (1)")
            clock.now += 100  # 締め切りが文と文の間に来る

    with pytest.raises(store_deadline.Expired):
        store_deadline.run("k", work, clock.now + 50)
    with engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT count(*) FROM t").scalar() == 0


def test_bounded_connections_carry_the_mark_and_the_server_limits():
    params = store_deadline.connect_params({"options": "-c a=1", "dbname": "d"}, 60)
    assert params["connect_timeout"] == 2
    assert params["application_name"].startswith("ndf-touches-")
    assert params["options"] == "-c a=1 -c idle_in_transaction_session_timeout=60000 -c statement_timeout=60000"


def test_run_within_on_postgresql(pg_url, root):
    """実際の接続で、締め切りのある開き方と追記が通る。"""
    durable.prepare_store(root)
    store.open_store(pg_url, root).close()
    far = store_deadline.time.monotonic() + 30
    with store.open_existing(pg_url, root, deadline=far) as st:
        made = store.run_within(st, _machine, far)
        assert store.run_within(st, lambda conn: store.last_seq(conn, made), far) == 1


# --- 判断（touches_decide・run_decide・rules） --------------------------------------------------


def _pull(number, base="sprint/a", head="unit", repo="o/r", head_repo="o/r", sha="s1", updated=None):
    return decide.Pull(repo, number, base, head, head_repo, sha, updated or datetime(2026, 11, 1, tzinfo=UTC))


def test_a_pull_goes_to_one_row_by_the_order_of_the_four_rules():
    a = decide.RowTarget("o/r", design_pr=3, branch="sprint/a", sprint_branch="sprint/a")
    b = decide.RowTarget("o/r", pulls=frozenset({("o/r", 1)}), branch="sprint/b", sprint_branch="sprint/b")
    rows = {("a", "r1"): a, ("b", "r1"): b}
    pulls = [_pull(1), _pull(3, base="sprint/b"), _pull(4, base="sprint/b", head="sprint/a"), _pull(5, base="sprint/b")]
    got = decide.assign_pulls(pulls, rows)
    assert {k: [p.number for p in v] for k, v in got.items()} == {("b", "r1"): [1, 5], ("a", "r1"): [3, 4]}
    assert decide.assign_pulls(pulls, dict(reversed(list(rows.items())))) == got
    # フォークの同じ名前のブランチは振り分けない
    assert decide.assign_pulls([_pull(9, base="main", head="sprint/a", head_repo="fork/r")], rows) == {}


def test_ended_rows_are_fetched_first_and_the_last_observation_needs_all_three():
    old, new = datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 11, 2, tzinfo=UTC)
    waiting = [decide.Pending(("a", "r1"), _pull(1, updated=old)), decide.Pending(("b", "r1"), _pull(2, updated=new), ended=True)]
    assert [p.pull.number for p in decide.pick_unread(waiting, 2)] == [2, 1] and len(decide.pick_unread(waiting, 1)) == 1
    assert decide.is_final(True, new, new, 0)
    assert not decide.is_final(True, old, new, 0) and not decide.is_final(True, new, None, 0)
    assert not decide.is_final(False, new, new, 0) and not decide.is_final(True, new, new, 1)
    assert decide.relist_confirms([], new) and decide.relist_confirms([new] * 99, new)
    assert not decide.relist_confirms([new] * 100, new) and decide.relist_confirms([old] + [new] * 99, new)
    assert decide.counted_failures(0, True, 3) == (1, False) and decide.counted_failures(2, True, 3) == (3, True)
    assert decide.counted_failures(0, False, 3) == (None, False) and decide.counted_failures(1, False, 3) == (0, False)


def _snap(**given):
    base = {"state": "running", "complete": False, "wakeable": [], "running": [], "reported": []}
    return {**base, **given}


def _acts(policy, count, completable=False, elapsed=1.0):
    state, done, acts = run_decide.RunState(), None, []
    for _ in range(count):
        got = run_decide.decide(policy, state, done)
        act, state = got.act, got.state
        acts.append(act)
        value = None
        if isinstance(act, run_decide.Observe):
            value = _snap()
        elif isinstance(act, run_decide.Touches):
            value = {"completable": completable, "elapsed": elapsed}
        done = run_decide.Done(act, value)
    return acts


def test_touches_are_observed_every_nth_read_and_the_rest_of_the_poll_is_slept():
    kinds = [type(a).__name__ for a in _acts(run_decide.Policy(poll=60, attempts=3, touches_every=2), 8)]
    assert kinds == ["Observe", "Touches", "Sleep", "Observe", "Sleep", "Observe", "Touches", "Sleep"]
    assert _acts(run_decide.Policy(poll=60, attempts=3, touches_every=1), 3, elapsed=45)[-1] == run_decide.Sleep(15)
    assert _acts(run_decide.Policy(poll=60, attempts=3, touches_every=1), 3, elapsed=90)[-1] == run_decide.Sleep(0)
    assert isinstance(_acts(run_decide.Policy(poll=60, attempts=3, touches_every=1), 3, completable=True)[-1], run_decide.Observe)
    assert not any(isinstance(a, run_decide.Touches) for a in _acts(run_decide.Policy(poll=60, attempts=3), 6))


# --- 観測の 1 周（GitHub・git・スプリントの文脈は偽物、ステートマシンの DB は本物） -----------------------


@pytest.fixture
def github(monkeypatch):
    """PR の一覧・変えたファイル・head の偽物。`pulls` は番号 → (base, head のブランチ, 変えたファイル)。"""
    fake = SimpleNamespace(pulls={}, designs={}, calls=[], now=datetime.now(UTC), broken=False)

    def gh_api(_cwd, path, *flags, timeout):
        fake.calls.append(path)
        if fake.broken:
            raise touches.FetchError("down")
        if "state=all" in path:
            fake.now += timedelta(seconds=2)
            items = [
                {
                    "number": n,
                    "base": {"ref": base},
                    "head": {"ref": head, "sha": f"sha{n}", "repo": {"full_name": "o/r"}},
                    "updated_at": fake.updated.strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
                for n, (base, head, _files) in fake.pulls.items()
            ]
            return f"HTTP/2.0 200 OK\r\nDate: {format_datetime(fake.now, usegmt=True)}\r\n\r\n{json.dumps(items)}"
        number = int(path.split("/pulls/")[1].split("/")[0].split("?")[0])
        if "/files" in path:
            return "".join(f"{f}\n" for f in fake.pulls[number][2])
        return json.dumps([f"sha{number}", fake.pulls[number][0]])

    fake.updated = fake.now
    monkeypatch.setattr(touches, "gh_api", gh_api)
    monkeypatch.setattr(touches, "_repository_of", lambda _ctx, _clone: ("o/r", True))
    monkeypatch.setattr(touches, "_sprint", lambda _conn, sid: ({"branch": f"sprint/{sid.rsplit(':', 1)[1]}", "design_pr": 1}, True))
    monkeypatch.setattr(lane, "sprint_context", lambda _conn, _sid: {"design_pr": 1})

    def read_design(_ctx, target, number):
        return touches._design_payload(target.key[1], number, fake.designs[target.key[0]], [], "読めない")

    monkeypatch.setattr(touches, "_design_from_merge", read_design)
    monkeypatch.setattr(touches.launch, "wrappers", lambda *a, **k: {})
    monkeypatch.setattr(touches.machine, "indexed", lambda: [])
    return fake


@pytest.fixture
def running(root, tmp_path):
    """実行中の行を持つレーン a・b の計画。`spec` は観測の入力。"""
    durable.prepare_store(root)
    url = store.default_url(root)
    with store.open_store(url, root) as st, store.transaction(st) as conn:
        doc = _doc(_decl("a", [[1]], touches=("src/a",)), _decl("b", [[2]], touches=("src/b",)))
        pid = plan.create_plan(conn, REPO, doc, True)
        view, _ = lane.read_plan(conn, pid)
        for name in ("a", "b"):
            sid = store.create_machine(conn, ("sprint", REPO, name), view.lanes[name].machine_id, None, [])
            lane.start_row(conn, pid, name, "r1", sid)
    spec = {"url": url, "root": str(root), "plan_id": pid, "plan": "p6", "repo": REPO, "cwd": str(tmp_path), "poll": 60, "touches_every": 5}
    return SimpleNamespace(url=url, root=root, pid=pid, spec=spec, memory=touches.Memory())


def _view(running):
    with store.open_store(running.url, running.root) as st, store.transaction(st) as conn:
        return lane.read_view(conn, running.pid)


def _observe(running):
    return touches.observe_cycle(running.spec, running.memory)


def _notices(view):
    return [r.body for r in view.open_requests() if r.body["kind"] == lane.TOUCHES_OVERLAP]


def test_designs_and_pull_files_are_recorded_and_an_overlap_is_told_once(running, github):
    github.designs = {"a": ["src/x.py"], "b": ["src/y.py"]}
    github.pulls = {5: ("sprint/a", "unit", ["src/x.py", "src/y.py"])}
    out = _observe(running)
    view, rows = _view(running)
    assert view.touches[("a", "r1")].design == ("src/x.py",) and view.touches[("b", "r1")].design == ("src/y.py",)
    # 単位の PR が設計の外のファイルを変えても行は止めず、記録して知らせる（#4295 の 5・6）
    assert view.touches[("a", "r1")].changed == {"src/x.py", "src/y.py"} and view.touches[("a", "r1")].pulls == {("o/r", 5)}
    assert [r.state for r in rows["a"]] == ["running"] and lane.plan_errors(view, rows) == []
    [body] = _notices(view)
    assert (body["lane"], body["with"]["lane"], body["files"], body["design_files"], body["source"]) == ("a", "b", ["src/y.py"], [], "diff")
    assert body["reorderable"] == ["a", "b"] and out["noticed"] == 1
    assert lane.implementation_wait(view, rows, "a", "r1") == []
    files_read = len([c for c in github.calls if "/files" in c])
    assert _observe(running)["noticed"] == 0
    assert len(_notices(_view(running)[0])) == 1 and len([c for c in github.calls if "/files" in c]) == files_read


def test_design_overlap_makes_both_rows_wait_and_an_unreadable_design_keeps_the_setting(running, github):
    github.designs = {"a": ["src/same.py"], "b": ["src/same.py"]}
    _observe(running)
    view, rows = _view(running)
    [body] = _notices(view)
    assert body["design_files"] == ["src/same.py"] and body["source"] == "design"
    for name in ("a", "b"):
        assert lane.implementation_wait(view, rows, name, "r1") == [f"touches_overlap:{view.open_requests()[0].key}"]


def test_an_unreadable_design_leaves_the_row_on_its_setting(running, github):
    github.designs = {"a": None, "b": ["src/y.py"]}
    _observe(running)
    view, rows = _view(running)
    assert view.touches[("a", "r1")].design is None and view.touches[("a", "r1")].design_seq > 0
    assert [t.value for t in lane.row_scope(view, "a", rows["a"][0])] == ["src/a"] and rows["a"][0].state == "running"


def test_the_plan_completes_only_after_the_last_observation_of_every_row(running, github):
    github.designs = {"a": ["src/x.py"], "b": ["src/y.py"]}
    _observe(running)
    with store.open_store(running.url, running.root) as st, store.transaction(st) as conn:
        for sid in [rows[0].sprint_id for rows in lane.read_view(conn, running.pid)[1].values()]:
            lane.end_row(conn, sid, "completed", "conductor")
    view, rows = _view(running)
    assert lane.plan_complete(view, rows) and not lane.plan_complete(view, rows, True)
    first = _observe(running)
    assert not first["completable"]
    second = _observe(running)
    view, rows = _view(running)
    assert second["completable"] and lane.plan_complete(view, rows, True)
    assert all(view.touches[(n, "r1")].final_seq for n in ("a", "b"))
    with store.open_store(running.url, running.root) as st, store.transaction(st) as conn:
        assert plan.complete_plan(conn, running.pid, require_final=True)


def test_a_list_that_cannot_be_read_ends_with_an_unknown_final_after_the_attempts(running, github):
    github.designs = {"a": ["src/x.py"], "b": ["src/y.py"]}
    github.broken = True
    with store.open_store(running.url, running.root) as st, store.transaction(st) as conn:
        for sid in [rows[0].sprint_id for rows in lane.read_view(conn, running.pid)[1].values()]:
            lane.end_row(conn, sid, "completed", "conductor")
    # 終わった行も、設計の記録の対象に残る
    for _ in range(3):
        _observe(running)
    view, rows = _view(running)
    assert all(view.touches[(n, "r1")].final_seq for n in ("a", "b"))
    assert view.retries[("a", "r1", "diff")] == (3, None) and rows["a"][0].state == "completed"
