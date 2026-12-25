"""`ndf verify` の AI のステップが期限を超えたときの扱いと、集め直しを待つ `check:` の行の見せ方（#7188）。"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.contracts import limits
from ndf.domains.queue import settle, shape, status, stocktake, stocktake_run, verify_cycle, verify_plan, verify_run, verify_steps
from ndf.domains.run import start_conditions as sc
from ndf.domains.run.ai import Failed, TimedOut
from ndf.domains.run.spend import Spend

from .test_queue_plan import MAIN, Fake, _close, answer  # noqa: F401 クリーンアップの fixture を持ち込む
from .test_queue_stocktake import DONE, Stocktaking
from .test_queue_verify import ENVIRONMENTS, LOGIN, RESTART, STATUS, _body
from .test_queue_verify_cycle import Outside, Verifying, _dbos_closed, _entry, _run, _verify_issues  # noqa: F401 fixture も持ち込む

LATE = TimedOut("claude が期限 1800 秒を超えた")


def _row(text: str, result: str = "passed") -> dict[str, Any]:
    """step.schema.json の形の、行 1 つの回答。"""
    return {"row": text, "result": result, "evidence": "見た", "shots": [], "reason": "", "watch": [], "watch_failed": []}


def _waiting_entry(*rows: str, runs: Optional[list[dict[str, Any]]] = None) -> dict[str, Any]:
    """Issue 101 に着手の条件 `rows` が残る計画。"""
    entry = _entry([] if runs is None else runs)
    entry[shape.WAITS] = [{"issue": 101, "updated_at": "t", "progress": None, "awaiting": sc.read_conditions(_body(*rows))}]
    for c in entry[shape.WAITS][0]["awaiting"]:
        c["met"] = False
    return entry


def _end(world: Verifying, entry: dict[str, Any], *results: dict[str, Any]) -> None:
    """確かめの Issue 201 の `ndf verify` が `results` を書いて終わった周。"""
    entry[shape.VERIFY]["runs"] = [_run(201, "trial-session", shape.RUNNING)]
    world.results[201] = {"state": verify_steps.FINISHED, "retry_at": None, "results": list(results)}
    verify_cycle.observe_verify(world, MAIN, entry)


def _late(text: str) -> dict[str, Any]:
    return {"issue": 101, "text": text, "result": "unverified", "step_timeout": True}


def _pass_retry(entry: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    """集め直しを待つ時刻を過ぎたことにする。"""
    later = max(verify_plan.regather_at(at) for at in entry[shape.VERIFY]["tried"].values())
    monkeypatch.setattr(verify_cycle, "_cycle_time", lambda: later)


# --- 時間切れになった組を、同じ形で流し直さない ---


def test_時間切れになった行は_次の確かめの_Issue_でマーカーが付き_ほかの行と同じ_AI_のステップに入らない(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    other = "check: trial-session: 別の画面を見る"
    world, entry = Verifying(), _waiting_entry(RESTART, STATUS, other)
    given: list[Any] = []
    world.file_verify = lambda main, environment, rows, busy=(): given.extend(rows) or 202  # type: ignore[method-assign]
    _end(world, entry, _late(RESTART), _late(STATUS), {"issue": 101, "text": other, "result": "unverified"})
    _pass_retry(entry, monkeypatch)
    verify_cycle.observe_verify(world, MAIN, entry)
    environment, rows = verify_plan.verify_issue_rows(verify_plan.verify_issue_text("trial-session", given))
    alone = {r["text"] for r in rows if r.get("alone")}
    assert environment == "trial-session" and alone == {RESTART, STATUS} and len(rows) == 3
    grouped = [{"kind": "ai", "do": "まとめて見る", "rows": ["R1", "R2", "R3"]}]  # AI が前と同じ組を返しても
    steps = verify_run.settle_plan(grouped, [r["text"] for r in rows], alone)
    assert sorted(s["rows"] for s in steps) == sorted([[other], [RESTART], [STATUS]])


def test_手順の_AI_が単独のステップにした時間切れの行は_そのステップのまま流す() -> None:
    steps = [{"kind": "ai", "do": "準備から見る", "rows": ["R1"]}, {"kind": "ai", "do": "見る", "rows": ["R2"]}]
    got = verify_run.settle_plan(steps, [RESTART, STATUS], {RESTART})
    assert [(s["do"], s["rows"]) for s in got] == [("準備から見る", [RESTART]), ("見る", [STATUS])]


@pytest.mark.usefixtures("_dbos_closed")
def test_ndf_verify_は確かめの_Issue_のマーカーのある行を_ほかの行と組ませずに流す(tmp_path: Path) -> None:
    issues = _verify_issues()
    rows = [{"issue": 101, "text": RESTART, "alone": True}, {"issue": 102, "text": STATUS}]
    issues.bodies[201] = verify_plan.verify_issue_text("trial-session", rows)
    outside = Outside(issues, [{"kind": "ai", "do": "まとめて見る", "rows": ["R1", "R2"]}])
    verify_run.run_verify(tmp_path, 201, outside)
    assert outside.asked == ["まとめて見る", "試し用のセッションを止めて再開し、実行が続くことを見る"]


# --- 済んだ行の結果を、ほかの行の時間切れで失わない ---


@pytest.mark.usefixtures("_dbos_closed")
def test_時間切れになったステップでも_済んだ行の結果は元の_Issue_に書き_残りの行だけを時間切れにする(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prompts: list[str] = []

    def call_ai(prompt: str, *_args: Any) -> Any:
        """1 行目を途中の記録に足し、2 行目を書きかけたところで期限を超える。"""
        prompts.append(prompt)
        found = re.search(r"`([^`]*rows\.jsonl)`", prompt)
        assert found is not None
        unknown = json.dumps(_row("知らない行"), ensure_ascii=False)
        half = json.dumps(_row(STATUS), ensure_ascii=False)[:20]
        Path(found[1]).write_text(f"{json.dumps(_row(RESTART), ensure_ascii=False)}\n{unknown}\n{half}", encoding="utf-8")
        raise LATE

    monkeypatch.setattr(verify_run, "call_ai", call_ai)
    monkeypatch.setattr(verify_run, "verify_folder", lambda main: tmp_path / "verify")
    real = object.__new__(verify_run.RealOutside)
    real.main, real.spent = tmp_path, Spend()
    issues = _verify_issues()
    outside = Outside(issues, [{"kind": "ai", "do": "見る", "rows": [RESTART, STATUS]}])
    outside.step = real.step  # type: ignore[method-assign]
    got = verify_run.run_verify(tmp_path / "db", 201, outside)["metrics"]["verify"]
    assert [(r["text"], r["result"], r.get("step_timeout")) for r in got["results"]] == [
        (RESTART, "passed", None),
        (STATUS, "unverified", True),
    ]
    assert sc.read_conditions(issues.bodies[101])[0]["checked"] and not sc.read_conditions(issues.bodies[102])[0]["checked"]
    assert len(prompts) == 1 and list((tmp_path / "verify").iterdir()) == []  # 途中の記録は残さない


@pytest.mark.usefixtures("_dbos_closed")
def test_時間切れでない失敗の行は_次の回で単独にするマーカーを付けない(tmp_path: Path) -> None:
    outside = Outside(_verify_issues(), [{"kind": "ai", "do": "見る", "rows": [RESTART, STATUS]}])

    def step(*_args: Any) -> Any:
        raise verify_run.StepFailed(Failed("利用上限に達した"), [])

    outside.step = step  # type: ignore[method-assign]
    got = verify_run.run_verify(tmp_path, 201, outside)["metrics"]["verify"]
    assert [(r["result"], "step_timeout" in r) for r in got["results"]] == [("unverified", False)] * 2


# --- 集め直しの時刻と、待っている行を漏れと読まないこと ---


def test_集め直しを待つ行の次に集める時刻が_status_の理由に出る() -> None:
    world, entry = Verifying(), _waiting_entry(RESTART)
    _end(world, entry, _late(RESTART))
    (tried,) = entry[shape.VERIFY]["tried"].values()
    due = (datetime.fromisoformat(tried) + timedelta(seconds=limits.seconds("verify.retry"))).isoformat()
    (item,) = [i for i in status._repo_items(MAIN, entry, []) if i["name"] == "#101"]
    assert due in item["reason"] and RESTART in item["reason"]


def test_確かめる予定の無い_check_の行には_集め直しの時刻を出さない() -> None:
    world, entry = Verifying(), _waiting_entry(RESTART)
    assert verify_plan.check_waits(entry) == []  # まだ確かめていない
    _end(world, entry, _late(RESTART))
    (row,) = verify_plan.check_waits(entry)
    assert row["regather_at"] is not None and row["filed_in"] is None
    entry[shape.VERIFY]["missing_env"] = {"trial-session": ["SESSION_TOKEN"]}
    assert verify_plan.check_waits(entry) == []  # 環境変数が渡るまで集め直さない
    entry[shape.VERIFY].update(missing_env={}, enabled=False)
    assert verify_plan.check_waits(entry) == []  # 確かめを流さない設定


def test_確かめの_Issue_に入っている行は_その番号を予定に持つ() -> None:
    run = {**_run(201, "trial-session"), "rows": [{"issue": 101, "text": RESTART}]}
    (row,) = verify_plan.check_waits(_waiting_entry(RESTART, runs=[run]))
    assert (row["filed_in"], row["regather_at"]) == (201, None)


def _after_stocktake(tmp_path: Path, entry: dict[str, Any]) -> list[int]:
    """Issue 101 を「そのほか」で挙げた棚卸しが終わった後に、レフェリーが捌く判断待ちの Issue。"""
    world = Stocktaking()
    world.result = {**DONE, "pending": [{"issue": 101, "action": "そのほか", "reason": "どの確かめにも載っていない", "depth": "diff"}]}
    entry[shape.STOCKTAKE_RUN] = {**stocktake.due_row("v1", "バージョンが出た"), "state": shape.RUNNING}
    state = {**shape.initial(), "repos": {MAIN: entry}}
    stocktake._read_ended(world, state, MAIN, entry, datetime.fromisoformat("2026-12-25T00:00:00+00:00"))  # type: ignore[arg-type]
    return [r["issue"] for r in entry[shape.STOCKTAKE_PENDING]]


def test_棚卸しが漏れと挙げた_集め直しを待つ行だけの_Issue_は_レフェリーへ渡さない(tmp_path: Path) -> None:
    waiting = _waiting_entry(RESTART)
    _end(Verifying(), waiting, _late(RESTART))
    assert _after_stocktake(tmp_path, waiting) == []
    with_human = _waiting_entry(RESTART, LOGIN)  # ほかの条件も残る Issue の調べは渡す
    _end(Verifying(), with_human, _late(RESTART))
    assert _after_stocktake(tmp_path, with_human) == [101]


def test_単独のステップでも時間切れになった行は_行を分ける調べとしてレフェリーへ渡す(tmp_path: Path) -> None:
    entry = _waiting_entry(RESTART)
    for _ in range(verify_plan.LATE_TWICE):
        _end(Verifying(), entry, _late(RESTART))
    assert verify_plan.check_waits(entry)[0]["timeouts"] == 2
    assert _after_stocktake(tmp_path, entry) == [101]


def test_棚卸しの指示に_集め直しの時刻が入る(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    entry, seen = _waiting_entry(RESTART), []
    _end(Verifying(), entry, _late(RESTART))
    (row,) = verify_plan.check_waits(entry)

    def call_ai(prompt: str, *_args: Any) -> Any:
        seen.append(prompt)
        return {}, Spend(), None

    monkeypatch.setattr(stocktake_run, "call_ai", call_ai)
    stocktake_run.ai_ask(tmp_path, None, checks=[row])("diff", "v1.0.0", ())
    assert row["regather_at"] in seen[0]


@pytest.mark.parametrize("state", [verify_cycle.QUEUED, shape.RUNNING, shape.WAITING])
def test_レフェリーは確かめの_Issue_に追記せず_ほかの_Issue_には追記する(state: str) -> None:
    world = Fake([])
    entry = _entry([_run(201, "trial-session", state, "2026-12-25T00:00:00+00:00")], envs=ENVIRONMENTS)
    more = [{"issue": 201, "text": f"次の行も確かめる\n- {RESTART}"}, {"issue": 7, "text": "補足"}]
    errors = settle.settle_answer(world, MAIN, entry, {"answer": answer(append=more)}, [])  # type: ignore[arg-type]
    assert [c for c in world.calls if c[0] == "append"] == [("append", 7)]
    assert any("#201 は確かめの Issue なので追記しない" in e for e in errors)
