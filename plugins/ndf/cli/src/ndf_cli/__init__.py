"""導入済みの NDF のプラグインを探して `bin/ndf` を呼ぶランチャー（#5214）。

標準ライブラリだけを読み、NDF の本体を import しない（入れた先にはこのファイルしか無い）。ファイルを読むだけで書かない。
候補は、Claude Code の導入の記録と Codex のプラグインの保存先のうち、管理者の方針で許可を確かめられ、利用者が有効にしていて、
今の作業場所に当てはまる導入だけである。ランチャーが確かめられない管理者の方針があれば、その製品の導入を候補にしない。
読んだ設定は判定にだけ使い、値を出力にも記録にも載せない（設定には API キーなどの秘密を置ける）。
`ndf` が PATH に無いセッションでは、`python3 -I <プラグインのディレクトリ>/cli/src/ndf_cli/__init__.py self install` で直に打つ。
"""

from __future__ import annotations

import base64
import binascii
import fnmatch
import functools
import hashlib
import json
import os
import plistlib
import re
import stat
import sys
import tomllib
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

# 終了コードの表の precondition と同じ値（入れた先では本体の表を読めないので、ここに 1 つだけ持つ）
PRECONDITION = 3
DIGEST_ENV = "NDF_LAUNCHER_DIGEST"
PLUGIN_NAME = "ndf"


def digest(path: Path) -> str:
    """ファイルの中身の SHA-256（16 進）。"""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def version_key(text: str) -> tuple[int, ...] | None:
    """`X.Y.Z`（`-` の後ろは外す）を数の組にする。読めなければ None。"""
    head = text.partition("-")[0]
    parts = head.split(".")
    if len(parts) != 3 or not all(p.isascii() and p.isdigit() for p in parts):
        return None
    return tuple(int(p) for p in parts)


def _plugin_version(root: Path) -> tuple[int, ...] | None:
    try:
        data = json.loads((root / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    version = data.get("version") if isinstance(data, dict) else None
    return version_key(version) if isinstance(version, str) else None


def pick(roots: Iterable[Path], prefer: Callable[[], Path | None] | None = None) -> Path | None:
    """`bin/ndf` が実行でき、`plugin.json` のバージョンを読める候補のうち、バージョンの最も大きいもの。

    同じバージョンが並ぶときだけ `prefer`（このランチャーの入れ元のプラグインルートを返す。`origin`）を呼び、
    それが並んだ候補にあればそれを、無ければ先のものを選ぶ。`roots` は `candidates` の返す実体のパスで、解決し直さない。
    """
    best: tuple[int, ...] | None = None
    tied: list[Path] = []
    for root in roots:
        if not os.access(root / "bin" / "ndf", os.X_OK) or not (root / "bin" / "ndf").is_file():
            continue
        key = _plugin_version(root)
        if key is None or (best is not None and key < best):
            continue
        if best is None or key > best:
            best, tied = key, []
        tied.append(root)
    if not tied:
        return None
    if len(tied) > 1 and prefer is not None:
        own = prefer()
        if own in tied:
            return own
    return tied[0]


def origin(module: Path) -> Path | None:
    """このランチャーの入れ元のプラグインルート（実体のパス）。`module` はリンクをたどる前の自分のファイルの絶対パス。

    uv のリンク方式（`UV_LINK_MODE=symlink`）で入れると、`site-packages` の中のファイルは wheel のキャッシュへのリンクになる。
    入れ元の記録は `site-packages` に置かれるので、リンクをたどる前の保存先から探す。

    プラグインのディレクトリから直に打ったときは `<ルート>/cli/src/ndf_cli/__init__.py` の `<ルート>`。
    `uv tool install` で入れたときは、uv が残す `ndf_cli-*.dist-info/direct_url.json` の `file://<ルート>/cli` の `<ルート>`。
    どちらのエントリポイントでも同じ導入を選ぶため、初めて入れたときに選んだルートが、入れた後も選ばれる。分からなければ None。
    """
    package = module.parent
    if package.parent.name == "src" and package.parent.parent.name == "cli":
        return package.parent.parent.parent.resolve()
    for info in sorted(package.parent.glob("ndf_cli-*.dist-info")):
        data = _json_dict(info / "direct_url.json")
        url = data.get("url") if data else None
        if isinstance(url, str) and url.startswith("file://"):
            return Path(unquote(urlparse(url).path)).resolve().parent
    return None


def project_of(cwd: Path, markers: Sequence[str] = (".git",)) -> Path:
    """`cwd` から上へたどって、最初に `markers` のどれかを持つディレクトリ。無ければ `cwd`。"""
    for directory in (cwd, *cwd.parents):
        if any((directory / marker).exists() for marker in markers):
            return directory
    return cwd


def _json_dict(path: Path) -> dict[str, Any] | None:
    """JSON のオブジェクトを読む。読めない・形が違うときは None（無いファイルも None）。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _plugins_flags(source: Mapping[str, Any]) -> Mapping[str, Any]:
    flags = source.get("enabledPlugins")
    return flags if isinstance(flags, dict) else {}


# 源の扱いを決めるキー。これだけを持つ源は方針の項目を持たない
_SOURCE_KEYS = ("managedSourcesBehavior", "wslInheritsWindowsSettings")


def _has_policy(source: Mapping[str, Any]) -> bool:
    """方針の項目を持つか。Claude Code と同じく、値が `null` の項目は数えない。"""
    return any(k not in _SOURCE_KEYS and v is not None for k, v in source.items())


def _policy_top(sources: Sequence[Mapping[str, Any]]) -> int | None:
    """方針の項目を 1 つでも持つ最も上の源の位置（Claude Code が既定の first-wins で選ぶ源）。無ければ None。"""
    return next((i for i, source in enumerate(sources) if _has_policy(source)), None)


def _overlay(loaded: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """優先の高いものが前の並びを 1 つの源に重ねる。項目は前の値を残し、enabledPlugins はキーごとに重ねる。"""
    merged: dict[str, Any] = {}
    flags: dict[str, Any] = {}
    for source in loaded:
        merged = {**source, **merged}
        flags = {**_plugins_flags(source), **flags}
    if any("enabledPlugins" in source for source in loaded):
        merged["enabledPlugins"] = flags
    return merged


def _combine(base: Any, later: Any, name: str = "") -> Any:
    """管理の設定のファイルどうしを、Claude Code と同じ規則で重ねる（`later` が後に読むファイル）。

    単一の値は後のファイルで置き換え、一覧はつなげて重複を除き、表は項目ごとに同じ規則で重ねる。
    `extraKnownMarketplaces` は、同じ名前のマーケットプレイスだけを後のファイルの記述で丸ごと置き換える。
    """
    if isinstance(base, dict) and isinstance(later, dict):
        if name == "extraKnownMarketplaces":
            return {**base, **later}
        return {**base, **{k: _combine(base[k], v, k) if k in base else v for k, v in later.items()}}
    if isinstance(base, list) and isinstance(later, list):
        return [*base, *(item for item in later if item not in base)]
    return later


# 管理の設定のファイルを重ねるときに、値まで重ねる項目（起動の判定が源の値を読むもの）
_COMPOSED = ("enabledPlugins", "managedSourcesBehavior", "policyHelper", "strictKnownMarketplaces", "extraKnownMarketplaces")


def _compose(files: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """1 つの源のファイル（読む順）を重ねる。`_COMPOSED` 以外は方針の有無の判定にだけ使うので、後のファイルの値が `null` かだけを残す。"""
    composed: dict[str, Any] = {}
    for data in files:
        for key, value in data.items():
            if key not in _COMPOSED:
                composed[key] = True if value is not None else None
            else:
                composed[key] = _combine(composed[key], value, key) if key in composed else value
    return composed


@dataclass(frozen=True)
class Managed:
    """Claude Code の管理の源。`sources` は判定の順に重ねた 3 つの源、`raw` は読んだファイルの 1 つずつ（取得元の方針を確かめるのに使う）。"""

    sources: list[Mapping[str, Any]]
    raw: list[Mapping[str, Any]]
    remote: bool = False  # サーバー管理設定のキャッシュがあるか


class _Absent:
    """ファイルが無いこと（読めないこととは区別する）。"""


ABSENT = _Absent()


def _load(path: Path, parse: Callable[[bytes], Any]) -> dict[str, Any] | None | _Absent:
    """ファイルを開いて辞書に読む。無ければ `ABSENT`、あるのに開けない（権限が無いなど）・形が違えば None。

    `Path.exists()` は権限の誤りでも偽を返すので使わず、開いたときの例外で不在と読めないことを分ける。
    """
    try:
        data = path.read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        return ABSENT
    except OSError:
        return None
    try:
        loaded = parse(data)
    except (ValueError, UnicodeDecodeError, plistlib.InvalidFileException):
        return None
    return loaded if isinstance(loaded, dict) else None


def _parse_json(data: bytes) -> Any:
    return json.loads(data.decode("utf-8"))


def _parse_toml(data: bytes) -> Any:
    return tomllib.loads(data.decode("utf-8"))


# 正式名と別名。同じファイルに両方あれば、Claude Code と同じく正式名の値を使う
_ALIASES = (("strictKnownMarketplaces", "allowedMarketplaces"), ("extraKnownMarketplaces", "additionalMarketplaces"))


def _canonical(data: dict[str, Any]) -> dict[str, Any]:
    """別名のキーを正式名へ寄せる（同じファイルに両方あれば正式名を残す）。"""
    resolved = dict(data)
    for name, alias in _ALIASES:
        if alias in resolved:
            value = resolved.pop(alias)
            resolved.setdefault(name, value)
    return resolved


def _read_all(paths: Sequence[Path], parse: Callable[[bytes], Any]) -> list[dict[str, Any]] | None:
    """あるファイルを優先の順に読む。無いファイルは飛ばし、あるのに読めない・`enabledPlugins` が表でないものがあれば None。"""
    loaded: list[dict[str, Any]] = []
    for path in paths:
        data = _load(path, parse)
        if data is ABSENT:
            continue
        if not isinstance(data, dict) or ("enabledPlugins" in data and not isinstance(data["enabledPlugins"], dict)):
            return None
        loaded.append(_canonical(data))
    return loaded


def managed_sources(remote: Path, mdm: Sequence[Path], managed: Sequence[Path]) -> Managed | None:
    """Claude Code の管理の 3 つの源（サーバー管理設定のキャッシュ・MDM の plist・管理の設定のファイル）を上から順に返す。

    無い源は空の辞書。ファイルがあるのに読めない・形が違う源が 1 つでもあれば None。
    キャッシュ `remote` の形は実物で確かめられていないので、あれば `claude_blocker` が起動を止める（読めないときは None）。
    `Managed.raw` は別名のキーを正式名へ寄せたもの。
    """
    remote_loaded = _read_all([remote], _parse_json)
    mdm_loaded = _read_all(mdm, plistlib.loads)
    file_loaded = _read_all(managed, _parse_json)  # 読む順（後のファイルが前のファイルに重なる）
    if remote_loaded is None or mdm_loaded is None or file_loaded is None:
        return None
    sources = [_overlay(remote_loaded), _overlay(mdm_loaded), _compose(file_loaded)]
    return Managed(sources, [*remote_loaded, *mdm_loaded, *file_loaded], remote=bool(remote_loaded))


def _merges(sources: Sequence[Mapping[str, Any]]) -> bool:
    """`managedSourcesBehavior` が `merge` か。この項目か方針の項目を持つ最も上の源からだけ読む（Claude Code と同じ）。"""
    behavior = next((s for s in sources if "managedSourcesBehavior" in s or _has_policy(s)), None)
    return behavior is not None and behavior.get("managedSourcesBehavior") == "merge"


def _effective(sources: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Claude Code が方針に使う源（上から順）。`first-wins` は方針の項目を持つ最も上の源だけ、`merge` は方針の項目を持つすべての源。"""
    top = _policy_top(sources)
    if top is None:
        return []
    return [s for s in sources[top:] if _has_policy(s)] if _merges(sources) else [sources[top]]


# Claude Code の判定の結果
ENABLED = "enabled"
DISABLED = "disabled"
MERGE = "merge"  # merge の組み合わせ方だけで外した。利用者の設定に項目が無い
MERGE_ADMIN = "merge-admin"  # merge の組み合わせ方だけで外した。利用者の設定が false


def claude_decision(key: str, settings: Sequence[Mapping[str, Any]], sources: Sequence[Mapping[str, Any]]) -> str:
    """Claude Code で `enabledPlugins` の `key` が有効と確かめられるか（`ENABLED`）と、外した理由。項目が無ければ `DISABLED`。

    `settings` は管理以外の設定（ローカルのプロジェクト → プロジェクト → ユーザー）を 1 回ずつ読んだ辞書の並び。
    `managedSourcesBehavior` が `merge` で、方針の項目を持つ最も上の源に `key` が無く、それより下の管理の源だけが
    `true` にしているときは、利用者の設定の値で `ENABLED`・`MERGE`・`MERGE_ADMIN` に分ける（候補が 0 件のときの案内に使う）。
    """
    if any(_plugins_flags(source).get(key) is False for source in sources):
        return DISABLED
    top = _policy_top(sources)
    if top is not None and key in _plugins_flags(sources[top]):
        return ENABLED if _plugins_flags(sources[top])[key] is True else DISABLED
    user = next((_plugins_flags(source)[key] for source in settings if key in _plugins_flags(source)), None)
    if user is True:
        return ENABLED
    lower = sources[top + 1 :] if top is not None else []
    if _merges(sources) and any(_plugins_flags(s).get(key) is True for s in lower):
        return MERGE_ADMIN if user is False else MERGE
    return DISABLED


_ALLOW_KEY = "strictKnownMarketplaces"
_BLOCK_KEY = "blockedMarketplaces"
_DECLARE_KEY = "extraKnownMarketplaces"


# 管理の源を読めないときに、どの導入も候補にしない理由
UNREADABLE = "読めない管理設定"


def claude_blocker(managed: Managed) -> str | None:
    """Claude Code のどの導入も候補にしない理由（ランチャーが確かめられない方針）。無ければ None。

    サーバー管理設定のキャッシュの形は実物で確かめていないので、キャッシュがあれば、読んだ値を判定に使わずに止める。
    `forceRemoteSettingsRefresh` は、どの管理の源にあっても効く。`policyHelper` は、`managedSourcesBehavior` によらず、
    Claude Code が選ぶ源（方針の項目を持つ最も上の源）にあるときだけ効く。
    """
    if managed.remote:
        return "形を確かめていないサーバー管理設定のキャッシュ"
    if any(source.get("forceRemoteSettingsRefresh") not in (None, False) for source in managed.raw):
        return "管理設定の forceRemoteSettingsRefresh"
    top = _policy_top(managed.sources)
    if top is not None and managed.sources[top].get("policyHelper") is not None:
        return "管理設定の policyHelper"
    return None


def _host_path(source: Mapping[str, Any]) -> tuple[str, str] | None:
    """マーケットプレイスの取得元を（ホスト、パス）にそろえる。ローカルはホストを空にする。読めない形は None。"""
    kind = source.get("source")
    if kind == "github" and isinstance(source.get("repo"), str):
        return "github.com", source["repo"].strip("/").lower()
    if kind in ("git", "url") and isinstance(source.get("url"), str):
        url = source["url"]
        scp = re.fullmatch(r"[^@/]+@([^:/]+):(.+)", url)
        host, path = (scp.group(1), scp.group(2)) if scp else (urlparse(url).hostname, urlparse(url).path)
        path = path.strip("/").lower()
        return (host or "").lower(), path.removesuffix(".git")
    if kind in ("directory", "file") and isinstance(source.get("path"), str):
        return "", source["path"]
    return None


def _source_matches(entry: Any, source: Mapping[str, Any], wide: bool) -> bool | None:
    """方針の一覧の 1 項目が取得元に当たるか。判定できない項目は None。

    `strictKnownMarketplaces`（`wide` が偽）は、完全に同じ項目と `hostPattern`・`pathPattern` だけを当たりとする。
    `blockedMarketplaces`（`wide` が真）は、`.git` の有無・ref・`github` と URL の違いを無視し、`github` の所有者の `*` も当てる。
    """
    if not isinstance(entry, dict):
        return None
    if _without_headers(entry) == _without_headers(source):  # 取得のときのヘッダーは取得元の同一性に数えない
        return True
    kind = entry.get("source")
    if kind == "skills-dir":
        return False
    own = _host_path(source)
    pattern_of = {"hostPattern": 0, "pathPattern": 1}
    if kind in pattern_of:
        pattern = entry.get(kind)
        if not isinstance(pattern, str) or own is None:
            return None
        local = own[0] == ""
        if (kind == "hostPattern") == local:  # ホストの型はリモート、パスの型はローカルの取得元だけに当てる
            return False
        try:
            return re.search(pattern, own[pattern_of[kind]]) is not None
        except re.error:
            return None
    if not wide:
        return False
    other = _host_path(entry)
    if other is None or own is None:
        return None
    return own[0] == other[0] and fnmatch.fnmatchcase(own[1], other[1].lower() if other[0] else other[1])


def _without_headers(source: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in source.items() if k != "headers"}


def _uses_marketplace_policy(managed: Managed) -> bool:
    return any(k in source for source in managed.raw for k in (_ALLOW_KEY, _BLOCK_KEY, _DECLARE_KEY))


def _declaration(name: str, managed: Managed) -> Any:
    """Claude Code が方針に使う源のうち、`extraKnownMarketplaces` で `name` を指定する最も上のものの値。無ければ `ABSENT`。"""
    for source in _effective(managed.sources):
        declared = source.get(_DECLARE_KEY)
        if isinstance(declared, dict) and name in declared:
            return declared[name]
    return ABSENT


def marketplace_verdict(name: str, known: Mapping[str, Any] | None, managed: Managed) -> str | None:
    """マーケットプレイス `name` が管理者の取得元の方針で許可されると確かめられなければ、その理由。許可なら None。

    `known` は Claude Code の `known_marketplaces.json`（読めなければ None）。管理設定が `name` の取得元を指定していれば、
    登録された取得元がそれと同じことも求める（同じ名前のマーケットプレイスは管理者の取得元に置き換わる）。
    """
    if not _uses_marketplace_policy(managed):
        return None
    entry = known.get(name) if known else None
    source = entry.get("source") if isinstance(entry, dict) else None
    if not isinstance(source, dict):
        return "取得元の記録が無い"
    declared = _declaration(name, managed)
    if declared is not ABSENT and (not isinstance(declared, dict) or declared.get("source") != source):
        return "管理設定が指定した取得元と違う"
    # 禁止は、どの管理の源にあっても当てる（起動しない側に倒す）
    for policy in managed.raw:
        blocked = policy.get(_BLOCK_KEY, [])  # noqa: NDF502 ファイル: 項目の無い源は何も禁止しない
        if not isinstance(blocked, list):
            return "取得元の方針を読めない"
        if any(_source_matches(e, source, wide=True) is not False for e in blocked):
            return _BLOCK_KEY
    # 許可は、Claude Code と同じく、方針に使う源のうち項目を持つ最も上の源の一覧だけで決める
    allowed = next((s[_ALLOW_KEY] for s in _effective(managed.sources) if _ALLOW_KEY in s), ABSENT)
    if allowed is ABSENT:
        return None
    if not isinstance(allowed, list):
        return "取得元の方針を読めない"
    return None if any(_source_matches(e, source, wide=False) for e in allowed) else _ALLOW_KEY


def _declared(name: str, managed: Managed) -> bool:
    """管理設定が `name` のマーケットプレイスの取得元を指定しているか（そのときは管理者が配った導入だけを候補にする）。"""
    return _declaration(name, managed) is not ABSENT


def _toml_dict(path: Path) -> dict[str, Any] | None:
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except (OSError, ValueError):
        return None


def _toml_text(text: Any) -> dict[str, Any] | None:
    """MDM が base64 で渡す TOML を読む。読めない・形が違うときは None。"""
    if not isinstance(text, str):
        return None
    try:
        return tomllib.loads(base64.b64decode(text.strip(), validate=True).decode("utf-8"))
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None


def _plugin_table(config: Mapping[str, Any], key: str) -> Mapping[str, Any] | None:
    plugins = config.get("plugins")
    table = plugins.get(key) if isinstance(plugins, dict) else None
    return table if isinstance(table, dict) else None


@dataclass(frozen=True)
class CodexPaths:
    """Codex の管理の設定の保存先。`mdm` は macOS の構成プロファイル（強制された値だけを持つ plist）。"""

    managed: Path = Path("/etc/codex/managed_config.toml")
    system: Path = Path("/etc/codex/config.toml")
    requirements: Path = Path("/etc/codex/requirements.toml")
    mdm: tuple[Path, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class CodexManaged:
    """Codex の管理の設定（優先の高い順）と管理要件。"""

    configs: list[dict[str, Any]]
    requirements: list[dict[str, Any]]


def codex_managed(paths: CodexPaths) -> CodexManaged | None:
    """MDM の `config_toml_base64`・`requirements_toml_base64`、`managed_config.toml`、`requirements.toml` を 1 回ずつ読む。

    あるのに読めないもの、MDM の値が base64 の TOML でないものが 1 つでもあれば None（管理者の方針を確かめられない）。
    """
    configs: list[dict[str, Any]] = []
    requirements: list[dict[str, Any]] = []
    for path in paths.mdm:
        prefs = _load(path, plistlib.loads)
        if prefs is ABSENT:
            continue
        if not isinstance(prefs, dict):
            return None
        for name, into in (("config_toml_base64", configs), ("requirements_toml_base64", requirements)):
            if name in prefs:
                loaded = _toml_text(prefs[name])
                if loaded is None:
                    return None
                into.append(loaded)
    for path, into in ((paths.managed, configs), (paths.requirements, requirements)):
        file = _load(path, _parse_toml)
        if file is ABSENT:
            continue
        if not isinstance(file, dict):
            return None
        into.append(file)
    return CodexManaged(configs, requirements)


# 管理要件で機能を固定する表の名前。Codex 0.173.0 は旧名 `feature_requirements` も同じ表として読む
_FEATURE_TABLES = ("features", "feature_requirements")
UNDECIDED = object()  # 管理要件の機能の固定を解釈できない（Codex は要件の読み込みで失敗する）
# Codex 0.173.0 の機能要件で、真偽値のほかに設定の表も受け付ける機能と、その表の項目が取れる値
_FEATURE_CONFIGS: dict[str, dict[str, Callable[[Any], bool]]] = {
    "runtime_agent_instances": {
        "enabled": lambda value: isinstance(value, bool),
        "mode": lambda value: value in ("dual_header", "assertion_only"),
    },
}


def _feature_value_ok(name: str, value: Any) -> bool:
    if isinstance(value, bool):
        return True
    fields = _FEATURE_CONFIGS.get(name)
    return fields is not None and isinstance(value, dict) and all(key in fields and fields[key](item) for key, item in value.items())


def _feature_table(requirement: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """管理要件の機能を固定する表（無ければ空の表）。

    Codex 0.173.0 が受け付けない形（新旧の名前が両方ある・表でない・値が真偽値でも `_FEATURE_CONFIGS` の表でもない）なら None。
    """
    tables = [requirement[name] for name in _FEATURE_TABLES if name in requirement]
    if len(tables) > 1 or any(not isinstance(table, dict) for table in tables):
        return None
    table = tables[0] if tables else {}
    return table if all(_feature_value_ok(name, value) for name, value in table.items()) else None


_MARKETPLACE_KEYS = ("restrict_to_allowed_sources", "allowed_sources")
# Codex 0.173.0 の取得元ルール（MarketplaceAllowedSourceToml）の項目と、その項目が取れる値
_SOURCE_RULE_FIELDS: dict[str, Callable[[Any], bool]] = {
    "source": lambda value: value in ("git", "host_pattern", "local"),
    "url": lambda value: isinstance(value, str),
    "ref": lambda value: isinstance(value, str),
    "host_pattern": lambda value: isinstance(value, str),
    "path": lambda value: isinstance(value, str),
}


def _source_rule_ok(rule: Any) -> bool:
    return isinstance(rule, dict) and all(key in _SOURCE_RULE_FIELDS and _SOURCE_RULE_FIELDS[key](item) for key, item in rule.items())


def _restricts_sources(requirement: Mapping[str, Any]) -> bool | None:
    """管理要件が取得元を制限するか。Codex 0.173.0 が受け付けない `[marketplaces]` の形（取得元ルールの形を含む）なら None。"""
    if "marketplaces" not in requirement:
        return False
    marketplaces = requirement["marketplaces"]
    if not isinstance(marketplaces, dict) or any(key not in _MARKETPLACE_KEYS for key in marketplaces):
        return None
    restrict = marketplaces.get("restrict_to_allowed_sources", False)
    rules = marketplaces.get("allowed_sources", {})
    if not isinstance(restrict, bool) or not isinstance(rules, dict) or not all(_source_rule_ok(rule) for rule in rules.values()):
        return None
    return restrict


def _required_plugins(requirements: Sequence[Mapping[str, Any]]) -> tuple[int, Any] | None:
    """`plugins` の機能を固定する最も上の管理要件の位置と値。無ければ None。

    Codex は管理要件を 1 つずつ読み、1 つでも形が違えば要件を受理しないので、優先順位を当てる前にすべての管理要件の形を確かめる。
    形の違うものがあれば、その位置と `UNDECIDED` を返す。
    """
    tables = [_feature_table(requirement) for requirement in requirements]
    for index, table in enumerate(tables):
        if table is None:
            return index, UNDECIDED
    for index, table in enumerate(tables):
        if table is not None and "plugins" in table:
            return index, table["plugins"]
    return None


def codex_blocker(managed: CodexManaged) -> str | None:
    """Codex のどの導入も候補にしない理由。無ければ None。

    プラグインを止める要件、確かめられない取得元の制限、設定サーバーの利用を必須にする要件（`config_server`）が当たる。
    設定サーバーから届く方針はランチャーから見えないので、`config_server` があれば確かめられないとして起動しない。
    """
    pinned = _required_plugins(managed.requirements)
    if pinned is not None and pinned[1] is not True:
        return "解釈できない管理要件の features" if pinned[1] is UNDECIDED else "管理要件の features.plugins"
    if any("config_server" in requirement for requirement in managed.requirements):
        return "管理要件の config_server（設定サーバーの方針を確かめられない）"
    for requirement in managed.requirements:
        restricts = _restricts_sources(requirement)
        if restricts is None:
            return "解釈できない管理要件の marketplaces"
        if restricts:
            return "管理要件の marketplaces"
    return None


def _first(layers: Sequence[Mapping[str, Any]], key: str) -> Any:
    return next((layer[key] for layer in layers if key in layer), None)


@dataclass(frozen=True)
class CodexFeatures:
    """設定の層を Codex と同じく重ねた `features` の表と、項目ごとに値を決めた層の位置（優先の高い順の並びでの位置）。"""

    table: Mapping[str, Any]
    origin: Mapping[str, int]


_AGENT_INSTANCES = "runtime_agent_instances"
# Codex 0.173.0 の `is_structured_feature_path` が挙げる、真偽値と表を `enabled` でつないで重ねる機能
_STRUCTURED_FEATURES = ("code_mode", "guardianv3", "multi_agent_v2", "network_proxy", "sleep_tool", _AGENT_INSTANCES)


def _merge_feature(name: str, lower: Any, upper: Any) -> Any:
    """Codex 0.173.0 の `merge_toml_values` と同じく、`features` の項目 `name` の下の層の値へ上の層の値を重ねる。

    表どうしは項目ごとに重ねる。構造を持つ機能の真偽値と表の組み合わせでは、真偽値を表の `enabled` として入れ、
    表のほかの項目（`mode` など）は残す。それ以外の形は上の層の値で置き換える。
    """
    if name in _STRUCTURED_FEATURES and isinstance(lower, dict) and isinstance(upper, bool):
        return {**lower, "enabled": upper}
    if name in _STRUCTURED_FEATURES and isinstance(lower, bool) and isinstance(upper, dict):
        return {"enabled": lower, **upper}
    if isinstance(lower, dict) and isinstance(upper, dict):
        return {**lower, **upper}
    return upper


def merged_features(layers: Sequence[Mapping[str, Any]]) -> CodexFeatures | None:
    """設定の層（優先の高い順）の `features` を Codex と同じく下の層から重ねた結果。重ねた `features` が表でなければ None。

    表でない `features` は下の層の値をすべて置き換え、その上の層が表を置けば、下の層の項目を引き継がずに重ね直す。
    """
    table: dict[str, Any] | None = {}
    origin: dict[str, int] = {}
    for index in reversed(range(len(layers))):
        if "features" not in layers[index]:
            continue
        features = layers[index]["features"]
        if not isinstance(features, dict):
            table, origin = None, {}
            continue
        if table is None:
            table = {}
        for key, value in features.items():
            table[key] = _merge_feature(key, table[key], value) if key in table else value
            origin[key] = index
    return None if table is None else CodexFeatures(table, origin)


def features_blocker(features: CodexFeatures | None) -> str | None:
    """重ねた `features` を Codex 0.173.0 が受け付けず、設定の読み込みを止める理由。無ければ None。管理要件の有無によらず当てる。"""
    if features is None:
        return "解釈できない設定の features"
    if _AGENT_INSTANCES in features.table and not _feature_value_ok(_AGENT_INSTANCES, features.table[_AGENT_INSTANCES]):
        return "解釈できない設定の features.runtime_agent_instances"
    return None


def plugins_feature_off(managed: CodexManaged, features: CodexFeatures, admin: frozenset[int]) -> str | None:
    """プラグインの機能が止まっていれば、止めた設定が管理者のもの（`admin`）か利用者のもの（`user`）か。動いていれば None。

    管理要件が `features.plugins` を固定していれば、Codex と同じくその値を設定より先に当てる（止める値は `codex_blocker` が扱う）。
    固定が無ければ、設定の層を重ねた `features.plugins` の値と、その値を決めた層で決める。
    """
    if _required_plugins(managed.requirements) is not None or "plugins" not in features.table:
        return None
    if features.table["plugins"] is True:
        return None
    return "admin" if features.origin["plugins"] in admin else "user"


def _required_auth_mode(requirements: Sequence[Mapping[str, Any]]) -> Any:
    """`runtime_agent_instances.mode` を固定する最も上の管理要件の値。無ければ None（形は `codex_blocker` が先に確かめる）。"""
    for requirement in requirements:
        table = _feature_table(requirement) or {}
        value = table.get(_AGENT_INSTANCES)
        if isinstance(value, dict) and "mode" in value:
            return value["mode"]
    return None


def auth_mode_conflict(managed: CodexManaged, features: CodexFeatures) -> str | None:
    """管理要件が認証方式を固定し、設定を重ねた結果に別の方式が明示されていれば、Codex 0.173.0 が設定の読み込みを止める理由。

    形は `features_blocker` が先に確かめる。方式を明示していなければ、管理要件の方式になるので止めない。
    """
    required = _required_auth_mode(managed.requirements)
    value = features.table.get(_AGENT_INSTANCES)
    if required is None or not isinstance(value, dict) or "mode" not in value or value["mode"] == required:
        return None
    return "管理要件の features.runtime_agent_instances.mode と食い違う設定"


def _trust_map(layers: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    """プロジェクトを外した層（優先の高い順）の `[projects."<パス>"]` の `trust_level` を、項目ごとに上の層を優先して重ねる。"""
    trust: dict[str, str] = {}
    for layer in reversed(layers):
        projects = layer.get("projects")
        for key, entry in projects.items() if isinstance(projects, dict) else ():
            if isinstance(entry, dict) and isinstance(entry.get("trust_level"), str):
                trust[key] = entry["trust_level"]
    return trust


def _nearest_git(start: Path) -> Path | None:
    """`start` から上へたどって、最初に `.git` を持つディレクトリ。無ければ None。"""
    return next((d for d in (start, *start.parents) if (d / ".git").exists()), None)


# Git の記録のファイルを読む上限（Codex 0.173.0 の MAX_GIT_METADATA_FILE_BYTES と同じ）
_MAX_GIT_METADATA = 64 * 1024


def _git_metadata(path: Path) -> str | None:
    """Git の記録の中身（前後の空白を除く）。Codex と同じく、リンクでない通常のファイルで上限以内のときだけ読む。ほかは None。

    調べたファイルと読むファイルを同じにするため、リンクをたどらず（`O_NOFOLLOW`）、FIFO などで待たずに（`O_NONBLOCK`）開き、
    開いたファイル記述子の種別と大きさを確かめてから読む。
    """
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_CLOEXEC", 0)
    try:
        fd = os.open(path, flags)
    except OSError:  # noqa: NDF401 ファイル: 開けない記録（リンクを含む）は、Codex と同じく、信頼を引く先を決めない扱いにする
        return None
    try:
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_GIT_METADATA:
                return None
            data = handle.read(_MAX_GIT_METADATA + 1)
    except OSError:  # noqa: NDF401 ファイル: 読めない記録は、Codex と同じく、信頼を引く先を決めない扱いにする
        return None
    text = data.strip()
    return os.fsdecode(text) if text and len(data) <= _MAX_GIT_METADATA else None


def _gitdir_of(dot_git: Path) -> Path | None:
    """`.git` のファイルの `gitdir:` が指すディレクトリ（相対ならファイルの場所から）。読めない・形が違えば None。"""
    text = _git_metadata(dot_git)
    if text is None or not text.startswith("gitdir:"):
        return None
    target = text.removeprefix("gitdir:").strip()
    return dot_git.parent / target if target else None


def _main_checkout(checkout: Path) -> Path | None:
    """linked worktree `checkout` が元のリポジトリに登録されていると確かめられれば、元のリポジトリのディレクトリ。

    Codex 0.173.0 の `resolve_root_git_project_for_trust` に倣い、worktree の記録（`worktrees/<名前>/gitdir`・`commondir`）が
    この `checkout` と共有のディレクトリを指し、元のリポジトリの `.git` が同じ共有のディレクトリであることを確かめる。
    """
    try:
        gitdir = _gitdir_of(checkout / ".git")
        if gitdir is None or not gitdir.is_dir() or gitdir.is_symlink():
            return None
        canonical = gitdir.resolve()
        if canonical.parent.name != "worktrees":
            return None
        common = canonical.parent.parent
        registered = _git_metadata(canonical / "gitdir")
        linked_common = _git_metadata(canonical / "commondir")
        if registered is None or linked_common is None:
            return None
        dot_git = canonical / registered
        if dot_git.name != ".git" or dot_git.parent.resolve() != checkout.resolve() or (canonical / linked_common).resolve() != common:
            return None
        main_root = gitdir.parent.parent.parent
        main_dot_git = main_root / ".git"
        main_git = main_dot_git if main_dot_git.is_dir() else _gitdir_of(main_dot_git)
        return main_root if main_git is not None and main_git.resolve() == common else None
    except OSError:  # noqa: NDF401 ファイル: たどれない worktree は、Codex と同じく、元のリポジトリの信頼を引かない
        return None


def _git_trust_root(first: Path | None) -> Path | None:
    """信頼を引く Git のリポジトリ。ふつうのチェックアウトはそのディレクトリ、linked worktree は登録を確かめた元のリポジトリ。

    `first` は作業ディレクトリから上へたどった最初の `.git` を持つディレクトリ。`HEAD` の無い `.git` のディレクトリは飛ばして上へたどる。
    """
    candidate = first
    while candidate is not None and (candidate / ".git").is_dir() and not (candidate / ".git" / "HEAD").exists():
        candidate = _nearest_git(candidate.parent) if candidate.parent != candidate else None
    if candidate is None:
        return None
    return candidate if (candidate / ".git").is_dir() else _main_checkout(candidate)


def _trust_of(place: Path, trust: Mapping[str, str]) -> bool | None:
    """`place` の信頼の値。Codex と同じく、実体のパスを別名（与えられたままのパス）より先に引く。項目が無ければ None。"""
    for key in dict.fromkeys((str(place.resolve()), str(place))):
        if key in trust:
            return trust[key] == "trusted"
    return None


def _trusted(directory: Path, root: Path, repo: Callable[[], Path | None], trust: Mapping[str, str]) -> bool:
    """Codex と同じ順（そのディレクトリ → ルート → Git のリポジトリ）で最初の信頼の値。`repo` は前の 2 つで決まらないときだけ呼ぶ。"""
    for place in (directory, root):
        found = _trust_of(place, trust)
        if found is not None:
            return found
    git_root = repo()
    return git_root is not None and _trust_of(git_root, trust) is True


@dataclass(frozen=True)
class CodexLayers:
    """Codex の設定の層（優先の高い順）と、そのうち管理者が置く層（MDM・`managed_config.toml`・システム）の位置。"""

    layers: list[Mapping[str, Any]]
    admin: frozenset[int]


def codex_layers(codex_home: Path, cwd: Path, managed: CodexManaged, system: Path) -> CodexLayers | None:
    """Codex の設定を、管理（MDM → ファイル）→ 信頼済みのプロジェクト（`cwd` に近い順）→ ユーザー → システムの順に 1 回ずつ読む。

    プロジェクトのルートと信頼は、プロジェクトを外した層を重ねて決める。システムの設定があるのに読めなければ None。
    """
    system_config: list[dict[str, Any]] = []
    loaded = _load(system, _parse_toml)
    if loaded is not ABSENT:
        if not isinstance(loaded, dict):
            return None
        system_config.append(loaded)
    user = _toml_dict(codex_home / "config.toml") or {}
    outer = [*managed.configs, user, *system_config]
    raw_markers = _first(outer, "project_root_markers")
    markers = tuple(raw_markers) if isinstance(raw_markers, list) and all(isinstance(m, str) for m in raw_markers) else (".git",)
    root = project_of(cwd, markers)
    trust = _trust_map(outer)

    @functools.cache
    def repo() -> Path | None:
        # Git のリポジトリは、Codex と同じく、ルートのマーカーによらず作業ディレクトリから上へたどった最初の `.git` から求める。
        # 既定のマーカー（.git）なら、ルートを求めたときの結果を使い回す。信頼がそこまで進んだときに初めて 1 回だけ読む
        first = (root if (root / ".git").exists() else None) if markers == (".git",) else _nearest_git(cwd)
        return _git_trust_root(first)

    projects: list[Mapping[str, Any]] = []
    for directory in (cwd, *cwd.parents):
        if _trusted(directory, root, repo, trust):
            loaded = _toml_dict(directory / ".codex" / "config.toml")
            if loaded is not None:
                projects.append(loaded)
        if directory == root:
            break
    layers = [*managed.configs, *projects, user, *system_config]
    admin = {*range(len(managed.configs)), *range(len(layers) - len(system_config), len(layers))}
    return CodexLayers(layers, frozenset(admin))


def enabled_codex(key: str, layers: Sequence[Mapping[str, Any]] | None) -> bool:
    """`[plugins."<key>"]` の `enabled` を、`codex_layers` の順で `enabled` を持つ最初の層の値で決める。

    Codex は設定を項目ごとに重ねるので、`enabled` を持たない表（MCP の設定だけを変える表など）は下の層の値を消さない。
    """
    if layers is None:
        return False
    for config in layers:
        table = _plugin_table(config, key)
        if table is not None and "enabled" in table:
            return table["enabled"] is True
    return False


def _default_managed() -> Path:
    if sys.platform == "darwin":
        return Path("/Library/Application Support/ClaudeCode")
    return Path("/etc/claude-code")


@functools.cache
def _account() -> str | None:
    """OS のアカウント情報が返す利用者名（環境変数 `USER` には頼らない）。分からなければ None。"""
    try:
        import pwd  # noqa: PLC0415 macOS と Linux にだけある

        return pwd.getpwuid(os.getuid()).pw_name
    except (ImportError, KeyError, AttributeError):
        return None


def _managed_preferences(name: str) -> list[Path]:
    """macOS の構成プロファイルの保存先（端末全体 → 利用者別）。macOS 以外では空。"""
    if sys.platform != "darwin":
        return []
    base = Path("/Library/Managed Preferences")
    user = _account()
    return [base / name, *([base / user / name] if user else [])]


def _default_codex() -> CodexPaths:
    return CodexPaths(mdm=tuple(_managed_preferences("com.openai.codex.plist")))


class _Lazy(Sequence[Mapping[str, Any]]):
    """設定のファイルの並びを、判定に要るときに優先の順で 1 回ずつ読む（無い・読めないファイルは空の辞書）。"""

    def __init__(self, paths: Sequence[Path]) -> None:
        self._paths = list(paths)
        self._read: dict[int, Mapping[str, Any]] = {}

    def __len__(self) -> int:
        return len(self._paths)

    def __getitem__(self, index: Any) -> Any:
        if isinstance(index, slice):
            return [self[i] for i in range(*index.indices(len(self)))]
        index = range(len(self))[index]
        if index not in self._read:
            self._read[index] = _json_dict(self._paths[index]) or {}
        return self._read[index]


def _claude_dir(environ: Mapping[str, str]) -> Path:
    return Path(environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def _codex_dir(environ: Mapping[str, str]) -> Path:
    return Path(environ.get("CODEX_HOME") or Path.home() / ".codex")


def _claude_installs(environ: Mapping[str, str], cwd: Path) -> dict[str, list[tuple[Any, Path]]]:
    """導入の記録の `ndf@` のキーごとに、スコープが `cwd` に当てはまる導入の（スコープ、パス）。"""
    record = _json_dict(_claude_dir(environ) / "plugins" / "installed_plugins.json")
    plugins = record.get("plugins") if record else None
    if not isinstance(plugins, dict):
        return {}
    found: dict[str, list[tuple[Any, Path]]] = {}
    for key, entries in plugins.items():
        if not (isinstance(key, str) and key.startswith(f"{PLUGIN_NAME}@") and isinstance(entries, list)):
            continue
        for item in entries:
            if not isinstance(item, dict) or not isinstance(item.get("installPath"), str):
                continue
            project_path = item.get("projectPath")
            # ユーザーと管理のスコープの導入は projectPath を持たず、すべてのプロジェクトに当てはまる
            applies = item.get("scope") in ("user", "managed") or (
                isinstance(project_path, str) and Path(project_path) in (cwd, *cwd.parents)
            )
            if applies:
                found.setdefault(key, []).append((item.get("scope"), Path(item["installPath"])))
    return found


def _managed_files(managed: Path) -> list[Path] | None:
    """管理の設定のファイルを Claude Code が読む順に並べる（`managed-settings.json` → 追加のディレクトリの `*.json` を名前の順）。

    列挙できなければ None。
    """
    try:
        names = os.listdir(managed / "managed-settings.d")
    except (FileNotFoundError, NotADirectoryError):
        names = []  # 追加の設定が無い
    except OSError:
        return None  # あるのに読めない（権限が無いなど）。追加の設定が無いとは区別する
    extras = sorted(n for n in names if n.endswith(".json") and not n.startswith("."))
    return [managed / "managed-settings.json", *(managed / "managed-settings.d" / n for n in extras)]


@dataclass
class Survey:
    """候補（実体のパス）と、候補から外した導入の案内（その導入のパスのどれかが起動できるときだけ出す 1 行）。"""

    roots: list[Path] = field(default_factory=list)
    # 案内の 1 行と、その導入のパスを求める関数（候補が 0 件のときだけ呼ぶ）
    notes: list[tuple[Callable[[], list[Path]], str]] = field(default_factory=list)


def _blocked_note(product: str, reason: str) -> str:
    return (
        f"ndf: 導入済みの NDF（{product}）は、{reason}のため、端末の ndf から管理者の許可を確かめられないので起動しない。管理者に確かめる"
    )


def _user_feature_note(home: Path) -> str:
    return (
        "ndf: 導入済みの NDF（Codex）は、利用者の Codex の設定の [features] の plugins が有効でないので起動しない。"
        f"{home / 'config.toml'} か、作業ディレクトリのプロジェクトの .codex/config.toml の [features] を確かめる"
    )


def _merge_note(key: str, decision: str, user_settings: Path) -> str:
    head = f"ndf: 導入済みの NDF（{key}）は、管理設定の managedSourcesBehavior が merge で、優先の低い管理設定だけが有効にしている。"
    if decision == MERGE_ADMIN:
        return (
            head + "利用者の設定に false があり、端末の ndf はこの組み合わせでは起動しない。"
            "利用者の設定は変えず、管理者に最も優先される管理設定で有効にするよう頼む"
        )
    return (
        head + "端末の ndf は、最も優先される管理設定か利用者の設定で有効と確かめられたものだけを起動する。"
        f'{user_settings} の enabledPlugins に "{key}": true を足すか、管理者に最も優先される管理設定で有効にするよう頼む'
    )


def _claude_key(
    key: str, entries: list[tuple[Any, Path]], managed: Managed, known: Mapping[str, Any] | None
) -> tuple[list[Path], str | None]:
    """1 つのキーの導入のうち取得元の方針で候補にしてよいパスと、外したときの理由（許可なら None）。"""
    name = key.partition("@")[2]
    paths = [path for _, path in entries]
    verdict = marketplace_verdict(name, known, managed)
    if verdict is not None:
        return paths, f"マーケットプレイスの取得元の方針（{verdict}）"
    if _declared(name, managed):  # 管理者が取得元を指定したマーケットプレイスは、管理者が配った導入だけ
        managed_paths = [path for scope, path in entries if scope == "managed"]
        return (
            (managed_paths, None)
            if managed_paths
            else (paths, "管理者が取得元を指定したマーケットプレイスで、管理者の配った導入が無いこと")
        )
    return paths, None


def _claude_survey(environ: Mapping[str, str], cwd: Path, managed_dir: Path | None, mdm: Sequence[Path] | None) -> Survey:
    """Claude Code の候補と案内。管理の源・設定・取得元の記録は、要るときに 1 回だけ読み、案内も同じ結果から作る。"""
    installs = _claude_installs(environ, cwd)
    if not installs:  # 当てはまる NDF の導入が無ければ、設定をどれも読まない
        return Survey()
    config = _claude_dir(environ)
    files = _managed_files(_default_managed() if managed_dir is None else managed_dir)
    mdm = _managed_preferences("com.anthropic.claudecode.plist") if mdm is None else mdm
    managed = None if files is None else managed_sources(config / "remote-settings.json", mdm, files)
    blocker = UNREADABLE if managed is None else claude_blocker(managed)
    if managed is None or blocker is not None:
        every = [path for entries in installs.values() for _, path in entries]
        return Survey([], [(lambda: every, _blocked_note("Claude Code", str(blocker)))])
    # Claude Code は作業ディレクトリの .claude の設定を読む（Git のルートではない）
    settings = _Lazy([cwd / ".claude" / "settings.local.json", cwd / ".claude" / "settings.json", config / "settings.json"])
    known = _json_dict(config / "plugins" / "known_marketplaces.json") if _uses_marketplace_policy(managed) else None
    found = Survey()
    for key, entries in installs.items():
        paths, reason = _claude_key(key, entries, managed, known)
        if reason is not None:
            found.notes.append((functools.partial(list, paths), _blocked_note(key, reason)))
            continue
        decision = claude_decision(key, settings, managed.sources)
        if decision == ENABLED:
            found.roots.extend(paths)
        elif decision in (MERGE, MERGE_ADMIN):
            found.notes.append((functools.partial(list, paths), _merge_note(key, decision, config / "settings.json")))
    return found


def _versions(directory: Path) -> list[Path]:
    return sorted(p for p in directory.iterdir() if p.is_dir())


def _codex_survey(environ: Mapping[str, str], cwd: Path, paths: CodexPaths | None) -> Survey:
    """Codex の候補と案内。バージョンのディレクトリは、候補にするマーケットプレイスと、案内が要るときにだけ列挙する。"""
    home = _codex_dir(environ)
    cache = home / "plugins" / "cache"
    if not cache.is_dir():
        return Survey()
    installs = {m.name: m / PLUGIN_NAME for m in sorted(p for p in cache.iterdir() if p.is_dir()) if (m / PLUGIN_NAME).is_dir()}
    if not installs:  # NDF のあるマーケットプレイスが 1 つでもあるときだけ、管理の保存先を求めて設定を 1 回だけ読む
        return Survey()
    paths = _default_codex() if paths is None else paths
    managed = codex_managed(paths)
    blocker = UNREADABLE if managed is None else codex_blocker(managed)
    view = None if managed is None or blocker is not None else codex_layers(home, cwd, managed, paths.system)
    off = None
    if managed is not None and view is not None:
        features = merged_features(view.layers)  # 型の確かめ・認証方式・プラグインの機能は、同じ重ねた結果から判定する
        blocker = features_blocker(features) or (None if features is None else auth_mode_conflict(managed, features))
        if blocker is None and features is not None:
            off = plugins_feature_off(managed, features, view.admin)

    def every() -> list[Path]:
        return [p for d in installs.values() for p in _versions(d)]

    if off == "user":  # 利用者の設定で止めたときは、管理者ではなく、その設定を確かめるよう案内する
        return Survey([], [(every, _user_feature_note(home))])
    if off == "admin" and blocker is None:
        blocker = "管理者が置いた設定の features.plugins"
    if blocker is not None or view is None:
        return Survey([], [(every, _blocked_note("Codex", str(blocker or UNREADABLE)))])
    found = [p for name, d in installs.items() if enabled_codex(f"{PLUGIN_NAME}@{name}", view.layers) for p in _versions(d)]
    return Survey(found)


def survey(
    environ: Mapping[str, str],
    cwd: Path,
    managed: Path | None = None,
    mdm: Sequence[Path] | None = None,
    codex: CodexPaths | None = None,
) -> Survey:
    """有効と確かめられ、`cwd` に当てはまる導入のプラグインルートの候補（実体のパス。重なりは 1 つ）と、外した導入の案内。"""
    claude = _claude_survey(environ, cwd, managed, mdm)
    other = _codex_survey(environ, cwd, codex)
    roots = list(dict.fromkeys(root.resolve() for root in (*claude.roots, *other.roots)))
    return Survey(roots, [*claude.notes, *other.notes])


def candidates(
    environ: Mapping[str, str],
    cwd: Path,
    managed: Path | None = None,
    mdm: Sequence[Path] | None = None,
    codex: CodexPaths | None = None,
) -> list[Path]:
    """`survey` の候補だけ。"""
    return survey(environ, cwd, managed, mdm, codex).roots


def main(argv: list[str] | None = None, environ: Mapping[str, str] = os.environ) -> int:
    """候補から `bin/ndf` を選び、引数のまま `os.execve` する。見つからなければ 1 行を出して 3 を返す。"""
    args = sys.argv[1:] if argv is None else argv
    # 同じバージョンが並ぶときは入れ元を選ぶ（試用のバージョンから入れたとき、入れる前も後も同じ導入へ渡すため）
    found = survey(environ, Path.cwd())
    chosen = pick(found.roots, prefer=lambda: origin(Path(os.path.abspath(__file__))))
    if chosen is None:
        # 外した導入のうち、このコンテナから起動できるパスを持つものだけを案内する（設定は読み直さない）
        notes = [note for paths, note in found.notes if pick(paths()) is not None]
        for note in notes:
            print(note, file=sys.stderr)
        if notes:
            return PRECONDITION
        searched = f"{_claude_dir(environ) / 'plugins' / 'installed_plugins.json'}・{_codex_dir(environ) / 'plugins' / 'cache'}"
        print(
            f"ndf: 導入済みの NDF のプラグインが見つからない（{searched}）。"
            "Claude Code か Codex で NDF を入れ、/ndf:install-wrapper の手順で入れ直す",
            file=sys.stderr,
        )
        return PRECONDITION
    target = chosen / "bin" / "ndf"
    env = {**environ, DIGEST_ENV: digest(Path(__file__))}
    try:
        os.execve(str(target), [str(target), *args], env)
    except OSError as exc:
        print(f"ndf: {target} を起動できない（{exc}）", file=sys.stderr)
        return PRECONDITION
    return 0  # os.execve が戻るのは差し替えたテストだけ


if __name__ == "__main__":
    sys.exit(main())
