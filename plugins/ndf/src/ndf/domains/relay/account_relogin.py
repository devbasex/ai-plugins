"""`ndf relay account add` の登録し直しの判定（#5238）。

登録済みの名前への `add` を通すか（`relogin_admission`）と、認可した本人が登録と同じか（`registered_person`・`same_owner`・`login_org`）を決める。
どれも登録の排他の中で呼ぶ。保留の更新の扱いは一覧の取得と同じ手順（`account_dir.settled_local`）を使う。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Mapping, NamedTuple, Optional, Union

from ndf.domains.relay import account_dir, account_files, login_expiry
from ndf.domains.relay import account_registry as reg
from ndf.safe_read import StatError, open_regular_stat

# 登録し直しを止める理由（ログインが切れていない・更新の途中・オーナーの分からない更新の排他が残っている）
LIVE, BUSY, LEFTOVER = "live", "busy", "leftover"
# `registered_person` が本人を返せない理由（実体が外れた・設定ファイルを読めない・登録簿と設定ファイルの組織が違う）
NOT_LOCAL, UNREADABLE, ORG_MISMATCH = account_dir.NOT_LOCAL, "unreadable", "org_mismatch"


class Admission(NamedTuple):
    """`relogin_admission` の結果。`why` は止める理由の符号（進めてよければ None）。`auth` は、ログインの切れを確かめるために
    読んだ資格情報（`read_auth` の返り）で、読まなかったときは None。登録し直しの確定（`account_login._relogin_moot`）は、
    この値を比べる元にする（許可した後に読み直すと、その間に Claude Code が戻したログインを比べる元にしてしまう）。"""

    why: Optional[str]
    auth: Any = None


def renewable(store: Path, name: str, environ: Mapping[str, str], at: float) -> bool:
    """ログインの期限が近いが、まだ切れていない登録か（#6586）。真なら、使用中でも資格情報だけを差し替える登録し直しを通す。

    期限を読めない・当てられない保留が残る登録は偽（`account_dir.refresh_until`）。登録の排他の中で呼ぶ。"""
    try:
        old = reg.load(store, name)
    except reg.AccountError:  # noqa: NDF401 ファイル: 壊れた登録は差し替えず、呼び手の登録し直しの判定に任せる
        return False
    return old is not None and not old.needs_relogin and login_expiry.near(account_dir.refresh_until(store, name, environ), at)


def relogin_admission(store: Path, old: reg.Account, environ: Mapping[str, str], at: float) -> Admission:
    """登録済みの `old` へ登録し直しを進めてよければ理由が None、止めるなら理由の符号（`LIVE`・`BUSY`・`LEFTOVER`・`NOT_LOCAL`）。
    登録の排他の中で、使用中でないと確かめてから呼ぶ（`account_login._admit`）。`environ` は共有の設定ファイルと資格情報の保存先の
    項目の名前を求める環境。

    呼ぶ側は同じ名前の取得の排他を持つ（`account add` の約束。`cli_account._fetching`）。
    登録し直しは、`needs_relogin` が立っているか、同じ世代の保留の更新を当ててもログインが切れている（回復しうる登録を置き換えない）か、
    中身を確かめられずに残った保留（`stuck`。登録し直しで `backups/` へ移る。#5215 の決定 6）のときに進める。`needs_relogin` の
    登録でも、ディレクトリがあって保存先の中の実体と確かめられなければ `NOT_LOCAL`（認可の前に止める）。進める前と保留を今は
    当てられない（`kept`）ときは、更新の排他（`.oauth_refresh.lock`）を見る。オーナーがいれば `BUSY`、オーナーが分からなければ
    `LEFTOVER`（Claude Code と共用の排他なので NDF が作ったと確かめられず、消さない。残すと登録し直した後の更新も止まる。#5243）。"""
    name = old.name
    account = Path(os.path.abspath(reg.account_dir(store, name)))
    shared_file = account_dir.shared_config_file(environ)
    target = account_files.Target(store, name, environ)
    if old.needs_relogin:
        local = account_dir.check_local(store, account, shared_file)
        if isinstance(local, str):
            return Admission(NOT_LOCAL if os.path.lexists(account) else None)  # ディレクトリの無い登録は新しく置く
        return Admission(lock_block(store, name, local.account))
    got = account_dir.settled_local(store, account, old.generation, shared_file, target)
    if got == "kept":
        return Admission(lock_block(store, name, account) or BUSY)
    if got == "stuck":
        return Admission(lock_block(store, name, account))
    if isinstance(got, str):
        return Admission(LIVE)  # 実体が外れた登録は読まない（登録済みとして止める）
    auth = account_dir.read_auth(got, target)
    if not account_dir.login_ended(auth, at):
        return Admission(LIVE)
    return Admission(lock_block(store, name, got.account), auth)


def lock_block(store: Path, name: str, account: Path) -> Optional[str]:
    """更新の排他が残っていれば、オーナーがいるなら `BUSY`、分からないなら `LEFTOVER`。無ければ None（読むだけ）。"""
    if not os.path.lexists(account / account_files.REFRESH_LOCK):
        return None
    wait = account_files.refresh_wait(account, store, name, None, fetch_held=True)
    return LEFTOVER if wait is account_files.RefreshWait.GO else BUSY


def refresh_lock_path(store: Path, name: str) -> Path:
    """案内に出す更新の排他のパス（保存先の実体の下）。"""
    return Path(os.path.realpath(store)) / name / account_files.REFRESH_LOCK


def registered_person(store: Path, old: reg.Account, shared_file: Path) -> Union[reg.Identity, str]:
    """登録の本人（分からない項目は空）か、返せない理由（`NOT_LOCAL`・`UNREADABLE`・`ORG_MISMATCH`）。

    メールアドレスを記録する前の旧い登録は、実体を確かめたアカウント固有の設定ファイル（旧形式の `.config.json` を含む）の
    `oauthAccount` から、メールアドレスと組織の ID を別々に読む。設定ファイルが無いか項目を持たないと確かめられたときだけ空にする
    （読めなければ `UNREADABLE`）。登録簿の組織の ID は残し、設定ファイルの組織の ID と食い違えば `ORG_MISMATCH`。"""
    if old.email:
        return reg.Identity(old.email, old.org_id, old.org_name)
    local = account_dir.check_local(store, Path(os.path.abspath(reg.account_dir(store, old.name))), shared_file)
    if isinstance(local, str):
        return NOT_LOCAL
    who = account_dir.config_person(local, old_ok=True) if local.ids.get("config") is not None else None
    if who == "identity_mismatch":
        who = None  # 読めた設定ファイルが `oauthAccount` を持たない
    if isinstance(who, str):
        return UNREADABLE if who != NOT_LOCAL else NOT_LOCAL
    if who is None:
        return reg.Identity("", old.org_id, old.org_name)
    if old.org_id and who.org_id and old.org_id != who.org_id:
        return ORG_MISMATCH
    return reg.Identity(who.email, old.org_id or who.org_id, old.org_name or who.org_name)


def same_owner(old: reg.Identity, new: reg.Identity) -> bool:
    """登録し直しで認証を置き換えてよい本人か。登録にメールアドレスがあれば同じ（大文字小文字を区別しない）で、登録に組織の ID が
    あれば認可先も同じ ID を持つ（重複の判定 `reg.same_person` と違い、認可先の組織が分からなければ同じとみなさない）。
    登録がどちらも持たない旧い登録（設定ファイルにも本人が無いと確かめたもの）は、比べる本人が無いので通す。"""
    email_ok = not old.email or old.email.lower() == new.email.lower()
    return email_ok and (not old.org_id or old.org_id == new.org_id)


def login_org(config_dir: Path, email: str) -> str:
    """ログインの済んだ設定ディレクトリ（登録の途中の状態）の設定ファイルにある、`email` の本人の組織の ID。無ければ空。

    `claude auth status` が組織の ID を返さないときに補う。symlink・ハードリンク・通常でないファイルは読まない。"""
    try:
        fd, st = open_regular_stat(config_dir / reg.CONFIG_FILE)
    except StatError:  # 開いた記述子の状態を取れない失敗は、組織を補えないのでなく呼び手へ返す（従来どおり）
        raise
    except OSError:  # noqa: NDF401 ファイル: 無い・symlink・通常でない設定ファイルは組織を補えない（呼び手が本人を確かめられずに止める）
        return ""
    with os.fdopen(fd, "rb") as f:
        if st.st_nlink != 1:  # ハードリンクは読む前に断る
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
