"""表のバージョンの移行（旧バージョンの操作を締め出して表のバージョンを上げる。#5101）と、`ndf lanes wait` の読み取り。

保存の本体は `ndf.progress.store` が持つ。ここは `store` だけを読み、計画のロックのキーは呼び手が渡す（`lane` を読まない）。
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, TypeVar

import sqlalchemy as sa
import tenacity

from ndf.contracts import limits
from ndf.core import durable
from ndf.progress import store, store_deadline

log = logging.getLogger(__name__)
T = TypeVar("T")


class MigrationBusy(durable.StoreStopped):
    """締め切りまでに、旧バージョンの操作を締め出すロックを取れなかった（何も書いていない）。"""

    kind = "store_busy"


class MigrationUnknown(durable.StoreStopped):
    """コミットを送った後に締め切りに届き、確定したかを後始末の猶予の中で確かめられなかった。"""

    kind = "store_unreachable"


# --- バージョンの移行（旧バージョンの操作を締め出して表のバージョンを上げる。#5101） ----------------------------------------------

# PostgreSQL の移行の、1 回の試行の上限と試し直しの間隔（秒）
ATTEMPT_SECONDS = 1.0
# SQLite の排他を取り直す間隔（秒）
RETRY_SECONDS = 0.05
# 締め切りに届いた後に、置き去りにした接続の終わりと確定の有無を確かめる猶予（秒）
CLEANUP_GRACE = 3.0
# 移行が全表をロックする対象
_TABLES = (store.MACHINES, store.DEFINITIONS, store.EVENTS, store.VERSIONS)
_NOT_WRITTEN = "ステートマシンの保存先のバージョンの移行と行の移動が締め切りまでに終わらなかったので、取り消した（何も書いていない）"
_LOCK_ATTEMPT = (
    "SELECT pg_try_advisory_xact_lock(:space, :key), set_config('statement_timeout', :limit, true), "
    "set_config('idle_in_transaction_session_timeout', :idle, true)"
)


def migration_deadline() -> float:
    """移行の締め切り（`time.monotonic()` の絶対時刻）。長さは SQLite の `store.BUSY_TIMEOUT` と同じ。"""
    return time.monotonic() + limits.seconds(store.BUSY_TIMEOUT)


def _busy_text() -> str:
    return "ステートマシンの保存先のロックを締め切りまでに取得できなかったので、中ほどの行を移せない。保存先を使い続けている NDF のプロセス（旧バージョンを含む）がある"


def migrating(
    url: str,
    root: Path,
    plan_key: int,
    deadline: float,
    body: Callable[[sa.Connection], T],
    confirm: Optional[Callable[[sa.Connection], Optional[T]]] = None,
) -> T:
    """旧バージョンの操作を締め出したトランザクションの中で `body(conn)` を呼ぶ。バージョンの値はここでは書き換えない（`upgrade_version`）。

    `body` が返れば確定してその値を返し、例外なら戻す。締め出せなければ、締め切りまで試し直して `MigrationBusy`。呼び手は
    この保存先を開いたまま呼ばない（SQLite では自分の共有のロックと取り合うため）。PostgreSQL でコミットを送った後に
    締め切りに届いたときは、`confirm(conn)` が値を返せば確定したとして返す。"""
    path = store.sqlite_path(url)
    if path is None:
        return _migrating_pg(url, plan_key, deadline, body, confirm)
    return _migrating_sqlite(path, root, deadline, body)


def _enter_lock(path: Path) -> Any:
    lock = store.db_lock(path, exclusive=True)
    lock.__enter__()
    return lock


def _migrating_sqlite(path: Path, root: Path, deadline: float, body: Callable[[sa.Connection], T]) -> T:
    waiting = tenacity.Retrying(
        retry=tenacity.retry_if_exception_type(durable.StoreInUse),
        stop=lambda _state: time.monotonic() >= deadline,
        wait=tenacity.wait_fixed(RETRY_SECONDS),
        reraise=True,
    )
    try:
        lock = waiting(_enter_lock, path)
    except durable.StoreInUse:
        log.info("表のバージョンの移行の排他を取れずに諦めた", extra={"backend": "sqlite"})
        raise MigrationBusy(_busy_text()) from None
    try:
        before, value, after = _in_exclusive(path, root, body)
    except BaseException:
        log.info("表のバージョンの移行を戻した", extra={"backend": "sqlite"})
        raise
    finally:
        lock.__exit__(None, None, None)
    log.info("表のバージョンの移行の結果", extra={"backend": "sqlite", "before": before, "after": after})
    return value


def _in_exclusive(path: Path, root: Path, body: Callable[[sa.Connection], T]) -> tuple[Optional[int], T, Optional[int]]:
    """排他を取った SQLite で、1 つのトランザクションの中の `body` と、その前後のバージョンの値。"""
    engine = store._sqlite_engine(path)
    private = store.restrict(root, path)
    try:
        with engine.begin() as conn:
            conn.info[store.PRIVATE_KEY] = private
            conn.info[store.MIGRATING_KEY] = True
            before = store.read_version(conn)
            value = body(conn)
            return before, value, store.read_version(conn)
    finally:
        engine.dispose()


@dataclass
class _Attempt:
    """PostgreSQL の移行の、使い捨てのスレッドと呼び出し元で共有する進み具合。"""

    session: Optional[store_deadline.Session] = None
    committing: bool = False


def _millis(seconds: float) -> str:
    return f"{max(1, int(seconds * 1000))}ms"


def _try_round(
    conn: sa.Connection, plan_key: int, deadline: float, body: Callable[[sa.Connection], T], attempt: _Attempt
) -> tuple[bool, Optional[T]]:
    """ロックを待たずに 1 回試す。取れなければ戻して偽、取れれば `body` を呼んでコミットする（例外なら戻す）。"""
    trans = conn.begin()
    try:
        if not _try_locks(conn, plan_key, deadline):
            trans.rollback()
            return False, None
        conn.info[store.PRIVATE_KEY] = False
        conn.info[store.MIGRATING_KEY] = True
        value = body(conn)
        attempt.committing = True
        trans.commit()
        return True, value
    except BaseException:
        if trans.is_active:
            trans.rollback()
        raise


def _migrating_pg(
    url: str, plan_key: int, deadline: float, body: Callable[[sa.Connection], T], confirm: Optional[Callable[[sa.Connection], Optional[T]]]
) -> T:
    attempt = _Attempt()
    engine = store_deadline.bounded_engine(durable.sa_url(url), limits.seconds(store.TOUCHES))
    failure = ""

    def work() -> T:
        with engine.connect() as conn:
            attempt.session = store_deadline.current_session()
            if deadline - time.monotonic() < ATTEMPT_SECONDS:
                raise MigrationBusy(
                    "ステートマシンの保存先への接続に時間がかかり、保存先のロックを試す時間が残らなかったので、中ほどの行を移せない。DB の応答の速さを確かめる"
                )
            while True:
                if deadline - time.monotonic() < ATTEMPT_SECONDS:
                    raise MigrationBusy(_busy_text())
                got, value = _try_round(conn, plan_key, deadline, body, attempt)
                if got:
                    return value
                time.sleep(ATTEMPT_SECONDS)

    try:
        return store_deadline.run(f"migrate:{store.shown_target(url)}", work, deadline)
    except store_deadline.Expired:
        return _after_deadline(url, attempt, confirm)
    except sa.exc.DBAPIError as exc:  # OperationalError を含む
        failure = type(exc.orig).__name__
    finally:
        engine.dispose()
    raise store.StoreUnreachable(
        f"ステートマシンの保存先へ繋げなかったので、中ほどの行を移せない（{failure}）。DB へ繋がるかと接続の設定を確かめる"
    )


def _try_locks(conn: sa.Connection, plan_key: int, deadline: float) -> bool:
    """表を作るときのキー → 全表のロック → 計画のキーの順に、待たずに取る。取れなければ偽（トランザクションは呼び手が戻す）。"""
    space = {"space": store.PG_LOCK_SPACE}
    first = conn.execute(
        sa.text(_LOCK_ATTEMPT), {**space, "key": store.PG_SCHEMA_KEY, "limit": _millis(ATTEMPT_SECONDS), "idle": _millis(ATTEMPT_SECONDS)}
    ).first()
    if not first or not first[0]:
        return False
    try:
        names = ", ".join(f'"{t.name}"' for t in _TABLES)
        conn.exec_driver_sql(f"LOCK TABLE {names} IN ACCESS EXCLUSIVE MODE")
    except sa.exc.OperationalError as exc:
        if store._timed_out(exc.orig):
            return False
        raise
    left = _millis(deadline - time.monotonic())
    second = conn.execute(sa.text(_LOCK_ATTEMPT), {**space, "key": plan_key, "limit": left, "idle": _millis(ATTEMPT_SECONDS)}).first()
    return bool(second and second[0])


def _backend_gone(session: store_deadline.Session, grace: float) -> bool:
    """置き去りにした接続のバックエンドが `pg_stat_activity` から消えたかを、猶予の中で確かめる。"""
    stop = time.monotonic() + grace
    polling = tenacity.Retrying(
        retry=tenacity.retry_if_result(bool),
        stop=lambda _state: time.monotonic() >= stop,
        wait=tenacity.wait_fixed(0.1),
        retry_error_callback=lambda _state: True,
    )
    try:
        return not polling(store_deadline.backend_alive, session)
    except Exception as exc:  # noqa: BLE001 ネットワーク: 確かめられなければ偽にする
        log.debug("置き去りにした接続の終わりを確かめられない: %s", type(exc).__name__)
        return False


def _after_deadline(url: str, attempt: _Attempt, confirm: Optional[Callable[[sa.Connection], Optional[T]]]) -> T:
    """締め切りに届いた後始末。何も書いていない（`store.StoreBusy`）・確定していた（値）・確かめられない（`MigrationUnknown`）のどれかにする。"""
    session = attempt.session
    unknown = MigrationUnknown(
        "ステートマシンの保存先のバージョンの移行と行の移動が確定したかを確かめられなかった。ndf lanes status で移したレーンがあるかを確かめてから打ち直す"
        f"（サーバーが排他を放すまで最大で締め切りの後 {limits.seconds(store.TOUCHES):g} 秒ほどかかる）"
    )
    if session is None:
        raise store.StoreUnreachable(
            "ステートマシンの保存先への接続が締め切りまでに完了しなかったので、中ほどの行を移せない。DB へ繋がるかを確かめる"
        )
    try:
        session.raw.cancel_safe(timeout=1)
    except Exception as exc:  # noqa: BLE001 ネットワーク: 取り消せなくても終わりの確認へ進む
        log.debug("置き去りにした接続を取り消せない: %s", type(exc).__name__)
    if not _backend_gone(session, CLEANUP_GRACE):
        log.info("表のバージョンの移行が締め切りに届き、終わりを確かめられなかった", extra={"backend": "postgresql"})
        raise unknown
    if not attempt.committing:
        raise store.StoreBusy(_NOT_WRITTEN)
    if confirm is None:
        raise unknown
    try:
        found = _read_confirmed(url, confirm)
    except Exception as exc:  # noqa: BLE001 ネットワーク: 読めなければ確かめられなかったことにする
        log.debug("確定の有無を読めない: %s", type(exc).__name__)
        raise unknown from None
    if found is None:
        raise store.StoreBusy(_NOT_WRITTEN)
    return found


def _read_confirmed(url: str, confirm: Callable[[sa.Connection], Optional[T]]) -> Optional[T]:
    """新しい接続で、コミットが確定していたかを `confirm` で読む。"""
    engine = sa.create_engine(durable.sa_url(url), poolclass=sa.NullPool)
    try:
        with engine.connect() as conn:
            return confirm(conn)
    finally:
        engine.dispose()


def _check_version(conn: sa.Connection, url: str) -> None:
    """読み取りの前に、保存先の表のバージョンが読めるものかを確かめる。"""
    try:
        found = store.read_version(conn)
    except sa.exc.OperationalError as exc:
        if "no such table" not in str(exc.orig):
            raise
        found = None
    if found is not None and found > store.SCHEMA_VERSION:
        raise durable.StoreFormatNewer(
            f"ステートマシンの表のバージョン {found} が自分の {store.SCHEMA_VERSION} より新しい: {store.shown_target(url)}"
        )
    if found not in (store.IN_PLACE_FROM, store.SCHEMA_VERSION):
        raise store.StoreNotReady(store.NOT_READY)


@contextmanager
def reading(url: str, root: Path) -> Iterator[sa.Connection]:
    """SQLite の保存先を読み取りのために開き、バージョンの確認と読み取りを 1 本の接続の 1 つのトランザクションで行う（`ndf lanes wait`）。

    共有のロックは抜けるときに放す。バージョン 4 以上は `StoreFormatNewer`、表が無い・バージョン 1 は `store.StoreNotReady`。"""
    assert store.sqlite_path(url) is not None
    stack = ExitStack()
    st = store._sqlite_existing(url, root, stack, None, False, True)
    try:
        with store._translated(st), st.engine.connect() as conn:
            _check_version(conn, url)
            yield conn
    finally:
        st.close()
