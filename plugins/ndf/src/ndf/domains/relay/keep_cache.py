"""裏の作業を待つ子のプロンプトのキャッシュを起床させる判定（#4068・#4199 の詳細設計の「判定（`keep_cache`）」）。

純粋な関数で、時刻・値・会話の記録の末尾の文字列を引数で受け、ファイルを開かない。

- `last_turn` は今回の Stop の応答を末尾から読む（`adapters.transcript.last_context` を 1 回だけ呼ぶ）
- `wake_reply` は起床の後の応答（起床の呼び出し）を、`wake_opening` は応答を始めた入力を読む
- `ratios`・`wake_at`・`wake_cost`・`rewrite_cost`・`n_max`・`wake_step`・`cache_hit` は起床の時点・回数の上限・次の手・当たりを決める
- `is_wake_input`・`is_wake_text` は起床の文の入力の行の形だけを知る（Claude Code 2.1.347 の実測の形。#6180）
- `reusable_cache` は返送の直前に、会話の記録だけからキャッシュが生きているかを判定する（#5151 の決定 2。状態の `ttl` は読まない）
"""

from __future__ import annotations

import math
import re
from typing import Any, Callable, Mapping, NamedTuple, Optional

from ndf import values
from ndf.adapters import transcript
from ndf.domains.hooks.tables import TableError

# 公式の寿命の秒（値段ではないので上限の設定に置かない）
TTL_SECONDS = {"1h": 3600, "5m": 300}
# 眠る hook 1 つが 1 回の眠りで世代を確かめる回数の上限（利用者が設定した間隔の値の守り）
MAX_CHECKS = 300
# 起床の文の頭（起きた応答の見分けに使う）
WAKE_HEAD = "【ndf-relay】"
# 起床の文（`k`・`n_max` を埋める）
WAKE_TEXT = WAKE_HEAD + "キャッシュを保つための起床（{k}/{n_max}）。Tool を呼ばずに「待機を続ける」の 1 行だけで応答を終える。"
# 終了コード 2 の起床の文が届いた入力の形（Claude Code 2.1.347 の実測。会話の記録の入力の行の本文と UserPromptSubmit の `prompt` が
# 同じ文で、`WAKE_TEXT` は Stop の hook の知らせの中に載り、頭には来ない。#6180）
_WAKE_FORM = re.compile(
    r"<task-notification>\n<summary>Stop hook feedback</summary>\n</task-notification>\n<system-reminder>\n"
    r'Stop hook blocking error from command "[^"\n]*": ' + re.escape(WAKE_HEAD)
)
# 入力の行の出どころ（`origin.kind`）: 人の入力と、作業の知らせ・hook の起床（本文の形で分ける）
_HUMAN, _NOTICE = "human", "task-notification"
# 寿命別の書き込みの項目（`usage.cache_creation` の中）
WRITE_KEYS = {"1h": "ephemeral_1h_input_tokens", "5m": "ephemeral_5m_input_tokens"}
_READ, _WRITE = transcript.USAGE_KEYS[1:]


class LastTurn(NamedTuple):
    """今回の応答。`ttl` は応答の寿命別の書き込みで決めた寿命（両方 0 なら None）。"""

    message_id: str
    at: float
    tokens: int
    ttl: Optional[str]
    model: str
    cache_read: int
    cache_write: int
    output: int


class TurnRead(NamedTuple):
    """`last_turn` の結果。`reason` は `unrecorded`・`form`・`newer` か None、`ref` は `form` のときの (message_id, at)。"""

    turn: Optional[LastTurn]
    reason: Optional[str]
    ref: Optional[tuple[str, float]] = None


class Usage(NamedTuple):
    """起床に属する全呼び出しの合計。`priced` が偽なら寿命別の書き込みは None。"""

    calls: int
    cache_read: int
    output: int
    cache_write_1h: Optional[int]
    cache_write_5m: Optional[int]
    priced: bool


class Reply(NamedTuple):
    """`wake_reply` の結果。`kind` は `wake`・`preempted`・`unknown`・`truncated`。"""

    kind: str
    first_read: Optional[int]
    usage: Optional[Usage]


class Opening(NamedTuple):
    """`wake_opening` の結果。`kind` は `wake`・`normal`・`unknown`。`normal` のときだけ `at` と `first_read` を持つ。"""

    kind: str
    at: Optional[float] = None
    first_read: Optional[int] = None


class Ratios(NamedTuple):
    """判定に使う倍率と値（`ratios` が上限の設定から読む）。"""

    w: float
    w_1h: float
    w_5m: float
    r: float
    d: float
    out: float
    wake_margin: float
    interval: float
    hit: float


class Step(NamedTuple):
    """`wake_step` の結果。`kind` は `wake`・`stop`、`reason` は `count`（回数の上限）・`cost`（費用の上限）か None。"""

    kind: str
    reason: Optional[str] = None


def _usage_row(rec: Mapping[str, Any]) -> Mapping[str, Any]:
    msg = rec.get("message")
    got = msg.get("usage") if isinstance(msg, dict) else None
    return got if isinstance(got, dict) else {}


def _amount(usage: Mapping[str, Any], key: str) -> int:
    """`usage` の量の項目。無いか整数でなければ 0（合計に入れない）。"""
    got = usage[key] if key in usage else 0
    return got if values.is_int(got) else 0


def _split_writes(usage: Mapping[str, Any]) -> Optional[tuple[int, int]]:
    """寿命別の書き込み（1 時間・5 分）。項目が欠ける・整数でない・負なら None。"""
    split = usage.get("cache_creation")
    if not isinstance(split, dict):
        return None
    got = tuple(split[k] if k in split else None for k in WRITE_KEYS.values())
    return got if all(values.is_int(v) and v >= 0 for v in got) else None


def ttl_of(writes: tuple[int, int]) -> Optional[str]:
    """寿命別の書き込みから寿命を決める。1 時間が正なら `1h`、5 分だけ正なら `5m`、両方 0 なら None（未定）。"""
    one_hour, five_min = writes
    if one_hour > 0:
        return "1h"
    return "5m" if five_min > 0 else None


def last_turn(tail: str, last_message: Optional[str], started: float) -> TurnRead:
    """今回の Stop の応答を末尾から読む。状態を読まず、状態の寿命も受けない（補うのは `_settle` だけ）。"""
    got = transcript.last_context(tail, transcript.Reply(last_message))
    at = transcript.timestamp_seconds(got.timestamp)
    ref = (got.message_id, at) if got.message_id is not None and at is not None else None
    matched = got.state == "current" or got.reason == "form"
    if matched and ref is not None and ref[1] > started:
        return TurnRead(None, "newer")
    if got.reason == "form":
        return TurnRead(None, "form", ref)
    if got.state != "current" or ref is None or got.entry is None:
        return TurnRead(None, "unrecorded")
    turn = _turn_of(got.entry, ref, got.tokens)
    return TurnRead(turn, None) if turn is not None else TurnRead(None, "form", ref)


def _turn_of(entry: Mapping[str, Any], ref: tuple[str, float], tokens: Optional[int]) -> Optional[LastTurn]:
    usage = _usage_row(entry)
    model = entry["message"].get("model")
    output = usage.get("output_tokens")
    writes = _split_writes(usage)
    if tokens is None or not values.is_int(output) or not isinstance(model, str) or not model or writes is None:
        return None
    return LastTurn(ref[0], ref[1], tokens, ttl_of(writes), model, _amount(usage, _READ), _amount(usage, _WRITE), output)


class CacheLeft(NamedTuple):
    """`reusable_cache` の結果。`reason` は `1h`・`5m`・`no-write`・`no-cache`・`unreadable` のどれか。"""

    alive: bool
    reason: str


def _earlier_ttl(tail: str, last_id: Optional[str]) -> Optional[str]:
    """最後の応答より前を圧縮の境まで遡り、寿命別の書き込みが正の直近の応答の寿命。無ければ None。

    1 つの応答（同じ `message.id`）は物理行を何度も書き直すので、応答ごとに最新の物理行だけを見る。末尾から遡り、
    ID を見た応答のそれより古い行は読み飛ばす（古い行に残った書き込みで寿命を決めない）。
    """
    rows = [transcript.json_line(line) for line in tail.splitlines() if line.strip()]
    last = max((i for i, rec in enumerate(rows) if transcript.is_reply_line(rec)), default=-1)
    seen = {last_id} if last_id is not None else set()
    for rec in reversed(rows[:last]):
        if transcript.is_boundary(rec):
            return None
        if not transcript.is_reply_line(rec):
            continue
        mid = transcript.message_id(rec)
        if mid is not None and mid in seen:
            continue
        if mid is not None:
            seen.add(mid)
        writes = _split_writes(_usage_row(rec))
        if writes is not None and ttl_of(writes) is not None:
            return ttl_of(writes)
    return None


def reusable_cache(tail: str, now: float, margin: float) -> CacheLeft:
    """返送の直前に、最後の応答の時刻を起点にキャッシュが生きているかを判定する。

    1 時間の書き込みが正なら `起点 + 3600 − margin` の手前まで生きている。5 分は余白を引くと残らないので失効とみなす。
    書き込みが両方 0 で読み出しが正の応答は、遡った直近の書き込みの寿命を使う（起点は最後の応答の時刻のまま）。
    遡れる範囲に書き込みが無いか読み出しも 0 のとき、記録を読めないときは失効とみなす。状態の `ttl` は読まない。
    """
    got = transcript.last_context(tail, transcript.Tail())
    at = transcript.timestamp_seconds(got.entry.get(transcript.TIMESTAMP)) if got.entry is not None else None
    writes = _split_writes(_usage_row(got.entry)) if got.entry is not None else None
    if got.entry is None or at is None or writes is None:
        return CacheLeft(False, "unreadable")
    ttl = ttl_of(writes)
    if ttl is None:
        if _amount(_usage_row(got.entry), _READ) <= 0:
            return CacheLeft(False, "no-cache")
        ttl = _earlier_ttl(tail, got.message_id)
        if ttl is None:
            return CacheLeft(False, "no-write")
    return CacheLeft(ttl == "1h" and now < at + TTL_SECONDS["1h"] - margin, ttl)


def is_wake_text(text: Any) -> bool:
    """入力の本文（会話の記録の入力の行の本文・UserPromptSubmit の `prompt`）が起床の文の届いた形か。"""
    return isinstance(text, str) and _WAKE_FORM.match(text) is not None


def is_wake_input(line: Mapping[str, Any]) -> Optional[bool]:
    """入力の行 1 つが起床の文なら真、通常の入力なら偽、決められなければ None。

    Claude Code 2.1.347 の実測（#6180）では、起床の文は出どころ（`origin.kind`）が `task-notification` の行に
    `is_wake_text` の形で載る。同じ出どころの作業の知らせ（背景の作業の終わり）と、`human` の利用者の入力は通常の入力とする。
    出どころの無い行・知らない出どころ・本文が文字列でない行は決めない（`isMeta` の行の扱いは呼び手が決める）。
    """
    origin = line.get("origin")
    kind = origin.get("kind") if isinstance(origin, dict) else None
    content = line["message"].get("content") if isinstance(line.get("message"), dict) else None
    if kind not in (_HUMAN, _NOTICE) or not isinstance(content, str):
        return None
    return kind == _NOTICE and is_wake_text(content)


# ---------------------------------------------------------------- 行の数え方（`wake_reply`・`wake_opening`）


def _is_tool_result(rec: Mapping[str, Any]) -> bool:
    content = rec["message"].get("content") if isinstance(rec.get("message"), dict) else None
    return isinstance(content, list) and bool(content) and all(isinstance(e, dict) and e.get("type") == "tool_result" for e in content)


def _parsed_tail(tail: str) -> list:
    """末尾の行を解釈した列。圧縮の境の直後の最初の `user` の行（要約の行）には目印の `_summary` を立てる。"""
    rows = [transcript.json_line(line) for line in tail.splitlines() if line.strip()]
    after_boundary = False
    for i, rec in enumerate(rows):
        if transcript.is_boundary(rec):
            after_boundary = True
        elif after_boundary and transcript.is_talk(rec) and rec["type"] == "user":
            rows[i] = {**rec, "_summary": True}
            after_boundary = False
    return rows


def _input_kind(rec: Any) -> Optional[str]:
    """入力の行の種類（`wake`・`normal`・`unknown`）。入力に数えない行（会話でない・応答・Tool の結果・要約・付随する行）は None。"""
    if not transcript.is_talk(rec) or rec["type"] != "user" or rec.get("_summary") or _is_tool_result(rec):
        return None
    woke = is_wake_input(rec)
    if woke is not None:
        return "wake" if woke else "normal"
    return None if rec.get("isMeta") is True else "unknown"


def _call_rows(rows: list) -> list:
    """応答の行の列から、呼び出しごとの採用行（同じ `message.id` の最も新しい物理の行）をファイルの順に並べる。"""
    adopted: dict = {}
    for i, rec in enumerate(rows):
        if transcript.is_reply_line(rec):
            # 辞書は最初に入れた位置を保つので、上書きしても順は最初に現れた位置のまま
            adopted[transcript.message_id(rec) or ("row", i)] = rec
    return list(adopted.values())


def _count(usage: Mapping[str, Any], key: str, absent_zero: bool) -> bool:
    """費用に使う量の項目が 0 以上の整数か。`absent_zero` の項目は、無ければ 0 として通す（会話の記録の読み取りと同じ扱い）。"""
    if key not in usage:
        return absent_zero
    return values.is_int(usage[key]) and usage[key] >= 0


def _priced_call(usage: Mapping[str, Any], split: Optional[tuple[int, int]]) -> bool:
    """1 つの呼び出しの費用を確定できるか。出力の量は必須、読み出しの量は無ければ 0（`transcript.usage_tokens` と同じ）。

    書き込みの合計の項目は必須の 0 以上の整数で、寿命別の書き込みが読めて、その和が合計と一致することも求める（決定 14）。
    """
    if split is None or not _count(usage, _WRITE, absent_zero=False) or sum(split) != usage[_WRITE]:
        return False
    return _count(usage, "output_tokens", absent_zero=False) and _count(usage, _READ, absent_zero=True)


def _sum_usage(calls: list) -> Usage:
    usages = [_usage_row(c) for c in calls]
    split = [_split_writes(u) for u in usages]
    priced = all(_priced_call(u, s) for s, u in zip(split, usages))
    one_hour = sum(s[0] for s in split) if priced else None
    five_min = sum(s[1] for s in split) if priced else None
    return Usage(
        len(calls), sum(_amount(u, _READ) for u in usages), sum(_amount(u, "output_tokens") for u in usages), one_hour, five_min, priced
    )


def _reply_positions(rows: list, message_id: str) -> list[int]:
    """`message_id` の応答の行の位置をファイルの順に並べる。"""
    return [i for i, rec in enumerate(rows) if transcript.is_reply_line(rec) and transcript.message_id(rec) == message_id]


def _first_call_read(calls: list) -> int:
    """呼び出しの列の最初の呼び出しの読み出しの量。"""
    return _amount(_usage_row(calls[0]), _READ)


def _wake_start(rows: list, after_id: str) -> Any:
    """`after_id` の応答の直後の最初の入力が起床の文ならその位置、ほかは返す `Reply`。"""
    ends = _reply_positions(rows, after_id)
    if not ends:
        return Reply("truncated", None, None)
    for i in range(ends[-1] + 1, len(rows)):
        if transcript.is_boundary(rows[i]):
            return Reply("truncated", None, None)
        kind = _input_kind(rows[i])
        if kind == "wake":
            return i
        if kind is not None:
            return Reply("preempted" if kind == "normal" else "unknown", None, None)
    return Reply("unknown", None, None)


def _wake_body(rows: list) -> Optional[list]:
    """起床の文の次から次の入力の手前（無ければ末尾）までの行。間に圧縮の境があれば None。"""
    body = []
    for rec in rows:
        if transcript.is_boundary(rec):
            return None
        if _input_kind(rec) is not None:
            break
        body.append(rec)
    return body


def wake_reply(tail: str, after_id: str) -> Reply:
    """`after_id` の応答の直後の最初の入力が起床の文なら、その後の起床の呼び出しを読む。"""
    rows = _parsed_tail(tail)
    start = _wake_start(rows, after_id)
    if isinstance(start, Reply):
        return start
    body = _wake_body(rows[start + 1 :])
    if body is None:
        return Reply("truncated", None, None)
    calls = _call_rows(body)
    if not calls:
        return Reply("unknown", None, None)
    return Reply("wake", _first_call_read(calls), _sum_usage(calls))


def wake_opening(tail: str, message_id: str) -> Opening:
    """`message_id` の応答を始めた入力と、その入力の直後の最初の呼び出しの読み出しを返す。"""
    rows = _parsed_tail(tail)
    positions = _reply_positions(rows, message_id)
    if not positions:
        return Opening("unknown")
    first = positions[0]
    for i in range(first - 1, -1, -1):
        if transcript.is_boundary(rows[i]):
            return Opening("unknown")
        kind = _input_kind(rows[i])
        if kind is None:
            continue
        if kind != "normal":
            return Opening(kind)
        at = transcript.timestamp_seconds(rows[i].get(transcript.TIMESTAMP))
        calls = _call_rows(rows[i + 1 :])
        if at is None or not calls:
            return Opening("unknown")
        return Opening("normal", at, _first_call_read(calls))
    return Opening("unknown")


# ---------------------------------------------------------------- 値と判定


def _as_number(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TableError(f"{what} が数でない: {value!r}")
    return float(value)


def _mapping_or_refuse(value: Any, what: str) -> dict:
    if not isinstance(value, dict):
        raise TableError(f"{what} が辞書でない: {value!r}")
    return value


def _above_zero(value: float, what: str) -> float:
    if value <= 0:
        raise TableError(f"{what} は 0 より大きくする: {value}")
    return value


def ratios(get: Callable[[str, str], Any], model: str, ttl: str) -> Ratios:
    """上限の設定から倍率と値を読む。辞書でない・数でない・範囲の外の値は `TableError`。"""
    write = _mapping_or_refuse(get("cache.write-ratio", "ratios"), "cache.write-ratio の ratios")
    read = _mapping_or_refuse(get("cache.read-ratio", "ratios"), "cache.read-ratio の ratios")
    if ttl not in write or any(k not in write for k in TTL_SECONDS):
        raise TableError(f"cache.write-ratio の ratios に寿命 {ttl} の倍率が無い")
    r_raw = read[model] if model in read else get("cache.read-ratio", "default")
    w_1h, w_5m, w = (_above_zero(_as_number(write[k], f"書き込みの倍率 {k}"), f"書き込みの倍率 {k}") for k in ("1h", "5m", ttl))
    r = _above_zero(_as_number(r_raw, f"読み出しの倍率 {model}"), f"読み出しの倍率 {model}")
    out = _above_zero(_as_number(get("cache.output-ratio", "default"), "出力の倍率"), "出力の倍率")
    d = _as_number(get("cache.wake-cost", "count"), "起床の費用")
    if d < 1:
        raise TableError(f"起床の費用（cache.wake-cost の count）は 1 以上にする: {d}")
    margin = _as_number(get("cache.wake", "seconds"), "起床の時点の余白")
    interval = _above_zero(_as_number(get("cache.wake", "interval"), "確かめる間隔"), "確かめる間隔")
    _check_wake(margin, interval)
    hit_ratio = _as_number(get("cache.hit", "ratio"), "当たりの境")
    return Ratios(w, w_1h, w_5m, r, d, out, margin, interval, hit_ratio)


def wake_margin_in_range(margin: float) -> bool:
    """起床の時点の余白が 0 以上 1 時間未満か。"""
    return 0 <= margin < TTL_SECONDS["1h"]


def checks_per_sleep(margin: float, interval: float) -> int:
    """1 回の眠りで世代を確かめる回数 `ceil((3600 − 余白) / 間隔)`。間隔は 0 より大きいこと。"""
    return math.ceil((TTL_SECONDS["1h"] - margin) / interval)


def _check_wake(margin: float, interval: float) -> None:
    """余白が 0 以上 1 時間未満で、1 回の眠りで世代を確かめる回数が `MAX_CHECKS` 以内か。外れれば `TableError`。"""
    if not wake_margin_in_range(margin):
        raise TableError(f"起床の時点の余白（cache.wake の seconds）は 0 以上 {TTL_SECONDS['1h']} 未満にする: {margin}")
    if checks_per_sleep(margin, interval) > MAX_CHECKS:
        raise TableError(f"1 回の眠りで世代を確かめる回数が {MAX_CHECKS} を越える（余白 {margin}・間隔 {interval}）")


def wake_at(at: float, ttl: Optional[str], wake_margin: float) -> Optional[float]:
    """起床の時点。1 時間の寿命だけ `at + 3600 − 余白`、ほか（5 分）は None（起床させない）。"""
    return at + TTL_SECONDS["1h"] - wake_margin if ttl == "1h" else None


def wake_cost(tokens: int, q: Ratios) -> float:
    """起床 1 回の費用 `r × S + d`。"""
    return q.r * tokens + q.d


def rewrite_cost(tokens: int, q: Ratios) -> float:
    """書き直し 1 回の費用 `(w − r) × S`。"""
    return (q.w - q.r) * tokens


def n_max(tokens: int, q: Ratios) -> int:
    """書き直し 1 回の費用に届く起床の回数 `floor((w − r) × S / (r × S + d))`。0 未満にしない。"""
    return max(0, math.floor(rewrite_cost(tokens, q) / wake_cost(tokens, q)))


def cache_hit(read: int, before: int, ratio: float) -> bool:
    """最初の呼び出しの読み出しが、前の文脈の量の `ratio` 以上ならキャッシュに当たった。"""
    return read >= before * ratio


def wake_step(k: int, limit: int, spent: float, tokens: int, q: Ratios) -> Step:
    """次の手。回数の上限か、累計に次の起床を足すと今の書き直しの費用を越えるなら `stop`、ほかは `wake`。"""
    if k + 1 > limit:
        return Step("stop", "count")
    if spent + wake_cost(tokens, q) > rewrite_cost(tokens, q):
        return Step("stop", "cost")
    return Step("wake")
