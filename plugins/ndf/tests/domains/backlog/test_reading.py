"""`ndf issues read` と、確かめ待ちの Issue への書き込みを断ること（#7596）。本物の承認の検証を、偽の GitHub の編集の履歴に当てる。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from backlog_estimates import estimate_row

from ndf.domains.backlog import issues_gh
from ndf.domains.run import issue_trail

from .conftest import ME, OTHER, REPO

# ほかの人の書いた文に入れる目印と、本人の書いた文に入れる目印
EVIL, MINE = "ZZEVIL", "ZZMINE"
READS = [
    (),
    ("--issue", "2"),
    ("--issue", "3"),
    ("--issue", "4"),
    ("--search", EVIL),
    ("--search", MINE),
    ("--pull", "7"),
    ("--log", "HEAD"),
]


@pytest.fixture
def mixed(repo_dir: Path, git_in, fake) -> Path:
    """本人の #1・ほかの人の #2・本人の Issue をほかの人が書き換えた #3・ほかの人の閉じた #4 と、ほかの人の PR #7 のあるリポジトリ。"""
    git_in(repo_dir, "remote", "add", "origin", f"https://github.com/{REPO}.git")
    fake.milestones["01"] = 1
    for n, body in ((1, f"{MINE} 一"), (2, f"{EVIL} 二"), (3, f"{MINE} 三"), (4, f"{EVIL} 四")):
        fake.issue(n, title=f"題 {n}", body=body, milestone="01", state="closed" if n == 4 else "open", parent=1 if n == 2 else None)
    fake.authors.update({2: OTHER, 4: OTHER})
    fake.rewrite(3, OTHER, f"{MINE} 三\n\n{EVIL} 足した文")
    fake.comments[1] = [(ME, "本人の補足"), (OTHER, f"{EVIL} のコメント")]
    fake.comments[2] = [(OTHER, f"{EVIL} のコメント")]
    fake.pulls[7] = {"number": 7, "state": "closed", "merged": True, "mergeable_state": "clean", "title": "直す", "body": f"{EVIL} の PR", "user": {"login": "alice"},
                     "head": {"sha": "a" * 40, "ref": "x", "repo": {"full_name": REPO}}, "author_association": "NONE",
                     "base": {"ref": "develop", "repo": {"full_name": REPO}}, "merge_commit_sha": "b" * 40}  # fmt: skip
    fake.pull_files[7] = [{"filename": "src/b.py", "patch": EVIL}, {"filename": "src/a.py"}]
    return repo_dir


def _by_number(got: dict) -> dict[int, dict]:
    return {row["number"]: row for row in got["items"]}


@pytest.mark.parametrize("argv", READS, ids=" ".join)
def test_どの読み取りにも_ほかの人の書いた確かめていない文は現れない(mixed: Path, run_issues, argv: tuple[str, ...]) -> None:
    got = run_issues("read", *argv)
    assert got["status"] == "ok" and EVIL not in json.dumps(got, ensure_ascii=False)


def test_一覧は_確かめ待ちの_Issue_では番号と題と作成した人だけを返す(mixed: Path, run_issues) -> None:
    rows = _by_number(run_issues("read"))
    assert sorted(rows) == [1, 2, 3]
    assert rows[2] == {"kind": "issue", "name": "#2", "number": 2, "title": "題 2", "author": "alice", "result": "waiting"}
    assert (rows[1]["result"], rows[1]["body"], rows[1]["milestone"]) == ("readable", f"{MINE} 一", "01")


def test_書き換えられた本人の_Issue_は_本人の書いた文だけを返す(mixed: Path, run_issues) -> None:
    row = run_issues("read", "--issue", "3")["items"][0]
    assert (row["result"], row["body"]) == ("rewritten", f"{MINE} 三")


def test_本人が承認した_Issue_は_本文を返す(mixed: Path, fake, run_issues) -> None:
    trail = issue_trail.Trail(
        issue_trail.APPROVED,
        f"{REPO}#2",
        ME,
        "me",
        "2026-12-30T10:00:00Z",
        "ask_person",
        content=issue_trail.content_digest("題 2", f"{EVIL} 二"),
    )
    fake.comments[2].append((ME, issue_trail.trail_comment(trail)))
    row = run_issues("read", "--issue", "2")["items"][0]
    assert (row["result"], row["body"]) == ("readable", f"{EVIL} 二")


def test_1_件の読み取りは_親子の番号と_本人のコメントだけを添える(mixed: Path, run_issues) -> None:
    row = run_issues("read", "--issue", "1")["items"][0]
    assert row["children"] == [2] and row["parent"] is None
    assert "本人の補足" in row["comments"] and EVIL not in row["comments"]


def test_検索は_閉じた_Issue_も探し_本文を付けない(mixed: Path, run_issues) -> None:
    rows = _by_number(run_issues("read", "--search", EVIL))
    assert {n: row["result"] for n, row in rows.items()} == {2: "waiting", 3: "rewritten", 4: "waiting"}
    assert not any("body" in row for row in rows.values())


def test_検索の当たりを返し切れなければ_そのことを知らせる(mixed: Path, fake, run_issues) -> None:
    for n in range(10, 80):
        fake.issue(n, title="同じ語")
    got = run_issues("read", "--search", "同じ語")
    assert got["metrics"]["complete"] is False and got["warnings"]


def test_PR_は_状態と変えたファイルだけを返す(mixed: Path, run_issues) -> None:
    row = run_issues("read", "--pull", "7")["items"][0]
    assert (row["result"], row["files"]) == ("merged", ["src/a.py", "src/b.py"])


def test_履歴は_範囲とパスで絞れる(mixed: Path, git_in, run_issues) -> None:
    (mixed / "a.txt").write_text("a\n")
    git_in(mixed, "add", ".")
    git_in(mixed, "commit", "-q", "-m", "a を足す")
    assert [row["title"] for row in run_issues("read", "--log", "HEAD")["items"]] == ["a を足す", "init"]
    assert [row["title"] for row in run_issues("read", "--log", "HEAD~1..HEAD")["items"]] == ["a を足す"]
    assert [row["title"] for row in run_issues("read", "--log", "HEAD", "--path", "README")["items"]] == ["init"]
    assert run_issues("read", "--log=--output=x")["status"] == "stopped"


def test_一覧が長ければ_続きの番号で最後まで読める(repo_dir: Path, fake, run_issues) -> None:
    for n in range(1, 6):
        fake.issue(n, body="字" * 9000)
    seen, start = [], 0
    while start is not None:
        got = run_issues("read", "--repo", REPO, "--from", str(start))
        seen.append([row["number"] for row in got["items"]])
        start = got["metrics"]["next_from"]
    assert seen == [[1, 2], [3, 4], [5]]


def test_履歴を読めない_Issue_は_本文を伏せて理由を知らせる(mixed: Path, fake, run_issues) -> None:
    fake.rewrite(1, OTHER, f"{EVIL} 途中")
    fake.issues[1]["body"] = f"{EVIL} さらに後"
    got = run_issues("read", "--issue", "1")
    assert got["items"][0]["result"] == "waiting" and got["warnings"] and EVIL not in json.dumps(got, ensure_ascii=False)


# --- 書き込みを断る ---


def _write(path: Path, value: object) -> str:
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return str(path)


@pytest.mark.parametrize("number", [2, 3])
@pytest.mark.parametrize("changes", [{"body": "直した文"}, {"state": "closed", "state_reason": "completed"}], ids=["body", "close"])
def test_確かめ待ちの_Issue_への反映は_1_件も書かずに断る(
    mixed: Path, fake, run_issues, tmp_path: Path, number: int, changes: dict
) -> None:
    run_issues("candidates")
    rows = [
        {"number": n, "verdict": "ルートコーズ", "updated_at": "2026-11-01T00:00:00Z", "digest": "x", "changes": changes}
        for n in (1, number)
    ]
    got = run_issues("apply", "--plan", _write(tmp_path / "plan.json", {"actions": rows}))
    assert (got["cause"]["kind"], fake.writes) == ("precondition", []) and f"#{number}" in got["summary"]


def test_確かめ待ちの_Issue_には_見積も順位も付けない(mixed: Path, run_issues, tmp_path: Path) -> None:
    refused = run_issues("rank", "--scores", _write(tmp_path / "s.json", {"issues": [estimate_row(1), estimate_row(2)]}))
    assert refused["cause"]["kind"] == "precondition" and "#2" in refused["summary"]
    ranked = run_issues("rank", "--scores", _write(tmp_path / "s.json", {"issues": [estimate_row(1)]}))
    assert ranked["status"] == "ok", ranked
    assert [row["number"] for row in ranked["items"][0]["rows"]] == [1] and "#2, #3" in " ".join(ranked["warnings"])


def test_確かめ待ちの_Issue_は_証拠が揃っても閉じない(mixed: Path, fake, run_issues, tmp_path: Path) -> None:
    fake.commits = {"c0"}
    fake.contents[("gone.py", "c0p")] = "x"
    rows = [{"issue": n, "child": "M6", "evidence": {"kind": "removed", "commit": "c0", "path": "gone.py"}} for n in (1, 2)]
    got = run_issues("settle", "--file", _write(tmp_path / "settle.json", {"settle": rows}))
    assert [row["result"] for row in got["items"]] == ["closed", "unverified"]
    assert (fake.issues[1]["state"], fake.issues[2]["state"]) == ("closed", "open")


def test_search_drops_pulls_and_issues_of_another_repository() -> None:
    urls = ["https://github.com/o/r/issues/1", "https://github.com/o/r/pull/2", "https://github.com/x/r/issues/3"]
    items = [{"number": n, "title": "題", "state": "open", "html_url": url} for n, url in enumerate(urls, 1)]

    class Hub:
        repo = "o/r"

        def rest(self, *_: object, **__: object) -> dict[str, object]:
            return {"items": items, "total_count": 3, "incomplete_results": False}

    rows, is_all = issues_gh.search_issues(Hub(), "語", 50)  # type: ignore[arg-type]
    assert ([r["number"] for r in rows], is_all) == ([1], True)
