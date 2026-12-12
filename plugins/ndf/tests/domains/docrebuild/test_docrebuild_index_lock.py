"""直しのコミットへ HEAD を進める処理と、インデックスのロック（#5392 の決定 1 の手順 4）。インデックスは偽物で確かめられないので、一時の実リポジトリを使う。"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import socket
import subprocess
from dataclasses import replace
from pathlib import Path
from typing import Any

import psutil
import pytest

from ndf.adapters import git
from ndf.domains.docrebuild import held_fix
from ndf.domains.docrebuild.drive import Precondition

from .test_docrebuild_gate import REPO, state
from .test_gate_incomplete_fixes import C1, HEAD_DOC, RECORD, SCOPE, _git, _head, _masking, _owners, _raw, repo

__all__ = ["repo", "state"]  # fixture を、この module でも効かせる


def _made(repo: Path) -> tuple[held_fix.CheckRecord, str, Path]:
    """`repo` の `doc.md` を直した記録と、その直しのコミットと、scratch。"""
    for key, value in (("user.name", "t"), ("user.email", "t@example.com")):
        _git(repo, "config", key, value)
    g, scratch = git.Git(repo), repo.parent / "scratch"
    places = held_fix.find_places(g)
    index = held_fix.committed_lines(g, "HEAD", ["doc.md"])
    (repo / "doc.md").write_text("# 直した\n", encoding="utf-8")
    blobs, hold = held_fix.public_check(places, scratch, _raw(repo, "doc.md"), {"doc.md": HEAD_DOC.encode()}, [], _masking)
    assert hold is None
    rec = replace(RECORD, head=_head(repo), candidates=("doc.md",), index=index)
    return rec, held_fix.commit_blobs(places, scratch, rec, blobs, "直し\n", held_fix.PublicRules([], _masking)), scratch


def _advance(repo: Path, rec: held_fix.CheckRecord, commit: str, scratch: Path) -> None:
    held_fix.advance(held_fix.find_places(git.Git(repo)), scratch, commit, rec, {"doc.md": _head(repo, f"{commit}:doc.md")}, REPO)


def test_advance_moves_head_and_only_the_candidate_rows_of_the_index(repo: Path) -> None:
    (repo / "other.txt").write_text("追跡していない\n", encoding="utf-8")
    rec, commit, scratch = _made(repo)
    assert _head(repo) == rec.head  # コミットを作るだけでは動かない
    _advance(repo, rec, commit, scratch)
    assert _head(repo) == commit and _head(repo, "HEAD~1") == rec.head
    assert _git(repo, "status", "--porcelain").splitlines() == ["?? other.txt"]


def test_advance_does_not_overwrite_a_staged_candidate(repo: Path, state: Path) -> None:
    rec, commit, scratch = _made(repo)
    (repo / "doc.md").write_text("# 利用者がステージした\n", encoding="utf-8")
    _git(repo, "add", "doc.md")
    staged = _git(repo, "ls-files", "-s")
    with pytest.raises(held_fix.IndexMoved) as got:
        _advance(repo, rec, commit, scratch)
    assert got.value.paths == ("doc.md",) and _head(repo) == rec.head and _git(repo, "ls-files", "-s") == staged
    assert not (repo / ".git" / "index.lock").exists() and _owners(state) == []


def test_advance_refuses_when_head_has_moved(repo: Path) -> None:
    rec, commit, scratch = _made(repo)
    _git(repo, "commit", "-q", "--allow-empty", "-m", "利用者のコミット")
    theirs, rows = _head(repo), _git(repo, "ls-files", "-s")
    with pytest.raises(Precondition):
        _advance(repo, rec, commit, scratch)
    assert _head(repo) == theirs and _git(repo, "ls-files", "-s") == rows


def _owner(state: Path) -> Path:
    return state / "reading-index-locks" / "o__r" / f"{C1}.json"


def _locked(repo: Path) -> Any:
    return held_fix.index_locked(repo / ".git" / "index", repo.parent / "scratch", SCOPE, C1)


def test_the_index_is_locked_while_it_is_held_and_left_alone_on_failure(repo: Path, state: Path) -> None:
    before = (repo / ".git" / "index").read_bytes()
    (repo / "new.txt").write_text("x\n", encoding="utf-8")
    with pytest.raises(RuntimeError), _locked(repo):
        assert _owner(state).is_file()
        assert subprocess.run(["git", "add", "new.txt"], cwd=repo, capture_output=True, check=False).returncode != 0
        raise RuntimeError("止める")
    assert (repo / ".git" / "index").read_bytes() == before
    assert not (repo / ".git" / "index.lock").exists() and not _owner(state).exists()


@pytest.mark.parametrize("fails", [False, True], ids=["done", "failed"])
def test_the_owner_record_is_dropped_before_the_lock_is_released(
    repo: Path, state: Path, monkeypatch: pytest.MonkeyPatch, fails: bool
) -> None:
    """記録はロックを持つ間に消す。放した後に消すと、その間にロックを取った、同じ確認のほかの実行の記録を消しうる。"""
    drop, held = held_fix._drop_owner, []

    def watched(*args: Any) -> None:
        held.append((repo / ".git" / "index.lock").exists())
        drop(*args)

    monkeypatch.setattr(held_fix, "_drop_owner", watched)
    with contextlib.suppress(RuntimeError), _locked(repo):
        if fails:
            raise RuntimeError("止める")
    assert held == [True] and not _owner(state).exists() and not (repo / ".git" / "index.lock").exists()


def test_a_file_of_the_user_in_the_state_dir_is_not_taken_as_the_owner_record(repo: Path) -> None:
    """確認の `--state-dir` に、所有の記録と同じ形のファイルがあっても、使わず、消さない。"""
    theirs = repo.parent / "scratch" / f"index-lock-{C1}.json"
    theirs.write_text(json.dumps({"host": "h", "pid": 1, "start": 0.0, "dev": 1, "ino": 1}), encoding="utf-8")
    before = theirs.read_bytes()
    with _locked(repo):
        pass
    assert theirs.read_bytes() == before


def test_stale_locks_are_judged_and_replaced_by_one_run_at_a_time(repo: Path, state: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """失効の確かめから取り直しまでの間は、同じインデックスのロックを取る処理に入れない。別の作業場所のインデックスの処理は待たせない。"""
    lock, other_index = repo / ".git" / "index.lock", repo.parent / "other" / "index"
    with _locked(repo):
        mine = _owner(state).read_bytes()
    (guard,) = (state / "reading-index-locks" / "o__r").glob("*.lock")
    lock.write_bytes(b"")
    st = lock.stat()
    _owner(state).write_text(json.dumps({**json.loads(mine), "dev": st.st_dev, "ino": st.st_ino}), encoding="utf-8")
    _owner(state).chmod(0o600)
    shut = []

    def dead(*args: Any) -> bool:
        with guard.open("r+") as other:
            try:
                fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                shut.append(True)
        with held_fix._one_taker(other_index, SCOPE):  # 待たされると、待つ上限で `Precondition` になる
            return False

    monkeypatch.setattr(held_fix, "_owner_alive", dead)
    with _locked(repo):
        pass
    assert shut == [True] and not lock.exists()


def test_the_owner_record_is_not_written_inside_a_worktree(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """記録はホスト名を持つので、`git add -A` に入りうる場所へ書かない。"""
    monkeypatch.setenv("NDF_MVV_STATE_DIR", str(repo / "state"))
    with pytest.raises(OSError, match="NDF_MVV_STATE_DIR"), _locked(repo):
        pass
    assert not (repo / ".git" / "index.lock").exists() and _git(repo, "status", "--porcelain") == ""


def _dead_process() -> tuple[int, float]:
    return 2**31 - 2, 0.0


def _this_process() -> tuple[int, float]:
    return os.getpid(), psutil.Process().create_time()


@pytest.mark.parametrize(
    ("record", "process", "reclaimed"),
    [("same", _dead_process, True), ("same", _this_process, False), ("other-inode", _dead_process, False), ("none", None, False)],
    ids=["stale", "running", "other-inode", "no-record"],
)
def test_only_its_own_stale_lock_is_reclaimed(repo: Path, state: Path, record: str, process: Any, reclaimed: bool) -> None:
    """決定 1: 所有の記録・ホスト・プロセス・inode がそろった失効したロックだけを回収する。"""
    lock, owner = repo / ".git" / "index.lock", _owner(state)
    owner.parent.mkdir(parents=True)
    lock.write_bytes(b"")
    if process is not None:
        pid, start = process()
        st = lock.stat()
        ino = st.st_ino + (record == "other-inode")
        owner.write_text(json.dumps({"host": socket.gethostname(), "pid": pid, "start": start, "dev": st.st_dev, "ino": ino}))
        owner.chmod(0o600)
    if reclaimed:
        with _locked(repo):
            pass
        assert not lock.exists() and not owner.exists()
    else:
        with pytest.raises(Precondition), _locked(repo):
            pass
        assert lock.exists()
