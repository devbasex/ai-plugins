"""NDF が作る Issue と PR に、本人か設定の担当者が付く（#7114）。GitHub の REST だけを偽物にする。"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from ndf.adapters import github_create, publish
from ndf.adapters.github import Viewer
from ndf.core import pull_setting
from ndf.domains.backlog import issues_gh
from ndf.domains.run.cross import work
from ndf.domains.run.issues import GitHubIssues
from ndf.domains.run.outside import Outside

SRC = Path(github_create.__file__).parents[1]
NUMBER = 9


class Hub:
    """作った要求と担当者を覚える GitHub。`assignable` の利用者だけを担当者にする。`opened` は、もう開いている PR。"""

    repo = "o/r"

    def __init__(self, login: str = "runner", assignable: tuple[str, ...] = ("runner", "octocat"), refuse: bool = False) -> None:
        self.login, self.assignable, self.refuse = login, assignable, refuse
        self.made: list[str] = []
        self.assignees: dict[int, list[str]] = {}
        self.opened: list[Any] = []

    def viewer(self) -> Viewer:
        return Viewer(self.login, 1)

    def visibilities(self, repos: Any) -> dict[str, str]:
        return {r: "PRIVATE" for r in repos}

    def pages(self, path: str, query: Any = None) -> list[Any]:
        return []

    def open_pulls_of_head(self, branch: str, enough: int) -> list[Any]:
        return self.opened

    def rest(self, method: str, path: str, body: Any = None) -> dict[str, Any]:
        if path.endswith("/assignees"):
            if self.refuse:
                raise RuntimeError("担当者は断られた")
            self.assignees[int(path.split("/")[-2])] = [v for v in body["assignees"] if v in self.assignable]
            return {"assignees": [{"login": v} for v in self.assignees[NUMBER]]}
        self.made.append(path.rsplit("/", 1)[1])
        return {"number": NUMBER, "html_url": f"https://example.invalid/{NUMBER}"}


def _outside(hub: Any) -> Outside:
    outside = Outside.__new__(Outside)
    outside._hub = lambda: hub  # type: ignore[method-assign]
    return outside


def _work_pr(hub: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> int:
    """相手役のリファクタリングが出す PR（設定の無いリポジトリ）。"""
    monkeypatch.setattr(work, "remote_hub", lambda _main: hub)
    monkeypatch.setattr(work.Git, "remote", lambda _self: "origin")
    monkeypatch.setattr(work.destination, "project_at", lambda _main, _at: {})
    return work.create_pr(tmp_path, "b", "main", "題", "本文")


def _setting(**keys: Any) -> pull_setting.Project:
    return lambda: {"workflow": {"pull_request": keys}}


MOUTHS: dict[str, Callable[[Any], Any]] = {
    "分割・課題発見・負債・確かめなど": lambda hub: GitHubIssues.of(hub).file("題", "本文", "2026-12-24T00:00:00Z"),
    "リリースの確認・NDF の不具合": lambda hub: GitHubIssues.of(hub).create("題", "本文", ["bug"]),
    "棚卸し": lambda hub: issues_gh.create_issue(hub, "題", "本文", ["bug"]),
    "公開の検査を通す起票": lambda hub: publish.Publisher(hub, frozenset()).create_issue("題", "本文"),
}


@pytest.mark.parametrize("mouth", MOUTHS.values(), ids=MOUTHS.keys())
def test_作った_Issue_に本人が担当者に付く(mouth: Callable[[Any], Any]) -> None:
    hub = Hub()
    mouth(hub)
    assert hub.made == ["issues"] and hub.assignees == {NUMBER: ["runner"]}


@pytest.mark.parametrize(
    ("project", "verify", "want"),
    [
        (lambda: {}, False, ["runner"]),
        (_setting(labels=["auto"]), False, ["runner"]),
        (_setting(assignees=["octocat"]), False, ["octocat"]),
        (_setting(assignees=["@me", "octocat"]), False, ["runner", "octocat"]),
        (_setting(assignees=[]), False, None),
        (_setting(assignees=["octocat"]), True, ["runner"]),
        (_setting(assignees=["octocat"], verify_branches=True), True, ["octocat"]),
    ],
    ids=["設定が無い", "担当者の設定が無い", "ほかの人", "本人とほかの人", "だれも付けない", "検証に当てない", "検証にも当てる"],
)
def test_作った_PR_の担当者は設定に従い_無ければ本人(project: pull_setting.Project, verify: bool, want: Any) -> None:
    hub = Hub()
    assert _outside(hub).create_pr("b", "main", "題", "本文", pull_setting.assignees(project, verify)) == NUMBER
    assert hub.made == ["pulls"] and hub.assignees.get(NUMBER) == want


def test_リファクタリングの_PR_に本人が担当者に付く(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    hub = Hub()
    assert _work_pr(hub, monkeypatch, tmp_path) == NUMBER
    assert hub.assignees == {NUMBER: ["runner"]}


def test_開いている_PR_を使うときは担当者を変えない() -> None:
    hub = Hub()
    hub.opened = [type("Pull", (), {"number": 70})]
    assert _outside(hub).create_pr("b", "main", "題", "本文", pull_setting.assignees(_setting(assignees=["octocat"]))) == 70
    assert hub.made == [] and hub.assignees == {}


@pytest.mark.parametrize(
    ("hub", "said"),
    [(Hub(refuse=True), "担当者は断られた"), (Hub(assignable=()), "runner"), (Hub(login=""), "名前を GitHub から読めない")],
    ids=["要求が断られる", "黙って無視される", "本人の名前を読めない"],
)
def test_担当者を付けられなくても_Issue_と_PR_は作られ_知らされる(hub: Hub, said: str, capsys: pytest.CaptureFixture[str]) -> None:
    assert issues_gh.create_issue(hub, "題", "本文", []) == NUMBER  # type: ignore[arg-type]
    issue_err = capsys.readouterr().err
    assert _outside(hub).create_pr("b", "main", "題", "本文", pull_setting.assignees(lambda: {})) == NUMBER
    assert hub.made == ["issues", "pulls"]
    assert all(said in err and f"o/r#{NUMBER}" in err for err in (issue_err, capsys.readouterr().err))


def test_担当者の設定が壊れていれば_知らせて本人を付ける(capsys: pytest.CaptureFixture[str]) -> None:
    hub = Hub()
    _outside(hub).create_pr("b", "main", "題", "本文", pull_setting.assignees(_setting(assignees="octocat")))
    assert hub.assignees == {NUMBER: ["runner"]} and "/assignees" in capsys.readouterr().err


# Issue・PR・チケットを直に作る書き方
_DIRECT = re.compile(
    r"""["']POST["'],\s*f?["'][^"']*/(?:issues|pulls)["']"""  # REST
    r"""|\bcreate(?:Issue|PullRequest)\b"""  # GraphQL
    r"""|["'](?:issue|pr)["'],\s*["']create["']"""  # gh
    r"""|\bwrite\.create\("""  # Redmine
)
# 直に作ってよいファイルと、そこで担当者を付ける関数
_DOORS = {
    "adapters/github_create.py": "_put_assignees(",
    "domains/backlog/issues_redmine.py": "write.assign_self(",
    "domains/tickets/cli.py": "write.assign_self(",
}


@pytest.mark.parametrize(
    "line",
    [
        'hub.rest("POST", f"/repos/{hub.repo}/issues", {})',
        'hub.rest(\n    "POST",\n    f"/repos/{repo}/pulls", {})',
        "mutation { createPullRequest(input: $i) }",
        'gh(["issue", "create"])',
        "write.create(ctx, fields, origin)",
    ],
)
def test_直に作る書き方を見つける(line: str) -> None:
    assert _DIRECT.search(line)


def test_担当者を付ける口のほかに_Issue_と_PR_を作る処理が無い() -> None:
    """作る口を足すときは、`github_create` か `issues_redmine.create_issue` を呼ぶ（担当者の付け忘れを防ぐ）。"""
    # Redmine へ起票を送る関数（`Client.create`）を呼ぶのは `tickets/write.py` だけである（そのモジュールの決まり）
    found = {str(p.relative_to(SRC)) for p in SRC.rglob("*.py") if _DIRECT.search(p.read_text(encoding="utf-8"))}
    assert found == set(_DOORS)
    for name, assigning in _DOORS.items():
        assert assigning in (SRC / name).read_text(encoding="utf-8"), f"{name} が担当者を付けていない"
