"""`ndf supervisor --export <ファイル>`・`--import <ファイル>`: `ndf run` とスーパーバイザーの記録を 1 ファイルへ書き出し、別の PC で読み戻す（#7123）。

止まっているセッションを別の PC で続けるために、呼ぶ側（nd-factory）がファイルを運ぶ。ファイルは SQLite で、表 `ndf_records` の 1 行が 1 つの
記録の DB（SQLite のファイルの中身。`plan` だけは JSON のファイル）である。

| 記録（`record`） | 書き出すもの |
| --- | --- |
| `run`（リポジトリごと） | 続きのある Issue の最後の実行と、済んだ Issue の最後の記録（`retention.keep_unfinished`） |
| `verify`（リポジトリごと） | 確かめの Issue ごとの最後の回（`verify_run.keep_last_turns`） |
| `queue`（所有PC に 1 つ） | 今の計画を持つ直近の周と、読まれていないメッセージ |
| `plan`（所有PC に 1 つ） | 計画の識別値の元の UUID（`plan_identity`）。移した先を同じ計画とみなし、受け持つ Issue をすぐ続ける（#7877） |

- 書き出しは元の記録を読むだけで、写しの中で絞る。読むだけでマウントした所の記録も書き出せる
- 読み戻しは、書き出したときと同じパスのリポジトリへ置く（記録は作業場所を絶対パスで持つ）。既にある記録は上書きせず、1 つも置かずに断る。
  同じ中身が置いてあれば済んだとみなすので、途中で落ちてももう一度打てる。計画の識別値だけは、読み戻す前に打ったコマンドが
  作っていることがあるので置き換える
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
from collections.abc import Callable, Iterable
from contextlib import closing
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.contracts import result
from ndf.core import durable, places
from ndf.domains.queue import plan, plan_decisions, verify_run
from ndf.domains.run import plan_identity, record, retention

RUN, VERIFY, QUEUE, PLAN = "run", "verify", "queue", "plan"
# リポジトリごとでなく、計画の保存先に 1 つだけある記録 → ファイルの名前
_OF_QUEUE = {QUEUE: record.FILE, PLAN: plan_identity.FILE}
TABLE = "ndf_records"
# 書き出したファイルの形の番号（SQLite の `user_version`）
FILE_FORMAT = 1
# 読み戻しの途中の一時ファイルの名前の頭
STAGED = "import-"


class Refused(Exception):
    """書き出せない・読み戻せない理由。何も置いていない。"""


class Row(NamedTuple):
    """書き出したファイルの 1 行。`repo` はメインディレクトリのパス（`queue`・`plan` は空）。"""

    record: str
    repo: str
    data: bytes

    def fields(self) -> dict[str, Any]:
        return {"record": self.record, "repo": None if self.record in _OF_QUEUE else self.repo, "bytes": len(self.data)}


def _wal(path: Path) -> Path:
    return path.with_name(f"{path.name}-wal")


def _file_name(name: str) -> str:
    return _OF_QUEUE[name] if name in _OF_QUEUE else record.FILE


def _place(name: str, repo: str, queue: Path) -> Path:
    """記録 `name` を置くフォルダ。`queue` は計画の記録の保存先。"""
    if name in _OF_QUEUE:
        return queue
    return verify_run.verify_folder(Path(repo)) if name == VERIFY else places.resolve("ndf-run", Path(repo))


def _copy_records(source: Path, target: Path) -> None:
    """記録の DB を、`-wal` に残る書き込みも含めて写す。元は読むだけで開く。

    書けないフォルダでは WAL の索引（`-shm`）を作れず開けないので、`-wal` が無ければ変わらないファイルとして開く。"""
    frozen = not os.access(source.parent, os.W_OK) and not _wal(source).exists()
    uri = f"{source.resolve().as_uri()}?mode=ro{'&immutable=1' if frozen else ''}"
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as src, closing(sqlite3.connect(target)) as dst:
        src.backup(dst)


def _check_intact(path: Path) -> None:
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        found = conn.execute("PRAGMA integrity_check").fetchall()
    if found != [("ok",)]:
        raise Refused(f"記録が壊れている: {found[0][0]}")


def _packed(source: Path, work: Path, shrink: Callable[[Path], Any]) -> Optional[tuple[bytes, Any]]:
    """`source` の記録の DB を `work` へ写して `shrink` で絞り、1 つのファイルにした中身と `shrink` の値を返す。記録が無ければ None。"""
    if not (source / record.FILE).is_file():
        return None
    work.mkdir()
    copy = work / record.FILE
    _copy_records(source / record.FILE, copy)
    if not durable.schema_of(copy):  # 起動の途中で落ちた、表の無い DB
        return None
    got = shrink(work)
    with closing(sqlite3.connect(copy)) as conn:
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("VACUUM")
    _check_intact(copy)
    return copy.read_bytes(), got


def _shrink_queue(folder: Path) -> list[str]:
    """直近の 2 周だけを残し、計画にあるリポジトリを返す（始まったばかりの周は計画をまだ持たず、前の周から読む。`plan.last_cycle`）。"""
    found = plan.last_cycle(folder)
    if found is None:
        return []
    plan.forget_cycles(folder, found.turn + 1, kept=2)
    return list(found.data["repos"]) if found.data else []


def _write_rows(path: Path, rows: Iterable[Row]) -> None:
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(f"PRAGMA user_version={FILE_FORMAT}")
        conn.execute(f"CREATE TABLE {TABLE} (record TEXT NOT NULL, repo TEXT NOT NULL, data BLOB NOT NULL, PRIMARY KEY (record, repo))")
        conn.executemany(f"INSERT INTO {TABLE} (record, repo, data) VALUES (?, ?, ?)", rows)  # noqa: S608 表の名前は定数
    _check_intact(path)


def _collect(work: Path, folder: Path, repos: Iterable[Path]) -> tuple[list[Row], list[dict[str, Any]], list[str]]:
    """計画（保存先 `folder`）と、`repos`・計画のリポジトリの記録を `work` の中で絞り、書き出す行・結果に出す項目・警告を返す。"""
    rows: list[Row] = []
    items: list[dict[str, Any]] = []
    warnings: list[str] = []
    targets = [str(repo) for repo in repos]
    plan_decisions.refuse_lost(folder)  # 壊れて退避した計画を、無いものとして書き出さない（#8065）
    queue = _packed(folder, work / QUEUE, _shrink_queue)
    if queue is not None:
        rows.append(Row(QUEUE, "", queue[0]))
        items.append(rows[-1].fields())
        targets += queue[1]
    identity = folder / plan_identity.FILE
    if identity.is_file():
        rows.append(Row(PLAN, "", identity.read_bytes()))
        items.append(rows[-1].fields())
    for at, repo in enumerate(dict.fromkeys(targets)):
        if not Path(repo).is_dir():
            warnings.append(f"計画にある {repo} が無いので、その記録を書き出していない")
            continue
        run = _packed(_place(RUN, repo, folder), work / f"{RUN}-{at}", retention.keep_unfinished)
        if run is not None:
            rows.append(Row(RUN, repo, run[0]))
            items.append({**rows[-1].fields(), "continuing": run[1]})
        verify = _packed(_place(VERIFY, repo, folder), work / f"{VERIFY}-{at}", verify_run.keep_last_turns)
        if verify is not None:
            rows.append(Row(VERIFY, repo, verify[0]))
            items.append(rows[-1].fields())
    return rows, items, warnings


def export(tool: str, out: Path, folder: Path, repos: Iterable[Path]) -> dict[str, Any]:
    """計画（保存先 `folder`）と、`repos`・計画のリポジトリの記録を `out` へ書き出し、結果 JSON を返す。"""
    try:
        with tempfile.TemporaryDirectory(dir=out.parent, prefix=".ndf-export-") as made:
            work = Path(made)
            rows, items, warnings = _collect(work, folder, repos)
            _write_rows(work / "out", rows)
            os.replace(work / "out", out)
    except (Refused, places.PlaceError, OSError, sqlite3.Error) as exc:
        return result.stopped(tool, "precondition", f"記録を書き出せない: {exc}")
    return result.result(tool, result.OK, f"{len(rows)} 件の記録を {out} へ書き出した", metrics={"records": items}, warnings=warnings)


def _read_rows(path: Path) -> list[Row]:
    if not path.is_file():
        raise Refused(f"{path} が無い")
    _check_intact(path)
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        found = conn.execute("PRAGMA user_version").fetchone()[0]
        if found != FILE_FORMAT:
            raise Refused(f"{path} の形の番号 {found} を読めない（読めるのは {FILE_FORMAT}）")
        return [Row(*row) for row in conn.execute(f"SELECT record, repo, data FROM {TABLE} ORDER BY record, repo")]  # noqa: S608 表の名前は定数


def _placed(row: Row, queue: Path) -> bool:
    """`row` と同じ中身が既に置いてあるか。違う記録があれば `Refused`。"""
    if row.record not in (RUN, VERIFY, *_OF_QUEUE):
        raise Refused(f"知らない記録 {row.record} がある")
    if row.record not in _OF_QUEUE and not (Path(row.repo).is_dir() and places.main_dir(Path(row.repo)) == Path(row.repo)):
        raise Refused(f"{row.repo} にリポジトリが無い。同じパスに clone してから打つ")
    target = _place(row.record, row.repo, queue) / _file_name(row.record)
    if row.record == PLAN:
        return target.exists() and target.read_bytes() == row.data
    if not target.exists() and not _wal(target).exists():
        return False
    if _wal(target).exists() or target.read_bytes() != row.data:
        raise Refused(f"{target} に既に記録がある。上書きしない")
    return True


def _put_beside(row: Row, queue: Path) -> Path:
    """`row` の中身を置く所の隣の一時ファイルへ書き、壊れていないことを確かめて返す。"""
    if row.record in _OF_QUEUE:
        folder = queue
    else:
        places.prepare("ndf-run", Path(row.repo))
        folder = _place(row.record, row.repo, queue)
        folder.mkdir(exist_ok=True)
    fd, name = tempfile.mkstemp(dir=folder, prefix=STAGED)
    staged = Path(name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(row.data)
        if row.record != PLAN:
            _check_intact(staged)
    except BaseException:
        staged.unlink()
        raise
    return staged


def import_(tool: str, path: Path, folder: Path) -> dict[str, Any]:
    """`path` の記録を元のパスのリポジトリと計画の保存先 `folder` へ置き、結果 JSON を返す。"""
    staged: list[tuple[Path, str]] = []
    try:
        plan_decisions.refuse_moved_plan(folder)  # 止まっている記録を、読み戻した記録で黙って置き換えない（#8065）
        rows = _read_rows(path)
        missing = [row for row in rows if not _placed(row, folder)]
        for row in missing:
            staged.append((_put_beside(row, folder), _file_name(row.record)))
        for made, name in staged:
            os.replace(made, made.with_name(name))
    except (Refused, places.PlaceError, OSError, sqlite3.Error) as exc:
        return result.stopped(tool, "precondition", f"記録を読み戻せない: {exc}")
    finally:
        for made, _name in staged:
            made.unlink(missing_ok=True)
    return result.result(tool, result.OK, f"{len(rows)} 件の記録を読み戻した", metrics={"records": [row.fields() for row in rows]})
