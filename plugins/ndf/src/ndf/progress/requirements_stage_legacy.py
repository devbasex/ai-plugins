"""移行の前のバージョンが `issues/` の直下に残した退避先の引き継ぎ（`requirements_stage` から分けた。#5300 の決定 3、PR 5371 の r1-3）。

旧い形のパス（`issues/issue-<番号>-requirements.md`）を移す途中で止まった移送の退避ファイルを、新しい形の退避先へ移す。
片付けの処理は今の形の移送と同じもの（`requirements_stash`）を使う。
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Optional

from ndf.contracts import worker_paths
from ndf.core import issue_docs
from ndf.progress import requirements_stash as stashing
from ndf.progress.requirements_stash import NO_RENAME, UNLINKING, MoveStopped


@dataclass(frozen=True)
class _LegacyNames:
    """移行の前のバージョンの退避先。`main` は旧い元の名前の親（`issues/`）、`stash` は旧い退避先、`name` は旧い名前。"""

    path: str
    main: worker_paths.WorkDir
    stash: worker_paths.WorkDir
    name: str


def adopt_legacy_stash(main_dir: Path, path: str, sha256: str, legacy_stash: str, stash_name: str) -> None:
    """旧い形のパス `path` を移す途中で移行の前のバージョンが `issues/` の直下に残した退避ファイルを、新しい形の退避先へ移す（PR 5371 の r1-3）。

    バージョンを上げる前に退避を終えて止まった移送を、上げた後も退避ファイルから続けるため。旧い退避先が無ければ何もしない。
    旧い元の名前か元の名前を外す途中の名前（`.unlinking`）が退避ファイルと同じ inode なら、`settle_unlinking`・`_finish_stash` と
    同じく外してから続ける（PR 5371 の r2-2・r2-3）。別のファイルなら、そのファイルの場所を知らせて止まる。
    退避ファイルを記録した SHA-256 に照らし、合わなければ移さずに止まる。
    移すときは 1 回の名前の変更で移すので、途中で止まってももう一度実行すれば続く（`_adopt_from`）。"""
    legacy = PurePosixPath(path)
    with worker_paths.open_workdir(main_dir / legacy.parent) as old_main:
        if stashing.inode_of(old_main, legacy_stash) is None:
            return
        worker_paths.check_unshared(old_main)
        with stashing.stash_dir(old_main, legacy_stash) as old:
            _adopt_from(main_dir, path, sha256, stash_name, old_main, old)
        with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 空でない旧い退避先（残したファイル）は消さない
            os.rmdir(legacy_stash, dir_fd=old_main.fd)


def _adopt_from(main_dir: Path, path: str, sha256: str, stash_name: str, old_main: worker_paths.WorkDir, old: worker_paths.WorkDir) -> None:
    """開いた旧い退避先 `old` の退避ファイルを確かめ、新しい形の退避先へ移す（`adopt_legacy_stash`）。

    まず旧い退避先の中で上書きしない名前の変更を試す（PR 5371 の r9-1）。途中の状態の片付けは
    今の形の移送（`_continue_move`）と同じ処理を同じ順で使う（r3-3）。`.unlinking` は `settle_unlinking` で照らして片付ける。
    元の名前が退避ファイルと同じ inode なら `_finish_stash` で外し、移した後に inode を照らし直す（別のファイルに替わっていれば
    元の名前へ上書きせずに戻して止まる。r3-1）。元の名前が別のファイルなら、上書きも削除もせずにその場所を知らせて止まる。
    前の実装が新しい退避先へリンクした直後に止まっていれば（旧い退避ファイルのリンク数が 2 以上）、そのときだけ SHA-256 の確かめの前に新しい
    退避先を開き、`_undo_relink` で新しい名前を外す（r10-4）。リンク数が 1 なら新しい退避先を開く前に SHA-256 を確かめるので、新しい退避先を
    使えなくても、合わない本文を旧い元の名前へ戻せる（r11-3）。
    退避ファイルはリンク数が 1 になってから記録した SHA-256 に照らし、合わなければ `unstash` で空いた元の名前へ上書きせずに
    戻して止まる（r3-2）。合えば新しい形の退避先を開いて（無ければ作って）、1 回の名前の変更で移す（r5-2）。
    上書きしない名前の変更を使えない環境では、名前の変更なしに片付けられる状態だけを `_adopt_without_rename` で片付ける（r11-1）。"""
    names = _LegacyNames(path, old_main, old, PurePosixPath(path).name)
    new = PurePosixPath(issue_docs.current_path(path))
    with contextlib.ExitStack() as stack:

        def open_new(create: bool) -> Optional[worker_paths.WorkDir]:
            return _open_new_stash_or_stop(names, lambda: _new_stash(stack, main_dir / new.parent, stash_name, create=create))

        if not stashing.rename_works(names):
            _adopt_without_rename(names, sha256, open_new, new.name)
            return
        stashing.settle_unlinking(names)
        held = stashing.inode_of(old, names.name)
        if held is None:
            return
        original = stashing.inode_of(old_main, names.name)
        if stashing.same_inode(original, held):
            stashing.detach_original(names)
            held = stashing.inode_of(old, names.name)
        elif original is not None:
            raise MoveStopped(path, "移行の前のバージョンの退避ファイルと別のファイルが元の名前にある", old_main.path / names.name)
        # 新しい形の退避先は 1 回だけ開き、中断の戻しと引き継ぎで同じ記述子を使う（PR 5371 の r7-5）。SHA-256 の確かめの前に開くのは
        # 新しい名前とのリンクを外すときだけで、無ければまだ作らない
        opened = open_new(False) if held is not None and held.st_nlink > 1 else None
        _undo_relink(names, opened, new.name)
        if not stashing.sha256_matches(stashing.read_held(old, names.name), sha256):
            stashing.unstash(names, "移行の前のバージョンの退避ファイルが記録した SHA-256 と違う")
        stash = opened or open_new(True)
        assert stash is not None
        _relink(path, old, names.name, stash, new.name)


def _adopt_without_rename(
    names: stashing.Names, sha256: str, open_new: Callable[[bool], Optional[worker_paths.WorkDir]], new_name: str
) -> None:
    """上書きしない名前の変更を使えない環境で、旧い退避先を名前の変更なしに片付けられるときだけ片付ける（PR 5371 の r11-1）。

    旧い退避ファイルも `.unlinking` も無ければ何もしない。前の実装（名前の変更の代わりにリンクと削除で移していた）が新しい
    退避先へリンクした直後に止まった状態（旧い名前と新しい名前が同じ inode で、`.unlinking` も同じ inode の旧い元の名前も無い）
    なら、前の実装の残りの手順である旧い名前の削除だけを行い、引き継ぎを終える。消すのは私有の旧い退避先の名前で、本文は私有の
    新しい退避先に残る。新しい名前を記録した SHA-256 に照らし、合わなければ（記録の後に書き直された本文）元の名前へ戻すのに
    名前の変更が必要なので、新しい退避先の場所を知らせて止まる。ほかの状態は名前の変更が必要なので、何も変えずに止まる。"""
    unlinking = stashing.inode_of(names.stash, names.name + UNLINKING)
    held = stashing.inode_of(names.stash, names.name)
    if held is None and unlinking is None:
        return
    stash = open_new(False) if held is not None and held.st_nlink > 1 else None
    relinked = stash is not None and stashing.same_inode(stashing.inode_of(stash, new_name), held)
    if not relinked or unlinking is not None or stashing.same_inode(stashing.inode_of(names.main, names.name), held):
        raise MoveStopped(names.path, NO_RENAME, stashing.stash_left(names))
    assert stash is not None
    os.unlink(names.name, dir_fd=names.stash.fd)
    if not stashing.sha256_matches(stashing.read_held(stash, new_name), sha256):
        raise MoveStopped(
            names.path,
            "移行の前のバージョンの退避ファイルが記録した SHA-256 と違う。この環境では上書きしない名前の変更を使えないので、元の名前へ戻さない",
            stash.path / new_name,
        )


def _undo_relink(names: stashing.Names, stash: Optional[worker_paths.WorkDir], new_name: str) -> None:
    """前の実装が旧い退避ファイルから新しい退避先 `stash` の `new_name` へリンクした直後に止まった状態なら、新しい名前を外す。

    前の実装は、原子的な移動を使えない環境でリンクしてから旧い名前を消していた。その間で止まると両方の名前が同じ inode を指し、
    `read_held` がリンク数 2 の旧い退避ファイルを読まないので、再開できない（PR 5371 の r10-4）。同じ inode であることを開いた
    新しい退避先の記述子から確かめてから外す。外す名前も残る名前も私有の退避先の中にあり、旧い名前を残したまま戻すので、続く
    SHA-256 の確かめは旧い場所で行い、合わなければ旧い元の名前へ戻せる（r5-3・r6-2）。新しい退避先が無ければ何もしない。"""
    if stash is not None and stashing.same_inode(stashing.inode_of(stash, new_name), stashing.inode_of(names.stash, names.name)):
        os.unlink(new_name, dir_fd=stash.fd)


def _open_new_stash_or_stop(
    names: stashing.Names, open_new: Callable[[], Optional[worker_paths.WorkDir]]
) -> Optional[worker_paths.WorkDir]:
    """新しい退避先を開く。安全に使えないか開けなければ、旧い退避ファイルを動かさずに、その場所を知らせて止まる（PR 5371 の r8-3・r9-6）。"""
    try:
        return open_new()
    except (worker_paths.EntryError, OSError) as exc:
        raise MoveStopped(
            names.path,
            f"新しい形の退避先を使えないので、移行の前のバージョンの退避ファイルを移さない（{exc}）",
            names.stash.path / names.name,
        ) from None


def _relink(path: str, old: worker_paths.WorkDir, name: str, stash: worker_paths.WorkDir, new_name: str) -> None:
    """旧い退避先 `old` の `name` を新しい退避先 `stash` の `new_name` へ、上書きせずに 1 回の名前の変更で移す。

    新しい退避先に別のファイルがあるか、名前の変更を使えなければ、移さずに旧い退避ファイルの場所を知らせて止まる。"""
    try:
        stashing.rename_without_overwrite(old, name, stash, new_name)
    except FileExistsError:
        raise MoveStopped(
            path, "新しい退避先に別のファイルがあるので、移行の前のバージョンの退避ファイルを移さない", old.path / name
        ) from None
    except stashing.NoAtomicRename:
        raise MoveStopped(
            path, "この環境では上書きしない名前の変更を使えないので、移行の前のバージョンの退避ファイルを移さない", old.path / name
        ) from None


def _new_stash(stack: contextlib.ExitStack, parent: Path, stash_name: str, *, create: bool) -> Optional[worker_paths.WorkDir]:
    """新しい形の親 `parent` と退避先 `stash_name` を開き、`stack` に積んで退避先を返す。

    `create` が真なら無い親と退避先を作る。偽なら何も作らず、親か退避先が無ければ None。
    親をほかの利用者が差し替えられないことを確かめてから退避先を開く（PR 5371 の r8-3）。"""
    try:
        main = stack.enter_context(worker_paths.open_workdir(parent, create=create))
    except FileNotFoundError:  # 作らずに開くとき、新しい形の Issue のディレクトリがまだ無い
        if create:
            raise
        return None
    if not create and stashing.inode_of(main, stash_name) is None:
        return None
    worker_paths.check_unshared(main)
    return stack.enter_context(stashing.stash_dir(main, stash_name))
