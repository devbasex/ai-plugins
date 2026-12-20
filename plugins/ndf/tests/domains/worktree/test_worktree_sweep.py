"""片付けのスクリプト（`sweep`）: マージした PR と閉じて 14 日たった PR の worktree とブランチを消し、残すものを知らせる。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable, Optional

from ndf.adapters.git import Git
from ndf.adapters.github import Pull
from ndf.core import places
from ndf.domains.worktree import create, sweep, sweep_decide, trash

NOW = datetime(2026, 12, 13, tzinfo=timezone.utc)


def _closed(days: int) -> str:
    return (NOW - timedelta(days=days)).isoformat().replace("+00:00", "Z")


def _idle(branch: str) -> bool:
    """どのブランチも、実行中の `ndf run` が使っていない。"""
    return False


class FakeHub:
    def __init__(self, by_head: dict[str, list[Pull]], by_number: Optional[dict[int, Pull]] = None) -> None:
        self.by_head, self.by_number = by_head, by_number or {}

    def pulls_by_head(self, branches: Iterable[str]) -> dict[str, list[Pull]]:
        return {b: self.by_head[b] if b in self.by_head else [] for b in branches}

    def pulls(self, numbers: Iterable[int]) -> dict[int, Optional[Pull]]:
        return {n: self.by_number.get(n) for n in numbers}


def _pushed(main_repo: Path, run_git: Callable, branch: str) -> tuple[Path, str]:
    """worktree を作ってコミットし、origin へ push する（PR の head）。"""
    wt = create.create(main_repo, branch).path
    (wt / f"{branch.replace('/', '-')}.txt").write_text("x", encoding="utf-8")
    run_git(wt, "add", "-A")
    run_git(wt, "commit", "-q", "-m", branch)
    run_git(wt, "push", "-q", "origin", branch)
    return wt, run_git(wt, "rev-parse", "HEAD").strip()


def _pull(number: int, branch: str, head: str, merged: bool, closed: str) -> Pull:
    return Pull(number, "closed", merged, head, branch, "develop", "", "clean", "u", "MEMBER", closed_at=closed)


def test_マージと閉じて15日の_PR_を消し_変更の残るものは知らせる(main_repo: Path, run_git: Callable) -> None:
    merged_wt, merged_head = _pushed(main_repo, run_git, "feat/a")
    (merged_wt / "notes.txt").write_text("keep me", encoding="utf-8")
    (merged_wt / ".venv").mkdir()
    (merged_wt / ".venv" / "x").write_text("", encoding="utf-8")
    closed_wt, closed_head = _pushed(main_repo, run_git, "feat/b")
    recent_wt, recent_head = _pushed(main_repo, run_git, "feat/c")
    dirty_wt, dirty_head = _pushed(main_repo, run_git, "feat/d")
    (dirty_wt / "feat-d.txt").write_text("changed", encoding="utf-8")
    local_wt, local_head = _pushed(main_repo, run_git, "feat/e")
    (local_wt / "more.txt").write_text("y", encoding="utf-8")
    run_git(local_wt, "add", "-A")
    run_git(local_wt, "commit", "-q", "-m", "push していない")
    run_git(main_repo, "fetch", "-q", "origin")
    hub = FakeHub({
        "feat/a": [_pull(1, "feat/a", merged_head, True, _closed(1))],
        "feat/b": [_pull(2, "feat/b", closed_head, False, _closed(15))],
        "feat/c": [_pull(3, "feat/c", recent_head, False, _closed(3))],
        "feat/d": [_pull(4, "feat/d", dirty_head, True, _closed(1))],
        "feat/e": [_pull(5, "feat/e", local_head, True, _closed(1))],
    })  # fmt: skip

    rec = sweep.sweep(main_repo, hub, _idle, now=NOW)

    branches = run_git(main_repo, "branch", "--list", "feat/*")
    assert not merged_wt.exists() and not closed_wt.exists() and "feat/a" not in branches and "feat/b" not in branches
    assert not run_git(main_repo, "ls-remote", "origin", "refs/heads/feat/b").strip()  # 閉じた PR のリモートも消す
    assert run_git(main_repo, "ls-remote", "origin", "refs/heads/feat/a").strip()  # マージしたものは GitHub が消す
    [cand] = trash.candidates(Git(main_repo), "origin/develop")
    assert cand.branch == "feat/a"
    assert (trash.trash_root(Git(main_repo)) / cand.name / "notes.txt").read_text(encoding="utf-8") == "keep me"
    assert not (trash.trash_root(Git(main_repo)) / cand.name / ".venv").exists()  # 作り直せる生成物は捨てる
    assert recent_wt.exists() and dirty_wt.exists() and local_wt.exists()
    notes = "\n".join(sweep.kept_notes(rec))
    assert str(dirty_wt) in notes and "未コミットの変更" in notes
    assert "feat/e" in notes and "push していないコミット" in notes
    assert "feat/c" not in notes  # 閉じて 14 日に満たないものは、知らせずに次の実行へ回す


def test_リリースに入った退避先を消す(main_repo: Path, run_git: Callable) -> None:
    wt, head = _pushed(main_repo, run_git, "feat/a")
    (wt / "notes.txt").write_text("keep me", encoding="utf-8")
    sweep.sweep(main_repo, FakeHub({"feat/a": [_pull(1, "feat/a", head, True, _closed(1))]}), _idle, now=NOW)
    assert len(trash.candidates(Git(main_repo), "origin/develop")) == 1
    run_git(main_repo, "push", "-q", "origin", f"{head}:refs/heads/main")  # 本番ブランチ（main）へ届く
    run_git(main_repo, "fetch", "-q", "origin")

    rec = sweep.sweep(main_repo, FakeHub({}), _idle, now=NOW)

    assert [i["kind"] for i in rec.items] == [sweep.TRASH]
    assert trash.candidates(Git(main_repo), "origin/develop") == []


def test_判断は_PR_の状態と閉じた日数で決まる() -> None:
    state = sweep_decide.PullState
    assert sweep_decide.verdict([], NOW) == sweep_decide.NO_PR
    assert sweep_decide.verdict([state("open", False), state("closed", True)], NOW) == sweep_decide.OPEN
    assert sweep_decide.verdict([state("closed", False, _closed(20)), state("closed", True)], NOW) == sweep_decide.MERGED
    assert sweep_decide.verdict([state("closed", False, _closed(14))], NOW) == sweep_decide.CLOSED
    assert sweep_decide.verdict([state("closed", False, _closed(13))], NOW) == sweep_decide.RECENT
    assert sweep_decide.verdict([state("closed", False, "")], NOW) == sweep_decide.RECENT


def test_閉じた_PR_の_cross_review_の記録を消し_開いている_PR_の分は残す(main_repo: Path) -> None:
    base = places.prepare("cross-work", main_repo)
    folders = {n: base / f"{sweep.review_name(n)}-logs" for n in (7, 8, 9, 10)}
    for folder in folders.values():
        folder.mkdir()
        (folder / "round-1.diff").write_text("x", encoding="utf-8")
    hub = FakeHub({}, {
        7: _pull(7, "feat/x", "", True, _closed(1)),
        8: _pull(8, "feat/y", "", False, _closed(1)),
        9: Pull(9, "open", False, "", "feat/z", "develop", "", "clean", "u", "MEMBER"),
    })  # fmt: skip

    rec = sweep.sweep(main_repo, hub, _idle, now=NOW)

    assert [n for n, f in folders.items() if f.exists()] == [9, 10]  # 開いている PR と、読めない番号の分は残す
    assert sorted(i["name"] for i in rec.items if i["kind"] == sweep.CROSS_LOGS) == ["review-pr-7-logs", "review-pr-8-logs"]
