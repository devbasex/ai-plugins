"""`ndf relay account add` の登録し直しの判定（#5238）。

登録済みの名前への `add` を通すか（`relogin_block`）と、認可した本人が登録と同じか（`registered_person`・`same_owner`・`login_org`）を決める。
どれも登録の排他の中で呼ぶ。保留の更新の扱いは一覧の取得と同じ手順（`account_dir.settled_local`）を使う。
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Optional

from ndf.domains.relay import account_dir
from ndf.domains.relay import account_registry as reg

LIVE, BUSY = "live", "busy"  # 登録し直しを止める理由（ログインが切れていない・保留の更新を今は当てられない）


def relogin_block(store: Path, name: str, shared_file: Path, at: float) -> Optional[str]:
    """登録済みの `name` へ登録し直しを始めてよければ None、止めるなら理由の符号（`LIVE`・`BUSY`）。

    登録が無いか `needs_relogin` が立っていれば None。使用中なら何も書かずに `AccountInUse`（使用中の拒否は何も変えない）。
    同じ世代の保留の更新は当ててから判定する（回復しうる登録を置き換えない）。保留を今は当てられない（`kept`）なら `BUSY`、
    中身を確かめられずに残った保留（`stuck`）は待っても当てられないので None（登録し直しで `backups/` へ移る。#5215 の決定 6）。"""
    old = reg.load(store, name)
    if old is None or old.needs_relogin:
        return None
    reg.refuse_in_use(store, name)
    account = Path(os.path.abspath(reg.account_dir(store, name)))
    local = account_dir.settled_local(store, account, old.generation, shared_file)
    if local == "kept":
        return BUSY
    if local == "stuck":
        return None
    if isinstance(local, str):
        return LIVE  # 実体が外れた登録は読まない（登録済みとして止める）
    return None if account_dir.login_ended(account_dir.read_auth(local), at) else LIVE


def registered_person(store: Path, old: reg.Account, shared_file: Path) -> Optional[reg.Identity]:
    """登録の本人。メールアドレスを記録する前の旧い登録は、アカウント固有の設定ファイルの `oauthAccount` から実体を確かめて読む。
    確かめられなければ None。"""
    if old.email:
        return reg.Identity(old.email, old.org_id, old.org_name)
    local = account_dir.check_local(store, Path(os.path.abspath(reg.account_dir(store, old.name))), shared_file)
    if isinstance(local, str):
        return None
    who = account_dir.config_person(local)
    return who if isinstance(who, reg.Identity) else None


def same_owner(old: reg.Identity, new: reg.Identity) -> bool:
    """登録し直しで認証を置き換えてよい本人か。メールアドレス（大文字小文字を区別しない）が同じで、登録に組織の ID があれば
    認可先も同じ ID を持つ（重複の判定 `reg.same_person` と違い、認可先の組織が分からなければ同じとみなさない）。"""
    return old.email.lower() == new.email.lower() and (not old.org_id or old.org_id == new.org_id)


def login_org(config_dir: Path, email: str) -> str:
    """ログインの済んだ設定ディレクトリ（登録の途中の状態）の設定ファイルにある、`email` の本人の組織の ID。無ければ空。

    `claude auth status` が組織の ID を返さないときに補う。symlink・ハードリンク・通常でないファイルは読まない。"""
    try:
        fd = os.open(config_dir / reg.CONFIG_FILE, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:  # noqa: NDF401 ファイル: 無い・symlink の設定ファイルは組織を補えない（呼び手が本人を確かめられずに止める）
        return ""
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            return ""
        try:
            data = json.loads(f.read().decode("utf-8"))
        except (OSError, ValueError):  # noqa: NDF401 ファイル: 壊れた設定ファイルは組織を補えない
            return ""
    who = data.get("oauthAccount") if isinstance(data, dict) else None
    if not isinstance(who, dict) or not isinstance(who.get("emailAddress"), str) or who["emailAddress"].lower() != email.lower():
        return ""
    org = who.get("organizationUuid")
    return org if isinstance(org, str) else ""
