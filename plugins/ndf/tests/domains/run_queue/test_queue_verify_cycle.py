"""`ndf supervisor` の確かめのサイクルと `ndf verify`（#6386）: `check:` の行を集めて仕分け、環境ごとに確かめの Issue を起票し、
確かめの Issue を待機中のキューに入れてキューの順に `ndf verify` を流し（#6624）、手順のステップごとに結果を元の Issue へ書いて続きから進む。
外の口（`World` と `ndf verify` の Outside）と AI は偽物に差し替える。"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.contracts import limits
from ndf.domains.queue import (
    events,
    pairs,
    plan,
    scope,
    shape,
    starts,
    status,
    verify_cycle,
    verify_plan,
    verify_results,
    verify_run,
    verify_steps,
)
from ndf.domains.run import record, release_checks, remeasure
from ndf.domains.run.ai import Failed
from ndf.domains.run import start_conditions as sc
from ndf.domains.run.spend import Spend

from .test_queue_plan import MAIN, Fake, _close, _quick_rest, _turn_with_wish, answer  # noqa: F401 自動で使う fixture も持ち込む
from .test_queue_verify import CONTEXT, ENVIRONMENTS, LOGIN, RESTART, SCREEN, STATUS, Issues, _body

AT = datetime(2026, 12, 18, 9, 0, tzinfo=timezone.utc)


class Verifying(Fake):
    """確かめを流すかと環境を持ち、仕分け・起票・`ndf verify` の起動を記録する外の口。`active` は流れている `ndf verify` の Issue。"""

    def __init__(self, enabled: bool = True, concurrency: int = 2) -> None:
        super().__init__([answer() for _ in range(6)], concurrency)
        self.enabled, self.active, self.sorted_calls, self.filed = enabled, set(), 0, 200
        self.sort = verify_plan.VERIFIABLE
        self.results: dict[int, Optional[dict[str, Any]]] = {}
        self.built: set[int] = set()  # マージ済みの PR がある Issue
        self.verify_settings = lambda main: (self.enabled, ENVIRONMENTS)

    def sort_rows(self, main: str, rows: Sequence[Mapping[str, Any]], environments: Any) -> dict[str, dict[str, Any]]:
        self.sorted_calls += 1
        return {verify_plan.line_key(r): {"sort": self.sort, "reason": "環境で見られる"} for r in rows}

    def apply_sort(self, main: str, row: Mapping[str, Any], sorted_: Mapping[str, Any]) -> dict[str, Any]:
        self.calls.append(("apply_sort", row["issue"], sorted_["sort"]))
        return {"sort": sorted_["sort"], "closed": False, "filed": None}

    def file_verify(self, main: str, environment: str, rows: Sequence[Mapping[str, Any]], busy: Any = ()) -> int:
        self.filed += 1
        self.calls.append(("file_verify", environment, tuple(r["issue"] for r in rows), self.filed))
        return self.filed

    def extend_verify(self, main: str, number: int, environment: str, rows: Sequence[Mapping[str, Any]]) -> None:
        self.calls.append(("extend_verify", number, tuple(r["issue"] for r in rows)))

    def verify(self, main: str, number: int) -> None:
        self.calls.append(("verify", number))
        self.active.add(number)

    def verifying(self, main: str, number: int) -> bool:
        return number in self.active

    def verify_result(self, main: str, number: int) -> Optional[dict[str, Any]]:
        return self.results.get(number)

    def arrivals(self, main: str, rows: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, str]]:
        return {}  # どの変更も届いている（#7245）

    def built_issues(self, main: str, numbers: Sequence[int], fresh: Sequence[int] = ()) -> set[int]:
        return self.built & set(numbers)

    def usage_records(self, main: str, positions: Any) -> tuple[list[Any], dict[str, int]]:
        return [], {}  # 利用の記録（#6675）は増えていない

    def watch_counts(self, main: str, queries: Sequence[str]) -> dict[str, int]:
        return {}

    def settle_watch(self, main: str, number: int, verdict: str) -> Optional[str]:
        self.calls.append(("settle_watch", number, verdict))
        return None

    def prune_lacking(self, main: str) -> None:
        self.calls.append(("prune_lacking",))

    def of(self, kind: str) -> list[tuple[Any, ...]]:
        return [c for c in self.calls if c[0] == kind]


def _waiting(world: Fake, bodies: Mapping[int, str]) -> None:
    world.waiting = {n: {"updated_at": "t1", "body": b} for n, b in bodies.items()}


# --- ndf supervisor が手の空いたときに自動で流す ---


def test_ndf_supervisor_は_check_の行を環境ごとの確かめの_Issue_にまとめ_空いたスロットで自動で_ndf_verify_を流す(tmp_path: Path) -> None:
    world = Verifying()
    _waiting(world, {101: _body(RESTART), 102: _body(STATUS, LOGIN), 103: _body(SCREEN)})
    state = plan.turn(tmp_path, world, [MAIN])
    filed = {c[1]: c[2] for c in world.of("file_verify")}
    assert filed == {"trial-session": (101, 102), "staging-screen": (103,)}  # 複数の Issue の行を環境ごとに 1 件へまとめる
    # 確かめの Issue はキューに入り、空いた 2 つのスロットで違う環境の確かめを同時に流す。流したものはキューから外れる（#6624）
    assert world.of("verify") == [("verify", 201), ("verify", 202)]
    assert state["repos"][MAIN]["queue"] == []
    assert shape.slots_used(state) == 2  # AI のステップの ndf verify も上限に数える
    _turn_with_wish(tmp_path, world, "続ける")
    assert world.sorted_calls == 1 and len(world.of("file_verify")) == 2  # 仕分けは使い回し、同じ行を 2 度起票しない
    world.active.discard(201)
    tried = [{"issue": n, "text": t, "result": "unverified"} for n, t in ((101, RESTART), (102, STATUS))]
    world.results[201] = {"state": verify_steps.FINISHED, "results": tried, "retry_at": None}
    state = _turn_with_wish(tmp_path, world, "続ける")  # 流せる確かめの Issue が無いので休む周を、要望で動かす
    assert world.of("verify") == [("verify", 201), ("verify", 202)]  # 終わった確かめの Issue は流し直さない
    assert [r["issue"] for r in verify_cycle.verify_of(state["repos"][MAIN])["runs"]] == [202]


def test_日が来ていない行は仕分けも利用の記録との突き合わせもせずに待たせる(
    tmp_path: Path,
) -> None:
    world = Verifying()
    world.usage_records = lambda main, positions: pytest.fail("日が来ていない行のために記録を読んだ")
    _waiting(world, {101: _body("check: trial-session: 9999-01-01 以降に、費用を測る")})
    plan.turn(tmp_path, world, [MAIN])
    assert world.sorted_calls == 0 and world.of("file_verify") == []


RECORDS = remeasure.dated(str(remeasure.expected_text(remeasure.RECORDS, "費用（usd_median）", ("10", "5"), 14)), date(2026, 12, 4))


def _measuring(text: str) -> Verifying:
    """環境を 1 つも設定していないリポジトリの、効き目を測る行 `text` が 1 つある外の口。"""
    world = Verifying()
    world.verify_settings = lambda main: (True, {})
    world.sort_rows = lambda *_a: pytest.fail("AI で仕分けた")
    world.usage_records = lambda *_a: pytest.fail("AI に渡す利用の記録を読んだ")
    world.measure_effect = lambda main, row: (
        world.calls.append(("measure_effect", row["issue"]))
        or {"result": "passed", "checked": True, "closed": True, "effect": "変化が出た"}
    )
    _waiting(world, {101: _body(text)})
    return world


def test_ndf_records_の行は_環境の設定が無くても_AI_を呼ばずに測り_効き目を_1_行で知らせる(tmp_path: Path) -> None:
    world = _measuring(RECORDS)
    state = plan.turn(tmp_path, world, [MAIN])
    assert (world.of("measure_effect"), world.of("file_verify"), world.of("apply_sort")) == ([("measure_effect", 101)], [], [])
    told = [(e["name"], e["reason"]) for e in events.events_of(state) if e["kind"] == events.EFFECT_MEASURED]
    assert told == [("#101", "変化が出た")]


@pytest.mark.parametrize("waiting", ["日が来ていない", "リリースされていない"])
def test_ndf_records_の行は_リリースから_14_日たつまで測らない(tmp_path: Path, waiting: str, monkeypatch: pytest.MonkeyPatch) -> None:
    world = _measuring(RECORDS)
    if waiting == "日が来ていない":
        monkeypatch.setattr(verify_cycle, "_cycle_time", lambda: datetime(2026, 12, 17, 9, 0, tzinfo=timezone.utc))
    else:
        world.arrivals = lambda main, rows: {verify_plan.line_key(r): {"waiting_for": "release", "note": "まだ"} for r in rows}
    plan.turn(tmp_path, world, [MAIN])
    assert world.of("measure_effect") == []


def test_ndf_records_の行を測れずに落ちたら_AI_へ回さず次の周で測り直す(tmp_path: Path) -> None:
    world = _measuring(RECORDS)
    measure = world.measure_effect
    world.measure_effect = lambda *_a: (_ for _ in ()).throw(OSError("つながらない"))
    plan.turn(tmp_path, world, [MAIN])
    world.measure_effect = measure
    _turn_with_wish(tmp_path, world, "続ける")
    assert ("measure_effect", 101) in world.calls


def test_verify_enabled_が偽なら確かめを流さず_人の作業待ちに残す(tmp_path: Path) -> None:
    world = Verifying(enabled=False)
    _waiting(world, {101: _body(RESTART)})
    plan.turn(tmp_path, world, [MAIN])
    assert world.sorted_calls == 0 and world.of("file_verify") == [] and world.of("verify") == []


def test_手段が足りない行は_環境の設定が足された次の周で仕分け直して確かめの_Issue_に入り_変わらなければ_AI_を呼び直さない(
    tmp_path: Path,
) -> None:
    world = Verifying()
    world.verify_settings = lambda main: (True, {})  # 環境 trial-session がまだ設定に無い
    _waiting(world, {101: _body(RESTART)})
    plan.turn(tmp_path, world, [MAIN])
    assert world.sorted_calls == 1 and world.of("apply_sort") == [("apply_sort", 101, verify_plan.LACKING)]
    _turn_with_wish(tmp_path, world, "続ける")
    assert world.sorted_calls == 1 and world.of("file_verify") == []  # 環境の設定が変わらなければ仕分けを使い回す
    world.verify_settings = lambda main: (True, ENVIRONMENTS)  # 手段を足す PR がマージされた
    plan.turn(tmp_path, world)  # 手段を足した後の最初の周
    assert world.sorted_calls == 2 and [c[1:3] for c in world.of("file_verify")] == [("trial-session", (101,))]
    _turn_with_wish(tmp_path, world, "続ける")
    assert world.sorted_calls == 2 and len(world.of("file_verify")) == 1  # 確かめられると仕分けた後は使い回す


def _entry(runs: list[dict[str, Any]], queue: Sequence[int] = (), envs: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
    entry = shape.new_entry()
    entry["queue"], entry[scope.AUTHORS] = list(queue), scope.ALL
    entry[shape.VERIFY] = {**verify_cycle.new_verify(), "enabled": True, "envs": ENVIRONMENTS if envs is None else envs, "runs": runs}
    return entry


def _run(number: int, environment: str, state: str = verify_cycle.QUEUED, retry_at: Optional[str] = None) -> dict[str, Any]:
    return {"issue": number, "environment": environment, "rows": [], "state": state, "retry_at": retry_at, "tries": 0}


def _starts(entry: dict[str, Any], concurrency: int) -> list[tuple[int, str]]:
    world = Fake([], concurrency)
    state = {**shape.initial(), "repos": {MAIN: entry}}
    return [(n, k) for _main, n, k in starts.plan_starts(state, world, False)]


def test_確かめの_Issue_は待機中のキューの順に流れ_通常の_Issue_と並べ替えられる() -> None:
    runs = [_run(201, "trial-session"), _run(202, "staging-screen")]
    assert _starts(_entry(runs, queue=[5, 201, 6, 202]), concurrency=3) == [(5, shape.START), (201, verify_cycle.KIND), (6, shape.START)]
    assert _starts(_entry(runs, queue=[202, 5, 201, 6]), concurrency=2) == [(202, verify_cycle.KIND), (5, shape.START)]
    assert _starts(_entry([], queue=[5, 6, 7]), concurrency=3) == [(5, shape.START), (6, shape.START), (7, shape.START)]


def test_確かめのためのスロットの下限は無く_キューの先頭の通常の_Issue_が先に取る() -> None:
    runs = [_run(201, "trial-session"), _run(202, "staging-screen")]
    assert _starts(_entry(runs, queue=[5, 6, 201, 202]), concurrency=2) == [(5, shape.START), (6, shape.START)]


# 3 つ目の環境を足した設定（#6532）
THREE_ENVS = {**ENVIRONMENTS, "ci": {"about": "CI", "reach": "github-actions", "parallel": 1}}


def test_通常の_Issue_が無ければ空いたスロットで違う環境の確かめが同時に始まる() -> None:
    entry = _entry([_run(201, "trial-session"), _run(202, "staging-screen"), _run(203, "ci")], queue=[201, 202, 203], envs=THREE_ENVS)
    got = _starts(entry, concurrency=3)
    assert sorted(n for n, k in got if k == verify_cycle.KIND) == [201, 202, 203]


def test_同じ環境の確かめは_parallel_を超えて同時に流れず_後ろの_Issue_が先に流れる() -> None:
    runs = [
        _run(200, "trial-session", shape.RUNNING),
        _run(201, "trial-session"),
        _run(202, "staging-screen"),
        _run(203, "staging-screen"),
        _run(204, "staging-screen"),
    ]
    got = _starts(_entry(runs, queue=[201, 202, 203, 204, 5]), concurrency=6)  # 流している 1 本を除いて 5 つ空く
    assert got == [(202, verify_cycle.KIND), (203, verify_cycle.KIND), (5, shape.START)]  # trial-session は 1、staging-screen は 2 まで


def test_verify_enabled_が偽なら確かめの_Issue_をキューから外して流さない() -> None:
    entry = _entry([_run(201, "trial-session")], queue=[201, 5])
    world = Verifying(enabled=False)
    verify_cycle.observe_verify(world, MAIN, entry)
    assert entry["queue"] == [5] and _starts(entry, concurrency=3) == [(5, shape.START)]
    world.enabled = True  # 流す設定に戻すと、キューへ入り直す
    verify_cycle.observe_verify(world, MAIN, entry)
    assert entry["queue"] == [5, 201]


def test_待つステップの_ndf_verify_は上限に数えず_待ち終わると新しい確かめの_Issue_より先に続きを流す() -> None:
    later = (AT + timedelta(hours=1)).isoformat()
    runs = [
        _run(202, "staging-screen"),
        _run(201, "trial-session", shape.WAITING, AT.isoformat()),
        _run(204, "trial-session", shape.WAITING, later),
    ]
    entry = _entry(runs, queue=[202])
    assert shape.slots_used({"repos": {MAIN: entry}}) == 0
    assert verify_cycle.resumes(entry, free=3, now=AT) == [201]  # 続きを先に。まだ待つ #204 は流さない
    assert verify_cycle.resumes(entry, free=3, now=AT - timedelta(minutes=1)) == []


def test_確かめの_Issue_と切り出した_Issue_は_ndf_run_で流さない() -> None:
    entry = _entry([_run(201, "trial-session", shape.RUNNING)], queue=[201, 900, 5])
    entry[shape.VERIFY]["watch"] = [900]
    assert _starts(entry, concurrency=3) == [(5, shape.START)]


def test_確かめられなかった行は_verify_retry_の秒が過ぎるまで集め直さない() -> None:
    world = Verifying()
    entry = shape.new_entry()
    entry[shape.WAITS] = [{"issue": 101, "updated_at": "t", "progress": None, "awaiting": sc.read_conditions(_body(RESTART))}]
    for c in entry[shape.WAITS][0]["awaiting"]:
        c["met"] = False
    entry[shape.VERIFY] = {**verify_cycle.new_verify(), "runs": [_run(201, "trial-session", shape.RUNNING)]}
    world.results[201] = {
        "state": verify_steps.FINISHED,
        "retry_at": None,
        "results": [{"issue": 101, "text": RESTART, "result": "unverified"}],
    }
    verify_cycle.observe_verify(world, MAIN, entry)
    assert world.of("file_verify") == [] and verify_cycle.verify_of(entry)["runs"] == []


def test_計画に残る閉じた確かめの_Issue_はキューと待機中から外れ_その行は新しい確かめの_Issue_で確かめる() -> None:
    world = Verifying()
    entry = _entry([_run(1230, "trial-session"), _run(1231, "staging-screen")], queue=[1230, 1231, 5])
    entry[shape.WAITS] = [{"issue": 101, "updated_at": "t", "progress": None, "awaiting": sc.read_conditions(_body(RESTART))}]
    for c in entry[shape.WAITS][0]["awaiting"]:
        c["met"] = False
    entry[shape.VERIFY]["runs"][0]["rows"] = verify_plan.checkable_rows(entry[shape.WAITS])  # 前の計画が閉じた Issue に入れた行
    world.closed = {1230}
    verify_cycle.observe_verify(world, MAIN, entry)
    runs = verify_cycle.verify_of(entry)["runs"]
    assert [c[1:3] for c in world.of("file_verify")] == [("trial-session", (101,))] and world.of("extend_verify") == []
    assert [(r["issue"], r["state"]) for r in runs] == [(1231, verify_cycle.QUEUED), (201, verify_cycle.QUEUED)]  # 開いた #1231 は残る
    queued = [i["name"] for i in status._repo_items(MAIN, entry, []) if i["result"] == "queued"]
    assert entry["queue"] == [1231, 5, 201] and "#1230" not in queued and "#201" in queued


# --- check: だけが残っていた Issue は ndf run で流し直さない ---


def test_check_の行が全部済んだ_Issue_は_ndf_run_へ流さずに閉じる(tmp_path: Path) -> None:
    world = Verifying(enabled=False)
    _waiting(world, {101: _body(f"[x] {RESTART}", "[x] human: 済んだ"), 102: _body("[x] human: 済んだ")})
    state = plan.turn(tmp_path, world, [MAIN])
    assert [c[1] for c in world.of("close")] == [101]
    assert 101 not in state["repos"][MAIN]["queue"] and ("launch", 101) not in world.calls
    assert ("unlabel", 102) in world.calls  # check: の無い Issue は今までどおり揃ったら流す


def _criteria(*rows: str) -> str:
    return "\n## 受け入れ条件\n\n" + "".join(f"- {r}\n" for r in rows)


UNMADE = _criteria("[ ] 設定を足す（テスト）", f"[ ] {STATUS}")


def test_まだ作っていない_Issue_は_check_の行が全部済んでも閉じずに_ndf_run_へ流す(tmp_path: Path) -> None:
    world = Verifying(enabled=False)
    _waiting(world, {101: _body(f"[x] {RESTART}") + UNMADE})
    plan.turn(tmp_path, world, [MAIN])
    assert world.of("close") == [] and ("unlabel", 101) in world.calls and ("launch", 101) in world.calls


def test_まだ作っていない_Issue_も_check_の行が済むまでは流さない(tmp_path: Path) -> None:
    world = Verifying(enabled=False)
    _waiting(world, {101: _body(RESTART) + UNMADE})
    state = plan.turn(tmp_path, world, [MAIN])
    assert ("launch", 101) not in world.calls and not pairs.merged_only(state["repos"][MAIN], 101)  # 組の相手も、済んだとみなさない


@pytest.mark.parametrize(
    ("built", "body"),
    [
        ({101}, _body(f"[x] {RESTART}") + UNMADE),  # マージ済み
        (set(), _body(f"[x] {RESTART}") + _criteria("[x] 設定を足す", f"[ ] {STATUS}", "[ ] human: 画面を見る")),  # 残りは確かめだけ
        (set(), f"{release_checks.MARK}\n" + _body(f"[x] {RESTART}") + UNMADE),  # バージョンの確認の Issue
    ],
)
def test_確かめだけが残っていた_Issue_は_check_の行が全部済むと閉じる(tmp_path: Path, built: set[int], body: str) -> None:
    world = Verifying(enabled=False)
    world.built = built
    _waiting(world, {101: body})
    plan.turn(tmp_path, world, [MAIN])
    assert [c[1] for c in world.of("close")] == [101] and ("launch", 101) not in world.calls


def test_マージ済みかを読めない間は_閉じも流しもしない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: Any, **__: Any) -> set[int]:
        raise RuntimeError("GitHub を読めない")

    world = Verifying(enabled=False)
    monkeypatch.setattr(world, "built_issues", fail)
    _waiting(world, {101: _body(f"[x] {RESTART}") + UNMADE})
    plan.turn(tmp_path, world, [MAIN])
    assert world.of("close") == [] and ("launch", 101) not in world.calls


# --- 仕分けを元の Issue へ書く ---


def test_人にしかできない行は_human_に書き換え_作業は切り出し_手段が足りない行は環境ごとに_1_件へまとめる() -> None:
    work = "check: trial-session: 要望を起票する"
    pc = "check: pc-2: 0.4.3 に更新した PC で起動できることを見る"
    pc2 = "check: pc-2: 同じ PC で設定が残ることを見る"
    issues = Issues({101: _body(RESTART, work), 103: _body(pc, pc2)})

    def apply(number: int, text: str, sort: str) -> dict[str, Any]:
        found = sc.condition_of(f"- {text}")
        assert found is not None
        row = {"issue": number, "text": text, "environment": found["environment"], "what": found["what"]}
        return verify_results.apply_sort(issues, row, verify_plan.settle_sort(row, {"sort": sort, "reason": "根拠"}, ENVIRONMENTS), CONTEXT)

    apply(101, RESTART, verify_plan.PEOPLE)
    apply(101, work, verify_plan.WORK)
    assert [(c["kind"], c["text"]) for c in sc.read_conditions(issues.bodies[101])] == [
        ("human", "human: 試し用のセッションを止めて再開し、実行が続くことを見る")
    ]
    apply(103, pc, verify_plan.VERIFIABLE)  # 設定に無い環境は手段が足りないに直る
    apply(103, pc2, verify_plan.LACKING)
    titles = [t for t, _ in issues.filed]
    assert titles.count("確かめの手段が足りない: 環境 pc-2") == 1 and len(titles) == 2
    assert len(sc.read_conditions(issues.bodies[103])) == 2 and 103 not in issues.closed  # 手段を待つ行は残す


@pytest.mark.parametrize(
    ("sort", "left", "note", "closed", "filed"),
    [
        (verify_plan.PEOPLE, ["human: 試す"], "人にしかできない", False, None),
        (verify_plan.DUPLICATE, [], "重複としてまとめた", True, None),
        (verify_plan.WORK, [], "作業として切り出した", True, 900),
        (verify_plan.LACKING, ["check: pc-2: 試す"], "手段が足りない", False, 900),
    ],
)
def test_現状固定_仕分けごとに_残る行と結果の行と閉じるかと起票した_Issue(
    sort: str, left: list[str], note: str, closed: bool, filed: Optional[int]
) -> None:
    issues, text = Issues({101: _body("check: pc-2: 試す")}), "check: pc-2: 試す"
    row = {"issue": 101, "text": text, "environment": "pc-2", "what": "試す"}
    got = verify_results.apply_sort(issues, row, {"sort": sort, "reason": "根拠"}, CONTEXT)
    url = None if filed is None else issues.link(filed)
    assert got == {"sort": sort, "closed": closed, "filed": url}
    assert [c["text"] for c in sc.read_conditions(issues.bodies[101])] == left
    line = f"- {note}: {text}（{CONTEXT['at']}・NDF {CONTEXT['version']}・仕分け） 根拠" + (f" → {url}" if url else "")
    assert line in issues.bodies[101].splitlines()


PC_START = "check: pc-2: 0.4.3 に更新した PC で起動できることを見る"
PC_KEEP = "check: pc-2: 同じ PC で設定が残ることを見る"
PC_LOG = "check: pc-2: 起動のログに警告が無いことを見る"


def _lacking(issues: Issues, number: int, text: str) -> str:
    """行 `text` を手段が足りないと仕分けて書き、まとめた Issue の URL を返す。"""
    found = sc.condition_of(f"- {text}")
    assert found is not None
    row = {"issue": number, "text": text, "environment": found["environment"], "what": found["what"]}
    got = verify_results.apply_sort(issues, row, {"sort": verify_plan.LACKING, "reason": "根拠"}, CONTEXT)
    return str(got["filed"])


def _waiting_rows(issues: Issues, number: int) -> list[str]:
    section = sc.section_text(issues.bodies[number], verify_results.LACKING_ROWS)
    return [] if section is None else section.splitlines()


def test_手段を待つ行は_元の_Issue_が閉じた行と済んだ行を外し_開いた_Issue_の済んでいない行は残す() -> None:
    issues = Issues({101: _body(PC_START), 102: _body(PC_KEEP), 103: _body(PC_LOG)})
    _lacking(issues, 101, PC_START)
    _lacking(issues, 102, PC_KEEP)
    issues.closed.add(101)  # 元の Issue が閉じた
    issues.bodies[102] = _body(f"[x] {PC_KEEP}")  # 元の Issue で済んだ
    url = _lacking(issues, 103, PC_LOG)
    lacking = int(url.rsplit("/", 1)[1])
    assert _waiting_rows(issues, lacking) == [f"- {issues.link(103)}: {PC_LOG}"]
    assert lacking not in issues.closed


def test_待つ行が無くなった手段が足りない_Issue_は_次の掃除で理由を書いて閉じ_次の行は新しい_Issue_へまとめる() -> None:
    issues = Issues({101: _body(PC_START), 102: _body(PC_KEEP)})
    lacking = int(_lacking(issues, 101, PC_START).rsplit("/", 1)[1])
    assert verify_results.prune_lacking(issues, lacking) is False  # 開いた Issue の済んでいない行は残る
    issues.closed.add(101)
    assert verify_results.prune_lacking(issues, lacking) is True
    assert _waiting_rows(issues, lacking) == [] and "手段を待つ行が無くなった" in issues.notes[lacking]
    again = int(_lacking(issues, 102, PC_KEEP).rsplit("/", 1)[1])
    assert again != lacking and _waiting_rows(issues, again) == [f"- {issues.link(102)}: {PC_KEEP}"]


class Racing(Issues):
    """同じ題の Issue を探す一覧の読み取りが、ほかの計画の起票より先に済んだ管理先（2 つの計画が同時に起票する。#6831）。"""

    def file(self, title: str, text: str, after: str, reusable: Any = None) -> str:
        self.filed.append((title, text))
        self.bodies[900 + len(self.filed) - 1] = text
        return self.link(900 + len(self.filed) - 1)


def _open_lacking(issues: Issues) -> list[int]:
    return [900 + i for i, (t, _) in enumerate(issues.filed) if 900 + i not in issues.closed]


def test_2_つの計画が同じ環境の手段が足りない_Issue_を同時に起票しても_番号の小さい_1_件に待つ行がまとまる() -> None:
    issues = Racing({101: _body(PC_START), 102: _body(PC_KEEP)})
    first = _lacking(issues, 101, PC_START)
    second = _lacking(issues, 102, PC_KEEP)  # 一覧が先の起票を見ないまま、もう 1 件作った
    assert second == first and _open_lacking(issues) == [900]
    assert _waiting_rows(issues, 900) == [f"- {issues.link(101)}: {PC_START}", f"- {issues.link(102)}: {PC_KEEP}"]
    assert PC_KEEP in issues.bodies[102].split(verify_results.RESULTS)[1] and first in issues.bodies[102]  # 元の Issue は残した 1 件を指す


def test_起票の後に読み直しても重なった手段が足りない_Issue_は_掃除で番号の小さい_1_件へ待つ行を移して閉じる() -> None:
    issues = Issues({101: _body(PC_START), 102: _body(PC_KEEP)})
    for number, text in ((101, PC_START), (102, PC_KEEP)):  # 2 つの計画が、互いの起票を読めないまま待つ行まで足した
        issues.filed.append(("確かめの手段が足りない: 環境 pc-2", ""))
        lacking = 900 + len(issues.filed) - 1
        issues.bodies[lacking] = ""
        verify_results.add_result_line(issues, lacking, f"- {issues.link(number)}: {text}", verify_results.LACKING_ROWS)
    groups = verify_results.lacking_groups(issues.changed_rows(""))
    assert [verify_results.merge_lacking(issues, n) for n in groups.values()] == [900]
    assert _open_lacking(issues) == [900] and len(_waiting_rows(issues, 900)) == 2


def test_確かめのサイクルは手段が足りない_Issue_の待つ行を掃除する() -> None:
    world = Verifying()
    entry = shape.new_entry()
    verify_cycle.observe_verify(world, MAIN, entry)
    assert world.of("prune_lacking") == [("prune_lacking",)]


def test_切り出した_Issue_は検知の行が成り立てば閉じ_期待と違ったことを見る行が成り立てば不具合にする() -> None:
    body = f"x\n\n## 着手の条件\n\n- count: `label:ok` >= 1\n\n{verify_results.WATCH_FAILED}\n\n- count: `label:ng` >= 1\n"
    assert verify_results.watch_queries(body) == ["label:ok", "label:ng"]
    assert verify_results.watch_verdict(body, {"label:ok": 0, "label:ng": 0}) is None
    assert verify_results.watch_verdict(body, {"label:ok": 1, "label:ng": 0}) == verify_results.PASSED
    assert verify_results.watch_verdict(body, {"label:ok": 1, "label:ng": 2}) == verify_results.FAILED


# --- ndf verify ---


class Outside:
    """`ndf verify` の外の口の代わり。手順と AI のステップの回答を返し、呼ばれたステップを覚える。`stop_at` のステップで落ちる。"""

    def __init__(self, issues: Issues, steps: list[dict[str, Any]], stop_at: Optional[int] = None) -> None:
        self.issues, self.version, self.steps, self.stop_at = issues, "12.4.11", steps, stop_at
        self.asked: list[str] = []
        self.planned = 0
        self.spent = Spend(0.4)
        self.effects: list[tuple[int, str]] = []

    def environment(self, name: str) -> Optional[Mapping[str, Any]]:
        return ENVIRONMENTS.get(name)

    def plan(self, environment: str, about: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        self.planned += 1
        return self.steps

    def step(self, environment: str, about: Mapping[str, Any], step: Mapping[str, Any]) -> list[dict[str, Any]]:
        if step["do"] == self.stop_at:
            raise RuntimeError("止まった")
        self.asked.append(str(step["do"]))
        return [
            {"row": t, "result": "passed", "evidence": f"{step['do']} で見た", "shots": [], "reason": "", "watch": [], "watch_failed": []}
            for t in step["rows"]
        ]

    def probe(self, command: str) -> bool:
        return False

    def exists(self, path: str) -> bool:
        return True

    def note_effect(self, issue: int, state: str, reason: str, value: Optional[float]) -> None:
        self.effects.append((issue, state))

    def end(self, _signum: int = 0) -> None:
        """止める AI を持たない。"""


def _verify_issues() -> Issues:
    rows = [{"issue": 101, "text": RESTART}, {"issue": 102, "text": STATUS}]
    return Issues({101: _body(RESTART), 102: _body(STATUS, LOGIN), 201: verify_plan.verify_issue_text("trial-session", rows)})


@pytest.fixture
def _dbos_closed() -> Any:
    yield
    record.stop_dbos()


@pytest.mark.usefixtures("_dbos_closed")
def test_ndf_verify_は止まっても済んだステップをやり直さず続きから進み_済んだら確かめの_Issue_を閉じる(tmp_path: Path) -> None:
    issues = _verify_issues()
    steps = [{"kind": "ai", "do": "止めて再開", "rows": [RESTART]}, {"kind": "ai", "do": "状態を見る", "rows": [STATUS, LOGIN]}]
    first = Outside(issues, steps, stop_at="状態を見る")
    with pytest.raises(RuntimeError):
        verify_run.run_verify(tmp_path, 201, first)
    assert sc.read_conditions(issues.bodies[101])[0]["checked"]  # 済んだステップの結果は、その時に書いてある
    again = Outside(issues, steps)
    got = verify_run.run_verify(tmp_path, 201, again)
    assert (first.asked, again.asked, again.planned) == (["止めて再開"], ["状態を見る"], 0)
    assert got["metrics"]["verify"]["state"] == verify_steps.FINISHED and 201 in issues.closed
    assert [(c["kind"], c["checked"]) for c in sc.read_conditions(issues.bodies[102])] == [
        ("check", True),
        ("human", False),
    ]  # human: には付けない
    once_more = Outside(issues, steps)
    verify_run.run_verify(tmp_path, 201, once_more)
    assert once_more.asked == []  # もう一度実行しても確かめ直さない


@pytest.mark.usefixtures("_dbos_closed")
def test_ndf_verify_は待つステップで回を終え_次に起動してよい時刻を返す(tmp_path: Path) -> None:
    issues = _verify_issues()
    steps = [{"kind": "wait", "seconds": 3600, "cap": 7200}, {"kind": "ai", "do": "見る", "rows": [RESTART, STATUS]}]
    outside = Outside(issues, steps)
    got = verify_run.run_verify(tmp_path, 201, outside)["metrics"]["verify"]
    assert got["state"] == verify_steps.WAITING and got["retry_at"] is not None and outside.asked == []
    assert 201 not in issues.closed
    verify_run.run_verify(tmp_path, 201, outside)
    assert outside.planned == 1  # 続きは前の回の手順を使う


@pytest.mark.usefixtures("_dbos_closed")
def test_ndf_verify_のサブコマンドは確かめの_Issue_を流して結果_JSON_を出す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    issues = _verify_issues()
    outside = Outside(issues, [{"kind": "ai", "do": "見る", "rows": [RESTART, STATUS]}])
    monkeypatch.setattr(verify_run.places, "main_dir", lambda _cwd: tmp_path)
    monkeypatch.setattr(verify_run, "verify_folder", lambda _main: tmp_path / "verify")
    monkeypatch.setattr(verify_run, "RealOutside", lambda _main: outside)
    monkeypatch.setattr(verify_run, "not_owned_reason", lambda _main, _number: None)
    with capsys.disabled():  # DBOS のログの出力先が、テストの後に閉じる capsys のストリームを掴まない
        record.launch_for(tmp_path / "verify")
    assert verify_run.main(["201"]) == 0
    got = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert (got["tool"], got["status"], got["metrics"]["verify"]["state"]) == ("verify", "ok", verify_steps.FINISHED)
    assert got["metrics"]["verify"]["usd"] == 0.4  # 計画の履歴が読む使用量（#6642）
    assert 201 in issues.closed


def test_手順の知らない行と待つものの無い待つステップは外す() -> None:
    got = verify_run.settle_plan([{"kind": "wait", "cap": 10}, {"kind": "ai", "do": "見る", "rows": [RESTART, "知らない行"]}], [RESTART])
    assert got == [{"kind": "ai", "do": "見る", "rows": [RESTART]}]


def test_手順の行は番号でも_check_と環境の前置きを落とした文でも確かめの_Issue_の行へ当てる() -> None:
    bare_status = STATUS.removeprefix("check: ")  # 「trial-session: 再開した後の…」（#6463 で AI が返した形）
    bare_restart = RESTART.removeprefix("check: trial-session: ")
    got = verify_run.settle_plan(
        [{"kind": "ai", "do": "見る", "rows": ["R2", f"  {bare_restart} "]}, {"kind": "ai", "do": "続き", "rows": [bare_status]}],
        [RESTART, STATUS],
    )
    assert [(s["do"].splitlines()[0], s["rows"]) for s in got] == [("見る", [STATUS, RESTART]), ("続き", [STATUS])]


def test_手順のどの_AI_のステップにも入らなかった行は捨てず_その行だけの_AI_のステップを足す() -> None:
    got = verify_run.settle_plan(
        [{"kind": "wait", "seconds": 60, "cap": 120}, {"kind": "ai", "do": "見る", "rows": ["写し違えた行"]}], [RESTART]
    )
    assert got == [
        {"kind": "wait", "seconds": 60, "cap": 120},
        {"kind": "ai", "do": "試し用のセッションを止めて再開し、実行が続くことを見る", "rows": [RESTART]},
    ]


@pytest.mark.usefixtures("_dbos_closed")
def test_ndf_verify_は手順の_AI_が前置きを落とした行も確かめて元の_Issue_へ書く(tmp_path: Path) -> None:
    issues = _verify_issues()
    outside = Outside(issues, [{"kind": "ai", "do": "見る", "rows": [RESTART.removeprefix("check: "), "R2"]}])
    got = verify_run.run_verify(tmp_path, 201, outside)["metrics"]["verify"]
    assert outside.asked == ["見る"] and {r["result"] for r in got["results"]} == {"passed"}
    assert sc.read_conditions(issues.bodies[101])[0]["checked"] and sc.read_conditions(issues.bodies[102])[0]["checked"]


class FailingPlan(Outside):
    def plan(self, environment: str, about: Mapping[str, Any], rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        raise Failed("利用上限に達した")


@pytest.mark.usefixtures("_dbos_closed")
def test_ndf_verify_は手順を作れなかった行を原因の分かる理由で確かめられなかったと書く(tmp_path: Path) -> None:
    issues = _verify_issues()
    got = verify_run.run_verify(tmp_path, 201, FailingPlan(issues, []))["metrics"]["verify"]
    assert {r["result"] for r in got["results"]} == {"unverified"} and 201 in issues.closed
    assert "手順の AI が失敗した: 利用上限に達した" in issues.bodies[101]
    assert "AI の回答にこの行が無い" not in issues.bodies[101]


@pytest.mark.usefixtures("_dbos_closed")
def test_ndf_verify_は前のバージョンが記録した手順のリストからも続きを進める(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    issues = _verify_issues()
    outside = Outside(issues, [])
    old = [{"kind": "ai", "do": "見る", "rows": [RESTART, STATUS]}]  # 前のバージョンの手順を作るステップの出力（リスト）
    monkeypatch.setattr(verify_run, "verify_make_plan", lambda _environment, _rows: old)
    got = verify_run.run_verify(tmp_path, 201, outside)["metrics"]["verify"]
    assert outside.asked == ["見る"] and {r["result"] for r in got["results"]} == {"passed"}


# NOTE: 現状固定（#7039 のリファクタリングの前に、結果を出さずに終わった `ndf verify` の扱いを固定する）。
@pytest.mark.parametrize(("tries", "left"), [(0, [(verify_cycle.QUEUED, 1)]), (1, [(verify_cycle.QUEUED, 2)]), (2, [])])
def test_現状固定_結果を出さずに終わった_ndf_verify_は上限の回数まで続きを流し直し_超えたら外す(
    tries: int, left: list[tuple[str, int]]
) -> None:
    entry = _entry([{**_run(201, "trial-session", shape.RUNNING), "tries": tries}])
    verify_cycle.observe_verify(Verifying(), MAIN, entry)
    assert [(r["state"], r["tries"]) for r in verify_cycle.verify_of(entry)["runs"]] == left


def _crashed_at_limit() -> tuple[Verifying, dict[str, Any]]:
    """行を 1 つ持つ確かめの Issue 201 の `ndf verify` が、上限の回数目も結果を出さずに終わった計画（まだ読んでいない）。"""
    row = {"issue": 101, "text": RESTART, "environment": "trial-session", "what": "見る"}
    run = {**_run(201, "trial-session", shape.RUNNING), "rows": [row], "tries": verify_cycle.TRIES - 1}
    entry = _entry([run])
    awaiting = [{**c, "met": False} for c in sc.read_conditions(_body(RESTART))]
    entry[shape.WAITS] = [{"issue": 101, "updated_at": "t", "progress": None, "awaiting": awaiting}]
    entry[shape.VERIFY]["sorts"] = {verify_plan.line_key(row): {"sort": verify_plan.VERIFIABLE, "reason": "環境で見られる"}}
    return Verifying(), entry


def test_上限の回数まで結果を出さずに落ちた行は_verify_retry_の秒が過ぎるまで起票も起動もしない(monkeypatch: pytest.MonkeyPatch) -> None:
    world, entry = _crashed_at_limit()
    due = AT + timedelta(seconds=limits.seconds(verify_plan.RETRY))
    for now in (AT, due - timedelta(seconds=1)):  # 落ちたのを読んだ周と、待つ間の最後の周
        monkeypatch.setattr(verify_cycle, "_cycle_time", lambda now=now: now)
        verify_cycle.observe_verify(world, MAIN, entry)
        assert world.of("file_verify") == [] and entry["queue"] == [] and _starts(entry, 2) == []
    assert [c[1] for c in world.of("close")] == [201]  # 開いたまま残して ndf run に流させない
    monkeypatch.setattr(verify_cycle, "_cycle_time", lambda: due)
    verify_cycle.observe_verify(world, MAIN, entry)
    assert len(world.of("file_verify")) == 1 and len(_starts(entry, 2)) == 1
    (row,) = verify_plan.check_waits(entry)
    assert "crashed" not in row  # 集め直した行に、前の上限の理由を残さない


def test_上限に達したことと理由を_計画の状態から読める() -> None:
    world, entry = _crashed_at_limit()
    world.close = lambda *_args: (_ for _ in ()).throw(OSError("閉じられない"))  # type: ignore[method-assign]
    verify_cycle.observe_verify(world, MAIN, entry)
    (row,) = verify_plan.check_waits(entry)
    assert row["text"] == RESTART and row["regather_at"] is not None
    (item,) = [i for i in status._repo_items(MAIN, entry, []) if i["name"] == "#101"]
    for reason in (row["crashed"], item["reason"]):
        assert "ndf verify が結果を出さずに終わった" in reason and "上限に達した" in reason
