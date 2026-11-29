"""フェーズの境で待つか（#4050）。待たないスプリントの工程の順を縛る退行テスト（受け入れ条件 6）。

`after` を持たないレーン・`after` を始めから満たすレーンのスプリントの行・計画の外のスプリントは、実装の手前で待たずに、
定義の並びの順で工程を流す。作業は偽物で、ステートマシンの DB への書き込みだけが本物である。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from ndf.progress import command, gate, lane, plan, run, store
from plan_decls import REPO
from plan_decls import decl as _decl
from plan_decls import doc as _doc
from result_json import last_result

ISSUE = 3092


def _load_lanes():
    """同じ保存先のレーンの部品（lanes.py。偽の作業の結果と 1 手の打ち方）。"""
    spec = importlib.util.spec_from_file_location("lanes", Path(__file__).with_name("lanes.py"))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lanes = _load_lanes()


@pytest.fixture
def env(repo):
    values = lanes.values(repo, "sprint/s1")
    return run.Env(
        facts=lambda words, ctx, cwd: {w: True for w in words},
        launch=lambda st_, tid, cwd: None,
        invoker=lambda r, cwd, work_dir, answer: lanes.ok_result(r, values),
        prepare=lambda r, work_dir, cwd: None,  # 作業が偽物なのでプランの差し込みも組まない
        records=lambda cwd: lanes._NoRecords(),
        sleep=lambda _s: None,
    )


def _new(capsys, *extra: str) -> str:
    code = command.main(["new", "s1", "--mode", "light", "--issues", str(ISSUE), *extra])
    out = last_result(capsys.readouterr().out)
    assert code == 0, out
    return out["metrics"]["machine_id"]


def _outside(st, capsys):
    """計画の外のスプリント（`--parent` 無し）。"""
    return _new(capsys)


def _lane_without_after(st, capsys):
    """`after` を持たないレーンの 1 行目のスプリント。"""
    with store.transaction(st) as conn:
        pid = plan.create_plan(conn, REPO, _doc(_decl("a", [[ISSUE]])), True)
        view, _ = lane.read_plan(conn, pid)
    tid = _new(capsys, "--parent", view.lanes["a"].machine_id)
    with store.transaction(st) as conn:
        lane.start_row(conn, pid, "a", "r1", tid)
    return tid


def _lane_with_after_met(st, capsys):
    """`after` の指すレーンが先に終わっていて、`after` を始めから満たすレーンの 1 行目のスプリント。"""
    with store.transaction(st) as conn:
        pid = plan.create_plan(conn, REPO, _doc(_decl("a", [[1]]), _decl("b", [[ISSUE]], after=("a",))), True)
        view, _ = lane.read_plan(conn, pid)
        first = store.create_machine(conn, ("sprint", REPO, "first"), view.lanes["a"].machine_id, None, [])
        lane.start_row(conn, pid, "a", "r1", first)
        lane.end_row(conn, first, "completed", "workflow")
    tid = _new(capsys, "--parent", view.lanes["b"].machine_id)
    with store.transaction(st) as conn:
        lane.start_row(conn, pid, "b", "r1", tid)
    return tid


def _started(st, tid) -> list[str]:
    """工程を始めた順（行の最初の `started` の順）。"""
    seen: list[str] = []
    for e in run.read(st, tid).events:
        if e.draft.kind == "started" and e.draft.row_key and e.draft.row_key not in seen:
            seen.append(e.draft.row_key)
    return seen


@pytest.mark.parametrize("make", [_outside, _lane_without_after, _lane_with_after_met], ids=["outside", "no-after", "after-met"])
def test_a_sprint_that_needs_no_wait_flows_through_implementation_in_the_definition_order(st, repo, env, capsys, make):
    # 4050:6: 実装の手前で待たず、1 回の next で本番の承認ゲートまで進み、工程は定義の並びの順に始まる
    tid = make(st, capsys)
    flowing = gate.lane_env(env)
    first = lanes.turn(st, tid, repo, flowing)
    assert first["status"] == "gate" and first["metrics"]["stage"] == "デプロイ"
    lanes.answer(st, tid, "デプロイ", "approved", "人が回答した")
    done = lanes.turn(st, tid, repo, flowing)
    assert done["status"] == "ok" and done["metrics"]["state"] == "completed"
    snap = run.read(st, tid).snap
    assert _started(st, tid) == [s.name for s in snap.stages]
