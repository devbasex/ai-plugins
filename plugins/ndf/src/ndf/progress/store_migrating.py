"""表のバージョンの移行（旧バージョンの操作を締め出して表のバージョンを上げる。#5101）と、`ndf lanes wait` の読み取り。

保存の本体は `ndf.progress.store` が持つ。ここは `store` だけを読み、計画のロックのキーは呼び手が渡す（`lane` を読まない）。
"""

from __future__ import annotations

import logging
import time
import urllib.parse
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
    """コミットを送った後に締め切りに届いたか通信が切れ、確定したかを後始末の猶予の中で確かめられなかった。"""

    kind = "store_unreachable"


class MigrationNotReady(durable.StoreStopped):
    """PostgreSQL の保存先のバージョンを上げる前の条件がそろっていない（接続もしていない）。"""

    kind = "precondition"


# --- バージョンの移行（旧バージョンの操作を締め出して表のバージョンを上げる。#5101） ----------------------------------------------

# PostgreSQL の移行の、1 回の試行の上限と試し直しの間隔（秒）
ATTEMPT_SECONDS = 1.0
# SQLite の排他を取り直す間隔（秒）
RETRY_SECONDS = 0.05
# 締め切りに届いた後に、置き去りにした接続の終わりと確定の有無を確かめる猶予（秒）
CLEANUP_GRACE = 3.0
# 接続 URL のクエリ引数のうち、秘密を持つもの（旧バージョンは `StoreFormatNewer` の文にクエリ引数をそのまま載せる）
_SECRET_QUERY = ("password", "sslpassword")
# 移行が全表をロックする対象
_TABLES = (store.MACHINES, store.DEFINITIONS, store.EVENTS, store.VERSIONS)
_NOT_WRITTEN = (
    "ステートマシンの保存先のバージョンの移行と行の移動は、締め切りに届いたか DB との通信が切れたため確定しなかった（何も書いていない）"
)
_LOCK_ATTEMPT = (
    "SELECT pg_try_advisory_xact_lock(:space, :key), set_config('statement_timeout', :limit, true), "
    "set_config('idle_in_transaction_session_timeout', :idle, true)"
)


def migration_deadline() -> float:
    """移行の締め切り（`time.monotonic()` の絶対時刻）。長さは SQLite の `store.BUSY_TIMEOUT` と同じ。"""
    return time.monotonic() + limits.seconds(store.BUSY_TIMEOUT)


def _busy_text() -> str:
    return "ステートマシンの保存先のロックを締め切りまでに取得できなかったので、中ほどの行を移せない。保存先を使い続けている NDF のプロセス（旧バージョンを含む）がある"


@dataclass(frozen=True)
class PgTerms:
    """PostgreSQL の保存先の移行だけが使う、呼び手の約束と確かめ方。SQLite では見ない。"""

    # 同じ保存先を使う旧バージョンの NDF がすべて止まっていると人が確かめたか。呼び手は推測で真を渡さない。バージョンの検査を
    # 済ませて最初の SQL をまだ打っていない旧バージョンを、表のロックでは締め出せない（SQLite は排他のロックが締め出す）
    old_stopped: bool = False
    # コミットの応答を受け取れなかったときに、確定していれば `body` と同じ値を、していなければ None を読む関数。`body` と同じ
    # トランザクションで書いた操作識別子（事象の `dedupe_key`）で照合し、同じ名前のレーンの有無では判定しない（戻った後に別の
    # 操作が同じ名前で作りうる）。渡さなければ、コミットを送った後の結果は確かめられず `MigrationUnknown`
    confirm: Optional[Callable[[sa.Connection], Any]] = None
    # 同じ保存先を使う旧バージョンの NDF の接続設定（別のホスト・別の利用者のものを含む）に、クエリ引数の `password`・
    # `sslpassword` が無いと人が確かめたか。呼び手は推測で真を渡さない。この関数が見られるのは自分の URL だけで、移行の後に
    # 旧バージョンがクエリ引数のパスワードを持つ設定で開くと、`StoreFormatNewer` の文にそのパスワードが出るため
    old_settings_checked: bool = False


def migrating(
    url: str,
    root: Path,
    plan_key: int,
    deadline: float,
    body: Callable[[sa.Connection], T],
    pg: Optional[PgTerms] = None,
) -> T:
    """旧バージョンの操作を締め出したトランザクションの中で `body(conn)` を呼ぶ。バージョンの値はここでは書き換えない（`upgrade_version`）。

    `body` が返れば確定してその値を返し、例外なら戻す。締め出せなければ、締め切りまで試し直して `MigrationBusy`。呼び手は
    この保存先を開いたまま呼ばない（SQLite では自分の共有のロックと取り合うため）。PostgreSQL でコミットを送った後に
    締め切りに届くか通信が切れたときは、`pg.confirm(conn)` が値を返せば確定したとして返す。PostgreSQL で `pg.old_stopped` か
    `pg.old_settings_checked` が真でないか、接続 URL のクエリ引数にパスワードがあれば、接続せずに `MigrationNotReady`。"""
    path = store.sqlite_path(url)
    if path is None:
        terms = pg if pg is not None else PgTerms()
        _require_ready(url, terms)
        return _migrating_pg(url, plan_key, deadline, body, terms.confirm)
    return _migrating_sqlite(path, root, deadline, body)


def _require_ready(url: str, terms: PgTerms) -> None:
    """PostgreSQL の保存先のバージョンを上げてよい条件を、接続の前に確かめる。"""
    if not terms.old_stopped:
        raise MigrationNotReady(
            "同じ PostgreSQL の保存先を使う旧バージョンの NDF がすべて止まっていることを確かめていないので、保存先のバージョンを上げない（何も書いていない）"
        )
    if not terms.old_settings_checked:
        raise MigrationNotReady(
            "同じ PostgreSQL の保存先を使う旧バージョンの NDF の接続設定に、クエリ引数のパスワード（password・sslpassword）が無いことを"
            "確かめていないので、保存先のバージョンを上げない（何も書いていない）。旧バージョンがその設定で開くと誤りの文にパスワードが出る"
        )
    query = urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query)
    if any(key in _SECRET_QUERY for key, _ in query):
        raise MigrationNotReady(
            "接続 URL のクエリ引数にパスワードがあるので、保存先のバージョンを上げない（何も書いていない）。旧バージョンがこの保存先を開くと"
            "誤りの文にパスワードが出る。PGPASSWORD・.pgpass か URL のパスワードの欄で渡す"
        )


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
    except store_deadline.Expired as exc:
        log.debug("移行が締め切りに届いた: %s", exc)  # 後始末は、例外の連鎖に残さないよう except の外で行う
    except sa.exc.DBAPIError as exc:  # OperationalError を含む
        failure = type(exc.orig).__name__
    finally:
        engine.dispose()
    if failure and not attempt.committing:
        raise store.StoreUnreachable(
            f"ステートマシンの保存先へ繋げなかったので、中ほどの行を移せない（{failure}）。DB へ繋がるかと接続の設定を確かめる"
        )
    if attempt.session is None:
        raise store.StoreUnreachable(
            "ステートマシンの保存先への接続が締め切りまでに完了しなかったので、中ほどの行を移せない。DB へ繋がるかを確かめる"
        )
    return _settle_commit(url, attempt.session, attempt, min(time.monotonic(), deadline) + CLEANUP_GRACE, confirm)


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


def _read_commit(
    session: store_deadline.Session, attempt: _Attempt, stop: float, confirm: Optional[Callable[[sa.Connection], Optional[T]]]
) -> tuple[bool, Optional[T]]:
    """元のサーバーへの短い接続 1 本で、バックエンドの終わりと確定の有無を読む。（確かめられたか, 確定していた値）。"""
    polling = tenacity.Retrying(
        retry=tenacity.retry_if_result(bool),
        stop=lambda _state: time.monotonic() >= stop,
        wait=tenacity.wait_fixed(0.1),
        retry_error_callback=lambda _state: True,
    )
    with store_deadline.checking_connection(session) as conn:
        if polling(store_deadline.backend_alive, conn, session):
            return False, None
        if not attempt.committing:
            return True, None
        if confirm is None:
            return False, None
        store_deadline.remaining(stop)
        return True, confirm(conn.connection)


def _settle_commit(
    url: str, session: store_deadline.Session, attempt: _Attempt, stop: float, confirm: Optional[Callable[[sa.Connection], Optional[T]]]
) -> T:
    """確定したか分からないまま終わった試行の結果を、絶対時刻 `stop` までに決める。

    何も書いていない（`store.StoreBusy`）・確定していた（値）・確かめられない（`MigrationUnknown`）のどれかにする。
    取り消しとセッションの終了は `store_deadline.run` が担当し、ここでは読むだけにする。接続と照会は途中で止められないので、
    使い捨てのスレッドで動かして `stop` までしか待たない。"""
    sure, found = False, None
    try:
        sure, found = store_deadline.run(f"settle:{store.shown_target(url)}", lambda: _read_commit(session, attempt, stop, confirm), stop)
    except Exception as exc:  # noqa: BLE001 ネットワーク: 読めなければ確かめられなかったことにする
        log.debug("移行の確定の有無を読めない: %s", type(exc).__name__)
    if not sure:
        log.info("表のバージョンの移行が確定したかを確かめられなかった", extra={"backend": "postgresql"})
        raise MigrationUnknown(
            "ステートマシンの保存先のバージョンの移行と行の移動が確定したかを確かめられなかった。ndf lanes status で移したレーンがあるかを確かめてから打ち直す"
            f"（サーバーが排他を放すまで最大で締め切りの後 {limits.seconds(store.TOUCHES):g} 秒ほどかかる）"
        )
    if found is None:
        raise store.StoreBusy(_NOT_WRITTEN)
    return found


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
