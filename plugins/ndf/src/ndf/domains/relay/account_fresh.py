"""打った時点の使用率（#5215）。一覧と最初のセグメントの選択の前に、OAuth のアカウントの使用率を並行して取り直す。

`since`（打った時刻）以後に取得の記録へ書かれた成功だけを「取れた」とし、`since` 以後の失敗は理由として共有する（決定 1・
決定 8）。取得の全体に単調時計の締切（`fresh_deadline`）を掛け、締切までに返らなかった名前は `timeout` にする（決定 6）。
1 件の取得の本体（取得の排他・排他の中の処理・トークンの更新）は `accounts` が持ち、ここは並べ方と結果の読み方だけを持つ
（`accounts.py` の行数の安全網のため分けた）。トークンの値は返り・記録・画面に出さない（秘密を外へ出さない）。
"""

from __future__ import annotations

import enum
import queue
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path
from typing import Any, Callable, Mapping, NamedTuple, Optional

from ndf.contracts import internal, limits
from ndf.domains.relay import account_decide, account_registry, accounts


class FreshError(enum.StrEnum):
    """この層で決まる「取れなかった」理由の符号（ほかは `claude_usage.Usage.error` の符号）。"""

    BUSY = "busy"  # ほかのプロセスの取得の排他を上限まで待っても取れなかった
    STALE = "stale"  # 排他は取れたが、取り直さずに終わった（`_fetch_locked` が None）
    TIMEOUT = "timeout"  # 取得の全体の締切までに結果が出なかった
    ERROR = "error"  # 1 件の取得の想定外の誤り


FRESH_BUSY = FreshError.BUSY
FRESH_STALE = FreshError.STALE
FRESH_TIMEOUT = FreshError.TIMEOUT


class Fresh(NamedTuple):
    """1 件の結果。`fetched_at` と `error` はどちらか片方だけが None でない。

    `row` は `fetched_at` と同じ記録の読み取りから作った使用率の行（使用率の行が無ければ None）。`relogin` は取れなかった名前が、
    返る直前に読み直した同じ世代の登録で `needs_relogin` を立てているか。
    """

    fetched_at: Optional[float]
    error: Optional[str]
    row: Optional[account_decide.Usage] = None
    relogin: bool = False

    def cells(self) -> dict[str, Optional[str]]:
        """一覧の行へ足す値を取った時刻（ISO 8601、UTC。取れなければ None）と取れなかった理由の符号。

        時刻はマイクロ秒まで出す。秒で切り捨てると、打った時刻より前に見えたり、同じ秒の中で続けて打った 2 回が同じ時刻に見えたりする。
        """
        at = None if self.fetched_at is None else internal.stamp(self.fetched_at)
        return {account_registry.FETCHED_AT: at, "error": self.error}


def _daemon(job: Callable[[], None]) -> None:
    threading.Thread(target=job, name="ndf-relay-usage-fresh", daemon=True).start()


Done = tuple[str, Fresh, float]  # 名前・結果・結果を公開した時点の単調時計の時刻（締切の判定はこの時点だけで行う）


def _next_result(results: queue.SimpleQueue, left: float) -> Optional[Done]:
    """結果を 1 つ、残り `left` 秒まで待って受ける（残りが無ければ溜まった分だけ）。来なければ None。"""
    try:
        return results.get(timeout=left) if left > 0 else results.get_nowait()
    except queue.Empty:  # noqa: NDF401 ネットワーク: 取得のスレッドの結果が締切までに来なかった（呼び手が timeout にする）
        return None


class _Outbox:
    """取得のスレッドが結果を渡す口。公開した時点の時刻の確定とキューへの公開を、受け手が締切で閉じる操作と同じ排他の中で行う。

    時刻を読んでからキューへ入れるまでの間にスレッドが止まると、受け手が締切で空のキューを読み終え、締切より前に公開した
    結果を `timeout` にしうる。公開を排他の中で行えば、閉じる前に時刻を確定した結果は、閉じた後の読み切りで必ず読める。
    閉じた後の結果は、締切の後に公開しようとしたものなので捨てる（決定 6）。排他の中は時計の読み取りと `put` だけで、
    どちらも待たないので、`close` が排他を待つのは公開 1 回分で終わる。
    """

    def __init__(self) -> None:
        self.queue: queue.SimpleQueue = queue.SimpleQueue()
        self._lock = threading.Lock()
        self._open = True

    def publish(self, name: str, got: Fresh, clock: Callable[[], float]) -> None:
        with self._lock:
            if self._open:
                self.queue.put((name, got, clock()))

    def close(self) -> list[Done]:
        """受け付けを閉じ、閉じる前に公開された結果を待たずに読み切る。"""
        with self._lock:
            self._open = False
        left: list[Done] = []
        while True:
            try:
                left.append(self.queue.get_nowait())
            except queue.Empty:  # 閉じる前に公開された結果を読み切った
                return left


class FreshRunner(NamedTuple):
    """スレッドの起動・結果の受け取り・単調時計。テストは差し替えて本物の時間を待たない。"""

    start: Callable[[Callable[[], None]], None] = _daemon
    take: Callable[[queue.SimpleQueue, float], Optional[Done]] = _next_result
    monotonic: Callable[[], float] = time.monotonic


def fresh_deadline(start: float) -> float:
    """単調時計の値 `start` からの締切（`relay.usage-http` と `relay.usage-fresh-wait` の和。決定 6）。"""
    return start + limits.seconds("relay.usage-http") + limits.seconds("relay.usage-fresh-wait")


def _shared(name: str, rec: Mapping[str, Any], since: float, now: float) -> Optional[Fresh]:
    """記録に `since` 以後の成功か失敗があれば、その結果（決定 1・決定 8）。どちらも無ければ None。"""
    done = accounts.record_time(rec, account_registry.FETCHED_AT)
    if done is not None and done >= since:
        return Fresh(done, None, accounts.usage_row(name, rec, now))
    failed, error = accounts.record_time(rec, "failed_at"), rec.get("error")
    if failed is not None and failed >= since and isinstance(error, str):
        return Fresh(None, error)
    return None


def fetch_fresh(
    target: accounts.FetchTarget,
    since: float,
    deadline: float,
    gate: accounts.FetchGate,
    options: accounts.FetchOptions = accounts.FetchOptions(),
) -> Fresh:
    """1 件を `since` 以後の値で取る。取得の排他を締切までの残りと `relay.usage-fresh-wait` の小さいほうまで待ち、
    記録に `since` 以後の成功か失敗があれば共有し、無ければ間隔を待たずに取り直す（`fetch_usage` は通らない）。
    """
    wait = max(0.0, min(limits.seconds("relay.usage-fresh-wait"), deadline - gate.monotonic()))
    with accounts.fetch_lock(target.store, target.name, wait) as locked:
        if not locked:
            return Fresh(None, FRESH_BUSY)
        path, clock = accounts.fetch_path(target.store, target.name, target.generation), options.clock
        shared = _shared(target.name, accounts.fetch_record(path), since, clock())
        if shared is not None:
            return shared
        got = accounts.fetch_locked(target, gate, options)
        if got is None:
            return Fresh(None, FRESH_STALE)
        if got.error is not None:
            return Fresh(None, got.error)
        rec = accounts.fetch_record(path)
        done = accounts.record_time(rec, account_registry.FETCHED_AT)
        if done is None or done < since:
            return Fresh(None, FRESH_STALE)  # 成功を記録へ書けなかった
        return Fresh(done, None, accounts.usage_row(target.name, rec, clock()))


def _job(outbox: _Outbox, target: accounts.FetchTarget, since: float, deadline: float, gate: accounts.FetchGate, options):
    def run() -> None:
        try:
            got = fetch_fresh(target, since, deadline, gate, options)
        except Exception:  # noqa: BLE001 ネットワーク: 1 件の想定外の誤りはその名前に閉じ、ほかの名前の結果を捨てない
            got = Fresh(None, FreshError.ERROR)
        outbox.publish(target.name, got, gate.monotonic)  # 公開した時点で締切までかを判定する（受け取った時刻によらない）

    return run


def fetch_fresh_all(
    store: Path,
    generations: Mapping[str, str],
    since: float,
    deadline: float,
    options: accounts.FetchOptions = accounts.FetchOptions(),
    runner: FreshRunner = FreshRunner(),
) -> dict[str, Fresh]:
    """`generations` の OAuth のアカウントを並行して `fetch_fresh` し、名前ごとの結果を返す（決定 2・決定 6）。

    `deadline` は単調時計の締切。締切までに返らなかった名前は `timeout`。締切で送信中の GET は待たないが、`begin_write` を
    通した書き込み（POST を始めた更新・始めた書き戻し・`needs_relogin` の記録）は保存まで待つ。締切の後に終わった結果は、
    受け取れても `timeout` にする（結果を受け取る順によらず同じ結果にする）。利用者の中断（`KeyboardInterrupt`）とスレッドの
    起動の失敗などの例外では、新しい GET・予約・POST・書き戻しを止め、始めた書き込みの保存を待ってから投げ直す。
    取れなかった名前は、返る直前に登録を読み直して `relogin` を付ける。
    """
    if not generations:
        return {}
    gate = accounts.FetchGate(
        get_until=deadline, refresh_until=deadline - limits.seconds("relay.oauth-refresh"), monotonic=runner.monotonic
    )
    try:
        outbox = _Outbox()
        for name in sorted(generations):
            runner.start(_job(outbox, accounts.FetchTarget(store, name, generations[name]), since, deadline, gate, options))
        got = _collect(outbox, runner, deadline, len(generations))
        if len(got) < len(generations):
            gate.wait_started()
        timeout = Fresh(None, FRESH_TIMEOUT)
        return {n: _relogin(store, n, generations[n], got[n] if n in got else timeout) for n in sorted(generations)}
    except BaseException:  # 中断も、スレッドの起動の失敗（`RuntimeError`）なども、始めた書き込みの保存を待ってから投げ直す
        _interrupted(gate)
        raise


def _collect(outbox: _Outbox, runner: FreshRunner, deadline: float, count: int) -> dict[str, Fresh]:
    """締切までに公開された結果を `count` 件まで受け、足りなければ受け付けを閉じて閉じる前に公開された分も読み切る。

    閉じた後の読み切りは、時刻を確定してから公開するまでの間に締切を迎えた結果も採るためである。
    """
    got: dict[str, Fresh] = {}
    while len(got) < count:
        one = runner.take(outbox.queue, deadline - runner.monotonic())
        if one is None:
            break
        _keep(got, one, deadline)
    if len(got) < count:
        for one in outbox.close():
            _keep(got, one, deadline)
    return got


def _keep(got: dict[str, Fresh], one: Done, deadline: float) -> None:
    """締切より前に公開した結果だけを採る（締切と同時かその後は採らない。GET の開始の判定と同じ境界）。"""
    name, fresh, done = one
    if done < deadline:
        got[name] = fresh


def _relogin(store: Path, name: str, generation: str, got: Fresh) -> Fresh:
    """取れなかった名前に、今の登録が同じ世代で再ログインを要するかを付ける。読めなければ付けない。"""
    if got.fetched_at is not None:
        return got
    try:
        registered = account_registry.load(store, name)
    except (account_registry.AccountError, OSError):
        return got  # 読み直せない名前は取得の結果のまま返す（ほかの名前の結果は変えない）
    return got._replace(relogin=registered is not None and registered.generation == generation and registered.needs_relogin)


# 保存を待つ間に重ねて中断されたときに 1 行だけ出す知らせ
SAVE_WAIT_NOTICE = "ndf-relay: 認証の保存を待っている"


def tell_saving() -> None:
    """保存待ちの知らせを標準エラーへ 1 行出す。

    出せなくても（読み手の閉じたパイプ・閉じた標準エラー）例外にしない。知らせの失敗で保存待ちを抜けると、
    新しいトークンを保存できず、再ログインが要る。
    """
    with suppress(OSError, ValueError):  # noqa: NDF402 ファイル: 知らせを出せなくても保存は待つ（知らせは無くても動く）
        print(SAVE_WAIT_NOTICE, file=sys.stderr)


def _interrupted(gate: accounts.FetchGate) -> None:
    """中断の後始末。新しい開始を止め、始めた書き込みの保存を待つ（重ねた中断でも待ち直し、1 行だけ知らせる）。

    停止（`halt`。何度呼んでも同じ）と知らせの `print` も捕捉の内に置き、そこで重ねて中断されても保存を待ち直す。
    停止は知らせより先に行う（知らせの書き込みがブロックしても、新しい開始は止まっている）。
    """
    tell = told = False
    while True:
        try:
            gate.halt()
            if tell and not told:
                told = True
                tell_saving()
            gate.wait_started()
            return
        except KeyboardInterrupt:  # 保存の前に抜けると新しいトークンを失うので待ち直す
            tell = True


def fresh_rows(fresh: Mapping[str, Fresh]) -> tuple[list[account_decide.Usage], frozenset[str]]:
    """取れた名前の `Fresh.row` を名前の順に集めた行と、取れなかった名前の集まり。記録を読み直さない。"""
    rows = [fresh[n].row for n in sorted(fresh) if fresh[n].fetched_at is not None]
    return [r for r in rows if r is not None], frozenset(n for n, v in fresh.items() if v.fetched_at is None)
