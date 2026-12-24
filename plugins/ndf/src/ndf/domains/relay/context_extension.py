"""文脈の上限の延長（#7141）。切り替えの前に回答を待ち、「延長する」が届いた会話だけ 2 つの値を延ばす。

延長に回答する口を持つ側（nd-factory）が環境変数（`claimed_env`）を 1 にして起動した中継だけが、保存先に `extension.json` を持つ。
ファイルが無ければ、hook もラッパーも今の 2 つの値だけで動く。中身は 1 つの会話の状態である。

| 状態 | 意味 | hook が止める量 |
| --- | --- | --- |
| `ready` | まだ切り替えに入っていない。運用上限を超えたら、ラッパーが次の見回りで待ちを始める | 運用上限 + 延ばす量 |
| `waiting` | 回答を待っている（期限 `until`） | 期限までは運用上限 + 延ばす量 |
| `extended` | 延ばした。この会話ではもう延ばせない | 運用上限 + 延ばす量 |
| `declined`・`expired` | 断った・時間切れ。引継ぎと切り替えを始める | 運用上限 |
| `withheld` | 延ばすと自動要約が先に動くので出さない（`reason`） | 運用上限 |

状態を変えるのは、回答（`take_reply`。`ndf relay context extension`）とラッパー（`wrapper_extension`）だけで、どちらも排他の中で
読み直してから書く。hook は読むだけである。標準ライブラリと hook が使える部品だけに依存する。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Mapping, NamedTuple, Optional

from ndf import identity
from ndf.domains.hooks.guards import butler
from ndf.domains.relay import signals
from ndf.domains.relay.context_thresholds import AUTO_COMPACT, Thresholds

FILE = "extension.json"
LOCK = f"{FILE}.lock"
OUTSIDE_ROLES = (butler.ROLE, "worker", "referee")  # 人と話さない役
EXTENSION = "context.extension"  # 上限の設定の方針の名前（延ばす量と、回答を待つ秒）
AUTO_COMPACT_MARGIN = "context.auto-compact-margin"  # 上限の設定の方針の名前（自動要約が窓の手前で動く量）
READY, WAITING, EXTENDED, DECLINED, EXPIRED, WITHHELD = "ready", "waiting", "extended", "declined", "expired", "withheld"
OVER_AUTO_COMPACT = "延ばした運用上限 {limit} が、自動要約の動く量（{trigger}）を超える。引継ぎ文書を書く前に会話の中身が要約に替わる"
LATE = "回答を待つ期限を過ぎた"
NOT_OFFERED = "この中継は延長を出していない（延長に回答する口の名乗りが無いか、人と話さない役）"
# 回答を受けない理由（待っている間のほか）
REFUSED = {
    READY: "会話はまだ切り替えに入っていない",
    EXTENDED: "この会話の上限は既に 1 回延ばした。延長は 1 つの会話で 1 回だけである",
    DECLINED: "この会話の延長は既に断った",
    EXPIRED: LATE,
}


class Offer(NamedTuple):
    """この中継が出す延長。`refused` は延長を出さない理由（出すなら None）。"""

    decide_from: int
    limit: int
    step: int
    wait: float
    refused: Optional[str]


def claimed_env() -> str:
    """延長に回答する口を持つ側が 1 で名乗る環境変数の名前。"""
    return identity.env_name("relay-extension")


def offer(environ: Mapping[str, str], got: Thresholds, value: Callable[[str, str], Any]) -> Optional[Offer]:
    """名乗りがあり、人と話さない役でなければ延長の中身。ほかは None（今と同じ動き）。"""
    if environ.get(claimed_env()) != "1" or environ.get("NDF_RELAY_ROLE") in OUTSIDE_ROLES:
        return None
    step = int(value(EXTENSION, "count"))
    trigger = int(value(AUTO_COMPACT, "count")) - int(value(AUTO_COMPACT_MARGIN, "count"))
    top = got.limit + step
    refused = OVER_AUTO_COMPACT.format(limit=top, trigger=trigger) if top > trigger else None
    return Offer(got.decide_from, got.limit, step, float(value(EXTENSION, "seconds")), refused)


def read_extension(directory: Path) -> dict[str, Any]:
    """延長の状態。無い・読めない・形が違えば空（今の 2 つの値だけで動く）。"""
    row = signals.read_or_empty(directory / FILE)
    numbers = all(isinstance(row.get(key), int) for key in ("decide_from", "limit", "step"))
    known = row.get("status") in (*REFUSED, WAITING, WITHHELD) and isinstance(row.get("session_id"), str)
    timed = row.get("status") != WAITING or isinstance(row.get("until"), float)
    return row if numbers and known and timed else {}


def of_session(env: Mapping[str, str], session_id: Optional[str]) -> dict[str, Any]:
    """中継の下の会話 `session_id` の延長の状態。中継の外・ほかの会話のものなら空。"""
    directory = signals.relay_dir(env) if signals.keys_known() else None
    row = read_extension(directory) if directory is not None else {}
    return row if session_id is not None and row.get("session_id") == session_id else {}


def begin_extension(directory: Path, session_id: str, given: Optional[Offer]) -> None:
    """これから起動する会話の状態を置く。同じ会話の起動し直しなら残し、新しい会話は元の値から始める。延長を出さない中継では消す。"""
    if given is None:
        signals.drop(directory, FILE)
        return
    if read_extension(directory).get("session_id") == session_id:
        return
    status = READY if given.refused is None else WITHHELD
    row = {"session_id": session_id, "status": status, "reason": given.refused, "since": None, "until": None, "tokens": None}
    signals.replace_json(directory / FILE, {**row, "decide_from": given.decide_from, "limit": given.limit, "step": given.step})


def follow_conversation(directory: Path, before: str, after: str) -> None:
    """自動要約で会話の ID が変わった会話の状態を、新しい ID で続ける（1 つの会話で 1 回の決まりを保つ）。"""
    row = read_extension(directory)
    if row.get("session_id") == before:
        signals.replace_json(directory / FILE, {**row, "session_id": after})


def change(directory: Path, before: str, wait: float, **fields: Any) -> bool:
    """状態が `before` のままなら `fields` を書く。排他を `wait` 秒までに取れないか、状態が変わっていれば偽。"""
    with signals.held(directory / LOCK, wait) as got:
        row = read_extension(directory)
        if not got or row.get("status") != before:
            return False
        signals.replace_json(directory / FILE, {**row, **fields})
        return True


def why_refused(row: Mapping[str, Any], now: float) -> Optional[str]:
    """回答を受けない理由。受けるなら None。"""
    if row["status"] == WAITING:
        return LATE if now >= row["until"] else None
    return row["reason"] if row["status"] == WITHHELD else REFUSED[row["status"]]


def take_reply(directory: Path, extend: bool, now: Callable[[], float], wait: float) -> Optional[str]:
    """回答を状態へ書き、受けなければ理由を返す。期限と状態は排他の中で確かめる（時間切れの後に延ばさない）。"""
    with signals.held(directory / LOCK, wait) as got:
        if not got:
            return "状態の排他を取れなかった。もう一度実行する"
        row = read_extension(directory)
        why = why_refused(row, now()) if row else NOT_OFFERED
        if why is None:
            signals.replace_json(directory / FILE, {**row, "status": EXTENDED if extend else DECLINED})
        return why


def passes_limit(row: Mapping[str, Any], tokens: int, now: float) -> bool:
    """運用上限を超えても、回答が決まるまで Tool を止めない会話か。延ばした後の上限（自動要約の手前）からは止める。"""
    waiting = row.get("status") == READY or (row.get("status") == WAITING and now < row["until"])
    return waiting and tokens < raised_limit(row)


def raised_limit(row: Mapping[str, Any]) -> int:
    """延ばした後の運用上限。"""
    return row["limit"] + row["step"]


def in_effect(row: Mapping[str, Any]) -> Thresholds:
    """状態の会話で今効く 2 つの値（延ばしていなければ元の値）。"""
    return applied(Thresholds(row["decide_from"], row["limit"], {}), row)


def applied(got: Thresholds, row: Mapping[str, Any]) -> Thresholds:
    """延ばした会話なら 2 つの値に延ばす量を足す（出所の `extended` に量を残す）。ほかはそのまま。"""
    if row.get("status") != EXTENDED:
        return got
    step = row["step"]
    return Thresholds(got.decide_from + step, got.limit + step, {**got.sources, "extended": str(step)})
