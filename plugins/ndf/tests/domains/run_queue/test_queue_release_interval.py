"""自動の PATCH を前のバージョンから最短の間隔が過ぎるまで待たせ、人の要望と MINOR・MAJOR の判断で待ちを終える（#6076）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import observe, plan, settle, settle_release, shape, starts, status
from ndf.domains.run import record

from .test_queue_plan import MAIN, Fake, answer


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


def test_前のバージョンから間隔の内は自動の_PATCH_を出さずに残し_過ぎたら出す(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2], release="patch")], concurrency=1)
    world.hold_reason = "間が無い"
    state = plan.turn(tmp_path, world, [MAIN])
    assert not any(c[0] == "release" for c in world.calls)
    outlook = status.release_outlook(state, MAIN)
    assert (outlook["state"], outlook["level"], outlook["held"]) == ("held", "patch", ["間が無い"])
    world.hold_reason = None
    state = plan.turn(tmp_path, world)
    assert ("release", "patch") in world.calls  # 判断し直さずに、残した判断で出す
    assert state["repos"][MAIN]["release"] is None


def test_間隔を測れない間と版上げが動いている間は自動の_PATCH_を待たせたままにする(monkeypatch: pytest.MonkeyPatch) -> None:
    world, entry = Fake([]), {**shape.new_entry(), "release": "patch", "release_held": settle_release.UNMEASURED}
    monkeypatch.setattr(world, "releasing", lambda main: True)
    observe.read_release_hold(world, MAIN, entry)
    assert entry["release_held"] == settle_release.UNMEASURED
    monkeypatch.setattr(world, "releasing", lambda main: False)
    monkeypatch.setattr(world, "release_hold", lambda main: 1 / 0)
    observe.read_release_hold(world, MAIN, entry)
    assert entry["release_held"] == settle_release.UNMEASURED


@pytest.mark.parametrize(
    ("over", "wished", "expected"),
    [
        ({"release": "patch"}, False, ("patch", settle_release.UNMEASURED, False)),
        ({"release": "patch", "release_answered": True}, True, ("patch", None, False)),  # 人が今すぐ出すと求めた
        ({"release": None, "release_answered": True}, True, (None, None, False)),  # 人がまだ出さないと求めた
        ({"release": "minor"}, False, (None, None, True)),  # 待たせた PATCH を質問に置き換える
        ({"release": "minor", "release_answered": True}, True, (None, None, True)),  # 問うていない MINOR は、回答と読まれても質問にする
    ],
)
def test_待たせている_PATCH_は人の要望ですぐ出すか取りやめ_MINOR_と決まれば質問に置き換える(
    over: dict[str, Any], wished: bool, expected: tuple[Any, ...]
) -> None:
    entry = {**shape.new_entry(), "release": "patch", "release_held": "間が無い"}
    wishes = [{"text": "要望"}] if wished else []
    assert settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(**over)}, wishes) == []
    assert (entry["release"], entry["release_held"], entry["release_ask"] is not None) == expected


def test_版上げの_PR_の承認は間隔を待たずに続きを起動し_待たせている_PATCH_は承認なしに続けない() -> None:
    approval = {"pr": "https://github.com/o/r/pull/19", "version": "12.2.1", "head": "abc"}
    waiting = shape.release_row("patch", shape.WAITING, approval=approval, reason="承認を待つ")
    entry = {**shape.new_entry(), "release_run": waiting, "release_held": "間が無い"}
    judged = {"answer": answer(release="patch", release_answered=True)}
    assert settle.settle_answer(Fake([]), MAIN, entry, judged, [{"text": "今すぐ出す"}]) != []  # PR もバージョンも挙げていない
    assert (entry["release"], entry["release_run"]) == (None, waiting)
    assert settle.settle_answer(Fake([]), MAIN, entry, judged, [{"text": "#19 を承認する"}]) == []
    state = {**shape.initial(), "repos": {MAIN: entry}}
    assert starts.plan_starts(state, Fake([]), False) == [(MAIN, 0, starts.APPROVE_RELEASE)]


def test_次のバージョンの見込みは判断の結果と理由を持つ(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = Fake(
        [answer(queue=[1], evidence="前のバージョンから 3 行"), answer(release="patch", evidence="利用先が #70 を待つ")], concurrency=1
    )
    state = plan.turn(tmp_path, world, [MAIN])
    assert status.release_outlook(shape.initial() | {"repos": {MAIN: shape.new_entry()}}, MAIN)["state"] == "unjudged"
    assert status.release_outlook(state, MAIN) == {"state": "not_yet", "level": None, "reason": "前のバージョンから 3 行",
                                                 "judged_at": state["judgments"][-1]["at"]}  # fmt: skip
    monkeypatch.setattr(world, "releasing", lambda main: True)
    world.states[1] = ("stopped", "check", "検査が落ちた")
    state = plan.turn(tmp_path, world)
    got = status.release_outlook(state, MAIN)
    # 動いている版上げが終わってから間隔を測るので、それまで待たせる
    assert (got["state"], got["level"], got["reason"]) == ("held", "patch", "利用先が #70 を待つ")
