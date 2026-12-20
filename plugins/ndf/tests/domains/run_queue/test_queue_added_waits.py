"""流している間に `## 着手の条件` へ行が足されて止まった `ndf run` を、止まりでなく条件待ちとして捌く。人の作業待ちに置いても
章の行を残し、開いた質問への回答で条件が揃ったと読める（#6617）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import decisions, plan, referee, shape, start_waits, status
from ndf.domains.queue import world as world_mod
from ndf.domains.run import claims, record, start_conditions

from .test_queue_plan import MAIN, Fake, _quick_rest, answer  # noqa: F401 周の休みを短くする
from .test_queue_verifications import Issues

DESIGN = "decide: 設計の承認: https://github.com/o/r/pull/12"
BODY = f"本文\n\n## 着手の条件\n\n- [x] after: #3\n- {DESIGN}\n"
ADDED = ("stopped", "pr", f"{claims.ADDED_WAITS}: {DESIGN}")


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


class Added(Fake):
    """本物と同じく、足された条件を待つ Issue にラベルを付け（条件待ちの一覧に載り）、本文を変えずに返す。"""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.unlabelable = False

    def wait_added(self, main: str, number: int) -> dict[str, Any]:
        self.calls.append(("wait_added", number))
        if self.unlabelable:
            raise RuntimeError("GitHub に届かない")
        self.waiting[number] = {"updated_at": "t1", "body": BODY}
        return {"number": number, "updated_at": None, "body": BODY}


def _stopped(tmp_path: Path, state: tuple[str, str, str], unlabelable: bool = False) -> tuple[Added, dict[str, Any]]:
    """#5 を流し、`state` で止まった周まで流す。後の周の判断は何も決めない。"""
    world = Added([answer(queue=[5]), *(answer() for _ in range(8))], concurrency=2)
    world.unlabelable = unlabelable
    plan.turn(tmp_path, world, [MAIN])
    world.states[5] = state
    return world, plan.turn(tmp_path, world)["repos"][MAIN]


def _rows_of(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, number: int) -> list[str]:
    """`ndf supervisor --status` の項目のうち、Issue `number` の行の result。"""
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    return [i["result"] for i in status.state_result("queue", tmp_path, None)["items"] if i.get("name") == f"#{number}"]


def test_足された条件で止まった_Issue_は止まりに入らず_レフェリーも数えず_何周しても状態は_1_行だけ(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world, entry = _stopped(tmp_path, ADDED)
    assert entry["stuck"] == [] and shape.waiting_issues(entry) == {5}
    assert len(_rows_of(tmp_path, monkeypatch, 5)) == 1
    world.lines = 1200  # 次の周も判断が回るが、止まりとして捌かず、流し直さない
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert sum(c[0] == "judge" for c in world.calls) >= 2
    assert (entry["stuck"], entry["queue"], entry[shape.REFEREE_TRIES]) == ([], [], {})
    assert referee.escalated_stops(entry) == set()
    assert len(_rows_of(tmp_path, monkeypatch, 5)) == 1
    assert world.calls.count(("launch", 5)) == 1


def test_足された行が満たされたら_判断を待たずに流し直す(tmp_path: Path) -> None:
    world, _ = _stopped(tmp_path, ADDED)
    world.closed_refs.add((None, 3))
    world.waiting[5] = {"updated_at": "t2", "body": BODY.replace(f"- {DESIGN}", f"- [x] {DESIGN}")}
    world.states[5] = ("running", None, None)  # 本物の ndf run は止まった工程（pr）の続きから流す（test_run_recheck）
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert ("unlabel", 5) in world.calls and world.calls.count(("launch", 5)) == 2
    assert (entry[shape.WAITS], entry["stuck"], entry["running"]) == ([], [], [5])


@pytest.mark.parametrize(
    ("state", "unlabelable"),
    [
        (("stopped", "pr", "AI が何も変えなかった"), False),  # ほかの理由の止まり
        (ADDED, True),  # 条件待ちのラベルを付けられなければ、今までどおり止まりにする
    ],
)
def test_ほかの理由の止まりは今までどおり止まりにする(tmp_path: Path, state: tuple[str, str, str], unlabelable: bool) -> None:
    world, entry = _stopped(tmp_path, state, unlabelable)
    assert [(s["issue"], s["reason"]) for s in entry["stuck"]] == [(5, state[2])]
    assert shape.waiting_issues(entry) == set()
    assert ("wait_added", 5) in world.calls if unlabelable else ("wait_added", 5) not in world.calls


class _Tracker(Issues):
    def __init__(self, body: str) -> None:
        super().__init__(body)
        self.labels: list[tuple[int, str]] = []

    def add_label(self, number: int, name: str) -> None:
        self.labels.append((number, name))


def _people(monkeypatch: pytest.MonkeyPatch) -> _Tracker:
    """#123 を人の作業待ちに置いた本物の外の口の、偽の Issue の管理先。"""
    tracker = _Tracker(BODY)
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_issues", lambda _main: tracker)
    assert world.wait_for_people(MAIN, 123, "人が実機で確かめる") is None
    return tracker


def test_人の作業待ちに置いても_着手の条件の行は残り_人の作業が足される(monkeypatch: pytest.MonkeyPatch) -> None:
    tracker = _people(monkeypatch)
    assert tracker.labels == [(123, start_conditions.LABEL)]
    assert start_conditions.conditions_text(tracker.bodies[123]) == f"- [x] after: #3\n- {DESIGN}\n- human: 人が実機で確かめる"


def test_人の作業待ちに置いた後_開いた質問に承認すると回答すると_決めることが揃ったと読む(monkeypatch: pytest.MonkeyPatch) -> None:
    tracker = _people(monkeypatch)
    answered = {
        "answer": {"option": decisions.APPROVE, "note": None, "by": "オーナー", "at": "2026-12-20T00:00:00+00:00"},
        decisions.DECIDE: {"issue": 123, decisions.CONDITION: DESIGN},
    }
    assert decisions.apply_answer(answered, tracker)["checked"]
    [row] = start_waits.refreshed_waits([{"number": 123, "updated_at": "t2", "body": tracker.bodies[123]}], [])
    assert start_waits.decisions_of(row) == []  # 残るのは人の作業と、周が読み直す after: の行だけ
    assert start_conditions.DECIDE not in [c["kind"] for c in start_waits.unmet_of(row)]
