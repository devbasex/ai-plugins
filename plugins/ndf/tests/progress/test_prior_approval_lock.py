"""`run_approval.prior_approval` が、回答と共有する排他の中で承認ゲートを済ませる振る舞い。

排他を待ったら読んだ対象を捨てて書かず、待たなければ `v` を読んだ後に事象が増えていないときだけ済ませる事象を書く。
どちらも None を返して、呼び手に次の手を決め直させる。
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from ndf.progress import model, run_approval, store

STAGE = "design"
STEP = "gate"


class FakeEnv:
    def __init__(self) -> None:
        self.forgot = 0

    def sleep(self, _seconds: float) -> None:
        return None

    def forget(self) -> None:
        self.forgot += 1


class FakeHands:
    def __init__(self, unchanged: bool = True) -> None:
        self.machine_id = "m1"
        self.env = FakeEnv()
        self.st = object()
        self.unchanged = unchanged
        self.written: list[tuple[object, tuple[model.EventDraft, ...]]] = []
        self.reported = 0
        self.in_lock = False
        self.written_in_lock: list[bool] = []

    def write_if_unchanged(self, v, *drafts):
        self.written_in_lock.append(self.in_lock)
        self.written.append((v, drafts))
        return self.unchanged

    def report(self, v, m):
        self.reported += 1
        return {"reported": True}


def _answer() -> model.Event:
    draft = model.EventDraft("answer", "user", STAGE, payload={"answer": "approved"}, reason="承認")
    return model.Event(7, datetime.now(timezone.utc), draft)


def _move(held_finish=None, step=True, progress=True):
    s = SimpleNamespace(name=STAGE)
    st = SimpleNamespace(id=STEP, gate="design") if step else None
    pr = SimpleNamespace(held_finish=held_finish, generation=3) if progress else None
    return SimpleNamespace(stage=s, step=st, progress=pr)


@pytest.fixture
def lock(monkeypatch):
    """排他の偽物。`state["waited"]` を渡し、中にいる間は手の `in_lock` を立てる。"""
    state = {"waited": False, "hands": None, "entered": 0}

    @contextmanager
    def fake(st, machine_id, sleep):
        state["entered"] += 1
        h = state["hands"]
        h.in_lock = True
        try:
            yield state["waited"]
        finally:
            h.in_lock = False

    monkeypatch.setattr(store, "approval_lock_after_answer", fake)
    monkeypatch.setattr(run_approval.invoke, "is_listen", lambda step: True)
    return state


def _found(monkeypatch, answer):
    monkeypatch.setattr(run_approval, "standing_approval", lambda d, v, s, step: answer)


def test_without_waiting_it_writes_the_passed_step_inside_the_lock(monkeypatch, lock):
    d = FakeHands()
    lock["hands"] = d
    answer = _answer()
    _found(monkeypatch, answer)
    v = SimpleNamespace(machine_id="m1", rev=5)

    assert run_approval.prior_approval(d, v, _move()) is None

    assert lock["entered"] == 1
    assert d.written_in_lock == [True]
    assert d.env.forgot == 0
    ((seen, drafts),) = d.written
    assert seen is v
    (draft,) = drafts
    assert draft.row_key == STAGE
    assert draft.rev == 5
    assert draft.payload["step"] == STEP
    assert draft.payload["status"] == run_approval.FINISHED
    assert draft.payload["generation"] == 3
    assert draft.payload["report"]["metrics"] == {"answer": "approved", "seq": 7}


def test_a_refused_unchanged_write_still_returns_none(monkeypatch, lock):
    d = FakeHands(unchanged=False)
    lock["hands"] = d
    _found(monkeypatch, _answer())

    assert run_approval.prior_approval(d, SimpleNamespace(machine_id="m1", rev=1), _move()) is None
    assert len(d.written) == 1
    assert d.env.forgot == 0


def test_after_waiting_it_forgets_the_target_and_writes_nothing(monkeypatch, lock):
    d = FakeHands()
    lock["hands"] = d
    lock["waited"] = True
    _found(monkeypatch, _answer())

    assert run_approval.prior_approval(d, SimpleNamespace(machine_id="m1", rev=1), _move()) is None
    assert lock["entered"] == 1
    assert d.written == []
    assert d.env.forgot == 1


def test_without_a_standing_approval_it_reports_without_the_lock(monkeypatch, lock):
    d = FakeHands()
    lock["hands"] = d
    _found(monkeypatch, None)

    assert run_approval.prior_approval(d, SimpleNamespace(machine_id="m1", rev=1), _move()) == {"reported": True}
    assert lock["entered"] == 0
    assert d.written == []


@pytest.mark.parametrize("move", [_move(held_finish="manual"), _move(step=False), _move(progress=False)])
def test_held_or_incomplete_moves_report_without_the_lock(monkeypatch, lock, move):
    d = FakeHands()
    lock["hands"] = d
    _found(monkeypatch, _answer())

    assert run_approval.prior_approval(d, SimpleNamespace(machine_id="m1", rev=1), move) == {"reported": True}
    assert lock["entered"] == 0
    assert d.written == []
