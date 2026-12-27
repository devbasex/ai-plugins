"""`ndf run` が起動した子（AI の `claude -p` と検査のコマンド）のプロセスの組を、Issue ごとに記録して止める（#5882）。

子は新しいセッション（組の番号＝子の pid）で起動するので、本体への SIGTERM・SIGKILL・Ctrl+C は子に届かない。そこで:

- 子を起動した直後に、記録の保存先の `children/<Issue の番号>/<pid>.child.json` へ pid・開始時刻・ホスト名・マシンの名前・時刻を書き、子が終われば消す
  （工程を行うあいだ `owned_by_issue` で Issue を決め、`launches` の中の起動を記録する）
- 本体が始まるとき（起動し直しを含む）、`stop_recorded` で前の回の記録に残る組を止めてから工程を始める。同じマシンの作り直す前の
  コンテナの記録は消し、ほかのマシンの記録は断る
- SIGTERM・SIGHUP を受けたら、受けたことを呼び手に渡し（理由を残す。#6983）、このプロセスが起動して動いている組だけを止めてから、
  同じシグナルで終わる（`handling_signals`）。
  Ctrl+C（KeyboardInterrupt）は呼び手が `stop_live` を打つ。SIGKILL は次の起動の `stop_recorded` が拾う
- 外から止める求め（`ndf run --stop`。`halt`）のある Issue の子は、起動した直後にその場で止める（#5874）
- 工程を行うあいだだけ専用の一時領域（`scratch`）を持ち、子へ渡す値を `scratch_env` で返す。子が作るコンテナに Issue のラベルを付ける
  docker の差し込み（`worktree.docker_shim`）も一時領域に置く。工程が終われば消し、落ちた本体が残した分は
  `sweep_scratch` が、オーナーが動いていないことを確かめて消す（#5970）
- 一時領域を消す前に、それを環境変数か作業ディレクトリに持つプロセスを、別の組・別のセッションで起動したものも止める（`strays`。#7213）

止めるのは、このプロセスが起動した組と、渡された Issue の記録の組と、終わった工程の一時領域を使うプロセスだけで、同じマシンで別に流している `ndf run` の子は止めない。
"""

from __future__ import annotations

import functools
import json
import os
import signal
import socket
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import process_group, process_start
from ndf.core.json_files import write_json
from ndf.domains.run import halt, lock, scratch, strays
from ndf.domains.run.record import shown_number
from ndf.domains.worktree import docker_shim

FOLDER = "children"
SUFFIX = ".child.json"
# 本体を止めるシグナル。受けたら子の組を止めてから、同じシグナルで終わる
SIGNALS = (signal.SIGTERM, signal.SIGHUP)


class Refused(Exception):
    """前の回の子の記録が別のホストのもので、止めたかを確かめられない。`host` は記録のホスト名。"""

    def __init__(self, text: str, host: str) -> None:
        super().__init__(text)
        self.host = host


class _Owner(NamedTuple):
    folder: Path
    number: int
    area: scratch.Scratch  # 工程の専用の一時領域


_owner: ContextVar[Optional[_Owner]] = ContextVar("ndf_run_child_owner", default=None)
# このプロセスが起動して動いている組 → 記録のファイル（無ければ None）
_live: dict[int, Optional[Path]] = {}
_lock = threading.RLock()  # シグナルの処理（メインのスレッド）が持ったまま入り直しても止まらない
_closing = threading.Event()


def issue_folder(folder: Path, number: int) -> Path:
    """Issue `number` の子の記録を置くフォルダ。"""
    return folder / FOLDER / str(number)


@contextmanager
def owned_by_issue(folder: Path, number: int) -> Iterator[None]:
    """この中で起動した子を、記録の保存先 `folder` の Issue `number` の子として記録し、専用の一時領域を渡す。
    抜けるときに、一時領域を使うプロセスを止めてから一時領域を消す。"""
    made = scratch.create_scratch(folder, number)
    try:
        with owned_by_scratch(made):
            yield
    finally:
        end_scratch(made)


@contextmanager
def owned_by_scratch(made: scratch.Scratch) -> Iterator[None]:
    """この中で起動した子を一時領域 `made` の Issue の子として記録し、`made` を渡す。一時領域は消さない。"""
    token = _owner.set(_Owner(made.record.parent.parent, made.number, made))
    try:
        yield
    finally:
        _owner.reset(token)


def end_scratch(made: scratch.Scratch) -> None:
    """工程が終わった一時領域を使うプロセスを止め、一時領域を消す。止められなくても消す。"""
    try:
        strays.stop_users(made)
    finally:
        scratch.close_scratch(made)


def issue_place() -> Optional[tuple[Path, int]]:
    """今の工程の記録の保存先と Issue の番号。Issue の工程の外なら None。"""
    owner = _owner.get()
    return None if owner is None else (owner.folder, owner.number)


def scratch_env() -> dict[str, str]:
    """今の工程の子の環境へ重ねる、専用の一時領域の値と、コンテナに Issue のラベルを付ける docker の差し込みの PATH（#6751）。
    Issue の工程の外なら空。"""
    owner = _owner.get()
    if owner is None:
        return {}
    return {**owner.area.env(), **docker_shim.shim_env(owner.area.path, owner.folder, owner.number, os.environ)}


def sweep_scratch(folder: Path) -> list[Path]:
    """落ちた本体が残した一時領域を、それを使うプロセスを止めてから消し、消せなかったパスを返す。"""
    left = []
    for made in scratch.abandoned(folder):
        strays.stop_users(made)
        if not scratch.remove_scratch(made):
            left.append(made.path)
    return left


def _recorded_group_alive(record: dict[str, Any]) -> bool:
    """このホストの記録の組が、記録したときの組のまま動いているか（#6233）。

    組の先頭が記録の開始時刻のまま動いていれば真。先頭の pid を別のプロセスが使っていれば、記録の組ではないので偽。
    先頭が終わっていても組が残っていれば真（組が残る間は、その番号を別のプロセスに使い回さない）。"""
    pid = record["pid"]
    if not process_group.group_alive(pid):
        return False
    if process_start.still_running(pid, record.get("start")) is not False:
        return True
    return process_start.recorded_start(pid) is None


@contextmanager
def launches() -> Iterator[Callable[[int], None]]:
    """起動した子の pid を渡す口を返し、抜けるときにその子の記録を消す（子は抜ける前に終わって回収されている）。

    止めている途中（シグナルを受けた後）に起動した子と、止める求めのある Issue の子は、記録せずにその場で止める。"""
    seen: list[int] = []

    def started(pid: int) -> None:
        owner = _owner.get()
        if _closing.is_set() or (owner is not None and halt.requested(owner.folder, owner.number)):
            process_group.signal_group(pid, signal.SIGKILL)
            return
        path = issue_folder(owner.folder, owner.number) / f"{pid}{SUFFIX}" if owner is not None else None
        if path is not None:
            start = process_start.recorded_start(pid)
            write_json(path, {"pid": pid, "start": start, "host": socket.gethostname(), "machine": lock.machine(), "started": time.time()})
        with _lock:
            _live[pid] = path
        seen.append(pid)

    try:
        yield started
    finally:
        for pid in seen:
            with _lock:
                path = _live.pop(pid, None)
            if path is not None:
                path.unlink(missing_ok=True)


def stop_recorded(folder: Path, number: int) -> list[int]:
    """Issue `number` の前の回の記録に残る子の組を止めて記録を消し、止めた組の番号を返す。

    別のホストの記録のうち、マシンの名前がこのマシンと同じものは作り直す前のコンテナの子で、コンテナと一緒に終わっているので
    止めずに消す（マシンの名前は作り直しの前後で同じ値に固定する前提。#6140・#6184）。ほかの別のホストの記録があれば止めずに
    `Refused`。読めない記録は消す（子を起動する前に終わった）。組の先頭の pid が別のプロセスに使い回されていれば止めずに消す。"""
    stopped: list[int] = []
    for path in sorted(issue_folder(folder, number).glob(f"*{SUFFIX}")):
        record = _child_record(path)
        if record is None:
            path.unlink(missing_ok=True)
            continue
        here = record["host"] == socket.gethostname()
        if not here and record.get("machine") != lock.machine():
            raise Refused(
                f"{shown_number(folder, number)} の前の回の子（pid {record['pid']}）が別のホスト {record['host']} に残っている",
                record["host"],
            )
        if here and _recorded_group_alive(record):
            process_group.stop_detached_group(record["pid"])
            stopped.append(record["pid"])
        path.unlink(missing_ok=True)
    return stopped


def stop_live() -> list[int]:
    """このプロセスが起動して動いている子の組をすべて止め、記録を消す。以後の起動はその場で止める。止めた組の番号を返す。"""
    _closing.set()
    with _lock:
        found = dict(_live)
        _live.clear()
    for pgid, path in found.items():
        process_group.stop_detached_group(pgid)
        if path is not None:
            path.unlink(missing_ok=True)
    return list(found)


@contextmanager
def handling_signals(on_signal: Callable[[int], None] = lambda _signum: None) -> Iterator[None]:
    """この中で SIGTERM・SIGHUP を受けたら、シグナルの番号を `on_signal` に渡し、子の組を止めてから既定の動作に戻して同じシグナルで終わる。
    抜けたら元の処理に戻す。

    メインのスレッドの外では処理を替えられないので、何もしない。
    止めている途中のフラグ（`stop_live` が立てる）はこの中の 1 回の実行のもので、抜けるときに消す。残すと、同じプロセスで後に
    起動する子がその場で止められる。"""
    _closing.clear()
    if threading.current_thread() is not threading.main_thread():
        try:
            yield
        finally:
            _closing.clear()
        return
    handler = functools.partial(_on_signal, on_signal)
    before = {sig: signal.signal(sig, handler) for sig in SIGNALS}
    try:
        yield
    finally:
        for sig, handler in before.items():
            signal.signal(sig, handler)
        _closing.clear()


def _on_signal(on_signal: Callable[[int], None], signum: int, _frame: Any) -> None:
    try:
        on_signal(signum)
    finally:  # 理由を残せなくても、子を止めて終わる
        stop_live()
        for made in scratch.live_scratches():
            end_scratch(made)
        signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)


def _child_record(path: Path) -> Optional[dict[str, Any]]:
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 消えかけ・書きかけの記録は読まない
        return None
    if not isinstance(record, dict) or not isinstance(record.get("pid"), int) or not isinstance(record.get("host"), str):
        return None
    return record
