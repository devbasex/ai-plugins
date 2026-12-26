"""サブリポジトリ（`queue.sub_repository`）の計画は、本文に必要な理由（要望か、メインの Issue の番号）がある Issue だけを流す（#7104）。

計画が起票した Issue は、流した Issue から分かれたものとその確かめだけを、元の Issue の理由を写して範囲へ入れる。外の口（`World`）は
Issue を本文とラベルで持つ偽物にし、範囲の読み取り（`authors.read_inside`）と理由の読み書き（`need_reason`）は本物を通す。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest
from ndf.contracts import result
from ndf.domains.queue import authors, events, filed, plan, referee, shape, status, take_ready, verify_cycle, verify_results
from ndf.domains.queue.scope import INSIDE, NEEDS_REASON, OUTSIDE_WHY, SCOPE
from ndf.domains.run import need_reason, start_conditions
from ndf.domains.run.issues import GitHubIssues
from ndf.domains.settings import write

from .test_queue_authors import Hub, row, world_of
from .test_queue_plan import MAIN, Fake, _quick_rest, _turn_with_wish, answer  # noqa: F401 自動で使う fixture も持ち込む
from .test_queue_take_ready import Assigning, git_main, issue  # noqa: F401 fixture も持ち込む

LABEL = {"kind": "label", "name": "needs"}
LIMITS = {"authors": "all", "go_label": "ndf: go"}
MAIN_NEEDS = "devbasex/nd-factory#2194"


class Sub(Fake):
    """サブリポジトリの外の口。`bodies` は Issue の番号 → 本文、`labels` は番号 → 範囲のラベル。"""

    def __init__(self, answers: Sequence[dict[str, Any]] = (), sub: bool = True) -> None:
        super().__init__(list(answers), concurrency=5)
        self.bodies: dict[int, str] = {}
        self.labels: dict[int, set[str]] = {}
        self.is_sub_repository = lambda main: sub
        self.scopes[MAIN] = LABEL

    def add(self, number: int, body: str = "", *labels: str) -> None:
        self.bodies[number], self.labels[number] = body, set(labels)

    def body(self, number: int) -> str:
        return self.bodies[number]

    def put_in_body(self, number: int, heading: str, section: str) -> None:
        self.bodies[number] = start_conditions.put_section(self.bodies[number], section, heading)

    def in_scope(self, main: str, scope: Any) -> authors.Inside:
        rows = [
            {"number": n, "body": body, "html_url": f"https://github.com/o/r/issues/{n}", "labels": [{"name": m} for m in self.labels[n]]}
            for n, body in self.bodies.items()
        ]
        found = authors.read_inside(None, lambda: rows, scope, LIMITS)
        return authors.require_reason(found, rows) if self.is_sub_repository(main) else found

    def put_in_scope(self, main: str, number: int, scope: Mapping[str, str]) -> None:
        self.labels[number].add(scope["name"])

    def give_reason(self, main: str, number: int, origins: Sequence[int]) -> None:
        need_reason.give(self, number, origins)

    def umbrella(self, main: str, title: str, body: str) -> int:
        number = super().umbrella(main, title, body)
        self.add(number, body)
        return number

    def launched(self) -> list[int]:
        return [c[1] for c in self.calls if c[0] == "launch"]


@pytest.mark.parametrize(
    ("body", "found"),
    [
        ("本文\n\n必要な理由: 要望", "要望"),
        ("- 必要な理由： 要望（フロントから）\r\n続き", "要望（フロントから）"),
        (f"必要な理由: {MAIN_NEEDS}", MAIN_NEEDS),
        (
            "必要な理由: https://github.com/devbasex/nd-factory/issues/2194 が待つ",
            "https://github.com/devbasex/nd-factory/issues/2194 が待つ",
        ),
        ("必要な理由: #R12", "#R12"),
        ("必要な理由: #12", None),  # このリポジトリの Issue の番号は、メインの Issue を指さない
        ("必要な理由: 便利になる", None),
        ("必要な理由:\n要望", None),
        ("要望なので必要", None),
        (None, None),
    ],
)
def test_必要な理由は_要望か_メインの_Issue_の番号の_1_行だけを読む(body: Any, found: Any) -> None:
    assert need_reason.reason_of(body) == found


@pytest.mark.parametrize("scope", [LABEL, None])
def test_サブでは理由の無い_Issue_を判断が選んでも流さず_status_に理由つきで出す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, scope: Any
) -> None:
    monkeypatch.setattr(status, "stopping_runs", lambda *_args: 0)
    monkeypatch.setattr(status, "running_facts", lambda *_args: {"reason": {}, "merge_phase": {}})
    world = Sub([answer(queue=[1, 2, 3])])
    world.scopes[MAIN] = scope
    world.add(1, f"必要な理由: {MAIN_NEEDS}", "needs")
    world.add(2, "理由を書いていない", "needs")
    world.add(3, "必要な理由: 要望", "needs")
    state = plan.turn(tmp_path, world, [MAIN])
    assert world.launched() == [1, 3]
    assert any("#2" in e and authors.WHYS[authors.NO_REASON] in e for e in state["judgments"][0]["errors"])
    shown = status.state_result("queue", tmp_path, None)
    assert shown["metrics"]["repos"][0]["outside_why"] == {"no_reason": [2]}
    assert f"{authors.WHYS[authors.NO_REASON]}: 1 件" in shown["summary"]


def test_サブでなければ_理由の無い_Issue_も今までどおり流す(tmp_path: Path) -> None:
    world = Sub([answer(queue=[2])], sub=False)
    world.add(2, "理由を書いていない", "needs")
    state = plan.turn(tmp_path, world, [MAIN])
    assert world.launched() == [2] and state["repos"][MAIN][OUTSIDE_WHY] == {}
    assert world.bodies[2] == "理由を書いていない"


def test_人が名指しした_Issue_は_サブでも理由の行が無くても流れ_本文に要望と残る(tmp_path: Path) -> None:
    world = Sub([answer(), answer(queue=[5])])
    world.add(5, "名指しされる")  # 範囲のラベルも理由も無い
    plan.turn(tmp_path, world, [MAIN])
    _turn_with_wish(tmp_path, world, "#5 を流して")
    assert world.launched() == [5]
    assert need_reason.reason_of(world.bodies[5]) == need_reason.WISH


def _entry(world: Sub) -> tuple[dict[str, Any], dict[str, Any]]:
    state = shape.initial()
    entry = state["repos"][MAIN] = {**shape.new_entry(), SCOPE: LABEL, NEEDS_REASON: world.is_sub_repository(MAIN)}
    return state, entry


@pytest.mark.parametrize("sub", [True, False])
def test_サブで範囲へ入れる起票は_流した_Issue_の確かめだけで_元の理由を写す(sub: bool) -> None:
    world = Sub(sub=sub)
    world.add(10, f"必要な理由: {MAIN_NEEDS}", "needs")
    world.add(77)  # 課題発見・負債・設定の見回りなどの起票（元の Issue を持たない）
    world.add(78)  # 流した #10 の確かめが起票した不具合
    state, entry = _entry(world)
    filed.note_filed(entry, [77])
    filed.note_filed(entry, [78], 10)
    filed.put_filed(world, state, MAIN, entry)  # type: ignore[arg-type]
    assert entry[INSIDE] == ([78] if sub else [77, 78])
    assert (world.labels[77], world.labels[78]) == (set() if sub else {"needs"}, {"needs"})
    assert need_reason.reason_of(world.bodies[78]) == (MAIN_NEEDS if sub else None)
    assert world.in_scope(MAIN, LABEL).numbers == ([10, 78] if sub else [10, 77, 78])  # 次の読み直しでも範囲の中に残る
    assert not {filed.JUST_FILED, filed.FILED_FROM} & entry.keys() and events.events_of(state) == []


def test_サブで確かめの起票に理由を書けなければ_範囲の外に起票したと事象に残す() -> None:
    world = Sub()
    state, entry = _entry(world)
    entry[SCOPE] = None
    filed.note_filed(entry, [78], 10)  # 元の Issue を読めない
    filed.put_filed(world, state, MAIN, entry)  # type: ignore[arg-type]
    assert entry[INSIDE] == [] and [e["kind"] for e in events.events_of(state)] == [events.FILED_OUTSIDE]


def test_ndf_verify_の結果が起票した不具合は_確かめた元の_Issue_の理由を写す() -> None:
    world = Sub()
    world.add(10, f"必要な理由: {MAIN_NEEDS}")
    world.add(301)
    state, entry = _entry(world)
    row = {"issue": 10, "text": "check: x: 動く", "result": verify_results.FAILED, "checked": False, "closed": False, "filed": "https://github.com/o/r/issues/301"}  # fmt: skip
    run = {"issue": 201, "environment": "x", "rows": [], "state": shape.RUNNING, "retry_at": None, "tries": 0}
    verify_cycle._take_results(world, MAIN, entry, verify_cycle.new_verify(), run, [row])  # type: ignore[arg-type]
    filed.put_filed(world, state, MAIN, entry)  # type: ignore[arg-type]
    assert entry[INSIDE] == [301] and need_reason.reason_of(world.bodies[301]) == MAIN_NEEDS


@pytest.mark.parametrize("sub", [True, False])
def test_まとめ用の_Issue_は_サブではまとめた_Issue_の理由を写して範囲へ入れる(tmp_path: Path, sub: bool) -> None:
    world = Sub([answer(queue=[1, 3], merge=[{"title": "まとめ", "body": "b", "issues": [1, 3], "evidence": "e"}])], sub=sub)
    world.add(1, f"必要な理由: {MAIN_NEEDS}", "needs")
    world.add(3, "必要な理由: 要望", "needs")
    plan.turn(tmp_path, world, [MAIN])
    assert world.launched() == [900] and world.labels[900] == {"needs"}
    assert need_reason.reason_of(world.bodies[900]) == (f"{MAIN_NEEDS}・要望" if sub else None)


@pytest.mark.parametrize("how", [referee.SPLIT, referee.FILE])
@pytest.mark.parametrize("sub", [True, False])
def test_止まった_Issue_からレフェリーが分けた_Issue_は_サブでは理由を写して範囲へ入れる(sub: bool, how: str) -> None:
    world = Sub(sub=sub)
    world.add(10, f"必要な理由: {MAIN_NEEDS}", "needs")
    _state, entry = _entry(world)
    item = {"issue": 10, "action": how, "reason": "大きい", "issues": [{"title": "分けた", "body": "b"}]}
    referee._ACTIONS[how](world, MAIN, entry, item, {"close": []})  # type: ignore[arg-type]
    assert (world.labels[900], entry[INSIDE]) == (({"needs"}, [900]) if sub else (set(), []))
    assert need_reason.reason_of(world.bodies[900]) == (MAIN_NEEDS if sub else None)


def test_サブかを読み_GitHub_の一覧の本文で範囲を絞る(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [row(1, "writer", "MEMBER", body=f"必要な理由: {MAIN_NEEDS}"), row(2, "writer", "MEMBER"), row(4, "outsider", "NONE")]
    world = world_of(monkeypatch, Hub(rows))
    monkeypatch.setattr(world, "is_sub_repository", lambda main: True)
    got = world.in_scope(MAIN, None)
    assert got == authors.Inside("write", [1], {"no_label": [4], "no_reason": [2]}, needs_reason=True)


def test_担当者を付けるのも_サブでは必要な理由のある_Issue_だけ(git_main: Path) -> None:  # noqa: F811 持ち込んだ fixture
    assert write.set_value(git_main, "queue.sub_repository", "true", "local", None, None)["status"] == result.OK
    hub = Assigning([issue(1, body="必要な理由: 要望"), issue(2)])
    assert take_ready.take_ready(GitHubIssues.of(hub), git_main, {}).numbers == [1]
