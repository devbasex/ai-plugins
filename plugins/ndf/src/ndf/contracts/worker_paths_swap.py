"""名前が読んだときのままのときだけ、新しい内容のファイルと入れ替える（`replace_unchanged`。`worker_paths` の上の層）。

アクセス権のコピー・後始末は `worker_paths` の部品を使い、名前の入れ替えは `worker_paths_open.exchange` を使う。
入れ替えに使う一時ディレクトリ（以下「復旧用のディレクトリ」）は、入れ替える名前ごとに決まった名前で 1 つだけ作る。
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import hashlib
import os
import re
import stat
from collections.abc import Iterator
from pathlib import Path
from typing import Literal, NamedTuple, Optional

import tenacity

from ndf.contracts import limits
from ndf.contracts.worker_paths import (
    EntryError,
    EntryUnsafe,
    RetiredKept,
    WorkDir,
    _fill_data,
    _lstat_or_none,
    _open_file,
    _remove_opened_dir,
    _tmp_location,
    _tmp_owned,
    _unsafe_kind,
    check_unshared,
    check_writable,
    dir_id,
    has_acl,
    open_lock,
    open_or_create,
)
from ndf.contracts.worker_paths_open import exchange as _exchange

__all__ = [
    "ContentChanged",
    "InterruptedSwap",
    "LeftBehind",
    "RecordIncomplete",
    "SwapBusy",
    "SwapGuard",
    "drop_interrupted",
    "interrupted_swap",
    "left_behind",
    "lock_name",
    "recovery_dirname",
    "replace_unchanged",
    "swap_lock",
]

# 復旧用のディレクトリの記録ファイル。NDF が作ったことを示す先頭行と入れ替える名前を最初に書き、新しい内容のファイル `data` を
# 作った直後（入れ替えの前）に、その（デバイス, inode）の行を足す。後始末では `data` より後に消す
_RECORD = "record"
_HEADER = b"ndf-replace-unchanged 1\n"
_PARTS = frozenset({_RECORD, "data"})
# 短い書き込みで切れた inode の行（`<デバイス> <inode>` の先頭部分で、改行の前まで）
_INODE_PREFIX = re.compile(rb"[0-9]+( [0-9]*)?")


class RecordIncomplete(OSError):
    """復旧用のディレクトリの記録を書き切れなかった（短い書き込み）。入れ替えへ進まず、計画は読んだときのまま。

    空き容量やファイルの大きさの上限（クォータ・`ulimit -f`）でも起きるので、呼び手は権限の失敗と分けて案内する。
    `path` は書き切れなかった記録のパスで、どのファイルシステムの容量か上限を直せばよいかを知らせるために持つ。
    """

    def __init__(self, written: int, wanted: int, path: Path) -> None:
        super().__init__(errno.EIO, f"復旧用のディレクトリの記録 {path} を書き終えられない（{written}/{wanted} バイト）")
        self.path = path


class LeftBehind(NamedTuple):
    """書き込みの失敗の後に片付けられず残った復旧用のディレクトリ（`path`）と、片付けの失敗（`error`）。"""

    path: Path
    error: OSError


# 書き込みの失敗（OSError）に、片付けの失敗を添える属性の名前
_LEFT_ATTR = "ndf_left_behind"


def left_behind(exc: BaseException) -> Optional[LeftBehind]:
    """`replace_unchanged` が上げた書き込みの失敗に、片付けられず残った復旧用のディレクトリが添えてあれば返す。"""
    left = getattr(exc, _LEFT_ATTR, None)
    return left if isinstance(left, LeftBehind) else None


@contextlib.contextmanager
def _naming(path: Path) -> Iterator[None]:
    """中の `OSError` にファイルの名前が無ければ、`path` を名前に付けて上げ直す（errno と、errno ごとの例外の型は変えない）。

    `write`・`pwrite` の失敗は名前を持たないので、容量の不足を案内するときに、どこの容量を直せばよいかを示せないためである。
    """
    try:
        yield
    except RecordIncomplete:
        raise
    except OSError as exc:
        if exc.filename is not None or exc.errno is None:
            raise
        raise OSError(exc.errno, exc.strerror, str(path)) from exc


class ContentChanged(EntryError):
    """`replace_unchanged` の対象が、呼び手の読んだ内容から変わっていた（または無くなった）。何も上書きしていない。"""

    def __init__(self, name: str) -> None:
        super().__init__(f"{name} が読んだ後に変わった")
        self.name = name


def replace_unchanged(wd: WorkDir, name: str, expected: bytes, text: str, *, guard: Optional["SwapGuard"] = None) -> None:
    """`name` が呼び手の読んだ `expected` のままのときだけ、`text` の新しい inode で置き換える。変わっていれば `ContentChanged`。

    照らしてから `os.replace` で置き換えると、その間に別の手（同じ利用者のエディタなど）が保存した内容を黙って上書きする。
    名前を一時ディレクトリへ移してから照らすと、移している間に強制終了したとき、元の名前から読めなくなる。
    そのため、`name` を開いた記述子を持ったまま、新しい inode と `name` を 1 回の操作で入れ替え（`exchange`。名前は
    空かない）、外れた側を確かめ直す。外れた側が開いた inode と同じで、その中身・所有者・グループ・モード・拡張 ACL の
    有無が読んだときのままなら、置き換えは済んでいる。開いたままの記述子への上書き保存・別のファイルを名前へ移す保存・
    権限の変更のどれかが間に入っていれば、名前がまだ新しい inode を指すときだけ入れ替えを戻して `ContentChanged` を上げる。
    名前が既に別のファイルに変わっていて戻せなければ、どちらも上書きせずに外れた側を一時ディレクトリに残し、
    `ContentChanged` を原因にした `RetiredKept`（回収先のパスを持つ）を上げる。入れ替えた後の確かめが落ちたときも同じく残す。
    どの時点で止まっても、`name` は読んだ内容か新しい内容のどちらかを指す（強制終了の後も元の名前から読める）。
    呼び手は `swap_lock` を持ったまま、先に `interrupted_swap` で前回の残りを片付けてから呼び、受け取った `guard` を渡す
    （作った復旧用のディレクトリを `guard` の受け持ちの一覧へ載せる）。復旧用のディレクトリの記録が
    新しい inode を指すので、強制終了で残ったものが、準備した出力か入れ替えで外れた側かを打ち直したときに見分けられる。
    確かめた後（関数が戻った後）に、前から開いていた記述子へ書いた内容は外れた inode へ入る。これは
    名前を新しい inode へ置き換えるどの方式でも同じで、保存のたびに名前を開き直すエディタには当たらない。
    入れ替えに対応しないファイルシステムでは、何も変えずに `OSError` を上げる。新しい inode のアクセス権は開いた記述子の
    `stat` からコピーし、置き換えを拒む条件は `write_file` と同じである。
    """
    check_writable(wd, name)
    ofd = _open_file(wd, name)
    if ofd is None:
        raise ContentChanged(name)
    try:
        before = os.fstat(ofd)
        kind = _unsafe_kind(before)
        if kind:
            raise EntryUnsafe(name, kind)
        if _read_fd(ofd) != expected:
            raise ContentChanged(name)
        _swap_into_name(wd, name, _Read(ofd, before, expected), text.encode("utf-8"), guard)
    finally:
        os.close(ofd)


class _Read(NamedTuple):
    """`replace_unchanged` が開いた記述子と、開いたときの `stat` と、読んだ中身。"""

    fd: int
    st: os.stat_result
    data: bytes


def _swap_into_name(wd: WorkDir, name: str, read: _Read, data: bytes, guard: Optional["SwapGuard"]) -> None:
    """`data` の新しい inode を復旧用のディレクトリに作り、`name` と入れ替えて確かめる（`replace_unchanged`）。

    作る順は、ディレクトリ → `guard` の受け持ちの一覧 → 記録（先頭行と名前）→ `data` → 記録に `data` の inode の行 → 中身 → 入れ替え である。
    記録に inode の行が無い、または `data` が記録の inode のままなら、入れ替えの前か戻した後なので、打ち直したときに
    準備した出力として消せる（`interrupted_swap`）。
    書き込みが失敗（`OSError`）した後の片付けも失敗したときは、書き込みの失敗を上げ、片付けの失敗と残ったディレクトリを
    添える（`left_behind`）。片付けの失敗で置き換えると、呼び手は容量や上限の不足を案内できないためである。
    """
    tmp = recovery_dirname(name)
    folder = wd.path / tmp
    with _naming(folder):
        os.mkdir(tmp, 0o700, dir_fd=wd.fd)
    tmp_fd = os.open(tmp, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=wd.fd)
    owned: Optional[os.stat_result] = None
    kept_error: Optional[RetiredKept] = None
    try:
        owned = _tmp_owned(tmp, tmp_fd)
        if guard is not None:
            guard.track(owned)
        _write_record(tmp_fd, _record_head(name), create=True, at=folder / _RECORD)
        with _naming(folder / "data"):
            fd = os.open("data", os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600, dir_fd=tmp_fd)
        try:
            ours = os.fstat(fd)
            _write_record(tmp_fd, _inode_line(ours), create=False, at=folder / _RECORD)
        except BaseException:
            os.close(fd)
            raise
        with _naming(folder / "data"):
            _fill_data(wd, fd, name, data, read.st)
        try:
            _exchange(tmp_fd, "data", wd.fd, name)
            outcome = _verify_swapped(wd, tmp_fd, name, read, ours)
        except BaseException as exc:
            # 入れ替わった後に止まったら（`data` が新しい inode でない）、外れた側を消さずに残す
            if _holds_ours(tmp_fd, ours):
                raise
            kept_error = _swapped_kept(tmp_fd, name)
            raise kept_error from exc
        if outcome == "kept":
            kept_error = _swapped_kept(tmp_fd, name)
            raise kept_error from ContentChanged(name)
        if outcome == "swapped_back":
            raise ContentChanged(name)
    except BaseException as exc:
        # 一時の名前 `data` は、戻したときは新しい inode を指すので片付けで消す。
        # 外れた側を残すとき（`kept_error`）はディレクトリを消さずに記述子だけを閉じる
        if kept_error is None:
            _clean_after_failure(wd, tmp_fd, tmp, owned, exc)
        else:
            os.close(tmp_fd)
        raise
    # 公開できたときの一時の名前 `data` は外れた古い inode を指すので、片付けで消す
    _clean_swap_dir(wd, tmp_fd, tmp, owned, published=True)


def _clean_after_failure(wd: WorkDir, tmp_fd: int, tmp: str, owned: Optional[os.stat_result], failure: BaseException) -> None:
    """入れ替えの前か戻した後に失敗したときに、復旧用のディレクトリを片付ける。

    失敗が書き込みの失敗（`OSError`。短い書き込みの `RecordIncomplete` を含む）で、片付けも `OSError` で落ちたら、
    片付けの失敗と残ったディレクトリのパスを `failure` に添えて戻る（呼び手は `failure` を上げ直す）。
    ほかの失敗の後に片付けが落ちたときは、これまでどおり片付けの失敗を上げる。
    """
    if not isinstance(failure, OSError):
        _clean_swap_dir(wd, tmp_fd, tmp, owned, published=False)
        return
    try:
        _clean_swap_dir(wd, tmp_fd, tmp, owned, published=False)
    except OSError as cleanup:
        setattr(failure, _LEFT_ATTR, LeftBehind(wd.path / tmp, cleanup))


def recovery_dirname(name: str) -> str:
    """`name` を入れ替えるときの復旧用のディレクトリの名前（`wd` の直下）。名前の長さに依らないよう、名前のハッシュ値から作る。"""
    return f".ndf-swap-{hashlib.sha256(os.fsencode(name)).hexdigest()[:16]}"


class SwapBusy(EntryError):
    """`swap_lock` が、待ちの上限（上限の設定の `records.stamp-lock`）の間にロックを取れなかった。計画も復旧用のディレクトリも変えていない。"""

    def __init__(self, name: str, seconds: float) -> None:
        super().__init__(f"{name} をほかの実行が書き換えている（{seconds:g} 秒待っても終わらない）")
        self.name = name


# `swap_lock` の待ちの上限の方針
_LOCK_POLICY = "records.stamp-lock"
# 取り直す間隔（秒）
_LOCK_RETRY_SECONDS = 0.05


def lock_name(wd: WorkDir, name: str) -> str:
    """`wd` の `name` の書き換えと復旧を順に行うロックのファイルの名前（ロックの保存先の直下）。

    保存先は作業場所の外で、多くの作業場所の計画が並ぶので、`wd` の（デバイス, inode）と名前のハッシュ値から作る。
    """
    dev, ino = dir_id(wd)
    return f"swap-{hashlib.sha256(f'{dev}:{ino}:'.encode('ascii') + os.fsencode(name)).hexdigest()[:16]}.lock"


class SwapGuard:
    """`swap_lock` が取ったロックと、この実行（と片付けを終えずに止まった前の実行）が片付けを受け持つ復旧用のディレクトリ。

    受け持つのは、この実行が作ったか、中身を消し始めたディレクトリだけで、その（デバイス, inode）をロックのファイルに書いて
    おく（受け持ちの一覧）。強制終了しても一覧が残るので、次の実行は同じディレクトリだと確かめてから片付けられる。名前が同じでも inode の違う
    ディレクトリ（実行の途中に利用者が作ったものなど）は受け持たず、消さない。
    """

    def __init__(self, wd: WorkDir, name: str, fd: int, path: Optional[Path] = None) -> None:
        self._wd = wd
        self._name = name
        self._fd = fd
        # ロックのファイルのパス。一覧を書けなかったときに、どこの容量か上限を直せばよいかを知らせるために持つ
        self._path = path
        self._mine = _parse_marks(_read_fd(fd))

    def track(self, st: os.stat_result) -> None:
        """復旧用のディレクトリ `st` を受け持ちの一覧に載せる。ディレクトリを作った直後と、中身を消し始める前に呼ぶ。"""
        key = (st.st_dev, st.st_ino)
        if key not in self._mine:
            self._mine.add(key)
            self._save()

    def tracks(self, st: os.stat_result) -> bool:
        """復旧用のディレクトリ `st` が受け持ちの一覧にあるか（この実行か前の実行が作った、または中身を消し始めたか）。"""
        return (st.st_dev, st.st_ino) in self._mine

    def forget(self, st: os.stat_result) -> None:
        """復旧用のディレクトリ `st` を受け持ちの一覧から外す。`interrupted_swap` が有効な記録から入れ替えで外れた側と見分けたときに呼ぶ。"""
        key = (st.st_dev, st.st_ino)
        if key in self._mine:
            self._mine.discard(key)
            self._save()

    def settle(self) -> bool:
        """受け持つ空の復旧用のディレクトリを消し、片付け終えていないものだけを受け持ちの一覧に残す。受け持つものが残らなければ真。

        一覧から外すのは、名前が消えたか別の項目（ディレクトリでないもの・リンク・inode が一覧に無いディレクトリ）に置き換わったと
        確かめたときと、空のディレクトリを削除できたときである。
        状態を確かめられない（権限が無くて開けない・中を読めない・オーナーか権限が変わった）とき、中に項目があるとき、空の
        ディレクトリを削除できないときは一覧に残し、次の実行が同じディレクトリだと確かめてから消し直す。中に項目があるときは記録を
        読まない。記録から状態を見分けるのは `interrupted_swap` の 1 回だけで、その結果で一覧を更新する（片付けたら名前が消え、
        入れ替えで外れた側と見分けたら `forget` で外し、確かめられなければ残す）。
        """
        if not self._mine:
            return True
        dirname = recovery_dirname(self._name)
        try:
            fd = os.open(dirname, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=self._wd.fd)
        except OSError as exc:
            # 無い名前（ENOENT）と、ディレクトリでないもの（ENOTDIR）・リンク（ELOOP）への置き換えは、受け持つものが無いと分かる
            gone = exc.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP)
            left = set() if gone else set(self._mine)
        else:
            try:
                left = self._remove_owned(fd, dirname)
            finally:
                os.close(fd)
        if left != self._mine:
            self._mine = left
            self._save()
        return not left

    def _remove_owned(self, fd: int, dirname: str) -> set[tuple[int, int]]:
        """開いた復旧用のディレクトリが受け持つ空のものなら消す。消えずに残れば、その（デバイス, inode）を返す。

        受け持つ inode でも、オーナーか権限が変わっている・中を読めない・中に項目があるときは消さずに残す（中に項目があれば、
        一覧を更新するのは記録を読んだ `interrupted_swap` である）。
        """
        st = os.fstat(fd)
        key = (st.st_dev, st.st_ino)
        if key not in self._mine:
            return set()
        try:
            _tmp_owned(dirname, fd)
            if os.listdir(fd):
                return {key}
        except (EntryUnsafe, OSError):  # 確かめられないので一覧に残し、次の実行が確かめ直す
            return {key}
        with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 消せなければ一覧に残し、次の実行が消し直す
            _remove_opened_dir(self._wd, fd, dirname, st)
        return {key} if _same_inode(_lstat_or_none(self._wd, dirname), st) else set()

    def _save(self) -> None:
        with _naming(self._path) if self._path is not None else contextlib.nullcontext():
            os.ftruncate(self._fd, 0)
            os.pwrite(self._fd, b"".join(f"{dev} {ino}\n".encode("ascii") for dev, ino in sorted(self._mine)), 0)


def _parse_marks(data: bytes) -> set[tuple[int, int]]:
    """ロックのファイルの受け持ちの一覧（`<デバイス> <inode>` の行）を読む。形の違う行は読まない（読まなければ消さない側に倒れる）。"""
    marks: set[tuple[int, int]] = set()
    for line in data.split(b"\n"):
        parts = line.split()
        if len(parts) == 2 and all(part.isdigit() for part in parts):
            marks.add((int(parts[0]), int(parts[1])))
    return marks


@contextlib.contextmanager
def swap_lock(wd: WorkDir, name: str, locks: Path) -> Iterator[SwapGuard]:
    """`wd` の `name` の書き換えと復旧を、ほかのプロセスと順に行うための排他のロック（`flock`。プロセスが終わると外れる）。

    ほかの実行の入れ替えの途中にある復旧用のディレクトリを、止まった残りと読み違えて消さないためにある。
    復旧用のディレクトリは名前ごとに決まるので、ロックも名前ごとに分け、別の名前の書き換えを待たせない。
    ロックのファイルは、作業場所の外の保存先 `locks` に置く。同じ計画を書き換える実行がすべて同じロックを取るよう、呼び手は
    環境変数で変わらない保存先を渡す（`requirements_cmd.lock_place`）。`wd` は `check_unshared` を通るので、名前を作れるのは
    `wd` のオーナーだけで、そのオーナーの保存先のロックで足りる。
    ロックのファイルは呼んだ利用者だけが開ける `open_lock` で開く（保存先を読めるだけの利用者が、同じロックを取って
    書き換えを止められないようにする）。取れない・待つ間に名前が消えたときは上限の設定の `records.stamp-lock` の秒まで
    取り直し、それでも取れなければ `SwapBusy`。
    渡す `SwapGuard` は、この実行が作ったか中身を消し始めた復旧用のディレクトリの（デバイス, inode）を、ロックのファイルの
    受け持ちの一覧に書く（`replace_unchanged`・`interrupted_swap`・`drop_interrupted` に渡す）。取ったときと抜けるときに、一覧にある空の
    ディレクトリを消す（`SwapGuard.settle`）。受け持つものが残らなければ、ロックを持ったままファイルを消す。消せなかった
    空のディレクトリか、`interrupted_swap` がまだ見分けていない中身のあるディレクトリが残れば、一覧を書いたファイルを残し、
    次の実行が片付ける。消される前のファイルを開いて待っていた実行は、
    ロックを取った後に名前がまだ同じファイルを指すかを確かめ、違えば開き直す。
    """
    limit = limits.seconds(_LOCK_POLICY)
    retrying = tenacity.Retrying(
        stop=tenacity.stop_after_delay(limit),
        wait=tenacity.wait_fixed(_LOCK_RETRY_SECONDS),
        retry=tenacity.retry_if_result(lambda got: got is None),
        retry_error_callback=lambda state: None,
    )
    with open_or_create(locks) as place:
        check_unshared(place)
        lock = lock_name(wd, name)
        fd = retrying(_lock_once, place, lock)
        if fd is None:
            raise SwapBusy(name, limit)
        # 一覧を読めずに落ちたら None のままで、ロックのファイルを消さない（前の実行の一覧を次の実行へ残す）
        guard: Optional[SwapGuard] = None
        try:
            guard = SwapGuard(wd, name, fd, place.path / lock)
            guard.settle()
            yield guard
        finally:
            _release(place, lock, fd, guard)


def _release(place: WorkDir, lock: str, fd: int, guard: Optional[SwapGuard]) -> None:
    """受け持つ空の復旧用のディレクトリを片付け、残らなければロックのファイルを消し、最後に記述子を閉じてロックを外す。

    確かめられなかったときは、一覧を書いたファイルを残す（次の実行が一覧から片付ける）。
    """
    try:
        with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 確かめられなければ一覧を残し、次の実行が片付ける
            if guard is not None and guard.settle() and _same_inode(_lstat_or_none(place, lock), os.fstat(fd)):
                os.unlink(lock, dir_fd=place.fd)
    finally:
        os.close(fd)  # 閉じるとロックも外れる


def _lock_once(wd: WorkDir, lock: str) -> Optional[int]:
    """ロックのファイルを開いて 1 回だけ排他のロックを試み、取れて名前がまだそのファイルを指せば記述子を返す。違えば None。

    None のときは記述子を閉じる（ほかの実行が持っている、または待つ間に消された前のファイルだった）。名前があると確かめてから
    開くまでに、先に持っていた実行がロックのファイルを消したときも None（呼び手が残りの待ち時間の中で開き直す）。
    """
    try:
        fd = open_lock(wd, lock)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 先の実行が抜けるときに消した。呼び手が開き直す
        return None
    keep = False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:  # noqa: NDF401 ファイル: ほかの実行が持っている。呼び手が間を空けて取り直す
            return None
        keep = _same_inode(_lstat_or_none(wd, lock), os.fstat(fd))
        return fd if keep else None
    finally:
        if not keep:
            os.close(fd)


def _record_head(name: str) -> bytes:
    """復旧用のディレクトリの記録の先頭部分（NDF が作ったことを示す先頭行と、入れ替える名前の行）。書くときも見分けるときもこれを使う。"""
    return _HEADER + os.fsencode(name) + b"\n"


def _inode_line(st: os.stat_result) -> bytes:
    return f"{st.st_dev} {st.st_ino}\n".encode("ascii")


def _write_record(tmp_fd: int, text: bytes, *, create: bool, at: Path) -> None:
    """復旧用のディレクトリの記録（パスは `at`）を作る（`create`）か、行を足す。1 回の `write` で書く。

    書けた長さが `text` に足りなければ `RecordIncomplete` を上げ、入れ替えへ進まない（呼び手の後始末が準備中の出力として消す）。
    短い書き込みのまま入れ替えると、後始末の前に止まったとき、打ち直しても途中で切れた記録として止まり続けるためである。
    """
    flags = os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC | (os.O_CREAT | os.O_EXCL if create else os.O_APPEND)
    with _naming(at):
        fd = os.open(_RECORD, flags, 0o600, dir_fd=tmp_fd)
        try:
            written = os.write(fd, text)
        finally:
            os.close(fd)
    if written != len(text):
        raise RecordIncomplete(written, len(text), at)


def _clean_swap_dir(wd: WorkDir, tmp_fd: int, tmp: str, owned: Optional[os.stat_result], *, published: bool) -> None:
    """復旧用のディレクトリを `data`・記録・ディレクトリの順に片付け、最後に記述子を閉じる。

    記録を `data` より後に消すので、間で止まっても、残ったディレクトリは打ち直したときに見つかって片付く。
    確かめを通っていない（`owned` が None の）ディレクトリは消さない。公開した後の失敗は上げない
    （`worker_paths._clean_tmp` と同じく、上げると呼び手は書き込みが起きなかったと読み違える）。
    """
    try:
        if owned is not None:
            if published:
                with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 公開済み。残りは打ち直したときに片付く
                    _empty_and_remove(wd, tmp_fd, tmp, owned)
            else:
                _empty_and_remove(wd, tmp_fd, tmp, owned)
    finally:
        os.close(tmp_fd)


def _empty_and_remove(wd: WorkDir, tmp_fd: int, tmp: str, owned: os.stat_result) -> None:
    for part in ("data", _RECORD):
        with contextlib.suppress(FileNotFoundError):  # noqa: NDF402 ファイル: 無い名前は消すものが無い
            os.unlink(part, dir_fd=tmp_fd)
    _remove_opened_dir(wd, tmp_fd, tmp, owned)


def _verify_swapped(wd: WorkDir, tmp_fd: int, name: str, read: _Read, ours: os.stat_result) -> Literal["published", "swapped_back", "kept"]:
    """入れ替えた後に、外れた側（一時の名前 `data`）が読んだときのままかを確かめ、違えば入れ替えを戻す。

    読んだときのままで、名前がまだ新しい inode を指すなら `published`。違っていて戻せたら `swapped_back`（`data` は新しい
    inode）。名前がもう新しい inode を指さない（外れた側が読んだときのままでも、入れ替えた後に別のファイルを名前へ移す
    保存が入った）、または戻した後の `data` が新しい inode でなければ `kept`（`data` に残したものを上書きしない）。
    名前は最後に確かめ、成功を返してから名前が変わるまでの間を短くする。
    """
    moved = os.stat("data", dir_fd=tmp_fd, follow_symlinks=False)
    unchanged = _same_inode(moved, read.st) and _still_as_read(read)
    if not _same_inode(_lstat_or_none(wd, name), ours):
        return "kept"
    if unchanged:
        return "published"
    _exchange(tmp_fd, "data", wd.fd, name)
    back = os.stat("data", dir_fd=tmp_fd, follow_symlinks=False)
    return "swapped_back" if _same_inode(back, ours) else "kept"


def _holds_ours(tmp_fd: int, ours: os.stat_result) -> bool:
    """一時の名前 `data` がまだ新しい inode を指すか（入れ替わっていないか）。確かめられなければ偽（残す側へ倒す）。"""
    with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 確かめられなければ外れた側を消さずに残す
        return _same_inode(os.stat("data", dir_fd=tmp_fd, follow_symlinks=False), ours)
    return False


def _same_inode(a: Optional[os.stat_result], b: os.stat_result) -> bool:
    return a is not None and (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def _still_as_read(read: _Read) -> bool:
    """開いた inode の中身・所有者・グループ・モード・更新時刻が読んだときのままで、拡張 ACL が付いていないか。

    名前の入れ替えは inode の変更時刻（ctime）を変えるので、ctime では比べない。所有者・グループ・モードと ACL の有無を
    個別に比べ、権限を絞った・広げた変更を見落とさない（読んだときに拡張 ACL があれば `_fill_data` が置き換えを拒む）。
    中身も読み直すのは、更新時刻の刻みが粗いファイルシステムでは、同じ刻みの中の同じ大きさの上書きを更新時刻と大きさで
    見分けられないためである（理由と代わりの案は詳細設計の `stamp_plan` の「読み取りの回数」）。
    """
    now = os.fstat(read.fd)
    fields = ("st_uid", "st_gid", "st_mode", "st_size", "st_mtime_ns")
    if any(getattr(now, f) != getattr(read.st, f) for f in fields) or has_acl(read.fd):
        return False
    return _read_fd(read.fd) == read.data


def _swapped_kept(tmp_fd: int, name: str) -> RetiredKept:
    """外れた側（一時の名前 `data`）を残したことを、回収先のパスと一緒に知らせる例外。"""
    where = _tmp_location(tmp_fd)
    return RetiredKept([(name, where / "data" if where is not None else None)])


def _read_fd(fd: int) -> bytes:
    """開いた記述子の中身を先頭から読む（位置を動かさない `pread`。読む位置は読んだ長さを足して進める）。"""
    chunks: list[bytes] = []
    at = 0
    while chunk := os.pread(fd, 1 << 16, at):
        chunks.append(chunk)
        at += len(chunk)
    return b"".join(chunks)


class InterruptedSwap(NamedTuple):
    """途中で止まった `replace_unchanged` が残した、入れ替えで外れた側（`data`）。`dirname` は復旧用のディレクトリ。

    `kind` が `swapped` なら `data` は入れ替えで外れた計画で、`data` にその中身が入る。`unknown` なら NDF が作った形と
    確かめられないディレクトリで、`data` は None。どちらも消すかは呼び手が決める（`unknown` は消さずに知らせる）。
    """

    dirname: str
    path: Path
    data: Optional[bytes]
    kind: Literal["swapped", "unknown"] = "swapped"


def interrupted_swap(wd: WorkDir, name: str, *, guard: Optional[SwapGuard] = None) -> Optional[InterruptedSwap]:
    """`name` の復旧用のディレクトリを 1 つだけ開いて調べ、照らす要るものがあれば返す。無い・自分で片付けたなら None。

    呼び手は `swap_lock` を持ったまま呼び、受け取った `guard` を渡す（ほかの実行の入れ替えの途中のものを、止まった残りと
    読み違えないため。中身を消し始める前に、そのディレクトリを `guard` の受け持ちの一覧へ載せる。`swapped` で返すときは、
    有効な記録が残るので一覧から外す。`unknown` のときは一覧を変えない）。中身のあるディレクトリを一覧に残すか外すかを記録から決めるのは、ここだけである。
    `wd` の直下を列挙せず、名前から決まる 1 つの場所だけを見る。NDF が作ったと示す記録があり、次の形の残りは、失う編集が
    無いので消して None を返す。記録が NDF の先頭行と `name` までで止まっている（`data` を作った直後に止まった）。
    ただし記録が先頭行を書き終えていない（空を含む）ときは、NDF が作ったと記録から分からないので、ディレクトリの inode が
    `guard` の受け持ちの一覧にあるときだけ消し、無ければ `unknown` にする。
    記録の inode の行があり、`data` が無いか記録の inode のまま（入れ替えの前か戻した後に止まった）。
    inode の行が短い書き込みで切れていて、ディレクトリの inode が `guard` の受け持ちの一覧にあり、`data` が無いか、
    `data` の inode の行が切れた行で始まる（短い書き込みの後の片付けが終わらなかった）。
    `data` が記録の inode と違えば、入れ替えで外れた計画なので `swapped` で返す。オーナーが違う・リンク・記録が無い・
    記録が読めない・記録とほかの名前があるなど、NDF が作った形と確かめられなければ、何も消さずに `unknown` で返す。
    中身の無いディレクトリも、作ったのが NDF か利用者かを見分ける記録が無いので `unknown` にする。NDF の実行が
    ディレクトリを作ってから記録を書くまでの間と、記録を消してからディレクトリを消すまでの間に止まって残した空のディレクトリは、
    `swap_lock` がロックのファイルの受け持ちの一覧（デバイス, inode）から見分けて先に片付けるので、ここへは届かない。
    """
    dirname = recovery_dirname(name)
    path = wd.path / dirname
    if _lstat_or_none(wd, dirname) is None:
        return None
    unknown = InterruptedSwap(dirname, path, None, "unknown")
    with _opened_tmp(wd, dirname) as opened:
        if opened is None:
            return unknown
        fd, owned = opened
        parts = set(os.listdir(fd))
        state = _left_state(fd, parts, _record_head(name), tracked=guard is not None and guard.tracks(owned))
        if state == "unknown":
            # 受け持ちの一覧にあれば残す（利用者が足された項目を取り除いた後に、空のディレクトリを片付けられるようにする）
            return unknown
        if state == "swapped":
            if guard is not None:
                guard.forget(owned)  # 有効な記録が残るので、次の実行もここで見分けられる
            return InterruptedSwap(dirname, path / "data", _read_plain(fd, "data"))
        if guard is not None:
            guard.track(owned)
        _empty_and_remove(wd, fd, dirname, owned)
    return None


def drop_interrupted(wd: WorkDir, left: InterruptedSwap, *, guard: Optional[SwapGuard] = None) -> bool:
    """`interrupted_swap` が `swapped` で返した復旧用のディレクトリを、`data`・記録・ディレクトリの順に消す。消し終えたら真。

    呼び手が、残りに失う編集が無いと照らした後に、`swap_lock` の `guard` を渡して呼ぶ（中身を消し始める前に受け持ちの一覧へ載せる）。`unknown` は NDF が作ったと確かめられないので消さずに偽を返す。
    照らした後に状態が変わっていれば（開き直せない・記録が無い・ほかの名前が足された・`data` の中身が照らした `left.data`
    と違う）、消さずに偽を返す。偽のとき、呼び手は残りを片付けたと扱わずに止まる（照らしていない中身を消さないため）。
    """
    if left.kind != "swapped":
        return False
    with _opened_tmp(wd, left.dirname) as opened:
        if opened is None:
            return False
        fd, owned = opened
        parts = set(os.listdir(fd))
        if not parts <= _PARTS or _read_plain(fd, _RECORD) is None or _read_plain(fd, "data") != left.data:
            return False
        if guard is not None:
            guard.track(owned)
        _empty_and_remove(wd, fd, left.dirname, owned)
    return _lstat_or_none(wd, left.dirname) is None


def _left_state(fd: int, parts: set[str], head: bytes, *, tracked: bool) -> Literal["prepared", "swapped", "unknown"]:
    """復旧用のディレクトリ `fd` の記録と `data` から、どこで止まったかを決める（`interrupted_swap`）。

    `prepared` は入れ替えの前か戻した後（`data` は準備した出力か無い）、`swapped` は入れ替えで外れた計画が `data` にある。
    記録が NDF の先頭行を書き終えていない（空を含む）ときは、作ったのが NDF か利用者かを記録から見分けられないので、
    ディレクトリの inode が受け持ちの一覧にある（`tracked`）ときだけ `prepared` にする。
    inode の行が改行で終わらない（短い書き込みで切れた）ときは、入れ替えは inode の行を書き終えてから行うので、
    `data` は無いか準備中の出力で、失う編集は無い。受け持ちの一覧で NDF が作ったと確かめられ、`data` が無いか、
    `data` の inode の行が切れた行で始まるときだけ `prepared` にする。
    """
    record = _read_plain(fd, _RECORD)
    if not parts <= _PARTS or record is None:
        return "unknown"
    if len(record) <= len(head):
        # 記録を書き終える前か、inode の行を足す前に止まった。`data` を作るのは記録の先頭行を書いた後である
        if not record.startswith(_HEADER) and not tracked:
            return "unknown"
        complete = record == head
        return "prepared" if head.startswith(record) and (complete or "data" not in parts) else "unknown"
    line = record[len(head) :]
    if not record.startswith(head):
        return "unknown"
    if not line.endswith(b"\n"):
        # `data` があるときは、その inode の行が切れた行で始まるときだけ NDF が作った準備中の出力とみなす
        if not tracked or not _INODE_PREFIX.fullmatch(line):
            return "unknown"
        cut = _lstat_at(fd, "data")
        return "prepared" if cut is None or (stat.S_ISREG(cut.st_mode) and _inode_line(cut).startswith(line)) else "unknown"
    if line.count(b"\n") != 1:
        return "unknown"
    data_st = _lstat_at(fd, "data")
    if data_st is None or line == _inode_line(data_st):
        return "prepared"
    return "swapped" if stat.S_ISREG(data_st.st_mode) else "unknown"


def _lstat_at(dir_fd: int, part: str) -> Optional[os.stat_result]:
    try:
        return os.stat(part, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無い名前は None
        return None


@contextlib.contextmanager
def _opened_tmp(wd: WorkDir, entry: str):  # noqa: ANN202 contextmanager
    """`wd` の直下の `entry` を、リンクをたどらずにディレクトリとして開き、呼んだ利用者だけの持ち物なら（記述子, stat）を渡す。違えば None。"""
    try:
        fd = os.open(entry, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=wd.fd)
    except OSError:  # ディレクトリでない・リンク・消えた名前は残りでない
        yield None
        return
    try:
        try:
            owned = _tmp_owned(entry, fd)
        except EntryUnsafe:  # ほかの利用者の持ち物は残りとして扱わない
            yield None
            return
        yield fd, owned
    finally:
        os.close(fd)


def _read_plain(dir_fd: int, part: str) -> Optional[bytes]:
    """開いたディレクトリの直下の通常のファイル `part` の中身。無い・リンク・通常のファイルでなければ None。"""
    try:
        # 名前付きパイプを開いて待たないよう O_NONBLOCK で開き、通常のファイルだけを読む
        fd = os.open(part, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dir_fd)
    except OSError:  # noqa: NDF401 ファイル: 無い・リンクの名前は読まない
        return None
    try:
        return _read_fd(fd) if stat.S_ISREG(os.fstat(fd).st_mode) else None
    finally:
        os.close(fd)
