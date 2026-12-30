"""LLM と外部 CLI の起動が取る、重い起動のスロット（#3368 の 3368-2 の AD3+ の分）。

テストのスロット（`ndf.testing.slots`）と同じ保存先・容量を `ndf.slot_pool` で数え、起動 1 本は `launch.weight.llm-cli` の
重みを取る。スロットに空きが無いか、使えるメモリがテストのスロットの下限を割っていれば待つ。待ちの上限と間隔は
`contracts/limits/launch.wait.llm-cli.json` で、越えたら `NoSlot` を送って起動しない。

スロットを持つ実行（テストのスロットの中など。環境変数 `NDF_TEST_SLOT_HELD`）の子孫は、親のスロットの中で動くので取らず待たない。
取ったスロットは子へ渡す環境変数（`slot_pool.PARENT_ENV`）で受け継がせる。テストと CLI は互いの持つ分で待たない（`slot_pool.take` の
`uncounted`。#6374・#7737）。CLI がテストの分を数えると、テストが容量を使い切る間、テストを止める判断の AI も起動できない。

待つ間は、保存先に待ちの記述（`launch-wait-<pid>-<スレッド>.json`）を置く。`ndf supervisor --status` が `launch_wait_of` で読む（#7737）。

    with launch_slot.held("claude") as slot_env:   # 取れるまで待つ。越えたら NoSlot
        proc = subprocess.Popen(..., env={**env, **slot_env})
        ...
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from filelock import Timeout

from ndf import identity, process_start, slot_pool
from ndf.adapters import training_cache
from ndf.adapters.run_log import record
from ndf.contracts import limits
from ndf.testing import limits as test_limits
from ndf.testing import machine, slots

log = logging.getLogger(__name__)

KIND = slot_pool.CLI_KIND
WAIT_POLICY = "launch.wait.llm-cli"
# 待ちの記述のファイルの頭と、待つ理由（AI の起動の分の空きが無い・使えるメモリが下限を割っている）
WAIT_PREFIX = "launch-wait-"
SLOT, MEMORY = "slot", "memory"

ReadMemory = Callable[[], Optional[int]]


class NotLaunched(Exception):
    """起動の前置きで起動しなかった。`kind` が種類（'refused'・'no_slot'）、`detail`（`str`）が理由。"""

    kind = "refused"

    @property
    def detail(self) -> str:
        return str(self)


class NoSlot(NotLaunched):
    """待ちの上限までにスロットが取れなかったか、スロットの設定が読めない。`str` が理由。"""

    kind = "no_slot"


class Expired(NotLaunched):
    """呼び手の起動の期限が、スロットを待ち始める前に切れた。`kind` は `claude.Failure` の `timeout`。"""

    kind = "timeout"


def _memory_ok(read_memory: ReadMemory, floor_mib: int) -> bool:
    available = read_memory()
    return available is None or available >= floor_mib


def _try_take(directory: Path, capacity: int, owner: Mapping[str, object], lock_seconds: float) -> Optional[slot_pool.Taken]:
    try:
        # 静的解析とテストの分では待たない（#6714・#7737）。メモリが足りないときは、呼び出し元が下限で待たせる
        uncounted = slot_pool.KINDS - {KIND}
        return slot_pool.take(directory, capacity, slot_pool.weight_mib(KIND), owner, uncounted=uncounted, lock_seconds=lock_seconds)
    except Timeout:  # noqa: NDF401 ファイル: 取る判定の排他を待ちきれなければ、空いていないとして次の周で見直す
        return None
    except OSError as exc:
        raise NoSlot(f"重い起動のスロットの保存先へ書けない: {exc}") from exc


def wait_policy() -> tuple[float, float]:
    """(待ちの上限の秒, 確かめる間隔の秒)。"""
    return limits.seconds(WAIT_POLICY), limits.value(WAIT_POLICY, "interval")


def _take_once(
    directory: Path, lim: test_limits.Limits, owner: Mapping[str, object], read_memory: ReadMemory, lock_seconds: float
) -> Optional[slot_pool.Taken]:
    """使えるメモリが下限を割っていなければスロットを 1 度取りに行く（プールの排他は `lock_seconds` 秒まで待つ）。取れなければ None。"""
    if not _memory_ok(read_memory, lim.memory_floor_mib):
        return None
    return _try_take(directory, lim.capacity_mib, owner, lock_seconds)


def _no_slot_reason(agent: str, waited: float, read_memory: ReadMemory) -> str:
    available = read_memory()
    memory = "測れない" if available is None else f"{available} MiB"
    return f"重い起動のスロットを {waited:.0f} 秒待っても {agent} の起動に空かなかった（使えるメモリ: {memory}）"


def _lock_and_sleep(seconds: float, left: float, bounded: bool) -> float:
    """排他を待つ秒・眠る秒 `seconds` を、呼び手が上限を決めたとき（`bounded`）だけ残りの `left` 秒に収める。"""
    return min(seconds, left) if bounded else seconds


def _wait_for(
    agent: str, directory: Path, lim: test_limits.Limits, read_memory: ReadMemory, limit: Optional[float] = None
) -> slot_pool.Taken:
    """スロットを `limit` 秒まで待って取る（None なら設定の上限、0 なら 1 度だけ取りに行き、取れなければ `NoSlot`）。

    呼び手が上限を決めたときは、プールの排他を待つ秒と眠る秒も残りの秒に収める（#4000 の決定 8。上限 0 なら排他も待たない）。
    """
    policy_limit, poll = wait_policy()
    bounded = limit is not None
    if limit is None:
        limit = policy_limit
    owner = {"pid": os.getpid(), "kind": KIND, "agent": agent}
    started, since = time.monotonic(), datetime.now(timezone.utc).isoformat(timespec="seconds")
    note = directory / f"{WAIT_PREFIX}{os.getpid()}-{threading.get_ident()}.json"
    try:
        while True:
            left = max(0.0, limit - (time.monotonic() - started))
            lock_seconds = _lock_and_sleep(slot_pool.pool_lock_seconds(), left, bounded)
            taken = _take_once(directory, lim, owner, read_memory, lock_seconds)
            waited = time.monotonic() - started
            if taken is not None:
                _record_waited(agent, waited, poll)
                return taken
            if waited >= limit:
                raise NoSlot(_no_slot_reason(agent, waited, read_memory))
            _note_wait(note, since, SLOT if _memory_ok(read_memory, lim.memory_floor_mib) else MEMORY)
            time.sleep(_lock_and_sleep(poll, limit - waited, bounded))
    finally:
        note.unlink(missing_ok=True)


def _record_waited(agent: str, waited: float, poll: float) -> None:
    """間隔より長く待ったら、待った秒を記録する。"""
    if waited >= poll:
        record("launch_slot", agent=agent, waited_seconds=round(waited, 1))


def _note_wait(path: Path, since: str, reason: str) -> None:
    """待ちの記述を置く。置けなくても起動を止めない（状態の一覧に出ないだけ）。"""
    try:
        slot_pool.write_json(path, {"start": process_start.recorded_start(os.getpid()), "since": since, "reason": reason})
    except OSError as exc:
        log.warning("AI の起動の待ちの記述を置けない", extra={"error": str(exc), "path": str(path)})


def launch_wait_of(pid: int, start: object) -> Optional[dict[str, str]]:
    """プロセス `pid`（開始時刻 `start`）が今 AI の起動で待っていれば、いちばん早い待ち。待っていなければ None（#7737）。

    `since` は待ち始めた時刻、`reason` は待つ理由（`SLOT`・`MEMORY`）、`holders` はスロットを使っている実行の文。落ちたプロセスの残した
    記述は、開始時刻が違うので数えない。"""
    directory = slots.slots_location()
    rows = [slot_pool.read_json(path) for path in directory.glob(f"{WAIT_PREFIX}{pid}-*.json")]
    found = [row for row in rows if row is not None and row["start"] == start]
    if not found:
        return None
    first = min(found, key=lambda row: str(row["since"]))
    return {"since": str(first["since"]), "reason": str(first["reason"]), "holders": slot_pool.holders_text(directory)}


@contextmanager
def held(
    agent: str,
    *,
    cwd: Optional[Path] = None,
    environ: Optional[Mapping[str, str]] = None,
    read_memory: Optional[ReadMemory] = None,
    wait: Optional[float] = None,
) -> Iterator[dict[str, str]]:
    """`agent` の起動 1 本のスロットを取って持ち、抜けるときに返す。取れなければ `NoSlot`。`read_memory` の既定は作業マシンの値。

    `wait` は待つ上限の秒（None なら設定の上限、0 なら待たない）。親のスロットを受け継ぐときは今までどおり待たない。
    子へ足す環境変数（親のスロットを受け継がせる。スロットを取らなかったときは空）を渡す。
    """
    env = os.environ if environ is None else environ
    if env.get(slots.HELD_ENV):
        yield {}
        return
    try:
        lim = test_limits.load_limits(cwd if cwd is not None else Path.cwd())
        directory = slots.slots_location(env)
        directory.mkdir(parents=True, exist_ok=True)
    except (test_limits.SlotConfigError, identity.IdentityError, OSError) as exc:
        raise NoSlot(f"重い起動のスロットを用意できない: {exc}") from exc
    taken = _wait_for(agent, directory, lim, read_memory if read_memory is not None else machine.available_mib, wait)
    try:
        yield slot_pool.parent_env(directory, taken.index)
    except BaseException:
        taken.release(quiet=True)
        raise
    taken.release()


@contextmanager
def gate(
    agent: str,
    *,
    cwd: Optional[Path] = None,
    env: Optional[Mapping[str, str]] = None,
    wait: float | Callable[[], float] | None = None,
    ensure: bool = True,
) -> Iterator[dict[str, str]]:
    """起動の前置き: 学習に使わない設定のスナップショットを読み、重い起動のスロットを取る。起動しないときは `NotLaunched`。

    `env` は起動先へ渡す環境（既定は今の環境）で、バックアップを確かめた認証の文脈と照らす。子へ足す環境変数を渡す。
    `wait` はスロットを待つ上限の秒（None なら設定の上限、0 なら待たずに `NoSlot`）。関数を渡すと、学習に使わない設定の確かめ
    （API の応答を待つことがある）の後、スロットを待ち始める時点で呼んで上限を決める。関数が `NotLaunched` を送れば取り始めない。
    バックアップはスロットを待つ前と、取った後の起動の直前に読む（待つ間にバックアップが期限を過ぎるか、拒否へ変わることがある）。
    バックアップが無いか期限切れ・取り消し済み・認証の文脈が違うなら、断らずにその場で確かめて記録する（`training.ensure`。#3907）。
    `ensure` が偽なら確かめ直さず（アカウントの設定の API を呼ばず、設定も変えない）、その場合は `NotLaunched` を送る
    （#4000 の Stop の判定など、記録が有効なときだけ起動する呼び手）。
    取った後に拒否へ変われば、スロットを返して `NotLaunched` を送る。
    """
    _refuse_if_needed(agent, env, ensure)
    limit = wait() if callable(wait) else wait
    with held(agent, cwd=cwd, environ=env, wait=limit) as slot_env:
        _refuse_if_needed(agent, env, ensure)
        yield slot_env


def _refuse_if_needed(agent: str, env: Optional[Mapping[str, str]], ensure: bool = True) -> None:
    why = _why(agent, env, ensure)
    if why is not None:
        raise NotLaunched(why)


def _why(agent: str, env: Optional[Mapping[str, str]], ensure: bool) -> Optional[str]:
    """起動を断る理由を返す。断らないなら None。"""
    verdict = training_cache.verdict(agent, env=env)
    if verdict.stale and not ensure:
        return verdict.why
    if verdict.stale:
        # バックアップが使えず確かめ直せば直りうるなら、その場で確かめて記録する（#3907）。httpx を読むのはこのときだけ
        from ndf.adapters import training

        return training.ensure(agent, env=env)
    return training_cache.refusal(agent, env=env)
