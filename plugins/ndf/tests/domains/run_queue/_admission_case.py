"""計画に入れる前の Issue の検証（#7597）のテストが使う、履歴を持つ偽の管理先と、本物の検証の口を持つ計画の偽物。"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf.core import places
from ndf.domains.ask import cli, files, reflect, store
from ndf.domains.queue import admission_world, approval_world, authors, instructions, judge_materials, observe, settle, shape, starts
from ndf.domains.queue.scope import ALL, AUTHORS
from ndf.domains.run import ai, issue_admission, issue_gate, issue_members, issue_trail, stops
from ndf.domains.run.issue_check import Checked, Conclusion, Finding, Subject
from ndf.domains.run.issue_history import Authorship, Comment, Version
from ndf.domains.run.issue_members import Members
from ndf.domains.run.spend import Spend

from .test_queue_plan import Fake, answer

ME, MATE, GUEST, BOT = 1001, 1002, 1009, 1010
NAMES = {ME: "octo-owner", MATE: "octo-member", GUEST: "octo-guest", BOT: "sample[bot]"}
BODY = "絞り込みを足す"
MARK = "目印の語"
OPEN = judge_materials.repo_rules({}, "main")


class Issues:
    """管理先の代わり。Issue ごとに、本文を書いた人と本文の並び（はじめが作成した人）・担当者・証跡のコメントを持つ。"""

    repo = "example/app"

    def __init__(self) -> None:
        self.bodies: dict[int, list[tuple[int, str]]] = {}
        self.assigned: set[int] = set()
        self.labels: dict[int, list[str]] = {}
        self.comments: dict[int, list[Comment]] = {}
        self.closed: set[int] = set()
        self.close_error: Optional[Exception] = None
        self.read_error: Optional[Exception] = None

    def put(self, number: int, by: int, body: str = BODY, is_mine: bool = False) -> None:
        self.bodies[number], self.comments[number] = [(by, body)], []
        if is_mine:
            self.assigned.add(number)

    def rewrite(self, number: int, by: int, body: str) -> None:
        self.bodies[number].append((by, body))

    def _row(self, number: int) -> dict[str, Any]:
        by, _body = self.bodies[number][0]
        return {
            "number": number,
            "title": f"題 {number}",
            "body": self.bodies[number][-1][1],
            "user": {"login": NAMES[by], "id": by},
            "updated_at": f"{len(self.bodies[number])}-{len(self.comments[number])}",
            "assignees": [{"id": ME, "login": NAMES[ME]}] if number in self.assigned else [],
            "labels": [{"name": name} for name in self.labels.get(number, [])],
            "html_url": self.link(number),
        }

    def open_rows(self) -> list[dict[str, Any]]:
        return [self._row(n) for n in self.bodies if n not in self.closed]

    def authorship(self, number: int, texts: bool) -> Authorship:
        if self.read_error is not None:
            raise self.read_error
        made = tuple(
            Version(by, NAMES[by], f"2026-12-30T09:{i:02d}:00Z", text if texts else None)
            for i, (by, text) in enumerate(self.bodies[number])
        )
        title = f"題 {number}"
        return Authorship(title, self.bodies[number][-1][1], (made[0]._replace(text=title if texts else None),), made, settled=True)

    def written_comments(self, number: int) -> list[Comment]:
        return self.comments[number]

    def comment(self, number: int, text: str, by: int = ME, editors: tuple[Any, ...] = ()) -> None:
        n = len(self.comments[number])
        self.comments[number].append(Comment(n, by, NAMES[by], f"2026-12-30T10:{n:02d}:00Z", text, editors, text))

    def turn_away(self, number: int, note: str) -> None:
        if self.close_error is not None:
            raise self.close_error
        self.closed.add(number)
        self.comment(number, note)

    def trails(self, number: int) -> list[issue_trail.Trail]:
        return [t for c in self.comments[number] if (t := issue_trail.read_trail(c.text)) is not None]

    def is_closed(self, number: int) -> bool:
        return number in self.closed

    def my_id(self) -> int:
        return ME

    def my_login(self) -> str:
        return NAMES[ME]

    def ref(self, number: int) -> str:
        return f"#{number}"

    def link(self, number: int) -> str:
        return f"https://github.com/example/app/issues/{number}"

    def trust_source(self) -> Any:
        return SimpleNamespace(permission=lambda login: "read" if login == NAMES[GUEST] else "write")


def finding(conclusion: Conclusion, dangers: tuple[str, ...] = ()) -> Finding:
    return Finding(conclusion, dangers, (), "並べ替えを足す", "「すること」の章", ())


DANGER = finding(Conclusion.DANGEROUS, ("data_exposure",))


class Case(admission_world.AdmissionOps, approval_world.ApprovalOps, Fake):
    """計画の偽物に、本物の検証の口を足したもの。確かめの AI の回答は `found`（Issue ごと。無ければ本人へ回す）で、起動は `checked` に残る。"""

    stopped_content = admission_world.AdmissionOps.stopped_content

    def __init__(self, main: Path, folder: Path) -> None:
        super().__init__([], concurrency=4)
        self.main, self.folder, self.issues = str(main), folder, Issues()
        self._contents: dict[tuple[str, int], admission_world.Look] = {}
        self.found: Callable[[Subject], Finding] = lambda _subject: finding(Conclusion.ASK_PERSON)
        self.checked: list[Subject] = []
        self.told: list[str] = []
        self.inside: Optional[authors.Inside] = None
        self.entry: dict[str, Any] = {**shape.new_entry(), AUTHORS: ALL}

    def _issues(self, _main: str) -> Any:
        return self.issues

    def _open_rows(self, _main: str, _issues: Any) -> list[dict[str, Any]]:
        return self.issues.open_rows()

    def _run_folder(self, _main: str) -> Path:
        return self.folder

    def in_scope(self, main: str, scope: Any) -> authors.Inside:
        return self.inside or super().in_scope(main, scope)

    def check(self, subject: Subject, _repo: str, _main: Path) -> Checked:
        self.checked.append(subject)
        return Checked(self.found(subject), Spend(0.1), None)

    def fail(self, _subject: Subject) -> Finding:
        raise ai.Failed("回答を読めない", Spend(0.1))

    def cycle(self, pause: Optional[dict[str, Any]] = None) -> list[int]:
        """周を 1 回進め、始めるか続ける Issue の番号を返す。"""
        observe.observe_repo(self, self.main, self.entry, pause)
        state = {**shape.initial(), "repos": {self.main: self.entry}}
        return [n for _main, n, _kind in starts.plan_starts(state, self, False)]

    def pick(self, *numbers: int, wish: Optional[str] = None, by_person: bool = True, **over: Any) -> list[str]:
        """判断が `numbers` をキューへ選ぶ。`wish` は、その判断に届いた要望の文。"""
        said = {instructions.SAID_BY: instructions.PERSON} if by_person else {}
        wishes = [] if wish is None else [{"text": wish, **said}]
        judged = {"answer": answer(queue=list(numbers), **over), "rules": OPEN}
        return settle.settle_answer(self, self.main, self.entry, judged, wishes)

    def waits(self) -> dict[int, str]:
        """計画に入れずに待たせている Issue と、その理由。"""
        return {row["issue"]: row["why"] for row in self.entry[shape.ADMISSION]}

    def questions(self, state: str = files.WAITING) -> list[dict[str, Any]]:
        folder = places.resolve("ndf-ask", Path(self.main))
        found = store.questions(folder, True) if folder.is_dir() else []
        return [q for q in found if q["state"] == state]

    def reply(self, option: str) -> None:
        (asked,) = self.questions()
        cli.main(["answer", asked["id"], "--option", option])

    def stop_in_run(self, number: int, is_content: bool = True) -> None:
        """`number` の `ndf run` が、開発中に承認の無い内容で止まった。"""
        self.entry["running"] = [number]
        self.states[number] = (shape.NOT_ADMITTED, "implement", "本人の承認を待っている")
        stops.write(self.folder, [number], stops.approval_note("implement", is_content), "止まった")


def make_case(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Case:
    """本人の回答で証跡を書く所までつながった場面。"""
    main = tmp_path / "main"
    main.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=main, check=True)
    monkeypatch.chdir(main)
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    for name in ("NDF_ASK_SCREEN", "CLAUDECODE", "SLACK_BOT_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    made = Case(places.main_dir(main), tmp_path / "runs")
    monkeypatch.setattr(issue_gate, "is_on", lambda _main: True)
    monkeypatch.setattr(admission_world, "not_owned_reason", lambda _main, _number: None)  # ほかの計画は無い（#7902）
    monkeypatch.setattr(issue_gate, "tell_person", lambda _main, _say, text: made.told.append(text))
    monkeypatch.setattr(issue_members, "read_members", lambda me, *_: Members(me, frozenset({MATE})))
    monkeypatch.setattr(issue_admission, "Desk", partial(issue_admission.Desk, check=made.check))

    def child(argv: list[str], **_: Any) -> SimpleNamespace:
        """`ndf ask answer` が起動する、証跡を書く子プロセス。"""
        issue_admission.record_from_cli(made.issues, Path(made.main), argv[-1])  # type: ignore[arg-type]
        return SimpleNamespace(returncode=0, stdout="")

    monkeypatch.setattr(reflect.subprocess, "run", child)
    return made
