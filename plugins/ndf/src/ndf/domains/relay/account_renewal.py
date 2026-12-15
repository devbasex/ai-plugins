"""資格情報をファイルに置くアカウントのトークンを、claude が自分で更新するより前に NDF が更新する（#6146）。

macOS の画面のあるセッションの claude がトークンを更新すると、資格情報は Keychain へ戻り、登録簿を共有するコンテナが読む
認証ファイルは消える。そのため、ラッパーの見回りと claude の起動の前に、残りが `relay.file-token-margin` 以下なら
使用の届けがあっても更新する。更新の排他・保存・保留は `accounts.refresh_token` が持つ。フラグの無いアカウントには何もしない。
"""

from __future__ import annotations

import math
import os
from pathlib import Path
from typing import Any, NamedTuple, Optional, Union

from ndf.contracts import limits
from ndf.domains.relay import account_dir, account_files, accounts, fetch_token, shared_lock
from ndf.domains.relay import account_registry as reg

FILE_GONE = "file_gone"
# `accounts.refresh_token` の失敗の結果 → 理由の符号（`account_dir.REASONS`）。ここに無い結果は、期限が迫ったときだけ `refresh_stale` にする
_FAILED = {
    "error": "refresh_error",
    "rejected": "refresh_rejected",
    "rejected_in_use": "refresh_rejected",
    accounts.UNSAVED: "refresh_unsaved",
}
_DONE = ("ok", "fresh", accounts.KEPT)


class Trouble(NamedTuple):
    """更新できなかった理由の符号と、claude を起動してはいけないか（起動すると認証ファイルが消えるか、初めから無い）。"""

    code: str
    blocks: bool

    def why(self, name: str) -> str:
        return account_dir.REASONS[self.code].format(name=name)


def keep_fresh(
    target: accounts.FetchTarget, gate: accounts.FetchGate, options: accounts.FetchOptions = accounts.FetchOptions()
) -> Optional[Trouble]:
    """残りが `relay.file-token-margin` 以下なら更新する。更新が不要か、できたなら None。登録の排他も取得の排他も持たずに呼ぶ。"""
    if not shared_lock.in_file(reg.account_dir(target.store, target.name)):
        return None
    try:
        with accounts.fetch_lock(target.store, target.name, limits.seconds("relay.usage-fresh-wait")) as locked:
            seen = _current(target)
            if not isinstance(seen, dict):
                return _unreadable(seen)
            if _left(seen, options) > accounts.refresh_margin(target):
                return None
            result = accounts.refresh_token(target, seen["accessToken"], gate, options)[0] if locked else "skipped"
            return None if result in _DONE else _trouble(target, result, options)
    except reg.AccountLockTimeout:  # 排他を取れなければ更新せず、理由を返す（次の見回りで試す）
        return Trouble("lock_timeout", False)
    except reg.AccountError:  # noqa: NDF401 ファイル: 壊れた登録は、起動の前の確かめと使用率の取得が扱う
        return None


def before_launch(store: Path, name: str, generation: str) -> Optional[str]:
    """claude の起動の前に更新する。起動してはいけなければ理由の符号。"""
    trouble = keep_fresh(accounts.FetchTarget(store, name, generation), accounts.FetchGate())
    return trouble.code if trouble is not None and trouble.blocks else None


def _trouble(target: accounts.FetchTarget, result: str, options: accounts.FetchOptions) -> Optional[Trouble]:
    """更新できなかった結果 `result` の理由。ほかのホストが先に更新を終えていれば None。"""
    now = _current(target)
    if isinstance(now, str):
        return _unreadable(now)
    left = math.inf if now is None else _left(now, options)
    near = left <= limits.seconds("relay.claude-token-margin")
    code = _FAILED.get(result)
    if now is not None and left > accounts.refresh_margin(target):
        return None
    if code is None and not near:  # 更新の排他をほかが持つなど。余裕があるので次の見回りで試す
        return None
    return Trouble(code or "refresh_stale", near and account_files.keeps_in_keychain())


def _unreadable(code: Optional[str]) -> Optional[Trouble]:
    return None if code is None else Trouble(code, code == FILE_GONE)


def _left(oauth: dict[str, Any], options: accounts.FetchOptions) -> float:
    """アクセストークンの残りの秒。期限が無ければ 0。"""
    end = fetch_token.expires(oauth)
    return 0.0 if end is None else end - options.clock()


def _current(target: accounts.FetchTarget) -> Union[dict[str, Any], str, None]:
    """登録の排他の中で読んだ認証ファイルの `claudeAiOauth`。読めなければ理由の符号、更新の対象でなければ None。

    登録が替わった・再登録が必要・ログインが終わった（トークンが空）アカウントは、起動の前の確かめと使用率の取得が扱う。"""
    account = Path(os.path.abspath(reg.account_dir(target.store, target.name)))
    with reg.locked(target.store, target.name):
        acc = reg.load(target.store, target.name)
        if acc is None or acc.generation != target.generation or acc.needs_relogin:
            return None
        local = account_dir.check_local(target.store, account, account_dir.shared_config_file(os.environ))
        if isinstance(local, str):
            return local
        if local.ids.get(reg.CRED_FILE) is None:
            return FILE_GONE
        oauth = fetch_token.oauth_in(account_files.read_auth_file(local))
    return None if oauth == "token" else oauth
