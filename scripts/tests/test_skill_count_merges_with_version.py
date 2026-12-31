"""Skill を 1 つ足した PR と版上げの PR が、数とバージョンの行で衝突しない（#7754）。実物のファイルを `git merge-tree` で試す。"""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CLAUDE = "plugins/ndf/.claude-plugin/plugin.json"
FILES = (".claude-plugin/marketplace.json", "README.md", "plugins/ndf/README.md", CLAUDE, "plugins/ndf/.codex-plugin/plugin.json")
# Skill の数の書き方（`52 focused NDF skills`・`core 52個`・`元Skills（52個）`・`| 52 個 |`・`実体（52 個）`）
COUNTS = re.compile(r"\d+(?= focused NDF skills)|(?<=core )\d+(?=個)|(?<=Skills（)\d+(?=個)|(?<=\| )\d+(?= 個)|(?<=実体（)\d+(?= 個)")


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    who = ("-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false")
    return subprocess.run(["git", *who, *args], cwd=repo, capture_output=True, text=True, check=False)


def _commit(repo: Path, branch: str, change: Callable[[str], str]) -> None:
    _git(repo, "checkout", "-q", "-B", branch, "main")
    for name in FILES:
        before = (ROOT / name).read_text(encoding="utf-8")
        (repo / name).write_text(change(before), encoding="utf-8")
    assert _git(repo, "commit", "-qam", branch).returncode == 0  # 何も変わらなければ落ちる


def test_a_new_skill_and_a_version_bump_merge_without_a_conflict(tmp_path: Path) -> None:
    version = json.loads((ROOT / CLAUDE).read_text(encoding="utf-8"))["version"]
    _git(tmp_path, "init", "-q", "-b", "main")
    for name in FILES:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text((ROOT / name).read_text(encoding="utf-8"), encoding="utf-8")
    _git(tmp_path, "add", "--all")
    _git(tmp_path, "commit", "-qm", "base")
    _commit(tmp_path, "release", lambda text: text.replace(version, "999.0.0"))
    _commit(tmp_path, "skill", lambda text: COUNTS.sub(lambda m: str(int(m[0]) + 1), text))
    merged = _git(tmp_path, "merge-tree", "--write-tree", "--name-only", "release", "skill")
    assert merged.returncode == 0, merged.stdout
