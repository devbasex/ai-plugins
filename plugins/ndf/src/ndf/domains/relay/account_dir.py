"""登録済みアカウントの設定ディレクトリの起動の前の確かめと、共有の項目への symlink（#3604 #3864）。

- symlink の参照先は共有の設定ディレクトリの直下の項目（`<共有>/<項目>`）だけにし、認証ファイルを対象から外す（I1）
- アカウント側の実体の項目を上書き・移動・削除しない（I2）
- 起動の前に、実体がそのアカウントの設定ディレクトリにあること・認証ファイルと設定ファイルの本人・認証の上書きを
  確かめ、外れれば理由の符号を返す（決定 3）。確かめは読むだけで書かない
- トークン・キー・ヘッダー・`apiKeyHelper` の値を、返り・理由の文・例外の文に入れない（I5）。項目名と出所だけを返す
- 用意（`prepare`）は排他の中で保留の更新の当て直し → 確かめ → symlink → `.claude.json` の同期 → 使用の届けの順に行い、
  書き戻し（`settle`）は排他の中で確かめ直してから同期し、使用の届けを消す。届けのある間、登録・削除は止まる（I10）

同期の本体は `account_sync`、認証ファイルと保留の更新の読み書きは `account_files`、使用の届けは `account_lease` にある
（行数の上限のため分けた）。
ここから同じ名前で引ける。

10 系の `scripts/lib/claude_account_dir.py` の symlink の作りを移し、確かめと認証の上書きを足した。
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

from ndf.contracts import facts
from ndf.domains.relay import account_files, claude_args, key_helper
from ndf.domains.relay import account_registry as reg

# 同期・認証ファイル・使用の届けの部品を同じ名前で引けるようにする（詳細設計の関数の表は account_dir に置く）
from ndf.domains.relay.account_files import REFRESH_LOCK as REFRESH_LOCK
from ndf.domains.relay.account_files import apply_pending as apply_pending
from ndf.domains.relay.account_files import pin_dir as pin_dir
from ndf.domains.relay.account_files import read_auth as read_auth
from ndf.domains.relay.account_files import refresh_lock as refresh_lock
from ndf.domains.relay.account_files import replace_auth as replace_auth
from ndf.domains.relay.account_files import write_pending as write_pending
from ndf.domains.relay.account_lease import _drop_lease as _drop_lease
from ndf.domains.relay.account_lease import _new_lease as _new_lease
from ndf.domains.relay.account_lease import acquire as acquire
from ndf.domains.relay.account_lease import attach as attach
from ndf.domains.relay.account_lease import in_use as in_use
from ndf.domains.relay.account_lease import release as release
from ndf.domains.relay.account_sync import LOCK_STALE as LOCK_STALE
from ndf.domains.relay.account_sync import ONBOARDING_KEYS as ONBOARDING_KEYS
from ndf.domains.relay.account_sync import SHARED_KEYS as SHARED_KEYS
from ndf.domains.relay.account_sync import sync_config as sync_config

LEGACY_CONFIG_FILE = reg.LEGACY_CONFIG_FILE
REMOTE_SETTINGS = "remote-settings.json"  # 管理の設定をサーバーから取った写し
# 実効値の出所の名札のうち、子が受け取った環境そのものを指すもの（設定の層が出所でない）
CHILD_ENV = "子の環境"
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
)
DEFAULT_API_URL = "https://api.anthropic.com"  # 登録済みアカウントの子に許す唯一の ANTHROPIC_BASE_URL
MANAGED_FILES = (Path("/etc/claude-code/managed-settings.json"),)
MANAGED_DIR = Path("/etc/claude-code/managed-settings.d")
# account-drop の認証の値の変数（ANTHROPIC_API_KEY・ANTHROPIC_AUTH_TOKEN・CLAUDE_CODE_OAUTH_TOKEN）
AUTH_VALUE_ENV = tuple(r["id"] for r in facts.rows("env", child="account-drop") if r.get("secret"))
PROFILE_LABEL = "Anthropic のプロファイル"

NOT_LOCAL = account_files.NOT_LOCAL
RELOGIN_REASONS = ("no_refresh", "identity_mismatch", "legacy_config")
# 理由の符号 → 画面の 1 行の文（値を含まない）
REASONS = {
    "no_credentials": "認証ファイルが無いか読めない。ndf relay account add {name} で登録し直す",
    "no_refresh": "リフレッシュトークンが空。ndf relay account add {name} で登録し直す",
    "account_unreadable": "アカウントの .claude.json が無いか壊れている。ndf relay account add {name} で登録し直す",
    "identity_mismatch": "アカウントの .claude.json の本人が登録と違う。ndf relay account add {name} で登録し直す",
    "legacy_config": "旧形式の .config.json が残っている。ndf relay account add {name} で登録し直す",
    NOT_LOCAL: "設定ディレクトリか認証・設定のファイルがアカウントの外を指すか、ほかの名前と同じ実体。独立したファイルに戻す",
    "auth_overridden": "設定か環境に、登録先の OAuth より上に来る認証か既定でない接続先がある。その項目を外す",
    "auth_unresolved": "認証の上書きを確かめる設定が読めないか、値が解けない。その設定を直す",
    "not_registered": "登録が無いか account.json が読めない。ndf relay account add {name} で登録し直す",
    "needs_relogin": "登録し直しが要る `needs_relogin` が立っている（登録し直しの途中で止まったか、認証が取り消された）。ndf relay account add {name} で登録し直す",
    "projects_not_shared": "アカウントの projects が共有の projects でない実体。中身を共有側へ移して消す",
    "lock_timeout": "アカウントの排他を取れない（別のレーンが用意か書き戻しの途中）",
    "refresh_busy": "トークンの更新を待つ期限までに、更新が終わらないか、アカウントの排他を取り直せない。認証ファイルを読まずに見送る",
    "io_error": "アカウントの設定ディレクトリへ書けない（symlink・共有側の作成・権限の補正）",
    "reregistered": "起動した後に登録し直された。新しい登録へは書き戻さない",
    "same_file": "共有側とアカウントの .claude.json が同じファイル。同期しない",
    "shared_unreadable": "共有側の .claude.json が JSON の object でない。同期しない",
    "lock_busy": ".claude.json の排他を取れない。次の同期でそろえる",
    "write_failed": ".claude.json を書けない。次の同期でそろえる",
    "lease_lost": "使用の届けが無い（消された）。子を起動しない",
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


@dataclass
class Resolved:
    """Claude Code が採用する実効値と出所。`helper` は確かめにだけ使い、画面・記録・理由の文に出さない。

    `stamps` は読んだか探した源のパスごとの `stat_stamp`（無ければ None）。
    `profile` は Anthropic の設定ディレクトリの有効なプロファイルの認証の形（無ければ None）。
    `env`（子の環境の秘密を含みうる）と `helper` は `repr` に出さない（I5）。"""

    env: dict[str, str] = field(repr=False)
    origin: dict[str, str]
    helper: Optional[str] = field(repr=False)
    helper_origin: Optional[str]
    unresolved: list[str]
    stamps: dict[str, Optional[tuple]]
    profile: Optional[str] = None
    # 確かめた設定への固定（別冊）: 設定ファイルのパス → 比べる範囲の SHA-256（読めないファイルは None）と、
    # 名前の一覧を記録する場所（`managed-settings.d`）→ その一覧。`hooks_off` は実効の設定の `disableAllHooks`、
    # `managed_only` は管理の設定の `allowManagedHooksOnly`（どちらかが真なら `--settings` の hook が働かない）
    pins: dict[str, Optional[str]] = field(default_factory=dict)
    dirs: dict[str, Optional[list[str]]] = field(default_factory=dict)
    hooks_off: bool = False
    managed_only: bool = False
    # `Extra.keys` で求めたキーの名前 → 定義する最も強い層の出所の名札。値は持たない（I5）
    key_origin: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Extra:
    """`effective_env` に追加で求めるもの（省けば何も作らない）。引数の数の上限（6）に収めるため 1 つにまとめる。

    `pin` はキーの子の検証に使う、確かめた設定への固定（`pins`・`dirs`）。`keys` はその最上位のキーを定義する
    最も強い層の出所（`key_origin`。#4000 の決定 11）。"""

    pin: bool = False
    keys: Sequence[str] = ()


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
    （アカウント側の認証ファイルと設定ファイル。`effective_env` まで進んだときはその `Resolved.stamps` も）。
    `ready` の `Probe.stamps` が失敗でも判定に使った `stamps` を持てるように、設定を読み直さずに渡す。"""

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


# ---------------------------------------------------------------- 実効値（認証の上書き）


@dataclass
class _Layer:
    label: str
    data: dict[str, Any]
    broken: bool = False
    path: Optional[Path] = None  # 読んだか探した設定ファイル（`--settings` の JSON の文字列は None）

    @property
    def has_items(self) -> bool:
        """ポリシーの項目を 1 つでも持つか（読めない管理の設定も「ある」として数える）。"""
        return self.broken or bool(self.data)


def stat_stamp(path: Union[str, Path], lstat: bool = False) -> Optional[tuple]:
    """源のスタンプ（`stat`。`lstat` なら `lstat`）。作る側（`Probe.stamps`・`Resolved.stamps`）と比べる側（`launch_inputs`）が共有する。"""
    try:
        st = os.lstat(path) if lstat else os.stat(path)
    except OSError:  # noqa: NDF401 ファイル: 無い源の stat は None で持ち、後から作られると変わる
        return None
    return _of(st)


def _of(st: os.stat_result) -> tuple:
    """更新時刻・inode・サイズに、属性の変更時刻とモードを足す（`chmod` で読めるようになった源もスタンプが変わる）。"""
    return (st.st_mtime_ns, st.st_ino, st.st_size, st.st_ctime_ns, st.st_mode)


def _layer(path: Path, label: str, stamps: dict[str, Optional[tuple]], unresolved: Optional[list[str]], need: bool = False) -> _Layer:
    """設定ファイルを 1 つ読む。読めないか JSON の object でなければ、`unresolved` を渡したときだけその名前を足す。

    `need` なら、無いことも解けないとみなす（`--settings` の指したファイル）。`stamps` と在るか無いかは同じ 1 回の `stat` から取り、
    在るか無いかが分からない（権限が無いなど）ときは読めないとみなす。"""
    try:
        st = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        stamps[str(path)] = None
        if need and unresolved is not None:
            unresolved.append(label)
        return _Layer(label, {}, broken=need, path=path)
    except OSError:
        stamps[str(path)] = None
        if unresolved is not None:
            unresolved.append(label)
        return _Layer(label, {}, broken=True, path=path)
    stamps[str(path)] = _of(st)
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        if unresolved is not None:
            unresolved.append(label)
        return _Layer(label, {}, broken=True, path=path)
    return _Layer(label, data, path=path)


def _flag(argv: Sequence[str], name: str) -> tuple[bool, Optional[str]]:
    """起動引数の `name` の値。(あるか, 値。値が欠ければ None)。同じ引数が続けば後のもの。

    `argv[0]` はコマンドの名前。`--` より後の位置引数と、ほかのオプションの値になった語は読まない（`claude_args` の表）。"""
    found, value = False, None
    for opt, v in claude_args.options(argv[1:]):
        if opt == name:
            found, value = True, v
    return found, value


def _settings_flag(argv: Sequence[str], cwd: Path, stamps: dict[str, Optional[tuple]], unresolved: list[str]) -> Optional[_Layer]:
    found, value = _flag(argv, "--settings")
    if not found:
        return None
    if not value:
        unresolved.append("--settings")
        return _Layer("--settings", {}, broken=True)
    if value.lstrip().startswith("{"):
        try:
            data = json.loads(value)
        except ValueError:
            data = None
        if not isinstance(data, dict):
            unresolved.append("--settings")
            return _Layer("--settings", {}, broken=True)
        return _Layer("--settings", data)
    path = Path(value)
    return _layer(path if path.is_absolute() else cwd / path, "--settings", stamps, unresolved, need=True)


def _sources(argv: Sequence[str], unresolved: list[str]) -> set[str]:
    found, value = _flag(argv, "--setting-sources")
    if not found:
        return {"user", "project", "local"}
    if value is None:
        unresolved.append("--setting-sources")
        return {"user", "project", "local"}
    return {s.strip() for s in value.split(",") if s.strip()}


def _env_of(layer: Optional[_Layer]) -> dict[str, str]:
    e = layer.data.get("env") if layer else None
    if not isinstance(e, dict):
        return {}
    return {k: v if isinstance(v, str) else str(v) for k, v in e.items() if isinstance(v, (str, int, float)) and not isinstance(v, bool)}


def _helper_of(layers: Sequence[Optional[_Layer]]) -> tuple[Optional[str], Optional[str]]:
    """`layers`（優先の高い順）のうち `apiKeyHelper` を定義する最上位の値と出所。空文字は無いものとする。"""
    for layer in layers:
        if layer is not None and "apiKeyHelper" in layer.data:
            v = layer.data["apiKeyHelper"]
            return (v, layer.label) if isinstance(v, str) and v else (None, None)
    return None, None


def _managed(
    config_dir: Path, files: Sequence[Path], d: Path, stamps: dict[str, Optional[tuple]], unresolved: list[str]
) -> tuple[_Layer, list[_Layer], Union[list[str], None, bool]]:
    """管理の設定の源。(サーバーから取った写し, ファイルの源を重ねる順に, `d` の読んだファイルの名前の一覧)。

    一覧は `d` が無ければ None、列挙できなければ False（固定のファイルに一覧を記録しない）。固定のファイルへはこの 1 回の列挙を
    記録する（別に列挙し直すと、その間に足されたファイルが一覧にだけ入り、読んでいない中身を helper が照らせない）。"""
    remote = _layer(config_dir / REMOTE_SETTINGS, f"管理の設定（{REMOTE_SETTINGS}）", stamps, unresolved)
    out = [_layer(f, f"管理の設定（{f.name}）", stamps, unresolved) for f in files]
    if not d.is_dir():
        stamps[str(d.parent)] = stat_stamp(d.parent)
        return remote, out, None
    stamps[str(d)] = stat_stamp(d)
    try:
        picked = key_helper.listing(d)
    except OSError:  # 在るのに列挙できない（読めない管理の設定と同じく解けない）
        label = f"管理の設定（{d.name}）"
        unresolved.append(label)
        return remote, [*out, _Layer(label, {}, broken=True)], False
    if picked is None:  # 確かめた後に消えた
        return remote, out, None
    return remote, out + [_layer(d / n, f"管理の設定（{d.name}/{n}）", stamps, unresolved) for n in picked], picked


def _profile(env: Mapping[str, str], cwd: Path, stamps: dict[str, Optional[tuple]], unresolved: list[str]) -> Optional[str]:
    """Anthropic の設定ディレクトリの有効なプロファイル（`active_config`、無ければ `default`）の認証の形。

    相対パスの `ANTHROPIC_CONFIG_DIR` は子の作業ディレクトリ `cwd` から解く（NDF 自身の作業ディレクトリでなく）。"""
    raw = env.get("ANTHROPIC_CONFIG_DIR")
    if raw and "\0" in raw:  # パスにならない（値は理由に入れない）。ファイルに触れる前に外す
        unresolved.append(PROFILE_LABEL)
        return None
    conf = cwd / raw if raw else Path.home() / ".config" / "anthropic"
    active = conf / "active_config"
    stamps[str(active)] = stat_stamp(active)
    try:
        name = active.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        name = ""
    except (OSError, ValueError):  # 読めない・UTF-8 でない（値は理由に入れない）
        unresolved.append(PROFILE_LABEL)
        return None
    if name in (".", "..") or "/" in name or "\0" in name:  # configs/ の直下のファイルの名前にならない
        unresolved.append(PROFILE_LABEL)
        return None
    layer = _layer(conf / "configs" / f"{name or 'default'}.json", PROFILE_LABEL, stamps, unresolved)
    auth = layer.data.get("authentication")
    kind = auth.get("type") if isinstance(auth, dict) else None
    return kind if isinstance(kind, str) else None


def effective_env(
    env: Mapping[str, str],
    config_dir: Path,
    cwd: Path,
    argv: Sequence[str],
    user_settings: Optional[Path] = None,
    extra: Extra = Extra(),
) -> Resolved:
    """Claude Code が採用する実効値とその出所（詳細設計の「実効値の作り方」）。ファイルを読むだけで書かない。

    `env`・`argv`・`cwd` は子が実際に受け取る環境・起動引数・作業ディレクトリ。`user_settings` は利用者の設定の解けた先
    （省けば `<config_dir>/settings.json`）。管理の設定の保存先は `MANAGED_FILES`・`MANAGED_DIR`。`extra` は追加で求めるもので、
    `pin` が真（キーの子の検証）のときだけ確かめた設定への固定の `pins`・`dirs` を作り（ほかの子では SHA-256 を求めない）、
    `keys` に渡した最上位のキーの出所を `key_origin` に入れる。"""
    stamps: dict[str, Optional[tuple]] = {}
    unresolved: list[str] = []
    remote, files, picked = _managed(config_dir, MANAGED_FILES, MANAGED_DIR, stamps, unresolved)
    flag = _settings_flag(argv, cwd, stamps, unresolved)
    sources = _sources(argv, unresolved)
    user = _layer(user_settings or config_dir / "settings.json", "利用者の設定", stamps, None) if "user" in sources else None
    project = _layer(cwd / ".claude" / "settings.json", "プロジェクトの設定", stamps, None) if "project" in sources else None
    local = _layer(cwd / ".claude" / "settings.local.json", "プロジェクトのローカルの設定", stamps, None) if "local" in sources else None
    values, origin = dict(env), dict.fromkeys(env, CHILD_ENV)
    for layer in (user, project, local, flag, *files, remote):  # 優先の低い順に重ねる
        for k, v in _env_of(layer).items():
            # プロジェクトとローカルの設定の env で Claude Code が無視する変数（STD8）は重ねない
            if (layer is project or layer is local) and k in ("CLAUDE_CONFIG_DIR", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_OAUTH_SCOPES"):
                continue
            values[k], origin[k] = v, layer.label
    strongest = _strongest(remote, files, [flag, local, project, user])
    helper, helper_origin = _helper_of(strongest)
    profile = _profile(values, cwd, stamps, unresolved)
    layers = [x for x in (user, project, local, flag, *files, remote) if x is not None]
    pins: dict[str, Optional[str]] = {}
    dirs: dict[str, Optional[list[str]]] = {}
    if extra.pin:
        pins = {str(x.path): None if x.broken else key_helper.view_sha(x.data) for x in layers if x.path is not None}
        dirs = {str(MANAGED_DIR): picked} if picked is not False else {}
    hooks_off = any(x.data.get("disableAllHooks") is True for x in layers)
    managed_only = any(x.data.get("allowManagedHooksOnly") is True for x in (*files, remote))
    keyed = _key_origins(strongest, extra.keys)
    return Resolved(values, origin, helper, helper_origin, unresolved, stamps, profile, pins, dirs, hooks_off, managed_only, keyed)


def _strongest(remote: _Layer, files: Sequence[_Layer], rest: Sequence[Optional[_Layer]]) -> list[Optional[_Layer]]:
    """最上位のキーを定義する層を、優先の高い順に返す（サーバーから取ったコピー → 管理者の設定 → ほか）。"""
    if remote.has_items:
        return [remote]
    return list(reversed(files)) if any(f.has_items for f in files) else list(rest)


def _key_origins(layers: Sequence[Optional[_Layer]], keys: Sequence[str]) -> dict[str, str]:
    """`keys` のそれぞれを定義する最も強い層の出所（名札だけ。値は持たない。I5）。"""
    found = ((k, next((x.label for x in layers if x is not None and k in x.data), None)) for k in keys)
    return {k: label for k, label in found if label is not None}


def _judge(r: Resolved) -> tuple[Optional[str], list[str]]:
    """実効値に「当たる条件」を当てる。(理由の符号か None, 項目名)。項目名は `<変数か項目>（<出所>）` で値を含まない。"""
    items = list(r.unresolved)
    unclear = bool(items)

    def tag(k: str) -> str:
        return f"{k}（{r.origin[k]}）"

    items += [tag(k) for k in AUTH_VALUE_ENV if r.env.get(k)]
    for k in reg.PROVIDER_ENV:
        on = reg.provider_on(r.env.get(k))
        if on is None:
            unclear = True
        if on is not False:
            items.append(tag(k))
    if r.helper:
        items.append(f"apiKeyHelper（{r.helper_origin}）")
    base = r.env.get("ANTHROPIC_BASE_URL")
    if base and base.rstrip("/") != DEFAULT_API_URL:
        items.append(tag("ANTHROPIC_BASE_URL"))
    items += [tag(k) for k in ("ANTHROPIC_CUSTOM_HEADERS", "ANTHROPIC_PROFILE") if r.env.get(k)]
    federation = ("ANTHROPIC_FEDERATION_RULE_ID", "ANTHROPIC_ORGANIZATION_ID")
    if all(r.env.get(k) for k in federation):
        items.append(f"{'・'.join(federation)}（{r.origin[federation[0]]}）")
    if r.profile == "oidc_federation":
        items.append(f"oidc_federation（{PROFILE_LABEL}）")
    if unclear:
        return "auth_unresolved", items
    return ("auth_overridden" if items else None), items


def auth_overrides(
    env: Mapping[str, str], config_dir: Path, cwd: Path, argv: Sequence[str], user_settings: Optional[Path] = None
) -> list[str]:
    """登録先の OAuth より上に来る認証の源と、既定でない API の接続先の項目名（値は返さない）。空なら上書きは無い。"""
    return _judge(effective_env(env, config_dir, cwd, argv, user_settings))[1]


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

    開いたファイルの `(st_dev, st_ino)` が `Local` と違えば `_Outside`（確かめの後に置き換えられた）。"""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        if local.ids.get(key) is not None:
            raise _Outside from None
        return None
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise _Outside from None
        return ...
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if (st.st_dev, st.st_ino) != local.ids.get(key):
            raise _Outside
        try:
            return json.loads(f.read().decode("utf-8"))
        except (OSError, ValueError):  # noqa: NDF401 ファイル: 壊れた認証・設定のファイルは呼び手が理由の符号にする
            return ...


def config_person(local: Local, legacy_ok: bool = False) -> Union[reg.Identity, str]:
    """設定ファイルの `oauthAccount` の本人（メールアドレス・組織の ID・組織名）。旧形式なら `legacy_config`（`legacy_ok` なら旧形式の
    `.config.json` からも読む）、JSON の object でなければ `account_unreadable`、`oauthAccount` かメールアドレスが無ければ
    `identity_mismatch`、実体が外れれば `not_account_local`。"""
    if local.config.name != reg.CONFIG_FILE and not legacy_ok:
        return "legacy_config"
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


def _check_credentials(local: Local) -> Optional[str]:
    try:
        cred = _read_fixed(local, reg.CRED_FILE, local.account / reg.CRED_FILE)
    except _Outside:
        return NOT_LOCAL
    oauth = cred.get("claudeAiOauth") if isinstance(cred, dict) else None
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
    """登録 `name` の認証ファイルの `refresh_end`。判定できなければ None（再登録が要るとしない）。

    認証ファイルは、起動の前の確かめと取得と同じく、実体を確かめて固定した記述子から読む（`check_local`・`read_auth`。
    symlink・ハードリンクの先は読まない）。保留のファイルがあれば読まずに None を返す。取得と起動の前の確かめは、保留を
    書き戻してから判定するので、古い認証ファイルの期限切れを理由に、書き戻せば使える登録を外さない（#5215）。
    """
    account = Path(os.path.abspath(reg.account_dir(store, name)))
    local = check_local(store, account, shared_config_file(environ))
    if isinstance(local, str) or local.ids.get(reg.PENDING_FILE) is not None:
        return None
    auth = read_auth(local)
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


def settled_local(store: Path, account: Path, generation: str, shared_file: Path, gate: Optional[WriteGate] = None) -> Union[Local, str]:
    """実体を確かめ（`check_local`）、同じ世代の保留の更新を当て（`apply_pending`）、書き戻したら実体を取り直す。登録の排他の中で呼ぶ。

    一覧の取得（`accounts._ready`）と `account add` の登録し直しの判定（`account_relogin`）が共有する手順。`gate` を渡すと、保留が
    あるときは書き戻しの前に `begin_write` を通し、通らなければ書き戻さずに `PENDING_HELD`。返りは `Local` か理由の符号
    （`not_account_local`・`kept`・`stuck`・`PENDING_HELD`）。"""
    local = check_local(store, account, shared_file)
    if isinstance(local, str):
        return local
    if local.ids.get(reg.PENDING_FILE) is None:
        gate = None  # 保留が無ければ書き戻さないので、ゲートを通さない
    if gate is not None and not gate.begin_write():
        return PENDING_HELD
    try:
        applied = apply_pending(generation, local)
    finally:
        if gate is not None:
            gate.end_write()
    if applied in ("kept", "stuck"):
        return applied
    return check_local(store, account, shared_file) if applied == "written" else local


def check_account(
    store: Path,
    account: Path,
    registered: reg.Account,
    shared: Path,
    shared_file: Path,
    launch: Launch,
) -> Union[Checked, str]:
    """起動の前の確かめ（読むだけ）。実体 → 認証ファイル → 設定ファイルの形式と本人 → 認証の上書きの順に見る。

    `shared_file` は親の環境から解いた共有側の設定ファイル、`launch` は子が受け取る環境・作業ディレクトリ・起動引数。通れば `Checked`、
    使えなければ最初に外れた理由の符号を `Refused`（`str`）で返す。`Refused` は判定に当たった項目名と使った源の `stamps` を持つ。"""
    own = {str(p): stat_stamp(p) for p in (account / reg.CRED_FILE, config_file(account, True))}
    local = check_local(store, account, shared_file)
    if isinstance(local, str):
        return Refused(local, stamps=own)
    reason = _check_credentials(local) or check_config(local, registered)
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
    """`ready` の返り。`reason` は None（起動できる）か理由の符号。`stamps` はその判定に使った源の `stat`（成功でも失敗でも）。"""

    name: str
    reason: Optional[str]
    stamps: dict[str, Optional[tuple]]


class _Where(NamedTuple):
    """1 つの名前の用意に使う場所（共有の設定ディレクトリと、親の環境から 1 回だけ解いた共有側の設定ファイル）。"""

    store: Path
    name: str
    account: Path
    shared: Path
    shared_file: Path


def _where(store: Path, name: str, environ: Mapping[str, str]) -> _Where:
    account = Path(os.path.abspath(reg.account_dir(store, name)))
    return _Where(store, name, account, reg.shared_config_dir(environ), shared_config_file(environ))


def _registered(store: Path, name: str) -> Optional[reg.Account]:
    try:
        return reg.load(store, name)
    except reg.AccountError:  # noqa: NDF401 ファイル: 壊れた登録は登録が無いとして飛ばす（理由の符号 not_registered）
        return None


# ---------------------------------------------------------------- ready


def _probe_stamps(account: Path) -> dict[str, Optional[tuple]]:
    """判定に使う源の `stamps`。`account.json`・認証ファイル・設定ファイルの `stat` と、`projects`・`settings.json` の `lstat` と `stat`。"""
    out = {str(p): stat_stamp(p) for p in (account / reg.ACCOUNT_FILE, account / reg.CRED_FILE, config_file(account, True))}
    for item in ("projects", "settings.json"):
        p = account / item
        out[f"{p} (lstat)"] = _of(os.lstat(p)) if os.path.lexists(p) else None
        out[str(p)] = stat_stamp(p)
    return out


def _projects_shared(shared: Path, account: Path) -> bool:
    """`link_shared` の後に `projects` が共有側の `projects` を指すか（書かずに比べる。共有側に無ければ作られるので真）。"""
    planned = planned_links(shared, account)["projects"]
    return planned == shared / "projects" or os.path.realpath(planned) == os.path.realpath(shared / "projects")


def ready(store: Path, name: str, environ: Mapping[str, str], launch: Launch) -> Probe:
    """排他を取らず、書かずに `check_account` と `projects` の比べを行う（子を止める前の替え先の確かめ）。

    `environ` はラッパーが受け取った親の環境、`launch` は子が受け取る環境・作業ディレクトリ・起動引数。"""
    w = _where(store, name, environ)
    stamps = _probe_stamps(w.account)
    registered = _registered(store, name)
    if registered is None:
        return Probe(name, "not_registered", stamps)
    got = check_account(store, w.account, registered, w.shared, w.shared_file, launch)
    if isinstance(got, str):  # 失敗の返りは `Refused`（判定に使った源の `stamps` を持つ）
        return Probe(name, str(got), {**stamps, **getattr(got, "stamps", {})})
    stamps.update(got.resolved.stamps)
    return Probe(name, None if _projects_shared(w.shared, w.account) else "projects_not_shared", stamps)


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
            apply_pending(registered.generation, local)
    got = check_account(w.store, w.account, registered, w.shared, w.shared_file, launch)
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
    registered = _registered(w.store, w.name)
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
        lease = _new_lease(w.store, w.name, registered.generation)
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


def _settle_locked(w: _Where, generation: str) -> Optional[str]:
    registered = _registered(w.store, w.name)
    if registered is None or registered.generation != generation:
        return "reregistered"
    local = check_local(w.store, w.account, w.shared_file)
    if isinstance(local, str):
        return local
    return check_config(local, registered) or sync_config(local)


def settle(store: Path, name: str, environ: Mapping[str, str], generation: str, lease: Optional[str]) -> Optional[str]:
    """子の終わりの書き戻し。排他の中で世代と実体と本人を確かめ直してから同期し、どの場合も最後に使用の届けを消す。

    書き戻せなければ理由の符号（`reregistered`・`not_account_local`・`legacy_config`・`identity_mismatch`・
    `account_unreadable` と `sync_config` の符号・`lock_timeout`）。"""
    w = _where(store, name, environ)
    try:
        with reg.locked(store, name):
            try:
                return _settle_locked(w, generation)
            finally:
                _drop_lease(store, name, lease)
    except reg.AccountLockTimeout:  # 書き戻せなければ次の起動の前の同期でそろえる
        _drop_lease(store, name, lease)  # 子は終わっている。届けを残すと再登録・削除・更新が止まり続ける
        return "lock_timeout"
