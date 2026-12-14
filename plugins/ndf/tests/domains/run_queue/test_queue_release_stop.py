"""人の「まだ出さない」を計画に残し、人が出すと送るか添えた条件が満ちるまでもう一度問わない。質問が出る前の回答も受け取る（#6110）。"""

from __future__ import annotations

from typing import Any

import pytest
from ndf.domains.queue import settle, shape, status
from ndf.domains.run import record

from .test_queue_plan import MAIN, Fake, answer

# 本番へ入れる前に承認が必要なリポジトリの決まり
GATED = {"phase": "production", "approval": {"production": True}}
WISH = [{"text": "要望"}]


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


def _settle(world: Fake, entry: dict[str, Any], wishes: list[dict[str, Any]], **over: Any) -> list[str]:
    return settle.settle_answer(world, MAIN, entry, {"answer": answer(**over), "rules": GATED}, wishes)


def _asked() -> dict[str, Any]:
    """承認が必要なリポジトリで、patch を出すかを問うている計画。"""
    entry = shape.new_entry()
    assert _settle(Fake([]), entry, [], release="patch") == []
    assert entry["release_ask"] is not None
    return entry


def _outlook(entry: dict[str, Any]) -> dict[str, Any]:
    return status.release_outlook(shape.initial() | {"repos": {MAIN: entry}}, MAIN)


def test_まだ出さないの後に_PR_がマージされても質問が出ず_status_に止めと解き方が出る() -> None:
    entry, world = _asked(), Fake([])
    _settle(world, entry, WISH, release=None, release_answered=True)
    assert (entry["release_ask"], entry["release"], entry["release_stop"]) == (None, None, {"until": None, "evidence": "値"})
    for level in ("patch", "minor"):  # 次の PR がマージされた後の判断で、AI がまた出すと決めてももう一度問わない
        assert _settle(world, entry, [], release=level) == []
        assert (entry["release_ask"], entry["release"]) == (None, None)
    outlook = _outlook(entry)
    assert outlook["state"] == "stopped" and "まだ出さない" in outlook["reason"] and "ndf queue --ask" in outlook["reason"]


def test_まだ出さないの後に人が出すと送ると止めが解けてその種別で出る() -> None:
    entry, world = _asked(), Fake([])
    _settle(world, entry, WISH, release=None, release_answered=True)
    _settle(world, entry, WISH, release="minor", release_answered=True)
    assert (entry["release_stop"], entry["release_ask"], entry["release"], entry["release_held"]) == (None, None, "minor", None)


def test_条件を添えたまだ出さないは_条件の_Issue_が閉じると_1_回だけもう一度問う() -> None:
    entry, world = _asked(), Fake([])
    _settle(world, entry, WISH, release=None, release_answered=True, release_until=42)
    assert entry["release_stop"]["until"] == 42 and "#42 が閉じると" in _outlook(entry)["reason"]
    _settle(world, entry, [], release="patch")
    assert entry["release_ask"] is None  # #42 が開いている間は問わない
    world.closed.add(42)
    _settle(world, entry, [], release="patch")
    assert (entry["release_stop"], entry["release_ask"]["level"]) == (None, "patch")  # 条件が満ちてもう一度問う
    _settle(world, entry, WISH, release=None, release_answered=True, release_until=42)
    _settle(world, entry, [], release="patch")
    assert entry["release_ask"] is None  # 満ちた条件のまま、また「まだ出さない」と回答すれば問わない
    assert _outlook(entry)["state"] == "stopped"


def test_条件の_Issue_が閉じたかを読めなければ止めを残す(monkeypatch: pytest.MonkeyPatch) -> None:
    entry, world = shape.new_entry(), Fake([])
    _settle(world, entry, WISH, release=None, release_answered=True, release_until=42)
    monkeypatch.setattr(world, "issue_closed", lambda main, number: 1 / 0)
    errors = _settle(world, entry, [], release="patch")
    assert entry["release_stop"] is not None and entry["release_ask"] is None and "#42" in errors[0]


@pytest.mark.parametrize("rules", [GATED, None])
def test_質問が出る前に届いた_minor_で出すはもう一度問わずに_minor_で出る(rules: Any) -> None:
    entry = shape.new_entry()
    judged = {"answer": answer(release="minor", release_answered=True), **({"rules": rules} if rules else {})}
    assert settle.settle_answer(Fake([]), MAIN, entry, judged, WISH) == []
    assert (entry["release_ask"], entry["release"], entry["release_held"]) == (None, "minor", None)


def test_要望の無い判断の回答では出さず_止めも作らない() -> None:
    entry = shape.new_entry()
    _settle(Fake([]), entry, [], release="minor", release_answered=True)
    assert (entry["release"], entry["release_ask"]["level"]) == (None, "minor")
    _settle(Fake([]), entry, [], release=None, release_answered=True)
    assert entry["release_stop"] is None
