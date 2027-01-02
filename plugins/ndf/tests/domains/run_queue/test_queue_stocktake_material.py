"""棚卸しの AI を呼ぶかと、渡す材料を、AI を呼ぶ前にスクリプトで決める（#8166）。"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import git_sandbox
import pytest
from ndf import contracts
from ndf.domains.backlog import cli as backlog_cli
from ndf.domains.backlog import model, state
from ndf.domains.queue import base_span, shape, stocktake_material, stocktake_run, take_ready, verify_plan
from ndf.domains.run import issue_members, operation, trackers
from ndf.domains.run.issue_members import Members
from ndf.domains.run.spend import Spend

from .test_queue_stocktake import _held, _no_pulls, _none
from .test_queue_stocktake_wanted import ANSWER, FROM_GUEST, ME, MINE, REWRITTEN, Issues

OLD, NEW = "2000-01-01T00:00:00Z", "2999-01-01T00:00:00Z"
HUMAN = "human: 一覧を見る"
# 場面の 2 つ目のコミットが変えたファイルを指す本文（差分のパスで候補に入る）
TOUCHED = "README を直す"


def _step(step: int, **more: Any) -> dict[str, Any]:
    return {"step": step, "why": "根拠", **more}


def _estimate(number: int, ubv: int = 5, impact: str = "機能") -> dict[str, Any]:
    return {"number": number, "ubv": _step(ubv, impact=impact), "tc": _step(1), "rr_oe": _step(1), "size": _step(2)}


class Board:
    """棚卸しを 1 回流す場面: 管理先の Issue と、2 種類の AI に渡った指示。本文のバージョンごとの文は `Issues` が決める。"""

    def __init__(self, main: Path) -> None:
        self.main, self.tracker = main, Issues()
        self.rows: dict[int, dict[str, Any]] = {}
        self.labels: dict[int, list[str]] = {}
        self.stocktakes: list[str] = []
        self.estimates: list[str] = []
        self.answer: dict[str, Any] = {}
        self.head = ""

    def add(self, number: int, body: str = "", milestone: str | None = None, created: str = NEW) -> None:
        self.rows[number] = {
            "number": number, "title": f"題 {number}", "body": body, "state": "open", "milestone": milestone, "labels": [],
            "created_at": created, "updated_at": created, "parent": None, "holders": [],
        }  # fmt: skip

    def call_ai(self, prompt: str, *_args: Any) -> Any:
        self.stocktakes.append(prompt)
        answer = {**ANSWER, **self.answer}
        assert not contracts.schema_errors(answer, stocktake_run.SCHEMA)
        return answer, Spend(), None

    def call_without_tools(self, _system: str, prompt: str, *_args: Any) -> Any:
        self.estimates.append(prompt)
        answer = {"estimates": [], **self.answer}
        assert not contracts.schema_errors(answer, stocktake_run.ESTIMATE_SCHEMA)
        return answer, Spend(0.1), None

    def run(self, since: str, ranks: list[int], approved: list[int] | None = None, entry: Any = None) -> dict[str, Any]:
        stocktake_run.write_inputs(stocktake_run._inputs_folder(self.main), since, approved or [], None, ranks)
        got = stocktake_run.main(self.main, entry)
        return got["metrics"][stocktake_run.KEY]["depths"][0]

    def recorded(self) -> dict[str, Any]:
        return state.read(state.state_dir(self.main, "example/app"), "backlog-estimates", {})

    def record(self, *numbers: int) -> None:
        rows = {str(n): {**_estimate(n), "digest": model.snapshot_digest(self.rows[n])} for n in numbers}
        state.write(state.state_dir(self.main, "example/app"), "backlog-estimates", rows)

    def candidates(self) -> list[dict[str, Any]]:
        """棚卸しの AI に渡った候補。"""
        return json.loads(self.candidates_text())

    def candidates_text(self) -> str:
        (prompt,) = self.stocktakes
        (line,) = [row for row in prompt.splitlines() if row.startswith("- 候補の Issue（JSON）: ")]
        return line.partition(": ")[2]


@pytest.fixture
def board(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Board:
    main = tmp_path / "main"
    main.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=main, check=True)
    for text in ("1", "2"):
        (main / "README").write_text(text, encoding="utf-8")
        git_sandbox.sh(main, "add", ".")
        git_sandbox.sh(main, "commit", "-q", "-m", text, identity=True)
    monkeypatch.chdir(main)
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.delenv("NDF_UPKEEP_STATE_DIR", raising=False)
    made = Board(main)
    made.head = git_sandbox.sh(main, "rev-parse", "HEAD").strip()
    source = SimpleNamespace(
        open_issues=lambda _target: list(made.rows.values()), closed_since=lambda _target, _since: [], my_id=lambda _target: ME
    )
    open_rows = [{"number": n, "labels": made.labels} for n in Issues.writers]
    monkeypatch.setattr(
        made.tracker, "open_rows", lambda: [{**r, "labels": [{"name": x} for x in made.labels.get(r["number"], [])]} for r in open_rows]
    )
    monkeypatch.setattr(backlog_cli, "source_of", lambda *_args: backlog_cli.Source(source, None, "example/app"))  # type: ignore[arg-type]
    monkeypatch.setattr(backlog_cli, "_stocktake_scope", lambda _src: None)
    monkeypatch.setattr(base_span, "refresh_base", lambda git: base_span.Base(git, "main", made.head))
    monkeypatch.setattr(trackers, "open_tracker", lambda *_args: made.tracker)
    monkeypatch.setattr(issue_members, "read_members", lambda me, *_: Members(me, frozenset()))
    monkeypatch.setattr(take_ready, "take_ready", lambda *_args: take_ready.Assigned([]))
    monkeypatch.setattr(stocktake_run, "call_ai", made.call_ai)
    monkeypatch.setattr(stocktake_run, "call_without_tools", made.call_without_tools)
    monkeypatch.setattr(stocktake_run, "due_of", lambda _main: lambda _name: [])
    monkeypatch.setattr(stocktake_run.lock, "hold_stocktake", _held)
    monkeypatch.setattr(stocktake_run, "assign_of", lambda *_args: _none)
    monkeypatch.setattr(stocktake_run, "pulls_of", lambda *_args: _no_pulls)
    return made


def test_差分が無ければ_順位待ちの_Issue_の本文と尺度だけを渡し_返った段階を記録する(board: Board) -> None:
    board.add(MINE)
    board.add(2)
    board.answer = {"estimates": [_estimate(MINE)]}
    row = board.run(board.head, [MINE])
    (prompt,) = board.estimates
    assert board.stocktakes == [] and "本文 0" in prompt and "13, 20" in prompt and "題 2" not in prompt and "SKILL.md" not in prompt
    assert board.recorded()[str(MINE)] == {**_estimate(MINE), "digest": model.snapshot_digest(board.rows[MINE])}
    assert (row["error"], row["fixed"]) == (None, 1)


def test_差分も順位待ちの番号も無いか_見積が済んでいれば_AI_を呼ばない(board: Board) -> None:
    board.add(MINE)
    board.record(MINE)
    for ranks in ([], [MINE]):
        row = board.run(board.head, ranks)
        assert row["error"] is None and "AI を呼ばなかった" in row["summary"]
    assert board.stocktakes == board.estimates == []


def test_差分が無くても承認した番号があれば_候補を渡し_人の行は渡さない(board: Board, monkeypatch: pytest.MonkeyPatch) -> None:
    board.add(MINE)
    monkeypatch.setattr(stocktake_run.stocktake_unneeded, "open_human_rows", lambda _entry: [{"issue": MINE, "text": HUMAN}])
    board.run(board.head, [], [MINE], shape.new_entry())
    assert [r["number"] for r in board.candidates()] == [MINE] and HUMAN not in board.stocktakes[0]
    board.stocktakes.clear()
    board.run("HEAD~1", [], [MINE], shape.new_entry())
    assert HUMAN in board.stocktakes[0]


def test_差分があれば候補の番号と経路と要約値と本文を渡し_候補が無ければ_AI_を呼ばない(board: Board) -> None:
    board.add(MINE, milestone="01", created=OLD)
    board.add(7, milestone="01", created=OLD)
    board.tracker.writers = {**Issues.writers, 7: [ME]}
    row = board.run("HEAD~1", [])
    assert board.stocktakes == [] and "候補の Issue が無い" in row["summary"]
    board.run("HEAD~1", [MINE])
    (found,) = board.candidates()
    assert (found["number"], found["routes"], found["body"]) == (MINE, ["manual"], "本文 0")
    assert found["digest"] == model.snapshot_digest(board.rows[MINE])
    assert "`ndf issues candidates` を実行せず" in board.stocktakes[0]


@pytest.mark.parametrize("since", ["HEAD~1", "HEAD"])
def test_確かめ待ちの本文と_ほかの人の未承認の書き換えは_どちらの呼び出しの材料にも入らない(board: Board, since: str) -> None:
    for number in (MINE, FROM_GUEST, REWRITTEN):
        board.add(number, body=f"管理先の今の本文 {number}")
    texts = {FROM_GUEST: "ほかの人の本文", REWRITTEN: "ほかの人の書き換え"}
    real = board.tracker.authorship

    def authorship(number: int, texts_wanted: bool = False, **_more: Any) -> Any:
        got = real(number, texts_wanted)
        if number not in texts:
            return got
        return got._replace(body=texts[number], bodies=(*got.bodies[:-1], got.bodies[-1]._replace(text=texts[number])))

    board.tracker.authorship = lambda number, texts: authorship(number, texts)  # type: ignore[method-assign]
    board.run(since, [MINE, FROM_GUEST, REWRITTEN])
    (prompt,) = board.stocktakes + board.estimates
    assert "本文 0" in prompt
    assert not [text for text in (*texts.values(), "管理先の今の本文") if text in prompt]
    if board.stocktakes:
        shown = {r["number"]: r for r in board.candidates()}
        assert shown[FROM_GUEST]["result"] == "waiting" and "body" not in shown[FROM_GUEST]


def test_残りが確かめる行だけの_Issue_は候補から外し_承認した番号は残す(board: Board, monkeypatch: pytest.MonkeyPatch) -> None:
    board.add(MINE, TOUCHED)
    board.add(2, TOUCHED)
    monkeypatch.setattr(verify_plan, "awaiting_checks", lambda _entry: {MINE})
    board.run("HEAD~1", [], entry=shape.new_entry())
    assert [r["number"] for r in board.candidates()] == [2]
    board.stocktakes.clear()
    board.run("HEAD~1", [], [MINE], shape.new_entry())
    assert [r["number"] for r in board.candidates()] == [MINE, 2]  # #2 は前の回に見たままでも、差分のパスに当たるので残る


def test_運用の_Issue_のラベルがある候補は_操作だけかの見分けから外す(board: Board, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(operation, "HANDS_OVER", True)
    board.add(MINE, TOUCHED)
    board.add(2, TOUCHED)
    board.labels = {2: [operation.LABEL]}
    board.run("HEAD~1", [])
    assert "操作だけかを見分けない: 2\n" in f"{board.stocktakes[0]}\n"


def test_マイルストーンが無ければ順位の手順を渡さず_返った見積のうち求めた正しいものだけを記録する(board: Board) -> None:
    for number in (MINE, 4, 7, 8):
        board.add(number, TOUCHED, created=OLD if number == 7 else NEW)
    board.tracker.writers = {**Issues.writers, 4: [ME], 7: [ME], 8: [ME]}
    board.answer = {"estimates": [_estimate(MINE), _estimate(4, ubv=20), _estimate(7)]}
    row = board.run("HEAD~1", [])
    (prompt,) = board.stocktakes
    assert "前倒し" not in prompt and "--approved" not in prompt and "`ndf issues rank` を実行せず" in prompt
    assert list(board.recorded()) == [str(MINE)]  # #4 は帯の外、#7 は起点より前に作られたので求めていない
    assert "見積を 1 件記録した" in row["summary"] and "#4 #8" in row["summary"] and "帯" in row["summary"]


def _ranked(board: Board, ubv: int) -> None:
    """直近のマイルストーン 01 の #2 と、後ろの 02 の #1 を、#1 の利用者への価値 `ubv` の見積つきで置く。"""
    (board.main / ".ndf").mkdir(exist_ok=True)
    (board.main / ".ndf/backlog.json").write_text(json.dumps({"capacity": 3}), encoding="utf-8")
    board.add(2, TOUCHED, milestone="01")
    board.add(MINE, TOUCHED, milestone="02")
    board.tracker.writers = {**Issues.writers, 2: [ME]}
    steps = ((2, 2), (MINE, ubv))
    rows = {str(n): {**_estimate(n, v, "機能" if v >= 5 else "表示"), "digest": model.snapshot_digest(board.rows[n])} for n, v in steps}
    state.write(state.state_dir(board.main, "example/app"), "backlog-estimates", rows)


def test_マイルストーンがあれば順位をスクリプトが算出し_移す候補が無ければ順位の表を渡さず_見積だけを求める(board: Board) -> None:
    _ranked(board, ubv=2)
    board.add(4, TOUCHED, milestone="01")
    board.tracker.writers = {**board.tracker.writers, 4: [ME]}
    board.answer = {"estimates": [_estimate(4)]}
    board.run("HEAD~1", [])
    (prompt,) = board.stocktakes
    assert "前倒し" not in prompt and '"before"' not in prompt and "`ndf issues rank` を実行せず" in prompt
    assert state.read(state.state_dir(board.main, "example/app"), "backlog-rank", None)["milestones"]
    assert "4" in board.recorded()


def test_移す候補があれば_番号と差と前の順位の表での位置を渡す(board: Board) -> None:
    _ranked(board, ubv=2)
    board.run("HEAD~1", [])
    _ranked(board, ubv=8)
    board.stocktakes.clear()
    board.run("HEAD~1", [])
    (prompt,) = board.stocktakes
    (line,) = [row for row in prompt.splitlines() if "後ろ倒しの候補（JSON" in row]
    moves = json.JSONDecoder().raw_decode(line[line.index("[{") :])[0]
    (earlier,) = [m for m in moves if m["move"] == "前倒し"]
    assert (earlier["number"], earlier["to"], earlier["before"]) == (MINE, "01", {"milestone": "02", "rank": 1})
    assert earlier["diff"] == earlier["cod"] - earlier["boundary_cod"] > 0
    assert "やらない・前倒し・後ろ倒し" in prompt and "`--approved` に渡す" not in prompt


def test_承認の済んだ移動があれば_反映に要る順位の算出を_AI_に任せる(board: Board) -> None:
    _ranked(board, ubv=8)
    row = board.run("HEAD~1", [], [MINE])
    assert row["error"] is None
    assert "`--approved` に渡す" in board.stocktakes[0]


def test_見直しでは候補を_AI_が集め_マイルストーンが無ければ見積の要る番号を渡す(board: Board) -> None:
    for number in (MINE, 2, FROM_GUEST):
        board.add(number, created=OLD)
    board.record(2)
    desk = stocktake_material.open_material(board.main, board.tracker)  # type: ignore[arg-type]
    got = stocktake_material.read_material(desk, stocktake_material.Request(model.REVIEW, "HEAD~1"))
    assert got.issues is None and list(got.digests) == [MINE] and not got.has_milestones


def test_候補を集められなければ_理由を残して止まる(board: Board, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_args: Any) -> Any:
        raise RuntimeError("GitHub に届かない")

    monkeypatch.setattr(backlog_cli, "source_of", broken)
    row = board.run("HEAD~1", [])
    assert "GitHub に届かない" in row["error"] and board.stocktakes == []
