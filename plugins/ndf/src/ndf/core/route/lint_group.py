"""`ndf route lint` が追跡する suite の組の確かめと回収の部品: 組の識別値・前の回の組の判定・SIGTERM の見張り（#5007・#5304）。

`lint.py` が 1000 行を超えるので、プロセスの組を扱う部分を責務で分けた。`lint.py` が同じ名前で再公開する。
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import psutil

from ndf import process_group

RUNNING_FILE = "running.json"
# 組の先頭のプロセスを確かめる値（ホスト・OS の起動時刻・PID の名前空間・先頭の起動時刻）。確かめられなければ None
Identify = Callable[[int], Optional[dict[str, str]]]


def running_file(run_dir: Path) -> Path:
    """suite の追跡の記録（回の実行ディレクトリの下）。"""
    return run_dir / RUNNING_FILE


# 識別値の種類。`ticks` は時計の補正で変わらない値（Linux の boot_id と `/proc/<pid>/stat` の起動からの clock tick）で、
# 違えば別のものと決められる。`wall` は時計の補正で変わりうる値（psutil の boot_time と create_time。macOS など）で、
# 同じなら同じものと見るが、違っても別のものとは決めない
EXACT, WALL = "ticks", "wall"
_PROC = Path("/proc")
# 先頭の起動時刻を照会できなかった（アクセス拒否など）。プロセスが無い（None）とは分ける
UNREADABLE = "start-not-readable"


def _linux() -> bool:
    """`/proc` で自分を見られる OS（Linux）か。`machine_identity` と `leader_start` が同じ見分け方を使う。"""
    return (_PROC / "self").exists()


def _proc_line(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8").strip()
    except OSError:  # noqa: NDF401 ファイル: 読めなければ、その値で確かめない
        return None


def _linux_start(pid: int) -> Optional[str]:
    """`/proc/<pid>/stat` の 22 番目の欄（起動からの clock tick）。プロセスが無ければ None、読めないか形が違えば `UNREADABLE`。"""
    try:
        stat = (_PROC / str(pid) / "stat").read_text(encoding="utf-8").strip()
    except (FileNotFoundError, ProcessLookupError):  # noqa: NDF401 ファイル: プロセスが無い
        return None
    except OSError:  # 照会できない（アクセス拒否など）。無いとは決めない
        return UNREADABLE
    fields = stat.rsplit(")", 1)[1].split() if ")" in stat else []
    return fields[19] if len(fields) > 19 else UNREADABLE


def machine_identity() -> Optional[dict[str, str]]:
    """組の番号が意味を持つ範囲: ホスト名・OS の起動の識別値・PID の名前空間・識別値の種類（`clock`）。読めなければ None。

    Linux は boot_id と PID の名前空間（`ticks`）。`/proc` の無い OS（macOS）は psutil の boot_time と名前空間 `-`（`wall`）。
    Linux で boot_id か名前空間を読めなければ None（名前空間を調べずに `-` と比べると、別の名前空間の組を止めうる）。
    """
    host = socket.gethostname()
    if _linux():
        boot_id = _proc_line(_PROC / "sys/kernel/random/boot_id")
        try:
            namespace = os.readlink(_PROC / "self/ns/pid")
        except OSError:  # noqa: NDF401 ファイル: 名前空間を読めなければ範囲を決められない
            return None
        return {"host": host, "boot": boot_id, "pid_ns": namespace, "clock": EXACT} if boot_id else None
    try:
        return {"host": host, "boot": f"{psutil.boot_time():.0f}", "pid_ns": "-", "clock": WALL}
    except (OSError, psutil.Error):  # noqa: NDF401 外部コマンド: OS の起動時刻を読めなければ確かめられない
        return None


def leader_start(pid: int) -> Optional[str]:
    """プロセス `pid` の起動時刻。`/proc` があれば clock tick、無ければ psutil の create_time。

    プロセスが無ければ None、照会できなければ（アクセス拒否など）`UNREADABLE`。
    """
    if _linux():
        return _linux_start(pid)
    try:
        return f"{psutil.Process(pid).create_time():.3f}"
    except psutil.NoSuchProcess:  # noqa: NDF401 外部コマンド: プロセスが無い
        return None
    except (psutil.Error, OSError):  # 照会できない。無いとは決めない
        return UNREADABLE


def process_identity(pid: int) -> Optional[dict[str, str]]:
    """組の先頭 `pid` を後で同じものと確かめる値: `machine_identity` と先頭の起動時刻。1 つでも読めなければ None。"""
    here, start = machine_identity(), leader_start(pid)
    return {**here, "start": start} if here is not None and start not in (None, UNREADABLE) else None


def parent_owner(cwd: Path) -> dict[str, Any]:
    """追跡の記録に書くオーナー: 作業場所のパスと、`run_tracked` を呼んだ親のプロセスの pid と起動時刻。"""
    return {"cwd": str(cwd.resolve()), "pid": os.getpid(), "start": leader_start(os.getpid())}


def _parent_running(owner: Mapping[str, Any]) -> bool:
    """オーナーの親のプロセスがまだ動いているか。pid が無いか起動時刻が違えば終わった。照会できなければ動いているとみなす。"""
    pid, start = owner.get("pid"), owner.get("start")
    if not isinstance(pid, int) or isinstance(pid, bool) or not isinstance(start, str):
        return False
    now = leader_start(pid)
    return now is not None and (now == UNREADABLE or now == start)


@dataclass(frozen=True)
class GroupProbe:
    """残った組を確かめる関数: 組に成員が残るか・今の `machine_identity`・先頭の起動時刻・オーナーの親が動いているか。テストが差し替える。"""

    alive: Callable[[int], bool] = process_group.group_alive
    machine: Callable[[], Optional[dict[str, str]]] = machine_identity
    start: Callable[[int], Optional[str]] = leader_start
    parent: Callable[[Mapping[str, Any]], bool] = _parent_running


def leftover_action(pgid: int, owner: object, probe: GroupProbe) -> str:
    """前の回の組 `pgid` をどうするか: `stop`（前の回の組と確かめた）・`drop`（前の回の組はもう無い）・`unknown`（確かめられない）。

    1. 記録のホスト・PID の名前空間・識別値の種類が今と違えば、ここから組を見ても意味が無いので `unknown`
    2. 同じ範囲で組に成員が残っていなければ `drop`
    3. POSIX では、組に成員が残る間はその番号を新しいプロセスに使わない。OS の起動が同じで、先頭が終わって子孫だけが
       残るか、先頭の起動時刻が同じなら `stop`。先頭を照会できない（`UNREADABLE`）ときは、終わったとは決めず `unknown`
    4. OS の起動か先頭の起動時刻が違うとき、時計の補正で変わらない値（`ticks`）なら `drop`、変わりうる値（`wall`）なら `unknown`
    """
    here = probe.machine()
    if not isinstance(owner, Mapping) or here is None:
        return "unknown"
    if any(owner.get(k) != here[k] for k in ("host", "pid_ns", "clock")):
        return "unknown"
    if not probe.alive(pgid):
        return "drop"
    exact = here["clock"] == EXACT
    if owner.get("boot") != here["boot"]:
        return "drop" if exact else "unknown"
    start = probe.start(pgid)
    if start == UNREADABLE:
        return "unknown"
    if start is None or start == owner.get("start"):
        return "stop"
    return "drop" if exact else "unknown"


class Guard:
    """SIGTERM を受けたら、動いている suite の組へ猶予なしで SIGKILL を送ってから `SystemExit` を上げる見張り。

    `track` は `slots.run_command` の `on_start` へ渡し、組の番号と確かめる値を `running.json` へ書く。起動の途中（`spawning`
    の間で、まだ組を知らない時）に受けた SIGTERM は、`track` が組を知った直後に組を止めて終わる（起動した suite を残さない）。
    """

    def __init__(
        self, run_dir: Path, kill: Callable[[int, int], None], identify: Identify, owner: Optional[Mapping[str, Any]] = None
    ) -> None:
        self.run_dir, self.kill, self.identify, self.owner = run_dir, kill, identify, owner
        self.pgid: Optional[int] = None
        self.spawning = False
        self.pending: Optional[int] = None

    def track(self, proc: subprocess.Popen) -> None:
        self.pgid = proc.pid  # suite は自分のセッションで起動するので、組の番号は pid と同じ
        if self.pending is not None:
            self._exit(self.pending)
        body: dict[str, Any] = {"pgid": proc.pid, "group_owner": self.identify(proc.pid)}
        if self.owner is not None:
            body["owner"] = dict(self.owner)
        running_file(self.run_dir).write_text(json.dumps(body) + "\n", encoding="utf-8")

    def on_term(self, signum: int, _frame: object) -> None:
        if self.pgid is None and self.spawning:
            self.pending = signum  # 起動の途中。組の番号を受けたら止める
            return
        self._exit(signum)

    def _exit(self, signum: int) -> None:
        if self.pgid is not None:
            try:
                self.kill(self.pgid, signal.SIGKILL)
            except OSError:  # noqa: S110 外部コマンド: 組が既に無ければ送る先が無い
                pass
        raise SystemExit(128 + signum)


@contextmanager
def stop_on_sigterm(
    run_dir: Path,
    *,
    kill: Callable[[int, int], None] = os.killpg,
    identify: Identify = process_identity,
    owner: Optional[Mapping[str, Any]] = None,
) -> Iterator[Guard]:
    """囲んだ間だけ、SIGTERM を `Guard` で受ける。

    プランを実行する側は SIGTERM の 3 秒後に SIGKILL するので、`run_command` の 10 秒の猶予は待たない。
    """
    guard = Guard(run_dir, kill, identify, owner)
    try:
        previous = signal.signal(signal.SIGTERM, guard.on_term)
    except ValueError:  # 主スレッド以外はハンドラを置けない
        previous = None
    try:
        yield guard
    finally:
        if previous is not None:
            signal.signal(signal.SIGTERM, previous)
