"""フェーズの境で待つか（#4050）。待たないスプリントの工程の順を縛る退行テスト（受け入れ条件 6）。

`after` を持たないレーン・`after` を始めから満たすレーンのスプリントの行・計画の外のスプリントは、実装の手前で待たずに、
定義の並びの順で工程を流す。作業は偽物で、ステートマシンの DB への書き込みだけが本物である。
"""

from __future__ import annotations

import dataclasses
import importlib.util
import subprocess
from pathlib import Path

import pytest

from ndf.progress import command, gate, lane, model, plan, run, run_view, store
from ndf.progress.lane import waits
from plan_decls import REPO
from plan_decls import decl as _decl
from plan_decls import doc as _doc
from plan_rows import reserve_phase, start_row_sprint
from result_json import last_result

ISSUE = 3092


def _load_lanes():
    """同じ保存先のレーンの部品（lanes.py。偽の作業の結果と 1 手の打ち方）。"""
    spec = importlib.util.spec_from_file_location("lanes", Path(__file__).with_name("lanes.py"))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lanes = _load_lanes()


@pytest.fixture
def env(repo):
    values = lanes.values(repo, "sprint/s1")
    return run.Env(
        facts=lambda words, ctx, cwd: {w: True for w in words},
        launch=lambda st_, tid, cwd: None,
        invoker=lambda r, cwd, work_dir, answer: lanes.ok_result(r, values),
        prepare=lambda r, work_dir, cwd: None,  # 作業が偽物なのでプランの差し込みも組まない
        records=lambda cwd: lambda _kind: lanes._NoRecords(),
        sleep=lambda _s: None,
    )


def _new(capsys, *extra: str, name: str = "s1") -> str:
    code = command.main(["new", name, "--mode", "light", "--issues", str(ISSUE), *extra])
    out = last_result(capsys.readouterr().out)
    assert code == 0, out
    return out["metrics"]["machine_id"]


def _outside(st, capsys):
    """計画の外のスプリント（`--parent` 無し）。"""
    return _new(capsys)


def _lane_without_after(st, capsys):
    """`after` を持たないレーンの 1 行目のスプリント。"""
    with store.transaction(st) as conn:
        pid = plan.create_plan(conn, REPO, _doc(_decl("a", [[ISSUE]])), True)
        view, _ = lane.read_plan(conn, pid)
    tid = _new(capsys, "--parent", view.lanes["a"].machine_id, name=lane.sprint_name(view.name, "a", "r1"))
    with store.transaction(st) as conn:
        lane.start_row(conn, pid, "a", "r1", tid)
    return tid


def _lane_with_after_met(st, capsys):
    """`after` の指すレーンが先に終わっていて、`after` を始めから満たすレーンの 1 行目のスプリント。"""
    with store.transaction(st) as conn:
        pid = plan.create_plan(conn, REPO, _doc(_decl("a", [[1]]), _decl("b", [[ISSUE]], after=("a",))), True)
        view, _ = lane.read_plan(conn, pid)
        first = start_row_sprint(conn, pid, "a", "r1")
        lane.end_row(conn, first, "completed", "workflow")
    tid = _new(capsys, "--parent", view.lanes["b"].machine_id, name=lane.sprint_name(view.name, "b", "r1"))
    with store.transaction(st) as conn:
        lane.start_row(conn, pid, "b", "r1", tid)
    return tid


def _started(st, tid) -> list[str]:
    """工程を始めた順（行の最初の `started` の順）。"""
    seen: list[str] = []
    for e in run.read(st, tid).events:
        if e.draft.kind == "started" and e.draft.row_key and e.draft.row_key not in seen:
            seen.append(e.draft.row_key)
    return seen


@pytest.mark.parametrize("make", [_outside, _lane_without_after, _lane_with_after_met], ids=["outside", "no-after", "after-met"])
def test_a_sprint_that_needs_no_wait_flows_through_implementation_in_the_definition_order(st, repo, env, capsys, make):
    # 4050:6: 実装の手前で待たず、1 回の next で本番の承認ゲートまで進み、工程は定義の並びの順に始まる
    tid = make(st, capsys)
    flowing = gate.lane_env(env)
    first = lanes.turn(st, tid, repo, flowing)
    assert first["status"] == "gate" and first["metrics"]["stage"] == "デプロイ"
    assert "drift" not in first["metrics"]  # 4050:5: 待たなかった行は変わったファイルを持たない
    lanes.answer(st, tid, "デプロイ", "approved", "人が回答した")
    done = lanes.turn(st, tid, repo, flowing)
    assert done["status"] == "ok" and done["metrics"]["state"] == "completed"
    snap = run.read(st, tid).snap
    assert _started(st, tid) == [s.name for s in snap.stages]


# --- 順序を満たした工程の候補とフェーズの境（Task 4） -------------------------------------------------------


def _finish(st, tid, *names: str) -> None:
    """工程を conductor の手で終わったことにする（未着手の行の manual_finished）。"""
    rev = run.read(st, tid).rev
    run.append(st, tid, lambda _v: [model.EventDraft("manual_finished", "conductor", n, reason="試験", rev=rev) for n in names])


def _candidates(st, tid) -> list[str]:
    m = run.decide(run.read(st, tid))
    assert m.action == run.Action.START
    return [s.name for s in m.candidates]


def _phase_stages(st, tid, *phases: str) -> list[str]:
    return [s.name for s in run.read(st, tid).snap.stages if s.phase in phases]


def test_decide_offers_the_stages_whose_required_phases_are_done_in_the_definition_order(st, capsys):
    tid = _new(capsys, "--mode", "standard")
    _finish(st, tid, *_phase_stages(st, tid, "design"))
    assert _candidates(st, tid)[0] == "実装"
    _finish(st, tid, *_phase_stages(st, tid, "implement"))
    assert _candidates(st, tid) == ["確定仕様化", "デプロイ"]  # クリーンアップは前の工程が終わるまで候補に入らない
    _finish(st, tid, "確定仕様化")
    assert _candidates(st, tid) == ["デプロイ"]
    _finish(st, tid, "デプロイ")
    assert _candidates(st, tid) == ["クリーンアップ"]
    _finish(st, tid, "クリーンアップ")
    assert _candidates(st, tid) == ["リリース後テスト"]
    _finish(st, tid, "リリース後テスト")
    assert _candidates(st, tid) == ["振り返り"]
    _finish(st, tid, "振り返り")
    assert _candidates(st, tid) == ["棚卸し"]


def test_the_backlog_of_light_is_offered_without_a_spec_and_a_retrospective(st, capsys):
    tid = _new(capsys)
    _finish(st, tid, *_phase_stages(st, tid, "design", "implement", "release"), "クリーンアップ")
    assert _candidates(st, tid) == ["棚卸し"]


def _plan_of(st, *names: str, issues=(ISSUE, 2)):
    """同じリポジトリのレーン（触る場所と課題は重ならない）の計画を作り、（計画の ID, 名前 → レーンのステートマシン）を返す。"""
    decls = [_decl(n, [[i]], touches=(f"src/{n}",)) for n, i in zip(names, issues, strict=False)]
    with store.transaction(st) as conn:
        pid = plan.create_plan(conn, REPO, _doc(*decls), True)
        view, _ = lane.read_plan(conn, pid)
    return pid, {n: view.lanes[n].machine_id for n in names}


def _row_sprint(st, capsys, pid, machines, name, issue):
    code = command.main(["new", lane.sprint_name("p6", name, "r1"), "--mode", "light", "--issues", str(issue), "--parent", machines[name]])
    out = last_result(capsys.readouterr().out)
    assert code == 0, out
    tid = out["metrics"]["machine_id"]
    with store.transaction(st) as conn:
        lane.start_row(conn, pid, name, "r1", tid)
    return tid


def _lane_kinds(st, pid, name=None):
    with store.transaction(st) as conn:
        view, rows = lane.read_view(conn, pid)
        mid = view.machine_id if name is None else view.lanes[name].machine_id
        return [e.draft.kind for e in store.read_events(conn, mid)], rows


def test_env_hold_is_asked_only_before_the_first_stage_of_each_phase(st, repo, env, capsys):
    pid, machines = _plan_of(st, "a")
    tid = _row_sprint(st, capsys, pid, machines, "a", ISSUE)
    flowing = gate.lane_env(env)
    asked = []
    real = flowing.hold
    flowing = dataclasses.replace(flowing, hold=lambda conn, sid, s, ph, paths: asked.append((s.name, ph)) or real(conn, sid, s, ph, paths))
    assert lanes.turn(st, tid, repo, flowing)["metrics"]["stage"] == "デプロイ"
    assert asked == [("要求と受け入れ条件", "design"), ("実装", "implement"), ("デプロイ", "release")]
    kinds, rows = _lane_kinds(st, pid, "a")
    assert kinds.count(lane.ROW_ENTERED) == 3 and lane.ROW_HELD not in kinds and rows["a"][0].phase == "release"


def test_two_rows_of_one_repository_at_the_release_gate_wait_for_nothing_and_one_release_closes_both(st, repo, env, capsys):
    # 4050:21: リリースはまとめたリリース（organizer_batch）で、フェーズの境で待たない
    pid, machines = _plan_of(st, "a", "b")
    tids = {n: _row_sprint(st, capsys, pid, machines, n, i) for n, i in (("a", ISSUE), ("b", 2))}
    flowing = gate.lane_env(env)
    keys = []
    for tid in tids.values():
        out = lanes.turn(st, tid, repo, flowing)
        assert out["status"] == "gate" and out["metrics"]["stage"] == "デプロイ" and "held" not in out["metrics"]
        q = gate.waiting(run.read(st, tid))
        keys.append(gate.request_release(st, run.read(st, tid), q, {})["request"])
    plan_kinds, rows = _lane_kinds(st, pid)
    assert lane.LANE_HELD not in plan_kinds and all(lane.ROW_HELD not in _lane_kinds(st, pid, n)[0] for n in tids)
    with store.transaction(st) as conn:
        plan.record_release(conn, pid, keys, plan.ReleaseAnswer(plan.RELEASED, "まとめて出した", "11.0.0", "https://x/pull/9"))
    for tid in tids.values():
        assert gate.take_reply(st, tid, {})["status"] == "ok"
        assert lanes.turn(st, tid, repo, flowing)["metrics"]["state"] == "completed"


@pytest.fixture
def release_occupied(monkeypatch):
    """リリースを、ほかのレーンの行が占める間は待つ判定に差し替える（待ちの経路を通すための偽の規則）。"""
    monkeypatch.setitem(waits.EXCLUSION_WAITS, "organizer_batch", lambda v, ls, name, row, ph, paths: lane.occupants(v, ls, name, ph))


def test_a_row_that_waits_at_a_phase_returns_the_hold_from_next_work_and_wait_and_writes_it_once(st, repo, env, capsys, release_occupied):
    pid, machines = _plan_of(st, "a", "b")
    a = _row_sprint(st, capsys, pid, machines, "a", ISSUE)
    b = _row_sprint(st, capsys, pid, machines, "b", 2)
    flowing = gate.lane_env(env)
    assert lanes.turn(st, a, repo, flowing)["status"] == "gate"
    held = lanes.turn(st, b, repo, flowing)
    assert held["status"] == "ok" and "next" not in held
    assert held["metrics"]["held"]["phase"] == ["release"] and held["metrics"]["held"]["waiting"] == {"release": ["a/r1"]}
    assert held["metrics"]["held"]["stage"] == ["デプロイ"]
    again = run.advance(st, b, repo, flowing)
    waited = run.wait(st, b, 1.0, sleep=lambda _s: None, env=flowing)
    assert again["metrics"]["held"] == held["metrics"]["held"] == waited["metrics"]["held"] and "next" not in waited
    assert run.wait(st, b, 1.0, sleep=lambda _s: None)["next"]["argv"][2] == "next"  # Env を渡さない wait は待ちを知らない
    assert _lane_kinds(st, pid, "b")[0].count(lane.ROW_HELD) == 1
    assert not {"デプロイ", "クリーンアップ", "棚卸し"} & set(_started(st, b))  # デプロイが待つ間に片付け・棚卸しを始めない
    with store.transaction(st) as conn:
        lane.end_row(conn, a, "cancelled", "workflow")
    reserve_phase(st, pid, "b")
    out = lanes.turn(st, b, repo, flowing)
    assert out["status"] == "gate" and out["metrics"]["stage"] == "デプロイ"


# --- 確定仕様化の登録（Task 5。受け入れ条件 4050:19） ------------------------------------------------------


def _at_spec(st, tid) -> None:
    """standard のスプリントを、確定仕様化だけが候補に残る位置（設計・実装のフェーズとデプロイを終えた後）まで進める。

    確定仕様化が登録の求めか待ちになると、後ろの候補のデプロイが先に始まる（候補の順の規則）ので、デプロイも終えておく。
    """
    _finish(st, tid, *_phase_stages(st, tid, "design", "implement"), "デプロイ")
    assert _candidates(st, tid) == ["確定仕様化"]


def _standard_row(st, capsys, pid, machines, name, issue):
    code = command.main(
        ["new", lane.sprint_name("p6", name, "r1"), "--mode", "standard", "--issues", str(issue), "--parent", machines[name]]
    )
    out = last_result(capsys.readouterr().out)
    assert code == 0, out
    tid = out["metrics"]["machine_id"]
    with store.transaction(st) as conn:
        lane.start_row(conn, pid, name, "r1", tid)
    _at_spec(st, tid)
    return tid


def _chose_spec(out) -> bool:
    """next が確定仕様化を選んで始めにかかったか（登録の求めでも待ちでもない）。

    `_finish` で終えた工程は確定仕様化の入力（worktree など）を残さないので、工程は入力の欠け（input_missing）で止まる。
    フェーズの境の判定と `row_entered` はその手前で済んでいる。
    """
    return out["metrics"].get("stage") == "確定仕様化" and not {"register", "held"} & set(out["metrics"])


def test_the_first_next_at_the_spec_asks_for_a_registration_without_writing_and_spec_paths_starts_it(st, repo, env, capsys):
    pid, machines = _plan_of(st, "a")
    tid = _standard_row(st, capsys, pid, machines, "a", ISSUE)
    flowing = gate.lane_env(env)
    before = _lane_kinds(st, pid, "a")[0]
    asked = run.advance(st, tid, repo, flowing)
    assert asked["status"] == "ok" and asked["metrics"]["register"] == {"phase": "spec", "stage": "確定仕様化"}
    assert asked["next"]["argv"][1:4] == ["progress", "next", tid] and asked["next"]["ask"] == ["spec-paths"]
    assert _lane_kinds(st, pid, "a")[0] == before and "確定仕様化" not in _started(st, tid)
    out = run.advance(st, tid, repo, flowing, spec_paths=["docs/specifications/a.md"])
    assert _chose_spec(out)
    assert _lane_kinds(st, pid, "a")[1]["a"][0].spec_paths == ("docs/specifications/a.md",)


def test_rows_registering_other_files_enter_the_spec_together_and_the_same_file_waits(st, repo, env, capsys):
    pid, machines = _plan_of(st, "a", "b", "c", issues=(ISSUE, 2, 3))
    tids = {n: _standard_row(st, capsys, pid, machines, n, i) for n, i in (("a", ISSUE), ("b", 2), ("c", 3))}
    flowing = gate.lane_env(env)
    run.advance(st, tids["a"], repo, flowing, spec_paths=["docs/specifications/a.md"])
    run.advance(st, tids["b"], repo, flowing, spec_paths=["docs/specifications/b.md"])
    _, rows = _lane_kinds(st, pid)
    assert lane.phase_of(rows["a"][0]) == "spec" and lane.phase_of(rows["b"][0]) == "spec"
    held = run.advance(st, tids["c"], repo, flowing, spec_paths=["docs/specifications/a.md"])
    assert held["metrics"]["held"]["waiting"] == {"spec": ["a/r1"]} and held["metrics"]["held"]["paths"] == ["docs/specifications/a.md"]
    assert "確定仕様化" not in _started(st, tids["c"])


def test_a_row_registering_none_enters_the_spec_without_waiting(st, repo, env, capsys):
    pid, machines = _plan_of(st, "a", "b")
    tids = {n: _standard_row(st, capsys, pid, machines, n, i) for n, i in (("a", ISSUE), ("b", 2))}
    flowing = gate.lane_env(env)
    run.advance(st, tids["a"], repo, flowing, spec_paths=["docs/specifications/*.md"])
    out = run.advance(st, tids["b"], repo, flowing, spec_paths=[])
    assert _chose_spec(out) and lane.phase_of(_lane_kinds(st, pid)[1]["b"][0]) == "spec"


def test_a_sprint_outside_a_plan_is_not_asked_for_a_registration(st, repo, env, capsys):
    tid = _new(capsys, "--mode", "standard")
    _at_spec(st, tid)
    out = run.advance(st, tid, repo, gate.lane_env(env))
    assert _chose_spec(out)


def test_spec_paths_on_a_next_that_is_not_at_the_spec_border_is_refused(st, repo, env, capsys):
    pid, machines = _plan_of(st, "a")
    tid = _row_sprint(st, capsys, pid, machines, "a", ISSUE)
    out = run.advance(st, tid, repo, gate.lane_env(env), spec_paths=["docs/specifications/a.md"])
    assert out["status"] == "stopped" and out["cause"]["kind"] == "precondition"
    assert _started(st, tid) == []


def test_the_cli_reads_none_as_an_empty_registration():
    def read(*argv: str):
        return run_view.spec_paths_arg(run.parser().parse_args(["next", "m1", *argv]).spec_paths)

    assert read("--spec-paths", "none") == []
    assert read("--spec-paths", "x.md", "y.md") == ["x.md", "y.md"]
    assert read() is None


# --- 実装の待ちと変わったファイル（Task 6・7。受け入れ条件 4050:1・2・5） ------------------------------------------


def _base():
    """基のブランチの参照を組む部品（lane_env の base）。"""
    return lane.BaseRef("origin", "main", "origin/main")


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args], cwd=cwd, check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


@pytest.fixture
def remote(repo, tmp_path):
    """`repo` のリモート `origin`（裸のリポジトリ）。基のブランチ main に最初のコミットを置く。"""
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    _git(repo, "remote", "add", "origin", str(bare))
    _git(repo, "commit", "-q", "--allow-empty", "-m", "init")
    _git(repo, "push", "-q", "origin", "HEAD:refs/heads/main")
    return bare


def _merge(repo: Path, *paths: str) -> str:
    """基のブランチ main へファイルを足したコミットを入れ、そのコミットを返す。"""
    for name in paths:
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(name, encoding="utf-8")
    _git(repo, "add", *paths)
    _git(repo, "commit", "-q", "-m", "change")
    _git(repo, "push", "-q", "origin", "HEAD:refs/heads/main")
    return _git(repo, "rev-parse", "HEAD")


def _waiting_pair(st, capsys):
    """B の after が A を指し、touches が重なる計画で、A と B の行を始める（4050:1 の形）。"""
    decls = [_decl("a", [[ISSUE]], touches=("src/a",)), _decl("b", [[2]], touches=("src/a",), after=("a",))]
    with store.transaction(st) as conn:
        pid = plan.create_plan(conn, REPO, _doc(*decls), True)
        view, _ = lane.read_plan(conn, pid)
    machines = {n: view.lanes[n].machine_id for n in ("a", "b")}
    return pid, _row_sprint(st, capsys, pid, machines, "a", ISSUE), _row_sprint(st, capsys, pid, machines, "b", 2)


def _end(st, tid) -> None:
    with store.transaction(st) as conn:
        lane.end_row(conn, tid, "completed", "workflow")


def test_a_row_whose_after_is_running_flows_the_design_and_waits_before_implementation_once(st, repo, env, capsys, remote):
    # 4050:1・2: B は A を待たずに設計を流し、実装の手前で待ちを 1 回だけ書いて待つ先を返す
    pid, _a, b = _waiting_pair(st, capsys)
    flowing = gate.lane_env(env, repo, _base)
    held = lanes.turn(st, b, repo, flowing)
    assert held["status"] == "ok" and "next" not in held
    record = held["metrics"]["held"]
    assert record["phase"] == ["implement"] and record["waiting"] == {"implement": ["a"]} and record["stage"] == ["実装"]
    assert record["base_sha"] == _git(repo, "rev-parse", "origin/main") and record["ref"] == "origin/main"
    assert _started(st, b) == _phase_stages(st, b, "design")
    again = run.advance(st, b, repo, flowing)
    waited = run.wait(st, b, 1.0, sleep=lambda _s: None, env=flowing)
    assert again["metrics"]["held"] == record == waited["metrics"]["held"]
    assert _lane_kinds(st, pid, "b")[0].count(lane.ROW_HELD) == 1 and "実装" not in _started(st, b)


def test_files_that_changed_while_waiting_are_shown_and_implementation_waits_for_the_review(st, repo, env, capsys, remote):
    # 4050:5: touches に当たるファイルだけが drift に載り、確認（--drift-reviewed）の後にだけ実装を始める
    pid, a, b = _waiting_pair(st, capsys)
    flowing = gate.lane_env(env, repo, _base)
    lanes.turn(st, b, repo, flowing)
    _end(st, a)
    reserve_phase(st, pid, "b")
    _merge(repo, "src/a/x.py", "docs/y.md")
    asked = run.advance(st, b, repo, flowing)
    assert asked["status"] == "ok" and asked["metrics"]["drift"] == ["src/a/x.py"] and asked["next"]["ask"] == ["drift-reviewed"]
    assert asked["next"]["argv"][1:4] == ["progress", "next", b]
    assert run.advance(st, b, repo, flowing)["metrics"]["drift"] == ["src/a/x.py"]
    assert run.wait(st, b, 1.0, sleep=lambda _s: None, env=flowing)["metrics"]["drift"] == ["src/a/x.py"]
    assert "実装" not in _started(st, b) and _lane_kinds(st, pid, "b")[0].count(lane.ROW_ENTERED) == 2  # 設計と実装の 1 件ずつ
    out = run.advance(st, b, repo, flowing, reviewed="設計の前提は変わらない")
    assert out["metrics"]["drift"] == ["src/a/x.py"] and "実装" in _started(st, b)
    assert _lane_kinds(st, pid, "b")[0].count(lane.ROW_DRIFT_REVIEWED) == 1


def test_no_changed_file_shows_an_empty_list_and_changes_before_the_wait_are_not_counted(st, repo, env, capsys, remote):
    pid, a, b = _waiting_pair(st, capsys)
    _merge(repo, "src/a/early.py")  # 待ち始める前に入った変更
    flowing = gate.lane_env(env, repo, _base)
    lanes.turn(st, b, repo, flowing)
    _end(st, a)
    reserve_phase(st, pid, "b")
    out = run.advance(st, b, repo, flowing)
    assert out["metrics"]["drift"] == [] and "実装" in _started(st, b)


def test_an_unreadable_diff_is_null_and_waits_for_the_review(st, repo, env, capsys, remote, monkeypatch):
    pid, a, b = _waiting_pair(st, capsys)
    flowing = gate.lane_env(env, repo, _base)
    lanes.turn(st, b, repo, flowing)
    _end(st, a)
    reserve_phase(st, pid, "b")
    monkeypatch.setattr(lane, "changed_since", lambda _git, _base, _head: None)
    asked = run.advance(st, b, repo, flowing)
    assert asked["metrics"]["drift"] is None and "読めなかった" in asked["summary"]
    assert run.advance(st, b, repo, flowing)["metrics"]["drift"] is None and "実装" not in _started(st, b)
    run.advance(st, b, repo, flowing, reviewed="差分を手で確かめた")
    assert "実装" in _started(st, b)


def test_a_failed_fetch_writes_neither_a_wait_nor_a_start(st, repo, env, capsys, remote):
    pid, _a, b = _waiting_pair(st, capsys)
    flowing = gate.lane_env(env, repo, lambda: lane.BaseRef("origin", "missing", "origin/missing"))
    out = lanes.turn(st, b, repo, flowing)
    assert out["status"] == "stopped" and out["cause"]["kind"] == "work_stopped" and "missing" in out["summary"]
    kinds = _lane_kinds(st, pid, "b")[0]
    assert lane.ROW_HELD not in kinds and kinds.count(lane.ROW_ENTERED) == 1 and "実装" not in _started(st, b)


def test_a_row_with_no_unmet_after_does_not_touch_git(st, repo, env, capsys):
    # (b) の行は Git を 1 回も打たない（基のブランチの部品を呼ぶと落ちる）
    pid, machines = _plan_of(st, "a")
    tid = _row_sprint(st, capsys, pid, machines, "a", ISSUE)

    def no_base():
        raise AssertionError("Git を打った")

    out = lanes.turn(st, tid, repo, gate.lane_env(env, repo, no_base))
    assert out["status"] == "gate" and "drift" not in out["metrics"]


def test_the_cli_takes_the_reason_of_a_drift_review():
    assert run.parser().parse_args(["next", "m1", "--drift-reviewed", "前提は変わらない"]).drift_reviewed == "前提は変わらない"
    assert run.parser().parse_args(["next", "m1"]).drift_reviewed is None
