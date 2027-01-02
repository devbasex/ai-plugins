"""計画が流す棚卸しが、前提の無くなった `human:` の行に、根拠を添えて不要のマーカーを付ける（#7066）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ndf import contracts
from ndf.domains.queue import observe, shape, start_waits, stocktake, stocktake_run, stocktake_unneeded
from ndf.domains.run import record, release_checks, spend, start_conditions, trackers
from ndf.domains.run.issues import GitHubIssues
from tickets_world import joined

from .test_queue_authors import Hub
from .test_queue_plan import MAIN, Fake
from .test_queue_start_waits import _status
from .test_queue_stocktake import _held, _no_pulls, _none, hand, records  # noqa: F401 fixture も持ち込む
from .test_queue_take_ready import ME, OTHER, issue

ANSWER = {"fixed": 0, "closed": 0, "pending": [], "summary": "済んだ", "blocked": None}
LIST = "human: 一覧を見る 【開く所】 一覧の画面 【すること】 開く 【よい状態】 表が出る 【行える場所】 スマートフォン（#3・PR #4）"
LOGIN = "human: 起動を見る"
BODY = f"前書き\n\n## 着手の条件\n\n- {LIST}\n- [ ] {LOGIN}\n\n## 進行\n\n前の記録\n"
# 根拠に挙げる PR と Issue
PLACES = {
    ("r", 12): {"pullState": "MERGED"},
    ("r", 13): {"pullState": "OPEN"},
    ("r", 14): {"pullState": "CLOSED"},
    ("r", 15): {"issueState": "CLOSED"},
    ("r", 16): {"issueState": "OPEN"},
    ("x", 12): {"issueState": "CLOSED"},
}


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


class Writing(Hub):
    """本文を書き換えられ、`PLACES` の PR と Issue を読める GitHub。"""

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None, headers: Any = None) -> Any:
        found = next(r for r in self.rows if path == f"/repos/o/r/issues/{r['number']}")
        found.update(payload or {})
        return found

    def graphql(self, query: str, variables: dict[str, Any], every_error: bool = False) -> dict[str, Any]:
        """無い番号は、本物と同じく null にする。"""
        return {"repository": {"issueOrPullRequest": PLACES.get((variables["n"], variables["i"]))}}

    def body(self, number: int) -> str:
        return str(next(r["body"] for r in self.rows if r["number"] == number))


def _found(number: int = 5, text: str = LIST, evidence: str = "#12") -> dict[str, Any]:
    return {"issue": number, "text": text, "reason": "一覧の画面が\n無くなった（#8・PR #9）。", "evidence": evidence}


def _mark(hub: Hub, *found: dict[str, Any], scope: str | None = None) -> stocktake_unneeded.Marked:
    return stocktake_unneeded.mark_unneeded(GitHubIssues.of(hub), hub, found, scope)  # type: ignore[arg-type]


def _left(body: str) -> list[str]:
    return [c["text"] for c in start_conditions.read_conditions(body) if not c["checked"]]


def test_AI_が前提が無くなったと回答した人の行に_根拠を添えたマーカーを付け_番号を結果に出す(
    records: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hub = Writing([issue(5, ME, body=BODY)])
    monkeypatch.setattr(stocktake_run, "hub_of", lambda main: hub)
    monkeypatch.setattr(trackers, "open_tracker", lambda *_args: GitHubIssues.of(hub))  # type: ignore[arg-type]
    after = stocktake_run.After(_none, _no_pulls, None, stocktake_run.unneeded_of(Path("/repo"), None))
    answered = {**ANSWER, "unneeded": [_found()]}
    assert not contracts.schema_errors(answered, stocktake_run.SCHEMA)
    got = stocktake_run.stocktake(Path("/repo"), lambda *_a: (answered, spend.Spend()), lambda name: [], _held, after)
    assert _left(hub.body(5)) == [LOGIN]
    (marked,) = [line for line in hub.body(5).splitlines() if line.startswith("- [x]")]
    assert marked.startswith(f"- [x] {LIST}（不要: 一覧の画面が 無くなった") and marked.endswith("根拠 #12）")
    assert hub.body(5).startswith("前書き\n") and hub.body(5).endswith("## 進行\n\n前の記録\n")
    (records / stocktake_run.OUT).write_text(f"{json.dumps(got)}\n", encoding="utf-8")
    assert "不要のマーカーを付けた 1 件（#5）" in stocktake.result_text(stocktake_run.ended(records))


@pytest.mark.parametrize("evidence", ["#12", "#15", "o/x#12"], ids=["マージ済みの_PR", "閉じた_Issue", "ほかのリポジトリ"])
def test_前提を無くした_PR_か_Issue_が済んでいれば_マーカーを付ける(evidence: str) -> None:
    hub = Writing([issue(5, body=BODY)])
    assert _mark(hub, _found(evidence=evidence)) == stocktake_unneeded.Marked([5])
    assert _left(hub.body(5)) == [LOGIN]


@pytest.mark.parametrize("evidence", ["画面が無い", "#13", "#14", "#16", "#99"])
def test_根拠の無い行と_根拠を確かめられない行にはマーカーを付けず_理由を残す(evidence: str) -> None:
    hub = Writing([issue(5, body=BODY)])
    got = _mark(hub, _found(evidence=evidence))
    assert (got.numbers, hub.body(5)) == ([], BODY) and "#5（" in str(got.note)


def test_1_つの_Issue_の_2_行に付け_本文に無い行と見てよい範囲の外の_Issue_には付けない() -> None:
    hub = Writing([issue(5, body=BODY, labels=("mine",)), issue(6, OTHER, body=BODY, labels=("mine",)), issue(7, body=BODY)])
    got = _mark(hub, _found(), _found(text=LOGIN), _found(text="human: 無い行"), _found(6), _found(7), scope="label:mine")
    assert got.numbers == [5] and _left(hub.body(5)) == [] and hub.body(6) == hub.body(7) == BODY
    assert all(why in str(got.note) for why in ("無い行", "#6（", "#7（"))


def test_管理先を読めなくても_棚卸しの結果を失わずに理由を残す(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(_main: Path) -> Any:
        raise RuntimeError("GitHub に届かない")

    monkeypatch.setattr(stocktake_run, "hub_of", broken)
    got = stocktake_run.unneeded_of(Path("/repo"), None)([_found()])
    assert got.numbers == [] and "GitHub に届かない" in str(got.note)


def test_Redmine_では閉じたチケットを根拠にしてマーカーを付ける(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path / "main")], check=True)  # 本文の書き換えのロックはリポジトリの保存先に置く
    world = joined(tmp_path, monkeypatch)
    world.fake.add(7, description="本文")
    world.fake.add(8, status=5)
    tracker = trackers.open_tracker(world.main, lambda: pytest.fail("GitHub を読んだ"), "o/r")
    tracker.wait_on(7, [LOGIN])
    got = stocktake_unneeded.mark_unneeded(tracker, Writing([]), [_found(7, LOGIN, "#R8")], None)
    assert got == stocktake_unneeded.Marked([7]) and _left(tracker.body(7)) == []
    refused = stocktake_unneeded.mark_unneeded(tracker, Writing([]), [_found(7, LOGIN, "#R7")], None)
    assert refused.numbers == [] and "#R7（" in str(refused.note)


def test_マーカーの付いた行は_残りの条件と_status_の人の行に出ず_すべて済んだ確認の_Issue_は閉じる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hub = Writing([issue(n, body=f"{release_checks.MARK}\n{BODY}") for n in (5, 6)])
    _mark(hub, _found(5), _found(6), _found(6, LOGIN))
    world = Fake([])
    world.waiting = {n: {"updated_at": "t1", "body": hub.body(n)} for n in (5, 6)}
    entry = {**shape.new_entry(), "authors": "all"}
    observe.read_waits(world, MAIN, entry)  # type: ignore[arg-type]
    assert [c[1] for c in world.calls if c[0] == "close"] == [6] and entry["queue"] == []
    assert release_checks.rows_left(hub.body(5)) == {"check": 0, "human": 1}
    (item,) = _status(tmp_path, monkeypatch, entry)
    assert item["name"] == "#5" and [r["text"] for r in item["human_rows"]] == ["起動を見る"]
    assert "一覧を見る" not in item["reason"]


@pytest.mark.usefixtures("records")
def test_差分の棚卸しの指示にだけ_条件待ちに残る人の行を渡す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    done = LOGIN.replace("起動", "済んだ画面")
    rows = [
        {"number": 5, "updated_at": "t1", "body": f"## 着手の条件\n\n- {LIST}\n- [x] {done}\n- after: #3\n"},
        {"number": 6, "updated_at": "t1", "body": "条件の無い本文"},
    ]
    entry = {**shape.new_entry(), shape.WAITS: start_waits.refreshed_waits(rows, [])}
    seen: list[str] = []

    def call_ai(prompt: str, *_args: object) -> tuple[dict[str, object], spend.Spend, None]:
        seen.append(prompt)
        return dict(ANSWER), spend.Spend(), None

    monkeypatch.setattr(stocktake_run, "call_ai", call_ai)
    monkeypatch.setattr(stocktake_run, "due_of", lambda main: lambda name: ["count"])
    monkeypatch.setattr(stocktake_run.lock, "hold_stocktake", _held)
    monkeypatch.setattr(stocktake_run, "assign_of", lambda *_args: _none)
    monkeypatch.setattr(stocktake_run, "pulls_of", lambda *_args: _no_pulls)
    monkeypatch.setattr(stocktake_run, "waiting_of", lambda main: lambda numbers: set())
    hand(monkeypatch, 5)
    stocktake_run.main(tmp_path, entry)
    assert len(seen) == 3 and [LIST in prompt for prompt in seen] == [True, False, False]
    assert done not in seen[0] and start_waits.NO_CONDITIONS not in seen[0]
