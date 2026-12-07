"""`ndf records issues migrate` の、作業場所の中のファイルを確かめた中身のときだけ置き換える操作（#5300）。

置き換えでは、元のファイルを同じディレクトリの一時の名前へ退避してから照らす。退避する前に、退避先と元のパスの対応を移行の記録に
書く（`save_asides`）。途中で止まったら、次の実行が `recover_asides` で元へ戻す。退避した元のファイルか元のパスに利用者の編集が
入り、どちらかを上書きしないと元へ戻せないときは、両方を残し、残したパスを添えた `MigrateError` で止まる。
"""

from __future__ import annotations

import dataclasses
import hashlib
import os
import secrets
import stat
from pathlib import Path, PurePosixPath
from typing import Literal, Optional, Union

from ndf.domains.records.issues_migrate_record import ASIDE_INFIX, Aside, MigrateError, load_asides, save_asides


@dataclasses.dataclass(frozen=True)
class _Replacing:
    """置き換えるファイル。作業場所の根・作業場所からのパス・開いた親のディレクトリの記述子・名前。"""

    root: Path
    rel: str
    parent: int
    name: str

    def path_of(self, entry: str) -> Path:
        """親のディレクトリの中の `entry` の、利用者に示すパス。"""
        return (self.root / self.rel).parent / entry


def replace_verified(root: Path, rel: str, expected_sha256: Optional[str], body: bytes) -> bool:
    """作業場所の中のファイル `rel` を、今の中身の SHA-256 が `expected_sha256` のときだけ `body` に置き換える。置き換えれば真。

    `expected_sha256` が None なら、ファイルが無いときだけ作る（上書きしない）。途中か末尾がリンク・通常のファイルでない・中身が違う
    ときは何も書かずに偽を返す。親は作業場所から 1 つずつリンクをたどらずに開き、同じ親の中の一時のファイルへ書いてから、元の
    ファイルを退避して照らし直し、確かめたファイル（同じ i ノードと中身）のときだけ置き換える（`_swap_if_unchanged`。照らしてから置き換える
    までに利用者が保存したファイルを上書きしない）。モードは元のファイルのままにする。"""
    parts = PurePosixPath(rel).parts
    try:
        parent = _open_parent(root, parts, create=expected_sha256 is None)
    except OSError:  # noqa: NDF401 ファイル: 親がリンク・ディレクトリでない・無いときは書かずに、利用者の変更として呼び手へ返す
        return False
    target = _Replacing(root, rel, parent, parts[-1])
    try:
        seen = _checked_leaf(parent, target.name)
        if seen is False or (seen is None) != (expected_sha256 is None):
            return False
        if seen is not None and hashlib.sha256(seen[1]).hexdigest() != expected_sha256:
            return False
        return _write_over(target, seen, body)
    finally:
        os.close(parent)


def _open_parent(root: Path, parts: tuple[str, ...], *, create: bool) -> int:
    """`root` から `parts` の親までを 1 つずつリンクをたどらずに開き、親のディレクトリの記述子を返す。`create` なら無い要素を作る。"""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for name in parts[:-1]:
            if create:
                _make_dir(fd, name)
            inner = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = inner
    except BaseException:
        os.close(fd)
        raise
    return fd


def _make_dir(fd: int, name: str) -> None:
    """親の記述子の中に `name` のディレクトリを作る。既にあれば何もしない（次に O_NOFOLLOW で開けるディレクトリかを確かめる）。"""
    try:
        os.mkdir(name, 0o777, dir_fd=fd)
    except FileExistsError:  # noqa: S110 ファイル: 既にある名前は、開く側がリンクでないディレクトリかを確かめる
        pass


def _leaf_state(parent: int, name: str) -> Optional[tuple[os.stat_result, bytes]]:
    """親の記述子の中の `name` の（状態, 中身）。無ければ None。通常のファイルでなければ `IsADirectoryError` などの `OSError`。"""
    try:
        leaf = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無い名前は無いものとして呼び手が扱う
        return None
    with os.fdopen(leaf, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise OSError(f"{name} が通常のファイルでない")
        return st, f.read()


def _write_over(target: _Replacing, seen: Optional[tuple[os.stat_result, bytes]], body: bytes) -> bool:
    """`body` をこの呼び出しだけが使う一時のファイルへ書き、`seen` が None なら名前が無いときだけ作る。`seen` があれば
    `_swap_if_unchanged` で、確かめたファイル（同じ i ノードと中身）のままのときだけ置き換える。書けば真。"""
    # 新しいファイルは umask に従うモード、置き換えるファイルは元のモード
    tmp, fd = _own_temp(target.parent, target.name, 0o600 if seen is not None else 0o666)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(body)
            out.flush()
            os.fsync(out.fileno())
            if seen is not None:
                os.fchmod(out.fileno(), stat.S_IMODE(seen[0].st_mode))
        if seen is None:
            return _link_if_absent(target.parent, tmp, target.name)
        return _swap_if_unchanged(target, seen, tmp)
    finally:  # この呼び出しが作った一時のファイルだけを片付ける（作れなかった名前は、ほかのファイルなので消さない）
        _drop(target.parent, tmp)


def _link_if_absent(parent: int, tmp: str, name: str) -> bool:
    """`tmp` を `name` として置く（上書きしない）。`name` が既にあれば偽。"""
    try:
        os.link(tmp, name, src_dir_fd=parent, dst_dir_fd=parent, follow_symlinks=False)
    except FileExistsError:  # noqa: NDF401 ファイル: 確かめた後に現れたファイルは上書きせず、利用者の変更として返す
        return False
    return True


def _swap_if_unchanged(target: _Replacing, seen: tuple[os.stat_result, bytes], tmp: str) -> bool:
    """名前を、確かめたファイル（`seen` と同じ i ノードと中身）のままのときだけ `tmp` の本文に置き換える。置き換えれば真。

    照らしてから名前で上書きすると、間に利用者が保存したファイルを消しうる。そこで、退避先と元のパスの対応を記録してから、名前を
    この呼び出しだけが使う名前へ移し（退避）、移したファイルを照らす。合えば `tmp` を上書きしない形で名前に置き、もう一度退避した
    ファイルを照らしてから消す。どの場合も、元のパスと退避したファイルのどちらも上書きしない。

    - 退避したファイルが確かめた中身と違う（照らす前後に、開いたままのファイルへ書かれた）: 元のパスへ上書きしない形で戻し、偽を返す
    - 退避した後に利用者が元のパスへ保存した: そのファイルを残し、退避した確かめたバージョンは片付けて偽を返す
    - 名前に置けない（容量の不足など）: 元のパスへ上書きしない形で戻してから送出し直す
    - 戻す先に利用者のファイルがある、または置いた後に退避したファイルへ書き込まれた: 両方を残し、`MigrateError` で止まる"""
    aside, fd = _own_temp(target.parent, target.name, 0o600)
    os.close(fd)
    row: Aside = (target.rel, aside, hashlib.sha256(seen[1]).hexdigest())
    save_asides(target.root, [*load_asides(target.root), row])  # 退避する前に書き、止まっても次の実行が元へ戻せるようにする
    keep = False
    try:
        try:
            os.rename(target.name, aside, src_dir_fd=target.parent, dst_dir_fd=target.parent)  # 退避先は、この呼び出しが作った空のファイル
        except (FileNotFoundError, IsADirectoryError, NotADirectoryError):  # noqa: NDF401 ファイル: 消えた・ディレクトリになった名前は書き換えない
            return False
        if not _same_file(target.parent, aside, seen):
            keep = not _link_if_absent(target.parent, aside, target.name)
            return False if not keep else _stop_with_both(target, aside)
        try:
            placed = _link_if_absent(target.parent, tmp, target.name)
        except OSError:
            keep = not _link_if_absent(target.parent, aside, target.name)
            if keep:
                _stop_with_both(target, aside)
            raise
        if _same_file(target.parent, aside, seen):
            return placed  # 置けなかったときは、退避の後に利用者が保存したファイルを残し、退避した確かめたバージョンは片付ける
        keep = True  # 退避した後に、退避したファイルへ書き込まれた。元のパスに置いたファイルも書き込まれたファイルも上書きしない
        return _stop_with_both(target, aside)
    finally:
        if not keep:
            _drop(target.parent, aside)
        save_asides(target.root, [r for r in load_asides(target.root) if r != row])


def _stop_with_both(target: _Replacing, aside: str) -> bool:
    """元のパスと退避したファイルの両方を残したことを、残したパスを添えて知らせて止まる。"""
    raise MigrateError(
        "precondition",
        f"{target.rel} を置き換える間に利用者の編集が入ったため、元のパス {target.root / target.rel} と、退避したファイル "
        f"{target.path_of(aside)} の両方を残した。どちらを残すかを確かめ、要らないほうを消してからもう一度実行する",
    )


def _same_file(parent: int, name: str, seen: tuple[os.stat_result, bytes]) -> bool:
    """`name` が、確かめたファイル（同じ i ノードと中身）のままか。"""
    again = _checked_leaf(parent, name)
    if not again:
        return False
    return (again[0].st_dev, again[0].st_ino) == (seen[0].st_dev, seen[0].st_ino) and again[1] == seen[1]


def _drop(parent: int, tmp: str) -> None:
    try:
        os.unlink(tmp, dir_fd=parent)
    except FileNotFoundError:  # noqa: S110 ファイル: 名前を変えた後は一時のファイルが無い
        pass


def _own_temp(parent: int, name: str, mode: int) -> tuple[str, int]:
    """親の記述子の中に、この呼び出しだけが使う一時のファイルを排他的に作り、（名前, 記述子）を返す。名前が既にあれば別の名前で作り直す。"""
    while True:
        tmp = f".{name}{ASIDE_INFIX}{secrets.token_hex(8)}"
        try:
            return tmp, os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode, dir_fd=parent)
        except FileExistsError:  # noqa: S112 ファイル: 同じ名前のほかのファイルには触れず、別の名前で作り直す
            continue


def _checked_leaf(parent: int, name: str) -> Union[tuple[os.stat_result, bytes], None, Literal[False]]:
    """`_leaf_state` の値。リンク・通常のファイルでないときは False（書かずに利用者の変更として返す）。"""
    try:
        return _leaf_state(parent, name)
    except OSError:  # noqa: NDF401 ファイル: リンクや通常のファイルでない名前は書き換えない
        return False


def recover_asides(root: Path) -> None:
    """前の実行が置き換えのために退避した後に止まったファイルを片付け、片付けた行を記録から外す（`_swap_if_unchanged` の途中から続ける）。

    退避したファイルが照らした元の中身のままで、元のパスに別のファイルがあれば（置き換え終えた、または利用者が保存した）、退避した
    ファイルを消す。元のパスが空なら、退避したファイルを上書きしない形で元のパスへ戻す。退避したファイルが書き換えられていて、元の
    パスにも別のファイルがあれば、両方を残して `MigrateError` で止まる（行は残し、片付けた後の次の実行がもう一度確かめる）。"""
    rows = load_asides(root)
    for at, row in enumerate(rows):
        _recover_aside(root, row)
        save_asides(root, rows[at + 1 :])


def _recover_aside(root: Path, row: Aside) -> None:
    """退避の対応の 1 行を片付ける（`recover_asides`）。"""
    rel, aside, sha = row
    try:
        parent = _open_parent(root, PurePosixPath(rel).parts, create=False)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 親のディレクトリが無ければ、退避したファイルも無い
        return
    except OSError as exc:
        raise MigrateError("precondition", f"退避したファイルを {root / rel} へ戻すために親のディレクトリを安全に開けない: {exc}") from None
    target = _Replacing(root, rel, parent, PurePosixPath(rel).name)
    try:
        got = _checked_leaf(parent, aside)
        if got is None:
            return
        if got is False:
            raise MigrateError(
                "precondition", f"退避先 {target.path_of(aside)} が通常のファイルでない。確かめて片付けてからもう一度実行する"
            )
        occupied = _entry_exists(parent, target.name)
        if occupied and hashlib.sha256(got[1]).hexdigest() == sha:
            _drop(parent, aside)  # 照らした元の中身のまま。元のパスにはそれより新しいファイルがある
            return
        if occupied or not _link_if_absent(parent, aside, target.name):
            _stop_with_both(target, aside)
        _drop(parent, aside)
    finally:
        os.close(parent)


def _entry_exists(parent: int, name: str) -> bool:
    try:
        os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無い名前は空いているものとして扱う
        return False
    return True
