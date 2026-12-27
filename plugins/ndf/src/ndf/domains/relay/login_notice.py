"""ログインの期限が近い・切れたアカウントを調べる裏の処理（#7049）。hook の guard `login` が切り離して起動する（引数は状態の保存先）。

登録簿と資格情報を読むだけで、通信しない。記録へ書くのは名前と期限の文だけで、トークンは書かない。期限を読めないアカウントは
対象にしない。hook の経路では import しない（hook が import してよい範囲の外の `ndf.contracts` を読む）。
"""

from __future__ import annotations

import math
import os
import time
from pathlib import Path
from typing import Any, Mapping, Optional

from ndf.domains.hooks.guards import login
from ndf.domains.relay import account_choice, login_expiry, signals
from ndf.domains.relay import account_registry as reg


def _ended_text(name: str, end: Optional[float]) -> str:
    when = f"{login_expiry.when_text(end)} に切れた" if end is not None and math.isfinite(end) else "切れた時刻は読めない"
    return f"{name}（{reg.RELOGIN_STATE}。{when}）"


def notice_rows(store: Path, env: Mapping[str, str], now: float) -> list[dict[str, Any]]:
    """伝える対象（名前と期限の文）。再登録が必要なアカウントと、期限まで `relay.login-notice` 以内のアカウント。"""
    accs = account_choice.loaded(store)
    ends = account_choice.refresh_ends(store, accs, env)
    rows = []
    for name, account in account_choice.relogin_judged(accs, ends, now).items():
        end = ends.get(name)
        if account.needs_relogin:
            rows.append({"name": name, "text": _ended_text(name, end)})
        elif end is not None and login_expiry.near(end, now):
            rows.append({"name": name, "text": f"{name}（{login_expiry.when_text(end)} に切れる）"})
    return rows


def keep_notices(state_dir: Path, env: Mapping[str, str], now: float) -> None:
    """調べた対象を記録へ書く。起動した hook が `rows` を空にしたので、ここが書くまでほかの hook は記録を書かない。"""
    path = login.record_path(state_dir)
    rows = notice_rows(reg.store_dir(env), env, now)
    signals.replace_json(path, {**login.read_notices(path), "rows": rows})


def main(argv: list[str]) -> int:
    keep_notices(Path(argv[0]), os.environ, time.time())
    return 0
