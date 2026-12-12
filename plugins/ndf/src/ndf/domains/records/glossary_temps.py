"""用語集の書き込みの一時ファイルを作り、強制終了で残ったものを片付ける（#2884）。

名前の形や pid だけでは、NDF が作ったファイルだと証明できない。そこで、一時ファイルを作る前後に、入れるディレクトリの実体と、
名前と、作った実体を見分ける値を、記録 `<id>.jsonl` に書く。記録は、利用者ごとの状態の保存先（表 `locations` の行
`glossary-writes`）の下の、作る時から作成者だけが書けるディレクトリ `own/` に置く。片付けるのは、`own/` が作成者だけのものだと
確かめられ、記録と実体が一致するものだけである。`own/` は確かめた実体を持ち続け、記録・ロックの読み書きと削除をその中で行う。

書いている間は隣の `<id>.lock` を持つ。ロックはプロセスが終わると OS が放すので、再起動やコンテナの作り直しの後でも、書き手が
もういないことが分かる。
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import secrets
import socket
import stat
import struct
import sys
import time
from collections.abc import Iterable
from pathlib import Path
from types import TracebackType
from typing import IO, Any, Optional

from ndf.core import places
from ndf.domains.records import glossary_access as access

# 一時ファイルの名前。この形の判定は `is_temp` だけが持つ。乱数は 128 ビットで、ほかの誰かの名前と重ならない
_TEMP = re.compile(r"\.tmp-\d+-[0-9a-f]{32}\.tmp")
# 書いた先のディレクトリが見えない記録（作業場所を消した・別のパスで見ている）を残す期間
_KEEP_UNSEEN_SECONDS = 30 * 24 * 60 * 60
# 記録とロックを入れる、作成者だけが書けるディレクトリ（`glossary-writes` の下）
_OWN = "own"

# 記録の 1 件のキー（入れるディレクトリの（ボリューム、番号）、名前）と、値（ディレクトリのパス、実体を見分ける値）
Key = tuple[tuple[int, int], str]
Made = dict[Key, tuple[str, Optional[dict[str, Any]]]]
# 呼び元が読んだディレクトリ: 実体（ボリューム、番号） → （パス、一時ファイルの名前）
Wanted = dict[tuple[int, int], tuple[Path, set[str]]]


def is_temp(name: str) -> bool:
    """`temp_name` が作る一時ファイルの名前（`.tmp-<pid>-<32 文字の乱数>.tmp`）の形か。"""
    return _TEMP.fullmatch(name) is not None


def temp_name() -> str:
    """新しい一時ファイルの名前。pid は人が見分けるためのもので、片付けの判断には使わない。"""
    return f".tmp-{os.getpid()}-{secrets.token_hex(16)}.tmp"


def remove_temps(paths: Iterable[Path]) -> None:
    """自分が作った一時ファイルを消す。消せないものがあっても残りを消し、呼び元の例外を隠さない。"""
    for path in paths:
        with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 消せない一時ファイルは記録に残り、次の書き込みで消す
            path.unlink()


def _remove_dir(path: Path) -> None:
    with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 消せないディレクトリは記録に残り、次の書き込みで消す
        path.rmdir()


def _write_log_dir(prepare: bool) -> Path:
    """記録とロックを入れるディレクトリ。`prepare` なら、無ければ作る時から作成者だけにして作る。"""
    try:
        base = (places.prepare if prepare else places.resolve)("glossary-writes", Path.cwd())
    except places.PlaceError as exc:
        raise OSError(None, f"一時ファイルの記録の保存先を使えない: {exc}") from exc
    own = base / _OWN
    if prepare:
        access.make_private_dir(own)
    return own


def _dir_key(path: Path) -> tuple[int, int]:
    info = os.stat(path)
    return info.st_dev, info.st_ino


def _lock_record(own: access.PrivateDir, name: str) -> Optional[int]:
    """確かめた `own` の中のロックのファイルを、待たずに排他で取る。取れなければ `None`。

    ライブラリ filelock はパスで開くので、確かめた実体の中で開くことができない。そこで、filelock と同じ OS の排他
    （POSIX は `flock`、Windows は `msvcrt.locking` の 1 バイト）を、確かめた実体の中で開いた記述子に掛ける。
    """
    fd = own.open(name, os.O_RDWR | os.O_CREAT, 0o600)
    if _lock_fd(fd):
        return fd
    os.close(fd)
    return None


def _lock_fd(fd: int) -> bool:
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)  # type: ignore[attr-defined]
        else:
            import fcntl

            from ndf.core.durable_locks import try_flock  # fcntl の無い Windows では読み込めない

            return try_flock(fd, fcntl.LOCK_EX)
    except OSError:  # noqa: NDF401 ファイル: ほかのプロセスが持っている。取れなかったことを False で表す
        return False
    return True


def _unlock(fd: int) -> None:
    """ロックを放して記述子を閉じる（閉じれば OS が放す）。"""
    os.close(fd)


def _unlink_in(own: access.PrivateDir, name: str) -> None:
    with contextlib.suppress(FileNotFoundError):  # noqa: NDF402 ファイル: 先にほかの片付けが消した
        own.unlink(name)


class WriteLog:
    """1 回の書き込みが作る一時ファイルの記録。`with` の間だけ `create` で作れる。終わりに残りが無ければ記録を消す。

    記録とロックは、作成者だけが書けると確かめた `own/` の実体の中に作る。確かめられなければ記録を書かない
    （ほかの利用者が書き換えられる記録を、片付けの根拠にしないため）。
    """

    def __enter__(self) -> "WriteLog":
        own_path = _write_log_dir(prepare=True)
        self._id = secrets.token_hex(8)
        self._path = own_path / f"{self._id}.jsonl"
        self._made: Made = {}
        self._file: Optional[IO[str]] = None
        self._lock: Optional[int] = None
        self._own = access.open_private_dir(own_path)
        if self._own is None:
            return self
        try:
            self._lock = _lock_record(self._own, f"{self._id}.lock")
            if self._lock is None:
                raise OSError(None, f"書き込みの記録のロックを取れない: {self._path}")
            # Windows は作成者だけの DACL を渡して作る（`PrivateDir.open`）
            fd = self._own.open(self._path.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            self._file = os.fdopen(fd, "w", encoding="ascii")
            self._write({"pid": os.getpid(), "scope": _pid_scope(), "start": _process_start(os.getpid())})
        except BaseException:
            self._close(finished=True)
            raise
        return self

    def __exit__(self, kind: Optional[type[BaseException]], exc: Optional[BaseException], tb: Optional[TracebackType]) -> None:
        if self._file is not None:
            self._file.close()
        self._close(finished=not _any_left(self._made, old=False))

    def _close(self, finished: bool) -> None:
        if self._own is None:
            return
        if finished and self._file is not None:
            _unlink_in(self._own, self._path.name)
        if self._lock is not None:
            _unlock(self._lock)
            if finished:
                _unlink_in(self._own, f"{self._id}.lock")
        self._own.close()

    def _write(self, line: dict[str, Any]) -> None:
        if self._file is None:
            return
        self._file.write(json.dumps(line) + "\n")
        self._file.flush()

    def _note(self, key: tuple[int, int], path: Path, ident: Optional[dict[str, Any]]) -> None:
        """作る前は `ident` を `None` で、作った後は実体を見分ける値で記録する。`None` のままのものは、作れたと証明できないので消さない。"""
        self._made[(key, path.name)] = (os.path.abspath(path.parent), ident)
        self._write({"dir": os.path.abspath(path.parent), "key": list(key), "name": path.name, "id": ident})

    def _forget(self, key: tuple[int, int], path: Path) -> None:
        self._made.pop((key, path.name), None)
        self._write({"key": list(key), "name": path.name, "made": False})

    def create(self, dest: Path, restricted: bool) -> tuple[int, Path]:
        """書く先と同じディレクトリへ一時ファイルを新しく作る。名前が既にあれば、そのファイルに触らず別の名前で作り直す。

        `restricted` なら、作った時点から作成者だけが開ける。後から権限を絞っても、先に開かれた記述子は読めるままだからである。
        """
        key = _dir_key(dest.parent)
        clash: Optional[FileExistsError] = None
        for _ in range(100):
            tmp = dest.with_name(temp_name())
            try:
                return self._open(key, tmp, restricted), tmp
            except FileExistsError as exc:
                self._forget(key, tmp)
                clash = exc
        raise clash or FileExistsError(dest)

    def _open(self, key: tuple[int, int], tmp: Path, restricted: bool) -> int:
        if restricted and sys.platform == "darwin":
            return self._open_in_holder(key, tmp)
        self._note(key, tmp, None)
        fd = access.open_restricted(tmp) if restricted else os.open(tmp, access.CREATE_FLAGS, 0o666)
        try:
            self._note(key, tmp, access.entry_identity(fd))
        except BaseException:
            os.close(fd)
            remove_temps([tmp])
            raise
        return fd

    def _open_in_holder(self, key: tuple[int, int], tmp: Path) -> int:
        """macOS: 引き継ぐ ACL はモードビットで抑えられない。ACL を外した作成者だけのディレクトリの中で作り、外にも名前を付ける。

        後始末で消すのは、このプロセスが作るのに成功したものだけである。ACL を外す前に、ほかの利用者が入れるディレクトリへ
        同じ名前のファイルを置いていても、そのファイルは消さない。
        """
        holder = tmp.with_name(temp_name())
        inner = holder / tmp.name
        self._note(key, holder, None)
        try:
            os.mkdir(holder, 0o700)
        except FileExistsError:
            self._forget(key, holder)
            raise
        made_inner = False
        try:
            hfd = os.open(holder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                hid = access.entry_identity(hfd)
            finally:
                os.close(hfd)
            self._note(key, holder, hid)
            hkey = (hid["dev"], hid["ino"])
            access.set_acl_darwin(holder, None)
            self._note(hkey, inner, None)
            fd = access.open_restricted(inner)
            made_inner = True
            try:
                ident = access.entry_identity(fd)
                self._note(hkey, inner, ident)
                self._note(key, tmp, ident)
                os.link(inner, tmp)  # rename と違い、同じ名前が既にあれば上書きせずに失敗する
            except BaseException:
                os.close(fd)
                raise
        finally:
            if made_inner:
                remove_temps([inner])
            _remove_dir(holder)
        return fd


def sweep_temps(listings: Iterable[tuple[Iterable[str], Path]]) -> None:
    """強制終了で残った NDF の一時ファイルを消す。`listings` は、呼び元が読んだ（名前の一覧、ディレクトリ）の並び。

    1 回の書き込みで 1 度だけ呼び、記録の一覧を 1 度だけ読む。書き手がもういない記録に載り、入れるディレクトリの実体と
    一時ファイルの実体の両方が記録と一致するものだけを消す（`_remove_recorded_temp`）。記録に無いもの・違う実体に替わったもの・作れたと
    証明できないもの、記録の保存先が作成者だけのものだと確かめられないときは、何も消さない。記録の保存先は、確かめた
    実体を最後まで持ち続け、記録の一覧・ロック・読み込み・削除をすべてその中で行う。
    """
    wanted = _temps_by_dir(listings)
    own = access.open_private_dir(_write_log_dir(prepare=False))
    if own is None:
        return
    try:
        found = {Path(name).stem for name in own.listdir() if name.endswith((".jsonl", ".lock"))}
        for name in sorted(found):
            _sweep_record(own, name, wanted)
    finally:
        own.close()


def _temps_by_dir(listings: Iterable[tuple[Iterable[str], Path]]) -> Wanted:
    wanted: Wanted = {}
    for names, directory in listings:
        key = _existing_dir_key(directory)
        if key is not None:
            wanted.setdefault(key, (directory, set()))[1].update(name for name in names if is_temp(name))
    return wanted


def _existing_dir_key(path: Path) -> Optional[tuple[int, int]]:
    try:
        return _dir_key(path)
    except FileNotFoundError:  # noqa: NDF401 ファイル: まだ無いディレクトリには片付けるものが無い
        return None


def _sweep_record(own: access.PrivateDir, name: str, wanted: Wanted) -> None:
    lock = _lock_record(own, f"{name}.lock")
    if lock is None:  # 書き手が生きている
        return
    try:
        finished = _settle_record(own, f"{name}.jsonl", wanted)
        if finished:
            _unlink_in(own, f"{name}.jsonl")
    finally:
        _unlock(lock)
    if finished:
        _unlink_in(own, f"{name}.lock")


def _owned_record(info: os.stat_result) -> bool:
    """記録が、作成者の通常ファイルで、ほかの名前からたどれないか。Windows は保存先の DACL が保証する。"""
    if os.name == "nt":
        return True
    return stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1


def _settle_record(own: access.PrivateDir, name: str, wanted: Wanted) -> bool:
    """書き手のいない記録の一時ファイルを消す。記録がもう要らなければ True。"""
    try:
        fd = own.open(name, os.O_RDONLY)
    except FileNotFoundError:  # noqa: NDF401 ファイル: ロックだけが残った。記録はもう要らない
        return True
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(f.fileno())
        if not _owned_record(info):
            return False
        head, made = _read_record(f.read().decode("ascii", errors="replace"))
    if _writer_may_live(head):
        return False
    for (key, temp), (_, ident) in made.items():
        if key in wanted and temp in wanted[key][1]:
            _remove_recorded_temp(wanted[key][0], key, temp, ident, made)
    return not _any_left(made, old=time.time() - info.st_mtime > _KEEP_UNSEEN_SECONDS)


def _read_record(text: str) -> tuple[dict[str, Any], Made]:
    """記録の 1 行目と、作った（作ろうとした）一時ファイル。書きかけの行と、形の違う行から後は読まない。"""
    head: dict[str, Any] = {}
    made: Made = {}
    for i, raw in enumerate(text.splitlines()):
        try:
            line = json.loads(raw)
            if i == 0:
                head = line
                continue
            key = ((int(line["key"][0]), int(line["key"][1])), str(line["name"]))
            if "id" in line:
                made[key] = (str(line["dir"]), line["id"])
            else:
                made.pop(key, None)
        except (ValueError, KeyError, TypeError, IndexError):
            break
    return head, made


def _any_left(made: Made, old: bool) -> bool:
    """記録を残す必要のある一時ファイルが 1 つでもあるか。

    記録した実体が残っていれば残す。確かめられないもの（作れたと証明できない・読めない・ほかの利用者が名前を変えられる
    場所にある）と、ディレクトリが見えないものは、記録が `old` になるまで残す。macOS の入れるディレクトリの中のものは、
    入れるディレクトリと一緒に判定する。
    """
    holders = {(ident["dev"], ident["ino"]) for _, ident in made.values() if ident}
    for (key, name), (where, ident) in made.items():
        if key in holders:
            continue
        state = _temp_state(Path(where), key, name, ident)
        if state == "ours" or (state != "gone" and not old):
            return True
    return False


def _temp_state(where: Path, key: tuple[int, int], name: str, ident: Optional[dict[str, Any]]) -> Optional[str]:
    """`where` の `name` が `gone`・`ours`（記録した実体で、消せる）・`unknown` のどれか。`where` が記録したディレクトリでなければ `None`。"""
    if os.name == "nt":
        return access.check_windows(where / name, ident, delete=False) if _is_same_holder(where, key) else None
    dfd = _open_dir(where, key)
    if dfd is None:
        return None
    try:
        state, _ = _probe_temp(dfd, name, ident)
        return "unknown" if state == "ours" and access.others_can_rename(dfd) else state
    finally:
        os.close(dfd)


def _is_same_holder(path: Path, key: tuple[int, int]) -> bool:
    try:
        return _dir_key(path) == key
    except OSError:  # noqa: NDF401 ファイル: 見えないディレクトリは記録したものと違う
        return False


def _open_dir(path: Path, key: tuple[int, int]) -> Optional[int]:
    """`path` のディレクトリを開き、記録したディレクトリの実体（ボリュームと番号）なら記述子を返す。"""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:  # noqa: NDF401 ファイル: 開けないディレクトリは記録したものと確かめられない
        return None
    info = os.fstat(fd)
    if (info.st_dev, info.st_ino) != key:
        os.close(fd)
        return None
    return fd


def _probe_temp(dfd: int, name: str, ident: Optional[dict[str, Any]]) -> tuple[str, Optional[dict[str, Any]]]:
    """POSIX: `dfd` の中の `name` を開かずに調べ、`gone`・`ours`・`unknown` と、調べた値を返す。

    `ours` は、ボリューム・番号・作成時刻・所有者が記録と一致する通常ファイルかディレクトリである。作れたと記録できなかった
    もの（`ident` が `None`）と、作成時刻を持たないファイルシステムのものは、番号の再利用と見分けられないので `unknown`。
    """
    try:
        now = access.temp_identity_at(dfd, name)
    except OSError:  # 調べられないものは確かめられない
        return "unknown", None
    if now is None:
        return "gone", None
    if ident is None:
        return "unknown", now
    mode = now["mode"]
    if (
        (now["dev"], now["ino"]) != (ident["dev"], ident["ino"])
        or now["uid"] != os.getuid()
        or not (stat.S_ISREG(mode) or stat.S_ISDIR(mode))
    ):
        return "gone", now
    if ident.get("birth") is None or now["birth"] is None:
        return "unknown", now
    return ("ours" if (now["birth"], now["uid"]) == (ident["birth"], ident["uid"]) else "gone"), now


def _remove_recorded_temp(directory: Path, key: tuple[int, int], name: str, ident: Optional[dict[str, Any]], made: Made) -> None:
    """`directory` が記録したディレクトリの実体なら、その中の `name` を、記録した実体だと確かめてから消す。

    POSIX の削除は名前で行うので、確かめた後に名前を差し替えられない場所（ほかの利用者が名前を変えられないディレクトリ）
    でだけ消す。Windows は、確かめたハンドルのまま消す。
    """
    if os.name == "nt":  # Windows では macOS の入れるディレクトリを使わない
        if _is_same_holder(directory, key):
            access.check_windows(directory / name, ident, delete=True)
        return
    dfd = _open_dir(directory, key)
    if dfd is None:
        return
    try:
        if not access.others_can_rename(dfd):
            _remove_at(dfd, name, ident, made)
    finally:
        os.close(dfd)


def _remove_at(dfd: int, name: str, ident: Optional[dict[str, Any]], made: Made) -> None:
    """名前を差し替えられないと確かめた `dfd` の中の `name` を、記録した実体なら消す。"""
    state, now = _probe_temp(dfd, name, ident)
    if state != "ours" or now is None or ident is None:
        return
    if stat.S_ISDIR(now["mode"]):
        _empty_holder(dfd, name, (ident["dev"], ident["ino"]), made)
    with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 消せないもの（空でないディレクトリを含む）は記録に残し、次の書き込みで消す
        if stat.S_ISDIR(now["mode"]):
            os.rmdir(name, dir_fd=dfd)
        else:
            os.unlink(name, dir_fd=dfd)


def _empty_holder(dfd: int, name: str, key: tuple[int, int], made: Made) -> None:
    """macOS の入れるディレクトリの中の、記録した実体だけを消す。中で名前を変えられるのは作成者だけなので、名前で消してよい。"""
    try:
        hfd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dfd)
    except OSError:  # noqa: NDF401 ファイル: 開けないディレクトリの中は消さない
        return
    try:
        st = os.fstat(hfd)
        if (st.st_dev, st.st_ino) != key or access.others_can_rename(hfd):
            return
        for (where, child), (_, child_id) in made.items():
            if where == key:
                _remove_at(hfd, child, child_id, {})
    finally:
        os.close(hfd)


def _writer_may_live(head: dict[str, Any]) -> bool:
    """pid が今と同じプロセスを指す範囲の記録なら、書き手のプロセスが無いと確かめられたときだけ False。ほかの範囲ではロックだけで決める。

    同じ pid でも、記録した起動の時刻と違えば、pid を再利用した別のプロセスなので、書き手はもういない。
    """
    if not head or head.get("scope") is None or head["scope"] != _pid_scope():
        return False
    pid = head["pid"]
    if _pid_state(pid) == "dead":
        return False
    start, now = head.get("start"), _process_start(pid)
    return start is None or now is None or now == start


def _pid_scope() -> Optional[str]:
    """pid が同じプロセスを指す範囲（Linux は起動ごとの id と PID 名前空間、macOS・Windows はホスト）。分からなければ `None`。

    macOS・Windows では、再起動の後に同じ pid が別のプロセスを指すことを、プロセスの起動の時刻（`_process_start`）で見分ける。
    """
    if sys.platform in ("win32", "darwin"):
        return f"{sys.platform}:{socket.gethostname()}"
    try:
        boot = Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
        return f"{boot}:{os.readlink('/proc/self/ns/pid')}"
    except OSError:  # noqa: NDF401 ファイル: /proc を読めなければ pid を使わず、ロックだけで書き手の終了を見分ける
        return None


def _process_start(pid: int) -> Optional[str]:
    """pid のプロセスが起動した時刻を表す文字列。同じ pid を再利用したプロセスと見分けるのに使う。分からなければ `None`。

    Linux は起動からの時間（`/proc/<pid>/stat` の starttime）、macOS と Windows は起動した日時である。
    """
    try:
        if sys.platform == "win32":
            return _process_start_windows(pid)
        if sys.platform == "darwin":
            return _process_start_darwin(pid)
        fields = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace").rpartition(")")[2].split()
        return fields[19] if len(fields) > 19 else None
    except OSError:  # noqa: NDF401 ファイル: 読めなければ、起動の時刻では見分けない
        return None


def _process_start_darwin(pid: int) -> Optional[str]:
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    mib = (ctypes.c_int * 4)(1, 14, 1, pid)  # CTL_KERN・KERN_PROC・KERN_PROC_PID
    buf = ctypes.create_string_buffer(1024)  # struct kinfo_proc（648 バイト）が収まる
    size = ctypes.c_size_t(len(buf))
    if libc.sysctl(mib, 4, buf, ctypes.byref(size), None, 0) != 0 or size.value == 0:
        return None
    sec, usec = struct.unpack_from("qi", buf.raw, 0)  # kp_proc.p_starttime（struct timeval）
    return f"{sec}.{usec:06d}"


def _process_start_windows(pid: int) -> Optional[str]:
    import ctypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    handle = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        times = (ctypes.c_ulonglong * 4)()  # 作成・終了・カーネル・ユーザーの FILETIME
        if not k32.GetProcessTimes(handle, *(ctypes.byref(times, 8 * i) for i in range(4))):
            return None
        return str(times[0])
    finally:
        k32.CloseHandle(handle)


def _pid_state(pid: int) -> str:
    """pid のプロセスが `alive`・`dead`・`unknown` のどれかを返す。Windows では `os.kill` を使わない。"""
    if sys.platform == "win32":
        return _pid_state_windows(pid)
    state = "alive"
    try:
        os.kill(pid, 0)
    except OSError as exc:
        state = "dead" if isinstance(exc, ProcessLookupError) else "alive" if isinstance(exc, PermissionError) else "unknown"
    return state


def _pid_state_windows(pid: int, kernel32: Any = None, last_error: Any = None) -> str:
    if kernel32 is None:
        import ctypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        last_error = ctypes.get_last_error  # type: ignore[attr-defined]
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return "dead" if last_error() == 87 else "unknown"  # ERROR_INVALID_PARAMETER: その pid のプロセスが無い
    try:
        import ctypes

        code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
            return "unknown"
        return "alive" if code.value == 259 else "dead"  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)
