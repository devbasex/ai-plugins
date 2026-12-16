"""`ndf supervisor` の認証（#5895）と、登録したアカウントの使用率（#5891）を読む。

使用率は中継の登録簿の取得の記録から、`ndf run` がアカウントを選ぶのと同じ読み方（`accounts.usages`・`ndf run` の呼び出しの
見込みの量 `account_choice.need`）で読む。Bedrock などの従量の接続と、登録簿にアカウントが無いときは空（絞らない）。
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Callable, Optional

from ndf.adapters import github
from ndf.domains.queue.account_usage import RESETS
from ndf.domains.relay import account_choice, account_decide, account_lease, account_metered, accounts
from ndf.domains.relay import account_registry as reg
from ndf.domains.run import login


def auth_problems(hub: Callable[[], github.GitHub], main: Path, account: Optional[str]) -> dict[str, str]:
    """切れている認証（`gh`・`cloud`・`claude`）と理由。すべて通れば空。

    gh は GitHub へ 1 回要求して 401（認証が無いを含む）だけを切れとみなす（届かない失敗は測る側が扱う）。
    AI は、Bedrock を使う環境ならクラウド（`aws sts get-caller-identity`）、ほかは `claude auth status`
    （ログインと `configDirectory`。`ndf run --detach` と同じ確かめ）を見る。"""
    out: dict[str, str] = {}
    try:
        hub().rest("GET", "/rate_limit")
    except github.GitHubError as exc:
        if exc.status == 401 or (exc.status == 0 and not exc.passing):
            out["gh"] = f"GitHub の認証が切れている（{exc}）。gh auth login する"
    target = account_metered.from_env(os.environ)
    if target is not None:
        fail = account_metered.verify_identity(os.environ, target)
        if fail is not None:
            out["cloud"] = (
                f"{target.label()} の認証が切れている（{fail[1] or fail[0]}）。aws sso login --profile {target.profile} などで入り直す"
            )
    else:
        problem = login.account_login_problem(os.environ, main, account)
        if problem is not None:
            out["claude"] = problem
    return out


def account_usages() -> list[dict[str, Any]]:
    """登録したアカウントごとの、上限か（`limited`）・`ndf run` の呼び出しの見込みの量が残りに入らないか（`near`）・
    上限が戻る時刻（`reset_at`。Unix 秒、分からなければ None）。"""
    if account_metered.from_env(os.environ) is not None:
        return []
    store = reg.store_dir(reg.with_shared(os.environ))
    loaded = account_choice.loaded(store)
    now = time.time()
    rows = {r.name: r for r in accounts.usages(store, now, {n: a.generation for n, a in loaded.items()})}
    need = account_choice.need(account_lease.CALL)
    out: list[dict[str, Any]] = []
    for name, acc in loaded.items():
        row = rows.get(name)
        limited = row is not None and row.limited
        resets = accounts.resets_at(store, name, acc.generation, now) if limited else None
        out.append({"name": name, "limited": limited, "near": not account_decide.fits(row, need), RESETS: resets})
    return out
