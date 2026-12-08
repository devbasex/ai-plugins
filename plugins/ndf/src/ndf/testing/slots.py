"""テストのスロット（#2711）。重い処理を作業マシンのスロットに収め、メモリが下限を割ったら待つか止める。

スロットは重い起動の 1 つのスロット（`ndf.slot_pool`。LLM の CLI と同じ保存先を数える。#3368）で、テスト 1 本は
`launch.weight.test` の重みを取り、容量は `max_runs` 本のテストの重みの合計である。オーナー 1 つにつき番号付きの
カーネルのロック（`slot-<番号>.lock`）を持つ（決定 1）。オーナーのプロセスが消えるとカーネルがロックを解くため、
生死の判定もオーナーの番号も要らない。ロックの記述子は子へ受け継がせない。

保存先の形:

    <スロットの保存先>/
    ├── slot-0.lock  slot-1.lock …   # スロット 1 つにつき 1 つ。消さない
    ├── slot-0.json  slot-1.json …   # 今のオーナーの記述（started_at・worktree・pid・weight_mib）
    ├── pool.lock                    # スロットを取る判定の排他
    ├── stop.json                    # 最後にメモリで止めた時刻
    └── events.jsonl                 # スロットの記録（重い処理 1 本の終わりに 1 行）

使い方（実行の関数は `Popen` の前後だけを包む）:

    with slots.gate(command, cwd) as held:          # 取れるまで待つ。諦めたら Stopped
        proc = subprocess.Popen(command, env={**env, **held.env}, start_new_session=True,
                                preexec_fn=held.preexec)    # exec の前に OOM の優先度を上げる
        held.watch(proc)                            # メモリの監視を始める
        proc.wait()
                                                    # 出るときに監視が止めていれば Stopped
"""

from __future__ import annotations

import logging
import os
import subprocess
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from filelock import Timeout

from ndf import identity, process_group, slot_pool
from ndf.contracts import facts
from ndf.contracts import limits as policies
from ndf.testing import declared
from ndf.testing import limits as limits_mod
from ndf.testing import machine, records, weight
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

DIRECT = "direct"
# スロットの記録の結果の語 → 停止理由の表の種類。待ちの上限で諦めた（スロットを持つ実行は動いている）は wait_timeout、
# メモリの見張りで止めたは作業マシンの資源の待ちとして infra_wait（終了コードが落ちたテストの 1 と重ならない。I9）
CAUSE_OF = {GAVE_UP: "wait_timeout", MEMORY_STOPPED: "infra_wait"}

ReadMemory = Callable[[], "int | None"]


class Stopped(Exception):
    """待ちを諦めたか、メモリで止めた。落ちたテストとして数えない（終了コードは `command` が停止理由の表の種類から引く。I9）。"""

    def __init__(self, reason: str, waited_seconds: float, available_mib: int | None, retired: Sequence[Mapping[str, str]] = ()):
        self.reason = reason
        self.waited_seconds = waited_seconds
        self.available_mib = available_mib
        # スロットの保存先を用意したときに退避した旧い状態の保存先（結果 JSON の `items` の形）
        self.retired = [dict(item) for item in retired]
        super().__init__(self.summary())

    @property
    def cause(self) -> str:
        """停止理由の表の種類（`CAUSE_OF`）。"""
        return CAUSE_OF[self.reason]

    def summary(self) -> str:
        memory = "測れない" if self.available_mib is None else f"{self.available_mib} MiB"
        if self.reason == GAVE_UP:
            return f"テストのスロットを {self.waited_seconds:.0f} 秒待って諦めた（使えるメモリ: {memory}）"
        return f"使えるメモリが下限を割ったのでテストを止めた（{memory}、待った秒: {self.waited_seconds:.0f}）"


class Interrupted(KeyboardInterrupt):
    """スロットの保存先を用意したときに旧い状態の保存先を退避した後で、シグナルで中断された（待ちの間・子の実行中）。

    `KeyboardInterrupt` として扱える。退避した保存先（結果 JSON の `items` の形）を `retired` に持ち、中断で
    終わるときも呼び出し元が復旧先を引ける。
    """

    def __init__(self, retired: Sequence[Mapping[str, str]]):
        self.retired = [dict(item) for item in retired]
        super().__init__()


# プロセスの中の待ちの使用量ログ（monotonic の始まりと終わり）。待ちをテストの時間に数えないために引く（I4）
_spans: list[tuple[float, float]] = []
_spans_lock = threading.Lock()


def _note_wait(start: float, end: float) -> None:
    with _spans_lock:
        _spans.append((start, end))


def waited_since(started: float) -> float:
    """`started`（`time.monotonic()` の値）より後にこのプロセスがスロットとメモリを待った秒。"""
    with _spans_lock:
        return sum(max(0.0, end - max(start, started)) for start, end in _spans if end > started)


def slots_location(environ: Mapping[str, str] | None = None) -> tuple[Path, list[dict[str, str]]]:
    """スロットの保存先と、そのために状態の保存先を用意したときに退避した旧い保存先（結果 JSON の `items` の形）。

    `NDF_TEST_SLOTS_DIR` があればそこで、状態の保存先に触れない（退避は空）。無ければ状態の保存先の下。
    エントリポイント（`ndf.cli`）もサブコマンドの前に同じ用意をするが、ここでも用意する。`slots.gate` はエントリポイントを通らずにも呼べ、
    用意の済んだ保存先（`format.json` がある）では 2 度目の用意は何も退避しない。
    """
    env = os.environ if environ is None else environ
    if env.get(SLOTS_DIR_ENV):
        return Path(env[SLOTS_DIR_ENV]), []
    ready = identity.prepare_state_dir(identity.load())
    return ready.path / SLOTS_DIR_NAME, ready.items()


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
    """スロットを持つ実行。重くない・入れ子・CI・保存先を使えないときは何もしない形（`index` が None）で返る。"""

    env: dict[str, str] = field(default_factory=dict)
    waited_seconds: float = 0.0
    index: int | None = None
    note: str = ""
    measured: bool = True
    memory_stopped: bool = False
    available_mib: int | None = None
    started_at: float = 0.0
    # スロットの保存先を用意したときに退避した旧い状態の保存先（結果 JSON の `items` の形）
    retired: list[dict[str, str]] = field(default_factory=list)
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


def _owner(started_at: float | None, cwd: Path) -> dict[str, object]:
    return {"started_at": started_at, "worktree": str(cwd), "pid": os.getpid()}


@dataclass(frozen=True)
class SlotContext:
    """1 本の実行がスロットを取るときに使う値の組（保存先・作業場所・上限・`gate` の周りの値）。"""

    directory: Path
    cwd: Path
    limits: limits_mod.Limits
    options: GateOptions


@dataclass(frozen=True)
class GateOptions:
    """`gate` の周りの値（種類・設定・上限・環境変数・保存先・確かめる間隔・メモリの読み取り・中断の知らせ）。テストが差し替える。

    `kind` を渡すと判定を飛ばしてその種類でスロットを取る（None なら設定から判定する）。`suites` と `limits` は None なら
    作業場所の設定から読む。`environ` と `directory` は None なら今の環境変数とそこから決まる保存先を使う。
    """

    kind: str | None = None
    suites: Sequence[Mapping[str, object]] | None = None
    limits: limits_mod.Limits | None = None
    environ: Mapping[str, str] | None = None
    directory: Path | None = None
    poll: float = POLL_SECONDS
    read_memory: ReadMemory = machine.available_mib
    interrupted: Callable[[], bool] = lambda: False


@contextmanager
def gate(
    command: str | Sequence[str],
    cwd: Path,
    *,
    options: GateOptions | None = None,
) -> Iterator[Held]:
    """重い処理ならスロットとメモリを待って取り、出るときに返して記録を足す。

    `options.kind` を渡すと判定を飛ばしてその種類でスロットを取る（None なら設定から判定する）。
    `options.interrupted` が真を返したら、スロット・メモリの待ちを抜けて `KeyboardInterrupt` を送る（記録は interrupted）。
    旧い状態の保存先を退避した後の中断（待ちの間・子の実行中）は、退避を持つ `Interrupted` にして送る。
    誤った設定は `limits.SlotConfigError`、待ちの諦めとメモリの停止は `Stopped` を送る。
    """
    options = GateOptions() if options is None else options
    env = os.environ if options.environ is None else options.environ
    if _skip_gate(env):
        yield Held()
        return
    cwd = Path(cwd)
    kind = _heavy_kind(command, cwd, options)
    if kind is None:
        yield Held()
        return
    limits = options.limits or limits_mod.load_limits(cwd)
    yield from _hold_prepared(_prepare_directory(options, env), cwd, limits, options, kind)


def _heavy_kind(command: str | Sequence[str], cwd: Path, options: GateOptions) -> str | None:
    """スロットを取る種類。`options.kind` が無ければ設定の suite から判定する（設定は要るときだけ読む）。重くなければ None。"""
    if options.kind:
        return options.kind
    suites = declared.load_suites(cwd) if options.suites is None else options.suites
    return weight.classify(command, suites)


def _hold_prepared(
    prepared: tuple[Path, list[dict[str, str]]] | Held, cwd: Path, limits: limits_mod.Limits, options: GateOptions, kind: str
) -> Iterator[Held]:
    """用意した保存先でスロットを取って保つ。保存先を使えなければスロットを取らない形を渡す。退避の後の中断は `Interrupted` にする。"""
    retired = prepared.retired if isinstance(prepared, Held) else prepared[1]
    try:
        if isinstance(prepared, Held):
            yield prepared
            return
        yield from _held(SlotContext(prepared[0], cwd, limits, options), kind, retired)
    except KeyboardInterrupt as exc:
        if retired:
            raise Interrupted(retired) from exc
        raise


def _skip_gate(env: Mapping[str, str]) -> bool:
    """スロットを取らない実行なら真。入れ子（I3）と CI（決定 12）。"""
    return bool(env.get(HELD_ENV) or env.get(CI_ENV))


def _prepare_directory(options: GateOptions, env: Mapping[str, str]) -> tuple[Path, list[dict[str, str]]] | Held:
    """スロットの保存先と、用意したときに退避した旧い状態の保存先を返す。

    使えなければ、理由を `note` に書いたスロットを取らない形の `Held` を返す（I8）。退避の後に使えなくなっても、
    退避した保存先はその `Held` の `retired` に残す（復旧先を呼び出し元が引ける）。
    """
    retired: list[dict[str, str]] = []
    try:
        if options.directory is None:
            directory, retired = slots_location(env)
        else:
            directory = options.directory
        directory.mkdir(parents=True, exist_ok=True)
    except (OSError, identity.IdentityError) as exc:
        if isinstance(exc, identity.IdentityError):
            # 退避の途中か後で失敗しても、それまでに退避した保存先を残す
            retired = exc.items()
        # 保存先を使えなくてもテストは走らせ、結果を変えない（I8）
        log.warning("スロットの保存先を使えないのでスロットを取らずに走らせる", extra={"error": str(exc)})
        return Held(note=f"スロットの保存先を使えないのでスロットを取らずに走らせた: {exc}", retired=retired)
    return directory, retired


def _record(directory: Path, cwd: Path, kind: str, held: Held, result: str) -> None:
    row = {
        "at": records.now_iso(time.time()),
        "worktree": str(cwd),
        "kind": kind,
        "waited_seconds": round(held.waited_seconds, 1),
        "available_mib": held.available_mib,
        "measured": held.measured,
        "oom_kill": machine.oom_kill_count(),
        "result": result,
    }
    try:
        records.append_event(directory, row)
    except (OSError, Timeout) as exc:
        # 記録を書けなくても結果を変えない（I8）
        log.warning("スロットの記録を書けない", extra={"error": str(exc), "result": result})


def _acquire(ctx: SlotContext, held: Held) -> slot_pool.Taken | None:
    """空いたスロットを取り、メモリが下限以上になるまで待つ。待ちの上限は枠待ちとメモリ待ちの合計で数える。

    待ちの途中で例外（シグナルの中断・保存先へ書けない）が出たら、取ったスロットを返してから送り直す。
    """
    start = time.monotonic()
    deadline = start + ctx.limits.wait_limit_seconds
    taken: slot_pool.Taken | None = None
    try:
        while True:
            taken = _try_once(ctx, held, taken)
            if taken is not None and _memory_ready(held, ctx.options.read_memory, ctx.limits.memory_floor_mib):
                return taken
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(ctx.options.poll, remaining))
        _give_back(taken)
        return None
    except BaseException:
        _give_back(taken, quiet=True)
        raise
    finally:
        end = time.monotonic()
        held.waited_seconds = end - start
        _note_wait(start, end)


def _try_once(ctx: SlotContext, held: Held, taken: slot_pool.Taken | None) -> slot_pool.Taken | None:
    """待ちの 1 周分。中断を確かめ、スロットがまだ無ければ取る。取ったスロット（無ければ None）を返す。"""
    if ctx.options.interrupted():
        raise KeyboardInterrupt  # シグナルを受けた（受けたのが待ちに入る前でも、ここで抜ける）
    return taken if taken is not None else _take_free_slot(ctx, held)


def _give_back(taken: slot_pool.Taken | None, *, quiet: bool = False) -> None:
    """取ったスロットがあれば返す。`quiet` は `Taken.release` と同じ（別の例外の後始末のとき）。"""
    if taken is not None:
        taken.release(quiet=quiet)


def _take_free_slot(ctx: SlotContext, held: Held) -> slot_pool.Taken | None:
    """テスト 1 本の重みでスロットを取り、オーナーを仮に書く。空きが無い・判定の排他を待ちきれなければ None。"""
    try:
        env = os.environ if ctx.options.environ is None else ctx.options.environ
        parent = slot_pool.parent_index(ctx.directory, env)  # LLM の CLI が動かすテストは CLI のスロットを含めて数える
        taken = slot_pool.take(ctx.directory, ctx.limits.capacity_mib, limits_mod.test_weight_mib(), _owner(None, ctx.cwd), absorbed=parent)
    except Timeout:  # noqa: NDF401 ファイル: ほかの起動が判定の排他を持ち続けている間は空いていないとして待つ
        return None
    if taken is not None:
        held.index = taken.index
    return taken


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
            taken.describe(_owner(held.started_at, ctx.cwd))
        except BaseException:
            taken.release(quiet=True)
            raise
        return taken
    except OSError as exc:
        log.warning("スロットの保存先へ書けないのでスロットを取らずに走らせる", extra={"error": str(exc)})
        held._run_without_slot(f"スロットの保存先へ書けないのでスロットを取らずに走らせた: {exc}")
        return None


def _held(ctx: SlotContext, kind: str, retired: list[dict[str, str]]) -> Iterator[Held]:
    held = Held(retired=retired)
    monitor = _MemoryMonitor(
        ctx.directory, ctx.limits.memory_floor_mib, ctx.options.poll, ctx.options.read_memory, on_stop=held._stopped_by_memory
    )
    held._monitor = monitor
    taken = _acquire_or_stop(ctx, held, kind)
    if taken is None:
        yield held  # 保存先へ書けない。スロットを取らずに走らせる（I8）
        return
    held.env = {HELD_ENV: str(slot_pool.slot_path(ctx.directory, taken.index))}
    result = INTERRUPTED
    try:
        yield held
        result = FINISHED
    finally:
        result = _settle(ctx, held, kind, taken, result)
    if result == MEMORY_STOPPED:
        raise Stopped(MEMORY_STOPPED, held.waited_seconds, held.available_mib, held.retired)


def _acquire_or_stop(ctx: SlotContext, held: Held, kind: str) -> slot_pool.Taken | None:
    """スロットを取る。中断されたら記録して送り直し、諦めたら記録して `Stopped` を送る。

    None を返すのは保存先へ書けず、スロットを取らずに走らせる形（`held.note` に理由がある）のときだけ。
    """
    try:
        taken = _take_slot(ctx, held)
    except KeyboardInterrupt:
        # スロット・メモリの待ちの間にシグナルで中断された（取りかけたスロットは返してある）
        _record(ctx.directory, ctx.cwd, kind, held, INTERRUPTED)
        raise
    if taken is None and not held.note:
        _record(ctx.directory, ctx.cwd, kind, held, GAVE_UP)
        raise Stopped(GAVE_UP, held.waited_seconds, held.available_mib, held.retired)
    return taken


def _settle(ctx: SlotContext, held: Held, kind: str, taken: slot_pool.Taken, result: str) -> str:
    """実行の後始末。監視を止め、メモリを読み直し、スロットを返して記録を足す。記録した結果を返す。"""
    held._finish()
    if held.memory_stopped:
        result = MEMORY_STOPPED
    else:
        held.available_mib = ctx.options.read_memory()
    taken.release()
    _record(ctx.directory, ctx.cwd, kind, held, result)
    return result


def _name_allowed(name: str, allow: Sequence[str]) -> bool:
    return any(name.startswith(a[:-1]) if a.endswith("*") else name == a for a in allow)


def allowed_env(environ: Mapping[str, str], allow: Sequence[str] = ()) -> dict[str, str]:
    """`environ` のうち、環境変数の表の `test_command` が真の名前か `allow`（プロジェクトが設定に書いた名前）に当たる変数だけの新しい辞書。

    名前の末尾の `*` は前方一致（`LC_*`）。秘密（`GH_TOKEN`・`AWS_*` など）は表で真にしないので、`allow` に無ければ渡らない（#4850 の決定 5）。
    """
    names = (*facts.ids("env", test_command=True), *allow)
    return {k: v for k, v in environ.items() if _name_allowed(k, names)}


def _close_streams(proc: subprocess.Popen[str]) -> None:
    """止めた子の出力の管を閉じる。"""
    for stream in (proc.stdout, proc.stderr):
        if stream is not None:
            stream.close()


@dataclass(frozen=True)
class Launch:
    """`run_command` の起動の周りの指定（#5007）。

    `on_start` は起動した直後の `Popen` を渡して呼ぶ（外から組を止める呼び手が組の番号を書き留める）。`count_wait` が真なら、
    上限をスロットの待ちも含めて呼んだ時から数え、待ちで使い切れば子を起動せずに時間切れにする。`interrupted` が真を返したら、
    スロット・メモリの待ちを抜け（`GateOptions.interrupted`）、子を作る直前にも確かめて、起動せずに `KeyboardInterrupt` を送る。
    """

    on_start: Callable[[subprocess.Popen[str]], None] | None = None
    count_wait: bool = False
    interrupted: Callable[[], bool] | None = None


def run_command(
    command: str,
    cwd: Path,
    timeout: float,
    *,
    suites: Sequence[Mapping[str, object]] | None = None,
    env: Mapping[str, str] | None = None,
    launch: Launch | None = None,
) -> subprocess.CompletedProcess[str]:
    """シェルのコマンド 1 つを、重ければスロットの下で、自分のプロセスの組で起動して終わりを待つ（出力は捕まえる）。

    上限 `timeout` を超えたとき・中断（Ctrl+C など）で抜けるときは、組ごと（子孫まで）止めて回収してからスロットを返し、
    例外をそのまま送る（時間切れは `subprocess.TimeoutExpired`）。待ちの諦めと
    メモリの停止は `Stopped` を送る（落ちたコマンドとして数えない）。`suites` は重さの判定に使う設定（省けば `cwd` から読む）。
    `env` は子へ渡す環境（スロットの変数を足して渡す。省けば親の環境 `os.environ`。絞るときは `allowed_env` で作る）。
    `launch` は起動の周りの指定（`Launch`。省けば上限はスロットを取った後から数え、起動を知らせない）。
    出力は今の文字コードで読めない並びを代替文字にして読む（落ちた検査の診断を失わない）。
    """
    launch = launch or Launch()
    ends = time.monotonic() + timeout if launch.count_wait else None
    stopping = launch.interrupted or (lambda: False)
    with gate(command, cwd, options=GateOptions(suites=suites, interrupted=stopping)) as held:
        if stopping():
            raise KeyboardInterrupt  # 待ちの後、子を作る前に中断を受けていた
        left = timeout if ends is None else ends - time.monotonic()
        if left <= 0:
            raise subprocess.TimeoutExpired(command, timeout, output="", stderr="")
        proc: subprocess.Popen[str] | None = None
        try:
            proc = subprocess.Popen(
                command, shell=True, cwd=cwd, env={**(os.environ if env is None else env), **held.env}, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True, errors="replace", start_new_session=True, preexec_fn=held.preexec,
            )  # fmt: skip
            if launch.on_start is not None:
                launch.on_start(proc)
            held.watch(proc)
            out, err = proc.communicate(timeout=left)
        except BaseException:
            # 自分の組で起動した子は端末の中断を受けないため、止めずにスロットだけ返すと別の検証と並んで動き続ける。
            # 起動から追跡の登録までに割り込まれた（シグナルの例外）ときも、ここで組を止める
            if proc is not None:
                process_group.stop_group(proc, grace_key=STOP_TEST)
                _close_streams(proc)
            raise
    return subprocess.CompletedProcess(command, proc.returncode, out, err)
