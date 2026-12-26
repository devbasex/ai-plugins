"""計画が起票したリファクタリングの Issue を待機の先頭の組で流し、待つ間も後回しにしない（#7254）。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.queue import debt_first, history, instructions, plan, settle, shape, starts, status, theme_files, theme_order, themes
from ndf.domains.queue.scope import ALL, AUTHORS
from ndf.domains.run import record

from .test_queue_plan import MAIN, Fake, answer
from .test_queue_themes import REPO, issue

NOW = datetime(2026, 12, 26, 12, tzinfo=timezone.utc)
DEBT = 50
TITLE = "リファクタリング: main 0f9e8d7c6b5a までに溜まった複雑さと重複を減らす"
SHARED, OTHER = "`src/plan.py:10` を直す", "`src/view.py` を直す"
MIX = {"left": 2, "days": 7, "head": 5, "count": 0}


def rows(bodies: dict[int, str], closed: tuple[int, ...] = (), titles: Optional[dict[int, str]] = None) -> list[dict[str, Any]]:
    """開いている Issue の行。`DEBT` は計画が起票したリファクタリングの Issue。"""
    named = {DEBT: TITLE, **(titles or {})}
    found = [
        issue(n, named.get(n, f"要望の {n}"), body, closed="2026-12-26" if n in closed else None)
        for n, body in {DEBT: SHARED, **bodies}.items()
    ]
    return [themes.theme_row(i, REPO) for i in found]


def cycled(entry: dict[str, Any], found: list[dict[str, Any]], changed: Optional[dict[int, list[str]]] = None) -> dict[str, Any]:
    """確かめのサイクルと同じく、Issue を読み直して並べ直した計画のリポジトリ。"""
    themes.put_themes(entry, found)
    debt_first.put_debts(entry, found, NOW)
    theme_files.put_files(entry, found, lambda numbers: {n: (changed or {}).get(n, []) for n in numbers})
    theme_order.arrange_themes(entry, NOW, {})
    return entry


def planned(queue: list[int], bodies: Optional[dict[int, str]] = None, **over: Any) -> dict[str, Any]:
    entry = {**shape.new_entry(), "name": REPO, AUTHORS: ALL, "queue": queue, shape.THEME_MIX: MIX, **over}
    return cycled(entry, rows({n: "" for n in (*queue, *entry["running"]) if n != DEBT} | (bodies or {})))


def judged(entry: dict[str, Any], *wishes: dict[str, Any], **over: Any) -> list[str]:
    """判断の回答を写した後に並べ直し、断った理由を返す。"""
    got = answer(**over)
    errors = settle.settle_answer(Fake([]), MAIN, entry, {"answer": got}, wishes)  # type: ignore[arg-type]
    debt_first.keep_stopping(entry, got["stopping_bugs"], NOW.isoformat())
    theme_order.arrange_themes(entry, NOW, {})
    return errors


def wish(text: str, said_by: str = instructions.PERSON) -> dict[str, Any]:
    return {"kind": "request", "repo": MAIN, "text": text, "at": NOW.isoformat(), instructions.SAID_BY: said_by}


def started(entry: dict[str, Any], concurrency: int = 4) -> list[int]:
    state = {**shape.initial(), "repos": {MAIN: entry}}
    return [number for _main, number, _kind in starts.plan_starts(state, Fake([], concurrency=concurrency), False)]


# --- 現状固定（#7304）: 根拠は今の実装の出力 --------------------------------------------------------


def test_起動の順は_直す_Issue_リファクタリングまで_このマシンの起票_残り_ほかのリポジトリの起票の順で_流さないものを飛ばす() -> None:
    at = datetime.now(timezone.utc).isoformat()
    entry = planned(
        [1, 2, 3, DEBT, 4, 5, 6, 7, 8],
        base_red={"branch": "main", "issue": 1, "commit": "c"},
        foreign=[{"issue": n, "from": "o/else", "at": at} for n in (2, 5)] + [{"issue": n, "from": REPO, "at": at} for n in (3, 7)],
        locked=[{"issue": 6, "machine": "pc2"}],
    )
    entry["queue"] = [1, 2, 3, DEBT, 4, 5, 6, 7, 8]
    assert started(entry, concurrency=9) == [1, 3, DEBT, 7, 4, 8, 2, 5]
    entry["base_red"] = None
    assert started(entry, concurrency=9) == [1, 3, DEBT, 7, 4, 8, 2, 5]
    assert started(entry, concurrency=3) == [1, 3, DEBT]


@pytest.mark.parametrize(
    ("over", "asked", "want"),
    [
        ({"queue": [DEBT, 1], "running": [2]}, [2], {1: ["src/a.py"], 2: ["src/b.py", "src/c.py"], DEBT: ["src/plan.py"]}),
        ({"queue": [1], "running": [2, DEBT]}, [], {}),
    ],
    ids=["待つリファクタリングがある", "リファクタリングも流している"],
)
def test_ファイルの記録は_待つリファクタリングがあるときだけ_テーマの無い_Issue_と差分も読む(
    over: dict[str, Any], asked: list[int], want: dict[int, list[str]]
) -> None:
    found = rows({1: "`src/a.py` を直す", 2: "`src/b.py` を直す", 3: "`src/d.py` を直す", 4: ""}, closed=(3,))
    found[0]["files"] = ["src/plan.py", ".ndf/release.json"]
    entry = {**shape.new_entry(), "name": REPO, AUTHORS: ALL, shape.THEME_CLASHES: [{"issue": 1, "with": [2]}], **over}
    debt_first.put_debts(entry, found, NOW)
    read: list[list[int]] = []
    theme_files.put_files(entry, found, lambda numbers: read.append(numbers) or {2: ["src/c.py"]})
    assert (read, {r["issue"]: r["files"] for r in entry[shape.THEME_FILES]}, entry[shape.THEME_CLASHES]) == ([asked], want, [])


# --- 並び ------------------------------------------------------------------------------------


def test_後から要望の_Issue_が前に足されても_リファクタリングが前に置かれたまま先に流れる() -> None:
    entry = planned([1, 2, DEBT])
    assert entry["queue"] == [DEBT, 1, 2]
    entry["queue"] = [3, *entry["queue"]]
    cycled(entry, rows({1: "", 2: "", 3: ""}))
    assert (entry["queue"][0], started(entry, concurrency=1)) == (DEBT, [DEBT])


def test_費用を減らす_Issue_があっても_リファクタリングは先頭_費用を減らす_Issue_はいちばん後ろに並ぶ() -> None:
    entry = planned([1, 2, DEBT])
    entry["queue"] = [9, 1, 2, DEBT]
    theme_order.arrange_themes(entry, NOW, {}, {9})
    assert entry["queue"] == [DEBT, 1, 2, 9]


def test_判断の_AI_が後ろへ置く順を返しても_外す理由を書いても_先頭の組から外れない() -> None:
    entry = planned([DEBT, 1, 2])
    judged(entry, queue=[1, 2, DEBT])
    assert entry["queue"] == [DEBT, 1, 2]
    errors = judged(entry, queue=[1, 2], drop=[{"issue": DEBT, "why": "急ぎではない"}])
    assert entry["queue"] == [DEBT, 1, 2] and any(f"#{DEBT}" in e for e in errors)


def test_人の要望が挙げれば_判断の外す回答に従う() -> None:
    entry = planned([DEBT, 1])
    judged(entry, wish(f"#{DEBT} はやらない"), queue=[1], drop=[{"issue": DEBT, "why": "人の要望"}])
    assert entry["queue"] == [1]


def test_人が起票したリファクタリングの_Issue_と閉じた_Issue_は_先頭の組に入れない() -> None:
    entry = {**shape.new_entry(), "name": REPO, AUTHORS: ALL, "queue": [1, 7]}
    cycled(entry, rows({1: "", 7: ""}, closed=(DEBT,), titles={7: "リファクタリング: 名前をそろえる"}))
    assert entry["queue"] == [1, 7]
    assert debt_first.planned_title("リファクタリング: フィーチャートグル features.new_view を外す")


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("#2 を先に流す", [2, DEBT, 1, 3]),
        (f"#2 を #{DEBT} より先に流す", [2, DEBT, 1, 3]),
        ("#3 は急ぎ", [3, DEBT, 1, 2]),
        ("#2 を流す", [DEBT, 2, 1, 3]),  # 流すと頼んだだけで、順は決めていない
        (f"#{DEBT} を #2 より後に流す", [1, 2, DEBT, 3]),  # 人がリファクタリングを後に回した
    ],
)
def test_人が番号で決めた順は_リファクタリングより前に置ける(text: str, want: list[int]) -> None:
    entry = planned([DEBT, 1, 2, 3])
    judged(entry, wish(text), queue=[2, 1, 3, DEBT] if want[0] == DEBT else want)
    assert entry["queue"] == want
    assert cycled(entry, rows({1: "", 2: "", 3: ""}))["queue"] == want  # 次のサイクルでも変わらない


def test_オーガナイザー自身の判断の要望は_人が決めた順に数えない() -> None:
    entry = planned([DEBT, 1, 2])
    judged(entry, wish("#2 を先に流す", instructions.ORGANIZER), queue=[2, 1])
    assert entry["queue"][0] == DEBT


def test_order_で決めた並びは_リファクタリングを含めて保たれる() -> None:
    entry = planned([DEBT, 1, 2, 3])
    state = {**shape.initial(), "repos": {MAIN: entry}}
    plan._absorb(state, {"kind": plan.ORDER, "repo": MAIN, "issues": [2, DEBT, 3], "at": NOW.isoformat()})
    queue = cycled(entry, rows({1: "", 2: "", 3: ""}))["queue"]
    assert queue[:2] == [2, DEBT] and set(queue[2:]) == {1, 3}


def _ordered(queue: list[int], given: list[int], waiting: list[int], **over: Any) -> dict[str, Any]:
    """人が `given` の並び順を決め、`waiting` が開いた blocked by を待つ計画のリポジトリ。"""
    entry = {**shape.new_entry(), "name": REPO, AUTHORS: ALL, "queue": queue, shape.THEME_MIX: MIX, **over}
    entry.update({shape.UNBLOCK: waiting, "blocked": list(waiting)})
    message = {"kind": plan.ORDER, "repo": MAIN, "issues": given, "at": NOW.isoformat()}
    plan._absorb({**shape.initial(), "repos": {MAIN: entry}}, message)
    return entry


def _freed(entry: dict[str, Any], number: int) -> list[int]:
    """`number` の blocked by が閉じて先頭へ戻り、並べ直した後のキュー。"""
    entry["blocked"].remove(number)
    shape.requeue_unblocked(entry)
    return list(cycled(entry, [r for r in rows({n: "" for n in entry["queue"]}) if r["number"] in entry["queue"]])["queue"])


def test_7323_人が決めた並び順の先頭は_後続が先頭へ戻る周が続いても追い越されずに始まる() -> None:
    entry = _ordered([30, 31, 5, 6], [30], [1, 2, 3])
    for number in (1, 2, 3):  # 番号の小さいもの（古いテーマ）ほど、テーマの順では前に来る
        assert _freed(entry, number)[0] == 30
        assert started(entry, concurrency=1) == [30]


def test_7323_続けて並ぶ先頭の組の前には_戻った_Issue_もテーマの順の_Issue_も入らず_組が順に始まる() -> None:
    entry = _ordered([30, 31, 32, 5, 6], [30, 31, 32], [1, 2, 3])
    for number, head in ((1, [30, 31, 32]), (2, [31, 32]), (3, [32])):
        assert _freed(entry, number)[: len(head)] == head
        assert started(entry, concurrency=1) == head[:1]
        entry["queue"].remove(head[0])


def test_7323_判断の_AI_が先頭へ足した_Issue_も_人が決めた並び順の先頭の後ろに並ぶ() -> None:
    entry = _ordered([30, 31, 5], [30, 31], [])
    judged(entry, queue=[5, 30, 31])
    assert entry["queue"] == [30, 31, 5]


@pytest.mark.parametrize(
    "over",
    [{"base_red": {"branch": "main", "issue": 5, "commit": "c"}}, {shape.URGENT: [5]}],
    ids=["デフォルトブランチを直す", "急ぎ"],
)
def test_7323_先に来ると決まっている_Issue_は_人が決めた並び順の先頭より前に始まる(over: dict[str, Any]) -> None:
    entry = _ordered([30, 31, 5], [30, 31], [1], **over)
    assert _freed(entry, 1) == [5, 30, 31, 1]
    assert started(entry, concurrency=1) == [5]


def test_7323_リファクタリングの先頭の組は_人が決めた並び順の先頭より前に始まる() -> None:
    entry = _ordered([DEBT, 30, 31], [DEBT, 30, 31], [1])
    assert _freed(entry, 1) == [DEBT, 30, 31, 1]
    assert started(entry, concurrency=1) == [DEBT]


def test_7323_リファクタリングの_Issue_が始まった周に_Issue_が戻っても_人が決めた並び順の先頭は追い越されない() -> None:
    entry = _ordered([30, 31, DEBT], [30, 31], [1])
    cycled(entry, rows({30: "", 31: ""}))
    assert entry["queue"] == [30, 31, DEBT]  # 人が番号で決めた順は、リファクタリングより前に置ける
    entry["queue"].remove(DEBT)
    assert _freed(entry, 1) == [30, 31, 1]


def test_7323_並び順を決めた後に人が先に流すと頼んだ_Issue_は_先頭に置ける() -> None:
    entry = _ordered([30, 31, 5], [30, 31], [1])
    later = {**wish("#5 を先に流して"), "at": "2026-12-26T13:00:00+00:00"}
    plan._absorb({**shape.initial(), "repos": {MAIN: entry}}, later)
    judged(entry, later, queue=[5, 30, 31])
    assert entry["queue"] == [5, 30, 31]
    assert _freed(entry, 1) == [5, 30, 31, 1]


def test_動作を止めている不具合は理由があれば前に置き_理由の無いものは前に置かない() -> None:
    entry = planned([DEBT, 1, 2, 3])
    judged(entry, queue=[1, 2, 3, DEBT], stopping_bugs=[{"issue": 2, "why": "起動しない"}, {"issue": 3, "why": " "}])
    assert entry["queue"] == [2, DEBT, 1, 3]
    judged(entry, queue=[2, 1, 3], stopping_bugs=[])  # もう止まっていない
    assert entry["queue"][0] == DEBT


def test_デフォルトブランチを直す_Issue_は_リファクタリングより前に置く() -> None:
    red = {"branch": "main", "issue": 2, "commit": "c"}
    assert planned([DEBT, 1, 2], base_red=red)["queue"] == [2, DEBT, 1]


def test_7280_リリースを止めている直しの_Issue_は_リファクタリングより前に置き_同じファイルを触っても待たせない() -> None:
    fixes = [{"issue": 12, "text": "ボタンの色を直す", shape.FILED: 2}]
    stop = {"until": None, "evidence": "#12 の変更要求", shape.FIXES: fixes}
    entry = planned([DEBT, 1, 2], {2: SHARED}, **{shape.RELEASE_STOP: stop})
    assert (entry["queue"], started(entry, concurrency=1)) == ([2, DEBT, 1], [2])
    entry = planned([DEBT, 1, 2], {2: SHARED, 9: SHARED}, running=[9], **{shape.RELEASE_STOP: stop})
    assert DEBT not in started(entry) and 2 in started(entry)  # #9 を待つリファクタリングの後には回さない


def test_確かめの_Issue_は_先頭の組の後ろで目安どおりに混ざる() -> None:
    runs = [{"issue": n, "state": shape.VERIFY_FILED} for n in (61, 62)]
    entry = planned([61, 62, 1, 2, 3, DEBT], **{shape.VERIFY: {"runs": runs}})
    assert entry["queue"][0] == DEBT
    assert set(entry["queue"][1:]) == {61, 62, 1, 2, 3}


def test_このマシンのリポジトリが起票した_Issue_も_リファクタリングを追い越さない() -> None:
    entry = planned([DEBT, 1, 2], foreign=[{"issue": 2, "from": REPO, "at": NOW.isoformat()}])
    assert started(entry) == [DEBT, 2, 1]


# --- 同じファイルを触る間の待ち方 ----------------------------------------------------------------


def test_流している_Issue_と同じファイルを触る間は始めず_終わると次に始まり_待つ間に足された要望に抜かれない() -> None:
    bodies = {8: SHARED, 1: OTHER}
    entry = planned([DEBT, 1], bodies, running=[8])
    assert started(entry, concurrency=2) == [1]
    entry["queue"] = [2, *entry["queue"]]
    cycled(entry, rows({**bodies, 2: ""}))
    assert entry["queue"][0] == DEBT
    entry["running"] = []
    assert started(cycled(entry, rows({**bodies, 2: ""}, closed=(8,))), concurrency=1) == [DEBT]


def test_待つ相手は_本文にパスが無くても作業場所の差分から見分ける() -> None:
    entry = planned([DEBT], running=[8])
    assert started(entry) == [DEBT]
    cycled(entry, rows({8: ""}), {8: ["src/plan.py"]})
    assert started(entry) == []


def test_待つ間は同じファイルを触る別の_Issue_を始めず_人が決めたものと不具合と触らないものは始める() -> None:
    bodies = {8: SHARED, 1: SHARED, 2: OTHER, 3: SHARED, 4: SHARED}
    entry = planned([3, 4, DEBT, 1, 2], bodies, running=[8])
    judged(entry, wish("#3 を先に流す"), queue=[3, 4, DEBT, 1, 2], stopping_bugs=[{"issue": 4, "why": "起動しない"}])
    assert entry["queue"] == [3, 4, DEBT, 1, 2]
    assert started(entry, concurrency=6) == [3, 4, 2]
    waits = status._waiting_reasons(entry, 1, [])
    assert waits == [{"kind": theme_files.SAME_FILES, "issues": [{"repo": REPO, "number": DEBT}]}]


def test_この周に始める_Issue_を待つことになっても_同じファイルを触る別の_Issue_に抜かれない() -> None:
    entry = planned([3, DEBT, 1], {3: SHARED, 1: SHARED})
    judged(entry, wish("#3 を先に流す"), queue=[3, DEBT, 1])
    assert started(entry) == [3]


def test_ほかの理由で始められないリファクタリングのためには_待たせない() -> None:
    entry = planned([DEBT, 1], {8: SHARED, 1: SHARED}, running=[8], blocked=[DEBT])
    assert started(entry) == [1]


# --- 記録と表示 --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("over", "said"),
    [
        ({"queue": [DEBT]}, "起票から 6 日、まだ始まっていない"),
        ({"queue": [DEBT], "running": [8]}, "起票から 6 日、まだ始まっていない（#8 と同じファイルを触るので、終わるのを待っている）"),
        ({"queue": [], "running": [DEBT]}, "起票から 6 日で始まった"),
    ],
    ids=["まだ始まっていない", "同じファイルを待つ", "始まった"],
)
def test_起票から始まるまでの日数を読める(over: dict[str, Any], said: str) -> None:
    entry = planned(over["queue"], {8: SHARED}, running=over.get("running", []))
    (row,) = debt_first.debt_states(entry, NOW)
    assert (row["issue"], row["days"], row["text"]) == (DEBT, 6, said)


def test_始めた時刻は_後のサイクルで変わらない() -> None:
    entry = planned([], running=[DEBT])
    found = rows({})
    debt_first.put_debts(entry, found, datetime(2027, 1, 5, tzinfo=timezone.utc))
    (row,) = debt_first.debt_states(entry, datetime(2027, 1, 5, tzinfo=timezone.utc))
    assert row["days"] == 6


def test_周を通して並び_理由が履歴に残り_status_に日数と理由が出る(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(status.places, "resolve", lambda kind, _main: tmp_path / kind)  # `MAIN` は実在しない
    world = Fake([answer(queue=[1, 2, DEBT], stopping_bugs=[{"issue": 2, "why": "計画が起動しない"}])], concurrency=0)
    world.theme_rows = lambda _main: rows({1: "", 2: ""})
    try:
        assert plan.turn(tmp_path, world, [MAIN])["repos"][MAIN]["queue"] == [2, DEBT, 1]
        got = json.loads(json.dumps(status.state_result("queue", tmp_path, None)))
    finally:
        record.stop_dbos()
    (kept,) = [r for r in history.read(tmp_path, datetime(2020, 1, 1, tzinfo=timezone.utc)) if r["kind"] == history.STOPPING_BUG]
    assert (kept["name"], kept["reason"]) == ("#2", "計画が起動しない")
    reasons = {item["name"]: item["reason"] for item in got["items"]}
    assert "計画が起動しない" in reasons["#2"] and "まだ始まっていない" in reasons[f"#{DEBT}"]
    (debt,) = got["metrics"]["repos"][0]["debts"]
    assert debt["issue"] == DEBT and debt["text"] in got["summary"]
