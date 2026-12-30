"""棚卸しと Issue の担当者（#7118）: 本人の担当と担当者のいない Issue だけを扱い、ほかの人の担当は指示が無ければ書き換えない。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from backlog_estimates import estimate_row

from .conftest import ME, OTHER, REPO

EVERYONE = "--all-assignees"


@pytest.fixture
def shared(repo_dir: Path, git_in, fake) -> Path:
    """本人の担当の #1・担当者のいない #2・ほかの人の担当の #3・2 人で担当する #4 を持つリポジトリ。"""
    git_in(repo_dir, "remote", "add", "origin", f"https://github.com/{REPO}.git")
    for n in (1, 2, 3, 4):
        fake.issue(n, milestone="01")
    fake.milestones["01"] = 1
    fake.assigned.update({1: [ME], 3: [OTHER], 4: [OTHER, ME]})
    return repo_dir


def _numbers(got: dict) -> list[int]:
    return [i["number"] for i in got["items"]]


def _plan(tmp_path: Path, **plan: object) -> str:
    path = tmp_path / "plan.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    return str(path)


def _label(*numbers: int) -> list[dict]:
    row = {"verdict": "ルートコーズ", "updated_at": "2026-11-01T00:00:00Z", "digest": "x", "changes": {"add_labels": ["bug"]}}
    return [{"number": n, **row} for n in numbers]


def _scores(tmp_path: Path, *numbers: int) -> str:
    path = tmp_path / "scores.json"
    path.write_text(json.dumps({"issues": [estimate_row(n, 3) for n in numbers]}), encoding="utf-8")
    return str(path)


def test_指示が無ければ_ほかの人だけの担当の_Issue_は候補にも順位にも入らない(shared: Path, run_issues, tmp_path: Path) -> None:
    got = run_issues("candidates", "--depth", "review", "--add", "3")
    assert (_numbers(got), got["metrics"]["open"]) == ([1, 2, 4], 3)
    assert any("1 件は見ていない" in w for w in got["warnings"])
    ranked = run_issues("rank", "--scores", _scores(tmp_path, 1, 2, 3, 4))
    assert sorted(r["number"] for r in ranked["items"][0]["rows"]) == [1, 2, 4]


def test_指示が無ければ_ほかの人の担当の_Issue_へ書く_plan_を_1_件も書かずに断る(shared: Path, fake, run_issues, tmp_path: Path) -> None:
    run_issues("candidates")
    fake.assigned[2] = [OTHER]  # 候補を集めた後に、ほかの人が担当になった
    got = run_issues("apply", "--plan", _plan(tmp_path, actions=_label(1, 2, 3, 4)))
    assert (got["status"], got["cause"]["kind"], fake.writes) == ("stopped", "precondition", [])
    assert got["summary"].endswith("#2, #3")


def test_指示すると_担当者に関わらずすべての_Issue_を候補_順位_反映で扱う(shared: Path, fake, run_issues, tmp_path: Path) -> None:
    assert _numbers(run_issues("candidates", "--depth", "review", EVERYONE)) == [1, 2, 3, 4]
    ranked = run_issues("rank", "--scores", _scores(tmp_path, 1, 2, 3, 4), EVERYONE)
    assert sorted(r["number"] for r in ranked["items"][0]["rows"]) == [1, 2, 3, 4]
    got = run_issues("apply", "--plan", _plan(tmp_path, actions=_label(3), rank=ranked["metrics"]["digest"]), EVERYONE)
    assert (got["metrics"]["applied"], got["metrics"]["tables"]["written"]) == ([3], ["01"])
    assert fake.issues[3]["labels"] == ["bug"]


def test_ほかの人の担当の_Issue_があるマイルストーンの順位の表は_書き換えずに知らせる(
    shared: Path, fake, run_issues, tmp_path: Path
) -> None:
    fake.descriptions[1] = "### 順位\n\nほかの人の行を含む表\n"
    fake.issue(5, milestone="02")
    fake.milestones["02"] = 2
    run_issues("candidates")
    digest = run_issues("rank", "--scores", _scores(tmp_path, 1, 2, 4, 5))["metrics"]["digest"]
    got = run_issues("apply", "--plan", _plan(tmp_path, rank=digest))
    assert got["metrics"]["tables"]["written"] == ["02"]
    assert [(x["operation"], x["milestones"]) for x in got["metrics"]["not_done"]] == [("rank_table", ["01"])] and got["warnings"]
    assert fake.descriptions[1] == "### 順位\n\nほかの人の行を含む表\n"


def test_本人を読めなければ_担当者で絞らずに知らせ_承認を検証できないので書き込みは断る(
    shared: Path, fake, run_issues, tmp_path: Path
) -> None:
    fake.me = None
    got = run_issues("candidates", "--depth", "review")
    assert _numbers(got) == [1, 2, 3, 4] and any("絞っていない" in w for w in got["warnings"])
    refused = run_issues("apply", "--plan", _plan(tmp_path, actions=_label(3)))
    assert (refused["cause"]["kind"], fake.writes) == ("precondition", [])
