"""Claude Code が採用する実効値と出所の解決と、認証の上書きの判定（#3604 #3864）。

管理の設定・`--settings`・利用者・プロジェクト・ローカルの設定と子の環境を Claude Code と同じ順に重ね、
実効値とその出所（`Resolved`）を作る。登録先の OAuth より上に来る認証の源と既定でない接続先を `_judge` が当てる。
ファイルを読むだけで書かない。トークン・キー・ヘッダー・`apiKeyHelper` の値を、返り・理由の文・例外の文に入れない（I5）。

`account_dir` から分けた（行数の上限のため）。
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence, Union

from ndf.contracts import facts
from ndf.domains.relay import account_registry as reg
from ndf.domains.relay import claude_args, key_helper

REMOTE_SETTINGS = "remote-settings.json"  # 管理の設定をサーバーから取った写し
# 実効値の出所の名札のうち、子が受け取った環境そのものを指すもの（設定の層が出所でない）
CHILD_ENV = "子の環境"
DEFAULT_API_URL = "https://api.anthropic.com"  # 登録済みアカウントの子に許す唯一の ANTHROPIC_BASE_URL
MANAGED_FILES = (Path("/etc/claude-code/managed-settings.json"),)
MANAGED_DIR = Path("/etc/claude-code/managed-settings.d")
# account-drop の認証の値の変数（ANTHROPIC_API_KEY・ANTHROPIC_AUTH_TOKEN・CLAUDE_CODE_OAUTH_TOKEN）
AUTH_VALUE_ENV = tuple(r["id"] for r in facts.rows("env", child="account-drop") if r.get("secret"))
PROFILE_DIR = "ANTHROPIC_CONFIG_DIR"  # Anthropic の設定ディレクトリの変数
PROFILE_LABEL = "Anthropic のプロファイル"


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
        if layer is not None and key_helper.HELPER_KEY in layer.data:
            v = layer.data[key_helper.HELPER_KEY]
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
    raw = env.get(PROFILE_DIR)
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
    user, project, local = (
        _layer(path, label, stamps, None) if source in sources else None
        for source, path, label in (
            ("user", user_settings or config_dir / "settings.json", "利用者の設定"),
            ("project", cwd / ".claude" / "settings.json", "プロジェクトの設定"),
            ("local", cwd / ".claude" / "settings.local.json", "プロジェクトのローカルの設定"),
        )
    )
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
    pins, dirs = _pins_of(layers, picked) if extra.pin else ({}, {})
    hooks_off = any(x.data.get("disableAllHooks") is True for x in layers)
    managed_only = any(x.data.get("allowManagedHooksOnly") is True for x in (*files, remote))
    keyed = _key_origins(strongest, extra.keys)
    return Resolved(values, origin, helper, helper_origin, unresolved, stamps, profile, pins, dirs, hooks_off, managed_only, keyed)


def _pins_of(
    layers: Sequence[_Layer], picked: Union[list[str], None, bool]
) -> tuple[dict[str, Optional[str]], dict[str, Optional[list[str]]]]:
    """確かめた設定への固定（`Resolved` の `pins`・`dirs`）。`picked` は管理の設定のディレクトリのファイル名（`_managed` の値）。"""
    pins = {str(x.path): None if x.broken else key_helper.view_sha(x.data) for x in layers if x.path is not None}
    return pins, {str(MANAGED_DIR): picked} if picked is not False else {}


def _strongest(remote: _Layer, files: Sequence[_Layer], rest: Sequence[Optional[_Layer]]) -> list[Optional[_Layer]]:
    """最上位のキーを定義する層を、優先の高い順に返す（サーバーから取ったコピー → 管理者の設定 → ほか）。"""
    if remote.has_items:
        return [remote]
    return list(reversed(files)) if any(f.has_items for f in files) else list(rest)


def _key_origins(layers: Sequence[Optional[_Layer]], keys: Sequence[str]) -> dict[str, str]:
    """`keys` のそれぞれを定義する最も強い層の出所（名札だけ。値は持たない。I5）。"""
    found = ((k, next((x.label for x in layers if x is not None and k in x.data), None)) for k in keys)
    return {k: label for k, label in found if label is not None}


def _provider_keys(env: Mapping[str, str]) -> tuple[list[str], bool]:
    """ほかのプロバイダーを選ぶ変数のうち、有効なものと値を読めないものの名前と、値を読めないものがあるか。"""
    on = {k: reg.provider_on(env.get(k)) for k in reg.PROVIDER_ENV}
    return [k for k, v in on.items() if v is not False], None in on.values()


def _judge(r: Resolved) -> tuple[Optional[str], list[str]]:
    """実効値に「当たる条件」を当てる。(理由の符号か None, 項目名)。項目名は `<変数か項目>（<出所>）` で値を含まない。"""
    providers, unreadable = _provider_keys(r.env)

    def tag(k: str) -> str:
        return f"{k}（{r.origin[k]}）"

    items = [*r.unresolved, *(tag(k) for k in AUTH_VALUE_ENV if r.env.get(k)), *map(tag, providers)]
    if r.helper:
        items.append(f"{key_helper.HELPER_KEY}（{r.helper_origin}）")
    base = r.env.get("ANTHROPIC_BASE_URL")
    if base and base.rstrip("/") != DEFAULT_API_URL:
        items.append(tag("ANTHROPIC_BASE_URL"))
    items += [tag(k) for k in ("ANTHROPIC_CUSTOM_HEADERS", "ANTHROPIC_PROFILE") if r.env.get(k)]
    federation = ("ANTHROPIC_FEDERATION_RULE_ID", "ANTHROPIC_ORGANIZATION_ID")
    if all(r.env.get(k) for k in federation):
        items.append(f"{'・'.join(federation)}（{r.origin[federation[0]]}）")
    if r.profile == "oidc_federation":
        items.append(f"oidc_federation（{PROFILE_LABEL}）")
    if r.unresolved or unreadable:
        return "auth_unresolved", items
    return ("auth_overridden" if items else None), items


def auth_overrides(
    env: Mapping[str, str], config_dir: Path, cwd: Path, argv: Sequence[str], user_settings: Optional[Path] = None
) -> list[str]:
    """登録先の OAuth より上に来る認証の源と、既定でない API の接続先の項目名（値は返さない）。空なら上書きは無い。"""
    return _judge(effective_env(env, config_dir, cwd, argv, user_settings))[1]


def api_url(env: Mapping[str, str]) -> str:
    """環境 `env` で起動する claude が接続する API の URL（クラウドの提供元の選択と、設定ファイルの値は見ない）。"""
    return env.get("ANTHROPIC_BASE_URL") or DEFAULT_API_URL
