"""`ndf progress wait` が実装の工程の単位を読む（#5230）。

単位のどれかが conductor へ戻したら、ほかの単位が動いていても待たずに返す。返す `next` は、返した止まりより後の止まりだけを
返す `wait` で、止まった単位の項目は工程へ再開を渡す `ndf progress resume` を持つ。上限で返るときも単位ごとの最新のステップと経過の秒を載せる。読む単位の根は動いている工程のステップの保存先で、
テストは工程がステップを始めるときに書く目印（`units_wait.mark_current`）を同じ形で書く。単位の回の記録（`run.json`・結果のバックアップ・`progress.jsonl`・`steps/<ステップ>.pid.json`・`pr-number`）は
プランの実行が書く形をそのまま置き、作業が動いていることは排他を持って表す。時計は差し替え、本物の時間を待たない。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from result_json import last_result

from ndf.contracts import limits, result
from ndf.core import durable
from ndf.core.plan import steps as plan_steps
from ndf.progress import command, run, store, units_wait

pytestmark = pytest.mark.usefixtures("design_gate_in_the_design_stage")

STOPPED_UNIT = "design/s1-u5215-904fd047"
RUNNING_UNIT = "design/s1-u5214-c7c27eab"


def _new(capsys) -> str:
    assert command.main(["new", "s1", "--mode", "standard", "--issues", "5230"]) == 0
    return last_result(capsys.readouterr().out)["metrics"]["machine_id"]


def _root(st, tid: str) -> Path:
    return run.work_root(st.root, tid) / "implement" / "implement-g0" / "units"


def _round(st, tid: str, branch: str, key: str, n: int = 1) -> Path:
    path = _root(st, tid) / branch / str(n)
    path.mkdir(parents=True)
    (path / "run.json").write_text(json.dumps({"key": key}), encoding="utf-8")
    return path


def _routed(path: Path, run_id: str, at: float, frm: str, to: str, cause: str) -> None:
    """選択の記録を書き、記録のファイルの更新時刻（止まった時刻）を `at`（epoch 秒）にする。"""
    stamp = datetime.fromtimestamp(at, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")  # 記録の時刻は秒まで
    row = {
        "event": "route_chosen",
        "at": stamp,
        "run_id": run_id,
        "rule": "R03",
        "chooser": "script",
        "from": frm,
        "to": to,
        "cause": cause,
    }
    with (path / "progress.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
    os.utime(path / "progress.jsonl", (at, at))


def _stopped(path: Path, key: str, step: str, kind: str, at: float) -> None:
    """回 `path` の実行がステップ `step` で止まり、時刻 `at` に conductor へ戻した記録。"""
    name = durable.run_name(key)
    nxt = result.command("plan", "next", str(path / "impl.json"), "--from", step, "--state-dir", str(path))
    done = result.stopped("plan", kind, f"ステップ {step} が {kind} で止まった", items=[{"kind": "plan", "step": step}], next=nxt)
    (path / "results").mkdir()
    (path / "results" / f"{name}.json").write_text(json.dumps({**done, "run_id": name}), encoding="utf-8")
    _routed(path, name, at, step, "conductor", kind)
    (path / "pr-number").write_text("5229\n", encoding="utf-8")


def _running(path: Path, step: str, started: float) -> None:
    (path / "steps").mkdir()
    (path / "steps" / f"{step}.pid.json").write_text(json.dumps({"pid": 1, "host": "h", "started": started}), encoding="utf-8")


def _wait(monkeypatch, wall: float, st, tid: str, *args, **kwargs) -> dict:
    """時刻 `wall`（epoch 秒）で `run.wait` を打つ。単位の根は `_root` にする。"""
    monkeypatch.setattr(units_wait, "wall", lambda: wall)
    units_wait.mark_current(run.work_root(st.root, tid), _root(st, tid).parent)
    return run.wait(st, tid, *args, **kwargs)


def _after_last_event(st, tid: str, seconds: float) -> float:
    """ステートマシンの最後の事象の `seconds` 秒後の時刻（epoch 秒。秒より細かい値を保つ）。"""
    return (run.read(st, tid).events[-1].at + timedelta(seconds=seconds)).timestamp()


def _wait_after(tid: str, at: float) -> dict:
    return result.command(run.TOOL, "wait", tid, "--after", repr(float(at)))


def _stopped_at(path: Path) -> float:
    """回 `path` の止まりの時刻（選択の記録のファイルの更新時刻。再開のコマンドの `--stopped-at`）。"""
    return (path / "progress.jsonl").stat().st_mtime


def test_a_unit_that_returned_to_the_conductor_ends_the_wait_while_others_run(repo, st, capsys, monkeypatch):
    tid = _new(capsys)
    epoch = _after_last_event(st, tid, 60)
    path = _round(st, tid, STOPPED_UNIT, "k-stop")
    _stopped(path, "k-stop", "resolved", "incomplete", epoch)
    _running(_round(st, tid, RUNNING_UNIT, "k-run"), "ci", epoch - 100)
    slept: list[float] = []
    with store.run_lock(st, tid):
        got = _wait(monkeypatch, epoch + 30, st, tid, 3600, sleep=slept.append)
    assert slept == []
    assert got["status"] == "stopped" and got["cause"]["kind"] == "incomplete"
    assert STOPPED_UNIT in got["cause"]["detail"] and "resolved" in got["cause"]["detail"]
    # 単位のプランを工程の外で続けるコマンドは返さず、返した止まりより後だけを待つ `wait` を返す。単位の再開は工程へ渡す
    assert got["next"] == _wait_after(tid, _stopped_at(path))
    running, stopped = got["items"]  # ブランチの順
    assert stopped == {
        "kind": "unit",
        "branch": STOPPED_UNIT,
        "round": 1,
        "pr": 5229,
        "state": "stopped",
        "step": "resolved",
        "elapsed": 30.0,
        "cause": {"kind": "incomplete", "detail": "ステップ resolved が incomplete で止まった"},
        "new_stop": True,
        "next": result.command(
            run.TOOL, "resume", tid, "--unit", STOPPED_UNIT, "--stopped-at", repr(_stopped_at(path)), "--after", repr(_stopped_at(path))
        ),
    }
    assert running == {"kind": "unit", "branch": RUNNING_UNIT, "round": 1, "pr": None, "state": "running", "step": "ci", "elapsed": 130.0}
    result.emit(got)  # 結果のコントラクトと ndf progress の結果のスキーマで確かめる（conftest の `_checked_emit`）


def test_a_stop_already_returned_does_not_end_the_next_wait(repo, st, capsys, monkeypatch):
    tid = _new(capsys)
    epoch = _after_last_event(st, tid, 60)
    _stopped(_round(st, tid, STOPPED_UNIT, "k-stop"), "k-stop", "resolved", "incomplete", epoch)
    with store.run_lock(st, tid):
        got = _wait(monkeypatch, epoch + 30, st, tid, units_wait.WaitFor(0, epoch))
    assert got["cause"]["kind"] == "wait_timeout" and got["next"] == _wait_after(tid, epoch)


def test_a_stop_in_the_same_second_as_the_last_event_ends_the_wait(repo, st, capsys, monkeypatch):
    # 工程の始まりの直後（同じ秒の中）に止まった単位も、今の作業の止まりとして返す
    tid = _new(capsys)
    epoch = _after_last_event(st, tid, 0.3)
    _stopped(_round(st, tid, STOPPED_UNIT, "k-stop"), "k-stop", "resolved", "incomplete", epoch)
    with store.run_lock(st, tid):
        got = _wait(monkeypatch, epoch + 1, st, tid, 0)
    assert got["cause"]["kind"] == "incomplete"


def test_a_stop_from_before_the_last_event_does_not_end_the_wait(repo, st, capsys, monkeypatch):
    # 前の作業で止まり、その後に工程を打ち直した単位（止まりの時刻がステートマシンの最後の事象より前）は待ちを終えない
    tid = _new(capsys)
    epoch = _after_last_event(st, tid, -60)
    _stopped(_round(st, tid, STOPPED_UNIT, "k-stop"), "k-stop", "resolved", "incomplete", epoch)
    with store.run_lock(st, tid):
        got = _wait(monkeypatch, epoch + 60, st, tid, 0)
    assert got["cause"]["kind"] == "wait_timeout" and got["next"] == result.command(run.TOOL, "wait", tid)
    assert [(u["branch"], u["state"], u["step"], u["elapsed"]) for u in got["items"]] == [(STOPPED_UNIT, "stopped", "resolved", 60.0)]
    result.emit(got)


def test_a_round_resumed_in_place_is_not_a_stop(repo, st, capsys, monkeypatch):
    # 止まった回を同じ保存先で打ち直すと run.json のキーが変わり、前の止まりの結果は今の回のものでなくなる
    tid = _new(capsys)
    epoch = _after_last_event(st, tid, 60)
    path = _round(st, tid, STOPPED_UNIT, "k-stop")
    _stopped(path, "k-stop", "resolved", "incomplete", epoch)
    (path / "run.json").write_text(json.dumps({"key": "k-again"}), encoding="utf-8")
    _running(path, "review", epoch + 10)
    with store.run_lock(st, tid):
        got = _wait(monkeypatch, epoch + 40, st, tid, 0)
    assert got["cause"]["kind"] == "wait_timeout"
    assert [(u["state"], u["step"], u["elapsed"]) for u in got["items"]] == [("running", "review", 30.0)]


def test_the_latest_round_of_each_unit_is_read(repo, st, capsys, monkeypatch):
    tid = _new(capsys)
    epoch = _after_last_event(st, tid, 60)
    _stopped(_round(st, tid, STOPPED_UNIT, "k-1"), "k-1", "ci", "interrupted", epoch)
    _running(_round(st, tid, STOPPED_UNIT, "k-2", n=2), "push", epoch)
    with store.run_lock(st, tid):
        got = _wait(monkeypatch, epoch + 5, st, tid, 0)
    assert got["cause"]["kind"] == "wait_timeout"
    assert [(u["round"], u["state"], u["step"], u["elapsed"]) for u in got["items"]] == [(2, "running", "push", 5.0)]
    result.emit(got)  # 結果のコントラクトと ndf progress の結果のスキーマで確かめる（conftest の `_checked_emit`）


def test_a_stopped_conflict_resolution_is_the_state_of_its_unit(repo, st, capsys, monkeypatch):
    # 衝突を解く手順の保存先（<単位>/base-sync/<番号>）は別の単位にせず、元の単位の 1 行の今にする
    tid = _new(capsys)
    epoch = _after_last_event(st, tid, 60)
    _round(st, tid, STOPPED_UNIT, "k-unit")
    sync = _root(st, tid) / STOPPED_UNIT / "base-sync" / "1"
    sync.mkdir(parents=True)
    (sync / "run.json").write_text(json.dumps({"key": "k-sync"}), encoding="utf-8")
    _stopped(sync, "k-sync", "fix-base", "precondition", epoch)
    with store.run_lock(st, tid):
        got = _wait(monkeypatch, epoch + 10, st, tid, 0)
    assert got["cause"]["kind"] == "precondition"
    assert [(u["branch"], u["round"], u["state"], u["step"]) for u in got["items"]] == [(STOPPED_UNIT, 1, "stopped", "fix-base")]


def test_a_conflict_resolution_before_the_first_round_is_its_unit(repo, st, capsys, monkeypatch):
    # 最初の回より先に衝突を解く手順だけが走った単位も、元の単位のブランチで返す（再開のリクエストを工程が探す保存先に置く）
    tid = _new(capsys)
    epoch = _after_last_event(st, tid, 60)
    sync = _root(st, tid) / STOPPED_UNIT / "base-sync" / "1"
    sync.mkdir(parents=True)
    (sync / "run.json").write_text(json.dumps({"key": "k-sync"}), encoding="utf-8")
    _stopped(sync, "k-sync", "fix-base", "precondition", epoch)
    with store.run_lock(st, tid):
        got = _wait(monkeypatch, epoch + 10, st, tid, 0)
    assert [(u["branch"], u["round"], u["state"], u["step"]) for u in got["items"]] == [(STOPPED_UNIT, 0, "stopped", "fix-base")]
    result.emit(got)


def test_the_wait_switches_to_the_units_of_a_later_step(tmp_path):
    # 待つ間に工程やステップが変われば、単位の読み取り先も替える
    first, later = tmp_path / "a" / "units", tmp_path / "b" / "units"
    roots = iter([first, later])
    watch = units_wait.UnitsWatch(lambda: next(roots), 0.0)
    watch.poll()
    path = later / STOPPED_UNIT / "1"
    path.mkdir(parents=True)
    (path / "run.json").write_text(json.dumps({"key": "k"}), encoding="utf-8")
    _stopped(path, "k", "ci", "incomplete", 100.0)
    assert [u.branch for u in watch.poll()] == [STOPPED_UNIT]


def test_a_marker_left_by_a_finished_work_is_not_used(tmp_path, monkeypatch):
    # 次の作業の起動の間に残った前の作業の目印は、今のステップとして使わない（古い作業先へ再開のリクエストを書かない）
    units_wait.mark_current(tmp_path, tmp_path / "implement" / "implement-g0")
    assert units_wait.current_root(tmp_path) == tmp_path / "implement" / "implement-g0" / "units"
    monkeypatch.setattr(units_wait.process_group, "group_alive", lambda pgid: False)
    assert units_wait.current_root(tmp_path) is None


def test_unchanged_rounds_are_not_read_again(repo, st, capsys, monkeypatch):
    tid = _new(capsys)
    epoch = _after_last_event(st, tid, -60)
    _stopped(_round(st, tid, STOPPED_UNIT, "k-stop"), "k-stop", "resolved", "incomplete", epoch)
    calls: list[Path] = []
    real = units_wait.round_now
    monkeypatch.setattr(units_wait, "round_now", lambda path: calls.append(path) or real(path))
    reader = units_wait.UnitsReader(_root(st, tid))
    assert reader() == reader()
    assert len(calls) == 1


def _mark(st, tid: str) -> None:
    """工程がステップを始めるときの目印を書く（前の起動の ID を消す。単位を流す処理の受け付け `Requests.open` はこの後）。"""
    units_wait.mark_current(run.work_root(st.root, tid), _root(st, tid).parent)


def _no_requests(st, tid: str) -> bool:
    """どの起動へのリクエストも残っていない（起動ごとの保存先の下にファイルが無い）。"""
    return not any(p.is_file() for p in (_root(st, tid) / units_wait.RESUME_DIR).rglob("*"))


def _resume(monkeypatch, st, tid: str, branch: str = STOPPED_UNIT, stopped_at: float = 0.0, mark: bool = True) -> dict:
    monkeypatch.setattr(units_wait, "wall", lambda: 0.0)
    if mark:
        _mark(st, tid)
    argv = ["resume", tid, "--unit", branch, "--stopped-at", repr(stopped_at), "--after", "5"]
    return run.COMMANDS["resume"](run.parser().parse_args(argv), Path("."), st)


def test_resume_hands_a_stopped_unit_to_the_running_stage(repo, st, capsys, monkeypatch):
    tid = _new(capsys)
    path = _round(st, tid, STOPPED_UNIT, "k-stop")
    _stopped(path, "k-stop", "resolved", "incomplete", _after_last_event(st, tid, 60))
    _mark(st, tid)
    requests = units_wait.Requests(_root(st, tid), {"k": STOPPED_UNIT})
    requests.open()  # 工程の単位を流す処理の起動
    with store.run_lock(st, tid):
        got = _resume(monkeypatch, st, tid, stopped_at=_stopped_at(path), mark=False)
    assert got["status"] == "ok" and got["next"] == _wait_after(tid, 5)
    # リクエストは単位の保存先に置き、動いている工程の単位を流す処理が、自分の起動と今の止まりに照らして消費する
    assert requests.take(["k"]) == ["k"]
    # 受けたリクエストは受領の記録として残り、受け付けを終えると消える
    requests.close()
    assert _no_requests(st, tid)
    result.emit(got)


def test_a_resume_written_while_the_stage_is_relaunched_is_not_accepted(repo, st, capsys, monkeypatch):
    # 目印を読んだ後に工程が打ち直されると、前の起動の保存先へ書いたリクエストは誰も受けない。消して ok を返さない
    tid = _new(capsys)
    path = _round(st, tid, STOPPED_UNIT, "k-stop")
    _stopped(path, "k-stop", "resolved", "incomplete", _after_last_event(st, tid, 60))
    _mark(st, tid)
    earlier = units_wait.Requests(_root(st, tid), {"k": STOPPED_UNIT})
    earlier.open()
    real = units_wait.write_resume_request
    later = units_wait.Requests(_root(st, tid), {"k": STOPPED_UNIT})

    def relaunched(*args):
        real(*args)
        later.open()  # 書いた直後に次の起動が始まる

    monkeypatch.setattr(units_wait, "write_resume_request", relaunched)
    with store.run_lock(st, tid):
        got = _resume(monkeypatch, st, tid, stopped_at=_stopped_at(path), mark=False)
    assert got["cause"]["kind"] == "precondition" and got["next"] == _wait_after(tid, 5)
    assert _no_requests(st, tid)
    assert earlier.take(["k"]) == []


def test_a_resume_after_the_stage_stops_taking_requests_is_not_accepted(repo, st, capsys, monkeypatch):
    # 単位を流す処理が受け付けを終えると起動の ID は消える。受け付けの終わりと重なった resume は ok を返さず、書いたリクエストも残さない
    tid = _new(capsys)
    path = _round(st, tid, STOPPED_UNIT, "k-stop")
    _stopped(path, "k-stop", "resolved", "incomplete", _after_last_event(st, tid, 60))
    _mark(st, tid)
    requests = units_wait.Requests(_root(st, tid), {"k": STOPPED_UNIT})
    requests.open()
    real = units_wait.write_resume_request

    def closing(*args):
        real(*args)
        requests.close()  # 書いた直後に受け付けを終える

    monkeypatch.setattr(units_wait, "write_resume_request", closing)
    with store.run_lock(st, tid):
        got = _resume(monkeypatch, st, tid, stopped_at=_stopped_at(path), mark=False)
    assert got["cause"]["kind"] == "precondition"
    assert units_wait.published_launch(_root(st, tid)) is None and _no_requests(st, tid)


def test_a_resume_whose_launch_dir_was_cleaned_while_writing_returns_a_stop(repo, st, capsys, monkeypatch):
    # 書く間に受け付けを終えた工程が起動の保存先を片付けても（一時ファイルの保存先を作れない）、理由と次の wait を返す
    tid = _new(capsys)
    path = _round(st, tid, STOPPED_UNIT, "k-stop")
    _stopped(path, "k-stop", "resolved", "incomplete", _after_last_event(st, tid, 60))
    _mark(st, tid)
    units_wait.Requests(_root(st, tid), {"k": STOPPED_UNIT}).open()

    def cleaned(*args):
        raise FileNotFoundError(2, "No such file or directory")

    monkeypatch.setattr(units_wait, "write_resume_request", cleaned)
    with store.run_lock(st, tid):
        got = _resume(monkeypatch, st, tid, stopped_at=_stopped_at(path), mark=False)
    assert got["cause"]["kind"] == "precondition" and got["next"] == _wait_after(tid, 5)


def test_an_old_resume_that_fails_keeps_the_request_for_the_next_launch(repo, st, capsys, monkeypatch):
    # 打ち直し前の resume が書いた後の照らし合わせで断っても、その間に打ち直し後の resume が置いたリクエストは消さない
    tid = _new(capsys)
    path = _round(st, tid, STOPPED_UNIT, "k-stop")
    _stopped(path, "k-stop", "resolved", "incomplete", _after_last_event(st, tid, 60))
    _mark(st, tid)
    units_wait.Requests(_root(st, tid), {"k": STOPPED_UNIT}).open()
    real = units_wait.write_resume_request
    later = units_wait.Requests(_root(st, tid), {"k": STOPPED_UNIT})

    def relaunched(*args):
        real(*args)
        monkeypatch.setattr(units_wait, "write_resume_request", real)
        later.open()  # 次の起動が始まり、その起動へ向けた resume が先に受理される
        assert _resume(monkeypatch, st, tid, stopped_at=_stopped_at(path), mark=False)["status"] == "ok"

    monkeypatch.setattr(units_wait, "write_resume_request", relaunched)
    with store.run_lock(st, tid):
        got = _resume(monkeypatch, st, tid, stopped_at=_stopped_at(path), mark=False)
    assert got["cause"]["kind"] == "precondition"
    assert later.take(["k"]) == ["k"]


def test_resume_is_not_accepted_until_the_relaunched_stage_takes_requests(repo, st, capsys, monkeypatch):
    # 打ち直した工程が目印を書き直した後、単位を流す処理が受け付けを始める前は、前の起動の ID で受けない
    tid = _new(capsys)
    path = _round(st, tid, STOPPED_UNIT, "k-stop")
    _stopped(path, "k-stop", "resolved", "incomplete", _after_last_event(st, tid, 60))
    _mark(st, tid)
    units_wait.Requests(_root(st, tid), {"k": STOPPED_UNIT}).open()
    with store.run_lock(st, tid):
        got = _resume(monkeypatch, st, tid, stopped_at=_stopped_at(path))  # 打ち直した工程が目印を書き直す
    assert got["cause"]["kind"] == "precondition" and "まだ単位の再開を受け付けていない" in got["cause"]["detail"]
    assert _no_requests(st, tid)


def test_an_old_resume_command_does_not_resume_a_later_stop(repo, st, capsys, monkeypatch):
    # 前の止まりの再開のコマンドを打ち直しても、同じ単位の後の止まりは再開しない（書く側も受ける側も今の止まりと照らす）
    tid = _new(capsys)
    path = _round(st, tid, STOPPED_UNIT, "k-stop")
    _stopped(path, "k-stop", "resolved", "incomplete", _after_last_event(st, tid, 60))
    old = _stopped_at(path)
    _routed(path, durable.run_name("k-stop"), old + 30, "resolved", "conductor", "incomplete")
    with store.run_lock(st, tid):
        got = _resume(monkeypatch, st, tid, stopped_at=old)
    assert got["cause"]["kind"] == "precondition" and _no_requests(st, tid)
    requests = units_wait.Requests(_root(st, tid), {"k": STOPPED_UNIT})
    _requested(st, tid, requests, old)
    assert requests.take(["k"]) == []
    assert _no_requests(st, tid)


def _request_text(launch: str, call: str, stopped_at: float, branch: str = STOPPED_UNIT) -> str:
    """`resume` が書くものと同じ形のリクエストの中身。"""
    return json.dumps({"at": 0, "stopped_at": stopped_at, "launch": launch, "branch": branch, "call": call})


def _requested(st, tid: str, requests: units_wait.Requests, stopped_at: float, call: str = "c" * 32) -> Path:
    """起動 `requests` への、止まった単位の再開のリクエストを置く（`resume` が書くものと同じ形）。"""
    path = units_wait.resume_request(_root(st, tid), requests.launch, STOPPED_UNIT, call)
    units_wait.write_resume_request(_root(st, tid), requests.launch, path.name, _request_text(requests.launch, call, stopped_at))
    return path


def test_only_the_request_for_the_current_stop_is_marked_taken(repo, st, capsys, monkeypatch):
    # 同じ単位へ、古い止まりと今の止まりの再開のリクエストが重なっても、受領の記録を残すのは今の止まりのものだけである
    tid = _new(capsys)
    path = _round(st, tid, STOPPED_UNIT, "k-stop")
    _stopped(path, "k-stop", "resolved", "incomplete", _after_last_event(st, tid, 60))
    requests = units_wait.Requests(_root(st, tid), {"k": STOPPED_UNIT})
    requests.open()
    old = _requested(st, tid, requests, _stopped_at(path) - 30, call="a" * 32)
    new = _requested(st, tid, requests, _stopped_at(path), call="b" * 32)
    assert requests.take(["k"]) == ["k"]
    taken = new.parent / units_wait.TAKEN_DIR
    assert (taken / new.name).is_file() and not (taken / old.name).exists() and not old.exists()
    # 受け取った記録は、次の読み取りで並べない
    assert requests.take(["k"]) == []


def test_closing_removes_the_requests_of_the_launch_unless_it_stopped_resuming(repo, st, capsys, monkeypatch):
    # 受け付けを終えると、その起動のリクエストの保存先を消す。単位を始め直さなくなった後（利用上限など）は、受けたまま読まなかった
    # リクエストを残し、次の起動へ引き継ぐ（次の起動が止まった単位を始め、保存先を消す）
    tid = _new(capsys)
    path = _round(st, tid, STOPPED_UNIT, "k-stop")
    _stopped(path, "k-stop", "resolved", "incomplete", _after_last_event(st, tid, 60))
    done = units_wait.Requests(_root(st, tid), {"k": STOPPED_UNIT})
    done.open()
    _requested(st, tid, done, _stopped_at(path))
    done.close()
    assert _no_requests(st, tid) and units_wait.published_launch(_root(st, tid)) is None
    halted = units_wait.Requests(_root(st, tid), {"k": STOPPED_UNIT})
    halted.open()
    kept = _requested(st, tid, halted, _stopped_at(path))
    halted.halt()
    halted.close()
    assert kept.is_file()
    units_wait.Requests(_root(st, tid), {"k": STOPPED_UNIT}).open()
    assert _no_requests(st, tid) and not (_root(st, tid) / units_wait.RESUME_DIR / halted.launch).exists()


def test_a_launch_that_ended_without_closing_is_cleaned_by_the_next_launch(repo, st, capsys, monkeypatch):
    # 工程が強制終了して受け付けを終えられなくても、前の起動のリクエストの保存先は次の起動が受け付けを始めるときに消す
    tid = _new(capsys)
    path = _round(st, tid, STOPPED_UNIT, "k-stop")
    _stopped(path, "k-stop", "resolved", "incomplete", _after_last_event(st, tid, 60))
    killed = units_wait.Requests(_root(st, tid), {"k": STOPPED_UNIT})
    killed.open()
    _requested(st, tid, killed, _stopped_at(path))
    later = units_wait.Requests(_root(st, tid), {"k": STOPPED_UNIT})
    later.open()
    assert _no_requests(st, tid) and units_wait.published_launch(_root(st, tid)) == later.launch


def test_a_request_written_before_suspending_is_still_taken(repo, st, capsys, monkeypatch):
    # 受け付けを閉じる前に書き終えたリクエストは、閉じた後の最後の読み取りが受ける（受け付けの終わりと読み取りの終わりは一体）
    tid = _new(capsys)
    path = _round(st, tid, STOPPED_UNIT, "k-stop")
    _stopped(path, "k-stop", "resolved", "incomplete", _after_last_event(st, tid, 60))
    requests = units_wait.Requests(_root(st, tid), {"k": STOPPED_UNIT})
    requests.open()
    _requested(st, tid, requests, _stopped_at(path))
    requests.suspend()
    assert units_wait.published_launch(_root(st, tid)) is None
    assert requests.take(["k"]) == ["k"]
    requests.reopen()
    assert units_wait.published_launch(_root(st, tid)) == requests.launch


def test_cleaning_the_requests_does_not_follow_links_nor_remove_unknown_names(repo, st, capsys, monkeypatch, tmp_path):
    # 保存先のリンクはたどらず、起動の ID とリクエストの形でない名前（利用者が置いたファイル）は消さない
    tid = _new(capsys)
    root = _root(st, tid)
    outside = tmp_path / "outside"
    (outside / ("a" * 32)).mkdir(parents=True)
    kept = outside / ("a" * 32) / f"{'0' * 16}.{'1' * 32}.json"
    kept.write_text("{}", encoding="utf-8")
    root.mkdir(parents=True, exist_ok=True)
    (root / units_wait.RESUME_DIR).symlink_to(outside)
    units_wait.Requests(root, {}).open()
    assert kept.is_file()
    (root / units_wait.RESUME_DIR).unlink()
    stale = root / units_wait.RESUME_DIR / ("b" * 32)
    stale.mkdir(parents=True)
    key = units_wait._branch_key(STOPPED_UNIT)
    backup, request = stale / "backup.txt", stale / f"{key}.{'2' * 32}.json"
    backup.write_text("x", encoding="utf-8")
    request.write_text(_request_text("b" * 32, "2" * 32, 1.0), encoding="utf-8")
    # 同じ形の名前でも、中身が名前と保存先に合わないもの（利用者が保存したリクエストのコピー）は消さない
    copy = stale / f"{key}.{'4' * 32}.json"
    copy.write_text(request.read_text(encoding="utf-8"), encoding="utf-8")
    other = root / units_wait.RESUME_DIR / "notes"
    other.mkdir()
    (other / f"{'0' * 16}.{'3' * 32}.json").write_text("{}", encoding="utf-8")
    units_wait.Requests(root, {}).open()
    assert backup.is_file() and not request.exists() and copy.is_file() and (other / f"{'0' * 16}.{'3' * 32}.json").is_file()


def test_requests_in_a_launch_directory_others_can_write_are_not_removed(repo, st, capsys, monkeypatch):
    # 起動の保存先にほかの利用者が名前を作れる（書き込める）なら、中の記録を工程を流す利用者の権限で消さない
    tid = _new(capsys)
    root = _root(st, tid)
    shared = root / units_wait.RESUME_DIR / ("b" * 32)
    shared.mkdir(parents=True)
    request = shared / f"{units_wait._branch_key(STOPPED_UNIT)}.{'2' * 32}.json"
    request.write_text(_request_text("b" * 32, "2" * 32, 1.0), encoding="utf-8")
    shared.chmod(0o777)
    units_wait.Requests(root, {}).open()
    assert request.is_file()


def test_a_resume_is_not_written_through_a_link_the_stage_does_not_read(repo, st, capsys, monkeypatch, tmp_path):
    # 再開のリクエストの保存先がリンクなら、工程が読まない場所へ書いて ok を返さない
    tid = _new(capsys)
    path = _round(st, tid, STOPPED_UNIT, "k-stop")
    _stopped(path, "k-stop", "resolved", "incomplete", _after_last_event(st, tid, 60))
    _mark(st, tid)
    requests = units_wait.Requests(_root(st, tid), {"k": STOPPED_UNIT})
    requests.open()
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    held = _root(st, tid) / units_wait.RESUME_DIR
    if held.exists():
        held.rmdir()
    held.symlink_to(outside)
    with store.run_lock(st, tid):
        got = _resume(monkeypatch, st, tid, stopped_at=_stopped_at(path), mark=False)
    assert got["cause"]["kind"] == "precondition" and not any(outside.rglob("*"))


def test_a_launch_id_of_another_shape_is_not_used_as_a_path(repo, st, capsys, monkeypatch):
    # 起動の ID の記録が ID の形でなければ、受け付けていないとみなし、パスの要素に使わない
    tid = _new(capsys)
    root = _root(st, tid)
    root.mkdir(parents=True, exist_ok=True)
    for bad in ("../../outside", "/tmp/x", "A" * 32, ""):
        (root / units_wait.LAUNCH_FILE).write_text(bad + "\n", encoding="utf-8")
        assert units_wait.published_launch(root) is None


def test_a_refused_resume_keeps_the_request_of_another_call(repo, st, capsys, monkeypatch):
    # 同じ単位へ重ねて打った resume の一方が断っても、先に受けた resume のリクエストは消さず、最後の読み取りが受ける
    tid = _new(capsys)
    path = _round(st, tid, STOPPED_UNIT, "k-stop")
    _stopped(path, "k-stop", "resolved", "incomplete", _after_last_event(st, tid, 60))
    _mark(st, tid)
    requests = units_wait.Requests(_root(st, tid), {"k": STOPPED_UNIT})
    requests.open()
    with store.run_lock(st, tid):
        first = _resume(monkeypatch, st, tid, stopped_at=_stopped_at(path), mark=False)
    real = units_wait.write_resume_request

    def suspending(*args):
        real(*args)
        requests.suspend()  # 後の resume が書いた直後に受け付けを閉じる

    monkeypatch.setattr(units_wait, "write_resume_request", suspending)
    with store.run_lock(st, tid):
        second = _resume(monkeypatch, st, tid, stopped_at=_stopped_at(path), mark=False)
    assert first["status"] == "ok" and second["cause"]["kind"] == "precondition"
    assert requests.take(["k"]) == ["k"]


def test_a_request_taken_while_the_launch_id_is_gone_is_reported_as_taken(repo, st, capsys, monkeypatch):
    # 受け付けを閉じた後の最後の読み取りが受けたリクエストは、起動の ID が消えていても受けたと返す
    tid = _new(capsys)
    path = _round(st, tid, STOPPED_UNIT, "k-stop")
    _stopped(path, "k-stop", "resolved", "incomplete", _after_last_event(st, tid, 60))
    _mark(st, tid)
    requests = units_wait.Requests(_root(st, tid), {"k": STOPPED_UNIT})
    requests.open()
    real = units_wait.write_resume_request
    taken: list[list[str]] = []

    def last_call(*args):
        real(*args)
        requests.suspend()
        taken.append(requests.take(["k"]))  # 最後の読み取りが、ID を書き直す前に受ける

    monkeypatch.setattr(units_wait, "write_resume_request", last_call)
    with store.run_lock(st, tid):
        got = _resume(monkeypatch, st, tid, stopped_at=_stopped_at(path), mark=False)
    assert taken == [["k"]] and got["status"] == "ok"


def test_resume_is_refused_while_the_running_stage_takes_no_resume(repo, st, capsys, monkeypatch):
    # 動いている工程が利用上限などで単位を始め直さなくなった（目印がある）間は、受けずに理由と次の wait を返す
    tid = _new(capsys)
    path = _round(st, tid, STOPPED_UNIT, "k-stop")
    _stopped(path, "k-stop", "resolved", "incomplete", _after_last_event(st, tid, 60))
    units_wait.Requests(_root(st, tid), {}).halt()
    with store.run_lock(st, tid):
        got = _resume(monkeypatch, st, tid, stopped_at=_stopped_at(path))
    assert got["cause"]["kind"] == "precondition" and "利用上限" in got["cause"]["detail"]
    assert got["next"] == _wait_after(tid, 5)
    assert _no_requests(st, tid)


def test_a_usage_limit_stop_left_from_an_earlier_run_does_not_refuse_resume(repo, st, capsys, monkeypatch):
    # 前の実行で利用上限で止まった単位の記録が残っていても、今の工程が目印を書いていなければ、別の単位の再開を受ける
    tid = _new(capsys)
    epoch = _after_last_event(st, tid, 60)
    path = _round(st, tid, STOPPED_UNIT, "k-stop")
    _stopped(path, "k-stop", "resolved", "incomplete", epoch)
    _stopped(_round(st, tid, RUNNING_UNIT, "k-limit"), "k-limit", "impl", "usage_limit", epoch - 120)
    _mark(st, tid)
    units_wait.Requests(_root(st, tid), {"a": STOPPED_UNIT, "b": RUNNING_UNIT}).open()  # 工程の起動が前の目印を消す
    with store.run_lock(st, tid):
        got = _resume(monkeypatch, st, tid, stopped_at=_stopped_at(path), mark=False)
    assert got["status"] == "ok"


def test_only_the_stops_found_by_this_wait_are_marked_new(repo, st, capsys, monkeypatch):
    # 前の wait が返した止まりも単位の今として載るが、新たに見つけた止まりだけが new_stop を持つ
    tid = _new(capsys)
    epoch = _after_last_event(st, tid, 60)
    old = _round(st, tid, RUNNING_UNIT, "k-old")
    _stopped(old, "k-old", "ci", "incomplete", epoch)
    _stopped(_round(st, tid, STOPPED_UNIT, "k-new"), "k-new", "resolved", "incomplete", epoch + 30)
    with store.run_lock(st, tid):
        got = _wait(monkeypatch, epoch + 40, st, tid, units_wait.WaitFor(0, _stopped_at(old)))
    assert [(u["branch"], u["new_stop"]) for u in got["items"]] == [(RUNNING_UNIT, False), (STOPPED_UNIT, True)]
    result.emit(got)


def test_the_after_of_the_next_wait_keeps_the_stop_time_exactly(repo, st, capsys, monkeypatch):
    # 止まりの時刻を丸めて --after に渡すと、返した止まりがもう一度選ばれる
    stop = 1760000000.1234562
    argv = units_wait.wait_command("m", stop)["argv"]
    after = float(argv[argv.index("--after") + 1])
    assert after == stop
    unit = units_wait.UnitNow(STOPPED_UNIT, 1, None, units_wait.RoundNow("stopped", "ci", stop))
    assert units_wait.back_to_conductor([unit], after) == []


def test_resume_without_a_running_stage_points_to_the_stage_retry(repo, st, capsys, monkeypatch):
    tid = _new(capsys)
    path = _round(st, tid, STOPPED_UNIT, "k-stop")
    _stopped(path, "k-stop", "resolved", "incomplete", _after_last_event(st, tid, 60))
    got = _resume(monkeypatch, st, tid)
    assert got["cause"]["kind"] == "precondition" and got["next"] == result.command(run.TOOL, "next", tid)
    assert _no_requests(st, tid)


def test_resume_refuses_a_unit_that_is_not_stopped(repo, st, capsys, monkeypatch):
    tid = _new(capsys)
    path = _round(st, tid, RUNNING_UNIT, "k-run")
    _running(path, "ci", 0)
    with store.run_lock(st, tid):
        got = _resume(monkeypatch, st, tid, RUNNING_UNIT)
        unknown = _resume(monkeypatch, st, tid, "design/no-such-unit")
    assert got["cause"]["kind"] == "precondition" and "running" in got["cause"]["detail"]
    assert unknown["cause"]["kind"] == "precondition"
    assert _no_requests(st, tid)


def test_a_step_whose_child_on_this_host_ended_is_not_running(repo, st, capsys, monkeypatch):
    # プランが中断されて子のプロセスの記録だけが残ったステップは、動いているとみなさない
    tid = _new(capsys)
    path = _round(st, tid, RUNNING_UNIT, "k-run")
    _running(path, "ci", 0)
    record = path / "steps" / "ci.pid.json"
    record.write_text(json.dumps({"pid": 4242, "host": plan_steps.socket.gethostname(), "started": 0}), encoding="utf-8")
    monkeypatch.setattr(plan_steps.process_group, "group_alive", lambda pid: False)
    assert units_wait.round_now(path) == units_wait.IDLE
    monkeypatch.setattr(plan_steps.process_group, "group_alive", lambda pid: pid == 4242)
    assert units_wait.round_now(path) == units_wait.RoundNow("running", "ci", 0.0)


# --- 待ちの上限の秒の中の混雑の吸収（#5550 の条件 5） -------------------------------------------------


def _busy() -> store.StoreBusy:
    return store.StoreBusy("ステートマシンの DB の書き込みが 30 秒を超えて待った: database is locked")


def _busy_on(monkeypatch, nth: int) -> list[int]:
    """`store.read` の `nth` 回目（1 始まり）だけ混雑させる。呼ばれた回数を返すリストに積む。"""
    real, calls = store.read, []

    def flaky(st, body, deadline=None):
        calls.append(len(calls) + 1)
        if len(calls) == nth:
            raise _busy()
        return real(st, body, deadline)

    monkeypatch.setattr(store, "read", flaky)
    return calls


def test_progress_wait_goes_on_after_a_busy_read_before_the_loop(repo, st, capsys, monkeypatch):
    """既定の `after` を求める読みが 1 回混雑しても、次の読みで待ちを続け、通常の結果を返す。"""
    tid = _new(capsys)
    calls = _busy_on(monkeypatch, 1)
    slept: list[float] = []
    out = run.wait(st, tid, 60, sleep=slept.append)
    assert out["status"] != "stopped" or out["cause"]["kind"] != "store_busy", out
    assert len(calls) >= 3 and slept == [limits.value(run.WAIT_POLL, "interval")]


def test_progress_wait_goes_on_after_a_busy_read_after_the_loop(repo, st, capsys, monkeypatch):
    tid = _new(capsys)
    expected = run.wait(st, tid, units_wait.WaitFor(60, after=0.0), sleep=lambda _s: None)
    _busy_on(monkeypatch, 1)
    slept: list[float] = []
    out = run.wait(st, tid, units_wait.WaitFor(60, after=0.0), sleep=slept.append)
    assert out == expected and len(slept) == 1


def test_progress_wait_goes_on_after_a_busy_phase_read(repo, st, capsys, monkeypatch):
    tid = _new(capsys)
    peeks = iter([_busy(), None])
    called: list[int] = []

    def peek(*_a):
        called.append(1)
        got = next(peeks)
        if isinstance(got, Exception):
            raise got
        return got

    monkeypatch.setattr(run.run_view, "peek_phase", peek)
    slept: list[float] = []
    out = run.wait(st, tid, units_wait.WaitFor(60, after=0.0), sleep=slept.append)
    assert out["status"] != "stopped" or out["cause"]["kind"] != "store_busy", out
    assert len(called) == 2 and len(slept) == 1


def test_progress_wait_reads_the_phase_once_when_there_is_no_hold(repo, st, capsys, monkeypatch):
    """フェーズの境ではない・待ちが無い（`None`）は読めた結果で、読み直さない。"""
    tid = _new(capsys)
    called: list[int] = []
    monkeypatch.setattr(run.run_view, "peek_phase", lambda *_a: called.append(1))
    slept: list[float] = []
    run.wait(st, tid, units_wait.WaitFor(60, after=0.0), sleep=slept.append)
    assert called == [1] and slept == []


def test_progress_wait_with_timeout_zero_does_not_absorb_a_busy_read(repo, st, capsys, monkeypatch):
    tid = _new(capsys)
    _busy_on(monkeypatch, 1)
    with pytest.raises(store.StoreBusy):
        run.wait(st, tid, 0, sleep=lambda _s: pytest.fail("吸収して眠った"))
