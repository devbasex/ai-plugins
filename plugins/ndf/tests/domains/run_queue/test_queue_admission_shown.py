"""確かめか承認を待つ Issue を、判断の AI の材料には番号・題・作成した人・待っていることだけで載せ、`--status` に番号を出す（#7597）。"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import fake_redmine
import pytest
from ndf import contracts
from ndf.domains.queue import admission_rows, authors, judge_skip, plan, shape, status
from ndf.domains.run import issue_gate

from ._admission_case import GUEST, MARK, ME, Case
from .test_queue_judge_skip import _materials as judged_materials
from .test_queue_open_list import Hub, entry_of, issue, now, world_of
from .test_queue_plan import MAIN
from .test_queue_redmine_filter import Made, made

__all__ = ["made"]
LONG_AGO = "2026-11-01T00:00:00+00:00"


def _waiting_row(number: int, why: str) -> dict[str, Any]:
    return {"issue": number, "title": f"題 {number}", "author": "octo-guest", "why": why, "reason": "理由", "entering": False}


@pytest.mark.parametrize("stocktake_at", [now(), LONG_AGO], ids=["ふつうの周", "棚卸しの周"])
def test_判断の_AI_の材料には_待っている_Issue_の番号と題と作成した人と待っていることだけが入る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, stocktake_at: str
) -> None:
    rows = {1: authors.WAITS_CHECK, 2: authors.WAITS_APPROVAL}
    marked = [{**issue(n, labels=("go",)), "body": f"{MARK}。## 着手の条件\n- after: #9"} for n in rows]
    world = world_of(monkeypatch, tmp_path, Hub([*marked, issue(3, labels=("go",))]))
    waiting = {n: _waiting_row(n, why) for n, why in rows.items()}
    monkeypatch.setattr(world, "issue_contents", lambda _main, numbers=None: {n: waiting.get(n) for n in numbers or ()})
    entry = {
        **entry_of([3], LONG_AGO, stocktake_at),
        shape.ADMISSION: [{**waiting[1], shape.CHOSEN: False}, {**waiting[2], shape.CHOSEN: True}],
        "stuck": [{"issue": 2, "state": "stopped", "reason": MARK}],
        shape.UNAPPROVED: [{"issue": 1, "step": "implement", "reason": MARK}],
    }
    got = world.materials(MAIN, entry, {"reasons": [], "metrics": None}, [])
    assert MARK not in json.dumps(got, ensure_ascii=False)
    assert [i["number"] for i in got["issues"]] == [3]
    assert got["waiting_checks"] == [
        {"number": 1, "title": "題 1", "author": "octo-guest", "waits": authors.WHYS[authors.WAITS_CHECK]},
        {"number": 2, "title": "題 2", "author": "octo-guest", "waits": authors.WHYS[authors.WAITS_APPROVAL]},
    ]


def _status(monkeypatch: pytest.MonkeyPatch, case: Case) -> dict[str, Any]:
    state = {**shape.initial(), "repos": {case.main: case.entry}}
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "PENDING", 1, state))
    got = status.state_result("supervisor", case.folder, None)
    shown_as = contracts.load_json("schemas/io/supervisor.result.schema.json")["properties"]["items"]["items"]["properties"]
    assert {i["result"] for i in got["items"]} <= set(shown_as["result"]["enum"])
    return {i["name"]: i for i in got["items"] if i["result"] == "unapproved"}


def test_確かめか承認を待つ_Issue_の番号が_status_に出て_始まれば消える(case: Case, monkeypatch: pytest.MonkeyPatch) -> None:
    case.issues.put(1, GUEST)
    case.issues.put(2, GUEST)
    case.pick(1)
    case.cycle()
    got = _status(monkeypatch, case)
    assert set(got) == {"#1", "#2"}
    assert "本人の承認を待っている" in got["#1"]["reason"] and "確かめを待っている" in got["#2"]["reason"]
    case.reply("承認する")
    case.cycle()
    assert set(_status(monkeypatch, case)) == {"#2"}


def test_開発中に止まって承認を待つ_Issue_も_status_に出る(case: Case, monkeypatch: pytest.MonkeyPatch) -> None:
    case.issues.put(1, ME)
    case.stop_in_run(1, is_content=False)
    case.cycle()
    assert "開発中に止まり" in _status(monkeypatch, case)["#1"]["reason"]


def test_却下した_Issue_は待っているものとして出さない(case: Case, monkeypatch: pytest.MonkeyPatch) -> None:
    case.issues.put(1, GUEST)
    case.pick(1)
    case.reply("却下する")
    case.cycle()
    assert _status(monkeypatch, case) == {}


def test_待っている_Issue_が変わると_同じ材料とみなして判断を省かない() -> None:
    row = {"number": 1, "title": "題 1", "author": "octo-guest", "waits": authors.WHYS[authors.WAITS_CHECK]}
    same, changed = judged_materials({}), judged_materials({}, waiting_checks=[row])
    assert judge_skip.summary_of(same) == judge_skip.summary_of(judged_materials({}, waiting_checks=[]))
    assert judge_skip.summary_of(same) != judge_skip.summary_of(changed)


def test_Redmine_でも_本人のほかの人が作成したチケットと_履歴を読めないチケットは待つ(
    made: Callable[..., Made],  # noqa: F811 `made` は Redmine の計画のフィクスチャ
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    m = made(None)
    monkeypatch.setattr(issue_gate, "is_on", lambda _main: True)
    m.tickets.fake.issues[8]["author"] = 8
    m.tickets.fake.rules.append((lambda r: r.url.path == "/issues/9.json", fake_redmine.status(403)))
    entry = m.scoped({**shape.new_entry(), "queue": [7, 8, 9]})
    assert shape.waiting_checks(entry) == {8, 9} and shape.outside_scope(entry, [7, 8, 9]) == {8, 9}
    assert admission_rows.shown_rows(entry)[0]["title"] == "題 8"
