"""版上げの PR の衝突（#7754）: 問うている間に衝突したら質問を取り下げて作り直し、承認を受けたら衝突する PR のマージを止める。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf.domains.queue import answers, observe, plan, shape, starts
from ndf.domains.queue import world as world_mod
from ndf.domains.run import release_held, release_hold

from .test_queue_plan import MAIN, Fake, _close, _quick_rest, _turn_with_wish, answer  # noqa: F401 自動で使う fixture も持ち込む
from .test_queue_release_run import APPROVAL, PULL, WAITING, Releasing

HEAD = "0123456789abcdef"
MATERIAL = {**APPROVAL, "head": HEAD}


class Conflicting(Fake):
    """版上げの PR がマージ先と衝突している（`fails` なら、GitHub を読めない）。"""

    fails = False

    def release_conflicted(self, main: str, material: Any) -> bool:
        if self.fails:
            raise RuntimeError("503")
        return True


def _asked(**over: Any) -> dict[str, Any]:
    row = shape.release_row("minor", "waiting", "出すか", approval={**MATERIAL, **over}, held=None)
    return {**shape.new_entry(), "release_run": row, "release_stop": None}


def _look(world: Fake, entry: dict[str, Any]) -> None:
    observe.observe_repo(world, MAIN, entry, None)  # type: ignore[arg-type]


def test_問うている間に衝突したら_回答の前に質問を取り下げ_同じ幅で作り直しを起動する() -> None:
    world, entry = Conflicting([]), _asked()
    _look(world, entry)
    assert entry["release_run"] is None
    assert "承認を待っていない" in str(answers.answer_refusal(entry, answers.RELEASE, HEAD))  # 古い PR への回答は受けない
    state = {**shape.initial(), "repos": {MAIN: entry}, "concurrency": 1}
    assert starts.plan_starts(state, world, False) == [(MAIN, 0, "minor")]  # 承認を付けずに起動するので、もう一度質問する


@pytest.mark.parametrize("over", [{"pr": "", "commit": "c"}, {"version": None}])
def test_PR_を作らない版上げと_本番ブランチを戻す_PR_の質問は取り下げない(over: dict[str, Any]) -> None:
    entry = _asked(**over)
    if over.get("version", "") is None:
        del entry["release_run"]["approval"]["version"]
    _look(Conflicting([]), entry)
    assert entry["release_run"]["state"] == "waiting"


def test_衝突を読めなければ_質問を残す() -> None:
    world, entry = Conflicting([]), _asked()
    world.fails = True
    _look(world, entry)
    assert (entry["release_run"]["state"], entry["release"]) == ("waiting", None)


def test_承認を受けた時から止め_版上げが動く間は触らず_終わったら外す(tmp_path: Path) -> None:
    yes = answer(release="patch", release_answered=True)
    world = Releasing([answer(release="patch"), yes], [WAITING])
    held: list[bool] = []
    release = world.release

    def started(main: str, level: str, approve: bool = False, by: Optional[str] = None) -> None:
        held.append(world.holding_release)
        release(main, level, approve, by)

    world.release = started  # type: ignore[method-assign]
    plan.turn(tmp_path, world, [MAIN])
    _turn_with_wish(tmp_path, world, f"{PULL} を承認する")
    assert held == [False, True]  # 続きを起動する前に、もう止めている
    assert world.holding_release  # 起動した版上げが引き継ぐまで外さない
    world.results = [{"state": "done"}]
    _turn_with_wish(tmp_path, world, "#1 を先に")
    assert not world.holding_release


@pytest.mark.parametrize(("approval", "want"), [({shape.APPROVED_HEAD: HEAD}, True), ({}, False)])
def test_ロックが外れるのを待つ版上げは_人の承認を持つ間だけ止めておく(approval: dict[str, Any], want: bool) -> None:
    world = Fake([])
    world.holding_release = True
    entry = {**shape.new_entry(), "release_run": shape.release_row("minor", shape.BUSY, "ほかが版上げ中", **approval)}
    answers.guard_release(world, MAIN, entry)  # type: ignore[arg-type]
    assert world.holding_release is want


def test_承認のメッセージを受けたその場で止める(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world, state = Fake([]), {**shape.initial(), "repos": {MAIN: _asked()}}
    monkeypatch.setitem(plan._ctx, "world", world)
    monkeypatch.setitem(plan._ctx, "folder", tmp_path)
    message = {"kind": answers.ANSWER, "repo": MAIN, "target": answers.RELEASE, "head": HEAD, "approved": True, "reason": None, "at": "t"}
    plan._absorb(state, message)
    plan._guard_releases(state)
    assert world.holding_release


def test_本物の口は_承認を待つ記録の_PR_と先頭で止め_PR_の無い記録では止めない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_run_folder", lambda _main: tmp_path)
    record = tmp_path / release_held.APPROVAL_FILE
    record.write_text(json.dumps({"commit": HEAD}))
    world.hold_for_release(MAIN)
    assert not (tmp_path / release_hold.RECORD).exists()
    record.write_text(json.dumps({"pr": 19, "head": HEAD, "base": "main"}))
    world.hold_for_release(MAIN)
    held = json.loads((tmp_path / release_hold.RECORD).read_text())
    assert (held["pr"], held["head"], held["base"]) == (19, HEAD, "main")
    world.lift_for_release(MAIN)
    assert not (tmp_path / release_hold.RECORD).exists()


@pytest.mark.parametrize(
    ("over", "want"), [({}, True), ({"mergeable": None}, False), ({"mergeable": True}, False), ({"state": "closed"}, False)]
)
def test_本物の口は_開いていて衝突していると分かった_PR_だけを衝突と読む(
    monkeypatch: pytest.MonkeyPatch, over: dict[str, Any], want: bool
) -> None:
    pull = SimpleNamespace(**{"state": "open", "merged": False, "mergeable": False, **over})
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda _main: SimpleNamespace(pull=lambda _number: pull))
    assert world.release_conflicted(MAIN, MATERIAL) is want
