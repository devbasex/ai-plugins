"""会話の始めに、新しいバージョンに合わせていない設定が残っていれば、数と打つコマンドを 1 行で知らせる（#6855）。"""

from __future__ import annotations

import json

import git_sandbox
import pytest
from ndf.core import upgrades

from ._hooks import advise_text, call_entry, sample

HEAD = "【NDF の設定】"


def _start(cwd, runtime="claude", source="startup"):
    return advise_text(call_entry(runtime, "SessionStart", sample(runtime, "SessionStart", cwd, source=source))) or ""


@pytest.fixture
def repo(tmp_path):
    git_sandbox.sh(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / ".ndf").mkdir()
    (tmp_path / ".ndf" / "project.json").write_text(json.dumps({"version": 1, "phase": "initial"}), encoding="utf-8")
    return tmp_path


def _record(repo, ids):
    rows = {i: {"state": "declined", "reason": "使わない", "ndf_version": None} for i in ids}
    (repo / ".ndf" / "upgrades.json").write_text(json.dumps({"version": 1, "items": rows}), encoding="utf-8")


@pytest.mark.parametrize("runtime", ["claude", "codex"])
def test_残る項目があるときだけ案内が出て_記録すると出ない(repo, runtime):
    left = [i.id for i in upgrades.open_items(upgrades.folder_repo(repo))]
    assert "queue-assignee" in left  # 済んだかを設定から決められない項目も数える
    (repo / "src").mkdir()
    lines = [line for line in _start(repo / "src", runtime).splitlines() if line.startswith(HEAD)]
    assert len(lines) == 1 and f"{len(left)} 件" in lines[0] and "ndf settings upgrades" in lines[0] and len(lines[0]) < 200
    _record(repo, left[1:])
    assert "1 件" in _start(repo, runtime)
    _record(repo, left)
    assert HEAD not in _start(repo, runtime)


def test_再開した会話と_NDF_の設定の無いリポジトリでは出ない(repo):
    assert HEAD not in _start(repo, source="resume")
    (repo / ".ndf" / "project.json").unlink()
    assert HEAD not in _start(repo)
