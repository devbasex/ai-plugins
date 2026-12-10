"""SQLite のステートマシンの DB の開き方・検査・バックアップ・戻し
（P1-1・P1-2・P1-5・P1-6。docs/specifications/ndf-rebuild.md の決定 82・I9・I11）。
"""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import sqlalchemy as sa

from ndf.contracts import limits
from ndf.core import durable, durable_locks
from ndf.progress import backup, model, store

T0 = datetime(2026, 11, 14, 0, 0, tzinfo=UTC)


@pytest.fixture
def checks(monkeypatch):
    """`quick_check` を打った回数を数える。"""
    seen: list[Path] = []
    original = durable.check_file

    def counting(path: Path) -> bool:
        seen.append(path)
        return original(path)

    monkeypatch.setattr(durable, "check_file", counting)
    return seen


def _write_one(st: store.Store, name: str = "s1") -> str:
    with store.transaction(st) as conn:
        return store.create_machine(
            conn, ("sprint", "r", name), None, {"stages": []}, [model.EventDraft("created", "conductor", "実装", rev=1)]
        )


def _names(path: Path) -> list[str]:
    conn = sqlite3.connect(path)
    try:
        return [r[0] for r in conn.execute("SELECT name FROM ndf_progress_machines ORDER BY name")]
    finally:
        conn.close()


def test_opens_in_wal_with_a_30_second_busy_timeout(root):
    with store.open_store(store.default_url(root), root) as st, st.engine.connect() as conn:
        assert conn.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"
        assert conn.exec_driver_sql("PRAGMA busy_timeout").scalar() == 30_000


def test_quick_check_runs_only_when_the_mark_is_old(root, checks):
    url = store.default_url(root)
    store.open_store(url, root, T0).close()
    assert len(checks) == 1
    store.open_store(url, root, T0 + timedelta(hours=1)).close()
    assert len(checks) == 1
    store.open_store(url, root, T0 + timedelta(hours=25)).close()
    assert len(checks) == 2


def test_broken_file_stops_without_writing(root, checks):
    path = root / store.DB_NAME
    with store.open_store(store.default_url(root), root, T0) as st:
        _write_one(st)
    with path.open("r+b") as f:
        f.write(b"\0" * 100)
    (root / store.CHECKED_MARK).unlink()
    before = path.stat()
    with pytest.raises(durable.StoreBroken, match="restore --from"):
        store.open_store(store.default_url(root), root, T0 + timedelta(hours=1))
    after = path.stat()
    assert (after.st_size, after.st_mtime_ns) == (before.st_size, before.st_mtime_ns)
    assert not (root / store.CHECKED_MARK).exists()


def test_backup_after_the_first_check_of_the_day_only(root):
    url = store.default_url(root)
    store.open_store(url, root, T0).close()
    assert len(store.backups(root)) == 1
    (root / store.CHECKED_MARK).unlink()
    store.open_store(url, root, T0 + timedelta(hours=2)).close()
    assert len(store.backups(root)) == 1
    (root / store.CHECKED_MARK).unlink()
    store.open_store(url, root, T0 + timedelta(hours=25)).close()
    assert len(store.backups(root)) == 2


def test_eighth_backup_drops_the_oldest(root):
    with store.open_store(store.default_url(root), root, T0) as st:
        taken = [store.backup(st.engine, root, T0 + timedelta(days=i), force=True) for i in range(1, 9)]
    kept = store.backups(root)
    assert len(kept) == limits.value(backup.KEEP_BACKUPS, "count")
    assert taken[-1] in kept and store.backups(root)[0] == taken[1]


def test_failed_backup_leaves_no_partial_file_and_keeps_old_ones(root, monkeypatch):
    with store.open_store(store.default_url(root), root, T0) as st:
        old = store.backups(root)

        def broken(engine, dest):
            dest.write_bytes(b"partial")
            raise OSError("容量が足りない")

        monkeypatch.setattr(store, "_write_backup", broken)
        with pytest.raises(store.BackupFailed):
            store.backup(st.engine, root, T0 + timedelta(days=2), force=True)
    assert store.backups(root) == old


def test_restore_targets_the_file_named_by_the_url(root, tmp_path, monkeypatch):
    outside = tmp_path / "elsewhere" / "mine.sqlite"
    monkeypatch.setenv("NDF_PROGRESS_DB", f"sqlite:///{outside}")
    url = store.default_url(root)
    with store.open_store(url, root, T0) as st:
        _write_one(st, "a")
        backup = store.backup(st.engine, root, T0 + timedelta(minutes=1), force=True)
        _write_one(st, "b")
    with store.open_store(f"sqlite:///{root / store.DB_NAME}", root, T0) as inside:
        _write_one(inside, "in")
    store.restore(url, root, backup, T0 + timedelta(hours=1))
    assert _names(outside) == ["a"]
    assert _names(root / store.DB_NAME) == ["in"]


def test_restore_stops_while_another_checkout_has_the_db_open(root, tmp_path):
    url = store.default_url(root)
    with store.open_store(url, root, T0) as st:
        backup = store.backup(st.engine, root, T0 + timedelta(minutes=1), force=True)
    other_root = tmp_path / "other" / ".git" / "ndf" / "state"
    other_root.mkdir(parents=True)
    # 別のチェックアウトが NDF_PROGRESS_DB でこの保存先の既定の DB を開いている（state.lock は別のもの）
    with store.open_store(url, other_root, T0), pytest.raises(durable.StoreInUse):
        store.restore(url, root, backup, T0 + timedelta(hours=1))
    assert _names(root / store.DB_NAME) == []


def test_restore_stops_while_the_store_is_in_use(root):
    url = store.default_url(root)
    with store.open_store(url, root, T0) as st:
        backup = store.backup(st.engine, root, T0 + timedelta(minutes=1), force=True)
    with durable.store_lock(root, exclusive=False), pytest.raises(durable.StoreInUse):
        store.restore(url, root, backup)
    assert not list(root.glob(f"*{store.BROKEN_MARK}*"))


def test_broken_backup_is_refused_and_nothing_moves(root):
    url = store.default_url(root)
    store.open_store(url, root, T0).close()
    bad = root / "bad.sqlite"
    bad.write_bytes(b"not a database" * 100)
    with pytest.raises(durable.StoreBroken):
        store.restore(url, root, bad)
    assert (root / store.DB_NAME).exists() and not list(root.glob(f"*{store.BROKEN_MARK}*"))


def test_db_lock_sits_next_to_the_real_file(root, tmp_path):
    # 既定の DB のロックは、保存先の退避が確かめる progress.sqlite.lock と同じ名前
    assert Path(f"{root / store.DB_NAME}{durable.LOCK_SUFFIX}").name == durable.PROGRESS_LOCK
    link = tmp_path / "link.sqlite"
    link.symlink_to(root / store.DB_NAME)
    assert store.sqlite_path(f"sqlite:///{link}") == store.sqlite_path(store.default_url(root))


def test_sqlite_path_reads_the_url_with_the_driver_and_refuses_forms_it_cannot_lock(root, tmp_path):
    db = tmp_path / "progress.sqlite"
    assert store.sqlite_path(f"sqlite+pysqlite:///{db}") == db.resolve()
    assert store.sqlite_path("postgresql://u:pw@h/db") is None
    for url in (f"sqlite:///{db}?timeout=30", "sqlite://", "sqlite:///:memory:"):
        with pytest.raises(store.UnsupportedUrl) as err:
            store.sqlite_path(url)
        assert err.value.kind == "invalid"


def test_restore_refuses_a_sqlite_url_with_a_query_without_writing(root, tmp_path):
    db = tmp_path / "progress.sqlite"
    with pytest.raises(store.UnsupportedUrl):
        store.restore(f"sqlite:///{db}?timeout=30", root, tmp_path / "missing.sqlite")
    assert not list(tmp_path.glob("progress.sqlite*"))


# --- 索引に書く接続先と、読み取り専用で開く（#4044 の受け入れ条件 1・3） ----------------------------------------


def test_index_url_writes_the_real_sqlite_file_as_an_exact_url(tmp_path, monkeypatch):
    db = tmp_path / "real" / "progress.sqlite"
    db.parent.mkdir()
    link = tmp_path / "link.sqlite"
    link.symlink_to(db)
    monkeypatch.chdir(tmp_path)
    expected = {"url": f"sqlite:///{db.resolve()}", "exact": True}
    assert store.index_url("sqlite:///real/progress.sqlite") == expected
    assert store.index_url(f"sqlite:///{link}") == expected


def test_index_url_drops_secrets_from_a_postgresql_url():
    assert store.index_url("postgresql://u@h:5432/db", {}) == {"url": "postgresql://u@h:5432/db", "exact": True}
    got = store.index_url("postgresql://u:pw@h:1/db?sslmode=require&sslpassword=x&api_token=t&sslmode=verify-full", {})
    assert got == {"url": "postgresql://u@h:1/db?sslmode=require&sslmode=verify-full", "exact": False}
    assert "pw" not in got["url"] and "sslpassword" not in got["url"] and "token" not in got["url"]


def test_index_url_keeps_only_the_query_that_names_the_db():
    """自由形式のクエリ（`options` など）に入れた認証情報も索引に書かない。接続先を決めるキーだけを残す（PR 5080 の r3-1）。"""
    got = store.index_url("postgresql://u@h:1/db?options=-c%20password%3Dx&application_name=a", {})
    assert got == {"url": "postgresql://u@h:1/db", "exact": False, "schema_pinned": False}
    want = {"url": "postgresql:///db?host=h&port=1&user=u", "exact": True}
    assert store.index_url("postgresql:///db?user=u&host=h&port=1", {}) == want


@pytest.mark.parametrize(
    ("url", "environ"),
    [("postgresql://u@h:1/db", {"PGOPTIONS": "-c search_path=lanes"}), ("postgresql://u@h:1/db?options=-csearch_path%3Dlanes", {})],
)
def test_an_index_written_with_options_is_not_opened_by_the_reader(url, environ):
    """`options`・`PGOPTIONS` で読む先のスキーマを変えうる計画は、索引を読む側が同じスキーマを読めないので開かない（PR 5137 の r5-4）。"""
    db = store.index_url(url, environ)
    assert db == {"url": "postgresql://u@h:1/db", "exact": False, "schema_pinned": False}
    assert store.indexed_url(db, {"NDF_PROGRESS_DB": "postgresql://u@h:1/db", **environ}) is None
    assert store.indexed_url(db, {"NDF_PROGRESS_DB": "postgresql://u@h:1/db"}) is None


def test_index_url_is_the_same_whatever_the_order_of_the_query():
    a = store.index_url("postgresql:///db?user=u&host=h&port=6432", {})
    b = store.index_url("postgresql:///db?port=6432&host=h&user=u", {})
    assert a == b == {"url": "postgresql:///db?host=h&port=6432&user=u", "exact": True}


def test_index_url_refuses_an_unreadable_url():
    with pytest.raises(store.UnsupportedUrl):
        store.index_url("not a url")


def test_indexed_url_returns_an_exact_url_as_is(tmp_path):
    db = {"url": f"sqlite:///{tmp_path}/progress.sqlite", "exact": True}
    assert store.indexed_url(db, {}) == db["url"]
    assert store.indexed_url({"url": "postgresql://u@h/db", "exact": True}, {"NDF_PROGRESS_DB": "postgresql://x@y/z"}) == (
        "postgresql://u@h/db"
    )


def test_indexed_url_takes_the_variable_only_when_it_names_the_same_db():
    db = store.index_url("postgresql://u:pw@h:1/db?sslmode=require", {})
    assert store.indexed_url(db, {"NDF_PROGRESS_DB": "postgresql://u:other@h:1/db?sslmode=require"}) == (
        "postgresql://u:other@h:1/db?sslmode=require"
    )
    assert store.indexed_url(db, {"NDF_PROGRESS_DB": "postgresql://u:pw@h:1/db?sslmode=require&host=elsewhere"}) is None
    assert store.indexed_url(db, {}) is None


def test_indexed_url_refuses_a_variable_with_options():
    """`options` は `search_path` などで読む先を変えうるので、外してよいキーに数えない（PR 5080 の r5-1）。"""
    db = store.index_url("postgresql://u:pw@h:1/db", {})
    assert store.indexed_url(db, {"NDF_PROGRESS_DB": "postgresql://u:pw@h:1/db?options=-csearch_path%3Dother"}) is None
    assert store.indexed_url(db, {"NDF_PROGRESS_DB": "postgresql://u:pw@h:1/db?application_name=a"}) == (
        "postgresql://u:pw@h:1/db?application_name=a"
    )


def test_indexed_url_does_not_weaken_the_server_check_of_the_launch():
    """起動側のサーバーの検証（`sslmode=verify-full` など）を索引に残し、読む側の値が同じときだけ開く（PR 5080 の r4-2）。"""
    db = store.index_url("postgresql://u:pw@h:1/db", {"PGSSLMODE": "verify-full", "PGSSLROOTCERT": "/ca.pem"})
    assert db == {"url": "postgresql://u@h:1/db?sslmode=verify-full&sslrootcert=%2Fca.pem", "exact": False}
    same = "postgresql://u:pw@h:1/db?sslmode=verify-full&sslrootcert=/ca.pem"
    assert store.indexed_url(db, {"NDF_PROGRESS_DB": same}) == ("postgresql://u:pw@h:1/db?sslmode=verify-full&sslrootcert=%2Fca.pem")
    assert store.indexed_url(db, {"NDF_PROGRESS_DB": "postgresql://u:pw@h:1/db"}) is None
    assert store.indexed_url(db, {"NDF_PROGRESS_DB": same.replace("verify-full", "disable")}) is None
    # 検証を変えうるか分からないキーを持つ変数は開かない。秘密とクライアント側の設定は除いて比べる
    assert store.indexed_url(db, {"NDF_PROGRESS_DB": same + "&unknown=1"}) is None
    assert store.indexed_url(db, {"NDF_PROGRESS_DB": same + "&sslpassword=x&application_name=a"}) is not None


def test_index_url_pins_the_default_port_against_the_readers_pgport():
    """起動側の URL にも環境にもポートが無ければ libpq の既定の 5432 を書き、読む側の PGPORT で別のポートへ行かない（r4-3）。"""
    db = store.index_url("postgresql://u@h/db", {})
    assert db == {"url": "postgresql://u@h/db?port=5432", "exact": True}
    assert store.indexed_url(db, {"PGPORT": "6432"}) == "postgresql://u@h/db?port=5432"
    hidden = store.index_url("postgresql://u:pw@h/db", {})
    assert store.indexed_url(hidden, {"NDF_PROGRESS_DB": "postgresql://u:pw@h/db", "PGPORT": "6432"}) is None


def test_index_url_pins_what_libpq_would_take_from_the_environment():
    """URL に無いホスト・ポート・ユーザー・DB 名は、起動した側の PGHOST などでクエリに補って書く。クエリの host は残す。"""
    env = {"PGHOST": "h", "PGPORT": "6432", "PGUSER": "u", "PGDATABASE": "db"}
    assert store.index_url("postgresql://", env) == {"url": "postgresql://?dbname=db&host=h&port=6432&user=u", "exact": True}
    assert store.index_url("postgresql:///db?host=/run/pg", env)["url"] == "postgresql:///db?host=%2Frun%2Fpg&port=6432&user=u"


def test_index_url_keeps_a_socket_directory_from_pghost_as_the_host():
    """PGHOST のソケットのディレクトリは、読み直してもホストのまま残るクエリの host に書く（PR 5080 の r4-4）。"""
    db = store.index_url("postgresql://u@/db", {"PGHOST": "/run/postgresql"})
    assert db == {"url": "postgresql://u@/db?host=%2Frun%2Fpostgresql&port=5432", "exact": True}
    assert store.indexed_url(db, {}) == db["url"]


def test_indexed_url_refuses_a_postgresql_url_without_a_host_or_a_db():
    """起動した側でホストか DB 名が決まらなかった接続先は、頼む側の環境で解けてしまうので開かない。"""
    for url in ("postgresql://u@/db", "postgresql://u@h/"):
        db = store.index_url(url, {})
        assert store.indexed_url(db, {"PGHOST": "h", "PGDATABASE": "db"}) is None
    hidden = store.index_url("postgresql://u:pw@/db", {})
    assert store.indexed_url(hidden, {"NDF_PROGRESS_DB": "postgresql://u:pw@/db", "PGHOST": "h"}) is None


def test_indexed_url_pins_the_variable_with_the_callers_environment():
    """パスワードを除いた接続先は、頼む側の NDF_PROGRESS_DB を頼む側の PGHOST で補い、同じ接続先のときだけ補った値で開く。"""
    db = store.index_url("postgresql://u:pw@/db", {"PGHOST": "h"})
    assert db == {"url": "postgresql://u@/db?host=h&port=5432", "exact": False}
    got = store.indexed_url(db, {"NDF_PROGRESS_DB": "postgresql://u:pw@/db", "PGHOST": "h"})
    assert got == "postgresql://u:pw@/db?host=h&port=5432"
    assert store.indexed_url(db, {"NDF_PROGRESS_DB": "postgresql://u:pw@/db", "PGHOST": "other"}) is None


def test_indexed_url_refuses_a_relative_sqlite_path():
    assert store.indexed_url({"url": "sqlite:///progress.sqlite", "exact": True}, {}) is None


def _ready(root: Path) -> str:
    """今の形の保存先と、行を 1 つ持つ DB を用意し、保存先の共有のロックを放す（ほかのプロセスとして振る舞う）。"""
    durable.prepare_store(root)
    url = store.default_url(root)
    with store.open_store(url, root, T0) as st:
        _write_one(st, "a")
    durable.release_store(root)
    return url


def _machine_names(st: store.Store) -> list[str]:
    with store.transaction(st) as conn:
        return [r.name for r in conn.execute(sa.select(store.MACHINES.c.name).order_by(store.MACHINES.c.name))]


def test_read_only_reads_committed_rows_while_a_writer_holds_the_db(root):
    url = _ready(root)
    with store.open_store(url, root, T0) as writer, writer.engine.connect() as conn:
        # 最初の実行で BEGIN IMMEDIATE が打たれ、書き込みのロックを持ったままにする
        conn.execute(sa.insert(store.MACHINES).values(id="x", level="sprint", repo="r", name="b", created_at=T0))
        with store.open_existing(url, root, read_only=True) as st:
            assert _machine_names(st) == ["a"]
        conn.rollback()


def test_read_returns_committed_rows_while_another_connection_holds_begin_immediate(root):
    """`read` は書き込みの排他を取らない。別の接続が `BEGIN IMMEDIATE` を持ったままでも、確定した行を読む（#5550 の条件 1〜3）。"""
    url = _ready(root)
    with store.open_store(url, root, T0) as writer, writer.engine.connect() as conn:
        conn.execute(sa.insert(store.MACHINES).values(id="x", level="sprint", repo="r", name="b", created_at=T0))
        with store.open_store(url, root, T0) as reader:
            names = store.read(reader, lambda c: [r.name for r in c.execute(sa.select(store.MACHINES.c.name))])
            assert names == ["a"]
        conn.rollback()


def test_read_version_does_not_take_the_write_lock(root):
    """表のバージョンを読む `_read_version` は `BEGIN IMMEDIATE` を打たず、別の接続が書き込みの排他を持っていても読める。"""
    url = _ready(root)
    with store.open_store(url, root, T0) as writer, writer.engine.connect() as conn:
        conn.execute(sa.insert(store.MACHINES).values(id="x", level="sprint", repo="r", name="b", created_at=T0))
        engine = store._sqlite_engine(writer.path)
        statements: list[str] = []
        sa.event.listen(engine, "before_cursor_execute", lambda _c, _cur, stmt, *_a: statements.append(stmt))
        assert store._read_version(engine) == store.SCHEMA_VERSION
        assert "BEGIN IMMEDIATE" not in statements
        engine.dispose()
        conn.rollback()


def test_read_goes_through_transaction_for_postgresql(root, monkeypatch):
    """PostgreSQL の `Store`（`path` が None）では、`read` は `read_within` ではなく `transaction` を通る。"""
    url = _ready(root)
    with store.open_store(url, root, T0) as st:
        st.path = None
        calls: list[str] = []
        real = store.transaction

        def spy(s):
            calls.append("transaction")
            return real(s)

        monkeypatch.setattr(store, "transaction", spy)
        monkeypatch.setattr(store, "read_within", lambda *a, **k: calls.append("read_within"))
        assert store.read(st, lambda c: c.execute(sa.text("SELECT 1")).scalar()) == 1
        assert calls == ["transaction"]


def test_read_keeps_a_connection_failure_as_store_unreachable_for_postgresql(root, monkeypatch):
    """PostgreSQL の接続の時間切れは `store_unreachable` のままで、`store_busy` にならない。"""
    url = _ready(root)
    with store.open_store(url, root, T0) as st:
        st.path = None

        class ConnectionTimeout(Exception):
            pass

        def refuse(*_a, **_k):
            raise sa.exc.OperationalError("connect", {}, ConnectionTimeout("timeout expired"))

        monkeypatch.setattr(st.engine, "begin", refuse)
        with pytest.raises(store.StoreUnreachable):
            store.read(st, lambda c: None)


def test_read_on_open_store_sets_the_remaining_deadline_as_busy_timeout(root, monkeypatch):
    """`open_store` で開いた `Store` も、`read` に渡した締め切りの残りを接続の `busy_timeout` にする（既定の 30 秒を待たない）。"""
    url = _ready(root)
    with store.open_store(url, root, T0) as st:
        monkeypatch.setattr(store.store_deadline, "time", SimpleNamespace(monotonic=lambda: 100.0))
        got = store.read(st, lambda c: c.exec_driver_sql("PRAGMA busy_timeout").scalar(), deadline=107.5)
    assert got == 7_500


def test_read_only_connection_waits_until_the_deadline(root, monkeypatch):
    """読み取り専用の接続は busy の待ちに締め切りまでの残りを渡し、締め切りが無ければ `busy_timeout` を渡す。

    WAL の共有メモリを作り直す読み手がいる間、同時に開いたほかの読み手は busy になる。待ち 0 秒の接続では読み手どうしで
    読めない計画を作る（PR 5131 の CI）。時計と接続を差し替え、実際のロック待ちをせずに渡す値だけを確かめる。"""
    url = _ready(root)
    monkeypatch.setattr(store.store_deadline, "time", SimpleNamespace(monotonic=lambda: 100.0))
    waits: list[float] = []
    real_connect = sqlite3.connect

    def spy(database, *args, **kwargs):
        if str(database).endswith("?mode=ro"):
            waits.append(kwargs["timeout"])
        return real_connect(database, *args, **kwargs)

    monkeypatch.setattr(store.sqlite3, "connect", spy)
    seen: dict[float | None, set[float]] = {}
    for deadline in (107.5, None):
        waits.clear()
        with store.open_existing(url, root, deadline=deadline, read_only=True) as st:
            assert _machine_names(st) == ["a"]
        seen[deadline] = set(waits)
    assert seen == {107.5: {7.5}, None: {limits.seconds(store.BUSY_TIMEOUT)}}


def test_read_only_refuses_writes(progress_url, root):
    if store.sqlite_path(progress_url) is not None:
        _ready(root)
    else:
        store.open_store(progress_url, root, T0).close()
    with store.open_existing(progress_url, root, read_only=True) as st, pytest.raises(sa.exc.DBAPIError):
        with st.engine.begin() as conn:
            conn.execute(sa.insert(store.MACHINES).values(id="ro", level="sprint", repo="r", name="ro", created_at=T0))


def test_read_only_leaves_the_mark_backups_and_tables_as_they_are(root):
    url = _ready(root)
    (root / store.CHECKED_MARK).unlink()
    backups_before = sorted(p.name for p in (root / store.BACKUP_DIR).glob("*")) if (root / store.BACKUP_DIR).exists() else []
    db = root / store.DB_NAME
    before = db.read_bytes()
    with store.open_existing(url, root, read_only=True) as st:
        assert _machine_names(st) == ["a"]
    assert not (root / store.CHECKED_MARK).exists()
    after_backups = sorted(p.name for p in (root / store.BACKUP_DIR).glob("*")) if (root / store.BACKUP_DIR).exists() else []
    assert after_backups == backups_before
    assert db.read_bytes() == before


def test_read_only_without_the_db_stops_without_creating_files(root):
    durable.prepare_store(root)
    durable.release_store(root)
    before = sorted(p.name for p in root.parent.rglob("*"))
    with pytest.raises(store.StoreNotReady):
        store.open_existing(store.default_url(root), root, read_only=True)
    assert sorted(p.name for p in root.parent.rglob("*")) == before


@pytest.mark.parametrize(
    "lock_of",
    [
        # DB の実ファイルはあっても、その隣のロックのファイルが無い（PR 5080 の r3-5）
        pytest.param(lambda url, root: Path(f"{store.sqlite_path(url)}{durable.LOCK_SUFFIX}"), id="db-lock"),
        # 保存先のロック（`state.lock`）が無い（PR 5080 の r4-5）
        pytest.param(lambda url, root: durable_locks.store_lock_path(root), id="store-lock"),
    ],
)
def test_read_only_without_the_lock_file_stops_without_creating_it(root, lock_of):
    """ロックのファイルが無ければ、読み取り専用はそれを作らずに断る。"""
    url = _ready(root)
    lock = lock_of(url, root)
    lock.unlink()
    with pytest.raises(store.StoreNotReady):
        store.open_existing(url, root, read_only=True)
    assert not lock.exists()


def test_read_only_without_the_tables_is_not_ready(root):
    durable.prepare_store(root)
    durable.release_store(root)
    sqlite3.connect(root / store.DB_NAME).close()
    with pytest.raises(store.StoreNotReady):
        store.open_existing(store.default_url(root), root, read_only=True)


def test_read_only_does_not_wait_while_a_restore_holds_the_store(root):
    url = _ready(root)
    with durable.store_lock(root, exclusive=True), pytest.raises(durable.StoreInUse):
        store.open_existing(url, root, read_only=True)
    with store.db_lock(root / store.DB_NAME, exclusive=True), pytest.raises(durable.StoreInUse):
        store.open_existing(url, root, read_only=True)


def test_read_only_reports_an_unopenable_db_as_unreachable(root, monkeypatch):
    url = _ready(root)

    def refuse(*_a, **_k):
        raise sqlite3.OperationalError("attempt to write a readonly database")

    monkeypatch.setattr(store.sqlite3, "connect", refuse)
    with pytest.raises(store.StoreUnreachable):
        store.open_existing(url, root, read_only=True)


def test_read_only_reports_lock_contention_as_busy(root, monkeypatch):
    url = _ready(root)

    def busy(*_a, **_k):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(store.sqlite3, "connect", busy)
    with pytest.raises(store.StoreBusy):
        store.open_existing(url, root, read_only=True)


def test_indexed_url_refuses_an_exact_url_the_readers_environment_would_fill():
    """`exact` でも、URL に無い接続先や検証の項目を読む側の環境変数（`PGHOSTADDR`・`PGSSLMODE` など）が補うなら開かない。
    libpq が補うと、索引を書いた側と違う接続先・検証で、索引のホストの認証情報を使ってしまう（PR 5137 の r2-1）。"""
    db = store.index_url("postgresql://u@h:1/db", {})
    assert db["exact"] is True
    assert store.indexed_url(db, {"PGHOSTADDR": "10.0.0.9"}) is None
    assert store.indexed_url(db, {"PGSSLMODE": "disable"}) is None
    # 索引が既に持つ項目は URL が勝つので、読む側の環境変数があっても開く
    pinned = store.index_url("postgresql://u@h:1/db?sslmode=verify-full", {})
    assert store.indexed_url(pinned, {"PGSSLMODE": "disable", "PGPORT": "6432"}) == pinned["url"]


@pytest.mark.parametrize(
    "url, environ",
    [
        ("postgresql://u@h:1/db?service=main", {}),
        ("postgresql://u@h:1/db?service=main", {"PGSERVICEFILE": "/home/u/.pg_service.conf"}),
        ("postgresql://u@h:1/db?sslmode=verify-full", {"PGSERVICE": "main"}),
        ("postgresql://u@h:1/db?sslmode=verify-full", {"PGSERVICEFILE": "/home/u/.pg_service.conf"}),
    ],
)
def test_indexed_url_refuses_a_postgresql_url_that_reads_a_service_file(url, environ):
    """サービスファイルは読む側の定義が索引を書いた側と同じかを確かめられない。libpq がそこから接続先や検証を補うと、
    索引と違うサーバーへ認証情報を送りうるので、`exact` の真偽によらず開かない（PR 5137 の r5-3）。"""
    exact = store.index_url(url, {})
    assert store.indexed_url(exact, environ) is None
    hidden = store.index_url(url.replace("u@", "u:pw@"), {})
    assert hidden["exact"] is False
    assert store.indexed_url(hidden, {"NDF_PROGRESS_DB": url.replace("u@", "u:pw@"), **environ}) is None
