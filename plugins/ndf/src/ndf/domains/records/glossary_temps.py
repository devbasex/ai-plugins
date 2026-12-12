"""用語集の書き込みの一時ファイルを作り、強制終了で残ったものを片付ける（#2884）。

名前の形や pid だけでは、NDF が作ったファイルだと証明できない。そこで、一時ファイルを作る前後に、名前と実体の番号（inode。
Windows はファイル ID）を、利用者ごとの状態の保存先（表 `locations` の行 `glossary-writes`）の記録 `<id>.jsonl` に書く。
片付けるのは、記録と実体が一致するものだけである。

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
import sys
import time
from collections.abc import Iterable
from pathlib import Path
from types import TracebackType
from typing import IO, Any, Optional

from filelock import FileLock

from ndf.core import places
from ndf.domains.records import glossary_access as access

# 一時ファイルの名前。この形の判定は `is_temp` だけが持つ。乱数は 128 ビットで、ほかの誰かの名前と重ならない
_TEMP = re.compile(r"\.tmp-\d+-[0-9a-f]{32}\.tmp")
# 書いた先のディレクトリが見えない記録（作業場所を消した・別のパスで見ている）を残す期間
_KEEP_UNSEEN_SECONDS = 30 * 24 * 60 * 60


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
    try:
        return (places.prepare if prepare else places.resolve)("glossary-writes", Path.cwd())
    except places.PlaceError as exc:
        raise OSError(None, f"一時ファイルの記録の保存先を使えない: {exc}") from exc


class WriteLog:
    """1 回の書き込みが作る一時ファイルの記録。`with` の間だけ `create` で作れる。終わりに残りが無ければ記録を消す。"""

    def __enter__(self) -> "WriteLog":
        base = _write_log_dir(prepare=True)
        self._path = base / f"{secrets.token_hex(8)}.jsonl"
        self._lock = FileLock(self._path.with_suffix(".lock"), fallback_to_soft=False)
        self._made: dict[Path, Optional[int]] = {}
        self._lock.acquire()
        try:
            self._file: IO[str] = open(self._path, "x", encoding="ascii")  # noqa: SIM115
            self._write({"pid": os.getpid(), "scope": _pid_scope()})
        except BaseException:
            self._lock.release()
            raise
        return self

    def __exit__(self, kind: Optional[type[BaseException]], exc: Optional[BaseException], tb: Optional[TracebackType]) -> None:
        self._file.close()
        finished = not any(_is_ours(path, ino) for path, ino in self._made.items())
        if finished:
            remove_temps([self._path])
        self._lock.release()
        if finished:
            remove_temps([self._path.with_suffix(".lock")])

    def _write(self, line: dict[str, Any]) -> None:
        self._file.write(json.dumps(line) + "\n")
        self._file.flush()

    def _note(self, path: Path, ino: Optional[int]) -> None:
        """作る前は `ino` を `None` で、作った後は実体の番号で記録する。作った直後に止まっても、名前と空の中身で見分けられる。"""
        self._made[path] = ino
        self._write({"dir": os.path.abspath(path.parent), "name": path.name, "ino": ino})

    def _forget(self, path: Path) -> None:
        self._made.pop(path, None)
        self._write({"name": path.name, "made": False})

    def create(self, dest: Path, restricted: bool) -> tuple[int, Path]:
        """書く先と同じディレクトリへ一時ファイルを新しく作る。名前が既にあれば、そのファイルに触らず別の名前で作り直す。

        `restricted` なら、作った時点から作成者だけが開ける。後から権限を絞っても、先に開かれた記述子は読めるままだからである。
        """
        clash: Optional[FileExistsError] = None
        for _ in range(100):
            tmp = dest.with_name(temp_name())
            try:
                return self._open(tmp, restricted), tmp
            except FileExistsError as exc:
                self._forget(tmp)
                clash = exc
        raise clash or FileExistsError(dest)

    def _open(self, tmp: Path, restricted: bool) -> int:
        if restricted and sys.platform == "darwin":
            return self._open_in_holder(tmp)
        self._note(tmp, None)
        fd = access.open_restricted(tmp) if restricted else os.open(tmp, access.CREATE_FLAGS, 0o666)
        try:
            self._note(tmp, os.fstat(fd).st_ino)
        except BaseException:
            os.close(fd)
            remove_temps([tmp])
            raise
        return fd

    def _open_in_holder(self, tmp: Path) -> int:
        """macOS: 引き継ぐ ACL はモードビットで抑えられない。ACL を外した作成者だけのディレクトリの中で作り、外にも名前を付ける。"""
        holder = tmp.with_name(temp_name())
        inner = holder / tmp.name
        self._note(holder, None)
        try:
            os.mkdir(holder, 0o700)
        except FileExistsError:
            self._forget(holder)
            raise
        try:
            self._note(holder, os.lstat(holder).st_ino)
            access.set_acl_darwin(holder, None)
            self._note(tmp, None)
            fd = access.open_restricted(inner)
            try:
                self._note(tmp, os.fstat(fd).st_ino)
                os.link(inner, tmp)  # rename と違い、同じ名前が既にあれば上書きせずに失敗する
            except BaseException:
                os.close(fd)
                raise
        finally:
            remove_temps([inner])
            _remove_dir(holder)
        return fd


def sweep_temps(names: Iterable[str], directory: Path) -> None:
    """`names`（呼び元が読んだ `directory` の名前の一覧）のうち、強制終了で残った NDF の一時ファイルだけを消す。

    書き手がもういない記録に載り、実体も記録と一致するものだけを消す。記録に無いもの・違う実体に替わったものは残す。
    """
    temps = {name for name in names if is_temp(name)}
    base = _write_log_dir(prepare=False)
    try:
        found = {Path(name).stem for name in os.listdir(base) if name.endswith((".jsonl", ".lock"))}
    except FileNotFoundError:
        found = set()
    for key in sorted(found):
        _sweep_record(base / f"{key}.jsonl", temps, directory)


def _sweep_record(record: Path, temps: set[str], directory: Path) -> None:
    lock = FileLock(record.with_suffix(".lock"), timeout=0, fallback_to_soft=False)
    try:
        lock.acquire()
    except OSError:  # noqa: NDF401 ファイル: ロックを取れない（`Timeout` を含む）記録は、書き手が生きているものとして残す
        return
    try:
        finished = _settle(record, temps, directory)
        if finished:
            remove_temps([record])
    finally:
        lock.release()
    if finished:
        remove_temps([record.with_suffix(".lock")])


def _settle(record: Path, temps: set[str], directory: Path) -> bool:
    """書き手のいない記録の一時ファイルを消す。記録がもう要らなければ True。"""
    if not record.exists():
        return True
    head, made = _read_record(record)
    if _writer_may_live(head):
        return False
    for name, (_, ino) in made.items():
        if name in temps:
            _remove_made(directory / name, ino, made)
    old = time.time() - record.stat().st_mtime > _KEEP_UNSEEN_SECONDS
    return not any(_is_ours(Path(where) / name, ino) if os.path.isdir(where) else not old for name, (where, ino) in made.items())


def _read_record(record: Path) -> tuple[dict[str, Any], dict[str, tuple[str, Optional[int]]]]:
    """記録の 1 行目と、作った（作ろうとした）一時ファイル（名前 → ディレクトリと実体の番号）。書きかけの行から後は読まない。"""
    lines: list[dict[str, Any]] = []
    for text in record.read_text(encoding="ascii", errors="replace").splitlines():
        try:
            lines.append(json.loads(text))
        except ValueError:
            break
    made: dict[str, tuple[str, Optional[int]]] = {}
    for line in lines[1:]:
        if "ino" in line:
            made[line["name"]] = (line["dir"], line["ino"])
        else:
            made.pop(line["name"], None)
    return (lines[0] if lines else {}), made


def _writer_may_live(head: dict[str, Any]) -> bool:
    """pid が今と同じプロセスを指す範囲の記録なら、そのプロセスが無いと確かめられたときだけ False。ほかの範囲ではロックだけで決める。"""
    if not head or head["scope"] is None or head["scope"] != _pid_scope():
        return False
    return head["pid"] == os.getpid() or _pid_state(head["pid"]) != "dead"


def _is_ours(path: Path, ino: Optional[int]) -> bool:
    """`path` が、記録した実体のままか。番号を記録する前に止まったもの（`None`）は、まだ空のファイルかディレクトリだけを認める。"""
    try:
        info = os.lstat(path)
    except OSError:  # noqa: NDF401 ファイル: 無い・見えないパスは消さない
        return False
    if ino is not None and info.st_ino != ino:
        return False
    return stat.S_ISDIR(info.st_mode) or (stat.S_ISREG(info.st_mode) and (ino is not None or info.st_size == 0))


def _remove_made(path: Path, ino: Optional[int], made: dict[str, tuple[str, Optional[int]]]) -> None:
    if not _is_ours(path, ino):
        return
    if not path.is_dir():
        remove_temps([path])
        return
    remove_temps(path / name for name, (_, child) in made.items() if _is_ours(path / name, child))
    _remove_dir(path)


def _pid_scope() -> Optional[str]:
    """pid が同じプロセスを指す範囲（Linux は起動ごとの id と PID 名前空間、macOS・Windows はホスト）。分からなければ `None`。"""
    if sys.platform in ("win32", "darwin"):
        return f"{sys.platform}:{socket.gethostname()}"
    try:
        boot = Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()
        return f"{boot}:{os.readlink('/proc/self/ns/pid')}"
    except OSError:  # noqa: NDF401 ファイル: /proc を読めなければ pid を使わず、ロックだけで書き手の終了を見分ける
        return None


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
