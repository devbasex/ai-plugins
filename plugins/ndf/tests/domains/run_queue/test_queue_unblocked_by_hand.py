"""人が GitHub で外した blocked by に `ndf supervisor` が気づき、流せる Issue を待ちに残さない（#6792）。

GitHub は blocked by を外しても Issue の `updated_at` を変えないので、開いている一覧の写しの差分の読みには現れない。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import plan
from ndf.domains.queue.shape import UNBLOCK
from ndf.domains.queue.issue_rows import REQUEUE_WHY
from ndf.domains.run import record

from . import test_queue_open_list as listed
from .test_queue_plan import MAIN, Fake, _turn_with_wish, answer
from .test_queue_waits import _items

BY = {"repo": "o/r", "number": 1715}
# オーガナイザーが blocked by を外した後に、3 件を先頭から流すよう頼んだ要望（番号を挙げた句に流す語が無い）
WISH = "#1760・#1761・#1762 の blocked by を外した。先頭から流して"
NAMED = [1760, 1761, 1762]


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


def _judged_with_wish(tmp_path: Path, freed: set[int]) -> dict[str, Any]:
    """3 件が写しで blocked のまま、判断が 3 件をキューの先頭に置いた周の後の状態。`freed` は GitHub で blocked by が外れた Issue。"""
    world = Fake([answer(), answer(queue=NAMED), answer(queue=NAMED)], concurrency=0)  # スロットを空けず、キューに残す
    world.waiting_for = {n: [BY] for n in NAMED}
    plan.turn(tmp_path, world, [MAIN])
    world.freed = freed  # 写しの集計（waiting_for）は古いまま
    return _turn_with_wish(tmp_path, world, WISH)


def test_判断がキューに置いた_Issue_は写しで_blocked_でも依存を読み直し_外れていればキューに入れて反映したと返す(tmp_path: Path) -> None:
    state = _judged_with_wish(tmp_path, set(NAMED))
    entry = state["repos"][MAIN]
    assert (entry["queue"][:3], entry["blocked"], entry[UNBLOCK]) == (NAMED, [], [])
    assert [(w["result"], w["reasons"]) for w in state["judgments"][-1]["wishes"]] == [("reflected", [])]


def test_要望が挙げて判断がキューに置いた_Issue_がキューに入らなければ_反映したとせず理由を返す(tmp_path: Path) -> None:
    state = _judged_with_wish(tmp_path, {1760})  # #1761・#1762 は GitHub でも blocked by が残る
    entry = state["repos"][MAIN]
    assert (entry["queue"][:1], entry["blocked"]) == ([1760], [1761, 1762])
    (wish,) = state["judgments"][-1]["wishes"]
    assert wish["result"] == "refused"
    assert all(any(f"#{n}" in r for r in wish["reasons"]) for n in (1761, 1762))  # キューに入らなかった Issue ごとに理由がある
    assert not any("#1760" in r for r in wish["reasons"])


class _Hub(listed.Hub):
    """開いている一覧に加え、Issue ごとの blocked by を GraphQL で返す GitHub。`blockers` は Issue → 開いた blocked by の番号。"""

    def __init__(self, rows: list[dict[str, Any]], blockers: dict[int, list[int]]) -> None:
        super().__init__(rows)
        self.blockers = blockers

    def aliased(self, selections: dict[str, str]) -> dict[str, Any]:
        def node(by: int) -> dict[str, Any]:
            return {"number": by, "state": "OPEN", "html_url": f"https://github.com/o/r/issues/{by}"}

        found = {int(n): self.rows.get(int(n)) for n in selections}
        return {
            n: {"title": r["title"], "state": "OPEN", "blockedBy": {"nodes": [node(b) for b in self.blockers.get(int(n), [])]}}
            for n, r in found.items()
            if r is not None
        }


def test_読み直して_blocked_by_が外れた_Issue_は_一覧の写しの古い集計でも次の周に_blocked_にしない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [{**listed.issue(n), "issue_dependencies_summary": {"blocked_by": 1, "blocking": 0}} for n in (5, 6)]
    hub = _Hub([*rows, listed.issue(7, listed.NEW)], {5: [1715], 6: [1715]})  # #7 が新しいので、#5・#6 は差分に現れない
    world = listed.world_of(monkeypatch, tmp_path, hub)
    world.fresh_issues()
    assert world.blocked(listed.MAIN) == [5, 6]
    hub.blockers = {6: [1715]}  # 人が #5 の blocked by を外した。GitHub の集計は 0 になるが updated_at は変わらない
    hub.rows[5] = {**hub.rows[5], "issue_dependencies_summary": {"blocked_by": 0, "blocking": 0}}
    world.fresh_issues()
    assert world.blocked(listed.MAIN) == [5, 6]  # 差分の読みには現れない
    assert world.blocked(listed.MAIN, [5, 6]) == [6]  # 判断がキューに置いた Issue は読み直す
    world.fresh_issues()
    assert world.blocked(listed.MAIN) == [6]  # 次の周も、写しの古い集計で blocked にしない


def test_status_は待ちが外れたら先頭へ戻す_Issue_を件数の上限によらず理由を添えて出す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocked = list(range(1, 31))
    got = _items(tmp_path, monkeypatch, blocked=blocked, authors="all", **{UNBLOCK: [25, 3]})
    rows = [(i["name"], i["reason"]) for i in got["items"] if i["result"] == "blocked"]
    assert [name for name, why in rows if why == REQUEUE_WHY] == ["#3", "#25"]
    assert len([name for name, why in rows if why is None]) == 20  # ほかは件数の上限で切る
    assert got["metrics"]["repos"][0]["blocked_total"] == 30
