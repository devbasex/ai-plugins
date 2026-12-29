"""ラチェットの基準の衝突を、`ndf run` のマージで数え直す（#7581）。"""

from __future__ import annotations

import json
import shlex
from collections import defaultdict
from pathlib import Path
from typing import Any, Optional

import git_sandbox
import pytest

from ndf import identity
from ndf.adapters.git import Git
from ndf.checks import ratchet, run
from ndf.domains.run import flow, regenerate
from ndf.domains.run.outside import Outside

COMMAND = "check --only copy-dup --write-spec"


class Counting(Outside):
    """生成のコマンドを、子のプロセスを起動せずに `ndf check` のエントリポイントで流す。"""

    def command(self, command: str, worktree: Path, seconds: float, env: Any = None) -> Optional[str]:
        return None if run.main(shlex.split(command)[1:]) == 0 else "件数が基準と合わない"


@pytest.fixture
def merging(plugin, tmp_path, monkeypatch):
    """重複 4 件・基準 4 件のリポジトリで、`mine` へ `theirs` をマージして基準だけを衝突させ、作り直した結果を返す関数。"""
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    monkeypatch.setattr(identity, "ROOT", plugin.root)
    monkeypatch.setattr(run.lint, "scan", lambda *_: defaultdict(set))
    monkeypatch.setattr(run.spec_docs, "check", lambda *_: [])

    def copies(*names: str) -> None:
        for name in names:
            for side in "ab":
                plugin.write(f"src/ndf/{name}_{side}.py", f"def {name}():\n    return 1\n")

    def limit(count: int, commit: str) -> None:
        row = {"max": count, "measured": "2026-01-01", "commit": commit}
        plugin.write(ratchet.RATCHET_REL, json.dumps({"version": 1, "rules": {"copy-dup": row}}, indent=2) + "\n")

    def branch(name: str, count: int, dropped: str, added: str) -> None:
        git_sandbox.sh(plugin.repo, "checkout", "-q", "-b", name, "start")
        for one in dropped:
            (plugin.root / f"src/ndf/{one}_b.py").unlink()
        copies(*added)
        limit(count, name)
        plugin.commit(name)

    def merge(mine: tuple[int, str, str], theirs: tuple[int, str, str]) -> tuple[Optional[str], Path]:
        copies(*"pqrs")
        limit(4, "start")
        rows = [{"paths": [f"plugins/*/{ratchet.RATCHET_REL}"], "command": COMMAND}]
        (plugin.repo / ".ndf").mkdir()
        (plugin.repo / ".ndf/project.json").write_text(json.dumps({"workflow": {"regenerate": rows}}))
        plugin.commit("start")
        git_sandbox.sh(plugin.repo, "branch", "start")
        branch("theirs", *theirs)
        git_sandbox.sh(plugin.repo, "update-ref", "refs/remotes/origin/main", "theirs")
        branch("mine", *mine)
        job = flow.Job(1, tmp_path / "record", plugin.repo, Counting(plugin.repo, "o/r", "Read"))
        job.data.update(worktree=str(plugin.repo), remote="origin", base="main")
        git = Git(plugin.repo)
        assert git.attempt("merge", "theirs").returncode != 0
        return regenerate.settle_generated(job, git, 60, {}), plugin.root / ratchet.RATCHET_REL

    return merge


def _parents(repo: Path) -> int:
    return len(git_sandbox.sh(repo, "rev-list", "--parents", "-1", "HEAD").split()) - 1


def test_both_reductions_are_recounted_and_the_merge_is_committed(plugin, merging):
    note, path = merging((3, "p", ""), (3, "q", ""))
    assert note is None and _parents(plugin.repo) == 2
    assert ratchet.baseline(path)["copy-dup"].max == 2  # どちらの側の 3 でもない
    assert run.main(["--only", "copy-dup"]) == 0


def test_a_count_above_the_limit_of_the_base_is_left_as_a_conflict(plugin, merging):
    # 両側が同じ 2 件を減らし、自分の側だけが 1 件を足した。マージ後の 3 件はマージ先の基準 2 件より多い
    note, path = merging((3, "pq", "t"), (2, "pq", ""))
    assert note is not None and COMMAND in note
    assert _parents(plugin.repo) == 1
    assert "<<<<<<<" in path.read_text(encoding="utf-8")
