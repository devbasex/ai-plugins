"""`ndf supervisor` は、GitHub の上の承認かマージを待つ `ndf run` を、済んだら人の回答なしで続きから流す（#6011）。
会話で回答を受ける承認待ちは、外でマージか閉じられたら、人の承認とは記録せずに外す（#6390）。"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from ndf.domains.queue import observe, settle, shape
from ndf.domains.queue import world as world_mod
from ndf.domains.run import on_github

from .test_queue_plan import MAIN, MATERIAL, Fake, answer

NOTE = on_github.wait_note(on_github.MERGE, "o/r", 9, "a" * 40)


class OnGitHub(Fake):
    done = False

    def approval(self, main: str, number: int) -> dict[str, Any]:
        return {**MATERIAL, on_github.KEY: NOTE}

    def settled_on_github(self, main: str, note: Any) -> bool:
        assert note == NOTE
        return self.done


def test_GitHub_の上のマージを待つ_Issue_は_済んだら回答なしで続きを流す() -> None:
    world, entry = OnGitHub([]), {**shape.new_entry(), "running": [1]}
    world.states[1] = ("waiting", "merge", NOTE["how"])
    assert observe.observe_repo(world, MAIN, entry, None) == []  # type: ignore[arg-type]
    (row,) = entry["approvals"]
    assert "マージするのを待っている" in row["question"] and "--ask" not in row["question"]
    assert (entry["running"], entry["again"], entry["stuck"]) == ([], [], [])
    errors: list[str] = []
    said = answer(approvals=[{"issue": 1, "approved": True, "reason": None}])
    settle._settle_approvals(entry, said, [{"text": "#1 を承認する"}], errors)
    assert entry["answers"] == [] and errors  # 会話の回答では進めない
    world.done = True
    observe.observe_repo(world, MAIN, entry, None)  # type: ignore[arg-type]
    assert (entry["approvals"], entry["running"], entry["again"]) == ([], [1], [1])


PULL = MATERIAL["pulls"][0]


class Ended(Fake):
    """外でマージされたか閉じられた PR（URL と人へ見せる文）を返す偽物（#6390）。"""

    ended_pulls: dict[str, str] = {}

    def pull_ended(self, main: str, url: str) -> str | None:
        return self.ended_pulls.get(url)


def _asking() -> tuple[Ended, dict[str, Any]]:
    """会話で回答を受ける承認待ちの #1 を持つ計画（#6390）。"""
    world, entry = Ended([]), {**shape.new_entry(), "running": [1]}
    world.states[1] = ("waiting", "approve_merge", "本番へのマージの承認を待っている")
    assert observe.observe_repo(world, MAIN, entry, None) == []  # type: ignore[arg-type]
    assert [a["issue"] for a in entry["approvals"]] == [1]
    return world, entry


@pytest.mark.parametrize(
    ("ended", "closed", "said"),
    [
        ({PULL: f"PR {PULL} が外でマージされた"}, set(), f"PR {PULL} が外でマージされた"),
        ({PULL: f"PR {PULL} がマージされずに閉じられた"}, set(), f"PR {PULL} がマージされずに閉じられた"),
        ({}, {1}, "Issue #1 が閉じた"),
    ],
)
def test_会話で回答を受ける承認待ちは_外でマージか閉じられたら次の見回りで外れ_人の承認とは記録しない(
    ended: dict[str, str], closed: set[int], said: str
) -> None:
    world, entry = _asking()
    world.ended_pulls, world.closed = ended, closed
    happened = observe.observe_repo(world, MAIN, entry, None)  # type: ignore[arg-type]
    assert happened == [f"#1 の承認待ちを外した（{said}。人の承認ではない）"]
    assert (entry["approvals"], entry["answers"], entry["running"], entry["again"]) == ([], [], [], [])
    assert not [c for c in world.calls if c[0] in ("answer", "launch")]  # 承認の回答も続きの起動もしない


def test_開いたままの承認待ちは残る() -> None:
    world, entry = _asking()
    assert observe.observe_repo(world, MAIN, entry, None) == []  # type: ignore[arg-type]
    assert [a["issue"] for a in entry["approvals"]] == [1]


def test_GitHub_を読めないときは承認待ちを外さずに残す(monkeypatch: pytest.MonkeyPatch) -> None:
    world, entry = _asking()

    def broken(main: str, url: str) -> None:
        raise RuntimeError("GitHub に届かない")

    monkeypatch.setattr(world, "pull_ended", broken)
    assert observe.observe_repo(world, MAIN, entry, None) == []  # type: ignore[arg-type]
    assert [a["issue"] for a in entry["approvals"]] == [1]


@pytest.mark.parametrize(
    ("url", "merged", "state", "said"),
    [
        ("https://github.com/o/r/pull/9", True, "closed", "PR https://github.com/o/r/pull/9 が外でマージされた"),
        ("https://github.com/o/r/pull/9", False, "closed", "PR https://github.com/o/r/pull/9 がマージされずに閉じられた"),
        ("https://github.com/o/r/pull/9", False, "open", None),
        ("https://github.com/x/y/pull/9", True, "closed", None),  # 別のリポジトリの PR は読まない
    ],
)
def test_承認の材料の_PR_の状態を読む(monkeypatch: pytest.MonkeyPatch, url: str, merged: bool, state: str, said: str | None) -> None:
    world = world_mod.World(1)
    pull = SimpleNamespace(merged=merged, state=state)
    monkeypatch.setattr(world, "_hub", lambda main: SimpleNamespace(repo="o/r", pull=lambda number: pull))
    assert world.pull_ended(MAIN, url) == said
