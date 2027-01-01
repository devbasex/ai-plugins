"""実行の記録が無い Issue（記録を失った・別のマシンから引き継いだ）の始め方（#8046）。

Issue・PR・作業ブランチの今の状態だけから続きを決め、読めないものがあれば推測で進めない。Issue の管理先が GitHub と Redmine の
どちらでも同じ結果になることを、管理先のアダプターは本物のまま、GitHub と Redmine の応答だけを偽物にして確かめる。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import fake_redmine
import httpx
import pytest
from ndf.adapters import git as git_adapter
from ndf.adapters import redmine
from ndf.adapters.github import GitHubError, Pull
from ndf.domains.run import advance, branches, design_gate, flow, lock, record
from ndf.domains.run.outside import Outside

from .conftest import git
from .test_run import Fake, _with_phase
from .test_run_redmine import RedmineFake, redmine_repo  # noqa: F401 fixture

BEFORE, MERGED_AT, AFTER = "2027-01-01T09:00:00Z", "2027-01-01T10:00:00Z", "2027-01-01T11:00:00Z"
DONE, REOPENED = 5, 2
# 名前からは完了と分からない、このプロジェクトだけの完了の状態
ACCEPTED = 9


class Site:
    """PR と、管理先が GitHub のときの Issue 7 を持つ、偽の GitHub。`broken` に入れた読み取りは失敗する。"""

    repo = "o/r"
    gate = None

    def __init__(self) -> None:
        self.pulls: list[Pull] = []
        self.created: list[str] = []
        self.state, self.reopened_at = "open", ""
        self.broken: set[str] = set()

    def _check(self, name: str) -> None:
        if name in self.broken:
            raise GitHubError("権限が無い", 403)

    def add_pull(self, number: int, head: str, merged: bool, body: str = "") -> None:
        pull = Pull(number, "closed" if merged else "open", merged, "h", head, "main", body, "", "u", "MEMBER")
        self.pulls.insert(0, pull._replace(closed_at=MERGED_AT if merged else ""))

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None) -> Any:
        if (method, path) == ("GET", "/repos/o/r/issues/7"):
            self._check("issue")
            return {"state": self.state}
        assert (method, path) == ("POST", "/repos/o/r/pulls")
        self.created.append(payload["head"])
        return {"number": 80}

    def repository(self, query: str, variables: Any) -> Any:
        assert "REOPENED_EVENT" in query
        self._check("history")
        return {"issue": {"reopened": {"nodes": [{"createdAt": self.reopened_at}] if self.reopened_at else []}}}

    def pulls_by_head(self, heads: list[str]) -> dict[str, list[Pull]]:
        self._check("pulls")
        return {h: [p for p in self.pulls if p.head_ref == h] for h in heads}

    def open_pulls_of_head(self, head: str, enough: int) -> list[Pull]:
        return [p for p in self.pulls if p.head_ref == head and p.state == "open"][:enough]

    def close_issue(self, number: int) -> None:
        self._check("close")
        self.state = "closed"


class GitHubOutside(Fake):
    """AI・検査・マージは偽物で、Issue の状態の読み書きと PR の作成は本物の `Outside` を通す。"""

    site: Site
    branch = "run/7"
    issue_closed = Outside.issue_closed
    reopened_since = Outside.reopened_since
    close_issue = Outside.close_issue
    create_pr = Outside.create_pr
    merged_pull = Outside.merged_pull

    def _hub(self) -> Any:
        return self.site


class RedmineOutside(RedmineFake):
    site: Site
    branch = "feature/7-add-filter"
    create_pr = Outside.create_pr
    merged_pull = Outside.merged_pull

    def _hub(self) -> Any:
        return self.site


class World:
    """Issue 7 と偽の管理先。どちらの管理先かは `ticket`（Redmine のチケット。GitHub なら None）だけで分かれる。"""

    def __init__(self, main: Path, outside: Any, fake: Optional[fake_redmine.FakeRedmine]):
        self.main, self.outside, self.fake = main, outside, fake
        self.site: Site = outside.site
        self.ticket = None if fake is None else fake.issues[7]

    def run(self) -> dict[str, Any]:
        """記録の無い所から `ndf run 7` を流し、その後の記録を返す。"""
        return dict(advance.run_all([7], 1, self.main)[0].data)

    def merge_earlier(self, body: str = "") -> None:
        self.site.add_pull(70, self.outside.branch, True, body)

    def change_status(self, at: str, old: int, new: int) -> None:
        """Redmine のチケットの状態を変えた履歴を足す。"""
        assert self.fake is not None and self.ticket is not None
        self.fake._journal(self.ticket, 8, "", [{"property": "attr", "name": "status_id", "old_value": str(old), "new_value": str(new)}])
        self.ticket["journals"][-1]["created_on"] = at
        self.ticket["status_id"] = new

    def reopen(self, at: str) -> None:
        """人が時刻 `at` に、閉じていた Issue を開き直した。"""
        if self.ticket is None:
            self.site.reopened_at = at
        else:
            self.change_status(at, DONE, REOPENED)

    def close(self) -> None:
        if self.ticket is None:
            self.site.state = "closed"
        else:
            self.ticket["status_id"] = DONE

    def refuse(self, method: str) -> None:
        """Redmine がチケットへの要求 `method` を 1 回断る。"""
        assert self.fake is not None
        self.fake.rules.append((lambda r: (r.method, r.url.path) == (method, "/issues/7.json"), lambda r: httpx.Response(403, json={})))

    def break_state(self) -> None:
        if self.ticket is None:
            self.site.broken.add("issue")
        else:
            self.refuse("GET")

    def break_history(self) -> None:
        if self.ticket is None:
            self.site.broken.add("history")
        else:
            self.change_status(AFTER, 99, 1)  # もう無い状態からの変更は、完了の扱いだったかが分からない

    def break_close(self) -> None:
        if self.ticket is None:
            self.site.broken.add("close")
        else:
            self.refuse("PUT")

    @property
    def closed(self) -> bool:
        return self.site.state == "closed" if self.ticket is None else fake_redmine.STATUSES[self.ticket["status_id"]][1]

    @property
    def built(self) -> int:
        """実装の AI を呼んだ回数。"""
        return int(self.outside.calls.count("ask"))


def _world(main: Path, outside: Any, fake: Optional[fake_redmine.FakeRedmine], monkeypatch: pytest.MonkeyPatch) -> World:
    _with_phase(main, "initial")
    outside.site = Site()
    monkeypatch.setenv(lock.MACHINE_ENV, "a")
    monkeypatch.setattr(advance.git.Git, "remote_repo", lambda self: "o/r")
    monkeypatch.setattr(advance, "Outside", lambda *args, **named: outside)
    return World(main, outside, fake)


@pytest.fixture(params=["github", "redmine"])
def world(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> World:
    if request.param == "redmine":
        return request.getfixturevalue("redmine_world")
    main = request.getfixturevalue("repo")
    return _world(main, GitHubOutside(main), None, monkeypatch)


@pytest.fixture
def redmine_world(redmine_repo: Any, monkeypatch: pytest.MonkeyPatch) -> World:  # noqa: F811
    main, fake = redmine_repo
    fake.issues[7]["description"] += f"\n\n{branches.HEADING}\n\n`{RedmineOutside.branch}`\n"
    return _world(main, RedmineOutside(main), fake, monkeypatch)


def test_閉じた_Issue_は_実装しない(world: World) -> None:
    world.close()
    assert (world.run()["status"], world.built) == (flow.CLOSED, 0)


@pytest.mark.parametrize("reopened_at", [None, BEFORE])
def test_マージの直後に落ちて開いたままの_Issue_は_残りが無ければ_実装せずに閉じる(world: World, reopened_at: Optional[str]) -> None:
    world.merge_earlier()
    if reopened_at is not None:  # マージの前に開き直されていても、その後の PR で済んでいる
        world.reopen(reopened_at)
    data = world.run()
    assert (data["status"], world.closed, world.built, world.site.created) == (flow.CLOSED, True, 0, [])
    assert "PR #70" in data["reason"]
    assert lock.read_locks(git_adapter.Git(world.main), "origin") == {}


def test_マージの後に人が開き直した_Issue_は_新しい_PR_で流す(world: World) -> None:
    world.merge_earlier()
    world.reopen(AFTER)
    assert (world.run()["status"], world.built, world.site.created) == (flow.DONE, 1, [world.outside.branch])


def test_マージ済みの_PR_が設計なら_残りが無くても閉じずに_実装する(world: World) -> None:
    approved = f"\n\n## 着手の条件\n\n- [x] {design_gate.condition('https://github.com/o/r/pull/70')}\n"
    if world.ticket is None:
        world.outside.issue_text = {"title": "直す", "body": f"本文{approved}"}
    else:
        world.ticket["description"] += approved
    world.merge_earlier()
    assert (world.run()["status"], world.built) == (flow.DONE, 1)


def test_開いた_PR_がある_Issue_は_同じ_PR_を更新し_2_つ目を作らない(world: World) -> None:
    branch = world.outside.branch
    git(world.main, "checkout", "-q", "-b", branch)
    (world.main / "b.txt").write_text("失う前の作業\n")
    git(world.main, "add", "-A")
    git(world.main, "commit", "-qm", "失う前の作業")
    git(world.main, "push", "-q", "origin", branch)
    before = git(world.main, "rev-parse", "HEAD").strip()
    git(world.main, "checkout", "-q", "main")
    git(world.main, "branch", "-qD", branch)
    world.site.add_pull(70, branch, False)
    data = world.run()
    assert (data["status"], data["pr"], data["prior"], world.site.created) == (flow.DONE, 70, before, [])


def _break_pulls(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.site.broken.add("pulls")


def _break_branch(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def refused(self: Any, remote: str, branch: str) -> None:
        raise git_adapter.GitError("作業ブランチを照会できない")

    monkeypatch.setattr(git_adapter.Git, "remote_head", refused)


@pytest.mark.parametrize(
    "broken, said",
    [
        (lambda world, _: world.break_state(), "Issue の状態を読めない"),
        (_break_pulls, "マージ済みの PR を確かめられない"),
        (_break_branch, "作業ブランチを照会できない"),
    ],
    ids=["state", "pulls", "branch"],
)
def test_状態か_PR_か作業ブランチを読めなければ_実装せずに理由を出して止まる(
    world: World, monkeypatch: pytest.MonkeyPatch, broken: Any, said: str
) -> None:
    broken(world, monkeypatch)
    data = world.run()
    assert (data["status"], world.built, world.site.created, world.closed) == (flow.STOPPED, 0, [], False)
    assert said in data["reason"]


@pytest.mark.parametrize(
    "broken, said", [(World.break_history, "開き直されたかを読めない"), (World.break_close, "閉じられない")], ids=["history", "close"]
)
def test_履歴を読めないか閉じられなければ_実装も閉じもせずに理由を出して止まる(world: World, broken: Any, said: str) -> None:
    world.merge_earlier()
    broken(world)
    data = world.run()
    assert (data["status"], world.built, world.closed) == (flow.STOPPED, 0, False)
    assert said in data["reason"]


def test_マージの時刻が分からなければ_閉じずに止まる(world: World) -> None:
    world.merge_earlier()
    world.reopen(AFTER)
    world.site.pulls = [p._replace(closed_at="") for p in world.site.pulls]
    data = world.run()
    assert (data["status"], world.built, world.closed) == (flow.STOPPED, 0, False)


def test_止まった後に読めるようになれば_次に流したときに続く(world: World) -> None:
    world.break_state()
    assert world.run()["status"] == flow.STOPPED
    record.stop_dbos()
    world.site.broken.clear()
    assert (world.run()["status"], world.built) == (flow.DONE, 1)


# --- Redmine だけ: 完了の扱いになる状態は、状態の一覧の `is_closed` で決める ---


@pytest.fixture
def accepted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(fake_redmine.STATUSES, ACCEPTED, ("検収", True))


def test_名前も設定も知らない完了の状態のチケットは_閉じているとみなす(redmine_world: World, accepted: None) -> None:
    assert redmine_world.ticket is not None
    redmine_world.ticket["status_id"] = ACCEPTED
    assert (redmine_world.run()["status"], redmine_world.built) == (flow.CLOSED, 0)


@pytest.mark.parametrize("old, new, built", [(ACCEPTED, 1, 1), (1, REOPENED, 0)])
def test_開き直されたかは_完了の扱いの状態から変わったかで決める(
    redmine_world: World, accepted: None, old: int, new: int, built: int
) -> None:
    """設定の `reopen` の状態へ変わっても、完了の扱いの状態からでなければ開き直しではない。"""
    redmine_world.merge_earlier()
    redmine_world.change_status(AFTER, old, new)
    redmine_world.run()
    assert redmine_world.built == built


def test_Redmine_を読めないときは_手元のコピーが開いていても_実装せずに止まる(
    redmine_world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    redmine_world.outside.issue(7)  # 開いているコピーを手元に残す
    monkeypatch.setattr(redmine, "available", lambda: False)
    data = redmine_world.run()
    assert (data["status"], redmine_world.built) == (flow.STOPPED, 0)
    assert "Issue の状態を読めない" in data["reason"]
