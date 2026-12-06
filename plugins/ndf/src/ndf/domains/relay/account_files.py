"""登録済みアカウントの認証ファイルと保留の更新の読み書き（`account_dir` の部品。#3604 #3864）。

- `pin_dir` で設定ディレクトリを記述子に固定し、以後はその記述子からの相対で開く・置き換える・消す（名前を辿らない）
- 開いたファイルは `fstat` で通常のファイル・リンク数 1・`check_local` が確かめた `(st_dev, st_ino)` と確かめてから読む
- 認証ファイルを書くのは `replace_auth` だけ。値は返り・例外の文に入れない（I5）

詳細設計の関数の表は `account_dir.py` に置くが、ファイルの行数の上限（1,000 行）のため分けた。`account_dir` が同じ名前で引く。
"""

from __future__ import annotations

import enum
import hashlib
import json
import os
import secrets
import stat
import sys
import time
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any, Iterator, NamedTuple, Optional, Protocol, Union

from ndf.adapters import claude_usage
from ndf.contracts import limits
from ndf.domains.relay import account_registry as reg
from ndf.domains.relay import signals
from ndf.values import EXPIRES_AT, SHA256_HEX, filled

NOT_LOCAL = "not_account_local"
REFRESH_LOCK = ".oauth_refresh.lock"  # claude 本体と同じ更新の排他（ディレクトリ）
FETCH_LOCKS = ".fetch-locks"  # 取得の排他の錠の保存先（登録簿の下。アカウントのディレクトリの外）


def refresh_post_max() -> float:
    """トークンの更新の POST 1 回の最長の秒（更新の側と、更新の排他・取得の排他を待つ側が同じ値を使う）。

    POST は、接続までと送り始めてから応答までを別に `relay.oauth-refresh` で縛るので 2 つ分（#5215 の決定 6 の段階 5）。
    一覧・最初のセグメントの取得もラッパーの見回りも同じ（接続が遅くても、送った後に応答を読む時間を残す）。
    """
    return limits.seconds("relay.oauth-refresh") * 2


def refresh_hold() -> float:
    """NDF の更新が更新の排他とマーカーの錠を持つ最長（POST の最長と、保存の前の登録の排他の待ち）。

    マーカーの錠は登録の排他の中で取るので、`prepare` がマーカーを見つけるのは取った後である。保存は登録の排他の中で行うので、
    `prepare` が保存の途中のマーカーを見るのは、登録の排他を待ち切れずに保留へ書く（`_keep`）ときだけである。
    """
    return refresh_post_max() + limits.seconds("claude-accounts.lock")


def _refreshing_path(store: Path, name: str) -> Path:
    """マーカーの錠（`<登録簿>/.fetch-locks/refresh/<名前>.lock`）。名前は `.` を含みうるので、取得の排他の錠と別の保存先に置く。"""
    return Path(store) / FETCH_LOCKS / "refresh" / f"{name}.lock"


@contextmanager
def ndf_refreshing(store: Path, name: str) -> Iterator[bool]:
    """NDF の更新が更新の排他（`.oauth_refresh.lock`）を持つ間、マーカーの錠（`flock`）を持つ。取れたかを流す。

    更新の排他より先に取り、後に放す（`ExitStack` の逆順）。取るのも確かめるのも登録の排他の中なので取り合わない。
    マーカーは、送る前の準備（認証ファイルの読み直し・接続）から POST・保存（保留の書き込みを含む）の終わりまで持つ。POST を
    送らずに終わる更新でも、その準備の間は持つ。オーナーが死ねば OS が解く。
    """
    path = _refreshing_path(store, name)
    os.makedirs(path.parent, mode=0o700, exist_ok=True)
    with signals.held(path, 0) as got:
        yield got


def _held_by_other(path: Path) -> bool:
    """錠のファイル `path` の `flock` をほかが今持っているか。ファイルが無ければ偽（作らない）。"""
    if not path.exists():
        return False
    with signals.held(path, 0) as got:
        return not got


class RefreshWait(enum.Enum):
    """`prepare` が更新の排他（`.oauth_refresh.lock`）を見てどうするか。"""

    GO = "go"  # 排他が無いか、オーナーがいないか、待つ上限を過ぎた。認証ファイルを読んで続ける
    WAIT = "wait"  # 更新の途中でありうる。登録の排他を放して 0.1 秒後に確かめ直す
    GIVE_UP = "give_up"  # NDF の更新が上限を過ぎても終わらない。認証ファイルを読まずに、この候補を見送る


def refresh_wait(config_dir: Path, store: Path, name: str, found: Optional[float], fetch_held: bool = False) -> RefreshWait:
    """`prepare` が起動を待つか。登録の排他の中で呼ぶ（使用の届けを読む）。

    `found` は更新の排他を最初に見つけた単調時計の時刻（None は見つけた初回）。オーナーで次のように分ける。
    - NDF の更新がマーカーの錠（`ndf_refreshing`）を持つ: 送る前の準備・POST・保存の途中なので待つ。上限はマーカーを持つ期間の最長
      （`refresh_hold`）で、過ぎたら `GIVE_UP`。保留へ書く途中か、オーナーのプロセスが止められている。認証ファイルに
      触れずにこの候補を見送り、呼び手が次の候補を確かめる
    - NDF の取得の排他（`flock`）が持たれているか、生きている使用の届けがある: マーカーを持たない更新（マーカーを足す前のバージョンのラッパーと、
      そのアカウントで動く claude）でありうる。GET だけの取得と見分けられないので、更新の途中とみなして、見つけてから
      `refresh_hold` まで待ち、過ぎれば残骸として続ける（マーカーを足す前のバージョンの確定仕様と同じ扱い）
    - どれも無い: オーナーのいない残骸として、見つけた初回から待たずに続ける

    `fetch_held` は呼び手自身がその名前の取得の排他を持つこと（`account add`）。自分の持つ排他は更新の証拠にしない。
    """
    if not os.path.lexists(Path(config_dir) / REFRESH_LOCK):
        return RefreshWait.GO
    waited = 0.0 if found is None else time.monotonic() - found
    if _held_by_other(_refreshing_path(store, name)):
        return RefreshWait.WAIT if waited < refresh_hold() else RefreshWait.GIVE_UP
    if waited >= refresh_hold():
        return RefreshWait.GO
    fetching = not fetch_held and _held_by_other(Path(store) / FETCH_LOCKS / f"{name}.lock")
    return RefreshWait.WAIT if fetching or reg.any_live_lease(store, name) else RefreshWait.GO


# 認証の値を持つ一時ファイル。`.credentials.json` の前方一致なのでアカウント固有（symlink を張らない）
_AUTH_TMP = reg.CRED_FILE + ".ndf-{what}.{tok}.tmp"


class Fixed(Protocol):
    """`account_dir.Local` の形（確かめた実体）。"""

    account: Path
    ids: dict[str, Optional[tuple[int, int]]]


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


def _load(fd: int) -> Any:
    with os.fdopen(fd, "rb") as f:
        try:
            return json.loads(f.read().decode("utf-8"))
        except (OSError, ValueError):  # noqa: NDF401 ファイル: 壊れた中身は呼び手が理由にする
            return None


def read_auth(local: Fixed) -> Union[tuple[dict[str, Any], os.stat_result], str]:
    """認証ファイルを読む唯一の手順。(中身, 読んだ記述子の fstat) か理由の符号（`not_account_local`・`no_credentials`）。"""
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


def replace_auth(local: Fixed, seen: os.stat_result, oauth: dict[str, Any], body: dict[str, Any]) -> bool:
    """`body` の `claudeAiOauth` だけを `oauth` に替えて置き換える。認証ファイルが `seen` のままのときだけ書いて真。

    呼ぶ側が登録の排他を持つ。比べて違えば（読んだ後に誰かが書いた）書かずに偽。書けないときも偽。"""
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
    """claude と同じ更新の排他を待たずに取る。取れなければ偽を流し、残った排他を横取りしない。

    設定ディレクトリを `O_NOFOLLOW` で記述子に固定し、作るのも放すのもその記述子の下で行う（`_lock_in`。途中でパスが差し替わっても、
    差し替え先の排他を外さない）。"""
    try:
        d = os.open(config_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        yield False  # 開けないディレクトリの排他は取れないとして流す
        return
    try:
        with _lock_in(d, 0) as why:
            yield why is None
    finally:
        os.close(d)


def apply_pending(generation: str, local: Fixed) -> str:
    """保留の更新を当てる。呼ぶ側が登録の排他を持つ。結果は次のどれか。

    `written`（書いた）・`none`（無い・検証して不一致と確かめたので捨てた）・`kept`（更新の排他が持たれているなど、今は当てられずに
    残した。待てば当てうる）・`stuck`（保留か認証ファイルの中身を確かめられずに残した。待っても当てられない）。`kept` と `stuck` の
    呼び手は今の認証ファイルを使わない。確かめられない保留を消すと新しいトークンを失いうる（C4）。今の認証ファイルで続けると古い
    リフレッシュトークンで更新して拒否され、ログインの切れを誤って記録しうる・次の更新の保留で上書きしうるからである。
    残った保留は登録し直しで `backups/` へ移る（`account_register`）ので、`stuck` は登録し直せば取得が止まらない（`account add` が通す）。
    """
    if local.ids.get(reg.PENDING_FILE) is None:
        return "none"
    d = pin_dir(local)
    if isinstance(d, str):
        return "kept"
    try:
        with _lock_in(d, 0) as why:
            if why is not None:
                return "kept"
            got = _apply(d, generation, local)
    finally:
        os.close(d)
    # 確かめた後にディレクトリが差し替わっていれば、古い記述子の下の読めなさを根拠にしない（今は当てない）
    return "kept" if got == "stuck" and not dir_unchanged(local) else got


def dir_unchanged(local: Fixed) -> bool:
    """アカウントのディレクトリのパスが、確かめた時点の実体（`ids["dir"]`）のままか。"""
    try:
        st = os.lstat(local.account)
    except OSError:  # noqa: NDF401 ファイル: 調べられないディレクトリは変わったとみなす
        return False
    return (st.st_dev, st.st_ino) == local.ids.get("dir")


BUSY = "lock_held"  # `held_refresh_lock` が更新の排他を待ち切れなかった


@contextmanager
def held_refresh_lock(local: Fixed, wait: float) -> Iterator[Optional[str]]:
    """確かめた実体の記述子（`pin_dir`）の下で更新の排他（Claude Code と共用）を `wait` 秒まで待って取り、抜けるまで持つ。

    取れて実体が確かめた時点のままなら None を流す（解放も同じ記述子の下で行う）。ほかが持ち続ければ `BUSY`、実体が変わって
    いれば `not_account_local`、作れなければ原因の文（権限・容量など。利用者が直せる）を流す。"""
    d = pin_dir(local)
    if isinstance(d, str):
        yield d
        return
    try:
        with _lock_in(d, wait) as why:
            yield NOT_LOCAL if why is None and not dir_unchanged(local) else why
    finally:
        os.close(d)


@contextmanager
def _lock_in(d: int, wait: float) -> Iterator[Optional[str]]:
    """記述子 `d` の下に更新の排他を作り（ほかが持てば `wait` 秒まで待つ）、抜けるときに同じ記述子の下で放す。作り方と放し方の 1 か所。

    取れれば None、待ち切れなければ `BUSY`、作れなければ原因の文を流す（取れなかったときは放さない）。"""
    why = _take_lock_at(d, wait)
    if why is not None:
        yield why
        return
    try:
        yield None
    finally:
        with suppress(OSError):  # noqa: NDF402 ファイル: 消えた排他はそのまま
            os.rmdir(REFRESH_LOCK, dir_fd=d)


def _take_lock_at(d: int, wait: float) -> Optional[str]:
    deadline = time.monotonic() + wait
    while True:
        try:
            os.mkdir(REFRESH_LOCK, 0o700, dir_fd=d)
            return None
        except FileExistsError:
            if time.monotonic() >= deadline:
                return BUSY
            time.sleep(0.1)
        except OSError as exc:
            return exc.strerror or type(exc).__name__


def _checkable(pending: Any) -> bool:
    """保留の中身で検証と書き戻しができるか。次のすべてを満たすときだけ真。

    世代が登録と同じ形（`GEN_RE`）、`base` が SHA-256 の 16 進 64 文字、新しいアクセストークンが更新の応答を受け取るときと同じ
    形（`claude_usage.sendable_token`）、リフレッシュトークンが空でない文字列、`expiresAt` が正の整数のミリ秒で、浮動小数へ
    直しても有限（浮動小数の最大値以下。期限の比べで溢れない）。
    """
    if not isinstance(pending, dict):
        return False
    gen, base, oauth = pending.get("generation"), pending.get("base"), pending.get("claudeAiOauth")
    if not (isinstance(gen, str) and reg.GEN_RE.fullmatch(gen) and isinstance(base, str) and SHA256_HEX.fullmatch(base)):
        return False
    if not isinstance(oauth, dict):
        return False
    expires = oauth.get(EXPIRES_AT)
    expires_ok = isinstance(expires, int) and not isinstance(expires, bool) and 0 < expires <= sys.float_info.max
    return claude_usage.sendable_token(oauth.get("accessToken")) and filled(oauth.get("refreshToken")) and expires_ok


def _strict_pair(body: Any) -> Optional[str]:
    """認証ファイルのトークンの組の検証用の値。`claudeAiOauth` が無い・トークンのキーが無い・文字列でなければ None（検証できない）。

    明示の空文字は、キーがある値として検証に使う（ログインを終えた認証ファイルはトークンを空文字で持つ）。"""
    oauth = body.get("claudeAiOauth") if isinstance(body, dict) else None
    if not isinstance(oauth, dict):
        return None
    access, refresh = oauth.get("accessToken"), oauth.get("refreshToken")
    if not (isinstance(access, str) and isinstance(refresh, str)):
        return None
    return pair_hash(access, refresh)


def _cred_in_place(d: int, local: Fixed) -> bool:
    """認証ファイルが確かめた時点のままか（無かったなら今も無い、あったなら同じ実体の通常のファイル）。記述子 `d` の下で見る。

    ディレクトリの差し替わりは `apply_pending` が `stuck` のすべての経路で確かめる。"""
    want = local.ids.get(reg.CRED_FILE)
    try:
        st = os.stat(reg.CRED_FILE, dir_fd=d, follow_symlinks=False)
    except FileNotFoundError:
        return want is None
    except OSError:  # noqa: NDF401 ファイル: 調べられない認証ファイルは変わったとみなす（今は当てない）
        return False
    return want is not None and stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and (st.st_dev, st.st_ino) == want


class _Verdict(NamedTuple):
    """保留の判定（`_judge`）。`kind` は `kept`・`stuck`・`apply`（同じ世代でトークンの組が合う）・`discard`（合わない）。"""

    kind: str
    pending: Any = None
    pst: Optional[os.stat_result] = None
    body: Any = None
    st: Optional[os.stat_result] = None


def _judge(d: int, generation: str, local: Fixed) -> _Verdict:
    """保留を当てられるかを読むだけで決める（書き戻しの `_apply` と、登録し直しの確かめ直しの `applicable_pending` が共有する）。"""
    opened = _open_fixed(d, reg.PENDING_FILE, local.ids.get(reg.PENDING_FILE))
    if opened is None:
        return _Verdict("kept")
    pending, pst = _load(opened[0]), opened[1]
    if not _checkable(pending):
        return _Verdict("stuck")  # 確かめられない保留は消さず、今の認証ファイルも使わない（登録し直しで backups/ へ移る）
    auth = read_auth(local)
    if isinstance(auth, str):
        # 確かめた後に実体が変わったなら今は当てない（kept）。確かめた実体のまま読めない（無いまま・開けない・中身が読めない）なら
        # 待っても当てられない（stuck。登録し直しで保留は backups/ へ移る）
        return _Verdict("stuck" if auth != NOT_LOCAL or _cred_in_place(d, local) else "kept")
    body, st = auth
    pair = _strict_pair(body)
    if pair is None:
        return _Verdict(
            "stuck"
        )  # 認証ファイルのトークンの組を読めなければ検証できない。保留に有効なトークンがありうるので今の認証ファイルも使わない
    applies = pending["generation"] == generation and pending["base"] == pair
    return _Verdict("apply" if applies else "discard", pending, pst, body, st)


def _apply(d: int, generation: str, local: Fixed) -> str:
    v = _judge(d, generation, local)
    if v.kind in ("kept", "stuck"):
        return v.kind
    if v.kind == "apply":
        if not replace_auth(local, v.st, v.pending["claudeAiOauth"], v.body):
            return "kept"
        out = "written"
    else:
        out = "none"  # 再登録・利用者のログイン・claude の更新が後なので捨てる
    with suppress(OSError):  # noqa: NDF402 ファイル: 消えた保留はそのまま
        now = os.stat(reg.PENDING_FILE, dir_fd=d, follow_symlinks=False)
        if (now.st_dev, now.st_ino) == (v.pst.st_dev, v.pst.st_ino):
            os.unlink(reg.PENDING_FILE, dir_fd=d)
    return out


def applicable_pending(generation: str, local: Fixed) -> Optional[dict[str, Any]]:
    """保留が今の認証ファイルへ当てられる（同じ世代でトークンの組が合う）なら、保留の `claudeAiOauth`。当てられなければ None。
    読むだけで、書き戻しも削除もしない（更新できるかは呼び手が今の時刻で確かめる）。

    呼ぶ側が更新の排他を持つときに使う（`apply_pending` は自分で排他を取るので、排他の中では呼べない）。"""
    if local.ids.get(reg.PENDING_FILE) is None:
        return None
    d = pin_dir(local)
    if isinstance(d, str):
        return None
    try:
        v = _judge(d, generation, local)
    finally:
        os.close(d)
    return dict(v.pending["claudeAiOauth"]) if v.kind == "apply" else None
