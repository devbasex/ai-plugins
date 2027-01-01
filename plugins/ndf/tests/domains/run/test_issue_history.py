"""管理先（GitHub・Redmine）の応答から、題と本文のバージョンの列と、編集した人の付いたコメントを読む（#7580）。"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Optional

import fake_redmine
import pytest
from ndf.adapters import github, redmine
from ndf.adapters.redmine import RedmineError
from ndf.contracts import limits
from ndf.domains.queue import world
from ndf.domains.run import outside
from ndf.domains.run.issue_history import Version
from ndf.domains.run.issues import GitHubIssues
from ndf.domains.run.issues_redmine import RedmineIssues
from ndf.domains.tickets import context_of, read, ticket_io

ME, OTHER = 1001, 1009
MADE, LATER, LAST = "2026-12-30T10:00:00Z", "2026-12-30T10:05:00Z", "2026-12-30T10:09:00Z"


def who(user: Optional[int]) -> Optional[dict[str, Any]]:
    return None if user is None else {"login": f"u{user}", "databaseId": user}


def page(*nodes: dict[str, Any], after: Optional[str] = None) -> dict[str, Any]:
    return {"pageInfo": {"hasNextPage": after is not None, "endCursor": after}, "nodes": list(nodes)}


def edit(user: Optional[int], at: str, text: Optional[str], deleted: Optional[str] = None) -> dict[str, Any]:
    return {"editedAt": at, "deletedAt": deleted, "editor": who(user), "diff": text}


class Hub:
    """GraphQL の `issue` を順に返す GitHub。`row` は REST の今の Issue。"""

    repo = "o/r"
    gate = None  # 記録の保存先を持たないので、結果をファイルに残さない

    def __init__(self, answers: Sequence[Any], row: Optional[dict[str, Any]] = None) -> None:
        self.left, self.row = list(answers), row

    def rest(self, method: str, path: str) -> Any:
        assert (method, path) == ("GET", "/repos/o/r/issues/7")
        return self.row

    def repository(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        return {"issue": self.left.pop(0)}

    def too_many_pages(self, what: str, pages: int, name: str) -> Exception:
        return github.GitHubError(what)


def issues_on_github(*answers: Any) -> GitHubIssues:
    return GitHubIssues(lambda: Hub(answers), "o/r")  # type: ignore[arg-type,return-value]


def on_github(body: str, edits: dict[str, Any], renames: tuple[dict[str, Any], ...] = (), edited: Optional[str] = None) -> dict[str, Any]:
    title = renames[-1]["currentTitle"] if renames else "題"
    return {
        "createdAt": MADE,
        "updatedAt": edited or MADE,
        "title": title,
        "body": body,
        "lastEditedAt": edited,
        "author": who(ME),
        "titles": page(*renames),
        "edits": edits,
    }


def test_GitHub_の編集の履歴を_続きのページまで読み_古い順のバージョンにする() -> None:
    first = on_github("三", page(edit(None, LAST, "三"), after="c1"), edited=LAST)
    found = issues_on_github(first, {"page": page(edit(OTHER, LATER, "二\r\n"), edit(ME, MADE, "一"))}).authorship(7, texts=True)
    assert [(v.by, v.at, v.text) for v in found.bodies] == [(ME, MADE, "一"), (OTHER, LATER, "二\n"), (None, LAST, "三")]
    assert found.settled and found.creator == ME


def test_GitHub_の題の変更は_変える前の題を作成したときのバージョンにする() -> None:
    renamed = {"createdAt": LATER, "actor": who(OTHER), "previousTitle": "元の題", "currentTitle": "新しい題"}
    found = issues_on_github(on_github("一", page(), (renamed,))).authorship(7, texts=True)
    assert found.titles == (Version(ME, "u1001", MADE, "元の題"), Version(OTHER, "u1009", LATER, "新しい題"))
    assert found.bodies == (Version(ME, "u1001", MADE, "一"),)


def test_GitHub_の消されたバージョンと_作成したときのバージョンの無い履歴は_中身の無いバージョンになる() -> None:
    edits = page(edit(ME, LAST, "三"), edit(OTHER, LATER, "二", deleted=LAST))
    found = issues_on_github(on_github("三", edits, edited=LAST)).authorship(7, texts=True)
    assert [(v.by, v.text) for v in found.bodies] == [(ME, None), (OTHER, None), (ME, "三")]


@pytest.mark.parametrize(("body", "edited", "settled"), [("二", LATER, True), ("三", LAST, False)])
def test_GitHub_の最新のバージョンが今の本文と違えば_落ち着いていないとする(body: str, edited: str, settled: bool) -> None:
    edits = page(edit(ME, LATER, "二"), edit(ME, MADE, "一"))
    assert issues_on_github(on_github(body, edits, edited=edited)).authorship(7, texts=True).settled is settled
    light = page(*({k: v for k, v in e.items() if k != "diff"} for e in edits["nodes"]))
    assert issues_on_github(on_github(body, light, edited=edited)).authorship(7, texts=False).settled is settled


def test_GitHub_で_Issue_を読めないか_ページの上限を超えたら失敗にする(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(github.GitHubError):
        issues_on_github(None).authorship(7, texts=True)
    monkeypatch.setattr(limits, "value", lambda name, kind: 1)
    with pytest.raises(github.GitHubError):
        issues_on_github(on_github("一", page(edit(ME, LATER, "一"), after="c1"))).authorship(7, texts=True)


def test_変わっていない_Issue_の履歴は_口を作り直しても_GraphQL_で読み直さない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub = Hub([on_github("一", page())], {"updated_at": MADE, "title": "題", "body": "一"})
    monkeypatch.setattr(outside.Outside, "_hub", lambda self: hub)
    monkeypatch.setattr(world.World, "_hub", lambda self, main: hub)
    run, plan = outside.Outside(tmp_path, "o/r", "Read"), world.World(1)
    assert len({run.tracker().authorship(7, texts=False) for _ in range(5)}) == 1 and hub.left == []
    hub.left = [on_github("一", page())]
    assert len({plan._issues(str(tmp_path)).authorship(7, texts=False) for _ in range(5)}) == 1 and hub.left == []


@pytest.mark.parametrize("now", [{"updated_at": LATER}, {"title": "別の題"}, {"body": "二"}, {"body": None}])
def test_更新の時刻か題か本文が違えば_履歴を読み直す(now: dict[str, Any]) -> None:
    rewritten = on_github("二", page(edit(OTHER, LATER, None), edit(ME, MADE, None)), edited=LATER)
    hub = Hub([on_github("一", page()), rewritten], {"updated_at": MADE, "title": "題", "body": "一", **now})
    issues = GitHubIssues(lambda: hub, "o/r")  # type: ignore[arg-type,return-value]
    issues.authorship(7, texts=False)
    assert issues.authorship(7, texts=False).bodies[-1].by == OTHER


def test_書き換えの途中を読んだ履歴は覚えない() -> None:
    torn = on_github("三", page(edit(ME, LATER, "二"), edit(ME, MADE, "一")), edited=LAST)
    hub = Hub([torn, on_github("一", page())], {"updated_at": LAST, "title": "題", "body": "三"})
    issues = GitHubIssues(lambda: hub, "o/r")  # type: ignore[arg-type,return-value]
    assert [issues.authorship(7, texts=True).settled for _ in range(2)] == [False, True]


def written(number: int, edited: Optional[str], editors: tuple[Optional[int], ...] = (), oldest: tuple[dict[str, Any], ...] = ()) -> dict:
    """コメントの節点。`editors` は新しい順で、最後が書いたときのバージョン。"""
    return {
        "databaseId": number,
        "createdAt": MADE,
        "lastEditedAt": edited,
        "body": "今の文",
        "author": who(ME),
        "edits": {"total": len(editors), "nodes": [{"editor": who(e)} for e in editors]},
        "oldest": {"nodes": list(oldest)},
    }


def test_GitHub_のコメントは_編集した人の全員と_書いたときの文を持つ() -> None:
    old = {"deletedAt": None, "diff": "書いたときの文"}
    rows = [written(1, None), written(2, LATER, (ME, OTHER, ME), (old,)), written(3, LATER, (), ())]
    found = issues_on_github({"comments": page(*rows)}).written_comments(7)
    assert [(c.id, c.by, c.editors, c.first) for c in found] == [
        (1, ME, (), "今の文"),
        (2, ME, (ME, OTHER), "書いたときの文"),
        (3, ME, (None,), None),
    ]


@pytest.fixture
def desk(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[RedmineIssues, fake_redmine.FakeRedmine]:
    statuses = {"done": 5, "rejected": 6, "reopen": 2}
    settings = {
        "primary": "redmine",
        "redmine": {"url": "https://redmine.example.test", "project": "sample", "statuses": statuses, "branch_prefix": "feature/"},
    }
    (repo / ".ndf/project.json").write_text(json.dumps({"issues": settings}))
    fake = fake_redmine.FakeRedmine()
    monkeypatch.setattr(redmine, "available", lambda: True)
    read.reset_cache()
    ctx = context_of(repo, env={"HOME": str(tmp_path / "home")}, state=tmp_path / "state", runner=fake)
    return RedmineIssues(ctx, ticket_io(repo), repo, issues_on_github()), fake


def test_Redmine_の題と説明の変更の履歴を_古い順のバージョンにする(desk: tuple[RedmineIssues, fake_redmine.FakeRedmine]) -> None:
    issues, fake = desk
    fake.add(7, subject="題", description="一", author=ME)
    fake.human_edit(7, "二", user=OTHER)
    found = issues.authorship(7, texts=False)
    assert [(v.by, v.text) for v in found.bodies] == [(ME, "一"), (OTHER, "二")] and [v.text for v in found.titles] == ["題"]
    assert found.settled
    fake.issues[7]["description"] = "履歴に無い文"
    assert not issues.authorship(7, texts=True).settled


def test_Redmine_の注記は_編集を見分け_編集の日時を返さないバージョンでは失敗にする(
    desk: tuple[RedmineIssues, fake_redmine.FakeRedmine],
) -> None:
    issues, fake = desk
    note = {"user": {"id": ME, "name": "本人"}, "created_on": MADE, "details": []}
    kept = {**note, "id": 1, "notes": "そのまま", "updated_on": MADE}
    changed = {**note, "id": 2, "notes": "直した", "updated_on": LATER, "updated_by": {"id": OTHER, "name": "ほか"}}
    fake.add(7, journals=[kept, changed])
    assert [(c.id, c.by, c.editors, c.first) for c in issues.written_comments(7)] == [(1, ME, (), "そのまま"), (2, ME, (OTHER,), None)]
    fake.issues[7]["journals"] = [{**note, "id": 1, "notes": "古いバージョンの注記"}]
    with pytest.raises(RedmineError):
        issues.written_comments(7)
