"""値の形の判定と、値についての小さな部品と、層をまたいで読む外部の出力の項目名。標準ライブラリだけを使い、hook のエントリポイントの import の閉包にも入る（contracts/hooks/imports.json の stdlib_only）。"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Generic, Optional, TypeVar

_Key = TypeVar("_Key")
_Value = TypeVar("_Value")

# `claude -p` の結果の行が持つ、その起動の費用（米ドル）の項目
CLAUDE_COST_KEY = "total_cost_usd"
# URL の userinfo（`user:pass@`）を探すパターン。誤りの文とバックアップで伏せる側と、値を保存しない側が同じ定義を使う。
# `://` の直後の userinfo と `@`。1 つ目は `/`・`?`・`#` の手前の最後の `@` まで。2 つ目は `?`・`#` を符号化せずに持つ
# パスワードも拾う（伏せ漏れより、伏せすぎと数えすぎを選ぶ）
URL_USERINFO = re.compile(r"(?<=://)(?:[^\s/?#]*@|[^\s/@]+@)")
# シェルの二重引用の中で `\\` が文字にする字（改行は行の継続として消える）。hook の字句の読み取りと古いエントリポイントの片付けが使う
DQUOTE_ESCAPABLE = frozenset('$`"\\\n')
# claude の認証ファイル（claudeAiOauth）のアクセストークンの期限（ミリ秒）の項目
EXPIRES_AT = "expiresAt"
# SHA-256 の 16 進 64 文字（小文字）。`fullmatch` で値の形を確かめる
SHA256_HEX = re.compile(r"[0-9a-f]{64}")


def filled(value: object) -> bool:
    """`value` が空でない文字列か。"""
    return isinstance(value, str) and value != ""


def is_int(value: object) -> bool:
    """`value` が整数か（真偽値は整数に数えない）。"""
    return isinstance(value, int) and not isinstance(value, bool)


class LastOne(Generic[_Key, _Value]):
    """直前の 1 件だけ覚える計算のメモ。同じキー（同じオブジェクト）を続けて渡せば計算し直さない。"""

    def __init__(self, compute: Callable[[_Key], _Value]) -> None:
        self._compute = compute
        self._last: Optional[tuple[_Key, _Value]] = None

    def of(self, key: _Key) -> _Value:
        if self._last is None or self._last[0] is not key:
            self._last = (key, self._compute(key))
        return self._last[1]


# GitHub Actions の、手で起動した実行の出来事の名前（実行の一覧の絞り込み）
DISPATCH_EVENT = "workflow_dispatch"
