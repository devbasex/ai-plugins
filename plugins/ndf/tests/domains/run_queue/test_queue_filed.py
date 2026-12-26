"""`ndf supervisor` が流す中で起票した Issue（版上げのリファクタリング・課題発見・確かめ）に、計画の流してよい範囲のラベル（`queue.scope`）を
付け、付けられなければ「範囲の外に起票した」を計画の結果に出す（#6683）。外の口（`World`）は偽物に差し替える。"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import authors, events, filed, plan, shape, verify_cycle, verify_plan, verify_results, wait
from ndf.domains.queue.scope import INSIDE, SCOPE

from .test_queue_discover import Discovering, _ago, _record
from .test_queue_plan import MAIN, Fake, _close, _quick_rest, _turn_with_wish, answer  # noqa: F401 自動で使う fixture も持ち込む
from .test_queue_release_run import Releasing
from .test_queue_verify_cycle import Verifying, _waiting
from .test_queue_verify import RESTART, _body

LABEL = {"kind": "label", "name": "nd-factory-needs"}


def _issue(number: int) -> str:
    return f"https://github.com/o/r/issues/{number}"


def _labeled(world: Fake) -> dict[int, set[str]]:
    """`world` を、Issue ごとのラベルで範囲を読み、範囲へ入れるとラベルを足す外の口にする。範囲を `queue.scope=label:nd-factory-needs` に決める。"""
    labels: dict[int, set[str]] = {}

    def in_scope(main: str, wanted: Any) -> authors.Inside:
        return authors.Inside("all", sorted(n for n, got in labels.items() if wanted is None or wanted["name"] in got), {})

    def put_in_scope(main: str, number: int, wanted: Mapping[str, str]) -> None:
        labels.setdefault(number, set()).add(wanted["name"])

    world.in_scope = in_scope  # type: ignore[method-assign]
    world.put_in_scope = put_in_scope  # type: ignore[attr-defined]
    world.scopes[MAIN] = LABEL
    return labels


def test_範囲をラベルで絞った計画で版上げが起票したリファクタリングの_Issue_にそのラベルが付く(tmp_path: Path) -> None:
    world = Releasing([answer(release="patch"), answer()], [{"state": "done", "filed": [_issue(77)]}])
    labels = _labeled(world)
    plan.turn(tmp_path, world, [MAIN])
    assert world.released() == [("release", "patch")]
    state = plan.turn(tmp_path, world)  # 版上げが終わり、負債のリファクタリングの Issue #77 を起票していた
    assert labels == {77: {"nd-factory-needs"}}
    assert 77 in state["repos"][MAIN][INSIDE]  # 範囲の中の Issue として判断が待機へ入れられる


def test_範囲をラベルで絞った計画で課題発見が起票した_Issue_にそのラベルが付く(tmp_path: Path) -> None:
    world = Discovering([answer(), answer(), answer()], concurrency=2)
    labels = _labeled(world)
    plan.turn(tmp_path, world, [MAIN])
    world.active = False  # 課題発見が終わり、#41 を起票した
    world.record = _record(_ago(0))
    state = plan.turn(tmp_path, world)
    assert labels == {41: {"nd-factory-needs"}}
    assert 41 in state["repos"][MAIN][INSIDE]


def test_範囲をラベルで絞った計画で確かめの仕分けが切り出した作業の_Issue_にそのラベルが付く(tmp_path: Path) -> None:
    world = Verifying()
    labels = _labeled(world)
    world.sort = verify_plan.WORK
    world.apply_sort = lambda main, row, sorted_: {"sort": sorted_["sort"], "closed": False, "filed": _issue(302)}  # type: ignore[method-assign]
    _waiting(world, {101: _body(RESTART)})
    state = plan.turn(tmp_path, world, [MAIN])
    assert labels == {302: {"nd-factory-needs"}}
    assert 302 in state["repos"][MAIN][INSIDE]


def test_確かめが通らなかった行の不具合と_検知で期待と違った不具合の_Issue_にも範囲のラベルが付く(monkeypatch: pytest.MonkeyPatch) -> None:
    world = Verifying()
    labels = _labeled(world)
    state = shape.initial()
    entry = state["repos"][MAIN] = shape.new_entry()
    entry[SCOPE] = LABEL
    run = {"issue": 201, "environment": "trial-session", "rows": [], "state": shape.RUNNING, "retry_at": None, "tries": 0}
    entry[shape.VERIFY] = {**verify_cycle.new_verify(), "runs": [run]}
    failed = {"issue": 101, "text": RESTART, "result": verify_results.FAILED, "checked": False, "closed": False, "filed": _issue(301)}
    world.results[201] = {"state": "finished", "results": [failed], "retry_at": None}  # ndf verify が通らなかった行の不具合を起票した
    world.watch_rows = lambda main: [{"number": 400, "body": "検知"}]  # type: ignore[method-assign]
    world.settle_watch = lambda main, number, verdict: _issue(401)  # type: ignore[method-assign]
    monkeypatch.setattr(verify_results, "watch_verdict", lambda body, counts: verify_results.FAILED)
    verify_cycle.observe_verify(world, MAIN, entry)
    filed.put_filed(world, state, MAIN, entry)
    assert labels == {301: {"nd-factory-needs"}, 401: {"nd-factory-needs"}}
    assert filed.JUST_FILED not in entry  # 入れた番号は残さない（次の周で入れ直さない）


def test_範囲のラベルを付けられなければ_範囲の外に起票したと計画の結果に出す() -> None:
    world = Fake([])

    def refused(main: str, number: int, wanted: Any) -> None:
        raise RuntimeError("ラベルを付ける権限が無い")

    world.put_in_scope = refused  # type: ignore[attr-defined]
    state = shape.initial()
    entry = state["repos"][MAIN] = shape.new_entry()
    entry[SCOPE] = LABEL
    filed.note_filed(entry, [_issue(77)])
    filed.put_filed(world, state, MAIN, entry)  # type: ignore[arg-type]
    assert 77 not in entry[INSIDE]
    (event,) = events.events_of(state)
    assert (event["kind"], event["name"]) == (events.FILED_OUTSIDE, "#77")
    assert "label:nd-factory-needs" in event["reason"]
    got = wait.wait_result("queue", wait.Seen(state, [event], 0, event["seq"], wait.EVENT))
    assert "範囲の外に起票した（理由は reason）: #77" in got["summary"]
    assert [(i["name"], i["result"]) for i in got["items"]] == [("#77", events.FILED_OUTSIDE)]
    assert event["kind"] in events.WAKE  # 待ちを終えて、オーガナイザーへすぐ届く


def test_範囲を決めていなければラベルを付けず_計画の範囲の中に足す() -> None:
    world = Fake([])
    state = shape.initial()
    entry = state["repos"][MAIN] = shape.new_entry()
    filed.note_filed(entry, [_issue(77), None, 78])
    filed.put_filed(world, state, MAIN, entry)  # type: ignore[arg-type]
    assert (entry[INSIDE], events.events_of(state)) == ([77, 78], [])


def test_起票した番号を_前に残した分へ種類ごとに足し_読めない番号だけなら何も残さない() -> None:
    """現状固定: 今の実装の出力を期待値にした（#7309）。"""
    entry: dict[str, Any] = {}
    filed.note_filed(entry, [None, "", "https://github.com/o/r/issues/new"], 10, True, "docs")
    assert entry == {}
    filed.note_filed(entry, [78, _issue(77) + "/"])
    assert entry == {filed.JUST_FILED: [77, 78]}
    filed.note_filed(entry, [77], 10, True, "docs")
    filed.note_filed(entry, [76, 77], 11, True, "health")
    assert entry == {
        filed.JUST_FILED: [76, 77, 78],
        filed.FILED_FROM: {"76": 11, "77": 11},
        filed.FILED_WISHED: [77, 76, 77],
        filed.FILED_BY: {"76": "health", "77": "health"},
    }
