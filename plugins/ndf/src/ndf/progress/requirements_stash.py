"""要求仕様書の移送（`ndf.progress.requirements_stage`）が使う退避先の部品（`requirements_stage` から分けた）。

退避先のディレクトリを開くこと、元の名前を外す途中（`.unlinking`）の片付け、退避ファイルを元の名前へ上書きせずに戻すこと、
上書きしない名前の変更（Linux の `renameat2`、macOS の `renameatx_np`）とその試験を持つ。今の形の移送（`requirements_stage`）と、
移行の前のバージョンが残した退避先の引き継ぎ（`requirements_stage_legacy`）が同じ処理を使う（PR 5371 の r3-3）。
"""

from __future__ import annotations

import contextlib
import ctypes
import errno
import functools
import hashlib
import os
import re
import sys
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import NoReturn, Optional, Protocol

from ndf.contracts import worker_paths

UNLINKING = ".unlinking"  # 元の名前を外すときに一度移す名前の接尾辞（退避先と同じディレクトリ）


class MoveStopped(Exception):
    """移さずに止まった（`precondition`）。`kept` は利用者が見る場所（退避先に残したファイルなど）。"""

    def __init__(self, path: str, reason: str, kept: Optional[Path] = None) -> None:
        super().__init__(f"{path}: {reason}" + (f"（{kept} に残した）" if kept is not None else ""))
        self.path = path
        self.kept = kept


class Names(Protocol):
    """退避の片付け（`settle_unlinking`・`_finish_stash`・`unstash`）が使う場所。今の形の移送（`_Place`）と、移行の前の
    バージョンが残した退避先の引き継ぎ（`requirements_stage_legacy._LegacyNames`）が同じ処理を使う（PR 5371 の r3-3）。"""

    @property
    def path(self) -> str: ...

    @property
    def main(self) -> worker_paths.WorkDir: ...

    @property
    def stash(self) -> worker_paths.WorkDir: ...

    @property
    def name(self) -> str: ...


def inode_of(wd: worker_paths.WorkDir, name: str) -> Optional[os.stat_result]:
    try:
        return os.stat(name, dir_fd=wd.fd, follow_symlinks=False)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 名前が無いことを None で返す
        return None


def same_inode(a: Optional[os.stat_result], b: Optional[os.stat_result]) -> bool:
    return a is not None and b is not None and (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


@contextlib.contextmanager
def stash_dir(main: worker_paths.WorkDir, name: str) -> Iterator[worker_paths.WorkDir]:
    """退避先のディレクトリ（所有者だけが入れる）を、無ければ作って開く。ほかの利用者に権限があれば `EntryUnsafe`。"""
    with contextlib.suppress(FileExistsError):  # noqa: NDF402 ファイル: 前の回が作った退避先を開いて下で確かめる
        os.mkdir(name, 0o700, dir_fd=main.fd)
    with worker_paths.open_subdir(main, name) as stash:
        if os.fstat(stash.fd).st_mode & 0o077:
            raise worker_paths.EntryUnsafe(str(stash.path), "foreign")
        worker_paths.check_unshared(stash)  # 退避ファイルを `trusted` で読む前提
        yield stash


def settle_unlinking(place: Names) -> None:
    """前の回が元の名前を `.unlinking` へ移した直後に中断していれば、確かめて片付ける。

    退避ファイルと同じ inode なら消す。違えば元の名前へ上書きせずに戻して止まる（埋まっていれば `.unlinking` を残して止まる）。"""
    unlinking = place.name + UNLINKING
    moved = inode_of(place.stash, unlinking)
    if moved is None:
        return
    if same_inode(moved, inode_of(place.stash, place.name)):
        os.unlink(unlinking, dir_fd=place.stash.fd)
        return
    try:
        _link_back(place, unlinking, "退避の途中で元の名前が別のファイルに替わった")
    except FileExistsError:
        raise MoveStopped(
            place.path, "外した元の名前が別のファイルで、元の名前も埋まっていて戻せない", place.stash.path / unlinking
        ) from None
    raise MoveStopped(place.path, "退避の途中で元の名前が別のファイルに替わった。元の名前へ戻した")


def _link_back(place: Names, kept: str, why: str) -> None:
    """退避先の `kept` を元の名前へ、上書きせずに原子的に移す（`rename_without_overwrite`）。元の名前が埋まっていれば `FileExistsError`。

    元の名前は利用者が差し替えられるので、元の名前を見て退避側の名前を消す手順は使わない（PR 5371 の r4-1・r5-1・r6-3）。
    移送を始める前に `require_atomic_rename` で使えることを確かめているが、それでも使えなければ何も変えずに止まる。
    停止理由には、戻すことになった理由 `why` と、退避ファイルの場所を載せる（r7-1〜r7-4・r8-2）。"""
    try:
        rename_without_overwrite(place.stash, kept, place.main, place.name)
    except NoAtomicRename:
        raise MoveStopped(
            place.path, f"{why}。この環境では上書きしない名前の変更を使えないので、元の名前へ戻さない", place.stash.path / kept
        ) from None


def detach_original(place: Names) -> None:
    """前のバージョンが残した、元の名前と退避ファイルが同じ inode の状態なら、元の名前を `_finish_stash` で外す。

    今のバージョンは元の名前を 1 回の名前の変更で退避するので、この状態を作らない（PR 5371 の r9-5）。"""
    if same_inode(inode_of(place.main, place.name), inode_of(place.stash, place.name)):
        _finish_stash(place)


_RENAME_NOREPLACE = {"linux": ("renameat2", 1), "darwin": ("renameatx_np", 0x4)}  # RENAME_NOREPLACE・RENAME_EXCL
_RENAME_UNSUPPORTED = (errno.ENOSYS, errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP)


class NoAtomicRename(Exception):
    """OS かファイルシステムが上書きしない名前の変更を持たない。呼ぶ側は何も変えずに止まる。"""


@functools.cache
def _rename_call() -> Optional[Callable[..., int]]:
    """上書きしない名前の変更の libc の関数（Linux の `renameat2`、macOS の `renameatx_np`）。無ければ None。"""
    known = _RENAME_NOREPLACE.get(sys.platform)
    if known is None:
        return None
    try:
        call = getattr(ctypes.CDLL(None, use_errno=True), known[0])
    except (OSError, AttributeError):  # noqa: NDF401 ファイル: 古い libc は関数を持たないので、未対応として扱い移す前に止まる
        return None
    call.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
    call.restype = ctypes.c_int
    return call


def rename_without_overwrite(src: worker_paths.WorkDir, name: str, dst: worker_paths.WorkDir, new_name: str) -> None:
    """`src/name` を `dst/new_name` へ、既にある名前を上書きせずに原子的に移す。`new_name` があれば `FileExistsError`。

    OS かファイルシステムが持たなければ `NoAtomicRename`（何も変えない）。"""
    call = _rename_call()
    if call is None:
        raise NoAtomicRename
    if call(src.fd, os.fsencode(name), dst.fd, os.fsencode(new_name), _RENAME_NOREPLACE[sys.platform][1]) == 0:
        return
    code = ctypes.get_errno()
    if code == errno.EEXIST:
        raise FileExistsError(code, os.strerror(code), new_name)
    if code in _RENAME_UNSUPPORTED:
        raise NoAtomicRename
    raise OSError(code, os.strerror(code), new_name)


PROBE = ".ndf-probe-"  # 上書きしない名前の変更を試す空のディレクトリの名前の頭（後ろに乱数と作成元のマーカー。退避先の中だけに作る）
RENAMED = ".renamed"  # 試験で名前を変えた後の接尾辞
_PROBE_LEFT = re.compile(rf"{re.escape(PROBE)}([0-9a-f]{{32}})-[0-9a-f]{{32}}(?:{re.escape(RENAMED)})?")  # 前の回の試験が残しうる名前の形
NO_RENAME = "この環境では上書きしない名前の変更を使えないので、移さない"


def require_atomic_rename(place: Names) -> None:
    """退避先の中で、上書きしない名前の変更を実際に試す。使えなければ本文を移さずに止まる（PR 5371 の r9-1）。

    libc が関数を持っていても、ファイルシステムが未対応を返すことがある。元の名前を外した後で使えないと分かると、記録と違う
    本文を元の名前へ戻せない。そこで元の名前に触れる前に、私有の退避先の中だけで試す。止まるときは、残っている退避ファイルの
    場所を知らせる（r10-3）。"""
    if not rename_works(place):
        raise MoveStopped(place.path, NO_RENAME, stash_left(place))


def rename_works(place: Names) -> bool:
    """退避先の中で上書きしない名前の変更を試し、使えるか。試験の作成や片付けに失敗すれば、退避ファイルの場所を添えて
    `MoveStopped` で止まる（容量不足などでも、退避した本文の場所を利用者へ返す。PR 5371 の r11-4）。"""
    try:
        return _probe_rename(place.stash)
    except OSError as exc:
        raise MoveStopped(place.path, f"上書きしない名前の変更を試せないので、移さない: {exc}", stash_left(place)) from None


def probe_name(stash: os.stat_result, nonce: str) -> str:
    """退避先 `stash`（`fstat` の結果）の中に作る試験用のディレクトリの名前。乱数 `nonce`（32 桁の 16 進）と作成元のマーカーを持つ。

    マーカーは、NDF の試験であることを示す固定の文字列と、退避先のデバイスと inode と、乱数から導いた SHA-256 の先頭 32 桁である。
    同じ退避先で NDF の試験が作った名前だけがマーカーと合うので、名前の形が一致するだけの利用者のディレクトリを試験の残りと取り違えない
    （PR 5371 の r12-2）。"""
    mark = hashlib.sha256(f"ndf-rename-probe\0{stash.st_dev}\0{stash.st_ino}\0{nonce}".encode()).hexdigest()[:32]
    return f"{PROBE}{nonce}-{mark}"


def _made_by_probe(stash: os.stat_result, name: str) -> bool:
    """`name` が、退避先 `stash` で NDF の試験が作った名前（`probe_name`。名前を変えた後の `RENAMED` 付きを含む）か。"""
    found = _PROBE_LEFT.fullmatch(name)
    return found is not None and name.removesuffix(RENAMED) == probe_name(stash, found[1])


def _probe_rename(stash: worker_paths.WorkDir) -> bool:
    """`stash` の中に `probe_name` の名前で空のディレクトリを排他的に作り、上書きしない名前の変更を試す。

    試すのは、この呼び出しが作った空のディレクトリだけで、片付けもその名前を `rmdir` で外すだけにする（退避先にある利用者の
    ファイルを、名前が一致しても消さない。r10-1）。試す前に、前の回が試験の途中で強制終了して残した空のディレクトリを片付ける
    （r11-2）。片付けるのは、名前のマーカーからこの退避先で NDF の試験が作ったと確かめられたものだけで、名前の形が一致するだけの
    ディレクトリは残す（r12-2）。`rmdir` は空のディレクトリしか外さないので、中身のあるディレクトリも残る。
    片付けに失敗しても試験の結果は変えない（次の回がまた片付ける）。"""
    here = os.fstat(stash.fd)
    # 退避先の記述子は一覧を読めない開き方のことがあるので、同じディレクトリを読み取り用に開き直して列挙する（`requirements_docs._entry_names` と同じ）
    listing = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=stash.fd)
    try:
        names = os.listdir(listing)
    finally:
        os.close(listing)
    for name in names:
        if _made_by_probe(here, name):
            with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 空でないディレクトリやファイルは試験の残りでないので残す
                os.rmdir(name, dir_fd=stash.fd)
    made = probe_name(here, uuid.uuid4().hex)
    os.mkdir(made, 0o700, dir_fd=stash.fd)
    try:
        rename_without_overwrite(stash, made, stash, made + RENAMED)
        made += RENAMED
        return True
    except NoAtomicRename:  # noqa: NDF401 ファイル: ファイルシステムが上書きしない名前の変更を持たないことを偽で返し、呼び手が移す前に止まる
        return False
    finally:
        with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 外せなかった空のディレクトリは次の回の試験の前に片付ける
            os.rmdir(made, dir_fd=stash.fd)


def stash_left(place: Names) -> Optional[Path]:
    """退避先に残っている退避ファイル（退避ファイル、元の名前を外す途中の名前の順）の場所。どちらも無ければ None。"""
    for name in (place.name, place.name + UNLINKING):
        if inode_of(place.stash, name) is not None:
            return place.stash.path / name
    return None


def _finish_stash(place: Names) -> None:
    """元の名前と退避ファイルが同じ inode を指す状態から、元の名前を `.unlinking` 経由で安全に外す。"""
    os.rename(place.name, place.name + UNLINKING, src_dir_fd=place.main.fd, dst_dir_fd=place.stash.fd)
    settle_unlinking(place)


def unstash(place: Names, why: str) -> NoReturn:
    """退避ファイルを元の名前へ上書きせずに戻して止まる（順 3）。元の名前が埋まっていれば退避先に残す。

    前のバージョンが元の名前を外す途中（`.unlinking` か元の名前が退避ファイルと同じ inode）で止まった状態からも戻す。"""
    unlinking = place.name + UNLINKING
    if same_inode(inode_of(place.stash, unlinking), inode_of(place.stash, place.name)):
        os.unlink(unlinking, dir_fd=place.stash.fd)
    # 元の名前を利用者が差し替えられる間は退避側の名前を消さない。元の名前を私有の退避先へ外してから原子的に戻す（PR 5371 の r5-1）
    detach_original(place)
    try:
        _link_back(place, place.name, why)
    except FileExistsError:
        raise MoveStopped(place.path, f"{why}。元の名前に別のファイルがあるので戻さない", place.stash.path / place.name) from None
    raise MoveStopped(place.path, f"{why}。元の名前へ戻した")


def read_held(wd: worker_paths.WorkDir, name: str) -> Optional[bytes]:
    """`check_unshared` で確かめて開いたまま持っている `wd`（`stash_dir` の退避先・`move_one` の移送元・`_write_worktree` の移送先）の
    `name` を、種類とオーナーを開く前にも確かめて読む（`trusted`。デバイスファイルは開くだけで副作用があり得る）。無ければ None。

    同じ記述子から読むので、確かめた後に祖先の名前を差し替えられても読むのは確かめたディレクトリの中である（祖先をたどり直さない）。"""
    return worker_paths.read_bytes(wd, name, trusted=True)


def sha256_matches(data: Optional[bytes], sha256: str) -> bool:
    return data is not None and hashlib.sha256(data).hexdigest() == sha256
