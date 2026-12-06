"""登録と登録し直し（`ndf relay account add` が保存先へ置く処理。#3604 #3864）。

ログインの済んだ一時ディレクトリを保存先へ置き、同じ名前の登録し直しでは認証のファイルだけを置き換える。旧形式の
`.config.json` はアカウント固有の `backups/` へ退避する。保存先の形と排他は `account_registry` が持つ。
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Union

from ndf.adapters import keychain
from ndf.domains.relay import account_files
from ndf.domains.relay import account_registry as reg

COMMIT_FILE = "commit.json"  # macOS の確定の記録（途中のディレクトリに置く。トークンの値を持たない）
STAGES = ("started", "item_written", "placing")


class LoginError(Exception):
    """登録できない。`kind` は結果の原因の種類（`refused`・`precondition`・`invalid`）。`account_login` が同じ名前で出す。"""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


def keychain_failure(got: Union[keychain.Result, str], name: str, fallback: bool = False) -> LoginError:
    """`security` の失敗を、原因の種類と利用者への文にする（決定 8 の表）。値と標準エラーは文に入れない。

    `got` が文字列のときは、対象がアカウント専用のディレクトリでない（`not_account_local`）。`fallback` は、項目が無いときに
    予備のファイルがあったことを添える。"""
    retry = f"ndf relay account add {name} をやり直す"
    if isinstance(got, str):
        return LoginError(
            "refused", "資格情報の保存先が専用のディレクトリでない。項目には触れていない。別の名前で ndf relay account add をやり直す"
        )
    kind = got.kind
    if kind == "locked":
        return LoginError("precondition", f"Keychain がロックされている。ロックを解除してから {retry}")
    if kind == "denied":
        return LoginError("refused", f"Keychain の利用を許可されなかった。許可してから {retry}")
    if account_files.item_missing(got):
        extra = "（claude が Keychain に書けなかった）" if fallback else ""
        return LoginError(
            "refused", f"claude がこの設定ディレクトリの資格情報を Keychain に置かなかった{extra}。claude を更新してから {retry}"
        )
    if kind == "unavailable":
        return LoginError("precondition", f"security コマンドを起動できない（{keychain.SECURITY}）。macOS の環境を直してから {retry}")
    if kind == "timeout":
        seconds = account_files.prompt_seconds()
        return LoginError("precondition", f"Keychain の応答が {seconds:g} 秒の間に返らなかった。許可の画面が出ていれば応答してから {retry}")
    if kind == "too_long":
        return LoginError(
            "precondition",
            "資格情報が大きすぎて security の 1 行に収まらないため、トークンを起動引数に出さずには Keychain へ書けない。登録しない",
        )
    code = "不明" if got.code is None else got.code
    return LoginError("precondition", f"security が失敗した（終了コード {code}）。{retry}")


def item_exists_failure(name: str) -> LoginError:
    """新しく作る項目と同じ名前の項目が既にある（決定 9。I19）。項目には触れない。"""
    return LoginError(
        "refused",
        "この名前で使う Keychain の項目が既にあり、誰の項目かを確かめられない。項目には触れていない。別の名前で ndf relay account add をやり直す",
    )


def require_absent(target: account_files.Target, name: str) -> None:
    """`target` の項目が無いことを確かめる。あれば `refused`、見られなければ決定 8 の文で `LoginError`。"""
    got = account_files.item_absent(target)
    if isinstance(got, str):
        raise item_exists_failure(name) if got == "refused" else keychain_failure(got, name)
    if got.kind != "ok":
        raise keychain_failure(got, name)


def _move_aside(src: Path, backups: Path, stem: str) -> Path:
    """`src` を `backups/<stem>` へ移す。同じ名前があれば `-1`・`-2`… を足し、既存のバックアップを上書きしない。

    移し先を `O_EXCL` で空のまま作ってから、その自分で作った空のファイルへ `os.replace` で移す。既にある名前は作れずに
    次の名前へ進むので上書きせず、ハードリンクも要らない（ハードリンク非対応のファイルシステムでも退避できる）。"""
    for i in range(1000):
        dst = backups / (stem if i == 0 else f"{stem}-{i}")
        try:
            os.close(os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600))
        except FileExistsError:  # noqa: S112 ファイル: 既にある退避先は上書きせず、次の名前を試す
            continue
        try:
            os.replace(src, dst)
        except BaseException:
            dst.unlink(missing_ok=True)
            raise
        return dst
    raise reg.AccountError(f"{backups} に {stem} の空いた退避先が無い")


def _replace_on_relogin(staging: Path, final: Path, now: float, resumed: bool = False) -> None:
    """登録し直しで、保存先 `final` の認証のファイルだけを `staging` のものへ置き換える。ほかの項目には触れない。

    置き換えの前に今の登録へ `needs_relogin` を立てる（読めなければ `account.json` を消す）。途中で止まって新しい認証と
    旧い本人・世代が混ざっても、起動と使用率の取得はその登録を飛ばす。`needs_relogin` は最後に置く新しい `account.json` で外れる。
    旧形式の `.config.json` は `backups/` へ移す（残すと Claude Code が先に読み、次の起動も `legacy_config` で止まる）。
    `resumed` は macOS の確定の再開（`stage=placing`）。`staging` に無いファイルは既に移ったものとして、`final` の側を消さない。
    """
    try:
        reg.mark_relogin(final.parent, final.name)
    except reg.NotRegistered:  # noqa: S110 ファイル: 登録の無い保存先は `needs_relogin` を立てる先が無い（新しい account.json を最後に置く）
        pass
    except reg.AccountError:  # 壊れた登録は `needs_relogin` を書けない。消して登録の無い状態にする（新しい account.json を最後に置く）
        (final / reg.ACCOUNT_FILE).unlink(missing_ok=True)
    legacy = final / reg.LEGACY_CONFIG_FILE
    if legacy.exists() or legacy.is_symlink():
        backups = final / reg.BACKUPS_DIR
        if backups.is_symlink():
            raise reg.AccountError(f"{backups} が symlink なので旧形式の設定を退避できない")
        backups.mkdir(mode=0o700, exist_ok=True)
        _move_aside(legacy, backups, f"{reg.LEGACY_CONFIG_FILE}.{int(now)}")
    # 同期のバックアップ・途中の記録・アカウント側の一時ファイルも消し、次の同期を最初の同期にする
    for f in (reg.USAGE_FILE, reg.BASE_FILE, reg.BASE_NEXT_FILE):
        (final / f).unlink(missing_ok=True)
    for tmp in final.glob(reg.SYNC_TMP_FORMAT.format(path=reg.CONFIG_FILE, round="*")):
        tmp.unlink(missing_ok=True)
    for f in reg.REPLACED_ON_RELOGIN:
        if (staging / f).exists():
            os.replace(staging / f, final / f)
        elif f == reg.CONFIG_FILE and not resumed:  # 前の oauthAccount を残さない（再開では移し済みのファイルを消さない）
            (final / f).unlink(missing_ok=True)
    shutil.rmtree(staging, ignore_errors=True)


def register(
    store: Path, name: str, staging: Path, who: reg.Identity, now: float, settle: Optional[Callable[[Optional[str], str], None]] = None
) -> str:
    """ログインの済んだ `staging` を `name` として置き、新しい登録の世代を返す。同じ名前の保存先は丸ごと消さず、認証のファイルだけを置き換える。

    世代は登録のたびに新しく発行する（同じ名前の登録し直しでも、前の世代の記録を今の記録と読まない）。`settle` を渡すと、
    置いた後に同じ排他の中で `settle(前の世代, 新しい世代)` を呼ぶ（前の世代の記録の後始末。前の登録が無ければ前の世代は None）。
    """
    with reg.locked(store, name):
        return register_held(store, name, staging, who, now, settle)


def register_held(
    store: Path,
    name: str,
    staging: Path,
    who: reg.Identity,
    now: float,
    settle: Optional[Callable[[Optional[str], str], None]] = None,
) -> str:
    """`register` の本体。呼ぶ側が登録の排他（`locked(store, name)`）を持つ（`account add` が認可コードを渡す前から持ち続ける）。

    macOS は資格情報を Keychain の項目に置くので `register_mac` で確定する。"""
    reg.refuse_in_use(store, name)
    final = reg.account_dir(store, name)
    old = _old_generation(store, name, final)
    new = secrets.token_hex(16)
    reg.write(staging / reg.ACCOUNT_FILE, _row(name, who, now, new))
    _place(store, name, staging, final, now)
    if settle is not None:
        settle(old, new)
    return new


def _old_generation(store: Path, name: str, final: Path) -> Optional[str]:
    """今の登録の世代。登録が無ければ None、壊れていれば空文字（後始末を空文字の世代で打つ）。"""
    try:
        return reg.generation(store, name) if (final / reg.ACCOUNT_FILE).is_file() else None
    except reg.AccountError:  # noqa: NDF401 ファイル: 壊れた前の登録は世代が分からない
        return ""


def _row(name: str, who: reg.Identity, now: float, generation: str) -> dict[str, Any]:
    row: dict[str, Any] = {
        "name": name,
        "email": who.email,
        "registered_at": reg.iso_utc(now),
        "needs_relogin": False,
        "limit": None,
        "generation": generation,
    }
    if who.org_id:
        row.update(org_id=who.org_id, org_name=who.org_name)
    return row


def _place(store: Path, name: str, staging: Path, final: Path, now: float, resumed: bool = False) -> None:
    """`staging` を本登録の場所へ置く（`account.json` は最後）。"""
    if final.is_dir() and not final.is_symlink():
        _replace_on_relogin(staging, final, now, resumed)
    else:
        if final.is_symlink() or final.exists():
            final.unlink()
        os.replace(staging, final)
    reg.secure(store, name)


# ---------------------------------------------------------------- macOS の確定（#5138。設計の「処理の流れ」。I19・I20）


def commit_path(store: Path, name: str) -> Path:
    return reg.pending_dir(store, name) / COMMIT_FILE


def read_commit(store: Path, name: str) -> Optional[dict[str, Any]]:
    """確定の記録。読めない・形が違えば None。"""
    try:
        rec = json.loads(commit_path(store, name).read_text(encoding="utf-8"))
    except (OSError, ValueError):  # noqa: NDF401 ファイル: 読めない記録は無いものとして呼び手が途中の状態を捨てる
        return None
    ok = (
        isinstance(rec, dict)
        and rec.get("stage") in STAGES
        and isinstance(rec.get("generation"), str)
        and isinstance(rec.get("email"), str)
    )
    return rec if ok else None


def commit_identity(rec: Mapping[str, Any]) -> reg.Identity:
    """確定の記録の本人。組織の無い本人は空文字。"""
    return reg.Identity(rec["email"], str(rec.get("org_id") or ""), str(rec.get("org_name") or ""))  # noqa: NDF501 ファイル: 組織の無い本人は空


def _write_commit(path: Path, rec: Mapping[str, Any]) -> None:
    """確定の記録を一時ファイルへ書いてから置き換える（0600）。"""
    reg.write(path, rec)


def _advance_to(path: Path, rec: dict[str, Any], stage: str) -> dict[str, Any]:
    rec = {**rec, "stage": stage}
    _write_commit(path, rec)
    return rec


def _require_ok(got: Union[keychain.Result, str], name: str) -> None:
    if isinstance(got, str) or got.kind != "ok":
        raise keychain_failure(got, name)


def _mark_current_relogin(store: Path, name: str, final: Path) -> None:
    """登録し直しなら、今の登録へ `needs_relogin` を立てる（立っていれば同じ値の上書き）。本登録の項目を書き換える前に打つ。"""
    try:
        reg.mark_relogin(store, name)
    except reg.NotRegistered:  # noqa: S110 ファイル: 登録の無い名前は needs_relogin を立てる先が無い
        pass
    except reg.AccountError:  # 壊れた登録は needs_relogin を書けない。消して登録の無い状態にする
        (final / reg.ACCOUNT_FILE).unlink(missing_ok=True)


@dataclass(frozen=True)
class MacCommit:
    """macOS の確定へ渡す値。`body` は stage=started で本登録の項目へ書く中身（途中の項目から読んだもの）。

    `rec` を渡すと、その記録の `stage` の続きから確定を続ける（打ち直し。I20）。"""

    environ: Mapping[str, str]
    body: Optional[dict[str, Any]]
    settle: Optional[Callable[[Optional[str], str], None]] = None
    rec: Optional[dict[str, Any]] = None


def register_mac(store: Path, name: str, staging: Path, who: reg.Identity, now: float, mac: MacCommit) -> str:
    """macOS の確定。呼ぶ側が登録の排他を持つ。

    手順: 今の登録が無ければ本登録の項目の不在を確かめる → 記録を書く（started）→ needs_relogin を立てる → 本登録の項目へ書く
    （item_written）→ 途中の項目を消す（placing）→ 設定ディレクトリを置く → 途中のディレクトリを消す。
    どの手順も、もう一度行っても結果が変わらない。"""
    environ, body, settle, rec = mac.environ, mac.body, mac.settle, mac.rec
    reg.refuse_in_use(store, name)
    final, path = reg.account_dir(store, name), commit_path(store, name)
    ptarget, ftarget = account_files.Target(store, name, environ, pending=True), account_files.Target(store, name, environ)
    registered = (final / reg.ACCOUNT_FILE).is_file()
    if rec is None:
        if not registered:
            require_absent(ftarget, name)  # 利用者や別のアカウントの項目へ書かない（I19）
        rec = {
            "version": 1,
            "name": name,
            "email": who.email,
            "org_id": who.org_id,
            "org_name": who.org_name,
            "generation": secrets.token_hex(16),
            "started_at": reg.iso_utc(now),
            "stage": "started",
        }
        _write_commit(path, rec)
    entered, old = rec["stage"], _old_generation(store, name, final)
    if entered == "started":
        if registered:
            _mark_current_relogin(store, name, final)
        if body is None:
            raise LoginError("precondition", "確定に使う資格情報が無い")
        _require_ok(account_files.item_write(ftarget, body), name)
        rec = _advance_to(path, rec, "item_written")
    if rec["stage"] == "item_written":
        _require_ok(account_files.item_delete(ptarget), name)  # 途中の config が残るうちに消す（I1 の確かめが config を見る）
        rec = _advance_to(path, rec, "placing")
    ident = commit_identity(rec)
    reg.write(staging / reg.ACCOUNT_FILE, {**_row(name, ident, now, rec["generation"]), "registered_at": rec["started_at"]})
    _place(store, name, staging, final, now, resumed=entered == "placing")
    try:
        reg.discard(reg.pending_dir(store, name))
    except OSError:  # noqa: S110 ファイル: 登録は済んだ。残った途中のディレクトリは打ち直しか掃除が消す
        pass
    if settle is not None:
        settle(old, rec["generation"])
    return rec["generation"]
