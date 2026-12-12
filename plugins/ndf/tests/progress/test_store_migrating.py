"""保存先の表のバージョン 3 と、旧バージョン（バージョン 2）の保存先の扱い・移行の部品（#5101）。

SQLite は本物の保存先で、PostgreSQL の試行は DB の応答を差し替えて確かめる。締め切りと待ちは差し替えた時計で進め、本物の時間を待たない。
"""

from __future__ import annotations

import logging
from contextlib import nullcontext
from datetime import UTC, datetime
from types import SimpleNamespace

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


def test_a_new_store_is_made_at_version_2_which_the_previous_version_can_share(root, monkeypatch):
    url = store.default_url(root)
    with store.open_store(url, root):
        pass
    assert _version(url) == store.IN_PLACE_FROM == 2
    monkeypatch.setattr(store, "SCHEMA_VERSION", 2)
    store.open_store(url, root).close()


def test_a_schema_written_by_another_process_after_the_check_is_kept(root, monkeypatch):
    """表の有無を確かめた後にほかのプロセスが表を作っていたら、排他の中で読み直し、その値を書き換えない。"""
    url = store.default_url(root)
    with store.open_store(url, root) as st:
        _set_version(root, url, store.SCHEMA_VERSION)
        monkeypatch.setattr(store, "_engine_version", lambda engine: None)
        store.ensure_schema(st, datetime.now(UTC))
        assert _version(url) == store.SCHEMA_VERSION
        _set_version(root, url, store.SCHEMA_VERSION + 1)
        with pytest.raises(durable.StoreFormatNewer):
            store.ensure_schema(st, datetime.now(UTC))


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
    _set_version(root, url, store.SCHEMA_VERSION)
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


def _migrate_pg(root, deadline, body, confirm=None):
    """旧バージョンの停止と接続設定を確かめたとして、PostgreSQL の移行を呼ぶ。"""
    return store_migrating.migrating(PG_URL, root, KEY, deadline, body, store_migrating.PgTerms(True, confirm, True))


def test_pg_locks_are_retried_on_one_connection_and_released_between_attempts(pg, root, clock):
    # 表のロックで 2 回失敗して 3 回目で取れる。張った接続は 1 本で、SQL は 2 つずつ 2 回と 3 つの合わせて 7 つ
    conn, engine = pg([(True, False, True), (True, False, True), (True, True, True)])
    value = _migrate_pg(root, clock["t"] + 30.0, lambda c: "ok")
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
    _migrate_pg(root, clock["t"] + 30.0, lambda c: None)
    assert conn.log.count("ROLLBACK") == 1 and conn.log[-1] == "COMMIT"


def test_pg_gives_up_with_busy_when_less_than_one_attempt_is_left(pg, root, clock):
    conn, _ = pg([])
    with pytest.raises(store_migrating.MigrationBusy):
        _migrate_pg(root, clock["t"] + 0.5, lambda c: None)
    assert conn.log == []


def test_pg_gives_up_at_the_deadline_when_the_schema_key_stays_taken(pg, root, clock):
    conn, _ = pg([(False, True, True)] * 40)
    with pytest.raises(store_migrating.MigrationBusy):
        _migrate_pg(root, clock["t"] + 3.0, lambda c: None)
    assert not any(x.startswith("LOCK") for x in conn.log)


def test_a_failed_connection_does_not_show_the_url_or_the_driver_text(pg, root, clock, caplog, monkeypatch):
    url = f"postgresql+psycopg://u:{SECRET}@h:5432/d"
    orig = type("AuthFailed", (Exception,), {})(f"password authentication failed {SECRET}")
    pg([])

    def boom(key, work, deadline):
        raise sa.exc.OperationalError("connect", {}, orig)

    monkeypatch.setattr(store_deadline, "run", boom)
    with caplog.at_level(logging.DEBUG), pytest.raises(store.StoreUnreachable) as err:
        store_migrating.migrating(
            url, root, KEY, clock["t"] + 30.0, lambda c: None, store_migrating.PgTerms(old_stopped=True, old_settings_checked=True)
        )
    text = str(err.value) + caplog.text
    assert SECRET not in text and "AuthFailed" in str(err.value)
    assert err.value.__cause__ is None and err.value.__context__ is None


@pytest.mark.parametrize(
    "url, stopped, checked, told",
    [
        (PG_URL, False, True, "止まっていることを確かめていない"),
        (PG_URL, True, False, "接続設定に"),
        (f"{PG_URL}?password={SECRET}", True, True, "PGPASSWORD"),
    ],
    ids=["old-version-not-confirmed", "old-settings-not-checked", "password-in-the-query"],
)
def test_pg_does_not_migrate_before_the_conditions_are_met(pg, root, clock, url, stopped, checked, told):
    _, engine = pg([])
    terms = store_migrating.PgTerms(old_stopped=stopped, old_settings_checked=checked)
    with pytest.raises(store_migrating.MigrationNotReady, match=told) as err:
        store_migrating.migrating(url, root, KEY, clock["t"] + 30.0, lambda c: None, terms)
    assert engine.connects == 0 and SECRET not in str(err.value)


# --- 確定したか分からない試行の後始末 ---


@pytest.fixture
def settling(pg, root, clock, monkeypatch):
    """コミットの前か途中で終わった試行の後始末を再現する。`alive` は接続が残っているかの読みの並び（最後の値を繰り返す）。"""

    def arrange(alive=(False,), commit_error=None, expired=False, body=lambda c: "moved", confirm=lambda c: "moved"):
        conn, _ = pg([(True, True, True)])
        session = store_deadline.Session(None, {"application_name": "m"}, "h", "", 5432, 77)
        seen = SimpleNamespace(opened=0, stops=[])
        answers = list(alive)
        deadline = clock["t"] + 30.0

        def run(key, work, stop):
            seen.stops.append(stop - deadline)
            value = work()
            if expired and key.startswith("migrate:"):
                clock["t"] = deadline
                raise store_deadline.Expired("x")
            return value

        def checking(got):
            assert got is session
            seen.opened += 1
            return nullcontext(SimpleNamespace(connection="sa"))

        if commit_error is not None:

            def commit(trans):
                trans.is_active = False
                raise commit_error

            monkeypatch.setattr(_Trans, "commit", commit)
        monkeypatch.setattr(store_deadline, "run", run)
        monkeypatch.setattr(store_deadline, "current_session", lambda: session)
        monkeypatch.setattr(store_deadline, "checking_connection", checking)
        monkeypatch.setattr(store_deadline, "backend_alive", lambda c, s: answers.pop(0) if len(answers) > 1 else answers[0])
        return (lambda: _migrate_pg(root, deadline, body, confirm)), seen

    return arrange


def _cut():
    return sa.exc.OperationalError("COMMIT", {}, type("ConnectionLost", (Exception,), {})(SECRET))


@pytest.mark.parametrize("how", [{"expired": True}, {"commit_error": _cut()}], ids=["deadline", "connection-cut-in-commit"])
def test_pg_a_commit_without_an_answer_is_settled_by_reading_the_store(settling, how):
    go, seen = settling(alive=(True, False), **how)
    assert go() == "moved"
    assert seen.opened == 1  # 終わりと確定の有無を 1 本の接続で読む
    go, _ = settling(confirm=lambda c: None, **how)
    with pytest.raises(store.StoreBusy, match="何も書いていない"):
        go()
    go, _ = settling(alive=(True,), **how)
    with pytest.raises(store_migrating.MigrationUnknown) as err:
        go()
    assert SECRET not in str(err.value) and err.value.__cause__ is None and err.value.__context__ is None


def test_pg_settling_ends_at_one_absolute_time_after_the_deadline(settling, clock):
    go, seen = settling(alive=(True,), expired=True)
    with pytest.raises(store_migrating.MigrationUnknown):
        go()
    assert seen.stops == [0.0, store_migrating.CLEANUP_GRACE]
    assert clock["t"] < 1030.0 + store_migrating.CLEANUP_GRACE + 0.2


def test_the_checking_connection_goes_to_the_same_server_and_keeps_the_given_options(monkeypatch):
    params = {"application_name": "m", "host": "h1,h2", "options": "-c search_path=ndf", "dbname": "d"}
    session = store_deadline.Session(None, params, "h2", "10.0.0.2", 5433, 77)
    monkeypatch.setattr(store_deadline, "_kill_connection", lambda **given: given)
    got = store_deadline.checking_connection(session)
    assert (got["host"], got["hostaddr"], got["port"], got["dbname"]) == ("h2", "10.0.0.2", 5433, "d")
    assert got["options"] == "-c search_path=ndf -c statement_timeout=3000"


# --- reading（ndf lanes wait の読み取り） ----------------------------------------------------------


def test_reading_reads_the_version_on_one_connection_and_releases_the_lock(root):
    durable.prepare_store(root)
    url = store.default_url(root)
    with store.open_store(url, root):
        pass
    with store_migrating.reading(url, root) as conn:
        assert store.read_version(conn) == store.IN_PLACE_FROM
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
