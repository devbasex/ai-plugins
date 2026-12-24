"""人の「まだ出さない」を計画に残し、人が出すと送るか添えた条件が満ちるまでもう一度問わない。質問が出る前の回答も受け取る（#6110）。"""

from __future__ import annotations

from typing import Any

import pytest
from ndf.domains.queue import judge_materials, settle, shape, status
from ndf.domains.run import record
from strategy_fixture import section

from .test_queue_plan import MAIN, Fake, answer

# 本番へ入れる前に承認が必要なリポジトリの決まり
GATED = judge_materials.repo_rules({"phase": "production", "branch_strategy": section("web-develop")}, "develop")
# 承認が不要なリポジトリの決まり（MINOR・MAJOR は起動の前に問う）
OPEN = judge_materials.repo_rules({"phase": "initial", "branch_strategy": section("plugin")}, "main")
NOT_YET = [{"text": "12.3.0 はまだ出さない"}]
PULL = "https://github.com/o/r/pull/19"


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


def _settle(world: Fake, entry: dict[str, Any], wishes: list[dict[str, Any]], **over: Any) -> list[str]:
    return settle.settle_answer(world, MAIN, entry, {"answer": answer(**over), "rules": OPEN}, wishes)


def _asked() -> dict[str, Any]:
    """承認が不要なリポジトリで、minor を出すかを問うている計画。"""
    entry = shape.new_entry()
    assert _settle(Fake([]), entry, [], release="minor") == []
    assert entry["release_ask"] is not None
    return entry


def _outlook(entry: dict[str, Any]) -> dict[str, Any]:
    return status.release_outlook(shape.initial() | {"repos": {MAIN: entry}}, MAIN)


def test_まだ出さないの後に_PR_がマージされても質問が出ず_status_に止めと解き方が出る() -> None:
    entry, world = _asked(), Fake([])
    assert _settle(world, entry, NOT_YET, release=None, release_answered=True) == []
    assert (entry["release_ask"], entry["release"], entry["release_stop"]) == (None, None, {"until": None, "evidence": "値"})
    for level in ("patch", "minor"):  # 次の PR がマージされた後の判断で、AI がまた出すと決めてももう一度問わず、出さない
        assert _settle(world, entry, [], release=level) == []
        assert (entry["release_ask"], entry["release"], entry["release_run"]) == (None, None, None)
    outlook = _outlook(entry)
    assert outlook["state"] == "stopped" and "まだ出さない" in outlook["reason"] and "ndf supervisor --ask" in outlook["reason"]


def test_版上げの_PR_の承認にまだ出さないと回答しても止めを残す() -> None:
    entry, world = shape.new_entry(), Fake([])
    entry["release_run"] = shape.release_row("patch", shape.WAITING, approval={"version": "12.2.1", "pr": PULL})
    assert _settle(world, entry, [{"text": "#19 はまだ出さない"}], release=None, release_answered=True) == []
    assert entry["release_run"] is None and entry["release_stop"] is not None
    _settle(world, entry, [], release="patch")
    assert (entry["release"], entry["release_ask"]) == (None, None)


@pytest.mark.parametrize("wish", ["minor で出す", "12.3.0 で出す"])
def test_まだ出さないの後に人が出すと送ると止めが解けてその種別で出る(wish: str) -> None:
    entry, world = _asked(), Fake([])
    _settle(world, entry, NOT_YET, release=None, release_answered=True)
    assert _settle(world, entry, [{"text": wish}], release="minor", release_answered=True) == []
    assert (entry["release_stop"], entry["release_ask"], entry["release"], entry["release_held"]) == (None, None, "minor", None)


def test_条件を添えたまだ出さないは_条件の_Issue_が閉じると_1_回だけもう一度問う() -> None:
    entry, world = _asked(), Fake([])
    _settle(world, entry, NOT_YET, release=None, release_answered=True, release_until=42)
    assert entry["release_stop"]["until"] == 42 and "#42 が閉じると" in _outlook(entry)["reason"]
    _settle(world, entry, [], release="minor")
    assert entry["release_ask"] is None  # #42 が開いている間は問わない
    world.closed.add(42)
    _settle(world, entry, [], release="minor")
    assert (entry["release_stop"], entry["release_ask"]["level"]) == (None, "minor")  # 条件が満ちてもう一度問う
    _settle(world, entry, NOT_YET, release=None, release_answered=True, release_until=42)
    _settle(world, entry, [], release="minor")
    assert entry["release_ask"] is None  # 満ちた条件のまま、また「まだ出さない」と回答すれば問わない
    assert _outlook(entry)["state"] == "stopped"


def test_条件の_Issue_が閉じたかを読めなければ止めを残す(monkeypatch: pytest.MonkeyPatch) -> None:
    entry, world = shape.new_entry(), Fake([])
    _settle(world, entry, [{"text": "#42 がマージされるまで出さない"}], release=None, release_answered=True, release_until=42)
    monkeypatch.setattr(world, "issue_closed", lambda main, number: 1 / 0)
    errors = _settle(world, entry, [], release="minor")
    assert entry["release_stop"] is not None and entry["release_ask"] is None and "#42" in errors[0]


@pytest.mark.parametrize("rules", [GATED, None])
def test_質問が出る前に届いた_minor_で出すはもう一度問わずに_minor_で出る(rules: Any) -> None:
    entry = shape.new_entry()
    judged = {"answer": answer(release="minor", release_answered=True), **({"rules": rules} if rules else {})}
    assert settle.settle_answer(Fake([]), MAIN, entry, judged, [{"text": "minor で出す"}]) == []
    assert (entry["release_ask"], entry["release"], entry["release_held"]) == (None, "minor", None)


def test_質問が出る前でもバージョン種別を挙げない回答では出さずに問う() -> None:
    entry = shape.new_entry()
    assert _settle(Fake([]), entry, [{"text": "出してよい"}], release="minor", release_answered=True) == []
    assert (entry["release"], entry["release_ask"]["level"]) == (None, "minor")


def test_要望の無い判断の回答では出さず_止めも作らない() -> None:
    entry = shape.new_entry()
    _settle(Fake([]), entry, [], release="minor", release_answered=True)
    assert (entry["release"], entry["release_ask"]["level"]) == (None, "minor")
    _settle(Fake([]), entry, [], release=None, release_answered=True)
    assert entry["release_stop"] is None
