"""担当者のいない Issue のうち、計画が今流せるものを本人に付ける（`ndf supervisor --take-ready`。#7118）。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

import git_sandbox
import pytest
from ndf.adapters import github
from ndf.core import places
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import take_ready
from ndf.domains.run import trackers
from ndf.domains.run.issues import GitHubIssues
from ndf.domains.settings import write
from tickets_world import joined

from .test_queue_authors import ME, Hub, row

OTHER = 77
AFTER = "## 着手の条件\n\n- after: #1\n"
DONE = "## 着手の条件\n\n- [x] human: 済んだ\n"


class Assigning(Hub):
    """担当者を足せる GitHub。`refuse` なら足す要求を無視し、`raced` の Issue には一覧を読んだ後にほかの人が付く。"""

    def __init__(self, rows: list[dict[str, Any]], refuse: bool = False, raced: Optional[int] = None, login: str = "me") -> None:
        super().__init__(rows)
        self.refuse, self.raced, self.login = refuse, raced, login
        self.posted: list[int] = []

    def viewer(self) -> github.Viewer:
        return github.Viewer(self.login, ME)

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None, headers: Any = None) -> Any:
        parts = path.split("/")
        if parts[4:5] != ["issues"]:
            return super().rest(method, path, payload, params, headers)
        found = next(r for r in self.rows if r["number"] == int(parts[5]))
        if method == "POST":
            self.posted.append(found["number"])
            if not self.refuse:
                found["assignees"] = [*found["assignees"], {"id": ME, "login": "me"}]
        elif found["number"] == self.raced:
            found["assignees"] = [{"id": OTHER, "login": "alice"}]
        return found

    def held(self) -> dict[int, list[int]]:
        return {r["number"]: [a["id"] for a in r["assignees"]] for r in self.rows if r["assignees"]}


def issue(number: int, *held: int, login: str = "writer", role: str = "MEMBER", **more: Any) -> dict[str, Any]:
    return row(number, login, role, assignees=[{"id": n, "login": "x"} for n in held], **more)


@pytest.fixture
def git_main(tmp_path: Path) -> Path:
    main = tmp_path / "clone"
    main.mkdir()
    git_sandbox.sh(main, "init", "-q", "-b", "main")
    return main


def _take(hub: Assigning, main: Path, skip: tuple[int, ...] = ()) -> take_ready.Assigned:
    return take_ready.take_ready(GitHubIssues.of(hub), main, {}, skip)


def test_担当者がいなくて着手の条件が揃った_Issue_だけを本人に付ける(git_main: Path) -> None:
    rows = [
        issue(1),
        issue(2, OTHER),
        issue(3, ME),
        issue(4, body=AFTER, labels=("ndf: waiting",)),
        issue(5, body=AFTER),  # 条件が揃っていない
        issue(6, body=DONE),  # 条件が揃っている
        issue(7, labels=("needs-decision",)),
        issue(8, labels=("ndf: running (b)",)),
        issue(9, issue_dependencies_summary={"blocked_by": 1, "blocking": 0}),
        issue(10, sub_issues_summary={"total": 2, "completed": 0}),
        issue(11, login="outsider", role="NONE"),  # 作成した人では絞らない。確かめ待ちは `held` が外す
        issue(12, html_url="https://github.com/o/r/pull/12"),
        issue(13),  # この回に人の判断待ちにした
    ]
    hub = Assigning(rows)
    assert _take(hub, git_main, (13,)) == take_ready.Assigned([1, 6, 11])
    assert hub.held() == {1: [ME], 2: [OTHER], 3: [ME], 6: [ME], 11: [ME]}
    assert _take(hub, git_main, (13,)).numbers == [] and hub.posted == [1, 6, 11]  # もう一度実行しても変わらない


def test_流してよい範囲の外の_Issue_は本人に付けない(git_main: Path) -> None:
    write.set_value(git_main, "queue.scope", "label:now", "local")
    assert _take(Assigning([issue(1), issue(2, labels=("now",))]), git_main).numbers == [2]


def test_付ける間にほかの人が付いた_Issue_は変えず_付かなかったものは理由を返す(git_main: Path) -> None:
    raced = Assigning([issue(1), issue(2)], raced=1)
    assert _take(raced, git_main) == take_ready.Assigned([2])
    assert raced.held()[1] == [OTHER]
    got = _take(Assigning([issue(1)], refuse=True), git_main)
    assert got.numbers == [] and "#1" in str(got.note)


def test_本人を読めない管理先では付けずに知らせる(tmp_path: Path) -> None:
    hub = Assigning([issue(1)], login="ndf-app[bot]")
    assert (_take(hub, tmp_path), hub.posted) == (take_ready.Assigned([], take_ready.NOT_ASSIGNED), [])


def test_Redmine_でも担当者のいないチケットを本人に付ける(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    w = joined(tmp_path, monkeypatch)
    git_sandbox.sh(w.main, "init", "-q", "-b", "main")
    w.fake.add(1)
    w.fake.add(2, assigned_to_id=OTHER)
    issues = trackers.open_tracker(w.main, lambda: pytest.fail("GitHub は読まない"), "o/r")
    assert take_ready.take_ready(issues, w.main, {}).numbers == [1]
    assert [w.fake.issues[n]["assigned_to_id"] for n in (1, 2)] == [w.fake.user, OTHER]


def test_ndf_supervisor_から打つと_確かめ待ちを除いて付けた番号が結果に出る(
    git_main: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(places, "main_dir", lambda cwd: git_main)
    monkeypatch.setattr(queue_cli, "_tracker_at", lambda main: GitHubIssues.of(Assigning([issue(1), issue(2), issue(3), issue(4)])))
    monkeypatch.setattr(take_ready.stocktake_wanted, "waiting_among", lambda _tracker, numbers: {4} & set(numbers))
    assert queue_cli.main(["--take-ready", "--skip", "2"]) == 0
    got = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert got["metrics"]["assigned"] == [1, 3] and "#1 #3" in got["summary"]
