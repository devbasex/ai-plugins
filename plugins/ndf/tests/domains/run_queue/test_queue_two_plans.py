"""同じリポジトリの 2 つの計画のうち、Issue を受け持つ 1 つだけが人へ質問・承認の依頼・人の作業の頼みを出し、届いた回答はもう一方の会話へも
知らせる（#7902・#7853）。前のバージョンの計画が混ざれば、その Issue に手を出さずに知らせる。

保存先は bare のリポジトリで、2 つの計画はそれぞれの clone で表す。Issue の本文は 2 つの計画が共有する。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import git_sandbox
import pytest
from ndf.adapters import git
from ndf.contracts import limits
from ndf.core import places
from ndf.domains.ask import files, store
from ndf.domains.queue import (
    ask_overlap,
    decisions,
    events,
    issue_rows,
    notices,
    observe,
    owned,
    owner_world,
    replies,
    shape,
)
from ndf.domains.run import lock, old_asks, owners, plan_identity, ref_notes

from .test_queue_ask_draft import Tracker
from .test_queue_decisions import World as DecisionWorld
from .test_queue_decisions import _cycle
from .test_queue_plan import MATERIAL

T0 = datetime(2026, 12, 31, 12, tzinfo=timezone.utc)
SILENT = timedelta(seconds=limits.value(owners.LIMIT, "seconds"))
ROW = "decide: 設計の承認: https://github.com/o/r/pull/7"
BODY = f"本文\n\n## 着手の条件\n\n- {ROW}\n"
HUMAN = "本文\n\n## 着手の条件\n\n- human: 実機で開く\n"
NOTE = "直す所は 3 つ。表の列を減らす。\n章を分ける。例を足す"
NUMBER = 123


class World(owner_world.OwnerOps, DecisionWorld):
    """受け持ちに本物の git ref を使う外の口。"""

    def __init__(self, issues: Tracker) -> None:
        super().__init__(BODY)
        self.issues, self._books = issues, {}
        self.written_answer = lambda main, number, condition: ask_overlap.answer_in(self.issues.body(number), condition)

    def _git(self, main: str) -> git.Git:
        return git.Git(Path(main))

    def _issues(self, main: str) -> Any:
        return self.issues

    def _open_rows(self, main: str, issues: Any) -> list[dict[str, Any]]:
        return [{"number": NUMBER}]

    def settled_reason(self, main: str, question: dict[str, Any]) -> Optional[str]:  # noqa: F811
        number = question["decide"]["issue"]
        return ask_overlap.settled_reason(question, self.issues.is_closed(number), self.issues.body(number))


class Plan:
    """clone 1 つの計画。"""

    def __init__(self, repo: Path, issues: Tracker, machine: str, patch: pytest.MonkeyPatch) -> None:
        self.main, self.world, self.machine, self.patch = repo, World(issues), machine, patch
        self.entry: dict[str, Any] = {**shape.new_entry(), "authors": "all"}
        self.state: dict[str, Any] = {**shape.initial(), "repos": {str(repo): self.entry}}

    def at(self, after: timedelta) -> None:
        now = T0 + after
        self.patch.setenv(lock.MACHINE_ENV, self.machine)
        self.patch.setattr(owners, "_now", lambda: now)
        self.patch.setattr(owner_world, "datetime", SimpleNamespace(now=lambda _tz: now))

    def read(self, after: timedelta = timedelta(0)) -> None:
        """受け持ちを読む。"""
        self.at(after)
        owned.observe_owned(self.world, str(self.main), self.entry, owned.keep_previous)

    def ask(self, after: timedelta = timedelta(0)) -> None:
        """質問を出し、人へ知らせる。"""
        self.at(after)
        self.world.tend_owners(str(self.main), (), ())
        _cycle(self.world, self.main, self.entry)
        observe.drop_settled(self.world, str(self.main), self.entry)  # type: ignore[arg-type]
        notices.notify_people(self.world, self.state, None)  # type: ignore[arg-type]

    def cycle(self, after: timedelta = timedelta(0)) -> None:
        self.read(after)
        self.ask(after)

    def questions(self, state: str) -> list[dict[str, Any]]:
        return [q for q in decisions._all_questions(str(self.main)) if q["state"] == state]

    def answer(self, option: str, note: Optional[str], by: str = "オーナー") -> None:
        (asked,) = self.questions(files.WAITING)
        store.settle(places.prepare("ndf-ask", self.main), asked["id"], files.ANSWERED, {"option": option, "note": note, "by": by})

    def told(self) -> list[dict[str, Any]]:
        """この周に会話へ知らせた、ほかの計画に届いた回答。"""
        state = {**shape.initial(), "repos": {str(self.main): self.entry}}
        replies._note_elsewhere(state, str(self.main), self.entry)
        return [e[replies.KEY] for e in events.events_of(state)]

    def shown(self) -> list[tuple[Any, ...]]:
        return [tuple(r) for r in issue_rows.issue_rows(self.entry, decisions.asked(str(self.main)))]

    @property
    def sent(self) -> list[str]:
        return [text for _, text in self.world.notices]


@pytest.fixture
def issues() -> Tracker:
    return Tracker(BODY)


@pytest.fixture
def plans(tmp_path: Path, issues: Tracker, monkeypatch: pytest.MonkeyPatch) -> tuple[Plan, Plan]:
    monkeypatch.setattr(owner_world, "is_issue_closed", lambda tracker, n: tracker.is_closed(n))
    git_sandbox.sh(tmp_path, "init", "-q", "--bare", "origin.git")
    for name in ("one", "two"):
        git_sandbox.sh(tmp_path, "clone", "-q", "origin.git", name)
    return Plan(tmp_path / "one", issues, "pc-a", monkeypatch), Plan(tmp_path / "two", issues, "pc-b", monkeypatch)


def _put_old(plan: Plan, machine: str, until: datetime) -> str:
    """前のバージョンの計画が書いた、人へ聞いている行の記録を置く。"""
    g = git.Git(plan.main)
    body = json.dumps({f"{NUMBER}:0123456789abcdef": ["feed", machine, until.isoformat()]})
    sha = ref_notes.commit_note(g, f"ndf asks 1\n{body}", None)
    assert ref_notes.push_note(g, "origin", old_asks.REF, sha, "").returncode == 0
    return sha


def _old_sha(plan: Plan) -> Optional[str]:
    note = ref_notes.fetch_notes(git.Git(plan.main), "origin", old_asks.REF).get("")
    return None if note is None else note.sha


# --- 受け持つ計画だけが出す ---------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["decide", "approval", "ask", "human"])
def test_2_つの計画が同じ時に出そうとしても_受け持てた計画だけが人へ出す(plans: tuple[Plan, Plan], issues: Tracker, kind: str) -> None:
    one, two = plans
    issues.bodies[NUMBER] = {"decide": BODY, "human": HUMAN}.get(kind, "本文")
    for plan in plans:
        if kind == "approval":
            plan.entry[shape.APPROVALS] = [{"issue": NUMBER, "question": "出してよいか", "approval": MATERIAL}]
        if kind == "ask":
            plan.entry["asks"] = [{"issue": NUMBER, "why": "scope", "question": "どちらにするか"}]
        plan.world.waiting_rows = (  # type: ignore[method-assign]
            plan.world.waiting_rows if kind in ("decide", "human") else lambda _main: []
        )
    one.read()
    two.read()  # どちらも、だれも受け持っていないと読んだ後に出す
    one.ask()
    two.ask()
    if kind == "decide":
        assert len(one.questions(files.WAITING)) == 1
    else:
        assert len(one.sent) == 1
    assert two.questions(files.WAITING) == [] and two.sent == []
    assert two.shown() == [(shape.OWNED, NUMBER, "pc-a の計画が受け持っている")]


def test_人の作業は_受け持ちを確かめられない間は頼まず_確かめられた周で頼む(plans: tuple[Plan, Plan], issues: Tracker) -> None:
    one, _ = plans
    issues.bodies[NUMBER] = HUMAN
    with pytest.MonkeyPatch.context() as broken:
        broken.setattr(one.world, "take_owner", lambda _main, _number: owner_world.Taken(False), raising=False)
        one.cycle()
    assert one.sent == [] and [row[0] for row in one.shown()] == ["waiting_on"]
    one.cycle()
    assert len(one.sent) == 1 and [row[0] for row in one.shown()] == ["human_work"]


def test_受け持つ計画が動いていれば_長く待っても_もう一方は聞かず_止まれば引き継いで聞く(plans: tuple[Plan, Plan]) -> None:
    one, two = plans
    one.cycle()
    one.cycle(SILENT * 0.6)
    two.cycle(SILENT * 1.5)
    assert two.questions(files.WAITING) == [] and len(one.questions(files.WAITING)) == 1
    two.cycle(SILENT * 1.6)
    assert len(two.questions(files.WAITING)) == 1
    one.cycle(SILENT * 1.7)
    assert one.questions(files.WAITING) == [] and len(one.questions(files.RETRACTED)) == 1


def test_受け持った後の周は_GitHub_を_1_回だけ読み_何も書かない(plans: tuple[Plan, Plan], monkeypatch: pytest.MonkeyPatch) -> None:
    one, _ = plans
    one.cycle()
    calls: list[str] = []
    for name in ("fetch_all", "push_changes"):
        real = getattr(ref_notes, name)
        monkeypatch.setattr(ref_notes, name, lambda *args, _name=name, _real=real, **more: (calls.append(_name), _real(*args, **more))[1])
    one.cycle()
    assert calls == ["fetch_all"]


# --- ほかの計画に届いた回答 ---------------------------------------------------------------------


def test_待っていた計画は_聞いた計画に届いた回答の全文を_1_回だけ会話へ知らせる(plans: tuple[Plan, Plan]) -> None:
    one, two = plans
    one.cycle()
    two.cycle()
    one.answer(decisions.CHANGE, NOTE)
    one.cycle()
    two.cycle()
    (told,) = two.told()
    assert (told["option"], told["note"], told["by"]) == (decisions.CHANGE, " ".join(NOTE.split()), "オーナー")
    two.cycle()
    assert two.told() == [] and two.questions(files.WAITING) == [] and one.told() == []


def test_取り合いに負けた周の後に回答が写っても_会話へ知らせる(plans: tuple[Plan, Plan]) -> None:
    one, two = plans
    two.read()
    one.cycle()
    two.ask()
    one.answer(decisions.APPROVE, None)
    one.cycle()
    two.cycle()
    assert [t["option"] for t in two.told()] == [decisions.APPROVE]


def test_この計画に届いていた回答は_引き継がれた後に写しても_ほかの計画の回答として知らせない(plans: tuple[Plan, Plan]) -> None:
    one, two = plans
    one.cycle()
    one.answer(decisions.APPROVE, None)
    two.cycle(SILENT)
    one.cycle(SILENT)
    one.cycle(SILENT)
    assert one.told() == []


def test_写った回答を読めなければ_次の周で読み直して知らせる(plans: tuple[Plan, Plan]) -> None:
    one, two = plans
    one.cycle()
    two.cycle()
    one.answer(decisions.APPROVE, None)
    one.cycle()

    def broken(*_: Any) -> Any:
        raise RuntimeError("接続できない")

    works, two.world.written_answer = two.world.written_answer, broken
    two.cycle()
    assert two.told() == []
    two.world.written_answer = works
    two.cycle()
    assert len(two.told()) == 1


def test_前の回の回答は_聞き直している行の回答と読まない() -> None:
    old = f"{BODY}\n## 進行\n\n- 変更要求: {ROW}（オーナー・2026-12-30T00:00:00+00:00） 古い直し\n"
    assert ask_overlap.answer_in(old, ROW) is None


# --- 前のバージョンの計画 -----------------------------------------------------------------------


def test_前のバージョンの計画が聞いている_Issue_は_受け持たず聞かず_期限が切れれば聞いて記録を消す(plans: tuple[Plan, Plan]) -> None:
    one, _ = plans
    sha = _put_old(one, "pc-old", T0 + SILENT)
    one.cycle()
    assert one.questions(files.WAITING) == [] and NUMBER not in one.world._books.get(str(one.main), SimpleNamespace(owners={})).owners
    assert one.shown() == [(shape.OWNED, NUMBER, "pc-old の前のバージョンの計画が人へ聞いている")]
    assert _old_sha(one) == sha  # 期限内の行がある間は、延ばしも書き足しもせずに残す
    one.cycle(SILENT)
    assert len(one.questions(files.WAITING)) == 1 and _old_sha(one) is None


def test_更新する前の自分が書いた質問の記録では_止まらない(plans: tuple[Plan, Plan]) -> None:
    one, _ = plans
    sha = _put_old(one, "pc-a", T0 + SILENT)
    one.cycle()
    assert len(one.questions(files.WAITING)) == 1 and one.sent == [] and _old_sha(one) == sha


@pytest.mark.parametrize(("asking", "doing"), [(True, "聞いている"), (False, "流している")])
def test_受け持つ_Issue_を前のバージョンの計画が使えば_Issue_ごとに_1_回だけ更新を促す(
    plans: tuple[Plan, Plan], asking: bool, doing: str
) -> None:
    one, _ = plans
    one.cycle()
    if asking:
        _put_old(one, "pc-old", T0 + SILENT)
    else:
        assert lock.take_lock(git.Git(one.main), "origin", NUMBER, "pc-old", T0).lock is not None
    text = f"pc-old の前のバージョンの計画が #{NUMBER} を{doing}。pc-old の NDF を更新する"
    one.cycle()
    one.cycle()
    assert one.sent == [text] and text in [row[2] for row in one.shown()]
    one.cycle(SILENT * 1.5)  # 使い終わった
    assert text not in [row[2] for row in one.shown()]
    if not asking:
        lock.take_lock(git.Git(one.main), "origin", NUMBER, "pc-old", T0 + SILENT * 1.5)
        one.cycle(SILENT * 1.5)
    assert one.sent == [text]


def test_今のバージョンの計画が流している_Issue_では_更新を促さない(plans: tuple[Plan, Plan]) -> None:
    one, _ = plans
    one.cycle()
    lock.take_lock(git.Git(one.main), "origin", NUMBER, "pc-b", T0, mark=lock.Mark(plan="bbbb"))
    one.cycle()
    assert one.sent == [] and one.entry[shape.OLD_PLANS] == []


# --- --status に出す文 --------------------------------------------------------------------------


@pytest.mark.parametrize("same_machine", [True, False])
def test_止まっている_Issue_に引き継げる時刻を_同じ名前のマシンに識別値の先頭を添える(plans: tuple[Plan, Plan], same_machine: bool) -> None:
    one, two = plans
    two.machine = "pc-a" if same_machine else "pc-b"
    one.cycle()
    g = git.Git(one.main)
    assert owners.set_idle(g, "origin", owners.read_owners(g, "origin").owners[NUMBER], lock.iso(T0))
    two.cycle()
    name = f"pc-a（識別値 {plan_identity.current(one.main).id[:4]}）" if same_machine else "pc-a"
    assert two.shown() == [
        (shape.OWNED, NUMBER, f"{name} の計画が受け持っている（12:00 UTC から進んでいない。14:00 UTC の後に引き継げる）")
    ]
