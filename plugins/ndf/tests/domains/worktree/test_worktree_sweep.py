"""片付けのスクリプト（`sweep`）: マージした PR と閉じて 14 日たった PR の worktree とブランチを消し、残すものを知らせる。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterable, Optional

from ndf.adapters.git import Git
from ndf.adapters.github import Pull
from ndf.core import places
from ndf.domains.worktree import create, outcomes, sweep, sweep_decide, trash

NOW = datetime(2026, 12, 13, tzinfo=timezone.utc)


def _closed(days: int) -> str:
    return (NOW - timedelta(days=days)).isoformat().replace("+00:00", "Z")


def _idle(branch: str) -> bool:
    """どのブランチも、実行中の `ndf run` が使っていない。"""
    return False


class FakeHub:
    def __init__(
        self, by_head: dict[str, list[Pull]], by_number: Optional[dict[int, Pull]] = None, issues: Optional[dict[int, str]] = None
    ) -> None:
        self.by_head, self.by_number, self.issues = by_head, by_number or {}, issues or {}

    def pulls_by_head(self, branches: Iterable[str]) -> dict[str, list[Pull]]:
        return {b: self.by_head[b] if b in self.by_head else [] for b in branches}

    def pulls(self, numbers: Iterable[int]) -> dict[int, Optional[Pull]]:
        return {n: self.by_number.get(n) for n in numbers}

    def nodes(self, numbers: Iterable[int], node: str, fields: str) -> dict[int, dict]:
        return {n: {"state": self.issues[n]} if n in self.issues else {} for n in numbers}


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
    assert sweep_decide.verdict([state("closed", True)], NOW, issue_closed=False) == sweep_decide.ISSUE_OPEN
    assert sweep_decide.verdict([state("closed", True)], NOW, issue_closed=True) == sweep_decide.MERGED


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


def test_Issue_が閉じて_PR_の無い作業場所を消し_未保存の変更があれば_Issue_を添えて残す(main_repo: Path, run_git: Callable) -> None:
    """PR の無い `run/<番号>` は、Issue が閉じていて未コミットの変更も未 push のコミットも無ければ消す（#6751）。"""
    clean = create.create(main_repo, "run/7").path
    still_open = create.create(main_repo, "run/8").path
    dirty = create.create(main_repo, "run/9").path
    (dirty / "README.md").write_text("changed", encoding="utf-8")
    run_git(dirty, "add", "README.md")
    local = create.create(main_repo, "run/10").path
    (local / "more.txt").write_text("y", encoding="utf-8")
    run_git(local, "add", "-A")
    run_git(local, "commit", "-q", "-m", "push していない")
    unknown = create.create(main_repo, "feat/no-pr").path
    hub = FakeHub({}, issues={7: "CLOSED", 8: "OPEN", 9: "CLOSED", 10: "CLOSED"})

    rec = sweep.sweep(main_repo, hub, _idle, now=NOW)

    branches = run_git(main_repo, "branch", "--list")
    assert not clean.exists() and "run/7" not in branches
    assert still_open.exists() and dirty.exists() and local.exists() and unknown.exists()
    kept = {i["issue"]: i for i in sweep.kept_issue_items(rec)}
    assert sorted(kept) == [9, 10]  # 開いた Issue と Issue のブランチでないものは知らせない
    assert "未コミットの変更" in kept[9]["reason"] and kept[9]["worktrees"] == [str(dirty)]
    assert "push していないコミット" in kept[10]["reason"]


def test_開いた_Issue_の作業場所は_同じ名前のブランチの前の_PR_が済んでいても消さず_知らせもしない(
    main_repo: Path, run_git: Callable
) -> None:
    """設計の PR がマージされた後も Issue は続く。消すのは Issue が閉じてから（#7857）。"""
    trees = {n: _pushed(main_repo, run_git, f"run/{n}") for n in (7, 8, 9, 10, 11, 12)}
    (trees[8][0] / "run-8.txt").write_text("直しかけの設計", encoding="utf-8")
    (trees[12][0] / "run-12.txt").write_text("閉じた後に残った変更", encoding="utf-8")
    (trees[9][0] / "more.txt").write_text("y", encoding="utf-8")
    run_git(trees[9][0], "add", "-A")
    run_git(trees[9][0], "commit", "-q", "-m", "push していない")
    run_git(main_repo, "fetch", "-q", "origin")
    by_head = {f"run/{n}": [_pull(n + 100, f"run/{n}", head, n != 10, _closed(20))] for n, (_, head) in trees.items()}
    hub = FakeHub(by_head, issues={7: "OPEN", 8: "OPEN", 9: "OPEN", 10: "OPEN", 11: "CLOSED", 12: "CLOSED"})

    rec = sweep.sweep(main_repo, hub, _idle, now=NOW)

    assert [n for n, (tree, _) in trees.items() if tree.exists()] == [7, 8, 9, 10, 12]
    assert [i["issue"] for i in sweep.kept_issue_items(rec)] == [12]  # 頼むのは閉じた Issue のものだけ


# NOTE: 現状固定。`_remove_branch` の構造を直す前に、worktree を外せずにブランチを残す項目の中身（理由の文・Issue の添え方）を固定する。
def test_現状固定_worktree_を外せないブランチの項目(main_repo: Path, run_git: Callable) -> None:
    dirty = create.create(main_repo, "run/9").path
    (dirty / "README.md").write_text("changed", encoding="utf-8")
    run_git(dirty, "add", "README.md")
    locked_wt, locked_head = _pushed(main_repo, run_git, "feat/l")
    run_git(main_repo, "worktree", "lock", str(locked_wt))
    run_git(main_repo, "fetch", "-q", "origin")
    hub = FakeHub({"feat/l": [_pull(1, "feat/l", locked_head, True, _closed(1))]}, issues={9: "CLOSED"})

    rec = sweep.sweep(main_repo, hub, _idle, now=NOW)

    got = {i["name"]: i for i in rec.items if i["kind"] == sweep.BRANCH}
    assert got == {
        "feat/l": {
            "kind": sweep.BRANCH,
            "name": "feat/l",
            "result": outcomes.KEPT,
            "reason": "worktree を外せなかったため残す（locked の worktree（git worktree unlock の後に片付ける））",
        },
        "run/9": {
            "kind": sweep.BRANCH,
            "name": "run/9",
            "result": outcomes.KEPT,
            "issue": 9,
            "worktrees": [str(dirty)],
            "reason": "worktree を外せなかったため残す（追跡しているファイルに未コミットの変更が 1 件ある（README.md））",
        },
    }


# NOTE: 現状固定。`sweep` の構造を直す前に、ブランチ戦略が残すブランチ（本番ブランチ）を消さずに項目へ残す振る舞いを固定する。
def test_現状固定_ブランチ戦略が残すブランチの項目(main_repo: Path, run_git: Callable) -> None:
    head = run_git(main_repo, "rev-parse", "main").strip()
    hub = FakeHub({"main": [_pull(1, "main", head, True, _closed(1))]})

    rec = sweep.sweep(main_repo, hub, _idle, now=NOW)

    assert "main" in run_git(main_repo, "branch", "--list", "main")
    assert [i for i in rec.items if i["kind"] == sweep.BRANCH] == [
        {"kind": sweep.BRANCH, "name": "main", "result": outcomes.KEPT, "reason": "PR の head が本番ブランチ main のため残す"}
    ]
