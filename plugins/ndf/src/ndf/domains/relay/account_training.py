"""`ndf relay account list` の行ごとの学習の設定（#6584）。

打つたびに読むだけで、設定を書き換えず、学習の設定の記録（`training.json`）も変えない（記録は担当ごとに 1 件で、ほかのアカウントの
結果を書くと今のアカウントの記録が消える）。読み方は `training.read_setting` の 1 つで、ここは行ごとの起動の環境を組む。
使用率の取得がトークンを更新した後に呼ぶ（更新を 2 つ作らない）。
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Mapping, Optional, Union

import httpx

from ndf.adapters import training
from ndf.domains.relay import account_choice, account_registry, session_env


def _connection_env(store: Path, row: Mapping[str, Any], environ: Mapping[str, str]) -> Union[dict[str, str], str]:
    """行の接続で起動する claude の環境。確かめる先が無ければ理由。"""
    name = str(row["name"])
    if row["kind"] == "api_key":
        return account_choice.key_child_env(environ, name, "")
    if row["kind"] == "metered":
        env = account_registry.fallback_env(store, environ)
        # 認証の変数の無い設定をそのまま読むと、既定のログインの設定を従量の接続のものとして出す
        return env if any(env.get(n) for n in training.CLAUDE_FOREIGN_AUTH) else "従量の接続の設定を読めない"
    if row["state"] == account_registry.RELOGIN_STATE:
        return "ログインが切れている（登録し直す）"
    if row["state"] == "broken":
        return "登録を読めない"
    return session_env.account_env(environ, Path(os.path.abspath(account_registry.account_dir(store, name))), "")


def _read_row(store: Path, row: Mapping[str, Any], environ: Mapping[str, str], client: httpx.Client, now: float) -> training.Reading:
    try:
        env = _connection_env(store, row, environ)
        if isinstance(env, str):
            return training.Reading("claude", None, env)
        return training.read_setting("claude", env, client, now)
    except Exception as exc:  # noqa: BLE001 ネットワーク: 1 件の想定外の誤りはその行に閉じる。型名だけを出す（文にトークンが入りうる）
        return training.Reading("claude", None, f"確かめる途中の誤り（{type(exc).__name__}）")


def with_training(
    store: Path,
    rows: list[dict[str, Any]],
    environ: Mapping[str, str],
    now: float,
    transport: Optional[httpx.BaseTransport] = None,
) -> list[dict[str, Any]]:
    """行へ `training`（真は On・偽は Off・None は確かめられない）と `training_reason` を足す。並行して読む。例外を出さない。"""
    if not rows:
        return []
    with httpx.Client(transport=transport) as client, ThreadPoolExecutor(len(rows)) as pool:
        got = pool.map(lambda row: _read_row(store, row, environ, client, now), rows)
        return [{**row, "training": g.training, "training_reason": g.reason} for row, g in zip(rows, got)]
