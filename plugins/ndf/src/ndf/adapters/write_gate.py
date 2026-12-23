"""GitHub への書き込みにマシン全体の順番を取らせる githubkit の throttler（#4016）。

- 同じ OS のユーザーの NDF の書き込みは、1 つの記録（書き込みの順番の記録。`gate_path()`）で順番を取る。
  記録はホームの下に置き、環境変数（`NDF_STATE_HOME`・`XDG_STATE_HOME`・`HOME`）で場所を変えない（決定 1）
- 予約は記録のロックの中で決めて書き、ロックの外で眠る（決定 2）。どの書き込みも前の書き込みから
  `github.write-spacing` の秒を空ける（決定 3・I1）。内容を作る書き込みは、記録の時刻の一覧（`content`）で
  `github.content-window.minute`・`github.content-window.hour` のウィンドウの件数を数え、どちらかが上限に達して
  いればウィンドウが空く時刻まで待つ（決定 11・I2）。ウィンドウの空きを待つ予約は共通の `next` を進めず、
  送信のロックの外で眠り、予約の時刻に順番を取り直す
- 送る直前に送信のロックを取り、待ちの終わり（`block`）と最短の送信時刻を読み直す。待ちの終わりが延びていたか、
  今より後の予約と自分の項目を除いた一覧でウィンドウが空いていなければ、送信のロックを放して予約を置き換える（I3・I2）。
  前の書き込みを送り終えた時刻から間隔が足りなければロックを持ったまま待つ（I6）。送信のロックは応答まで持ち、
  送り終えたら自分の項目を送り終えた時刻へ置き換える
- 送らずに終わった予約（予算の切れ・呼び手の取り消し・送ってよくなった直後の取り消し）は `withdraw` で取り消す
- 一覧の自分の項目は予約の時刻で探す。壁時計の戻りでずれて見つからなければ、除かずに残す（数え過ぎる側に倒れる）
- 記録を読めない・ロックを取れないときも書き込みを止めない。プロセスの中の記録で間を空け、標準エラーへ 1 行を出す（I5）。
  記録へ書けなかった分は、書けるまで記録を読むたびにプロセスの中の記録から重ねる
- 非同期の経路では、ロックの取得を含む手順をイベントループの外（`asyncio.to_thread`）で進める。送信のロックを取った後の
  手順（最短の送信時刻を待った後の読み直しと、放す `_finish`）は専用のスレッド（`_FINISHER`）で進め、ロックを待つ手順が
  既定のスレッドプールを埋めても、ロックを持つ手順が進めるようにする。取り消しの後始末（`withdraw` と手順の `close`・`throw`）も
  ループの外の `_FINISHER` で進める（送信のロックを持たないときも。既定のスレッドプールの空きを待たない）
- passwd に載らない UID は、環境に依らない UID ごとの保存先（`/tmp/ndf-github-<UID>`。オーナーと 0700 を確かめる）を使う
- 待ちの予算を持つ呼び手（`within(remaining)`）は、どのロックの待ちも眠りも `remaining()` に収め、収まらなければ送らずに
  `Busy` を出す。予約を書いた後なら `withdraw` で取り消す。予算で縛ったロックの時間切れは I5 へ落とさない（決定 10）

ロックは取るたびに `slot_pool.lock` で作る。1 つの `FileLock` をスレッドで共有すると、別のスレッドの取得が
再入として通るためである。
"""

from __future__ import annotations

import asyncio
import bisect
import contextvars
import functools
import stat
import json
import os
import pwd
import re
import tempfile
import threading
import time
from collections import Counter
from collections.abc import AsyncGenerator, Callable, Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractAsyncContextManager, AbstractContextManager, asynccontextmanager, closing, contextmanager
from pathlib import Path
from typing import Any, NamedTuple, Optional, TypeVar

import httpx
from filelock import FileLock, Timeout
from githubkit.throttling import BaseThrottler

from ndf import slot_pool
from ndf.adapters import outward
from ndf.adapters.run_log import diag
from ndf.contracts import limits

T = TypeVar("T")
# 書き込みの種類: どの書き込みも空ける・内容を作る書き込み（REST の POST と create・add で始まる mutation）
WRITE, CONTENT = "write", "content"
# 間隔・ウィンドウ・ロックの待ちの方針（contracts/limits/）
WRITE_SPACING = "github.write-spacing"
CONTENT_MINUTE = "github.content-window.minute"
CONTENT_HOUR = "github.content-window.hour"
WINDOWS = (CONTENT_MINUTE, CONTENT_HOUR)
SEND_LOCK = "github.write-send-lock"
PR_LOCK = "github.pr-publish-lock"
# 記録のロックを待つ上限の方針
RECORD_LOCK = "github.write-record-lock"
# 記録を最後に書いた時刻が今よりこの秒を越えて先なら、壁時計が戻ったとみなす
CLOCK_SLACK = 1.0
GATE_FILE = "write-gate.json"
# passwd に載らない UID の保存先の親。環境変数（TMPDIR）を読まない（決定 1）
SHARED_TMP = Path("/tmp")
# 非同期の経路で送信のロックを持つ手順と取り消しの後始末を進める専用のスレッド。送信のロックを待たないので、ここが埋まって止まることはない
_FINISHER = ThreadPoolExecutor(max_workers=4, thread_name_prefix="ndf-write-gate-finish")
SEND_LOCK_FILE = "write-gate.send.lock"
PR_LOCK_DIR = "pr"
RECORD_VERSION = 2
# 前の形。`next`・`sent_next`・`blocked_until`・`written_at` を引き継ぎ、内容を作る書き込みの時刻の一覧を空として読む
OLD_VERSION = 1
# 記録の時刻の欄（UNIX 時刻の秒）。`written_at` と内容を作る書き込みの時刻の一覧（`CONTENT_TIMES`）は別に持つ
TIMES = ("next", "sent_next", "blocked_until")
# 一覧の欄の名前は内容を作る書き込みの種類の名前（`CONTENT`）と同じ
CONTENT_TIMES = CONTENT
# 記録の形: TIMES と `written_at` は秒、`CONTENT_TIMES` は昇順の秒の一覧
Record = dict[str, Any]
READS = ("GET", "HEAD")
GRAPHQL_PATH = "/graphql"
CONTENT_FIELDS = ("create", "add")
# GraphQL の文書の文字列とコメント（読み飛ばす。文字列の中の `#` をコメントと読まない）
_IGNORED = re.compile(r'"""[\s\S]*?"""|"(?:\\.|[^"\\\n])*"|#[^\n\r]*')
# 変数の定義と引数の括弧（入れ子を持たない）
_PARENS = re.compile(r"\([^()]*\)")
_MUTATION = re.compile(r"[\s,﻿]*mutation(?![_0-9A-Za-z])")
# 最初の選択の最初のフィールドの名前（別名 `a: field` なら field）
# 送信前の分類（`write_of` の結果）を残す、httpx の要求の `extensions` のキー
WRITES = "ndf.writes"
_FIRST_FIELD = re.compile(r"[^{]*\{[\s,]*(?:[_A-Za-z][_0-9A-Za-z]*[\s,]*:[\s,]*)?([_A-Za-z][_0-9A-Za-z]*)")


class Writes(NamedTuple):
    """1 つの要求が送る書き込みの種類（`WRITE`・`CONTENT`）と件数（1 以上）。"""

    kind: str
    count: int


class Pause(NamedTuple):
    """手順が眠る秒と、眠る間に送信のロックを持っているか（持っていれば非同期の経路は再開を `_FINISHER` で進める）。

    `until` は眠りの終わりの時刻（時計の秒）。非同期の経路は眠る直前にここまでの残りを読み直す（`WriteGate._due`）。
    """

    seconds: float
    holding: bool = False
    until: Optional[float] = None


class Reservation(NamedTuple):
    """予約までの秒・予約の時刻・種類・書く前の `next`・件数・共通の `next` を進めたか。

    `CONTENT` は一覧へ予約の時刻を件数だけ足している。ウィンドウの空きを待つ予約（`spaced` が偽）は共通の `next` を
    進めず、予約の時刻に順番を取り直す。
    """

    wait: float
    at: float
    kind: str
    before: float
    count: int = 1
    spaced: bool = True


class SendLock(NamedTuple):
    """送信のロックを取った結果。`held` は取れたか。取れなかったとき、`contended` はほかの書き込みが持っていて待ちの上限
    （`github.write-send-lock`）に達したか（偽ならロックのファイルを開けない・書けないなど、待っても直らない失敗）、
    `reason` は取れなかった理由（ロックのファイルのパスを含む）。"""

    held: bool
    contended: bool = False
    reason: str = ""


HELD = SendLock(True)


class Turn(NamedTuple):
    """送ってよくなった予約と送信のロック（取れなければ None。I5）。`lock` は送信のロックを取った結果。"""

    reservation: Reservation
    send: Optional[FileLock]
    lock: SendLock = HELD


# 今の文脈で取っている順番の、送信のロックを取った結果（`hold` の文脈の中だけ値を持つ。順番の外は None）
_SEND_HELD: contextvars.ContextVar[Optional[SendLock]] = contextvars.ContextVar("ndf_write_send_held", default=None)


def send_lock() -> Optional[SendLock]:
    """今の文脈で取っている書き込みの順番の、送信のロックを取った結果。順番の外（書き込みの順番を取らない接続を含む）は None。
    ロックを取れずに進んだ順番（I5）は `held` が偽で、排他が要る送信（承認に結び付いた通常のマージ）はこれで送るかを決める。"""
    return _SEND_HELD.get()


class Busy(Exception):
    """順番の待ちが呼び手の予算に収まらない。`seconds` は収まらなかった待ちの秒（ロックを待つ前に予算が切れていれば 0）。"""

    def __init__(self, seconds: float) -> None:
        super().__init__(f"書き込みの順番の待ち {seconds:.1f} 秒が待ちの予算に収まらない")
        self.seconds = seconds


class Unsent(Exception):
    """順番を取った後、送る前に呼び手が送るのをやめた（`hold` の中で出す）。`hold` は送り終えた時刻を記録せず、予約を取り消して
    送信のロックを放す（送らなかった試行で、次の書き込みの間隔を延ばさない）。`cause` はやめた理由の例外で、出した側が元へ戻す。"""

    def __init__(self, cause: BaseException) -> None:
        super().__init__(str(cause))
        self.cause = cause


class _Refused(Unsent):
    """外へ書く直前の確かめ（`outward`）が止めた。順番の口（`passing`）が確かめの出した例外へ戻す。"""


def _check_outward() -> None:
    """順番を取った後、送る直前に外へ書く確かめ（`outward`）を打つ。確かめが止めれば `_Refused` で予約を取り消させる。"""
    try:
        outward.before_write()
    except Exception as exc:  # noqa: BLE001 ネットワーク: 送らずに出る理由はどの例外でも、予約を取り消してから元の例外へ戻す
        raise _Refused(exc) from None


def _bounded(remaining: Optional[Callable[[], float]], cap: float) -> tuple[float, bool]:
    """ロックを待つ秒と、それが予算で縛られたか。予算が 0 以下ならロックを待たずに `Busy`（負の秒は無期限の待ちになる）。"""
    if remaining is None:
        return cap, False
    left = remaining()
    if left <= 0:
        raise Busy(0.0)
    return (left, True) if left < cap else (cap, False)


def _within_budget(remaining: Optional[Callable[[], float]], wait: float) -> None:
    """待ちが予算以上なら `Busy`（待ち終えた時点で残りが 0 になり、送れないため等しいときも出す）。"""
    if remaining is not None and wait >= remaining():
        raise Busy(wait)


def _mutation_kind(document: str) -> Optional[str]:
    """GraphQL の文書を読み取り（None）・書き込み・内容を作る書き込みに分ける。読めない mutation は内容を作る側へ倒す。"""
    text = _IGNORED.sub(" ", document)
    head = _MUTATION.match(text)
    if head is None:
        return None
    field = _FIRST_FIELD.match(_PARENS.sub(" ", text[head.end() :]))
    if field is None or field.group(1).startswith(CONTENT_FIELDS):
        return CONTENT
    return WRITE


def write_of(request: httpx.Request) -> Optional[Writes]:
    """要求を読み取り（None）か、書き込みの種類と件数に分ける。件数は 1（数え方は #4059 が足す）。"""
    method = request.method.upper()
    if method in READS:
        return None
    if method != "POST":
        return Writes(WRITE, 1)
    if request.url.path != GRAPHQL_PATH:
        return Writes(CONTENT, 1)
    try:
        body = json.loads(request.content)
    except ValueError:  # 本文が JSON でなければ書き込みと数える
        return Writes(WRITE, 1)
    if not isinstance(body, dict) or not isinstance(body.get("query"), str):
        return Writes(WRITE, 1)
    kind = _mutation_kind(body["query"])
    return None if kind is None else Writes(kind, 1)


def classified(request: httpx.Request) -> Optional[Writes]:
    """`write_of` の結果を `request.extensions` に残して返す。送信前の分類を応答のフックで再利用する（PR 4265 の r3-1）。"""
    if WRITES in request.extensions:
        return request.extensions[WRITES]
    writes = request.extensions[WRITES] = write_of(request)
    return writes


def _spacing() -> float:
    """1 件の書き込みが後ろへ空ける秒。"""
    return limits.value(WRITE_SPACING, "interval")


def _window(name: str) -> tuple[float, int]:
    """ウィンドウの (長さの秒, 上限の件数)。"""
    return limits.value(name, "seconds"), int(limits.value(name, "count"))


def _opens(content: list[float], now: float, count: int = 1) -> float:
    """内容を作る書き込みを `count` 件足しても、どのウィンドウの件数も上限を越えない最も早い時刻（ウィンドウが空く時刻。決定 11）。

    長さ L・上限 N のウィンドウで、一覧（昇順）に N - count 件より多くあれば、後ろから N - count + 1 番目の時刻 + L
    （1 件なら後ろから N 番目 + L）。どちらのウィンドウも上限未満なら `now`。
    """
    at = now
    for name in WINDOWS:
        length, limit = _window(name)
        room = max(limit - count, 0)
        if len(content) > room:
            at = max(at, content[-(room + 1)] + length)
    return at


def _put(content: list[float], at: float, count: int) -> None:
    """一覧へ `at` を `count` 件足す（昇順を保つ）。"""
    for _ in range(count):
        bisect.insort(content, at)


def _take_out(content: list[float], at: float, count: int) -> None:
    """一覧から `at` の項目を `count` 件まで除く。見つからなければ除かない（数え過ぎる側に倒れる）。"""
    for _ in range(count):
        place = bisect.bisect_left(content, at)
        if place == len(content) or content[place] != at:
            return
        del content[place]


def _joined(saved: list[float], memory: list[float]) -> list[float]:
    """2 つの一覧を、どの時刻もどちらか多いほうの件数で重ねる（数え過ぎる側に倒れる）。"""
    return sorted((Counter(saved) | Counter(memory)).elements())


def _copy(record: Record) -> Record:
    return {**record, CONTENT_TIMES: list(record[CONTENT_TIMES])}


def _empty() -> Record:
    return {**dict.fromkeys((*TIMES, "written_at"), 0.0), CONTENT_TIMES: []}


def _number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _parsed(raw: object) -> Optional[Record]:
    """記録の JSON を読む形にする。`OLD_VERSION` は一覧を空として読む。形が違えば None。"""
    if not isinstance(raw, dict) or raw.get("version") not in (RECORD_VERSION, OLD_VERSION):
        return None
    content = raw.get(CONTENT_TIMES) if raw["version"] == RECORD_VERSION else []
    keys = (*TIMES, "written_at")
    if not isinstance(content, list) or not all(_number(v) for v in (*(raw.get(k) for k in keys), *content)):
        return None
    return {**{k: float(raw[k]) for k in keys}, CONTENT_TIMES: sorted(float(t) for t in content)}


def _rewound(record: Record, now: float) -> Record:
    """壁時計が戻っていたら、戻った秒だけ記録の時刻（一覧も）を手前へずらす（待ちの終わりの残りを保つ）。"""
    back = record["written_at"] - now
    if back > CLOCK_SLACK:
        for key in TIMES:
            record[key] -= back
        record[CONTENT_TIMES] = [t - back for t in record[CONTENT_TIMES]]
    return record


def _closed(record: Record, reservation: Reservation, now: float) -> bool:
    """内容を作る書き込みを今送ると、どちらかのウィンドウの上限を越えるか（I2）。

    一覧から今より後の時刻（まだ送られていない後ろの予約）と自分の項目を除いて数える。後ろの予約を数えると、
    ウィンドウの空きを待つ後ろの予約に、先に送れる書き込みが待たされる。
    """
    if reservation.kind != CONTENT:
        return False
    past = [t for t in record[CONTENT_TIMES] if t <= now]
    _take_out(past, reservation.at, reservation.count)
    return _opens(past, now, reservation.count) > now


def _ahead(content: list[float], turn: float, replacing: Optional[Reservation]) -> list[float]:
    """予約の時刻を決めるときに数える一覧。取り直し（`replacing`）では、順番の時刻 `turn` と旧予約の時刻の遅いほうより
    後ろの項目（旧予約の後に、より後ろの時刻を取った後続の予約）を除く。後続の予約が先の予約を押し戻さないためである。

    新しい予約は一覧をすべて数える（先にウィンドウの空きを待つ予約が数えた空きを、後から取る予約が使わない）。
    """
    if replacing is None:
        return content
    cut = max(turn, replacing.at)
    return content[: bisect.bisect_right(content, cut)]


def _drop_old(record: Record, now: float) -> None:
    """長いほうのウィンドウより古い時刻を一覧から捨てる。"""
    length = max(_window(name)[0] for name in WINDOWS)
    record[CONTENT_TIMES] = [t for t in record[CONTENT_TIMES] if t > now - length]


def _advance(steps: Generator[Pause, None, Turn]) -> tuple[bool, Any]:
    """手順を 1 つ進める。(終わったか, `Pause` または `Turn`)。StopIteration を Future へ渡さないために包む。"""
    try:
        return False, next(steps)
    except StopIteration as done:
        return True, done.value


def _consume(done: asyncio.Future) -> None:
    """投げっぱなしの後始末の結果（例外）を受け取る（取り残された例外の警告を出さない）。"""
    if not done.cancelled():
        done.exception()


def _off_loop(loop: asyncio.AbstractEventLoop, fn: Callable[..., Any], *args: Any) -> asyncio.Future:
    """後始末（記録の読み書きを含む）をイベントループの外の `_FINISHER` で進める。

    後始末は送信のロックを待たない（記録のロックも待たずに取る）。送信のロックを持たないときも既定のスレッドプールを
    使わないのは、そこが別の書き込みの送信のロックの待ちで埋まると、取り消しがその待ちの上限まで終わらないためである（PR 4273 の r3-2）。
    ループが閉じかけて実行器へ渡せなければ、ほかに進める要求は無いのでその場で進める。
    """
    try:
        future = loop.run_in_executor(_FINISHER, fn, *args)
    except RuntimeError:  # ループの終わり: 待たせる相手がいないのでその場で後始末する
        future = loop.create_future()
        try:
            future.set_result(fn(*args))
        except Exception as exc:  # noqa: BLE001 ファイル: 後始末の失敗は呼び手の結果を変えず、Future へ渡して `_consume` が受け取る
            future.set_exception(exc)
    future.add_done_callback(_consume)
    return future


def _give_back(gate: WriteGate, turn: Turn) -> None:
    """送ってよくなった後に送らなかった予約を取り消し、持っている送信のロックを放す。"""
    try:
        gate.withdraw(turn.reservation)
    finally:
        if turn.send is not None:
            turn.send.release()


class _Sending:
    """取った順番で送る文脈。エントリポイントで送信のロックの値を設定し、`Unsent` を受け止め、出口で値を戻す（例外は出し直す）。

    出口の後始末は呼び手が `settle` の処理で進める（`hold` はその場で、`async_hold` は専用のスレッドで）。
    """

    def __init__(self, gate: WriteGate, turn: Turn) -> None:
        self.gate = gate
        self.turn = turn
        self.unsent = False
        self._held: Optional[contextvars.Token[Optional[SendLock]]] = None

    def __enter__(self) -> None:
        self._held = _SEND_HELD.set(self.turn.lock)

    def __exit__(self, kind: Any, exc: Any, tb: Any) -> None:
        if isinstance(exc, Unsent):
            self.unsent = True
        if self._held is not None:
            _SEND_HELD.reset(self._held)

    def settle(self) -> Callable[[], None]:
        """送らなかったなら予約を取り消して送信のロックを放す処理、送ったなら送り終えた時刻を記録してロックを放す処理。"""
        if self.unsent:
            return functools.partial(_give_back, self.gate, self.turn)
        return functools.partial(self.gate._finish, self.turn.reservation, self.turn.send)


def _abandon(gate: WriteGate, steps: Generator[Pause, None, Turn], loop: asyncio.AbstractEventLoop, step: asyncio.Future) -> None:
    """取り消された非同期の手順の後始末。スレッドが終えてから、送らなかった予約を取り消し、持っている送信のロックを放す。

    送ってよくなった直後に取り消されたときも、予約は送られていないので取り消す。途中の手順は `close` で閉じ、`_steps` が取り消す。
    どちらも記録を読み書きするので、イベントループの外の `_FINISHER` で進める（`_off_loop`）。
    """
    if step.cancelled() or step.exception() is not None:
        return
    finished, value = step.result()
    if not finished:
        _off_loop(loop, steps.close)
        return
    _off_loop(loop, _give_back, gate, value)


def _restore(record: Record, old: Reservation) -> None:
    """`old` の書いた `next` がそのままなら書く前へ戻す（後ろに別の予約があれば戻さない。共通の `next` を進めていない予約は戻さない）。
    `CONTENT` なら一覧から自分の項目を除く。"""
    if old.spaced and record["next"] == old.at + old.count * _spacing():
        record["next"] = old.before
    if old.kind == CONTENT:
        _take_out(record[CONTENT_TIMES], old.at, old.count)


@functools.cache
def _private_home() -> Path:
    """このプロセスだけが使う保存先（0700・名前を予測できない）。UID ごとの保存先を安全に使えないときだけ使う。"""
    return Path(tempfile.mkdtemp(prefix="ndf-github-"))


def _uid_home(uid: int) -> Optional[Path]:
    """UID ごとの保存先 `SHARED_TMP/ndf-github-<UID>`。シンボリックリンク・ほかのオーナー・0700 でなければ None。"""
    place = SHARED_TMP / f"ndf-github-{uid}"
    try:
        place.mkdir(mode=0o700, exist_ok=True)
        info = os.lstat(place)
    except OSError as exc:
        diag(f"書き込みの順番の記録の保存先を作れない: {place}: {exc}", kind="write_gate")
        return None
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_mode & 0o077:
        diag(f"書き込みの順番の記録の保存先を使えない（オーナーか権限が違う）: {place}", kind="write_gate")
        return None
    return place


def _home() -> Path:
    """OS のユーザーのホーム。passwd に載らない UID（コンテナの任意 UID）は `HOME` を読まず UID ごとの保存先へ落とす。"""
    uid = os.getuid()
    try:
        return Path(pwd.getpwuid(uid).pw_dir)
    except KeyError:
        fallback = _uid_home(uid) or _private_home()
        diag(f"UID {uid} が passwd に無い。書き込みの順番の記録を {fallback} の下に置く", kind="write_gate")
        return fallback


def gate_path() -> Path:
    """書き込みの順番の記録のパス。OS のユーザーのホームから引き、環境変数を読まない（決定 1）。"""
    return _home() / ".local" / "state" / "ndf-github" / GATE_FILE


def machine_gate() -> WriteGate:
    """OS のユーザーに 1 つの記録を使う `WriteGate`。"""
    return WriteGate(gate_path())


def gate_of(throttler: BaseThrottler) -> Optional[WriteGate]:
    """githubkit のクライアントの throttler が使う `WriteGate`（`within` の throttler ならその元）。ほかの throttler は None。"""
    if isinstance(throttler, WriteGate):
        return throttler
    return throttler.gate if isinstance(throttler, Within) else None


def pr_lock(repo: str, pr: int) -> FileLock:
    """同じ PR の公開のロック。取るたびに別のインスタンスを作り、待つ上限は `github.pr-publish-lock` の秒。

    GitHub はリポジトリ名の大文字と小文字を区別しないので、小文字にそろえてからファイル名にする。
    """
    name = f"{repo.lower().replace('/', '__')}__{pr}.lock"
    held = slot_pool.lock(gate_path().parent / PR_LOCK_DIR / name)
    held.timeout = limits.value(PR_LOCK, "lock")
    return held


class WriteGate(BaseThrottler):
    """書き込みの要求にマシン全体の順番を取らせる。読み取りはすぐ通す。"""

    def __init__(self, path: Path, clock: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep) -> None:
        self.path = path
        self.clock = clock
        self.sleep = sleep
        # 記録を使えないときに間を空けるプロセスの中の記録（I5）。記録を書けたら写す
        self._memory: Record = _empty()
        # プロセスの中の記録に、記録へ書けていない変更があるか
        self._unsaved = False
        # プロセスの中の記録だけを変えた回数。記録へ重ねた後に増えていれば、その変更を保存の結果で消さない
        self._fallbacks = 0
        self._mutex = threading.Lock()

    def acquire(self, request: httpx.Request) -> AbstractContextManager[None]:
        return self.passing(request)

    def async_acquire(self, request: httpx.Request) -> AbstractAsyncContextManager[None]:
        return self.async_passing(request)

    def within(self, remaining: Callable[[], float]) -> Within:
        """同じ記録を使い、どのロックの待ちも眠りも `remaining()` に収める throttler（決定 10）。"""
        return Within(self, remaining)

    @contextmanager
    def passing(self, request: httpx.Request, remaining: Optional[Callable[[], float]] = None) -> Generator[None, Any, Any]:
        """書き込みなら順番を取ってから通す（`remaining` があれば予算の中で。収まらなければ `Busy`）。読み取りはすぐ通す。"""
        writes = classified(request)
        if writes is None:
            yield
            return
        try:
            with self.hold(writes.kind, writes.count, remaining):
                _check_outward()
                yield
        except _Refused as refused:
            raise refused.cause from None

    @asynccontextmanager
    async def async_passing(self, request: httpx.Request, remaining: Optional[Callable[[], float]] = None) -> AsyncGenerator[None, Any]:
        """`passing` の非同期の口。"""
        writes = classified(request)
        if writes is None:
            yield
            return
        try:
            async with self.async_hold(writes.kind, writes.count, remaining):
                _check_outward()
                yield
        except _Refused as refused:
            raise refused.cause from None

    @asynccontextmanager
    async def async_hold(self, kind: str, count: int = 1, remaining: Optional[Callable[[], float]] = None) -> AsyncGenerator[None, Any]:
        """`hold` の非同期の口。"""
        sending = _Sending(self, await self._turn(kind, count, remaining))
        try:
            with sending:
                yield
        finally:
            # 既定のスレッドプールは送信のロックを待つ手順で埋まりうるので、放す処理は専用のスレッドで進める。
            # 呼び出し元が取り消されても、投入済みの放す処理は取り消さない（shield）
            await asyncio.shield(asyncio.get_running_loop().run_in_executor(_FINISHER, sending.settle()))

    async def _turn(self, kind: str, count: int, remaining: Optional[Callable[[], float]] = None) -> Turn:
        """`_steps` の各手順（ロックの取得を含む）をイベントループの外で進め、眠りだけをループの上で待つ。

        眠る直前に `_due` で残りを読み直す（手順が眠りを出してからループが再開するまでの時間を引く）。予算に収まらなければ
        手順へ `Busy` を投げ込み、送信のロックを放して予約を取り消してから出す（PR 4267 の r3-2）。

        送信のロックを持ったまま眠った手順の再開は `_FINISHER` で進める。既定のスレッドプールが送信のロックを待つ手順で
        埋まっても、ロックを持つ手順がその空きを待たない。
        """
        steps = self._steps(kind, count, remaining)
        loop = asyncio.get_running_loop()
        holding = False
        while True:
            step = asyncio.ensure_future(loop.run_in_executor(_FINISHER if holding else None, _advance, steps))
            try:
                finished, value = await asyncio.shield(step)
            except asyncio.CancelledError:
                step.add_done_callback(functools.partial(_abandon, self, steps, loop))
                raise
            if finished:
                return value
            holding = value.holding
            try:
                seconds = self._due(value, remaining)
            except Busy as busy:
                # 手順は送信のロックを放し予約を取り消してから `busy` を出し直す（`_steps`）。呼び出し元が取り消されても、
                # 投入済みの後始末は取り消さない（shield）。取り消された後の結果（出し直しの Busy）はここで受け取る
                await asyncio.shield(_off_loop(loop, steps.throw, busy))
                raise
            try:
                await asyncio.sleep(seconds)
            except BaseException:
                # `_steps` が送信のロックを放し、送らなかった予約を取り消す。記録の読み書きをループの上で進めないため、
                # 閉じる処理はループの外の `_FINISHER` で進め（既定のスレッドプールの空きを待たない）、投入済みの処理は取り消さない（shield）
                await asyncio.shield(_off_loop(loop, steps.close))
                raise

    @contextmanager
    def hold(self, kind: str, count: int = 1, remaining: Optional[Callable[[], float]] = None) -> Generator[None, Any, Any]:
        """種類と件数で順番を取り、文脈の中で送らせる。出口で送り終えた時刻を記録し、送信のロックを放す（例外でも）。

        `remaining` があれば待ちを予算に収め、収まらなければ送らずに `Busy` を出す（出口の記録もしない）。
        """
        with closing(self._steps(kind, count, remaining)) as steps:
            try:
                while True:
                    self.sleep(next(steps).seconds)
            except StopIteration as done:
                turn: Turn = done.value
        sending = _Sending(self, turn)
        try:
            with sending:
                yield
        finally:
            sending.settle()()

    def reserve(
        self,
        kind: str,
        replacing: Optional[Reservation] = None,
        count: int = 1,
        remaining: Optional[Callable[[], float]] = None,
    ) -> Reservation:
        """記録のロックの中で予約を決めて書く。`replacing` は同じロックの中で書く前へ戻してから決める（I3 の待ち直し）。

        `remaining` があれば記録のロックの待ちを予算で縛り、予約までの秒が `remaining()` 以上なら新しい予約を書かずに
        `Busy` を出す。`replacing` の戻しは `Busy` でも書く（ロックを取れなければ `withdraw` で試す）。

        内容を作る書き込みがウィンドウの空きを待つ予約は、共通の `next` を進めない（`spaced` が偽）。ほかの書き込みは
        この予約の後ろへ並ばず、この予約は予約の時刻に順番を取り直す（`_steps`）。取り直しでは、自分の予約の時刻より
        後ろの後続の予約を数えない（`_ahead`。先の予約が数えた空きを後続の予約に使わせない。送る直前の `_closed` は残す）。
        """

        def change(record: Record, now: float) -> Reservation | Busy:
            if replacing is not None:
                _restore(record, replacing)
            before = record["next"]
            turn = max(now, record["next"], record["blocked_until"])
            at = _opens(_ahead(record[CONTENT_TIMES], turn, replacing), turn, count) if kind == CONTENT else turn
            try:
                _within_budget(remaining, at - now)
            except Busy as busy:
                if replacing is None:
                    raise
                return busy
            spaced = at <= turn
            if spaced:
                record["next"] = at + count * _spacing()
            if kind == CONTENT:
                _put(record[CONTENT_TIMES], at, count)
            return Reservation(at - now, at, kind, before, count, spaced)

        try:
            made = self._apply(change, remaining)
        except Busy:
            if replacing is not None:
                self.withdraw(replacing)
            raise
        if isinstance(made, Busy):
            raise made
        return made

    def withdraw(self, reservation: Reservation) -> None:
        """送らなかった予約を取り消す。`next` が自分の書いた値のままなら書く前へ戻し、`CONTENT` なら一覧から自分の項目を除く。

        予算が切れた後に呼ぶので記録のロックを待たない。すぐ取れなければ何もせずに返り、予約は残る（時刻が過ぎれば効かない）。
        """
        held = slot_pool.lock(self._record_lock_path())
        try:
            held.acquire(timeout=0)
        except OSError:  # noqa: NDF401 ファイル: 取り消しは待たない。予約は時刻が過ぎれば効かない（Timeout を含む）
            return
        self._under(held, lambda record, _now: _restore(record, reservation))

    def sent(self, reservation: Reservation) -> None:
        """送り終えた時刻から、次の書き込みの時刻と最短の送信時刻を延ばす（I6）。`CONTENT` なら一覧の自分の項目を送り終えた時刻へ置き換える。"""

        def change(record: Record, now: float) -> None:
            for key in ("next", "sent_next"):
                record[key] = max(record[key], now + _spacing())
            if reservation.kind == CONTENT:
                _take_out(record[CONTENT_TIMES], reservation.at, reservation.count)
                _put(record[CONTENT_TIMES], now, reservation.count)

        self._apply(change)

    def block(self, seconds: float) -> None:
        """待ちの終わりを `max(今の待ちの終わり, 今 + seconds)` へ延ばす（縮めない）。"""

        def change(record: Record, now: float) -> None:
            record["blocked_until"] = max(record["blocked_until"], now + seconds)

        self._apply(change)

    def _steps(self, kind: str, count: int, remaining: Optional[Callable[[], float]] = None) -> Generator[Pause, None, Turn]:
        """眠る秒を順に出し、送ってよくなったら予約と送信のロック（取れなければ None。I5）を返す。

        ウィンドウの空きを待つ予約（`spaced` が偽）は、予約の時刻まで送信のロックの外で眠ってから順番を取り直す。
        送る直前に待ちの終わりが延びていた・ウィンドウが空いていなかったときも、送信のロックを放して取り直す。

        予算の切れ（`Busy`）と中断（呼び手の取り消しによる `close`・ほかの例外）では、送信のロックを放し、書いた予約を
        `withdraw` で取り消してから出す。置き換えの `reserve` が `Busy` を出したときは、旧予約は `reserve` が戻しているので取り消さない。
        """
        reservation: Optional[Reservation] = None
        try:
            reservation = self.reserve(kind, count=count, remaining=remaining)
            while True:
                turn = yield from self._attempt(reservation, remaining)
                if turn is not None:
                    return turn
                replaced, reservation = reservation, None
                reservation = self.reserve(kind, replacing=replaced, count=count, remaining=remaining)
        except BaseException:
            if reservation is not None:
                self.withdraw(reservation)
            raise

    def _attempt(self, reservation: Reservation, remaining: Optional[Callable[[], float]]) -> Generator[Pause, None, Optional[Turn]]:
        """予約の時刻まで眠り、送ってよければ `Turn`。ウィンドウの空きを待った予約と、送る直前に取り直しが要るときは None。"""
        wait = self._left(reservation, remaining)
        if wait > 0:
            yield Pause(wait, until=reservation.at)
        if not reservation.spaced:
            return None
        again, send, lock = yield from self._sendable(reservation, remaining)
        return None if again else Turn(reservation, send, lock)

    def _left(self, reservation: Reservation, remaining: Optional[Callable[[], float]]) -> float:
        """眠る直前の、予約の時刻までの秒。予算があれば、予約を書いた後に過ぎた時間（記録の保存・非同期の再開）を引いて
        読み直し、予算に収まらなければ `Busy`（`_steps` が予約を取り消す）。時計が戻っても予約の時の秒より長くは眠らない。"""
        if remaining is None:
            return reservation.wait
        wait = min(reservation.wait, reservation.at - self.clock())
        if wait > 0:
            _within_budget(remaining, wait)
        return wait

    def _due(self, pause: Pause, remaining: Optional[Callable[[], float]]) -> float:
        """眠る直前の秒。予算があれば `pause.until` までの残りを読み直し（`pause.seconds` より長くは眠らない）、
        予算に収まらなければ `Busy`。"""
        if remaining is None or pause.until is None:
            return pause.seconds
        wait = min(pause.seconds, pause.until - self.clock())
        if wait > 0:
            _within_budget(remaining, wait)
        return max(wait, 0.0)

    def _sendable(
        self, reservation: Reservation, remaining: Optional[Callable[[], float]]
    ) -> Generator[Pause, None, tuple[bool, Optional[FileLock], SendLock]]:
        """送信のロックを取り、最短の送信時刻まで眠る秒を出す。(取り直すか, 送信のロック, ロックを取った結果)。

        待ちの終わりが延びた・ウィンドウが空いていなければ、ロックを放して取り直しを返す（ウィンドウの待ちをロックの中でしない）。
        """
        send, lock = self._send_lock(remaining)
        try:
            blocked = yield from self._settle(reservation, send is not None, remaining)
            if not blocked and remaining is not None and remaining() <= 0:
                raise Busy(0.0)
        except BaseException:
            if send is not None:
                send.release()
            raise
        if blocked and send is not None:
            send.release()
        return blocked, (None if blocked else send), lock

    def _settle(
        self, reservation: Reservation, holding: bool, remaining: Optional[Callable[[], float]] = None
    ) -> Generator[Pause, None, bool]:
        """送信のロックを持ったまま（`holding`）最短の送信時刻まで眠る秒を出す。取り直すなら（待ちの終わりが延びた・ウィンドウが空いていない）真。"""
        while True:
            seen = self._peek(reservation, remaining)
            if seen is None:
                return False
            blocked, at = seen
            if blocked:
                return True
            # 記録を読んだ後に過ぎた時間（ロックを放す・予算を読む）を引くため、最短の送信時刻から数え直す
            gap = at - self.clock()
            if gap <= 0:
                return False
            _within_budget(remaining, gap)
            yield Pause(gap, holding, at)

    def _finish(self, reservation: Reservation, send: Optional[FileLock]) -> None:
        try:
            self.sent(reservation)
        finally:
            if send is not None:
                send.release()

    def _peek(self, reservation: Reservation, remaining: Optional[Callable[[], float]] = None) -> Optional[tuple[bool, float]]:
        """(取り直すか, 最短の送信時刻（時計の秒）)。待ちの終わりが今より後か、内容を作る書き込みでウィンドウが空いていなければ
        取り直す（`_closed`）。最短の送信時刻は前の書き込みを送り終えた時刻から数える（I6）。記録のロックを取れない・読めなければ
        プロセスの中の記録で読む（I5）。"""
        held = self._record_lock(remaining)
        try:
            record = None if held is None else self._load()
            if record is None:
                now = self.clock()
                record = self._memory_view(now)
            else:
                record, _, now = self._with_unsaved(record)
            return record["blocked_until"] > now or _closed(record, reservation, now), record["sent_next"]
        finally:
            if held is not None:
                held.release()

    def _apply(self, change: Callable[[Record, float], T], remaining: Optional[Callable[[], float]] = None) -> T:
        """記録のロックの中で記録を変えて書く。使えなければプロセスの中の記録で変える（I5）。"""
        held = self._record_lock(remaining)
        if held is None:
            return self._in_process(change)
        return self._under(held, change)

    def _under(self, held: FileLock, change: Callable[[Record, float], T]) -> T:
        """取った記録のロック `held` の中で記録を変えて書き、ロックを放す。記録を読めなければプロセスの中の記録で変える。"""
        try:
            record = self._load()
            if record is None:
                return self._in_process(change)
            record, seen, now = self._with_unsaved(record)
            result = change(record, now)
            self._store(record, now, seen)
            return result
        finally:
            held.release()

    def _in_process(self, change: Callable[[Record, float], T]) -> T:
        with self._mutex:
            now = self.clock()
            result = change(self._memory, now)
            _drop_old(self._memory, now)
            self._memory["written_at"] = now
            self._unsaved = True
            self._fallbacks += 1
            return result

    def _memory_view(self, now: float) -> Record:
        with self._mutex:
            memory = _copy(self._memory)
        return _rewound(memory, now)

    def _with_unsaved(self, record: Record) -> tuple[Record, int, float]:
        """記録へ書けていない変更があれば、プロセスの中の記録の時刻を重ねる（遅い方を採る）。重ねた時点の変更の回数と基準の時刻も返す。

        基準の時刻はプロセスの中の記録の写しと同じ `_mutex` の中で取る。写しに入った変更はどれもこの時刻より前に
        書かれているので、正常に進む時計で `_rewound` が待ちを縮めない。読んだ記録もこの時刻へそろえる。
        """
        with self._mutex:
            now = self.clock()
            unsaved, seen, memory = self._unsaved, self._fallbacks, _copy(self._memory)
        record = _rewound(record, now)
        if unsaved:
            memory = _rewound(memory, now)
            for key in TIMES:
                record[key] = max(record[key], memory[key])
            record[CONTENT_TIMES] = _joined(record[CONTENT_TIMES], memory[CONTENT_TIMES])
        return record, seen, now

    def _record_lock_path(self) -> Path:
        return self.path.with_name(self.path.name + ".lock")

    def _record_lock(self, remaining: Optional[Callable[[], float]] = None) -> Optional[FileLock]:
        """記録のロック。`RECORD_LOCK` の時間切れは None（I5）、予算で縛った待ちの時間切れは `Busy`。"""
        wait, budgeted = _bounded(remaining, limits.value(RECORD_LOCK, "lock"))
        held = slot_pool.lock(self._record_lock_path())
        try:
            held.acquire(timeout=wait)
        except Timeout:
            if budgeted:
                raise Busy(wait) from None
            diag(f"書き込みの順番の記録のロックを取れない: {self.path}", kind="write_gate")
            return None
        except OSError as exc:
            diag(f"書き込みの順番の記録を読めない: {self.path}: {exc}", kind="write_gate")
            return None
        return held

    def _send_lock(self, remaining: Optional[Callable[[], float]] = None) -> tuple[Optional[FileLock], SendLock]:
        """送信のロックと、取った結果。`github.write-send-lock` の時間切れとほかの取得の失敗はロックが None（I5）で、結果に
        競合による時間切れかと理由を添える。予算で縛った待ちの時間切れは `Busy`。"""
        wait, budgeted = _bounded(remaining, limits.value(SEND_LOCK, "lock"))
        path = self.path.with_name(SEND_LOCK_FILE)
        held = slot_pool.lock(path)
        try:
            held.acquire(timeout=wait)
        except OSError as exc:  # Timeout を含む
            if budgeted and isinstance(exc, Timeout):
                raise Busy(wait) from None
            diag(f"書き込みの送信のロックを取れない: {path}", kind="write_gate")
            contended = isinstance(exc, Timeout)
            reason = f"{path} を {wait:.0f} 秒待っても取れない" if contended else f"{path} を取れない（{exc}）"
            return None, SendLock(False, contended, reason)
        return held, HELD

    def _load(self) -> Optional[Record]:
        """記録を読む（時刻はそろえない。`_with_unsaved` がそろえる）。無ければ空、壊れていれば 1 行を出して空。読めない（OSError）なら 1 行を出して None。"""
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return _empty()
        except OSError as exc:
            diag(f"書き込みの順番の記録を読めない: {self.path}: {exc}", kind="write_gate")
            return None
        try:
            record = _parsed(json.loads(text))
        except ValueError:
            record = None
        if record is None:
            diag(f"書き込みの順番の記録を読めない: {self.path}: 形が違う", kind="write_gate")
            return _empty()
        return record

    def _store(self, record: Record, now: float, seen: int) -> None:
        """記録を書き、プロセスの中の記録へ写す。`seen` の後にプロセスの中だけで変えた分は残し、未保存の変更も消さない。"""
        _drop_old(record, now)
        record["written_at"] = now
        with self._mutex:
            self._memory = self._merged(record, seen)
        try:
            slot_pool.write_json(self.path, {"version": RECORD_VERSION, **record})
        except OSError as exc:
            diag(f"書き込みの順番の記録を書けない: {self.path}: {exc}", kind="write_gate")
            unsaved = True
        else:
            unsaved = False
        with self._mutex:
            self._memory = self._merged(record, seen)
            self._unsaved = unsaved or self._fallbacks != seen

    def _merged(self, record: Record, seen: int) -> Record:
        """（`_mutex` の中で呼ぶ）記録の写し。`seen` の後にプロセスの中だけで変えた時刻があれば遅い方を採る。

        その変更は保存を始めた時刻より後に入りうるので、両方を今の時刻へそろえてから重ね、書いた時刻も今にする。
        """
        if self._fallbacks == seen:
            return _copy(record)
        now = self.clock()
        saved = _rewound(_copy(record), now)
        memory = _rewound(_copy(self._memory), now)
        content = _joined(saved[CONTENT_TIMES], memory[CONTENT_TIMES])
        return {**saved, **{key: max(saved[key], memory[key]) for key in TIMES}, CONTENT_TIMES: content, "written_at": now}


class Within(BaseThrottler):
    """`WriteGate` の記録を使い、順番の待ちを呼び手の予算（`remaining`）に収める throttler（決定 10）。"""

    def __init__(self, gate: WriteGate, remaining: Callable[[], float]) -> None:
        self.gate = gate
        self.remaining = remaining

    def acquire(self, request: httpx.Request) -> AbstractContextManager[None]:
        return self.gate.passing(request, self.remaining)

    def async_acquire(self, request: httpx.Request) -> AbstractAsyncContextManager[None]:
        return self.gate.async_passing(request, self.remaining)
