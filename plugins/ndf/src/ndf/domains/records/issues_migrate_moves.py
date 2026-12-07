"""`ndf records issues migrate` の worktree のファイルの操作（#5300 の決定 3）。

`issues/` と Issue のディレクトリをリンクをたどらずに開き、上書きしない名前の変更（`RENAME_NOREPLACE`）で追跡しているファイルを
移す・戻す。移行が作る Issue のディレクトリは一時の名前で作って記録してから本来の名前へ移す（`make_issue_dirs`）。
"""

from __future__ import annotations

import contextlib
import ctypes
import dataclasses
import errno
import os
import posixpath
import secrets
import stat
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Optional

from ndf.contracts import worker_paths
from ndf.core import issue_docs
from ndf.domains.records.issues_decide import MigrateRecord, Move
from ndf.domains.records.issues_migrate_record import STAGING_PREFIX, MigrateError, make_dir, save_migrate_record

NOREPLACE_UNSUPPORTED = "noreplace_unsupported"


class NoReplaceUnsupported(OSError):
    """OS かファイルシステムが、上書きしない名前の変更（`RENAME_NOREPLACE`）を使えない。元は動いていない。"""


def _renameat2(src_fd: int, src: str, dst_fd: int, dst: str) -> int:
    """`renameat2(RENAME_NOREPLACE)` を 1 回打ち、成功なら 0、失敗なら errno を返す。`renameat2` を持たない環境（macOS など）は `ENOSYS`。"""
    fn = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    if fn is None:
        return errno.ENOSYS
    return 0 if fn(src_fd, os.fsencode(src), dst_fd, os.fsencode(dst), 0x1) == 0 else ctypes.get_errno()  # 0x1 は RENAME_NOREPLACE


def rename_noreplace(src: worker_paths.WorkDir, name: str, dst: worker_paths.WorkDir, new: str) -> None:
    """`src` の `name` を `dst` の `new` へ移す。移し先があれば `FileExistsError`、上書きしない名前の変更を使えなければ `NoReplaceUnsupported`。

    使えない環境でも `link` と `unlink` に切り替えない（`link` の後に元のパスへ保存し直された新しいファイルを `unlink` が消すため）。
    別のファイルシステムでも、コピーに切り替えずに `OSError`（`EXDEV`）で返す。どの失敗でも元は動いていない。
    """
    code = _renameat2(src.fd, name, dst.fd, new)
    if code == 0:
        return
    if code == errno.EEXIST:
        raise FileExistsError(code, os.strerror(code), new)
    if code in (errno.ENOSYS, errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP):
        raise NoReplaceUnsupported(code, os.strerror(code), name)
    raise OSError(code, os.strerror(code), name)


@contextlib.contextmanager
def issues_dir(root: Path) -> Iterator[worker_paths.WorkDir]:
    """作業場所の `issues/` を、リンクをたどらずに開く。リンク・ほかの利用者が書き込める場所は `MigrateError`（`precondition`）。"""
    with contextlib.ExitStack() as stack:
        try:
            top = stack.enter_context(worker_paths.open_resolved(root))
            issues = stack.enter_context(worker_paths.open_existing_subdir(top, issue_docs.folder()))
            worker_paths.check_unshared(issues)
        except (worker_paths.EntryUnsafe, FileNotFoundError) as exc:
            raise MigrateError("precondition", f"{issue_docs.folder()} を安全に開けない: {exc}") from None
        yield issues


def drop_file(name: str, *, dir_fd: Optional[int] = None) -> None:
    """ファイルを消す。無ければ何もしない（後始末で、消す前に消えていてよい）。"""
    try:
        os.unlink(name, dir_fd=dir_fd)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 消す対象が既に無ければ目的は済んでいる
        return


def noreplace_usable(root: Path, moves: Sequence[Move]) -> bool:
    """`issues/` の中で、一時のファイルを上書きしない名前の変更で移せるか。移せなければ、ブランチを進める前に分かる。

    既にある移し先の Issue のディレクトリを安全に開けるかも、ここで確かめる（開けなければ `MigrateError`。ブランチを進めない）。"""
    with issues_dir(root) as issues:
        for name in by_folder([m for m in moves if m.worktree]):
            with contextlib.ExitStack() as stack:  # 確かめたディレクトリから閉じる（記述子を移す件数に比例して持たない）
                open_issue_dir(issues, stack, name, create=False)
        a, b = (f".probe-{secrets.token_hex(4)}-{n}" for n in "ab")
        os.close(os.open(a, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=issues.fd))
        usable = True
        try:
            rename_noreplace(issues, a, issues, b)
        except NoReplaceUnsupported:
            usable = False
        finally:
            drop_file(a, dir_fd=issues.fd)
            drop_file(b, dir_fd=issues.fd)
    return usable


def stat_entry(wd: worker_paths.WorkDir, name: str) -> Optional[os.stat_result]:
    try:
        return os.stat(name, dir_fd=wd.fd, follow_symlinks=False)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無い名前は無いものとして扱う
        return None


def file_key(st: Optional[os.stat_result]) -> Optional[tuple[int, int]]:
    return (st.st_dev, st.st_ino) if st is not None else None


def folder_of(path: str) -> str:
    """`issues/<番号の並び>/<名前>` の Issue のディレクトリの名前。"""
    return posixpath.basename(posixpath.dirname(path))


def by_folder(moves: Sequence[Move]) -> dict[str, list[Move]]:
    """組を移し先の Issue のディレクトリの名前ごとにまとめる（最初に現れた順）。ディレクトリを 1 つずつ開いて閉じるため。"""
    grouped: dict[str, list[Move]] = {}
    for m in moves:
        grouped.setdefault(folder_of(m.target), []).append(m)
    return grouped


def open_issue_dir(issues: worker_paths.WorkDir, stack: contextlib.ExitStack, name: str, *, create: bool) -> Optional[worker_paths.WorkDir]:
    """`issues/` の直下の Issue のディレクトリを開く（`create` なら無ければ作る。作らないときに無ければ None）。安全に開けなければ `MigrateError`。

    呼んだ利用者の持ち物であること（`open_subdir`）に加え、中の名前をほかの利用者が作る・差し替えることができないことも確かめる
    （グループに書き込みを許したディレクトリで、移した・戻すファイルを別の利用者のファイルと取り替えられないため）。作るときは
    グループとほかの利用者に書き込みを許さないモード（0o755）で作る（umask 002 の共有グループの環境でも、自分で作ったディレクトリを
    この確かめで拒まないため）。"""
    try:
        if create:
            make_dir(issues, name, 0o755)
        folder = stack.enter_context(worker_paths.open_subdir(issues, name))
        worker_paths.check_unshared(folder)
    except FileNotFoundError:
        if create:
            raise
        return None
    except worker_paths.EntryUnsafe as exc:
        raise MigrateError("precondition", f"{issue_docs.folder()}/{name} を安全に開けない: {exc}") from None
    return folder


def prepare_moves(root: Path, record: MigrateRecord, moves: Sequence[Move]) -> MigrateRecord:
    """worktreeで移す前に、移す元のファイルの i ノードを記録し、無い Issue のディレクトリを作って記録に書く。

    元が今あるファイルは今の i ノードで書き直す（前の実行の後に利用者がエディタで保存し直していても、移すファイルを戻せる）。
    元が無い組（移し済み・利用者が消した）は前の記録の値を残す。前の実行が作る途中で止まった一時のディレクトリは先に片付ける
    （`settle_staging`）。移す元の i ノードと、これから作る一時の名前は 1 回の保存で書く。"""
    inodes = dict(record.inodes)
    with issues_dir(root) as issues:
        record = settle_staging(issues, record)
        for m in moves:
            st = stat_entry(issues, posixpath.basename(m.source))
            if st is not None and stat.S_ISREG(st.st_mode):
                inodes[m.source] = (st.st_dev, st.st_ino)
        names = [n for n in by_folder(moves) if stat_entry(issues, n) is None]
        staging = {n: f"{STAGING_PREFIX}{secrets.token_hex(8)}" for n in names}
        record = dataclasses.replace(record, inodes=inodes, staging=staging)
        save_migrate_record(root, record)
        return make_issue_dirs(root, issues, record)


def make_issue_dirs(root: Path, issues: worker_paths.WorkDir, record: MigrateRecord) -> MigrateRecord:
    """記録の `staging`（本来の名前 → 一時の名前。作る前に記録に書いてある）の Issue のディレクトリを作り、作れたものを
    （デバイス, i ノード）と一緒に `created` に書いた記録を返す。返す記録の `staging` は空で、呼ぶ側の次の保存で消える。

    名前で作ってから名前で調べると、間に利用者が置いたディレクトリを作ったものと取り違える。そこで、一時の名前で作り（グループと
    ほかの利用者に書き込みを許さない 0o755）、その（デバイス, i ノード）を記録に書いてから、上書きしない名前の変更で本来の名前へ移す。
    本来の名前が間に現れていれば、一時のディレクトリを消して記録から外す（利用者のものを作ったものとしない）。どこで止まっても、
    次の実行（続き・戻し）は `settle_staging` で一時のディレクトリと記録をそろえる。"""
    if not record.staging:
        return record
    made: dict[str, tuple[int, int]] = {}
    for name, temp in record.staging.items():
        os.mkdir(temp, 0o755, dir_fd=issues.fd)
        key = file_key(stat_entry(issues, temp))
        if key is not None:
            made[name] = key
    record = dataclasses.replace(record, created={**record.created, **made})
    save_migrate_record(root, record)
    for name, temp in record.staging.items():
        try:
            rename_noreplace(issues, temp, issues, name)
        except FileExistsError:
            # 間に現れた本来の名前は利用者のもの。作ったものとして記録せず、作った一時のディレクトリを消す
            remove_created_dir(issues, temp, made.pop(name, None))
    return dataclasses.replace(record, created={**{k: v for k, v in record.created.items() if k not in record.staging}, **made}, staging={})


def settle_staging(issues: worker_paths.WorkDir, record: MigrateRecord) -> MigrateRecord:
    """前の実行が Issue のディレクトリを作る途中で止まったときの、一時のディレクトリと記録をそろえた記録を返す（保存は呼ぶ側）。

    一時の名前に残ったディレクトリは、記録した（デバイス, i ノード）と同じときだけ消す（作ったと確かめられないものは残す）。
    `created` の項目は、本来の名前が今もその（デバイス, i ノード）のときだけ残す。一時のディレクトリを消した後や、本来の名前へ移す前に
    止まっていても、消えた i ノードの番号が利用者の新しいディレクトリに再び付いたときに、作ったものと取り違えないためである。"""
    if not record.staging:
        return record
    created = dict(record.created)
    for name, temp in record.staging.items():
        remove_created_dir(issues, temp, created.get(name))
        if file_key(stat_entry(issues, name)) != created.get(name):
            created.pop(name, None)
    return dataclasses.replace(record, created=created, staging={})


def move_files(root: Path, record: MigrateRecord, moves: Sequence[Move]) -> list[tuple[Move, str]]:
    """worktreeで `moves` のファイルを上書きしない名前の変更で移し、移せなかった（組, 理由）を返す。

    元が無く先に記録の i ノードのファイルがある組は移し済み、どちらも無い組は利用者が消したファイルなので飛ばす。先が塞がっている組
    （利用者のファイル）は `conflict`、元がシンボリックリンクなどの通常でないファイルなら `symlink` で残す。上書きしない名前の変更を
    使えなければ `NoReplaceUnsupported`、別のファイルシステムなら `OSError`（`EXDEV`）で返す（それまでに移した分は動いたまま）。
    """
    left: list[tuple[Move, str]] = []
    with issues_dir(root) as issues:
        for name, group in by_folder(moves).items():
            with contextlib.ExitStack() as stack:  # 移し終えたディレクトリから閉じる
                folder = open_issue_dir(issues, stack, name, create=True)
                assert folder is not None
                left += [(m, reason) for m in group if (reason := _move_one(issues, folder, m, record.inodes.get(m.source))) is not None]
    return left


def _move_one(issues: worker_paths.WorkDir, folder: worker_paths.WorkDir, m: Move, mine: Optional[tuple[int, int]]) -> Optional[str]:
    """`m` の 1 組を移す。移せなかった理由（`conflict`・`symlink`）か、移した・移すものが無ければ None。"""
    name, new = posixpath.basename(m.source), posixpath.basename(m.target)
    src, dst = stat_entry(issues, name), stat_entry(folder, new)
    if src is None:
        return None if dst is None or file_key(dst) == mine else "conflict"
    if not stat.S_ISREG(src.st_mode):
        return "symlink" if stat.S_ISLNK(src.st_mode) else "conflict"
    if dst is not None:
        return "conflict"
    try:
        rename_noreplace(issues, name, folder, new)
    except FileExistsError:  # noqa: NDF401 ファイル: 確かめた後に移し先が現れたら、移さずに衝突として呼ぶ側へ返す
        return "conflict"
    return None


def _moved_back_state(issues: worker_paths.WorkDir, folder: Optional[worker_paths.WorkDir], m: Move, mine: tuple[int, int]) -> str:
    """戻すときの 1 組の状態。`move`（戻す）・`stuck`（両方にある）・`skip`（移していない・利用者の別のファイル・戻し済み）。"""
    dst = stat_entry(folder, posixpath.basename(m.target)) if folder is not None else None
    if file_key(dst) != mine:
        return "skip"
    return "stuck" if stat_entry(issues, posixpath.basename(m.source)) is not None else "move"


def move_back(root: Path, record: MigrateRecord) -> list[str]:
    """移した組のファイルを旧いパスへ戻し、この移行が作った空のディレクトリを消して、戻せない組の旧いパスを返す。

    作る途中で止まって残った一時のディレクトリ（`staging`）も、作ったと確かめられれば消す。worktreeで移す前に戻す（i ノードも作ったディレクトリも
    一時の名前も記録に無い）なら、`issues/` を開かない（無くても戻せる）。"""
    if not record.inodes and not record.created and not record.staging:
        return []
    with issues_dir(root) as issues:
        stuck: list[str] = []
        for name, group in by_folder([m for m in record.moves if m.source in record.inodes]).items():
            with contextlib.ExitStack() as stack:  # 戻し終えたディレクトリから閉じる
                folder = open_issue_dir(issues, stack, name, create=False)
                stuck += [m.source for m in group if not _move_back_one(issues, folder, m, record.inodes[m.source])]
        for name, made in settle_staging(issues, record).created.items():
            remove_created_dir(issues, name, made)
    return stuck


def _move_back_one(issues: worker_paths.WorkDir, folder: Optional[worker_paths.WorkDir], m: Move, mine: tuple[int, int]) -> bool:
    """移した 1 組を旧いパスへ戻す。戻せない（両方にある）なら False、戻した・戻すものが無ければ True。"""
    state = _moved_back_state(issues, folder, m, mine)
    if state != "move" or folder is None:
        return state != "stuck"
    try:
        rename_noreplace(folder, posixpath.basename(m.target), issues, posixpath.basename(m.source))
    except FileExistsError:  # noqa: NDF401 ファイル: 確かめた後に旧いパスへファイルが現れたら、戻せない組として呼ぶ側へ返す
        return False
    return True


def stuck_sources(root: Path, record: MigrateRecord) -> set[str]:
    """戻すときに旧いパスと新しいパスの両方にファイルがあって戻せない組の旧いパス。何も変えない。

    worktreeで移す前に戻す（i ノードの記録が無い）なら `issues/` を開かない。"""
    if not record.inodes:
        return set()
    stuck: set[str] = set()
    with issues_dir(root) as issues:
        for name, group in by_folder([m for m in record.moves if m.source in record.inodes]).items():
            with contextlib.ExitStack() as stack:  # 確かめたディレクトリから閉じる
                folder = open_issue_dir(issues, stack, name, create=False)
                stuck |= {m.source for m in group if _moved_back_state(issues, folder, m, record.inodes[m.source]) == "stuck"}
    return stuck


def remove_created_dir(issues: worker_paths.WorkDir, name: str, made: Optional[tuple[int, int]]) -> None:
    """この移行が作った `issues/` の直下の空のディレクトリ `name` を消す。今の（デバイス, i ノード）が記録の `made` と違う
    （作った後に利用者が置き換えた・作ったと確かめられない）か、空でなければ残す。

    消すのは `rmdir` だけで、名前を変えて退避しない。`rmdir` は空のディレクトリしか消さないので、利用者がファイルを足した
    ディレクトリは中身ごと残り、移されもしない。上書きしない名前の変更を使えなくなった戻しでも、作った空のディレクトリを片付けられる。"""
    if made is None or file_key(stat_entry(issues, name)) != made:
        return
    try:
        os.rmdir(name, dir_fd=issues.fd)
    except OSError as exc:
        if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST, errno.ENOENT, errno.ENOTDIR):
            raise
