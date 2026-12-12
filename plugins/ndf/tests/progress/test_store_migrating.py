"""保存先の表のバージョン 3 と、旧バージョン（バージョン 2）の保存先の扱い・移行の部品（#5101）。

SQLite は本物の保存先で、PostgreSQL の試行は DB の応答を差し替えて確かめる。締め切りと待ちは差し替えた時計で進め、本物の時間を待たない。
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa

from ndf.core import durable
from ndf.progress import lane, store, store_deadline, store_migrating

SECRET = "pw-fictional-5101"
KEY = lane.plan_lock_key("p")


def _version(url: str) -> int:
    engine = sa.create_engine(url)
    with engine.connect() as conn:
        value = conn.execute(sa.select(store.VERSIONS.c.value)).scalar()
    engine.dispose()
    return value


def _set_version(root, url: str, value: int) -> None:
    engine = sa.create_engine(url)
    with engine.begin() as conn:
        conn.execute(store.VERSIONS.update().values(value=value))
    engine.dispose()


@pytest.fixture
def old_store(root):
    """バージョン 2 の保存先（閉じてある）。"""
    url = store.default_url(root)
    with store.open_store(url, root):
        pass
    _set_version(root, url, store.IN_PLACE_FROM)
    return url


@pytest.fixture
def clock(monkeypatch):
    """時計と待ちの差し替え。待ちは時計を進めるだけで、本物の時間を使わない。"""
    now = {"t": 1000.0}
    monkeypatch.setattr(store.time, "monotonic", lambda: now["t"])
    monkeypatch.setattr(store.time, "sleep", lambda sec: now.__setitem__("t", now["t"] + sec))
    return now


def test_a_new_store_is_made_at_version_3(root):
    url = store.default_url(root)
    with store.open_store(url, root):
        pass
    assert _version(url) == store.SCHEMA_VERSION == 3


def test_version_2_is_opened_without_rewriting(root):
    durable.prepare_store(root)
    url = store.default_url(root)
    with store.open_store(url, root):
        pass
    _set_version(root, url, 2)
    with store.open_store(url, root) as st:
        store.ensure_schema(st, datetime.now(UTC))
    with store.open_existing(url, root, keep=False):
        pass
    assert _version(url) == 2


def test_the_previous_version_stops_at_a_version_3_store(root, monkeypatch):
    url = store.default_url(root)
    with store.open_store(url, root):
        pass
    monkeypatch.setattr(store, "SCHEMA_VERSION", 2)
    with pytest.raises(durable.StoreFormatNewer):
        store.open_store(url, root)


def test_migrating_upgrades_the_version_and_keeps_the_events(old_store, root):
    def body(conn):
        store.upgrade_version(conn)
        return "done"

    assert store_migrating.migrating(old_store, root, KEY, store_migrating.migration_deadline(), body) == "done"
    assert _version(old_store) == 3


def test_migrating_rolls_the_version_back_when_the_body_fails(old_store, root):
    def body(conn):
        store.upgrade_version(conn)
        raise RuntimeError("断られた")

    with pytest.raises(RuntimeError):
        store_migrating.migrating(old_store, root, KEY, store_migrating.migration_deadline(), body)
    assert _version(old_store) == 2


def test_upgrade_version_outside_migrating_asks_for_a_migration(old_store, root):
    with store.open_store(old_store, root) as st, store.transaction(st) as conn:
        with pytest.raises(store.MigrationNeeded):
            store.upgrade_version(conn)
    assert _version(old_store) == 2


def test_migrating_gives_up_at_the_deadline_while_another_handle_is_open(old_store, root, clock):
    with store.open_store(old_store, root):
        with pytest.raises(store_migrating.MigrationBusy):
            store_migrating.migrating(old_store, root, KEY, clock["t"] + 2.0, lambda c: store.upgrade_version(c))
    assert _version(old_store) == 2
    assert clock["t"] >= 1002.0


def test_migrating_waits_for_a_handle_that_closes(old_store, root, clock, monkeypatch):
    opened = store.open_store(old_store, root)
    real = store.time.sleep

    def sleep(sec):
        opened.close()
        real(sec)

    monkeypatch.setattr(store.time, "sleep", sleep)
    store_migrating.migrating(old_store, root, KEY, clock["t"] + 5.0, store.upgrade_version)
    assert _version(old_store) == 3


def test_a_plan_records_the_actual_table_version(old_store, root):
    from ndf.progress import plan

    doc = {"name": "s", "rules": {}}
    with store.open_store(old_store, root) as st, store.transaction(st) as conn:
        assert plan.plan_payload(doc, store.read_version(conn))["formats"]["table_version"] == 2
    assert plan.plan_payload(doc, 3)["formats"]["table_version"] == 3


def test_format_check_accepts_table_versions_2_and_3():
    assert lane._same_format("table_version", 2, 3)
    assert lane._same_format("table_version", 3, 3)
    assert not lane._same_format("table_version", 1, 3)
    assert not lane._same_format("format", 1, 2)


def test_shown_target_keeps_no_credentials():
    url = f"postgresql+psycopg://user:{SECRET}@db.example:5432/ndf?password={SECRET}&sslmode=require"
    shown = store.shown_target(url)
    assert shown == "postgresql://db.example:5432/ndf"
    assert SECRET not in shown and "user" not in shown


# --- PostgreSQL の試行（DB の応答の差し替え） ---------------------------------------------------


class _Result:
    def __init__(self, row):
        self.row = row

    def first(self):
        return self.row


class _Trans:
    def __init__(self, conn):
        self.conn = conn
        self.is_active = True

    def rollback(self):
        self.is_active = False
        self.conn.log.append("ROLLBACK")

    def commit(self):
        self.is_active = False
        self.conn.log.append("COMMIT")


class _Conn:
    """ロックの文の結果を台本どおりに返す偽の接続。`script` の項目は `(advisory の結果, 表のロックの結果)`。"""

    def __init__(self, script):
        self.script = list(script)
        self.log: list[str] = []
        self.info: dict = {}
        self.current = None
        self.advisory_calls = 0

    def begin(self):
        self.log.append("BEGIN")
        return _Trans(self)

    def execute(self, statement, params=None):
        self.log.append(f"SELECT key={params['key']} limit={params['limit']}")
        if params["key"] == store.PG_SCHEMA_KEY:
            self.current = self.script.pop(0)
            return _Result((self.current[0], ""))
        return _Result((self.current[2], ""))

    def exec_driver_sql(self, sql):
        self.log.append(sql.split(" IN ")[0])
        if not self.current[1]:
            raise sa.exc.OperationalError("LOCK", {}, type("E", (Exception,), {"sqlstate": "57014"})())

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _Engine:
    def __init__(self, conn):
        self.conn = conn
        self.connects = 0

    def connect(self):
        self.connects += 1
        return self.conn

    def dispose(self):
        pass


@pytest.fixture
def pg(monkeypatch, clock):
    def arrange(script):
        conn = _Conn(script)
        engine = _Engine(conn)
        monkeypatch.setattr(store.store_deadline, "bounded_engine", lambda *a, **k: engine)
        monkeypatch.setattr(store.store_deadline, "run", lambda key, work, deadline: work())
        monkeypatch.setattr(store.store_deadline, "current_session", lambda: None)
        monkeypatch.setattr(
            store.store_deadline,
            "remaining",
            lambda d: d - clock["t"] if d > clock["t"] else (_ for _ in ()).throw(store_deadline.Expired("x")),
        )
        return conn, engine

    return arrange


PG_URL = "postgresql+psycopg://u@h:5432/d"


def test_pg_locks_are_retried_on_one_connection_and_released_between_attempts(pg, root, clock):
    # 表のロックで 2 回失敗して 3 回目で取れる。張った接続は 1 本で、SQL は 2 つずつ 2 回と 3 つの合わせて 7 つ
    conn, engine = pg([(True, False, True), (True, False, True), (True, True, True)])
    value = store_migrating.migrating(PG_URL, root, KEY, clock["t"] + 30.0, lambda c: "ok")
    assert value == "ok"
    assert engine.connects == 1
    sql = [x for x in conn.log if x.startswith(("SELECT", "LOCK"))]
    assert len(sql) == 7
    assert conn.log.count("ROLLBACK") == 2 and conn.log[-1] == "COMMIT"
    # 取れた後は、ロックの文の上限が締め切りの残りへ置き直されている
    assert any("limit=1000ms" in x for x in conn.log)
    assert any(x.startswith("SELECT") and "limit=1000ms" not in x for x in conn.log)


def test_pg_plan_lock_miss_releases_the_table_locks_and_retries(pg, root, clock):
    conn, _ = pg([(True, True, False), (True, True, True)])
    store_migrating.migrating(PG_URL, root, KEY, clock["t"] + 30.0, lambda c: None)
    assert conn.log.count("ROLLBACK") == 1 and conn.log[-1] == "COMMIT"


def test_pg_gives_up_with_busy_when_less_than_one_attempt_is_left(pg, root, clock):
    conn, _ = pg([])
    with pytest.raises(store_migrating.MigrationBusy):
        store_migrating.migrating(PG_URL, root, KEY, clock["t"] + 0.5, lambda c: None)
    assert conn.log == []


def test_pg_gives_up_at_the_deadline_when_the_schema_key_stays_taken(pg, root, clock):
    conn, _ = pg([(False, True, True)] * 40)
    with pytest.raises(store_migrating.MigrationBusy):
        store_migrating.migrating(PG_URL, root, KEY, clock["t"] + 3.0, lambda c: None)
    assert not any(x.startswith("LOCK") for x in conn.log)


def test_a_failed_connection_does_not_show_the_url_or_the_driver_text(pg, root, clock, caplog):
    url = f"postgresql+psycopg://u:{SECRET}@h:5432/d?password={SECRET}"
    orig = type("AuthFailed", (Exception,), {})(f"password authentication failed {SECRET}")
    monkey = pg([])
    del monkey

    def boom(key, work, deadline):
        raise sa.exc.OperationalError("connect", {}, orig)

    store.store_deadline.run = boom
    with caplog.at_level(logging.DEBUG), pytest.raises(store.StoreUnreachable) as err:
        store_migrating.migrating(url, root, KEY, clock["t"] + 30.0, lambda c: None)
    text = str(err.value) + caplog.text
    assert SECRET not in text and "AuthFailed" in str(err.value)
    assert err.value.__cause__ is None and err.value.__context__ is None


# --- reading（ndf lanes wait の読み取り） ----------------------------------------------------------


def test_reading_reads_the_version_on_one_connection_and_releases_the_lock(root):
    durable.prepare_store(root)
    url = store.default_url(root)
    with store.open_store(url, root):
        pass
    with store_migrating.reading(url, root) as conn:
        assert store.read_version(conn) == store.SCHEMA_VERSION
        # 読み取りの間は共有のロックを持つので、移行の排他は取れない
        with pytest.raises(store_migrating.MigrationBusy):
            store_migrating.migrating(url, root, KEY, store.time.monotonic() - 1, lambda c: None)
    # 終えれば排他が取れる（待機の間は共有のロックを持たない）
    store_migrating.migrating(url, root, KEY, store_migrating.migration_deadline(), lambda c: None)


def test_reading_stops_at_a_newer_version_and_at_a_missing_table(root):
    durable.prepare_store(root)
    url = store.default_url(root)
    with store.open_store(url, root):
        pass
    _set_version(root, url, store.SCHEMA_VERSION + 1)
    with pytest.raises(durable.StoreFormatNewer), store_migrating.reading(url, root):
        pass
    _set_version(root, url, store.IN_PLACE_FROM - 1)
    with pytest.raises(store.StoreNotReady), store_migrating.reading(url, root):
        pass
