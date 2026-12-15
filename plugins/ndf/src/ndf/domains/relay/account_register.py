"""登録と登録し直し（`ndf relay account add` が保存先へ置く処理。#3604 #3864）。

ログインの済んだ一時ディレクトリを保存先へ置き、同じ名前の登録し直しでは認証のファイルだけを置き換える。旧形式の
`.config.json` はアカウント固有の `backups/` へ退避する。保存先の形と排他は `account_registry` が持つ。
"""

from __future__ import annotations

import json
import os
import secrets
import shlex
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, NoReturn, Optional, Union

from ndf.adapters import keychain
from ndf.domains.relay import account_files
from ndf.domains.relay import account_registry as reg

COMMIT_FILE = "commit.json"  # macOS の確定の記録（途中のディレクトリに置く。トークンの値を持たない）
STAGES = ("started", "item_written", "placing")
SETTLED = "settled"  # 確定の記録のキー: 前の世代の片付け（settle）まで済んだ（残ったディレクトリだけを掃除が消してよい）
# 登録し直しで、確定が今の壊れた account.json を取り除いた先（途中のディレクトリの中）。あれば確定自身が取り除いた証拠になる
BROKEN_ACCOUNT_FILE = "broken-account.json"
# 確定の後始末（前の世代・新しい世代を受ける）。偽を返せば片付けに失敗した（macOS は確定の記録を残し、実行し直しが片付け直す）
Settle = Optional[Callable[[Optional[str], str], Optional[bool]]]


class LoginError(Exception):
    """登録できない。`kind` は結果の原因の種類（`refused`・`precondition`・`invalid`）。`account_login` が同じ名前で出す。"""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


def keychain_failure(
    got: Union[keychain.Result, str],
    name: str,
    fallback: bool = False,
    remove: bool = False,
    keychain_file: Optional[Path] = None,
    retry: Optional[str] = None,
) -> LoginError:
    """`security` の失敗を、原因の種類と利用者への文にする（決定 8 の表）。値と標準エラーは文に入れない。

    `got` が文字列のときは、対象がアカウント専用のディレクトリでない（`not_account_local`）。`fallback` は、項目が無いときに
    予備のファイルがあったことを添える。`remove` は削除の失敗で、実行し直す案内を `account remove` にする。
    `keychain_file` はロックを確かめた Keychain のパスで、`locked` の文でそのパスの解除を案内する（#5331 の決定 4）。
    `retry` は実行し直す案内の文（省けば登録か削除をやり直す案内）。"""
    retry = retry or f"ndf relay account {'remove' if remove else 'add'} {name} をやり直す"
    if isinstance(got, str):
        if remove:
            return LoginError(
                "refused",
                "資格情報の保存先が専用のディレクトリでない。項目には触れていない（ログアウトも登録の削除もしていない）。保存先を直してから ndf relay account remove をやり直す",
            )
        return LoginError(
            "refused", "資格情報の保存先が専用のディレクトリでない。項目には触れていない。別の名前で ndf relay account add をやり直す"
        )
    kind = got.kind
    if kind == "locked":
        return _locked_failure(retry, keychain_file)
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


def _locked_failure(retry: str, keychain_file: Optional[Path]) -> LoginError:
    """Keychain のロックの文（#5331 の決定 4）。ロックを確かめた Keychain が分かればそのパスを名指し、分からなければ断定しない。"""
    if keychain_file is not None:
        path = shlex.quote(str(keychain_file))
        return LoginError(
            "precondition",
            f"Keychain（{path}）がロックされている（SSH のセッションでは自動で解除されない）。security unlock-keychain {path} で解除してから {retry}",
        )
    return LoginError(
        "precondition",
        "Keychain がロックされている（SSH のセッションでは自動で解除されない）。資格情報を置く Keychain を"
        f" security unlock-keychain <Keychain のファイル> で解除してから {retry}（検索の対象の Keychain は security list-keychains で一覧できる）",
    )


def item_exists_failure(name: str) -> LoginError:
    """新しく作る項目と同じ名前の項目が既にある（決定 9。I19）。項目には触れない。"""
    return LoginError(
        "refused",
        "この名前で使う Keychain の項目が既にあり、誰の項目かを確かめられない。項目には触れていない。別の名前で ndf relay account add をやり直す",
    )


def unmarked_failure(target: account_files.Target) -> LoginError:
    """登録し直しで、本登録の項目に前の登録の識別子が付いていない（claude が作り直したなど）。項目には触れない。

    前の登録の項目かを NDF は確かめられないので、登録し直しの中では消さない（Value 6。I19）。項目や登録を消す手順は
    案内しない。案内のコマンドは確かめた登録や項目に結び付かず、後で実行し直すと同じ名前で登録し直した後の有効な
    登録や項目まで消すため。案内するのは、調べるための項目の名前と、別の名前での登録である。"""
    key = account_files.item_key(target)
    return LoginError(
        "refused",
        f"この名前の Keychain の項目（アカウント名 {key['account']}、サービス名 {key['service']}）に前の登録の識別子が付いておらず、"
        "前の登録の項目かを確かめられない。項目にも登録にも触れていない。別の名前で ndf relay account add をやり直す",
    )


def require_absent(target: account_files.Target, name: str) -> None:
    """`target` の項目が無いことを確かめる。あれば `refused`、見られなければ決定 8 の文で `LoginError`。"""
    got = account_files.item_absent(target)
    if got == "refused":
        raise item_exists_failure(name)
    require_ok(got, name)


def _move_aside(src: Path, backups: Path, stem: str) -> Path:
    """`src` を `backups/<stem>` へ移す。同じ名前があれば `-1`・`-2`… を足し、既存のバックアップを上書きしない。

    移し先を `O_EXCL` で空のまま作ってから、その自分で作った空のファイルへ `os.replace` で移す。既にある名前は作れずに
    次の名前へ進むので上書きせず、ハードリンクも不要（ハードリンク非対応のファイルシステムでも退避できる）。"""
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


def _replace_on_relogin(staging: Path, final: Path, now: float, config_moved: bool = False) -> None:
    """登録し直しで、保存先 `final` の認証のファイルだけを `staging` のものへ置き換える。ほかの項目には触れない。

    置き換えの前に今の登録へ `needs_relogin` を立てる（読めなければ `account.json` を消す）。途中で止まって新しい認証と
    旧い本人・世代が混ざっても、起動と使用率の取得はその登録を飛ばす。`needs_relogin` は最後に置く新しい `account.json` で外れる。
    旧形式の `.config.json` は `backups/` へ移す（残すと Claude Code が先に読み、次の起動も `old_config` で止まる）。
    前の登録の保留の更新（`.ndf-oauth-pending.json`）も消さずに `backups/` へ移す（残すと新しい登録の取得が検証できない保留で止まる）。
    `config_moved` は macOS の確定で、置く手順に入る前の `staging` に `.claude.json` があったこと（確定の記録の `config_staged`）。
    真なら `staging` に無い `.claude.json` は既に移ったものとして `final` の側を消さない。偽なら新しいログインが作らなかったので、
    再開でも前の `oauthAccount` を消す。
    """
    _mark_current_relogin(final.parent, final.name, final)  # 新しい account.json は最後に置く
    _move_leftovers(final, now)
    _clear_sync(final)
    for f in reg.REPLACED_ON_RELOGIN:
        if (staging / f).exists():
            os.replace(staging / f, final / f)
        elif f == reg.CONFIG_FILE and not config_moved:  # 前の oauthAccount を残さない（移し済みのファイルは消さない）
            (final / f).unlink(missing_ok=True)
    shutil.rmtree(staging, ignore_errors=True)


def _move_leftovers(final: Path, now: float) -> None:
    """旧形式の設定と、前の登録の保留の更新を `backups/` へ移す。

    保留は消さない（検証できずに残した新しいトークンの唯一の保存先でありうる。#5215 の C4）。移せば、新しい登録の使用率の
    取得は前の保留に止められない。
    """
    for left in (reg.LEGACY_CONFIG_FILE, reg.PENDING_FILE):
        src = final / left
        if not (src.exists() or src.is_symlink()):
            continue
        backups = final / reg.BACKUPS_DIR
        if backups.is_symlink():
            raise reg.AccountError(f"{backups} が symlink なので {left} を退避できない")
        backups.mkdir(mode=0o700, exist_ok=True)
        _move_aside(src, backups, f"{left}.{int(now)}")


def _clear_sync(final: Path) -> None:
    """同期のバックアップ・途中の記録・アカウント側の一時ファイルを消し、次の同期を最初の同期にする。"""
    for f in (reg.USAGE_FILE, reg.BASE_FILE, reg.BASE_NEXT_FILE):
        (final / f).unlink(missing_ok=True)
    for tmp in final.glob(reg.SYNC_TMP_FORMAT.format(path=reg.CONFIG_FILE, round="*")):
        tmp.unlink(missing_ok=True)


def _capacity(store: Path, name: str) -> dict[str, float]:
    """前の登録のスロットの大きさの設定（`account capacity`）。前の登録が無いか壊れていれば空。"""
    try:
        prev = reg.load(store, name)
    except reg.AccountError:  # 壊れた前の登録は設定を読めないので引き継がない
        return {}
    return dict(prev.declared) if prev is not None else {}


def register(store: Path, name: str, staging: Path, who: reg.Identity, now: float, settle: Settle = None) -> str:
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
    settle: Settle = None,
) -> str:
    """`register` の本体。呼ぶ側が登録の排他（`locked(store, name)`）を持つ（`account add` が認可コードを渡す前から持ち続ける）。

    同じ名前の登録し直しは、呼ぶ側が前の登録と同じ本人と確かめてから呼ぶ（`account_login._same_owner`）。前の登録の `account capacity` の
    スロットの大きさの設定を引き継ぐ。macOS は資格情報を Keychain の項目に置くので `register_mac` で確定する。"""
    reg.refuse_in_use(store, name)
    final = reg.account_dir(store, name)
    old = current_generation(store, name)
    new = secrets.token_hex(16)
    reg.write(staging / reg.ACCOUNT_FILE, _row(store, name, who, now, new))
    _place(store, name, staging, final, now)
    if settle is not None:
        settle(old, new)
    return new


def current_generation(store: Path, name: str) -> Optional[str]:
    """今の登録の世代。登録が無ければ None、壊れていれば空文字（後始末を空文字の世代で打つ）。"""
    try:
        return reg.generation(store, name) if (reg.account_dir(store, name) / reg.ACCOUNT_FILE).is_file() else None
    except reg.AccountError:  # noqa: NDF401 ファイル: 壊れた前の登録は世代が分からない
        return ""


def _row(store: Path, name: str, who: reg.Identity, now: float, generation: str) -> dict[str, Any]:
    """新しい登録の `account.json` の行。前の登録の `account capacity` のスロットの大きさの設定を引き継ぐ（`_capacity`）。"""
    capacity = _capacity(store, name)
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
    if capacity:
        row["capacity"] = capacity
    return row


def _place(store: Path, name: str, staging: Path, final: Path, now: float, config_moved: bool = False) -> None:
    """`staging` を本登録の場所へ置く（`account.json` は最後）。"""
    if final.is_dir() and not final.is_symlink():
        _replace_on_relogin(staging, final, now, config_moved)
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
        and isinstance(rec.get("keychain"), dict)
        and isinstance(rec.get("pending_digest"), str)
        and "old_generation" in rec
        and (rec["old_generation"] is None or isinstance(rec["old_generation"], str))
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


def keychain_failed(got: Union[keychain.Result, str]) -> bool:
    """Keychain の結果が失敗か（専用のディレクトリでない文字列、または `ok` 以外の結果）。"""
    return isinstance(got, str) or got.kind != "ok"


def require_ok(got: Union[keychain.Result, str], name: str) -> None:
    """Keychain の結果が失敗なら、決定 8 の文で `LoginError` を投げる。"""
    if keychain_failed(got):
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

    `rec` を渡すと、その記録の `stage` の続きから確定を続ける（実行し直し。I20）。"""

    environ: Mapping[str, str]
    body: Optional[dict[str, Any]]
    settle: Settle = None
    rec: Optional[dict[str, Any]] = None
    final_written: bool = False  # 実行し直しで、この確定の識別子の付いた本登録の項目があると確かめた（書き込みを飛ばす）


def commit_keys(store: Path, name: str, environ: Mapping[str, str]) -> dict[str, Any]:
    """確定が扱う 2 つの項目（途中・本登録）のアカウント名とサービス名。記録に残し、再開で同じ項目を指しているかを比べる。"""
    return {
        "pending": account_files.item_key(account_files.Target(store, name, environ, pending=True)),
        "final": account_files.item_key(account_files.Target(store, name, environ)),
    }


def _new_commit(store: Path, name: str, environ: Mapping[str, str], who: reg.Identity, now: float, body: dict[str, Any]) -> dict[str, Any]:
    """確定の記録を stage=started で作って返す（書くのは呼び手）。今の登録が無ければ先に本登録の項目の不在を確かめる。"""
    old = current_generation(store, name)
    if old is None:
        require_absent(account_files.Target(store, name, environ), name)  # 利用者や別のアカウントの項目へ書かない（I19）
    rec = {
        "version": 1,
        "name": name,
        "email": who.email,
        "org_id": who.org_id,
        "org_name": who.org_name,
        "generation": account_files.new_mark(),
        "old_generation": old,
        "keychain": commit_keys(store, name, environ),
        "pending_digest": account_files.body_digest(body),
        "started_at": reg.iso_utc(now),
        "stage": "started",
    }
    return rec


def register_mac(store: Path, name: str, staging: Path, who: reg.Identity, now: float, mac: MacCommit) -> str:
    """macOS の確定。呼ぶ側が登録の排他を持つ。

    手順: 今の登録が無ければ本登録の項目の不在を確かめる → 記録を書く（started）→ needs_relogin を立てる → 本登録の項目へ書く
    （item_written）→ 記録を placing にして途中の項目を消す → 設定ディレクトリを置く → 前の世代を片付けて途中の
    ディレクトリを消す。どの手順も、もう一度行っても結果が変わらない。

    項目を消すのは、この確定の項目と確かめられたときだけである。本登録の項目は、新しい世代を識別子（`security` の
    generic attribute）として付けて書き、識別子で確かめる。途中の項目は claude が作るので識別子を付けられず、確定を始めたときに
    読んだ中身の SHA-256（`pending_digest`）と突き合わせる。この処理の中で読んで突き合わせた途中の項目は、残っている間はほかの登録が
    同じ名前の項目を作れない（I19）ので、読み直さずに消す。item_written・placing からの実行し直しでは、止まっている間に置き換わった
    かもしれないので読み直して突き合わせる。突き合わせられない項目には触れない（started からの実行し直しで、途中の項目が無いか
    突き合わせられなかったと呼び手が確かめた場合は `body` が None で、読み直さない）。"""
    environ, body, settle, rec = mac.environ, mac.body, mac.settle, mac.rec
    reg.refuse_in_use(store, name)
    final, path = reg.account_dir(store, name), commit_path(store, name)
    ptarget = account_files.Target(store, name, environ, pending=True)
    # 新しく始める確定と、started から本登録の項目を書く実行し直しは、書く中身が必要
    if body is None and (rec is None or (rec["stage"] == "started" and not mac.final_written)):
        raise LoginError("precondition", "確定に使う資格情報が無い")
    if rec is None:
        assert body is not None
        rec = _new_commit(store, name, environ, who, now, body)
        _write_commit(path, rec)
    entered = rec["stage"]
    if rec["stage"] == "started":
        if not mac.final_written:
            assert body is not None
            rec = _write_final(store, name, environ, body, rec)
        rec = _advance_to(path, rec, "item_written")
    if rec["stage"] == "item_written":
        # 置く前の途中の config に .claude.json があったかを残す（再開で、移し済みと新しいログインが作らなかったを分ける）
        rec = _advance_to(path, {**rec, "config_staged": (staging / reg.CONFIG_FILE).exists()}, "placing")
    # 途中の config が残るうちに途中の項目を消す（I1 の確かめが config を見る）。placing で止まった実行し直しも、消す前に止まった
    # かもしれないので突き合わせて消す（この確定の項目を残したまま成功を返さない）
    if entered != "started":
        delete_own_pending(store, name, environ, rec)
    elif body is not None:
        require_ok(account_files.item_delete(ptarget), name)  # この処理の中で読んで突き合わせた項目
    # started で body が無いのは、実行し直しが途中の項目を読んで、無いか突き合わせられないと確かめた場合（読み直さず触れない）
    ident = commit_identity(rec)
    reg.write(staging / reg.ACCOUNT_FILE, {**_row(store, name, ident, now, rec["generation"]), "registered_at": rec["started_at"]})
    _place(store, name, staging, final, now, config_moved=bool(rec.get("config_staged")))
    finish_commit(store, name, rec, settle)
    return rec["generation"]


def _write_final(store: Path, name: str, environ: Mapping[str, str], body: dict[str, Any], rec: dict[str, Any]) -> dict[str, Any]:
    """本登録の項目へ `body` を、この確定の識別子を付けて「無いときだけ作る」で書き、記録を返す。

    登録し直しは今の登録へ needs_relogin を立て、前の登録が作った項目（前の世代を識別子に持つ項目）だけを消してから作る
    （`security` の `-U` は `-G` の値も更新先を探す条件にするので、識別子の違う前の項目を更新できない）。識別子で絞って消すので
    値は読まない。消し終えたら記録へ `old_item_deleted` を書き、実行し直しは同じ削除を打たない（書く前に止まっても、消し直しは
    見つからずに何もしない）。今の登録が壊れていれば、needs_relogin を書けないので
    `account.json` を途中のディレクトリへ移す（移した先のファイルが、確定自身が取り除いた証拠になる）。壊れた登録は世代が
    分からないので、前の項目を消さない。
    作ろうとした項目が既にあれば、この確定の識別子が付いていれば書き込み済みとして続ける。付いていなければ誰の項目か
    確かめられないので、触れずに確定を捨てて止まる（I19）。"""
    ftarget, mark = account_files.Target(store, name, environ), rec["generation"]
    old = rec["old_generation"]
    if old is not None:
        if old == "":
            _set_aside_broken(store, name)
        _mark_current_relogin(store, name, reg.account_dir(store, name))
        if keychain.valid_mark(old) and not rec.get("old_item_deleted"):
            require_ok(account_files.item_delete(ftarget, mark=old), name)
            rec = {**rec, "old_item_deleted": True}  # 実行し直しが同じ削除を打たない（書く前に止まっても、消し直しは何もしない）
            _write_commit(commit_path(store, name), rec)
    got = account_files.item_write(ftarget, body, create=True, mark=mark)
    if _create_collided(got):
        if final_written(ftarget, rec):
            return rec  # この確定が書いた後に止まった実行し直し
        # 新規の登録は誰の項目か分からない。登録し直しは、識別子の外れたこの名前の項目かもしれないので、利用者が確かめて消す手順を出す
        error = item_exists_failure(name) if old is None else unmarked_failure(ftarget)
        abandon(ftarget, rec, error, final=False, pending=True)
    require_ok(got, name)
    return rec


def _create_collided(got: Union[keychain.Result, str]) -> bool:
    return not isinstance(got, str) and got.kind == "duplicate"


def final_written(target: account_files.Target, rec: Mapping[str, Any]) -> bool:
    """実行し直しで、この確定の書いた本登録の項目が既にあるか（書き込みは済んでいる）。

    本登録の項目に、この確定の識別子が付いているかを見る（値は読まない）。確かめられなければ決定 8 の文で `LoginError`。
    """
    got = account_files.item_marked(target, rec["generation"])
    if account_files.item_missing(got):
        return False
    require_ok(got, target.name)
    return True


def _set_aside_broken(store: Path, name: str) -> None:
    """壊れた今の `account.json` を途中のディレクトリへ移す（移し済みなら何もしない）。"""
    src = reg.account_dir(store, name) / reg.ACCOUNT_FILE
    if src.is_file():
        os.replace(src, reg.pending_dir(store, name) / BROKEN_ACCOUNT_FILE)


def _restore_broken(store: Path, name: str) -> None:
    """確定を捨てるとき、確定が途中のディレクトリへ移した壊れた `account.json` を元の場所へ戻す（修復や調査に使う元の記録を残す）。

    元の場所に別の `account.json` が置かれていれば、そのアカウントの `backups/` へ移す。アカウントのディレクトリが外されて
    いれば（登録が外された）戻さない。"""
    src = reg.pending_dir(store, name) / BROKEN_ACCOUNT_FILE
    final = reg.account_dir(store, name)
    if not src.is_file() or not final.is_dir() or final.is_symlink():
        return
    if not (final / reg.ACCOUNT_FILE).exists():
        os.replace(src, final / reg.ACCOUNT_FILE)
        return
    backups = _backups_dir(final, "壊れた登録の記録")
    _move_aside(src, backups, f"{reg.ACCOUNT_FILE}.broken")


def _backups_dir(final: Path, why: str) -> Path:
    """アカウントの `backups/` を用意して返す。symlink なら `why` を退避できないとして拒む。"""
    backups = final / reg.BACKUPS_DIR
    if backups.is_symlink():
        raise reg.AccountError(f"{backups} が symlink なので{why}を退避できない")
    backups.mkdir(mode=0o700, exist_ok=True)
    return backups


def set_aside_by_commit(store: Path, name: str) -> bool:
    """確定自身が壊れた `account.json` を取り除いたか（途中のディレクトリに移した先のファイルがあるか）。"""
    return (reg.pending_dir(store, name) / BROKEN_ACCOUNT_FILE).is_file()


def delete_own_pending(store: Path, name: str, environ: Mapping[str, str], rec: Mapping[str, Any]) -> None:
    """途中の項目を、中身がこの確定の読んだもの（記録の `pending_digest`）のときだけ消す。無ければ何もしない。

    途中の項目が残っている間は、同じ名前の項目をほかの登録が作れない（I19 の確かめで断られる）ので、読んでから消すまでに
    置き換わらない。読めなければ決定 8 の文で `LoginError`（記録を残し、実行し直しが突き合わせ直す）。"""
    if not reg.child_config_dir(store, name, pending=True).is_dir():
        return  # 途中の config が無ければ項目を指せない（I1）
    target = account_files.Target(store, name, environ, pending=True)
    got = account_files.item_read(target)
    if account_files.item_missing(got):
        return
    require_ok(got, name)
    try:
        body = json.loads(got.value)
    except ValueError:  # noqa: NDF401 外部コマンド: JSON でない項目は、この確定が読んだ項目ではない
        return
    if isinstance(body, dict) and account_files.body_digest(body) == rec["pending_digest"]:
        require_ok(account_files.item_delete(target), name)


def abandon(
    target: account_files.Target, rec: Mapping[str, Any], error: LoginError, final: bool = True, pending: Optional[bool] = None
) -> NoReturn:
    """続けられない確定を捨てて `error` を投げる。`target` は本登録の対象（保存先・名前・環境）。

    途中の項目は `pending` で決める。真なら呼び手がこの処理の中で読んで突き合わせたので消し、偽なら無いか突き合わせられないと分かって
    いるので触れず、None なら中身がこの確定の読んだものと同じときだけ消す（`delete_own_pending`）。`final` で今の登録が無ければ、
    この確定の識別子が付いた本登録の項目だけを消す（値は読まない）。確定が途中のディレクトリへ移した壊れた `account.json` は
    元へ戻す（置き換えが確定しなかったので）。最後に途中のディレクトリ（確定の記録を含む）を消す。
    ほかの登録の項目と今の登録の needs_relogin には触れない。項目を消せなければ、記録を残して決定 8 の文で止まる。"""
    store, name, environ = target.store, target.name, target.environ
    if pending is not False and reg.child_config_dir(store, name, pending=True).is_dir():
        if pending:
            require_ok(account_files.item_delete(target._replace(pending=True)), name)
        else:
            delete_own_pending(store, name, environ, rec)
    if final and not (reg.account_dir(store, name) / reg.ACCOUNT_FILE).is_file():
        require_ok(account_files.item_delete(target._replace(pending=False), mark=rec["generation"]), name)
    _restore_broken(store, name)
    reg.discard(reg.pending_dir(store, name))
    raise error


def finish_commit(store: Path, name: str, rec: Mapping[str, Any], settle: Settle) -> bool:
    """確定の後始末。前の世代の記録を片付けて（`settle`）から、途中のディレクトリ（確定の記録を含む）を消す。

    片付けに失敗すれば（`settle` が偽を返す）記録を残して偽を返す。実行し直しが記録から片付け直す。記録を消すのは最後なので、
    間で止まっても実行し直しが記録から後始末を続ける。どちらも実行し直しても結果が変わらない。

    片付けが済んだら、ディレクトリを消す前に記録へ `SETTLED` を書く。ディレクトリを消せずに残ったとき、ほかの名前の登録の掃除は
    このキーが真の記録だけを消す（世代が同じだけでは片付けの成否が分からない）。"""
    if settle is not None and settle(rec["old_generation"], rec["generation"]) is False:
        return False
    try:
        _write_commit(commit_path(store, name), {**rec, SETTLED: True})
        reg.discard(reg.pending_dir(store, name))
    except OSError:  # noqa: S110 ファイル: 登録は済んだ。残った途中のディレクトリは実行し直しか掃除が消す
        pass
    return True
