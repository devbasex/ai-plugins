"""計画が流す棚卸しが、操作だけの Issue に運用の Issue のラベルを付ける（#7176）。トグル `operation.HANDS_OVER` をオンにして確かめる。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ndf import contracts
from ndf.adapters.github_limits import GitHubError
from ndf.contracts import result
from ndf.domains.queue import (
    stocktake,
    stocktake_operations,
    stocktake_pulls,
    stocktake_run,
    stocktake_unneeded,
    stocktake_wanted,
    take_ready,
)
from ndf.domains.run import operation, spend, trackers
from ndf.domains.run.issues import GitHubIssues
from tickets_world import joined

from .test_queue_stocktake import _held, _no_pulls, _none, hand, records  # noqa: F401 fixture も持ち込む
from .test_queue_take_ready import ME, OTHER, Assigning, issue

ANSWER = {"fixed": 0, "closed": 0, "pending": [], "summary": "済んだ", "blocked": None}


@pytest.fixture
def on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(operation, "HANDS_OVER", True)


@pytest.fixture
def off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(operation, "HANDS_OVER", False)


class Labeling(Assigning):
    """ラベルを足せる GitHub。`broken` の Issue には足せない。"""

    broken = 0

    def rest(self, method: str, path: str, payload: Any = None, params: Any = None, headers: Any = None) -> Any:
        if not path.endswith("/labels"):
            return super().rest(method, path, payload, params, headers)
        number = int(path.split("/")[5])
        if number == self.broken:
            raise GitHubError("権限が無い", 403)
        next(r for r in self.rows if r["number"] == number)["labels"] += [{"name": n} for n in payload["labels"]]
        return []

    def labeled(self) -> list[int]:
        return [r["number"] for r in self.rows if operation.LABEL in {label["name"] for label in r["labels"]}]


def _run(answer: dict[str, Any], label: Any) -> dict[str, Any]:
    def ask(*_args: Any) -> tuple[dict[str, Any], spend.Spend]:
        return answer, spend.Spend()

    return stocktake_run.stocktake(Path("/repo"), ask, lambda name: [], _held, stocktake_run.After(_none, _no_pulls, label))


@pytest.mark.usefixtures("records")
def test_深さが済んだ後は_ラベル_不要のマーカー_確かめ_担当者_記録の順に_回答の値を渡して行う(monkeypatch: pytest.MonkeyPatch) -> None:
    pending = [{"issue": 9, "action": "前倒し", "reason": "待つ"}]
    row = {**stocktake_run._depth_row("diff"), "pending": pending, "operations": [1], "unneeded": [{"issue": 2}], "wanted": [5, 6, 7]}
    checked = [{"issue": 5, "admitted": True, "why": None}, {"issue": 6, "admitted": False, "why": "理由"}]
    calls: list[tuple[Any, ...]] = []

    def port(name: str, got: Any) -> Any:
        return lambda *args: calls.append((name, *args)) or got

    after = stocktake_run.After(
        port("assign", take_ready.Assigned([5], "付けた")),
        port("pulls", stocktake_pulls.Settled([], "PR", spend.Spend(0.2))),
        port("label", stocktake_operations.Labeled([1], "ラベル")),
        port("mark", stocktake_unneeded.Marked([2], "不要")),
        port("admit", stocktake_wanted.Admitted(checked, spend.Spend(0.1), "確かめ")),
        port("keep", None),
    )
    charged, spent = stocktake_run._finish(after, [row])
    assert calls == [
        ("label", {1}), ("mark", [{"issue": 2}]), ("admit", {5, 6, 7}), ("assign", {9}, {5}), ("pulls",), ("keep", {7}, pending),
    ]  # fmt: skip
    assert (charged, spent) == ({
        "assigned": [5], "assign_note": "付けた", "triaged": [], "triage_note": "PR", "labeled": [1], "label_note": "ラベル",
        "marked": [2], "mark_note": "不要", "checked": checked, "check_note": "確かめ",
    }, spend.Spend(0.1) + spend.Spend(0.2))  # fmt: skip


@pytest.mark.usefixtures("on")
def test_AI_が操作だけと回答した_Issue_にラベルが無ければ付け_番号を結果に出す(records: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    hub = Labeling([issue(1), issue(2, ME), issue(3, labels=(operation.LABEL,)), issue(4)])
    monkeypatch.setattr(trackers, "open_tracker", lambda *_args: GitHubIssues.of(hub))  # type: ignore[arg-type]
    got = _run({**ANSWER, "operations": [1, 2, 3]}, stocktake_run.label_of(Path("/repo"), None))
    assert hub.labeled() == [1, 2, 3]
    (records / stocktake_run.OUT).write_text(f"{json.dumps(got)}\n", encoding="utf-8")
    assert "運用の Issue のラベルを付けた 2 件（#1 #2）" in stocktake.result_text(stocktake_run.ended(records))


def test_棚卸しが見てよい範囲の外の_Issue_には_AI_が回答しても付けない() -> None:
    hub = Labeling([issue(1, labels=("mine",)), issue(2, OTHER, labels=("mine",)), issue(3)])
    got = stocktake_operations.label_operations(GitHubIssues.of(hub), [1, 2, 3, 99], "label:mine")  # type: ignore[arg-type]
    assert (got, hub.labeled()) == (stocktake_operations.Labeled([1]), [1])


def test_1_件に付けられなくても_ほかには付けて理由を残す() -> None:
    hub = Labeling([issue(1), issue(2)])
    hub.broken = 1
    got = stocktake_operations.label_operations(GitHubIssues.of(hub), [1, 2], None)  # type: ignore[arg-type]
    assert got.numbers == [2] and "#1（権限が無い" in str(got.note)


def test_管理先を読めなくても_棚卸しの結果を失わずに理由を残す(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: Any) -> Any:
        raise RuntimeError("GitHub に届かない")

    monkeypatch.setattr(trackers, "open_tracker", broken)
    got = stocktake_run.label_of(Path("/repo"), None)([1])
    assert got.numbers == [] and "GitHub に届かない" in str(got.note)


def test_Redmine_では同じ名前のマーカーを付け_もう一度流しても重ねない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path / "main")], check=True)  # 本文の書き換えのロックはリポジトリの保存先に置く
    world = joined(tmp_path, monkeypatch)
    world.fake.add(7, description="ストアへ登録する")
    tracker = trackers.open_tracker(world.main, lambda: pytest.fail("GitHub を読んだ"), "o/r")
    assert stocktake_operations.label_operations(tracker, [7], None).numbers == [7]
    assert tracker.is_operation(7)
    assert stocktake_operations.label_operations(tracker, [7], None).numbers == []


def _prompt(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> str:
    seen: list[str] = []

    def call_ai(prompt: str, *_args: object) -> tuple[dict[str, object], spend.Spend, None]:
        seen.append(prompt)
        return {"pending": [], "summary": "済んだ"}, spend.Spend(), None

    monkeypatch.setattr(stocktake_run, "call_ai", call_ai)
    hand(monkeypatch, 1)
    stocktake_run.ai_ask(tmp_path, None)("diff", "v1.0.0", ())
    return seen[0]


@pytest.mark.usefixtures("on")
def test_棚卸しの指示に_使い分けと番号の返し方を足す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    prompt = _prompt(monkeypatch, tmp_path)
    assert operation.LABEL in prompt and "`operations`" in prompt and contracts.load_text(operation.USE).strip() in prompt


@pytest.mark.usefixtures("off")
def test_トグルがオフの間は_棚卸しの指示に足さない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    prompt = _prompt(monkeypatch, tmp_path)
    assert not [word for word in ("運用の Issue", "`operations`", "{operation}") if word in prompt]


@pytest.mark.usefixtures("records")
@pytest.mark.parametrize("on", [False, True], ids=["オフ", "オン"])
def test_ラベルを付ける口は_トグルがオンのときだけ棚卸しに渡す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, on: bool) -> None:
    given: list[Any] = []
    monkeypatch.setattr(operation, "HANDS_OVER", on)
    monkeypatch.setattr(stocktake_run, "stocktake", lambda *args: given.append(args[4]) or {})
    monkeypatch.setattr(stocktake_run, "due_of", lambda main: None)
    monkeypatch.setattr(stocktake_run.issue_gate, "is_on", lambda main: False)
    stocktake_run.main(tmp_path, None)
    assert (given[0].label is not None) is on


@pytest.mark.usefixtures("off")
def test_トグルがオフなら_AI_が番号を返しても結果は今と同じ形である(records: Path) -> None:  # noqa: F811
    plain = _run(dict(ANSWER), None)
    assert _run({**ANSWER, "operations": [1]}, None) == plain
    assert plain["status"] == result.OK and stocktake_run.LABELED not in plain["metrics"][stocktake_run.KEY]


def test_棚卸しの回答の形は_操作だけの番号の有無のどちらも受け付ける() -> None:
    for more in ({}, {"operations": []}, {"operations": [3]}):
        assert not contracts.schema_errors({**ANSWER, **more}, stocktake_run.SCHEMA)
