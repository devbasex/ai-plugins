"""待機中の Issue をテーマごとに続けて並べる（#7241）。テーマの間は人の指示が最後に入ったものを先にし、残りの少ないテーマと進んでいないテーマを前の方に混ぜる。"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import instructions, pair_settle, pairs, plain_wishes, plan, settle, shape, split_places, status, theme_order, themes
from ndf.domains.queue.scope import ALL, AUTHORS, OUTSIDE_WHY
from ndf.domains.run import need_reason, record

from .test_queue_pairs import Paired, _begun, _decide, _pair, _state, fac, ndf
from .test_queue_plan import FAC, MAIN, NDF, Fake, _quick_rest, answer  # noqa: F401 周の休みを短くする
from .test_queue_themes import REPO, issue, split

NOW = datetime(2026, 12, 26, 12, tzinfo=timezone.utc)
MIX = {"left": 2, "days": 7, "head": 5, "count": 1}
OFF = {**MIX, "count": 0}
SHELF, WINDOW, DOOR = "在庫の棚", "窓の掃除", "扉の色"


def series(name: str, first: int, count: int, **over: Any) -> list[dict[str, Any]]:
    """1 つのテーマを分けた開いている Issue `count` 件（番号は `first` から）。"""
    return [issue(first + i, f"{name} {i + 1}/{count}: 作り", **over) for i in range(count)]


def planned(issues: list[dict[str, Any]], queue: list[int], mix: dict[str, int] = OFF, **over: Any) -> dict[str, Any]:
    entry = {**shape.new_entry(), "name": REPO, AUTHORS: ALL, "queue": queue, shape.THEME_MIX: mix, **over}
    return cycled(entry, issues)


def cycled(entry: dict[str, Any], issues: list[dict[str, Any]], ranks: Optional[dict[int, tuple[int, int]]] = None) -> dict[str, Any]:
    """確かめのサイクルと同じく、Issue からテーマを作り直して並べ直した計画のリポジトリ。"""
    themes.put_themes(entry, rows := [themes.theme_row(i, REPO) for i in issues])
    split_places.put_parts(entry, rows)
    theme_order.arrange_themes(entry, NOW, ranks or {})
    return entry


def told(entry: dict[str, Any], message: dict[str, Any]) -> None:
    """回っている周にメッセージが届いた。"""
    plan._absorb({**shape.initial(), "repos": {MAIN: entry}}, {"repo": MAIN, "at": "2026-12-26T10:00:00+00:00", **message})


def wish(text: str, said_by: Optional[str] = instructions.PERSON, at: str = "2026-12-26T10:00:00+00:00") -> dict[str, Any]:
    return {"kind": "request", "repo": MAIN, "text": text, "at": at, instructions.SAID_BY: said_by}


def reflected(entry: dict[str, Any], message: dict[str, Any]) -> list[int]:
    """決まった形の要望が届き、AI を呼ばずに反映した後のキュー。"""
    told(entry, message)
    queue = plain_wishes.reordered(entry, [message])
    assert queue is not None
    settle.settle_answer(Fake([]), MAIN, entry, {"answer": plain_wishes.answer_of(entry, queue)}, [message])  # type: ignore[arg-type]
    return list(entry["queue"])


THREE = [*series(SHELF, 1, 3), *series(WINDOW, 11, 3), *series(DOOR, 21, 3)]
MIXED_UP = [1, 11, 21, 2, 12, 22, 3, 13, 23]


# --- まとめと、人の指示の順 ------------------------------------------------------------------


def test_同じテーマの_Issue_が続き_古いテーマに指示が入ると残りの全部が前へ上がる() -> None:
    entry = planned(THREE, MIXED_UP)
    assert entry["queue"] == [1, 2, 3, 11, 12, 13, 21, 22, 23]
    told(entry, wish("#22 を直して進めて", at="2026-12-26T09:00:00+00:00"))
    assert cycled(entry, THREE)["queue"] == [21, 22, 23, 1, 2, 3, 11, 12, 13]
    told(entry, wish(f"{WINDOW}を進めて"))  # 番号を挙げず、テーマの名前で頼む
    assert cycled(entry, THREE)["queue"] == [11, 12, 13, 21, 22, 23, 1, 2, 3]


def test_AI_が起票した_Issue_と分けた_Issue_が前に入っても_テーマは上がらない() -> None:
    entry = planned(THREE, MIXED_UP)
    told(entry, wish("#11 を進めて"))
    cycled(entry, THREE)
    copied = need_reason.reason_section("要望（2026-12-26、フロントから）")  # 元の Issue の理由を ndf run が写す
    more = [*THREE, issue(31, "残り", split(21) + copied), issue(32, f"{DOOR} 4: 追加")]
    entry["queue"] = [31, 32, *entry["queue"]]
    assert cycled(entry, more)["queue"] == [11, 12, 13, 1, 2, 3, 31, 32, 21, 22, 23]


def test_テーマの無い_Issue_も_人の指示の時刻で並ぶ() -> None:
    issues = [*series(SHELF, 1, 2), issue(8, "単独"), issue(9, "単独の 2")]
    entry = planned(issues, [1, 8, 2, 9])
    told(entry, wish("#9 を進めて"))
    assert cycled(entry, issues)["queue"] == [9, 1, 2, 8]


def test_確かめの_Issue_は位置を保って混ざり_ほかはテーマごとに続く() -> None:
    runs = [{"issue": n, "state": shape.VERIFY_FILED} for n in (51, 52)]
    entry = planned(THREE, [1, 51, 11, 2, 52, 12, 3, 13], **{shape.VERIFY: {"runs": runs}})
    assert entry["queue"] == [1, 51, 2, 3, 52, 11, 12, 13]


# --- 先に効くもの -------------------------------------------------------------------------


def test_人が決めた並び順と急ぎの指定は_テーマのまとめより先に効く() -> None:
    entry = planned(THREE, [1, 2, 3, 11, 12, 13, 21, 22, 23])
    told(entry, {"kind": plan.ORDER, "issues": [21, 1, 11]})
    told(entry, wish("#13 を進めて", at="2026-12-26T11:00:00+00:00"))
    queue = cycled(entry, THREE)["queue"]
    assert [n for n in queue if n in (21, 1, 11)] == [21, 1, 11] and queue[0] == 21
    entry[shape.URGENT] = [3]
    assert cycled(entry, THREE)["queue"][0] == 3


def test_要望が頼んだ前後は_テーマのまとめで崩れない() -> None:
    entry = planned(THREE, [1, 2, 3, 11, 12, 13, 21, 22, 23])
    reflected(entry, wish("#1 を #12 の次に"))
    queue = cycled(entry, THREE)["queue"]
    assert queue.index(1) == queue.index(12) + 1


def test_指針が決めた優先順位は_人の指示の時刻の順より先に効く() -> None:
    entry = planned(THREE, MIXED_UP)
    told(entry, wish("#11 を進めて"))
    entry[shape.POLICY_ORDER] = [{"issue": 22, "rank": 1}, {"issue": 1, "rank": 2}, {"issue": 11, "rank": 2}]
    assert cycled(entry, THREE)["queue"] == [21, 22, 23, 11, 12, 13, 1, 2, 3]


def test_対になる_Issue_は_口を作る側が先に始まり_テーマごとにまとまる(tmp_path: Path) -> None:
    world = Paired({fac(22): f"{ndf(12)} を使う", ndf(12): ""})
    state = _state()
    ours, theirs = [*series(SHELF, 1, 3), *series(WINDOW, 11, 3)], [*series(DOOR, 21, 3), *series(SHELF, 1, 2)]
    for main, issues, queue in ((NDF, ours, [1, 11, 2, 12, 3, 13]), (FAC, theirs, [1, 21, 2, 22, 23])):
        entry = state["repos"][main]
        entry["queue"] = queue
        themes.put_themes(entry, [themes.theme_row(i, REPO) for i in issues])
    pair_settle.observe_pairs(world, state, tmp_path)  # type: ignore[arg-type]
    assert _decide(world, state, pairs=[_pair(ndf(12), fac(22))]) == []
    plan._arrange_queues(state)
    assert state["repos"][NDF]["queue"] == [12, 11, 13, 1, 2, 3]  # 使う側が待つ口を作る側のテーマが、まとめて前へ寄る
    assert state["repos"][FAC]["queue"] == [1, 2, 21, 22, 23]
    world.concurrency = 7
    begun = _begun(state, world)
    assert (NDF, 12) in begun and (FAC, 22) not in begun  # 使う側は、口を作る側を待つ


# --- 前の方に混ぜる -------------------------------------------------------------------------


def _long(left: int, days: int) -> tuple[list[dict[str, Any]], list[int]]:
    """指示の入った 9 件のテーマの後ろに、残り `left` 件で `days` 日前に進んだテーマのあるリポジトリ。"""
    at = (NOW - timedelta(days=days)).strftime("%Y-%m-%d")
    done = issue(100, f"{SHELF} 1/9: 作り", closed=at)
    slow = [issue(101 + i, f"{SHELF} {i + 2}/9: 作り") for i in range(left)]
    front = series(WINDOW, 1, 9, created_at="2026-12-25T00:00:00Z")
    return [*front, done, *slow], [*range(1, 10), *(101 + i for i in range(left))]


def _fixed_mix() -> dict[str, int]:
    """計画が周ごとに書く混ぜ方。"""
    entry: dict[str, Any] = {}
    theme_order.put_mix(entry)
    mix: dict[str, int] = entry[shape.THEME_MIX]
    return mix


@pytest.mark.parametrize(
    ("left", "days", "mixed"), [(2, 0, True), (3, 7, True), (3, 6, False)], ids=["残り 2 件", "7 日", "どちらでもない"]
)
def test_残りの少ないテーマと進んでいないテーマの次の_1_件が_先頭の_5_件に混ざる(left: int, days: int, mixed: bool) -> None:
    issues, queue = _long(left, days)
    entry = planned(issues, queue, _fixed_mix())
    assert entry["queue"][:6] == ([1, 2, 3, 4, 101, 5] if mixed else [1, 2, 3, 4, 5, 6])
    assert sorted(entry["queue"]) == sorted(queue)


def test_混ぜる件数と先頭の件数に従い_進んでいない順に選ぶ() -> None:
    issues, queue = _long(2, 3)
    old = [issue(200, f"{DOOR} 1/3: 作り", closed="2026-12-20"), issue(201, f"{DOOR} 2/3: 作り")]
    entry = planned([*issues, *old], [*queue, 201], {**MIX, "head": 4, "count": 2})
    assert entry["queue"][:5] == [1, 2, 101, 201, 3]
    assert planned([*issues, *old], [*queue, 201], OFF)["queue"][:5] == [1, 2, 3, 4, 5]


def test_混ぜた_Issue_はサイクルを重ねると先頭へ進み_始まると次を混ぜる() -> None:
    issues, queue = _long(2, 8)
    entry = planned(issues, queue, MIX)
    started = []
    for _ in range(10):
        started.append(entry["queue"].pop(0))
        cycled(entry, issues)
    assert started == [1, 2, 3, 4, 101, 5, 6, 7, 8, 102]


# --- 要望のフラグ -------------------------------------------------------------------------


@pytest.mark.parametrize("said_by", [instructions.ORGANIZER, None])
def test_人の指示のフラグの無い要望は_頼んだ_Issue_だけを反映し_テーマは上げない(said_by: Optional[str]) -> None:
    entry = planned(THREE, MIXED_UP)
    assert reflected(entry, wish("#22 を先に流す", said_by))[0] == 22
    assert cycled(entry, THREE)["queue"] == [22, 1, 2, 3, 11, 12, 13, 21, 23]
    assert [t["instructed_at"] for t in entry[shape.THEMES]] == [None, None, None]
    told(entry, wish("#11 を進めて", at="2026-12-26T11:00:00+00:00"))
    assert cycled(entry, THREE)["queue"][:4] == [11, 12, 13, 22]


def test_人の指示を伝えた要望は_同じ文でテーマの残りも上げる() -> None:
    entry = planned(THREE, MIXED_UP)
    reflected(entry, wish("#22 を先に流す"))
    assert cycled(entry, THREE)["queue"] == [22, 21, 23, 1, 2, 3, 11, 12, 13]


def test_ask_のフラグが計画へ届き_ask_なしでは断る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(queue_cli.runner, "send_or_wait", lambda _folder, message: sent.append(message) or "周")
    for source in ("person", "organizer", None):
        assert queue_cli._send_wish(tmp_path, tmp_path, "棚を進めて", source) == 0
    assert [m[instructions.SAID_BY] for m in sent] == ["person", "organizer", None]
    with pytest.raises(SystemExit):
        queue_cli.main(["--status", "--source", "person"])
    assert "--ask" in capsys.readouterr().err


# --- 人の指示の数え方 -----------------------------------------------------------------------

FILED = issue(22, f"{DOOR} 2/3: 作り", "必要な理由: 要望（2026-12-26、フロントから）\n", created_at="2026-12-26T08:00:00Z")
ADDED = issue(22, f"{DOOR} 2/3: 作り", "人の指示（2026-12-25T20:00+09:00）: 色を選べるように\n", created_at="2026-12-20T00:00:00Z")
CHANGED = issue(22, f"{DOOR} 2/3: 作り", "## 進行\n\n- 変更要求: decide: 要求の承認（大浜・2026-12-25T10:00:00+00:00） 青も足す\n")


@pytest.mark.parametrize(
    ("row", "at", "text"),
    [
        (FILED, "2026-12-26T00:00:00+00:00", "要望（2026-12-26、フロントから）"),
        (ADDED, "2026-12-25T11:00:00+00:00", "色を選べるように"),
        (CHANGED, "2026-12-25T10:00:00+00:00", "青も足す"),
    ],
    ids=["起票", "追記", "変更要求"],
)
def test_本文に残る人の指示でテーマが上がり_時刻ともとの文が残る(row: dict[str, Any], at: str, text: str) -> None:
    issues = [row if i["number"] == 22 else i for i in THREE]
    entry = planned(issues, MIXED_UP)
    assert entry["queue"] == [21, 22, 23, 1, 2, 3, 11, 12, 13]
    (door,) = [t for t in entry[shape.THEMES] if t["name"] == DOOR]
    assert (door["instructed_at"], door["instruction"]) == (at, text)
    rewritten = [{**i, "body": f"AI が書き直した本文\n\n{i['body']}", "updated_at": "2026-12-26T11:00:00Z"} for i in issues]
    told(entry, wish("#1 を進めて", at="2026-12-26T09:00:00+00:00"))
    assert cycled(entry, rewritten)["queue"][:3] == [1, 2, 3]  # AI の書き換えでは、写っている指示が新しくならない


def test_並べ替えと却下も人の指示に残り_承認と流さない頼みと目印は残らない() -> None:
    entry = planned(THREE, MIXED_UP)
    told(entry, {"kind": plan.ORDER, "issues": [11]})
    material = {"issue": 22, "question": "出すか", "approval": {"head": "abcdef1"}}
    for number, approved in ((22, False), (2, True)):
        entry[shape.APPROVALS] = [{**material, "issue": number}]
        told(entry, {"kind": "answer", "target": number, "head": "abcdef1", "approved": approved, "reason": "色が違う"})
    told(entry, wish("#3 は流さない。#1 は後回し"))
    assert {r["issue"]: r["text"] for r in entry[shape.INSTRUCTED]} == {11: "並べ替え: #11", 22: "変更要求: 色が違う"}
    told(entry, wish("#23 を #1 より先に流す。理由: #2 が待っている"))
    assert sorted(r["issue"] for r in entry[shape.INSTRUCTED]) == [11, 22, 23]


def test_AI_の確かめと棚卸しの結果と_権限の無い人の本文では上がらない() -> None:
    body = "## 進行\n\n- 確かめ（ndf verify・2026-12-26T09:00:00+00:00）: 通った\n- 決めたこと: 前倒し（2026-12-26T09:00:00+00:00）\n"
    issues = [{**i, "body": body} if i["number"] == 22 else i for i in THREE]
    assert planned(issues, MIXED_UP)["queue"][:3] == [1, 2, 3]
    issues = [ADDED if i["number"] == 22 else i for i in THREE]
    assert planned(issues, MIXED_UP, **{OUTSIDE_WHY: {"waits_check": [22]}})["queue"][:3] == [1, 2, 3]
    assert instructions.said_in({**ADDED, "state": "closed", "author_association": "NONE"}) is None


def test_本文に残る指示のうち_時刻が読めて最も新しい_1_件を_Issue_の更新の時刻までに収めて返す() -> None:
    # 現状固定: 理由の行の日付は、起票の時刻と行の中の日付の新しい方。時刻でない日付の行は数えない
    row = {"state": "open", "created_at": "2026-12-20T00:00:00Z", "updated_at": "2026-12-25T00:00:00Z"}
    said = "人の指示（2026-12-22）: 先に流す\n人の指示（2026-13-45）: 読めない\n"
    reason = f"必要な理由: {need_reason.WISH}（2026-12-21 と 2026-12-{{day}}）\n"
    first = {"at": "2026-12-22T00:00:00+00:00", "text": "先に流す"}
    assert instructions.said_in({**row, "body": said + reason.format(day="19")}) == first
    got = instructions.said_in({**row, "body": said + reason.format(day="24")})
    assert got is not None and got["at"] == "2026-12-24T00:00:00+00:00" and got["text"].startswith(need_reason.WISH)
    late = instructions.said_in({**row, "body": said + reason.format(day="30")})
    assert late is not None and late["at"] == "2026-12-25T00:00:00+00:00"
    only = instructions.said_in({**row, "body": f"必要な理由: {need_reason.WISH}\n"})
    assert only is not None and only["at"] == "2026-12-20T00:00:00+00:00"
    assert instructions.said_in({**row, "body": "人の指示（2026-13-45）: 読めない\n"}) is None


def test_判断の材料に載せる指示の文は始めだけで_計画には全文が残る() -> None:
    entry = planned(THREE, MIXED_UP)
    told(entry, wish("#1 を進めて。" + "長" * 500))
    cycled(entry, THREE)
    shown = themes.theme_material(entry, [])[shape.THEMES][0]["instruction"]
    assert len(shown) == themes.SHOWN_LENGTH < len(entry[shape.THEMES][0]["instruction"])


# --- 計画の周を通す -------------------------------------------------------------------------


class Themed(Fake):
    """テーマに分かれた Issue の開いているリポジトリを読む偽の外の口。"""

    def __init__(self, answers: list[dict[str, Any]]) -> None:
        super().__init__(answers, concurrency=0)  # 流すスロットが無いので、キューの順だけが変わる
        self.theme_rows = lambda main: [themes.theme_row(i, REPO) for i in THREE]


def test_周を通してテーマごとに並び_指針の順位を残し_status_に最後の指示の日が出る(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(status.places, "resolve", lambda kind, _main: tmp_path / kind)  # `MAIN` は実在しない
    world = Themed([answer(queue=MIXED_UP), answer(queue=MIXED_UP, policy_order=[{"issue": 11, "rank": 1}])])
    at = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat(timespec="seconds")
    done: list[dict[str, Any]] = []
    try:
        assert plan.turn(tmp_path, world, [MAIN])["repos"][MAIN]["queue"] == [1, 2, 3, 11, 12, 13, 21, 22, 23]
        resting = threading.Thread(target=lambda: done.append(plan.turn(tmp_path, world)))
        resting.start()
        assert plan.send_message(tmp_path, wish("#22 を進めて", at=at)) is not None
        resting.join(60)
        got = json.loads(json.dumps(status.state_result("queue", tmp_path, None)))
    finally:
        record.stop_dbos()
    assert done[0]["repos"][MAIN]["queue"] == [11, 12, 13, 21, 22, 23, 1, 2, 3]
    door = got["metrics"]["repos"][0]["themes"][2]
    assert (door["name"], door["instructed_at"], door["instruction"]) == (DOOR, at, "#22 を進めて")


def test_寄せる_Issue_の無いリポジトリにも_並べる順の値の組がある() -> None:
    assert pairs.front_ranks({**shape.initial(), "repos": {MAIN: shape.new_entry()}}) == {MAIN: {}}
