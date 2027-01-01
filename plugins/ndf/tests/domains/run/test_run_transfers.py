"""別のセッションへ渡した Issue（`transfers`。#7593）を、`ndf run <番号>` も流さない。"""

from __future__ import annotations

from pathlib import Path

import pytest
from ndf.adapters import git as git_adapter
from ndf.domains.queue import transfer_settle
from ndf.domains.queue.shape import new_entry
from ndf.domains.run import advance, flow, halt, owners, transfers
from ndf.domains.run import cli as run_cli

from .conftest import git
from .test_run import Fake, _with_phase


@pytest.fixture
def world(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Fake:
    _with_phase(repo, "initial")
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda self: "o/r")
    found = Fake(repo)
    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: found)
    return found


def test_渡した_Issue_は工程を始めずに止まり_ロックも受け持ちも変えず_取り戻すと流れる(repo: Path, world: Fake) -> None:
    folder = repo / ".ndf/run"
    transfers.write_groups(folder, [{"lead": 7, "issues": [7], "at": "", "state": transfers.GIVEN, "note": None}])
    [job] = advance.run_all([7], None, repo)
    assert (job.data["status"], job.data["reason"], job.data["times"]) == (flow.STOPPED, transfers.WHY, [])
    book = owners.read_owners(git_adapter.Git(repo), "origin")
    assert (book.locks, book.owners) == ({}, {})
    transfers.write_groups(folder, [])
    [again] = advance.run_all([7], None, repo)
    assert again.data["status"] == flow.DONE


def test_引き渡しの求めで工程の境目に止まり_push_していない作業が残れば挙げる(
    repo: Path, world: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, create = repo / ".ndf/run", world.create_pr

    def create_then_give(*args: object) -> int:
        halt.request_pause(folder, 7, halt.TRANSFER_REASON)
        return create(*args)

    monkeypatch.setattr(world, "create_pr", create_then_give)
    [job] = advance.run_all([7], None, repo)
    assert (job.data["status"], job.data["reason"]) == (halt.USER_STOP, halt.TRANSFER_REASON)
    g = git_adapter.Git(repo)
    place = transfer_settle.Place(folder, str(repo), folder, new_entry(), world, g)  # type: ignore[arg-type]
    assert transfer_settle.unpushed(place, [7]) == []
    tree = Path(job.data["worktree"])
    (tree / "new.txt").write_text("途中")
    assert transfer_settle.unpushed(place, [7]) == [7]
    git(tree, "add", "-A")
    git(tree, "commit", "-m", "途中")
    assert transfer_settle.unpushed(place, [7]) == [7]
