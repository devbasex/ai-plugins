"""対象のチケットの抽出条件（`issues.redmine.filter`。#7178）での `ndf supervisor` の計画と、番号の名指し。偽の redmine-cli で流す。"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NamedTuple

import fake_redmine
import pytest
from ndf.domains.queue import notices, observe, operations, plan, shape, start_waits, starts, status, verify_results
from ndf.domains.queue import world as world_mod
from ndf.domains.run import assignees, operation, release_checks, trackers
from ndf.domains.run.issues_redmine import MARKS
from tickets_world import World, joined, project

from .test_queue_open_list import Hub, world_of
from .test_queue_plan import MAIN, Fake

LATER = "2026-12-20T00:00:00Z"
BUG = {"trackers": {"include": [{"id": 1}]}}


class Made(NamedTuple):
    tickets: World
    world: world_mod.World
    main: str

    def tracker(self) -> trackers.Tracker:
        return self.world._issues(self.main)

    def scoped(self, entry: dict[str, Any]) -> dict[str, Any]:
        """次の周の始めの読み直しをした計画の項目。"""
        self.world.fresh_issues()
        observe.read_scope(self.world, self.main, entry)
        return entry


@pytest.fixture
def made(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Made]:
    """抽出条件 `rule` を書いたリポジトリと、トラッカー 1 の 7・8 と、トラッカー 2 の 9 を持つ偽の Redmine。"""

    def make(rule: Any = BUG) -> Made:
        subprocess.run(["git", "init", "-q", str(tmp_path / "main")], check=True)  # 本文の書き換えのロックを置く
        w = joined(tmp_path, monkeypatch)
        project(w.main, **({} if rule is None else {"filter": rule}))
        for number, kind in ((7, 1), (8, 1), (9, 2)):
            w.fake.add(number, f"題 {number}", tracker_id=kind)
        return Made(w, world_of(monkeypatch, tmp_path, Hub([])), str(w.main))

    return make


def _entry(**over: Any) -> dict[str, Any]:
    return {**shape.new_entry(), **over}


def test_計画は条件に当たるチケットだけを扱い_名指ししたものは条件の外でも残す(made: Callable[..., Made]) -> None:
    m = made()
    m.tickets.fake.add(10, tracker_id=2)
    entry = m.scoped(_entry(queue=[7, 9, 10], named=[10]))
    assert (entry["in_scope"], entry["queue"]) == ([7, 8], [7, 10])
    assert shape.outside_scope(entry, [7, 9, 10]) == {9}
    materials = m.world.materials(m.main, entry, {"reasons": [], "metrics": None}, [])
    assert [i["number"] for i in materials["issues"]] == [7, 8]


@pytest.mark.parametrize("move", [{"tracker_id": 2}, {"project_id": 50}], ids=["値が変わった", "プロジェクトを移した"])
def test_途中で条件から外れたチケットは_差分の読み直しで計画から外れる(made: Callable[..., Made], move: dict[str, int]) -> None:
    m = made()
    entry = m.scoped(_entry(queue=[7, 8], stuck=[{"issue": 8, "state": "stopped"}]))
    assert entry["queue"] == [7, 8]
    before = m.tickets.fake.count("GET", r"/issues\.json")
    m.tickets.fake.issues[8].update(move, updated_on=LATER)
    entry = m.scoped(entry)
    assert (entry["in_scope"], entry["queue"], entry["stuck"]) == ([7], [7], [])
    sent = [q for method, path, q, _ in m.tickets.fake.requests if (method, path) == ("GET", "/issues.json")][before:]
    assert all("updated_on" in q or "issue_id" in q for q in sent)  # 全部は読み直していない


def test_条件を変えると_写しを使わずに全部を読み直す(made: Callable[..., Made]) -> None:
    m = made()
    assert m.scoped(_entry())["in_scope"] == [7, 8]
    project(m.tickets.main, filter={"trackers": {"include": [{"id": 2}]}})
    assert m.scoped(_entry())["in_scope"] == [9]


@pytest.mark.parametrize(
    ("rule", "why"),
    [
        ({"trackers": {"include": [{"id": 99}]}}, "1 件も無い"),
        ({"trackers": {"include": [{"id": "不具合"}]}}, "issues.redmine.filter.trackers.include[0].id"),
    ],
    ids=["0 件", "形の誤り"],
)
def test_条件を使えなければ_全部に広げずに判断と新しい起動を止め_直すと戻る(made: Callable[..., Made], rule: Any, why: str) -> None:
    m = made(rule)
    fake, entry = Fake([]), _entry(queue=[7], authors="all")
    fake.filter_fault = m.world.filter_fault  # type: ignore[method-assign]
    now = datetime.now(timezone.utc)
    seen = observe.look_repo(fake, m.main, entry, ["出来事"], now, False)  # type: ignore[arg-type]
    assert why in seen["filter_fault"] and seen["reasons"] == []
    stopped = {**entry, "filter_fault": seen["filter_fault"]}
    state = {**shape.initial(), "repos": {m.main: stopped}}
    assert starts.plan_starts(state, fake, False) == []  # type: ignore[arg-type]
    assert starts.queue_holds(stopped, 7, set()) == ["filter_fault"]
    project(m.tickets.main, filter=BUG)
    assert observe.look_repo(fake, m.main, stopped, [], now, False)["filter_fault"] is None  # type: ignore[arg-type]


def test_条件があるのに_Redmine_を読めない間も止め_条件が無ければ止めない(made: Callable[..., Made]) -> None:
    m = made()
    m.tickets.fake.rules.append((lambda r: r.url.path == "/issues.json", fake_redmine.status(503)))
    assert "503" in str(m.world.filter_fault(m.main))
    project(m.tickets.main)
    m.tickets.fake.rules.append((lambda r: r.url.path == "/issues.json", fake_redmine.status(503)))
    assert m.world.filter_fault(m.main) is None


def test_止めた理由が状態に出る(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    why, main = "条件に当たるチケットが無い", str(tmp_path)
    subprocess.run(["git", "init", "-q", main], check=True)
    state = {**shape.initial(), "repos": {main: _entry(filter_fault=why)}}
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "PENDING", 1, state))
    items = status.state_result("supervisor", tmp_path, None)["items"]
    assert [(i["repo"], i["result"], i["reason"]) for i in items if i["kind"] == "filter_fault"] == [(main, "filter_stopped", why)]


def test_起票は条件に当たる値を持って計画に入り_課題発見と確かめの一覧も条件で絞る(made: Callable[..., Made]) -> None:
    m = made()
    tracker = m.tracker()
    mark = f"{MARKS}\n\n- {release_checks.LABEL}\n"
    m.tickets.fake.add(20, "別のリポジトリのまとめ", mark, tracker_id=2)
    number = tracker.create("まとめ", "本文", [release_checks.LABEL])["number"]
    assert [r["number"] for r in tracker.labeled_rows(release_checks.LABEL)] == [number]
    for n, kind in ((21, 1), (22, 2)):
        m.tickets.fake.add(n, f"{verify_results.LACKING_TITLE}実機", tracker_id=kind)
    assert verify_results.lacking_groups(tracker.changed_rows("2026-12-01T00:00:00Z")) == {f"{verify_results.LACKING_TITLE}実機": [21]}
    assert m.scoped(_entry())["in_scope"] == [7, 8, 21, number]


def test_条件の外の同じ題は使い回さず_知らせてから起票し_書き直しても条件に当たる(
    made: Callable[..., Made], capsys: pytest.CaptureFixture[str]
) -> None:
    m = made({"words": {"include": ["画面"]}})
    tracker = m.tracker()
    m.tickets.fake.add(30, "まとめ")
    url = tracker.file("まとめ", "本文", "2026-12-01T00:00:00Z", labels=[operation.LABEL])
    number = int(url.rsplit("/", 1)[1])
    assert tracker.is_operation(number)
    assert number != 30 and "#R30" in capsys.readouterr().err
    assert tracker.file("まとめ", "本文", "2026-12-01T00:00:00Z") == url
    tracker.refile(number, "新しいまとめ", "別の本文")
    assert not tracker.outside_target(number)


def test_番号の名指しは条件の外でも流し_外であることを知らせる(made: Callable[..., Made]) -> None:
    m = made()
    m.tickets.fake.issues[9].update(assigned_to_id=77, assigned_to_name="alice")
    inside, outside = (assignees.notes_before_run(m.tracker, [n]) for n in (7, 9))
    assert inside == []
    (note,) = outside
    assert note.startswith("#R9 は alice が担当している") and "issues.redmine.filter）の外" in note
    said = assignees.take_charge(m.tracker(), 9)
    assert said is not None and "の外" in said


def test_待つ相手と_名指しした条件待ちのチケットは_条件の外でも読む(made: Callable[..., Made]) -> None:
    m = made()
    m.tracker().wait_on(9, ["after: #7"])
    assert m.world.condition_states(m.main, [(None, 9)], []) == ({(None, 9): False}, {})
    assert m.world.waiting_rows(m.main) == []
    (row,) = m.world.waiting_among(m.main, [7, 9])
    assert [w["issue"] for w in start_waits.refreshed_waits([row], [])] == [9]
    entry = _entry(filtered=True, named=[9])
    observe.read_waits(m.world, m.main, entry)
    assert shape.waiting_issues(entry) == {9}


def test_条件の無い設定は_対象の外を持たず_余分に読まない(made: Callable[..., Made]) -> None:
    m = made(None)
    entry = m.scoped(_entry(queue=[7, 9]))
    assert (entry["queue"], entry["in_scope"], entry["filtered"]) == ([7, 9], [], False)
    assert m.world.filter_fault(m.main) is None and not m.tracker().outside_target(9)
    assert m.tickets.fake.requests == []


def test_計画の判断は停止理由が無ければ今までどおり進む() -> None:
    got = observe.look_repo(Fake([]), MAIN, _entry(), [], datetime.now(timezone.utc), False)  # type: ignore[arg-type]
    assert got["filter_fault"] is None and got["metrics"] is not None


def test_運用の_Issue_も_条件を使えない間は渡さず_直ると渡す() -> None:
    row = operations.brief(7, "申し込む", "## 手順\n\n- [ ] AI: 送る\n")
    entry = _entry(queue=[7], authors="all", operations=[row])
    state = {**shape.initial(), "repos": {MAIN: {**entry, "filter_fault": "条件に当たるチケットが無い"}}}
    assert starts.plan_starts(state, Fake([]), False) == []  # type: ignore[arg-type]
    assert starts.queue_holds(state["repos"][MAIN], 7, set()) == ["filter_fault"]
    state["repos"][MAIN] = entry
    assert starts.plan_starts(state, Fake([]), False) == [(MAIN, 7, operations.HAND)]  # type: ignore[arg-type]


def test_名指しした運用の_Issue_は_条件の外でも見分けて題と手順を渡す(made: Callable[..., Made]) -> None:
    m = made()
    m.tickets.fake.add(10, "申し込む", f"## 手順\n\n- [ ] AI: 送る\n\n{MARKS}\n\n- {operation.LABEL}\n", tracker_id=2)
    entry = m.scoped(_entry(queue=[10], named=[9, 10]))
    operations.refresh_marked(m.world, m.main, entry)
    assert operations.marked_issues(entry) == {10}
    state = {**shape.initial(), "repos": {m.main: entry}}
    taken = {"row": operations.read_row(m.world, m.main, 10), "retry_at": None}
    operations.settle_hand(state, m.main, 10, taken)
    (row,) = entry["operations"]
    assert (row["title"], row["step"]["text"], entry["queue"]) == ("申し込む", "送る", [])


@pytest.mark.parametrize(
    ("issues", "times"),
    [
        ({"primary": "redmine", "redmine": {"project": "sample"}}, 1),
        ({"primary": "redmine", "redmine": {"project": "sample", "filter": BUG}}, 0),
        ({"primary": "github"}, 0),
    ],
    ids=["条件が無い", "条件がある", "GitHub の Issue"],
)
def test_走査の案内は_条件の無い_Redmine_のリポジトリに_1_回だけ出る(tmp_path: Path, issues: dict[str, Any], times: int) -> None:
    (tmp_path / ".ndf").mkdir()
    (tmp_path / ".ndf" / "project.json").write_text(json.dumps({"issues": issues}), encoding="utf-8")
    fake, state = Fake([]), {**shape.initial(), "repos": {str(tmp_path): _entry()}}
    said: list[str] = []
    fake.notify = lambda main, kind, text: said.append(text) or True  # type: ignore[method-assign,func-returns-value]
    for _ in range(3):
        notices.notify_people(fake, state, None)  # type: ignore[arg-type]
    assert len([t for t in said if "ndf tickets scan" in t]) == times
