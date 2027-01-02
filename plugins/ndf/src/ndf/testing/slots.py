"""テストのスロット（#2711）。手元の検査を作業マシンのスロットに収め、メモリが下限を割ったら待つか止める。

スロットは重い起動の 1 つのスロット（`ndf.slot_pool`。LLM の CLI と同じ保存先を使う。#3368）である。重いテスト・軽いテスト・
静的解析は、どれも CPU の割り当てで数え、合計を 1 つの上限に収める（`cpu_budget`。#8176）。AI の起動の分は数えない。
オーナー 1 つにつき番号付きのカーネルのロック（`slot-<番号>.lock`）を持つ（決定 1）。オーナーのプロセスが消えるとカーネルがロックを解くため、
生死の判定もオーナーの番号も要らない。ロックの記述子は子へ受け継がせない。

保存先の形:

    <スロットの保存先>/
    ├── slot-0.lock  slot-1.lock …   # スロット 1 つにつき 1 つ。消さない
    ├── slot-0.json  slot-1.json …   # 今のオーナーの記述（started_at・worktree・pid・kind・cpus・weight_mib）
    ├── check-wait-….json  ….lock    # 順番を待つ検査の記述（`check_waits`）。待ち終われば消す
    ├── pool.lock                    # スロットを取る判定の排他
    ├── cpu.json                     # 直近 1 分あまりの、使われた CPU の秒と割り当ての合計（`outside_load`）
    ├── stop.json                    # 最後にメモリで止めた時刻
    └── events.jsonl                 # スロットの記録（検査 1 本の終わりに 1 行）

使い方（実行の関数は `Popen` の前後だけを包む）:

    with slots.gate(command, cwd) as held:          # 取れるまで待つ。諦めたら Stopped
        proc = MeasuredPopen(held.command, env={**env, **held.env}, start_new_session=True,
                             preexec_fn=held.preexec)       # exec の前に OOM の優先度を上げる
        held.watch(proc)                            # メモリの監視を始める
        proc.wait()
        held.cpu_seconds = proc.cpu_seconds         # 記録に残す、使った CPU の秒
                                                    # 出るときに監視が止めていれば Stopped
"""

from __future__ import annotations

import logging
import os
import subprocess
import threading
import time
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from filelock import Timeout

from ndf import identity, process_group, slot_pool
from ndf.contracts import limits as policies
from ndf.testing import check_kinds, check_waits, cpu_budget, declared
from ndf.testing import limits as limits_mod
from ndf.testing import machine, outside_load, records, weight, workers
from ndf.values import ACTIONS_ENV

# 記録の結果（FINISHED など）は records の名前を slots からも読めるように再び公開する
from ndf.testing.records import FINISHED, GAVE_UP, INTERRUPTED, MEMORY_STOPPED

log = logging.getLogger(__name__)

# スロットを持つ実行の子孫が受け継ぐ環境変数（入れ子の実行はスロットを取らず待たない。I3）
HELD_ENV = "NDF_TEST_SLOT_HELD"
# CI で動いていることを示す環境変数。CI ではスロットを取らない（決定 12）
CI_ENV = ACTIONS_ENV
# スロットの保存先を別の開発コンテナと共有するときの環境変数（決定 8）
SLOTS_DIR_ENV = "NDF_TEST_SLOTS_DIR"
SLOTS_DIR_NAME = "test-slots"
# スロットとメモリを確かめる間隔
POLL_SECONDS = 2.0
# 1 回の下限割れで止めた後、次に止めるまで空ける秒の方針（contracts/limits/test-slots.stop-interval.json。I6）
STOP_INTERVAL = "test-slots.stop-interval"
# テストの組を止める猶予と間隔の方針（contracts/limits/procs.stop-test.json）
STOP_TEST = "procs.stop-test"
STOP_FILE = "stop.json"

# スロットの記録の結果の語 → 停止理由の表の種類。待ちの上限で諦めた（スロットを持つ実行は動いている）は wait_timeout、
# メモリの見張りで止めたは作業マシンの資源の待ちとして infra_wait（終了コードが落ちたテストの 1 と重ならない。I9）
CAUSE_OF = {GAVE_UP: "wait_timeout", MEMORY_STOPPED: "infra_wait"}

ReadMemory = Callable[[], "int | None"]


class Stopped(Exception):
    """待ちを諦めたか、メモリで止めた。落ちたテストとして数えない（終了コードは `command` が停止理由の表の種類から引く。I9）。"""

    def __init__(self, reason: str, waited_seconds: float, available_mib: int | None):
        self.reason = reason
        self.waited_seconds = waited_seconds
        self.available_mib = available_mib
        super().__init__(self.summary())

    @property
    def cause(self) -> str:
        """停止理由の表の種類（`CAUSE_OF`）。"""
        return CAUSE_OF[self.reason]

    def summary(self) -> str:
        memory = "測れない" if self.available_mib is None else f"{self.available_mib} MiB"
        if self.reason == GAVE_UP:
            return f"スロットを {self.waited_seconds:.0f} 秒待って諦めた（使えるメモリ: {memory}）"
        return f"使えるメモリが下限を割ったので止めた（{memory}、待った秒: {self.waited_seconds:.0f}）"


def slots_location(environ: Mapping[str, str] | None = None) -> Path:
    """スロットの保存先。`NDF_TEST_SLOTS_DIR` があればそこで、状態の保存先に触れない。無ければ状態の保存先の下。

    エントリポイント（`ndf.cli`）もサブコマンドの前に同じ用意をするが、`slots.gate` はエントリポイントを通らずにも呼べるので、ここでも用意する。
    """
    env = os.environ if environ is None else environ
    if env.get(SLOTS_DIR_ENV):
        return Path(env[SLOTS_DIR_ENV])
    return identity.prepare_state_dir(identity.load()) / SLOTS_DIR_NAME


@dataclass
class _MemoryMonitor:
    """スロットを持つ実行のメモリの監視。下限を割ったら、最後に始めた実行だけを前の停止から 30 秒空けて止める。"""

    directory: Path
    floor_mib: int
    poll: float
    read_memory: ReadMemory
    on_stop: Callable[[int], None]
    _stop: threading.Event = field(default_factory=threading.Event)
    _thread: threading.Thread | None = None

    def start(self, proc: subprocess.Popen, index: int, started_at: float) -> None:
        self._thread = threading.Thread(target=self._run, args=(proc, index, started_at), name="ndf-test-slot-monitor", daemon=True)
        self._thread.start()

    def _run(self, proc: subprocess.Popen, index: int, started_at: float) -> None:
        while not self._stop.wait(self.poll):
            if proc.poll() is not None:
                return
            available = self.read_memory()
            if available is None or available >= self.floor_mib:
                continue
            if not self._is_last_started(index, started_at) or not self._claim_stop(index):
                continue
            self.on_stop(available)
            log.warning("使えるメモリが下限を割ったのでテストを止める", extra={"available_mib": available, "slot": index})
            process_group.stop_group(proc, grace_key=STOP_TEST)
            return

    def _is_last_started(self, own_index: int, started_at: float) -> bool:
        """保存先の全てのオーナーの記述を読み、自分より後に始めた生きた実行が無ければ真（決定 6・決定 14）。"""
        mine = (started_at, own_index)
        for path in self.directory.glob(f"{slot_pool.SLOT_PREFIX}*.json"):
            index = slot_pool.slot_index(path)
            if index is None or index == own_index:
                continue
            started = slot_pool.read_field(path, "started_at")
            if not isinstance(started, (int, float)) or (started, index) <= mine:
                continue
            if slot_pool.is_owned(self.directory, index):
                return False  # 後に始めた実行が生きている
        return True

    def _claim_stop(self, index: int) -> bool:
        """前の停止から `STOP_INTERVAL` の秒が経っていれば停止の時刻を書いて真を返す（I6）。"""
        try:
            with slot_pool.lock(self.directory / (STOP_FILE + ".lock")).acquire(timeout=records.record_lock_seconds()):
                last = slot_pool.read_field(self.directory / STOP_FILE, "at")
                now = time.time()
                if isinstance(last, (int, float)) and now - last < policies.value(STOP_INTERVAL, "interval"):
                    return False
                slot_pool.write_json(self.directory / STOP_FILE, {"at": now, "slot": index})
                return True
        except (OSError, Timeout):  # noqa: NDF401 ファイル: 停止の時刻を読み書きできないときは止めない
            return False

    def finish(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join()


@dataclass
class Held:
    """スロットを持つ実行。重くない・入れ子・CI・保存先を使えないときは何もしない形（`index` が None）で返る。

    子は `command`（並列の数を割り当てに収めたコマンド。None なら渡したコマンドのまま）を `env` で起動する。呼び手は、子が使った
    CPU の秒を `cpu_seconds` に入れる（測れなければ None のまま）。
    """

    env: dict[str, str] = field(default_factory=dict)
    command: str | None = None
    cpu_seconds: float | None = None
    waited_seconds: float = 0.0
    index: int | None = None
    note: str = ""
    measured: bool = True
    memory_stopped: bool = False
    available_mib: int | None = None
    started_at: float = 0.0
    _monitor: _MemoryMonitor | None = None

    @property
    def preexec(self) -> Callable[[], None] | None:
        """`Popen` の `preexec_fn` へ渡す関数。子が exec する前にテストの OOM の優先度を上げる（決定 7）。

        Popen の後に親から書くと、書くより先に fork した子孫（`cd sub && pytest -n 4` の pytest など）が
        既定の優先度のまま残るため、exec の前に子自身が書く。何もしない形では None。
        """
        return None if self.index is None else machine.raise_own_oom_score

    def watch(self, proc: subprocess.Popen) -> None:
        """メモリの監視を始める。何もしない形と、監視しない形では何もしない。"""
        if self.index is None or not self.measured:
            return
        assert self._monitor is not None
        self._monitor.start(proc, self.index, self.started_at)

    def _run_without_slot(self, note: str) -> None:
        """スロットを取らずに走らせる形にする（監視もしない）。"""
        self.index, self._monitor = None, None
        self.note = note

    def _stopped_by_memory(self, available: int) -> None:
        self.available_mib = available
        self.memory_stopped = True

    def _finish(self) -> None:
        if self._monitor is not None:
            self._monitor.finish()


@dataclass(frozen=True)
class SlotContext:
    """1 本の実行がスロットを取るときに使う値の組（保存先・作業場所・コマンドと種類・流す suite の名前・上限・CPU の割り当て・`gate` の周りの値）。"""

    directory: Path
    cwd: Path
    command: str | Sequence[str]
    kind: str
    suites: tuple[str, ...]
    limits: limits_mod.Limits
    budget: cpu_budget.Budget
    demand: cpu_budget.Demand
    options: GateOptions

    def owner(self, started_at: float | None) -> dict[str, object]:
        """スロットの記述。"""
        mine = {"kind": self.demand.kind, cpu_budget.CPUS_KEY: self.demand.cpus, records.SUITES_KEY: list(self.suites)}
        return {"started_at": started_at, "worktree": str(self.cwd), "pid": os.getpid(), **mine}


@dataclass(frozen=True)
class GateOptions:
    """`gate` の周りの値（種類・設定・上限・環境変数・保存先・確かめる間隔・メモリの読み取り・中断の知らせ）。テストが差し替える。

    `kind` を渡すと判定を飛ばしてその種類でスロットを取る（None なら設定から判定する）。`suites` と `limits` は None なら
    作業場所の設定から読む。`environ` と `directory` は None なら今の環境変数とそこから決まる保存先を使う。`name` は、設定の suite に
    当たらないコマンドを記録に残す名前、`on_wait` は待つ理由（`check_waits` の語）が変わるたびに呼ぶ関数。
    """

    kind: str | None = None
    suites: Sequence[Mapping[str, object]] | None = None
    limits: limits_mod.Limits | None = None
    environ: Mapping[str, str] | None = None
    directory: Path | None = None
    poll: float = POLL_SECONDS
    read_memory: ReadMemory = machine.available_mib
    read_cpu: outside_load.ReadCpu = lambda: machine.cpu_use()
    interrupted: Callable[[], bool] = lambda: False
    name: str | None = None
    on_wait: Callable[[str], None] = lambda reason: None


@contextmanager
def gate(
    command: str | Sequence[str],
    cwd: Path,
    *,
    options: GateOptions | None = None,
) -> Iterator[Held]:
    """検査ならスロットとメモリを待って取り、出るときに返して記録を足す。

    `options.kind` を渡すと判定を飛ばしてその種類でスロットを取る（None なら設定から判定する）。
    `options.interrupted` が真を返したら、スロット・メモリの待ちを抜けて `KeyboardInterrupt` を送る（記録は interrupted）。
    誤った設定は `limits.SlotConfigError`、待ちの諦めとメモリの停止は `Stopped` を送る。
    """
    options = GateOptions() if options is None else options
    env = os.environ if options.environ is None else options.environ
    if _skip_gate(env):
        yield Held()
        return
    cwd = Path(cwd)
    kind = options.kind or check_kinds.kind_of(command, cwd, options.suites)
    if kind is None:
        yield Held()
        return
    limits = options.limits or limits_mod.load_limits(cwd)
    budget = limits_mod.load_budget(cwd, limits)
    suites = declared.all_suites(cwd) if options.suites is None else options.suites
    demand = check_kinds.demand_of(command, cwd, kind, budget, suites)
    names = [str(suite["name"]) for suite in check_kinds.suites_run_by(command, cwd, kind, suites) if "name" in suite]
    prepared = _prepare_directory(options, env)
    if isinstance(prepared, Held):
        yield prepared  # 保存先を使えない。スロットを取らずに走らせる（I8）
        return
    run_by = tuple(names or ([options.name] if options.name else []))
    yield from _held(SlotContext(prepared, cwd, command, kind, run_by, limits, budget, demand, options), suites, env)


def _skip_gate(env: Mapping[str, str]) -> bool:
    """スロットを取らない実行なら真。入れ子（I3）と CI（決定 12）。"""
    return bool(env.get(HELD_ENV) or env.get(CI_ENV))


def _prepare_directory(options: GateOptions, env: Mapping[str, str]) -> Path | Held:
    """スロットの保存先を返す。使えなければ、理由を `note` に書いたスロットを取らない形の `Held` を返す（I8）。"""
    try:
        directory = slots_location(env) if options.directory is None else options.directory
        directory.mkdir(parents=True, exist_ok=True)
    except (OSError, identity.IdentityError) as exc:
        # 保存先を使えなくてもテストは走らせ、結果を変えない（I8）
        log.warning("スロットの保存先を使えないのでスロットを取らずに走らせる", extra={"error": str(exc)})
        return Held(note=f"スロットの保存先を使えないのでスロットを取らずに走らせた: {exc}")
    return directory


def _record(ctx: SlotContext, held: Held, result: str) -> None:
    now = time.time()
    row = {
        "at": records.now_iso(now),
        "worktree": str(ctx.cwd),
        "kind": ctx.kind,
        "waited_seconds": round(held.waited_seconds, 1),
        "available_mib": held.available_mib,
        "measured": held.measured,
        "oom_kill": machine.oom_kill_count(),
        "result": result,
        records.SUITES_KEY: list(ctx.suites),
        cpu_budget.CPUS_KEY: ctx.demand.cpus,
        records.LIMIT_KEY: ctx.budget.total,
    }
    if held.started_at:
        row |= {"started_at": round(held.started_at, 1), "ran_seconds": round(now - held.started_at, 1), "cpu_seconds": held.cpu_seconds}
    try:
        records.append_event(ctx.directory, row)
    except (OSError, Timeout) as exc:
        # 記録を書けなくても結果を変えない（I8）
        log.warning("スロットの記録を書けない", extra={"error": str(exc), "result": result})


@dataclass
class _Waiting:
    """1 本の検査の待ち。順番の記述 `place`・外の負荷の測り `meter`（見ないなら None）と、それだけを理由に待った秒 `outside_seconds`。"""

    place: check_waits.Wait
    meter: outside_load.Meter | None
    outside_seconds: float = 0.0
    _outside_at: float | None = None

    def is_outside(self) -> bool:
        return self._outside_at is not None

    def mark_outside(self, is_outside: bool) -> None:
        """今の判定を足す。前の判定も外の負荷が理由なら、その間を待った秒に数える。"""
        now = time.monotonic()
        if self._outside_at is not None:
            self.outside_seconds += now - self._outside_at
        self._outside_at = now if is_outside else None


def _acquire(ctx: SlotContext, held: Held) -> slot_pool.Taken | None:
    """空いたスロットを取り、メモリが下限以上になるまで待つ。待ちの上限は枠待ちとメモリ待ちの合計で数える。

    待ちの途中で例外（シグナルの中断・保存先へ書けない）が出たら、取ったスロットを返してから送り直す。
    """
    start = time.monotonic()
    deadline = start + ctx.limits.wait_limit_seconds
    taken: slot_pool.Taken | None = None
    place = check_waits.Wait(ctx.directory, ctx.demand.cpus, ctx.demand.is_big, time.time())
    wait = _Waiting(place, _meter(ctx))
    try:
        while True:
            taken = _try_once(ctx, held, taken, wait)
            if taken is not None and _memory_ready(held, ctx.options.read_memory, ctx.limits.memory_floor_mib):
                return taken
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            _tell_reason(ctx, place, taken is not None, wait.is_outside())
            time.sleep(min(ctx.options.poll, remaining))
        _give_back(taken)
        return None
    except BaseException:
        _give_back(taken, quiet=True)
        raise
    finally:
        place.remove()
        held.waited_seconds = time.monotonic() - start


def _tell_reason(ctx: SlotContext, place: check_waits.Wait, has_slot: bool, is_outside: bool) -> None:
    """待つ理由を、順番の記述と呼び手へ知らせる。"""
    reason = check_waits.MEMORY if has_slot else check_waits.OUTSIDE if is_outside else check_waits.CPU
    place.place(reason)
    ctx.options.on_wait(reason)


def _meter(ctx: SlotContext) -> outside_load.Meter | None:
    """外の負荷の測り。見ない設定か、測れなければ None。直近の標本が無ければ、標本を 1 つ足して少し待つ（ロックは持たない）。"""
    if ctx.budget.free_percent == 0 or ctx.options.read_cpu() is None:
        return None
    meter = outside_load.Meter(ctx.directory, ctx.options.read_cpu)
    if not meter.is_ready():
        _note_cpu(ctx, meter)
        time.sleep(outside_load.measure_seconds())
    return meter


def _note_cpu(ctx: SlotContext, meter: outside_load.Meter) -> None:
    """今流れている検査の割り当ての合計を、標本に残す。できなくても検査を止めない。"""

    def note(owners: Collection[Mapping[str, object]]) -> bool:
        meter.note(ctx.budget.running(owners).assigned())
        return False  # 判定の排他の中で書くだけで、スロットは取らない

    try:
        slot_pool.take_when(ctx.directory, note, 0, {})
    except (OSError, Timeout) as exc:
        log.warning("CPU の記録を残せない", extra={"error": str(exc)})


def _try_once(ctx: SlotContext, held: Held, taken: slot_pool.Taken | None, wait: _Waiting) -> slot_pool.Taken | None:
    """待ちの 1 周分。中断を確かめ、スロットがまだ無ければ取る。取ったスロット（無ければ None）を返す。"""
    if ctx.options.interrupted():
        raise KeyboardInterrupt  # シグナルを受けた（受けたのが待ちに入る前でも、ここで抜ける）
    return taken if taken is not None else _take_free_slot(ctx, held, wait)


def _give_back(taken: slot_pool.Taken | None, *, quiet: bool = False) -> None:
    """取ったスロットがあれば返す。`quiet` は `Taken.release` と同じ（別の例外の後始末のとき）。"""
    if taken is not None:
        taken.release(quiet=quiet)


def _take_free_slot(ctx: SlotContext, held: Held, wait: _Waiting) -> slot_pool.Taken | None:
    """CPU の割り当てが上限に収まり、外の負荷も低ければスロットを取り、オーナーを仮に書く。始められない・判定の排他を待ちきれなければ None。"""

    def fits(owners: Collection[Mapping[str, object]]) -> bool:
        running, place = ctx.budget.running(owners), wait.place
        assigned = running.assigned()
        free = None if wait.meter is None else wait.meter.free(assigned)
        waiting = check_waits.waiters(ctx.directory, place.path)
        found = ctx.budget.verdict(ctx.demand, running, waiting, place.since, free, wait.outside_seconds)
        wait.mark_outside(found.is_outside)
        if wait.meter is not None:
            wait.meter.note(assigned + (ctx.demand.cpus if found.starts else 0))
        return found.starts

    try:
        taken = slot_pool.take_when(ctx.directory, fits, _weight_mib(ctx.demand.kind), ctx.owner(None))
    except Timeout:  # noqa: NDF401 ファイル: ほかの起動が判定の排他を持ち続けている間は空いていないとして待つ
        return None
    if taken is not None:
        held.index = taken.index
    return taken


def _weight_mib(kind: str) -> int:
    """記述の重み。検査は CPU で数えるので、同時に動く前のバージョンの NDF が数え違えない値にする（重いテストは今までの重み、静的解析は 1 本を 1）。"""
    return {slot_pool.TEST_KIND: limits_mod.test_weight_mib(), slot_pool.LINT_KIND: 1, slot_pool.LIGHT_KIND: 0}[kind]


def _memory_ready(held: Held, read_memory: ReadMemory, floor_mib: int) -> bool:
    """メモリを測って `held` に書き、走らせてよければ真。"""
    held.available_mib = read_memory()
    if held.available_mib is None:
        held.measured = False  # 測れなければ待たず、監視もしない（I8）
        return True
    return held.available_mib >= floor_mib


def _take_slot(ctx: SlotContext, held: Held) -> slot_pool.Taken | None:
    """スロットを取り、オーナーの記述に始めた時刻を書く。諦めたら None。

    保存先へ書けない（ロックやオーナーの記述を作れない）ときは、取りかけたスロットを返し、`held` をスロットの無い形にして
    `note` に理由を書いて None を返す。
    """
    try:
        taken = _acquire(ctx, held)
        if taken is None:
            return None
        held.started_at = time.time()
        try:
            taken.describe(ctx.owner(held.started_at))
        except BaseException:
            taken.release(quiet=True)
            raise
        return taken
    except OSError as exc:
        log.warning("スロットの保存先へ書けないのでスロットを取らずに走らせる", extra={"error": str(exc)})
        held._run_without_slot(f"スロットの保存先へ書けないのでスロットを取らずに走らせた: {exc}")
        return None


def _held(ctx: SlotContext, suites: Sequence[Mapping[str, object]], env: Mapping[str, str]) -> Iterator[Held]:
    held = Held()
    monitor = _MemoryMonitor(
        ctx.directory, ctx.limits.memory_floor_mib, ctx.options.poll, ctx.options.read_memory, on_stop=held._stopped_by_memory
    )
    held._monitor = monitor
    taken = _acquire_or_stop(ctx, held)
    if taken is None:
        yield held  # 保存先へ書けない。スロットを取らずに走らせる（I8）
        return
    held.env = {HELD_ENV: str(slot_pool.slot_path(ctx.directory, taken.index))}
    result = INTERRUPTED
    try:
        if isinstance(ctx.command, str):
            given = workers.assign(ctx.command, ctx.demand.cpus, ctx.cwd, suites, env)
            held.command, held.env = given.command, {**held.env, **given.env}
        yield held
        result = FINISHED
    finally:
        result = _settle(ctx, held, taken, result)
    if result == MEMORY_STOPPED:
        raise Stopped(MEMORY_STOPPED, held.waited_seconds, held.available_mib)


def _acquire_or_stop(ctx: SlotContext, held: Held) -> slot_pool.Taken | None:
    """スロットを取る。中断されたら記録して送り直し、諦めたら記録して `Stopped` を送る。

    None を返すのは保存先へ書けず、スロットを取らずに走らせる形（`held.note` に理由がある）のときだけ。
    """
    try:
        taken = _take_slot(ctx, held)
    except KeyboardInterrupt:
        # スロット・メモリの待ちの間にシグナルで中断された（取りかけたスロットは返してある）
        _record(ctx, held, INTERRUPTED)
        raise
    if taken is None and not held.note:
        _record(ctx, held, GAVE_UP)
        raise Stopped(GAVE_UP, held.waited_seconds, held.available_mib)
    return taken


def _settle(ctx: SlotContext, held: Held, taken: slot_pool.Taken, result: str) -> str:
    """実行の後始末。監視を止め、メモリを読み直し、スロットを返して記録を足す。記録した結果を返す。"""
    held._finish()
    if held.memory_stopped:
        result = MEMORY_STOPPED
    else:
        held.available_mib = ctx.options.read_memory()
    if weight.has_container(ctx.command):
        held.cpu_seconds = None  # コンテナの中で使った分は、子のプロセスの値に入らない
    taken.release(quiet=True)  # 記述を消せなくてもロックは返り、数えなくなる。流し終わった検査の結果を変えない（I8）
    _record(ctx, held, result)
    if ctx.budget.free_percent > 0:
        _note_cpu(ctx, outside_load.Meter(ctx.directory, ctx.options.read_cpu))  # 割り当てが減ったことを、次の検査の判定に使う
    return result
