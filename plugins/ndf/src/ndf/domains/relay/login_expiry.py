"""ログインの期限（リフレッシュトークンの期限）の表示と、切れる前の予告（#6586）。

期限は資格情報の `refreshTokenExpiresAt` から呼び手が引き（`account_choice.refresh_ends`・`launch_inputs.Reader.login_ends`）、
ここは時刻だけを受ける（トークンは受け取らず、返りと記録にも載せない）。期限を読めないアカウントは、一覧では null で、予告しない。

通知の送り先（Slack）への予告は期限の `relay.login-notice` 秒前から、アカウントごとに `interval` 秒に 1 回まで。知らせた時刻は登録簿の
`.login-notice.json`（名前 → 時刻）に置き、同じ登録簿を使うラッパーが重ねて知らせない。会話の AI へ伝える記録は hook が別に持つ
（`ndf.domains.hooks.guards.login`。#7049）。
"""

from __future__ import annotations

import json
import math
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Optional

from ndf.contracts import internal, limits
from ndf.domains.relay import account_registry as reg

LIMIT = "relay.login-notice"
EXPIRES = "login_expires_at"  # 一覧の行のキー
NOTICE_LOCK = ".login-notice"  # アカウントの名前と重ならない（`.` で始まる）
NOTICE_FILE = f"{NOTICE_LOCK}.json"
NOTICE_LINE = (
    "ndf-relay: アカウント {name} のログインが {at} に切れる。ndf relay account add {name} で登録し直す（動いている会話は止まらない）"
)


def near(end: Optional[float], now: float) -> bool:
    """期限 `end`（秒。読めなければ None、資格情報に無ければ `inf`）が、まだ過ぎておらず、予告を始める時刻を過ぎたか。"""
    return end is not None and now < end <= now + limits.seconds(LIMIT)


def expiry_cell(end: Optional[float]) -> Optional[str]:
    """一覧に出す期限（ISO 8601、UTC）。読めない・資格情報に無い・時刻にできなければ None。"""
    if end is None or not math.isfinite(end):
        return None
    try:
        return internal.stamp(end)
    except internal.InternalError:  # noqa: NDF401 ファイル: 時刻にできない期限は読めないものとして扱う
        return None


def when_text(end: float) -> str:
    """知らせに書く期限（利用者の時間帯）。"""
    return datetime.fromtimestamp(end).strftime("%m-%d %H:%M")


def _notice_times(path: Path) -> dict[str, float]:
    """知らせた時刻の記録。無い・壊れていれば空（知らせ直す）。"""
    try:
        data: Any = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # 読めない記録は、まだ知らせていないものとして書き直す
        return {}
    rows = data if isinstance(data, dict) else {}
    return {n: float(at) for n, at in rows.items() if isinstance(at, (int, float)) and not isinstance(at, bool)}


def claim_notices(store: Path, ends: Mapping[str, Optional[float]], now: float) -> list[str]:
    """今知らせる予告の行（利用者の時間帯）。知らせた時刻を先に記録し、記録できなければ知らせない（次の見直しで試す）。"""
    soon = {n: end for n, end in sorted(ends.items()) if end is not None and near(end, now)}
    if not soon:
        return []
    path, every = store / NOTICE_FILE, limits.value(LIMIT, "interval")
    try:
        with reg.locked(store, NOTICE_LOCK, wait=0):
            told = {n: at for n, at in _notice_times(path).items() if n in soon and now - every < at <= now}
            due = [n for n in soon if n not in told]
            if due:
                reg.write(path, {**told, **dict.fromkeys(due, now)})
    except (reg.AccountLockTimeout, OSError):  # 記録できなければ、繰り返し知らせないよう見送る
        return []
    return [NOTICE_LINE.format(name=n, at=when_text(soon[n])) for n in due]
