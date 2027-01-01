"""DBOS の殻が使うロックと、記録の DB（SQLite・PostgreSQL）への接続。DBOS は import しない。

- 待つロックはすべて `LOCK_WAIT` を上限にし、当たればオーナーを添えて `StoreInUse` で止まる（B11）。
  排他で取ったプロセスは、ロックのファイルにオーナー（ホスト・pid・時刻）を書く。PostgreSQL の advisory lock は、
  接続の `application_name` にオーナーを書く
- PostgreSQL の接続は keepalive と idle_session_timeout を持つ。キーのロックを持つ接続は間隔ごとに問い合わせを打ち、
  idle_session_timeout にロックを放させない
- 保存先を使えずに止まった例外（`StoreStopped` とその子）の `kind` は、停止理由の表の語である
"""

from __future__ import annotations

import fcntl
import hashlib
import importlib.util
import json
import logging
import os
import socket
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import IO, TYPE_CHECKING, Any, TypeVar

import tenacity

from ndf import identity, process_start
from ndf.contracts import limits, result

log = logging.getLogger(__name__)


def _lazy(name: str) -> ModuleType:
    """属性を初めて読むときに import するモジュール（標準の `importlib.util.LazyLoader`）。読み込み済みならそれを返す。

    SQLAlchemy の import は約 0.1 秒の CPU を使い、SQLite で DBOS を開かない呼び出し（`plan wait` など）には要らない（B3）。
    """
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.find_spec(name)
    if spec is None or spec.loader is None:
        raise ModuleNotFoundError(name)
    loader = importlib.util.LazyLoader(spec.loader)
    spec.loader = loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    loader.exec_module(module)
    return module


if TYPE_CHECKING:
    import sqlalchemy as sa
else:
    # 殻のモジュール（durable・durable_runs）もこれを使う
    sa = _lazy("sqlalchemy")

# 保存先のロックと、共有の目印の検査・走査のロック。どちらも state/ の親に置き、退避で動かない（I11）
STORE_LOCK = "state.lock"
MAINT_LOCK = "maint.lock"
# 記録を開いている間、共有で持つ使用中のロック。DB の隣に置く（#8064）
USE_LOCK = "use.lock"
# URL のときのキーのロック（pg_advisory_lock の 2 引数の形）の第 1 引数。値は "NDFR" の 4 バイト
RUN_LOCK_SPACE = 0x4E444652
# SQLite の URL の接頭辞（この後ろがファイルの絶対パス）
SQLITE_PREFIX = "sqlite:///"
# ロックを待つ上限の方針（contracts/limits/）と、待つ間に試す間隔の秒。上限に当たるとオーナーを添えて `StoreInUse`（B11）
LOCK_WAIT = "durable.lock-wait"
LOCK_POLL_SECONDS = 0.05
# PostgreSQL の接続の keepalive（相手が消えた接続を 60 秒ほどで切る）と、NDF の接続の idle_session_timeout（ミリ秒）
PG_KEEPALIVE = {"keepalives": 1, "keepalives_idle": 30, "keepalives_interval": 10, "keepalives_count": 3}
PG_IDLE_SESSION_MS = 600_000
# キーのロックを持つ PostgreSQL の接続が、idle_session_timeout に切られないよう打つ問い合わせの間隔の秒
PG_HEARTBEAT_SECONDS = 60.0


class StoreStopped(Exception):
    """保存先を使えずに止まった。`kind` は停止理由の表の語、`reason` は結果の `items` へ添える停止理由の細目、`paths` は関わったパス。"""

    kind = "store_broken"
    reason: str | None = None

    def __init__(self, message: str, paths: tuple[Path, ...] = ()) -> None:
        super().__init__(message)
        self.paths = paths

    def path_items(self) -> list[dict[str, str]]:
        """結果 JSON の `items` へ載せる、関わったパス（`reason` があれば添える）。"""
        extra = {"reason": self.reason} if self.reason else {}
        return [{"path": str(p), **extra} for p in self.paths]

    def stopped(self, tool: str, **extra: str) -> dict[str, Any]:
        """止まった結果 JSON。`items` は関わったパスで、`extra` があれば各行の先頭へ添える。"""
        items = [{**extra, **item} for item in self.path_items()]
        return result.stopped(tool, self.kind, str(self), items=items)


class StoreInUse(StoreStopped):
    """排他が要る操作で、ほかのプロセスがロックを持っていた。何も変えていない。"""

    kind = "store_in_use"


class StoreBusy(StoreStopped):
    """記録の DB（SQLite）の書き込みの待ちが busy_timeout を超えた。耐久ステップはこの種類だけをリトライする（#5550・#5858）。"""

    kind = "store_busy"


def is_busy(exc: BaseException) -> bool:
    """SQLite の取り合い（`database is locked`・`database is busy`）で落ちた例外か。"""
    text = str(exc).lower()
    return "database is locked" in text or "database is busy" in text


T = TypeVar("T")


def retry_in_use(hold: Callable[[], T | None], align: Callable[[], None], attempts: int, message: str, busy: tuple[Path, ...]) -> T:
    """`hold` が値を返すまで、`align` でそろえ直す。`align` をほかが使っていれば（`StoreInUse`）n 回目の後に 0.05×n 秒待ち、
    そろえ終えた後は待たずに `hold` で確かめ直す。`align` を `attempts` 回打っても持てなければ、最後にほかが使っていた
    パス（無ければ `busy`）を添えた `StoreInUse(message)`。ほかの失敗はそのまま出す。
    """
    tried = 0

    def step() -> T | None:
        nonlocal tried, busy
        got = hold()
        if got is not None:
            return got
        if tried >= attempts:
            raise StoreInUse(message, busy)
        tried += 1
        try:
            align()
        except StoreInUse as exc:
            busy = exc.paths
            raise
        return None

    return tenacity.Retrying(
        retry=tenacity.retry_if_exception_type(StoreInUse) | tenacity.retry_if_result(lambda got: got is None),
        stop=tenacity.stop_after_attempt(attempts + 1),
        wait=lambda state: 0.05 * state.attempt_number if state.outcome and state.outcome.failed else 0,
        sleep=lambda seconds: time.sleep(seconds) if seconds else None,
        reraise=True,
    )(step)


class StoreRetireBusy(StoreStopped):
    """形の古い保存先を退避する前に、それを使うプロセスの錠を取れなかった。何も変えていない。待ち直さない。"""

    kind = "store_in_use"
    reason = "retire_busy"


class StoreRetireTargetExists(StoreStopped):
    """形の古い保存先の退避先が既にある。何も変えていない。人が 2 つの保存先を確かめる。"""

    kind = "precondition"
    reason = "retire_target_exists"


class StoreBroken(StoreStopped):
    """記録のファイルが壊れていた・実行の一覧に書けなかった。"""

    kind = "store_broken"


class RebuildNeeded(StoreBroken):
    """記録が壊れて退避され、人かオーガナイザーが作り直しのコマンドを打つのを待っている（`durable_rebuild`）。"""


class StoreFormatNewer(StoreStopped):
    """保存先の形の番号が自分より大きい。何も書いていない。"""

    kind = "format_newer"


class StoreConfigBroken(StoreStopped):
    """ロックのファイルを作れない（保存先が書き込めない）。"""

    kind = "config_broken"


def sqlite_path(database_url: str) -> Path | None:
    """SQLite の URL ならファイルのパス、そうでなければ None。"""
    return Path(database_url[len(SQLITE_PREFIX) :]) if database_url.startswith(SQLITE_PREFIX) else None


def is_sqlite(database_url: str) -> bool:
    return sqlite_path(database_url) is not None


def sqlite_url(path: Path) -> str:
    return f"{SQLITE_PREFIX}{path}"


def sa_url(database_url: str) -> str:
    """SQLAlchemy が psycopg 3 で開く形の URL にする（DBOS は `postgresql://` を受ける）。"""
    for scheme in ("postgresql://", "postgres://"):
        if database_url.startswith(scheme):
            return "postgresql+psycopg://" + database_url[len(scheme) :]
    return database_url


def pg_connect_args(application_name: str | None = None) -> dict[str, Any]:
    """NDF が開く PostgreSQL の接続の引数。keepalive と idle_session_timeout を持つ（B11）。"""
    args: dict[str, Any] = {**PG_KEEPALIVE, "options": f"-c idle_session_timeout={PG_IDLE_SESSION_MS}"}
    if application_name is not None:
        args["application_name"] = application_name
    return args


@contextmanager
def open_engine(database_url: str, application_name: str | None = None) -> Iterator[sa.Engine]:
    """呼ぶたびに接続を溜めない Engine を作り、抜けるときに解放する。PostgreSQL では keepalive と idle_session_timeout を付ける。"""
    connect_args = {} if is_sqlite(database_url) else pg_connect_args(application_name)
    engine = sa.create_engine(sa_url(database_url), poolclass=sa.NullPool, connect_args=connect_args)
    try:
        yield engine
    finally:
        engine.dispose()


def open_lock_file(path: Path) -> IO[str]:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        return open(path, "a")  # noqa: SIM115 - ロックを持つ間は開いたまま置く
    except OSError as exc:
        raise StoreConfigBroken(f"ロックのファイルを作れない: {path}: {exc}", (path,)) from exc


def try_flock(handle: IO[str], mode: int) -> bool:
    try:
        fcntl.flock(handle, mode | fcntl.LOCK_NB)
    except BlockingIOError:  # noqa: NDF401 ファイル: ほかのプロセスがロックを持っていれば取れなかったと返す
        return False
    return True


def lock_wait_seconds() -> float:
    """ロックを待つ上限の秒。"""
    return limits.seconds(LOCK_WAIT)


def wait_lock(try_once: Callable[[], bool], path: Path, detail: Callable[[float], str]) -> None:
    """`try_once` が真を返すまで、間隔を空けて `LOCK_WAIT` まで試す。上限を越える待ちの後にも 1 回試す。

    取れなければ、上限の秒から `detail` が作る文と `path` を添えて `StoreInUse`。
    """
    if try_once():
        return
    limit = lock_wait_seconds()
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        time.sleep(LOCK_POLL_SECONDS)
        if try_once():
            return
    raise StoreInUse(detail(limit), (path,))


def lock(handle: IO[str], mode: int, wait: bool, path: Path) -> bool:
    """`wait` なら `LOCK_WAIT` まで待って真、そうでなければ待たずに試して取れたかを返す。

    待って取れなければオーナー（排他で持ったプロセスがファイルに書いたホスト・pid・時刻）を添えて `StoreInUse`。
    排他で取れたら、自分をオーナーとしてファイルに書く（B11）。
    """
    if wait:
        wait_lock(
            lambda: try_flock(handle, mode),
            path,
            lambda limit: f"ロックを {limit:g} 秒待っても取れない: {path}（オーナー: {lock_owner(path)}）",
        )
        got = True
    else:
        got = try_flock(handle, mode)
    if got and mode == fcntl.LOCK_EX:
        write_owner(handle)
    return got


def _owner_text() -> str:
    return json.dumps({"host": socket.gethostname(), "pid": os.getpid(), "at": datetime.now(UTC).isoformat(timespec="seconds")})


def write_owner(handle: IO[str]) -> None:
    """排他で持ったロックのファイルを、自分のオーナーの記録 1 行で置き換える（追記の口で開いているので先に空にする）。"""
    handle.truncate(0)
    handle.write(_owner_text() + "\n")
    handle.flush()


def lock_owner(path: Path) -> str:
    """ロックのファイルが持つオーナーの記録（ホスト・pid・時刻）。無い・読めなければその旨。"""
    try:
        found = json.loads(path.read_text(encoding="utf-8").strip() or "null")
    except (OSError, ValueError):
        found = None
    if not isinstance(found, dict):
        return "記録が無い"
    return f"ホスト {found.get('host')}・pid {found.get('pid')}・時刻 {found.get('at')}"


def _open_lock(path: Path) -> int | None:
    """錠のファイルを作らずに読み書きで開く。消えていれば None、開けなければ `StoreConfigBroken`。"""
    try:
        return os.open(path, os.O_RDWR)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 確かめる間に消えた錠は持つ者が居ない
        return None
    except OSError as exc:
        raise StoreConfigBroken(f"錠のファイルを開けない: {path}: {exc}", (path,)) from exc


@contextmanager
def hold_free(place: Path, patterns: tuple[str, ...]) -> Iterator[list[Path]]:
    """`place` の下の `patterns` に当たる錠を待たずに排他で取りにいき、取れなかった錠のパスを渡す（名前順）。

    すべて取れたら空の一覧を渡し、`with` を抜けるまで錠を持ち続ける。1 つでも取れなければ、取れた錠をすぐ放してから
    渡す。錠のファイルを作らず、切り詰めない。確かめる間に消えた錠は飛ばす。開けなければ `StoreConfigBroken`。
    """
    paths = sorted({path for pattern in patterns for path in place.glob(pattern) if path.is_file()})
    held: list[int] = []
    busy: list[Path] = []
    try:
        for path in paths:
            fd = _open_lock(path)
            if fd is None:
                continue
            held.append(fd)
            if not identity.try_exclusive(fd):
                busy.append(path)
        if busy:
            while held:
                os.close(held.pop())
        yield busy
    finally:
        while held:
            os.close(held.pop())


def share_use(folder: Path, attach: str | None) -> IO[str]:
    """`folder` の記録の使用中のロックを共有で取り、持ち続けるファイルを返す（閉じると放す）。排他は `hold_free` で取る。

    使っているプロセスを人に示せるよう、プロセスの番号と、動いている画面へ入るコマンド `attach` を 1 行足す。
    ほかに使うプロセスが無ければ、前の行を消してから足す。"""
    path = folder / USE_LOCK
    handle = open_lock_file(path)
    try:
        if try_flock(handle, fcntl.LOCK_EX):
            handle.truncate(0)
        lock(handle, fcntl.LOCK_SH, True, path)
        pid = os.getpid()
        row = {"host": socket.gethostname(), "pid": pid, "started": process_start.recorded_start(pid), "attach": attach}
        handle.write(json.dumps(row) + "\n")
        handle.flush()
    except BaseException:
        handle.close()
        raise
    return handle


def use_rows(folder: Path) -> list[dict[str, Any]]:
    """`folder` の記録の使用中のロックに残した行のうち、終わったと確かめられないプロセスのもの。"""
    path = folder / USE_LOCK
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
    here = socket.gethostname()
    return [r for r in rows if r["host"] != here or process_start.still_running(r["pid"], r["started"]) is not False]


def store_lock_path(root: Path) -> Path:
    return root.parent / STORE_LOCK


@contextmanager
def store_lock(root: Path, exclusive: bool) -> Iterator[Path]:
    """保存先のロック（`state/` の隣の `state.lock`）。共有は上限まで待って取り、排他は待たずに試す（取れなければ `StoreInUse`）。"""
    path = store_lock_path(root)
    handle = open_lock_file(path)
    try:
        if exclusive:
            if not try_flock(handle, fcntl.LOCK_EX):
                raise StoreInUse(f"保存先をほかのプロセスが使っている: {path}（オーナー: {lock_owner(path)}）", (path,))
            write_owner(handle)
        else:
            lock(handle, fcntl.LOCK_SH, True, path)
        yield path
    finally:
        handle.close()


@contextmanager
def _held_exclusive(path: Path, wait: bool) -> Iterator[Path | None]:
    """ファイル `path` の排他のロックを、`with` の間だけ持つ。取得に失敗しても本体が失敗しても、抜けるときに閉じる。

    `wait` が真なら上限まで待ち、取れなければオーナーを添えて `StoreInUse`。偽で取れなければ None を渡す。
    """
    handle = open_lock_file(path)
    try:
        yield path if lock(handle, fcntl.LOCK_EX, wait, path) else None
    finally:
        handle.close()


@contextmanager
def exclusive_lock(path: Path) -> Iterator[Path]:
    """ファイル `path` の排他のロック。上限まで待ち、取れなければオーナーを添えて `StoreInUse`。抜けるときに閉じる。"""
    with _held_exclusive(path, wait=True):
        yield path


@contextmanager
def maint_lock(root: Path, wait: bool) -> Iterator[Path | None]:
    """共有の目印の検査・バックアップ・走査を 1 プロセスに限るロック。`wait` が偽で取れなければ None を渡す。

    `wait` が真なら上限まで待ち、取れなければオーナーを添えて `StoreInUse`。
    """
    with _held_exclusive(root.parent / MAINT_LOCK, wait) as held:
        yield held


def lock_key(name: str) -> int:
    """キーの名前から、PostgreSQL の advisory lock の第 2 引数（符号付き 32 ビット）を求める。"""
    return int.from_bytes(hashlib.sha256(name.encode()).digest()[:4], "big", signed=True)


@contextmanager
def file_run_lock(path: Path, wait: bool) -> Iterator[Path | None]:
    """キーのロックのファイル `path` の flock。`wait` が偽で取れなければ None を渡す。"""
    while True:
        handle = open_lock_file(path)
        try:
            got = lock(handle, fcntl.LOCK_EX, wait, path)
        except StoreInUse:
            handle.close()
            raise
        if not got:
            handle.close()
            yield None
            return
        # 片付けが .lock を消した後に取ったロックは、別のプロセスが作り直したファイルと食い違うので開き直す
        try:
            same = os.stat(path).st_ino == os.fstat(handle.fileno()).st_ino
        except FileNotFoundError:
            same = False
        if same:
            break
        handle.close()
    try:
        yield path
    finally:
        handle.close()


@contextmanager
def pg_run_lock(database_url: str, name: str, wait: bool) -> Iterator[str | None]:
    """DB 側のキーの advisory lock。待つときは `lock_timeout` を上限にし、当たればオーナーを添えて `StoreInUse`（B11）。

    接続の `application_name` にオーナー（ホスト・pid）を書き、ほかのプロセスが `pg_stat_activity` から読めるようにする。
    持つ間は `PG_HEARTBEAT_SECONDS` ごとに問い合わせを打ち、idle_session_timeout にロックを放させない。
    """
    owner = f"ndf-lock {socket.gethostname()} {os.getpid()}"
    with open_engine(database_url, owner) as engine, engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        params = {"space": RUN_LOCK_SPACE, "key": lock_key(name)}
        if wait:
            limit = lock_wait_seconds()
            conn.execute(sa.text(f"SET lock_timeout = '{int(limit * 1000)}ms'"))
            try:
                conn.execute(sa.text("SELECT pg_advisory_lock(:space, :key)"), params)
            except sa.exc.OperationalError as exc:
                raise StoreInUse(
                    f"キー {name} のロックを {limit:g} 秒待っても取れない（オーナー: {_pg_lock_owner(database_url, params)}）"
                ) from exc
            conn.execute(sa.text("SET lock_timeout = 0"))
        elif not conn.execute(sa.text("SELECT pg_try_advisory_lock(:space, :key)"), params).scalar():
            yield None
            return
        stop = threading.Event()
        beat = threading.Thread(target=_heartbeat, args=(conn, stop), daemon=True)
        beat.start()
        try:
            yield name
        finally:
            stop.set()
            beat.join()
            conn.execute(sa.text("SELECT pg_advisory_unlock(:space, :key)"), params)


def _heartbeat(conn: sa.Connection, stop: threading.Event) -> None:
    """ロックを持つ接続へ間隔ごとに問い合わせを打つ。接続が切れたら打つのをやめる（ロックは DB 側で放れている）。"""
    while not stop.wait(PG_HEARTBEAT_SECONDS):
        try:
            conn.execute(sa.text("SELECT 1"))
        except sa.exc.SQLAlchemyError as exc:
            log.warning("キーのロックの接続が切れた", extra={"error": str(exc)})
            return


def _pg_lock_owner(database_url: str, params: dict[str, int]) -> str:
    """advisory lock を持つ接続の `application_name`・相手の番地・接続の時刻。読めなければその旨。"""
    query = sa.text(
        "SELECT a.application_name, a.client_addr, a.backend_start FROM pg_locks l JOIN pg_stat_activity a ON a.pid = l.pid "
        "WHERE l.locktype = 'advisory' AND l.granted AND l.classid = :space AND l.objid = :objid AND l.objsubid = 2"
    )
    try:
        with open_engine(database_url) as engine, engine.connect() as conn:
            row = conn.execute(query, {"space": params["space"], "objid": params["key"] & 0xFFFFFFFF}).first()
    except sa.exc.SQLAlchemyError as exc:
        return f"読めない: {exc}"
    if row is None:
        return "記録が無い"
    return f"{row[0]}・番地 {row[1]}・接続 {row[2]}"
