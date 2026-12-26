"""テーマの残りを待たせている止まりの知らせと、止めた理由の無くなった実行の流し直しの頼み（#7242）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import events, plan, shape, start_waits, theme_stalls, themes, wait
from ndf.domains.run import halt, record

from .test_queue_plan import MAIN, Fake, _entry, answer
from .test_queue_themes import REPO, after, issue


def _state(bodies: dict[int, str], **over: Any) -> dict[str, Any]:
    """1 つのテーマの Issue（番号 → 本文）のある計画。本文に着手の条件のある Issue は条件待ちにする。"""
    entry = _entry(**{"name": REPO, **over})
    count = len(bodies)
    themes.put_themes(entry, [themes.theme_row(issue(n, f"棚 {i}/{count}", body), REPO) for i, (n, body) in enumerate(bodies.items(), 1)])
    marked = [{"number": n, "updated_at": "t", "body": body} for n, body in bodies.items() if "着手の条件" in body]
    entry[shape.WAITS] = start_waits.refreshed_waits(marked, [])
    return {**shape.initial(), "repos": {MAIN: entry}}


def _stopped(number: int, why: str | None = None) -> list[dict[str, Any]]:
    return [{"issue": number, "state": halt.USER_STOP, "step": "implement", "reason": halt.with_why(halt.REASON, why)}]


def _told(world: Fake, state: dict[str, Any], kind: str) -> list[tuple[str, str]]:
    """もう 1 周分を知らせた後の、種類 `kind` の事象（名前・本文）。"""
    theme_stalls.note_stalls(world, state)  # type: ignore[arg-type]
    return [(e["name"], e["reason"]) for e in events.events_of(state) if e["kind"] == kind]


def condition(line: str) -> str:
    return f"## 着手の条件\n\n- [ ] {line}\n"


def test_人が止めた実行が残りを待たせていると_理由と_間の_Issue_を通して待つ件数を_1_回だけ知らせる() -> None:
    state = _state({1: "", 2: after(1), 3: after(2), 4: ""}, stuck=_stopped(1))
    world = Fake([])
    [(name, text)] = _told(world, state, events.THEME_HELD)
    assert name == "#1" and "残り 2 件（#2・#3）" in text and halt.REASON in text
    assert len(_told(world, state, events.THEME_HELD)) == 1  # 次の周では繰り返さない
    entry = state["repos"][MAIN]
    entry["stuck"] = []
    _told(world, state, events.THEME_HELD)
    entry["stuck"] = _stopped(1)
    assert len(_told(world, state, events.THEME_HELD)) == 2  # 流し直した後にまた止めたら、また知らせる


def test_待つ残りの無い止まりと_残りどうしの順番の_after_は知らせない() -> None:
    assert _told(Fake([]), _state({1: "", 2: ""}, stuck=_stopped(1)), events.THEME_HELD) == []
    assert _told(Fake([]), _state({1: "", 2: after(1)}, running=[1]), events.THEME_HELD) == []


@pytest.mark.parametrize(
    ("line", "what"), [("after: o/other#50", "着手の条件"), ("human: API キーを発行する", "人の作業")], ids=["着手の条件", "人の作業"]
)
def test_着手の条件と人の作業も_理由と待つ件数を_1_回だけ知らせる(line: str, what: str) -> None:
    world, state = Fake([]), _state({1: condition(line), 2: after(1), 3: ""})
    [(name, text)] = _told(world, state, events.THEME_HELD)
    assert name == "#1" and "残り 2 件（#1・#2）" in text and what in text and line in text
    assert len(_told(world, state, events.THEME_HELD)) == 1


def test_同じ条件を待つ_Issue_は_1_件の知らせにまとめ_1_件だけの条件待ちと_check_の行は知らせない() -> None:
    same = condition("after: o/other#50")
    [(name, text)] = _told(Fake([]), _state({1: same, 2: same, 3: ""}), events.THEME_HELD)
    assert name == "#1" and "残り 2 件（#1・#2）" in text
    assert _told(Fake([]), _state({1: same, 2: ""}), events.THEME_HELD) == []
    assert _told(Fake([]), _state({1: condition("check: staging: 開く"), 2: after(1)}), events.THEME_HELD) == []


def test_止めた理由に挙げた_Issue_がすべて閉じたら_流し直しを_1_回だけ頼む() -> None:
    world, state = Fake([]), _state({1: ""}, stuck=_stopped(1, "#50 と o/other#6 の直しを待つ"))
    world.closed_refs = {(None, 50)}
    assert _told(world, state, events.RERUN_WANTED) == []
    world.closed_refs.add(("o/other", 6))
    [(name, text)] = _told(world, state, events.RERUN_WANTED)
    assert name == "#1" and "#50" in text and "#1 を流す" in text
    assert len(_told(world, state, events.RERUN_WANTED)) == 1


def test_Issue_を挙げない理由と_閉じたかを読めないときは_流し直しを頼まない(monkeypatch: pytest.MonkeyPatch) -> None:
    world = Fake([])
    assert _told(world, _state({1: ""}, stuck=_stopped(1)), events.RERUN_WANTED) == []

    def broken(*_args: Any) -> Any:
        raise OSError("読めない")

    monkeypatch.setattr(world, "condition_states", broken)
    assert _told(world, _state({1: ""}, stuck=_stopped(1, "#50 を待つ")), events.RERUN_WANTED) == []


def test_計画の周で止まりを読むと_待ちがオーガナイザーへ戻り_Slack_へは送らない(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1]), answer()])
    world.theme_rows = lambda main: [themes.theme_row(i, REPO) for i in (issue(1, "棚 1/2"), issue(2, "棚 2/2", after(1)))]
    world.waiting = {2: {"updated_at": "t", "body": after(1)}}
    try:
        plan.turn(tmp_path, world, [MAIN])
        world.states[1], world.lines = (halt.USER_STOP, "implement", halt.REASON), 10**6
        state = plan.turn(tmp_path, world)
    finally:
        record.stop_dbos()
    [event] = [e for e in state["events"] if e["kind"] == events.THEME_HELD]
    assert events.THEME_HELD in events.WAKE and wait._item(event)["result"] == "theme_held"
    assert world.notices == []


@pytest.mark.parametrize(("kind", "mark"), [("github", "#"), ("redmine", "#R")], ids=["github", "redmine"])
def test_知らせと頼みの文は番号を管理先の書き方で書き_事象の名前は変えない(kind: str, mark: str) -> None:
    held = _state({1: "", 2: after(1)}, stuck=_stopped(1, "#50 と o/other#6 の直しを待つ"), **{shape.TRACKER: kind})
    world = Fake([])
    world.closed_refs = {(None, 50), ("o/other", 6)}
    [(name, text)] = _told(world, held, events.THEME_HELD)
    assert name == "#1" and f"（{mark}2）を、人が止めた {mark}1 が" in text
    [(name, text)] = [(e["name"], e["reason"]) for e in events.events_of(held) if e["kind"] == events.RERUN_WANTED]
    assert name == "#1" and f"人が止めた {mark}1 の理由に挙がる {mark}50・o/other#6 が" in text and f"「{mark}1 を流す」" in text
    waiting = _state({1: condition("human: API キーを発行する"), 2: after(1)}, **{shape.TRACKER: kind})
    [(_name, text)] = _told(world, waiting, events.THEME_HELD)
    assert f"（{mark}1・{mark}2）を、{mark}1 の人の作業が" in text
