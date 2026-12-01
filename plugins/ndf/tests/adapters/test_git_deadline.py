"""締め切りのある `Git`（#4295）。"""

from __future__ import annotations

import subprocess
import time

import pytest

from ndf.adapters import git


def test_a_deadline_gives_the_remaining_seconds_to_each_start(tmp_path, monkeypatch):
    """締め切りのある `Git` は起動のたびに残りの秒を時間の上限にし、時間切れを `GitError` にする（#4295）。"""
    seen: list[float] = []

    def spawn(args, **kwargs):
        seen.append(kwargs["timeout"])
        raise subprocess.TimeoutExpired(args, kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", spawn)
    g = git.Git(tmp_path, deadline=time.monotonic() + 30)
    for call in (lambda: g.attempt("status"), lambda: g.run_bytes("status")):
        with pytest.raises(git.GitError, match="締め切り"):
            call()
    assert len(seen) == 2 and all(0 < s <= 30 for s in seen)
