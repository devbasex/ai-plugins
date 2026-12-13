"""`ndf run` のテストが共有するもの: 起点のリポジトリ（`repo`）と、名前を添えて打つ git。テストごとに記録の DBOS を閉じる。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from ndf.domains.run import record


def git(cwd: Path, *args: str) -> str:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    return subprocess.run(["git", *who, *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for key in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(key, "t")
    for key in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(key, "t@example.com")
    seed, main = tmp_path / "seed", tmp_path / "main"
    (seed / ".ndf").mkdir(parents=True)
    (seed / ".ndf/project.json").write_text(json.dumps({"test": {"suites": [{"name": "l", "kind": "lint", "command": "lint"}]}}))
    (seed / "a.txt").write_text("0\n")
    git(seed, "init", "-b", "main")
    git(seed, "add", "-A")
    git(seed, "commit", "-m", "始め")
    git(tmp_path, "clone", "--bare", str(seed), "origin.git")
    git(tmp_path, "clone", str(tmp_path / "origin.git"), str(main))
    return main


@pytest.fixture(autouse=True)
def _close_record():
    yield
    record.stop_dbos()
