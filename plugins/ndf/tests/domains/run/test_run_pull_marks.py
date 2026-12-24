"""`ndf run` が出した PR に、設定 `workflow.pull_request` のラベルと、設定か本人の担当者が付く（#7045・#7114）。GitHub の REST だけを偽物にする。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.adapters import github_create
from ndf.adapters.github import Viewer
from ndf.adapters.github_create import Assignees
from ndf.domains.run import flow, pull_marks, quickfix
from ndf.domains.run.outside import Answer

from .conftest import git
from .test_run import Fake, drive
from .test_run_quickfix import STORY, _fix_branch
from .test_run_verify import VerifyFake, _with_verify

SETTING = {"assignees": ["@me", "octocat"], "labels": ["auto"], "labels_by_kind": {"fix": ["bug"], "docs": ["documentation"]}}


class Hub:
    """担当者とラベルを受け取る GitHub。`refuses` のパスの末尾は失敗し、`assignable` の利用者だけを担当者にする。"""

    repo = "o/r"

    def __init__(self, refuses: tuple[str, ...] = (), assignable: tuple[str, ...] = ("runner", "octocat")) -> None:
        self.refuses, self.assignable = refuses, assignable
        self.got: dict[tuple[int, str], list[str]] = {}

    def viewer(self) -> Viewer:
        return Viewer("runner", 1)

    def rest(self, method: str, path: str, body: dict[str, Any]) -> dict[str, Any]:
        if path.endswith("/pulls"):
            return {"number": 70 if body["base"] == "main" else 80}
        number, what = path.split("/")[-2:]
        if what in self.refuses:
            raise RuntimeError(f"{what} は断られた")
        values = [v for v in body[what] if what == "labels" or v in self.assignable]
        self.got[(int(number), what)] = values
        return {"assignees": [{"login": v} for v in values]}


def _set(main: Path, setting: Any) -> None:
    path = main / ".ndf/project.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "workflow": {"pull_request": setting}}))
    git(main, "commit", "-qam", "PR の設定")
    git(main, "push", "-q", "origin", "HEAD:refs/heads/main")


class Marked(Fake):
    def __init__(self, main: Path, hub: Hub, kind: Optional[str] = "fix"):
        super().__init__(main)
        self.hub, self.kind = hub, kind

    def pull_reader(self) -> Any:
        return self.hub

    def create_pr(self, branch: str, base: str, title: str, body: str, assignees: Assignees) -> int:
        super().create_pr(branch, base, title, body, assignees)
        return int(github_create.create_pull(self.hub, branch, base, title, body, assignees)["number"])  # type: ignore[arg-type]

    def ask(self, *args: Any, **kwargs: Any) -> Answer:
        return super().ask(*args, **kwargs)._replace(change_kind=self.kind)


def test_出した_PR_に_PR_を出した人と固定のラベルと変更の種類のラベルが付く(repo: Path) -> None:
    _set(repo, SETTING)
    hub = Hub()
    assert drive(repo, Marked(repo, hub))["status"] == "done"
    assert hub.got == {(70, "assignees"): ["runner", "octocat"], (70, "labels"): ["auto", "bug"]}


@pytest.mark.parametrize("refused,left", [("assignees", "labels"), ("labels", "assignees")])
def test_片方を付けられなくても_理由を出してもう片方を付け_最後まで進む(
    repo: Path, capsys: pytest.CaptureFixture[str], refused: str, left: str
) -> None:
    _set(repo, SETTING)
    hub = Hub(refuses=(refused,))
    data = drive(repo, Marked(repo, hub))
    assert (data["status"], data["pr"]) == ("done", 70)
    assert list(hub.got) == [(70, left)]
    assert f"{refused} は断られた" in capsys.readouterr().err


def test_GitHub_が黙って無視した担当者と_設定の書き誤りと_分からない種類を知らせて進む(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _set(repo, {**SETTING, "assignees": ["octocat", "stranger"]})
    hub = Hub()
    assert drive(repo, Marked(repo, hub, kind=None))["status"] == "done"
    said = capsys.readouterr().err
    assert "stranger" in said and "変更の種類が分からない" in said
    assert hub.got[(70, "labels")] == ["auto"]
    wrong = Hub()
    lines: list[str] = []
    pull_marks.put_on(lambda: wrong, 1, lambda: {"workflow": {"pull_request": {"labels": "bug"}}}, None, lines.append)  # type: ignore[arg-type, return-value]
    assert not wrong.got and "labels" in lines[0]


def test_設定が無ければ本人だけが担当者に付く(repo: Path) -> None:
    hub = Hub()
    assert drive(repo, Marked(repo, hub))["status"] == "done"
    assert hub.got == {(70, "assignees"): ["runner"]}


@pytest.mark.parametrize("verify", [None, False, True])
def test_検証ブランチ宛ての_PR_に付けるかは_verify_branches_で決める(repo: Path, tmp_path: Path, verify: Optional[bool]) -> None:
    from ndf.domains.run import steps

    origin = tmp_path / "origin.git"
    _with_verify(repo, origin)
    _set(repo, {"labels": ["auto"], **({} if verify is None else {"verify_branches": verify})})
    git(repo, "push", "-q", "-f", "origin", "HEAD:refs/heads/qa/epsilon")
    hub, outside = Hub(), VerifyFake(repo, origin)
    outside.pull_reader = lambda: hub  # type: ignore[method-assign, assignment, return-value]
    made = outside.create_pr

    def create_pr(branch: str, base: str, title: str, body: str, assignees: Assignees) -> int:
        made(branch, base, title, body, assignees)
        return int(github_create.create_pull(hub, branch, base, title, body, assignees)["number"])  # type: ignore[arg-type]

    outside.create_pr = create_pr  # type: ignore[method-assign]
    (repo / ".ndf/run").mkdir(exist_ok=True)
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    flow.drive(job, flow.load("light"), steps.ACTIONS)
    assert job.data["status"] == "done", job.data.get("reason")
    assert sorted(k for k in hub.got if k[1] == "labels") == [(70, "labels"), *([(80, "labels")] if verify else [])]
    assert (hub.got[(70, "assignees")], hub.got[(80, "assignees")]) == (["runner"], ["runner"])


def test_即時修正の_PR_には不具合の修正のラベルが付く(repo: Path) -> None:
    _set(repo, SETTING)
    _fix_branch(repo, "a.txt", "tests/test_a.txt")
    hub = Hub()
    outside = Marked(repo, hub)
    outside.create_pr = lambda *given: int(github_create.create_pull(hub, *given)["number"])  # type: ignore[method-assign, assignment, arg-type]
    quickfix.open_pull(repo, outside.pulls_as_issues(), "fix/css", STORY, None)
    assert hub.got == {(70, "assignees"): ["runner", "octocat"], (70, "labels"): ["auto", "bug"]}
