"""ランチャーのテスト（tests/domains/entry/test_launcher*.py）が共有する、導入の記録・設定ファイルの組み立て（#5214）。"""

from __future__ import annotations

import json
import plistlib
from pathlib import Path

LAUNCHER = Path(__file__).resolve().parents[2] / "cli" / "src" / "ndf_cli" / "__init__.py"
MP = "ai-plugins"
KEY = f"ndf@{MP}"


def make_root(base: Path, version: str, executable: bool = True) -> Path:
    root = base
    (root / "bin").mkdir(parents=True)
    (root / ".claude-plugin").mkdir()
    (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": "ndf", "version": version}))
    script = root / "bin" / "ndf"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o755 if executable else 0o644)
    return root


def record(config: Path, entries: list[dict]) -> None:
    (config / "plugins").mkdir(parents=True, exist_ok=True)
    (config / "plugins" / "installed_plugins.json").write_text(json.dumps({"version": 2, "plugins": {KEY: entries}}))


def settings(path: Path, enabled: bool | None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({} if enabled is None else {"enabledPlugins": {KEY: enabled}}))


def no_codex_policy(ndf_cli, nowhere: Path, **kw):
    """Codex の管理の設定の保存先をすべて無い場所にする（`kw` で一部だけ差し替える）。"""
    base = {"managed": nowhere / "cm.toml", "system": nowhere / "cs.toml", "requirements": nowhere / "cr.toml", "mdm": ()}
    return ndf_cli.codex.CodexPaths(**{**base, **kw})


def cands(ndf_cli, env, cwd, nowhere, **kw):
    return ndf_cli.launch.candidates(
        env, cwd, managed=kw.pop("managed", nowhere / "m"), mdm=kw.pop("mdm", []), codex=kw.pop("codex", no_codex_policy(ndf_cli, nowhere))
    )


def codex_config(home: Path, body: str) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.toml").write_text(body)


TOP_MERGE = {"managedSourcesBehavior": "merge", "permissions": {}}
LOWER_TRUE = {"enabledPlugins": {KEY: True}}


def merge_world(ndf_cli, tmp: Path, config: Path, keys: dict[str, Path], monkeypatch) -> None:
    """管理者が merge にし、優先の低い管理設定（管理のファイル）だけが keys を true にした状態。"""
    (config / "plugins").mkdir(parents=True, exist_ok=True)
    plugins = {key: [{"scope": "user", "installPath": str(root)}] for key, root in keys.items()}
    (config / "plugins" / "installed_plugins.json").write_text(json.dumps({"version": 2, "plugins": plugins}))
    plist = tmp / "mdm.plist"  # 上の源（MDM）が merge にし、方針の項目を持つが NDF の項目を持たない
    plist.write_bytes(plistlib.dumps(TOP_MERGE))
    monkeypatch.setattr(ndf_cli.places, "managed_preferences", lambda name: [plist] if "claudecode" in name else [])
    managed = tmp / "managed"
    managed.mkdir()
    (managed / "managed-settings.json").write_text(json.dumps({"enabledPlugins": dict.fromkeys(keys, True)}))
    monkeypatch.setattr(ndf_cli.places, "default_managed", lambda: managed)
    monkeypatch.setattr(ndf_cli.codex, "default_codex", lambda: no_codex_policy(ndf_cli, tmp / "nowhere"))


GIT_SOURCE = {"source": "git", "url": "https://github.com/devbasex/ai-plugins.git"}


def claude_world(ndf_cli, tmp: Path, config: Path, scope: str = "user") -> Path:
    """有効にした Claude Code の導入 1 件と、その取得元の記録。"""
    root = make_root(tmp / "r1", "11.2.2")
    record(config, [{"scope": scope, "installPath": str(root)}])
    settings(config / "settings.json", True)
    (config / "plugins" / "known_marketplaces.json").write_text(json.dumps({MP: {"source": GIT_SOURCE}}))
    return root


def with_managed(tmp: Path, body: dict) -> Path:
    managed = tmp / "managed"
    managed.mkdir(exist_ok=True)
    (managed / "managed-settings.json").write_text(json.dumps(body))
    return managed


def codex_world(tmp: Path, project: Path) -> Path:
    home = tmp / "codex"
    root = make_root(home / "plugins" / "cache" / MP / "ndf" / "11.2.2", "11.2.2")
    codex_config(home, f'[plugins."{KEY}"]\nenabled = true\n[projects."{project}"]\ntrust_level = "trusted"\n')
    return root


def linked_worktree(tmp: Path) -> tuple[Path, Path]:
    """git worktree add と同じ形の記録を持つ、元のリポジトリ main と linked worktree wt。"""
    main, wt = tmp / "main", tmp / "wt"
    record_dir = main / ".git" / "worktrees" / "wt"
    record_dir.mkdir(parents=True)
    (main / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (record_dir / "commondir").write_text("../..\n")
    (record_dir / "gitdir").write_text(f"{wt / '.git'}\n")
    wt.mkdir()
    (wt / ".git").write_text(f"gitdir: {record_dir}\n")
    return main, wt
