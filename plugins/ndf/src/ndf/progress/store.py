"""ステートマシンの保存（SQLite と PostgreSQL）と、ステートマシンの DB の検査・バックアップ・戻し
（docs/specifications/ndf-rebuild.md の決定 81・82）。

- 接続先は URL で決める。`NDF_PROGRESS_DB` があればその値、無ければチェックアウトの保存先の
  `sqlite:///<保存先>/progress.sqlite`。ローカルは SQLite、Factory は PostgreSQL の URL を渡す
- ステートマシンの DB は DBOS の表を持たない。DBOS の記録は実行のキーごとに分かれる（`ndf.core.durable`）
- SQLite: 実ファイルへ接続する前に `<実ファイル>.lock` を共有で取り、全接続を閉じるまで持つ（`db_lock`）。
  WAL と `busy_timeout` 30 秒で開き、書くトランザクションは `BEGIN IMMEDIATE` で始める。目印 `progress.checked` が
  24 時間より古いか無ければ、`maint_lock` を待って取り、目印を読み直してから `quick_check` とバックアップを行う
- PostgreSQL: `PRAGMA`・`quick_check`・バックアップを行わない。状態を変える操作は `pg_try_advisory_lock` で 1 つに限る
- 表は 4 つ（ステートマシン・定義の改訂・進行の事象・表のバージョン）。事象と定義の改訂は追記だけで、更新も削除もしない

ロックを取る順序は `state.lock` → `<実ファイル>.lock` → `maint.lock` の 1 方向にする（`ndf.core.durable` の順序に従う）。
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import logging
import os
import sqlite3
import time
from collections.abc import Callable, Collection, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import IO, Any, Optional, TypeVar

import sqlalchemy as sa
import tenacity
from sqlalchemy import event as sa_event

from ndf import process_group
from ndf.contracts import limits
from ndf.core import durable, durable_locks
from ndf.progress import backup as _backup
from ndf.progress import model, stages, store_deadline

# バックアップと戻しの名前は ndf.progress.backup が持つ。呼び手（command・テスト）は store から引く
from ndf.progress.backup import (  # noqa: F401
    BACKUP_DIR,
    BACKUP_PREFIX,
    BROKEN_MARK,
    RESTORING_SUFFIX,
    BackupFailed,
    _write_backup,
    backups,
    latest_backup,
)

log = logging.getLogger(__name__)

# 保存先の中の既定の DB のファイル名。ロックのファイル名（durable.PROGRESS_LOCK）はこれに .lock を足したもの
DB_NAME = "progress.sqlite"
# ステートマシンの DB の検査の目印（保存先の中）
CHECKED_MARK = "progress.checked"
# 書き込みの待ちの上限の方針（contracts/limits/）
BUSY_TIMEOUT = "progress.busy-timeout"
# SQLite のエラーの文言で取り合い（StoreBusy）と破損（StoreBroken）を見分ける語
BUSY_MARKERS = ("locked", "busy")
BROKEN_MARKERS = ("malformed", "not a database")
# 締め切りのある操作の上限（PostgreSQL の接続のサーバー側の上限の秒。contracts/limits/）
TOUCHES = "parallel-run.touches"
T = TypeVar("T")
# 表のバージョン（ndf_progress_meta の schema_version）
SCHEMA_VERSION = 2
SCHEMA_VERSION_KEY = "schema_version"
# PostgreSQL のステートマシンの操作の排他（pg_try_advisory_lock の 2 引数の形）の第 1 引数。値は "NDFP" の 4 バイト。
# DBOS の記録のキーのロック（durable.RUN_LOCK_SPACE）と値の空間を分ける
PG_LOCK_SPACE = 0x4E444650
# 表を作るときに PostgreSQL のプロセスどうしを直列にする第 2 引数
PG_SCHEMA_KEY = 0

META = sa.MetaData()
MACHINES = sa.Table(
    "ndf_progress_machines",
    META,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column("level", sa.Text, nullable=False),
    sa.Column("repo", sa.Text, nullable=False),
    sa.Column("name", sa.Text, nullable=False),
    sa.Column("parent_id", sa.Text, nullable=True),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
)
DEFINITIONS = sa.Table(
    "ndf_progress_definitions",
    META,
    sa.Column("machine_id", sa.Text, primary_key=True),
    sa.Column("rev", sa.Integer, primary_key=True),
    sa.Column("definition", sa.JSON, nullable=False),
    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
)
EVENTS = sa.Table(
    "ndf_progress_events",
    META,
    sa.Column("machine_id", sa.Text, primary_key=True),
    sa.Column("seq", sa.Integer, primary_key=True),
    sa.Column("rev", sa.Integer, nullable=True),
    sa.Column("row_key", sa.Text, nullable=True),
    sa.Column("kind", sa.Text, nullable=False),
    sa.Column("state", sa.Text, nullable=True),
    sa.Column("actor", sa.Text, nullable=False),
    sa.Column("reason", sa.Text, nullable=True),
    sa.Column("payload", sa.JSON, nullable=True),
    sa.Column("dedupe_key", sa.Text, nullable=True, unique=True),
    sa.Column("at", sa.DateTime(timezone=True), nullable=False),
)
VERSIONS = sa.Table(
    "ndf_progress_meta",
    META,
    sa.Column("key", sa.Text, primary_key=True),
    sa.Column("value", sa.Integer, nullable=False),
)


class StoreBusy(durable.StoreStopped):
    """SQLite の `database is locked` が `busy_timeout` を超えた。"""

    kind = "store_busy"


class StoreUnreachable(durable.StoreStopped):
    """DB へ繋げない・使えない（接続・認証の失敗・途中の切断、ファイルを開けない・ディスクの誤り）。DB は壊れていない。"""

    kind = "store_unreachable"


class UnsupportedUrl(durable.StoreStopped):
    """ステートマシンの DB の URL の形を受けない（SQLite の URL のクエリ・メモリの DB）。何も開いていない。"""

    kind = "invalid"


class StoreNotReady(durable.StoreStopped):
    """読むだけで開く経路で、保存先か DB が用意・移行されていない（`open_existing`）。何も変えていない。"""

    kind = "precondition"


class RestoreUnsupported(durable.StoreStopped):
    """PostgreSQL の URL で戻しを求めた。バックアップと戻しは DB の運用で行う。"""

    kind = "restore_unsupported"


class Conflict(Exception):
    """事象の番号がぶつかった（同時の追記。I2）。読み直して判定し直す。"""


# 番号のぶつかり（同時の追記）で読み直して書き直す回数の方針（contracts/limits/）
APPEND = "progress.append"
# サブコマンド ndf progress が事象を書くときの書き手（contracts/workflow/progress.json の actors の conductor）
ACTOR = "conductor"


def append_attempts() -> int:
    """番号のぶつかりで読み直して書き直す回数。"""
    return int(limits.value(APPEND, "attempts"))


def retrying_transaction(st: Store, write: Callable[[Any], list[int]]) -> list[int]:
    """`write(conn)` を 1 つのトランザクションで打つ。番号がぶつかれば（`Conflict`）`append_attempts` 回まで打ち直す。"""
    attempts = append_attempts()
    for attempt in range(1, attempts + 1):
        try:
            with transaction(st) as conn:
                return write(conn)
        except Conflict:
            if attempt == attempts:
                raise
    raise AssertionError("到達しない")


# --- 接続先とロック ------------------------------------------------------------------------


def sqlite_path(url: str) -> Optional[Path]:
    """SQLite の URL なら `os.path.realpath` で解いた実ファイルのパス、PostgreSQL の URL なら None。

    URL は SQLAlchemy の解析で読み、接続・検査・ロック・戻しが同じ実ファイルを指すようにする。接続は実ファイルの
    パスだけで開くため、SQLite の URL のクエリ（`?timeout=30` など）・メモリの DB・ファイルの無い URL は、何かを開く前に
    `UnsupportedUrl` で断る。
    """
    try:
        parsed = sa.engine.make_url(url)
    except sa.exc.ArgumentError as exc:
        # 本文は URL を含みうるので出さない
        raise UnsupportedUrl("ステートマシンの DB の URL を読めない") from exc
    if parsed.get_backend_name() != "sqlite":
        return None
    shown = parsed.render_as_string(hide_password=True)
    if parsed.query:
        raise UnsupportedUrl(f"ステートマシンの DB の SQLite の URL にクエリは書けない（ファイルのパスだけを書く）: {shown}")
    if not parsed.database or parsed.database == ":memory:":
        raise UnsupportedUrl(f"ステートマシンの DB の SQLite の URL にファイルのパスが無い: {shown}")
    return Path(os.path.realpath(parsed.database))


def default_url(root: Path) -> str:
    """`NDF_PROGRESS_DB` があればその値、無ければ保存先の既定の SQLite の URL。"""
    given = os.environ.get("NDF_PROGRESS_DB")
    return given if given else f"{durable.SQLITE_PREFIX}{root / DB_NAME}"


# URL に無ければ libpq が環境変数から補う PostgreSQL の接続先の項目（URL の項目・クエリのキー・環境変数・決まらなければ開かないか）
PG_PINNED = (
    ("host", "host", "PGHOST", True),
    ("port", "port", "PGPORT", False),
    ("username", "user", "PGUSER", False),
    ("database", "dbname", "PGDATABASE", True),
)


# 索引に書いてよい PostgreSQL の URL のクエリのキー（接続先を決めるものだけ）
PG_QUERY_KEYS = frozenset(key for _, key, _, _ in PG_PINNED)


def _pg_pinned(parsed: sa.engine.URL, environ: Mapping[str, str]) -> Optional[sa.engine.URL]:
    """URL にもクエリにも無い接続先の項目を、libpq と同じく `environ` の `PGHOST` などで補った URL（#4044）。

    接続を開くプロセスごとに環境変数は違いうるので、索引には補った値を書く。ホストか DB 名が決まらなければ None。"""
    filled: dict[str, Any] = {}
    for part, key, env, required in PG_PINNED:
        if getattr(parsed, part) not in (None, "") or key in parsed.query:
            continue
        given = environ.get(env)
        if given and (part != "port" or given.isdigit()):
            filled[part] = int(given) if part == "port" else given
        elif required:
            return None
    return parsed.set(**filled)


def index_url(url: str, environ: Mapping[str, str] = os.environ) -> dict[str, Any]:
    """マシンの計画の索引に書く接続先 `{"url", "exact"}` を、認証情報を除いて作る（#4044）。

    SQLite は実ファイルの絶対パスの URL で、`exact` は真。PostgreSQL は URL に無いホスト・ポート・ユーザー・DB 名を `environ` の
    `PGHOST` などで補い（`_pg_pinned`。決まらなければ補わずに書き、`indexed_url` が開かない）、パスワードと、接続先を決める
    キー（`PG_QUERY_KEYS`）でないクエリを除く。自由形式のクエリ（`options` など）は認証情報を持ちうるので書かない（PR 5080 の
    r3-1）。残りのクエリはキーの順に並べて組み直す。除いたものが無ければ `exact` は真。
    読めない URL は `UnsupportedUrl`。
    """
    path = sqlite_path(url)  # 読めない URL は make_url より先にここで断る（本文に URL を出さない）
    if path is not None:
        return {"url": f"{durable.SQLITE_PREFIX}{path}", "exact": True}
    parsed = sa.engine.make_url(url)
    pinned = _pg_pinned(parsed, environ) or parsed
    query = {k: pinned.query[k] for k in sorted(pinned.query) if k in PG_QUERY_KEYS}
    # URL.set(password=None) はパスワードを除かないので、URL.create で組み直す
    rebuilt = sa.engine.URL.create(pinned.drivername, pinned.username, None, pinned.host, pinned.port, pinned.database, query)
    exact = pinned.password is None and len(query) == len(pinned.query)
    return {"url": rebuilt.render_as_string(hide_password=False), "exact": exact}


def indexed_url(db: Mapping[str, Any], environ: Mapping[str, str]) -> Optional[str]:
    """索引の接続先 `db` から、開いてよい URL を解く。解けなければ None（#4044）。

    相対パスの SQLite は、呼んだ側の作業ディレクトリで解けてしまうので開かない。ホストか DB 名の無い PostgreSQL は、計画を
    起動した側で決まらなかった接続先なので開かない。`exact` が偽なら、`environ` の `NDF_PROGRESS_DB` を同じように補って除いた
    値が同じ接続先を指すときだけ、補った値（認証情報を含む）を返す。
    """
    url = db.get("url")
    if not isinstance(url, str):
        return None
    if sqlite_path(url) is not None:
        # sqlite_path が通れば、SQLite の URL はファイルのパスを持つ
        if not os.path.isabs(str(sa.engine.make_url(url).database)):
            return None
    elif _pg_pinned(sa.engine.make_url(url), {}) is None:
        return None
    if db.get("exact") is True:
        return url
    given = environ.get("NDF_PROGRESS_DB")
    if not given or index_url(given, environ)["url"] != url:
        return None
    pinned = _pg_pinned(sa.engine.make_url(given), environ)
    return None if pinned is None else pinned.render_as_string(hide_password=False)


def _flock(handle: IO[str], exclusive: bool, path: Path) -> None:
    if not exclusive:
        fcntl.flock(handle, fcntl.LOCK_SH)
        return
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        raise durable.StoreInUse(f"ステートマシンの DB をほかのプロセスが開いている: {path}", (path,)) from exc


@contextmanager
def db_lock(path: Path, exclusive: bool, wait: bool = True) -> Iterator[Path]:
    """実ファイルの隣の `<実ファイル>.lock` を取る。共有は待って取り、排他は待たずに試す（取れなければ `StoreInUse`）。

    `wait` が偽の共有は待たずに試し、取れなければ `StoreBusy`（締め切りのある読み出し。#4295）。

    実ファイルが保存先の中でも外でも取る。どのチェックアウトから・どの URL の書き方で開いても同じパスに解ける（I11）。
    """
    lock = Path(f"{path}{durable.LOCK_SUFFIX}")
    handle = durable.open_lock_file(lock)
    try:
        if exclusive or wait:
            _flock(handle, exclusive, lock)
        elif not durable_locks.try_flock(handle, fcntl.LOCK_SH):
            raise StoreBusy(f"ステートマシンの DB をほかのプロセスが排他で開いている: {path}")
        yield lock
    finally:
        handle.close()


# --- 開く --------------------------------------------------------------------------------


@dataclass
class Store:
    """開いたステートマシンの DB。`close` で全接続を閉じ、`<実ファイル>.lock` を放す。"""

    url: str
    root: Path
    engine: sa.Engine
    path: Optional[Path]
    warnings: list[str] = field(default_factory=list)
    stack: ExitStack = field(default_factory=ExitStack)
    # 保存先の閲覧範囲を開いた OS の利用者だけに限れたか（`restrict`）。偽なら判定の自由記述を伏せて書く（#3959）
    private: bool = False
    # SQLite の接続へ当てる締め切り（`open_existing` の `deadline` と `run_within`）
    until: store_deadline.Until = field(default_factory=store_deadline.Until)

    def close(self) -> None:
        self.engine.dispose()
        self.stack.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


def _sqlite_engine(path: Path, until: Optional[store_deadline.Until] = None) -> sa.Engine:
    """WAL と busy_timeout で開き、トランザクションを `BEGIN IMMEDIATE` で始める Engine（接続はまだしない）。

    `until` に締め切りがあれば、接続を張るたびに、その時点の残り時間を `busy_timeout` にする。"""
    busy = limits.seconds(BUSY_TIMEOUT)
    engine = sa.create_engine(f"{durable.SQLITE_PREFIX}{path}", connect_args={"timeout": busy}, poolclass=sa.NullPool)

    @sa_event.listens_for(engine, "connect")
    def _pragmas(dbapi_conn: Any, _record: Any) -> None:
        # pysqlite の暗黙の BEGIN を止め、begin の事象で BEGIN IMMEDIATE を打つ（読んでから書く間の取り合いを避ける）
        dbapi_conn.isolation_level = None
        left = busy if until is None or until.at is None else store_deadline.remaining(until.at)
        cur = dbapi_conn.cursor()
        # 締め切りがあれば、journal_mode の確かめの待ちも残り時間で区切るので busy_timeout を先に置く
        cur.execute(f"PRAGMA busy_timeout={int(left * 1000)}")
        cur.execute("PRAGMA journal_mode=WAL")
        cur.close()

    @sa_event.listens_for(engine, "begin")
    def _begin(conn: sa.Connection) -> None:
        conn.exec_driver_sql("BEGIN IMMEDIATE")

    return engine


def _timed_out(error: Any) -> bool:
    """締め切りのある PostgreSQL の操作の、接続の待ちの上限と取り消し（SQLSTATE 57014）。"""
    return type(error).__name__ == "ConnectionTimeout" or getattr(error, "sqlstate", None) == "57014"


@contextmanager
def _translated(store: Store, bounded: bool = False) -> Iterator[None]:
    """SQLite の取り合いと破損、DB へ繋げない・切れたことを停止理由へ包み直す。破損を受けたら検査の目印を消す。

    `bounded`（締め切りを渡した操作）では、接続の待ちの上限と取り消しを `StoreBusy` にする。"""
    try:
        yield
    except sa.exc.OperationalError as exc:
        text = str(exc.orig)
        if bounded and _timed_out(exc.orig):
            raise StoreBusy(f"ステートマシンの DB の操作が締め切りに届いた: {type(exc.orig).__name__}") from exc
        if any(m in text for m in BUSY_MARKERS):
            raise StoreBusy(f"ステートマシンの DB の書き込みが {limits.seconds(BUSY_TIMEOUT):g} 秒を超えて待った: {text}") from exc
        # 接続の失敗・認証の失敗・途中の切断。接続 URL のパスワードを結果 JSON・ログへ出さない
        shown = store.engine.url.render_as_string(hide_password=True)
        raise StoreUnreachable(f"ステートマシンの DB へ繋げない・使えない（{shown}）: {type(exc.orig).__name__}") from exc
    except sa.exc.DatabaseError as exc:
        text = str(exc.orig)
        if any(m in text for m in BROKEN_MARKERS):
            (store.root / CHECKED_MARK).unlink(missing_ok=True)
            raise durable.StoreBroken(f"ステートマシンの DB が壊れている: {exc.orig}") from exc
        raise


def _read_version(engine: sa.Engine) -> Optional[int]:
    with engine.connect() as conn:
        if not sa.inspect(conn).has_table(VERSIONS.name):
            return None
        return conn.execute(sa.select(VERSIONS.c.value).where(VERSIONS.c.key == SCHEMA_VERSION_KEY)).scalar()


def _write_schema(engine: sa.Engine) -> None:
    """表の無い DB へ表を作り、表のバージョンを書く。"""
    with engine.begin() as conn:
        if conn.dialect.name == "postgresql":
            conn.execute(sa.text("SELECT pg_advisory_xact_lock(:space, :key)"), {"space": PG_LOCK_SPACE, "key": PG_SCHEMA_KEY})
        META.create_all(conn)
        conn.execute(sa.delete(VERSIONS).where(VERSIONS.c.key == SCHEMA_VERSION_KEY))
        conn.execute(sa.insert(VERSIONS).values(key=SCHEMA_VERSION_KEY, value=SCHEMA_VERSION))


def ensure_schema(store: Store, now: datetime) -> None:
    """表が無ければ作る。古いバージョンの表は変えずに止まり、新しいバージョンの表にも触れない。"""
    with _translated(store):
        found = _read_version(store.engine)
        if found is not None and found > SCHEMA_VERSION:
            # 接続 URL のパスワードを結果 JSON・ログへ出さない
            shown = store.engine.url.render_as_string(hide_password=True)
            raise durable.StoreFormatNewer(f"ステートマシンの表のバージョン {found} が自分の {SCHEMA_VERSION} より新しい: {shown}")
        if found == SCHEMA_VERSION:
            return
        if found is not None:
            # バージョン 1 の表は列の名前が古い。列を変える移行は持たず、backend によらず表を変えずに作り直す手順を示して止まる。
            # 既定の保存先の SQLite は保存先の形（STORE_FORMAT）の退避で表ごと移るため、ここへ来るのは NDF_PROGRESS_DB で
            # 保存先の外を指した SQLite と PostgreSQL である
            shown = store.engine.url.render_as_string(hide_password=True)
            raise durable.StoreBroken(
                f"ステートマシンの表のバージョン {found} は列の名前が古い。表 ndf_progress_* を消して作り直す: {shown}"
            )
        _write_schema(store.engine)


def _backup_or_warn(store: Store, now: datetime, force: bool) -> None:
    try:
        backup(store.engine, store.root, now, force=force)
    except BackupFailed as exc:
        log.warning("ステートマシンの DB のバックアップを書けなかった", extra={"root": str(store.root), "error": str(exc)})
        store.warnings.append(str(exc))


def _check_and_backup(store: Store, now: datetime) -> None:
    """目印が古ければ `maint_lock` を待って取り、目印を読み直してから `quick_check`・表の用意・バックアップ・目印の更新を行う。"""
    mark = store.root / CHECKED_MARK
    assert store.path is not None
    with durable.maint_lock(store.root, wait=True):
        if durable.is_fresh(mark, now):
            ensure_schema(store, now)
            return
        if not durable.check_file(store.path):
            latest = latest_backup(store.root)
            hint = f"。最新のバックアップ: {latest}。ndf progress restore --from {latest} で戻せる" if latest else "。バックアップが無い"
            raise durable.StoreBroken(f"ステートマシンの DB が quick_check を通らない: {store.path}{hint}", (store.path,))
        ensure_schema(store, now)
        _backup_or_warn(store, now, force=False)
        durable.touch_mark(mark, now)


# 接続の `info` に置く、保存先の閲覧範囲を限れたか（`Store.private`）のキー
PRIVATE_KEY = "ndf_private"


def restrict(root: Path, path: Optional[Path]) -> bool:
    """接続の前に、保存先の閲覧範囲を開いた OS の利用者だけに限り、限れたかを返す（失敗しても開くことは止めない。#3959）。

    SQLite は保存先のディレクトリを 0700 にする。保存先の外の DB のファイル（`NDF_PROGRESS_DB`）は 0600 にし（無ければ 0600 で
    作る）、既にある副ファイルも 0600 にする。PostgreSQL（`path` が None）は限れない。"""
    if path is None:
        return False
    try:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(root, 0o700)
        if not path.is_relative_to(os.path.realpath(root)):
            _owner_only(path)
    except OSError as exc:
        log.warning("ステートマシンの保存先の閲覧範囲を限れない", extra={"root": str(root), "error": type(exc).__name__})
        return False
    return True


def _owner_only(path: Path) -> None:
    """保存先の外の SQLite のファイルを 0600 にし（無ければ 0600 で作る）、既にある副ファイルも 0600 にする。"""
    os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
    sides = [Path(f"{path}{x}") for x in durable.SIDE_SUFFIXES]
    for f in (path, *[side for side in sides if side.exists()]):
        os.chmod(f, 0o600)


def open_store(url: str, root: Path, now: Optional[datetime] = None) -> Store:
    """ステートマシンの DB を開き、表を用意して返す。呼び手は使い終えたら `close` する（`with` で使える）。

    SQLite: 実ファイルへ接続する前に `db_lock` を共有で取る。目印が古ければ検査とバックアップを行い、通らなければ何も書かずに
    `StoreBroken`。PostgreSQL: 検査もバックアップもせず、表を用意するだけ。
    """
    now = now or datetime.now(UTC)
    path = sqlite_path(url)
    stack = ExitStack()
    try:
        if path is None:
            store = Store(url, root, sa.create_engine(durable.sa_url(url), poolclass=sa.NullPool), None, stack=stack)
            ensure_schema(store, now)
            return store
        private = restrict(root, path)
        stack.enter_context(db_lock(path, exclusive=False))
        store = Store(url, root, _sqlite_engine(path), path, stack=stack, private=private)
        if durable.is_fresh(root / CHECKED_MARK, now):
            ensure_schema(store, now)
        else:
            _check_and_backup(store, now)
        return store
    except BaseException:
        stack.close()
        raise


# 読むだけの経路で、保存先か DB を用意・移行する必要があるときの停止理由（パスと接続先は載せない）
NOT_READY = "ステートマシンの保存先か DB が無いか、今の NDF の形にそろっていない。ndf progress のコマンドで用意してから打ち直す"


def _try_shared(path: Path) -> IO[str]:
    """既にあるロックのファイルを読み取りで開き、共有で待たずに取る。ファイルを作らず、無ければ `StoreNotReady`（PR 5080 の
    r3-5）。排他で持たれていれば（戻しの最中）閉じて `StoreInUse`。"""
    try:
        handle = open(path)  # noqa: SIM115 - ロックを持つ間は開いたまま置く
    except OSError:  # noqa: NDF401 ファイル: 無い・開けないロックのファイルは、用意されていない保存先として断る
        raise StoreNotReady(NOT_READY) from None
    if not durable_locks.try_flock(handle, fcntl.LOCK_SH):
        handle.close()
        raise durable.StoreInUse(f"ステートマシンの DB をほかのプロセスが戻している: {path}", (path,))
    return handle


def _readonly_sqlite_engine(path: Path) -> sa.Engine:
    """読み取り専用の SQLite の Engine（接続はまだしない）。`mode=ro` で待たずに開き、PRAGMA を打たず `BEGIN` で始める。"""

    def _connect() -> sqlite3.Connection:
        conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=0)
        conn.isolation_level = None
        return conn

    engine = sa.create_engine("sqlite://", creator=_connect, poolclass=sa.NullPool)

    @sa_event.listens_for(engine, "begin")
    def _begin(conn: sa.Connection) -> None:
        conn.exec_driver_sql("BEGIN")

    return engine


def open_existing(url: str, root: Path, deadline: Optional[float] = None, keep: bool = True, read_only: bool = False) -> Store:
    """既にある保存先と DB を、変えずに開く（判定の入力を読むだけの経路。#3959）。

    `open_store` と違い、保存先の作成・旧い形の退避・表の作成・`quick_check`・バックアップ・目印の更新をしない。
    SQLite の保存先が今の形でなければ、DB の実ファイルか今のバージョンの表が無ければ、何も書かずに `StoreNotReady`。
    表が新しすぎれば `StoreFormatNewer`。呼び手は使い終えたら `close` する（`with` で使える）。

    `deadline`（`time.monotonic()` の絶対時刻。#4295）があれば、開くときのロックと接続の待ちをすべて締め切りで区切り、
    届けば `StoreBusy`。`keep` が偽なら、新しく取った保存先の共有のロックを `Store` を閉じるときに放す。

    `read_only` なら読み取り専用で開き、書き込み中の接続も、戻し（`ndf progress restore`）の終わりも待たない。戻しの
    最中なら `StoreInUse`。SQLite は実ファイルを確かめてから `state.lock` → `<実ファイル>.lock` の順に共有で取り、
    ファイルを作らない（#4044）。
    """
    path = sqlite_path(url)
    stack = ExitStack()
    try:
        if path is None:
            store = Store(url, root, _pg_engine(url, deadline, read_only), None, stack=stack)
        else:
            store = _sqlite_existing(url, root, stack, deadline, keep, read_only)
        if deadline is None:
            with _translated(store):
                found = _read_version(store.engine)
        else:
            found = _within_deadline(store, lambda: _read_version(store.engine), deadline)
        if found is not None and found > SCHEMA_VERSION:
            shown = store.engine.url.render_as_string(hide_password=True)
            raise durable.StoreFormatNewer(f"ステートマシンの表のバージョン {found} が自分の {SCHEMA_VERSION} より新しい: {shown}")
        if found != SCHEMA_VERSION:
            raise StoreNotReady(NOT_READY)
        return store
    except BaseException:
        stack.close()
        raise


def _pg_engine(url: str, deadline: Optional[float], read_only: bool = False) -> sa.Engine:
    """PostgreSQL の Engine。`read_only` ならトランザクションの始めに `SET TRANSACTION READ ONLY` を打つ。"""
    if deadline is None:
        engine = sa.create_engine(durable.sa_url(url), poolclass=sa.NullPool)
    else:
        engine = store_deadline.bounded_engine(durable.sa_url(url), limits.seconds(TOUCHES))
    if read_only:

        @sa_event.listens_for(engine, "begin")
        def _read_only(conn: sa.Connection) -> None:
            conn.exec_driver_sql("SET TRANSACTION READ ONLY")

    return engine


def _hold_writes(root: Path, keep: bool, wait: bool) -> Any:
    """保存先の共有のロックを取る。待たない取り方で取れなければ `StoreBusy`。"""
    try:
        return durable.hold_existing_store(root, keep=keep, wait=wait)
    except durable.StoreInUse as exc:
        if wait:
            raise
        raise StoreBusy(str(exc)) from exc


def _sqlite_existing(url: str, root: Path, stack: ExitStack, deadline: Optional[float], keep: bool, read_only: bool = False) -> Store:
    """既にある SQLite の保存先と実ファイルを確かめ、ロックを `stack` に持たせて `Store` を返す。無ければ `StoreNotReady`。

    読み取り専用は、実ファイルを先に確かめ（無ければロックのファイルも作らない）、`state.lock` → `<実ファイル>.lock` を
    共有で待たずに取る。排他で持たれていれば（戻しの最中）`StoreInUse`。"""
    path = sqlite_path(url)
    assert path is not None
    if read_only and not path.is_file():
        raise StoreNotReady(NOT_READY)
    held = durable.hold_existing_store(root, keep=keep, wait=False) if read_only else _hold_writes(root, keep, deadline is None)
    if not isinstance(held, bool):
        stack.callback(held.close)
    if not held or not path.is_file():
        raise StoreNotReady(NOT_READY)
    until = store_deadline.Until(deadline)
    if read_only:
        stack.callback(_try_shared(Path(f"{path}{durable.LOCK_SUFFIX}")).close)
        return Store(url, root, _readonly_sqlite_engine(path), path, stack=stack, until=until)
    stack.enter_context(db_lock(path, exclusive=False, wait=deadline is None))
    return Store(url, root, _sqlite_engine(path, until), path, stack=stack, until=until)


def _within_deadline(store: Store, work: Callable[[], T], deadline: float) -> T:
    """`work` を締め切りの中で動かす。SQLite は呼び出し元のスレッド、PostgreSQL は使い捨てのスレッド。"""

    def translated() -> T:
        with _translated(store, bounded=True):
            return work()

    try:
        store_deadline.remaining(deadline)
        if store.path is None:
            return store_deadline.run(store.url, translated, deadline)
        with store.until.at_most(deadline):
            return translated()
    except store_deadline.Expired as exc:
        raise StoreBusy(f"ステートマシンの DB の操作が締め切りに届いた: {exc}") from exc


def run_within(store: Store, body: Callable[[sa.Connection], T], deadline: float) -> T:
    """トランザクションの開始・`body(conn)`・コミットを同じスレッドで続けて動かし、`body` の戻り値を返す（#4295）。

    `deadline` に届けば `StoreBusy`。PostgreSQL の `store` は `open_existing` を締め切り付きで開いたものを渡す。"""

    def work() -> T:
        with store.engine.begin() as conn:
            conn.info[PRIVATE_KEY] = store.private
            return body(conn)

    return _within_deadline(store, work, deadline)


def budget(url: str, peer_wait: float) -> float:
    """1 回の DB の操作の予算の秒。PostgreSQL は接続 2 本ぶんの接続の待ちの上限（ホストの数 × 2 秒）を足す。"""
    # 複数のホストを並べた URL は SQLAlchemy の解析が断るので、backend は接頭辞で見分ける
    if url.startswith("sqlite"):
        return peer_wait
    return peer_wait + 2 * store_deadline.CONNECT_SECONDS * store_deadline.host_count(url)


# --- バックアップと戻し --------------------------------------------------------------------------


def backup(engine: sa.Engine, root: Path, now: datetime, force: bool = False) -> Optional[Path]:
    """`ndf.progress.backup.backup` を、このモジュールの `_write_backup` で書き出して呼ぶ（差し替えはここで効く）。"""
    return _backup.backup(engine, root, now, force, write=_write_backup)


def restore(url: str, root: Path, source: Path, now: Optional[datetime] = None) -> Path:
    """バックアップからステートマシンの DB を戻し、退避した壊れた DB のパスを返す。自動では呼ばない（`ndf progress restore`）。

    対象は `sqlite_path(url)` の実ファイル。`state.lock` と `<実ファイル>.lock` を排他で取れたときだけ動く。
    バックアップを一時名へ写して `quick_check` を通してから、本体と -wal・-shm・-journal をそろえて退避し、一時名を本体の名前にする。
    """
    now = now or datetime.now(UTC)
    path = sqlite_path(url)
    if path is None:
        raise RestoreUnsupported("PostgreSQL のバックアップと戻しは DB の運用で行う")
    with durable.store_lock(root, exclusive=True), db_lock(path, exclusive=True):
        retired = _backup.replace_db(root, path, source, now)
        durable.touch_mark(root / CHECKED_MARK, now)
    return retired


# --- 読み書き ----------------------------------------------------------------------------


@contextmanager
def transaction(store: Store) -> Iterator[sa.Connection]:
    """1 つのトランザクション。例外で抜ければ何も残らない。接続に保存先の閲覧範囲（`PRIVATE_KEY`）を置く。"""
    with _translated(store), store.engine.begin() as conn:
        conn.info[PRIVATE_KEY] = store.private
        yield conn


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def _event(row: Any) -> model.Event:
    draft = model.EventDraft(**{f.name: getattr(row, f.name) for f in fields(model.EventDraft)})
    return model.Event(row.seq, _utc(row.at), draft)


def read_events(conn: sa.Connection, machine_id: str, after: int = 0) -> list[model.Event]:
    """1 つのステートマシンの事象を番号の順に読む（`seq > after`）。"""
    q = sa.select(EVENTS).where(EVENTS.c.machine_id == machine_id, EVENTS.c.seq > after).order_by(EVENTS.c.seq)
    return [_event(r) for r in conn.execute(q)]


def read_kind(conn: sa.Connection, machine_id: str, kind: str, rev: int) -> list[model.Event]:
    """1 つのステートマシンの、定義の改訂 `rev` の種類 `kind` の事象だけを番号の順に読む（全履歴を読まない）。"""
    where = (EVENTS.c.machine_id == machine_id, EVENTS.c.kind == kind, EVENTS.c.rev == rev)
    return [_event(r) for r in conn.execute(sa.select(EVENTS).where(*where).order_by(EVENTS.c.seq))]


def last_seq(conn: sa.Connection, machine_id: str) -> int:
    """最後の事象の番号（事象が無ければ 0）。事象を読まずに、追記が増えたかを確かめる。"""
    latest = sa.func.coalesce(sa.func.max(EVENTS.c.seq), 0)
    return conn.execute(sa.select(latest).where(EVENTS.c.machine_id == machine_id)).scalar_one()


def read_machine(conn: sa.Connection, machine_id: str) -> Optional[dict[str, Any]]:
    row = conn.execute(sa.select(MACHINES).where(MACHINES.c.id == machine_id)).first()
    return dict(row._mapping) if row is not None else None


def read_sprint_definitions(conn: sa.Connection, repo: str) -> dict[str, tuple[int, dict[str, Any]]]:
    """リポジトリ `repo` のスプリントの ID → 最新の定義の改訂（番号, スナップショット）。作った順で、SQL は 1 回。"""
    joined = MACHINES.join(DEFINITIONS, DEFINITIONS.c.machine_id == MACHINES.c.id)
    q = sa.select(DEFINITIONS.c.machine_id, DEFINITIONS.c.rev, DEFINITIONS.c.definition).select_from(joined)
    q = q.where(MACHINES.c.repo == repo, MACHINES.c.level == "sprint")
    rows = conn.execute(q.order_by(MACHINES.c.created_at, MACHINES.c.id, DEFINITIONS.c.rev))
    return {r.machine_id: (r.rev, r.definition) for r in rows}


def read_events_of_kind(conn: sa.Connection, machine_ids: Collection[str], kind: str) -> dict[str, list[model.Event]]:
    """ステートマシンの ID → 種類 `kind` の事象（番号の順）。SQL は 1 回で、当たる事象の無い ID は持たない。"""
    q = sa.select(EVENTS).where(EVENTS.c.machine_id.in_(list(machine_ids)), EVENTS.c.kind == kind)
    found: dict[str, list[model.Event]] = {}
    for row in conn.execute(q.order_by(EVENTS.c.machine_id, EVENTS.c.seq)):
        found.setdefault(row.machine_id, []).append(_event(row))
    return found


def read_definition(conn: sa.Connection, machine_id: str) -> tuple[int, dict[str, Any]]:
    """最新の定義の改訂（改訂の番号, スナップショット）。"""
    q = sa.select(DEFINITIONS.c.rev, DEFINITIONS.c.definition).where(DEFINITIONS.c.machine_id == machine_id)
    row = conn.execute(q.order_by(DEFINITIONS.c.rev.desc()).limit(1)).first()
    if row is None:
        raise model.Refused(f"ステートマシン {machine_id} に定義の改訂が無い")
    return row.rev, row.definition


def _deduped(conn: sa.Connection, key: Optional[str]) -> Optional[int]:
    if key is None:
        return None
    return conn.execute(sa.select(EVENTS.c.seq).where(EVENTS.c.dedupe_key == key)).scalar()


def _insert(conn: sa.Connection, machine_id: str, seq: int, draft: model.EventDraft, at: datetime) -> None:
    values = {"machine_id": machine_id, "seq": seq, "at": at, **asdict(draft)}
    try:
        conn.execute(sa.insert(EVENTS).values(**values))
    except sa.exc.IntegrityError as exc:
        raise Conflict(f"ステートマシン {machine_id} の事象の番号 {seq} がぶつかった") from exc


def append_events(
    conn: sa.Connection, machine_id: str, drafts: list[model.EventDraft], expect_seq: int, now: Optional[datetime] = None
) -> list[int]:
    """事象を追記する唯一の関数。書く前に書き手の表と遷移を確かめる（I2・I6）。

    `expect_seq` は呼び手が読んだ最後の番号で、違えば `Conflict`。重複のキーが既にある下書きは書かずに今の番号を返す。
    """
    meta = read_machine(conn, machine_id)
    if meta is None:
        raise model.Refused(f"ステートマシン {machine_id} は無い")
    level, events = meta["level"], read_events(conn, machine_id)
    last = events[-1].seq if events else 0
    if last != expect_seq:
        raise Conflict(f"ステートマシン {machine_id} の最後の番号は {last}（読んだ番号 {expect_seq}）")
    ctx = _Append(conn, machine_id, level, events, now or datetime.now(UTC))
    kept = drafts if conn.info.get(PRIVATE_KEY) is True else [_withheld(d) for d in drafts]
    return _write_drafts(ctx, kept)


def append_latest(conn: sa.Connection, machine_id: str, drafts: list[model.EventDraft]) -> list[int]:
    """最後の番号を読み、その後へ事象を追記する。呼び手が事象を読まずに書くとき（計画の排他の中など）に使う。"""
    return append_events(conn, machine_id, drafts, last_seq(conn, machine_id))


# 判定の出力（`model.MVV_KEY`）を payload に持つ事象の種類 → 出力を持つ object までの payload のキー
_MVV_HOLDERS = {
    model.rules()[("sprint", "step_recorded")].kind: ("report", "outputs"),
    stages.OUTPUTS_EVENT: ("outputs",),
    model.rules()[("sprint", "answered")].kind: (),
}


def _withheld(draft: model.EventDraft) -> model.EventDraft:
    """閲覧範囲を限れない保存先へ書く下書き。判定の出力を `model.mvv_stored_view` に通す（#3959）。

    判定の出力を持つ結果 JSON の要約（`summary`）も、判定の `why` をつないだ文なので `model.MVV_WITHHELD` に置き換える。
    ほかの値は変えない。"""
    keys = _MVV_HOLDERS.get(draft.kind)
    if keys is None or draft.payload is None:
        return draft

    def walk(part: Any, rest: tuple[str, ...]) -> Any:
        if not isinstance(part, dict):
            return part
        if not rest:
            return {**part, model.MVV_KEY: model.mvv_stored_view(part[model.MVV_KEY])} if model.MVV_KEY in part else part
        if rest[0] not in part:
            return part
        inner = part[rest[0]]
        out = {**part, rest[0]: walk(inner, rest[1:])}
        if rest == ("outputs",) and isinstance(inner, dict) and model.MVV_KEY in inner and isinstance(part.get("summary"), str):
            out["summary"] = model.MVV_WITHHELD
        return out

    return replace(draft, payload=walk(draft.payload, keys))


@dataclass(frozen=True)
class _Append:
    """1 回の追記の文脈。`events` は読んだ事象の並びで、書いた事象を足していく（呼び手と同じリストを共有する）。"""

    conn: sa.Connection
    machine_id: str
    level: str
    events: list[model.Event]
    at: datetime


def _write_drafts(ctx: _Append, drafts: list[model.EventDraft]) -> list[int]:
    """下書きを順に書き、番号を返す。重複のキーが既にある下書きは書かずに今の番号を返す。`events` へ書いた事象を足す。"""
    written = []
    for draft in drafts:
        known = _deduped(ctx.conn, draft.dedupe_key)
        written.append(known if known is not None else _write_draft(ctx, draft))
    return written


def _write_draft(ctx: _Append, draft: model.EventDraft) -> int:
    """1 件を確かめて次の番号で書き、`events` へ足して番号を返す。"""
    level, events = ctx.level, ctx.events
    model.check_event(level, model.rows_for(level, events, draft), model.table_state(level, events), draft)
    written_draft = model.recorded(level, draft)
    seq = (events[-1].seq if events else 0) + 1
    _insert(ctx.conn, ctx.machine_id, seq, written_draft, ctx.at)
    events.append(model.Event(seq, ctx.at, written_draft))
    return seq


def create_machine(
    conn: sa.Connection,
    key: tuple[str, str, str],
    parent_id: Optional[str],
    definition: Optional[dict[str, Any]],
    drafts: list[model.EventDraft],
) -> str:
    """ステートマシンを作り、定義があれば改訂 1 と最初の事象を書く。`key` は（階層, リポジトリ, 名前）。

    同じ識別子のステートマシンが既にあれば（中止したものを含む）`Refused` に今の識別子を入れて投げる（I1）。
    """
    level, repo, name = key
    tid = model.machine_id(level, repo, name)
    if read_machine(conn, tid) is not None:
        raise model.Refused(f"同じステートマシンが既にある: {tid}", current_id=tid)
    now = datetime.now(UTC)
    try:
        conn.execute(sa.insert(MACHINES).values(id=tid, level=level, repo=repo, name=name, parent_id=parent_id, created_at=now))
    except sa.exc.IntegrityError as exc:
        raise model.Refused(f"同じステートマシンが既にある: {tid}", current_id=tid) from exc
    if definition is not None:
        conn.execute(sa.insert(DEFINITIONS).values(machine_id=tid, rev=1, definition=definition, created_at=now))
    append_events(conn, tid, drafts, 0, now)
    return tid


def table_names(store: Store) -> list[str]:
    """DB にある表の名前（ステートマシンの DB が DBOS の表を持たないことを確かめるのに使う）。"""
    with store.engine.connect() as conn:
        return sorted(sa.inspect(conn).get_table_names())


# --- 状態を変える操作の排他 -------------------------------------------------------------------


def _pg_key(machine_id: str) -> int:
    return int.from_bytes(hashlib.sha256(machine_id.encode()).digest()[:4], "big", signed=True)


@contextmanager
def run_lock(store: Store, machine_id: str) -> Iterator[None]:
    """同じステートマシンの状態を変える操作（やり直し・中止・工程を流す）を 1 つに限る。取れなければ待たずに `Refused`。

    SQLite: `<実ファイル>.<ステートマシンのキー>.lock` の flock。PostgreSQL: 専用の接続の `pg_try_advisory_lock`（I14）。
    """
    lock = _pg_run_lock(store, machine_id) if store.path is None else _file_run_lock(store.path, machine_id)
    with lock:
        yield


# 工程を流す作業の保存先（チェックアウトの保存先の下）と、起動した作業が排他を取るまで置く起動のマーカー（作業の保存先の下）
WORK_DIR = "progress-work"
LAUNCH_FILE = "launched.json"


def work_root(root: Path, machine_id: str) -> Path:
    """ステートマシンごとの作業の保存先（プランの実行の保存先と作業の記録）。名前はステートマシンの識別子の sha256 の頭。"""
    return root / WORK_DIR / hashlib.sha256(machine_id.encode()).hexdigest()[: model.REPO_KEY_LENGTH]


def launch_path(root: Path, machine_id: str) -> Path:
    """起動のマーカー。`next` が作業を起動した後、作業が排他を取るまでの間だけ置く（中身は作業の組の番号）。"""
    return work_root(root, machine_id) / LAUNCH_FILE


def launching(store: Store, machine_id: str) -> bool:
    """起動した作業がまだ排他を取っていないか（起動のマーカーがあり、マーカーの組が生きている）。"""
    try:
        raw = json.loads(launch_path(store.root, machine_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: マーカーが無い・書きかけなら起動した作業は無い
        return False
    pid = raw.get("pid") if isinstance(raw, dict) else None
    return isinstance(pid, int) and pid > 0 and process_group.group_alive(pid)


def is_live(store: Store, machine_id: str) -> bool:
    """同じステートマシンを流す作業（か `next`）が動いているか。排他を取れないか、起動した作業がまだ排他を取っていなければ動いている。

    `ndf progress wait`（`ndf.progress.run`）と、再開の指示の分類（`ndf.progress.plan.run`。#4575）が同じ判定を使う。"""
    try:
        with run_lock(store, machine_id):
            held = launching(store, machine_id)
    except model.Refused:
        held = True
    return held


def _run_lock_path(path: Path, machine_id: str) -> Path:
    """`<実ファイル>.<ステートマシンのキー>.lock`。"""
    return Path(f"{path}.{hashlib.sha256(machine_id.encode()).hexdigest()[:16]}{durable.LOCK_SUFFIX}")


@contextmanager
def _file_run_lock(path: Path, machine_id: str) -> Iterator[None]:
    handle = durable.open_lock_file(_run_lock_path(path, machine_id))
    try:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise model.Refused(f"ステートマシン {machine_id} を変える操作が動いている") from exc
        yield
    finally:
        handle.close()


@contextmanager
def _pg_run_lock(store: Store, machine_id: str) -> Iterator[None]:
    params = {"space": PG_LOCK_SPACE, "key": _pg_key(machine_id)}
    with store.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        if not conn.execute(sa.text("SELECT pg_try_advisory_lock(:space, :key)"), params).scalar():
            raise model.Refused(f"ステートマシン {machine_id} を変える操作が動いている")
        try:
            yield
        finally:
            conn.execute(sa.text("SELECT pg_advisory_unlock(:space, :key)"), params)


# 書いている回答の終わりを待つ方針（contracts/limits/）
APPROVAL_WAIT = "progress.approval-lock"


@contextmanager
def approval_lock(store: Store, machine_id: str) -> Iterator[None]:
    """承認を書く操作（`ndf answer` の回答）と取り消す操作（工程の開き直し・承認の待ちへの戻し・手で終える回答待ち）を 1 つに限る。取れなければ待たずに `Refused`。

    回答は PR へ証跡を書いてから DB へ追記するので、間に開き直しが確定すると、記録の無い承認が PR に残る。
    工程を流す作業の排他（`run_lock`）とは別のキーなので、作業が流れていても回答できる。"""
    with ExitStack() as stack:
        try:
            stack.enter_context(run_lock(store, f"{machine_id}#approval"))
        except model.Refused:
            raise model.Refused(f"ステートマシン {machine_id} の回答か開き直しを書いている。終わってから同じコマンドを打ち直す") from None
        yield


@contextmanager
def approval_lock_after_answer(store: Store, machine_id: str, sleep: Callable[[float], None]) -> Iterator[bool]:
    """`approval_lock` を、書いている回答が終わるまで間隔を空けて取り直す。待ちの上限を越えれば `model.Refused`。

    待ったら真を渡す。待つ間に事象も PR も変わりうるので、呼び手は排他を取った後に決め直す。"""
    deadline = time.monotonic() + limits.value(APPROVAL_WAIT, "seconds")
    retrying = tenacity.Retrying(
        retry=tenacity.retry_if_exception_type(model.Refused),
        stop=lambda _: time.monotonic() >= deadline,
        wait=tenacity.wait_fixed(limits.value(APPROVAL_WAIT, "interval")),
        sleep=sleep,
        reraise=True,
    )
    with ExitStack() as stack:
        retrying(lambda: stack.enter_context(approval_lock(store, machine_id)))
        yield retrying.statistics["attempt_number"] > 1
