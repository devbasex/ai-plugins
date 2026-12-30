"""待機の全体を `--order` で並べた後に、オーガナイザーが頼んだ順・分けた先・流し直しで戻った Issue が、末尾へ落ちずに頼んだ位置か元の位置に入る（#7696）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.ask import window_kind
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import asked_places, events, instructions, plain_wishes, plan, settle, shape, wait, wish_runs
from ndf.domains.queue.scope import ALL, AUTHORS

from .test_queue_cli import _last, repo  # noqa: F401 fixture を持ち込む
from .test_queue_plan import MAIN, Fake, _quick_rest, answer  # noqa: F401 周の休みを短くする
from .test_queue_split_places import started
from .test_queue_theme_order import cycled, planned, told, wish
from .test_queue_themes import issue, split

EIGHT = [issue(n, f"単独の {n}") for n in range(1, 9)]
WHOLE = [5, 3, 1, 2, 4, 6, 7, 8]
ORGANIZER, PERSON = instructions.ORGANIZER, instructions.PERSON


def whole(by: Optional[str] = ORGANIZER) -> dict[str, Any]:
    """待機の全体を `WHOLE` の順に並べた後の計画のリポジトリ。"""
    entry = planned(EIGHT, sorted(WHOLE))
    told(entry, {"kind": plan.ORDER, "issues": WHOLE, instructions.SAID_BY: by})
    assert cycled(entry, EIGHT)["queue"] == WHOLE
    return entry


def asked(
    entry: dict[str, Any], text: str, judged: Optional[list[int]] = None, by: Optional[str] = ORGANIZER, issues: Any = EIGHT
) -> dict[str, Any]:
    """要望 `text` を反映し、並べ直した後の要望の結果。`judged` を渡せば、判断の AI がその並びを返したとみなす。"""
    message = wish(text, by, at="2026-12-26T11:00:00+00:00")
    told(entry, message)
    if judged is None:
        judged = plain_wishes.reordered(entry, [message])
        assert judged is not None  # 決まった形なので、AI を呼ばずに反映できる
    errors = settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(queue=judged)}, [message])  # type: ignore[arg-type]
    for _ in range(3):  # 後の周の並べ直しでもずれない
        cycled(entry, issues)
    return wish_runs.outcomes(entry, [message], errors, queued=judged)[0]


@pytest.mark.parametrize(
    ("text", "queue"),
    [
        ("#7 を #3 より先に流す", [5, 7, 3, 1, 2, 4, 6, 8]),
        ("#7 を #3 の次に", [5, 3, 7, 1, 2, 4, 6, 8]),
        ("#5 を #8 の次に", [3, 1, 2, 4, 6, 7, 8, 5]),
        ("#7 を先頭で流す", [7, 5, 3, 1, 2, 4, 6, 8]),
        ("#8 #7 を先に", [8, 7, 5, 3, 1, 2, 4, 6]),
        ("#7 は急ぎ", [7, 5, 3, 1, 2, 4, 6, 8]),
        ("#7 を流す", WHOLE),  # 流すだけの頼みは順を決めていないので、並べた位置に残る
    ],
)
@pytest.mark.parametrize("by_ai", [False, True], ids=["AI を呼ばない", "AI が末尾へ並べた"])
def test_全体を並べた後にオーガナイザーが頼んだ_Issue_は_頼んだ位置に入り_結果に位置が出る(
    text: str, queue: list[int], by_ai: bool
) -> None:
    entry = whole()
    row = asked(entry, text, [5, 3, 1, 2, 4, 6, 8, 7] if by_ai else None)
    assert entry["queue"] == queue
    assert (row["result"], row["reasons"]) == ("reflected", [])
    assert {"issue": wish_runs.issue_numbers(text)[0], "position": queue.index(wish_runs.issue_numbers(text)[0]) + 1} in row["positions"]


@pytest.mark.parametrize(("text", "at"), [("#9 を先頭で流す", 1), ("#9 を #2 の次に流す", 5)])
def test_並べた後に足した_Issue_も_頼んだ位置に入る(text: str, at: int) -> None:
    entry = whole()
    issues = [*EIGHT, issue(9, "単独の 9")]
    assert asked(entry, text, issues=issues)["positions"][0] == {"issue": 9, "position": at}
    assert [n for n in entry["queue"] if n != 9] == WHOLE


def test_頼んだ位置は_次の要望が触れても_次の判断で_AI_が並べ替えても残る() -> None:
    entry = whole()
    asked(entry, "#7 を #3 より先に流す")
    asked(entry, "#8 を先頭で流す")
    asked(entry, "#7 の本文に再現の手順を足す", [5, 3, 1, 2, 4, 6, 8, 7])
    assert entry["queue"] == [8, 5, 7, 3, 1, 2, 4, 6]


def test_リファクタリングの_Issue_も並べていれば_頼んだ_Issue_はその前の頼んだ位置に入る() -> None:
    entry = whole()
    entry[shape.DEBTS] = [{"issue": 4, "filed_at": "2026-12-26T00:00:00+00:00", "begun_at": None}]
    asked(entry, "#9 を先頭で流す", issues=[*EIGHT, issue(9, "単独の 9")])
    assert entry["queue"] == [9, *WHOLE]


# --- 読めない書き方 -------------------------------------------------------------------------

UNREAD = "#7 をなるべく先頭に近い所で見てほしい"


def test_読めない書き方の順の頼みでは_AI_が並べ替えても順は変わらず_理由が結果に出る() -> None:
    entry = whole()
    row = asked(entry, UNREAD, [7, 5, 3, 1, 2, 4, 6, 8])
    assert entry["queue"] == WHOLE
    assert "順は変えない" in row["reasons"][0]


@pytest.mark.parametrize(
    ("text", "source", "told_unread"),
    [
        (UNREAD, ORGANIZER, True),
        (UNREAD, None, True),
        (UNREAD, PERSON, False),  # 人の指示は、判断の AI が読んで並べる
        ("#7 を先頭で流す。理由: 先に必要", ORGANIZER, False),
        ("#7 の後に始める", ORGANIZER, False),  # 待たせる頼みで、並べる頼みではない
        ("#7 を先にマージする", ORGANIZER, False),
    ],
)
def test_読めない順の頼みは_受け付けた時に順は変えないと返す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], text: str, source: Optional[str], told_unread: bool
) -> None:
    monkeypatch.setattr(queue_cli.runner, "send_or_wait", lambda _folder, _message: "周")
    monkeypatch.setattr(queue_cli, "_run_refusal", lambda _main, _numbers: None)
    monkeypatch.setattr(queue_cli.importlib.import_module("ndf.domains.run.assignees"), "notes_before_run", lambda _open, _numbers: [])
    assert queue_cli._send_wish(tmp_path, tmp_path, text, source) == 0
    assert any("待機中の順は変えない" in w for w in _last(capsys).get("warnings", [])) is told_unread


def test_現状固定_自分自身を目印にした頼みは_順を変えず_ほかの文の頼みは当てはめる() -> None:
    entry, errors = whole(), []  # type: ignore[var-annotated]
    wishes = [wish("#7 を #7 の次に流す。#8 を先頭で流す。#6 を #99 の次に", ORGANIZER)]
    placed = asked_places.place_asked(entry, WHOLE, wishes, [], errors)
    assert placed == ([8, 5, 3, 1, 2, 4, 6, 7], {8}, set(), {6})
    assert len(errors) == 1 and "#99 は待機中に無い" in errors[0]


# --- 人が決めた順 ---------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["#7 を #3 より先に流す", "#7 を先頭で流す", "#5 を #1 の次に", "#7 は急ぎ", "#9 を先頭で流す"])
@pytest.mark.parametrize("by_ai", [False, True], ids=["AI を呼ばない", "AI が並べ替えた"])
def test_人が並べた順を崩すオーガナイザーの頼みは_理由を付けて断り_順は変わらない(text: str, by_ai: bool) -> None:
    entry = whole(PERSON)
    row = asked(entry, text, [7, 9, 3, 1, 5, 2, 4, 6, 8] if by_ai else None, issues=[*EIGHT, issue(9, "単独の 9")])
    assert [n for n in entry["queue"] if n != 9] == WHOLE and entry["queue"][0] == 5
    assert row["result"] == "refused" and "人が決めた" in row["reasons"][0]


def test_人が先頭で流すと頼んだ_Issue_は_オーガナイザーの頼みに追い越されず_その後ろの順は変えられる() -> None:
    entry = whole()
    asked(entry, "#6 を先頭で流す", by=PERSON)
    assert entry["queue"][0] == 6
    assert asked(entry, "#7 を先頭で流す")["result"] == "refused"
    assert asked(entry, "#7 を #6 の次に")["result"] == "reflected"
    assert entry["queue"] == [6, 7, 5, 3, 1, 2, 4, 8]


def test_人が後に回した_Issue_は_オーガナイザーの頼みで前へ出ない() -> None:
    entry = {**shape.new_entry(), AUTHORS: ALL, "queue": [1, 2, 3]}
    asked(entry, "#3 を後回しにする", [1, 2, 3], by=PERSON, issues=EIGHT)
    assert asked(entry, "#3 を先頭で流す")["result"] == "refused"
    assert entry["queue"] == [1, 2, 3]


@pytest.mark.parametrize(
    ("source", "in_ai", "status"), [(ORGANIZER, False, "stopped"), (None, True, "stopped"), (None, False, "ok"), (PERSON, True, "ok")]
)
def test_人が並べた順を崩すオーガナイザーの_order_は送らずに断る(
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    source: Optional[str],
    in_ai: bool,
    status: str,
) -> None:
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(queue_cli.runner, "send_or_wait", lambda _folder, message: sent.append(message) or "周")
    monkeypatch.setattr(window_kind, "ai_session", lambda _env: in_ai)
    cycle = plan.Cycle("queue-cycle-1", "PENDING", 1, {"repos": {str(repo): whole(PERSON)}})
    monkeypatch.setattr(queue_cli.plan, "last_cycle", lambda _folder: cycle)
    queue_cli.main(["--order", "8 5", *(["--source", source] if source else [])])
    shown = _last(capsys)
    assert shown["status"] == status
    assert [m[instructions.SAID_BY] for m in sent] == ([PERSON] if status == "ok" else [])


# --- 要望の結果 -----------------------------------------------------------------------------


def test_反映した後の位置は_wait_の要望の項目に出る() -> None:
    state = {**shape.initial(), "repos": {MAIN: whole()}}
    row = asked(state["repos"][MAIN], "#7 を #3 の次に")
    events.note_wishes(state, MAIN, [row])
    shown = wait._item(events.events_of(state)[-1])
    assert shown["positions"] == [{"issue": 7, "position": 3}, {"issue": 3, "position": 2}]


# --- 元の位置を引き継ぐ Issue ----------------------------------------------------------------


@pytest.mark.parametrize("put", ["先頭", "末尾"])
def test_流し直しで待機に戻った_Issue_は_全体を並べた後も始めたときの位置に入る(put: str) -> None:
    entry = whole()
    entry["blocked"] = [5]  # #5 は待つので、次の #3 が先に始まる
    started(entry, 3)["running"] = []
    entry["queue"] = [3, *entry["queue"]] if put == "先頭" else [*entry["queue"], 3]
    for _ in range(3):
        assert cycled(entry, EIGHT)["queue"] == WHOLE
    asked(entry, "#7 を先頭で流す")
    assert entry["queue"] == [7, 5, 3, 1, 2, 4, 6, 8]
    asked(entry, "#3 を #6 の次に")  # 後から順を頼めば、そちらに従う
    assert entry["queue"] == [7, 5, 1, 2, 4, 6, 3, 8]


def test_止まった_Issue_を流すとだけ頼んでも_始めたときの位置に戻る() -> None:
    entry = whole()
    entry["queue"].remove(5)  # #5 は始められず、キューの外で待っている
    started(entry, 3)["running"] = []
    asked(entry, "#3 を流す")
    assert entry["queue"] == [3, 1, 2, 4, 6, 7, 8]


def test_分けた先は_全体を並べた後も元の_Issue_の位置に入り_番号に触れただけの要望で末尾へ落ちない() -> None:
    entry = whole()
    entry["blocked"] = [5]
    started(entry, 3)["running"] = []
    entry["queue"] = [*entry["queue"], 11]
    issues = [n for n in EIGHT if n["number"] != 3] + [issue(3, "単独の 3", closed="2026-12-26"), issue(11, "残り 11", split(3))]
    expected = [5, 11, 1, 2, 4, 6, 7, 8]
    assert cycled(entry, issues)["queue"] == expected
    asked(entry, "#11 の本文に再現の手順を足す", [5, 1, 2, 4, 6, 7, 8, 11], issues=issues)
    assert entry["queue"] == expected
