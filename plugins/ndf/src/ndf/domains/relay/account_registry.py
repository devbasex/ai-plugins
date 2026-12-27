"""アカウントの登録の保存先の読み書き（`ndf relay account` の list・capacity・remove と、登録・従量の接続の基盤。#3569）。

保存先は `NDF_ACCOUNTS_DIR` → `<共有の設定ディレクトリ>/ndf/accounts` で、書き手どうしは同じ排他（`<保存先>/.locks/<名前>.lock`）で互いに待つ。

- `<名前>/account.json`（0600）: `name`・`email`・`registered_at`・`needs_relogin`・`limit`・任意の `org_id`・`org_name`・`capacity`
- `metered.json`（0600）: 保存した従量の接続の設定（`version`・`provider`・`env`・`details`・`verified_at`）
- `api-keys.json`（0600）: API キーの登録簿（`version`・`use`・`weekly_at`・`keys.<名前>`）。キーの値はこのファイルの外へ出さない

保存先のディレクトリは 0700、中のファイルは 0600 に保つ。キーの値・トークンは一覧と結果へ出さない。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shlex
import shutil
import socket
import time
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping, NamedTuple, Optional, Union

from filelock import FileLock, Timeout

from ndf import identity, process_start
from ndf.adapters import training, training_cache
from ndf.contracts import facts, internal, limits
from ndf.contracts.provider_flag import AUTH_KEEPER, checked_rows, declared_pairs, metered_checked, provider_on
from ndf.domains.relay import shared_lock, signals

NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
# 登録の世代の形（使用率の記録のファイル名と記録のキーになる。`.`・`/` を含まない 1 つのパスの要素）。
# 登録は `secrets.token_hex(16)` を書く（決定の表の「登録の世代」）
GEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
METERED = "metered"  # 従量の接続を表す予約の名前。登録できない
ACCOUNT_FILE = "account.json"
USAGE_FILE = "usage.json"
CRED_FILE = training.CLAUDE_CREDENTIALS
CONFIG_FILE = training_cache.CLAUDE_STATE
LEGACY_CONFIG_FILE = ".config.json"  # `.claude.json` の古い名前（Claude Code はあれば先に読む）
BACKUPS_DIR = "backups"  # アカウント固有の退避先（登録し直しで旧形式の設定を移す）
BASE_FILE = ".ndf-shared-base.json"
BASE_NEXT_FILE = ".ndf-shared-base.next.json"  # 同期の途中の記録
PENDING_FILE = ".ndf-oauth-pending.json"  # 保留したトークンの更新
METERED_FILE = "metered.json"
BOOK_FILE = "api-keys.json"
BOOK_LOCK = ".api-keys"  # アカウントの名前（先頭は英小文字か数字）と重ならない
LOCKS_DIR = ".locks"
LEASES_DIR = ".leases"  # 使用の届け（`<保存先>/.leases/<名前>/<届けの ID>.json`）
SYNC_TMP_FORMAT = "{path}.ndf-sync.{round}.tmp"  # 同期の一時ファイル（`<固定したパス>.ndf-sync.<回>.tmp`）
REMOVING_DIR = ".removing"  # 外した登録の残りを消し終えるまで置く（`unregister`）
# 提供元の選択の変数（子の環境の表の provider の行。親の環境から外す・実効の設定の確かめ・従量の接続の検証が同じ分類を使う）
PROVIDER_ENV = facts.ids("env", provider=True)
# 従量の接続で比べる変数の組に入る行。組の定義は `contracts.provider_flag`、組に入る変数と秘密かどうか（列 `secret`）は環境変数の表の
# 1 か所が持つ（#4304 の決定 14。見守りプロセスも同じ定義を読む）。下の定数の並びは表の並びになる
_CHECKED_ROWS = checked_rows()
# AWS のアクセスキー（保存した設定の確かめで AWS の CLI を打つときに外す）
AWS_KEY_ENV = facts.ids("env", keeper="aws-key")
# 従量の接続の子へ切り替える前に、期待値と実効値を比べる変数（提供元の選択・認証の値・資格情報とアカウントの選択・
# 接続先・要求に足すヘッダー）。比べた結果と理由の文に出すのは名前と出所だけ
METERED_CHECKED = metered_checked()
# 提供元の秘密の変数。保存した従量の接続の設定が持てず、保存した設定の子へ親の値を渡さない
SECRET_ENV = tuple(str(r["id"]) for r in _CHECKED_ROWS if r["secret"])
# 確かめた設定への固定で比べる設定ファイルの `env` の変数（別冊の「確かめた設定への固定」の比べる範囲）。確かめの変数・
# helper が読む従量の接続の設定・関所の働きを止める簡易の起動と安全の起動
GATED_ENV = (*METERED_CHECKED, "NDF_SUPERVISE_CLAUDE_FALLBACK", "CLAUDE_CODE_SIMPLE", "CLAUDE_CODE_SAFE_MODE")
# API キーの設定を表す `metered_kind` の値と、API キーの設定が併用できる確かめの変数（キーと接続先の組。別冊の「設定の提供元の確定」）
API_KEY_KIND = "api-key"
# 認証の値の組（STD2 で `apiKeyHelper` より上か同じ優先順位に来る資格情報と、別の認証の選択。登録簿のキーの子では実効値が空であること）
AUTH_ENV = tuple(str(r["id"]) for r in _CHECKED_ROWS if r["keeper"] in AUTH_KEEPER)
API_KEY_WITH = (str(facts.row("env", "ANTHROPIC_API_KEY")["id"]), *facts.ids("env", keeper="endpoint"))
# ラッパーが子の環境で確定する変数（子の環境の表の child が set・drop・account-set の変数と、名前が NDF_ で始まる変数）。
# 保存した従量の接続の設定は持てない（`session_env.METERED_FIXED` と同じ規則）
_WRAPPER_CHILD = ("set", "drop", "account-set")
WINDOWS = ("five_hour", "seven_day")
# API キーの月の額のキー（登録簿と一覧の行）
MONTHLY_USD = "monthly_usd"
USES = ("off", "always", "near-limit")
_USES_ON = ("always", "near-limit")
WEEKLY_AT_DEFAULT = 85.0
# 登録し直しで staging から保存先へ移すもの（この順。`account.json` を最後にする）
REPLACED_ON_RELOGIN = (CRED_FILE, CONFIG_FILE, ACCOUNT_FILE)


class AccountError(ValueError):
    """名前の形が違う・登録が無い・登録のファイルが壊れている。"""


class NotRegistered(AccountError):
    """登録の無い名前。"""


class AccountLockTimeout(Exception):
    """アカウントの排他を待ちきれない（旧い書き手か別のセッションが持つ）。"""


class AccountInUse(Exception):
    """その名前の設定ディレクトリを使うプロセスが生きている（使用の届けがある）。何も変えずに止める。"""


class Account(NamedTuple):
    name: str
    email: str
    needs_relogin: bool
    org_id: str
    org_name: str
    declared: dict[str, float]
    generation: str = ""  # 登録の世代（`generation` と同じ読み方）


class Identity(NamedTuple):
    """ログインで確かめた本人（`claude auth status` のメールアドレス・組織）。"""

    email: str
    org_id: str
    org_name: str


def same_person(acc: Account, who: Identity) -> bool:
    """登録と本人が同じメールアドレス（大文字小文字を区別しない）と組織か。どちらかの組織が分からなければ同じとみなす
    （登録の重複・登録し直しの本人・スロットの設定の引き継ぎが同じ規則を使う）。"""
    if acc.email.lower() != who.email.lower():
        return False
    return not acc.org_id or not who.org_id or acc.org_id == who.org_id


class MeteredDecl(NamedTuple):
    provider: str
    env: dict[str, str]
    details: dict[str, str]
    verified_at: str


# 取得の記録と一覧の行で、使用率を取った時刻を持つキー（#5215）
FETCHED_AT = "fetched_at"


def iso_utc(at: float) -> str:
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def shared_config_dir(environ: Mapping[str, str]) -> Path:
    """共有の設定ディレクトリ。`NDF_SHARED_CONFIG_DIR` があればその値（空なら `~/.claude`）、無ければ `CLAUDE_CONFIG_DIR`（空か無ければ `~/.claude`）。

    登録済みアカウントの子の中では `CLAUDE_CONFIG_DIR` がアカウントの設定ディレクトリを指し、元の値を `NDF_SHARED_CONFIG_DIR` が持つ。
    """
    if "NDF_SHARED_CONFIG_DIR" in environ:
        shared = environ["NDF_SHARED_CONFIG_DIR"]
        return Path(shared) if shared else Path.home() / ".claude"
    return identity.claude_config_root(environ)


def with_shared(environ: Mapping[str, str]) -> Mapping[str, str]:
    """`CLAUDE_CONFIG_DIR` が登録済みアカウントの設定ディレクトリ（`<共有>/ndf/accounts/<名前>`）を指し、`NDF_SHARED_CONFIG_DIR` が
    無い環境なら、`NDF_SHARED_CONFIG_DIR` に共有の設定ディレクトリを足した環境。ほかはそのまま（#5913）。

    登録済みアカウントの子の外で、アカウントの設定ディレクトリを `CLAUDE_CONFIG_DIR` に渡された環境（常駐サービスなど）でも、
    共有の設定をアカウント側と取り違えずに共有の登録簿から選ぶため。"""
    config = environ.get("CLAUDE_CONFIG_DIR")
    if "NDF_SHARED_CONFIG_DIR" in environ or not config:
        return environ
    account = Path(config)
    store = account.parent
    if store.name != "accounts" or store.parent.name != identity.FINAL_NAME or not (account / ACCOUNT_FILE).is_file():
        return environ
    return {**environ, "NDF_SHARED_CONFIG_DIR": str(store.parent.parent)}


def store_dir(environ: Mapping[str, str]) -> Path:
    """保存先。`NDF_ACCOUNTS_DIR` → `<共有の設定ディレクトリ>/ndf/accounts`。

    `ndf` は入れ替えの後の名前 `identity.FINAL_NAME`（docs/ndf/detail/install.md の「決めたことと理由」）で、今のプラグイン名
    （`plugin.json` の `name`）から求めない。開発の名前で動かしても、同じ共有の設定ディレクトリの登録・API キー・排他を使うためである。
    """
    forced = environ.get("NDF_ACCOUNTS_DIR")
    if forced:
        return Path(forced)
    return shared_config_dir(environ) / identity.FINAL_NAME / "accounts"


def metered_kind(env: Mapping[str, str]) -> Optional[str]:
    """従量の接続の設定の提供元。提供元の選択がちょうど 1 つ（API キーを持たない）ならその変数の名前、API キーの設定なら `API_KEY_KIND`。

    API キーの設定は、提供元の選択がどれも偽で、`ANTHROPIC_API_KEY` が空白でない値で、ほかの確かめの変数が `API_KEY_WITH` だけの設定。
    解けない提供元の選択・提供元とキーの混在・別の資格情報やヘッダーとの併用は None（別冊の「None になる組み合わせ」）。
    """
    on = [(k, provider_on(env.get(k))) for k in PROVIDER_ENV]
    if any(v is None for _, v in on):
        return None
    chosen = [k for k, v in on if v]
    if "ANTHROPIC_API_KEY" not in env:
        return chosen[0] if len(chosen) == 1 else None
    others = [k for k in env if k in METERED_CHECKED and k not in PROVIDER_ENV and k not in API_KEY_WITH]
    return API_KEY_KIND if not chosen and not others and env["ANTHROPIC_API_KEY"].strip() else None


def account_dir(store: Path, name: str) -> Path:
    return store / name


def pending_dir(store: Path, name: str) -> Path:
    """登録の途中の状態を置くディレクトリ（`<保存先>/.pending-<名前>`）。"""
    return store / f".pending-{name}"


def child_config_dir(store: Path, name: str, pending: bool = False) -> Path:
    """子の claude へ渡す設定ディレクトリ。本登録は `abspath(store)/<名前>`、登録の途中は `abspath(store)/.pending-<名前>/config`。

    Keychain の項目の名前はこの文字列から組むので、子へ渡す側と NDF が項目を引く側はどれもここで求める（I17）。symlink を解かない。
    途中のディレクトリの下の名前 `config` は最上位の定数に持たない（const-fact が別の表の id と数える）。"""
    if pending:
        return Path(os.path.abspath(pending_dir(store, name))) / "config"
    return Path(os.path.abspath(account_dir(store, name)))


def valid_name(name: str) -> bool:
    return bool(name) and bool(NAME_RE.fullmatch(name)) and name != METERED


def check_name(name: str) -> None:
    if not valid_name(name):
        raise AccountError(f"名前は英小文字・数字・- と _ の 32 字まで（{METERED} は使えない）。入力値は表示しない")


def names(store: Path) -> list[str]:
    """登録済みのアカウントの名前（名前の順）。保存先が無ければ空。"""
    if not store.is_dir():
        return []
    return sorted(p.name for p in store.iterdir() if valid_name(p.name) and (p / ACCOUNT_FILE).is_file())


def _read(path: Path) -> Optional[dict[str, Any]]:
    """JSON の object。無ければ None、壊れていれば `AccountError`。"""
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise AccountError(f"{path} を読めない: {exc}") from exc
    if not isinstance(data, dict):
        raise AccountError(f"{path} が object でない")
    return data


def write(path: Path, data: Mapping[str, Any]) -> None:
    """0600 の一時ファイルへ書いてから置き換える。"""
    signals.replace_text(path, json.dumps(dict(data), ensure_ascii=False), mode=0o600)


def _tighten(path: Path, mode: int) -> None:
    if path.stat().st_mode & 0o777 & ~mode:
        path.chmod(mode)


def make_store(store: Path) -> Path:
    store.mkdir(mode=0o700, parents=True, exist_ok=True)
    _tighten(store, 0o700)
    return store


def secure(store: Path, name: str) -> None:
    """保存先とアカウントのディレクトリを 0700、中のファイルを 0600 へ直す。直せなければ `OSError`。"""
    d = account_dir(store, name)
    _tighten(store, 0o700)
    _tighten(d, 0o700)
    for p in d.iterdir():
        if p.is_file() and not p.is_symlink():
            _tighten(p, 0o600)


@contextmanager
def locked(store: Path, name: str, wait: Optional[float] = None) -> Iterator[None]:
    """アカウントごとの排他（`<保存先>/.locks/<名前>.lock`。旧い書き手と同じパス）。取れなければ `AccountLockTimeout`。

    資格情報をファイルに置くアカウントは、ホストとコンテナの間で効く排他（`<名前>.shared`）も続けて持つ（`shared_lock`）。"""
    d = make_store(store) / LOCKS_DIR
    d.mkdir(mode=0o700, exist_ok=True)
    lock = FileLock(str(d / f"{name}.lock"))
    timeout = limits.seconds("claude-accounts.lock") if wait is None else wait
    deadline = time.monotonic() + timeout
    busy = AccountLockTimeout(f"{d / name}.lock の排他を {timeout:g} 秒で取れない（別のセッションが書いている）")
    try:
        lock.acquire(timeout=timeout)
    except Timeout:
        raise busy from None
    try:
        with shared_lock.across_hosts(account_dir(store, name), d / f"{name}.shared", deadline) as got:
            if not got:
                raise busy
            yield
    finally:
        lock.release()


def lease_dir(store: Path, name: str) -> Path:
    return store / LEASES_DIR / name


def _alive(who: Any) -> bool:
    """届けの `owner`・`child` が生きているか（確かめられないものも生きているとみなす）。開始時刻を記録していない `who` は偽。"""
    if not (isinstance(who, dict) and isinstance(who.get("pid"), int)):
        return False
    return process_start.still_running(who["pid"], who.get("start")) is not False


def _elsewhere(row: Mapping[str, Any]) -> bool:
    """ほかのホスト（登録簿を共有する別のコンテナなど）が書いた届けか。ホスト名の無い前の形の届けは、このホストのものとして読む。"""
    return row.get("host") not in (None, socket.gethostname())


def _lease_alive(path: Path, row: Mapping[str, Any]) -> bool:
    """届けが生きているか。ほかのホストの PID はここから見えないので、更新の時刻（`account_lease` が進める）と期限で決める。"""
    if not _elsewhere(row):
        return _alive(row.get("owner")) or _alive(row.get("child"))
    try:
        return time.time() - path.stat().st_mtime <= limits.seconds("relay.lease")
    except FileNotFoundError:  # noqa: NDF401 ファイル: 読んだ後に相手が消した届けは終わっている
        return False


def _scan_leases(store: Path, name: str) -> Iterator[tuple[Path, Optional[dict[str, Any]]]]:
    """使用の届けを 1 件ずつ読み、(パス, 生きていればその中身・残骸か読めなければ None) を流す。消さない。

    生きているとは、`owner` か `child` が開始時刻も同じで生きているか、確かめられないこと。ほかのホストの届けは、更新の時刻から
    期限（`relay.lease`）の内であること（`_lease_alive`）。置き換えで書く届けが読めなければ
    残骸とする。読み方と生きているかの判定はここだけに置き、全件を集めるか 1 件で打ち切るかは呼ぶ側が選ぶ。
    """
    d = lease_dir(store, name)
    if not d.is_dir():
        return
    for p in sorted(d.glob("*.json")):
        try:
            row = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):  # 読めない届けは残骸とする（消すかは呼ぶ側が決める）
            row = None
        alive = isinstance(row, dict) and _lease_alive(p, row)
        yield p, row if alive else None


def live_leases(store: Path, name: str) -> list[dict[str, Any]]:
    """生きている使用の届け（`_scan_leases`）。残骸と読めない届けは消して進む。

    消すのは、どちらも消えた・pid が使い回されたと確かめられた届けと、期限を過ぎたほかのホストの届けだけ。呼ぶ側が登録の排他（`locked(store, name)`）を持つ。"""
    out = []
    for p, row in _scan_leases(store, name):
        if row is not None:
            out.append(row)
        else:
            p.unlink(missing_ok=True)
    return out


def alive_leases(store: Path, name: str) -> list[dict[str, Any]]:
    """生きている使用の届け（`_scan_leases`）。消さず、登録の排他を取らずに読む（選ぶときの同時に動いているものの数え。#5933）。"""
    return [row for _, row in _scan_leases(store, name) if row is not None]


def any_live_lease(store: Path, name: str) -> bool:
    """生きている使用の届けが 1 件でもあるか（`_scan_leases`）。最初の 1 件で打ち切り、残骸を消さない（消すのは `live_leases`）。

    起動の前の用意が 0.1 秒おきに待つかを決めるのに使う。呼ぶ側が登録の排他を持つ。"""
    return any(row is not None for _, row in _scan_leases(store, name))


def refuse_in_use(store: Path, name: str) -> None:
    """生きている使用の届けがあれば `AccountInUse`（登録・削除のコマンドが登録の排他の中で打つ）。"""
    live = live_leases(store, name)
    if not live:
        return
    away = next((row["host"] for row in live if _elsewhere(row)), None)
    if away is not None:
        raise AccountInUse(f"アカウント {name} を別のホスト（{away}）で動いているレーンが使っている。その子を /exit で終えてから登録し直す")
    if any(_alive(row.get("owner")) for row in live):
        raise AccountInUse(f"アカウント {name} を動いているレーンが使っている。その子を /exit で終えてから登録し直す")
    raise AccountInUse(f"アカウント {name} を動いているプロセス（pid {live[0]['child']['pid']}）が使っている。終えてから登録し直す")


def generation(store: Path, name: str) -> str:
    """アカウントの登録の世代（`account.json` の `generation`）。登録が無ければ空文字、壊れていれば `AccountError`。

    世代を持たない旧い登録には `derived_generation` を返す（登録簿ごとに違う値）。
    """
    path = account_dir(store, name) / ACCOUNT_FILE
    return _generation_of(_read(path), path)


def derived_generation(store: Path, name: str) -> str:
    """世代を書く前の旧い登録の世代。登録簿の実際のパスと名前から決まり、状態の保存先を共有する別の登録簿の同じ名前と重ならない。"""
    where = f"{os.path.realpath(store)}\0{name}".encode()
    return "legacy-" + hashlib.sha256(where).hexdigest()[:32]


def _generation_of(a: Optional[dict[str, Any]], path: Path) -> str:
    """`account.json` の中身の世代。登録が無ければ空文字、`GEN_RE` の形でなければ `AccountError`（パスの要素に使うため）。"""
    if a is None:
        return ""
    got = a.get("generation")
    if got is None:  # 世代を書く前の旧い登録。登録簿ごとに区別できる値を割り当てる
        return derived_generation(path.parent.parent, path.parent.name)
    if not isinstance(got, str) or not GEN_RE.fullmatch(got):
        raise AccountError(f"{path} の generation の形が違う")
    return got


def mark_relogin(store: Path, name: str) -> None:
    """`account.json` の `needs_relogin` を真にして置き換えで書く。ほかの項目は変えない。

    呼ぶ側がアカウントの排他（`locked(store, name)`）を持つ。登録が無ければ `NotRegistered`、壊れていれば `AccountError`。
    """
    path = account_dir(store, name) / ACCOUNT_FILE
    a = _read(path)
    if a is None:
        raise NotRegistered(f"登録されていない: {name}")
    a["needs_relogin"] = True
    write(path, a)


def _declared(v: Any) -> dict[str, float]:
    """`capacity` のうち正の数のスロットだけ。"""
    if not isinstance(v, dict):
        return {}
    return {k: got for k in WINDOWS if (got := positive(v.get(k))) is not None}


def capacity_view(declared: Mapping[str, float]) -> dict[str, Optional[float]]:
    """スロットの設定を結果の形（`WINDOWS` のスロットごとに値か None）にする。"""
    return {k: declared.get(k) for k in WINDOWS}


def load(store: Path, name: str) -> Optional[Account]:
    """アカウントの `account.json`。無ければ None、壊れていれば `AccountError`。"""
    path = account_dir(store, name) / ACCOUNT_FILE
    a = _read(path)
    if a is None:
        return None
    return Account(
        name=name,
        email=str(a.get("email") or ""),  # noqa: NDF501 ファイル: メールアドレスを読めなかった旧い登録は空で並べる
        needs_relogin=bool(a.get("needs_relogin")),
        org_id=str(a.get("org_id") or ""),  # noqa: NDF501 ファイル: 組織を記録する前の旧い登録は組織を持たない
        org_name=str(a.get("org_name") or ""),  # noqa: NDF501 ファイル: 組織を記録する前の旧い登録は組織を持たない
        declared=_declared(a.get("capacity")),
        generation=_generation_of(a, path),
    )


def set_capacity(store: Path, name: str, five: Optional[float], seven: Optional[float]) -> dict[str, Any]:
    """スロットの大きさの設定を書く（None はそのスロットの設定を外す）。名前の形が違うか登録が無ければ `AccountError`。"""
    check_name(name)  # 保存先の外（絶対パス・..）のパスと排他を作らない
    with locked(store, name):
        path = account_dir(store, name) / ACCOUNT_FILE
        a = _read(path)
        if a is None:
            raise NotRegistered(f"登録されていない: {name}")
        cur = _declared(a.get("capacity"))
        for k, v in zip(WINDOWS, (five, seven), strict=True):
            if v is None:
                cur.pop(k, None)
            else:
                cur[k] = float(v)
        a["capacity"] = cur or None  # noqa: NDF501 ファイル: 設定が無くなれば旧いと同じく null を書く
        write(path, a)
    return {"name": name, "kind": "oauth", "capacity_declared": capacity_view(cur)}


def detach(store: Path, name: str) -> None:
    """アカウントの設定ディレクトリの直下の symlink（共有の項目へのもの）を外す。logout が共有の中身を消さないため。"""
    d = account_dir(store, name)
    if d.is_dir():
        for p in d.iterdir():
            if p.is_symlink():
                p.unlink()


def removing_dir(store: Path, name: str) -> Path:
    """外した登録の残りを消し終えるまで置く場所（`<保存先>/.removing/<名前>/<世代>`）。名前の形と重ならない。"""
    return store / REMOVING_DIR / name


def removing(store: Path, name: str) -> bool:
    """`name` の外した登録の残りが、消し終わらずに残っているか（`unregister` を打ち直すと続きを消す）。"""
    d = removing_dir(store, name)
    return d.is_dir() and any(d.iterdir())


def unregister(store: Path, name: str, settle: Optional[Callable[[str], None]] = None) -> None:
    """登録を外す。`settle` を渡すと、外した後に同じ排他の中で `settle(外した世代)` を呼ぶ（世代が読めなければ呼ばない）。

    登録を外す操作と残りのファイルの削除を分ける。まず登録のディレクトリを `removing_dir` の下へ世代の名前で移し
    （1 回の `os.replace` で一覧から消える）、その世代で `settle` を呼んでから中身を消す。中身が消え残れば `OSError` で止めるが、
    登録は外れたままで、残りは世代の名前で残る。残りの続きを消すのは `remove_account` の打ち直し（今の登録に触れない）。
    """
    with locked(store, name):
        _unregister(store, name, settle)


def _unregister(store: Path, name: str, settle: Optional[Callable[[str], None]]) -> None:
    d = account_dir(store, name)
    if d.exists() or d.is_symlink():
        try:
            gone: Optional[str] = generation(store, name) or None  # noqa: NDF501 ファイル: 世代の無い登録は後始末の世代を持たない
        except AccountError:  # 壊れた登録は世代が分からないので後始末をしない（世代の形でない名前で置く）
            gone = None
        pending = removing_dir(store, name)
        pending.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.replace(d, pending / (gone or f"-{secrets.token_hex(8)}"))
    _finish_removal(store, name, settle)


class Removal(NamedTuple):
    """`remove_account` の結果。"""

    leftovers: bool  # 前の削除の残りだけを消した（今の登録には触れていない）
    kept: bool  # 残りを消した後も、同じ名前の今の登録が残っている（残りの後に登録し直された）
    logged_out: Optional[bool] = None  # 今の登録を外したときのログアウトの成否（残りだけを消したときは None）
    blocked: Optional[tuple[str, str]] = None  # 対象の確かめか項目の削除で止まった (原因の種類, 文)。登録は外していない
    item_left: Optional[str] = None  # 登録は外したが、NDF が作ったと確かめられない項目を消さずに残した知らせ（macOS）


class Purged(NamedTuple):
    """本登録の項目の削除（`ItemOps.purge`）の結果。"""

    blocked: Optional[tuple[str, str]] = None  # 失敗した (原因の種類, 文)。登録を外さずに止まる
    left: Optional[str] = None  # NDF が作ったと確かめられず消さずに残した項目の知らせ。登録は外し、利用者へ知らせる


class ItemOps(NamedTuple):
    """本登録の項目（macOS）の削除に使う 2 つの操作。

    `guard` は対象の確かめ（I1。`security` を打たない）で、拒めば (原因の種類, 文)、通れば None。
    `purge` は今の登録の確定が付けた識別子を持つ項目だけを消す操作で、結果は `Purged`。"""

    guard: Callable[[], Optional[tuple[str, str]]]
    purge: Callable[[], Purged]


def remove_account(
    store: Path,
    name: str,
    release: Callable[[], bool],
    settle: Optional[Callable[[str], None]] = None,
    seen: Optional[bool] = None,
    item: Optional[ItemOps] = None,
) -> Removal:
    """`account remove <名前>` の本体。すべてを登録（`register`）と同じ排他の中で行う。

    1. 前の削除の残り（`removing`）があれば、残った世代ごとの `settle` と削除だけをやり直して返す。今の登録には触れない
       （案内どおりの打ち直しで、間に登録し直された新しい認証情報・設定を消さない）。今の登録を外すのは、残りが無くなった後の削除
    2. 残りが無ければ今の登録を外す。排他を取ったまま `release()`（共有の項目の symlink を外してログアウトし、成否を返す）を呼び、
       そのまま `unregister` と同じ手順で外す。世代は排他の中で 1 度だけ決まり、ログアウトから登録を外すまでに登録し直されない

    排他を待つ前に残りを見ていれば、残りの後始末の呼び出しとして扱う。待つ間にほかの端末が残りを片付けても、2 へ進まずに返す
    （残りの後始末として打ち直した呼び出しが、残りの後に登録し直された今の登録を外さない）。
    呼び出し元がこの前にほかの排他（使用率の取得の排他）を待つときは、それを待つ前に見た `removing` を `seen` へ渡す。
    省けばここで見る。

    `item`（macOS。本登録の項目）を渡すと、2 の分岐で `release` を呼ばない。`release` が打つ `claude auth logout` はサービス名
    だけで項目を消し、同じサービス名でアカウント名の違う項目まで消しうるためである。資格情報の削除は `purge` に任せ、設定
    ディレクトリは登録を外す手順（`_unregister`）が片付ける。`purge` はサービス名と今の登録の世代（識別子）で選んだ項目を直接
    消し（`security` の 1 回の起動）、識別子の項目が無ければ何も消さない。`guard`（対象の確かめ）が拒むか、`purge` が
    `Purged.blocked` を返せば、登録を外さずに `Removal.blocked` で返す。それ以外は登録を外す。識別子を持たない項目が主キーに
    残っていれば（`Purged.left`）、消さずに `Removal.item_left` で知らせる。

    登録も残りも無ければ `NotRegistered`、消え残れば `OSError`（打ち直すと 1 から）。
    """
    check_name(name)
    if seen is None:
        seen = removing(store, name)
    with locked(store, name):
        if seen or removing(store, name):
            _finish_removal(store, name, settle)
            return Removal(leftovers=True, kept=(account_dir(store, name) / ACCOUNT_FILE).is_file())
        if not (account_dir(store, name) / ACCOUNT_FILE).is_file():
            raise NotRegistered(f"登録されていない: {name}")
        refuse_in_use(store, name)
        _refuse_shared_dir(store, name)
        if item is None:
            out = release()
            _unregister(store, name, settle)
            return Removal(leftovers=False, kept=False, logged_out=out)
        blocked = item.guard()
        purged = Purged(blocked=blocked) if blocked else item.purge()
        if purged.blocked:
            return Removal(leftovers=False, kept=False, blocked=purged.blocked)
        _unregister(store, name, settle)
        return Removal(leftovers=False, kept=False, item_left=purged.left)


def _refuse_shared_dir(store: Path, name: str) -> None:
    """アカウントのディレクトリが保存先の直下の独立した実体でなければ `AccountError`（ログアウトと symlink の解除を打たない）。

    symlink や保存先の外・ほかの名前と同じ実体を指す登録で `release` を呼ぶと、リンク先の設定と資格情報を消してしまう。
    """
    d = account_dir(store, name)
    real = Path(os.path.realpath(d))
    if d.is_symlink() or not d.is_dir() or real.parent != Path(os.path.realpath(store)) or real.name != name:
        raise AccountError(
            f"{d} が保存先の直下の独立したディレクトリでない（ログアウトせず登録も残した）。独立したディレクトリに戻してから外す"
        )


def _finish_removal(store: Path, name: str, settle: Optional[Callable[[str], None]]) -> None:
    """`removing_dir` に残った世代ごとに `settle` を呼んで中身を消す。消え残れば `OSError`（打ち直すと続きから）。"""
    pending = removing_dir(store, name)
    if not pending.is_dir():
        return
    left: list[Path] = []
    for p in sorted(pending.iterdir()):
        if settle is not None and GEN_RE.fullmatch(p.name):
            settle(p.name)
        if p.is_symlink() or not p.is_dir():
            p.unlink(missing_ok=True)
        else:
            shutil.rmtree(p, ignore_errors=True)
        if p.exists() or p.is_symlink():
            left.append(p)
    if left:
        raise OSError(f"外した登録の残りを消せなかった（登録は外した。同じ削除を打ち直すと続きを消す）: {', '.join(map(str, left))}")
    pending.rmdir()
    with suppress(OSError):  # noqa: NDF402 ファイル: ほかの名前の残りがあれば親は残す
        pending.parent.rmdir()


# ---------------------------------------------------------------- 従量の接続の設定


def metered_path(store: Path) -> Path:
    return store / METERED_FILE


def _wrapper_fixed(name: str) -> bool:
    """ラッパーが子の環境で確定する変数か（`_WRAPPER_CHILD` の変数か、名前が `NDF_` で始まる変数）。"""
    return name.startswith("NDF_") or any(name in facts.ids("env", child=c) for c in _WRAPPER_CHILD)


def _string_map(m: Any) -> bool:
    """空でない、キーも値も文字列の辞書か。"""
    return isinstance(m, dict) and bool(m) and all(isinstance(k, str) and isinstance(v, str) for k, v in m.items())


def check_decl(provider: Any, env: Any, details: Any) -> None:
    """設定の形・資格情報の変数とラッパーが確定する変数を含まないこと・提供元を 1 つに選べることを確かめる。違えば `ValueError`。

    提供元は、`PROVIDER_ENV` のうち `provider_on` が真のものがちょうど 1 つで、ほかがどれも偽（解けない値が無い）こと。
    誤りの文には変数の名前だけを出し、値を出さない。
    """
    if not isinstance(provider, str) or not provider:
        raise ValueError("提供元が無い")
    if not (_string_map(env) and _string_map(details)):
        raise ValueError("変数の組の形が違う")
    if any(not re.fullmatch(r"[A-Z_][A-Z0-9_]*", k) or k in SECRET_ENV for k in env):
        raise ValueError("資格情報の変数か不正な名前を含む")
    fixed = sorted(k for k in env if _wrapper_fixed(k))
    if fixed:
        raise ValueError(f"ラッパーが確定する変数を含む: {', '.join(fixed)}")
    on = [provider_on(env.get(k)) for k in PROVIDER_ENV]
    if on.count(True) != 1 or None in on:
        raise ValueError(f"提供元を 1 つに選べない（{'・'.join(PROVIDER_ENV)} のうち 1 つだけを有効にする）")


def load_metered(store: Path) -> tuple[Optional[MeteredDecl], Optional[str]]:
    """(保存した設定, 壊れているときの理由)。保存先が無ければ (None, None)。"""
    path = metered_path(store)
    if not path.exists():
        return None, None
    try:
        d = _read(path)
    except AccountError as exc:
        return None, str(exc)
    if d is None or d.get("version") != 1:
        return None, "知らないバージョン"
    try:
        check_decl(d.get("provider"), d.get("env"), d.get("details"))
    except ValueError as exc:
        return None, str(exc)
    return MeteredDecl(d["provider"], dict(d["env"]), dict(d["details"]), str(d.get("verified_at") or "")), None  # noqa: NDF501 ファイル: 確かめの時刻の無い設定も使える


def save_metered(store: Path, provider: str, env: dict[str, str], details: dict[str, str], now: float) -> None:
    check_decl(provider, env, details)
    make_store(store)
    write(metered_path(store), {"version": 1, "provider": provider, "env": env, "details": details, "verified_at": iso_utc(now)})


def declared_env(environ: Mapping[str, str]) -> Optional[str]:
    """環境変数の従量の接続の設定（定義されていれば空でもその値）。無ければ None。"""
    return environ.get("NDF_SUPERVISE_CLAUDE_FALLBACK")


class DeclError(ValueError):
    """環境変数の従量の接続の設定を使わない理由。`code` は符号（`unparsable`・`empty`・`fixed`・`unclassified`・`headers`）。

    文には変数の名前だけを出し、値を出さない（詳細設計書の「従量の接続の設定の検証」）。
    """

    def __init__(self, code: str, names: tuple[str, ...] = ()):
        super().__init__(f"{code}: {', '.join(names)}" if names else code)
        self.code, self.names = code, names


def parse_declared(raw: str) -> dict[str, str]:
    """環境変数の従量の接続の設定を検証して解く。`shlex.split` が通り、すべての語が `KEY=VALUE`（`KEY` は `[A-Z_][A-Z0-9_]*`）で、
    空でなく、ラッパーが確定する変数を持たず、提供元を 1 つに選べる（`metered_kind` が None でない）こと。外れれば `DeclError`。
    """
    out = declared_pairs(raw)
    if out is None:
        raise DeclError("unparsable")
    if not out:
        raise DeclError("empty")
    fixed = tuple(sorted(k for k in out if _wrapper_fixed(k)))
    if fixed:
        raise DeclError("fixed", fixed)
    if metered_kind(out) is None:
        raise DeclError("headers" if {"ANTHROPIC_API_KEY", "ANTHROPIC_CUSTOM_HEADERS"} <= out.keys() else "unclassified")
    return out


def choose_metered(store: Path, environ: Mapping[str, str]) -> Union[tuple[dict[str, str], bool], str, None]:
    """従量の接続の設定 (変数の組, 保存した設定か)。無ければ None、使えなければ値を含まない理由の符号。

    環境変数の設定は `parse_declared` の検証（符号は `DeclError.code`）、保存した設定は `load_metered` の検証で、壊れていれば
    `broken`。子の起動（`account_choice.metered_decl`）と資格情報の保存先の確かめ（`account_files`）が同じ順に選ぶ。"""
    raw = declared_env(environ)
    if raw is None:
        decl, broken = load_metered(store)
        if broken is not None:
            return "broken"
        return (dict(decl.env), True) if decl is not None else None
    try:
        return parse_declared(raw), False
    except DeclError as exc:
        return exc.code


def fallback_env(store: Path, environ: Mapping[str, str]) -> dict[str, str]:
    """従量の接続の設定（子へ足す変数の組）。環境変数 `NDF_SUPERVISE_CLAUDE_FALLBACK` があればそれだけ、無ければ保存した設定。"""
    raw = declared_env(environ)
    if raw is None:
        decl = load_metered(store)[0]
        return dict(decl.env) if decl else {}
    out = {}
    for tok in shlex.split(raw):
        k, sep, v = tok.partition("=")
        if sep and k:
            out[k] = v
    return out


# ---------------------------------------------------------------- API キーの登録簿


def book_path(store: Path) -> Path:
    return store / BOOK_FILE


def read_book(store: Path) -> dict[str, Any]:
    """登録簿の中身（無ければ空の形）。壊れていれば `AccountError`。"""
    data = _read(book_path(store))
    if data is None:
        return {"version": 1, "use": "off", "keys": {}}
    if not isinstance(data.get("keys", {}), dict):  # noqa: NDF502 ファイル: キーの無い登録簿は登録 0 本
        raise AccountError(f"API キーの登録簿の形が違う（{book_path(store)}）")
    data.setdefault("keys", {})
    return data


def key_names(store: Path) -> list[str]:
    """登録済み API キーの名前。登録簿が壊れていれば空。"""
    try:
        return sorted(read_book(store)["keys"])
    except AccountError:
        return []


def use_on(book: Optional[Mapping[str, Any]]) -> bool:
    """登録簿の使い方が API キーを使う値（`always`・`near-limit`）か。無い・`off`・未知の値・登録簿が無ければ偽（候補選定・
    動いている子の止める判定・払い出しで同じ判定を使う）。"""
    return book is not None and book.get("use") in _USES_ON


def recovery_book(store: Path) -> dict[str, Any]:
    """復帰先に使える API キーの名前 → 登録の行（名前の順。登録簿を 1 回だけ読む）。使い方が `off`・登録簿が無い・壊れているときは空
    （#3864 の決定 12）。"""
    try:
        book = read_book(store)
    except AccountError:  # ファイル: 壊れた登録簿のキーは復帰先にしない
        return {}
    return {n: book["keys"][n] for n in sorted(book["keys"])} if use_on(book) else {}


def recovery_keys(store: Path) -> list[str]:
    """復帰先に使える API キーの名前（名前の順）。`recovery_book` の名前。"""
    return list(recovery_book(store))


def row_generation(row: Any) -> Optional[str]:
    """登録簿の 1 行の世代（`add-api-key` が登録のたびに新しく書く値）。無い・空・形が違えば None。"""
    gen = row.get("generation") if isinstance(row, dict) else None
    return gen if isinstance(gen, str) and gen else None


def key_value(store: Path, name: str, generation: str) -> str:
    """使い方が `off` でなく、登録簿の世代が `generation` と同じときだけキーの値を返す。使い方・世代・値は登録簿の 1 回の読み取りから
    照らす（照らした後の登録し直しで別の世代の値を返さない）。出さないときは `AccountError`（文に値を入れない）。"""
    row = recovery_book(store).get(name)
    if row is None:
        raise AccountError(f"API キー {name} が登録簿に無いか、使い方が off")
    if row_generation(row) != generation:
        raise AccountError(f"API キー {name} は登録し直された（起動のときの世代と違う）")
    key = row_key(row)
    if key is None:
        raise AccountError(f"API キー {name} の値が無い")
    return key


def row_key(row: Any) -> Optional[str]:
    """登録簿の 1 行のキーの値。無い・空・形が違えば None（候補選定と払い出しで同じ検証を使う。値は返り以外に出さない）。"""
    key = row.get("key") if isinstance(row, dict) else None
    return key if isinstance(key, str) and key else None


def parse_number(v: str) -> Optional[float]:
    """引数の文字列を数にする。読めなければ None（範囲の判定と誤りの文言は呼び手が持つ）。"""
    try:
        return float(v)
    except ValueError:  # noqa: NDF401 利用者の入力: 数でない引数は、呼び手が範囲の外として誤りの文言で止める
        return None


DEFAULT_MONTHLY_USD = 200.0  # API キーの月の額の既定（ドル）。未設定でも使える


def positive(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0 else None


# ---------------------------------------------------------------- 一覧と削除


def _usage_by_name(usages: list[Any]) -> dict[str, Any]:
    return {u.name: u for u in usages}


RELOGIN_STATE = "再登録が要る"  # 一覧の状態の値。登録し直すほかに直らない（`needs_relogin`）


def _state(acc: Account, fresh: Any, usage: Any) -> str:
    """行の状態。取得の前に読んだ登録の記録（`needs_relogin`）か、取得の途中で分かった再ログイン（`Fresh.relogin`）が先。取れなかった行は理由の符号つき。"""
    if acc.needs_relogin or (fresh is not None and fresh.relogin):
        return RELOGIN_STATE
    if fresh is not None and fresh.error is not None:
        return f"使用率を取れなかった（{fresh.error}）"
    if usage is None:
        return "残量不明"
    return "上限" if usage.limited else "使える"


# 一覧の使用率の引き方（登録済みアカウントの名前 → 今の世代を受け、取れた `Usage` の並びと名前ごとの `Fresh` を返す）
UsagesOf = Callable[[Mapping[str, str]], tuple[list[Any], Mapping[str, Any]]]


def _oauth_rows(store: Path, pinned: Optional[str], usages: UsagesOf) -> tuple[list[dict[str, Any]], list[str]]:
    """OAuth で登録したアカウントの行と、壊れた登録の警告。

    `account.json` は 1 回だけ読み、その世代で `usages` を引く（行の本人と使用率の世代が食い違わない）。行には値を取った時刻
    （`fetched_at`）と取れなかった理由（`error`）を足し、取れなかった行の数値は `null` にする（古い値を今の値として出さない）。
    """
    loaded: list[tuple[str, Optional[Account]]] = []
    warnings: list[str] = []
    for n in names(store):
        try:
            acc = load(store, n)
        except AccountError as exc:
            warnings.append(str(exc))
            loaded.append((n, None))
            continue
        if acc is not None:
            loaded.append((n, acc))
    got, fresh = usages({n: acc.generation for n, acc in loaded if acc is not None})
    by_name = _usage_by_name(got)
    rows: list[dict[str, Any]] = []
    for n, acc in loaded:
        if acc is None:
            rows.append({"name": n, "kind": "oauth", "state": "broken"})
            continue
        f = fresh.get(n)
        u = by_name.get(n) if f is None or f.fetched_at is not None else None
        rows.append(_oauth_row(n, acc, n == pinned, f, u))
    return rows, warnings


def _oauth_row(name: str, acc: Account, pinned: bool, fresh: Any, usage: Any) -> dict[str, Any]:
    """OAuth で登録したアカウント 1 件の行。`fresh` は取得の結果、`usage` は取れた使用率（どちらも無ければ None）。"""
    return {
        "name": name,
        "kind": "oauth",
        "email": acc.email,
        "org_name": acc.org_name or None,  # noqa: NDF501 ファイル: 組織の無い登録は null で並べる
        "pinned": pinned,
        **(fresh.cells() if fresh is not None else {}),  # 値を取った時刻と取れなかった理由（結果の無い名前には足さない）
        "percent": usage.percent if usage else None,
        "five_hour": usage.five if usage else None,
        "seven_day": usage.seven if usage else None,
        "five_hour_resets_at": _stamp(usage.five_resets_at if usage else None),  # 窓のリセットの時刻（ISO 8601、UTC。#5878）
        "seven_day_resets_at": _stamp(usage.seven_resets_at if usage else None),
        "capacity_declared": capacity_view(acc.declared),
        "state": _state(acc, fresh, usage),
    }


def _stamp(seconds: Optional[float]) -> Optional[str]:
    return None if seconds is None else internal.stamp(seconds)


def _api_key_rows(store: Path) -> tuple[list[dict[str, Any]], list[str]]:
    """API キーの登録簿の行（キーの値を含まない）と、登録簿が壊れているときの警告。"""
    rows: list[dict[str, Any]] = []
    warnings: list[str] = []
    try:
        book = read_book(store)
    except AccountError as exc:
        warnings.append(f"{exc}（API キーを使わずに動く）")
        book = {"keys": {}}
    for k in sorted(book["keys"]):
        row = book["keys"][k]
        if isinstance(row, dict):
            usd = positive(row.get(MONTHLY_USD)) or DEFAULT_MONTHLY_USD  # 未設定・0 は既定の額で使える
            rows.append(
                {
                    "name": k,
                    "kind": "api_key",
                    "account": row.get("account"),
                    MONTHLY_USD: usd,
                    "state": "使える",
                }
            )
    return rows, warnings


def list_rows(store: Path, environ: Mapping[str, str], pinned: Optional[str], usages: UsagesOf) -> tuple[list[dict[str, Any]], list[str]]:
    """登録したアカウント・従量の接続・API キーを 1 件ずつ並べる（キーの値とトークンを含まない）。壊れた登録は警告へ。

    `usages` は、読めた登録の名前と世代を受けて、取れた使用率の行と名前ごとの取得の結果を返す呼び出し（壊れた登録は渡さない）。
    """
    oauth, oauth_warnings = _oauth_rows(store, pinned, usages)
    metered = _metered_rows(store, environ)
    keys, key_warnings = _api_key_rows(store)
    return oauth + metered + keys, oauth_warnings + key_warnings


def _metered_rows(store: Path, environ: Mapping[str, str]) -> list[dict[str, Any]]:
    if declared_env(environ) is not None:
        keys = sorted(fallback_env(store, environ))
        return [{"name": METERED, "kind": "metered", "source": "env", "keys": keys, "state": "環境変数の設定"}] if keys else []
    decl, why = load_metered(store)
    if decl is not None:
        return [
            {
                "name": METERED,
                "kind": "metered",
                "source": "saved",
                "provider": decl.provider,
                "details": decl.details,
                "state": "保存した設定",
            }
        ]
    if why is not None:
        return [{"name": METERED, "kind": "metered", "source": "saved", "state": "壊れている（設定なしとして扱う）"}]
    return []


def remove_metered(store: Path) -> bool:
    """保存した設定を消す。無ければ偽。"""
    path = metered_path(store)
    if not path.exists():
        return False
    path.unlink()
    return True


def remove_key(store: Path, name: str) -> bool:
    with locked(store, BOOK_LOCK):
        book = read_book(store)
        if name not in book["keys"]:
            return False
        del book["keys"][name]
        write(book_path(store), book)
    return True


def discard(path: Path) -> None:
    """登録の途中の保存先を消す（無ければ何もしない）。"""
    if path.exists():
        shutil.rmtree(path)
