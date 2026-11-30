"""提供元の選択の変数（環境変数の表の `provider` の行）の値の読み方。中継と見守りプロセスが同じ解釈を使う。"""

from __future__ import annotations

from typing import Optional

# Claude Code の真偽の解釈と同じ（大文字小文字を問わない）
_TRUE = ("1", "true", "yes", "on")
_FALSE = ("", "0", "false", "no", "off")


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
