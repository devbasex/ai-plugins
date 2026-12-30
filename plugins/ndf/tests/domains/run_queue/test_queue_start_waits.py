"""本文の `## 着手の条件` が揃うまで流さず、揃った周で判断を待たずに流し、人の作業は一覧で知らせる（#6154）。"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import decisions, events, issue_rows, notices, observe, plan, shape, start_waits, status, wait
from ndf.domains.queue import cli as queue_cli
from ndf.domains.run import leftover, record, release_checks

from .test_queue_plan import MAIN, Fake, _quick_rest, answer  # noqa: F401 周の休みを短くする
from .test_queue_verifications import Issues

CLOSED = "## 着手の条件\n\n- after: o/x#3\n"
COUNT = "## 着手の条件\n\n- count: `is:closed` >= 2\n"
HUMAN = "## 着手の条件\n\n- [ ] human: macOS の実機で手順を行う\n"


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


def _meet(world: Fake, kind: str) -> None:
    """条件を揃える。人の作業は行頭のチェックを付けて本文を書き換える。"""
    if kind == "after":
        world.closed_refs.add(("o/x", 3))
    elif kind == "count":
        world.counts["is:closed"] = 2
    else:
        world.waiting[5] = {"updated_at": "t2", "body": HUMAN.replace("[ ]", "[x]")}


@pytest.mark.parametrize(("body", "kind"), [(CLOSED, "after"), (COUNT, "count"), (HUMAN, "human")])
def test_揃う前は判断が流すと回答しても流さず_揃った周で判断を待たずにラベルを外して流す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str, kind: str
) -> None:
    real = observe.limits.seconds
    monkeypatch.setattr(observe.limits, "seconds", lambda name: 0 if name == start_waits.COUNT_EVERY else real(name))
    world = Fake([answer(queue=[5, 6])], concurrency=2)
    world.waiting[5] = {"updated_at": "t1", "body": body}
    entry = plan.turn(tmp_path, world, [MAIN])["repos"][MAIN]
    assert ("launch", 5) not in world.calls and ("launch", 6) in world.calls
    assert ([w["issue"] for w in entry[shape.WAITS]], entry["stuck"]) == ([5], [])  # 止まりにも数えない
    _meet(world, kind)
    world.calls.clear()
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert [c for c in world.calls if c[0] in ("judge", "unlabel", "launch")] == [("unlabel", 5), ("launch", 5)]  # 判断を呼ばない
    assert (entry[shape.WAITS], entry["running"]) == ([], [6, 5])


def _waiting(world: Fake) -> dict[str, Any]:
    entry = {**shape.new_entry(), "authors": "all"}
    observe.read_waits(world, MAIN, entry)  # type: ignore[arg-type]
    return entry


def test_本文の変わらない条件待ちは_周ごとに検索せず_名指しした_Issue_は_1_回にまとめて読む() -> None:
    world = Fake([])
    world.waiting = {
        5: {"updated_at": "t1", "body": "## 着手の条件\n\n- after: o/x#3\n- after: #4\n- count: `is:closed` >= 2\n"},
        6: {"updated_at": "t1", "body": HUMAN},
    }
    entry = _waiting(world)
    observe.read_waits(world, MAIN, entry)  # type: ignore[arg-type]
    assert world.calls == [
        ("condition_states", (("o/x", 3), (None, 4)), ("is:closed",)),
        ("condition_states", (("o/x", 3), (None, 4)), ()),  # 検索は 1 時間に 1 回まで。人の作業だけの Issue は読まない
    ]


def test_検索は前に読んでから決めた秒を過ぎたものだけ読み直す() -> None:
    entry = _waiting(Fake([]))  # 条件待ちが無い
    at = datetime(2026, 12, 15, tzinfo=timezone.utc)
    rows = start_waits.refreshed_waits([{"number": 5, "updated_at": "t1", "body": COUNT}], entry[shape.WAITS])
    start_waits.mark_reads(rows, {}, {"is:closed": 1}, at.isoformat())
    assert start_waits.due_reads(rows, at + timedelta(minutes=59), 3600) == ([], [])
    assert start_waits.due_reads(rows, at + timedelta(hours=1), 3600) == ([], ["is:closed"])
    again = start_waits.refreshed_waits([{"number": 5, "updated_at": "t2", "body": f"{COUNT}\n追記\n"}], rows)
    assert start_waits.due_reads(again, at + timedelta(minutes=1), 3600) == ([], [])  # 本文が変わっても、同じ検索は前の結果を使う


def test_本文に条件が無いラベルだけの_Issue_は人の作業待ちにして流さない() -> None:
    world = Fake([])
    world.waiting[5] = {"updated_at": "t1", "body": "条件の無い本文"}
    entry = _waiting(world)
    assert start_waits.human_work_of(entry[shape.WAITS][0]) and world.calls == []


@pytest.mark.parametrize(("label", "running"), [(True, []), (False, [5])], ids=["ラベル_ndf_running", "計画が流している"])
def test_ndf_run_が流している_Issue_は_章を書く前に読んでも人の作業待ちと知らせない(label: bool, running: list[int]) -> None:
    """`ndf run` はラベル `ndf: waiting` を付けてから本文に章を書く。その間に読んでも人の作業待ちにせず、章を書いた後に読み直す（#6804）。"""
    world = Fake([])
    world.waiting[5] = {"updated_at": "t1", "body": "条件の無い本文", "running": label}
    entry = {**shape.new_entry(), "authors": "all", "running": running}
    observe.read_waits(world, MAIN, entry)  # type: ignore[arg-type]
    state = {**shape.initial(), "repos": {MAIN: entry}}
    notices.notify_people(world, state, None)  # type: ignore[arg-type]
    assert (entry[shape.WAITS], world.notices) == ([], [])
    world.waiting[5] = {"updated_at": "t2", "body": HUMAN, "running": False}
    entry["running"] = []
    observe.read_waits(world, MAIN, entry)  # type: ignore[arg-type]
    assert [c["text"] for c in start_waits.human_work_of(entry[shape.WAITS][0])] == ["human: macOS の実機で手順を行う"]


def test_流れていない_Issue_のラベルだけで章の無いものは人の作業待ちと知らせる() -> None:
    world = Fake([])
    world.waiting[5] = {"updated_at": "t1", "body": "条件の無い本文", "running": False}
    state = {**shape.initial(), "repos": {MAIN: _waiting(world)}}
    notices.notify_people(world, state, None)  # type: ignore[arg-type]
    assert [(kind, start_waits.NO_CONDITIONS in text) for kind, text in world.notices] == [("human_work", True)]


def test_人の作業は本文の進行を書いても済む() -> None:
    world = Fake([])
    world.waiting[5] = {"updated_at": "t1", "body": f"{HUMAN}\n## 進行\n\n前の記録\n"}
    entry = _waiting(world)
    world.waiting[5] = {"updated_at": "t2", "body": f"{HUMAN}\n## 進行\n\nmacOS で通った\n"}
    observe.read_waits(world, MAIN, entry)  # type: ignore[arg-type]
    assert (entry[shape.WAITS], entry["queue"]) == ([], [5])
    # 始める直前に本文だけを読んでも済んだと分かるよう、ラベルを外す前にチェックを付ける（#7093）
    assert world.calls == [("tick_human", 5, ("human: macOS の実機で手順を行う",)), ("unlabel", 5)]


def test_人の行が_2_つ以上ある_Issue_は_進行に_1_つ書いても済まず_行ごとのチェックで済む() -> None:
    rows = "## 着手の条件\n\n- [{}] human: 画面を見る\n- [{}] human: 起動を見る\n"
    noted = f"{rows}\n## 進行\n\n画面を見た\n"
    world = Fake([])
    world.waiting[5] = {"updated_at": "t1", "body": rows.format(" ", " ")}
    entry = _waiting(world)

    def left(at: str, body: str) -> list[str]:
        world.waiting[5] = {"updated_at": at, "body": body}
        observe.read_waits(world, MAIN, entry)  # type: ignore[arg-type]
        return [c["text"] for w in entry[shape.WAITS] for c in start_waits.human_work_of(w)]

    assert left("t2", noted.format(" ", " ")) == ["human: 画面を見る", "human: 起動を見る"]
    assert "## 進行" not in start_waits.human_work_text(entry[shape.WAITS][0])  # 効かない書き方を案内しない
    assert left("t3", noted.format("x", " ")) == ["human: 起動を見る"]  # 進行の結果は、チェックの付いた行のものかもしれない
    assert left("t4", noted.format("x", "x")) == [] and entry["queue"] == [5]


def test_すべての行が済んだ確認の_Issue_は_ほかの確認の_Issue_を待たずに閉じる() -> None:
    body = f"{release_checks.MARK}\n## 着手の条件\n\n- count: `is:closed` >= 2\n- [{{}}] human: 画面を見る（#3・PR #5）\n"
    world = Fake([])
    world.counts["is:closed"] = 2
    world.waiting = {5: {"updated_at": "t1", "body": body.format("x")}, 6: {"updated_at": "t1", "body": body.format(" ")}}
    entry = _waiting(world)
    assert [w["issue"] for w in entry[shape.WAITS]] == [6] and entry["queue"] == []
    assert [c[1] for c in world.calls if c[0] == "close"] == [5]


def _status(folder: Path, monkeypatch: pytest.MonkeyPatch, entry: dict[str, Any]) -> list[dict[str, Any]]:
    state = {**shape.initial(), "repos": {str(folder): entry}}
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, state))
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    got = status.state_result("queue", folder, None)
    assert queue_cli.result.emit(got) == 0  # 結果のスキーマに通る
    return got["items"]


def test_status_は人の作業が残る_Issue_を何をするかと一緒に_ほかを条件待ちとして出し_確かめ待ちと重ねない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = Fake([])
    world.waiting = {5: {"updated_at": "t1", "body": HUMAN}, 6: {"updated_at": "t1", "body": CLOSED}}
    entry = _waiting(world)
    entry[shape.VERIFYING] = [{"issue": 5, "reason": "macOS の実機"}]
    items = {i["name"]: i for i in _status(tmp_path, monkeypatch, entry)}
    assert sorted(items) == ["#5", "#6"]
    assert items["#5"]["result"] == status.HUMAN_WORK and "macOS の実機で手順を行う" in items["#5"]["reason"]
    assert items["#6"]["result"] == issue_rows.WAITING_ON and "after: o/x#3" in items["#6"]["reason"]


def test_人の作業待ちは_1_回だけ知らせ_済むまで繰り返さない() -> None:
    world = Fake([])
    world.waiting[5] = {"updated_at": "t1", "body": HUMAN}
    state = {**shape.initial(), "repos": {MAIN: _waiting(world)}}
    notices.notify_people(world, state, None)  # type: ignore[arg-type]
    notices.notify_people(world, state, None)  # type: ignore[arg-type]
    assert [(kind, "macOS の実機で手順を行う" in text) for kind, text in world.notices] == [("human_work", True)]


def test_本文に人の作業だけが残る_Issue_は判断が問うと返しても_status_と_wait_で人の作業待ちに出す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = [{"issue": 5, "question": "実機で確かめたか", "why": "information"}]
    world = Fake([answer(ask=asked)])
    world.waiting[5] = {"updated_at": "t1", "body": HUMAN}
    state = plan.turn(tmp_path, world, [MAIN])
    entry = state["repos"][MAIN]
    assert entry["asks"] == []
    assert state["judgments"][-1]["errors"] == ["#5 は本文の着手の条件が揃うのを待つので問わない"]
    assert [i["result"] for i in _status(tmp_path, monkeypatch, entry)] == [status.HUMAN_WORK]
    assert [kind for kind, _text in world.notices] == ["human_work"]  # 質問・承認待ち（question・approval）の知らせを送らない
    found = events.events_of(state)
    seen = wait.Seen(state, found, 0, events.last_number(state), "event")
    items = [i for i in wait.wait_result("queue", seen)["items"] if i["name"] == "#5"]
    assert [i["result"] for i in items] == [events.HUMAN_WORK]


def test_前に問うと残した質問も_本文の人の作業を待つ_Issue_は_status_で問わない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = Fake([])
    world.waiting[5] = {"updated_at": "t1", "body": HUMAN}
    entry = _waiting(world)
    entry["asks"] = [{"issue": 5, "question": "実機で確かめたか", "why": "information"}]
    assert [i["result"] for i in _status(tmp_path, monkeypatch, entry)] == [status.HUMAN_WORK]
    assert notices._repo_notices(MAIN, entry)[0][2] == "human_work"
    assert len(notices._repo_notices(MAIN, entry)) == 1


ASKED_DECIDE = "decide: 通知の文面に英語も足すか"
CHOSEN_BY_HUMAN = "## 着手の条件\n\n- human: 作るなら開発者が選ぶ\n"
ANSWER_AT = "2026-12-23T00:00:00+00:00"


def _answered_line(option: str) -> str:
    """`ndf ask` の回答を写した Issue の `## 進行`。"""
    issues = Issues(f"## 着手の条件\n\n- {ASKED_DECIDE}\n")
    answer = {"option": option, "note": "1 行目\n2 行目", "by": "オーナー", "at": ANSWER_AT}
    decisions.apply_answer({"answer": answer, decisions.DECIDE: {"issue": 123, decisions.CONDITION: ASKED_DECIDE}}, issues)
    return leftover.progress_of(issues.bodies[123]) or ""


NDF_LINES = {
    "レフェリー": lambda: decisions.decided_line(
        "棚卸しの判断待ち（前倒し: 利用先が待つ）", "前倒しを反映する", "Value 5\n作るかは human: の行のとおり開発者が選ぶ"
    ),
    **{f"回答の{o['label']}": partial(_answered_line, o["label"]) for o in decisions.OPTIONS},
}


@pytest.mark.parametrize("before", ["", "\n## 進行\n\n前の記録\n"], ids=["進行が無い", "前の記録がある"])
@pytest.mark.parametrize("written", NDF_LINES.values(), ids=NDF_LINES.keys())
def test_NDF_が進行に書いた行だけが増えても_人が選ぶ前の_Issue_は始まらず_人が結果を書くと始まる(
    written: Callable[[], str], before: str
) -> None:
    """条件待ちになった後にレフェリーが棚卸しの判断を `## 進行` に書くと、人が選ぶ前に始まった（#7102）。"""
    world = Fake([])
    world.waiting[5] = {"updated_at": "t1", "body": CHOSEN_BY_HUMAN + before}
    entry = _waiting(world)
    noted = CHOSEN_BY_HUMAN + (before or "\n## 進行\n\n") + f"{written()}\n"
    world.waiting[5] = {"updated_at": "t2", "body": noted}
    observe.read_waits(world, MAIN, entry)  # type: ignore[arg-type]
    assert ([w["issue"] for w in entry[shape.WAITS]], entry["queue"], world.calls) == ([5], [], [])
    world.waiting[5] = {"updated_at": "t3", "body": f"{noted}- 作ると決めた\n"}
    observe.read_waits(world, MAIN, entry)  # type: ignore[arg-type]
    assert (entry[shape.WAITS], entry["queue"]) == ([], [5])
