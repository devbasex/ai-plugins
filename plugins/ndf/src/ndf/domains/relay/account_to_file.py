"""`ndf relay account to-file <名前>`: macOS のアカウントの資格情報を、Keychain の項目から設定ディレクトリのファイルへ移す（#6146）。

ログインし直さずに移し、以後は macOS でも Linux と同じく認証ファイルだけを読み書きする。順は、認証ファイルを書く → 項目を消して無いことを
確かめる → フラグ（`shared_lock.FILE_MARK`）を置く、である。項目が残ると macOS の claude がそちらを更新し、コンテナの側の組が無効に
なるので、無いと確かめるまでフラグを置かない。途中で止まっても、実行し直すと残っている資格情報から続ける。
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, Mapping, NoReturn, Optional

from ndf.domains.relay import account_dir, account_files, shared_lock
from ndf.domains.relay import account_registry as reg
from ndf.domains.relay.account_register import LoginError, commit_path, keychain_failed, keychain_failure, require_ok
from ndf.values import EXPIRES_AT

WEAKER = (
    "資格情報を暗号化していないファイル（本人だけが読める 0600）に置く。Keychain と違い、アプリごとの許可と画面のロックの守りが無く、"
    "本人の権限で動くほかのプログラム・バックアップ・登録簿を共有したコンテナから読める"
)


def move(store: Path, name: str, environ: Mapping[str, str]) -> None:
    """資格情報を認証ファイルへ移す。呼ぶ側が取得の排他を持つ。移せなければ `LoginError`（使用中は `AccountInUse`）。"""
    if not account_files.keeps_in_keychain():
        raise LoginError("refused", "macOS でだけ使う。この OS では、資格情報は初めから設定ディレクトリのファイルにある")
    reg.check_name(name)
    with reg.locked(store, name):
        acc = reg.load(store, name)
        if acc is None:
            raise reg.NotRegistered(f"登録されていない: {name}")
        reg.refuse_in_use(store, name)
        if acc.needs_relogin or commit_path(store, name).exists():
            _not_moved(name, f"登録し直しが必要か、登録の途中。ndf relay account add {name} を終えてから実行し直す")
        target = account_files.Target(store, name, environ)
        local = _settled_account(store, acc, target)
        with account_files.held_refresh_lock(local, account_files.refresh_post_max()) as why:
            if why is not None:
                _not_moved(name, f"トークンの更新の排他を取れない（{why}）。少し待って実行し直す")
            _move_credentials(local, target)


def _not_moved(name: str, why: str) -> NoReturn:
    raise LoginError("refused", f"{name} の資格情報を移していない。{why}")


def _settled_account(store: Path, acc: reg.Account, target: account_files.Target) -> account_dir.Local:
    """保留の更新を今の保存先へ当てた後の実体。当てられない保留が残れば移さない（移した後は改ざんの検知を掛けないため）。"""
    got = account_dir.settle_pending(store, Path(target.config_dir), acc.generation, account_dir.shared_config_file(target.environ), target)
    if isinstance(got, str):
        _not_moved(acc.name, f"設定ディレクトリか保留の更新を確かめられない（{got}）")
    if got.applied.result not in ("none", "written"):
        _not_moved(
            acc.name, f"保留の更新を当てられない（{got.applied.result}）。ndf relay account add {acc.name} で登録し直してから実行し直す"
        )
    return got.local


def _move_credentials(local: account_dir.Local, target: account_files.Target) -> None:
    item = account_files.item_read(target)
    if not account_files.item_missing(item):
        require_ok(item, target.name)
    held = account_files.read_auth_file(local) if local.ids.get(reg.CRED_FILE) is not None else None
    in_item = None if account_files.item_missing(item) else account_files.parse_body(item.value)
    in_file = held[0] if isinstance(held, tuple) else None
    body = _latest(in_item, in_file)
    if body is None:
        _not_moved(target.name, f"使えるログインが Keychain の項目にもファイルにも無い。ndf relay account add {target.name} で登録し直す")
    reg.secure(target.store, target.name)
    copied = body is not in_file
    if copied:
        account_files.write_auth_file(local, body)
    if not account_files.item_missing(item):
        _drop_item(local, target, copied)
    os.close(os.open(local.account / shared_lock.FILE_MARK, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600))


def _latest(*bodies: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """使えるログインを持つもののうち、期限の最も遅いもの（後に更新された組）。同じなら先のもの。無ければ None。"""
    now = time.time()
    usable = [b for b in bodies if b is not None and account_dir.login_usable((b, None), now)]
    return max(usable, key=lambda b: b["claudeAiOauth"].get(EXPIRES_AT) or 0, default=None)  # noqa: NDF501 ファイル: 期限の無い組は最も古いとみなす


def _drop_item(local: account_dir.Local, target: account_files.Target, copied: bool) -> None:
    """項目を消し、無いと確かめる。残っていれば、項目から写した（`copied`）ファイルを消して止まる（同じ組を 2 か所に置かない）。"""
    got = account_files.item_delete(target)
    left = account_files.item_present(target)
    if account_files.item_missing(left):
        return
    if copied and not keychain_failed(left):
        (local.account / reg.CRED_FILE).unlink(missing_ok=True)
    raise keychain_failure(got if keychain_failed(got) else left, target.name, retry=f"ndf relay account to-file {target.name} をやり直す")
