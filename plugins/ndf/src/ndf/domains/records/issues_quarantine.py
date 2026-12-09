"""退避と完全な削除が共有する記録の読み書き（#5300 の決定 5）。

一覧の保存先のロック・一覧の読み出しと承認・退避の記録・完全な削除の手元の記録・利用者へ届ける報告のファイル・結果の行。
どれもメインディレクトリの追跡しない `.ndf/var/` の下に置く。ディレクトリはリンクをたどらずに開き、退避先は所有者だけが書ける。
"""

from __future__ import annotations

import contextlib
import dataclasses
import fcntl
import hashlib
import errno
import json
import os
import re
import secrets
import shlex
import stat
import uuid
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Optional

from ndf.contracts import worker_paths
from ndf.core import durable_locks, places
from ndf.domains.records import issues_files, issues_ask, issues_decide
from ndf.domains.records.issues_decide import Answer, FileId, QuarantineRow
from ndf.domains.records.issues_migrate import RECORD
from ndf.progress import store

# 表 ndf-files の行
_JOURNAL_ROW, _REPORT_ROW = "issues-purged", "issues-purge-report"
# 削除用の名前（退避の記録に残す）と、消す直前に移す公開しない名前（記録に残さない）。どちらも行の退避先の直下の 1 つの名前
PURGE_PREFIX, FINAL_PREFIX = ".purge-", ".unlink-"
_PURGE_NAME = re.compile(r"\.purge-[0-9a-f]{16}")
FINAL_NAME = re.compile(r"\.unlink-[0-9a-f]{16}")
# 元へ戻す前に、確かめた文書を移しておく退避先の中の名前（記録に残す）
RESTORE_PREFIX = ".restore-"
RESTORE_NAME = re.compile(r"\.restore-[0-9a-f]{16}")
# 消す直前の名前へ移した後に止まり、削除用の名前にも別のファイルがあって戻せなかった行の理由（文書は消す直前の名前のまま残る）
FINAL_KEPT = "final_name_kept"


def new_purge_name() -> str:
    return PURGE_PREFIX + secrets.token_hex(8)


def new_final_name() -> str:
    return FINAL_PREFIX + secrets.token_hex(8)


def new_restore_name() -> str:
    return RESTORE_PREFIX + secrets.token_hex(8)


@dataclasses.dataclass
class Listed:
    """保存した一覧と、その今の承認（無ければ None）と、退避の記録の行（行の番号 → 行）。"""

    list_id: str
    data: dict[str, Any]
    approval: Optional[Answer]
    rows: dict[int, QuarantineRow]
    sources: list[issues_ask.ListRow]
    sha256: str = ""  # 一覧のファイルの SHA-256（承認を読み直すときに突き合わせる）

    @property
    def machine_id(self) -> str:
        return list_sprint(self.data)

    @property
    def operation(self) -> str:
        return str(self.data["operation"])

    def source(self, index: int) -> issues_ask.ListRow:
        """一覧の行（読み込んだときに一度だけ変換したもの）。"""
        return self.sources[index]


@contextlib.contextmanager
def list_lock(main: Path, lock_fd: Optional[int] = None) -> Iterator[None]:
    """一覧の保存先のロック（`propose` と同じ 1 つ）。`lock_fd` は呼び出し元が取って引き継いだ記述子で、渡されたら取り直さずに使う。

    引き継いだ記述子は、ロックのファイルと同じファイルで、その記述子で排他のロックを待たずに取れるときだけ使う。違えば何もせずに
    `precondition`。どちらの場合も、放すときは記述子を閉じるだけにする（明示的に外すと、記述子を共有する子のロックまで外れる）。"""
    path = issues_ask.lists_dir(main) / issues_ask.LOCK
    if lock_fd is None:
        with durable_locks.exclusive_lock(path), _sync_scope():
            yield
        return
    if not _is_lock(lock_fd, path):
        raise issues_ask.AskError("precondition", f"--lock-fd {lock_fd} が一覧の保存先のロックでないか、ロックを取れない")
    try:
        with _sync_scope():
            yield
    finally:
        os.close(lock_fd)


@contextlib.contextmanager
def _sync_scope() -> Iterator[None]:
    """一覧のロックを持つ間だけ、親のディレクトリを同期した名前を覚える（ロックを放したら忘れる）。

    ロックの外では覚えないので、ほかの実行が名前を消して作り直した後でも、次に使うときに同期し直す。"""
    global _SYNCED  # noqa: PLW0603 ロックを持つ実行の間だけの同期済みの名前
    outer = _SYNCED
    _SYNCED = set()
    try:
        yield
    finally:
        _SYNCED = outer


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


def list_sprint(data: Mapping[str, Any]) -> str:
    """一覧の回答を記録し、完全に削除する契機にするスプリント。"""
    return str(data["machine_id"])


def read_list(main: Path, list_id: str) -> tuple[dict[str, Any], bytes]:
    """一覧のファイルの中身と元のバイト列。回答と退避の記録は読まない。一覧が無ければ `precondition`。"""
    path = issues_ask.list_path(main, list_id)
    if not path.is_file():
        raise issues_ask.AskError("precondition", f"一覧 {list_id} が無い")
    return issues_ask.read_listed(path)


def load(
    st: store.Store,
    main: Path,
    list_id: str,
    *,
    read: Optional[tuple[dict[str, Any], bytes]] = None,
    answers: Optional[list[Answer]] = None,
) -> Listed:
    """一覧と、今の承認と、退避の記録。一覧が無ければ `precondition`。

    承認の SHA-256 は一覧のファイルから求め直すので、質問の後に書き換えた一覧には承認が当たらない。`read` は `read_list` で
    読んだ一覧、`answers` はそのスプリントの回答で、渡せば読み直さない（同じ実行で同じスプリントの回答を何度も照会しない）。"""
    data, raw = read if read is not None else read_list(main, list_id)
    found = answers if answers is not None else issues_ask.recorded_answers(st, data["machine_id"])
    digest = hashlib.sha256(raw).hexdigest()
    approval = issues_decide.latest_approval(found, list_id, digest)
    sources = issues_ask.listed_rows(data)
    return Listed(list_id, data, approval, load_record(main, list_id, sources, str(data["root"])), sources, digest)


# --- 退避先と退避の記録 -------------------------------------------------------------------------------


def _made_private_dir(wd: worker_paths.WorkDir, name: str) -> bool:
    """`wd` の直下に `name` を所有者だけの権限で作る（既にあれば作らない）。作ったら True。"""
    made = False
    with contextlib.suppress(FileExistsError):  # noqa: NDF402 ファイル: 既にあれば開く側の確かめを通して使う
        os.mkdir(name, 0o700, dir_fd=wd.fd)
        made = True
    return made


@contextlib.contextmanager
def _private_subdir(wd: worker_paths.WorkDir, name: str) -> Iterator[worker_paths.WorkDir]:
    """`wd` の直下の `name` を所有者だけの権限で作り（あれば作らない）、リンクをたどらずに開く。

    名前を使う前に、親のディレクトリを fsync して名前を残す（初めての退避の途中で電源が落ちても、記録を置いたディレクトリが
    見つからなくならないように）。ここで作ったときは必ず同期する。前の実行が作った直後に止まり同期していない名前もあるので、
    既にあった名前も同期する。既にあった名前の同期を省くのは、一覧のロックを持つ同じ実行の中で同期済みのときだけ
    （`_sync_scope`。ロックの中ではほかの実行が名前を消して作り直せない）。"""
    made = _made_private_dir(wd, name)
    parent_id = os.fstat(wd.fd)
    key = (parent_id.st_dev, parent_id.st_ino, name)
    if made or _SYNCED is None or key not in _SYNCED:
        sync_dir(wd)
        if _SYNCED is not None:
            _SYNCED.add(key)
    with worker_paths.open_subdir(wd, name) as inner:
        yield inner


# 一覧のロックを持つ実行の中で、親のディレクトリを fsync 済みの名前（親のデバイスと i ノードの番号と、名前）。ロックの外は None
_SYNCED: Optional[set[tuple[int, int, str]]] = None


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


def _read_record(main: Path, list_id: str) -> Optional[bytes]:
    """退避の記録のファイルを、どのディレクトリもリンクをたどらずに開いて読む（作らない）。無ければ None。"""
    folder = issues_ask.quarantine_dir(main, list_id)
    try:
        with contextlib.ExitStack() as stack:
            wd = stack.enter_context(worker_paths.open_resolved(folder.parent.parent))
            for name in (folder.parent.name, folder.name):
                wd = stack.enter_context(worker_paths.open_subdir(wd, name))
            return worker_paths.read_bytes(wd, RECORD, owned=True)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 退避の記録の無い一覧は、まだ何も移していない
        return None
    except (worker_paths.EntryError, OSError) as exc:
        raise issues_ask.AskError("precondition", f"一覧 {list_id} の退避の記録を安全に読めない: {exc}") from None


def _expected_quarantine(main: Path, list_id: str, index: int, source: issues_ask.ListRow) -> str:
    return str(issues_ask.quarantine_dir(main, list_id) / str(index) / PurePosixPath(source.path).name)


def _id_pair(value: Any) -> Optional[tuple[int, int]]:
    return None if value is None else (int(value[0]), int(value[1]))


def _checked_row(main: Path, list_id: str, raw: Mapping[str, Any], sources: list[issues_ask.ListRow], root: str) -> QuarantineRow:
    """退避の記録の 1 行を、承認の対象の一覧の同じ行と突き合わせる。行の番号・パス・SHA-256・退避先・削除用の名前・作業場所の
    どれかが一覧と合わなければ `precondition`（記録を差し替えられても、一覧に無いファイルを消さない。一覧の作業場所だけを
    書き換えられても、退避したときの作業場所と違えば戻さない）。"""
    index = raw["index"]
    if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(sources):
        raise ValueError(f"行の番号 {index!r} が一覧に無い")
    source = sources[index]
    if raw["path"] != source.path or raw["sha256"] != str(source.sha256):
        raise ValueError(f"行 {index} のパスか SHA-256 が一覧と違う")
    if raw["quarantine"] != _expected_quarantine(main, list_id, index, source):
        raise ValueError(f"行 {index} の退避先が一覧の退避先と違う")
    if raw["root"] != root or not issues_files.relative_inside(source.path):
        raise ValueError(f"行 {index} の作業場所かパスが、退避したときの一覧と違う")
    purge_name = raw["purge_name"]
    if purge_name is not None and not (isinstance(purge_name, str) and _PURGE_NAME.fullmatch(purge_name)):
        raise ValueError(f"行 {index} の削除用の名前 {purge_name!r} が、退避先の直下の 1 つの名前でない")
    final_name = raw.get("final_name")
    if final_name is not None and not (isinstance(final_name, str) and FINAL_NAME.fullmatch(final_name)):
        raise ValueError(f"行 {index} の消す直前の名前 {final_name!r} が、退避先の直下の 1 つの名前でない")
    restore_name = raw.get("restore_name")
    if restore_name is not None and not (isinstance(restore_name, str) and RESTORE_NAME.fullmatch(restore_name)):
        raise ValueError(f"行 {index} の戻す前の名前 {restore_name!r} が、退避先の直下の 1 つの名前でない")
    return QuarantineRow(**{**raw, "file_id": _id_pair(raw["file_id"]), "restore_id": _id_pair(raw.get("restore_id"))})


def load_record(main: Path, list_id: str, sources: list[issues_ask.ListRow], root: str) -> dict[int, QuarantineRow]:
    """退避の記録の行。記録が無ければ空。記録が一覧（`sources` と作業場所 `root`）と合わなければ `precondition`。"""
    data = _read_record(main, list_id)
    if data is None:
        return {}
    try:
        raw = json.loads(data)
        if raw["list_id"] != list_id:
            raise ValueError(f"記録の一覧の識別子 {raw['list_id']!r} が違う")
        rows: dict[int, QuarantineRow] = {}
        for entry in raw["rows"]:
            row = _checked_row(main, list_id, entry, sources, root)
            if row.index in rows:
                raise ValueError(f"行 {row.index} が 2 回ある")
            rows[row.index] = row
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        raise issues_ask.AskError("precondition", f"一覧 {list_id} の退避の記録が承認した一覧と合わない: {exc}") from None
    return rows


def record_text(list_id: str, rows: Mapping[int, QuarantineRow]) -> str:
    """退避の記録のファイルの中身。"""
    return json.dumps({"list_id": list_id, "rows": [dataclasses.asdict(rows[i]) for i in sorted(rows)]}, ensure_ascii=False)


def save_record(main: Path, list_id: str, rows: Mapping[int, QuarantineRow]) -> None:
    """退避の記録を `0600` で書き直す（新しいファイルに書いてから置き換える）。

    置き換えた後に、記録のファイルとディレクトリを fsync してから戻る（呼び出し元は、記録が残ったことを前提に文書を移す・
    名前を変える・消すので、障害で再起動しても、移した文書に対応する記録が失われない）。"""
    with open_record_dir(main, list_id) as wd:
        worker_paths.write_file(wd, RECORD, record_text(list_id, rows), owner_only=True)
        fd = os.open(RECORD, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=wd.fd)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        sync_dir(wd)


@contextlib.contextmanager
def readable_dir(wd: worker_paths.WorkDir) -> Iterator[int]:
    """`wd` 自身を読み取りで開き直した記述子（`wd.fd` は `O_PATH` で開いていて、名前の一覧の読み出しに使えない）。"""
    fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=wd.fd)
    try:
        yield fd
    finally:
        os.close(fd)


def sync_dir(wd: worker_paths.WorkDir) -> None:
    """`wd` を fsync して、その中の名前の作成・変更・削除を残す（失敗は `OSError` のまま上げる）。"""
    with readable_dir(wd) as fd:
        os.fsync(fd)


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
        return issues_files.content_sha256(f.read()), st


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
        # 書けなければ例外で止め、呼び出し元は削除へ進まない
        _write_synced(fd, (lead + json.dumps(entry, ensure_ascii=False) + "\n").encode("utf-8"), "完全な削除の手元の記録")
    finally:
        os.close(fd)


def _write_synced(fd: int, data: bytes, what: str) -> None:
    """`data` を書き切ってから fsync する。書けたバイト数が足りなければ残りを足し、1 バイトも書けなければ `OSError`。"""
    rest = memoryview(data)
    while rest:
        wrote = os.write(fd, rest)
        if wrote <= 0:
            raise OSError(errno.EIO, f"{what}を書き切れない")
        rest = rest[wrote:]
    os.fsync(fd)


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


def stored_purge_reports(main: Path) -> list[tuple[Path, dict[str, Any]]]:
    """背景の処理が置いた報告のファイルと中身（置いた順）。保存先が無ければ作らずに空。読めないファイルは消さずに飛ばす。"""
    folder = places.file_path(_REPORT_ROW, main).parent
    if not folder.is_dir():
        return []
    found = []
    for path in folder.glob("*.json"):
        try:  # 並行する別の next・work が届けて消した報告は、更新時刻を読む前に無くなることがある
            found.append((path.stat().st_mtime_ns, path.name, path, json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, ValueError):  # noqa: S112 ファイル: 消えた報告と書き手が壊した報告は飛ばし、ほかの報告を届ける
            continue
    return [(path, report) for _, _, path, report in sorted(found, key=lambda f: f[:2]) if isinstance(report, dict)]


def drop_purge_reports(paths: Sequence[Path]) -> None:
    """結果に載せて届けた報告のファイルを消す（既に無いものは飛ばす）。"""
    for path in paths:
        path.unlink(missing_ok=True)


def report_warnings(report: Mapping[str, Any]) -> list[str]:
    """報告か完全な削除の結果の中身を、結果の `warnings` に載せる文にする（退避先に残した行と、背景の処理が止まったときの理由ともう一度
    実行するコマンド）。消した行は載せない。"""
    out = []
    for row in report["items"] if isinstance(report.get("items"), list) else []:
        if not isinstance(row, dict) or row.get("category") == "purged":  # 消した行は残した行でない
            continue
        why = f"（{row['reason']}）" if "reason" in row else ""
        line = f"完全な削除で消さずに残した文書{why}: 元のパス {row.get('path')}、今ある場所 {row.get('target')}"
        more = [row[key] for key in ("restore", "detail") if key in row]  # `detail` は開閉を読めなかった理由と直し方
        out.append("。".join([line, *more]))
    cause = report.get("cause")
    if report.get("status") == "stopped" and isinstance(cause, dict):
        where = f"がスプリント {report['machine_id']} で" if report.get("machine_id") else "が"
        out.append(
            f"背景で起動した完全な削除{where}止まった（{cause.get('kind')}: {cause.get('detail')}）。続きは次のコマンドで行う: {report.get('retry')}"
        )
    return out


def category(row: QuarantineRow) -> str:
    """行の状態を結果の `items` の `category` にする。表に無い状態は同じ名前である。"""
    if row.state == issues_decide.PENDING:
        return "skipped"
    if row.state in (issues_decide.VERIFIED, issues_decide.PURGING):
        return "quarantined"
    return row.state


def restore_command(root: str, list_id: str, index: int) -> str:
    """退避先の文書を元のパスへ戻すコマンド（`issues restore`）。何度実行しても同じ結果になる。

    `--by` は、利用者が戻すと回答したときに、その人の名前で埋める。"""
    where = f"ndf records --cwd {shlex.quote(root)} issues restore --list {shlex.quote(list_id)} --row {index}"
    return f"{where} --via chat --by <戻すと回答した人の名前>"


def current_place(row: QuarantineRow) -> str:
    """行の文書が今ある場所。消す直前の名前のまま残した行はその名前、ほかは退避先。"""
    if row.reason == FINAL_KEPT and row.final_name is not None:
        return str(Path(row.quarantine).parent / row.final_name)
    return row.quarantine


def unknown_item(path: Path) -> dict[str, Any]:
    """退避の記録のディレクトリで見つけた、NDF が作ったと分からない名前の結果の 1 行（消さずに残した）。"""
    return {"category": issues_decide.PRESERVED, "path": str(path), "target": str(path), "reason": "unknown_entry"}


def item(listed: Listed, row: QuarantineRow, *, moved: bool = False) -> dict[str, Any]:
    """結果と報告の 1 行。退避先に文書がありうる行には、元のパスへ戻す手順を添える。

    `moved` は、記録が「退避前」のまま退避先に文書がある行（移した直後に止まった行）で、退避した行として載せる。"""
    root = listed.data["root"]
    if issues_decide.restoring(row):
        return _restoring_item(listed, row)
    kind = "quarantined" if moved and row.state == issues_decide.PENDING else category(row)
    out: dict[str, Any] = {"category": kind, "path": row.path, "root": root, "target": current_place(row)}
    if row.reason is not None:
        out["reason"] = row.reason
    # 文書が退避先に残りうる状態
    if moved or row.state in (issues_decide.VERIFIED, issues_decide.PURGING, issues_decide.PRESERVED, issues_decide.HELD):
        out["restore"] = (
            f"利用者が元のパスへ戻すと回答したら、作業場所 {root} が無ければ（worktree を片付けた後なら）先に作り直してから、"
            "次のコマンドで戻す。元のパスに別のファイルがあれば何もせずに止まり、退避先の文書は残る: "
            f"{restore_command(root, listed.list_id, row.index)}"
        )
    return out


def _restoring_item(listed: Listed, row: QuarantineRow) -> dict[str, Any]:
    """戻す途中で止まった行の結果。文書は退避先のディレクトリ（退避した名前か戻す途中の名前）か元のパスにある。"""
    root = listed.data["root"]
    return {
        "category": "restoring",
        "path": row.path,
        "root": root,
        "target": str(Path(row.quarantine).parent),
        "reason": "restore_unfinished",
        "restore": (
            f"元のパスへ戻す途中で止まった。文書は退避先のディレクトリ {Path(row.quarantine).parent} か元のパス {row.path} にある。"
            "退避も削除もせず残しているので、作業場所が無ければ作り直してから、戻すと回答した人の名前で次のコマンドを実行すると"
            f"続きから戻す: {restore_command(root, listed.list_id, row.index)}"
        ),
    }
