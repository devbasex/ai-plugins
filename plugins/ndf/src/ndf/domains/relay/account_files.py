"""登録済みアカウントの資格情報と保留の更新の読み書き（`account_dir` の部品。#3604 #3864 #5138）。

資格情報の保存先は OS で選ぶ（`keeps_in_keychain`）。Linux は設定ディレクトリの認証ファイル、macOS は claude と同じ
Keychain の項目だけを読み書きし、認証ファイルは読まない（#5138 の決定 4・5）。項目に触れる前に、対象がアカウント専用の
ディレクトリで共有の設定と別であることを `check_target` で確かめる（I1）。保留の更新は OS によらずファイルに置く。

- `pin_dir` で設定ディレクトリを記述子に固定し、以後はその記述子からの相対で開く・置き換える・消す（名前を辿らない）
- 開いたファイルは `fstat` で通常のファイル・リンク数 1・`check_local` が確かめた `(st_dev, st_ino)` と確かめてから読む
- 認証ファイルを書くのは `replace_auth` だけ。値は返り・例外の文に入れない（I5）

詳細設計の関数の表は `account_dir.py` に置くが、ファイルの行数の上限（1,000 行）のため分けた。`account_dir` が同じ名前で引く。
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import stat
import sys
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any, Iterator, Mapping, NamedTuple, Optional, Protocol, Union

from ndf.adapters import keychain
from ndf.contracts import limits
from ndf.domains.relay import account_registry as reg

NOT_LOCAL = "not_account_local"
KEYCHAIN_UNAVAILABLE = "keychain_unavailable"
QUIET_LIMIT = "relay.keychain"  # 利用者の操作なしに打つ経路（起動の前の確かめ・使用率の取得）の待ちの上限
PROMPT_LIMIT = "relay.keychain-prompt"  # 利用者がその場で操作する経路（登録・削除）の待ちの上限
# `read_auth` の返りの 2 つ目。Linux は読んだ認証ファイルの fstat、macOS は組の `pair_hash`。呼び手は中身を見ない
Seen = Union[os.stat_result, str]
REFRESH_LOCK = ".oauth_refresh.lock"  # claude 本体と同じ更新の排他（ディレクトリ）
# 認証の値を持つ一時ファイル。`.credentials.json` の前方一致なのでアカウント固有（symlink を張らない）
_AUTH_TMP = reg.CRED_FILE + ".ndf-{what}.{tok}.tmp"


class Fixed(Protocol):
    """`account_dir.Local` の形（確かめた実体）。"""

    account: Path
    ids: dict[str, Optional[tuple[int, int]]]


class Target(NamedTuple):
    """資格情報の保存先の対象。項目の名前を求める元の文字列（`config_dir`）と、確かめに使う値をまとめる。"""

    store: Path
    name: str
    environ: Mapping[str, str]
    pending: bool = False

    @property
    def config_dir(self) -> str:
        return str(reg.child_config_dir(self.store, self.name, self.pending))


def keeps_in_keychain() -> bool:
    """資格情報を Keychain に置く OS か（macOS）。呼び手は OS を直に見ない。"""
    return sys.platform == "darwin"


def _real_dir(path: Path) -> bool:
    """`path` が実在するディレクトリで、symlink でないか。"""
    return path.is_dir() and not path.is_symlink()


def _guard(target: Target) -> Optional[str]:
    """対象が保存先の直下の専用ディレクトリか（登録済みは `<保存先>/<名前>`、登録の途中は `<保存先>/.pending-<名前>/config`）。

    どのパスの要素も実在するディレクトリ（symlink でない）で、実パスが保存先の実パスの下にあれば None、外れれば
    `not_account_local`。登録済みの対象だけは、まだ無いことを許す（登録の初回の確定で、本登録の項目を書いてから設定
    ディレクトリを置くため）。登録の途中の対象は、移された・無い・通常のファイルのどれも拒む。"""
    store = os.path.realpath(target.store)
    config = Path(target.config_dir)
    if target.pending:
        own, parent = _real_dir(config.parent) and _real_dir(config), Path(os.path.realpath(config)).parent.parent
    else:
        own, parent = not os.path.lexists(config) or _real_dir(config), Path(os.path.realpath(config)).parent
    if not own or str(parent) != store:
        return NOT_LOCAL
    return None


def _same_place(a: Union[str, Path], b: Union[str, Path]) -> bool:
    """2 つのパスが同じ場所か。実パスの文字列か、どちらも在れば実体（`st_dev`・`st_ino`）で比べる。

    大文字小文字を区別しないファイルシステム（macOS の APFS の既定）では、表記の違う 2 つのパスの実パスが同じ文字列に
    ならないことがあるので、実体でも比べる。"""
    if os.path.realpath(a) == os.path.realpath(b):
        return True
    try:
        return os.path.samefile(a, b)
    except OSError:  # noqa: NDF401 ファイル: どちらかが無ければ実体では同じと言えない（実パスの文字列の比較だけで決める）
        return False


def _metered_storages(store: Path, environ: Mapping[str, str]) -> list[str]:
    """従量の接続の子へ渡しうる `CLAUDE_SECURESTORAGE_CONFIG_DIR` のすべて。検証は子の起動と同じ（`reg.choose_metered`）。

    このプロセスの環境変数 `NDF_SUPERVISE_CLAUDE_FALLBACK` の設定と、保存した設定（`metered.json`）の両方を見る。環境変数は
    このプロセスの起動先だけを決め、環境変数を持たない別のプロセスは保存した設定で従量の接続の子を起動するため。
    使えない設定では従量の接続の子を起動しないので入れない。保存した設定は 1 回だけ読み、環境変数の設定は定義されている
    ときだけ検証する。"""
    decls = [reg.choose_metered(store, {})]  # 環境変数を渡さないと保存した設定を選ぶ
    if reg.declared_env(environ) is not None:
        decls.append(reg.choose_metered(store, environ))
    out = []
    for decl in decls:
        if decl is not None and not isinstance(decl, str) and "CLAUDE_SECURESTORAGE_CONFIG_DIR" in decl[0]:
            out.append(decl[0]["CLAUDE_SECURESTORAGE_CONFIG_DIR"])
    return out


def _shared_services(store: Path, environ: Mapping[str, str]) -> set[str]:
    """共有の側の子（アカウントを指定しない子・従量の接続の子・API キーの子）が使う項目のサービス名の集合。

    登録済みアカウントの子の中では `CLAUDE_CONFIG_DIR` がアカウント自身を指すので、共有の側の値を `NDF_SHARED_*` から復元する。"""
    dirs: list[str] = [str(reg.shared_config_dir(environ))]
    if "NDF_SHARED_CONFIG_DIR" not in environ and "CLAUDE_CONFIG_DIR" in environ:
        dirs.append(environ["CLAUDE_CONFIG_DIR"])  # claude は文字列のままハッシュにする（末尾の `/` を畳まない）
    for key in ("NDF_SHARED_SECURESTORAGE_CONFIG_DIR", "CLAUDE_SECURESTORAGE_CONFIG_DIR"):
        if key in environ:
            dirs.append(environ[key])  # 子の中では共有の側の値を `NDF_SHARED_*` が持つ
            break
    dirs.extend(_metered_storages(store, environ))
    return {keychain.service_name(None), *(keychain.service_name(d) for d in dirs)}


def check_target(target: Target) -> Optional[str]:
    """対象がアカウント専用のディレクトリで、共有の設定と別か（I1）。外れれば `not_account_local`、通れば None。

    共有の設定ディレクトリとは実パスと実体の番号で、共有の側の項目とはサービス名で比べ、どれかが一致すれば拒む。項目に触れない。"""
    refused = _guard(target)
    if refused:
        return refused
    if _same_place(target.config_dir, reg.shared_config_dir(target.environ)):
        return NOT_LOCAL
    if keychain.service_name(target.config_dir) in _shared_services(target.store, target.environ):
        return NOT_LOCAL
    return None


def item_missing(got: Union[keychain.Result, str]) -> bool:
    """`security` の結果が「項目が無い」か。"""
    return not isinstance(got, str) and got.kind == "not_found"


def prompt_seconds() -> float:
    """利用者がその場で操作する経路の待ちの秒数（失敗の文へ出す）。"""
    return limits.seconds(PROMPT_LIMIT)


def item_read(target: Target) -> Union[keychain.Result, str]:
    """登録用。対象の項目を読む。拒めば `security` を打たずに `not_account_local`。"""
    return check_target(target) or keychain.read(target.config_dir, target.environ, limits.seconds(PROMPT_LIMIT))


def item_write(target: Target, body: dict[str, Any], create: bool = False, mark: Optional[str] = None) -> Union[keychain.Result, str]:
    """登録用。対象の項目へ `body` を書く。拒めば `security` を打たずに `not_account_local`。

    `create` なら項目が無いときだけ作り、既にあれば書かずに `duplicate`（I19。確かめから作成までの間に作られた項目を上書きしない）。
    `mark` は項目へ付ける識別子（書いた確定が自分の項目だけを `item_marked`・`item_delete` で指す）。"""
    refused = check_target(target)
    if refused:
        return refused
    return keychain.write(target.config_dir, target.environ, _dumps(body), limits.seconds(PROMPT_LIMIT), create=create, mark=mark)


def item_delete(target: Target, mark: Optional[str] = None) -> Union[keychain.Result, str]:
    """登録用。対象の項目（アカウント名とサービス名の組）を消す。項目が無いのは `ok`。拒めば `not_account_local`。

    `mark` を渡すと、サービス名とその識別子で検索して見つけた項目だけを消す（識別子の違う項目には触れない）。"""
    return check_target(target) or keychain.delete(target.config_dir, target.environ, limits.seconds(PROMPT_LIMIT), mark=mark)


def item_marked(target: Target, mark: str) -> Union[keychain.Result, str]:
    """登録用。対象の項目に `mark` の識別子が付いているか（値は読まない）。付いていれば `ok`、無ければ `not_found`。"""
    return check_target(target) or keychain.exists(target.config_dir, target.environ, limits.seconds(PROMPT_LIMIT), mark=mark)


def item_present(target: Target, spent: float = 0.0) -> Union[keychain.Result, str]:
    """登録用。対象の主キーの項目があるかを引く（値は読まない）。あれば `ok`、無ければ `not_found`。拒めば `not_account_local`。

    `spent` は同じ操作の中で前の `security` の起動が使った秒数で、待つ上限（`PROMPT_LIMIT`）から引く（操作全体で 1 回分の上限を
    共有する）。残りが無ければ起動せずに `timeout`。"""
    return check_target(target) or keychain.present(target.config_dir, target.environ, limits.seconds(PROMPT_LIMIT) - spent)


def item_deleted(got: Union[keychain.Result, str]) -> bool:
    """`item_delete` の結果が、項目を見つけて消したか。"""
    return not isinstance(got, str) and keychain.deleted(got)


def item_key(target: Target) -> dict[str, str]:
    """対象の項目のアカウント名とサービス名（確定の記録に残し、再開で同じ項目を指しているかを比べる）。"""
    return {"account": keychain.account_name(target.environ), "service": keychain.service_name(target.config_dir)}


def item_absent(target: Target) -> Union[keychain.Result, str]:
    """新しく項目を作る前の確かめ（決定 9。I19）。同じサービス名の項目が無ければ `ok`、あれば `refused`、見られなければその結果。

    呼び手が登録の排他を持つ。値は読まない。"""
    refused = check_target(target)
    if refused:
        return refused
    got = keychain.exists(target.config_dir, target.environ, limits.seconds(PROMPT_LIMIT))
    if got.kind == "not_found":
        return keychain.Result("ok", code=got.code, seconds=got.seconds)
    return "refused" if got.kind == "ok" else got


MARK_HEX = 32  # 登録の確定が項目へ付ける識別子（確定の世代）の長さ（16 進の文字数）


def new_mark() -> str:
    """登録の確定の世代。本登録の項目の識別子にも使う（長さは `MARK_HEX`）。"""
    return secrets.token_hex(MARK_HEX // 2)


def fits(target: Target, body: dict[str, Any]) -> bool:
    """登録の確定が `body` を書く 1 行（識別子つきの「無いときだけ作る」）が上限に収まれば真。`security` を打たない
    （登録が確定を始める前に確かめる）。"""
    return keychain.line_fits(target.config_dir, target.environ, _dumps(body), create=True, mark="0" * MARK_HEX)


def body_digest(body: dict[str, Any]) -> str:
    """項目の中身の SHA-256（値は持たない）。claude が作る途中の項目は識別子を付けられないので、確定が読んだ項目かを中身で見分ける。"""
    return hashlib.sha256(_dumps(body).encode("utf-8")).hexdigest()


def _dumps(body: dict[str, Any]) -> str:
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"))


def _read_item(target: Target) -> Union[tuple[dict[str, Any], str], str]:
    """macOS の `read_auth`。本登録の項目だけを読み、(中身, 組の `pair_hash`) か理由の符号を返す。

    登録の途中の対象は、項目に触れずに `not_account_local`（途中の項目を扱うのは登録用の `item_*` だけ）。"""
    if target.pending:
        return NOT_LOCAL
    refused = check_target(target)
    if refused:
        return refused
    got = keychain.read(target.config_dir, target.environ, limits.seconds(QUIET_LIMIT))
    if got.kind == "not_found":
        return "no_credentials"
    if got.kind != "ok":
        return KEYCHAIN_UNAVAILABLE
    try:
        body = json.loads(got.value)
    except ValueError:  # noqa: NDF401 ファイル: 壊れた項目は資格情報が無いとして呼び手が理由にする
        return "no_credentials"
    return (body, _pair_of(body)) if isinstance(body, dict) else "no_credentials"


def _replace_item(target: Target, seen: Seen, oauth: dict[str, Any]) -> bool:
    """macOS の `replace_auth`。書く直前に読み直し、組が `seen` のままのときだけ `claudeAiOauth` を替えて書く。"""
    now = _read_item(target)
    if isinstance(now, str) or now[1] != seen:
        return False
    got = keychain.write(target.config_dir, target.environ, _dumps({**now[0], "claudeAiOauth": oauth}), limits.seconds(QUIET_LIMIT))
    return got.kind == "ok"


def pin_dir(local: Fixed) -> Union[int, str]:
    """設定ディレクトリを `O_NOFOLLOW` で開き、確かめた実体と同じならその記述子を、違えば `not_account_local` を返す。"""
    try:
        d = os.open(local.account, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return NOT_LOCAL
    st = os.fstat(d)
    if (st.st_dev, st.st_ino) != local.ids.get("dir"):
        os.close(d)
        return NOT_LOCAL
    return d


def _open_fixed(d: int, name: str, want: Optional[tuple[int, int]]) -> Optional[tuple[int, os.stat_result]]:
    """記述子 `d` の下の `name` を開き、通常のファイル・リンク数 1・`want` と同じ実体なら (記述子, fstat)、違えば None。"""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=d)
    except OSError:  # noqa: NDF401 ファイル: 無い・symlink・開けないファイルは確かめた実体でない（呼び手が理由にする）
        return None
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or (st.st_dev, st.st_ino) != want:
        os.close(fd)
        return None
    return fd, st


def _read_fd(fd: int) -> Optional[bytes]:
    """記述子 `fd` の中身を読んで閉じる。読めなければ（一時的な I/O の失敗）None。"""
    with os.fdopen(fd, "rb") as f:
        try:
            return f.read()
        except OSError:  # noqa: NDF401 ファイル: 読めないことは呼び手が理由にする（壊れた中身とは分ける）
            return None


def _parse(raw: Optional[bytes]) -> Any:
    """JSON として読んだ値。読めなかった・壊れていれば None。"""
    if raw is None:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except ValueError:  # noqa: NDF401 ファイル: 壊れた中身は呼び手が理由にする
        return None


def _load(fd: int) -> Any:
    return _parse(_read_fd(fd))


def read_auth(local: Fixed, target: Target) -> Union[tuple[dict[str, Any], Seen], str]:
    """資格情報を読む唯一の手順。(中身, `Seen`) か理由の符号（`not_account_local`・`no_credentials`・`keychain_unavailable`）。

    Linux は `local` の認証ファイルを、macOS は `target` の項目を読む。"""
    if keeps_in_keychain():
        return _read_item(target)
    d = pin_dir(local)
    if isinstance(d, str):
        return d
    try:
        got = _open_fixed(d, reg.CRED_FILE, local.ids.get(reg.CRED_FILE))
        if got is None:
            return NOT_LOCAL
        body = _load(got[0])
    finally:
        os.close(d)
    return (body, got[1]) if isinstance(body, dict) else "no_credentials"


def _put(d: int, what: str, data: dict[str, Any]) -> str:
    """記述子 `d` の下に一時ファイル（0600。`O_EXCL | O_NOFOLLOW`）を作って書き、同期する。一時の名前を返す。"""
    tmp = _AUTH_TMP.format(what=what, tok=secrets.token_hex(8))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
    except OSError:
        with suppress(OSError):  # noqa: NDF402 ファイル: 書けなかった一時ファイルの後始末。元の失敗を上げる
            os.unlink(tmp, dir_fd=d)
        raise
    return tmp


def _commit(d: int, tmp: str, name: str, seen: Optional[os.stat_result] = None) -> bool:
    """一時ファイル `tmp` を `name` へ置き換えて同期し、真。`seen` を渡せば `name` がそのままのときだけ置き換え、違えば偽。

    置き換えなかった・置き換えられなかったときは `tmp`（認証の値を持つ）を消す。失敗は消した後に上げる。"""
    try:
        if seen is not None and _sig(os.stat(name, dir_fd=d, follow_symlinks=False)) != _sig(seen):
            os.unlink(tmp, dir_fd=d)
            return False
        os.replace(tmp, name, src_dir_fd=d, dst_dir_fd=d)
    except OSError:
        with suppress(OSError):  # noqa: NDF402 ファイル: 置き換えられなかった一時ファイルの後始末。元の失敗を上げる
            os.unlink(tmp, dir_fd=d)
        raise
    os.fsync(d)
    return True


def _sig(st: os.stat_result) -> tuple[int, int, int, int]:
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)


def replace_auth(local: Fixed, target: Target, seen: Seen, oauth: dict[str, Any], body: dict[str, Any]) -> bool:
    """`body` の `claudeAiOauth` だけを `oauth` に替えて置き換える。資格情報が `seen` のままのときだけ書いて真。

    呼ぶ側が登録の排他を持つ。比べて違えば（読んだ後に誰かが書いた）書かずに偽。書けないときも偽。
    macOS は書く直前に項目を読み直し、読み直した中身の `claudeAiOauth` だけを替える（`body` は使わない）。"""
    if keeps_in_keychain():
        return _replace_item(target, seen, oauth)
    if not isinstance(seen, os.stat_result):
        return False
    d = pin_dir(local)
    if isinstance(d, str):
        return False
    try:
        return _commit(d, _put(d, "auth", {**body, "claudeAiOauth": oauth}), reg.CRED_FILE, seen)
    except OSError:  # noqa: NDF401 ファイル: 書けなければ書いた側の内容を残す（呼び手は偽で続ける）
        return False
    finally:
        os.close(d)


def pair_hash(access: str, refresh: str) -> str:
    """アクセストークンとリフレッシュトークンの組の SHA-256（保留の更新の `base`。値を残さない）。"""
    return hashlib.sha256(f"{access}\0{refresh}".encode()).hexdigest()


def _pair_of(body: Any) -> str:
    oauth = body.get("claudeAiOauth") if isinstance(body, dict) else None
    if not isinstance(oauth, dict):
        return ""
    return pair_hash(str(oauth.get("accessToken") or ""), str(oauth.get("refreshToken") or ""))  # noqa: NDF501 ファイル: 欠けたトークンは空の組として比べる


def write_pending(local: Fixed, generation: str, base: tuple[str, str], oauth: dict[str, Any]) -> bool:
    """認証ファイルへ当てられなかった更新の成功の応答を `.ndf-oauth-pending.json` に書いて同期し、書けたら真。

    固定に外れた（設定ディレクトリが `local` の実体でない）・書けない（容量・I/O）ときは偽。"""
    d = pin_dir(local)
    if isinstance(d, str):
        return False
    try:
        tmp = _put(d, "pending", {"generation": generation, "base": pair_hash(*base), "claudeAiOauth": oauth})
        return _commit(d, tmp, reg.PENDING_FILE)
    except OSError:  # noqa: NDF401 ファイル: 書けなかった保留は呼び手が `unsaved` として知らせる
        return False
    finally:
        os.close(d)


@contextmanager
def refresh_lock(config_dir: Path) -> Iterator[bool]:
    """claude と同じ更新の排他を待たずに取る。取れなければ偽を流し、残った排他を横取りしない。"""
    lock = Path(config_dir) / REFRESH_LOCK
    try:
        os.mkdir(lock, 0o700)
    except OSError:
        yield False  # 持たれている（か作れない）排他は取れないとして流す
        return
    try:
        yield True
    finally:
        with suppress(OSError):  # noqa: NDF402 ファイル: 消えた排他はそのまま
            os.rmdir(lock)


def apply_pending(generation: str, local: Fixed, target: Target) -> str:
    """保留の更新を当てる。`written`（書いた）・`none`（無い・捨てた）・`kept`（残した）のどれか。呼ぶ側が登録の排他を持つ。"""
    if local.ids.get(reg.PENDING_FILE) is None:
        return "none"
    with refresh_lock(local.account) as got:
        if not got:
            return "kept"
        d = pin_dir(local)
        if isinstance(d, str):
            return "kept"
        try:
            return _apply(d, generation, local, target)
        finally:
            os.close(d)


def _apply(d: int, generation: str, local: Fixed, target: Target) -> str:
    opened = _open_fixed(d, reg.PENDING_FILE, local.ids.get(reg.PENDING_FILE))
    if opened is None:
        return "kept"
    raw, pst = _read_fd(opened[0]), opened[1]
    if raw is None:
        return "kept"  # 一時的に読めない保留は、まだ当てていない新しいトークンを持ちうるので消さない
    pending = _parse(raw)
    pending = pending if isinstance(pending, dict) else {}
    oauth = pending.get("claudeAiOauth")
    out = "none"  # 再登録・利用者のログイン・claude の更新が後なので捨てる
    # 世代の違う・壊れた保留は資格情報を読まずに捨てる（macOS で読めないまま残すと、取得のたびに `security` を打ち直す）
    if pending.get("generation") == generation and isinstance(oauth, dict):
        auth = read_auth(local, target)
        if isinstance(auth, str):
            return "kept"
        body, st = auth
        if pending.get("base") == _pair_of(body):
            if not replace_auth(local, target, st, oauth, body):
                return "kept"
            out = "written"
    with suppress(OSError):  # noqa: NDF402 ファイル: 消えた保留はそのまま
        now = os.stat(reg.PENDING_FILE, dir_fd=d, follow_symlinks=False)
        if (now.st_dev, now.st_ino) == (pst.st_dev, pst.st_ino):
            os.unlink(reg.PENDING_FILE, dir_fd=d)
    return out
