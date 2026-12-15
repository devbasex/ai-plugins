"""作り直し用の作業場所を消さない理由（`merged.remove_redo` の `stopped`）の現状固定テスト。

NOTE: 現状固定。期待値は #6143 のリファクタリングの前のコードの出力をそのまま記録したもの。理由を調べる順と文言を固定する。
移行中の廃止語を含む文言は、その語を含まない前後で固定する（件数のラチェットを増やさない）。
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Callable, Optional

import pytest

from ndf.adapters.git import Git, worktree_identity
from ndf.domains.worktree import create, merged

WS, SPRINT = "redo/ws", "feat/sprint"


@pytest.fixture
def world(main_repo: Path, run_git: Callable[..., str]) -> dict[str, Any]:
    """作り直し用の作業場所（`WS`）と、移す先の作業場所（`SPRINT`）。記録は消してよい状態で返す。"""
    ws = create.create(main_repo, WS).path
    target = create.create(main_repo, SPRINT).path
    start = run_git(ws, "rev-parse", "HEAD").strip()
    redo = {
        "needed": True,
        "created": True,
        "done": True,
        "workspace": {"path": str(ws), "branch": WS},
        "identity": worktree_identity(ws),
        "worktree": str(target),
        "branch": SPRINT,
        "merged": [],
        "start": start,
        "take_in": None,
    }
    return {"main": main_repo, "ws": ws, "target": target, "redo": redo}


def _stopped(world: dict[str, Any], taken_over: bool = False, **over: Any) -> Optional[str]:
    redo = {**world["redo"], **over}
    rec, _ = merged.remove_redo(Git(world["main"]), lambda: (redo, taken_over))
    return rec.stopped


@pytest.mark.parametrize("over", [{"created": False}, {"needed": False}])
def test_a_record_ndf_did_not_make_is_refused(world: dict[str, Any], over: dict[str, Any]) -> None:
    assert _stopped(world, **over) == "NDF が作った記録が無い"


def test_a_workspace_taken_over_is_refused(world: dict[str, Any]) -> None:
    assert _stopped(world, taken_over=True) == "後の開き直しがこの作業場所を引き継いで使っている"


def test_a_redo_not_merged_yet_is_refused(world: dict[str, Any]) -> None:
    assert _stopped(world, done=False) == "この作り直しのコミットは、まだ今の作業場所へマージし終えていない"


def test_a_path_that_is_not_the_branch_worktree_is_refused(world: dict[str, Any], tmp_path: Path) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    real = str(plain.resolve())
    assert _stopped(world, workspace={"path": str(plain), "branch": WS}) == f"記録のパス {real} がブランチ {WS} の worktree でない"
    ws = str(Path(world["ws"]).resolve())
    assert (
        _stopped(world, workspace={"path": str(world["ws"]), "branch": "other"}) == f"記録のパス {ws} がブランチ other の worktree でない"
    )


def test_a_worktree_made_again_is_refused(world: dict[str, Any]) -> None:
    ws = str(Path(world["ws"]).resolve())
    want = f"記録のパス {ws} の worktree は、NDF が作ったものと確かめられない（外した後に作り直されたか、識別の値を読めない）"
    assert _stopped(world, identity="other") == want


def test_no_branch_and_no_worktree_is_not_refused(world: dict[str, Any], tmp_path: Path) -> None:
    assert _stopped(world, workspace={"path": str(tmp_path / "none"), "branch": "nope"}) is None


def test_a_worktree_without_its_branch_is_refused(world: dict[str, Any], run_git: Callable[..., str]) -> None:
    run_git(world["main"], "update-ref", "-d", f"refs/heads/{WS}")
    ws = str(Path(world["ws"]).resolve())
    assert _stopped(world) == f"ブランチ {WS} が無いのに worktree {ws} がある"


def test_a_branch_without_its_worktree_is_refused(world: dict[str, Any], run_git: Callable[..., str]) -> None:
    shutil.rmtree(world["ws"])
    run_git(world["main"], "worktree", "prune")
    ws = str(Path(world["ws"]).resolve())
    got = _stopped(world)
    assert got is not None
    assert got.startswith(f"worktree {ws} が無く、ブランチ {WS} が NDF の作ったものと確かめられない。")
    assert got.endswith(f"中身を確かめて git branch -d {WS}")


def test_a_target_on_another_branch_is_refused(world: dict[str, Any]) -> None:
    target = str(Path(world["target"]).resolve())
    got = _stopped(world, branch="other")
    assert got is not None and got.startswith(f"マージする先の作業場所 {target} がブランチ other を checkout していない。戻してから")


def test_a_commit_not_taken_in_is_refused(world: dict[str, Any], run_git: Callable[..., str]) -> None:
    (Path(world["ws"]) / "detail.md").write_text("詳細\n", encoding="utf-8")
    run_git(world["ws"], "add", "detail.md")
    run_git(world["ws"], "commit", "-q", "-m", "詳細設計")
    sha = run_git(world["ws"], "rev-parse", "HEAD").strip()
    assert _stopped(world) == f"ブランチ {WS} に、マージも cherry-pick もしていないコミットがある（{sha[:12]}）"


def test_a_redo_fully_taken_in_is_removed(world: dict[str, Any]) -> None:
    assert _stopped(world) is None
    assert not Path(world["ws"]).exists()
