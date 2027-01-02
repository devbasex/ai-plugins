"""サブリポジトリとして扱うリポジトリ（計画が残した決まりがある）では、`ndf supervisor` が課題発見と負債の測りを自動で始めず、棚卸しの AI に
流してよい範囲の中だけを見せる（#7103）。決めていなければ今までどおりに始める。外の口（`World`）は偽物に差し替える。"""

from __future__ import annotations

import functools
import os
from pathlib import Path
from typing import TypeVar

import git_sandbox
import pytest
from ndf.contracts import result
from ndf.core import places, sub_repository
from ndf.core.sub_repository import is_sub_repository
from ndf.domains.backlog import sub_scope
from ndf.domains.queue import debt_patrol, discover, shape, stocktake_run
from ndf.domains.queue.world import World
from ndf.domains.run.spend import Spend
from ndf.domains.settings import write

from .test_queue_debt_patrol import Patrolling
from .test_queue_discover import Discovering
from .test_queue_plan import Fake
from .test_queue_stocktake import hand

_World = TypeVar("_World", bound=Fake)
SCOPE = "label:nd-factory-needs"


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    main = tmp_path / "clone"
    main.mkdir()
    git_sandbox.sh(main, "init", "-q")
    return main


def _decide(clone: Path, sub: bool) -> None:
    """メインの設定で決まるサブリポジトリか、決まらないリポジトリかを、計画と同じ記録に残す。"""
    sub_repository.write_rule(places.resolve("ndf-run", clone), False if sub else None)


def test_サブとして扱うかはリポジトリごとに決まり_決めなければサブでない(clone: Path, tmp_path: Path) -> None:
    assert not is_sub_repository(clone, os.environ)
    _decide(clone, True)
    assert is_sub_repository(clone, os.environ)
    assert not is_sub_repository(tmp_path, os.environ)  # ほかのリポジトリには効かない


def _reads_clone(world: _World) -> _World:
    """サブリポジトリとして扱うかを、本物の `World` と同じく 計画が残した記録から読ませる。"""
    world.is_sub_repository = functools.partial(World.is_sub_repository, world)  # type: ignore[arg-type,assignment]
    return world


@pytest.mark.parametrize("sub", [False, True])
def test_サブでは時期が来ても課題発見を自動で始めない(clone: Path, sub: bool) -> None:
    _decide(clone, sub)
    world = _reads_clone(Discovering())
    assert discover.discover_startable(str(clone), shape.new_entry(), world, 0) is not sub  # type: ignore[arg-type]


@pytest.mark.parametrize("sub", [False, True])
def test_サブでは契機に当たっても負債を自動で測らない(clone: Path, sub: bool) -> None:
    _decide(clone, sub)
    world = _reads_clone(Patrolling())
    world.merged = 10
    state = shape.initial()
    entry = state["repos"][str(clone)] = shape.new_entry()
    debt_patrol.observe_debt(world, state, str(clone), entry)  # type: ignore[arg-type]
    assert world.launched() == ([] if sub else [("debt", "マージ 10 本")])


@pytest.mark.parametrize(("sub", "seen"), [(False, "本人の担当と、担当者のいないものだけ"), (True, SCOPE)])
def test_サブの棚卸しの指示は_流してよい範囲の中だけを見せる(clone: Path, monkeypatch: pytest.MonkeyPatch, sub: bool, seen: str) -> None:
    assert write.set_value(clone, "queue.scope", SCOPE, "local")["status"] == result.OK
    _decide(clone, sub)
    prompts: list[str] = []

    def call_ai(prompt: str, *_args: object) -> tuple[dict[str, object], Spend, None]:
        prompts.append(prompt)
        return {"pending": [], "summary": "済んだ"}, Spend(), None

    monkeypatch.setattr(stocktake_run, "call_ai", call_ai)
    hand(monkeypatch, 1)
    stocktake_run.ai_ask(clone, None, (), sub_scope.stocktake_scope(clone, os.environ))("diff", "v1.0.0", ())
    (line,) = [row for row in prompts[0].splitlines() if row.startswith("- 見てよい Issue: ")]
    assert seen in line and (SCOPE in line) is sub
