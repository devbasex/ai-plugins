"""Codex の管理の設定とシステムの設定を読む処理（`codex_managed`・`codex_layers`）の振る舞いを固定する（I-006 の前）。

無いファイルは読み飛ばし、あるのに読めない・形が違うものは判定できない（None）として扱う。利用者の設定は読めなければ空として扱う。
"""

from __future__ import annotations

import base64
import plistlib
from pathlib import Path

import pytest


def _b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


def _paths(ndf_cli, tmp: Path, mdm: tuple[Path, ...] = ()):
    return ndf_cli.codex.CodexPaths(
        managed=tmp / "managed_config.toml",
        system=tmp / "config.toml",
        requirements=tmp / "requirements.toml",
        mdm=mdm,
    )


def _deny(monkeypatch, *names: str) -> None:
    real = Path.read_bytes

    def denied(path):
        if path.name in names:
            raise PermissionError(path)
        return real(path)

    monkeypatch.setattr(Path, "read_bytes", denied)


# --- codex_managed


def test_managed_all_absent_is_empty(ndf_cli, tmp_path):
    got = ndf_cli.codex.codex_managed(_paths(ndf_cli, tmp_path, (tmp_path / "none.plist",)))
    assert got == ndf_cli.codex.CodexManaged([], [])


def test_managed_absent_under_a_file_is_absent(ndf_cli, tmp_path):
    """親がファイル（NotADirectoryError）でも無いものとして扱う。"""
    (tmp_path / "f").write_text("")
    paths = ndf_cli.codex.CodexPaths(
        managed=tmp_path / "f" / "m.toml", system=tmp_path / "f" / "s.toml", requirements=tmp_path / "f" / "r.toml", mdm=()
    )
    assert ndf_cli.codex.codex_managed(paths) == ndf_cli.codex.CodexManaged([], [])


def test_managed_files_are_read(ndf_cli, tmp_path):
    (tmp_path / "managed_config.toml").write_text("a = 1\n")
    (tmp_path / "requirements.toml").write_text("b = 2\n")
    got = ndf_cli.codex.codex_managed(_paths(ndf_cli, tmp_path))
    assert got == ndf_cli.codex.CodexManaged([{"a": 1}], [{"b": 2}])


def test_managed_mdm_comes_before_files_in_order(ndf_cli, tmp_path):
    (tmp_path / "managed_config.toml").write_text("a = 3\n")
    (tmp_path / "requirements.toml").write_text("b = 4\n")
    first = tmp_path / "one.plist"
    first.write_bytes(plistlib.dumps({"config_toml_base64": _b64("a = 1\n"), "requirements_toml_base64": _b64("b = 1\n")}))
    second = tmp_path / "two.plist"
    second.write_bytes(plistlib.dumps({"config_toml_base64": _b64("a = 2\n"), "other": "x"}))
    got = ndf_cli.codex.codex_managed(_paths(ndf_cli, tmp_path, (first, tmp_path / "absent.plist", second)))
    assert got == ndf_cli.codex.CodexManaged([{"a": 1}, {"a": 2}, {"a": 3}], [{"b": 1}, {"b": 4}])


def test_managed_mdm_without_keys_adds_nothing(ndf_cli, tmp_path):
    plist = tmp_path / "p.plist"
    plist.write_bytes(plistlib.dumps({"unrelated": 1}))
    assert ndf_cli.codex.codex_managed(_paths(ndf_cli, tmp_path, (plist,))) == ndf_cli.codex.CodexManaged([], [])


@pytest.mark.parametrize(
    "data",
    [
        b"not a plist",
        plistlib.dumps(["a", "list"]),
        plistlib.dumps({"config_toml_base64": "!!!"}),
        plistlib.dumps({"requirements_toml_base64": _b64("= broken")}),
        plistlib.dumps({"config_toml_base64": 1}),
    ],
)
def test_managed_bad_mdm_is_undecided(ndf_cli, tmp_path, data):
    plist = tmp_path / "p.plist"
    plist.write_bytes(data)
    (tmp_path / "managed_config.toml").write_text("a = 1\n")
    assert ndf_cli.codex.codex_managed(_paths(ndf_cli, tmp_path, (plist,))) is None


@pytest.mark.parametrize("name", ["managed_config.toml", "requirements.toml"])
def test_managed_broken_file_is_undecided(ndf_cli, tmp_path, name):
    (tmp_path / name).write_text("= broken")
    assert ndf_cli.codex.codex_managed(_paths(ndf_cli, tmp_path)) is None


@pytest.mark.parametrize("name", ["managed_config.toml", "requirements.toml"])
def test_managed_non_utf8_file_is_undecided(ndf_cli, tmp_path, name):
    (tmp_path / name).write_bytes(b"\xff\xfe")
    assert ndf_cli.codex.codex_managed(_paths(ndf_cli, tmp_path)) is None


@pytest.mark.parametrize("name", ["managed_config.toml", "requirements.toml", "p.plist"])
def test_managed_unreadable_file_is_undecided(ndf_cli, tmp_path, monkeypatch, name):
    (tmp_path / "managed_config.toml").write_text("a = 1\n")
    (tmp_path / "requirements.toml").write_text("b = 1\n")
    plist = tmp_path / "p.plist"
    plist.write_bytes(plistlib.dumps({}))
    _deny(monkeypatch, name)
    assert ndf_cli.codex.codex_managed(_paths(ndf_cli, tmp_path, (plist,))) is None


def test_managed_directory_in_place_of_file_is_undecided(ndf_cli, tmp_path):
    (tmp_path / "managed_config.toml").mkdir()
    assert ndf_cli.codex.codex_managed(_paths(ndf_cli, tmp_path)) is None


# --- codex_layers のシステム・ユーザーの設定


def _layers(ndf_cli, tmp: Path, managed=None):
    home = tmp / "codex"
    home.mkdir(exist_ok=True)
    cwd = tmp / "work"
    cwd.mkdir(exist_ok=True)
    managed = managed or ndf_cli.codex.CodexManaged([{"m": 1}], [])
    return ndf_cli.codex.codex_layers(home, cwd, managed, tmp / "system.toml")


def test_layers_without_system(ndf_cli, tmp_path):
    (tmp_path / "codex").mkdir()
    (tmp_path / "codex" / "config.toml").write_text("u = 1\n")
    got = _layers(ndf_cli, tmp_path)
    assert got.layers == [{"m": 1}, {"u": 1}]
    assert got.admin == frozenset({0})


def test_layers_with_system_is_last_and_admin(ndf_cli, tmp_path):
    (tmp_path / "system.toml").write_text("s = 1\n")
    got = _layers(ndf_cli, tmp_path)
    assert got.layers == [{"m": 1}, {}, {"s": 1}]
    assert got.admin == frozenset({0, 2})


@pytest.mark.parametrize("data", [b"= broken", b"\xff\xfe"])
def test_layers_broken_system_is_undecided(ndf_cli, tmp_path, data):
    (tmp_path / "system.toml").write_bytes(data)
    assert _layers(ndf_cli, tmp_path) is None


def test_layers_unreadable_system_is_undecided(ndf_cli, tmp_path, monkeypatch):
    (tmp_path / "system.toml").write_text("s = 1\n")
    _deny(monkeypatch, "system.toml")
    assert _layers(ndf_cli, tmp_path) is None


def test_layers_broken_user_config_is_empty(ndf_cli, tmp_path):
    """利用者の設定は読めなくても None にせず、空の層として扱う。"""
    (tmp_path / "codex").mkdir()
    (tmp_path / "codex" / "config.toml").write_text("= broken")
    got = _layers(ndf_cli, tmp_path)
    assert got.layers == [{"m": 1}, {}]
