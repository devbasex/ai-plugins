"""`ndf supervisor` の判断の量と回数を減らす 3 つ: 材料は前の判断から変わった分だけ・流す・順を変えるだけの要望は AI を呼ばない・
続けて届いた要望と出来事は 1 回の判断にまとめる（#7197）。"""

from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.queue import events, judge_diff, plain_wishes, plan, wish_runs
from ndf.domains.queue.shape import initial, new_entry
from ndf.domains.run import record

from .test_queue_plan import MAIN, Fake, answer


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


# --- 材料は変わった分だけ -------------------------------------------------------------------


def _wait(number: int, kind: str, text: str) -> dict[str, Any]:
    return {
        "issue": number,
        "progress": None,
        "awaiting": [{"kind": kind, "text": text, "checked": False, "met": False, "checked_at": "10:00"}],
    }


def _materials(**over: Any) -> dict[str, Any]:
    issue = {"title": "題", "labels": ["bug"], "milestone": None, "body": None}
    plan_rows = {
        **{key: [] for key in ("queue", "running", "asks", "approvals", "answers", "repeated", "holds", "stocktake_pending")},
        **dict.fromkeys(("release_run", "release_ask", "release_answer", "release_stop")),
        "stuck": [{"issue": 21, "reason": "落ちた"}],
        "escalated": [],
        "waits": [_wait(31, "human", "human: 実機で見る"), _wait(32, "decide", "decide: A か B")],
        "facts": [{"issue": 1, "title": "題", "closed": False, "blocked_by": []}],
    }
    return {
        "reasons": [],
        "wishes": [],
        "stocktake": False,
        "plan": plan_rows,
        "issues": [{"number": n, "sub_issues": {"total": 0, "completed": 0}, **issue} for n in (1, 2)],
        "runs": [{"name": "#21", "result": "stopped", "usd": 1.0}, {"name": "#22", "result": "stopped", "usd": 1.0}],
        "verifying": [{"issue": 41, "reason": "残り", "progress": None}, {"issue": 42, "reason": "残り", "progress": "見た"}],
        "check_waits": [],
        "merged_pulls": [],
        "ndf_faults": [],
        "foreign": [],
        "unreleased": {"since": "v1", "pulls": []},
        "downstream": {"since": "v1", "waiting": []},
        "verify_environments": {"staging": {"about": "検証"}},
        **over,
    }


def _next(materials: dict[str, Any], shown: list[str]) -> dict[str, Any]:
    """前の判断に `shown` の行を載せた後の、次の判断の材料。"""
    return judge_diff.changed(materials, {judge_diff.SHOWN: shown}).materials


def test_変わっていない行は番号だけになり_変わった行とまだ捌いていない行は中身が載る() -> None:
    first = judge_diff.changed(_materials(), None)
    assert (len(first.materials["issues"]), first.materials["unchanged"]) == (2, {})  # 初めての判断はすべてを載せる
    after = _materials()
    after["issues"][1]["labels"] = ["bug", "urgent"]
    after["plan"]["waits"][0]["awaiting"][0]["checked_at"] = "11:00"  # 読み直した時刻だけの違いは、変わったとしない
    after["runs"][1]["usd"] = 9.0
    got = _next(after, first.shown)
    assert [r["number"] for r in got["issues"]] == [2]
    assert [w["issue"] for w in got["plan"]["waits"]] == [32]  # レフェリーが決めていない decide: の行
    assert [r["name"] for r in got["runs"]] == ["#21"]  # 止まったままの Issue
    assert [v["issue"] for v in got["verifying"]] == [42]  # 確かめの結果が書かれた
    assert got["unchanged"] == {
        "issues": ["#1 題 [bug]"], "runs": [22], "verifying": [41], "waits": [31], "facts": [1], "verify_environments": ["staging"],
    }  # fmt: skip


@pytest.mark.parametrize("over", [{"wishes": ["#31 の人の作業は済んだ"]}, {"reasons": ["出来事: #31 が終わった"]}])
def test_要望か出来事が挙げた_Issue_は変わっていなくても中身が載る(over: dict[str, Any]) -> None:
    got = _next(_materials(**over), judge_diff.changed(_materials(), None).shown)
    assert [w["issue"] for w in got["plan"]["waits"]] == [31, 32]
    assert got["verify_environments"] == {"staging": {"about": "検証"}}  # human: の行を check: に直す先


def test_本文が変わった_Issue_と棚卸しの周は中身が載る() -> None:
    shown = judge_diff.changed(_materials(), None).shown
    edited = _materials()
    edited["issues"][0]["body"] = "直した本文"
    assert [r["number"] for r in _next(edited, shown)["issues"]] == [1]
    whole = _materials(stocktake=True, issues=[{**r, "body": "本文"} for r in _materials()["issues"]])
    assert _next(whole, shown)["unchanged"] == {}
    assert _next(_materials(), judge_diff.changed(whole, None).shown)["issues"] == []  # 棚卸しの次の判断は、本文が外れても変わったとしない


def test_前の判断が見た_human_の行は件数だけになり_棚卸しの周でも外れ_指紋は毎回すべて残る() -> None:
    """現状固定: 条件待ちの行の残し方と、`humans`・`shown` の中身。"""
    both = _wait(33, "human", "human: 画面を見る")
    both["awaiting"] += _wait(33, "decide", "decide: C か D")["awaiting"]
    given = _materials()
    given["plan"]["waits"].append(both)
    first = judge_diff.changed(given, None)
    assert [(row["issue"], len(row["marks"])) for row in first.humans] == [(31, 1), (33, 1)]
    assert first.shown[-2:] == [mark for row in first.humans for mark in row["marks"]]
    last = {judge_diff.SHOWN: first.shown}
    for stocktake, waits in ((False, [32, 33]), (True, [31, 32, 33])):
        again = judge_diff.changed({**given, "stocktake": stocktake}, last)
        assert [w["issue"] for w in again.materials["plan"]["waits"]] == waits
        row = again.materials["plan"]["waits"][-1]
        assert ([c["kind"] for c in row["awaiting"]], row[judge_diff.HUMAN_JUDGED]) == (["decide"], 1)
        assert (again.humans, len(again.shown)) == (first.humans, len(first.shown))


def test_変わったものが少ない判断の材料は半分以下になる() -> None:
    many = _materials(
        issues=[{**_materials()["issues"][0], "number": n, "author": "a", "sub_issues": {"total": 0}} for n in range(100, 200)]
    )
    many["plan"]["waits"] = [_wait(n, "human", "human: 実機の画面を開いて表示を確かめる") for n in range(200, 260)]
    shown = judge_diff.changed(many, None).shown
    many["wishes"] = ["#150 はやらない"]
    assert len(json.dumps(_next(many, shown), ensure_ascii=False)) * 2 < len(json.dumps(many, ensure_ascii=False))


class Volume(Fake):
    """材料の行と、判断の AI へ渡した材料を残す偽物。"""

    def materials(self, main: str, entry: Any, looked: Any, wishes: Any) -> dict[str, Any]:
        pulls = [{"number": 70, "title": "直した"}] if self.lines else []  # 前の判断の後に PR が入った
        unreleased = {"since": "v1", "pulls": pulls}
        return _materials(reasons=looked["reasons"], wishes=[w["text"] for w in wishes], unreleased=unreleased)

    def judge(self, main: str, materials: Any, prior: Any = None) -> Any:
        self.told = getattr(self, "told", [])
        self.told.append(copy.deepcopy(materials))
        return super().judge(main, materials, prior)


def test_周を続けると_2_回目の判断には変わった分だけを渡す(tmp_path: Path) -> None:
    world = Volume([answer(), answer()], concurrency=0)
    plan.turn(tmp_path, world, [MAIN])
    world.lines = 5000  # 変更の量が起点に当たる
    plan.turn(tmp_path, world)
    assert [len(told["issues"]) for told in world.told] == [2, 0]
    assert world.told[1]["unchanged"]["issues"] == ["#1 題 [bug]", "#2 題 [bug]"]


# --- 流す・順を変えるだけの要望 -------------------------------------------------------------


def _entry(**over: Any) -> dict[str, Any]:
    return {**new_entry(), "last": {"commit": "c1", "at": datetime.now(timezone.utc).isoformat()}, "authors": "all", **over}


@pytest.mark.parametrize(
    ("text", "queue"),
    [
        ("#9 を流す", [9, 1, 2, 3]),
        ("#3 #9 を先に流して。実行中のものは止めない", [3, 9, 1, 2]),
        ("#3 を先に", [3, 1, 2]),
        ("#3 は急ぎ", [3, 1, 2]),
        ("オーナーの指示: #2 をキューの先頭に置き、次に空いたスロットで始める。", [2, 1, 3]),
        ("#3 を #2 より先に", [1, 3, 2]),
        ("#1 を #2 の次に流す", [2, 1, 3]),
        ("#1 の次に、#3・#9 の順で流す", [1, 3, 9, 2]),
        ("#7 の次に、#3 の順で流す", [3, 1, 2]),  # #7 は流している
        ("#9 を流す。理由: 利用者が画面で困っている。早く直したい", [9, 1, 2, 3]),
        ("#7 を流す", [1, 2, 3]),  # もう流している
        # 決まりで読めない要望は AI に渡す
        ("#3 を先に。#2 はやらない", None),
        ("#3 が閉じたら #2 を流す", None),
        ("#9 を先に", None),  # 待機中でない Issue の順は変えられない
        ("#3 を #9 より先に", None),
        ("#3 を先にマージする", None),
        ("#4 を流す", None),  # 確かめ待ち
        ("o/r#3 を流す", None),
        ("#9 を流す。理由: #2 はもう必要ない", None),
        ("minor で出す", None),
        ("実行中のものは止めない", None),
    ],
)
def test_文のすべてが流す_順を変える形のときだけ_待機中の並びが決まる(text: str, queue: Optional[list[int]]) -> None:
    entry = _entry(queue=[1, 2, 3], running=[7], verifying=[{"issue": 4, "reason": "残り"}])
    assert plain_wishes.reordered(entry, [{"text": text}]) == queue


def _guarded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry: dict[str, Any], *texts: str) -> tuple[dict[str, Any], Fake]:
    """要望 `texts` が届いた計画に、判断の前の周の処理（`queue_guard`）を掛けた計画。"""
    world = Fake([])  # AI の回答を持たないので、判断を呼べば落ちる
    monkeypatch.setitem(plan._ctx, "world", world)
    monkeypatch.setitem(plan._ctx, "folder", tmp_path)
    wishes = [{"repo": MAIN, "text": t, "at": datetime.now(timezone.utc).isoformat()} for t in texts]
    state = {**initial(), "repos": {MAIN: entry}, "wishes": wishes}
    return plan.queue_guard.__wrapped__(state), world  # type: ignore[attr-defined]


def test_流すだけの要望は_AI_を呼ばずに反映し_人への質問と版上げの予定を残す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    asks = [{"issue": 5, "question": "どちらか", "why": "information"}, {"issue": 9, "question": "流すか", "why": "information"}]
    entry = _entry(queue=[1, 2], asks=asks, release="patch", unjudged=["#8 が止まった"])
    state, world = _guarded(tmp_path, monkeypatch, entry, "#9 を流す", "#2 を先に")
    got = state["repos"][MAIN]
    assert (got["queue"], got["asks"], got["release"]) == ([2, 9, 1], asks[:1], "patch")
    assert (got["unjudged"], got["last"], state["wishes"]) == (["#8 が止まった"], entry["last"], [])  # 出来事は次の判断が読む
    assert [(e["kind"], e["name"]) for e in state["events"]] == [("wish_reflected", "#9 を流す"), ("wish_reflected", "#2 を先に")]
    assert (state["usd"], [c for c in world.calls if c[0] == "judge"]) == (0.0, [])


def test_流せない_Issue_は_AI_を呼ばずに理由を添えて断る(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state, _world = _guarded(tmp_path, monkeypatch, _entry(queue=[1], parents=[9]), "#9 を流す")
    (wish,) = state["judgments"][-1]["wishes"]
    assert (state["repos"][MAIN]["queue"], wish["result"]) == ([1], "refused")
    assert "子の Issue" in wish["reasons"][0]


def test_読めない要望が混ざれば_どちらも判断へ渡す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state, _world = _guarded(tmp_path, monkeypatch, _entry(queue=[1, 2]), "#2 を先に", "やはり #2 はやらない")
    assert (state["repos"][MAIN]["queue"], len(state["wishes"])) == ([1, 2], 2)


# --- 続けて届いた要望と出来事をまとめる -------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "hurry"),
    [("#1 はやらない", False), ("#1 は急ぎ", True), ("至急、出す", True), ("今すぐ patch で出す", True), ("#1 は急ぎではない", False)],
)
def test_急ぎの語のある要望だけを急ぐと読む(text: str, hurry: bool) -> None:
    assert wish_runs.hurried(text) is hurry


def _due(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, wishes: list[tuple[str, int]], happened: list[str]) -> dict[str, Any]:
    """届いてからの秒を添えた要望 `wishes` と出来事 `happened` があるときに、起点を測った結果。前の判断は 1 時間前。"""
    monkeypatch.setattr(plan.limits, "seconds", lambda name: {plan.WISH_GATHER: 120, plan.JUDGE_INTERVAL: 300}.get(name, 600))
    now = datetime.now(timezone.utc)
    monkeypatch.setitem(plan._ctx, "world", Fake([]))
    monkeypatch.setitem(plan._ctx, "folder", tmp_path)
    entry = _entry(assignee="all")
    entry["last"] = {**entry["last"], "at": (now - timedelta(hours=1)).isoformat(), "assignee": "all"}
    rows = [{"repo": MAIN, "text": t, "at": (now - timedelta(seconds=s)).isoformat()} for t, s in wishes]
    state = {**initial(), "repos": {MAIN: entry}, "wishes": rows}
    return plan.queue_look.__wrapped__(state, {MAIN: happened})["repos"][MAIN]  # type: ignore[attr-defined]


def test_続けて届いた要望と出来事は_最初の要望から待つ秒が経つまで判断せず_1_回にまとめる(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert not _due(monkeypatch, tmp_path, [("#1 はやらない", 90), ("#2 はやらない", 5)], ["#3 が止まった"])["due"]
    seen = _due(monkeypatch, tmp_path, [("#1 はやらない", 130), ("#2 はやらない", 45)], ["#3 が止まった"])
    assert seen["due"] and len(seen["reasons"]) == 3  # 2 つの要望と出来事を 1 回の判断が読む


def test_急ぐ要望は待たせず_待っていた要望も一緒に判断する(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen = _due(monkeypatch, tmp_path, [("#1 はやらない", 5), ("至急、patch で出す", 0)], [])
    assert seen["due"] and len(seen["reasons"]) == 2


def test_要望が無ければ_出来事は判断の最短の間隔だけで決まる(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert _due(monkeypatch, tmp_path, [], ["#3 が止まった"])["due"]


@pytest.mark.parametrize(
    ("last", "wishes", "happened", "due"),
    [
        ({}, [], ["#3 が止まった"], False),  # 判断の最短の間隔の中
        ({}, ["#1 はやらない"], [], False),  # 要望をまとめる間
        ({"assignee": "me"}, [], [], True),  # 流してよい範囲が変わった
        ({"assignee": "me"}, ["#1 はやらない"], [], True),
        (None, [], ["#3 が止まった"], True),  # 初めての判断
        (None, ["#1 はやらない"], [], True),
    ],
)
def test_現状固定_範囲が変わったか初めてなら_間隔を待たずに判断する(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, last: Optional[dict[str, Any]], wishes: list[str], happened: list[str], due: bool
) -> None:
    monkeypatch.setattr(plan.limits, "seconds", lambda _name: 600)
    monkeypatch.setitem(plan._ctx, "world", Fake([]))
    monkeypatch.setitem(plan._ctx, "folder", tmp_path)
    entry = _entry(assignee="all")
    entry["last"] = None if last is None else {**entry["last"], "assignee": "all", **last}
    rows = [{"repo": MAIN, "text": text, "at": datetime.now(timezone.utc).isoformat()} for text in wishes]
    state = {**initial(), "repos": {MAIN: entry, "/left": _entry(leaving=True)}, "wishes": rows}
    looked = plan.queue_look.__wrapped__(state, {MAIN: happened})  # type: ignore[attr-defined]
    assert list(looked["repos"]) == [MAIN]  # 外している途中のリポジトリは測らない
    assert (looked["repos"][MAIN]["due"], looked["wake"], looked[events.IDLE] is None) == (due, due, due)
