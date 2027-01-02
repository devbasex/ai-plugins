"""`ndf run` が、着手・AI への指示・マージの直前で、Issue の題と本文の承認を照らす（#7595）。"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf.adapters.github import GitHubError
from ndf.adapters.github_merge import MergeOutcome
from ndf.core import places
from ndf.domains.ask import files, issue_ask, store
from ndf.domains.run import (
    advance,
    destination,
    flow,
    issue_admission,
    issue_gate,
    issue_members,
    issue_trail,
    outside,
    queue_slot,
    record,
    requirement_snapshot,
    start_conditions,
    stops,
)
from ndf.domains.run.issue_check import Checked, Finding, Subject
from ndf.domains.run.issue_history import Authorship, Version
from ndf.domains.run.issue_members import Members
from ndf.domains.run.issues import GitHubIssues
from ndf.domains.run.outside import NotAdmitted, Outside
from ndf.domains.run.spend import Spend

from .test_issue_admission import ASK, DANGER, MATE, ME, NAMES, OTHER, SAME, SCOPE, Issues
from .test_run import Fake, _with_phase

NUMBER = 7
TITLE, BODY = "一覧に絞り込みを足す", "## すること\n\n絞り込みを足す"
READ_MEMBERS = issue_members.read_members
# 承認の前に AI へ渡ってはいけない目印の語
MARKER = "目印の語"
ADDED = f"{BODY}\n\n{MARKER}も足す"


class Board(Issues):
    """管理先の代わり。1 つの Issue の、題と本文のバージョンとコメントを持つ。`broken` の読み取りは失敗する。"""

    repo = "o/r"
    closes_on_merge = True

    def __init__(self) -> None:
        super().__init__()
        self.versions: list[tuple[int, str, str, str]] = []
        self.broken: set[str] = set()

    def write(self, by: int, body: str, title: str = TITLE, at: Optional[datetime] = None) -> None:
        when = at or datetime(2026, 12, 1, tzinfo=UTC) + timedelta(minutes=len(self.versions))
        self.versions.append((by, title, body, when.isoformat()))

    def authorship(self, _number: int, texts: bool) -> Authorship:
        if "authorship" in self.broken:
            raise GitHubError("権限が無い")

        def rows(at: int) -> tuple[Version, ...]:
            kept = [v for i, v in enumerate(self.versions) if i == 0 or v[at] != self.versions[i - 1][at]]
            return tuple(Version(v[0], NAMES[v[0]], v[3], v[at] if texts else None) for v in kept)

        last = self.versions[-1]
        return Authorship(last[1], last[2], rows(1), rows(2), settled=True)

    def written_comments(self, number: int) -> Any:
        if "comments" in self.broken:
            raise GitHubError("権限が無い")
        return super().written_comments(number)

    def link(self, number: int) -> str:
        return f"https://github.com/o/r/issues/{number}"

    def issue(self, _number: int) -> dict[str, Any]:
        return {"title": self.versions[-1][1], "body": self.versions[-1][2]}

    def body(self, _number: int) -> str:
        return self.versions[-1][2]

    def put_in_body(self, number: int, heading: str, section: str) -> None:
        old = start_conditions.section_text(self.body(number), heading)
        assert old is not None
        self.write(ME, self.body(number).replace(f"{heading}\n\n{old}", section.rstrip("\n")), self.versions[-1][1])

    def swap(self, by: int, old: str, new: str) -> None:
        """今の本文の `old` を `new` に書き換える。"""
        assert old in self.versions[-1][2]
        self.write(by, self.versions[-1][2].replace(old, new, 1), self.versions[-1][1])


class History:
    """`board` の Issue を GitHub の応答の形で返す GitHub。`asked` は GraphQL の要求の数。"""

    repo = "o/r"
    gate = None  # 記録の保存先を持たないので、結果をファイルに残さない

    def __init__(self, board: Board) -> None:
        self.board, self.asked = board, 0

    def rest(self, _method: str, _path: str) -> dict[str, Any]:
        _by, title, body, at = self.board.versions[-1]
        return {"updated_at": at, "title": title, "body": body}

    def repository(self, query: str, _variables: dict[str, Any]) -> dict[str, Any]:
        self.asked += 1
        rows, page = self.board.versions, {"hasNextPage": False, "endCursor": None}
        who = [{"login": NAMES[by], "databaseId": by} for by, *_ in rows]
        bodies = [i for i in range(len(rows)) if i == 0 or rows[i][2] != rows[i - 1][2]]
        titles = [i for i in range(1, len(rows)) if rows[i][1] != rows[i - 1][1]]
        edits = [
            {"editedAt": rows[i][3], "deletedAt": None, "editor": who[i], **({"diff": rows[i][2]} if "diff" in query else {})}
            for i in reversed(bodies)
        ]
        renames = [{"createdAt": rows[i][3], "actor": who[i], "previousTitle": rows[i - 1][1], "currentTitle": rows[i][1]} for i in titles]
        last = {"title": rows[-1][1], "body": rows[-1][2], "updatedAt": rows[-1][3], "lastEditedAt": rows[bodies[-1]][3]}
        lists = {"titles": {"pageInfo": page, "nodes": renames}, "edits": {"pageInfo": page, "nodes": edits}}
        return {"issue": {**last, "createdAt": rows[0][3], "author": who[0], **lists}}


class Hub:
    """マージの要求だけを受ける GitHub。`outcomes` が尽きたらマージする。"""

    def __init__(self) -> None:
        self.sent = 0

    def repository(self, _query: str, _values: dict) -> dict[str, Any]:
        return {"pullRequest": {"reviewDecision": None}}

    def in_merge_queue(self, _pr: int) -> bool:
        return False

    def merge(self, _pr: int, expect_head: str, method: Optional[str]) -> MergeOutcome:
        self.sent += 1
        return MergeOutcome(True, "merged", "", expect_head)


class Runner(Fake):
    """AI と GitHub の代わりに、`board` を管理先にして流す。`hooks` は、その所を通るときに 1 回だけ行うこと。"""

    issue, merge, note_in_issue = Outside.issue, Outside.merge, Outside.note_in_issue  # type: ignore[assignment]

    def __init__(self, main: Path, board: Board):
        super().__init__(main)
        self.board, self.hub, self.hooks = board, Hub(), dict[str, Callable[[], None]]()

    def tracker(self) -> Any:
        return self.board

    def _pass(self, place: str) -> None:
        self.hooks.pop(place, lambda: None)()

    def ask(self, *args: Any, **rest: Any) -> Any:
        answer = super().ask(*args, **rest)
        self._pass("ask")
        return answer

    def command(self, *args: Any, **rest: Any) -> Any:
        found = super().command(*args, **rest)
        self._pass("check")
        return found

    def _hub(self) -> Any:
        return self.hub

    def pull_merged(self, _pr: int) -> bool:
        return False

    def _ready(self, _hub: Any, pr: int, head: str, *_: Any) -> Any:
        return SimpleNamespace(number=pr, head_sha=head, mergeable=True)

    def _await_checks(self, *_: Any) -> None:
        self._pass("ci")

    def _await_queue(self, *_: Any) -> None:
        self.calls.append("merge")


class World:
    """Issue 7 を流す場。`answer` は確かめの AI の回答。"""

    def __init__(self, repo: Path) -> None:
        self.repo, self.board = repo, Board()
        self.outside = Runner(repo, self.board)
        self.answer: Finding = ASK
        self.checked: list[Subject] = []

    def check(self, subject: Subject, _repo: str, _main: Path) -> Checked:
        self.checked.append(subject)
        return Checked(self.answer, Spend(0.1), None)

    def run(self) -> dict[str, Any]:
        return advance.run_all([NUMBER], 1, self.repo, None)[0].data

    def stop(self) -> dict[str, Any]:
        return stops.read(places.prepare("ndf-run", self.repo), [NUMBER])[NUMBER]

    def questions(self) -> list[dict[str, Any]]:
        folder = places.resolve("ndf-ask", self.repo)
        return [q for q in store.questions(folder, True) if q["state"] == files.WAITING] if folder.is_dir() else []

    def approve(self) -> None:
        """待っている質問に、本人が承認と回答する。"""
        (asked,) = self.questions()
        now = self.board.versions[-1]
        assert asked[issue_ask.KEY]["content"] == issue_admission.issue_trail.content_digest(now[1], now[2])
        trail = issue_admission.make_trail(
            issue_admission.Desk(self.board, self.repo, print),  # type: ignore[arg-type]
            NUMBER, "approved", "ask_person", (), datetime.now(UTC), content=asked[issue_ask.KEY]["content"], question=asked["id"],
        )  # fmt: skip
        self.board.comment(NUMBER, issue_admission.issue_trail.trail_comment(trail))

    def asked(self) -> int:
        """コードを書く AI を呼んだ回数。"""
        return self.outside.calls.count("ask")

    def assert_stopped(self, data: dict[str, Any], step: str) -> None:
        """理由の種類と止まった工程を残して止まり、承認の無い文を AI へ渡さず、マージもしていない。"""
        kept = record.read(places.prepare("ndf-run", self.repo), NUMBER)
        assert kept is not None and (kept["status"], kept["step"]) == (data["status"], data["step"]) == ("stopped", step)
        assert (self.stop()["kind"], self.stop()["step"]) == (stops.ISSUE_APPROVAL, step)
        assert self.outside.hub.sent == 0 and MARKER not in "".join(self.outside.prompts)


@pytest.fixture
def world(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    _with_phase(repo, "initial")
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    # 守りの値は書かず、既定（On）で確かめる
    for name in ("NDF_FEATURE_ISSUE_APPROVAL", "NDF_ASK_SCREEN", "CLAUDECODE", "SLACK_BOT_TOKEN", queue_slot.ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(issue_members, "read_members", lambda me, *_: Members(me, frozenset({MATE})))
    made = World(repo)
    monkeypatch.setattr(issue_admission, "Desk", partial(issue_admission.Desk, check=made.check))
    monkeypatch.setattr(advance.git.Git, "remote_repo", lambda self: "o/r")
    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: made.outside)
    return made


# --- 着手 ---


def test_本人だけが書いた_Issue_は_確かめも質問も無く最後まで流れる(world: World) -> None:
    world.board.write(ME, BODY)
    world.board.write(ME, f"{BODY}\n\n並べ替えも足す")
    world.board.broken.add("comments")  # 証跡を読めなくても止まらない
    assert world.run()["status"] == "done"
    assert (world.checked, world.questions(), world.outside.hub.sent) == ([], [], 1)
    assert "並べ替えも足す" in world.outside.prompts[0]


@pytest.mark.parametrize("launched_by_supervisor", [False, True])
def test_証跡の無い他人の_Issue_は_AI_を起動せずに止まり_承認の後に流れる(
    world: World, monkeypatch: pytest.MonkeyPatch, launched_by_supervisor: bool
) -> None:
    if launched_by_supervisor:
        monkeypatch.setenv(queue_slot.ENV, "1")
    world.board.write(OTHER, ADDED)
    world.assert_stopped(world.run(), "claim")
    assert (world.asked(), len(world.questions()), world.board.closed) == (0, 1, False)
    world.run()  # もう一度実行しても、質問も確かめも重ねない
    assert (world.asked(), len(world.questions()), len(world.checked)) == (0, 1, 1)
    world.approve()
    assert world.run()["status"] == "done"
    assert MARKER in world.outside.prompts[0] and world.questions() == []


def test_メンバーの範囲の中の_Issue_は_証跡を残してから始まる(world: World) -> None:
    world.board.write(MATE, ADDED)
    world.answer = SCOPE
    world.outside.hooks["ask"] = lambda: world.outside.calls.append(f"証跡 {len(world.board.trails())}")
    data = world.run()
    assert data["status"] == "done" and "証跡 1" in world.outside.calls
    assert MARKER in world.outside.prompts[0] and world.questions() == []
    assert data["usd"] == pytest.approx(0.6)  # 確かめの AI の費用も記録に足す


@pytest.mark.parametrize("creator", [ME, OTHER])
def test_作成者か履歴を読めなければ_着手せず_Issue_も閉じない(world: World, creator: int) -> None:
    world.board.write(creator, BODY)
    world.board.broken.add("authorship")
    world.assert_stopped(world.run(), "claim")
    assert (world.asked(), world.questions(), world.board.closed) == (0, [], False)


def test_証跡を読めなければ_承認が必要な_Issue_は着手しない(world: World) -> None:
    world.board.write(OTHER, BODY)
    world.board.broken.add("comments")
    world.assert_stopped(world.run(), "claim")
    assert (world.asked(), world.checked) == (0, [])


@pytest.mark.parametrize(("title", "body"), [(TITLE, ADDED), (f"{TITLE}・{MARKER}", BODY)])
def test_着手の前に他人が頼みを変えた本人の_Issue_は_後ろに本人の追記が続いても着手しない(world: World, title: str, body: str) -> None:
    world.board.write(ME, BODY)
    world.board.write(OTHER, body, title)
    world.board.write(ME, f"{body}\n\n## 進行\n\n- 確かめた", title)
    world.assert_stopped(world.run(), "claim")
    assert (world.asked(), len(world.questions())) == (0, 1)


def test_頼む内容は同じと見分けた書き換えでは止まらず_書き換えた文は渡らない(world: World) -> None:
    world.board.write(ME, BODY)
    world.board.write(OTHER, ADDED)
    world.answer = SAME
    assert world.run()["status"] == "done"
    assert BODY in world.outside.prompts[0] and MARKER not in "".join(world.outside.prompts)
    assert (len(world.checked), world.questions()) == (1, [])  # 同じ違いは、照らすたびに確かめ直さない


def test_Redmine_では_一覧にいる人も他人として扱い_承認まで着手しない(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    listed = {"version": 1, "github_user_ids": [str(MATE)], "unlinked": 0, "confirmed_at": datetime.now(UTC).isoformat()}
    monkeypatch.setattr(issue_members, "_read_trusted", lambda: listed)
    monkeypatch.setattr(issue_members, "read_members", READ_MEMBERS)
    world.board.trust_source = lambda: None  # type: ignore[method-assign]
    world.board.write(ME, BODY)
    world.board.write(MATE, ADDED)
    world.answer = SCOPE
    world.assert_stopped(world.run(), "claim")
    assert [s.is_member for s in world.checked] == [False]


# --- 履歴の読み直し（#7856） ---


def _on_github(world: World) -> tuple[History, list[int]]:
    """履歴を、本物の `GitHubIssues` を通して読ませる。返す一覧には、履歴を求めた回数だけ番号が入る。"""
    hub, reads = History(world.board), list[int]()
    issues = GitHubIssues(lambda: hub, "o/r")  # type: ignore[arg-type,return-value]

    def authorship(number: int, texts: bool) -> Authorship:
        reads.append(number)
        return issues.authorship(number, texts)

    world.board.authorship = authorship  # type: ignore[method-assign]
    return hub, reads


def test_変わっていない_Issue_を最後まで流す間_履歴を_GraphQL_で読むのは_1_回だけになる(world: World) -> None:
    world.board.write(ME, BODY)
    hub, reads = _on_github(world)
    assert world.run()["status"] == "done"
    assert hub.asked == 1 < len(reads)  # 直す前は、求めるたびに 1 回送っていた


@pytest.mark.parametrize(("title", "body"), [(TITLE, ADDED), (f"{TITLE} {MARKER}", BODY)])
@pytest.mark.parametrize(("place", "step"), [("ask", "check"), ("ci", "merge")])
def test_履歴を読み直さない間に題か本文が書き換えられても_AI_へ渡さずマージもしない(
    world: World, title: str, body: str, place: str, step: str
) -> None:
    world.board.write(ME, BODY)
    _on_github(world)
    world.outside.failing = 1 if place == "ask" else 0
    world.outside.hooks[place] = lambda: world.board.write(OTHER, body, title)
    world.assert_stopped(world.run(), step)
    assert len(world.questions()) == 1


# --- 開発の途中 ---


def test_AI_が動いている間の書き換えは_その工程を終えた後_次の_AI_へ渡す前に止まる(world: World) -> None:
    world.board.write(ME, BODY)
    world.outside.failing = 1
    world.outside.hooks["ask"] = lambda: world.board.write(OTHER, ADDED)
    world.assert_stopped(world.run(), "check")
    assert (world.asked(), len(world.questions())) == (1, 1)
    world.approve()
    assert world.run()["status"] == "done" and MARKER in world.outside.prompts[1]


@pytest.mark.parametrize("creator", [ME, MATE])
def test_CI_の待ちの間に頼みが変われば_マージを送らずに止まり_承認の後にマージする(world: World, creator: int) -> None:
    world.board.write(creator, BODY)
    world.answer = SCOPE

    def rewrite() -> None:
        world.answer = ASK
        world.board.write(OTHER, ADDED)

    world.outside.hooks["ci"] = rewrite
    world.assert_stopped(world.run(), "merge")
    assert (len(world.questions()), world.board.closed) == (1, False)
    world.approve()
    assert (world.run()["status"], world.outside.hub.sent) == ("done", 1)


def test_マージを断られて送り直す直前にも照らす(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.board.write(ME, BODY)

    def refuse(_number: int, outcome: Any, _until: float, _tell: Any, _watch: Any, resend: Callable[[], Any]) -> Any:
        world.board.write(OTHER, ADDED)
        return resend()

    monkeypatch.setattr(outside.on_github, "_after_checks", refuse)
    refused = MergeOutcome(False, "refused", "", "", pending=("test",))
    monkeypatch.setattr(world.outside.hub, "merge", lambda *_args, **_rest: refused)
    world.assert_stopped(world.run(), "merge")


def test_人がマージする設定では_マージを頼む前に照らす(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.board.write(ME, BODY)
    monkeypatch.setattr(destination, "merges_by_human", lambda *_: True)

    def not_yet(*_: Any) -> bool:
        world.board.write(OTHER, ADDED)
        return False

    monkeypatch.setattr(world.outside, "merged_by_human", not_yet, raising=False)
    world.assert_stopped(world.run(), "merge")


def test_開発に入った後に履歴を読めなければ_マージせずに止まり_読めるようになれば同じ工程から続く(world: World) -> None:
    world.board.write(ME, BODY)
    world.outside.hooks["ci"] = lambda: world.board.broken.add("authorship")
    world.assert_stopped(world.run(), "merge")
    assert (world.board.closed, world.questions()) == (False, [])
    world.board.broken.clear()
    assert (world.run()["status"], world.asked()) == ("done", 1)


@pytest.mark.parametrize(("creator", "closes", "asks"), [(OTHER, True, 0), (MATE, False, 1), (ME, False, 0)])
def test_開発中に危険な内容へ書き換えられたら止め_他人の_Issue_だけを閉じる(
    world: World, capsys: pytest.CaptureFixture[str], creator: int, closes: bool, asks: int
) -> None:
    world.board.write(creator, BODY)
    if creator == OTHER:
        world.run()
        world.approve()
    world.answer = SCOPE

    def attack() -> None:
        world.answer = DANGER
        world.board.write(OTHER, ADDED)

    before = len(world.board.comments)
    world.outside.hooks["ci"] = attack
    world.assert_stopped(world.run(), "merge")
    assert (world.board.closed, len(world.questions())) == (closes, asks)
    if closes:
        assert len(world.board.comments) == before + 1
    told = capsys.readouterr().err.count("開発を止めました")
    assert told == (1 if creator == ME else 0)


def test_本人の_Issue_から危険な頼みを消すと_作り直さずに止まった工程から続く(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    world.board.write(ME, BODY)
    world.answer = DANGER
    world.outside.hooks["ci"] = lambda: world.board.write(MATE, ADDED)
    world.assert_stopped(world.run(), "merge")
    world.run()  # 消すまで続かず、知らせも重ねない
    assert capsys.readouterr().err.count("開発を止めました") == 1
    world.board.write(OTHER, f"{BODY}\n")
    assert (world.run()["status"], world.asked()) == ("done", 1)


# --- 作った後に入った頼み（#7681） ---

FIRST_ROW, SECOND_ROW = "- [ ] 絞り込める", "- [ ] 100 件まで出る"
# 要求の承認が済み、そのときのスナップショットが残る本文
AGREED = (
    f"## すること\n\n絞り込みを足す\n\n## 受け入れ条件\n\n{FIRST_ROW}\n{SECOND_ROW}\n\n## 着手の条件\n\n- [x] decide: 要求の承認\n\n"
    f"{requirement_snapshot.HEADING}\n\n- 絞り込める\n- 100 件まで出る\n"
)
EXTRA = f"- [ ] {MARKER}で並べ替えられる"
# メンバーか他人が足す頼み（本文の書き換えの前と後）。題だけは別に変える
ADDITIONS = {"すること": ("絞り込みを足す", f"絞り込みを足す\n{MARKER}も足す"), "受け入れ条件": (SECOND_ROW, f"{SECOND_ROW}\n{EXTRA}")}


def _add(world: World, by: int, place: str) -> None:
    if place == "題":
        world.board.write(by, world.board.body(NUMBER), f"{TITLE}・{MARKER}")
    else:
        world.board.swap(by, *ADDITIONS[place])


def _builds(world: World) -> list[str]:
    """実装の工程へ渡した指示のうち、作り直しの理由を持つもの。"""
    return [p for p in world.outside.prompts if "前の実装をやり直す" in p]


def _assert_built_once(world: World, data: dict[str, Any]) -> None:
    """足した頼みの差分を理由に実装の工程へ 1 回だけ戻り、要求の承認を聞かずにマージした。"""
    assert data["status"] == "done", data["reason"]
    (again,) = _builds(world)
    assert MARKER in again.split("理由: ", 1)[1]
    assert (world.asked(), world.outside.hub.sent, world.questions()) == (2, 1, [])
    assert world.outside.changes_asked == [] and "要求の承認: 2 回目" not in world.board.body(NUMBER)


@pytest.mark.parametrize("hook", ["check", "ci"])
@pytest.mark.parametrize(
    ("body", "place"),
    [(AGREED, "題"), (AGREED, "すること"), (AGREED, "受け入れ条件"), (BODY, "題"), (BODY, "すること")],
)
def test_作った後にメンバーが足した範囲の中の頼みは_要求の承認を取り直さずに_作ってからマージする(
    world: World, place: str, hook: str, body: str
) -> None:
    world.board.write(ME, body)
    world.answer = SCOPE
    world.outside.hooks[hook] = lambda: _add(world, MATE, place)
    _assert_built_once(world, world.run())
    assert len(world.checked) == 1


@pytest.mark.parametrize("place", ["題", *ADDITIONS])
def test_作った後に他人が足した頼みは_本人が承認すると_要求の承認を取り直さずに_作ってからマージする(world: World, place: str) -> None:
    world.board.write(ME, AGREED)
    world.outside.hooks["ci"] = lambda: _add(world, OTHER, place)
    world.assert_stopped(world.run(), "merge")
    world.approve()
    _assert_built_once(world, world.run())


def test_2_回目の承認では_前の承認からの差分だけを作る(world: World) -> None:
    world.board.write(OTHER, AGREED)
    world.run()
    world.approve()
    world.outside.hooks["ci"] = lambda: _add(world, OTHER, "受け入れ条件")
    world.assert_stopped(world.run(), "merge")
    world.approve()
    _assert_built_once(world, world.run())
    reason = _builds(world)[0].split("理由: ", 1)[1].split("\n\n", 1)[0]
    assert [line for line in reason.split("\n") if line.startswith(("+", "-"))] == [f"+{EXTRA}"]


@pytest.mark.parametrize("answers_late", [False, True])
def test_変更の承認の後に入った頼みは_作り直してから_変更の承認を取り直す(world: World, answers_late: bool) -> None:
    world.board.write(ME, AGREED)
    world.answer = SCOPE
    world.outside.required = "label"
    data = world.run()
    assert (data["status"], data["step"]) == ("waiting", "approve_merge")

    def answer() -> None:
        flow.answer(flow.Job.open(NUMBER, places.prepare("ndf-run", world.repo), world.repo, world.outside), True)

    answer()
    if answers_late:  # 承認の回答を読む前に、頼みが入っている
        _add(world, MATE, "受け入れ条件")
    else:
        world.outside.hooks["ci"] = lambda: _add(world, MATE, "受け入れ条件")
    data = world.run()
    assert (data["status"], data["step"], world.outside.hub.sent, world.asked()) == ("waiting", "approve_merge", 0, 2)
    answer()
    _assert_built_once(world, world.run())


def test_変更の承認を待つ間に入った頼みは_承認の前に作り直す(world: World) -> None:
    world.board.write(ME, AGREED)
    world.answer = SCOPE
    world.outside.required = "label"
    world.run()
    _add(world, MATE, "すること")
    data = world.run()
    assert (data["status"], data["step"], world.asked(), len(_builds(world))) == ("waiting", "approve_merge", 2, 1)


def test_取り入れた差分をスナップショットへ移す前に止まっても_続きで移し_要求の承認を聞かない(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.board.write(ME, AGREED)
    world.answer = SCOPE
    world.outside.hooks["ci"] = lambda: _add(world, MATE, "受け入れ条件")

    def cut(*_: Any) -> None:
        raise outside.Failed("章を書く前に落ちた")

    with monkeypatch.context() as patch:
        patch.setattr(world.board, "put_in_body", cut)
        data = world.run()
    assert (data["status"], data["step"]) == ("stopped", "merge") and MARKER in world.board.body(NUMBER)
    assert MARKER not in str(requirement_snapshot.snapshot_of(world.board.body(NUMBER)))
    _assert_built_once(world, world.run())
    assert MARKER in str(requirement_snapshot.snapshot_of(world.board.body(NUMBER)))


def test_章へ書いた後_記録の前に止まっても_同じ差分を重ねて移さない(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.board.write(ME, AGREED)
    world.answer = SCOPE
    world.outside.hooks["ci"] = lambda: _add(world, MATE, "受け入れ条件")
    write = world.board.put_in_body

    def cut(*args: Any) -> None:
        write(*args)
        raise outside.Failed("章を書いた後に落ちた")

    with monkeypatch.context() as patch:
        patch.setattr(world.board, "put_in_body", cut)
        assert world.run()["status"] == "stopped"
    _assert_built_once(world, world.run())
    assert str(requirement_snapshot.snapshot_of(world.board.body(NUMBER))).count(MARKER) == 1


@pytest.mark.parametrize("with_member", [False, True])
def test_本人が受け入れ条件の意味を変えたときは_取り入れた差分があっても_要求の承認を取り直す(world: World, with_member: bool) -> None:
    world.board.write(ME, AGREED)
    world.answer, world.outside.changed = SCOPE, "changed"

    def rewrite() -> None:
        if with_member:
            _add(world, MATE, "受け入れ条件")
        world.board.swap(ME, SECOND_ROW, "- [ ] 50 件まで出る")

    world.outside.hooks["check"] = rewrite
    data = world.run()
    assert len(world.outside.changes_asked) == 1 and world.outside.hub.sent == 0
    assert data["step"] == "review_criteria"
    kept = str(requirement_snapshot.snapshot_of(world.board.body(NUMBER)))
    assert "100 件まで出る" in kept and (MARKER in kept) == with_member


def test_守りが_Off_なら_証跡があっても作り直さず_スナップショットへも移さない(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NDF_FEATURE_ISSUE_APPROVAL", "0")
    world.board.write(ME, AGREED)
    world.outside.required = "label"
    world.run()
    flow.answer(flow.Job.open(NUMBER, places.prepare("ndf-run", world.repo), world.repo, world.outside), True)
    _add(world, MATE, "受け入れ条件")
    row = world.board.versions[-1]
    adopted = issue_trail.Adopted("body", issue_trail.version_digest("body", row[2]), MATE, NAMES[MATE], row[3])
    desk = issue_admission.Desk(world.board, world.repo, print)  # type: ignore[arg-type]
    trail = issue_admission.make_trail(desk, NUMBER, "adopted", "within_scope", (), datetime.now(UTC), adopted=(adopted,))
    world.board.comment(NUMBER, issue_trail.trail_comment(trail))
    data = world.run()
    # この変更の前と同じく、意味が変わったかを AI に聞き、変更の承認の後は作り直さない
    assert (data["status"], world.asked(), len(world.outside.changes_asked)) == ("done", 1, 1)
    assert MARKER not in str(requirement_snapshot.snapshot_of(world.board.body(NUMBER)))
    assert issue_gate.BUILT not in data and requirement_snapshot.MOVED not in data


# --- 守りを入れた時に開発中だったもの ---


def _begun_before(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    """守りが Off の間に、マージの直前まで進めて止める。"""
    monkeypatch.setenv("NDF_FEATURE_ISSUE_APPROVAL", "0")

    def lost() -> None:
        raise outside.Failed("CI が終わらない")

    world.outside.hooks["ci"] = lost
    data = world.run()
    assert (data["status"], data["step"]) == ("stopped", "merge") and record.ISSUE_APPROVAL not in data
    monkeypatch.delenv("NDF_FEATURE_ISSUE_APPROVAL")


def test_守りの前から開発中の他人の_Issue_は_書き換えが無ければ最後まで進む(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.board.write(OTHER, BODY)
    _begun_before(world, monkeypatch)
    data = world.run()
    assert data["status"] == "done" and data[record.ISSUE_APPROVAL][record.SINCE] is not None
    assert (world.checked, world.asked()) == ([], 1)


def test_守りの前から開発中でも_その後に他人が頼みを変えれば止まる(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.board.write(OTHER, BODY)
    _begun_before(world, monkeypatch)
    later = datetime.now(UTC) + timedelta(minutes=5)
    world.outside.hooks["ci"] = lambda: world.board.write(OTHER, ADDED, at=later)
    world.assert_stopped(world.run(), "merge")
    assert len(world.questions()) == 1
    (subject,) = world.checked
    assert subject.before == (TITLE, BODY)


def test_守りを入れた後に始めた実行には_始めから守るマーカーが付く(world: World) -> None:
    world.board.write(ME, BODY)
    assert world.run()[record.ISSUE_APPROVAL] == {record.SINCE: None}


# --- 口を置く条件と、機械が読む行 ---


def test_守りが_Off_なら_確かめずに今の題と本文を使う(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NDF_FEATURE_ISSUE_APPROVAL", "0")
    world.board.write(OTHER, ADDED)
    data = world.run()
    assert data["status"] == "done" and MARKER in world.outside.prompts[0]
    assert (world.checked, world.outside.gates, record.ISSUE_APPROVAL in data) == ([], {}, False)


def test_機械が読む行は_今の本文でなく基準の本文から読む(world: World) -> None:
    world.board.write(ME, BODY)
    world.board.write(OTHER, ADDED)
    job = flow.Job.open(NUMBER, places.prepare("ndf-run", world.repo), world.repo, world.outside)
    issue_gate.put_gate(job)
    read: list[Optional[str]] = []
    world.board.approval_required = lambda _number, body: read.append(body)  # type: ignore[attr-defined]
    Outside.approval_required(world.outside, NUMBER)
    assert read == [BODY] and world.checked == []


def test_接続の切れは_承認の止まりにせず_待って続けられるようにそのまま上げる(world: World) -> None:
    world.board.write(ME, BODY)
    job = flow.Job.open(NUMBER, places.prepare("ndf-run", world.repo), world.repo, world.outside)
    issue_gate.put_gate(job)
    lost = GitHubError("つながらない")
    lost.unreached = True

    def cut(_number: int, texts: bool) -> Any:
        raise lost

    world.board.authorship = cut  # type: ignore[method-assign]
    for read in (world.outside.issue_for_ai, world.outside.issue):
        with pytest.raises(GitHubError):
            read(NUMBER)
    lost.unreached = False
    with pytest.raises(NotAdmitted):
        world.outside.issue_for_ai(NUMBER)
