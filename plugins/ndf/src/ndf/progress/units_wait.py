"""`ndf progress wait` が読む、工程「実装」の単位の今と、止まった単位の再開のリクエスト（#5230）。

単位の今は、単位を流す処理（`units_flow`・`units_invoke`）が書く回の記録から読む（新しい記録は書かない）。

| 状態 | 読む記録 |
| --- | --- |
| `stopped`（conductor へ戻した） | 今の `run.json` の回の結果のバックアップが `stopped` で、その回の最後の選択の記録（`route_chosen`）が conductor へ向く。止まった時刻は選択の記録のファイルの更新時刻（秒より細かい） |
| `running` | 子のプロセスの記録（`steps/<ステップ>.pid.json`）が残り、その子のプロセスの組が動いているステップがある（`plan_steps.running_steps`） |
| `idle` | どちらでもない（ステップの間か、回が終わった） |

止まった回を同じ保存先で打ち直すと `run.json` のキーが変わり、前の結果は今の回のものでなくなるので、止まりとして読まない。
単位の保存先の下の、衝突を解く手順の保存先（`<単位>/base-sync/<番号>`）は別の単位にせず、元の単位の今に含める。

止まった単位の再開（`ndf progress resume`）は、単位の保存先へリクエスト（`RESUME_FILE`）を書くだけである。リクエストを受けるのは動いている
工程の単位を流す処理（`units_flow.flow`。`Requests.take` を `Ops.resumed` に渡す）で、空いた並列のスロットで、単位の起動の経路
（`units_invoke._start_unit`。単位の範囲の指示と環境変数を組み直す）から止まったステップの続きを流す。工程の外で単位のプランを
打たないので、単位の起動の環境が欠けず、結果は工程のマージと後の単位の起動に入る。
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Collection, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.contracts import internal, limits, result, routing
from ndf.core.plan import cli as plan_cli
from ndf.core.plan import queue_decide
from ndf.core.plan import records as plan_records
from ndf.core.plan import runner as plan_runner
from ndf.core.plan import steps as plan_steps
from ndf.progress import plan_runs, units_flow

# 単位の保存先の、止まった単位の再開のリクエスト（`ndf progress resume` が書き、動いている工程の `units_flow.flow` が消費する）
RESUME_FILE = "resume.json"
# `ndf progress` の名前（`run_failed.TOOL` と同じ求め方。run_failed を読むと読み込みが循環する）
TOOL = __package__.rpartition(".")[2]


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
    その下（回の中身・衝突を解く手順の保存先）へは降りない。"""
    found = []
    for top, dirs, _ in os.walk(units_root):
        here = Path(top)
        if any(d.isdigit() and (here / d / plan_runner.RUN_FILE).is_file() for d in dirs):
            found.append(here)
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
        """単位の保存先 `unit_dir` の今。最新の回と、衝突を解く手順の最新の回のうち新しい方の今を採る。回を読めなければ None。"""
        round_dir = units_flow.latest_round(unit_dir)
        if round_dir is None:
            return None
        own, pr = self._round(round_dir)
        if own is None:
            return None
        sync_dir = units_flow.latest_round(unit_dir / queue_decide.BASE_SYNC)
        sync = self._round(sync_dir)[0] if sync_dir is not None else None
        now = sync if sync is not None and _sync_is_newer(sync, own) else own
        return UnitNow(unit_dir.relative_to(self.units_root).as_posix(), int(round_dir.name), pr, now)

    def __call__(self) -> list[UnitNow]:
        """単位の根の下の、単位の今（道の順）。"""
        return [u for u in (self.unit(d) for d in unit_dirs(self.units_root)) if u is not None]


class WaitFor(NamedTuple):
    """`ndf progress wait` の待ち方。`seconds` は待つ秒数の上限、`after` は返す単位の止まりの下限の時刻（epoch 秒。`--after`）。"""

    seconds: float
    after: Optional[float] = None


def _after_args(after: Optional[float]) -> tuple[str, ...]:
    return () if after is None else ("--after", f"{after:.6f}")


def wait_command(machine_id: str, after: Optional[float]) -> dict[str, Any]:
    """`ndf progress wait` を打ち直すコマンド。`after` があれば、その時刻より後の単位の止まりだけを返す（`--after`）。"""
    return result.command(TOOL, "wait", machine_id, *_after_args(after))


def unit_resume_command(machine_id: str, branch: str, after: Optional[float]) -> dict[str, Any]:
    """止まった単位 `branch` の再開を、動いている工程へ渡すコマンド（`ndf progress resume`）。`after` は続けて打つ `wait` へ運ぶ。"""
    return result.command(TOOL, "resume", machine_id, "--unit", branch, *_after_args(after))


def unit_rows(units: Sequence[UnitNow], machine_id: str, after: Optional[float]) -> list[dict[str, Any]]:
    """単位の、結果 JSON の項目。conductor へ戻した単位は、再開のコマンド（`next`）を持つ。"""
    at = wall()
    return [{**u.item(at), "next": unit_resume_command(machine_id, u.branch, after)} if u.state == "stopped" else u.item(at) for u in units]


class UnitsWatch:
    """`ndf progress wait` の 1 回の待ちの間の、単位の見張り。単位の根は `root_of()` で決め、動いている工程がまだステップを
    始めていなければ（None）次の読み取りで決め直す。`after`（epoch 秒）より後に conductor へ戻した単位だけを返す。"""

    def __init__(self, root_of: Callable[[], Optional[Path]], after: float) -> None:
        self._root_of, self.after = root_of, after
        self._reader: Optional[UnitsReader] = None
        self.units: list[UnitNow] = []

    def poll(self) -> list[UnitNow]:
        """単位を読み直し、`after` より後に conductor へ戻した単位（戻した順）を返す。読んだ単位は `units` に残る。"""
        if self._reader is None:
            root = self._root_of()
            self._reader = UnitsReader(root) if root is not None else None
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
    items = unit_rows(units, machine_id, after)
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
    r.add_argument("--after", type=float, help="続けて打つ wait へ渡す時刻（epoch 秒。wait の結果の単位の項目の next が渡す）")


# --- 止まった単位の再開（`ndf progress resume`） --------------------------------------------------------------


def poll_seconds() -> float:
    """動いている工程が再開のリクエストを読む間隔の秒（`ndf progress wait` の読み取りの間隔と同じ）。"""
    return float(limits.value(plan_cli.WAIT_POLL, "interval"))


class Requests:
    """工程の単位の再開のリクエスト（単位のキー → 単位の保存先）。`take` は、渡したキーのうちリクエストのある単位を返し、そのリクエストを消す。"""

    def __init__(self, unit_dirs: Mapping[str, Path]) -> None:
        self.unit_dirs = unit_dirs

    def take(self, keys: Collection[str]) -> list[str]:
        found = [k for k in keys if (self.unit_dirs[k] / RESUME_FILE).is_file()]
        for key in found:
            (self.unit_dirs[key] / RESUME_FILE).unlink(missing_ok=True)
        return found

    def clear(self) -> None:
        """前の起動の後に残ったリクエストを消す（工程の起動は止まった単位をすべて始めるので、リクエストは要らない）。"""
        self.take(list(self.unit_dirs))


class Target(NamedTuple):
    """再開を渡す先の工程。`root` は動いている工程のステップの単位の根（まだ無ければ None）、`live` は工程を流す作業が動いているか。"""

    machine_id: str
    root: Optional[Path]
    live: bool


def request_resume(target: Target, branch: str, after: Optional[float]) -> dict[str, Any]:
    """conductor へ戻した単位 `branch` の再開のリクエストを書く。工程が動いていなければ、工程の打ち直し（`ndf progress next`）を返す。"""
    mid = target.machine_id
    if not target.live or target.root is None:
        detail = f"ステートマシン {mid} の工程を流す作業が動いていない。工程を打ち直すと、止まった単位は止まったステップから続く"
        return result.stopped(TOOL, "precondition", detail, next=result.command(TOOL, "next", mid))
    unit_dir = target.root / branch
    now = UnitsReader(target.root).unit(unit_dir) if unit_dir in unit_dirs(target.root) else None
    if now is None or now.state != "stopped":
        if now is None:
            detail = f"単位 {branch} は、動いている工程のステップの単位に無い"
        else:
            detail = f"単位 {branch} は conductor へ戻して止まっていない（今の状態 {now.state}）"
        return result.stopped(TOOL, "precondition", detail, next=wait_command(mid, after))
    units_flow.write_round_record(unit_dir, RESUME_FILE, json.dumps({"at": wall()}) + "\n")
    summary = f"単位 {branch} の再開を工程へ渡した。工程は空いた並列のスロットで、止まったステップ {now.now.step} から続ける"
    return result.result(TOOL, result.OK, summary, items=[now.item(wall())], metrics={"machine_id": mid}, next=wait_command(mid, after))
