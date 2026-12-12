"""ステートマシンの DB の操作に締め切りを当てる（#4295 の観測）。

呼び手は `ndf.progress.store`（`open_existing`・`run_within`）だけである。締め切りは `time.monotonic()` の絶対時刻で、
接続・ロック・読み出し・追記のそれぞれが、待ちを始める時点で残り時間を求める。

- SQLite: 呼び出し元のスレッドで動かし、接続を張るたびに残り時間を `busy_timeout` にする（`Until`）
- PostgreSQL: psycopg は待つ間に制御を返さないので、使い捨てのスレッドで動かし（`run`）、呼び出し元は締め切りまで待つ。
  各文とコミットの前に残り時間を確かめる（`bounded_engine`）。締め切りに届けば、取り消しと接続の終了を別々の使い捨ての
  スレッドに任せ、どちらも待たない。置き去りの作業のスレッドは接続先ごとに 2 本まで
"""

from __future__ import annotations

import logging
import os
import secrets
import socket
import threading
import time
import urllib.parse
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import contextmanager
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Optional, TypeVar

import sqlalchemy as sa
from sqlalchemy import event as sa_event

from ndf.core import durable_locks

log = logging.getLogger(__name__)

T = TypeVar("T")

# 締め切りから、作業のスレッドが取り消しで終わるのを待つ秒
GRACE = 1.0
# 接続の試行 1 回の待ちの秒（psycopg が課す下限）
CONNECT_SECONDS = 2
# 締め切りのある接続の `application_name` の頭（後ろに接続ごとの乱数を付ける。接続の識別子）
MARK_PREFIX = "ndf-touches-"
# 置き去りにした接続を終わらせる文。番号と接続の識別子の両方が一致するセッションだけに打つ
ALIVE = "SELECT 1 FROM pg_stat_activity WHERE pid = %s AND application_name = %s"
TERMINATE = "SELECT pg_terminate_backend(pid, 1000) FROM pg_stat_activity WHERE pid = %s AND application_name = %s"


def _kill_defaults() -> dict[str, Any]:
    """終了のための接続の引数。経路が途絶えても応答の待ちが数秒で誤りになる（keepalive は NDF の接続の値を詰める）。"""
    return {
        **durable_locks.PG_KEEPALIVE,
        "keepalives_idle": 1,
        "keepalives_interval": 1,
        "keepalives_count": 2,
        "tcp_user_timeout": 3000,
        "connect_timeout": CONNECT_SECONDS,
        "options": "-c statement_timeout=3000",
    }


class Expired(Exception):
    """締め切りに届いた。`ndf.progress.store` が `StoreBusy` に読み替える。"""


def remaining(deadline: float) -> float:
    """締め切りまでの残りの秒。残りが無ければ `Expired`。"""
    left = deadline - time.monotonic()
    if left <= 0:
        raise Expired("締め切りまでの残り時間が無い")
    return left


@dataclass
class Until:
    """SQLite の接続へ当てる締め切り。None なら当てない。"""

    at: Optional[float] = None

    @contextmanager
    def at_most(self, deadline: float) -> Iterator[None]:
        before, self.at = self.at, deadline
        try:
            yield
        finally:
            self.at = before


def host_count(url: str) -> int:
    """PostgreSQL の URL のホストの数（クエリの `host` があればその数）。"""
    parts = urllib.parse.urlsplit(url)
    named = [h for key, value in urllib.parse.parse_qsl(parts.query) if key == "host" for h in value.split(",") if h]
    if named:
        return len(named)
    return max(1, len([h for h in parts.netloc.rsplit("@", 1)[-1].split(",") if h]))


# --- PostgreSQL の使い捨てのスレッド -----------------------------------------------------------


@dataclass(eq=False)
class Session:
    """締め切りのある接続 1 本の、取り消しと終了に要る値。"""

    raw: Any
    params: dict[str, Any]
    host: str
    hostaddr: str
    port: int
    pid: int


@dataclass(eq=False)
class Operation:
    """使い捨てのスレッドで動かす 1 回の操作。`terminated` はサーバー側のセッションの終わりを確かめたか。"""

    deadline: float
    session: Optional[Session] = None
    thread: Optional[threading.Thread] = None
    terminated: bool = False


_current = threading.local()
_guard = threading.Lock()
_abandoned: dict[str, list[Operation]] = {}
_cancelling: dict[str, threading.Thread] = {}
_killing: dict[str, threading.Thread] = {}


def _blocked(key: str) -> bool:
    """置き去りの作業のスレッドが残り、新しい操作を始められないか。"""
    with _guard:
        left = _abandoned[key] if key in _abandoned else []
        alive = [op for op in left if op.thread is not None and op.thread.is_alive()]
        _abandoned[key] = alive
    return len(alive) > 1 or (len(alive) == 1 and not alive[0].terminated)


def _await(done: Future[T], seconds: float) -> T:
    """使い捨てのスレッドの結果を `seconds` 秒まで待つ（テストが実時間を待たないための差し替え口）。"""
    return done.result(timeout=seconds)


def run(key: str, work: Callable[[], T], deadline: float) -> T:
    """`work` を使い捨てのスレッドで動かして締め切りまで待つ。届けば `Expired`。`key` は接続先ごとの数えのキー。"""
    left = remaining(deadline)
    if _blocked(key):
        raise Expired("前の周に置き去りにした DB の操作が残っている")
    op = Operation(deadline)
    done: Future[T] = Future()

    def body() -> None:
        _current.op = op
        try:
            done.set_result(work())
        except BaseException as exc:  # noqa: BLE001 ネットワーク: DB の操作の誤りを呼び出し元のスレッドへそのまま渡す
            done.set_exception(exc)

    op.thread = threading.Thread(target=body, daemon=True)
    op.thread.start()
    try:
        return _await(done, left)
    except FutureTimeout:
        if done.done():
            return done.result()
        _leave_behind(key, op)
        raise Expired("DB の操作が締め切りまでに終わらない") from None


def _leave_behind(key: str, op: Operation) -> None:
    """締め切りに届いた操作を置き去りにし、取り消しと終了を別々のスレッドに任せる（種類ごとに接続先ごと 1 本まで）。"""
    with _guard:
        _abandoned.setdefault(key, []).append(op)
    if op.session is not None:
        _spawn_once(_cancelling, key, lambda: _cancel(op.session))
    _spawn_once(_killing, key, lambda: _finish(op))


def _spawn_once(running: dict[str, threading.Thread], key: str, target: Callable[[], None]) -> None:
    with _guard:
        before = running[key] if key in running else None
        if before is not None and before.is_alive():
            return
        running[key] = thread = threading.Thread(target=target, daemon=True)
    thread.start()


def _cancel(session: Session) -> None:
    try:
        session.raw.cancel_safe(timeout=1)
    except Exception as exc:  # noqa: BLE001 ネットワーク: ドライバの誤りの型は読めないので、受けて終了のスレッドに任せる  # 取り消せなくても、終了のスレッドと接続の上限が排他を放す
        log.debug("置き去りにした DB の操作を取り消せない: %s", type(exc).__name__)


def _finish(op: Operation) -> None:
    """作業のスレッドが終わらなければ、元の接続のソケットを閉じ、サーバー側のセッションを終わらせる。"""
    assert op.thread is not None
    op.thread.join(GRACE)
    if not op.thread.is_alive():
        return
    if op.session is not None:
        _close_socket_of(op.session.raw)
        op.terminated = _terminate(op.session)
    if not op.terminated:
        log.warning("置き去りにした DB のセッションの終わりを確かめられない")


def _close_socket_of(raw: Any) -> None:
    """接続のソケットを手元で閉じる。応答を待つ作業のスレッドの読み出しが誤りで戻る。"""
    try:
        with socket.socket(fileno=os.dup(raw.pgconn.socket)) as copied:
            copied.shutdown(socket.SHUT_RDWR)
    except Exception as exc:  # noqa: BLE001 ネットワーク: 既に切れている接続は閉じなくてよい
        log.debug("置き去りにした DB の接続のソケットを閉じられない: %s", type(exc).__name__)


@contextmanager
def _kill_connection(**params: Any) -> Iterator[Any]:
    """終了のための接続（自動コミット）。`execute(文, 引数)` と、元の接続 `connection` を持つ値を渡す。"""
    engine = sa.create_engine(durable_locks.sa_url("postgresql://"), poolclass=sa.NullPool, connect_args=params)
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
        yield SimpleNamespace(execute=conn.exec_driver_sql, connection=conn)


def kill_params(session: Session) -> dict[str, Any]:
    """終了のための接続の引数。着いた先のアドレスとポートだけを接続先にする（URL のほかのホストは使わない）。"""
    own = ("host", "hostaddr", "port", "application_name", "target_session_attrs", "load_balance_hosts")
    params = {k: v for k, v in session.params.items() if k not in own}
    params.update(_kill_defaults(), host=session.host, port=session.port)
    if session.hostaddr:
        params["hostaddr"] = session.hostaddr
    return params


def _terminate(session: Session) -> bool:
    """番号と接続の識別子の一致するセッションを終わらせ、終わったことを確かめられたら真。"""
    try:
        with _kill_connection(**kill_params(session)) as conn:
            row = conn.execute(TERMINATE, (session.pid, session.params["application_name"])).fetchone()
    except Exception as exc:  # noqa: BLE001 ネットワーク: 接続の失敗・権限の不足は「確かめられない」
        log.debug("置き去りにした DB のセッションを終わらせられない: %s", type(exc).__name__)
        return False
    return bool(row and row[0])


def current_session() -> Optional[Session]:
    """`run` の中で、今の操作の接続（張った後）。呼び出し元のスレッドが後始末に使う。"""
    op = getattr(_current, "op", None)
    return None if op is None else op.session


def backend_alive(conn: Any, session: Session) -> bool:
    """置き去りにした接続のバックエンドが、まだ `pg_stat_activity` にあるか（`checking_connection` の接続で読む）。"""
    return conn.execute(ALIVE, (session.pid, session.params["application_name"])).fetchone() is not None


def checking_connection(session: Session) -> Any:
    """置き去りにした接続が着いた先のサーバーへ張る、終わりと確定の有無を読む短い接続（`_kill_connection` と同じ値を返す文脈）。

    確定の有無は NDF の表を読むので、元の接続の `options`（`search_path` など）を残し、その後ろに短い上限を足す。"""
    params = kill_params(session)
    given = session.params["options"] if "options" in session.params else ""
    return _kill_connection(**{**params, "options": f"{given} {params['options']}".strip()})


def _expire_if_due() -> None:
    op = getattr(_current, "op", None)
    if op is not None:
        remaining(op.deadline)


def guard_statements(engine: sa.Engine) -> None:
    """`run` の中で、各文とコミットを送る前に残り時間を確かめる。"""
    sa_event.listen(engine, "before_cursor_execute", lambda *_: _expire_if_due())
    sa_event.listen(engine, "commit", lambda _conn: _expire_if_due())


def connect_params(given: dict[str, Any], seconds: float) -> dict[str, Any]:
    """締め切りのある接続の引数。接続の待ちの上限・サーバー側の上限・接続の識別子を足す。"""
    ms = int(seconds * 1000)
    limit = f"-c idle_in_transaction_session_timeout={ms} -c statement_timeout={ms}"
    return {
        **given,
        "connect_timeout": CONNECT_SECONDS,
        "application_name": f"{MARK_PREFIX}{secrets.token_hex(16)}",
        "options": " ".join(x for x in (given["options"] if "options" in given else "", limit) if x),
    }


def bounded_engine(url: str, seconds: float) -> sa.Engine:
    """締め切りのある操作に使う PostgreSQL の Engine。`seconds` はサーバー側の上限の秒。"""
    engine = sa.create_engine(url, poolclass=sa.NullPool)

    def _params(_dialect: Any, record: Any, _args: Any, params: dict[str, Any]) -> None:
        params.update(connect_params(params, seconds))
        record.info["ndf_params"] = dict(params)

    def _remember(raw: Any, record: Any) -> None:
        op = getattr(_current, "op", None)
        if op is not None:
            info = raw.info
            op.session = Session(raw, record.info["ndf_params"], info.host, info.hostaddr, info.port, info.backend_pid)

    sa_event.listen(engine, "do_connect", _params)
    sa_event.listen(engine, "connect", _remember, insert=True)
    guard_statements(engine)
    return engine
