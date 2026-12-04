"""導入済みの NDF のプラグインを探して `bin/ndf` を呼ぶランチャー（#5214）。

標準ライブラリだけを読み、NDF の本体を import しない（入れた先にはこのファイルしか無い）。ファイルを読むだけで書かない。
候補は、Claude Code の導入の記録と Codex のプラグインの保存先のうち、利用者が有効にしていて、今の作業場所に当てはまる導入だけである。
`ndf` が PATH に無いセッションでは、`python3 -I <プラグインのディレクトリ>/cli/src/ndf_cli/__init__.py self install` で直に打つ。
"""

from __future__ import annotations

import hashlib
import json
import os
import plistlib
import sys
import tomllib
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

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


def pick(roots: Iterable[Path]) -> Path | None:
    """`bin/ndf` が実行でき、`plugin.json` のバージョンを読める候補のうち、バージョンの最も大きいもの。"""
    best: tuple[tuple[int, ...], Path] | None = None
    for root in roots:
        if not os.access(root / "bin" / "ndf", os.X_OK) or not (root / "bin" / "ndf").is_file():
            continue
        key = _plugin_version(root)
        if key is not None and (best is None or key > best[0]):
            best = (key, root)
    return None if best is None else best[1]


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


def managed_sources(remote: Path, mdm: Sequence[Path], managed: Sequence[Path]) -> list[Mapping[str, Any]] | None:
    """Claude Code の管理の 3 つの源（サーバー管理設定のキャッシュ・MDM の plist・管理の設定のファイル）を上から順に返す。

    無い源は空の辞書。ファイルがあるのに読めない・形が違う源が 1 つでもあれば None。
    キャッシュ `remote` は設定の辞書そのものを持つ形として読む（実物で形を確かめられていない。形が違えば None）。
    """
    remote_source: dict[str, Any] = {}
    if remote.exists():
        loaded = _json_dict(remote)
        if loaded is None:
            return None
        remote_source = loaded
    mdm_flags: dict[str, Any] = {}
    mdm_found = False
    for path in mdm:
        if not path.exists():
            continue
        try:
            with path.open("rb") as handle:
                loaded = plistlib.load(handle)
        except (OSError, ValueError, plistlib.InvalidFileException):
            return None
        if not isinstance(loaded, dict):
            return None
        mdm_found = True
        mdm_flags = {**_plugins_flags(loaded), **mdm_flags}
    mdm_source: dict[str, Any] = {"enabledPlugins": mdm_flags} if mdm_found else {}
    file_flags: dict[str, Any] = {}
    file_found = False
    for path in managed:  # 優先の高いものが前。前の値を残す
        if not path.exists():
            continue
        loaded = _json_dict(path)
        if loaded is None:
            return None
        file_found = True
        file_flags = {**_plugins_flags(loaded), **file_flags}
    file_source: dict[str, Any] = {"enabledPlugins": file_flags} if file_found else {}
    return [remote_source, mdm_source, file_source]


def enabled_claude(key: str, files: Sequence[Path], sources: Sequence[Mapping[str, Any]] | None) -> bool:
    """Claude Code で `enabledPlugins` の `key` が有効と確かめられるか。項目が無ければ偽。"""
    if sources is None:
        return False
    if any(_plugins_flags(source).get(key) is False for source in sources):
        return False
    top = next((source for source in sources if source), None)
    if top is not None and key in _plugins_flags(top):
        return _plugins_flags(top)[key] is True
    for path in files:
        flags = _plugins_flags(_json_dict(path) or {})
        if key in flags:
            return flags[key] is True
    return False


def _toml_dict(path: Path) -> dict[str, Any] | None:
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except (OSError, ValueError):
        return None


def _plugin_table(config: Mapping[str, Any], key: str) -> Mapping[str, Any] | None:
    plugins = config.get("plugins")
    table = plugins.get(key) if isinstance(plugins, dict) else None
    return table if isinstance(table, dict) else None


def enabled_codex(key: str, codex_home: Path, cwd: Path, managed: Path, system: Path) -> bool:
    """Codex の `[plugins."<key>"]` の `enabled` を、管理 → 信頼済みのプロジェクト → ユーザー → システムの順で決める。"""
    configs: dict[str, dict[str, Any]] = {}
    for name, path in (("managed", managed), ("system", system)):
        if path.exists():
            loaded = _toml_dict(path)
            if loaded is None:
                return False  # 管理・システムの設定が読めないと有効と確かめられない
            configs[name] = loaded
    user = _toml_dict(codex_home / "config.toml") or {}
    raw_markers = user.get("project_root_markers")
    markers = tuple(raw_markers) if isinstance(raw_markers, list) and all(isinstance(m, str) for m in raw_markers) else (".git",)
    root = project_of(cwd, markers)
    projects = user.get("projects")
    entry = projects.get(str(root)) if isinstance(projects, dict) else None
    trusted = isinstance(entry, dict) and entry.get("trust_level") == "trusted"
    ordered: list[Mapping[str, Any]] = []
    if "managed" in configs:
        ordered.append(configs["managed"])
    if trusted:
        for directory in (cwd, *cwd.parents):
            loaded = _toml_dict(directory / ".codex" / "config.toml")
            if loaded is not None:
                ordered.append(loaded)
            if directory == root:
                break
    ordered.append(user)
    if "system" in configs:
        ordered.append(configs["system"])
    for config in ordered:
        table = _plugin_table(config, key)
        if table is not None:
            return table.get("enabled") is True
    return False


def _default_managed() -> Path:
    if sys.platform == "darwin":
        return Path("/Library/Application Support/ClaudeCode")
    return Path("/etc/claude-code")


def _default_mdm(environ: Mapping[str, str]) -> list[Path]:
    if sys.platform != "darwin":
        return []
    base = Path("/Library/Managed Preferences")
    name = "com.anthropic.claudecode.plist"
    user = environ.get("USER", "")
    return [base / name, *([base / user / name] if user else [])]


def _claude_dir(environ: Mapping[str, str]) -> Path:
    return Path(environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")


def _codex_dir(environ: Mapping[str, str]) -> Path:
    return Path(environ.get("CODEX_HOME") or Path.home() / ".codex")


def _claude_candidates(environ: Mapping[str, str], cwd: Path, managed: Path, mdm: Sequence[Path]) -> list[Path]:
    config = _claude_dir(environ)
    record = _json_dict(config / "plugins" / "installed_plugins.json")
    plugins = record.get("plugins") if record else None
    if not isinstance(plugins, dict):
        return []
    project = project_of(cwd)
    extras = sorted(
        (p for p in (managed / "managed-settings.d").glob("*.json") if not p.name.startswith(".")),
        key=lambda p: p.name,
        reverse=True,
    )
    sources = managed_sources(config / "remote-settings.json", mdm, [*extras, managed / "managed-settings.json"])
    files = [project / ".claude" / "settings.local.json", project / ".claude" / "settings.json", config / "settings.json"]
    found: list[Path] = []
    for key, entries in plugins.items():
        if not (isinstance(key, str) and key.startswith(f"{PLUGIN_NAME}@") and isinstance(entries, list)):
            continue
        for item in entries:
            if not isinstance(item, dict) or not isinstance(item.get("installPath"), str):
                continue
            project_path = item.get("projectPath")
            applies = item.get("scope") == "user" or (
                isinstance(project_path, str) and Path(project_path) in (cwd, *cwd.parents)
            )
            if applies and enabled_claude(key, files, sources):
                found.append(Path(item["installPath"]))
    return found


def _codex_candidates(environ: Mapping[str, str], cwd: Path, managed: Path, system: Path) -> list[Path]:
    home = _codex_dir(environ)
    cache = home / "plugins" / "cache"
    found: list[Path] = []
    if not cache.is_dir():
        return found
    for marketplace in sorted(p for p in cache.iterdir() if p.is_dir()):
        versions = marketplace / PLUGIN_NAME
        if versions.is_dir() and enabled_codex(f"{PLUGIN_NAME}@{marketplace.name}", home, cwd, managed, system):
            found.extend(sorted(p for p in versions.iterdir() if p.is_dir()))
    return found


def candidates(
    environ: Mapping[str, str],
    cwd: Path,
    managed: Path | None = None,
    mdm: Sequence[Path] | None = None,
    codex_managed: Path | None = None,
    codex_system: Path | None = None,
) -> list[Path]:
    """有効と確かめられ、`cwd` に当てはまる導入のプラグインルートの候補。重なりは 1 つにする。"""
    claude = _claude_candidates(
        environ, cwd, _default_managed() if managed is None else managed, _default_mdm(environ) if mdm is None else mdm
    )
    codex = _codex_candidates(
        environ,
        cwd,
        Path("/etc/codex/managed_config.toml") if codex_managed is None else codex_managed,
        Path("/etc/codex/config.toml") if codex_system is None else codex_system,
    )
    unique: dict[Path, Path] = {}
    for root in (*claude, *codex):
        unique.setdefault(root.resolve(), root)
    return list(unique.values())


def main(argv: list[str] | None = None, environ: Mapping[str, str] = os.environ) -> int:
    """候補から `bin/ndf` を選び、引数のまま `os.execve` する。見つからなければ 1 行を出して 3 を返す。"""
    args = sys.argv[1:] if argv is None else argv
    chosen = pick(candidates(environ, Path.cwd()))
    if chosen is None:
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
