"""`ndf supervisor` が既にある blocked by を足しても成功とし、要望の中の 1 つの操作の失敗で要望ごと断らない（#6730）。"""

from __future__ import annotations

from typing import Any

import pytest
from ndf.adapters import github
from ndf.domains.queue import settle, shape, wish_runs
from ndf.domains.queue import world as world_mod
from ndf.domains.run import issues, record

from .test_queue_plan import MAIN, Fake, answer


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


def _refused(status: int, *reasons: str) -> github.GitHubError:
    """GitHub が `status` と理由 `reasons` で断った失敗。"""
    exc = github.GitHubError(f"GitHub が断った（{status}）", status)
    exc.reasons = reasons
    return exc


class _Hub:
    """blocked by を足す要求を `refusal` で断る（None なら受ける）GitHub。Issue の id は番号の 100 倍。"""

    repo = "o/r"

    def __init__(self, refusal: Any) -> None:
        self.refusal, self.posted = refusal, []

    def rest(self, method: str, path: str, payload: Any = None) -> Any:
        if method == "GET":
            return {"id": int(path.rsplit("/", 1)[1]) * 100}
        self.posted.append((path, payload))
        if self.refusal is not None:
            raise self.refusal


def _settle(monkeypatch: pytest.MonkeyPatch, refusal: Any) -> tuple[dict[str, Any], list[str]]:
    """判断が #1 の blocked by に #9 を足すと回答した計画を、本物の Issue の書き込みで行う。"""
    hub = _Hub(refusal)
    monkeypatch.setattr(world_mod.World, "_issues", lambda self, main: issues.GitHubIssues.of(hub))  # type: ignore[arg-type]
    world = Fake([])
    world.block = object.__new__(world_mod.World).block  # type: ignore[method-assign]
    entry = {**shape.new_entry(), "authors": "all"}
    got = answer(queue=[1, 2], blocked_by=[{"issue": 1, "by": 9, "evidence": "1 は 9 の直しが前提"}])
    errors = settle.settle_answer(world, MAIN, entry, {"answer": got}, [])  # type: ignore[arg-type]
    assert hub.posted == [("/repos/o/r/issues/1/dependencies/blocked_by", {"issue_id": 900})]
    return entry, errors


def test_既にある依存を足すと_GitHub_の_422_を成功として扱い_その_Issue_を流さない(monkeypatch: pytest.MonkeyPatch) -> None:
    taken = _refused(422, "Validation failed", "Target issue has already been taken")
    entry, errors = _settle(monkeypatch, taken)
    assert (errors, entry["blocked"]) == ([], [1])  # 計画の blocked に入った Issue は流さない


@pytest.mark.parametrize(
    "refusal",
    [_refused(422, "Validation failed", "Target issue is closed"), _refused(403, "Resource not accessible by integration")],
)
def test_ほかの理由で断られた依存は失敗として残す(monkeypatch: pytest.MonkeyPatch, refusal: github.GitHubError) -> None:
    entry, errors = _settle(monkeypatch, refusal)
    assert len(errors) == 1 and errors[0].startswith("#1 の blocked by に #9 を足せない")
    assert entry["blocked"] == []


class _Failing(Fake):
    """blocked by を足す操作だけが失敗する外の口。"""

    def block(self, main: str, issue: int, by: int) -> None:
        raise RuntimeError("GitHub に届かない")


def test_要望の中の_1_つの操作が失敗しても_ほかの操作は行い_要望は反映として失敗した操作だけを理由に返す() -> None:
    wishes = [{"text": "#2 を流して、#1 は #9 の後にする"}]
    entry = {**shape.new_entry(), "authors": "all"}
    got = answer(queue=[2], blocked_by=[{"issue": 1, "by": 9, "evidence": "人の要望"}])
    errors = settle.settle_answer(_Failing([]), MAIN, entry, {"answer": got}, wishes)  # type: ignore[arg-type]
    assert entry["queue"] == [2]  # 流すと頼んだ #2 はキューに入る
    rows = wish_runs.outcomes(entry, wishes, errors)
    assert [(r["result"], len(r["reasons"])) for r in rows] == [(wish_runs.REFLECTED, 1)]
    assert rows[0]["reasons"][0].startswith("#1 の blocked by に #9 を足せない")


def test_流すと頼んだ_Issue_がキューに入らなければ_今までどおり断る() -> None:
    wishes = [{"text": "#4 を流す"}]
    entry = {**shape.new_entry(), "authors": "all", "blocked": [4]}
    world = Fake([])
    world.waiting_for = {4: [{"repo": "o/r", "number": 9}]}  # 読み直しても blocked by が残る
    errors = settle.settle_answer(world, MAIN, entry, {"answer": answer()}, wishes)  # type: ignore[arg-type]
    assert [r["result"] for r in wish_runs.outcomes(entry, wishes, errors)] == [wish_runs.REFUSED]
