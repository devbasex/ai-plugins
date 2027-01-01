"""キーごとのファイルの検査の目印と退避、保存先（SQLite）と URL（PostgreSQL）の片付け
（docs/ndf/detail/relay.md の「決めたことと理由」）。DBOS は import しない。

DBOS の記録を読む口と消す口（`Records`）は、DBOS を読める殻（`ndf.core.durable`）が渡す。殻は `sweep`・`sweep_url`・
`retire`・`SweepResult` を再び公開し、呼び手は殻から使う。
"""

from __future__ import annotations

import logging
import os
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from ndf.contracts import limits
from ndf.core import durable_locks as locks
from ndf.core.durable_runs import _forget_run, _runs
from ndf.core.durable_locks import maint_lock, sa

# 殻（durable）から分けた後も、片付けのログは殻の logger に出す
log = logging.getLogger("ndf.core.durable")

# retired/・broken/ と URL の終わった実行を消すまでの日数の方針（contracts/limits/）
KEEP = "durable.keep"
# quick_check と片付けの走査の間隔（docs/ndf/detail/relay.md の「決めたことと理由」）
CHECK_INTERVAL = timedelta(hours=24)

DBOS_DIR = "dbos"
RETIRED_DIR = "retired"
BROKEN_DIR = "broken"
SWEPT_MARK = ".swept"
# SQLite の本体に付いて動くファイルの接尾辞。退避では本体とそろえて移す
SIDE_SUFFIXES = ("-wal", "-shm", "-journal")
# キーごとのファイルの本体・検査の目印・キーのロックの接尾辞
DB_SUFFIX = ".sqlite"
CHECKED_SUFFIX = ".checked"
LOCK_SUFFIX = ".lock"
# 失敗からの続きを待つ間、キーの記録を片付けで移さない・消さない保持の目印の接尾辞（#5550 の決定 3）
HOLD_SUFFIX = ".hold"
FINISHED = frozenset({"SUCCESS", "ERROR", "CANCELLED"})
# 表の移行の前に取るキーのファイルのバックアップの保存先（dbos/ の下）
BACKUP_DIR = "backup"


@dataclass(frozen=True)
class Records:
    """DBOS の記録を読む口（URL とキーの名前の並び。None ならすべて）と、ID を並べて消す口。殻が渡す。"""

    read: Callable[[str, list[str] | None], list[Any]]
    delete: Callable[[str, list[str]], None]


@dataclass
class SweepResult:
    """片付けの結果。`skipped` は走査しなかった（ほかが走査中・目印が新しい）こと、`busy` は開いているキーの数。"""

    retired: list[Path] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)
    skipped: bool = False
    busy: int = 0
    warnings: list[str] = field(default_factory=list)


def keep_days() -> int:
    """retired/・broken/ と URL の終わった実行を消すまでの日数。"""
    return int(limits.value(KEEP, "count"))


def _dbos_dir(root: Path) -> Path:
    return root / DBOS_DIR


def _free_name(base: Path, now: datetime) -> Path:
    """`base` が無ければそのまま、あれば時刻を足し、それもあれば番号を足した名前。消さない。"""
    if not base.exists():
        return base
    stamped = base.with_name(base.name + now.strftime("T%H%M%S"))
    candidate, n = stamped, 1
    while candidate.exists():
        candidate = stamped.with_name(f"{stamped.name}-{n}")
        n += 1
    return candidate


# --- キーごとのファイルの検査と退避（docs/ndf/detail/relay.md の「決めたことと理由」） -----------------------------------------


def is_fresh(mark: Path, now: datetime) -> bool:
    try:
        return now.timestamp() - mark.stat().st_mtime < CHECK_INTERVAL.total_seconds()
    except FileNotFoundError:  # noqa: NDF401 ファイル: 目印が無ければ古いとして扱う
        return False


def touch_mark(mark: Path, now: datetime) -> None:
    mark.parent.mkdir(parents=True, exist_ok=True)
    mark.touch()
    os.utime(mark, (now.timestamp(), now.timestamp()))


def _move_out(body: Path, dest_dir: Path, target_name: str, now: datetime) -> Path:
    """キーのファイルの本体と `-wal`・`-shm`・`-journal` をそろえて移し、目印 `.checked` と最後に `.lock` を消す。

    移した時刻を更新時刻にし、`KEEP` の日数を移した時から数える。時刻は移す前に付ける。移した後に付けると、
    その間は元の古い時刻で退避先に見え、別のキーの `sweep` が退避したばかりのファイルを消せる。
    `.lock` を消すのは呼び手が `run_lock` を持つときだけ。
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = _free_name(dest_dir / target_name, now)
    stamp = (now.timestamp(), now.timestamp())
    for suffix in ("", *SIDE_SUFFIXES):
        src = body.with_name(body.name + suffix)
        if src.exists():
            os.utime(src, stamp)
            src.rename(target.with_name(target.name + suffix))
    _drop_markers(body)
    return target


def _drop_markers(body: Path) -> None:
    """キーのファイルの目印 `.checked` と、最後に `.lock` を消す。"""
    body.with_suffix(CHECKED_SUFFIX).unlink(missing_ok=True)
    body.with_suffix(LOCK_SUFFIX).unlink(missing_ok=True)


def _hold_mark(root: Path, name: str) -> Path:
    return _dbos_dir(root) / f"{name}{HOLD_SUFFIX}"


def is_held(root: Path, name: str) -> bool:
    """キーの名前 `name` の記録が、失敗からの続きを待つ保持の目印を持つか。"""
    return _hold_mark(root, name).exists()


def hold_name(root: Path, name: str) -> None:
    """キーの名前 `name` の記録を、失敗からの続きを待つ間は片付けで移さない・消さない保持の目印を置く。"""
    mark = _hold_mark(root, name)
    mark.parent.mkdir(parents=True, exist_ok=True)
    mark.touch()


def release_name(root: Path, name: str) -> None:
    """失敗からの続きを待つ保持の目印を外す。保持の目印が無ければ何もしない。"""
    _hold_mark(root, name).unlink(missing_ok=True)


def retire_name(root: Path, name: str, records: Records, now: datetime) -> Path | None:
    """キーの名前 `name` のファイルの耐久ワークフローがすべて終わっていれば retired/ へ移し、移した先を返す。待ちがあれば何もしない。

    失敗からの続きを待つ保持の目印（`hold_name`）を持つキーは、DB を開かずに何もしない。移すと、次の起動が失敗の記録を見つけられず、
    失敗したステップからでなく最初から流す（#5550 の決定 3）。
    """
    body = _dbos_dir(root) / f"{name}{DB_SUFFIX}"
    if not body.exists():
        _drop_markers(body)
        return None
    if is_held(root, name):
        return None
    if any(r.status not in FINISHED for r in records.read(locks.sqlite_url(body), None)):
        return None
    conn = sqlite3.connect(body, timeout=30)
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    finally:
        conn.close()
    return _move_out(body, _dbos_dir(root) / RETIRED_DIR, body.name, now)


@contextmanager
def _sweep_guard(root: Path, now: datetime) -> Iterator[bool]:
    """`maint_lock` を待たずに取り、目印 `dbos/.swept` を読み直して古ければ真を渡し、抜けるときに目印を更新する。"""
    with maint_lock(root, wait=False) as held:
        mark = _dbos_dir(root) / SWEPT_MARK
        if held is None or is_fresh(mark, now):
            yield False
            return
        yield True
        touch_mark(mark, now)


def _guarded_sweep(root: Path, now: datetime | None, body: Callable[[datetime, SweepResult], None], message: str) -> SweepResult:
    """`_sweep_guard` が走査を許したときだけ `body` を流し、読めなかったものを `message` でログに残す。"""
    now = now or datetime.now(UTC)
    out = SweepResult()
    with _sweep_guard(root, now) as go:
        if not go:
            out.skipped = True
            return out
        body(now, out)
    if out.warnings:
        log.warning(message, extra={"count": len(out.warnings), "sample": out.warnings[:10]})
    return out


def sweep(root: Path, records: Records, now: datetime | None = None) -> SweepResult:
    """終わったキーのファイルを retired/ へ移し、retired/・broken/ の `KEEP` の日数より古いファイルを消す
    （docs/ndf/detail/relay.md の「決めたことと理由」）。

    24 時間に 1 回だけ走査する。開いているプロセスがいるキー（`run_lock` を待たずに取れないキー）は触らない。
    """

    def body(now: datetime, out: SweepResult) -> None:
        dbos_dir = _dbos_dir(root)
        if dbos_dir.is_dir():
            _sweep_live(root, records, now, out)
            _sweep_kept(dbos_dir, now, out)

    return _guarded_sweep(root, now, body, "片付けで読めないファイルがあった")


def _sweep_live(root: Path, records: Records, now: datetime, out: SweepResult) -> None:
    _retire_finished(root, records, now, out)
    _drop_orphans(root)


def _retire_finished(root: Path, records: Records, now: datetime, out: SweepResult) -> None:
    """開いているプロセスのいないキーのファイルのうち、耐久ワークフローがすべて終わったものを retired/ へ移す。

    失敗からの続きを待つ保持の目印を持つキーは、ロックも DB も開かずに飛ばす。
    """
    for body in sorted(_dbos_dir(root).glob(f"*{DB_SUFFIX}")):
        if is_held(root, body.stem):
            continue
        with locks.file_run_lock(body.with_suffix(LOCK_SUFFIX), wait=False) as held:
            if held is None:
                out.busy += 1
                continue
            try:
                moved = retire_name(root, body.stem, records, now)
            except Exception as exc:  # noqa: BLE001 ファイル: 1 つのファイルを読めなくても片付けを止めず、warnings に載せる
                out.warnings.append(f"{body}: {exc}")
                continue
            if moved is not None:
                out.retired.append(moved)


def _drop_orphans(root: Path) -> None:
    """本体の無い `.checked` と、本体が無くだれも持たない `.hold`・`.lock` を消す。

    `.hold` はキーのロックを待たずに取れたときだけ、ロックの下で本体が無いことを確かめ直してから消す。計画はキーのロックを持ったまま、
    DB 本体ができる前（DBOS の起動の前）に `.hold` を置くので、起動中のキーの目印を本体が無いという理由で消さない。ロックの前の
    確かめの後に、計画が本体を作って失敗を記録し、ロックを放すこともあるので、ロックの下で確かめ直す。
    `.lock` は最後に見る（ロックを試した `.lock` も消す）。
    """
    dbos_dir = _dbos_dir(root)
    for mark in dbos_dir.glob(f"*{CHECKED_SUFFIX}"):
        if not mark.with_suffix(DB_SUFFIX).exists():
            mark.unlink(missing_ok=True)
    for mark in dbos_dir.glob(f"*{HOLD_SUFFIX}"):
        if mark.with_suffix(DB_SUFFIX).exists():
            continue
        with locks.file_run_lock(mark.with_suffix(LOCK_SUFFIX), wait=False) as held:
            if held is not None and not mark.with_suffix(DB_SUFFIX).exists():
                mark.unlink(missing_ok=True)
    for lock in dbos_dir.glob(f"*{LOCK_SUFFIX}"):
        if lock.with_suffix(DB_SUFFIX).exists():
            continue
        with locks.file_run_lock(lock, wait=False) as held:
            if held is not None:
                lock.unlink(missing_ok=True)


def _sweep_kept(dbos_dir: Path, now: datetime, out: SweepResult) -> None:
    for kept in (dbos_dir / RETIRED_DIR, dbos_dir / BROKEN_DIR, dbos_dir / BACKUP_DIR):
        out.deleted.extend(drop_old_files(kept, now))


def drop_old_files(kept: Path, now: datetime) -> list[str]:
    """退避先 `kept` のファイルのうち、移してから `KEEP` の日数を過ぎたものを消し、消したパスを返す。"""
    cutoff = (now - timedelta(days=keep_days())).timestamp()
    old = [path for path in sorted(kept.glob("*")) if path.is_file() and path.stat().st_mtime < cutoff]
    for path in old:
        path.unlink(missing_ok=True)
    return [str(path) for path in old]


# --- URL（PostgreSQL）の実行の一覧と片付け（docs/ndf/detail/relay.md の「決めたことと理由」） ---------------------------------


def _expired(records: list[Any], started_at: datetime, cutoff: datetime) -> bool:
    """キーの実行がすべて終わり、どれも `cutoff` より前に終わったか。実行が無ければ実行の一覧の時刻で決める。"""
    if not records:
        return started_at < cutoff
    return all(r.status in FINISHED and r.updated_at is not None and r.updated_at < cutoff for r in records)


def sweep_url(root: Path, database_url: str, records: Records, now: datetime | None = None) -> SweepResult:
    """実行の一覧のキーのうち、実行（子を含む）がすべて終わって `KEEP` の日数を過ぎたキーの実行と実行の一覧の行を消す（A6・A12）。

    目印と排他は `sweep` と同じ。キーごとに DB 側のキーのロックを待たずに試し、取れないキーは触らない（I13）。
    失敗からの続きを待つ保持の目印（`hold_name`。保存先の `dbos/` に置く）を持つキーは、ロックも記録も読まずに飛ばす。
    消すときは集めた ID をすべて並べて `delete_workflows` を呼び、`delete_children` には頼らない（I8）。
    """

    def body(now: datetime, out: SweepResult) -> None:
        try:
            rows = _runs(database_url)
        except sa.exc.SQLAlchemyError as exc:
            out.warnings.append(f"実行の一覧を読めない: {exc}")
            rows = []
        cutoff = now - timedelta(days=keep_days())
        for row in rows:
            if is_held(root, row.run_name):
                continue
            try:
                _sweep_url_run(database_url, row.run_name, row.started_at, cutoff, records, out)
            except Exception as exc:  # noqa: BLE001 ネットワーク: 1 つのキーを片付けられなくても止めず、warnings に載せる
                out.warnings.append(f"{row.run_name}: {exc}")

    return _guarded_sweep(root, now, body, "URL の片付けで読めないキーがあった")


def _sweep_url_run(database_url: str, name: str, started_at: datetime, cutoff: datetime, records: Records, out: SweepResult) -> None:
    """キー 1 つを、DB 側のキーのロックを待たずに取れたときだけ、すべて終わって日数が過ぎていれば消す。"""
    with locks.pg_run_lock(database_url, name, wait=False) as held:
        if held is None:
            out.busy += 1
            return
        found = records.read(database_url, [name])
        if not _expired(found, started_at, cutoff):
            return
        ids = [r.workflow_id for r in found]
        if ids:
            records.delete(database_url, ids)
        _forget_run(database_url, name)
        out.deleted.extend(ids)
