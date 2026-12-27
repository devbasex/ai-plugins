"""メインリポジトリの設定（`queue.sub_patrols`）で決まるリポジトリを、clone の個人設定によらずサブリポジトリとして扱う（#7273）。

計画の周（`queue_observe`）が残す記録を、棚卸し・本人への割り当てなど、計画の外のプロセスの判定が読む。設定と記録は一時の git の本物を使う。
前の個人設定 `queue.sub_repository` が残っていても読まない（#7320）。"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import git_sandbox
import pytest
from ndf.contracts import result
from ndf.core.sub_repository import is_sub_repository
from ndf.domains.backlog import sub_scope
from ndf.domains.queue import plan, shape, take_ready
from ndf.domains.queue.scope import INSIDE, NEEDS_REASON, SCOPE
from ndf.domains.queue.sub_patrol_world import SubPatrolOps
from ndf.domains.queue.sub_patrols import DEBT, DISCOVER
from ndf.domains.queue.world import World
from ndf.domains.run.issues import GitHubIssues
from ndf.domains.settings import sub_move, write

from .test_queue_sub_patrols import TOOL, Places, places  # noqa: F401 fixture も持ち込む
from .test_queue_sub_reason import LABEL, Sub
from .test_queue_take_ready import Assigning, issue

NEEDED = "必要な理由: 要望"
CHOSEN = {"sub_patrols": {TOOL: {DISCOVER: {}}}}
# メインの設定と、残った前の個人設定ごとの、サブリポジトリとして扱うか
CASES: list[tuple[dict[str, Any], bool, bool]] = [(CHOSEN, False, True), (CHOSEN, True, True), ({}, False, False), ({}, True, False)]


class Cycling(SubPatrolOps, Sub):
    """サブリポジトリの判定と記録だけを、本物の `World` と同じく clone から読み書きする外の口。"""

    _run_folder = World._run_folder  # type: ignore[assignment]

    def __init__(self) -> None:
        super().__init__()
        self.is_sub_repository = lambda main: World.is_sub_repository(self, main)  # type: ignore[arg-type]


def _set_main(main: Path, queue: Mapping[str, Any]) -> None:
    (main / ".ndf/settings.json").write_text(json.dumps({"version": 1, "queue": queue}), encoding="utf-8")


def _personal(clone: Path, sub: bool) -> None:
    """前の個人設定が残った clone で、ほかの個人設定を書く。"""
    (clone / ".ndf/settings.local.json").write_text(json.dumps({"version": 1, "queue": {"sub_repository": sub}}), encoding="utf-8")
    assert write.set_value(clone, "queue.scope", "label:needs", "local", None, None)["status"] == result.OK


@pytest.fixture
def cycle(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """計画の周を 1 回流し、サブリポジトリの計画の行を返す。サブリポジトリには理由のある #1 と無い #2 が開いている。"""
    world = Cycling()
    world.add(1, NEEDED, "needs")
    world.add(2, "", "needs")
    monkeypatch.setitem(plan._ctx, "world", world)
    monkeypatch.setitem(plan._ctx, "folder", tmp_path / "plan")

    def run(clone: Path, *mains: Path) -> dict[str, Any]:
        repos = {str(clone): {**shape.new_entry(), "name": TOOL, SCOPE: LABEL}}
        repos |= {str(main): {**shape.new_entry(), "name": f"example/{main.name}"} for main in mains}
        world.scopes = {main: LABEL for main in repos}
        state, _ = plan.queue_observe({**shape.initial(), "repos": repos})
        return state["repos"][str(clone)]  # type: ignore[no-any-return]

    return run


def test_外すリポジトリは_続きだけを持つなら計画から消え_流している間は残る(
    cycle: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    kept, gone = str(tmp_path / "kept"), str(tmp_path / "gone")
    state = {**shape.initial(), "repos": {m: {**shape.new_entry(), "name": TOOL, "leaving": True, "running": [1]} for m in (kept, gone)}}
    state["repos"][gone][shape.AGAIN] = [1]
    monkeypatch.setattr(plan, "_observe_with_holds", lambda *_: [])
    plan._ctx["world"].scopes = {kept: LABEL, gone: LABEL}
    after, happened = plan.queue_observe(state)
    assert (list(after["repos"]), list(happened)) == ([kept], [kept])
    assert after["repos"][kept]["running"] == [1] and after["repos"][kept][shape.AGAIN] == []


@pytest.mark.parametrize(("chosen", "personal", "sub"), CASES)
def test_計画は_必要な理由の無い_Issue_を_サブリポジトリのときだけその周から流さない(
    places: Places,  # noqa: F811
    cycle: Any,
    chosen: dict[str, Any],
    personal: bool,
    sub: bool,
) -> None:
    main, clone = places.repo("main", chosen), places.repo("sub")
    _personal(clone, personal)
    entry = cycle(clone, main)
    assert (entry[NEEDS_REASON], entry[INSIDE]) == (sub, [1] if sub else [1, 2])
    assert not is_sub_repository(main, os.environ)


@pytest.mark.parametrize(("chosen", "personal", "sub"), CASES)
def test_計画の外の棚卸しと割り当ても_同じ判定で範囲と理由を絞る(
    places: Places,  # noqa: F811
    cycle: Any,
    chosen: dict[str, Any],
    personal: bool,
    sub: bool,
) -> None:
    main, clone = places.repo("main", chosen), places.repo("sub")
    _personal(clone, personal)
    cycle(clone, main)
    assert sub_scope.stocktake_scope(clone, os.environ) == ("label:needs" if sub else None)
    hub = Assigning([issue(1, body=NEEDED, labels=("needs",)), issue(2, labels=("needs",))])
    assert take_ready.take_ready(GitHubIssues.of(hub), clone, os.environ).numbers == ([1] if sub else [1, 2])


def test_メインの設定が変われば次の周で決め直し_読めない間は前の判定を保つ(
    places: Places,  # noqa: F811
    cycle: Any,
) -> None:
    main, clone = places.repo("main", CHOSEN), places.repo("sub")
    seen = []
    for queue in (CHOSEN, {"sub_patrols": {TOOL: {DEBT: {"days": "毎日"}}}}, {}):
        _set_main(main, queue)
        cycle(clone, main)
        seen.append(is_sub_repository(clone, os.environ))
    assert seen == [True, True, False]


def test_個人設定から移した後も_次の周から同じ範囲と理由で絞る(places: Places, cycle: Any) -> None:  # noqa: F811
    main, clone = places.repo("main"), places.repo("sub")
    git_sandbox.sh(clone, "remote", "set-url", "origin", f"https://github.com/{TOOL}.git")
    _personal(clone, True)
    assert sub_move.move_setting(clone, main)["status"] == result.OK
    entry = cycle(clone, main)
    assert "sub_repository" not in (clone / ".ndf/settings.local.json").read_text(encoding="utf-8")
    assert (entry[NEEDS_REASON], entry[INSIDE]) == (True, [1])
    assert sub_scope.stocktake_scope(clone, os.environ) == "label:needs"
