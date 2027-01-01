"""マージ後に残る `check:` の確かめを、環境ごとにまとめて流し、結果を元の Issue に書く（#6386）。"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from ndf import contracts
from ndf.core import issue_body
from ndf.domains.queue import start_waits, verify_plan, verify_results, verify_run, verify_steps
from ndf.domains.run import remeasure
from ndf.domains.run import start_conditions as sc

AT = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)
CONTEXT = {
    "at": "2026-12-18T09:00Z",
    "version": "12.4.11",
    "environment": "trial-session",
    "verify_issue": 201,
    "since": "2026-12-18T00:00Z",
}
ENVIRONMENTS = {
    "trial-session": {"about": "試し用のセッション", "reach": "ndf verify session", "parallel": 1},
    "staging-screen": {"about": "クラウド検証環境の画面", "reach": "playwright", "parallel": 2},
}
RESTART = "check: trial-session: 試し用のセッションを止めて再開し、実行が続くことを見る"
STATUS = "check: trial-session: 再開した後の `ndf run --status` に止まりが出ないことを見る"
SCREEN = "check: staging-screen: 一覧の画面を開き、件数が出ることを見る"
REMEASURE = "check: trial-session: リリースから 14 日後に、着手からマージまでの中央値を測り直し、3600 秒より良くなったことを見る"
LOGIN = "human: 本人のアカウントでログインし直す"


def _answer(row: str, result: str, **given: Any) -> dict[str, Any]:
    """AI の行の回答（決まった形の JSON の 1 行）。"""
    return {"row": row, "result": result, "evidence": "", "shots": [], "reason": "", "watch": [], **given}


def _body(*rows: str) -> str:
    return "直す\n\n## 着手の条件\n\n" + "".join(f"- {r}\n" for r in rows) + "\n## 進行\n\nマージした\n"


class Issues:
    """Issue の管理先の代わり。本文・閉じた Issue・起票を覚える。"""

    def __init__(self, bodies: Mapping[int, str]) -> None:
        self.bodies = dict(bodies)
        self.closed: set[int] = set()
        self.notes: dict[int, str] = {}
        self.filed: list[tuple[str, str]] = []
        self.labels: dict[int, list[str]] = {}

    def link(self, number: int) -> str:
        return f"https://github.com/o/r/issues/{number}"

    def ref(self, number: int) -> str:
        return f"#{number}"

    def body(self, number: int) -> str:
        return self.bodies[number]

    def is_mine(self, _row: Any) -> bool:
        return True

    def file(self, title: str, text: str, after: str, reusable: Callable[[dict[str, Any]], bool] = lambda _found: True) -> str:
        for i, (found, _) in enumerate(self.filed):
            if found == title and reusable({"state": "closed" if 900 + i in self.closed else "open"}):
                return self.link(900 + i)
        self.filed.append((title, text))
        self.bodies[900 + len(self.filed) - 1] = text
        return self.link(900 + len(self.filed) - 1)

    def put_in_body(self, number: int, heading: str, section: str) -> None:
        self.bodies[number] = sc.put_section(self.bodies[number], section, heading)

    def is_closed(self, number: int) -> bool:
        return number in self.closed

    def close(self, number: int, note: str) -> None:
        self.closed.add(number)
        self.notes[number] = note

    def add_label(self, number: int, name: str) -> None:
        self.labels.setdefault(number, []).append(name)

    def changed_rows(self, since: str) -> list[dict[str, Any]]:
        return [
            {"number": 900 + i, "title": t, "state": "closed" if 900 + i in self.closed else "open", "html_url": self.link(900 + i)}
            for i, (t, _) in enumerate(self.filed)
        ]


def _waits(bodies: Mapping[int, str]) -> list[dict[str, Any]]:
    rows = [{"number": n, "updated_at": "t1", "body": b} for n, b in bodies.items()]
    return start_waits.refreshed_waits(rows, [])


def _sorted_all(
    rows: Sequence[Mapping[str, Any]], sort: str = verify_plan.VERIFIABLE, environments: Mapping[str, Any] = ENVIRONMENTS
) -> dict[str, Any]:
    return {verify_plan.line_key(r): verify_plan.settle_sort(r, {"sort": sort, "reason": "環境で見られる"}, environments) for r in rows}


# --- 条件の形と ndf run ---


def test_check_の行は環境の名前と確かめることを持ち_条件の形に数え_チェックが付くまで揃わない() -> None:
    got = sc.read_conditions(_body(RESTART, LOGIN, "check: 環境の名前が無い"))
    assert [(c["kind"], c.get("environment")) for c in got] == [("check", "trial-session"), ("human", None), ("human", None)]
    assert sc.typed(SCREEN) is True
    waits = _waits({101: _body(RESTART), 102: _body(f"[x] {RESTART}")})
    assert [start_waits.unmet_of(w) != [] for w in waits] == [True, False]
    assert start_waits.human_work_of(waits[0]) == []  # 人の作業として知らせない


def test_ndf_run_は環境で確かめられる条件を_check_で書き_同じ趣旨の行を重ねない() -> None:
    section = sc.conditions_section([SCREEN, f"{SCREEN}。", "check:  staging-screen:  一覧の画面を開き 件数が出ることを見る", LOGIN, LOGIN])
    assert [(c["kind"], c["text"]) for c in sc.read_conditions(section)] == [("check", SCREEN), ("human", LOGIN)]
    text = (contracts.contracts_dir() / "workflow/run/build.md").read_text(encoding="utf-8")
    assert "`check: <環境の名前>: 確かめること`" in text and "{environments}" in text
    assert "AI が環境で確かめられることは human でなく check で書く" in text


# --- 集めて環境ごとにまとめ、流す ---


def test_複数の_Issue_の条件を環境ごとの確かめにまとめ_揃っていない_Issue_の行は集めない() -> None:
    bodies = {
        101: _body(RESTART),
        102: _body(STATUS, LOGIN),
        103: _body(SCREEN, "check: pc-2: 0.4.3 に更新した PC で起動できることを見る"),
        104: _body("after: o/r#1", "check: trial-session: まだ集めない"),
    }
    rows = verify_plan.checkable_rows(_waits(bodies))
    assert [r["issue"] for r in rows] == [101, 102, 103, 103]
    sorted_ = _sorted_all(rows)
    groups = verify_plan.by_environment(rows, sorted_)
    assert {env: [r["issue"] for r in found] for env, found in groups.items()} == {"trial-session": [101, 102], "staging-screen": [103]}
    assert sorted_[verify_plan.line_key(rows[3])]["sort"] == verify_plan.LACKING  # 設定に無い環境は手段が足りない
    assert verify_plan.unsorted_rows(rows, sorted_, ENVIRONMENTS) == []  # 仕分けを使い回し、次の周は AI を呼ばない


def test_手段が足りない仕分けは_その環境の設定が足されるか変わったときだけ仕分け直す() -> None:
    rows = verify_plan.checkable_rows(_waits({103: _body(SCREEN, "check: pc-2: 0.4.3 に更新した PC で起動できることを見る")}))
    sorted_ = _sorted_all(rows)
    assert [sorted_[verify_plan.line_key(r)]["sort"] for r in rows] == [verify_plan.VERIFIABLE, verify_plan.LACKING]
    other = {**ENVIRONMENTS, "staging-screen": {**ENVIRONMENTS["staging-screen"], "parallel": 3}}
    assert verify_plan.unsorted_rows(rows, sorted_, other) == []  # 別の環境の設定が変わっても、確かめられる行も手段が足りない行も使い回す
    added = {**ENVIRONMENTS, "pc-2": {"about": "検証用の PC", "reach": "ssh pc-2", "parallel": 1}}
    assert verify_plan.unsorted_rows(rows, sorted_, added) == [rows[1]]  # 無かった環境ができたら仕分け直す
    again = {**sorted_, **_sorted_all([rows[1]], verify_plan.LACKING, added)}  # 手段はあるが AI が足りないと仕分けた
    assert verify_plan.unsorted_rows(rows, again, added) == []
    changed = {**added, "pc-2": {**added["pc-2"], "reach": "ssh pc-2 で ndf verify session"}}
    assert verify_plan.unsorted_rows(rows, again, changed) == [rows[1]]  # 手段の値が変わったら仕分け直す


def test_違う環境は並列に流し_同じ環境は_parallel_を超えずに順番に流す() -> None:
    pending = [
        {"issue": 201, "environment": "trial-session"},
        {"issue": 202, "environment": "trial-session"},
        {"issue": 203, "environment": "staging-screen"},
    ]
    first = verify_plan.pick_verify_runs(pending, [], ENVIRONMENTS, free=3)
    assert [p["issue"] for p in first] == [201, 203]  # 202 は同じ環境の 201 が終わるまで待つ
    after = verify_plan.pick_verify_runs([pending[1]], [first[1]], ENVIRONMENTS, free=1)
    assert [p["issue"] for p in after] == [202]
    two = [{"issue": 204, "environment": "staging-screen"}, {"issue": 205, "environment": "staging-screen"}]
    assert len(verify_plan.pick_verify_runs(two, [], ENVIRONMENTS, free=3)) == 2  # parallel が 2 の環境


# --- 結果を元の Issue に書く ---


def test_証拠のある通ったは_check_の行にチェックを付け_全部済めば元の_Issue_を閉じる() -> None:
    issues = Issues({101: _body(RESTART)})
    rows = [{"issue": 101, "text": RESTART}]
    got = verify_results.write_answers(issues, rows, [_answer(RESTART, "passed", evidence="exit=0 run continued")], CONTEXT, lambda p: True)
    assert got[0]["checked"] is True and got[0]["closed"] is True
    assert sc.all_checked(issues.bodies[101]) and "exit=0 run continued" in issues.bodies[101]
    assert sc.section_text(issues.bodies[101], "## 進行") == "マージした"  # 人の作業が済んだこととして読まれる `## 進行` は書かない
    verify_results.write_answers(issues, rows, [_answer(RESTART, "passed", evidence="exit=0 run continued")], CONTEXT, lambda p: True)
    assert sc.section_text(issues.bodies[101], verify_results.RESULTS).count("\n") == 0  # 2 回書いても 1 回と同じ


@pytest.mark.parametrize("answer", [{"evidence": ""}, {"evidence": "画面を見た", "shots": ["/tmp/無い.png"]}, {"evidence": "  "}])
def test_証拠の無い通ったは確かめられなかったとして書き_チェックを付けない(answer: dict[str, Any]) -> None:
    issues = Issues({101: _body(RESTART)})
    got = verify_results.write_answers(
        issues, [{"issue": 101, "text": RESTART}], [_answer(RESTART, "passed", **answer)], CONTEXT, lambda p: False
    )
    assert (got[0]["result"], got[0]["checked"], got[0]["closed"]) == ("unverified", False, False)
    assert not sc.read_conditions(issues.bodies[101])[0]["checked"]


def test_AI_が人にしかできない行を通ったと返しても_本文の行は変わらない() -> None:
    body = _body(STATUS, LOGIN)
    issues = Issues({102: body})
    rows = [{"issue": 102, "text": STATUS}]
    answers = [_answer(LOGIN, "passed", evidence="ログインした"), _answer(STATUS, "passed", evidence="止まりなし")]
    verify_results.write_answers(issues, rows, answers, CONTEXT, lambda p: True)
    checked = {c["text"]: c["checked"] for c in sc.read_conditions(issues.bodies[102])}
    assert checked[LOGIN] is False and 102 not in issues.closed
    verify_results.apply_result(
        issues, {"issue": 102, "text": LOGIN}, _answer(LOGIN, "passed", evidence="x"), CONTEXT
    )  # 行として渡されても
    assert {c["text"]: c["checked"] for c in sc.read_conditions(issues.bodies[102])}[LOGIN] is False


def test_通らなかった条件は不具合の_Issue_を起票し_元の_Issue_からたどれる() -> None:
    issues = Issues({103: _body(SCREEN)})
    rows = [{"issue": 103, "text": SCREEN}]
    answer = [_answer(SCREEN, "failed", evidence="件数の欄が空", reason="件数が出ない")]
    got = verify_results.write_answers(issues, rows, answer, CONTEXT, lambda p: True)
    verify_results.write_answers(issues, rows, answer, CONTEXT, lambda p: True)  # 次の周で同じ結果でも 2 件にしない
    assert len(issues.filed) == 1 and issues.link(103) in issues.filed[0][1]
    assert got[0]["filed"] in sc.section_text(issues.bodies[103], verify_results.RESULTS)
    assert not sc.read_conditions(issues.bodies[103])[0]["checked"] and 103 not in issues.closed


def test_通らなかった条件の不具合が閉じていれば_また通らなかったときは新しい不具合を起票する() -> None:
    issues = Issues({103: _body(SCREEN)})
    rows = [{"issue": 103, "text": SCREEN}]
    answer = [_answer(SCREEN, "failed", evidence="件数の欄が空", reason="件数が出ない")]
    first = verify_results.write_answers(issues, rows, answer, CONTEXT, lambda p: True)[0]["filed"]
    issues.closed.add(int(first.rsplit("/", 1)[1]))  # 不具合を直して閉じた
    again = verify_results.write_answers(issues, rows, answer, CONTEXT, lambda p: True)[0]["filed"]
    assert again != first and len(issues.filed) == 2


def test_測り直しで数値が良くならなければ_戻すか次の候補の材料にするかの_Issue_を起票し_元の_Issue_は測り直し続けずに閉じる() -> None:
    row = remeasure.dated(REMEASURE, date(2026, 12, 4))
    issues = Issues({103: _body(row)})
    answer = [
        _answer(
            row,
            "failed",
            evidence="lead_seconds_median = 3700",
            reason="3600 秒から良くなっていない",
        )
    ]
    for _ in range(2):  # 同じ結果をもう一度書いても 1 件のまま
        got = verify_results.write_answers(issues, [{"issue": 103, "text": row}], answer, CONTEXT, lambda p: True)
    assert len(issues.filed) == 1 and got[0]["filed"] == issues.link(900)
    title, text = issues.filed[0]
    assert len(title) <= 256 and issues.link(103) in text and "3700" in text
    choice = sc.read_conditions(text)
    assert [c["kind"] for c in choice] == [sc.DECIDE] and "戻す" in choice[0]["text"] and "次の候補の材料" in choice[0]["text"]
    assert issues.labels[900][0] == sc.LABEL  # 決めるまで流さない
    assert sc.read_conditions(issues.bodies[103]) == [] and 103 in issues.closed


def test_測り直しで良くなれば_チェックを付けて閉じ_Issue_を起票しない() -> None:
    row = remeasure.dated(REMEASURE, date(2026, 12, 4))
    issues = Issues({103: _body(row)})
    answer = [_answer(row, "passed", evidence="lead_seconds_median = 1800")]
    verify_results.write_answers(issues, [{"issue": 103, "text": row}], answer, CONTEXT, lambda p: True)
    assert issues.filed == [] and 103 in issues.closed


EFFECT_ROW = remeasure.dated(str(remeasure.expected_text("trial-session", "一覧を開いて数える", ("40 回", "0 回"), 14)), date(2026, 12, 4))


def _effect(issues: Issues, text: str, answer: dict[str, Any], verify_issue: int = 201) -> tuple[dict[str, Any], list[tuple[Any, ...]]]:
    """提案の効き目の行 `text` の回答を書いた結果と、提案の台帳へ書いたもの（Issue・状態・理由・値）。"""
    noted: list[tuple[Any, ...]] = []
    context = {**CONTEXT, "verify_issue": verify_issue, "note_effect": lambda *given: noted.append(given)}
    (got,) = verify_results.write_answers(issues, [{"issue": 103, "text": text}], [answer], context, lambda p: True)
    return got, noted


@pytest.mark.parametrize(
    ("result", "state", "word"),
    [("passed", "effective", "変化が出た"), ("failed", "ineffective", "出なかった"), ("difficult", "unmeasured", "測れなかった")],
)
def test_環境で確かめた提案の効き目は_提案の台帳に残して知らせ_起票せずに元の_Issue_を閉じる(result: str, state: str, word: str) -> None:
    issues = Issues({103: _body(EFFECT_ROW)})
    got, noted = _effect(issues, EFFECT_ROW, _answer(EFFECT_ROW, result, evidence="秘密の画面", reason="秘密の画面"))
    assert [(issue, kept) for issue, kept, *_rest in noted] == [(103, state)] and word in got["effect"]
    assert "秘密の画面" not in str(noted) and "秘密の画面" in issues.bodies[103]  # 見たものは、だれでも読める提案の台帳に書かない
    assert (issues.filed, 103 in issues.closed) == ([], True)


def test_提案の効き目を_2_回続けて確かめられなければ_測れなかったと書いて行を外す() -> None:
    issues = Issues({103: _body(EFFECT_ROW)})
    answer = _answer(EFFECT_ROW, "unverified", reason="画面が開かない")
    for _ in range(2):  # 同じ確かめの Issue の書き直しは、続けた 2 回目と数えない
        got, noted = _effect(issues, EFFECT_ROW, answer)
        assert (got["result"], noted, 103 in issues.closed) == ("unverified", [], False)
    got, noted = _effect(issues, EFFECT_ROW, answer, verify_issue=202)
    assert (got["result"], noted[0][:2]) == ("unmeasured", (103, "unmeasured"))
    assert sc.read_conditions(issues.bodies[103]) == [] and "測れなかった: " in issues.bodies[103] and 103 in issues.closed


def test_確認の_Issue_へ移った行の効き目は_元の_Issue_の提案に残す() -> None:
    moved = f"{EFFECT_ROW}（#77・PR #78）"
    _got, noted = _effect(Issues({103: _body(moved)}), moved, _answer(moved, "failed", reason="減っていない"))
    assert noted[0][:2] == (77, "ineffective")


@pytest.mark.parametrize("sort", [verify_plan.PEOPLE, verify_plan.DUPLICATE])
def test_提案の効き目の行を_AI_が確かめられないと仕分けたら_測れなかったと残す(sort: str) -> None:
    issues, noted = Issues({103: _body(EFFECT_ROW)}), []
    row = {"issue": 103, "text": EFFECT_ROW, "environment": "trial-session", "what": "数える"}
    context = {**CONTEXT, "note_effect": lambda *given: noted.append(given[:2])}
    got = verify_results.apply_sort(issues, row, {"sort": sort, "reason": "人が見る", "watch": [], "watch_failed": []}, context)
    assert (noted, got["sort"], got["closed"]) == ([(103, "unmeasured")], sort, True)


@pytest.mark.parametrize("sort", [verify_plan.WORK, verify_plan.DIFFICULT])
def test_測り直しの行は_AI_が作業か検証困難と仕分けても外さない(sort: str) -> None:
    row = {"issue": 103, "text": REMEASURE, "environment": "trial-session"}
    assert verify_plan.settle_sort(row, {"sort": sort, "reason": "14 日待つ"}, ENVIRONMENTS)["sort"] == verify_plan.VERIFIABLE


def test_検証困難は行を外して元の_Issue_を閉じ_起きたことを検知する_Issue_を切り出す() -> None:
    long = "check: trial-session: 24 時間触らずに置いた後、再ログインを求めることを見る"
    issues = Issues({104: _body(long)})
    answer = _answer(
        long,
        "difficult",
        reason="24 時間の放置に試し用のセッションを丸 1 日占める",
        watch=["count: `is:issue label:relogin` >= 1", "人が見る"],
    )
    got = verify_results.write_answers(issues, [{"issue": 104, "text": long}], [answer], CONTEXT, lambda p: True)
    assert got[0]["closed"] is True and sc.read_conditions(issues.bodies[104]) == []
    assert "丸 1 日占める" in sc.section_text(issues.bodies[104], verify_results.RESULTS)
    ((title, text),) = issues.filed
    assert [c["kind"] for c in sc.read_conditions(text)] == ["count"] and issues.labels == {900: [verify_results.WATCH_LABEL]}
    row = {"issue": 104, "text": long, "environment": "trial-session"}
    assert (
        verify_plan.settle_sort(row, {"sort": "difficult", "reason": " "}, ENVIRONMENTS)["sort"] == verify_plan.VERIFIABLE
    )  # 理由が空なら戻す


# --- ステップと続き ---


class Ai:
    """AI のステップの代わり。呼ばれたステップの番号を覚え、`stop_at` で止まる（落ちた実行の代わり）。"""

    def __init__(self, stop_at: int | None = None) -> None:
        self.called: list[int] = []
        self.stop_at = stop_at

    def __call__(self, index: int, step: Mapping[str, Any]) -> list[dict[str, Any]]:
        if index == self.stop_at:
            raise RuntimeError("止まった")
        self.called.append(index)
        return [_answer(step["rows"][0], "passed", evidence=f"step {index}")]


def test_途中で止まった確かめの続きは_済んだステップを行わず次のステップから進む() -> None:
    saved: list[dict[str, Any]] = []
    job = verify_steps.new_job([{"kind": "ai", "rows": [RESTART]}, {"kind": "ai", "rows": [STATUS]}])
    first = Ai(stop_at=1)
    with pytest.raises(RuntimeError):
        verify_steps.proceed(job, [RESTART, STATUS], first, lambda c: True, AT, lambda j: saved.append(dict(j)))
    resumed = saved[-1]
    again = Ai()
    assert verify_steps.proceed(resumed, [RESTART, STATUS], again, lambda c: True, AT, lambda j: None) == verify_steps.FINISHED
    assert (first.called, again.called) == ([0], [1]) and set(resumed["answers"]) == {RESTART, STATUS}
    verify_steps.proceed(resumed, [RESTART, STATUS], again, lambda c: True, AT, lambda j: None)  # もう一度実行しても確かめ直さない
    assert again.called == [1]


def test_待つステップの間はスロットを返し_待ち終わると続きから_AI_を呼ぶ() -> None:
    job = verify_steps.new_job([{"kind": "wait", "seconds": 3600, "cap": 7200}, {"kind": "ai", "rows": [RESTART]}])
    ai = Ai()
    assert verify_steps.proceed(job, [RESTART], ai, lambda c: False, AT, lambda j: None) == verify_steps.WAITING
    assert ai.called == []
    assert verify_steps.proceed(job, [RESTART], ai, lambda c: False, AT + timedelta(minutes=30), lambda j: None) == verify_steps.WAITING
    assert verify_steps.proceed(job, [RESTART], ai, lambda c: False, AT + timedelta(hours=1), lambda j: None) == verify_steps.FINISHED
    assert ai.called == [1]  # 待ち始めた時刻を数え直さない


def test_上限を超えて待つと後の行を確かめられなかったとして手順を終える() -> None:
    job = verify_steps.new_job([{"kind": "wait", "until": "test -f /tmp/ready", "cap": 600}, {"kind": "ai", "rows": [RESTART]}])
    ai = Ai()
    verify_steps.proceed(job, [RESTART], ai, lambda c: False, AT, lambda j: None)
    assert verify_steps.proceed(job, [RESTART], ai, lambda c: False, AT + timedelta(seconds=601), lambda j: None) == verify_steps.FINISHED
    assert ai.called == [] and job["answers"][RESTART]["result"] == verify_results.UNVERIFIED


@pytest.mark.parametrize("written", [[], [{"result": "passed", "issue": 101, "text": RESTART}]], ids=["行が無い", "通った"])
def test_確かめの_Issue_を閉じるときに進行へ書く結果は_人の作業の結果と読まれない(
    monkeypatch: pytest.MonkeyPatch, written: list[dict[str, Any]]
) -> None:
    issues = Issues({900: "確かめる\n"})
    monkeypatch.setitem(verify_run._ctx, "outside", SimpleNamespace(issues=issues))
    verify_run.verify_close(900, written)
    progress = sc.section_text(issues.bodies[900], "## 進行")
    assert 900 in issues.closed and progress and issue_body.human_progress(progress) == []


# NOTE: 現状固定（#7376）。場面ごとの回答をまとめた行の回答は、元の Issue の行へそのまま書かれる
def test_場面ごとの回答は_重い結果を採り_根拠と見たものを順に並べて_1_つにまとまる() -> None:
    def scene(result: str, **more: Any) -> dict[str, Any]:
        return {"row": STATUS, "result": result, "evidence": "", "shots": [], "reason": "", "watch": [], **more}

    seen = scene("passed", evidence="見た", shots=["1.png"], watch=["w1"])
    late = scene("unverified", reason="時間切れ", shots=["2.png"], watch=["w2"], watch_failed=["w2"], step_timeout=True, next_form="split")
    broken = scene("failed", evidence="落ちた", reason="出ない", watch_failed=["w3"])

    def merged(*scenes: dict[str, Any]) -> dict[str, Any]:
        return verify_steps.add_parts({}, scenes)[-1]

    assert merged(late) == late
    assert merged(seen, seen) == {**seen, "evidence": "見た / 見た", "shots": ["1.png"] * 2, "watch": ["w1"] * 2, "watch_failed": []}
    both = {"row": STATUS, "shots": ["1.png", "2.png"], "watch": ["w1", "w2"]}
    reason = "場面 1: 通った（見た） / 場面 2: 確かめられなかった（時間切れ）"
    marks = {"step_timeout": True, "next_form": "split"}
    assert merged(seen, late) == {**both, "result": "unverified", "evidence": "見た", "reason": reason, "watch_failed": ["w2"], **marks}
    assert merged(seen, late, broken) == {
        **both,
        "result": "failed",
        "evidence": "見た / 落ちた",
        "reason": f"{reason} / 場面 3: 通らなかった（出ない）",
        "watch_failed": ["w2", "w3"],
    }
