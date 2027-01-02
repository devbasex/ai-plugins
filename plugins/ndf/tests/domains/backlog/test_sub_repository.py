"""サブリポジトリの棚卸しは、流してよい範囲（`queue.scope`）の中の Issue だけを見て、外の Issue へ書かない（#7103）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ndf.core import places, sub_repository
from ndf.domains.settings import write

REPO = "acme/widgets"


@pytest.fixture
def scoped(repo_dir: Path, git_in, fake) -> Path:
    """範囲のラベルの付いた #1 と、付いていない #2 を持つリポジトリ。"""
    git_in(repo_dir, "remote", "add", "origin", f"https://github.com/{REPO}.git")
    fake.issue(1, labels=("needs",))
    fake.issue(2)
    write.set_value(repo_dir, "queue.scope", "label:needs", "local")
    return repo_dir


def _sub(main: Path) -> None:
    sub_repository.write_rule(places.resolve("ndf-run", main), False)


def _numbers(got: dict) -> list[int]:
    return [i["number"] for i in got["items"]]


def test_サブでなければ_範囲を決めていても開いている_Issue_をすべて候補にする(scoped: Path, run_issues) -> None:
    assert _numbers(run_issues("candidates", "--depth", "review")) == [1, 2]


def test_サブでは_範囲の中の_Issue_だけを候補と順位にし_名指しで足しても外は入らない(scoped: Path, run_issues) -> None:
    _sub(scoped)
    got = run_issues("candidates", "--add", "2", "--depth", "review")
    assert (_numbers(got), got["metrics"]["open"]) == ([1], 1)
    ranked = run_issues("rank")
    assert [e["number"] for e in ranked["metrics"]["excluded"]] == [1]


def test_サブでは_範囲の外の_Issue_を範囲へ入れる反映を_1_件も書かずに断る(scoped: Path, fake, run_issues, tmp_path: Path) -> None:
    _sub(scoped)
    run_issues("candidates")
    row = {"verdict": "そのまま", "updated_at": "2026-11-01T00:00:00Z", "digest": "x", "changes": {"add_labels": ["needs"]}}
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"actions": [{"number": 1, **row}, {"number": 2, **row}]}), encoding="utf-8")
    got = run_issues("apply", "--plan", str(plan))
    assert (got["status"], got["cause"]["kind"], fake.writes) == ("stopped", "precondition", [])
    assert "#2" in got["summary"] and "#1" not in got["summary"]


def test_別のリポジトリを名指しした棚卸しには_打った所の範囲を当てない(scoped: Path, git_in, run_issues) -> None:
    _sub(scoped)
    git_in(scoped, "remote", "set-url", "origin", "https://github.com/acme/other.git")
    assert _numbers(run_issues("candidates", "--repo", REPO, "--depth", "review")) == [1, 2]
