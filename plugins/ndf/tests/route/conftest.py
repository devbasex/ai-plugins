"""route のテストが共有する fixture。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from ndf.core.route import lint


@pytest.fixture
def work(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    """設定を置いた作業場所と、`--result`・`--log-dir`・`--causes-log` の引数。"""
    root = tmp_path / "repo"
    (root / ".ndf").mkdir(parents=True)
    monkeypatch.chdir(root)
    monkeypatch.setattr(lint, "step_budget", lambda: 1000.0)
    monkeypatch.setattr(lint, "default_branch_env_allow", lambda _cwd: ())  # git を起動しない
    args = SimpleNamespace(
        result=str(tmp_path / "out" / "result.json"), log_dir=str(tmp_path / "logs"), causes_log=str(tmp_path / "causes.jsonl")
    )
    return SimpleNamespace(root=root, args=args, logs=tmp_path / "logs")
