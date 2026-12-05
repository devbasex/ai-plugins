"""ランチャーと `ndf self` のテストの共通の fixture（#5214）。"""

from __future__ import annotations

import importlib.util
import sys
import pytest
from launcher_support import LAUNCHER
from self_support import FakeUv

from ndf.domains.entry import cli as entry_cli, place as places
from ndf.domains.relay import registry

UNDER_TEST = "ndf_cli_under_test"


@pytest.fixture(scope="module")
def ndf_cli():
    """ランチャーのパッケージを別の名前で読み、責務ごとのモジュール（`ndf_cli.launch` など）を属性として持たせる。"""
    package = LAUNCHER.parent
    spec = importlib.util.spec_from_file_location(UNDER_TEST, LAUNCHER, submodule_search_locations=[str(package)])
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclass は定義の時にモジュールを sys.modules から引く
    spec.loader.exec_module(module)
    for path in sorted(package.glob("*.py")):
        if path.stem != "__init__":
            importlib.import_module(f"{UNDER_TEST}.{path.stem}")
    yield module
    for name in [n for n in sys.modules if n == UNDER_TEST or n.startswith(f"{UNDER_TEST}.")]:
        sys.modules.pop(name)


@pytest.fixture
def world(tmp_path):
    config = tmp_path / "claude"
    project = tmp_path / "proj"
    (project / ".git").mkdir(parents=True)
    nowhere = tmp_path / "nowhere"  # 管理の設定などの保存先。無いので無いものとして扱われる
    env = {"CLAUDE_CONFIG_DIR": str(config), "CODEX_HOME": str(tmp_path / "codex")}
    return tmp_path, config, project, nowhere, env


# --- ndf self install・uninstall・status


@pytest.fixture
def box(tmp_path, monkeypatch):
    """利用者の環境（HOME・設定ディレクトリ）を tmp の下へ寄せ、入れ元の確かめを通す。"""
    home = tmp_path / "home"
    home.mkdir()
    for name in ("HOME", "CLAUDE_CONFIG_DIR", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_BIN_HOME", "DEVBASE_SHELLRC_DIR", "ZDOTDIR",
                 "NDF_SELF_PATH", "NDF_SHARED_CONFIG_DIR"):  # fmt: skip
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("NDF_UV_BIN", "/nonexistent/uv")
    monkeypatch.setattr(entry_cli, "own_root_ok", lambda root, environ, cwd: True)
    monkeypatch.setattr(registry, "legacy_running", lambda environ: [])
    return tmp_path


@pytest.fixture
def devbase(box, monkeypatch):
    rc = box / "shellrc"
    rc.mkdir()
    monkeypatch.setenv("DEVBASE_SHELLRC_DIR", str(rc))
    uv = FakeUv()
    monkeypatch.setattr(entry_cli, "run_uv", uv)
    return rc, uv


@pytest.fixture
def plain(box, monkeypatch):
    """devbase でない環境（uv の既定の保存先を FakeUv が返す）。"""
    uv = FakeUv(box / "uvtools", box / "uvbin")
    monkeypatch.setattr(entry_cli, "run_uv", uv)
    monkeypatch.setenv("SHELL", "/bin/bash")
    monkeypatch.setenv("PATH", "/usr/bin")
    return box / "home", uv


@pytest.fixture
def no_mac_ls(monkeypatch):
    """macOS の ACL の判定（実物の /bin/ls）を差し替え、呼ばれたパスを記録する。確かめたいテストは上書きする。"""
    calls = {"acl": [], "tmp": []}
    monkeypatch.setattr(places, "mac_acl_free", lambda real: calls["acl"].append(real) or True)
    monkeypatch.setattr(places, "mac_file_acl_free", lambda tmp: calls["tmp"].append(tmp) or True)
    return calls
