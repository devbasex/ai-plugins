"""ndf --version と、入れたランチャーとプラグインのランチャーの食い違いの確かめ（#5214）。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from ndf import cli, identity
from ndf.domains.entry import cli as entry_cli

PLUGIN_ROOT = Path(__file__).resolve().parents[3]


def plugin_with_launcher(base: Path, version: str, launcher_text: str) -> Path:
    (base / ".claude-plugin").mkdir(parents=True)
    (base / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": "ndf", "version": version}))
    (base / "cli" / "src" / "ndf_cli").mkdir(parents=True)
    (base / "cli" / "src" / "ndf_cli" / "__init__.py").write_text(launcher_text)
    return base


def test_launcher_hint_is_silent_when_digest_matches_or_absent(tmp_path):
    root = plugin_with_launcher(tmp_path / "p", "11.3.0", "print(1)\n")
    same = hashlib.sha256(b"print(1)\n").hexdigest()
    assert entry_cli.launcher_hint(root, same) is None
    assert entry_cli.launcher_hint(root, None) is None


def test_launcher_hint_names_version_and_command_when_digest_differs(tmp_path):
    root = plugin_with_launcher(tmp_path / "p", "11.3.0", "print(2)\n")
    hint = entry_cli.launcher_hint(root, hashlib.sha256(b"print(1)\n").hexdigest())
    assert hint == "ndf: 入れたランチャーがプラグイン 11.3.0 のランチャーと違う。ndf self install で入れ直す"


def test_launcher_hint_ignores_missing_launcher_file(tmp_path):
    (tmp_path / ".claude-plugin").mkdir()
    (tmp_path / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": "ndf", "version": "1.0.0"}))
    assert entry_cli.launcher_hint(tmp_path, "abc") is None


def test_version_prints_plugin_version(capsys, monkeypatch):
    monkeypatch.delenv("NDF_LAUNCHER_DIGEST", raising=False)
    assert cli.main(["--version"]) == 0
    out = capsys.readouterr().out
    assert out == f"ndf {identity.version_of(identity.ROOT)}\n"


def test_run_drops_digest_from_own_environment_and_hints_on_stderr(capsys, monkeypatch, tmp_path):
    root = plugin_with_launcher(tmp_path / "p", "11.3.0", "print(2)\n")
    monkeypatch.setattr(identity, "ROOT", root)
    monkeypatch.setenv("NDF_LAUNCHER_DIGEST", "0" * 64)
    assert cli.main(["--version"]) == 0
    captured = capsys.readouterr()
    assert captured.out == "ndf 11.3.0\n"
    assert "入れ直す" in captured.err and captured.err.count("\n") == 1
    assert "NDF_LAUNCHER_DIGEST" not in os.environ  # 子へ引き継がない


def test_digest_is_dropped_even_for_other_commands(monkeypatch, tmp_path):
    root = plugin_with_launcher(tmp_path / "p", "11.3.0", "print(2)\n")
    monkeypatch.setattr(identity, "ROOT", root)
    monkeypatch.setenv("NDF_LAUNCHER_DIGEST", hashlib.sha256(b"print(2)\n").hexdigest())
    cli.main(["--help"])
    assert "NDF_LAUNCHER_DIGEST" not in os.environ


def test_bin_ndf_passes_the_uv_it_used_as_ndf_uv_bin():
    text = (PLUGIN_ROOT / "bin" / "ndf").read_text()
    assert re.search(r'^export NDF_UV_BIN="\$uv_bin"$', text, re.MULTILINE)
    assert subprocess.run(["bash", "-n", str(PLUGIN_ROOT / "bin" / "ndf")]).returncode == 0
