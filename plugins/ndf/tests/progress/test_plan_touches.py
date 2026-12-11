"""レーンの触る場所の観測（#4295）。締め切りは時計・接続・スレッドを差し替えて確かめ、実時間の待ちを入れない。"""

from __future__ import annotations

import dataclasses
import fcntl
import json
import threading
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from ndf.core import durable
from ndf.progress import command, lane, model, plan, store, store_deadline
from ndf.progress.plan import run_decide, run_order, touches, touches_peers
from ndf.progress.plan import touches_decide as decide
from plan_decls import REPO
from plan_decls import decl as _decl
from plan_decls import doc as _doc
from result_json import last_result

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
    """置き去りの数えを空にし、取り消しの後の猶予を 0 にする。テストの終わりに止めた偽物を放す。

    結果の待ちは偽物にする: 戻らない操作（`_stuck`）が接続を覚えたら、実時間を待たずに時間切れにする。"""
    for name in ("_abandoned", "_cancelling", "_killing"):
        monkeypatch.setattr(store_deadline, name, {})
    monkeypatch.setattr(store_deadline, "GRACE", 0)
    release = _Release()
    real = store_deadline._await

    def fake(done, seconds):
        if not release.stuck_next:
            return real(done, seconds)
        release.entered.acquire()
        release.stuck_next = False
        raise FutureTimeout

    monkeypatch.setattr(store_deadline, "_await", fake)
    yield release
    release.set()


class _Release(threading.Event):
    """止めた偽物を放すイベント。`stuck_next` は次の結果の待ちが戻らない操作のものか、`entered` は操作が接続を覚えたら増える。"""

    def __init__(self):
        super().__init__()
        self.stuck_next = False
        self.entered = threading.Semaphore(0)


class FakeRaw:
    """置き去りになる接続。`cancelled` は取り消しを受けた回数。"""

    def __init__(self):
        self.cancelled = 0
        self.pgconn = SimpleNamespace(socket=-1)

    def cancel_safe(self, timeout):
        self.cancelled += 1


def _stuck(release: _Release, raw: FakeRaw):
    """接続を覚えた後、`release` まで戻らない操作。"""
    release.stuck_next = True

    def work():
        store_deadline._current.op.session = store_deadline.Session(raw, {"application_name": "m"}, "h", "10.0.0.2", 5432, 77)
        release.entered.release()
        release.wait()

    return work


def _far() -> float:
    """テストの中では届かない締め切り。"""
    return store_deadline.time.monotonic() + 60


def _settle(key="k"):
    for running in (store_deadline._cancelling, store_deadline._killing):
        if key in running:
            running[key].join()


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
        store_deadline.run("k", _stuck(threads, raw), _far())
    _settle()
    params, target = sent
    assert raw.cancelled == 1 and target == (77, "m")
    assert (params["hostaddr"], params["port"], params["connect_timeout"]) == ("10.0.0.2", 5432, 2)
    assert {"keepalives", "tcp_user_timeout", "options"} <= set(params)
    # 終了を確かめたので次の操作は始まり、それも置き去りになると 3 本目は始めない
    with pytest.raises(store_deadline.Expired):
        store_deadline.run("k", _stuck(threads, raw), _far())
    ran = []
    with pytest.raises(store_deadline.Expired, match="残っている"):
        store_deadline.run("k", lambda: ran.append(1), _far())
    assert not ran


@pytest.mark.parametrize("answer", [(False,), None])
def test_an_unconfirmed_termination_is_logged_and_blocks_the_peer(monkeypatch, threads, caplog, answer):
    _terminating(monkeypatch, answer)
    with pytest.raises(store_deadline.Expired):
        store_deadline.run("k", _stuck(threads, FakeRaw()), _far())
    _settle()
    assert "確かめられない" in caplog.text
    with pytest.raises(store_deadline.Expired, match="残っている"):
        store_deadline.run("k", lambda: None, _far())


def test_a_hanging_cancel_does_not_hold_the_caller_or_the_termination(monkeypatch, threads):
    sent, raw = _terminating(monkeypatch, (True,)), FakeRaw()
    raw.cancel_safe = lambda timeout: threads.wait()
    with pytest.raises(store_deadline.Expired):
        store_deadline.run("k", _stuck(threads, raw), _far())
    store_deadline._killing["k"].join()
    assert sent[-1] == (77, "m")


def test_a_result_and_an_error_come_back_to_the_caller(threads):
    assert store_deadline.run("k", lambda: 3, _far()) == 3
    with pytest.raises(ValueError, match="x"):
        store_deadline.run("k", lambda: (_ for _ in ()).throw(ValueError("x")), _far())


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
    monkeypatch.setattr(touches_peers.launch, "wrappers", lambda *a, **k: {})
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


def test_5550_a_busy_diff_write_is_retried_from_the_listed_pulls_without_listing_again(running, github, monkeypatch):
    """PR の一覧を読んだ後の差分の記録が混雑すると、周は `StoreBusy` を投げ、次の周は一覧を読み直さずに記録を書く。"""
    github.designs = {"a": ["src/x.py"], "b": ["src/y.py"]}
    github.pulls = {5: ("sprint/a", "unit", ["src/x.py"])}
    real, busy = touches._record, []

    def record(ctx, drafts):
        if not busy and any(d.payload.get("source") == touches.DIFF for d in drafts):
            busy.append(len(drafts))
            raise store.StoreBusy("書き込みが 30 秒を超えて待った: database is locked")
        real(ctx, drafts)

    monkeypatch.setattr(touches, "_record", record)
    with pytest.raises(store.StoreBusy):
        _observe(running)
    listed = [c for c in github.calls if "state=all" in c]
    _observe(running)
    assert busy and [c for c in github.calls if "state=all" in c] == listed
    assert _view(running)[0].touches[("a", "r1")].pulls == {("o/r", 5)} and running.memory.listed == {}


class _Canceled(Exception):
    """PostgreSQL の待ちの上限による取り消し（SQLSTATE 57014）の代わり。"""

    sqlstate = "57014"


def _before_compare(ctx):
    ctx.deadline = touches.time.monotonic() - 1
    touches.compare_overlaps(ctx)


def _failing_operation(error):
    def one_round(ctx):
        def body(conn):
            raise error

        touches._on_own_db(ctx, body)

    return one_round


@pytest.mark.parametrize(
    "one_round",
    [
        _before_compare,
        _failing_operation(store_deadline.Expired("DB の操作が締め切りまでに終わらない")),
        _failing_operation(sa.exc.OperationalError("SELECT 1", {}, _Canceled("canceling statement due to statement timeout"))),
    ],
    ids=["before-the-operation", "the-operation-did-not-finish", "postgresql-canceled-it"],
)
def test_5550_a_cycle_that_reaches_its_deadline_without_a_lock_conflict_is_cut(running, github, monkeypatch, one_round):
    """周の締め切り（観測の予算）に届いただけなら、ロックの取り合いが無いので、リトライへ渡さずに周だけを打ち切る。
    操作を始める前に届いた場合も、保存層が始めた操作を締め切りで打ち切った場合も同じ。"""
    monkeypatch.setattr(touches, "_one_round", one_round)
    assert _observe(running) == {"found": 0, "noticed": 0, "completable": False}


def test_5550_a_lock_conflict_that_waits_past_the_deadline_is_retried(running, github, monkeypatch):
    """SQLite のロックの取り合い（`database is locked`）は、待ちが周の締め切りを越えてもリトライへ渡す。"""

    def locked(ctx):
        ctx.deadline = touches.time.monotonic() - 1
        raise sa.exc.OperationalError("BEGIN IMMEDIATE", {}, Exception("database is locked"))

    monkeypatch.setattr(touches, "_one_round", lambda ctx: touches._on_own_db(ctx, lambda conn: locked(ctx)))
    with pytest.raises(store.StoreBusy) as raised:
        _observe(running)
    assert not isinstance(raised.value, store.StoreDeadline)


def test_design_overlap_makes_both_rows_wait_and_an_unreadable_design_keeps_the_setting(running, github):
    github.designs = {"a": ["src/same.py"], "b": ["src/same.py"]}
    _observe(running)
    view, rows = _view(running)
    [body] = _notices(view)
    assert body["design_files"] == ["src/same.py"] and body["source"] == "design"
    for name in ("a", "b"):
        assert lane.implementation_wait(view, rows, name, "r1") == [f"touches_overlap:{view.open_requests()[0].key}"]


def _order(running, request):
    with store.open_store(running.url, running.root) as st, store.transaction(st) as conn:
        return run_order.write_order(conn, running.pid, request)


def test_the_default_order_reads_the_notice_the_observer_opens(running, github):
    """観測が開いた知らせに、既定の順序（#4304 の決定 10）がそのまま順序を付けて閉じる。"""
    github.designs = {"a": ["src/same.py"], "b": ["src/same.py"]}
    _observe(running)
    [request] = _view(running)[0].open_requests()
    assert _order(running, request.key) == {"closed": True, "rule": "ordered", "lane": "b", "after": "a/r1"}
    view, rows = _view(running)
    assert view.open_requests() == []
    assert lane.implementation_wait(view, rows, "a", "r1") == []
    assert lane.implementation_wait(view, rows, "b", "r1") == ["a/r1"]


def test_the_default_order_does_not_make_a_lane_wait_for_a_change_outside_the_design(running, github):
    """単位の PR が設計の外のファイルを変えただけの重なりは、知らせを閉じるだけでどのレーンも待たせない（#4295 の受け入れ条件 5）。"""
    github.designs = {"a": ["src/x.py"], "b": ["src/y.py"]}
    github.pulls = {5: ("sprint/a", "unit", ["src/x.py", "src/y.py"])}
    _observe(running)
    [request] = _view(running)[0].open_requests()
    assert _order(running, request.key) == {"closed": True, "rule": "base_sync"}
    view, rows = _view(running)
    assert [view.lanes[n].after for n in ("a", "b")] == [(), ()]
    assert [lane.implementation_wait(view, rows, n, "r1") for n in ("a", "b")] == [[], []]


def _mark_released(running, kind):
    with store.open_store(running.url, running.root) as st, store.transaction(st) as conn:
        _, rows = lane.read_view(conn, running.pid)
        payload = {"row": "r1", "sprint_id": rows["a"][0].sprint_id}
        store.append_latest(conn, running.pid, [model.EventDraft(kind, "workflow", "a", payload=payload)])


def test_a_released_row_is_not_compared_until_it_is_restored(running, github):
    """PR をマージした作業は重なりの比較に入れず、比較へ戻せば比べ直して知らせる（#4304 の I6）。"""
    github.designs = {"a": ["src/same.py"], "b": ["src/same.py"]}
    _mark_released(running, "touches_released")
    _observe(running)
    view, rows = _view(running)
    assert _notices(view) == [] and lane.implementation_wait(view, rows, "b", "r1") == []
    _mark_released(running, "touches_restored")
    _observe(running)
    [body] = _notices(_view(running)[0])
    assert body["design_files"] == ["src/same.py"]


def test_an_open_notice_stops_holding_the_rows_when_one_side_is_released(running, github):
    github.designs = {"a": ["src/same.py"], "b": ["src/same.py"]}
    _observe(running)
    _mark_released(running, "touches_released")
    view, rows = _view(running)
    assert lane.implementation_wait(view, rows, "b", "r1") == []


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


def test_an_ended_sprint_that_cannot_be_read_ends_with_an_unknown_final_after_the_attempts(running, github, monkeypatch):
    """読めないスプリントの行も上限で最後の観測を終え、計画の完了と観測の間隔を戻す。"""
    with store.open_store(running.url, running.root) as st, store.transaction(st) as conn:
        for sid in [rows[0].sprint_id for rows in lane.read_view(conn, running.pid)[1].values()]:
            lane.end_row(conn, sid, "completed", "conductor")

    def unreadable(_conn, _sid):
        raise model.Refused("壊れた記録")

    monkeypatch.setattr(touches, "_sprint", unreadable)
    for _ in range(2):
        _observe(running)
    assert lane.observation_urgent(*_view(running))
    _observe(running)
    view, rows = _view(running)
    assert view.retries[("a", "r1", "diff")] == (3, None)
    assert lane.plan_complete(view, rows, True) and not lane.observation_urgent(view, rows)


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


# --- 重なりの組・実装の待ち・完了の判定（DB を使わない） ------------------------------------------


def _lane_view(*names, records=(), marked=(), after=None, machine="p", repo="o/r", **more):
    """レーン名の並びの計画。records は (レーン, 設計の一覧, 変えたファイル)、after はレーン → after の並び。"""
    specs = {
        n: lane.LaneSpec(n, f"{machine}-{n}", "sprint", (f"src/{n}",), tuple((after or {}).get(n, ())), touches_from_design=n in marked)
        for n in names
    }
    touched = {
        (n, "r1"): lane.RowTouches(design_seq=3 if design is not None else 0, design=design, changed=frozenset(changed))
        for n, design, changed in records
    }
    modes = frozenset({"standard"})
    return lane.PlanView(machine, machine, "running", (), {}, None, specs, repo=repo, touches=touched, design_modes=modes, **more)


def _row(state="running", **more):
    return lane.LaneRow("r1", {"kind": "sprint", "issues": []}, state, **more)


def _side(view, **rows):
    return lane.PlanSide(view, {n: [rows.get(n, _row())] for n in view.lanes})


def _every(side):
    return {lane.RowRef(side.view.machine_id, n, "r1") for n in side.view.lanes}


@pytest.mark.parametrize(
    "a,b,files,scoped",
    [
        # 変えたファイルと設定の glob は、変えたファイルのパス
        (((), ("src/x/a.py",)), (("src/**/[ab].py",), ()), ("src/x/a.py",), 0),
        # 変えたファイルどうし
        ((("p.py",), ("same.py",)), (("q.py",), ("same.py",)), ("same.py",), 0),
        # 設定の接頭辞どうしは、長い方
        ((("src/",), ()), (("src/main.py",), ()), ("src/main.py",), 1),
        # glob どうしは、向きに依らない 1 つの値
        ((("src/*.py",), ()), (("src/a*",), ()), ("src/*.py & src/a*",), 1),
    ],
)
def test_an_overlap_names_the_files_the_same_way_in_both_directions(a, b, files, scoped):
    def view(first, second):
        specs = {n: lane.LaneSpec(n, f"m-{n}", "sprint", scope or ("only/" + n,)) for n, (scope, _) in (("a", first), ("b", second))}
        touched = {(n, "r1"): lane.RowTouches(changed=frozenset(changed)) for n, (_, changed) in (("a", first), ("b", second))}
        return lane.PlanView("p", "p", "running", (), {}, None, specs, repo="o/r", touches=touched)

    for first, second in ((a, b), (b, a)):
        side = _side(view(first, second))
        [got] = lane.overlap_pairs(side, (), _every(side))
        assert (got.own.lane, got.files, len(got.scope_files)) == ("a", files, scoped)


def test_ordered_rows_other_repositories_and_rows_started_after_the_end_are_not_compared():
    records = [("a", ("x.py",), ()), ("b", ("x.py",), ())]
    ordered = _side(_lane_view("a", "b", records=records, after={"b": ("a",)}), a=_row("pending"), b=_row("pending"))
    assert lane.overlap_pairs(ordered, (), _every(ordered)) == []
    own = _side(_lane_view("a", records=records[:1]))
    other = _side(_lane_view("b", records=records[1:], machine="q", repo="o/other"))
    assert lane.overlap_pairs(own, [other], _every(own)) == []
    # 別の計画の行は実行中になって初めて相手になる
    same_repo = _lane_view("b", records=records[1:], machine="q")
    assert lane.overlap_pairs(own, [_side(same_repo, b=_row("pending"))], _every(own)) == []
    assert len(lane.overlap_pairs(own, [_side(same_repo)], _every(own))) == 1
    t0, t1 = datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 11, 2, tzinfo=UTC)
    ended = _row("completed", started_at=t0, started_seq=1, ended_at=t0)
    late = _row(started_at=t1, started_seq=1)
    assert lane.overlap_pairs(_side(_lane_view("a", records=records[:1]), a=late), [_side(same_repo, b=ended)], _every(own)) == []


def test_an_after_added_and_removed_between_comparisons_is_seen():
    log = (lane.ScopeChange(1, "b", after=()), lane.ScopeChange(5, "b", after=("a",)), lane.ScopeChange(7, "b", after=()))
    view = _lane_view("a", "b", scope_log=log)
    rows = {"a": [_row("pending")], "b": [_row("pending")]}
    a, b = lane.RowRef("p", "a", "r1"), lane.RowRef("p", "b", "r1")
    assert lane.ordered_since(view, rows, a, b, 3) and not lane.ordered_since(view, rows, a, b, 7)
    assert not lane.ordered_since(view, rows, a, lane.RowRef("q", "b", "r1"), 3)


@pytest.mark.parametrize("batch", ["x", None])
def test_a_batched_change_is_replayed_as_one_whatever_its_order(batch):
    # #5299 の受け入れ条件 2: b が a を待つ設定を外し c を b の後へ置く一括の変更は、JSON の中の順番で結果を変えない
    def since(*batched):
        log = (
            lane.ScopeChange(1, "b", after=("a",)),
            *(lane.ScopeChange(5 + i, n, after=after, batch=batch) for i, (n, after) in enumerate(batched)),
        )
        view = _lane_view("a", "b", "c", scope_log=log)
        rows = {n: [_row("pending")] for n in ("a", "b", "c")}
        return lane.ordered_since(view, rows, lane.RowRef("p", "a", "r1"), lane.RowRef("p", "c", "r1"), 3)

    drop, put = ("b", ()), ("c", ("b",))
    assert since(drop, put) is False
    # batch の無い変更は今と同じく 1 件ごとに調べ、途中の a → b → c を拾う
    assert since(put, drop) is (batch is None)


def _ordered_a_c(*log, seq=3):
    view = _lane_view("a", "b", "c", scope_log=(lane.ScopeChange(1, "b", after=("a",)), *log))
    rows = {n: [_row("pending")] for n in ("a", "b", "c")}
    return lane.ordered_since(view, rows, lane.RowRef("p", "a", "r1"), lane.RowRef("p", "c", "r1"), seq)


@pytest.mark.parametrize(
    "between",
    [
        lane.ScopeChange(6, "b", row="r1", after=("a",)),  # 行の変更
        lane.ScopeChange(6, "b", files=("x.py",)),  # after を変えていない
        lane.ScopeChange(6, "z", after=("a",)),  # 計画に無いレーン
    ],
)
def test_a_change_that_is_not_replayed_does_not_split_a_batch(between):
    # 再生しない事象は、同じ batch の 2 件の間にあっても一括を切らない
    assert _ordered_a_c(lane.ScopeChange(5, "c", after=("b",), batch="x"), between, lane.ScopeChange(7, "b", after=(), batch="x")) is False


def test_a_batch_split_by_another_batch_is_checked_at_the_split():
    # 同じ batch でも連続していなければ、間で鎖を調べる（途中の a → b → c を拾う）
    log = (
        lane.ScopeChange(5, "c", after=("b",), batch="x"),
        lane.ScopeChange(6, "a", after=(), batch="y"),
        lane.ScopeChange(7, "b", after=(), batch="x"),
    )
    assert _ordered_a_c(*log) is True


def test_a_batch_at_the_end_of_the_log_is_checked():
    assert _ordered_a_c(lane.ScopeChange(5, "c", after=("b",), batch="x"), lane.ScopeChange(6, "a", after=(), batch="x")) is True


def test_the_state_at_the_start_is_not_checked_and_a_batch_across_the_start_replays_only_the_rest():
    # 事象 5 までで a → b → c の鎖があっても、起点の状態は調べない。残りの 6 だけを当てて鎖が切れる
    log = (lane.ScopeChange(5, "c", after=("b",), batch="x"), lane.ScopeChange(6, "b", after=(), batch="x"))
    assert _ordered_a_c(*log, seq=5) is False
    # 後の変更が無ければ、起点で鎖があっても偽
    assert _ordered_a_c(lane.ScopeChange(2, "c", after=("b",))) is False


def test_a_marked_row_waits_for_its_design_record_its_comparison_and_an_open_notice():
    rows = {"a": [_row("pending")], "b": [_row("pending")]}
    waits = lambda view, name="a": lane.implementation_wait(view, rows, name, "r1")  # noqa: E731
    assert waits(_lane_view("a", "b", marked=("a",))) == ["touches_design"]
    recorded = _lane_view("a", "b", marked=("a",), records=[("a", ("x.py",), ())])
    assert waits(recorded) == ["touches_compare"]
    compared = _lane_view("a", "b", marked=("a",), records=[("a", ("x.py",), ())], seen={"p": 3})
    assert waits(compared) == [] and waits(_lane_view("a", "b")) == []
    body = {"kind": "touches_overlap", "lane": "a", "row": "r1", "design_files": ["x.py"], "with": {"plan": "p", "lane": "b", "row": "r1"}}
    told = _lane_view("a", "b", requests={"q1": lane.Request("q1", "a", body, None)})
    assert waits(told) == waits(told, "b") == ["touches_overlap:q1"]
    # 変えたファイルだけの知らせでは待たせず、開いたままでも計画は完了する（#4295 の 5）
    diff = _lane_view("a", "b", requests={"q1": lane.Request("q1", "a", {**body, "design_files": []}, None)})
    assert waits(diff) == []
    done = {n: [_row("completed")] for n in ("a", "b")}
    assert lane.plan_complete(told, done)


def test_the_observation_is_urgent_while_only_it_can_move_the_plan():
    """設計の記録か比較を待つ行と、最後の観測の残る行がある間は、観測の間隔を待たない。"""
    held = _row(held_seq=2, held_phase=("implement",), gated=True)
    marked = _lane_view("a", marked=("a",))
    assert lane.observation_urgent(marked, {"a": [held]}) and not lane.observation_urgent(marked, {"a": [_row()]})
    assert not lane.observation_urgent(_lane_view("a"), {"a": [held]})
    given_up = dataclasses.replace(marked, retries={("a", "r1", "design"): (3, None)})
    assert not lane.observation_urgent(given_up, {"a": [held]})
    assert lane.implementation_wait(given_up, {"a": [held]}, "a", "r1") == ["touches_design"]
    done = {"a": [_row("completed", started_seq=1)]}
    specs = _lane_view("a").lanes
    view = lane.PlanView("p", "p", "running", (), {}, None, specs, touches={("a", "r1"): lane.RowTouches(final_seq=4)})
    assert lane.observation_urgent(_lane_view("a"), done) and lane.observation_urgent(view, done)
    assert not lane.observation_urgent(dataclasses.replace(view, fresh_seen={"p": 4}), done)
    policy = run_decide.Policy(poll=60, attempts=3, touches_every=5)
    state = run_decide.RunState(observed=1, touched=1)
    got = run_decide.decide(policy, state, run_decide.Done(run_decide.Observe(), _snap(urgent=True)))
    assert got.act == run_decide.Touches()


def test_a_peer_that_cannot_be_read_holds_the_plan_until_the_attempts_run_out():
    done = {"a": [_row("completed", started_seq=1)]}
    final = {("a", "r1"): lane.RowTouches(final_seq=4)}

    def complete(owed, fresh=4):
        view = lane.PlanView("p", "p", "running", (), {}, None, _lane_view("a").lanes, touches=final, fresh_seen={"p": fresh}, owed=owed)
        return lane.plan_complete(view, done, True)

    assert complete({}) and not complete({}, fresh=3)
    assert not complete({"q": {"failures": 2, "skipped": 0}}) and complete({"q": {"failures": 3, "skipped": 0}})
    assert not complete({"q": {"failures": 3, "skipped": 1}})
    assert complete({"q": {"failures": 3, "skipped": 1, "final_tried": True}})


def test_an_answered_overlap_is_not_told_again_until_it_grows_or_comes_back():
    own, other = lane.RowRef("p", "a", "r1"), lane.RowRef("p", "b", "r1")
    scoped = ({"label": "x.py", "own": "x.py", "other": "x.py"},)
    overlap = lane.Overlap(own, other, ("x.py",), scoped)
    first = decide.overlap_notices(_lane_view("a", "b"), [overlap], {own})
    [body] = first.open
    assert body["design_files"] == body["added"] == ["x.py"]
    answered = {"q1": lane.Request("q1", "a", body, None, closed="並行してよい")}
    view = _lane_view("a", "b", requests=answered, design_overlaps=first.design_overlaps)
    assert decide.overlap_notices(view, [overlap], {own}).open == ()
    # 観測と観測の間に重なりを解いて戻すと、再発として開く
    log = (lane.ScopeChange(5, "a", files=("other",)), lane.ScopeChange(6, "a", files=("x.py",)))
    again = decide.overlap_notices(dataclasses.replace(view, scope_log=log), [overlap], {own})
    assert [b["added"] for b in again.open] == [["x.py"]]
    grown = lane.Overlap(own, other, ("x.py", "y.py"), scoped)
    [more] = decide.overlap_notices(view, [grown], {own}).open
    assert (more["files"], more["added"], more["design_files"], more["source"]) == (["x.py", "y.py"], ["y.py"], [], "diff")
    gone = decide.overlap_notices(view, [], {own})
    assert [o["files"] for o in gone.design_overlaps] == [[]]


def test_an_overlap_with_a_row_of_another_plan_is_told_to_each_plan_without_after(running, github, monkeypatch):
    """別の計画の実行中の行との重なりは、自分の計画に知らせる。`after` は書けないので `reorderable` は空（#4295 の 6）。"""
    with store.open_store(running.url, running.root) as st, store.transaction(st) as conn:
        other = plan.create_plan(conn, REPO, _doc(_decl("z", [[9]], touches=("src/z",)), name="p7"), True)
        view, _ = lane.read_plan(conn, other)
        sid = store.create_machine(conn, ("sprint", REPO, "z"), view.lanes["z"].machine_id, None, [])
        lane.start_row(conn, other, "z", "r1", sid)
    peer = touches.machine.PeerSource(touches.machine.PlanPlace(other, running.spec["cwd"], "p7"), running.url, running.root)
    monkeypatch.setattr(touches.machine, "peer_sources", lambda own, _places: [] if own == other else [peer])
    github.designs = {"a": ["src/x.py"], "b": ["src/y.py"], "z": ["src/z.py"]}
    github.pulls = {5: ("sprint/a", "unit", ["src/z.py"])}
    touches.observe_cycle({**running.spec, "plan_id": other, "plan": "p7"}, touches.Memory())
    assert _observe(running)["noticed"] == 1
    view, rows = _view(running)
    [body] = _notices(view)
    assert (body["lane"], body["with"], body["files"], body["reorderable"]) == (
        "a",
        {"plan": "p7", "lane": "z", "row": "r1"},
        ["src/z.py"],
        [],
    )
    assert [p["plan_id"] for p in view.places] == [other] and view.owed == {} and lane.plan_errors(view, rows) == []
    # 別の計画の行には `after` を足せないので、既定の順序は理由を書いて閉じる
    [request] = view.open_requests()
    assert _order(running, request.key) == {"closed": True, "rule": "base_sync"}


def test_the_observer_reads_the_review_stage_of_a_real_sprint(st, capsys):
    """観測がスプリントの文脈と、工程「ドキュメントレビュー」の終了を本物のステートマシンから読む。"""
    assert command.main(["new", "s1", "--mode", "standard", "--issues", "3092"]) == 0
    sid = last_result(capsys.readouterr().out)["metrics"]["machine_id"]
    with store.transaction(st) as conn:
        context, reviewed = touches._sprint(conn, sid)
    assert not reviewed and context["issues"] == [3092] and lane.context_design_pr(context) is None
    with store.transaction(st) as conn:
        current = command.read_current(conn, sid)
        name = next(s.name for s in current.snapshot.stages if s.id == "document-review")
        for kind, state in (("started", None), ("finished", None)):
            store.append_latest(conn, sid, [model.EventDraft(kind, "workflow", name, state=state, rev=current.rev)])
        assert touches._sprint(conn, sid)[1]
