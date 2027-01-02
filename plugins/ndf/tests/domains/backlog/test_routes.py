"""候補の経路 diff-identifier・sub-issue・no-milestone・closed-milestone と、親 → 子の辺を順位の依存に入れる処理。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from backlog_estimates import estimate_row as _est

from ndf.adapters.git import Git
from ndf.domains.backlog import collect

AFTER, BEFORE = "2999-01-01T00:00:00Z", "2000-01-01T00:00:00Z"


def test_removed_identifiers_keep_only_tokens_gone_from_the_diff():
    diff = "--- a/x.py\n+++ b/x.py\n-def old_helper(a): return keep_this_one\n+def renamed(a): return keep_this_one\n-plain word\n"
    assert collect.removed_identifiers(diff) == {"old_helper"}


def _since(repo_dir: Path, git_in) -> str:
    (repo_dir / "lib.py").write_text("def old_helper():\n    return still_here_name\n")
    (repo_dir / "other.py").write_text("still_here_name = 1\n")
    git_in(repo_dir, "add", ".")
    git_in(repo_dir, "commit", "-q", "-m", "add")
    base = git_in(repo_dir, "rev-parse", "HEAD").strip()
    (repo_dir / "lib.py").write_text("def new_helper():\n    return 1\n")
    git_in(repo_dir, "commit", "-q", "-am", "rename")
    return base


@pytest.mark.parametrize(("primary", "shown"), [("redmine", "#R9"), ("github", "#9")])
def test_the_note_on_dropped_issues_writes_the_number_of_the_tracker(repo_dir: Path, primary: str, shown: str):
    """外した番号は、管理先が Redmine なら `#R番号` で知らせる（#7151）。"""
    (repo_dir / ".ndf").mkdir(exist_ok=True)
    (repo_dir / ".ndf/project.json").write_text(json.dumps({"issues": {"primary": primary}}), encoding="utf-8")
    ask = collect.Ask(None, [9], [], collect.model.DIFF)
    assert collect.collect([], repo_dir, ask, {}).notes[0].endswith(f"外した: {shown}")


def test_candidates_pick_identifier_sub_issue_and_closed_milestone(repo_dir, git_in, fake, run_issues):
    base = _since(repo_dir, git_in)
    fake.issue(1, body="old_helper を消す", milestone="M")
    fake.issue(2, body="still_here_name を直す", milestone="M")
    fake.issue(3, milestone="N", parent=5)
    fake.issue(4, milestone="K", body="親の課題: #6")
    fake.issue(5, milestone="K", state="closed", closed_at=AFTER)
    fake.issue(6, milestone="M", state="closed", closed_at=AFTER)
    fake.issue(7, milestone="N", state="closed", closed_at=BEFORE)
    got = run_issues("candidates", "--repo", "acme/widgets", "--since-ref", base, "--depth", "review")
    routes = {i["number"]: i["routes"] for i in got["items"]}
    assert "diff-identifier" in routes[1] and "diff-identifier" not in routes[2]
    assert "sub-issue" in routes[3] and "sub-issue" in routes[4]
    assert "closed-milestone" in routes[1] and "closed-milestone" in routes[4] and "closed-milestone" not in routes[3]


def test_diff_candidates_do_not_take_the_closed_milestone_route(repo_dir, git_in, fake, run_issues):
    base = _since(repo_dir, git_in)
    fake.issue(1, milestone="M")
    fake.issue(6, milestone="M", state="closed", closed_at=AFTER)
    got = run_issues("candidates", "--repo", "acme/widgets", "--since-ref", base)
    assert got["metrics"]["by_route"]["closed-milestone"] == 0


@pytest.mark.parametrize(("depth", "picked"), [("diff", []), ("review", [1])])
def test_only_a_review_picks_issues_for_having_no_milestone(repo_dir, git_in, fake, run_issues, depth, picked):
    """差分の棚卸しは、ほかの経路に当たらないマイルストーンの無い Issue を候補にしない（#8187）。"""
    base = _since(repo_dir, git_in)
    fake.issue(1)
    fake.issue(2, milestone="M")
    got = run_issues("candidates", "--repo", "acme/widgets", "--since-ref", base, "--depth", depth)
    assert [i["number"] for i in got["items"] if "no-milestone" in i["routes"]] == picked
    assert [i["number"] for i in got["items"]] == ([1, 2] if depth == "review" else [])


def test_diff_candidates_keep_issues_without_a_milestone_found_by_other_routes(repo_dir: Path, git_in):
    """差分・件名・`--add`・起点の後に作られて見積の無いことで当たった Issue は、マイルストーンが無くても残る（#8187）。"""
    base = _since(repo_dir, git_in)
    git_in(repo_dir, "commit", "-q", "--allow-empty", "-m", "直す （#3）")

    def issue(n: int, body: str = "", created_at: str = BEFORE) -> dict:
        return {"number": n, "title": f"Issue {n}", "body": body, "milestone": None, "labels": [], "state": "open", "parent": None,
                "created_at": created_at, "updated_at": created_at}  # fmt: skip

    issues = [issue(1, "lib.py を直す"), issue(2, "old_helper を消す"), issue(3), issue(4), issue(5, created_at=AFTER), issue(6)]
    ask = collect.Ask(base, [4], [], collect.model.DIFF, since="2500-01-01T00:00:00Z")
    found = collect.collect(issues, repo_dir, ask, {"99": {"number": 99}})
    assert found.routes == {1: {"diff-path"}, 2: {"diff-identifier"}, 3: {"commit-subject"}, 4: {"manual"}, 5: {"unscored"}}


def test_rank_counts_an_open_child_as_released_by_its_open_parent(repo_dir, fake, run_issues, tmp_path):
    fake.issue(10, milestone="01")
    fake.issue(11, milestone="01", parent=10)
    rows = [_est(n) for n in (10, 11)]
    scores = tmp_path / "s.json"
    scores.write_text(json.dumps({"issues": rows}))
    got = run_issues("rank", "--repo", "acme/widgets", "--scores", str(scores))
    by_num = {r["number"]: r for r in got["items"][0]["rows"]}
    assert by_num[11]["sources"]["rr_oe"] == "dependents" and by_num[10]["sources"]["rr_oe"] == "llm"
    assert [r["number"] for r in got["items"][0]["rows"]] == [11, 10]


def test_child_depending_on_its_parent_does_not_make_a_cycle(repo_dir, fake, run_issues, tmp_path):
    fake.issue(10, milestone="01")
    fake.issue(11, milestone="01", parent=10)
    rows = [_est(10), _est(11, depends_on=[10])]
    scores = tmp_path / "s.json"
    scores.write_text(json.dumps({"issues": rows}))
    assert run_issues("rank", "--repo", "acme/widgets", "--scores", str(scores))["status"] == "ok"


def test_コミットの件名が指す番号を_Redmine_の新旧の書き方からも拾う(tmp_path: Path, git_in) -> None:
    git_in(tmp_path, "init", "-q")
    subjects = ("起点", "直す （#1）", "直す （#R2）", "直す （redmine#3）", "直す （R#4）")
    for subject in subjects:
        git_in(tmp_path, "commit", "-q", "--allow-empty", "-m", subject, identity=True)
    assert collect.commit_refs(Git(tmp_path), f"HEAD~{len(subjects) - 1}") == {1, 2, 3, 4}
