"""claude と codex のログインの記録（誰のアカウントか）を読む。標準ライブラリだけで書く（hook の経路も読む。#6584）。

トークンは読まない。識別子は呼び出し元がハッシュの材料にだけ使い、出力と記録へ写さない。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple, Optional

# claude のログインのアカウントの記録（設定の保存先の外のホーム、または CLAUDE_CONFIG_DIR の下）
CLAUDE_STATE = ".claude.json"


class Login(NamedTuple):
    """ログインの記録。`folder` は設定の保存先、`account` はアカウントの識別子、`mode` は codex のログインの種類。"""

    folder: str
    account: Optional[str]
    mode: Optional[str] = None


def read_object(path: Path) -> Optional[dict]:
    """JSON のオブジェクト。無い・読めない・形が違えば None。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 無いか壊れていれば無いとして扱う
        return None
    return data if isinstance(data, dict) else None


def home_of(env: Mapping[str, str]) -> Path:
    home = env.get("HOME")
    return Path(home) if home else Path.home()


def oauth_account(folder: Path) -> Optional[dict]:
    """claude の設定ファイル `<folder>/.claude.json` にあるログインのアカウントの項目。無い・読めなければ None。"""
    state = read_object(folder / CLAUDE_STATE)
    account = None if state is None else state.get("oauthAccount")
    return account if isinstance(account, dict) else None


def claude_login(env: Mapping[str, str]) -> Login:
    conf = env.get("CLAUDE_CONFIG_DIR")
    account = oauth_account(Path(conf) if conf else home_of(env))
    return Login(conf or str(home_of(env) / ".claude"), None if account is None else account.get("accountUuid"))


def codex_login(env: Mapping[str, str]) -> Login:
    home = env.get("CODEX_HOME") or str(home_of(env) / ".codex")
    auth = read_object(Path(home) / "auth.json")
    if auth is None:
        return Login(home, None)
    tokens = auth.get("tokens")
    return Login(home, tokens.get("account_id") if isinstance(tokens, dict) else None, auth.get("auth_mode"))
