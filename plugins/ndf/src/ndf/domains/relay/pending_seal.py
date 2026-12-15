"""macOS の保留の更新の改ざんの検知（`seal`）を作る純粋な関数。`account_files` から行数の上限のため分けた（同じ名前で引ける）。"""

from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any, Mapping

_SEAL_LABEL = b"ndf-relay-pending-seal\0"  # キーを導く前置き。組のハッシュ（`base`）と別の値にする
SEAL_HEX = 64  # `seal` の長さ（SHA-256 の 16 進）


def seal_key(base: Mapping[str, Any]) -> bytes:
    """`seal` のキー。元の組を前置き付きで SHA-256 にした 32 バイト。

    組をそのままキーにすると、64 バイトを超える組は HMAC が SHA-256 で縮めた値をキーに使い、それは保留の `base`
    （`pair_hash`）と同じ値になる。前置きを付けて導いたキーは 64 バイト以下なので縮められず、`base` からは求められない。"""
    pair = f"{base.get('accessToken') or ''}\0{base.get('refreshToken') or ''}".encode()  # noqa: NDF501 ファイル: 欠けたトークンは空としてキーにする
    return hashlib.sha256(_SEAL_LABEL + pair).digest()


def seal_body(pending: Mapping[str, Any]) -> bytes:
    """`seal` が覆う中身（保留の世代・`base`・`before`・`claudeAiOauth` を並べた JSON）。欠けた欄は None として覆う。"""
    fields = {k: pending.get(k) for k in ("generation", "base", "before", "claudeAiOauth")}
    return json.dumps(fields, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def pending_seal(base: Mapping[str, Any], pending: Mapping[str, Any]) -> str:
    """macOS の保留の `seal`。元の組（Keychain の項目のアクセストークンとリフレッシュトークン）から導いたキー（`seal_key`）で、
    保留の世代・`base`・`before`・新しい `claudeAiOauth` を覆う HMAC-SHA256。

    キーは Keychain の中のトークンからしか作れないので、保留のファイルを書き換えられた別の利用者は合う値を作れない。保存先の
    権限を後から締め直しても、中身が NDF の書いたままかをこれで確かめる。`before` も覆うのは、欄を消すと旧版の保留の判定へ
    進み、同じ組の古い値で後の更新を上書きしうるためである。"""
    return hmac.new(seal_key(base), seal_body(pending), hashlib.sha256).hexdigest()


def seal_matches(got: Any, cur: Mapping[str, Any], pending: Mapping[str, Any]) -> bool:
    """保留の `seal` の値 `got` が、今の組 `cur` で作り直した値と合うか。

    16 進の 64 文字でない値（欠けた・型の違う・ASCII でない値）は合わないとして扱う（比べると例外になりうるため）。"""
    if not isinstance(got, str) or len(got) != SEAL_HEX or any(c not in "0123456789abcdef" for c in got):
        return False
    return hmac.compare_digest(got, pending_seal(cur, pending))
