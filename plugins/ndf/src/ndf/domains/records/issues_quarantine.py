"""退避と完全な削除が共有する記録の読み書き（#5300 の決定 5）。

一覧の保存先のロック・一覧の読み出しと承認・退避の記録・完全な削除の手元の記録・利用者へ届ける報告のファイル・結果の行。
どれもメインディレクトリの追跡しない `.ndf/var/` の下に置く。ディレクトリはリンクをたどらずに開き、退避先は所有者だけが書ける。
"""

from __future__ import annotations

import contextlib
import dataclasses
import fcntl
import hashlib
import json
import os
import shlex
import stat
import uuid
from collections.abc import Iterator, Mapping
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Optional

from ndf.contracts import worker_paths
from ndf.core import durable_locks, places
from ndf.domains.records import issues_ask, issues_decide
from ndf.domains.records.issues_decide import Answer, FileId, QuarantineRow
from ndf.domains.records.issues_migrate import RECORD
from ndf.progress import store

# 表 ndf-files の行
_JOURNAL_ROW, _REPORT_ROW = "issues-purged", "issues-purge-report"


@dataclasses.dataclass
class Listed:
    """保存した一覧と、その今の承認（無ければ None）と、退避の記録の行（行の番号 → 行）。"""

    list_id: str
    data: dict[str, Any]
    approval: Optional[Answer]
    rows: dict[int, QuarantineRow]

    @property
    def machine_id(self) -> str:
        return str(self.data["machine_id"])

    @property
    def operation(self) -> str:
        return str(self.data["operation"])

    def source(self, index: int) -> issues_ask.ListRow:
        """一覧の行。"""
        return issues_ask.listed_rows(self.data)[index]


@contextlib.contextmanager
def list_lock(main: Path, lock_fd: Optional[int] = None) -> Iterator[None]:
    """一覧の保存先のロック（`propose` と同じ 1 つ）。`lock_fd` は呼び出し元が取って引き継いだ記述子で、渡されたら取り直さずに使う。

    引き継いだ記述子は、ロックのファイルと同じファイルで、その記述子で排他のロックを待たずに取れるときだけ使う。違えば何もせずに
    `precondition`。どちらの場合も、放すときは記述子を閉じるだけにする（明示的に外すと、記述子を共有する子のロックまで外れる）。"""
    path = issues_ask.lists_dir(main) / issues_ask.LOCK
    if lock_fd is None:
        with durable_locks.exclusive_lock(path):
            yield
        return
    if not _is_lock(lock_fd, path):
        raise issues_ask.AskError("precondition", f"--lock-fd {lock_fd} が一覧の保存先のロックでないか、ロックを取れない")
    try:
        yield
    finally:
        os.close(lock_fd)


def _is_lock(fd: int, path: Path) -> bool:
    try:
        given, named = os.fstat(fd), os.stat(path, follow_symlinks=False)
        same = (given.st_dev, given.st_ino) == (named.st_dev, named.st_ino)
        return same and durable_locks.try_flock(fd, fcntl.LOCK_EX)  # type: ignore[arg-type]
    except OSError:  # noqa: NDF401 利用者の入力: 開いていない番号はロックの記述子でない
        return False


def list_ids(main: Path) -> list[str]:
    """保存した一覧の識別子（昇順）。"""
    return sorted(p.stem for p in issues_ask.lists_dir(main).glob("*.json") if places.UUID_HEX.fullmatch(p.stem))


def load(st: store.Store, main: Path, list_id: str) -> Listed:
    """一覧と、今の承認と、退避の記録。一覧が無ければ `precondition`。

    承認の SHA-256 は一覧のファイルから求め直すので、質問の後に書き換えた一覧には承認が当たらない。"""
    path = issues_ask.list_path(main, list_id)
    if not path.is_file():
        raise issues_ask.AskError("precondition", f"一覧 {list_id} が無い")
    data, raw = issues_ask.read_listed(path)
    answers = issues_ask.recorded_answers(st, data["machine_id"])
    approval = issues_decide.latest_approval(answers, list_id, hashlib.sha256(raw).hexdigest())
    return Listed(list_id, data, approval, load_record(main, list_id))


# --- 退避先と退避の記録 -------------------------------------------------------------------------------


@contextlib.contextmanager
def _private_subdir(wd: worker_paths.WorkDir, name: str) -> Iterator[worker_paths.WorkDir]:
    """`wd` の直下の `name` を所有者だけの権限で作り（あれば作らない）、リンクをたどらずに開く。"""
    with contextlib.suppress(FileExistsError):  # noqa: NDF402 ファイル: 既にあれば開く側の確かめを通して使う
        os.mkdir(name, 0o700, dir_fd=wd.fd)
    with worker_paths.open_subdir(wd, name) as inner:
        yield inner


@contextlib.contextmanager
def open_record_dir(main: Path, list_id: str, index: Optional[int] = None) -> Iterator[worker_paths.WorkDir]:
    """一覧の退避の記録のディレクトリ（`index` があれば、その行の退避先）を開く。無ければ作る。"""
    folder = issues_ask.quarantine_dir(main, list_id)
    names = [folder.parent.name, folder.name, *([] if index is None else [str(index)])]
    with contextlib.ExitStack() as stack:
        wd = stack.enter_context(worker_paths.open_resolved(folder.parent.parent))
        for name in names:
            wd = stack.enter_context(_private_subdir(wd, name))
        yield wd


def load_record(main: Path, list_id: str) -> dict[int, QuarantineRow]:
    """退避の記録の行。記録が無ければ空。"""
    path = issues_ask.quarantine_dir(main, list_id) / RECORD
    if not os.path.lexists(path):
        return {}
    raw = json.loads(path.read_bytes())
    rows = {}
    for row in raw["rows"]:
        file_id = None if row["file_id"] is None else (int(row["file_id"][0]), int(row["file_id"][1]))
        rows[int(row["index"])] = QuarantineRow(**{**row, "file_id": file_id})
    return rows


def save_record(main: Path, list_id: str, rows: Mapping[int, QuarantineRow]) -> None:
    """退避の記録を `0600` で書き直す（新しいファイルに書いてから置き換える）。"""
    data = {"list_id": list_id, "rows": [dataclasses.asdict(rows[i]) for i in sorted(rows)]}
    with open_record_dir(main, list_id) as wd:
        worker_paths.write_file(wd, RECORD, json.dumps(data, ensure_ascii=False), owner_only=True)


def put_row(main: Path, listed: Listed, row: QuarantineRow) -> QuarantineRow:
    """1 行を差し替えて記録を書く。"""
    listed.rows[row.index] = row
    save_record(main, listed.list_id, listed.rows)
    return row


def file_id(wd: worker_paths.WorkDir, name: str) -> Optional[FileId]:
    """`wd` の直下の `name` が指すファイル（リンクはたどらない）。無ければ None。"""
    try:
        st = os.stat(name, dir_fd=wd.fd, follow_symlinks=False)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無い名前は None を返す
        return None
    return FileId(st.st_dev, st.st_ino, st.st_nlink)


def quarantine_id(main: Path, list_id: str, row: QuarantineRow, name: Optional[str] = None) -> Optional[FileId]:
    """行の退避先の `name`（省けば元のファイルの名前）が指すファイル。退避先が無ければ None（作らない）。"""
    path = issues_ask.quarantine_dir(main, list_id) / str(row.index) / (name or PurePosixPath(row.path).name)
    try:
        st = os.stat(path, follow_symlinks=False)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無い名前は None を返す
        return None
    return FileId(st.st_dev, st.st_ino, st.st_nlink)


def read_digest(wd: worker_paths.WorkDir, name: str) -> Optional[tuple[str, os.stat_result]]:
    """通常のファイルの SHA-256 と、読んだ記述子の stat。リンクや通常のファイルでなければ None。"""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=wd.fd)
    except OSError:  # noqa: NDF401 ファイル: 無い・リンクの名前は中身を読まない
        return None
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            return None
        return hashlib.sha256(f.read()).hexdigest(), st


# --- 完全な削除の手元の記録と、利用者への報告 ----------------------------------------------------------------


def _journal_path(main: Path) -> Path:
    places.prepare(places.VAR, main)
    return places.file_path(_JOURNAL_ROW, main)


def read_journal(main: Path) -> list[dict[str, Any]]:
    """完全な削除の手元の記録の行。書きかけで読めない行は除く。"""
    path = _journal_path(main)
    if not os.path.lexists(path):
        return []
    out = []
    for line in path.read_bytes().split(b"\n"):
        try:
            entry = json.loads(line)
        except ValueError:  # noqa: S112 ファイル: 空の行と、書く途中で止まった行は記録に数えない
            continue
        out.append(entry)
    return out


def append_journal(main: Path, entry: dict[str, Any]) -> None:
    """完全な削除の手元の記録へ 1 行足す（`0600`。書きかけの行があれば改行で区切る）。この記録は消さない。"""
    fd = os.open(_journal_path(main), os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        size = os.fstat(fd).st_size
        lead = "\n" if size and os.pread(fd, 1, size - 1) != b"\n" else ""
        os.write(fd, (lead + json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)


def record_id(list_id: str, index: int) -> str:
    """削除の記録の識別子（一覧の識別子と行の番号の組）。"""
    return f"{list_id}:{index}"


@dataclasses.dataclass(frozen=True)
class _JournalEntry:
    """手元の記録の 1 行の欄。"""

    id: str
    kind: str
    list_id: str
    machine_id: str
    approval_seq: Optional[int]
    root: str
    path: str
    destination: Optional[str]
    sha256: str
    at: str


def journal_entry(listed: Listed, row: QuarantineRow, kind: str) -> dict[str, Any]:
    """手元の記録の 1 行。パスを含むので、手元のこの記録にだけ書く。"""
    entry = _JournalEntry(
        id=record_id(listed.list_id, row.index),
        kind=kind,
        list_id=listed.list_id,
        machine_id=listed.machine_id,
        approval_seq=row.approval_seq,
        root=listed.data["root"],
        path=row.path,
        destination=listed.source(row.index).destination,
        sha256=row.sha256,
        at=datetime.now(UTC).isoformat(),
    )
    return dataclasses.asdict(entry)


def write_purge_report(main: Path, report: Mapping[str, Any]) -> None:
    """背景の処理の結果を、実行ごとの新しいファイルに書く（中身を書き終えてから名前を付ける）。"""
    places.prepare(places.VAR, main)
    path = issues_ask.declared(_REPORT_ROW, main, uuid.uuid4().hex)
    path.parent.mkdir(mode=0o700, exist_ok=True)
    places.publish_new(path, json.dumps(report, ensure_ascii=False).encode("utf-8"))


def category(row: QuarantineRow) -> str:
    """行の状態を結果の `items` の `category` にする。表に無い状態は同じ名前である。"""
    if row.state == issues_decide.PENDING:
        return "skipped"
    if row.state in (issues_decide.VERIFIED, issues_decide.PURGING):
        return "quarantined"
    return row.state


def item(listed: Listed, row: QuarantineRow) -> dict[str, Any]:
    """結果と報告の 1 行。退避先に文書がありうる行には、元のパスへ戻す手順を添える。"""
    out: dict[str, Any] = {"category": category(row), "path": row.path, "root": listed.data["root"], "target": row.quarantine}
    if row.reason is not None:
        out["reason"] = row.reason
    # 文書が退避先に残りうる状態
    if row.state in (issues_decide.VERIFIED, issues_decide.PURGING, issues_decide.PRESERVED, issues_decide.HELD):
        origin = str(Path(listed.data["root"]) / row.path)
        command = shlex.join(["mv", "-n", "--", row.quarantine, origin])
        out["restore"] = f"元のパスに別のファイルが無いことを確かめてから戻す: {command}"
    return out
