"""`ndf records issues migrate` の、追跡していない文書を承認したバージョンのときだけ移す・戻す操作（#5300 の決定 3）。

文書は移行だけが使う退避先（`open_park_dir`）へ移してから照らし、合えば移し先へ移す。途中で止まったら、次の実行が退避の記録から
元へ戻す（`recover_parked`）。
"""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import os
import posixpath
import secrets
import stat
from pathlib import Path
from typing import Optional

from ndf.contracts import worker_paths
from ndf.domains.records import issues_files, issues_untracked
from ndf.domains.records.issues_migrate_moves import (
    NOREPLACE_UNSUPPORTED,
    NoReplaceUnsupported,
    drop_file,
    folder_of,
    issues_dir,
    open_issue_dir,
    rename_noreplace,
    stat_entry,
)
from ndf.domains.records.issues_migrate_record import (
    BODY_SUFFIX,
    MigrateError,
    Parked,
    drop_park_dir,
    load_parked,
    open_park_dir,
    save_parked,
)


def approved_leaf(wd: worker_paths.WorkDir, name: str, expected: Optional[str]) -> Optional[tuple[int, int]]:
    """ディレクトリの記述子の中の `name` が、リンクでない通常のファイルで中身の SHA-256 が `expected` のときの（デバイス, i ノード）。
    無い・違う・リンクなら None。"""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=wd.fd)
    except OSError:  # noqa: NDF401 ファイル: 無い・リンクの名前は承認したバージョンでないとして呼び手が残す
        return None
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or issues_files.content_sha256(f.read()) != expected:
            return None
        return st.st_dev, st.st_ino


def _move_verified(
    root: Path, issues: worker_paths.WorkDir, src: _Leaf, dst: _Leaf, expected: Optional[str], body: Optional[bytes] = None
) -> Optional[str]:
    """`src` が承認したバージョン（SHA-256 が `expected`）のときだけ、`dst` へ上書きしない名前の変更で移す。移せば None。
    `body` があれば、`src`の代わりに `body` を本文とするファイル（モードは `src` のまま）を `dst` に置き、`src`は消す。

    動かす前に、記述子から開いた `src` が承認したバージョンかを照らし、違えば動かさずに `rewrite_changed` を返す。名前で照らしてから名前で
    移すと、間に差し替えられたファイルを移しうる。そこで、移行だけが使う退避先（`open_park_dir`）のこの呼び出しだけが使う名前へ
    移してから、そのファイルが照らしたファイル（同じ（デバイス, i ノード）と中身）かを照らし、合えば `dst` へ移す。照らして違えば
    `rewrite_changed`、`dst` が塞がっていれば `conflict` で、どちらも退避先から `src` へ戻す（`body` があるときも、退避したファイルを
    そのまま戻すので、`src` の本文は変わらない）。戻す先が塞がって戻せなければ、実際に残したパスを添えた `MigrateError` で止まる。

    退避先へ移す前に、退避先の名前・元のパス・置き換え先（`body` があるときの `dst` と `body` の SHA-256）を退避の記録に書く。
    `body` のファイルを置き換え先へ移す直前には、そのファイルの（デバイス, i ノード）も書く。退避先には移行のほかに誰も名前を
    作れないので、退避先の名前にあるファイルは、元の名前から移したファイルである。途中で止まったときは、次の実行が、置き換え先に
    この移行が置いたファイル（記録の（デバイス, i ノード）と SHA-256 の両方が合う）があれば退避したファイルを消し、そうでなければ
    元へ戻す（`recover_parked`）。退避したファイルを消す前には、記録の元の中身の SHA-256 と照らす。置き換え先に置いた後に、開いた
    ままの元のファイルへ書き込まれていれば、消さずに元のパスへ戻し、両方のパスを添えた `MigrateError` で止まる。
    記録はこの呼び出しの始めに 1 回だけ読み、移行のロックの中で書くのはこの呼び出しだけなので、外すときは読み直さずに書く。"""
    mine = approved_leaf(src.dir.wd, src.name, expected)
    if mine is None or expected is None:  # `expected` が無ければ照らすバージョンが無く、`mine` も None になる
        return issues_untracked.REWRITE_CHANGED
    temp = f".ndf-migrate-park-{secrets.token_hex(8)}"
    swap_dir, swap_name, swap_sha = (dst.dir.name, dst.name, issues_files.content_sha256(body)) if body is not None else ("", "", "")
    try:
        with open_park_dir(issues, create=True) as park:
            assert park is not None
            rows = load_parked(root)
            row: Parked = (temp, src.dir.name, src.name, swap_dir, swap_name, swap_sha, "", expected)
            save_parked(root, [*rows, row])
            parking = _Parking(root, park, temp, rows, row)
            if not _park_leaf(parking, src):
                return issues_untracked.REWRITE_CHANGED  # 照らした後に元が消えた組は、承認したバージョンでないとして残す
            verified = approved_leaf(park, temp, expected) == mine
            reason = _place_parked(parking, src, dst, body) if verified else issues_untracked.REWRITE_CHANGED
            if reason is not None:
                _unpark(park, temp, src.dir.wd, src.name)
            elif body is not None:
                _drop_original(parking, src, dst, mine)
        save_parked(root, rows)
    finally:
        drop_park_dir(issues)
    return reason


@dataclasses.dataclass(frozen=True)
class _Parking:
    """1 回の `_move_verified` の退避先と、その一時の名前・この呼び出しの前の退避の記録・この呼び出しが足した行。"""

    root: Path
    park: worker_paths.WorkDir
    temp: str
    rows: list[Parked]
    row: Parked


def _park_leaf(parking: _Parking, src: _Leaf) -> bool:
    """`src` を退避先の一時の名前へ移す。照らした後に元が消えていれば偽（退避の記録は前へ戻す）。"""
    try:
        rename_noreplace(src.dir.wd, src.name, parking.park, parking.temp)
    except OSError as exc:
        save_parked(parking.root, parking.rows)
        if isinstance(exc, FileExistsError):
            raise MigrateError("precondition", f"一時の名前 {parking.park.path / parking.temp} が既にある。もう一度実行する") from None
        if isinstance(exc, FileNotFoundError):
            return False
        raise
    return True


def _place_parked(parking: _Parking, src: _Leaf, dst: _Leaf, body: Optional[bytes]) -> Optional[str]:
    """退避したファイル（`body` があればその本文のファイル）を `dst` へ移す。移せば None、`dst` が塞がっていれば `conflict`。
    ほかの理由で移せない（別のファイルシステムなど）ときは、元へ戻して退避の記録を前へ戻してから送出し直す。"""
    try:
        if body is None:
            rename_noreplace(parking.park, parking.temp, dst.dir.wd, dst.name)
        else:
            _put_body(parking, body, dst.dir.wd, dst.name)
    except FileExistsError:  # noqa: NDF401 ファイル: 照らした後に移し先が現れたら、移さずに元へ戻して衝突として返す
        return "conflict"
    except OSError:
        _unpark(parking.park, parking.temp, src.dir.wd, src.name)
        save_parked(parking.root, parking.rows)
        raise
    return None


def _put_body(parking: _Parking, body: bytes, dst: worker_paths.WorkDir, new: str) -> None:
    """退避先の一時の名前のファイルと同じモードで `body` を本文とするファイルを退避先に作り、`dst` の `new` へ上書きしない名前の変更で
    移す。移し先が塞がっていれば `FileExistsError`（作ったファイルは消す）。

    移す直前に、作ったファイルの（デバイス, i ノード）を退避の記録に書く。次の実行は、置き換え先のファイルがこの値に合うときだけ、
    この移行が置いたと判断する（利用者が同じ本文のファイルを置いても、退避したファイルを消さない）。"""
    park, temp = parking.park, parking.temp
    side = temp + BODY_SUFFIX
    drop_file(side, dir_fd=park.fd)  # 前の実行が途中で残した同じ名前のファイルは、退避先にしか無いこの移行のファイル
    mode = stat.S_IMODE(os.stat(temp, dir_fd=park.fd, follow_symlinks=False).st_mode)
    fd = os.open(side, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=park.fd)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(body)
            out.flush()
            os.fchmod(out.fileno(), mode)
            os.fsync(out.fileno())
            st = os.fstat(out.fileno())
        temp_name, origin_dir, name, swap_dir, swap_name, swap_sha, _, origin_sha = parking.row
        placed: Parked = (temp_name, origin_dir, name, swap_dir, swap_name, swap_sha, f"{st.st_dev}:{st.st_ino}", origin_sha)
        save_parked(parking.root, [*parking.rows, placed])
        rename_noreplace(park, side, dst, new)
    finally:
        drop_file(side, dir_fd=park.fd)


@dataclasses.dataclass(frozen=True)
class _Dir:
    """開いたディレクトリと、退避の記録に書く名前（`issues/` なら空、Issue のディレクトリならその名前）。"""

    wd: worker_paths.WorkDir
    name: str


@dataclasses.dataclass(frozen=True)
class _Leaf:
    """開いたディレクトリの中のファイルの名前。"""

    dir: _Dir
    name: str


def _unpark(dst: worker_paths.WorkDir, temp: str, src: worker_paths.WorkDir, name: str) -> None:
    """一時の名前 `temp` のファイルを元の `name` へ戻す。元のパスが塞がって戻せなければ、残したパスを添えて `MigrateError` で止まる
    （退避の記録は残し、片付けた後の次の実行がもう一度戻す）。"""
    try:
        rename_noreplace(dst, temp, src, name)
    except FileExistsError:
        raise MigrateError(
            "precondition",
            f"{name} を照らすために一時の名前 {dst.path / temp} へ移した後、元のパス {src.path / name} に別のファイルが現れて戻せない。"
            "どちらを残すかを確かめ、元のパスを空けてからもう一度実行する",
        ) from None


def recover_parked(root: Path) -> None:
    """前の実行が退避先へ移した後に止まったファイルを、元の名前へ戻す（`_move_verified` の途中から続ける）。

    退避先（`open_park_dir`）には移行のほかに誰も名前を作れないので、記録の退避先の名前にあるファイルは、元の名前から移したファイル
    である。置き換え先のある記録で、置き換え先にこの移行が置いた本文のファイル（記録の（デバイス, i ノード）と SHA-256 の両方が合う
    通常のファイル）があり、退避したファイルが記録の元の中身のままなら、置き換えは済んでいるので、退避したファイルを消す。元の中身と
    違えば、元のパスへ戻して止まる。本文が同じでも、この移行が置いたと確かめられない
    ファイル（利用者が置いたファイルなど）では消さない。そうでなければ元の名前へ戻す（置き換え先へ本文を移す前に止まった文書は、元のパスのバージョンのまま
    残る）。退避先の名前が無い記録は、名前を変える前に止まったか、移し終えた・戻し終えたものとして外す。戻す先のディレクトリが
    無い・元の名前が塞がっている間は、ファイルにも記録にも触れず、退避先と戻す先を添えた `MigrateError` で止まる。記録の名前は、
    読むときに移行の対象と同じパスの規則に限る（`load_parked`）。戻した後は、移す処理が今の状態を照らし直して続ける。"""
    rows = load_parked(root)
    if not rows:
        return
    with issues_dir(root) as issues:
        try:
            _recover_rows(root, issues, rows)
        finally:
            drop_park_dir(issues)


def _recover_rows(root: Path, issues: worker_paths.WorkDir, rows: list[Parked]) -> None:
    """退避の記録の行を順に片付け、片付けた行を記録から外す（退避先が無ければ記録だけを外す）。"""
    with open_park_dir(issues, create=False) as park:
        for at, row in enumerate(rows):
            if park is not None:
                _recover_one(issues, park, row)
            save_parked(root, rows[at + 1 :])


def _recover_one(issues: worker_paths.WorkDir, park: worker_paths.WorkDir, row: Parked) -> None:
    """退避の記録の 1 行を片付ける（`recover_parked`）。"""
    temp, origin_dir, name, swap_dir, swap_name, swap_sha, swap_id, origin_sha = row
    # 本文のファイルが退避先に残っていれば、置き換え先へ移す前に止まった（置き換えていない）。退避先にしか無いこの移行のファイルなので消す
    unplaced = stat_entry(park, temp + BODY_SUFFIX) is not None
    drop_file(temp + BODY_SUFFIX, dir_fd=park.fd)
    if stat_entry(park, temp) is None:
        return
    edited = False
    with contextlib.ExitStack() as stack:
        if swap_name and swap_id and not unplaced:
            there = issues if not swap_dir else open_issue_dir(issues, stack, swap_dir, create=False)
            placed = there is not None and _dev_ino_text(approved_leaf(there, swap_name, swap_sha)) == swap_id
            if placed and approved_leaf(park, temp, origin_sha) is not None:
                drop_file(temp, dir_fd=park.fd)  # 置き換え終えていて、退避した元のファイルは承認したバージョンのまま
                return
            edited = placed  # 置き換え終えた後に、退避した元のファイルへ書き込まれた。消さずに元のパスへ戻す
        back = issues if not origin_dir else open_issue_dir(issues, stack, origin_dir, create=False)
        if back is None:
            raise MigrateError(
                "precondition",
                f"一時の名前 {park.path / temp} の文書を {issues.path / origin_dir / name} へ戻せない（戻す先のディレクトリが無い）。"
                "ディレクトリを作ってからもう一度実行する",
            )
        _unpark(park, temp, back, name)
        if edited:
            _stop_edited(issues.path / origin_dir / name, issues.path / swap_dir / swap_name)


def _drop_original(parking: _Parking, src: _Leaf, dst: _Leaf, mine: tuple[int, int]) -> None:
    """置き換え先に本文を置き終えた後に、退避した元のファイルを消す。消す前に承認したバージョン（記録の元の中身の SHA-256 と、照らした
    （デバイス, i ノード））のままかを照らし、違えば（開いたままの元のファイルへ書き込まれた）消さずに元のパスへ戻して止まる。"""
    origin_sha = parking.row[7]
    if approved_leaf(parking.park, parking.temp, origin_sha) == mine:
        drop_file(parking.temp, dir_fd=parking.park.fd)  # 置き換え先に置き終えたので、退避した元の中身は必要ない
        return
    _unpark(parking.park, parking.temp, src.dir.wd, src.name)
    save_parked(parking.root, parking.rows)
    _stop_edited(src.dir.wd.path / src.name, dst.dir.wd.path / dst.name)


def _stop_edited(origin: Path, placed: Path) -> None:
    """移す間に元のファイルへ書き込まれたため、書き込まれたバージョンを元のパスへ戻し、置き換え先にも本文を置いたことを知らせて止まる。"""
    raise MigrateError(
        "precondition",
        f"{origin} を移す間に、そのファイルへ書き込まれた。書き込まれたバージョンを {origin} に戻し、{placed} には移行が置いた"
        "バージョンを残した。どちらを残すかを確かめ、不要なほうを消してからもう一度実行する",
    )


def _dev_ino_text(key: Optional[tuple[int, int]]) -> Optional[str]:
    """（デバイス, i ノード）を退避の記録に書く「デバイス:i ノード」の形にする。無ければ None。"""
    return f"{key[0]}:{key[1]}" if key is not None else None


def move_untracked_file(root: Path, source: str, target: str, expected: Optional[str]) -> Optional[str]:
    """追跡していない文書 1 つを、承認したバージョン（SHA-256 が `expected`）のときだけ、worktreeで上書きしない名前の変更で Issue の
    ディレクトリへ移す（`_move_verified`）。移せなかった理由か None。"""
    name, new = posixpath.basename(source), posixpath.basename(target)
    try:
        with issues_dir(root) as issues, contextlib.ExitStack() as stack:
            folder = open_issue_dir(issues, stack, folder_of(target), create=True)
            assert folder is not None
            if stat_entry(folder, new) is not None:
                return "conflict"
            src, dst = _Leaf(_Dir(issues, ""), name), _Leaf(_Dir(folder, folder_of(target)), new)
            return _move_verified(root, issues, src, dst, expected)
    except NoReplaceUnsupported:
        return NOREPLACE_UNSUPPORTED
    except OSError as exc:
        if exc.errno == errno.EXDEV:
            return NOREPLACE_UNSUPPORTED
        raise


def move_untracked_back(root: Path, source: str, target: str, expected: Optional[str], body: Optional[bytes]) -> bool:
    """移した追跡していない文書を、移し先が `expected`（SHA-256）のバージョンのときだけ、上書きしない名前の変更で旧いパスへ戻す
    （`_move_verified`）。戻せば真。`body` があれば、移し先のバージョンの代わりに `body`（リンクを直す前の本文）を旧いパスに置く。

    移し先で利用者が差し替えた・編集したファイルは戻さない。旧いパスが塞がっていれば偽で、移し先のバージョンはそのまま残す（リンクを
    直し終えたバージョンは、新しいパスを基準にした本文のまま残る）。"""
    try:
        with issues_dir(root) as issues, contextlib.ExitStack() as stack:
            folder = open_issue_dir(issues, stack, folder_of(target), create=False)
            if folder is None or stat_entry(issues, posixpath.basename(source)) is not None:
                return False
            src = _Leaf(_Dir(folder, folder_of(target)), posixpath.basename(target))
            return _move_verified(root, issues, src, _Leaf(_Dir(issues, ""), posixpath.basename(source)), expected, body) is None
    except NoReplaceUnsupported:  # noqa: NDF401 ファイル: 戻せない組は移した先に残し、呼び手が続ける組にする
        return False
    except OSError as exc:
        if exc.errno == errno.EXDEV:  # 戻せない組は、移した先に残して続ける組にする
            return False
        raise
