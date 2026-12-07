"""`ndf records issues migrate` の移行の記録（#5300 の決定 3。詳細設計の issues_cmd の migrate）。

作業場所の追跡しない `.ndf/tmp/issues-migrate/` に、移行の進み具合の記録とロックを置く。保存先は根から 1 要素ずつリンクを
たどらずに開き、読んだ記録はこの作業場所の移行の記録として成り立つかを確かめてから使う。
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import re
from collections.abc import Iterator, Mapping
from pathlib import Path, PurePosixPath
from typing import Any, Optional

from filelock import FileLock, Timeout

from ndf.adapters.git import FULL_SHA
from ndf.contracts import worker_paths
from ndf.core import issue_docs, places
from ndf.domains.records import issues_files, issues_decide
from ndf.domains.records.issues_decide import MigrateRecord, Move, UntrackedMove
from ndf.domains.records.issues_scan import ScanError


class MigrateError(ScanError):
    """移行を続けられない。`kind` は結果の停止理由（何も変えずに止まるときは `precondition`）。"""


MIGRATE_DIR = "issues-migrate"
RECORD = "record.json"
LOCK = "migrate.lock"
STAGING_PREFIX = ".ndf-migrate-dir-"
STAGING_NAME = re.compile(re.escape(STAGING_PREFIX) + r"[0-9a-f]{16}")
STAGES = frozenset({issues_decide.BUILT, issues_decide.BRANCHED, issues_decide.INDEXED, issues_decide.ROLLING_BACK, issues_decide.DONE})


def make_dir(wd: worker_paths.WorkDir, name: str, mode: int) -> None:
    """`wd` の直下に `name` のディレクトリを `mode` で作る。既にあれば何もしない（開く側が確かめる）。"""
    with contextlib.suppress(FileExistsError):  # noqa: NDF402 ファイル: 既にあれば開く側の確かめを通して使う
        os.mkdir(name, mode, dir_fd=wd.fd)


def open_migrate_dir(stack: contextlib.ExitStack, root: Path, *, create: bool) -> Optional[worker_paths.WorkDir]:
    """作業場所の `.ndf/tmp/issues-migrate` を、根から 1 要素ずつリンクをたどらずに開く（`create` なら無い要素を作る。作らないときに無ければ None）。

    `issues/` と同じく、リンク・呼んだ利用者の持ち物でないディレクトリ・ほかの利用者が差し替えられる場所は `MigrateError`（`precondition`）。
    ほかの利用者が用意した記録とロックを、呼んだ利用者の権限で使わないためである。無い要素を作るときは、グループとほかの利用者に
    書き込みを許さないモードで作る（途中は 0o755、記録の保存先は 0o700）。umask 002 の共有グループの環境でも、自分で作った保存先を
    この確かめで拒まないためである。"""
    names = (*PurePosixPath(places.relpath("ndf-tmp")).parts, MIGRATE_DIR)
    try:
        wd = stack.enter_context(worker_paths.open_resolved(root))
        for i, name in enumerate(names):
            if create:
                make_dir(wd, name, 0o700 if i == len(names) - 1 else 0o755)
            wd = stack.enter_context(worker_paths.open_subdir(wd, name))
        worker_paths.check_unshared(wd)
    except FileNotFoundError:
        if create:
            raise
        return None
    except worker_paths.EntryError as exc:
        raise MigrateError("precondition", f"移行の記録の保存先 {root / PurePosixPath(*names)} を安全に開けない: {exc}") from None
    return wd


def _or(raw: Mapping[str, Any], key: str, missing: Any) -> Any:
    """記録の欄の値。前のバージョンの NDF の記録に無い欄は `missing`。"""
    return raw[key] if key in raw else missing


def _untracked_from(u: Mapping[str, Any]) -> UntrackedMove:
    """記録の追跡していない文書の 1 組。行の番号だけは整数で、ほかの値は文字列か None。"""
    fields = {k: (None if v is None else (int(v) if k == "row" else str(v))) for k, v in u.items()}
    return UntrackedMove(**fields)


def record_from(raw: Any) -> MigrateRecord:
    """保存した記録を読む。参照の書き換え（Task 9）より前のバージョンの NDF が書いた記録も読む。

    前のバージョンの NDF の記録には、名前の変更だけのコミット（`renamed`）・書き換えたファイル・設定・追跡していない文書・用語集の参照・
    相対リンク・履歴の欄が無い。前のバージョンの NDF のコミット（`commit`）は名前の変更だけのコミットなので `renamed` をそれと同じにし、
    ほかの欄は空として読む（版上げの前に止まった移行を、版上げの後に続けられる）。"""
    moves = tuple(Move(str(m["source"]), str(m["target"]), bool(m["index"]), bool(m["worktree"])) for m in raw["moves"])
    return MigrateRecord(
        str(raw["head"]),
        str(raw["commit"]),
        str(raw["stage"]),
        moves,
        {str(k): str(v) for k, v in raw["unmovable"].items()},
        root=str(raw["root"]),
        ref=str(raw["ref"]),
        inodes={str(k): (int(v[0]), int(v[1])) for k, v in raw["inodes"].items()},
        created={str(k): (int(v[0]), int(v[1])) for k, v in raw["created"].items()},
        staging={str(k): str(v) for k, v in raw["staging"].items()},
        indexed=tuple(str(c) for c in raw["indexed"]),
        renamed=str(_or(raw, "renamed", raw["commit"])),
        rewritten={str(k): (str(v[0]), str(v[1]), str(v[2])) for k, v in _or(raw, "rewritten", {}).items()},
        settings=bool(_or(raw, "settings", False)),
        untracked=tuple(_untracked_from(u) for u in _or(raw, "untracked", [])),
        extra=tuple((str(a), str(b), str(c)) for a, b, c in _or(raw, "extra", [])),
        linked=tuple((str(a), str(b)) for a, b in _or(raw, "linked", [])),
        history=tuple((str(a), str(b), str(c)) for a, b, c in _or(raw, "history", [])),
        legacy=bool(_or(raw, "legacy", "renamed" not in raw)),
        carried=tuple(_untracked_from(u) for u in _or(raw, "carried", [])),
    )


def record_fault(record: MigrateRecord, root: Path) -> Optional[str]:
    """記録が、この作業場所の移行の記録として成り立たない理由。成り立てば None。"""
    if record.root != str(root):
        return f"別の作業場所（{record.root}）の記録である"
    if record.stage not in STAGES or not all(FULL_SHA.match(c) for c in (record.head, record.commit, record.renamed)):
        return "段階かコミットの値が正しくない"
    if not all(issues_files.relative_inside(p) for p in record.rewritten):
        return "書き換えたファイルのパスが作業場所の中の相対パスでない"
    sources = {m.source for m in record.moves}
    moved = [
        *((m.source, m.target) for m in record.moves),
        *((u.source, u.target) for u in (*record.untracked, *record.carried)),
        *record.linked,
    ]
    moved += [(a, b) for a, b, _ in (*record.extra, *record.history)]
    if any(issue_docs.migrated_path(a) != b or b is None for a, b in moved):
        return "移し先が旧いパスに対応する Issue のディレクトリのパスでない"
    if not (set(record.inodes) <= sources and set(record.indexed) <= sources):
        return "移す組に無いパスがある"
    if any(not issue_docs.issue_dir_numbers(name) for name in record.created):
        return "作ったディレクトリの名前が Issue のディレクトリの名前でない"
    if any(not issue_docs.issue_dir_numbers(k) or not STAGING_NAME.fullmatch(v) for k, v in record.staging.items()):
        return "一時のディレクトリの名前が移行の作る形でない"
    return None


def load_migrate_record(root: Path) -> Optional[MigrateRecord]:
    """記録を読み、この作業場所の記録として確かめる。読めない・成り立たなければ `MigrateError`（`precondition`）。"""
    with contextlib.ExitStack() as stack:
        wd = open_migrate_dir(stack, root, create=False)
        if wd is None:
            return None
        where = wd.path / RECORD
        try:
            data = worker_paths.read_bytes(wd, RECORD, owned=True)
            if data is None:
                return None
            record = record_from(json.loads(data))
        except (worker_paths.EntryError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
            raise MigrateError("precondition", f"移行の記録 {where} を読めない。確かめて消してからもう一度実行する: {exc}") from None
    fault = record_fault(record, root)
    if fault is not None:
        raise MigrateError("precondition", f"移行の記録 {where} を使えない（{fault}）。確かめて消してからもう一度実行する")
    return record


def save_migrate_record(root: Path, record: MigrateRecord) -> None:
    with contextlib.ExitStack() as stack:
        wd = open_migrate_dir(stack, root, create=True)
        assert wd is not None
        worker_paths.write_file(wd, RECORD, json.dumps(dataclasses.asdict(record), ensure_ascii=False), private=True)


PARKED = "parked.json"
# 退避先のディレクトリ（移行の記録の保存先の下。移行だけが使い、ほかの利用者が名前を作る・差し替えることはできない）
PARK_DIR = "park"
# 退避するファイル 1 つ（退避先の名前, 元のディレクトリ, 元の名前）。元のディレクトリは `issues/` なら空、Issue のディレクトリならその名前
Parked = tuple[str, str, str]
PARK_NAME = re.compile(r"\.ndf-migrate-park-[0-9a-f]{16}")


@contextlib.contextmanager
def open_park_dir(root: Path, *, create: bool) -> Iterator[Optional[worker_paths.WorkDir]]:
    """退避先のディレクトリを、移行の記録の保存先（`open_migrate_dir`）の下に開く（`create` なら無ければ 0o700 で作る。作らないときに
    無ければ None）。

    退避先を `issues/` の外の移行だけが使う場所に置くのは、退避したファイルを元の名前へ戻すまで、退避先の名前にあるファイルが
    元の名前から移したファイルだと言えるようにするためである。`issues/` の中に置くと、名前を変えた直後に別のプロセスが退避先を
    差し替えられ、そのファイルを移行で退避した文書として扱いうる。"""
    with contextlib.ExitStack() as stack:
        base = open_migrate_dir(stack, root, create=create)
        park: Optional[worker_paths.WorkDir] = None
        if base is not None:
            try:
                if create:
                    make_dir(base, PARK_DIR, 0o700)
                park = stack.enter_context(worker_paths.open_subdir(base, PARK_DIR))
                worker_paths.check_unshared(park)
            except FileNotFoundError:
                if create:
                    raise
                park = None
            except worker_paths.EntryError as exc:
                raise MigrateError("precondition", f"退避先 {base.path / PARK_DIR} を安全に開けない: {exc}") from None
        yield park


def load_parked(root: Path) -> list[Parked]:
    """退避の記録（退避する前に書き、元へ戻すか移し終えたら消す）。無ければ空。読めなければ `MigrateError`。"""
    with contextlib.ExitStack() as stack:
        wd = open_migrate_dir(stack, root, create=False)
        if wd is None:
            return []
        try:
            data = worker_paths.read_bytes(wd, PARKED, owned=True)
            rows = json.loads(data) if data is not None else []
            got: list[Parked] = [(str(a), str(b), str(c)) for a, b, c in rows]
        except (worker_paths.EntryError, ValueError, TypeError) as exc:
            raise MigrateError(
                "precondition", f"退避の記録 {wd.path / PARKED} を読めない。確かめて消してからもう一度実行する: {exc}"
            ) from None
        bad = [r for r in got if not _parked_holds(r)]
        if bad:
            raise MigrateError(
                "precondition", f"退避の記録 {wd.path / PARKED} に移行の書く形でない行がある。確かめて消してからもう一度実行する: {bad}"
            )
        return got


def _parked_holds(row: Parked) -> bool:
    """退避の記録の行が移行の書く形か。退避先の名前は移行が付ける乱数の名前、元のパスは移行の対象と同じパスの規則に合うもの
    （`origin_holds`）。"""
    temp, origin_dir, name = row
    return bool(PARK_NAME.fullmatch(temp)) and origin_holds(origin_dir, name)


def origin_holds(origin_dir: str, name: str) -> bool:
    """退避したファイルの元のパスが、移行が動かすパスか。`issues/` の直下（`origin_dir` が空）なら旧い形の文書のパス、Issue の
    ディレクトリの中なら、旧い形の文書の移し先（`issue_docs.migrated_path` が返すパス）。名前が空・区切りを含む・`.`・`..` は拒む。

    移し先の名前は旧い形の名前の残りなので `.` で始まることがある（`issues/issue-123-.draft.md` の移し先は `issues/123/.draft.md`）。
    `.` で始まる名前を一律に拒むと、そうした文書を旧いパスへ戻すときに書いた記録を次の実行で読めず、文書が退避先に残る。"""
    if not name or "/" in name or name in (".", ".."):
        return False
    if not origin_dir:
        return issue_docs.legacy_parts(f"{issue_docs.folder()}/{name}") is not None
    numbers = issue_docs.issue_dir_numbers(origin_dir)
    try:
        legacy = issue_docs.legacy_doc_path(numbers, name)
    except ValueError:  # noqa: NDF401 ファイル: 番号の無いディレクトリの名前は移行の書く形でないとして拒む
        return False
    return issue_docs.migrated_path(legacy) == f"{issue_docs.folder()}/{origin_dir}/{name}"


def save_parked(root: Path, rows: list[Parked]) -> None:
    """退避の記録を書く（空なら消す）。"""
    with contextlib.ExitStack() as stack:
        wd = open_migrate_dir(stack, root, create=True)
        assert wd is not None
        if rows:
            worker_paths.write_file(wd, PARKED, json.dumps(rows), private=True)
        else:
            worker_paths.remove_file(wd, PARKED)


@contextlib.contextmanager
def migrate_lock(root: Path) -> Iterator[None]:
    """作業場所の移行を 1 つずつにする。ほかの migrate が持っていれば `MigrateError`（`store_in_use`）。

    ロックのファイルは、`open_migrate_dir` で、ほかの利用者が名前を作る・差し替えることのできない保存先だと確かめた後に、そのパスで開く。"""
    with contextlib.ExitStack() as stack:
        wd = open_migrate_dir(stack, root, create=True)
        assert wd is not None
        try:
            stack.enter_context(FileLock(str(wd.path / LOCK), timeout=0, mode=0o600))
        except Timeout:
            raise MigrateError("store_in_use", "ほかの migrate が同じ作業場所を移している。終わってからもう一度実行する") from None
        yield
