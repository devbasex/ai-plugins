"""`ndf supervisor` は、GitHub の上の承認かマージを待つ `ndf run` を、済んだら人の回答なしで続きから流す（#6011）。
会話で回答を受ける承認待ちは、外でマージか閉じられたら、人の承認とは記録せずに外す（#6390）。マージされていれば続きを流す（#7180）。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from ndf.domains.queue import observe, owner_world, plan, settle, shape, status
from ndf.domains.queue import world as world_mod
from ndf.domains.queue.scope import ALL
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


class Playing(Fake):
    """遊んで確かめる回答を待つ `ndf run`（#6702）。"""

    unanswered = True
    note = {"question": "a" * 32, "url": "http://localhost:20001", "how": "遊んで確かめる回答を待っている"}

    def approval(self, main: str, number: int) -> dict[str, Any]:
        return {"what": "遊んで確かめること", on_github.PLAY: self.note}

    def play_waiting(self, main: str, ident: str) -> bool:
        assert ident == self.note["question"]
        return self.unanswered


def test_遊んで確かめる回答を待つ_Issue_は_承認では進まず_回答が来たら続きを流す() -> None:
    world, entry = Playing([]), {**shape.new_entry(), "running": [1]}
    world.states[1] = ("waiting", "play", world.note["how"])
    assert observe.observe_repo(world, MAIN, entry, None) == []  # type: ignore[arg-type]
    (row,) = entry["approvals"]
    assert world.note["how"] in row["question"] and (entry["running"], entry["stuck"]) == ([], [])
    assert status._with_links(row["approval"])["links"] == [{"kind": "preview", "url": world.note["url"], "title": "あそぶ"}]
    errors: list[str] = []
    settle._settle_approvals(entry, answer(approvals=[{"issue": 1, "approved": True, "reason": None}]), [{"text": "#1 を承認する"}], errors)
    assert entry["answers"] == [] and errors
    world.unanswered = False
    observe.observe_repo(world, MAIN, entry, None)  # type: ignore[arg-type]
    assert (entry["approvals"], entry["running"], entry["again"]) == ([], [1], [1])


PULL = MATERIAL["pulls"][0]


class Ended(Fake):
    """外でマージされたか閉じられた PR（URL と人へ見せる文）を返す偽物（#6390）。"""

    ended_pulls: dict[str, on_github.Ended] = {}

    def pull_ended(self, main: str, url: str) -> on_github.Ended | None:
        return self.ended_pulls.get(url)


def _asking() -> tuple[Ended, dict[str, Any]]:
    """会話で回答を受ける承認待ちの #1 を持つ計画（#6390）。"""
    world, entry = Ended([]), {**shape.new_entry(), "running": [1]}
    world.states[1] = ("waiting", "approve_merge", "本番へのマージの承認を待っている")
    assert observe.observe_repo(world, MAIN, entry, None) == []  # type: ignore[arg-type]
    assert [a["issue"] for a in entry["approvals"]] == [1]
    return world, entry


@pytest.mark.parametrize(
    ("ended", "closed", "said", "resumed"),
    [
        ({PULL: on_github.Ended(True, "外でマージされた")}, set(), "外でマージされた", [1]),
        ({PULL: on_github.Ended(True, "外でマージされた")}, {1}, "外でマージされた", [1]),  # マージで Issue も閉じた（#7180）
        ({PULL: on_github.Ended(False, "マージされずに閉じられた")}, set(), "マージされずに閉じられた", []),
        ({}, {1}, "Issue #1 が閉じた", []),
    ],
)
def test_会話で回答を受ける承認待ちは_外でマージか閉じられたら次の見回りで外れ_人の承認とは記録せず_マージされたものだけ続きを流す(
    ended: dict[str, on_github.Ended], closed: set[int], said: str, resumed: list[int]
) -> None:
    world, entry = _asking()
    world.ended_pulls, world.closed = ended, closed
    happened = observe.observe_repo(world, MAIN, entry, None)  # type: ignore[arg-type]
    assert happened == [f"#1 の承認待ちを外した（{said}。人の承認ではない）"]
    assert (entry["approvals"], entry["answers"], entry["running"], entry["again"]) == ([], [], resumed, resumed)
    assert not [c for c in world.calls if c[0] == "answer"]  # 承認の回答とはしない


@pytest.mark.parametrize("on_review", [True, False])
def test_7180_承認を待つ間に外でマージされると_status_の待ちの項目が次の周で外れて続きが流れる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, on_review: bool
) -> None:
    world, entry = Ended([]), {**shape.new_entry(), "authors": ALL, "running": [1]}
    if on_review:
        note = on_github.wait_note(on_github.REVIEW, "o/r", 9, "a" * 40)
        monkeypatch.setattr(world, "approval", lambda _main, _number: {**MATERIAL, on_github.KEY: note})
        monkeypatch.setattr(world, "settled_on_github", lambda _main, _note: bool(world.ended_pulls), raising=False)
    world.states[1] = ("waiting", "approve_merge", "承認を待っている")
    monkeypatch.setattr(world, "owners", lambda _main: owner_world.Shared({}, {1}))  # 流した Issue は、この計画が受け持つ

    def shown_after_round() -> list[tuple[str, str]]:
        observe.observe_repo(world, MAIN, entry, None)  # type: ignore[arg-type]
        state = {**shape.initial(), "repos": {str(tmp_path): entry}}
        monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, state))
        return [(i["name"], i["result"]) for i in status.state_result("queue", tmp_path, None)["items"]]

    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    monkeypatch.setattr(status.places, "resolve", lambda kind, main: tmp_path / kind)  # `tmp_path` は git のリポジトリでない
    assert shown_after_round() == [("#1", "asking")]
    world.ended_pulls = {PULL: on_github.Ended(True, "外でマージされた")}
    assert "asking" not in [result for _, result in shown_after_round()]
    assert (entry["again"], entry["answers"]) == ([1], [])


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
    ended = world.pull_ended(MAIN, url)
    assert ended == (None if said is None else on_github.Ended(merged, said))
