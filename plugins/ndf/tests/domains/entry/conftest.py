"""ランチャーのテストの共通の fixture（#5214）。"""

from __future__ import annotations

import importlib.util
import sys
import pytest
from launcher_support import LAUNCHER


@pytest.fixture(scope="module")
def ndf_cli():
    spec = importlib.util.spec_from_file_location("ndf_cli_under_test", LAUNCHER)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclass は定義の時にモジュールを sys.modules から引く
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop(spec.name, None)


@pytest.fixture
def world(tmp_path):
    config = tmp_path / "claude"
    project = tmp_path / "proj"
    (project / ".git").mkdir(parents=True)
    nowhere = tmp_path / "nowhere"  # 管理の設定などの保存先。無いので無いものとして扱われる
    env = {"CLAUDE_CONFIG_DIR": str(config), "CODEX_HOME": str(tmp_path / "codex")}
    return tmp_path, config, project, nowhere, env
