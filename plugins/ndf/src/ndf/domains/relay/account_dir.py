"""登録済みアカウントの設定ディレクトリの起動の前の確かめと、共有の項目への symlink（#3604 #3864）。

- symlink の参照先は共有の設定ディレクトリの直下の項目（`<共有>/<項目>`）だけにし、認証ファイルを対象から外す（I1）
- アカウント側の実体の項目を上書き・移動・削除しない（I2）
- 起動の前に、実体がそのアカウントの設定ディレクトリにあること・認証ファイルと設定ファイルの本人・認証の上書きを
  確かめ、外れれば理由の符号を返す（決定 3）。確かめは読むだけで書かない
- トークン・キー・ヘッダー・`apiKeyHelper` の値を、返り・理由の文・例外の文に入れない（I5）。項目名と出所だけを返す
- 用意（`prepare`）は排他の中で保留の更新の当て直し → 確かめ → symlink → `.claude.json` の同期 → 使用の届けの順に行い、
  書き戻し（`settle`）は排他の中で確かめ直してから同期し、使用の届けを消す。届けのある間、登録・削除は止まる（I10）

同期の本体は `account_sync`、資格情報（Linux は認証ファイル、macOS は Keychain の項目）と保留の更新の読み書きは `account_files`、
使用の届けは `account_lease`、実効値の解決と認証の上書きの判定は `account_effective` にある（行数の上限のため分けた）。
ここから同じ名前で引ける。
"""

from __future__ import annotations

import errno
import glob
import json
import math
import os
import stat
import sys
import time
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, NamedTuple, Optional, Protocol, Sequence, Union

from ndf.adapters import keychain
from ndf.contracts import limits
from ndf.domains.relay import account_files, shared_lock
from ndf.domains.relay import account_registry as reg
from ndf.domains.relay.account_effective import REMOTE_SETTINGS, Resolved, _judge, _of, effective_env, stat_stamp

# 同期・認証ファイル・使用の届けの部品を同じ名前で引けるようにする（詳細設計の関数の表は account_dir に置く）
from ndf.domains.relay.account_files import REFRESH_LOCK as REFRESH_LOCK
from ndf.domains.relay.account_files import apply_pending as apply_pending
from ndf.domains.relay.account_files import apply_pending_read as apply_pending_read
from ndf.domains.relay.account_files import pin_dir as pin_dir
from ndf.domains.relay.account_files import read_auth as read_auth
from ndf.domains.relay.account_files import refresh_lock as refresh_lock
from ndf.domains.relay.account_files import replace_auth as replace_auth
from ndf.domains.relay.account_files import write_pending as write_pending
from ndf.domains.relay.account_lease import acquire as acquire
from ndf.domains.relay.account_lease import attach as attach
from ndf.domains.relay.account_lease import drop_lease, new_lease
from ndf.domains.relay.account_lease import in_use as in_use
from ndf.domains.relay.account_lease import release as release
from ndf.domains.relay.account_sync import LOCK_STALE as LOCK_STALE
from ndf.domains.relay.account_sync import ONBOARDING_KEYS as ONBOARDING_KEYS
from ndf.domains.relay.account_sync import SHARED_KEYS as SHARED_KEYS
from ndf.domains.relay.account_sync import sync_config as sync_config
from ndf.safe_read import StatError, open_regular_stat

RECHECK_LIMIT = account_files.RECHECK_LIMIT  # macOS の判定を使い回す上限と、既定の Keychain のパスを引き直す間隔（秒）
LEGACY_CONFIG_FILE = reg.LEGACY_CONFIG_FILE
# アカウント固有の項目（symlink にしない）。前方一致は書き込みの一時ファイルと排他を含む
LOCAL_PREFIXES = (reg.CRED_FILE, reg.CONFIG_FILE, ".oauth_refresh.lock")
LOCAL_NAMES = (
    LEGACY_CONFIG_FILE,
    reg.BACKUPS_DIR,
    "policy-limits.json",
    "policy-limits.json.stamp.json",
    REMOTE_SETTINGS,
    "mcp-needs-auth-cache.json",
    ".ndf-statusline-auth.json",
    reg.ACCOUNT_FILE,
    reg.USAGE_FILE,
    reg.BASE_FILE,
    reg.BASE_NEXT_FILE,
    reg.PENDING_FILE,
    shared_lock.FILE_MARK,
)

NOT_LOCAL = account_files.NOT_LOCAL
RELOGIN_REASONS = ("no_refresh", "identity_mismatch", "old_config")
# 理由の符号 → 画面の 1 行の文（値を含まない）
REASONS = {
    "no_credentials": "認証ファイルが無いか読めない。ndf relay account add {name} で登録し直す",
    "no_refresh": "リフレッシュトークンが空。ndf relay account add {name} で登録し直す",
    account_files.KEYCHAIN_UNAVAILABLE: "Keychain を読めない（ロック・拒否・応答なし）。Keychain のロックを解除し、アクセスを許可すると次の起動で使う",
    "account_unreadable": "アカウントの .claude.json が無いか壊れている。ndf relay account add {name} で登録し直す",
    "identity_mismatch": "アカウントの .claude.json の本人が登録と違う。ndf relay account add {name} で登録し直す",
    "old_config": "旧形式の .config.json が残っている。ndf relay account add {name} で登録し直す",
    NOT_LOCAL: "設定ディレクトリか認証・設定のファイルがアカウントの外を指すか、ほかの名前と同じ実体。独立したファイルに戻す",
    "auth_overridden": "設定か環境に、登録先の OAuth より上に来る認証か既定でない接続先がある。その項目を外す",
    "auth_unresolved": "認証の上書きを確かめる設定が読めないか、値が解けない。その設定を直す",
    "not_registered": "登録が無いか account.json が読めない。ndf relay account add {name} で登録し直す",
    "needs_relogin": "登録し直しが要る `needs_relogin` が立っている（登録し直しの途中で止まったか、認証が取り消された）。ndf relay account add {name} で登録し直す",
    "projects_not_shared": "アカウントの projects が共有の projects でない実体か、付け替えても共有の projects を指さない。中身を共有側へ移して消すか、共有の projects を直す",
    "projects_unwritable": "アカウントの projects（共有の projects）へ書けない。会話の記録が残らない。共有の projects の権限を直す",
    "lock_timeout": "アカウントの排他を取れない（別のレーンが用意か書き戻しの途中）",
    "refresh_busy": "トークンの更新を待つ期限までに、更新が終わらないか、アカウントの排他を取り直せない。認証ファイルを読まずに見送る",
    "io_error": "アカウントの設定ディレクトリへ書けない（symlink・共有側の作成・権限の補正）",
    "reregistered": "起動した後に登録し直された。新しい登録へは書き戻さない",
    "same_file": "共有側とアカウントの .claude.json が同じファイル。同期しない",
    "shared_unreadable": "共有側の .claude.json が JSON の object でない。同期しない",
    "lock_busy": ".claude.json の排他を取れない。次の同期でそろえる",
    "write_failed": ".claude.json を書けない。次の同期でそろえる",
    "lease_lost": "使用の届けが無い（消された）。子を起動しない",
    "refresh_error": "トークンを更新できない（通信の失敗か、更新の API の一時の失敗）。今の認証ファイルは変えていない。通信を確かめる",
    "refresh_rejected": "トークンの更新が断られた。今の認証ファイルは変えていない。ndf relay account add {name} で登録し直す",
    "refresh_unsaved": "更新した資格情報を書けない（空き容量か権限）。それを直し、ndf relay account add {name} で登録し直す",
    "refresh_stale": "トークンの期限が近いのに、更新の排他をほかが持つか保留の更新を当てられず、更新できない",
    "file_gone": "ファイルへ移した認証ファイルが無い（claude が自分で更新すると Keychain へ戻る）。会話を終えてから ndf relay account to-file {name} --yes で移し直す",
    "child_unknown": "子のプロセスの開始時刻を読めない。子を起動しない",
}


def is_local(item: str) -> bool:
    """アカウント固有の項目か（symlink にしない）。"""
    return item in LOCAL_NAMES or item.startswith(LOCAL_PREFIXES)


@dataclass
class Links:
    """`link_shared` の結果。`skipped` は同じ名前の実体があって飛ばした項目、`local_only` は共有側に無く
    アカウント側にだけある実体の名前。`projects_shared` はアカウント側の `projects` が共有側と同じ実体か。"""

    added: int = 0
    skipped: list[str] = field(default_factory=list)
    local_only: list[str] = field(default_factory=list)
    projects_shared: bool = False


@dataclass
class Local:
    """`check_local` が確かめた実体。以後の読み書きはこのパスだけを使い、名前を解き直さない。

    `ids` は項目ごとの `(st_dev, st_ino)`（無ければ None）。キーはファイルの名前と `dir`・`config`・`shared`。"""

    account: Path
    config: Path
    shared: Path
    ids: dict[str, Optional[tuple[int, int]]]


class Launch(NamedTuple):
    """子が実際に受け取る環境・作業ディレクトリ・起動引数（`effective_env` に渡す 3 つ）。"""

    env: Mapping[str, str]
    cwd: Path
    argv: Sequence[str]


@dataclass
class Checked:
    """`check_account` の成功の返り。`resolved` は判定に使った `effective_env` の結果。"""

    local: Local
    resolved: Resolved


class Refused(str):
    """`check_account` の失敗の返り。値は理由の符号（`str` として比べられる）。

    `items` は判定に当たった項目名（値を含まない）、`stamps` はその判定に使った源の `stat_stamp`
    （アカウント側の設定ファイル。`effective_env` まで進んだときはその `Resolved.stamps` も）。資格情報の源のスタンプは
    `ready` が `credential_stamps` で取って足す。`ready` の `Probe.stamps` が失敗でも判定に使った `stamps` を持てるように、
    設定を読み直さずに渡す。"""

    items: list[str]
    stamps: dict[str, Optional[tuple]]

    def __new__(cls, reason: str, items: Sequence[str] = (), stamps: Optional[Mapping[str, Optional[tuple]]] = None) -> "Refused":
        self = super().__new__(cls, reason)
        self.items = list(items)
        self.stamps = dict(stamps) if stamps is not None else {}
        return self


class _Outside(Exception):
    """実体がアカウントの設定ディレクトリの外にある・確かめた実体と違う。"""


# ---------------------------------------------------------------- symlink


def _ensure_shared(shared: Path) -> None:
    """共有側に `projects` と `settings.json` が無ければ作る（無いまま起動すると claude がアカウント側に実体を作る）。"""
    shared.mkdir(parents=True, exist_ok=True)
    p = shared / "projects"
    if not os.path.lexists(p):
        os.makedirs(p, 0o700, exist_ok=True)  # 別のアカウントの初回の起動が先に作ったら、その項目を使う
    s = shared / "settings.json"
    if not os.path.lexists(s):
        try:
            fd = os.open(s, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:  # noqa: NDF401 ファイル: 別のアカウントの初回の起動が先に作った。その項目を使う
            return
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("{}\n")


def _relink(target: Path, p: Path) -> None:
    """一時の名前 `<項目>.<pid>.link` に張ってから置き換える。失敗したら一時の名前を消して上げる。

    中断した付け替えが残した一時の名前（`<項目>.<数字>.link` の symlink）は、先に消して作り直す。実体は消さない。"""
    for old in p.parent.glob(f"{glob.escape(p.name)}.*.link"):
        pid = old.name[len(p.name) + 1 : -len(".link")]
        if pid.isascii() and pid.isdigit() and old.is_symlink():
            os.unlink(old)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.link")
    os.symlink(target, tmp)
    try:
        os.replace(tmp, p)
    except OSError:
        os.unlink(tmp)
        raise


def link_shared(shared: Path, account: Path) -> Links:
    """共有の設定ディレクトリの直下の項目のうち、アカウント固有でないものをアカウント側の symlink にする。

    呼ぶ側がアカウントの排他を持つ。無ければ作り、参照先の違う symlink は付け替え、実体は飛ばす。`OSError` はそのまま上げる。"""
    shared = Path(os.path.abspath(shared))
    _ensure_shared(shared)
    out = Links()
    for item in sorted(os.listdir(shared)):
        if is_local(item):
            continue
        target, p = shared / item, account / item
        if not os.path.lexists(p):
            os.symlink(target, p)
            out.added += 1
        elif p.is_symlink():
            if Path(os.readlink(p)) != target:
                _relink(target, p)
                out.added += 1
        else:
            out.skipped.append(item)
    for item in sorted(os.listdir(account)):
        p = account / item
        if not is_local(item) and not p.is_symlink() and not os.path.lexists(shared / item):
            out.local_only.append(item)
    proj = account / "projects"
    out.projects_shared = proj.is_dir() and os.path.realpath(proj) == os.path.realpath(shared / "projects")
    return out


def planned_links(shared: Path, account: Path) -> dict[str, Path]:
    """書かずに、`link_shared` の後に `projects`・`settings.json` が解ける先（アカウント側が実体ならその実体）。"""
    out = {}
    for item in ("projects", "settings.json"):
        p = account / item
        out[item] = p if os.path.lexists(p) and not p.is_symlink() else shared / item
    return out


# ---------------------------------------------------------------- 設定ファイルの解決


def config_file(config_dir: Path, named: bool) -> Path:
    """Claude Code が実際に読む設定ファイル。`<config_dir>/.config.json` があればそれ、無ければ
    `named`（設定ディレクトリが変数で指定されている）なら `<config_dir>/.claude.json`、偽なら `~/.claude.json`。"""
    legacy = config_dir / LEGACY_CONFIG_FILE
    if os.path.lexists(legacy):
        return legacy
    return config_dir / reg.CONFIG_FILE if named else Path.home() / reg.CONFIG_FILE


def shared_config_file(environ: Mapping[str, str]) -> Path:
    """共有側の設定ファイル。`environ` は子の環境を重ねる前の親の環境。"""
    if "NDF_SHARED_CONFIG_DIR" in environ:
        named = bool(environ["NDF_SHARED_CONFIG_DIR"])
    else:
        named = bool(environ.get("CLAUDE_CONFIG_DIR"))
    return config_file(reg.shared_config_dir(environ), named)


# ---------------------------------------------------------------- 実体の確かめ


def _own_file(path: Path, parent: Path) -> Optional[tuple[int, int]]:
    """アカウント固有のファイルの `(st_dev, st_ino)`。無ければ None。symlink・ハードリンク・外を指すなら `_Outside`。"""
    try:
        st = os.lstat(path)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無いファイルは確かめる実体が無い（ids に None を入れる）
        return None
    except OSError:
        raise _Outside from None
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or Path(os.path.realpath(path)).parent != parent:
        raise _Outside
    return (st.st_dev, st.st_ino)


def _local(store: Path, account: Path, shared_file: Path) -> Local:
    root = Path(os.path.realpath(store))
    real = root / account.name
    try:
        st = os.lstat(account)
    except OSError:
        raise _Outside from None
    if not stat.S_ISDIR(st.st_mode) or Path(os.path.realpath(account)) != real:
        raise _Outside
    config = config_file(real, True)
    ids: dict[str, Optional[tuple[int, int]]] = {"dir": (st.st_dev, st.st_ino)}
    for key, path in (
        (reg.CRED_FILE, real / reg.CRED_FILE),
        ("config", config),
        *((n, real / n) for n in (reg.BASE_FILE, reg.BASE_NEXT_FILE, reg.PENDING_FILE)),
    ):
        ids[key] = _own_file(path, real)
    shared = Path(os.path.realpath(shared_file))
    if shared == root or root in shared.parents:
        raise _Outside
    try:
        sst = os.lstat(shared)
    except FileNotFoundError:
        ids["shared"] = None
    except OSError:
        raise _Outside from None
    else:
        sid = (sst.st_dev, sst.st_ino)
        if not stat.S_ISREG(sst.st_mode) or sst.st_nlink != 1 or sid in ids.values():
            raise _Outside
        ids["shared"] = sid
    return Local(account=real, config=config, shared=shared, ids=ids)


def check_local(store: Path, account: Path, shared_file: Path) -> Union[Local, str]:
    """実体の確かめだけを行う（読まない・書かない）。通れば `Local`、外れれば `not_account_local`。"""
    try:
        return _local(store, account, shared_file)
    except _Outside:
        return NOT_LOCAL


def _read_fixed(local: Local, key: str, path: Path) -> Any:
    """`Local` の固定したパスを開いて JSON を読む。無ければ None、壊れていれば `...`。

    リンク・通常のファイルでない・開いたファイルの `(st_dev, st_ino)` が `Local` と違えば `_Outside`（確かめの後に置き換えられた）。"""
    try:
        fd, st = open_regular_stat(path)
    except StatError:  # 開いた記述子の状態を取れない失敗は、実体の違いでなく呼び手へ返す（従来どおり）
        raise
    except FileNotFoundError:
        if local.ids.get(key) is not None:
            raise _Outside from None
        return None
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.EINVAL):  # リンクと、通常のファイルでないもの
            raise _Outside from None
        return ...
    with os.fdopen(fd, "rb") as f:
        if (st.st_dev, st.st_ino) != local.ids.get(key):
            raise _Outside
        try:
            return json.loads(f.read().decode("utf-8"))
        except (OSError, ValueError):  # noqa: NDF401 ファイル: 壊れた認証・設定のファイルは呼び手が理由の符号にする
            return ...


def config_person(local: Local, old_ok: bool = False) -> Union[reg.Identity, str]:
    """設定ファイルの `oauthAccount` の本人（メールアドレス・組織の ID・組織名）。旧形式なら `old_config`（`old_ok` なら旧形式の
    `.config.json` からも読む）、JSON の object でなければ `account_unreadable`、`oauthAccount` かメールアドレスが無ければ
    `identity_mismatch`、実体が外れれば `not_account_local`。"""
    if local.config.name != reg.CONFIG_FILE and not old_ok:
        return "old_config"
    try:
        data = _read_fixed(local, "config", local.config)
    except _Outside:
        return NOT_LOCAL
    if not isinstance(data, dict):
        return "account_unreadable"
    who = data.get("oauthAccount")
    if not isinstance(who, dict):
        return "identity_mismatch"
    email, org_id, org_name = (who.get(k) for k in ("emailAddress", "organizationUuid", "organizationName"))
    return reg.Identity(*(v if isinstance(v, str) else "" for v in (email, org_id, org_name)))


def check_config(local: Local, registered: reg.Account) -> Optional[str]:
    """設定ファイルの形式と本人の確かめ（`config_person`）。メールアドレスと組織（登録に組織が無ければメールアドレスだけ）が
    登録と違えば `identity_mismatch`。"""
    who = config_person(local)
    if isinstance(who, str):
        return who
    if not who.email or who.email != registered.email or (registered.org_id and who.org_id != registered.org_id):
        return "identity_mismatch"
    return None


def _check_credentials(local: Local, target: account_files.Target, ends: Optional[list[float]] = None) -> Optional[str]:
    """資格情報で起動できるかの理由の符号（起動できれば None）。`ends` を渡すと、読めた資格情報のリフレッシュトークンで
    更新できる最後の時刻（`refresh_end`）を足す。保留のファイルがあれば足さない（`refresh_until` と同じく、書き戻せば使える
    登録を古い期限で外さない）。macOS のラッパーは、この値で再登録の判定を行い、期限のためだけに項目を読み直さない。"""
    got = account_files.read_auth(local, target)  # 保存先（Linux は認証ファイル、macOS は Keychain の項目）の関数で読む
    seen = got[0].get("claudeAiOauth") if isinstance(got, tuple) else None
    if ends is not None and isinstance(seen, dict) and local.ids.get(reg.PENDING_FILE) is None:
        ends.append(refresh_end(seen))
    if got == NOT_LOCAL and not target.in_keychain and local.ids.get(reg.CRED_FILE) is None:
        return "no_credentials"  # 確かめの時点で認証ファイルが無かった（置き換えられたのではない）
    if isinstance(got, str):
        return got
    oauth = got[0].get("claudeAiOauth")
    if not isinstance(oauth, dict):
        return "no_credentials"
    if no_refresh(oauth):  # ログインが期限で終わった形（トークンがどちらも空）も、登録し直すほかない（#5215）
        return "no_refresh"
    if not account_files.filled(oauth.get("accessToken")):
        return "no_credentials"
    return None


def no_refresh(oauth: Mapping[str, Any]) -> bool:
    """`claudeAiOauth` がリフレッシュトークンを持たない（更新できず、登録し直すほかに直らない。`RELOGIN_REASONS` の `no_refresh`）。"""
    return not account_files.filled(oauth.get("refreshToken"))


def refresh_end(oauth: Mapping[str, Any]) -> float:
    """リフレッシュトークンで更新できる最後の時刻（秒）。トークンが無ければ `-inf`、期限が無ければ `inf`。"""
    if no_refresh(oauth):
        return -math.inf
    ms = oauth.get("refreshTokenExpiresAt")
    return ms / 1000 if isinstance(ms, (int, float)) and not isinstance(ms, bool) else math.inf


def refresh_dead(oauth: Mapping[str, Any], at: float) -> bool:
    """リフレッシュトークンで更新できない（無いか、`refreshTokenExpiresAt` を過ぎた）。待っても直らない（再ログインの判定の 1 か所）。"""
    return refresh_end(oauth) <= at


def refresh_until(store: Path, name: str, environ: Mapping[str, str]) -> Optional[float]:
    """登録 `name` の資格情報の `refresh_end`。判定できなければ None（再登録が要るとしない）。

    資格情報は、起動の前の確かめと取得と同じく `read_auth` で読む（Linux は実体を確かめて固定した記述子から読み、symlink・
    ハードリンクの先は読まない。macOS は Keychain の項目を読む）。保留のファイルがあれば読まずに None を返す。取得と起動の前の確かめは、保留を
    書き戻してから判定するので、古い認証ファイルの期限切れを理由に、書き戻せば使える登録を外さない（#5215）。
    """
    target = account_files.Target(store, name, environ)
    local = check_local(store, Path(target.config_dir), shared_config_file(environ))
    if isinstance(local, str) or local.ids.get(reg.PENDING_FILE) is not None:
        return None
    auth = read_auth(local, target)
    oauth = auth[0].get("claudeAiOauth") if isinstance(auth, tuple) else None
    return refresh_end(oauth) if isinstance(oauth, dict) else None


def login_ended(auth: Union[tuple[dict[str, Any], os.stat_result], str], at: float) -> bool:
    """`read_auth` の返りの `claudeAiOauth` が更新できない形か（Claude Code がリフレッシュトークンの期限切れでログインを終えると、
    トークンが空・`expiresAt` が 0・`loginEnded` が `time_limit` になる。#5215 の決定 12）。"""
    o = auth[0].get("claudeAiOauth") if isinstance(auth, tuple) else None
    return isinstance(o, dict) and refresh_dead(o, at)


def login_usable(auth: Union[tuple[dict[str, Any], os.stat_result], str], at: float) -> bool:
    """`read_auth` の返りが使えるログインを持つか（アクセストークンがあり、リフレッシュトークンで更新できる）。"""
    o = auth[0].get("claudeAiOauth") if isinstance(auth, tuple) else None
    return isinstance(o, dict) and account_files.filled(o.get("accessToken")) and not refresh_dead(o, at)


PENDING_HELD = "held_pending"  # `settled_local` が保留の書き戻しを始めなかった（書き込みのゲートが通さない）


class WriteGate(Protocol):
    """保留の書き戻しを始めてよいかのゲート（一覧の取得の期限のあるゲート。`accounts.FetchGate`）。"""

    def begin_write(self) -> bool: ...

    def end_write(self) -> None: ...


class Settled(NamedTuple):
    """`settle_pending` の結果。`local` は保留を当てた後の実体、`applied` は `account_files.apply_pending_read` の結果。"""

    local: Local
    applied: account_files.Applied


def settle_pending(
    store: Path, account: Path, generation: str, shared_file: Path, target: account_files.Target, gate: Optional[WriteGate] = None
) -> Union[Settled, str]:
    """実体を確かめ（`check_local`）、同じ世代の保留の更新を当て（`apply_pending_read`）、書き戻したら実体を取り直す。登録の排他の中で呼ぶ。

    一覧の取得（`accounts._ready`）と `account add` の登録し直しの判定（`account_relogin`）が共有する手順。`target` は資格情報の
    保存先の対象。`gate` を渡すと、保留があるときは書き戻しの前に `begin_write` を通し、通らなければ書き戻さずに `PENDING_HELD`。
    返りは `Settled` か理由の符号（`not_account_local`・`kept`・`stuck`・`PENDING_HELD`）。当てずに残した保留（`unwritable`・
    `untrusted`）は `Settled.applied` が持つ。"""
    local = check_local(store, account, shared_file)
    if isinstance(local, str):
        return local
    if local.ids.get(reg.PENDING_FILE) is None:
        gate = None  # 保留が無ければ書き戻さないので、ゲートを通さない
    if gate is not None and not gate.begin_write():
        return PENDING_HELD
    try:
        applied = apply_pending_read(generation, local, target)
    finally:
        if gate is not None:
            gate.end_write()
    if applied.result in ("kept", "stuck"):
        return applied.result
    if applied.result != "written":
        return Settled(local, applied)
    again = check_local(store, account, shared_file)
    return again if isinstance(again, str) else Settled(again, applied)


def settled_local(
    store: Path, account: Path, generation: str, shared_file: Path, target: account_files.Target, gate: Optional[WriteGate] = None
) -> Union[Local, str]:
    """`settle_pending` の実体だけを返す形（`Local` か理由の符号）。"""
    got = settle_pending(store, account, generation, shared_file, target, gate)
    return got if isinstance(got, str) else got.local


class _NowKnown:
    """`keychain_file` の既定の値。その時点で引けている既定の Keychain のパスを使う。"""


NOW_KNOWN = _NowKnown()
# 判定のスタンプに使う既定の Keychain のファイル。パス・引けていない（None）・その時点で引けている値（`NOW_KNOWN`）のどれか
KeychainFile = Union[Path, None, _NowKnown]


def known_keychain_file() -> Optional[Path]:
    """macOS で、今引けている既定の Keychain のパス（`security` を打たない）。Linux と、まだ引けていなければ None。"""
    return keychain.known_default_keychain_path() if account_files.keeps_in_keychain() else None


def credential_stamps(account: Path, keychain_file: KeychainFile = NOW_KNOWN) -> dict[str, Optional[tuple]]:
    """資格情報の源のスタンプ。Linux は認証ファイル、macOS は既定の Keychain のファイル（引けていなければ空で、読み直しは時刻だけで決まる）。

    macOS のパスは引けている値だけを使い、ここでは `security` を打たない。引くのは `look_up_keychain_path` で、
    `launch_inputs.Reader` が候補の判定と並べて打つ（判定の中で引くと、パスの待ちと項目の読み取りの待ちが重なる）。
    `keychain_file` を渡せば、その値を使う。見回りは始めに 1 回だけ読んだ値を全候補へ渡し、途中で引けたパスは次の判定から使う。"""
    if not account_files.in_keychain(account):
        cred = account / reg.CRED_FILE
        return {str(cred): stat_stamp(cred)}
    path = keychain.known_default_keychain_path() if isinstance(keychain_file, _NowKnown) else keychain_file
    return {} if path is None else {str(path): stat_stamp(path)}


def claim_keychain_lookup() -> bool:
    """macOS で既定の Keychain のパスを引く時期なら、引いている途中として記録して真を返す（真なら `look_up_keychain_path` を打つ）。

    まだ引けておらず、前の失敗から `relay.keychain-recheck` を過ぎ、ほかに引いている途中でないときだけ真。"""
    return account_files.keeps_in_keychain() and keychain.claim_default_lookup(limits.seconds(RECHECK_LIMIT))


def look_up_keychain_path() -> None:
    """既定の Keychain のパスを引いて持つ（引けた値はプロセスの間、失敗は `relay.keychain-recheck` の間使い回す）。"""
    keychain.default_keychain_path(limits.seconds(account_files.QUIET_LIMIT), limits.seconds(RECHECK_LIMIT))


def check_account(
    store: Path,
    registered: reg.Account,
    shared: Path,
    shared_file: Path,
    launch: Launch,
    target: account_files.Target,
) -> Union[Checked, str]:
    """起動の前の確かめ（読むだけ）。実体 → 認証ファイル → 設定ファイルの形式と本人 → 認証の上書きの順に見る。

    `shared_file` は親の環境から解いた共有側の設定ファイル、`launch` は子が受け取る環境・作業ディレクトリ・起動引数。通れば `Checked`、
    使えなければ最初に外れた理由の符号を `Refused`（`str`）で返す。`Refused` は判定に当たった項目名と使った源の `stamps` を持つ。
    アカウントの設定ディレクトリは `target`（保存先の対象）が指す。"""
    where = _Where(store, target.name, Path(target.config_dir), shared, shared_file, target)
    return _account_checked(where, registered, launch)


def _account_checked(w: _Where, registered: reg.Account, launch: Launch, ends: Optional[list[float]] = None) -> Union[Checked, str]:
    """`check_account` の本体。`ends` は `_check_credentials` へ渡す（`ready` が同じ読み取りから期限を得る）。"""
    store, shared, shared_file, target = w.store, w.shared, w.shared_file, w.target
    account = Path(target.config_dir)
    # 資格情報の源のスタンプは `ready` の `_probe_stamps` が取る。起動の直前の `prepare` は判定を使い回さないので、
    # ここで取ると macOS で既定の Keychain のパスを引く `security` を余分に起動するだけになる
    own = {str(config_file(account, True)): stat_stamp(config_file(account, True))}
    local = check_local(store, account, shared_file)
    if isinstance(local, str):
        return Refused(local, stamps=own)
    reason = _check_credentials(local, target, ends) or check_config(local, registered)
    if reason:
        return Refused(reason, stamps=own)
    resolved = effective_env(launch.env, account, launch.cwd, launch.argv, planned_links(shared, account)["settings.json"])
    judged, items = _judge(resolved)
    return Refused(judged, items, {**own, **resolved.stamps}) if judged else Checked(local, resolved)


# ---------------------------------------------------------------- 用意・書き戻しの型


@dataclass
class Prepared:
    """`prepare` の返り。`generation`・`lease` は `settle`（と `attach`・`release`）へ渡す。`resolved` は判定に使った実効値。"""

    ok: bool
    reason: Optional[str]
    config_dir: Path
    links: Links = field(default_factory=Links)
    sync: Optional[str] = None
    generation: str = ""
    resolved: Optional[Resolved] = None
    lease: Optional[str] = None


@dataclass
class Probe:
    """`ready` の返り。`reason` は None（起動できる）か理由の符号。`stamps` はその判定に使った源の `stat`（成功でも失敗でも）。
    `end` は同じ読み取りで得たリフレッシュトークンで更新できる最後の時刻（`refresh_until` と同じ値。判定できなければ None）。"""

    name: str
    reason: Optional[str]
    stamps: dict[str, Optional[tuple]]
    end: Optional[float] = None


class _Where(NamedTuple):
    """1 つの名前の用意に使う場所（共有の設定ディレクトリと、親の環境から 1 回だけ解いた共有側の設定ファイル）。"""

    store: Path
    name: str
    account: Path
    shared: Path
    shared_file: Path
    target: account_files.Target


def _where(store: Path, name: str, environ: Mapping[str, str]) -> _Where:
    target = account_files.Target(store, name, environ)
    return _Where(store, name, Path(target.config_dir), reg.shared_config_dir(environ), shared_config_file(environ), target)


def load_or_none(store: Path, name: str) -> Optional[reg.Account]:
    """登録を読む。壊れた登録は、登録が無いとして None を返す（理由の符号 not_registered）。"""
    try:
        return reg.load(store, name)
    except reg.AccountError:  # noqa: NDF401 ファイル: 壊れた登録は登録が無いとして飛ばす
        return None


# ---------------------------------------------------------------- ready


def _probe_stamps(account: Path, keychain_file: KeychainFile) -> dict[str, Optional[tuple]]:
    """判定に使う源の `stamps`。`account.json`・資格情報の源・設定ファイルの `stat` と、`projects`・`settings.json` の `lstat` と `stat`。"""
    out = {str(p): stat_stamp(p) for p in (account / reg.ACCOUNT_FILE, config_file(account, True))}
    out.update(credential_stamps(account, keychain_file))
    for item in ("projects", "settings.json"):
        p = account / item
        out[f"{p} (lstat)"] = _of(os.lstat(p)) if os.path.lexists(p) else None
        out[str(p)] = stat_stamp(p)
    return out


def _projects_shared(shared: Path, account: Path) -> bool:
    """`link_shared` の後に `projects` が共有側の `projects` を指すか（書かずに比べる。共有側に無ければ作られるので真）。"""
    planned = planned_links(shared, account)["projects"]
    return planned == shared / "projects" or os.path.realpath(planned) == os.path.realpath(shared / "projects")


def ready(store: Path, name: str, environ: Mapping[str, str], launch: Launch, keychain_file: KeychainFile = NOW_KNOWN) -> Probe:
    """排他を取らず、書かずに `check_account` と `projects` の比べを行う（子を止める前の替え先の確かめ）。

    `environ` はラッパーが受け取った親の環境、`launch` は子が受け取る環境・作業ディレクトリ・起動引数。
    `keychain_file` はスタンプに使う既定の Keychain のファイル（`credential_stamps`）。"""
    w = _where(store, name, environ)
    stamps = _probe_stamps(w.account, keychain_file)
    registered = load_or_none(store, name)
    if registered is None:
        return Probe(name, "not_registered", stamps)
    ends: list[float] = []
    got = _account_checked(w, registered, launch, ends)
    end = ends[0] if ends else None
    if isinstance(got, str):  # 失敗の返りは `Refused`（判定に使った源の `stamps` を持つ）
        return Probe(name, str(got), {**stamps, **getattr(got, "stamps", {})}, end)
    stamps.update(got.resolved.stamps)
    return Probe(name, None if _projects_shared(w.shared, w.account) else "projects_not_shared", stamps, end)


# ---------------------------------------------------------------- 起動の関所


# fd から 1 バイトを読み、b"1" なら起動の知らせの書き口に FD_CLOEXEC を立てて同じ pid のまま argv になる。
# EOF かほかの値なら起動せずに 125、execvp の失敗は errno を書いて 127。設定ディレクトリも環境の値も読まない
GATE_CODE = """import os, sys
fd, sfd, argv = int(sys.argv[1]), int(sys.argv[2]), sys.argv[3:]
go = os.read(fd, 1)
os.close(fd)
if go != b"1":
    os._exit(125)
os.set_inheritable(sfd, False)
try:
    os.execvp(argv[0], argv)
except OSError as exc:
    os.write(sfd, str(exc.errno).encode())
    os._exit(127)
"""


def gated(argv: Sequence[str], fd: int, status_fd: int) -> list[str]:
    """子の起動引数を関所で包む。`fd` は開ける 1 バイトの読み口、`status_fd` は起動の知らせの書き口。"""
    return [sys.executable, "-I", "-c", GATE_CODE, str(fd), str(status_fd), *argv]


# ---------------------------------------------------------------- prepare・settle


def _refused(w: _Where, reason: str, links: Optional[Links] = None) -> Prepared:
    return Prepared(False, reason, w.account, links or Links())


def _checked(w: _Where, registered: reg.Account, launch: Launch) -> Union[Checked, str]:
    """保留の更新を当ててから確かめる。`RELOGIN_REASONS` なら `needs_relogin` を立てる（書けなくても理由は変えない）。

    保留のファイルがあるときだけ、当てる前に実体を確かめる。当てた後の実体は `check_account` が確かめる。"""
    if os.path.lexists(w.account / reg.PENDING_FILE):
        local = check_local(w.store, w.account, w.shared_file)
        if not isinstance(local, str):
            apply_pending(registered.generation, local, w.target)
    got = check_account(w.store, registered, w.shared, w.shared_file, launch, w.target)
    if isinstance(got, str) and got in RELOGIN_REASONS:
        with suppress(reg.AccountError, OSError):  # noqa: NDF402 ファイル: `needs_relogin` を書けなくても起動は同じ理由で飛ばす（次の起動で試す）
            reg.mark_relogin(w.store, w.name)
    return got


def _prepare_once(w: _Where, launch: Launch, found: Optional[float]) -> Optional[Prepared]:
    """登録の排他を取って 1 回試す。更新の途中でありうれば（`account_files.refresh_wait`）、何も読み書きせずに None（放して待つ）。

    更新を待ち始めた後（`found` がある）は、登録の排他の待ちも、待つ期限（見つけてから `account_files.refresh_hold`）までの
    残りで打ち切り、取れなければ認証ファイルを読まずに `refresh_busy` で見送る。期限の後の扱いは、排他を取り直して確かめた
    時点の状態で決める（その時点で更新の排他が消えていれば、この候補で続ける）。NDF の更新がその時点でもまだ終わらなければ、
    認証ファイルを読まずに `refresh_busy` で見送る。"""
    wait = None if found is None else max(0.0, found + account_files.refresh_hold() - time.monotonic())
    try:
        with reg.locked(w.store, w.name, wait=wait):
            state = account_files.refresh_wait(w.account, w.store, w.name, found)
            if state is account_files.RefreshWait.WAIT:
                return None
            if state is account_files.RefreshWait.GIVE_UP:
                return _refused(w, "refresh_busy")
            return _prepare_locked(w, launch)
    except reg.AccountLockTimeout:  # 排他を取れなければ起動を飛ばして次の候補へ
        return _refused(w, "lock_timeout" if found is None else "refresh_busy")


def _prepare_locked(w: _Where, launch: Launch) -> Prepared:
    reg.live_leases(w.store, w.name)  # 残骸の届けを消して進む
    registered = load_or_none(w.store, w.name)
    if registered is None:
        return _refused(w, "not_registered")
    if registered.needs_relogin:  # 固定先の起動（同じ会話の再起動・引継ぎ）も、登録し直しの途中で止まった登録を起動しない
        return _refused(w, "needs_relogin")
    got = _checked(w, registered, launch)
    if isinstance(got, str):
        return _refused(w, str(got))
    try:
        links = link_shared(w.shared, w.account)
    except OSError:
        return _refused(w, "io_error")
    if not links.projects_shared:
        return _refused(w, "projects_not_shared", links)
    sync = sync_config(got.local)
    if sync == NOT_LOCAL:
        return _refused(w, NOT_LOCAL, links)
    try:
        reg.secure(w.store, w.name)
        lease = new_lease(w.store, w.name, registered.generation)
    except OSError:
        return _refused(w, "io_error", links)
    return Prepared(True, None, w.account, links, sync, registered.generation, got.resolved, lease)


def prepare(store: Path, name: str, environ: Mapping[str, str], launch: Launch) -> Prepared:
    """アカウントの排他の中で、保留の更新 → 確かめ → symlink → 同期 → 権限 → 使用の届け（`starting`）の順に用意する。

    更新の排他（`.oauth_refresh.lock`）にオーナーがありうる間は、登録の排他を放して 0.1 秒おきに初めからやり直す。待ち方と
    上限はオーナーで分ける（`account_files.refresh_wait`）。"""
    w = _where(store, name, environ)
    found: Optional[float] = None
    while True:
        got = _prepare_once(w, launch, found)
        if got is not None:
            return got
        if found is None:
            found = time.monotonic()
        time.sleep(0.1)


def relink(store: Path, name: str, environ: Mapping[str, str]) -> Optional[str]:
    """アカウントの排他の中で共有の項目への symlink を `link_shared` で付け替え、`projects` が共有の `projects` で書けるかを確かめる。

    `ndf run` が子を起動する前に打つ（その道は `prepare` を通らない）。`projects` がリンク切れのままだと、子は会話の記録を書けずに
    動き続け、動いている子を止まりと誤った（#6383）。使えなければ理由の符号（`lock_timeout`・`io_error`・`projects_not_shared`・
    `projects_unwritable`）、使えれば None。"""
    w = _where(store, name, environ)
    try:
        with reg.locked(store, name):
            links = link_shared(w.shared, w.account)
    except reg.AccountLockTimeout:  # noqa: NDF401 ファイル: 排他を取れなければこのアカウントを飛ばす（呼び手が理由を出して次の候補へ）
        return "lock_timeout"
    except OSError:  # noqa: NDF401 ファイル: 付け替えられなければこのアカウントを飛ばす（呼び手が理由を出して次の候補へ）
        return "io_error"
    if not links.projects_shared:
        return "projects_not_shared"
    return None if os.access(w.account / "projects", os.W_OK | os.X_OK) else "projects_unwritable"


def _settle_locked(w: _Where, generation: str) -> Optional[str]:
    registered = load_or_none(w.store, w.name)
    if registered is None or registered.generation != generation:
        return "reregistered"
    local = check_local(w.store, w.account, w.shared_file)
    if isinstance(local, str):
        return local
    return check_config(local, registered) or sync_config(local)


def settle(store: Path, name: str, environ: Mapping[str, str], generation: str, lease: Optional[str]) -> Optional[str]:
    """子の終わりの書き戻し。排他の中で世代と実体と本人を確かめ直してから同期し、どの場合も最後に使用の届けを消す。

    書き戻せなければ理由の符号（`reregistered`・`not_account_local`・`old_config`・`identity_mismatch`・
    `account_unreadable` と `sync_config` の符号・`lock_timeout`）。"""
    w = _where(store, name, environ)
    try:
        with reg.locked(store, name):
            try:
                return _settle_locked(w, generation)
            finally:
                drop_lease(store, name, lease)
    except reg.AccountLockTimeout:  # 書き戻せなければ次の起動の前の同期でそろえる
        drop_lease(store, name, lease)  # 子は終わっている。届けを残すと再登録・削除・更新が止まり続ける
        return "lock_timeout"
