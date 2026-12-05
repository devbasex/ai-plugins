"""`ndf progress wait` が読む、工程「実装」の単位の今と、止まった単位の再開のリクエスト（#5230）。

単位の今は、単位を流す処理（`units_flow`・`units_invoke`）が書く回の記録から読む（新しい記録は書かない）。

| 状態 | 読む記録 |
| --- | --- |
| `stopped`（conductor へ戻した） | 今の `run.json` の回の結果のバックアップが `stopped` で、その回の最後の選択の記録（`route_chosen`）が conductor へ向く。止まった時刻は選択の記録のファイルの更新時刻（秒より細かい） |
| `running` | 子のプロセスの記録（`steps/<ステップ>.pid.json`）が残り、その子のプロセスの組が動いているステップがある（`plan_steps.running_steps`） |
| `idle` | どちらでもない（ステップの間か、回が終わった） |

止まった回を同じ保存先で打ち直すと `run.json` のキーが変わり、前の結果は今の回のものでなくなるので、止まりとして読まない。
単位の保存先の下の、衝突を解く手順の保存先（`<単位>/base-sync/<番号>`）は別の単位にせず、元の単位の今に含める。

止まった単位の再開（`ndf progress resume`）は、リクエスト（`resume_request`）を書くだけである。リクエストを受けるのは動いている
工程の単位を流す処理（`units_flow.flow`。`Requests.take` を `Ops.resumed` に渡す）で、空いた並列のスロットで、単位の起動の経路
（`units_invoke._start_unit`。単位の範囲の指示と環境変数を組み直す）から止まったステップの続きを流す。工程の外で単位のプランを
打たないので、単位の起動の環境が欠けず、結果は工程のマージと後の単位の起動に入る。

再開のコマンドとリクエストは、止まりの時刻（`--stopped-at`。回の記録の更新時刻で、回か実行が変われば変わる）で 1 つの止まりに
結び付ける。打ち直した古いコマンドは、同じ単位の後の止まりを再開しない（書く側も受ける側も、今の止まりと照らす）。

リクエストは、単位を流す処理の起動ごとの ID（`LAUNCH_FILE`）でも、その起動に結び付け、起動ごとの専用の保存先
（`<単位の根>/resume-requests/<起動の ID>/`）へ書く。起動の ID が残るのは、単位を流す処理がリクエストを受け付けている間だけである。

| 時点 | 単位を流す処理 | `resume` |
| --- | --- | --- |
| ステップを始める | 目印を書き直す前に、前の起動の ID を消す（`mark_current`） | 起動の ID が無いので受けない |
| 受け付けを始める（`Requests.open`） | 前の起動の保存先を丸ごと消し、自分の ID を書く。前の起動が受けたリクエストは、この起動が止まった単位をすべて始めることで果たす | 書いた後に目印と起動の ID を読み直し、書く前と違えば自分のリクエストだけを消して受けない |
| 待つものが無くなった（`Requests.suspend`） | ID を消してから、残ったリクエストを 1 回だけ読む（`units_flow._Flow.last_call`）。始め直した単位があれば ID を書き直す（`Requests.reopen`） | ID が消えた後に読み直せば受けない。消える前に書き終えたリクエストは、この最後の読み取りが受ける |
| 受け付けを終える（`Requests.close`） | 自分の保存先を消す。利用上限などで単位を始め直さなくなった後は、受けたまま読まなかったリクエストを残し、次の起動へ引き継ぐ | — |

工程が強制終了して `close` を通らなかったときも、前の起動の保存先は次の起動の `open` が消す（単位の実行の履歴は読まない）。

記録を消すときは、保存先をリンクをたどらずに開いた記述子から、名前を指定して消す（`_remove_records`）。ほかの利用者が名前を
差し替えられる保存先では消さない（工程の外のファイルを、工程を流す利用者の権限で消さない）。
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import socket
import time
import uuid
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import process_group
from ndf.contracts import internal, limits, result, routing, worker_paths
from ndf.core.plan import cli as plan_cli
from ndf.core.plan import queue_decide
from ndf.core.plan import records as plan_records
from ndf.core.plan import runner as plan_runner
from ndf.core.plan import steps as plan_steps
from ndf.core.plan.transition_decide import USAGE_LIMIT
from ndf.progress import issue_values, plan_runs, units_flow

# 単位の根の、止まった単位の再開のリクエストの保存先（その下に起動ごとの保存先を置く。`ndf progress resume` が書き、動いている
# 工程の `units_flow.flow` が消費する）
RESUME_DIR = "resume-requests"
# 単位の根の、工程が再開のリクエストを読まなくなった目印（利用上限か作業場所への反映の停止。工程の起動ごとに消す）
HALT_FILE = "resume-halted"
# 作業の保存先の、今のステップの保存先を指す目印（`mark_current`）
CURRENT_FILE = "units-current"
# 単位の根の、単位を流す処理の起動の ID（`mark_current` が消し、`Requests.open` が書き、`Requests.close` が消し、`resume` がリクエストに添える）
LAUNCH_FILE = "resume-launch"
# `ndf progress` の名前（`run_failed.TOOL` と同じ求め方。run_failed を読むと読み込みが循環する）
TOOL = __package__.rpartition(".")[2]


def resume_request(units_root: Path, launch: str, branch: str) -> Path:
    """単位の根 `units_root` の、起動 `launch` への単位 `branch` の再開のリクエストのファイル（起動ごとの保存先に、単位の道から
    決めた名前で置く。起動ごとに分け、前の起動の後始末が後の起動のリクエストを消さない）。"""
    return units_root / RESUME_DIR / launch / f"{hashlib.sha256(branch.encode()).hexdigest()[:16]}.json"


def _remove_records(directory: Path, names: Iterable[str]) -> None:
    """保存先 `directory` の直下の記録 `names` を消す。保存先は信頼できる祖先のリンクだけを解いて 1 回だけ開き、その記述子から
    名前で消す（途中の要素を差し替えたリンクの先を消さない）。保存先が無い、ほかの利用者が名前を差し替えられる、記録がリンクか
    通常のファイルでないときは消さない（工程の外のファイルを、工程を流す利用者の権限で消さない）。"""
    try:
        with worker_paths.open_resolved(directory) as wd:
            worker_paths.check_unshared(wd)
            _remove_names(wd, names)
    except (OSError, worker_paths.EntryError):  # noqa: NDF401 ファイル: 無いか確かめられない保存先の記録は消さずに残す
        return


def _remove_names(wd: worker_paths.WorkDir, names: Iterable[str]) -> None:
    for name in names:
        _remove_name(wd, name)


def _remove_name(wd: worker_paths.WorkDir, name: str) -> None:
    try:
        worker_paths.remove_file(wd, name)
    except worker_paths.EntryError:  # noqa: NDF401 ファイル: リンクか通常のファイルでない記録は消さずに残す
        return


def _entries(directory: Path) -> list[str]:
    """ほかの利用者が名前を差し替えられない保存先 `directory` の直下の名前（無い・確かめられなければ空）。`open_resolved` の
    記述子は `O_PATH` で開くので一覧を読めない。その記述子から `.` を読み取りで開き直して読む（名前を解き直さない）。"""
    try:
        with worker_paths.open_resolved(directory) as wd:
            worker_paths.check_unshared(wd)
            fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC, dir_fd=wd.fd)
            try:
                return sorted(os.listdir(fd))
            finally:
                os.close(fd)
    except (OSError, worker_paths.EntryError):  # 無いか確かめられない保存先は空として扱う
        return []


def _remove_launch_dirs(units_root: Path, launches: Iterable[str]) -> None:
    """単位の根 `units_root` の、起動 `launches` のリクエストの保存先を、中のリクエストごと消す（`_remove_records` と同じ条件）。"""
    top = units_root / RESUME_DIR
    for launch in launches:
        _remove_records(top / launch, _entries(top / launch))
        _remove_dir(top, launch)


def _remove_dir(top: Path, name: str) -> None:
    """保存先 `top` の直下の空のディレクトリ `name` を消す（`rmdir` はリンクをたどらない）。"""
    try:
        with worker_paths.open_resolved(top) as wd:
            worker_paths.check_unshared(wd)
            os.rmdir(name, dir_fd=wd.fd)
    except (OSError, worker_paths.EntryError):  # noqa: NDF401 ファイル: 消せない（中にほかの名前が残る）保存先は残す
        return


def wall() -> float:
    """経過の秒を測る時刻（epoch 秒。テストが差し替える）。"""
    return time.time()


class RoundNow(NamedTuple):
    """回の保存先 1 つの今。`since` は今のステップを始めた（止まった）時刻の epoch 秒で、分からなければ None。
    `cause`・`gaps` は conductor へ戻した回の、プランの結果の停止理由と欠け。"""

    state: str
    step: Optional[str]
    since: Optional[float]
    cause: Optional[dict[str, Any]] = None
    gaps: Optional[list[Any]] = None


IDLE = RoundNow("idle", None, None)


class UnitNow(NamedTuple):
    """単位 1 つの今（`branch` は単位の保存先の、単位の根からの道。`round`・`pr` は単位の最新の回）。"""

    branch: str
    round: int
    pr: Optional[int]
    now: RoundNow

    @property
    def state(self) -> str:
        return self.now.state

    @property
    def since(self) -> Optional[float]:
        return self.now.since

    def item(self, at: float) -> dict[str, Any]:
        """結果 JSON の項目（`elapsed` は時刻 `at` までの秒）。止まった単位だけ `cause` を持つ。"""
        row: dict[str, Any] = {"kind": "unit", "branch": self.branch, "round": self.round, "pr": self.pr, "state": self.state}
        row["step"] = self.now.step
        row["elapsed"] = round(at - self.since, 1) if self.since is not None else None
        if self.now.cause is not None:
            row["cause"] = self.now.cause
        return row


def _stopped_at(round_dir: Path, done: Optional[dict[str, Any]]) -> Optional[float]:
    """今の回が conductor へ戻して止まったなら、止まった時刻（選択の記録のファイルの更新時刻の epoch 秒）。"""
    if done is None or units_flow.stopped_step(done) is None:
        return None
    routes = plan_records.recorded_choices(round_dir)
    last = routes[-1] if routes else {}
    if last.get("to") != routing.CONDUCTOR or last.get("run_id") != done.get("run_id"):
        return None
    try:
        return (round_dir / plan_records.PROGRESS_FILE).stat().st_mtime
    except OSError:  # noqa: NDF401 ファイル: 読んだ直後に消えた記録は、止まりの時刻を持たないとみなす
        return None


def round_now(round_dir: Path) -> Optional[RoundNow]:
    """回の保存先 `round_dir` の今。結果を読めなければ（新しいバージョンの結果）None。"""
    try:
        _, done = plan_runs.previous(round_dir)
    except internal.InternalError:  # noqa: NDF401 ファイル: 新しいバージョンの結果は読まず、待ちの判断に使わない
        return None
    at = _stopped_at(round_dir, done)
    if done is not None and at is not None:
        cause = done["cause"] if isinstance(done.get("cause"), dict) else None
        gaps = done["gaps"] if isinstance(done.get("gaps"), list) else None
        return RoundNow("stopped", units_flow.stopped_step(done), at, cause, gaps)
    running = plan_steps.running_steps(round_dir)
    if running:
        step = max(running, key=lambda k: running[k])
        return RoundNow("running", step, running[step])
    return IDLE


def _sync_is_newer(sync: RoundNow, own: RoundNow) -> bool:
    """衝突を解く手順の今 `sync` が、単位の回の今 `own` より新しいか（動いているか止まった方を、時刻の新しい順に採る）。"""
    if sync.state == IDLE.state:
        return False
    if own.state == IDLE.state or own.since is None:
        return True
    return sync.since is not None and sync.since > own.since


def unit_dirs(units_root: Path) -> list[Path]:
    """単位の根 `units_root` の下の単位の保存先（道の順）。`run.json` を持つ番号のディレクトリを子に持つものを単位とし、
    その下（回の中身・衝突を解く手順の保存先）へは降りない。最初の回より先に衝突を解く手順だけが走った単位は、その手順の
    保存先（`<単位>/base-sync`）でなく元の単位を返す。"""
    found = set()
    for top, dirs, _ in os.walk(units_root):
        here = Path(top)
        if any(d.isdigit() and (here / d / plan_runner.RUN_FILE).is_file() for d in dirs):
            found.add(here.parent if here.name == queue_decide.BASE_SYNC and here != units_root else here)
            dirs.clear()
        else:
            dirs.sort()
    return sorted(found)


def _signature(round_dir: Path) -> tuple[Optional[int], ...]:
    """回の今を読む記録の更新時刻（ns）の組。同じなら前に読んだ今をそのまま使う。"""
    names = ("", plan_runner.RUN_FILE, plan_runner.RESULTS_DIR, plan_records.PROGRESS_FILE, plan_steps.STEPS_DIR, units_flow.PR_NUMBER_FILE)
    got = []
    for name in names:
        try:
            got.append((round_dir / name).stat().st_mtime_ns)
        except OSError:  # まだ無い記録は、無いことを組に入れる
            got.append(None)
    return tuple(got)


class UnitsReader:
    """1 つの工程のステップの単位の根 `units_root` を、`ndf progress wait` の待ちの間に繰り返し読む。記録が変わらない回は
    読み直さない（待ちの読み取りごとに、止まった回の記録を先頭から読み直さない）。"""

    def __init__(self, units_root: Path) -> None:
        self.units_root = units_root
        self._seen: dict[Path, tuple[tuple[Optional[int], ...], Optional[RoundNow], Optional[int]]] = {}

    def _round(self, round_dir: Path) -> tuple[Optional[RoundNow], Optional[int]]:
        sig = _signature(round_dir)
        held = self._seen.get(round_dir)
        if held is not None and held[0] == sig and (held[1] is None or held[1].state != "running"):
            # 動いている回は、記録が変わらなくても子のプロセスが終わりうるので読み直す（`plan_steps.running_steps`）
            return held[1], held[2]
        got = (round_now(round_dir), units_flow.round_pr(round_dir))
        self._seen[round_dir] = (sig, *got)
        return got

    def unit(self, unit_dir: Path) -> Optional[UnitNow]:
        """単位の保存先 `unit_dir` の今。最新の回と、衝突を解く手順の最新の回のうち新しい方の今を採る。回を読めなければ None。
        最初の回より先に衝突を解く手順だけが走った単位は、その手順の今を採り、回の番号を 0 にする。"""
        round_dir = units_flow.latest_round(unit_dir)
        sync_dir = units_flow.latest_round(unit_dir / queue_decide.BASE_SYNC)
        sync = self._round(sync_dir)[0] if sync_dir is not None else None
        branch = unit_dir.relative_to(self.units_root).as_posix()
        if round_dir is None:
            return UnitNow(branch, 0, None, sync) if sync is not None else None
        own, pr = self._round(round_dir)
        if own is None:
            return None
        now = sync if sync is not None and _sync_is_newer(sync, own) else own
        return UnitNow(branch, int(round_dir.name), pr, now)

    def __call__(self) -> list[UnitNow]:
        """単位の根の下の、単位の今（道の順）。"""
        return [u for u in (self.unit(d) for d in unit_dirs(self.units_root)) if u is not None]


class WaitFor(NamedTuple):
    """`ndf progress wait` の待ち方。`seconds` は待つ秒数の上限、`after` は返す単位の止まりの下限の時刻（epoch 秒。`--after`）。"""

    seconds: float
    after: Optional[float] = None


def _after_args(after: Optional[float]) -> tuple[str, ...]:
    # 丸めると、返した止まりの時刻より小さくなり、同じ止まりをもう一度返す。`repr` は float を丸めずに書く
    return () if after is None else ("--after", repr(float(after)))


def wait_command(machine_id: str, after: Optional[float]) -> dict[str, Any]:
    """`ndf progress wait` を打ち直すコマンド。`after` があれば、その時刻より後の単位の止まりだけを返す（`--after`）。"""
    return result.command(TOOL, "wait", machine_id, *_after_args(after))


def unit_resume_command(machine_id: str, unit: UnitNow, after: Optional[float]) -> dict[str, Any]:
    """止まった単位 `unit` の再開を、動いている工程へ渡すコマンド（`ndf progress resume`）。その止まりの時刻を `--stopped-at` で
    渡し、ほかの止まりを再開しない。`after` は続けて打つ `wait` へ運ぶ。"""
    assert unit.since is not None, "止まった単位は止まりの時刻を持つ（`round_now`）"
    return result.command(TOOL, "resume", machine_id, "--unit", unit.branch, "--stopped-at", repr(unit.since), *_after_args(after))


def unit_rows(units: Sequence[UnitNow], machine_id: str, after: Optional[float], new: Collection[str] = ()) -> list[dict[str, Any]]:
    """単位の、結果 JSON の項目。conductor へ戻した単位は、再開のコマンド（`next`）を持つ。`new` の単位（この `wait` が新たに
    見つけた止まり）は `new_stop: true` を持つ。"""
    at = wall()
    rows = []
    for u in units:
        row = u.item(at)
        if u.state == "stopped":
            row["new_stop"] = u.branch in new
            row["next"] = unit_resume_command(machine_id, u, after)
        rows.append(row)
    return rows


def mark_current(work_root: Path, step_dir: Path) -> None:
    """工程を流す作業がステップを始めるときに、そのステップの保存先 `step_dir` と、書いた作業（プロセスの組とホスト）を、作業の
    保存先 `work_root` の目印に書く。`wait` と `resume` は DB を読まずに、この目印から今のステップの単位の根を決める。"""
    # 目印を書き直す前に、そのステップの前の起動の ID を消す（新しい作業が受け付けを始めるまで、`resume` が前の起動の ID と
    # 新しい目印を組み合わせて受けない）
    _remove_records(step_dir / issue_values.UNITS_DIR, (LAUNCH_FILE,))
    record = {"step": step_dir.relative_to(work_root).as_posix(), "pgid": os.getpgrp(), "host": socket.gethostname()}
    # 既存の名前を開いてたどらず、新しい inode を公開する（共有の保存先でも、置かれたリンクの先を書き換えない）
    with worker_paths.open_or_create(work_root) as wd:
        worker_paths.write_file(wd, CURRENT_FILE, json.dumps(record) + "\n", private=True)


class Marker(NamedTuple):
    """目印（`mark_current`）の中身。`root` は今のステップの単位の根、`pgid`・`host` は目印を書いた作業。"""

    root: Path
    pgid: int
    host: Any


def current_marker(work_root: Path) -> Optional[Marker]:
    """作業の保存先 `work_root` の目印（`mark_current`）。ステップをまだ始めていないか、目印を書いた作業がこのホストでもう
    動いていなければ（次の作業の起動の間に残った前の目印）None。別のホストの作業は確かめられないので使う。"""
    try:
        record = json.loads((work_root / CURRENT_FILE).read_text(encoding="utf-8"))
        step, pgid, host = record["step"], record["pgid"], record["host"]
    except (OSError, ValueError, TypeError, KeyError):  # noqa: NDF401 ファイル: 目印が無い・書きかけなら、ステップをまだ始めていない
        return None
    if not isinstance(step, str) or not step or not isinstance(pgid, int):
        return None
    if host == socket.gethostname() and not process_group.group_alive(pgid):
        return None
    return Marker(work_root / step / issue_values.UNITS_DIR, pgid, host)


def current_root(work_root: Path) -> Optional[Path]:
    """作業の保存先 `work_root` の目印（`current_marker`）が指す、今のステップの単位の根（使えなければ None）。"""
    marker = current_marker(work_root)
    return marker.root if marker is not None else None


class UnitsWatch:
    """`ndf progress wait` の 1 回の待ちの間の、単位の見張り。単位の根は読み取りごとに `root_of()`（`current_root`。ファイルを
    1 つ読むだけで DB は読まない）で決め直し、待つ間に工程かステップ（世代）が変われば、新しい根の読み手に替える（先の工程から
    待ち始めても、実装の工程の単位を読む）。`after`（epoch 秒）より後に conductor へ戻した単位だけを返す。"""

    def __init__(self, root_of: Callable[[], Optional[Path]], after: float) -> None:
        self._root_of, self.after = root_of, after
        self._reader: Optional[UnitsReader] = None
        self.units: list[UnitNow] = []

    def poll(self) -> list[UnitNow]:
        """単位を読み直し、`after` より後に conductor へ戻した単位（戻した順）を返す。読んだ単位は `units` に残る。"""
        root = self._root_of()
        if root is None:
            self._reader = None
        elif self._reader is None or self._reader.units_root != root:
            self._reader = UnitsReader(root)
        self.units = self._reader() if self._reader is not None else []
        return back_to_conductor(self.units, self.after)


def back_to_conductor(units: Sequence[UnitNow], after: float) -> list[UnitNow]:
    """時刻 `after`（epoch 秒）より後に conductor へ戻した単位（戻した順）。それより前の止まりは、前の作業のものか、前の待ちが
    返したものとして数えない。"""
    hits = [(u.since, u) for u in units if u.state == "stopped" and u.since is not None and u.since > after]
    return [u for _, u in sorted(hits, key=lambda h: h[0])]


def returned_report(machine_id: str, units: Sequence[UnitNow], back: Sequence[UnitNow]) -> dict[str, Any]:
    """単位が conductor へ戻した `wait` の結果。種類は最初に戻した単位の停止理由。`next` は返した止まりより後の止まりだけを返す
    `wait` で、止まった単位の項目の `next` は、その単位を動いている工程で続ける再開のコマンドである。"""
    first, after = back[0], back[-1].since
    cause = first.now.cause
    kind = str(cause["kind"]) if cause is not None and "kind" in cause else "unknown"
    why = f"（{cause['detail']}）" if cause is not None and "detail" in cause else ""
    pr = f"、PR #{first.pr}" if first.pr is not None else ""
    detail = f"単位 {first.branch}（回 {first.round}{pr}）がステップ {first.now.step} で conductor へ戻した{why}"
    others = [u.branch for u in units if u.state == "running"]
    if others:
        detail += f"。ほかの単位はまだ動いている: {'、'.join(others)}"
    extra: dict[str, Any] = {}
    if kind == "incomplete":
        # 欠けの停止は欠けを持つ（結果のコントラクト）。単位の結果の欠けを運び、無ければ止まったステップを欠けにする
        extra["gaps"] = first.now.gaps if first.now.gaps else [{"kind": "step", "name": first.now.step, "reason": detail}]
    items = unit_rows(units, machine_id, after, {u.branch for u in back})
    return result.stopped(
        TOOL, kind, detail, items=items, metrics={"machine_id": machine_id}, next=wait_command(machine_id, after), **extra
    )


def add_arguments(sub: Any) -> None:
    """`ndf progress` の `wait` の `--after` と、`resume` の引数。"""
    help_after = "この時刻（epoch 秒）より後に conductor へ戻した単位だけを返す（単位の止まりを返した wait の next が渡す）"
    sub.choices["wait"].add_argument("--after", type=float, help=help_after)
    r = sub.add_parser("resume", help="conductor へ戻して止まった単位の再開を、動いている工程へ渡す")
    r.add_argument("machine_id")
    r.add_argument("--unit", required=True, help="止まった単位（wait の結果の単位の項目の branch）")
    help_stop = "再開する止まりの時刻（epoch 秒。wait の結果の単位の項目の next が渡す）。単位の今の止まりと違えば再開しない"
    r.add_argument("--stopped-at", type=float, required=True, help=help_stop)
    r.add_argument("--after", type=float, help="続けて打つ wait へ渡す時刻（epoch 秒。wait の結果の単位の項目の next が渡す）")


# --- 止まった単位の再開（`ndf progress resume`） --------------------------------------------------------------


def poll_seconds() -> float:
    """動いている工程が再開のリクエストを読む間隔の秒（`ndf progress wait` の読み取りの間隔と同じ）。"""
    return float(limits.value(plan_cli.WAIT_POLL, "interval"))


class Requests:
    """工程の単位の再開のリクエスト（単位の根 `units_root` の下の、単位のキー → 単位のブランチ）。`take` は、渡したキーのうち、
    この起動（`launch`）と今の止まりに結び付いたリクエストのある単位を返す。読んだリクエストは、止まりが違っても消す
    （古い止まりへの再開を、後の止まりに当てない）。受け付けるのは `open` から `suspend`（か `close`）までの間だけである。"""

    def __init__(self, units_root: Path, branches: Mapping[str, str]) -> None:
        self.units_root, self.branches = units_root, branches
        self.launch = uuid.uuid4().hex
        self.halted = False

    def _dir(self, key: str) -> Path:
        return self.units_root / self.branches[key]

    def take(self, keys: Collection[str]) -> list[str]:
        held = [k for k in keys if resume_request(self.units_root, self.launch, self.branches[k]).is_file()]
        if not held:
            return []
        reader = UnitsReader(self.units_root)
        found = []
        for key in held:
            path = resume_request(self.units_root, self.launch, self.branches[key])
            asked = _requested_stop(path, self.launch)
            _remove_records(path.parent, (path.name,))
            now = reader.unit(self._dir(key))
            if asked is not None and now is not None and now.state == "stopped" and now.since == asked:
                found.append(key)
        return found

    def open(self) -> None:
        """受け付けを始める。前の起動の、再開を読まなくなった目印と、リクエストの保存先（強制終了で残ったものと、利用上限などで
        読まずに引き継いだもの）を消し、この起動の ID を書く。引き継いだリクエストは、この起動が止まった単位をすべて止まった
        ステップから始めることで果たす。"""
        _remove_records(self.units_root, (HALT_FILE,))
        _remove_launch_dirs(self.units_root, _entries(self.units_root / RESUME_DIR))
        self.reopen()

    def reopen(self) -> None:
        """この起動の ID を書く（`open` と、最後の読み取りで単位を始め直した後の `units_flow.Ops.reopening`）。"""
        units_flow.write_round_record(self.units_root, LAUNCH_FILE, self.launch + "\n")

    def suspend(self) -> None:
        """受け付けを閉じる（`units_flow.Ops.closing`）。この起動が書いた ID だけを消す。後から書く `resume` は、読み直した ID が
        違うので自分のリクエストを消して受けない。閉じる前に書き終えたリクエストは、この後の最後の読み取りが受ける。"""
        if published_launch(self.units_root) == self.launch:
            _remove_records(self.units_root, (LAUNCH_FILE,))

    def close(self) -> None:
        """受け付けを終える。ID を消し、この起動のリクエストの保存先を消す。単位を始め直さなくなった後（`halt`）は、受けたまま
        読まなかったリクエストを残し、次の起動へ引き継ぐ（次の起動の `open` が消す）。"""
        self.suspend()
        if not self.halted:
            _remove_launch_dirs(self.units_root, (self.launch,))

    @contextlib.contextmanager
    def accepting(self) -> Iterator[Requests]:
        """`open` から `close` までの間（単位を流す処理が例外で抜けても、受け付けを終える）。"""
        self.open()
        try:
            yield self
        finally:
            self.close()

    def halt(self) -> None:
        """この起動が単位を始め直さなくなった目印を書く（`resume` が受けずに理由を返す。`units_flow.Ops.on_halt`）。"""
        self.halted = True
        path = self.units_root / HALT_FILE
        if not path.exists():
            self.units_root.mkdir(parents=True, exist_ok=True)
            path.write_text(f"{wall()!r}\n", encoding="utf-8")


def _requested_stop(path: Path, launch: str) -> Optional[float]:
    """再開のリクエストが指す止まりの時刻。読めないか、起動 `launch` へのリクエストでなければ None（再開しない）。"""
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
        held, asked_launch = got.get("stopped_at"), got.get("launch")
    except (OSError, ValueError, AttributeError):  # noqa: NDF401 ファイル: 消えかけ・書きかけのリクエストは再開に使わない
        return None
    if asked_launch != launch:
        return None
    return float(held) if isinstance(held, (int, float)) and not isinstance(held, bool) else None


def published_launch(units_root: Path) -> Optional[str]:
    """単位の根 `units_root` の、単位を流す処理の起動の ID（`Requests.open`。受け付けを終えると消える）。受け付けていなければ None。"""
    try:
        got = (units_root / LAUNCH_FILE).read_text(encoding="utf-8").strip()
    except OSError:  # noqa: NDF401 ファイル: 単位を流す処理がまだ起動していない
        return None
    return got if got != "" else None


class Target(NamedTuple):
    """再開を渡す先の工程。`root` は動いている工程のステップの単位の根（まだ無ければ None）、`live` は工程を流す作業が動いているか。
    `same` は、`root` を読んだ時の目印（書いた作業と、その作業が動いていること）が今も同じかを読み直す（リクエストを書いた後に、
    起動の ID と組で照らす。目印と ID はファイルを読むだけで、工程の稼働の排他を取り直さない）。"""

    machine_id: str
    root: Optional[Path]
    live: bool
    same: Callable[[], bool] = lambda: True


def _resume_refused(branch: str, now: Optional[UnitNow], stopped_at: float, halted: bool) -> Optional[str]:
    """単位 `branch` の今 `now` に、止まりの時刻 `stopped_at` の再開を渡せない理由（渡せれば None）。`halted` は、動いている工程が
    再開のリクエストを読まなくなった目印（`HALT_FILE`）があるか。"""
    if now is None:
        return f"単位 {branch} は、動いている工程のステップの単位に無い"
    if now.state != "stopped":
        return f"単位 {branch} は conductor へ戻して止まっていない（今の状態 {now.state}）"
    if now.since != stopped_at:
        return f"単位 {branch} の今の止まりは、再開を頼んだ止まり（時刻 {stopped_at!r}）と違う（前の再開の後に、また止まった）"
    if halted or (now.now.cause is not None and now.now.cause.get("kind") == USAGE_LIMIT):
        # 利用上限はすべての単位に効く。工程はこの実行の間は単位を始め直さない（`units_flow._Flow.halted`）
        return "動いている工程は、利用上限か作業場所への反映の停止で、この実行の間は単位を始め直さない（工程が止まった後に流し直す）"
    return None


def request_resume(target: Target, branch: str, stopped_at: float, after: Optional[float]) -> dict[str, Any]:
    """conductor へ戻した単位 `branch` の、時刻 `stopped_at` の止まりの再開のリクエストを書く。工程が動いていなければ、工程の
    打ち直し（`ndf progress next`）を返す。今の止まりが違う・工程が受けられない止まりなら、理由と次の `wait` を返す。"""
    mid = target.machine_id
    if not target.live or target.root is None:
        detail = f"ステートマシン {mid} の工程を流す作業が動いていない。工程を打ち直すと、止まった単位は止まったステップから続く"
        return result.stopped(TOOL, "precondition", detail, next=result.command(TOOL, "next", mid))
    unit_dir = target.root / branch
    now = UnitsReader(target.root).unit(unit_dir) if unit_dir in unit_dirs(target.root) else None
    refused = _resume_refused(branch, now, stopped_at, (target.root / HALT_FILE).exists())
    if refused is not None:
        return result.stopped(TOOL, "precondition", refused, next=wait_command(mid, after))
    assert now is not None
    launch = published_launch(target.root)
    if launch is None:
        detail = f"動いている工程は、まだ単位の再開を受け付けていない（単位 {branch} は、工程が単位を流し始めると止まったステップから続く）"
        return result.stopped(TOOL, "precondition", detail, next=wait_command(mid, after))
    request = json.dumps({"at": wall(), "stopped_at": stopped_at, "launch": launch, "branch": branch}) + "\n"
    path = resume_request(target.root, launch, branch)
    units_flow.write_round_record(path.parent, path.name, request)
    if not target.same() or published_launch(target.root) != launch:
        # 書く間に工程が打ち直されたか、受け付けを終えた。書いたリクエストは誰も受けないので消して受けない（後の起動のリクエストは消さない）
        _remove_records(path.parent, (path.name,))
        detail = f"再開を渡す間に、ステートマシン {mid} の工程が入れ替わったか、再開の受け付けを終えた。wait で今の単位の止まりを読み直す"
        return result.stopped(TOOL, "precondition", detail, next=wait_command(mid, after))
    summary = f"単位 {branch} の再開を工程へ渡した。工程は空いた並列のスロットで、止まったステップ {now.now.step} から続ける"
    return result.result(TOOL, result.OK, summary, items=[now.item(wall())], metrics={"machine_id": mid}, next=wait_command(mid, after))
