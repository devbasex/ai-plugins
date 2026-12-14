"""同じリポジトリの同じ参照を複数のプロセスが同時に fetch しても、参照の更新のぶつかりで止まらない（#5956）。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import git_sandbox
import pytest

from ndf.adapters import git

NEW_GIT = "error: fetching ref refs/remotes/origin/main failed: incorrect old value provided"
OLD_GIT = f"error: cannot lock ref 'refs/remotes/origin/main': is at {'a' * 40} but expected {'b' * 40}"
LOCKED = "error: cannot lock ref 'refs/remotes/origin/main': Unable to create '/w/main.lock': File exists."

FETCH = (
    "import sys; from pathlib import Path; from ndf.adapters.git import Git; Git(Path(sys.argv[1])).fetch_branch_or_raise('origin', 'main')"
)

# 送る側の git が pack を作る前（受ける側が参照の古い値を読んだ後）に、2 つのプロセスがそろうまで待つ
BARRIER = """#!/bin/sh
: > "{arrived}/$$"
n=0
while [ "$(ls "{arrived}" | wc -l)" -lt 2 ] && [ "$n" -lt 400 ]; do sleep 0.05; n=$((n+1)); done
exec "$@"
"""


def test_two_processes_fetching_the_same_branch_at_once_both_pass(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    monkeypatch.setenv("PYTHONPATH", str(Path(git.__file__).parents[2]))
    upstream, clone, arrived, hook = (tmp_path / name for name in ("upstream", "clone", "arrived", "barrier.sh"))
    git_sandbox.sh(tmp_path, "init", "-q", "-b", "main", str(upstream))
    git_sandbox.sh(upstream, "commit", "-q", "--allow-empty", "-m", "1")
    git_sandbox.sh(tmp_path, "clone", "-q", str(upstream), str(clone))
    git_sandbox.sh(upstream, "commit", "-q", "--allow-empty", "-m", "2")
    arrived.mkdir()
    hook.write_text(BARRIER.format(arrived=arrived), encoding="utf-8")
    hook.chmod(0o755)
    git_sandbox.sh(tmp_path, "config", "--global", "uploadpack.packObjectsHook", str(hook))

    started = [subprocess.Popen([sys.executable, "-c", FETCH, str(clone)], stderr=subprocess.PIPE, text=True) for _ in range(2)]
    errors = [proc.communicate(timeout=60)[1] for proc in started]

    assert [proc.returncode for proc in started] == [0, 0], errors
    assert len(list(arrived.iterdir())) == 2  # 2 つとも同じ古い値を読んでから更新した
    assert git_sandbox.sh(clone, "rev-parse", "origin/main") == git_sandbox.sh(upstream, "rev-parse", "main")


@pytest.mark.parametrize(
    ("stderr", "calls"),
    [(NEW_GIT, git.FETCH_ATTEMPTS), (OLD_GIT, git.FETCH_ATTEMPTS), (LOCKED, git.FETCH_ATTEMPTS), ("fatal: couldn't find remote ref x", 1)],
)
def test_fetch_retries_only_ref_races_up_to_the_limit(stderr: str, calls: int, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(git, "FETCH_RETRY_SECONDS", 0)
    seen: list[list[str]] = []

    def runner(args: list[str], cwd: object) -> git.Completed:
        seen.append(args)
        return git.Completed(1, "", stderr)

    assert git.Git(runner=runner).fetch_branch("origin", "main") == git.Completed(1, "", stderr)
    assert len(seen) == calls
