"""ほかの計画が受け持つ Issue を、スーパーバイザーが始めず・続けず・聞かず、`--status` には受け持つマシンだけを出す（#7877）。

外の口は偽物で、受け持ちを読み書きする口（`OwnerOps`）だけは bare のリポジトリに本物の ref を書く。"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from typing import Any, Optional

import git_sandbox
import pytest
from ndf.adapters import git
from ndf.contracts import limits
from ndf.core import places
from ndf.domains.ask import files, store
from ndf.domains.queue import decisions, earlier_asks, issue_rows, observe, owned, owner_world, plan, referee, shape, starts, verify_run
from ndf.domains.run import lock, owners, plan_identity, report

from .test_queue_decisions import BODY, Issues, _cycle
from .test_queue_decisions import World as DecisionWorld
from .test_queue_plan import MAIN, MATERIAL, WAITING, Fake, _close, _quick_rest, answer  # noqa: F401 自動で使う fixture も持ち込む

OTHER = plan_identity.Plan("bbbb", "pc-b")
SILENT = timedelta(seconds=limits.value(owners.LIMIT, "seconds"))
ROWS = ("queue", "running", shape.AGAIN, "stuck", "asks", shape.APPROVALS, shape.ANSWERS, shape.CONTINUES, shape.WAITS)


def _shared(others: dict[int, str]) -> owner_world.Shared:
    return owner_world.Shared({n: owners.Holder(machine, owners.held_text(machine)) for n, machine in others.items()})


class Owned(Fake):
    """`others` はほかの計画が受け持つ Issue → マシンの名前。`unread` なら受け持ちを読めない。"""

    def __init__(self, answers: list[dict[str, Any]], others: Optional[dict[int, str]] = None) -> None:
        super().__init__(answers)
        self.others, self.unread = others or {}, False
        self.notes: list[tuple[int, str]] = []

    def owners(self, main: str) -> owner_world.Shared:
        if self.unread:
            raise lock.LockError("保存先に届かない")
        return _shared(self.others)

    def note_progress(self, main: str, number: int, line: str) -> None:
        self.notes.append((number, line))


@contextmanager
def _keeping(_reason: str) -> Iterator[None]:
    yield


def _launched(world: Fake) -> list[int]:
    return [c[1] for c in world.calls if c[0] in ("launch", "resume")]


def _entry(state: dict[str, Any]) -> dict[str, Any]:
    return state["repos"][MAIN]


def _shown(entry: dict[str, Any]) -> list[tuple[Any, ...]]:
    return [tuple(row) for row in issue_rows.issue_rows(entry, {})]


# --- 始めない・続けない ----------------------------------------------------------------------


def test_ほかの計画が受け持つ_Issue_は始めず_受け持ちが終われば始める(tmp_path: Path) -> None:
    world = Owned([answer(queue=[1, 2])], {1: "pc-b"})
    entry = _entry(plan.turn(tmp_path / "q", world, [MAIN]))
    assert _launched(world) == [2]
    assert (shape.OWNED, 1, "pc-b の計画が受け持っている") in _shown(entry)
    world.others = {}
    plan.turn(tmp_path / "q", world)
    assert _launched(world) == [2, 1]


def test_受け持ちを読めない周は_新しい_Issue_を始めない(tmp_path: Path) -> None:
    world = Owned([answer(queue=[1])])
    world.unread = True
    entry = _entry(plan.turn(tmp_path / "q", world, [MAIN]))
    assert _launched(world) == [] and entry["queue"] == [1]
    world.unread = False
    plan.turn(tmp_path / "q", world)
    assert _launched(world) == [1]


@pytest.mark.parametrize(
    "state", [WAITING, ("stopped", "lock", "ロックを延ばせない"), ("lost", "check", None)], ids=["承認待ち", "止まり", "消えた"]
)
def test_流している間に引き継がれた_Issue_は_承認も失敗も出さず_続きも流さない(state: tuple[Any, ...]) -> None:
    world, entry = Owned([], {1: "pc-b"}), {**shape.new_entry(), "authors": "all", "running": [1]}
    world.states[1] = state
    observe.observe_repo(world, MAIN, entry, None)  # type: ignore[arg-type]
    assert (entry["running"], entry[shape.APPROVALS], entry["stuck"], entry["queue"]) == ([], [], [], [])
    assert _shown(entry) == [(shape.OWNED, 1, "pc-b の計画が受け持っている")]
    assert starts.plan_starts({**shape.initial(), "repos": {MAIN: entry}}, world, False) == []  # type: ignore[arg-type]
    world.others, world.states = {}, {}
    observe.observe_repo(world, MAIN, entry, None)  # type: ignore[arg-type]
    assert entry["queue"] == [1]  # 受け持ちが終われば候補へ戻る


def _full_entry() -> dict[str, Any]:
    """Issue 1 が、計画の項目のどれにも載っている計画。"""
    entry = shape.new_entry()
    entry.update(queue=[1, 2], running=[1, 3], stuck=[{"issue": 1, "step": "check", "reason": "x"}])
    entry[shape.AGAIN] = [1]
    entry["asks"] = [{"issue": 1, "question": "どちら"}, {"issue": 2, "question": "どちら"}]
    entry[shape.APPROVALS] = [{"issue": 1, "material": MATERIAL}]
    entry[shape.ANSWERS] = [{"issue": 1, "approved": False, "reason": "表を直す"}]
    entry[shape.CONTINUES] = [{"issue": 1, "reason": "残り 1 件"}]
    entry[shape.WAITS] = [{"issue": 1, "awaiting": []}]
    return entry


def test_引き継がれた_Issue_は_続き_質問_人の作業のどれからも外れ_届いた回答は_Issue_に写す() -> None:
    world, entry = Owned([], {1: "pc-b"}), _full_entry()
    owned.observe_owned(world, MAIN, entry, _keeping)
    left = {key: [r if isinstance(r, int) else r["issue"] for r in entry[key]] for key in ROWS}
    assert left == {**dict.fromkeys(ROWS, []), "queue": [2], "running": [3], "asks": [2]}
    ((number, line),) = world.notes
    assert number == 1 and "却下した: 表を直す" in line


def test_届いた回答を_Issue_に写せなければ_次の周で写すまで残す() -> None:
    world, entry = Owned([], {1: "pc-b"}), _full_entry()
    world.note_progress = lambda *_: (_ for _ in ()).throw(RuntimeError("届かない"))  # type: ignore[method-assign]
    owned.observe_owned(world, MAIN, entry, observe._keep_previous)
    assert [r["issue"] for r in entry[shape.ANSWERS]] == [1]


def test_引き継がれても_まだ動いている_ndf_run_は_止まるまで計画に残す() -> None:
    world, entry = Owned([], {3: "pc-b"}), _full_entry()
    owned.observe_owned(world, MAIN, entry, _keeping)
    assert 3 in entry["running"]


def test_現状固定_引き継がれた_Issue_は_残りの項目からも外れ_ほかの_Issue_と届いた回答と作業場所の知らせは残る() -> None:
    """NOTE: 現状固定。期待値は仕様からでなく、#7925 の時点のコードの出力から取った。"""
    world, entry = Owned([], {1: "pc-b"}), shape.new_entry()
    numbers, rows = (shape.PATROL, shape.CUT, shape.UNBLOCK), (shape.VERIFYING, shape.UNAPPROVED, shape.LOST_RUNS)
    entry.update({**{key: [1, 2] for key in numbers}, **{key: [{"issue": 1}, {"issue": 2}] for key in rows}})
    replied = {"issue": 1, "question": "どちら", earlier_asks.REPLY: {"option": 1}}
    entry["asks"] = [{"issue": 1, "question": "どちら"}, replied]
    entry[shape.ESCALATED] = [{"issue": n, "kind": kind} for n in (1, 2) for kind in (referee.STUCK_KIND, referee.WORKTREE_KIND)]
    owned.observe_owned(world, MAIN, entry, _keeping)
    assert {key: entry[key] for key in numbers} == dict.fromkeys(numbers, [2])
    assert {key: entry[key] for key in rows} == dict.fromkeys(rows, [{"issue": 2}])
    assert entry["asks"] == [replied]
    assert [(e["issue"], e["kind"]) for e in entry[shape.ESCALATED]] == [
        (1, referee.WORKTREE_KIND),
        (2, referee.STUCK_KIND),
        (2, referee.WORKTREE_KIND),
    ]


# --- 人への質問 ----------------------------------------------------------------------------


class Asking(DecisionWorld):
    """条件待ちの Issue 123 に決めることの行がある外の口。"""

    def __init__(self) -> None:
        super().__init__(BODY)
        self.others, self.taken = dict[int, str](), list[int]()
        self.can_take = True

    def owners(self, main: str) -> owner_world.Shared:
        return _shared(self.others)

    def take_owner(self, main: str, number: int) -> owner_world.Taken:
        self.taken.append(number)
        return owner_world.Taken(self.can_take)

    def note_progress(self, main: str, number: int, line: str) -> None: ...


def _asking(world: Asking, main: Path, entry: dict[str, Any]) -> None:
    owned.observe_owned(world, str(main), entry, _keeping)
    _cycle(world, main, entry)


@pytest.fixture
def entry() -> dict[str, Any]:
    return {**shape.new_entry(), "authors": "all"}


def _states(main: Path) -> list[str]:
    return [q["state"] for q in decisions._all_questions(str(main))]


def test_ほかの計画が受け持つ_Issue_の決めることは_人へ聞かない(tmp_path: Path, entry: dict[str, Any]) -> None:
    world = Asking()
    world.others = {123: "pc-b"}
    _asking(world, tmp_path, entry)
    assert _states(tmp_path) == [] and entry[shape.WAITS] == []


def test_引き継がれた_Issue_の回答の無い質問は_受け持つマシンを理由に取り下げる(tmp_path: Path, entry: dict[str, Any]) -> None:
    world = Asking()
    _asking(world, tmp_path, entry)
    assert _states(tmp_path) == [files.WAITING]
    world.others = {123: "pc-b"}
    _asking(world, tmp_path, entry)
    (question,) = decisions._all_questions(str(tmp_path))
    assert (question["state"], question["retracted"]["reason"]) == (files.RETRACTED, "pc-b の計画が受け持っている")


def test_引き継がれる前に届いた回答は_取り下げずに_Issue_に写す(tmp_path: Path, entry: dict[str, Any]) -> None:
    world = Asking()
    _asking(world, tmp_path, entry)
    (asked,) = decisions.asked(str(tmp_path)).values()
    store.settle(places.prepare("ndf-ask", tmp_path), asked["id"], files.ANSWERED, {"option": decisions.APPROVE, "note": None, "by": "人"})
    before = world.issues.bodies[123]
    world.others = {123: "pc-b"}
    _asking(world, tmp_path, entry)
    assert world.issues.bodies[123] != before and files.RETRACTED not in _states(tmp_path)


@pytest.mark.parametrize("can_take", [True, False])
def test_Issue_は_受け持てたときだけ人へ聞く(tmp_path: Path, entry: dict[str, Any], can_take: bool) -> None:
    world = Asking()
    world.can_take = can_take
    _asking(world, tmp_path, entry)
    assert world.taken == [123] and _states(tmp_path) == ([files.WAITING] if can_take else [])


# --- 理由なく進まない Issue ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("rows", "asked", "idle"),
    [
        ({"stuck": [{"issue": 1}]}, (), {1}),
        ({"queue": [1]}, (), {1}),
        ({"running": [1], shape.AGAIN: [1]}, (), {1}),
        ({"running": [1]}, (), set()),
        ({"stuck": [{"issue": 1}]}, (1,), set()),
        ({"stuck": [{"issue": 1}], "asks": [{"issue": 1}]}, (), set()),
        ({"running": [1], shape.APPROVALS: [{"issue": 1}]}, (), set()),
        ({"queue": [1], "blocked": [1]}, (), set()),
        ({"queue": [1], shape.PERSON_HOLDS: [{"issue": 1, "queued": False}]}, (), set()),
    ],
    ids=[
        "失敗で止まった",
        "始めた後にキューへ戻った",
        "続きの起動を待つ",
        "動いている",
        "質問中",
        "人に聞いた",
        "承認待ち",
        "依存待ち",
        "人の保留",
    ],
)
def test_待つ理由の無い止まりだけを_進まない_Issue_とみなす(rows: dict[str, Any], asked: tuple[int, ...], idle: set[int]) -> None:
    assert owned.idle_issues({**shape.new_entry(), **rows}, asked) == idle


def _time(step: str, start: int, end: Optional[int], ok: bool) -> dict[str, Any]:
    at = "2026-12-14T{:02}:00:00+00:00".format
    return {"step": step, "start": at(start), "end": None if end is None else at(end), "ok": ok}


@pytest.mark.parametrize(
    ("after", "past"),
    [
        ([], False),
        ([_time("implement", 4, 5, True), _time("check", 5, None, False)], False),
        ([_time("implement", 4, 5, True), _time("check", 5, 6, False)], False),
        ([_time("check", 5, 6, True)], True),
    ],
    ids=["流し直していない", "止まった工程の途中", "同じ工程でまた落ちた", "止まった工程を終えた"],
)
def test_流し直しただけでは進んだとみなさず_止まった工程を終えたら進んだとみなす(after: list[dict[str, Any]], past: bool) -> None:
    times = [_time("implement", 1, 2, True), _time("check", 2, 3, False), *after]
    assert owner_world.got_past(times, "2026-12-14T03:30:00+00:00") is past


# --- 受け持ちを読み書きする口 ------------------------------------------------------------------


class Tracker(Issues):
    def append(self, number: int, section: str) -> None:
        self.bodies[number] += section


class Ops(owner_world.OwnerOps):
    """本物の ref を書く口。Issue の開閉だけは偽の管理先が持つ。"""

    def __init__(self, main: Path) -> None:
        self.main, self._books, self.issues = str(main), {}, Tracker(BODY)

    def _git(self, main: str) -> git.Git:
        return git.Git(Path(main))

    def _run_folder(self, main: str) -> Path:
        return Path(main) / "runs"

    def _issues(self, main: str) -> Any:
        return self.issues

    def _open_rows(self, main: str, issues: Any) -> list[dict[str, Any]]:
        return [{"number": n} for n in (7, 8, 9) if n not in issues.closed]

    def book(self) -> owners.Book:
        return owners.read_owners(self._git(self.main), "origin")

    def take(self, number: int, who: plan_identity.Plan, ago: timedelta = timedelta(0)) -> None:
        assert owners.claim_issue(self._git(self.main), "origin", number, who, owners._now() - ago).mine

    def cycle(self, idle: tuple[int, ...] = (), running: tuple[int, ...] = ()) -> owner_world.Shared:
        found = self.owners(self.main)
        self.tend_owners(self.main, idle, running)
        return found


@pytest.fixture
def ops(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Ops:
    git_sandbox.sh(tmp_path, "init", "-q", "--bare", "origin.git")
    git_sandbox.sh(tmp_path, "clone", "-q", "origin.git", "clone")
    made = Ops(tmp_path / "clone")
    monkeypatch.setattr(owner_world, "is_issue_closed", lambda issues, n: n in issues.closed)
    return made


def _me(ops: Ops) -> plan_identity.Plan:
    return plan_identity.current(Path(ops.main))


def test_受け持つ_Issue_を_ほかの計画が進めるものと自分のものに分け_引き継げるものはどちらにも入れない(ops: Ops) -> None:
    ops.take(7, OTHER)
    ops.take(8, OTHER, SILENT)
    ops.take(9, _me(ops))
    assert ops.cycle() == owner_world.Shared({7: owners.Holder("pc-b", "pc-b の計画が受け持っている")}, {9})


def test_周ごとに_動いていることを知らせ_書き込みは受け持つ_Issue_の数で増えない(ops: Ops, monkeypatch: pytest.MonkeyPatch) -> None:
    for number in (7, 8, 9):
        ops.take(number, _me(ops))
    pushed: list[int] = []
    real = owners.ref_notes.push_changes
    monkeypatch.setattr(owners.ref_notes, "push_changes", lambda g, r, c, atomic: (pushed.append(len(c)), real(g, r, c, atomic))[1])
    ops.cycle()
    ops.cycle()  # 間隔の中なので書かない
    assert pushed == [1] and _me(ops).id in ops.book().plans


def test_進まない時刻を書き_待つ理由ができれば消し_動いただけでは消さない(ops: Ops, monkeypatch: pytest.MonkeyPatch) -> None:
    ops.take(7, _me(ops))
    ops.cycle(idle=(7,))
    since = ops.book().owners[7].idle_since
    assert since is not None
    monkeypatch.setattr(report, "issue_records", lambda folder, numbers: [])
    ops.cycle(running=(7,))
    assert ops.book().owners[7].idle_since == since
    ops.cycle()
    assert ops.book().owners[7].idle_since is None


def test_現状固定_止まった工程を終えた_Issue_だけ_時計を消し_同じ周に別の_Issue_の時計を始める(
    ops: Ops, monkeypatch: pytest.MonkeyPatch
) -> None:
    """NOTE: 現状固定。期待値は仕様からでなく、#7925 の時点のコードの出力から取った。"""
    for number in (7, 8, 9):
        ops.take(number, _me(ops))
    ops.cycle(idle=(7, 8))
    since = ops.book().owners[8].idle_since
    later = lock.iso(owners._now() + timedelta(minutes=1))
    done = {"step": "check", "start": later, "end": later, "ok": True}
    looked: list[list[int]] = []

    def records(folder: Path, numbers: list[int]) -> list[dict[str, Any]]:
        looked.append(sorted(numbers))
        return [{"issue": 7, "times": [done]}, {"issue": 8, "times": [{**done, "ok": False}]}]

    monkeypatch.setattr(report, "issue_records", records)
    ops.cycle(idle=(9,), running=(7, 8, 9))
    found = ops.book().owners
    assert looked == [[7, 8]]
    assert (found[7].idle_since, found[8].idle_since, found[9].idle_since is not None) == (None, since, True)


def test_現状固定_この周に受け持ちを読めていなければ_計画の生存も時計も書かない(ops: Ops) -> None:
    """NOTE: 現状固定。期待値は仕様からでなく、#7925 の時点のコードの出力から取った。"""
    ops.take(7, _me(ops))
    before = ops.book()
    ops.tend_owners(ops.main, (7,), ())
    assert ops.book() == before


def test_閉じた_Issue_の受け持ちを消し_動いているほかの計画の分は残す(ops: Ops) -> None:
    ops.take(7, _me(ops))
    ops.take(8, OTHER, SILENT)
    ops.take(9, OTHER)
    ops.issues.closed.extend([7, 8, 9])
    ops.cycle()
    assert set(ops.book().owners) == {9}


def test_前の計画が止まった_Issue_を引き継ぐと_本文に書き_動いている計画の分は引き継がない(ops: Ops) -> None:
    ops.issues.bodies[7] = "本文"
    ops.take(7, OTHER, SILENT)
    ops.take(8, OTHER)
    assert ops.take_owner(ops.main, 7).mine and not ops.take_owner(ops.main, 8).mine
    assert ops.book().owners[7].plan == _me(ops).id and "pc-b" in ops.issues.bodies[7]


def test_ndf_verify_は_ほかの計画が受け持つ確かめを流さず_流せるものは先に受け持つ(ops: Ops) -> None:
    ops.take(7, OTHER)
    assert verify_run.not_owned_reason(Path(ops.main), 7) == "pc-b の計画が受け持っている"
    assert verify_run.not_owned_reason(Path(ops.main), 8) is None
    assert ops.book().owners[8].plan == _me(ops).id


def test_どの計画が受け持つか確かめられなければ_確かめを流さない(ops: Ops, tmp_path: Path) -> None:
    git_sandbox.sh(Path(ops.main), "remote", "set-url", "origin", str(tmp_path / "none.git"))
    assert "確かめられない" in str(verify_run.not_owned_reason(Path(ops.main), 7))
