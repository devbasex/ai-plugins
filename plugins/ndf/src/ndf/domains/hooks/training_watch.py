"""会話で使っているアカウントの学習の設定を、1 日に 1 回確かめるきっかけ（#6584）。

hook は通信しない。アカウントごとの見張りの記録（`<状態の保存先>/hooks/training/<担当>-<ハッシュ>.json`）の「次に確かめる時刻」だけを見て、
過ぎていれば裏の処理（`ndf.domains.hooks.training_check`）を切り離して起動する。待たない。記録の項目は次の 3 つである。

- `next_at`: 次に確かめる時刻。裏の処理が、学習の設定の記録（`training.json`）の期限を写す。起動する hook は先に
  `training.recheck` の後へ進めるので、同時に始まった会話のうち 1 つだけが起動し、失敗が続いても間隔を空ける
- `notice`: 利用者へまだ知らせていない文。渡した hook が消すので、1 回だけ出る
- `failed`: Off にできなかったことを知らせたか。Off になるまで同じ知らせを重ねない

記録の名前のハッシュは設定の保存先・アカウント・アカウントの環境変数から作る。アクセストークンの更新では変わらない。識別子とトークンは
記録へ写さない。読み書きは記録ごとの排他の中で行う。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Mapping, Optional

from ndf.adapters import login_files
from ndf.domains.hooks import outbox, tables
from ndf.domains.relay import signals

CHECK_MODULE = "ndf.domains.hooks.training_check"
RETRY_POLICY = "training.recheck"


def watch_path(state_dir: Path, runtime: str, env: Mapping[str, str]) -> Path:
    """`env` の会話のアカウントの見張りの記録。"""
    login = login_files.claude_login(env) if runtime == "claude" else login_files.codex_login(env)
    # 起動先のアカウントで替わる変数（認証の変数・提供元の選択・接続の識別）。表の列 `child` が account で始まる行
    names = [row["id"] for row in tables.load("domains/env.json")["rows"] if str(row.get("child")).startswith("account")]
    material = json.dumps([*login, {name: env.get(name) for name in names}], sort_keys=True)
    digest = hashlib.sha256(material.encode("utf-8")).hexdigest()[:16]
    return tables.hooks_dir(state_dir) / "training" / f"{runtime}-{digest}.json"


def _kept(path: Path) -> dict[str, Any]:
    """見張りの記録の中身。無いか壊れていれば空（まだ確かめていない）。"""
    found = login_files.read_object(path)
    return {} if found is None else found


def _due(state: Mapping[str, Any], now: float) -> bool:
    at = state.get("next_at")
    return not isinstance(at, (int, float)) or at <= now


def check_if_due(state_dir: Path, runtime: str, env: Mapping[str, str], now: float) -> Optional[str]:
    """確かめる時刻を過ぎていれば裏の処理を起動し、まだ知らせていない文があれば返す。排他を取れなければ次の hook に任せる。"""
    path = watch_path(state_dir, runtime, env)
    state = _kept(path)
    if not _due(state, now) and not state.get("notice"):
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    with signals.held(watch_lock(path), 0) as got:
        if not got:
            return None
        state = _kept(path)
        due, notice = _due(state, now), state.get("notice")
        next_at = now + tables.policy_value(RETRY_POLICY, "seconds") if due else state["next_at"]
        signals.replace_json(path, {**state, "next_at": next_at, "notice": None})
    if due:
        start_check(runtime, env)
    return notice


def start_check(runtime: str, env: Mapping[str, str]) -> None:
    """裏の処理を切り離して起動する（待たない）。"""
    outbox.start_module(CHECK_MODULE, runtime, env)


def watch_lock(path: Path) -> Path:
    """見張りの記録の排他のファイル。"""
    return path.with_name(f".{path.name}.lock")


def keep_outcome(path: Path, next_at: Optional[float], notice: Optional[str], on: bool, wait: float) -> None:
    """裏の処理の結果を見張りの記録へ書く。`next_at` が None なら起動した hook が置いた時刻のまま残す。`on` は Off にできなかったか。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with signals.held(watch_lock(path), wait) as got:
        if not got:
            return
        state = _kept(path)
        if next_at is not None:
            state["next_at"] = next_at
        if notice is not None and not (on and state.get("failed")):
            state["notice"] = notice
        signals.replace_json(path, {**state, "failed": on})
