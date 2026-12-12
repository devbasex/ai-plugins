"""`ndf route lint` が追跡する suite の組の確かめと回収の部品: 組の識別値・前の回の組の判定と回収・SIGTERM の見張り（#5007・#5304）。

`lint.py` が 1000 行を超えるので、プロセスの組を扱う部分を責務で分けた。`lint.py` が同じ名前で再公開する。
"""

from __future__ import annotations

import json
import math
import os
import signal
import socket
import subprocess
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Union

import psutil

from ndf import process_group
from ndf.contracts import limits
from ndf.core.route.lint_pending import load_mapping

RUNNING_FILE = "running.json"
# NDF が作った回のディレクトリに置くファイル。中身は回のオーナー（作業場所と親のプロセス）
RUN_MARK = ".ndf-lint-run"
# 回の実行が続いている間（割り当てから suite の終わりまで。スロットの待ちも含む）だけ、回のディレクトリに置くファイル
ACTIVE_FILE = ".ndf-lint-active"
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


def parent_running(owner: Mapping[str, Any]) -> Optional[bool]:
    """オーナーの親のプロセスがまだ動いているか。pid が無いか、起動時刻が違えば終わった（False）。

    オーナーの値の形が違う、起動時刻を照会できない、時計の補正で変わりうる起動時刻が違うときは、終わったと決めず None。
    """
    pid, start = owner.get("pid"), owner.get("start")
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0 or not isinstance(start, str) or start == UNREADABLE:
        return None
    now = leader_start(pid)
    if now is None:
        return False
    if now == UNREADABLE:
        return None
    return True if now == start else (False if _linux() else None)


@dataclass(frozen=True)
class GroupProbe:
    """残った組を確かめる関数: 組に成員が残るか・今の `machine_identity`・先頭の起動時刻・オーナーの親が動いているか（確かめられなければ None）。テストが差し替える。"""

    alive: Callable[[int], bool] = process_group.group_alive
    machine: Callable[[], Optional[dict[str, str]]] = machine_identity
    start: Callable[[int], Optional[str]] = leader_start
    parent: Callable[[Mapping[str, Any]], Optional[bool]] = parent_running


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


def run_dirs(log_dir: Path) -> list[tuple[int, Path]]:
    """`log_dir` の下の番号つきのディレクトリ（番号の小さい順）。番号の割り当てに使うので、NDF が作っていないものも含む。"""
    if not log_dir.is_dir():
        return []
    return sorted((int(p.name), p) for p in log_dir.iterdir() if p.is_dir() and p.name.isdigit())


def owned_run_dir(path: Path) -> bool:
    """NDF が作った回のディレクトリか（リンクでないディレクトリで、`RUN_MARK` が通常のファイルとしてある）。"""
    mark = path / RUN_MARK
    return not path.is_symlink() and path.is_dir() and mark.is_file() and not mark.is_symlink()


def owned_run_dirs(log_dir: Path) -> list[Path]:
    """NDF が作った回のディレクトリ（番号の小さい順）。回収と間引きはこれだけを対象にする。"""
    return [p for _, p in run_dirs(log_dir) if owned_run_dir(p)]


def _group_record(path: Path) -> Optional[tuple[int, Mapping[str, Any]]]:
    """追跡の記録 `path` の組の番号と中身。リンク・読めない・形が違うなら None。"""
    found = load_mapping(path) if path.is_file() and not path.is_symlink() else None
    pgid = found.get("pgid") if found is not None else None
    if found is None or not isinstance(pgid, int) or isinstance(pgid, bool) or pgid <= 1:
        return None
    return pgid, found


def run_protected(path: Path, probe: GroupProbe = GroupProbe()) -> bool:
    """回のディレクトリ `path` を間引いてはいけないか。

    別の親のプロセスが動かしている（終わったと確かめられない）回と、追跡の記録があり、その組がもう無いと確かめられない回。
    後者を消すと、その作業場所の次の回が残った suite を見つけられない。
    """
    record = running_file(path)
    if os.path.lexists(record):
        found = _group_record(record)
        if found is None or leftover_action(found[0], found[1].get("group_owner"), probe) != "drop":
            return True
    owner = load_mapping(path / RUN_MARK)
    return owner is not None and owner.get("pid") != os.getpid() and probe.parent(owner) is not False


@dataclass(frozen=True)
class Leftover:
    """止めてよいと確かめた前の回の組: 追跡の記録のパス・組の番号・組の先頭を確かめる値。"""

    record: Path
    pgid: int
    group_owner: object


def find_leftover(log_dir: Path, *, cwd: Path, probe: GroupProbe = GroupProbe()) -> tuple[Optional[str], list[Leftover]]:
    """同じ作業場所 `cwd` の前の回が残した suite の組を調べ、起動してはいけない理由と、止めてよい組を返す。組は止めず、待たない。

    - 見るのは、NDF が作った回のディレクトリ（`owned_run_dirs`）の `running.json` と、旧版が `log_dir` の直下に残した
      `running.json` だけ。NDF が作っていないディレクトリとリンクの先の記録は読まない
    - 止めるのは、記録のオーナーの作業場所が `cwd` で、親のプロセスが終わったと確かめられ、組も前の回が起動したものと
      確かめられた（`leftover_action`）ときだけ。どれかを確かめられなければ、止めず消さずに理由を返す
    - 別の作業場所の記録には触れない（別の作業場所の検査は並べて動かす）
    - 同じ作業場所の回がまだ続いていれば（`ACTIVE_FILE` があり親が終わっていない。スロットの待ちの間も含む）理由を返す
    """
    note = _old_leftover(running_file(log_dir), probe)
    if note is not None:
        return note, []
    found: list[Leftover] = []
    for run_dir in owned_run_dirs(log_dir):
        got = _leftover_in(run_dir, cwd, probe) or _still_active(run_dir, cwd, probe)
        if isinstance(got, str):
            return got, []
        if got is not None:
            found.append(got)
    return None, found


def stop_groups(
    found: Sequence[Leftover],
    *,
    left: Callable[[], float] = lambda: math.inf,
    stop: Optional[Callable[[int], Optional[bool]]] = None,
    probe: GroupProbe = GroupProbe(),
) -> Optional[str]:
    """`find_leftover` の組を止めて追跡の記録を消す。すべて止まったと確かめられれば None、ほかは起動してはいけない理由。

    猶予を待つので `log_dir` の排他ロックの外で呼ぶ。調べてから止めるまでに組が終わり番号が使い回されうるので、送る直前に
    もう一度確かめる。確かめられない組・残り時間（`left()` の秒）が無くて止められない組・止めた後も残る組は、記録を残して理由を返す。
    `stop` を省けば `_stop_confirmed`。偽を返せば、止まったと確かめられなかったとみなす。
    """
    for one in found:
        action = leftover_action(one.pgid, one.group_owner, probe)
        if action == "unknown":
            return _unsure_group(one.record, one.pgid, "止める直前の確かめで、前の回の組と確かめられなくなった")
        if action == "stop":
            if left() <= 0:
                return _unstopped(one, "静的解析の時間が残っていない")
            if (stop(one.pgid) if stop is not None else _stop_confirmed(one.pgid, left)) is False:
                return _unstopped(one, "終了のシグナルを送った後も終わったと確かめられない")
        one.record.unlink(missing_ok=True)
    return None


def _stop_confirmed(pgid: int, left: Callable[[], float]) -> bool:
    """組を止め、残り時間の内に成員が居なくなったかを返す。"""
    process_group.stop_detached_group(pgid, within=left())
    end = time.monotonic() + min(limits.seconds(process_group.STOP_TREE), max(0.0, left()))
    while _members_remain(pgid):
        rest = end - time.monotonic()
        if rest <= 0:
            return False
        time.sleep(min(limits.value(process_group.STOP_TREE, "interval"), rest))
    return True


def _members_remain(pgid: int) -> bool:
    """組に動いている成員が残るか。終わったが親に回収されていない成員（ゾンビ）は、作業場所に触れないので数えない。

    組の成員と分かったプロセスの状態を照会できなければ、終わったとは決めず、残っているとみなす。
    """
    if not process_group.group_alive(pgid):
        return False
    for proc in psutil.process_iter():
        try:
            if os.getpgid(proc.pid) != pgid:
                continue
        except OSError:  # noqa: S112 外部コマンド: 終わったか、組を照会できない（この利用者が起動した組の成員でない）プロセスは数えない
            continue
        try:
            if proc.status() != psutil.STATUS_ZOMBIE:
                return True
        except psutil.NoSuchProcess:  # noqa: S112 外部コマンド: 調べる間に終わった成員は数えない
            continue
        except (psutil.Error, OSError):  # noqa: NDF401 外部コマンド: 成員の状態を照会できない。終わったとは決めない
            return True
    return False


def _unstopped(one: Leftover, why: str) -> str:
    return (
        f"前の回の静的解析の suite（プロセスの組 {one.pgid}）を止められなかった（{why}）ので、起動しない。"
        f"追跡の記録 {one.record} は残した。時間をおいてもう一度実行する"
    )


def _not_ours(path: Path) -> str:
    return (
        f"{path} は NDF の静的解析の追跡の記録と確かめられない（読めないか形が違うかリンク）ので、消さず上書きしない。"
        "中身を確かめて消すか移してからもう一度実行する"
    )


def _unsure_group(path: Path, pgid: int, why: str) -> str:
    return (
        f"前の回の静的解析の suite（プロセスの組 {pgid}）が動いているかもしれないが、前の回が起動したものか確かめられない"
        f"（{why}）。止まっていることを確かめてから {path} を消してもう一度実行する"
    )


def _busy_reason(path: Path, owner: Mapping[str, Any]) -> str:
    return f"同じ作業場所で静的解析が動いている（{path}。親のプロセス {owner.get('pid')}）ので、止めず起動しない。終わるのを待ってもう一度実行する"


def _old_leftover(path: Path, probe: GroupProbe) -> Optional[str]:
    """旧版の追跡の記録。オーナーが無いので組を止めない。組がもう無いと確かめたときだけ消し、ほかは残して理由を返す。"""
    if not os.path.lexists(path):
        return None
    found = _group_record(path)
    if found is None:
        return _not_ours(path)
    if leftover_action(found[0], found[1].get("group_owner"), probe) != "drop":
        return _unsure_group(path, found[0], "旧版の記録で、作業場所と親のプロセスが書かれていない")
    path.unlink(missing_ok=True)
    return None


def _leftover_in(run_dir: Path, cwd: Path, probe: GroupProbe) -> Union[str, Leftover, None]:
    """回のディレクトリ 1 つを調べる。起動してはいけない理由・止めてよい組・どちらでもない（None）のどれか。"""
    path = running_file(run_dir)
    if not os.path.lexists(path):
        return None
    tracked = _group_record(path)
    if tracked is None:
        return _not_ours(path) if os.path.lexists(path) else None  # 動いている回が suite の終わりに消した直後なら、残りは無い
    pgid, found = tracked
    owner = found.get("owner")
    if not isinstance(owner, Mapping) or not isinstance(owner.get("cwd"), str):
        return _unsure_group(path, pgid, "記録に作業場所と親のプロセスが無い")
    if owner["cwd"] != str(cwd.resolve()):
        return None  # 別の作業場所の検査
    running = probe.parent(owner)
    if running:
        return _busy_reason(path, owner)
    action = leftover_action(pgid, found.get("group_owner"), probe)
    if action == "unknown":
        return _unsure_group(path, pgid, "別のホストか PID の名前空間で起動したか、記録が古い")
    if action == "stop" and running is None:
        return _unsure_group(path, pgid, "親のプロセスが終わったか確かめられない")
    return Leftover(path, pgid, found.get("group_owner"))


def _still_active(run_dir: Path, cwd: Path, probe: GroupProbe) -> Optional[str]:
    """同じ作業場所の回が、suite を起動していない間（スロットの待ち・suite の間）も含めて続いていれば理由を返す。"""
    if not os.path.lexists(run_dir / ACTIVE_FILE):
        return None
    owner = load_mapping(run_dir / RUN_MARK)
    if owner is None or owner.get("cwd") != str(cwd.resolve()) or probe.parent(owner) is False:
        return None
    return _busy_reason(run_dir, owner)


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
        path = running_file(self.run_dir)  # 並んで調べる別の回が書きかけを読まないよう、書き終えてから差し替える
        half = path.with_suffix(".tmp")
        half.write_text(json.dumps(body) + "\n", encoding="utf-8")
        os.replace(half, path)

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
