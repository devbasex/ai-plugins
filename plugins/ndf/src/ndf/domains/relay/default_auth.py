"""既定のログインで起動する claude が使える認証があるか（#7468）。

登録済みのアカウントがすべて上限の最初の起動で、認証の無い claude を始めないために確かめる。読むだけで書かず、値を返さない。
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Mapping, Sequence

from ndf.adapters import login_files, training_cache
from ndf.domains.relay import account_dir, account_effective, account_files, session_env
from ndf.values import EXPIRES_AT


def _usable_login(oauth: Mapping[str, Any], now: float) -> bool:
    """`claudeAiOauth` が使えるか（リフレッシュトークンで更新できるか、期限の前のアクセストークンがある）。"""
    if not account_dir.refresh_dead(oauth, now):
        return True
    ms = oauth.get(EXPIRES_AT)
    return account_files.filled(oauth.get("accessToken")) and (ms / 1000 if isinstance(ms, (int, float)) else math.inf) > now


def default_auth_present(env: Mapping[str, str], cwd: Path, argv: Sequence[str], now: float) -> bool:
    """既定のログインの子の環境 `env` と起動引数 `argv` で、claude が使う認証があるか。

    環境変数・設定ファイル・`apiKeyHelper` の認証と、ログイン（claude.ai と Console）を見る。既定でない接続先と、読めない設定は、
    認証が無いと言い切れないのであるとする。
    """
    if session_env.inherited_auth(env):
        return True
    conf = env.get("CLAUDE_CONFIG_DIR")
    if account_effective.auth_overrides(env, cwd / conf if conf else login_files.home_of(env) / ".claude", cwd, argv):
        return True
    state = login_files.read_object((Path(conf) if conf else login_files.home_of(env)) / login_files.CLAUDE_STATE)
    if state is not None and state.get("primaryApiKey"):  # Console のログインが置く API キー
        return True
    storage = env.get(session_env.SECURE_STORAGE)  # 資格情報の保存先の上書き
    oauth = training_cache.claude_oauth_entry({**env, "CLAUDE_CONFIG_DIR": storage} if storage else env)
    return oauth is not None and _usable_login(oauth, now)
