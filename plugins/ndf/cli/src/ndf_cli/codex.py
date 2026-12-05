"""Codex の導入を候補にしてよいかの判定（#5214）。

管理の設定と管理要件・設定の層（管理 → 信頼済みのプロジェクト → ユーザー → システム）を Codex 0.173.0 と同じ規則で読み、
`[plugins."ndf@<マーケットプレイス>"]` の `enabled` と `features` の値で決める。読んだ設定は判定にだけ使い、値を出力にも記録にも載せない。
"""

from __future__ import annotations

import functools
import plistlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import codex_trust, places, report, sources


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


def _optional_toml(path: Path) -> list[dict[str, Any]] | None:
    """あれば読む TOML の設定。無ければ空、1 つの辞書に読めればそれだけを持つリスト、あるのに読めなければ None。"""
    loaded = sources.load(path, sources.parse_toml)
    if loaded is sources.ABSENT:
        return []
    return [loaded] if isinstance(loaded, dict) else None


def codex_managed(paths: CodexPaths) -> CodexManaged | None:
    """MDM の `config_toml_base64`・`requirements_toml_base64`、`managed_config.toml`、`requirements.toml` を 1 回ずつ読む。

    あるのに読めないもの、MDM の値が base64 の TOML でないものが 1 つでもあれば None（管理者の方針を確かめられない）。
    """
    configs: list[dict[str, Any]] = []
    requirements: list[dict[str, Any]] = []
    for path in paths.mdm:
        prefs = sources.load(path, plistlib.loads)
        if prefs is sources.ABSENT:
            continue
        if not isinstance(prefs, dict):
            return None
        for name, into in (("config_toml_base64", configs), ("requirements_toml_base64", requirements)):
            if name in prefs:
                loaded = sources.toml_text(prefs[name])
                if loaded is None:
                    return None
                into.append(loaded)
    for path, into in ((paths.managed, configs), (paths.requirements, requirements)):
        file = _optional_toml(path)
        if file is None:
            return None
        into.extend(file)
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
    for name in (_AGENT_INSTANCES, "plugins"):
        # Codex は機能の値を真偽値（構造を持つ機能は表も）として読み、それ以外は管理要件の固定より先に設定ごと拒む
        if name in features.table and not _feature_value_ok(name, features.table[name]):
            return f"解釈できない設定の features.{name}"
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


@dataclass(frozen=True)
class CodexLayers:
    """Codex の設定の層（優先の高い順）と、そのうち管理者が置く層（MDM・`managed_config.toml`・システム）の位置。"""

    layers: list[Mapping[str, Any]]
    admin: frozenset[int]


def codex_layers(codex_home: Path, cwd: Path, managed: CodexManaged, system: Path) -> CodexLayers | None:
    """Codex の設定を、管理（MDM → ファイル）→ 信頼済みのプロジェクト（`cwd` に近い順）→ ユーザー → システムの順に 1 回ずつ読む。

    プロジェクトのルートと信頼は、プロジェクトを外した層を重ねて決める。システムの設定があるのに読めなければ None。
    """
    system_config = _optional_toml(system)
    if system_config is None:
        return None
    user = sources.toml_dict(codex_home / "config.toml") or {}
    outer = [*managed.configs, user, *system_config]
    raw_markers = _first(outer, "project_root_markers")
    markers = tuple(raw_markers) if isinstance(raw_markers, list) and all(isinstance(m, str) for m in raw_markers) else (".git",)
    root = codex_trust.project_of(cwd, markers)
    trust = codex_trust.trust_map(outer)

    @functools.cache
    def repo() -> Path | None:
        # Git のリポジトリは、Codex と同じく、ルートのマーカーによらず作業ディレクトリから上へたどった最初の `.git` から求める。
        # 既定のマーカー（.git）なら、ルートを求めたときの結果を使い回す。信頼がそこまで進んだときに初めて 1 回だけ読む
        first = (root if (root / ".git").exists() else None) if markers == (".git",) else codex_trust.nearest_git(cwd)
        return codex_trust.git_trust_root(first)

    projects: list[Mapping[str, Any]] = []
    for directory in (cwd, *cwd.parents):
        if codex_trust.trusted(directory, root, repo, trust):
            loaded = sources.toml_dict(directory / ".codex" / "config.toml")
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


def default_codex() -> CodexPaths:
    return CodexPaths(mdm=tuple(places.managed_preferences("com.openai.codex.plist")))


def _user_feature_note(home: Path) -> str:
    return (
        "ndf: 導入済みの NDF（Codex）は、利用者の Codex の設定の [features] の plugins が有効でないので起動しない。"
        f"{home / 'config.toml'} か、作業ディレクトリのプロジェクトの .codex/config.toml の [features] を確かめる"
    )


def _versions(directory: Path) -> list[Path]:
    return sorted(p for p in directory.iterdir() if p.is_dir())


def codex_survey(environ: Mapping[str, str], cwd: Path, paths: CodexPaths | None) -> report.Survey:
    """Codex の候補と案内。バージョンのディレクトリは、候補にするマーケットプレイスと、案内が要るときにだけ列挙する。"""
    home = places.codex_dir(environ)
    cache = home / "plugins" / "cache"
    if not cache.is_dir():
        return report.Survey()
    installs = {
        m.name: m / places.PLUGIN_NAME for m in sorted(p for p in cache.iterdir() if p.is_dir()) if (m / places.PLUGIN_NAME).is_dir()
    }
    if not installs:  # NDF のあるマーケットプレイスが 1 つでもあるときだけ、管理の保存先を求めて設定を 1 回だけ読む
        return report.Survey()
    paths = default_codex() if paths is None else paths
    managed = codex_managed(paths)
    blocker = report.UNREADABLE if managed is None else codex_blocker(managed)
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
        return report.Survey([], [(every, _user_feature_note(home))])
    if off == "admin" and blocker is None:
        blocker = "管理者が置いた設定の features.plugins"
    if blocker is not None or view is None:
        return report.Survey([], [(every, report.blocked_note("Codex", str(blocker or report.UNREADABLE)))])
    found = [p for name, d in installs.items() if enabled_codex(f"{places.PLUGIN_NAME}@{name}", view.layers) for p in _versions(d)]
    return report.Survey(found)
