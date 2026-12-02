"""索引の 1 件の計画の読み（`machine.read_indexed`。#4044）の今の振る舞いを固定する。

保存先と接続先がそろうかの判定・締め切りの選び方・読めない計画にする例外を、DB を開く関数を差し替えて値で確かめる。
時間は `time.monotonic` を差し替えて決め、実際には待たない。"""

from __future__ import annotations

import contextlib
import types
from pathlib import Path

import pytest

from ndf import contracts
from ndf.core import durable
from ndf.progress import store
from ndf.progress.lane import machine

DB = {"url": "sqlite:////r/state.db", "exact": True}
NOW = 100.0


def _place(store_root="/r", db=DB, plan_id="plan:p", cwd="/c", plan="q1"):
    return machine.PlanPlace(plan_id, cwd, plan, store_root, db)


@pytest.fixture
def opened(monkeypatch):
    """DB を開く関数を記録するだけにし、開いた引数を返す。読みは `read_view` の代わりに空のレーンを返す。"""
    calls = []

    @contextlib.contextmanager
    def fake_open(url, root, deadline=None, keep=True, read_only=False):
        calls.append({"url": url, "root": root, "deadline": deadline, "keep": keep, "read_only": read_only})
        yield "st"

    monkeypatch.setattr(store, "open_existing", fake_open)
    monkeypatch.setattr(store, "run_within", lambda st, body, deadline: machine.PlanLanes("plan:p", (("w", True),)))
    monkeypatch.setattr(machine, "time", types.SimpleNamespace(monotonic=lambda: NOW))
    monkeypatch.setattr(store, "budget", lambda url, peer_wait: 5.0)
    return calls


@pytest.mark.parametrize("place", [_place(db=None), _place(store_root=None), _place(None, None)])
def test_a_place_missing_the_store_or_the_db_is_not_opened(place, monkeypatch, opened):
    """保存先か接続先の片方でも欠けた索引は、接続先を解かず、開かずに `<作業ディレクトリ>:<計画>` の読めない計画にする。"""
    monkeypatch.setattr(store, "indexed_url", lambda *a: pytest.fail("接続先を解いた"))
    assert machine.read_indexed(place, {}) == machine.PlanLanes("/c:q1", readable=False)
    assert opened == []


def test_machine_seats_counts_each_half_place_as_legacy(monkeypatch):
    """保存先か接続先の片方でも欠けた索引の計画は、`machine_seats` が legacy に数え、読めない計画に載せる。"""
    places = [_place(db=None, plan_id="plan:a", cwd="/a"), _place(store_root=None, plan_id="plan:b", cwd="/b")]
    monkeypatch.setattr(machine, "indexed", lambda: places)
    monkeypatch.setattr(store, "open_existing", lambda *a, **k: pytest.fail("開いた"))
    assert machine.machine_seats({}) == machine.Seated((), ("/a:q1", "/b:q1"), 2)


def test_the_db_is_opened_read_only_with_the_store_of_the_index(opened):
    """そろった所在は、索引の保存先と解いた接続先を、ロックを残さず読み取り専用で開く。"""
    assert machine.read_indexed(_place(), {}) == machine.PlanLanes("plan:p", (("w", True),))
    assert opened == [{"url": "sqlite:////r/state.db", "root": Path("/r"), "deadline": NOW + 5.0, "keep": False, "read_only": True}]


def test_the_budget_is_taken_from_the_url_and_the_peer_wait(monkeypatch, opened):
    """計画 1 件の予算は、解いた接続先と `parallel-run.touches` の `peer_wait` から求める。"""
    seen = []
    monkeypatch.setattr(store, "budget", lambda url, peer_wait: seen.append((url, peer_wait)) or 7.0)
    monkeypatch.setattr(machine.limits, "value", lambda policy, key: ("v", policy, key))
    machine.read_indexed(_place(), {})
    assert seen == [("sqlite:////r/state.db", ("v", store.TOUCHES, "peer_wait"))]
    assert opened[0]["deadline"] == NOW + 7.0


@pytest.mark.parametrize(("until", "deadline"), [(None, NOW + 5.0), (NOW + 9.0, NOW + 5.0), (NOW + 2.0, NOW + 2.0)])
def test_the_deadline_is_the_earlier_of_the_budget_and_the_whole_call(until, deadline, opened):
    machine.read_indexed(_place(), {}, until=until)
    assert [c["deadline"] for c in opened] == [deadline]


@pytest.mark.parametrize("until", [NOW, NOW - 1.0])
def test_a_deadline_already_reached_is_not_opened(until, opened):
    """呼び出し全体の締め切りが今と同じか過ぎていれば、計画ごとの予算が残っていても開かずに読めない計画にする（境界の今ちょうども
    開かない）。"""
    assert machine.read_indexed(_place(), {}, until=until) == machine.PlanLanes("/c:q1", readable=False)
    assert opened == []


def test_a_zero_budget_is_not_opened(monkeypatch, opened):
    monkeypatch.setattr(store, "budget", lambda url, peer_wait: 0.0)
    assert machine.read_indexed(_place(), {}) == machine.PlanLanes("/c:q1", readable=False)
    assert opened == []


def test_an_unresolved_url_is_not_opened(monkeypatch, opened):
    monkeypatch.setattr(store, "indexed_url", lambda db, environ: None)
    assert machine.read_indexed(_place(), {}) == machine.PlanLanes("/c:q1", readable=False)
    assert opened == []


def test_the_environ_is_passed_to_resolve_the_url(monkeypatch, opened):
    seen = []
    monkeypatch.setattr(store, "indexed_url", lambda db, environ: seen.append((db, environ)) or "sqlite:////r/state.db")
    machine.read_indexed(_place(), {"K": "v"})
    assert seen == [(DB, {"K": "v"})]


@pytest.mark.parametrize("where", ["indexed_url", "budget", "open_existing", "run_within"])
@pytest.mark.parametrize("error", [contracts.ContractError("x"), durable.StoreStopped("x"), OSError("x")])
def test_an_unreadable_error_anywhere_makes_an_unreadable_plan(where, error, monkeypatch, opened):
    """接続先の解き・予算・開く・読むのどこで読めない例外が出ても、読めない計画にする。"""

    def boom(*a, **k):
        raise error

    monkeypatch.setattr(store, where, boom)
    assert machine.read_indexed(_place(), {}) == machine.PlanLanes("/c:q1", readable=False)


def test_other_errors_are_not_swallowed(monkeypatch, opened):
    """読めない計画の例外に無いものは、そのまま呼び手へ上げる。"""

    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(store, "open_existing", boom)
    with pytest.raises(RuntimeError):
        machine.read_indexed(_place(), {})
