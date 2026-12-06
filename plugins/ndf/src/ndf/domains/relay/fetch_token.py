"""使用率の取得に送るトークンの判定（`accounts` の部品。#5215 #5138）。

`claudeAiOauth` の写し・期限・使用率のスコープ・先に送るトークンの選び方・拒まれたかの判定を持つ。読み書きはしない。
`accounts` の行数の上限（1,000 行）のため分けた。
"""

from __future__ import annotations

from typing import Any, Mapping, Optional, Union

from ndf.adapters import claude_usage
from ndf.domains.relay import account_files
from ndf.values import EXPIRES_AT

NOT_LOCAL = account_files.NOT_LOCAL


def oauth_in(auth: Union[tuple[dict[str, Any], account_files.Seen], str]) -> Union[dict[str, Any], str]:
    """`read_auth` の返りの `claudeAiOauth` の写し。外れれば `not_account_local`、アクセストークンが無ければ `token`。"""
    if isinstance(auth, str):
        return NOT_LOCAL if auth == NOT_LOCAL else "token"
    o = auth[0].get("claudeAiOauth")
    if not account_files.has_access_token(o):
        return "token"
    return dict(o)


def expires(o: Mapping[str, Any], key: str = EXPIRES_AT) -> Optional[float]:
    """`claudeAiOauth` の期限の欄 `key`（ミリ秒）を秒にした値。数でなければ None。"""
    ms = o.get(key)
    return ms / 1000 if isinstance(ms, (int, float)) and not isinstance(ms, bool) else None


def usable_token(o: Mapping[str, Any], at: float) -> bool:
    """使用率の GET に使えるアクセストークンを持つ `claudeAiOauth` か（文字列のトークンがあり、期限内で、使用率のスコープを持つ）。"""
    token = o.get("accessToken")
    return isinstance(token, str) and bool(token) and has_usage_scope(o) and live(o, at)


def has_usage_scope(o: Mapping[str, Any]) -> bool:
    """使用率の API のスコープを持つか。`scopes` の無い記録は持つとみなす（`accounts._send` と `usable_token` の共通の規則）。"""
    scopes = o.get("scopes")
    return not isinstance(scopes, list) or claude_usage.USAGE_SCOPE in scopes


def live(o: Any, at: float) -> bool:
    """`at` の時計で期限内か（`relay.token-margin` の余白を含まない本当の期限）。期限の無いトークンは期限内でない。"""
    exp = expires(o) if isinstance(o, dict) else None
    return exp is not None and exp > at


def token_to_send(item: Optional[dict[str, Any]], pending: Optional[Mapping[str, Any]], at: float) -> Optional[dict[str, Any]]:
    """使用率の GET に先に送るトークン。項目のトークンが使えればそれ、使えず保留の新しいトークンが使えればそれ、どちらも
    使えなければ項目のもの（送る前の確かめが理由を返す）。

    保留のトークンは、項目のトークンが使えないか、項目のトークンが拒まれたとき（`accounts._send_or_spare`）だけ送る。期限とスコープ
    だけでは、期限の前にサーバーが拒むトークンを見分けられないので、拒まれたら送っていない方を 1 度だけ送る。取得の前
    （`accounts._credentials`）と、更新の応答を保留に残した直後（`accounts._get_with_refresh`）が同じ規則を使う。"""
    if item is not None and usable_token(item, at):
        return item
    if pending is not None and usable_token(pending, at):
        return dict(pending)
    return item


def rejected(status: int, got: Optional[claude_usage.Usage]) -> bool:
    """GET が、送ったトークンのために拒まれたか（401 か、送る直前に期限が切れて送らなかった）。"""
    return status == 401 or (status == -1 and got is not None and got.error == "token")


def replaced(o: Any, at: float) -> tuple[str, Optional[dict[str, Any]]]:
    """POST の間に替わった認証ファイルのトークン。期限内なら `fresh`、そうでなければ `changed`（応答を当てない）。"""
    if isinstance(o, dict) and account_files.filled(o.get("accessToken")) and live(o, at):
        return "fresh", dict(o)
    return "changed", None


def token_pair(o: Any) -> Optional[tuple[Any, Any]]:
    """`claudeAiOauth` のアクセストークンとリフレッシュトークンの組。形が違えば None。"""
    return (o.get("accessToken"), o.get("refreshToken")) if isinstance(o, dict) else None
