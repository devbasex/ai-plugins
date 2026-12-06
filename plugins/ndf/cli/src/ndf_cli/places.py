"""Claude Code と Codex の設定と導入の保存先（OS と環境変数で決まるもの）（#5214）。"""

from __future__ import annotations

import functools
import os
import sys
from collections.abc import Mapping
from pathlib import Path

PLUGIN_NAME = "ndf"


def claude_dir(environ: Mapping[str, str]) -> Path:
    return Path(environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def codex_dir(environ: Mapping[str, str]) -> Path:
    return Path(environ.get("CODEX_HOME") or Path.home() / ".codex")


def default_managed() -> Path:
    """Claude Code の管理の設定のディレクトリ。"""
    if sys.platform == "darwin":
        return Path("/Library/Application Support/ClaudeCode")
    return Path("/etc/claude-code")


@functools.cache
def account() -> str | None:
    """OS のアカウント情報が返す利用者名（環境変数 `USER` には頼らない）。分からなければ None。"""
    try:
        import pwd  # noqa: PLC0415 macOS と Linux にだけある

        return pwd.getpwuid(os.getuid()).pw_name
    except (ImportError, KeyError, AttributeError):
        return None


def managed_preferences(name: str) -> list[Path]:
    """macOS の構成プロファイルの保存先（端末全体 → 利用者別）。macOS 以外では空。"""
    if sys.platform != "darwin":
        return []
    base = Path("/Library/Managed Preferences")
    user = account()
    return [base / name, *([base / user / name] if user else [])]
