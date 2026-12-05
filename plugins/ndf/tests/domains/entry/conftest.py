"""ランチャーのテストの共通の fixture（#5214）。"""

from __future__ import annotations

import importlib.util
import sys
import pytest
from launcher_support import LAUNCHER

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
