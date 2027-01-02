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
from .test_queue_stocktake import hand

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


AT = "2026-01-02T03:04:05+00:00"


@pytest.mark.parametrize(
    ("kept", "changed"),
    [
        ({"tried": AT, "crashed": "上限に達した", "late": 1}, {"regather_at": True, "timeouts": 1, "crashed": "上限に達した"}),
        ({"unarrived": {"waiting_for": "arrival"}}, {"arrival": {"waiting_for": "arrival"}}),  # まだ流していなくても出す
        ({"tried": AT, "forms": verify_plan.STOPPED}, {"stopped": True}),
        ({"tried": AT, "sorts": {"sort": verify_plan.VERIFIABLE}}, {"regather_at": True}),
        ({"tried": AT, "sorts": {"sort": verify_plan.WORK}}, None),
        ({"sorts": {"sort": verify_plan.VERIFIABLE}}, None),
        ({"tried": AT, "filed": 201, "sorts": {"sort": verify_plan.WORK}}, {"filed_in": 201}),  # 入っている行は仕分けを見ない
    ],
)
def test_予定の行は_記録の組み合わせごとに決まった項目を決まった順に持つ(kept: dict[str, Any], changed: Optional[dict[str, Any]]) -> None:
    row = {"issue": 101, "text": RESTART}
    runs = [{**_run(kept["filed"], "trial-session"), "rows": [row]}] if "filed" in kept else []
    entry = _waiting_entry(RESTART, runs=runs)
    for name in set(kept) - {"filed"}:
        entry[shape.VERIFY][name][verify_plan.line_key(row)] = kept[name]
    expected = []
    if changed is not None:
        due = {"regather_at": verify_plan.regather_at(AT).isoformat()} if "regather_at" in changed else {}
        expected = [{**row, "filed_in": None, "regather_at": None, "timeouts": 0, "stopped": False, **changed, **due}]
    assert json.dumps(verify_plan.check_waits(entry)) == json.dumps(expected)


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


def test_場面ごとに分けても時間切れになった行は_行を分ける調べとしてレフェリーへ渡す(tmp_path: Path) -> None:
    entry = _waiting_entry(RESTART)
    _end(Verifying(), entry, {**_late(RESTART), "next_form": "split"})
    assert _after_stocktake(tmp_path, entry) == []  # 次は場面ごとに分けて流す
    _end(Verifying(), entry, {**_late(RESTART), "next_form": "stopped"})
    (row,) = verify_plan.check_waits(entry)
    assert (row["timeouts"], row["stopped"], row["regather_at"]) == (2, True, None)
    assert _after_stocktake(tmp_path, entry) == [101]


def test_棚卸しの指示に_集め直す行は候補の番号だけが_もう集め直さない行は文ごと入る(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entry, seen = _waiting_entry(RESTART), []
    _end(Verifying(), entry, _late(RESTART))
    (row,) = verify_plan.check_waits(entry)
    stopped = {**row, "issue": row["issue"] + 1, "text": "check: 別の行", "stopped": True}
    outside = {**stopped, "issue": 999, "text": "check: 候補の外の行"}

    def call_ai(prompt: str, *_args: Any) -> Any:
        seen.append(prompt)
        return {"pending": [], "summary": "済んだ"}, Spend(), None

    monkeypatch.setattr(stocktake_run, "call_ai", call_ai)
    hand(monkeypatch, row["issue"], stopped["issue"])
    stocktake_run.ai_ask(tmp_path, None, left=stocktake_run.Left(checks=[row, stopped, outside]))("diff", "v1.0.0", ())
    assert f'"waiting": [{row["issue"]}]' in seen[0] and row["text"] not in seen[0]
    assert stopped["text"] in seen[0] and outside["text"] not in seen[0]


@pytest.mark.parametrize("state", [verify_cycle.QUEUED, shape.RUNNING, shape.WAITING])
def test_レフェリーは確かめの_Issue_に追記せず_ほかの_Issue_には追記する(state: str) -> None:
    world = Fake([])
    entry = _entry([_run(201, "trial-session", state, "2026-12-25T00:00:00+00:00")], envs=ENVIRONMENTS)
    more = [{"issue": 201, "text": f"次の行も確かめる\n- {RESTART}"}, {"issue": 7, "text": "補足"}]
    errors = settle.settle_answer(world, MAIN, entry, {"answer": answer(append=more)}, [])  # type: ignore[arg-type]
    assert [c for c in world.calls if c[0] == "append"] == [("append", 7)]
    assert any("#201 は確かめの Issue なので追記しない" in e for e in errors)


# --- 回答に無い行・前のステップの失敗・場面ごとのステップ（#7348） ---


class Answering(Outside):
    """AI のステップの呼び出しごとに、`replies` の次の 1 つ（回答の並びか、上げる失敗）を返す。"""

    def __init__(self, issues: Any, steps: list[dict[str, Any]], replies: list[Any]) -> None:
        super().__init__(issues, steps)
        self.replies, self.given = replies, []  # type: ignore[var-annotated]

    def step(self, environment: str, about: Any, step: Any) -> list[dict[str, Any]]:
        self.given.append(dict(step))
        reply = self.replies[len(self.given) - 1]
        if isinstance(reply, Exception):
            raise reply
        return list(reply)


BOTH = [{"kind": "ai", "do": "見る", "rows": ["R1", "R2"]}]
EACH = [{"kind": "ai", "do": "準備する", "rows": ["R1"]}, {"kind": "ai", "do": "続きを見る", "rows": ["R2"]}]


def _results(tmp_path: Path, outside: Outside) -> dict[str, dict[str, Any]]:
    got = verify_run.run_verify(tmp_path, 201, outside)["metrics"]["verify"]["results"]
    assert len(got) == len({r["text"] for r in got})  # 1 行の結果は 1 度だけ書く
    return {r["text"]: r for r in got}


@pytest.mark.usefixtures("_dbos_closed")
@pytest.mark.parametrize("said", [STATUS.removeprefix("check: "), f"- {STATUS}"])
def test_AI_が前置きを変えて写した行の結果も_もう一度問わずに元の_Issue_へ書く(tmp_path: Path, said: str) -> None:
    outside = Answering(_verify_issues(), BOTH, [[_row(RESTART), _row(said)]])
    assert {r["result"] for r in _results(tmp_path, outside).values()} == {"passed"} and len(outside.given) == 1


@pytest.mark.usefixtures("_dbos_closed")
def test_回答に無い行は_その行だけをもう一度問い_返った結果を書く(tmp_path: Path) -> None:
    outside = Answering(_verify_issues(), BOTH, [[_row(RESTART)], [_row(STATUS, "failed")]])
    got = _results(tmp_path, outside)
    assert (got[RESTART]["result"], got[STATUS]["result"]) == ("passed", "failed")
    assert [s["rows"] for s in outside.given] == [[RESTART, STATUS], [STATUS]]


@pytest.mark.usefixtures("_dbos_closed")
def test_もう一度問うても無い行だけを_確かめられなかったとする(tmp_path: Path) -> None:
    issues = _verify_issues()
    outside = Answering(issues, BOTH, [[_row(RESTART)], []])
    got = _results(tmp_path, outside)
    assert (got[RESTART]["result"], got[STATUS]["result"], len(outside.given)) == ("passed", "unverified", 2)
    assert verify_run.NO_ANSWER in issues.bodies[102]


@pytest.mark.usefixtures("_dbos_closed")
def test_もう一度問うた回が時間切れになっても_先に済んだ行の結果は残る(tmp_path: Path) -> None:
    outside = Answering(_verify_issues(), BOTH, [[_row(RESTART)], verify_run.StepFailed(LATE, [])])
    got = _results(tmp_path, outside)
    assert got[RESTART]["result"] == "passed" and got[STATUS]["result"] == "unverified"
    assert got[STATUS]["next_form"] == "split"  # もう一度問うた回は、その行だけのステップだった


@pytest.mark.usefixtures("_dbos_closed")
def test_最後の回答から落ちた行が途中の記録にあれば_その結果を使う(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def call_ai(prompt: str, *_args: Any) -> Any:
        found = re.search(r"`([^`]*rows\.jsonl)`", prompt)
        assert found is not None
        Path(found[1]).write_text(json.dumps(_row(RESTART), ensure_ascii=False), encoding="utf-8")
        return {"rows": [_row(STATUS)]}, Spend(), None

    monkeypatch.setattr(verify_run, "call_ai", call_ai)
    monkeypatch.setattr(verify_run, "verify_folder", lambda main: tmp_path / "verify")
    real = object.__new__(verify_run.RealOutside)
    real.main, real.spent = tmp_path, Spend()
    got = real.step("trial-session", {}, {"do": "見る", "rows": [RESTART, STATUS]})
    assert {a["row"] for a in got} == {RESTART, STATUS}


@pytest.mark.usefixtures("_dbos_closed")
@pytest.mark.parametrize("failed", [Failed("利用上限に達した"), LATE])
def test_前のステップが失敗して回答の無い行は_前の失敗を理由に書く(tmp_path: Path, failed: Failed) -> None:
    issues = _verify_issues()
    outside = Answering(issues, EACH, [verify_run.StepFailed(failed, []), [], []])
    assert _results(tmp_path, outside)[STATUS]["result"] == "unverified"
    assert failed.reason in issues.bodies[102] and "AI の回答にこの行が無い" not in issues.bodies[102]
    assert failed.reason in outside.given[1]["do"]  # 後ろのステップの AI にも伝える


def _split_issues() -> Any:
    issues = _verify_issues()
    issues.bodies[201] = verify_plan.verify_issue_text("trial-session", [{"issue": 101, "text": RESTART, "split": True}])
    return issues


SCENES = [{"kind": "ai", "do": "場面 A", "rows": ["R1"]}, {"kind": "ai", "do": "場面 B", "rows": ["R1"]}]


@pytest.mark.usefixtures("_dbos_closed")
def test_時間切れになるたびに_次の回で流す形が変わり_場面ごとに分けても収まらない行は流さない(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world, entry, forms = Verifying(), _waiting_entry(RESTART), []
    given: list[Any] = []
    world.file_verify = lambda main, environment, rows, busy=(): given.append(rows) or 202  # type: ignore[method-assign]
    plans = [(BOTH, _verify_issues()), ([EACH[0]], _verify_issues()), (SCENES, _split_issues())]
    for turn, (steps, issues) in enumerate(plans):
        outside = Answering(issues, steps, [verify_run.StepFailed(LATE, [])] * 3)
        got = _results(tmp_path / str(turn), outside)[RESTART]
        verify_run.record.stop_dbos()
        forms.append(got["next_form"])
        _end(world, entry, {**got, "issue": 101, "text": RESTART})
        _pass_retry(entry, monkeypatch)
        verify_cycle.observe_verify(world, MAIN, entry)
    assert forms == ["alone", "split", "stopped"]
    assert [[k for k in ("alone", "split") if r.get(k)] for rows in given for r in rows] == [["alone"], ["split"]]


@pytest.mark.usefixtures("_dbos_closed")
@pytest.mark.parametrize(
    ("replies", "result"),
    [
        ([[_row(RESTART)], [_row(RESTART)]], "passed"),
        ([[_row(RESTART)], [_row(RESTART, "failed")]], "failed"),
        ([[_row(RESTART)], verify_run.StepFailed(LATE, [])], "unverified"),
        ([[{**_row(RESTART), "evidence": ""}], [_row(RESTART)]], "unverified"),  # 証拠の無い場面は、ほかの場面の証拠で通らない
    ],
)
def test_場面ごとのステップは_全部の場面が通ったときだけ行を通ったとする(tmp_path: Path, replies: list[Any], result: str) -> None:
    issues = _split_issues()
    outside = Answering(issues, SCENES, replies)
    assert _results(tmp_path, outside)[RESTART]["result"] == result and len(outside.given) == 2
    assert sc.read_conditions(issues.bodies[101])[0]["checked"] is (result == "passed")


@pytest.mark.usefixtures("_dbos_closed")
def test_手順の_AI_が場面ごとに分けなかった行は_流さずに理由を書く(tmp_path: Path) -> None:
    issues = _split_issues()
    outside = Answering(issues, [EACH[0]], [])
    assert _results(tmp_path, outside)[RESTART]["next_form"] == "stopped" and outside.given == []
    assert verify_run.NOT_SPLIT in issues.bodies[101]


def test_後の場面を待つ上限を超えた行は_済んだ場面の結果だけで通ったとしない() -> None:
    wait = {"kind": "wait", "seconds": 10, "cap": 5}
    job = verify_steps.new_job([{"kind": "ai", "rows": [RESTART]}, wait, {"kind": "ai", "rows": [RESTART]}])
    at = datetime.fromisoformat("2026-12-27T00:00:00+00:00")
    for now in (at, at + timedelta(seconds=6)):
        verify_steps.proceed(
            job, [RESTART], lambda i, s: verify_steps.add_parts(job, [_row(RESTART)]), lambda c: False, now, lambda j: None
        )
    assert job["answers"][RESTART]["result"] == "unverified"
