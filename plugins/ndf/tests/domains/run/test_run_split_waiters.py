"""Issue を分けたとき、元の Issue を待つ Issue に残りの Issue を待つ条件を足し、残りを同じ親の子にする（#7095）。

Issue の操作は本物の `GitHubIssues` を通し、GitHub だけをメモリの上の偽物にする。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

import pytest

from ndf.adapters import github
from ndf.adapters.github_limits import GitHubError
from ndf.core import issue_body
from ndf.domains.run import issues, start_conditions

from .test_run import Fake, drive
from .test_run_split import _answer, _code, _limits_without_wait

# 分ける Issue（7）と、起票される残りの番号
FIRST, LAST = 100, 101
# マイルストーンの番号 → 題
MILESTONES = {3: "09 次に出す分", 4: "10 その次に出す分"}


class GitHub:
    """メモリの上の GitHub。`rows` は（リポジトリ・番号）→ Issue で、`of_repo` の写しと共有する。`closed_to` のリポジトリには書けない。"""

    def __init__(self, repo: str = "o/r", rows: Optional[dict] = None, closed_to: Optional[set[str]] = None) -> None:
        self.repo, self.rows = repo, {} if rows is None else rows
        self.closed_to: set[str] = set() if closed_to is None else closed_to
        self.falls: dict[str, GitHubError] = {}  # 書き込みのパスの末尾 → 1 回だけ返す失敗

    def of_repo(self, repo: str) -> GitHub:
        return GitHub(repo, self.rows, self.closed_to)

    def add(self, number: int, body: str = "", repo: str = "o/r", **more: Any) -> dict[str, Any]:
        url = f"https://github.com/{repo}/issues/{number}"
        row = {"id": len(self.rows) + 9000, "number": number, "title": f"題 {number}", "body": body, "html_url": url, "state": "open", "user": {"id": 1},
               "labels": [], "blocked_by": [], "parent": None, "milestone": None, **more}  # fmt: skip
        self.rows[repo, number] = row
        return row

    def issue_body(self, number: int) -> Any:
        return type("Authored", (), {"body": self.rows[self.repo, number]["body"]})

    def nodes(self, numbers: Any, node: str, fields: str) -> dict[int, dict[str, Any]]:
        """GraphQL の Issue。ラベルは名前だけで持つので、GraphQL の形にして返す。"""
        rows = {n: self.rows[self.repo, n] for n in numbers}
        return {
            n: {"state": "OPEN", "stateReason": None, "body": r["body"], "labels": {"nodes": [{"name": x} for x in r["labels"]]}, "milestone": r["milestone"]}
            for n, r in rows.items()
        }  # fmt: skip

    def repository(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        """マイルストーンの一覧（`MILESTONES`）。"""
        rows = [{"number": number, "title": title} for number, title in MILESTONES.items()]
        return {"milestones": {"nodes": rows, "pageInfo": {"hasNextPage": False}}}

    def viewer(self) -> github.Viewer:
        return github.Viewer("runner", 1)

    def pages(self, path: str, query: Optional[dict] = None) -> list[dict[str, Any]]:
        repo, number, tail = self._parsed(path)
        if number is None:
            return [r for (owner, _), r in self.rows.items() if owner == repo]
        me = self.rows[repo, number]
        if tail == "dependencies/blocking":
            return [r for r in self.rows.values() if me["id"] in r["blocked_by"]]
        assert tail == "timeline"
        # GitHub は、同じリポジトリの `#番号` と、どこからでもの `owner/repo#番号` と URL を相互参照として残す
        naming = [
            r
            for (owner, _), r in self.rows.items()
            if r is not me and re.search(rf"{repo}(?:#|/issues/){number}\b" + (rf"|(?<!\w)#{number}\b" if owner == repo else ""), r["body"])
        ]
        return [{"event": "labeled"}, *({"event": "cross-referenced", "source": {"type": "issue", "issue": r}} for r in naming)]

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        repo, number, tail = self._parsed(path)
        if method != "GET":
            if repo in self.closed_to:
                raise GitHubError("Resource not accessible by integration", 403)
            if (fall := self.falls.pop(tail, None)) is not None:
                raise fall
        if number is None:
            return self.add(FIRST + sum(r["number"] >= FIRST for (o, _), r in self.rows.items() if o == repo), payload["body"], title=payload["title"], labels=payload.get("labels", []))  # fmt: skip
        row = self.rows[repo, number]
        if tail == "parent":
            if row["parent"] is None:
                raise GitHubError("Not Found", 404)
            return self.rows[row["parent"]]
        if tail == "labels":
            row["labels"] += payload["labels"]
        elif tail == "dependencies/blocked_by":
            if payload["issue_id"] in row["blocked_by"]:
                raise GitHubError("Target issue has already been taken", 422)
            row["blocked_by"].append(payload["issue_id"])
        elif tail == "sub_issues":
            next(r for r in self.rows.values() if r["id"] == payload["sub_issue_id"])["parent"] = (repo, number)
        elif method == "PATCH":
            row.update(payload)
            if "milestone" in payload:
                row["milestone"] = {"title": MILESTONES[payload["milestone"]]}
        return row

    @staticmethod
    def _parsed(path: str) -> tuple[str, Optional[int], str]:
        found = re.fullmatch(r"/repos/([^/]+/[^/]+)/issues(?:/(\d+)(?:/(.+))?)?", path)
        assert found is not None, path
        return found[1], None if found[2] is None else int(found[2]), found[3] or ""

    def afters(self, number: int, repo: str = "o/r") -> list[str]:
        """Issue の `## 着手の条件` の行の文。"""
        return [c["text"] for c in start_conditions.read_conditions(self.rows[repo, number]["body"])]


class Splits(Fake):
    """元の Issue 7 を残り 2 件（1 列）に分ける。Issue の読み書きは偽の GitHub `hub` へ届く。"""

    def __init__(self, main: Path) -> None:
        super().__init__(main)
        self.split_answer = _answer(_code(26), rest=2)
        self.hub = GitHub()
        self.hub.add(7, "元の Issue")

    def tracker(self) -> Any:
        return issues.GitHubIssues.of(self.hub)  # type: ignore[arg-type]


@pytest.fixture
def outside(repo: Path) -> Splits:
    return Splits(repo)


def _split(repo: Path, outside: Splits) -> None:
    data = drive(repo, outside)
    assert data["status"] == "done", data["reason"]
    assert len(data["split"]["parts"]) == 2


def _waiting(*lines: str) -> str:
    return "本文\n\n## 着手の条件\n\n" + "\n".join(lines) + "\n\n## 背景\n\n残す文\n"


def test_本文で待つ開いた_Issue_に_ほかの行を残したまま_残りの最後を待つ行とラベルを足す(repo: Path, outside: Splits) -> None:
    hub = outside.hub
    hub.add(20, _waiting("- [x] human: 済んだ作業", "- after: #7"))
    hub.add(21, _waiting("- after: https://github.com/o/r/issues/7", "- after: o/r#7"))
    hub.add(22, "#7 の話をしているだけ")
    hub.add(23, _waiting("- after: #7"), state="closed")
    _split(repo, outside)
    assert hub.afters(20) == ["human: 済んだ作業", "after: #7", f"after: #{LAST}"]
    assert "- [x] human: 済んだ作業" in hub.rows["o/r", 20]["body"] and "## 背景\n\n残す文" in hub.rows["o/r", 20]["body"]
    assert hub.rows["o/r", 20]["labels"] == [start_conditions.LABEL]
    assert hub.afters(22) == [] and hub.afters(23) == ["after: #7"]


def test_blocked_by_で待つ開いた_Issue_に_残りの最後を_blocked_by_で足す(repo: Path, outside: Splits) -> None:
    hub = outside.hub
    origin = hub.rows["o/r", 7]["id"]
    hub.add(20, blocked_by=[origin])
    hub.add(21, blocked_by=[origin], state="closed")
    _split(repo, outside)
    assert hub.rows["o/r", 20]["blocked_by"] == [origin, hub.rows["o/r", LAST]["id"]]
    assert hub.rows["o/r", 21]["blocked_by"] == [origin]


def test_残りの_Issue_自身には足さず_待ちが輪にならない(repo: Path, outside: Splits) -> None:
    _split(repo, outside)
    assert outside.hub.afters(FIRST) == ["after: #7"]  # 元の Issue を待つ 2 件目
    assert outside.hub.afters(LAST) == [f"after: #{FIRST}"]


def test_並べて流せる残りがあれば_ほかの残りが待たない_Issue_をどれも待たせる(repo: Path, outside: Splits) -> None:
    for part in outside.split_answer["rest"]:
        part["needs"] = []
    outside.hub.add(20, _waiting("- after: #7"))
    _split(repo, outside)
    assert outside.hub.afters(20) == ["after: #7", f"after: #{FIRST}", f"after: #{LAST}"]


def test_別のリポジトリで待つ_Issue_には_リポジトリの名前を付けて足す(repo: Path, outside: Splits) -> None:
    hub = outside.hub
    origin = hub.rows["o/r", 7]["id"]
    hub.add(20, _waiting("- after: o/r#7"), repo="o/other", blocked_by=[origin])
    _split(repo, outside)
    assert hub.afters(20, "o/other") == ["after: o/r#7", f"after: o/r#{LAST}"]
    assert hub.rows["o/other", 20]["blocked_by"] == [origin, hub.rows["o/r", LAST]["id"]]
    assert "## 進行" not in hub.rows["o/r", 7]["body"]


def test_別のリポジトリの_Issue_に書けなければ_元の_Issue_の進行に番号を残して続ける(repo: Path, outside: Splits) -> None:
    hub = outside.hub
    hub.closed_to.add("o/other")
    hub.add(20, _waiting("- after: o/r#7"), repo="o/other")
    hub.add(21, _waiting("- after: #7"))
    _split(repo, outside)
    progress = start_conditions.section_text(hub.rows["o/r", 7]["body"], "## 進行")
    assert progress is not None and "o/other#20" in progress and f"#{LAST}" in progress
    assert issue_body.human_progress(progress) == []  # 人の作業の結果と読まれない（#7102）
    assert hub.afters(20, "o/other") == ["after: o/r#7"]
    assert hub.afters(21) == ["after: #7", f"after: #{LAST}"]


@pytest.mark.parametrize("fallen", ["dependencies/blocked_by", "sub_issues"])
def test_途中で落ちて続きから分けても_同じ条件を二重に足さない(
    repo: Path, outside: Splits, monkeypatch: pytest.MonkeyPatch, fallen: str
) -> None:
    """本文に足した後の書き込みが落ち、リトライが分割の続きをもう一度行う。"""
    _limits_without_wait(monkeypatch, 4)
    hub = outside.hub
    origin = hub.rows["o/r", 7]["id"]
    hub.add(3)
    hub.rows["o/r", 7]["parent"] = ("o/r", 3)
    hub.add(20, _waiting("- after: #7"), blocked_by=[origin])
    hub.falls[fallen] = GitHubError("Bad Gateway", 502)
    _split(repo, outside)
    assert hub.falls == {}  # 1 回は落ちた
    assert hub.rows["o/r", 20]["body"].count(f"after: #{LAST}") == 1
    assert hub.rows["o/r", 20]["labels"] == [start_conditions.LABEL]
    assert hub.rows["o/r", 20]["blocked_by"] == [origin, hub.rows["o/r", LAST]["id"]]
    assert "## 進行" not in hub.rows["o/r", 7]["body"]  # やり直せば通る失敗は、書けない Issue として残さない


@pytest.mark.parametrize("owner", ["o/r", "o/other"])
def test_元の_Issue_に親があれば_残りも同じ親の子にする(repo: Path, outside: Splits, owner: str) -> None:
    hub = outside.hub
    hub.add(3, repo=owner)
    hub.rows["o/r", 7]["parent"] = (owner, 3)
    _split(repo, outside)
    assert [hub.rows["o/r", n]["parent"] for n in (FIRST, LAST)] == [(owner, 3)] * 2


def test_親が無ければ_残りにも親を付けない(repo: Path, outside: Splits) -> None:
    _split(repo, outside)
    assert [outside.hub.rows["o/r", n]["parent"] for n in (FIRST, LAST)] == [None] * 2
