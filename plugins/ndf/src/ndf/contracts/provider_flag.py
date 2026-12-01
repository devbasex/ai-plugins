"""提供元の選択の変数（環境変数の表の `provider` の行）の値の読み方、従量の接続で比べる変数の組、従量の接続の設定の並びの読み方。
中継と見守りプロセスが同じ定義を使う。"""

from __future__ import annotations

import re
import shlex
from typing import Any, Optional

from ndf.contracts import facts

# 従量の接続で比べる変数の組のうち、提供元を問わない認証と、認証の値に当たる組
AUTH_KEEPER = ("auth", "auth-any")
# 従量の接続で比べる変数の組（提供元の選択のほか）。環境変数の表の列 `keeper` の値
_CHECKED_KEEPER = (*AUTH_KEEPER, "aws", "aws-key", "google", "foundry", "endpoint", "header")

# Claude Code の真偽の解釈と同じ（大文字小文字を問わない）
_TRUE = ("1", "true", "yes", "on")
_FALSE = ("", "0", "false", "no", "off")
_DECL_KEY = re.compile(r"[A-Z_][A-Z0-9_]*")


def declared_pairs(raw: str) -> Optional[dict[str, str]]:
    """従量の接続の設定（`NDF_SUPERVISE_CLAUDE_FALLBACK` の値）を `KEY=VALUE` の並びとして読む。

    `shlex.split` が通らないか、`KEY=VALUE`（`KEY` は `[A-Z_][A-Z0-9_]*`）でない語があれば None。語が無ければ空。扱いは呼び手が決める。
    """
    try:
        words = shlex.split(raw)
    except ValueError:  # noqa: NDF401 ファイル: 読めない値は None を返し、扱いは呼び手が決める
        return None
    pairs = [w.partition("=") for w in words]
    if any(not sep or not _DECL_KEY.fullmatch(k) for k, sep, _ in pairs):
        return None
    return {k: v for k, _, v in pairs}


def provider_on(value: Optional[str]) -> Optional[bool]:
    """提供元の選択の変数の値の真偽（Claude Code の解釈と同じ）。`1`・`true`・`yes`・`on` は真、無い・空・`0`・`false`・`no`・`off` は偽。

    大文字小文字と前後の空白を問わない。それ以外の値は解けないので None。扱いは呼び手が決める。
    """
    if value is None:
        return False
    v = value.strip().lower()
    if v in _TRUE:
        return True
    if v in _FALSE:
        return False
    return None


def checked_rows() -> tuple[dict[str, Any], ...]:
    """従量の接続で比べる組に入る行（提供元の選択の行は含まない）。並びは表の並び。"""
    return tuple(r for r in facts.rows("env") if r.get("keeper") in _CHECKED_KEEPER)


def metered_checked() -> tuple[str, ...]:
    """従量の接続で比べる変数（提供元の選択と、`checked_rows` の変数）。"""
    return (*facts.ids("env", provider=True), *(str(r["id"]) for r in checked_rows()))
