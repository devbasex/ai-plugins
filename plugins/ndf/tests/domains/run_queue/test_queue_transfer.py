"""引き渡し（`ndf supervisor --transfer`・`--receive`・`--take-back`。#7593）: 名前の違う 2 台のマシンの計画で手順を通しても、同じ Issue が
両方で流れず、途中で失敗すれば元へ戻せる。

ロックと受け持ちの保存先は bare のリポジトリ、Issue の管理先は 2 台が共有する `Hub` で表す。`ndf run` の代わりに、受け持ってから本物のロックを掛けて記録を置く。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf.core import places
from ndf.core.issue_body import section_text
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import (
    decisions,
    owner_world,
    person_hold_commands,
    person_holds,
    plan,
    shape,
    status,
    transfer_commands,
    transfer_settle,
)
from ndf.domains.queue.transfer_section import HEADING, Section, Unreadable, read_section, section_body
from ndf.domains.run import claims, flow, halt, lock, owners, plan_identity, report, start_conditions, transfers

from .test_queue_lock import Machine, origin  # noqa: F401 fixture を持ち込む
from .test_queue_plan import _close, _quick_rest, answer  # noqa: F401 自動で使う fixture も持ち込む

HUMAN = "## 目的\n\n人が書いた文\n"


class Hub:
    """2 台が共有する Issue の管理先。`broken` の名前の操作は、通信の失敗にする。"""

    repo = "o/r"

    def __init__(self) -> None:
        self.bodies = {n: HUMAN for n in range(1, 10)}
        self.labels: dict[int, set[str]] = {}
        self.closed: set[int] = set()
        self.broken: Optional[str] = None

    def _reach(self, name: str) -> None:
        if self.broken == name:
            raise OSError("届かない")

    def body(self, number: int) -> str:
        return self.bodies[number]

    def put_in_body(self, number: int, heading: str, section: str) -> None:
        self._reach("put_in_body")
        self.bodies[number] = start_conditions.put_section(self.bodies[number], section, heading)

    def issue_facts(self, numbers: Any) -> list[dict[str, Any]]:
        return [{"issue": n, "closed": n in self.closed} for n in numbers if n in self.bodies]

    def rows_of(self, numbers: Any) -> dict[int, dict[str, Any]]:
        return {n: {"labels": [{"name": name} for name in self.labels.get(n, ())]} for n in numbers}

    def mark_running(self, number: int, who: str, on: bool) -> None:
        names = self.labels.setdefault(number, set())
        (names.add if on else names.remove)(lock.running_label(who))

    def is_closed(self, number: int) -> bool:
        return number in self.closed

    def append(self, number: int, section: str) -> None: ...

    def section(self, number: int) -> Optional[Section]:
        return read_section(self.bodies[number])


class Site(owner_world.OwnerOps, Machine):
    """1 台のマシン: 自分の clone・計画・`ndf run` の記録を持つ。"""

    def __init__(self, origin: Path, who: str, hub: Hub, patch: pytest.MonkeyPatch, wants: list[int]) -> None:  # noqa: F811
        super().__init__(origin, who, [answer(queue=wants) for _ in range(20)], concurrency=9)
        self.hub, self.patch, self.main = hub, patch, str(origin.parent / who)
        self.folder, self.records = origin.parent / f"q{who}", dict[int, dict[str, Any]]()
        self.runs, self._books = places.resolve("ndf-run", Path(self.main)), {}

    def _git(self, main: str) -> Any:
        return self.g

    def _issues(self, main: str) -> Any:
        return self.hub

    def _run_folder(self, main: str) -> Path:
        return self.runs

    def _open_rows(self, main: str, issues: Any) -> list[dict[str, Any]]:
        return [{"number": n} for n in self.hub.bodies if n not in self.hub.closed]

    @property
    def plan(self) -> plan_identity.Plan:
        return plan_identity.current(Path(self.main))._replace(machine=self.who)

    def owned_by(self) -> dict[int, tuple[str, bool]]:
        """Issue → 受け持つ計画のマシンの名前と、渡している途中か。"""
        return {n: (o.machine, o.giving) for n, o in owners.read_owners(self.g, "origin").owners.items()}

    def launch(self, main: str, number: int) -> None:
        mine = owners.claim_issue(self.g, "origin", number, self.plan).mine
        got = lock.take_lock(self.g, "origin", number, self.who) if mine else lock.Got(None)
        if got.lock is None:
            self.records[number] = {"issue": number, "status": flow.STOPPED, "step": "claim"}
            return
        self.hub.mark_running(number, self.who, True)
        job = flow.Job(number, self.runs, Path(main), None, dict(self.records.get(number, {})))  # type: ignore[arg-type]
        job.held = lock.Held(self.g, "origin", got.lock)
        if claims.refuse_given(job, self.hub):  # type: ignore[arg-type]
            return
        self.calls.append(("launch", number))
        self.records[number] = {"issue": number, "status": flow.RUNNING, "step": "build"}

    def run_states(self, main: str, numbers: Any) -> dict[int, Any]:
        rows = {n: self.records.get(n, {"status": flow.RUNNING}) for n in numbers}
        return {n: (row["status"], row.get("step"), row.get("reason")) for n, row in rows.items()}

    def hold_back(self, main: str, numbers: Any) -> None:
        person_holds.ask_stop(self.runs, numbers)

    def settle_transfers(self, folder: Path, main: str, entry: Any) -> list[str]:
        return transfer_settle.settle_all(transfer_settle.Place(folder, main, self.runs, entry, self.hub, self.g))  # type: ignore[arg-type]

    def _enter(self) -> None:
        self.patch.setenv(lock.MACHINE_ENV, self.who)

    def reach_boundary(self) -> None:
        """流している `ndf run` が工程の境目に来て、止まる求めを読む。ロックとラベルは掛けたまま止まる。"""
        for number, row in self.records.items():
            asked = halt.read(self.runs, number)
            if row["status"] == flow.RUNNING and asked is not None:
                halt.withdraw_request(self.runs, number)
                row.update(status=halt.USER_STOP, reason=asked["reason"])

    def turn(self) -> dict[str, Any]:
        self._enter()
        self.lines += 1200  # 毎回判断を回し、欲しい Issue をキューへ入れ直そうとする
        return dict(plan.turn(self.folder, self, [self.main])["repos"][self.main])

    def entry(self) -> Optional[dict[str, Any]]:
        return queue_cli._planned_entry(self.folder, Path(self.main))

    def ndf(self, *argv: str) -> dict[str, Any]:
        self._enter()
        args = queue_cli._parser().parse_args(list(argv))
        desk = person_hold_commands.Desk("supervisor", self.folder, Path(self.main), self.entry(), lambda: self.hub)  # type: ignore[arg-type, return-value]
        return transfer_commands.operate_transfer(args, desk)

    @property
    def running(self) -> set[int]:
        return {n for n, row in self.records.items() if row["status"] == flow.RUNNING}

    def locks_left(self) -> dict[int, str]:
        return {n: held.machine for n, held in lock.read_locks(self.g, "origin").items()}


@pytest.fixture
def hub() -> Hub:
    return Hub()


@pytest.fixture
def sites(origin: Path, hub: Hub, monkeypatch: pytest.MonkeyPatch) -> tuple[Site, Site]:  # noqa: F811
    """元 a は #1 #2 #3 #4 を計画に持ち、先 b は何も始めていない。"""
    a, b = Site(origin, "a", hub, monkeypatch, [1, 2, 3, 4]), Site(origin, "b", hub, monkeypatch, [1, 2, 3, 4])
    of = {a.runs: a, b.runs: b}
    monkeypatch.setattr(
        report, "issue_records", lambda folder, numbers=(): [r for n, r in of[folder].records.items() if not numbers or n in numbers]
    )
    monkeypatch.setattr(report, "busy_elsewhere", lambda data: data["status"] == flow.RUNNING)
    return a, b


def _pass(patch: pytest.MonkeyPatch, after: timedelta) -> None:
    """どの計画にも、受け持ちの時刻を今から `after` 進める。"""
    now = datetime.now(timezone.utc) + after
    patch.setattr(owners, "_now", lambda: now)
    patch.setattr(owner_world, "datetime", SimpleNamespace(now=lambda _tz: now))


def _started(a: Site) -> None:
    """#1 は実行中、#2 は途中で止まってロックが残り、#3 は承認待ちで期限の切れたロックが残り、#4 はキューにある計画。"""
    a.concurrency = 3
    assert a.turn()["running"] == [1, 2, 3]
    a.records[2].update(status=flow.STOPPED, reason="検査に落ちた")
    a.records[3].update(status=flow.WAITING, step="approve_merge")
    a.concurrency = 1
    past = datetime.now(timezone.utc) - timedelta(days=1)
    held = lock.read_locks(a.g, "origin")[3]
    lock.renew(a.g, "origin", held, past)
    assert [row["issue"] for row in a.turn()[shape.APPROVALS]] == [3]


def _given(a: Site) -> None:
    """a が #1 #2 を渡し終えた。"""
    _started(a)
    a.ndf("--transfer", "1", "2", "--note", "#2 は #1 の後")
    a.reach_boundary()
    a.turn()


def test_途中で止めた_Issue_と承認待ちを含む計画で手順を通しても_同じ_Issue_が両方で流れない(sites: tuple[Site, Site]) -> None:
    a, b = sites
    _given(a)
    got = b.ndf("--receive", "1")
    assert (got["status"], got["metrics"]) == ("ok", {"received": [1, 2], "held": []})
    assert a.owned_by() == {1: ("b", False), 2: ("b", False), 3: ("a", False), 4: ("a", False)}
    a.concurrency = 9
    for _ in range(3):
        for site in (b, a):
            site.turn()
            assert not a.running & b.running
    assert b.running == {1, 2}  # 承認待ちの #3 は、ロックの期限が切れていても先で始まらない
    assert a.running == {4}


def test_渡し始めてから受け取るか取り戻すまで_どちらの計画も始めず_取り戻すと元だけが流す(sites: tuple[Site, Site]) -> None:
    a, b = sites
    _started(a)
    a.ndf("--transfer", "1", "2")
    assert a.owned_by()[1] == a.owned_by()[2] == ("a", True)  # 止まるのを待つ間も渡している途中
    a.reach_boundary()
    a.concurrency = 9
    for _ in range(2):
        for site in (b, a):
            site.turn()
            assert not {1, 2} & (a.running | b.running)
    a.ndf("--take-back", "1", "2")
    for site in (b, a):
        site.turn()
    assert {1, 2} <= a.running and not {1, 2} & b.running
    assert a.owned_by()[1] == a.owned_by()[2] == ("a", False)


@pytest.mark.parametrize(("late", "taken"), [(-timedelta(minutes=5), False), (timedelta(minutes=1), True)])
def test_元が終わらせる_Issue_は_元の計画の生存が_30_分途絶えた後だけ_保留を外さなくても先が引き継ぐ(
    sites: tuple[Site, Site], monkeypatch: pytest.MonkeyPatch, late: timedelta, taken: bool
) -> None:
    a, b = sites
    _given(a)
    b.ndf("--receive", "1")
    b.turn()
    assert b.running == {1, 2} and person_holds.held_since(b.folder, b.main) == {}
    _pass(monkeypatch, timedelta(minutes=30) + late)
    b.turn()
    assert (3 in b.running, b.owned_by()[3][0]) == (taken, "b" if taken else "a")


def test_受け取った計画が止まっても_渡した計画は引き継がない(sites: tuple[Site, Site], monkeypatch: pytest.MonkeyPatch) -> None:
    a, b = sites
    _given(a)
    b.ndf("--receive", "1")
    _pass(monkeypatch, timedelta(hours=3))
    a.concurrency = 9
    for _ in range(2):
        a.turn()
    assert not {1, 2} & a.running
    assert owner_world.not_owned_reason(Path(a.main), 1) == transfers.WHY
    assert a.owned_by()[1] == a.owned_by()[2] == ("b", False)


def test_渡した途中で元が止まると_30_分の後にほかの計画が引き継ぎ_戻った元は渡した組から外す(
    sites: tuple[Site, Site], monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = sites
    a.launch(a.main, 1)
    a.ndf("--transfer", "1", "5")
    lock.renew(a.g, "origin", lock.read_locks(a.g, "origin")[1], datetime.now(timezone.utc) - timedelta(days=1))
    _pass(monkeypatch, timedelta(minutes=31))
    b.launch(b.main, 1)
    a.reach_boundary()
    a.ndf("--transfer", "5")
    assert set(transfers.group_by_issue(transfers.read_groups(a.runs))) == {5}
    assert a.owned_by() == {1: ("b", False), 5: ("a", True)}


def test_取り戻した後の受け取りと_ほかの計画が受け持つ_Issue_の引き渡しは断る(sites: tuple[Site, Site], hub: Hub) -> None:
    a, b = sites
    a.ndf("--transfer", "5", "6")
    section = hub.bodies[5]
    a.ndf("--take-back", "6")
    hub.bodies[5] = section  # 取り戻す前に読んだ章で受け取ろうとした
    assert "#6" in b.ndf("--receive", "5")["cause"]["detail"]
    assert a.owned_by() == {5: ("a", True), 6: ("a", False)}  # 1 件でも受け取れなければ、どれも変えない
    assert "#6" in b.ndf("--transfer", "6", "7")["cause"]["detail"]
    assert transfers.read_groups(b.runs) == []


def test_止まるまでは渡し終えず_止まった次の周でロックとラベルが外れてから章が出る(sites: tuple[Site, Site], hub: Hub) -> None:
    a, _b = sites
    _started(a)
    got = a.ndf("--transfer", "1", "2")
    assert (got["metrics"]["given"], got["metrics"]["stopping"]) == ([], [1, 2])
    a.turn()
    assert hub.section(1) is None and a.locks_left()[1] == "a"
    a.reach_boundary()
    entry = a.turn()
    assert a.owned_by() == {1: ("a", True), 2: ("a", True), 3: ("a", False), 4: ("a", False)}
    section = hub.section(1)
    assert section is not None and (section.issues, section.kept, section.received) == ((1, 2), (3, 4), None)
    assert {1, 2} & {*a.locks_left(), *(n for n, names in hub.labels.items() if names)} == set()
    assert not {1, 2} & {*entry["running"], *entry["queue"], *(s["issue"] for s in entry["stuck"])}
    assert hub.bodies[1].startswith(HUMAN.rstrip())


def test_計画が無くても_同じコマンドをもう一度打てば渡し終え_何度打っても結果が同じ(sites: tuple[Site, Site], hub: Hub) -> None:
    a, _b = sites
    a.launch(a.main, 1)
    assert a.ndf("--transfer", "1", "--note", "先に\n#2 を見る")["metrics"]["stopping"] == [1]
    a.reach_boundary()
    first = a.ndf("--transfer", "1")
    body = hub.bodies[1]
    again = a.ndf("--transfer", "1")
    assert first["metrics"] == again["metrics"] == {"given": [1], "stopping": [], "kept": [], "unpushed": []}
    assert hub.bodies[1] == body and body.count(HEADING) == 1
    assert "- 伝えること: 先に #2 を見る" in body.splitlines()


def test_章を書けなければ止まるのを待つ状態のままで_次の周が続ける(sites: tuple[Site, Site], hub: Hub) -> None:
    a, b = sites
    hub.broken = "put_in_body"
    got = a.ndf("--transfer", "5")
    assert got["metrics"]["stopping"] == [5] and "届かない" in got["warnings"][0]
    assert b.ndf("--receive", "5")["status"] == "stopped"
    hub.broken = None
    a.turn()
    assert hub.section(5) is not None


@pytest.mark.parametrize("taken", [False, True])
def test_渡した印を書く前に始めた実行も後に始めた実行も_渡した後に工程を始めない(sites: tuple[Site, Site], taken: bool) -> None:
    a, _b = sites
    if taken:  # ロックを取って渡した印を見た直後の `ndf run`。記録はまだ無い
        got = lock.take_lock(a.g, "origin", 5, "a").lock
        assert got is not None
        held = lock.Held(a.g, "origin", got)
        assert a.ndf("--transfer", "5")["metrics"]["given"] == [5]
        assert not held.keep("mode", None)  # 工程の前の延長で、ロックが無いので止まる
    else:
        a.ndf("--transfer", "5")
        a.launch(a.main, 5)
        assert ("launch", 5) not in a.calls and a.locks_left() == {}


# --- 戻す ---------------------------------------------------------------------------------


def test_止まる前に戻すと_止まる求めも消えて流れ続ける(sites: tuple[Site, Site], hub: Hub) -> None:
    a, _b = sites
    _started(a)
    a.ndf("--transfer", "1")
    assert a.ndf("--take-back", "1")["metrics"] == {"taken_back": [1], "ignored": []}
    a.reach_boundary()
    assert a.turn()["running"] == [1] and a.running == {1}
    assert hub.section(1) is None


def test_受け取られる前に戻すと_止まった工程の続きから流れ_先は受け取れない(sites: tuple[Site, Site], hub: Hub) -> None:
    a, b = sites
    _given(a)
    assert a.ndf("--take-back", "2")["status"] == "ok"
    left = hub.section(1)
    assert left is not None and left.issues == (1,)
    assert a.ndf("--take-back", "1", "2")["metrics"] == {"taken_back": [1], "ignored": [2]}
    assert "取り消" in b.ndf("--receive", "1")["cause"]["detail"]
    a.concurrency = 9
    a.turn()
    assert {1, 2} <= a.running


def test_受け取られた後は断り_先がもう無ければロックの期限の後に戻せる(sites: tuple[Site, Site]) -> None:
    a, b = sites
    _given(a)
    b.ndf("--receive", "1")
    b.launch(b.main, 1)
    assert "--receiver-gone" in a.ndf("--take-back", "2")["cause"]["detail"]  # 先がまだ流していなくても断る
    assert a.ndf("--take-back", "1", "--receiver-gone")["status"] == "stopped"  # 先のロックが期限の内にある
    assert set(transfers.group_by_issue(transfers.read_groups(a.runs))) == {1, 2}
    held = lock.read_locks(b.g, "origin")[1]
    lock.renew(b.g, "origin", held, datetime.now(timezone.utc) - timedelta(days=1))
    assert a.ndf("--take-back", "1", "--receiver-gone")["metrics"]["taken_back"] == [1]
    assert (a.owned_by()[1], a.owned_by()[2]) == (("a", False), ("b", False))
    # 止まった先から、ほかの計画が #2 を引き継いだ
    owners.take_issues(b.g, "origin", [2], owners.Taking(plan_identity.Plan("cccc", "c"), may_take=lambda _owner: True))
    assert "#2" in a.ndf("--take-back", "2", "--receiver-gone")["cause"]["detail"]


def test_先が渡し返すと_元が受け取って流せる(sites: tuple[Site, Site], monkeypatch: pytest.MonkeyPatch) -> None:
    a, b = sites
    _given(a)
    b.ndf("--receive", "1")
    later = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(timespec="seconds")
    monkeypatch.setattr(transfer_commands.record, "now", lambda: later)
    assert b.ndf("--transfer", "1", "2")["metrics"]["given"] == [1, 2]
    assert "--receive 1" in a.ndf("--take-back", "1")["cause"]["detail"]
    assert a.ndf("--receive", "1")["metrics"]["received"] == [1, 2]
    assert transfers.read_groups(a.runs) == []
    assert transfers.given_reason(b.runs, 1) is not None


def _give_back(b: Site, monkeypatch: pytest.MonkeyPatch) -> None:
    """b が受け取った #1 #2 を渡し返し終えた。"""
    b.turn()
    later = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat(timespec="seconds")
    monkeypatch.setattr(transfer_commands.record, "now", lambda: later)
    b.ndf("--transfer", "1", "2")
    b.reach_boundary()
    b.turn()


def test_7732_渡し返しても_元が終わらせる_Issue_はどちらでも保留にならず_元で流れ続ける(
    sites: tuple[Site, Site], monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = sites
    _given(a)
    b.ndf("--receive", "1")
    _give_back(b, monkeypatch)
    a.records[3].update(status=flow.RUNNING, step="merge")  # 元が承認を受けて、続きを流している
    got = a.ndf("--receive", "1")
    a.reach_boundary()
    assert (got["metrics"], a.running) == ({"received": [1, 2], "held": []}, {3, 4})
    assert person_holds.held_since(a.folder, a.main) == person_holds.held_since(b.folder, b.main) == {}


def test_7732_渡した先が自分で終わらせる_Issue_は_渡し返しても先が受け持ち続ける(
    sites: tuple[Site, Site], monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = sites
    _given(a)
    b.ndf("--receive", "1")
    b.launch(b.main, 7)
    b.records[7].update(status=flow.WAITING, step="approve_merge")
    _give_back(b, monkeypatch)
    assert a.ndf("--receive", "1")["metrics"]["held"] == []
    assert a.owned_by()[7] == ("b", False)


def test_7732_人が自分で保留した_Issue_は_渡し返しても保留のまま残る(sites: tuple[Site, Site], monkeypatch: pytest.MonkeyPatch) -> None:
    a, b = sites
    _given(a)
    b.ndf("--receive", "1")
    at = "2026-12-29T00:00:00+00:00"
    person_holds.add_holds(a.folder, a.main, [4], at)  # 元の人の保留
    person_holds.add_holds(b.folder, b.main, [6], at)  # 先の人の保留
    _give_back(b, monkeypatch)
    a.ndf("--receive", "1")
    assert set(person_holds.held_since(a.folder, a.main)) == {4}
    assert set(person_holds.held_since(b.folder, b.main)) == {6}


def test_7621_取り戻した結果の文は_戻した_Issue_と無視した_Issue_を分けて示す(sites: tuple[Site, Site]) -> None:
    """現状固定（#7621）: 期待値の根拠は、分ける前の実装の出力。"""
    a, _b = sites
    _given(a)
    assert a.ndf("--take-back", "9")["summary"] == "取り戻す Issue は無い。渡していないので無視した: #9"
    assert a.ndf("--take-back", "1", "9")["summary"] == "#1 を取り戻した。止まった工程の続きから進む。渡していないので無視した: #9"
    assert a.ndf("--take-back", "2")["summary"] == "#2 を取り戻した。止まった工程の続きから進む"


def test_7621_1_件でも取り戻せなければ_章も渡した印も変えずに断る(sites: tuple[Site, Site], hub: Hub) -> None:
    """現状固定（#7621）: 期待値の根拠は、分ける前の実装の出力。"""
    a, b = sites
    _given(a)
    a.ndf("--transfer", "4")
    b.ndf("--receive", "1")
    bodies = dict(hub.bodies)
    got = a.ndf("--take-back", "4", "1")
    assert got["status"] == "stopped" and got["cause"]["detail"].startswith("1 件も戻していない: b が ")
    assert set(transfers.group_by_issue(transfers.read_groups(a.runs))) == {1, 2, 4} and hub.bodies == bodies


# --- 渡せる区切り ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("row", "entry", "movable"),
    [
        (None, {"queue": [5]}, True),
        ({"status": flow.RUNNING, "mode": "standard", "step": "build"}, {"running": [5]}, True),
        ({"status": flow.RUNNING, "mode": "standard", "step": "merge"}, {"running": [5]}, False),
        ({"status": flow.STOPPED, "mode": "standard", "step": "deploy"}, {}, False),
        ({"status": flow.STOPPED, "mode": "standard", "step": "check"}, {"stuck": [{"issue": 5}]}, True),
        ({"status": flow.WAITING}, {}, False),
        (None, {shape.APPROVALS: [{"issue": 5}]}, False),
        (None, {"asks": [{"issue": 5}]}, False),
        (None, {shape.ANSWERS: [{"issue": 5}]}, False),
        (None, {shape.WAITS: [{"issue": 5}]}, True),
        (None, {shape.VERIFY: {"runs": [{"issue": 5, "state": shape.RUNNING}]}}, False),
        (None, {shape.PERSON_HOLDS: [{"issue": 5}]}, True),
        (None, {shape.OPERATIONS: [{"issue": 5}]}, True),
        (None, {shape.HANDED: [{"issue": 5}]}, False),
        (None, {"locked": [{"issue": 5}]}, False),
    ],
)
def test_渡せる区切りは_状態ごとに決まる(sites: tuple[Site, Site], row: Any, entry: dict[str, Any], movable: bool) -> None:
    a, _b = sites
    if row is not None:
        a.records[5] = {"issue": 5, **row}
    place = transfer_settle.Place(a.folder, a.main, a.runs, {**shape.new_entry(), **entry}, a.hub, a.g)  # type: ignore[arg-type]
    assert (transfer_settle.keep_reasons(place, [5]) == {}) is movable


@pytest.mark.parametrize("state", ["質問", "リクエスト"])
def test_人へ出した質問が残る_Issue_は渡さない(sites: tuple[Site, Site], monkeypatch: pytest.MonkeyPatch, state: str) -> None:
    a, _b = sites
    monkeypatch.setattr(decisions, "unsettled_issues", lambda _main: {5} if state == "質問" else set())
    monkeypatch.setattr(transfer_settle.verifications, "waiting_requests", lambda _main: {5: []} if state == "リクエスト" else {})
    place = transfer_settle.Place(a.folder, a.main, a.runs, shape.new_entry(), a.hub, a.g)  # type: ignore[arg-type]
    assert transfer_settle.keep_reasons(place, [5, 6]) == {5: transfer_settle.ANSWER}


def test_承認待ちか閉じた_Issue_が混ざると_1_件も渡さない(sites: tuple[Site, Site], hub: Hub) -> None:
    a, _b = sites
    _started(a)
    hub.closed = {9}
    for mixed in ("3", "9"):
        got = a.ndf("--transfer", "4", mixed)
        assert got["status"] == "stopped" and f"#{mixed}" in got["cause"]["detail"]
    assert transfers.read_groups(a.runs) == []


def test_止まる間に承認待ちに入った_Issue_は_組から外れて元に残る(sites: tuple[Site, Site], hub: Hub) -> None:
    a, _b = sites
    _started(a)
    a.ndf("--transfer", "1", "2")
    a.records[1].update(status=flow.WAITING, step="approve_merge")
    got = a.ndf("--transfer", "1", "2")
    assert (got["metrics"]["given"], got["metrics"]["kept"]) == ([2], [1])
    section = hub.section(2)
    assert section is not None and section.issues == (2,) and 1 in section.kept
    assert (a.owned_by()[1], a.owned_by()[2]) == (("a", False), ("a", True))


# --- 受け取り・保留 -------------------------------------------------------------------------


def test_人の保留は一緒に運ばれ_先でも保留になる(sites: tuple[Site, Site]) -> None:
    a, b = sites
    a.turn()
    person_holds.add_holds(a.folder, a.main, [5], "2026-12-29T00:00:00+00:00")
    a.ndf("--transfer", "5")
    assert b.ndf("--receive", "5")["metrics"] == {"received": [5], "held": [5]}


def test_保留できるかを確かめられなければ_受け取りを記録しない(sites: tuple[Site, Site], hub: Hub, monkeypatch: pytest.MonkeyPatch) -> None:
    a, b = sites
    a.ndf("--transfer", "5")

    def unreadable(_numbers: Any) -> Any:
        raise OSError("届かない")

    monkeypatch.setattr(hub, "issue_facts", unreadable)
    assert b.ndf("--receive", "5")["status"] == "stopped"
    section = hub.section(5)
    assert section is not None and section.received is None


def test_元と同じ名前のマシンとほかのマシンが受け取った後は_受け取らない(sites: tuple[Site, Site]) -> None:
    a, b = sites
    a.ndf("--transfer", "5")
    assert a.ndf("--receive", "5")["status"] == "stopped"
    assert b.ndf("--receive", "5") == b.ndf("--receive", "5")  # もう一度打っても同じ
    b.who = "c"
    assert "受け取り済み" in b.ndf("--receive", "5")["cause"]["detail"]


def test_unhold_all_では渡した_Issue_が元で流れない(sites: tuple[Site, Site]) -> None:
    a, _b = sites
    _given(a)
    person_holds.remove_holds(a.folder, a.main)
    a.turn()
    assert not {1, 2} & a.running
    with person_holds.start_guard(a.folder, a.main, 1) as free:
        assert not free


def test_渡した条件待ちの_Issue_は_条件が揃っても元がラベルを外さず_キューへ入れない(sites: tuple[Site, Site]) -> None:
    a, _b = sites
    a.waiting[5] = {"updated_at": "t1", "body": "## 着手の条件\n\n- after: o/r#8\n"}
    assert [row["issue"] for row in a.turn()[shape.WAITS]] == [5]
    assert a.ndf("--transfer", "5")["metrics"]["given"] == [5]
    a.closed_refs = {("o/r", 8)}
    entry = a.turn()
    assert (entry[shape.WAITS], 5 in entry["queue"], 5 in a.running) == ([], False, False)
    assert 5 in a.waiting


def test_閉じた_Issue_の渡した印は消える(sites: tuple[Site, Site], hub: Hub) -> None:
    a, _b = sites
    _given(a)
    a.closed = hub.closed = {1}
    a.turn()
    a.turn()
    assert set(transfers.group_by_issue(transfers.read_groups(a.runs))) == {2}


# --- 状態と章 -------------------------------------------------------------------------------


def test_状態は渡した_Issue_を_transferred_の_1_行で出し_受け取りと流しているマシンを添える(
    sites: tuple[Site, Site], hub: Hub, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, b = sites
    _given(a)
    b.ndf("--receive", "1")
    b.launch(b.main, 1)
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    monkeypatch.setattr(status, "running_facts", lambda _main, _entry: {"reason": {}, "merge_phase": {}})
    found = transfer_commands.add_receipts(status.state_result("supervisor", a.folder, None), lambda _main: hub)  # type: ignore[arg-type, return-value]
    rows = {i["name"]: i for i in found["items"] if i["name"] in ("#1", "#2")}
    assert [i["result"] for i in found["items"] if i["name"] == "#1"] == [transfers.TRANSFERRED]
    assert (rows["#1"]["transfer"]["received"]["machine"], rows["#1"]["transfer"]["lock"]) == ("b", "b")
    assert (rows["#2"]["transfer"]["state"], rows["#2"]["transfer"]["lock"]) == (transfers.GIVEN, None)


def test_章は書いた値をそのまま読み戻せる() -> None:
    section = Section((12, 15), (9,), (15,), "pc-a", "2026-12-30T10:15:00+00:00", {"machine": "pc-b", "at": "2026-12-30T10:20:00+00:00"})
    body = f"{HUMAN}\n{section_body(section, 12, None, '#')}\n## 後の章\n\n残る\n"
    assert read_section(body.replace("\n", "\r\n")) == section
    assert section_text(body, "## 後の章") == "残る"


@pytest.mark.parametrize(
    "line",
    [
        "",
        "<!-- ndf:transfer {} -->",
        '<!-- ndf:transfer {"v":2,"issues":[1],"kept":[],"held":[],"from":"a","at":"2026-12-30T10:15:00+00:00","received":null} -->',
        '<!-- ndf:transfer {"v":1,"issues":["1; x"],"kept":[],"held":[],"from":"a","at":"2026-12-30T10:15:00+00:00","received":null} -->',
        '<!-- ndf:transfer {"v":1,"issues":[1],"kept":[],"held":[],"from":"a","at":"きのう","received":null} -->',
    ],
)
def test_形の違う章は読まない(line: str) -> None:
    with pytest.raises(Unreadable):
        read_section(f"{HEADING}\n\n{line}\n")


@pytest.mark.parametrize(
    "argv", [["--note", "x", "--status"], ["--receiver-gone"], ["--transfer", "x"], ["--receive", "1", "--take-back", "1"]]
)
def test_組の合わない引数を断る(argv: list[str]) -> None:
    parser = queue_cli._parser()
    with pytest.raises(SystemExit):
        queue_cli._check_args(parser, parser.parse_args(argv))


def test_保留した_Issue_の決めることは_保留を外すまで人へ問わない(monkeypatch: pytest.MonkeyPatch) -> None:
    from ndf.domains.queue import observe
    from ndf.domains.queue.owner_world import Taken

    asked: list[int] = []
    world = SimpleNamespace(take_owner=lambda *_: Taken(True), ask_decision=lambda _main, number, *_: asked.append(number))
    monkeypatch.setattr(observe.referee, "prune_decisions", lambda _entry: None)
    monkeypatch.setattr(observe.referee, "escalate_gates", lambda _entry, _covered: None)
    monkeypatch.setattr(observe.referee, "decision_reasons", lambda _entry: {(5, "x"): "理由", (6, "x"): "理由"})
    monkeypatch.setattr(observe.decisions, "asked", lambda _main: {})
    monkeypatch.setattr(observe.decisions, "to_ask", lambda _waits, _done: [(5, "x"), (6, "x")])
    entry = {**shape.new_entry(), shape.PERSON_HOLDS: [{"issue": 5, "at": "", "queued": False}]}
    observe.ask_decisions(world, "/repo/a", entry)  # type: ignore[arg-type]
    assert asked == [6]
