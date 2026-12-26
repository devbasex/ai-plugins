"""`ndf supervisor` が利用者向けの文書を巡回する時期と、終わった巡回の扱い（#7224）: 変更行数と本番のリリースのそれぞれで 1 回始め、最短の間隔の中・
コードが変わっていないとき・設定が無いときは始めない。作った Issue はサブリポジトリでも範囲へ入れて判断へ渡す。外の口（`World`）は偽物に差し替える。"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.queue import doc_patrol, events, history, plan, shape, status
from ndf.domains.queue.doc_patrol_run import Setting
from ndf.domains.queue.doc_patrol_world import Changes
from ndf.domains.queue.scope import INSIDE
from ndf.domains.run.spend import Spend

from .test_queue_filed import _labeled
from .test_queue_plan import MAIN, Fake, _close, _quick_rest, answer  # noqa: F401 自動で使う fixture も持ち込む

SETTING = Setting("docs/help.json", None, 3000, True, 3)
AI_REPO = "devbasex/ai-plugins"
DONE = {
    "at": "2026-12-26T00:00:00+00:00", "trigger": "x", "read": 2, "filed": [{"repo": AI_REPO, "number": 88}], "found": 3, "hidden": 0,
    "dropped": [], "seconds": 9.0, "error": None, "summary": "直す所 3 件", **Spend(usd=1.5).fields(),
}  # fmt: skip


def _ago(days: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")


class Patrolling(Fake):
    """巡回の設定・記録・コードの変更を持ち、巡回の起動を記録する外の口。`active` の間は巡回が動いている。"""

    def __init__(self) -> None:
        super().__init__([answer() for _ in range(4)])
        self.setting: Optional[Setting] = SETTING
        self.record: Optional[dict[str, Any]] = {"commit": "a1", "at": _ago(4), "version": "v1", "hidden": []}
        self.changes, self.active, self.result = Changes(3001, "v1"), False, dict(DONE)

    def doc_setting(self, main: str) -> Optional[Setting]:  # type: ignore[override]
        return self.setting

    def doc_record(self, main: str) -> Optional[dict[str, Any]]:
        return self.record

    def doc_changes(self, main: str, since: str) -> Changes:
        assert self.record is not None and since == self.record["commit"]
        return self.changes

    def note_doc_version(self, main: str, version: str) -> None:
        self.record = {**(self.record or {}), "version": version}

    def doc_running(self, main: str) -> bool:
        return self.active

    def doc_patrol(self, main: str, trigger: str) -> None:
        self.calls.append(("docs", trigger))
        self.active = True

    def doc_result(self, main: str) -> dict[str, Any]:
        return dict(self.result)

    def launched(self) -> list[str]:
        return [c[1] for c in self.calls if c[0] == "docs"]


def _state() -> tuple[dict[str, Any], dict[str, Any]]:
    state = shape.initial()
    entry = state["repos"][MAIN] = {**shape.new_entry(), "name": AI_REPO}
    return state, entry


def _observe(world: Patrolling, state: dict[str, Any], paused: bool = False) -> list[str]:
    return doc_patrol.observe_docs(world, state, MAIN, state["repos"][MAIN], paused)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("changes", "launched"),
    [
        (Changes(3000, "v1"), []),
        (Changes(3001, "v1"), ["コードの変更 3001 行"]),
        (Changes(1, "v2"), ["リリース v2"]),
        (Changes(0, "v2"), []),  # リリースが出ても、コードが変わっていなければ始めない
    ],
)
def test_変更行数が決めた数を超えたか本番のリリースを出すと_1_回だけ巡回を始める(changes: Changes, launched: list[str]) -> None:
    world, (state, _entry) = Patrolling(), _state()
    world.changes = changes
    _observe(world, state)
    _observe(world, state)  # 流している間は 2 本目を起動しない
    assert world.launched() == launched


def test_コードの変わらないリリースの後の小さな変更では_前のリリースを契機にしない() -> None:
    world, (state, _entry) = Patrolling(), _state()
    world.changes = Changes(0, "v2")
    _observe(world, state)
    world.changes = Changes(1, "v2")
    _observe(world, state)
    assert world.launched() == []


@pytest.mark.parametrize("changes", [Changes(9999, "v1"), Changes(9999, "v2")])
def test_最短の間隔の中では_どちらの契機に当たっても始めない(changes: Changes) -> None:
    world, (state, _entry) = Patrolling(), _state()
    world.changes, world.record = changes, {**(world.record or {}), "at": _ago(2.9)}
    _observe(world, state)
    assert world.launched() == []


@pytest.mark.parametrize("setting", [None, SETTING._replace(changed_lines=0, on_release=False)])
def test_設定が無いか契機を切ったリポジトリでは始めない(setting: Optional[Setting]) -> None:
    world, (state, _entry) = Patrolling(), _state()
    world.setting, world.changes = setting, Changes(9999, "v2")
    _observe(world, state)
    assert world.launched() == []


def test_まだ巡回していなければ起点を決めるために始める() -> None:
    world, (state, _entry) = Patrolling(), _state()
    world.record = None
    _observe(world, state)
    assert world.launched() == [doc_patrol.FIRST]


@pytest.mark.parametrize("why", ["paused", "leaving", "auth", "usage", "running"])
def test_中断_外す途中_認証切れ_使用率の上限_前の巡回の_Issue_を流している間は始めない(why: str) -> None:
    world, (state, entry) = Patrolling(), _state()
    changed: dict[str, Any] = {"leaving": True} if why == "leaving" else {"auth": {"claude": "切れた"}} if why == "auth" else {}
    if why == "running":
        changed = {doc_patrol.DOC_LAST: dict(DONE), "running": [88]}
    entry.update(changed)
    state["usage"] = {"slots": 0} if why == "usage" else None
    _observe(world, state, paused=why == "paused")
    assert world.launched() == []


def test_失敗したら理由を事象に残し_最短の間隔がたつまでやり直さない() -> None:
    world, (state, entry) = Patrolling(), _state()
    _observe(world, state)
    world.active, world.result = False, {**DONE, "at": _ago(0), "filed": [], "error": "GitHub を読めない"}
    _observe(world, state)
    assert events.events_of(state)[-1]["reason"] == "GitHub を読めない"
    _observe(world, state)
    assert len(world.launched()) == 1
    entry[doc_patrol.DOC_LAST]["at"] = _ago(3)
    _observe(world, state)
    assert len(world.launched()) == 2


def test_サブリポジトリでも巡回し_作った_Issue_に範囲のラベルが付いて判断へ渡り_結果が状態と履歴で読める(tmp_path: Path) -> None:
    world = Patrolling()
    labels = _labeled(world)
    world.is_sub_repository = lambda main: True
    world.repo_name = AI_REPO  # type: ignore[attr-defined]
    first = plan.turn(tmp_path, world, [MAIN])
    assert world.launched() == ["コードの変更 3001 行"]
    assert shape.slots_used(first) == 0
    first["repos"][MAIN]["name"] = AI_REPO
    entry = first["repos"][MAIN]
    world.active = False
    happened = _observe(world, first)
    plan.filed.put_filed(world, first, MAIN, entry)  # type: ignore[arg-type]
    history.write_ended(tmp_path, MAIN, entry)
    assert labels == {88: {"nd-factory-needs"}} and 88 in entry[INSIDE]
    assert f"{AI_REPO}#88" in happened[0]
    shown = status._repo_metrics(MAIN, entry, first)["doc_patrol"]
    assert (shown["at"], shown["trigger"], shown["read"], shown["usd"]) == (DONE["at"], "コードの変更 3001 行", 2, 1.5)
    row = history.read(tmp_path, datetime.now(timezone.utc) - timedelta(days=1))[-1]
    assert (row["kind"], row["reason"], row["ok"], row["usage"]["usd"]) == ("doc_patrol", "コードの変更 3001 行", True, 1.5)


def test_目次だけの直しは_計画にあるほかのリポジトリの範囲へ入れる() -> None:
    world, (state, entry) = Patrolling(), _state()
    other = state["repos"]["/nd-factory"] = {**shape.new_entry(), "name": "devbasex/nd-factory"}
    entry[doc_patrol.DOC_RUN] = {"at": _ago(0), "trigger": "x"}
    world.result = {**DONE, "filed": [*DONE["filed"], {"repo": "devbasex/nd-factory", "number": 7}]}  # type: ignore[misc]
    _observe(world, state)
    plan.filed.put_filed(world, state, "/nd-factory", other)  # type: ignore[arg-type]
    plan.filed.put_filed(world, state, MAIN, entry)  # type: ignore[arg-type]
    assert (other[INSIDE], entry[INSIDE]) == ([7], [88])
