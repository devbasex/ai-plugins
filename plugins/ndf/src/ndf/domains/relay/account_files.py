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

import enum
import hashlib
import hmac
import json
import os
import secrets
import stat
import sys
import time
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any, Iterator, Mapping, NamedTuple, Optional, Protocol, Union

from ndf.adapters import claude_usage, keychain
from ndf.contracts import limits
from ndf.domains.relay import account_registry as reg
from ndf.domains.relay import signals
from ndf.safe_read import StatError, open_regular_stat
from ndf.values import EXPIRES_AT, SHA256_HEX, filled

NOT_LOCAL = "not_account_local"
KEYCHAIN_UNAVAILABLE = "keychain_unavailable"
QUIET_LIMIT = "relay.keychain"  # 利用者の操作なしに打つ経路（起動の前の確かめ・使用率の取得・ロックの確かめ）の待ちの上限
PROMPT_LIMIT = "relay.keychain-prompt"  # 利用者がその場で操作する経路（登録・削除）の待ちの上限
RECHECK_LIMIT = "relay.keychain-recheck"  # macOS の判定を使い回す上限と、既定の Keychain のパスを引き直す間隔（秒）
# `read_auth` の返りの 2 つ目。Linux は読んだ認証ファイルの fstat、macOS は `claudeAiOauth` の `oauth_hash`。呼び手は中身を見ない
Seen = Union[os.stat_result, str]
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
SEAL = "seal"  # macOS の保留の欄。元の組をキーにした中身の HMAC（`pending_seal`）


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


def keychain_locked() -> Optional[Path]:
    """登録用。既定の Keychain がロックされていればそのパス。引けない・ほかの結果・待ちの秒が尽きたときは None（#5331 の決定 3）。

    2 つの `security`（パスを引く・`show-keychain-info`）の待ちは合わせて `QUIET_LIMIT` の秒まで。登録を続けられないと
    分かった後の診断で、利用者の操作を待たないため `PROMPT_LIMIT` は使わない。引き直しの間隔は
    `account_dir.look_up_keychain_path` と同じ設定（`RECHECK_LIMIT`）。"""
    total = limits.seconds(QUIET_LIMIT)
    deadline = time.monotonic() + total
    path = keychain.default_keychain_path(total, limits.seconds(RECHECK_LIMIT))
    if path is None:
        return None
    left = deadline - time.monotonic()
    if left <= 0:
        return None
    return path if keychain.keychain_info(path, left).kind == "locked" else None


def item_read(target: Target) -> Union[keychain.Result, str]:
    """登録用。対象の項目を読む。拒めば `security` を打たずに `not_account_local`。"""
    return check_target(target) or keychain.read(target.config_dir, target.environ, prompt_seconds())


def item_write(target: Target, body: dict[str, Any], create: bool = False, mark: Optional[str] = None) -> Union[keychain.Result, str]:
    """登録用。対象の項目へ `body` を書く。拒めば `security` を打たずに `not_account_local`。

    `create` なら項目が無いときだけ作り、既にあれば書かずに `duplicate`（I19。確かめから作成までの間に作られた項目を上書きしない）。
    `mark` は項目へ付ける識別子（書いた確定が自分の項目だけを `item_marked`・`item_delete` で指す）。"""
    refused = check_target(target)
    if refused:
        return refused
    return keychain.write(target.config_dir, target.environ, _dumps(body), prompt_seconds(), create=create, mark=mark)


def item_delete(target: Target, mark: Optional[str] = None) -> Union[keychain.Result, str]:
    """登録用。対象の項目（アカウント名とサービス名の組）を消す。項目が無いのは `ok`。拒めば `not_account_local`。

    `mark` を渡すと、サービス名とその識別子で検索して見つけた項目だけを消す（識別子の違う項目には触れない）。"""
    return check_target(target) or keychain.delete(target.config_dir, target.environ, prompt_seconds(), mark=mark)


def item_marked(target: Target, mark: str) -> Union[keychain.Result, str]:
    """登録用。対象の項目に `mark` の識別子が付いているか（値は読まない）。付いていれば `ok`、無ければ `not_found`。"""
    return check_target(target) or keychain.exists(target.config_dir, target.environ, prompt_seconds(), mark=mark)


def item_present(target: Target, spent: float = 0.0) -> Union[keychain.Result, str]:
    """登録用。対象の主キーの項目があるかを引く（値は読まない）。あれば `ok`、無ければ `not_found`。拒めば `not_account_local`。

    `spent` は同じ操作の中で前の `security` の起動が使った秒数で、待つ上限（`PROMPT_LIMIT`）から引く（操作全体で 1 回分の上限を
    共有する）。残りが無ければ起動せずに `timeout`。"""
    return check_target(target) or keychain.present(target.config_dir, target.environ, prompt_seconds() - spent)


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
    got = keychain.exists(target.config_dir, target.environ, prompt_seconds())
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
    """macOS の `read_auth`。本登録の項目だけを読み、(中身, `claudeAiOauth` の `oauth_hash`) か理由の符号を返す。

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
    return (body, _oauth_hash_of(body)) if isinstance(body, dict) else "no_credentials"


def _replace_item(target: Target, seen: Seen, oauth: dict[str, Any]) -> bool:
    """macOS の `replace_auth`。書く直前に読み直し、`claudeAiOauth` の全体が `seen` のままのときだけ替えて書く。"""
    now = _read_item(target)
    if isinstance(now, str) or now[1] != seen:
        return False
    got = keychain.write(target.config_dir, target.environ, _dumps({**now[0], "claudeAiOauth": oauth}), limits.seconds(QUIET_LIMIT))
    return got.kind == "ok"


def write_fits(target: Target, body: dict[str, Any], room: str = "") -> bool:
    """中身 `body` を書き込みの 1 行にしたとき、`security` の 1 行の上限に収まるか。Linux は常に真（行の上限が無い）。

    `room` は、後で伸びうる分として `body` に足して測る文字列（`refresh_fits`）。"""
    return not keeps_in_keychain() or keychain.line_fits(target.config_dir, target.environ, _dumps(body) + room)


def refresh_fits(target: Target, body: dict[str, Any]) -> bool:
    """更新の API を呼ぶ前の確かめ。応答で `claudeAiOauth` が今の倍の長さまで伸びても、書き込みの 1 行に収まるか。

    応答の長さは更新するまで分からない。更新した後で書けないと、更新先が旧いリフレッシュトークンを無効にしていれば
    新しい組を項目へ当てられないので、トークン・スコープが伸びる分として今の `claudeAiOauth` と同じ長さを見込む。
    書き込みの 1 行が上限を超えた応答は保留に残る（`apply_pending` の `unwritable`）。"""
    oauth = body.get("claudeAiOauth")
    return write_fits(target, body, _dumps(oauth) if isinstance(oauth, dict) else "")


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


def same_entity(st: os.stat_result, want: Optional[tuple[int, int]]) -> bool:
    """リンク数 1 で `want`（記録した `(st_dev, st_ino)`）と同じ実体か。種類は確かめない（呼び手が確かめる）。"""
    return st.st_nlink == 1 and (st.st_dev, st.st_ino) == want


def _open_fixed(
    d: int, name: str, want: Optional[tuple[int, int]], denied: Optional[str] = None
) -> Union[tuple[int, os.stat_result], str, None]:
    """記述子 `d` の下の `name` を開き、通常のファイル・リンク数 1・`want` と同じ実体なら (記述子, fstat)、違えば None。

    `denied` を渡すと、読む権限が無くて開けない（拡張 ACL の拒否など）ときは None の代わりにその値を返す。"""
    try:
        fd, st = open_regular_stat(name, dir_fd=d)
    except StatError:  # 開いた記述子の状態を取れない失敗は、実体の違いでなく呼び手へ返す（従来どおり）
        raise
    except PermissionError:  # 読む権限の無いファイルは、求められた呼び手だけが実体の違いと分ける
        return denied
    except OSError:  # noqa: NDF401 ファイル: 無い・symlink・通常でない・開けないファイルは確かめた実体でない（呼び手が理由にする）
        return None
    if not same_entity(st, want):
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
        if not isinstance(got, tuple):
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


def oauth_hash(oauth: Any) -> str:
    """`claudeAiOauth` の全体（トークン・期限・スコープなど）の SHA-256。macOS の `Seen` と保留の `before`。値を残さない。

    組だけでなく全体で比べるのは、組が同じまま期限などだけが後から更新されたときに、古い値で上書きしないためである。"""
    if not isinstance(oauth, dict):
        return ""
    return hashlib.sha256(json.dumps(oauth, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


_SEAL_LABEL = b"ndf-relay-pending-seal\0"  # キーを導く前置き。組のハッシュ（`base`）と別の値にする
_SEAL_HEX = 64  # `seal` の長さ（SHA-256 の 16 進）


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


def _sealed(pending: Mapping[str, Any], cur: Mapping[str, Any]) -> bool:
    """macOS で、保留の `seal` が今の組（元の組と同じと確かめた後）で作り直した値と合うか。Linux は確かめずに真。

    16 進の 64 文字でない `seal`（欠けた・型の違う・ASCII でない値）は合わないとして扱う（比べると例外になりうるため）。"""
    if not keeps_in_keychain():
        return True
    got = pending.get(SEAL)
    if not isinstance(got, str) or len(got) != _SEAL_HEX or any(c not in "0123456789abcdef" for c in got):
        return False
    return hmac.compare_digest(got, pending_seal(cur, pending))


def encodable(value: Any) -> bool:
    """`value` の文字列をすべて UTF-8 へ変換できるか（JSON の対になっていないサロゲートは変換できない）。"""
    try:
        json.dumps(value, ensure_ascii=False).encode("utf-8")
    except (UnicodeEncodeError, ValueError, TypeError):  # noqa: NDF401 ファイル: 変換できない中身は呼び手が理由にする
        return False
    return True


def _oauth_of(body: Any) -> dict[str, Any]:
    """`body` の `claudeAiOauth`。辞書でなければ空の辞書。"""
    o = body.get("claudeAiOauth") if isinstance(body, dict) else None
    return o if isinstance(o, dict) else {}


def has_access_token(oauth: Any) -> bool:
    """`oauth` が空でない文字列のアクセストークンを持つ `claudeAiOauth`（辞書）か。"""
    if not isinstance(oauth, dict):
        return False
    token = oauth.get("accessToken")
    return isinstance(token, str) and bool(token)


def _oauth_hash_of(body: Any) -> str:
    return oauth_hash(body.get("claudeAiOauth") if isinstance(body, dict) else None)


def pair_hash(access: str, refresh: str) -> str:
    """アクセストークンとリフレッシュトークンの組の SHA-256（保留の更新の `base`。旧版の保留と同じ形。値を残さない）。"""
    return hashlib.sha256(f"{access}\0{refresh}".encode()).hexdigest()


def _pair_hash_of(oauth: Any) -> str:
    if not isinstance(oauth, dict):
        return ""
    return pair_hash(str(oauth.get("accessToken") or ""), str(oauth.get("refreshToken") or ""))  # noqa: NDF501 ファイル: 欠けたトークンは空の組として比べる


def write_pending(local: Fixed, generation: str, before: dict[str, Any], oauth: dict[str, Any]) -> bool:
    """認証ファイルへ当てられなかった更新の成功の応答を `.ndf-oauth-pending.json` に書いて同期し、書けたら真。

    `before` は更新に使った元の `claudeAiOauth`。`base` にその組の `pair_hash`（旧版の保留と同じ形）、`before` に全体の
    `oauth_hash` を書く。固定に外れた（設定ディレクトリが `local` の実体でない）・書けない（容量・I/O）ときは偽。"""
    d = pin_dir(local)
    if isinstance(d, str):
        return False
    pending = {"generation": generation, "base": _pair_hash_of(before), "before": oauth_hash(before), "claudeAiOauth": oauth}
    if keeps_in_keychain():
        pending[SEAL] = pending_seal(before, pending)
    try:
        if not _pending_safe(d):
            return False  # Keychain の外に平文のトークンを置くので、本人だけが読めるディレクトリでなければ書かない
        return _commit(d, _put(d, "pending", pending), reg.PENDING_FILE)
    except OSError:  # noqa: NDF401 ファイル: 書けなかった保留は呼び手が `unsaved` として知らせる
        return False
    finally:
        os.close(d)


def _pending_safe(fd: int) -> bool:
    """記述子 `fd`（設定ディレクトリか保留のファイル）を、保留の平文のトークンの保存先として信じてよいか。

    macOS では保留が Keychain の外の唯一の平文の保存先なので、`procinfo.owner_only`（オーナー・モード・拡張 ACL・
    所有権を無視するボリューム。掃除の `shuts_out_others` と同じ確かめ）を通ったときだけ真。ディレクトリを締め直す前に
    置かれたファイルを他人が書き換ええたかは、ディレクトリだけでは分からないので、読む保留のファイルにも掛ける。
    Linux は認証ファイルが同じ場所に平文で置かれるので確かめない。"""
    if not keeps_in_keychain():
        return True
    from ndf.domains.relay import procinfo  # noqa: PLC0415 psutil を読むので、macOS で保留を扱うときだけ読み込む

    return procinfo.owner_only(fd)


def pending_safe(local: Fixed) -> bool:
    """`local` の実体の設定ディレクトリに保留を書けるか（`_pending_safe`）。外れていれば偽。

    macOS のトークンの更新は、POST の前にこれを確かめる。更新の API は元のリフレッシュトークンを無効にしうるので、
    応答を Keychain に書けなかったときの保存先が無いと分かっていれば、更新を claude 自身に任せる。"""
    if not keeps_in_keychain():
        return True  # Linux は確かめないので、設定ディレクトリを開き直さない
    d = pin_dir(local)
    if isinstance(d, str):
        return False
    try:
        return _pending_safe(d)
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


def apply_pending(generation: str, local: Fixed, target: Target) -> str:
    """保留の更新を当てる。呼ぶ側が登録の排他を持つ。結果は次のどれか。読んだ資格情報も必要な呼び手は `apply_pending_read` を使う。

    - `written`（書いた）・`none`（無い・検証して不一致と確かめたので捨てた。適用済みか分からない旧版の保留は当てずに残す）
    - `kept`（更新の排他が持たれているなど、今は当てられずに残した。待てば当てうる）
    - `stuck`（保留か資格情報の中身を確かめられずに残した。待っても当てられない）
    - `unwritable`（当てる中身の書き込みの 1 行が `security` の上限を超えた）・`untrusted`（macOS で保存先か中身を確かめられない）

    `kept` と `stuck` の呼び手は今の資格情報を使わない。確かめられない保留を消すと新しいトークンを失いうる（C4）。今の資格情報で
    続けると古いリフレッシュトークンで更新して拒否され、ログインの切れを誤って記録しうる・次の更新の保留で上書きしうるからである。
    残った保留は登録し直しで `backups/` へ移る（`account_register`）ので、`stuck` は登録し直せば取得が止まらない（`account add` が通す）。
    `unwritable`・`untrusted` の呼び手は今の資格情報で続け、同じ元の組で更新の API を呼ばない。"""
    return apply_pending_read(generation, local, target)[0]


class Applied(NamedTuple):
    """`apply_pending_read` の結果。

    `auth` は保留を確かめるために読み、項目を書き換えずに済んだときの資格情報（呼び手が読み直さずに使う）。`written` では
    None で、呼び手は当てた後の資格情報を読み直す。`pending` は `unwritable` のときの保留の新しい `claudeAiOauth`
    （世代と元の組を確かめ済み。項目へ書けなくても、呼び手はそのアクセストークンで使用率を取れる）。"""

    result: str
    auth: Optional[tuple[dict[str, Any], Seen]] = None
    pending: Optional[dict[str, Any]] = None


def apply_pending_read(generation: str, local: Fixed, target: Target) -> Applied:
    """保留の更新を当て、結果と、確かめに読んだ資格情報を返す。呼ぶ側が登録の排他を持つ。

    更新の排他は確かめた実体の記述子の下で取り、放す（`_lock_in`）。保留の判定は `_judge` が行う。資格情報を読むのは世代が
    同じ確かめられる保留があるときだけで、その読みを呼び手が使い回すので、保留の確かめや片付けのためだけに `security` を打たない。
    `unwritable` は、当てる中身の書き込みの 1 行が `security` の上限を超えた保留である。保留を残し、項目の元の組が
    変わらない間、呼び手は同じ元の組で更新の API を呼ばない。行の長さはほかの欄（`mcpOAuth` など）でも変わるので、
    次の確かめでも読んだ中身で測り直し、収まれば当てる。
    `untrusted` は、macOS で保存先（設定ディレクトリと保留のファイル）が本人だけの場所と確かめられない・読む権限が無い
    保留か、中身の文字列を UTF-8 に変換できない保留か、中身の `seal` が合わない保留である。当てず・使用率の取得に
    渡さず・消さずに残し、呼び手は今の資格情報で続ける。保存先で止めたときは資格情報を読まない（`auth` は None）。"""
    if local.ids.get(reg.PENDING_FILE) is None:
        return Applied("none")
    d = pin_dir(local)
    if isinstance(d, str):
        return Applied("kept")
    try:
        with _lock_in(d, 0) as why:
            if why is not None:
                return Applied("kept")
            got = _apply(d, generation, local, target)
    finally:
        os.close(d)
    # 確かめた後にディレクトリが差し替わっていれば、古い記述子の下の読めなさを根拠にしない（今は当てない）
    return Applied("kept") if got.result == "stuck" and not dir_unchanged(local) else got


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
    """資格情報のトークンの組の検証用の値。`claudeAiOauth` が無い・トークンのキーが無い・文字列でなければ None（検証できない）。

    明示の空文字は、キーがある値として検証に使う（ログインを終えた資格情報はトークンを空文字で持つ）。"""
    oauth = body.get("claudeAiOauth") if isinstance(body, dict) else None
    if not isinstance(oauth, dict):
        return None
    access, refresh = oauth.get("accessToken"), oauth.get("refreshToken")
    if not (isinstance(access, str) and isinstance(refresh, str)):
        return None
    return pair_hash(access, refresh)


def _cred_in_place(d: int, local: Fixed) -> bool:
    """認証ファイルが確かめた時点のままか（無かったなら今も無い、あったなら同じ実体の通常のファイル）。記述子 `d` の下で見る。

    ディレクトリの差し替わりは `apply_pending_read` が `stuck` のすべての経路で確かめる。"""
    want = local.ids.get(reg.CRED_FILE)
    try:
        st = os.stat(reg.CRED_FILE, dir_fd=d, follow_symlinks=False)
    except FileNotFoundError:
        return want is None
    except OSError:  # noqa: NDF401 ファイル: 調べられない認証ファイルは変わったとみなす（今は当てない）
        return False
    return want is not None and stat.S_ISREG(st.st_mode) and same_entity(st, want)


def _unread_verdict(d: int, local: Fixed, why: str) -> str:
    """資格情報を読めなかった（`read_auth` の理由の符号 `why`）ときの判定。`stuck`（待っても当てられない）か `kept`（今は当てない）。

    Linux は、確かめた後に実体が変わったなら `kept`、確かめた実体のまま読めない（無いまま・開けない・中身が読めない）なら `stuck`。
    macOS は、項目が無い・壊れている（`no_credentials`）ときだけ `stuck` で、Keychain のロック・拒否・応答なし（`keychain_unavailable`）は
    待てば読めうるので `kept`。"""
    if keeps_in_keychain():
        return "stuck" if why == "no_credentials" else "kept"
    return "stuck" if why != NOT_LOCAL or _cred_in_place(d, local) else "kept"


def _pending_action(pending: dict[str, Any], body: dict[str, Any]) -> str:
    """読んだ資格情報 `body` に対して保留をどう扱うか。`apply`（当てる）・`discard`（不要なので捨てる）・`hold`（当てずに残す）のどれか。

    1. 今の組が保留の元の組（`base`）と違えば捨てる。claude か NDF の後の更新・ログインが新しい組を書いたか、
       保留の新しい組が既に保存されている
    2. 今の組が元の組のままで、保留の新しい組が元の組と違う（トークンが替わった）なら当てる。元の組の期限などが
       後から変わっていても、新しい組が後なので捨てない
    3. 保留の組も元の組と同じ（期限などだけを更新した）なら、今の全体が更新前（`before`）と同じときだけ当てる。
       違えば後から書かれた値を残して捨てる
    4. `before` の無い旧版の保留で組も同じなら、適用済みかを全体では判断できない。今と同じなら捨てる。保留の期限が
       今より前のときは、期限のほかは今と同じなら（巻き戻すだけなので）捨て、ほかの欄（スコープ・リフレッシュトークンの
       期限など）が違えば、期限を巻き戻さず中身も失わないよう、当てずに残す（`hold`）。そうでなければ旧版と同じく当てる"""
    cur = body.get("claudeAiOauth")
    oauth = pending["claudeAiOauth"]
    if pending.get("base") != _pair_hash_of(cur):
        return "discard"
    if _pair_hash_of(oauth) != pending.get("base"):
        return "apply"
    before = pending.get("before")
    if before is not None:
        return "apply" if before == oauth_hash(cur) else "discard"
    if oauth == cur:
        return "discard"
    if not _earlier(oauth, cur):
        return "apply"
    rest = {k: v for k, v in oauth.items() if k != EXPIRES_AT}
    return "discard" if isinstance(cur, dict) and rest == {k: v for k, v in cur.items() if k != EXPIRES_AT} else "hold"


def _earlier(oauth: dict[str, Any], cur: Any) -> bool:
    """`oauth` の期限（`expiresAt`）が `cur` の期限より前か。どちらかが数でなければ偽（比べられない）。"""
    mine, now = oauth.get(EXPIRES_AT), cur.get(EXPIRES_AT) if isinstance(cur, dict) else None
    numbers = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (mine, now))
    return numbers and mine < now


def _open_pending(d: int, local: Fixed) -> Union[tuple[int, os.stat_result], str, None]:
    """保留のファイルを開く。保存先かファイルを信じられなければ `untrusted`、確かめた実体でなければ None。

    macOS では開く前にファイルのオーナーとモードも見る。別のオーナーのファイル（バックアップからの復元など）は開けずに
    終わることがあり、開けないことと実体の違いを分けるためである。オーナーとモードが合っていても、拡張 ACL が読むことを
    拒めば開けないので、確かめた実体で読む権限が無いときも `untrusted` にする。"""
    if not _pending_safe(d):
        return "untrusted"
    want = local.ids.get(reg.PENDING_FILE)
    denied: Optional[str] = None
    if keeps_in_keychain():
        try:
            st = os.stat(reg.PENDING_FILE, dir_fd=d, follow_symlinks=False)
        except OSError:  # noqa: NDF401 ファイル: 無いか見えない保留は確かめた実体でない（呼び手が `kept` にする）
            return None
        if (st.st_dev, st.st_ino) == want:
            if st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) & 0o077:
                return "untrusted"
            denied = "untrusted"
    opened = _open_fixed(d, reg.PENDING_FILE, want, denied)
    if isinstance(opened, tuple) and not _pending_safe(opened[0]):
        os.close(opened[0])
        return "untrusted"
    return opened


class _Verdict(NamedTuple):
    """保留の判定（`_judge`）。`kind` は次のどれか。

    `kept`・`stuck`・`untrusted`（当てずに残す）、`apply`（当てる）、`discard`（捨てる）、`hold`（適用済みか分からない旧版の保留。
    当てずに消さずに残す）。`auth` は判定に読んだ資格情報。"""

    kind: str
    pending: Any = None
    pst: Optional[os.stat_result] = None
    auth: Optional[tuple[dict[str, Any], Seen]] = None


def _judge(d: int, generation: str, local: Fixed, target: Target) -> _Verdict:
    """保留を当てられるかを読むだけで決める（書き戻しの `_apply` と、登録し直しの確かめ直しの `applicable_pending` が共有する）。"""
    opened = _open_pending(d, local)
    if opened == "untrusted":
        return _Verdict("untrusted")  # 中身を読む前に止め、壊れた・世代違いと見ても消さない。資格情報は必要な呼び手が読む
    if not isinstance(opened, tuple):
        return _Verdict("kept")
    raw, pst = _read_fd(opened[0]), opened[1]
    if raw is None:
        return _Verdict("kept")  # 一時的に読めない保留は、まだ当てていない新しいトークンを持ちうるので消さない
    pending = _parse(raw)
    if not encodable(pending):
        # ハッシュと HMAC を計算できない。macOS は確かめられない保留（`untrusted`）、Linux は検証できない保留（`stuck`）として残す
        return _Verdict("untrusted" if keeps_in_keychain() else "stuck")
    if not _checkable(pending):
        return _Verdict("stuck")  # 確かめられない保留は消さず、今の資格情報も使わない（登録し直しで backups/ へ移る）
    if pending["generation"] != generation:
        # 世代の違う保留は資格情報を読まずに捨てる（再登録・利用者のログインが後。macOS で `security` を実行し直さない）
        return _Verdict("discard", pending, pst)
    auth = read_auth(local, target)
    if isinstance(auth, str):
        return _Verdict(_unread_verdict(d, local, auth))
    if _strict_pair(auth[0]) is None:
        # 資格情報のトークンの組を読めなければ検証できない。保留に有効なトークンがありうるので今の資格情報も使わない
        return _Verdict("stuck")
    action = _pending_action(pending, auth[0])
    if action == "apply" and not _sealed(pending, _oauth_of(auth[0])):
        return _Verdict("untrusted", pending, pst, auth)  # 中身が NDF の書いたままと確かめられないので、当てず・使わずに残す
    return _Verdict(action, pending, pst, auth)


def _apply(d: int, generation: str, local: Fixed, target: Target) -> Applied:
    v = _judge(d, generation, local, target)
    if v.kind in ("kept", "stuck"):
        return Applied(v.kind)
    if v.kind == "untrusted":
        return Applied("untrusted", v.auth)
    if v.kind == "hold":
        return Applied("none", v.auth)  # 適用済みか分からない旧版の保留は、当てずに消さずに残す
    if v.kind == "apply" and v.auth is not None:
        body, st = v.auth
        oauth = v.pending["claudeAiOauth"]
        if not write_fits(target, {**body, "claudeAiOauth": oauth}):
            return Applied("unwritable", v.auth, dict(oauth))
        if not replace_auth(local, target, st, oauth, body):
            return Applied("kept")
        out = Applied("written")
    else:
        out = Applied("none", v.auth)  # 再登録・利用者のログイン・claude の更新が後なので捨てる
    with suppress(OSError):  # noqa: NDF402 ファイル: 消えた保留はそのまま
        now = os.stat(reg.PENDING_FILE, dir_fd=d, follow_symlinks=False)
        if v.pst is not None and (now.st_dev, now.st_ino) == (v.pst.st_dev, v.pst.st_ino):
            os.unlink(reg.PENDING_FILE, dir_fd=d)
    return out


def applicable_pending(generation: str, local: Fixed, target: Target) -> Optional[dict[str, Any]]:
    """保留が今の資格情報へ当てられる（`_judge` が `apply`）なら、保留の `claudeAiOauth`。当てられなければ None。
    読むだけで、書き戻しも削除もしない（更新できるかは呼び手が今の時刻で確かめる）。

    呼ぶ側が更新の排他を持つときに使う（`apply_pending` は自分で排他を取るので、排他の中では呼べない）。"""
    if local.ids.get(reg.PENDING_FILE) is None:
        return None
    d = pin_dir(local)
    if isinstance(d, str):
        return None
    try:
        v = _judge(d, generation, local, target)
    finally:
        os.close(d)
    return dict(v.pending["claudeAiOauth"]) if v.kind == "apply" else None
