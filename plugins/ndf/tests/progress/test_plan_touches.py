"""レーンの触る場所の観測（#4295）。締め切りは時計・接続・スレッドを差し替えて確かめ、実時間の待ちを入れない。"""

from __future__ import annotations

import fcntl
import threading
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from ndf.core import durable
from ndf.progress import model, store, store_deadline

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
    """接続を控えた後、`release` まで戻らない操作。"""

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

    monkeypatch.setattr(store_deadline, "_connect", connect)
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
