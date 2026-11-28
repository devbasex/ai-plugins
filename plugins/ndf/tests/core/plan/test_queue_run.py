"""サブコマンド `plan queue` の本体（`queue_run.run`）を同じプロセスで流す: 波の分け方・並列の上限・承認ゲート・`--resume`。"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from ndf.cli import ndf_command
from ndf.core import durable, durable_locks
from ndf.core.plan import model, queue_run, runner


# --- 現状固定テスト: `queue_run.run` を同じプロセスで流す（子の `ndf plan next` を偽の Popen に置き換える） ---


class _FakeChildren:
    """子のプロセスの代わり。起動と読み取りの順を `log` に残し、プラン名ごとに決めた結果を返す。"""

    def __init__(self, outputs: dict[str, object]):
        self.outputs = outputs
        self.log: list[tuple[str, str]] = []
        self.args: dict[str, list[str]] = {}
        self.cwds: dict[str, object] = {}
        self.envs: dict[str, dict] = {}

    def __call__(self, args, cwd=None, env=None, **_kw):
        name = Path(args[args.index("next") + 1]).stem
        self.log.append(("start", name))
        self.args[name] = list(args)
        self.cwds[name] = cwd
        self.envs[name] = env
        return _FakeProc(self, name)


class _FakeProc:
    """結果が dict なら 1 行の JSON を、(stdout, stderr, 終了コード) の組ならそのまま返す。"""

    def __init__(self, owner: _FakeChildren, name: str):
        self.owner = owner
        self.name = name
        self.returncode = 0

    def communicate(self):
        self.owner.log.append(("read", self.name))
        out = self.owner.outputs[self.name]
        if isinstance(out, tuple):
            self.returncode = out[2]
            return out[0], out[1]
        return json.dumps(out) + "\n", ""


def _entry(tmp_path: Path, name: str, start=None, **raw) -> queue_run.Entry:
    plan = model.parse({"name": name, "steps": [{"id": "s", "run": ["true"]}], **raw})
    return queue_run.Entry(tmp_path / f"{name}.json", plan, start)


def _ok(**kw) -> dict:
    return {"status": "ok", "summary": "done", "items": [], **kw}


def _stopped(kind: str, step: str = "s") -> dict:
    return {"status": "stopped", "summary": "落ちた", "cause": {"kind": kind}, "items": [{"kind": "plan", "step": step}]}


@pytest.fixture
def children(monkeypatch):
    def install(outputs):
        fake = _FakeChildren(outputs)
        monkeypatch.setattr(queue_run.subprocess, "Popen", fake)
        return fake

    return install


def _queue_rows(qdir: Path) -> dict:
    return json.loads((qdir / queue_run.QUEUE_FILE).read_text(encoding="utf-8"))["plans"]


def _write_rows(qdir: Path, rows: dict) -> None:
    qdir.mkdir()
    (qdir / queue_run.QUEUE_FILE).write_text(json.dumps({"plans": rows}), encoding="utf-8")


def test_run_returns_outcomes_in_queue_order_and_records_each_plan(tmp_path, children):
    fake = children({"a": _ok(items=[{"kind": "pr", "number": 3}]), "b": _ok(), "c": _ok()})
    a, b, c = (_entry(tmp_path, n, touches=[f"{n}.py"]) for n in "abc")
    qdir = tmp_path / "q"
    outs = queue_run.run([[a, b], [c]], qdir, tmp_path, queue_run.QueueOptions())
    assert [(o.name, o.status, o.prs) for o in outs] == [("a", "ok", (3,)), ("b", "ok", ()), ("c", "ok", ())]
    assert fake.log == [("start", "a"), ("start", "b"), ("read", "a"), ("read", "b"), ("start", "c"), ("read", "c")]
    assert fake.cwds == {"a": tmp_path, "b": tmp_path, "c": tmp_path}
    assert _queue_rows(qdir) == {
        "a": {"status": "ok", "kind": None, "prs": [3], "release": False},
        "b": {"status": "ok", "kind": None, "prs": [], "release": False},
        "c": {"status": "ok", "kind": None, "prs": [], "release": False},
    }


def test_run_puts_overlapping_plans_of_a_stage_into_separate_waves(tmp_path, children):
    fake = children({"a": _ok(), "b": _ok()})
    a, b = _entry(tmp_path, "a", touches=["x.py"]), _entry(tmp_path, "b", touches=["x.py"])
    queue_run.run([[a, b]], tmp_path / "q", tmp_path, queue_run.QueueOptions())
    assert fake.log == [("start", "a"), ("read", "a"), ("start", "b"), ("read", "b")]


def test_run_launches_at_most_max_parallel_plans_at_once(tmp_path, children):
    """スロットの 3 本がそろって起動するまで子を終わらせない（子の即時完了と起動の順の競合で落ちない）。"""
    full = threading.Event()
    fake = children({n: _ok() for n in "abcd"})
    real = _FakeProc.communicate

    def held(self):
        if sum(event == "start" for event, _ in self.owner.log) >= 3:
            full.set()
        assert full.wait(5)
        return real(self)

    plans = [_entry(tmp_path, n, touches=[f"{n}.py"]) for n in "abcd"]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(_FakeProc, "communicate", held)
        outs = queue_run.run([plans], tmp_path / "q", tmp_path, queue_run.QueueOptions(max_parallel=3))
    assert [o.name for o in outs] == list("abcd")
    assert fake.log[:3] == [("start", n) for n in "abc"]
    running, peak = 0, 0
    for event, _name in fake.log:
        running += 1 if event == "start" else -1
        peak = max(peak, running)
    assert peak == 3
    assert fake.log.index(("start", "d")) > min(fake.log.index(("read", n)) for n in "abc")


def test_run_starts_the_next_plan_when_one_finishes_without_waiting_for_the_rest(tmp_path, children):
    """空いたスロットへ次のプランを起動する（長引く 1 本が終わるのを待たない）。"""
    release = threading.Event()
    fake = children({n: _ok() for n in "abc"})
    real = _FakeProc.communicate

    def slow_a(self):
        if self.name == "a":
            assert release.wait(5)
        if self.name == "c":
            release.set()
        return real(self)

    plans = [_entry(tmp_path, n, touches=[f"{n}.py"]) for n in "abc"]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(_FakeProc, "communicate", slow_a)
        outs = queue_run.run([plans], tmp_path / "q", tmp_path, queue_run.QueueOptions(max_parallel=2))
    assert [o.status for o in outs] == ["ok", "ok", "ok"]
    assert ("start", "c") in fake.log


def test_resume_line_keeps_the_max_parallel(tmp_path):
    a = _entry(tmp_path, "a", touches=["a.py"])
    args = queue_run.again_args([[a]], tmp_path / "q", max_parallel=3)
    assert args[args.index("--max") + 1] == "3"


def test_run_puts_plans_needing_a_prior_stage_into_one_wave(tmp_path, children):
    fake = children({"a": _ok(), "b": _ok(), "c": _ok()})
    a = _entry(tmp_path, "a", touches=["a.py"])
    b = _entry(tmp_path, "b", touches=["b.py"], needs=["a"])
    c = _entry(tmp_path, "c", touches=["c.py"], needs=["a"])
    queue_run.run([[a], [b, c]], tmp_path / "q", tmp_path, queue_run.QueueOptions())
    assert fake.log == [("start", "a"), ("read", "a"), ("start", "b"), ("start", "c"), ("read", "b"), ("read", "c")]


def test_run_does_not_launch_a_stage_after_a_stopped_stage(tmp_path, children):
    fake = children({"a": _stopped("check_failed"), "b": _ok()})
    a, b = _entry(tmp_path, "a", touches=["a.py"]), _entry(tmp_path, "b", touches=["b.py"])
    qdir = tmp_path / "q"
    outs = queue_run.run([[a], [b]], qdir, tmp_path, queue_run.QueueOptions())
    assert [(o.name, o.status, o.kind, o.step) for o in outs] == [("a", "stopped", "check_failed", "s"), ("b", None, None, None)]
    assert outs[1].detail == "前のステップのプランが完了でない: a（stopped）"
    assert ("start", "b") not in fake.log
    assert set(_queue_rows(qdir)) == {"a"}


def test_run_lets_a_gate_accepting_stage_run_after_a_gate(tmp_path, children):
    gate = {"status": "gate", "summary": "待つ", "items": [{"kind": "pr", "number": 7}], "routes": {"approve": None}}
    fake = children({"a": gate, "b": _ok()})
    a = _entry(tmp_path, "a", touches=["a.py"])
    b = _entry(tmp_path, "b", touches=["b.py"], accepts_gate=True)
    outs = queue_run.run([[a], [b]], tmp_path / "q", tmp_path, queue_run.QueueOptions())
    assert [(o.name, o.status) for o in outs] == [("a", "gate"), ("b", "ok")]
    assert outs[0].routes == {"approve": None}
    assert ("start", "b") in fake.log


def test_run_stops_a_plan_whose_needs_did_not_finish(tmp_path, children):
    fake = children({"a": _stopped("check_failed"), "b": _ok()})
    a = _entry(tmp_path, "a", touches=["a.py"])
    b = _entry(tmp_path, "b", touches=["b.py"], needs=["a"])
    qdir = tmp_path / "q"
    outs = queue_run.run([[a, b]], qdir, tmp_path, queue_run.QueueOptions())
    assert [(o.name, o.status, o.kind) for o in outs] == [("a", "stopped", "check_failed"), ("b", "stopped", "precondition")]
    assert outs[1].detail == "前提のプランが完了でない: a（stopped）"
    assert ("start", "b") not in fake.log
    assert _queue_rows(qdir)["b"] == {"status": "stopped", "kind": "precondition", "prs": [], "release": False}


def test_run_fills_queue_prs_from_the_prior_stage(tmp_path, children):
    fake = children({"a": _ok(items=[{"kind": "pr", "number": 12}, {"kind": "pr", "number": 11}]), "r": _ok(), "b": _ok()})
    a = _entry(tmp_path, "a", touches=["a.py"])
    r = _entry(tmp_path, "r", touches=["r.py"], release=True)
    b = _entry(tmp_path, "b", touches=["b.py"], steps=[{"id": "s", "run": ["echo", "{queue_prs}"]}])
    outs = queue_run.run([[a, r], [b]], tmp_path / "q", tmp_path, queue_run.QueueOptions())
    assert [o.status for o in outs] == ["ok", "ok", "ok"]
    assert fake.args["b"][-3:] == ["--set", "queue_prs=11 12", "--rerun-stopped"]
    assert fake.args["a"] == [*ndf_command("plan", "next", str(tmp_path / "a.json")), "--rerun-stopped"]
    assert fake.envs["a"] is None  # 環境は呼び出し元のまま（src を PYTHONPATH へ入れない。#4029）


def test_run_stops_a_queue_prs_plan_without_prs(tmp_path, children):
    fake = children({"a": _ok(), "b": _ok()})
    a = _entry(tmp_path, "a", touches=["a.py"])
    b = _entry(tmp_path, "b", touches=["b.py"], steps=[{"id": "s", "run": ["echo", "{queue_prs}"]}])
    outs = queue_run.run([[a], [b]], tmp_path / "q", tmp_path, queue_run.QueueOptions())
    assert (outs[1].status, outs[1].kind) == ("stopped", "input_missing")
    assert ("start", "b") not in fake.log


def test_run_reports_a_child_without_a_result_json(tmp_path, children):
    children({"a": ("not json\n", "boom\nlast line\n", 3), "b": ("", "", 5)})
    a, b = _entry(tmp_path, "a", touches=["a.py"]), _entry(tmp_path, "b", touches=["b.py"])
    outs = queue_run.run([[a, b]], tmp_path / "q", tmp_path, queue_run.QueueOptions())
    assert [(o.status, o.kind) for o in outs] == [("stopped", "bad_report"), ("stopped", "bad_report")]
    assert outs[0].detail == "a が結果 JSON を返さなかった: last line"
    assert outs[1].detail == "b が結果 JSON を返さなかった: 終了コード 5"


def test_run_masks_secrets_in_the_stderr_of_a_child_without_a_result_json(tmp_path, children, monkeypatch):
    monkeypatch.setenv("NDF_TEST_TOKEN", "s3cr3t-value-123")
    children({"a": ("", "connect failed: s3cr3t-value-123\n", 3)})
    outs = queue_run.run([[_entry(tmp_path, "a", touches=["a.py"])]], tmp_path / "q", tmp_path, queue_run.QueueOptions())
    assert outs[0].detail == "a が結果 JSON を返さなかった: connect failed: [REDACTED]"


def test_run_with_resume_keeps_finished_plans_and_reruns_the_rest(tmp_path, children):
    qdir = tmp_path / "q"
    _write_rows(
        qdir,
        {
            "a": {"status": "ok", "kind": None, "prs": [4], "release": False},
            "b": {"status": "stopped", "kind": "check_failed", "prs": [], "release": False},
            "c": {"status": "ok", "kind": None, "prs": [], "release": False},
        },
    )
    fake = children({"b": _ok(), "c": _ok()})
    a = _entry(tmp_path, "a", touches=["a.py"])
    b = _entry(tmp_path, "b", touches=["b.py"])
    c = _entry(tmp_path, "c", "s", touches=["c.py"])
    outs = queue_run.run([[a, b, c]], qdir, tmp_path, queue_run.QueueOptions(resume=True))
    assert [(o.name, o.status) for o in outs] == [("a", "ok"), ("b", "ok"), ("c", "ok")]
    assert (outs[0].detail, outs[0].prs) == ("前の回で完了した", (4,))
    assert [n for kind, n in fake.log if kind == "start"] == ["b", "c"]
    assert fake.args["c"][-3:] == ["--from", "s", "--rerun-stopped"]


def test_run_without_resume_ignores_the_record(tmp_path, children):
    qdir = tmp_path / "q"
    _write_rows(qdir, {"a": {"status": "ok", "kind": None, "prs": [], "release": False}})
    fake = children({"a": _ok()})
    queue_run.run([[_entry(tmp_path, "a", touches=["a.py"])]], qdir, tmp_path, queue_run.QueueOptions())
    assert fake.log == [("start", "a"), ("read", "a")]


def test_run_with_fresh_passes_fresh_to_each_child(tmp_path, children):
    """`queue --fresh` は子の `ndf plan next` へ `--fresh` を渡す。無ければ渡さない（#1592）。"""
    fake = children({"a": _ok()})
    queue_run.run([[_entry(tmp_path, "a", touches=["a.py"])]], tmp_path / "q", tmp_path, queue_run.QueueOptions(fresh=True))
    assert fake.args["a"][-1] == "--fresh"
    queue_run.run([[_entry(tmp_path, "a", touches=["a.py"])]], tmp_path / "q2", tmp_path, queue_run.QueueOptions())
    assert "--fresh" not in fake.args["a"]


# --- 同じステップで 2 回止まったプランを流し直さない（#2468） ---


def _stop_rows(step: str = "s", count: int = 2) -> dict:
    return {"status": "stopped", "kind": "check_failed", "prs": [], "release": False, "stop": {"step": step, "count": count}}


def test_run_records_the_stop_count_of_the_same_step(tmp_path, children):
    qdir = tmp_path / "q"
    a = _entry(tmp_path, "a", touches=["a.py"])
    children({"a": _stopped("check_failed", "s")})
    queue_run.run([[a]], qdir, tmp_path, queue_run.QueueOptions())
    assert _queue_rows(qdir)["a"]["stop"] == {"step": "s", "count": 1}
    queue_run.run([[a]], qdir, tmp_path, queue_run.QueueOptions(resume=True))
    assert _queue_rows(qdir)["a"]["stop"] == {"step": "s", "count": 2}
    children({"a": _ok()})
    queue_run.run([[a]], qdir, tmp_path, queue_run.QueueOptions(resume=True, retry=("a",)))
    assert "stop" not in _queue_rows(qdir)["a"]


def test_run_with_resume_does_not_launch_a_plan_stopped_twice_on_a_step(tmp_path, children):
    qdir = tmp_path / "q"
    _write_rows(qdir, {"a": _stop_rows("s", 2)})
    fake = children({"a": _ok()})
    a = _entry(tmp_path, "a", start="other", steps=[{"id": "s", "run": ["true"]}, {"id": "other", "run": ["true"]}], touches=["a.py"])
    outs = queue_run.run([[a]], qdir, tmp_path, queue_run.QueueOptions(resume=True))
    assert fake.log == []
    assert (outs[0].status, outs[0].kind, outs[0].step) == ("stopped", "repeated_stop", "s")
    assert "--retry" in outs[0].detail
    assert _queue_rows(qdir)["a"]["stop"] == {"step": "s", "count": 2}
    result = queue_run.queue_result("plan", outs, [[a]], qdir)
    assert result["cause"]["kind"] == "repeated_stop"
    assert "a=s" in str(result["next"])
    assert "--retry" not in str(result["next"])


def test_run_with_retry_launches_only_the_named_plan_and_clears_its_count(tmp_path, children):
    qdir = tmp_path / "q"
    _write_rows(qdir, {"a": _stop_rows("s", 2), "b": _stop_rows("s", 2)})
    fake = children({"a": _ok(), "b": _ok()})
    a = _entry(tmp_path, "a", touches=["a.py"])
    b = _entry(tmp_path, "b", touches=["b.py"])
    outs = queue_run.run([[a, b]], qdir, tmp_path, queue_run.QueueOptions(resume=True, retry=("a",)))
    assert [n for kind, n in fake.log if kind == "start"] == ["a"]
    assert [(o.name, o.status, o.kind) for o in outs] == [("a", "ok", None), ("b", "stopped", "repeated_stop")]


def test_queue_result_items_carry_the_cause_of_each_stopped_plan(tmp_path, children):
    """止まったプランごとに停止理由を items に載せる。先頭でないプランの `repeated_stop` も結果から分かる（r1-7）。"""
    qdir = tmp_path / "q"
    _write_rows(qdir, {"b": _stop_rows("s", 2)})
    children({"a": _stopped("check_failed", "s")})
    a = _entry(tmp_path, "a", touches=["a.py"])
    b = _entry(tmp_path, "b", touches=["b.py"])
    outs = queue_run.run([[a, b]], qdir, tmp_path, queue_run.QueueOptions(resume=True))
    result = json.loads(json.dumps(queue_run.queue_result("plan", outs, [[a, b]], qdir)))
    assert result["cause"]["kind"] == "check_failed"
    assert [i.get("cause", {}).get("kind") for i in result["items"]] == ["check_failed", "repeated_stop"]


def _store_plan_run(tmp_path: Path, entry: queue_run.Entry, key: str, out: dict) -> str:
    """プランの状態の保存先に、最後の回 `key` の記録と結果のバックアップを書く。回の id を返す。"""
    sdir = runner.resolve_state_dir(entry.path, None, entry.plan, tmp_path)
    sdir.mkdir(parents=True, exist_ok=True)
    (sdir / runner.RUN_FILE).write_text(json.dumps({"key": key, "name": entry.plan.name}), encoding="utf-8")
    run = durable.run_name(key)
    path = runner.result_path(sdir, run)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({**out, "run_id": run}), encoding="utf-8")
    return run


def test_resume_counts_a_stop_of_a_run_answered_outside_the_queue(tmp_path, children):
    """承認ゲートで待った回が routes の回答の後に止まれば、再開は子を起動する前にその停止を数える（r1-1・r1-2）。"""
    qdir = tmp_path / "q"
    a = _entry(tmp_path, "a", touches=["a.py"])
    _write_rows(qdir, {"a": {"status": "gate", "kind": None, "prs": [], "release": False, "stop": {"step": "s", "count": 1, "run": "r0"}}})
    run = _store_plan_run(tmp_path, a, "K", _stopped("check_failed", "s"))
    fake = children({"a": _ok()})
    outs = queue_run.run([[a]], qdir, tmp_path, queue_run.QueueOptions(resume=True))
    assert fake.log == []
    assert (outs[0].status, outs[0].kind) == ("stopped", "repeated_stop")
    assert _queue_rows(qdir)["a"]["stop"] == {"step": "s", "count": 2, "run": run}


def test_resume_takes_the_finished_result_of_the_run_the_queue_waited_for(tmp_path, children):
    """キューが待った回が routes の回答で完了していれば、再開はそのプランを流し直さず完了として後段へ進む（r1-3・r1-4）。"""
    qdir = tmp_path / "q"
    a = _entry(tmp_path, "a", touches=["a.py"])
    b = _entry(tmp_path, "b", touches=["b.py"])
    run = durable.run_name("K")
    _write_rows(qdir, {"a": {"status": "gate", "kind": None, "prs": [], "release": False, "run": run}})
    _store_plan_run(tmp_path, a, "K", _ok(items=[{"kind": "pr", "number": 5}]))
    fake = children({"a": _ok(), "b": _ok()})
    outs = queue_run.run([[a], [b]], qdir, tmp_path, queue_run.QueueOptions(resume=True))
    assert [n for kind, n in fake.log if kind == "start"] == ["b"]
    assert [(o.name, o.status) for o in outs] == [("a", "ok"), ("b", "ok")]
    assert _queue_rows(qdir)["a"]["prs"] == [5]


def test_resume_does_not_take_a_finished_run_the_queue_did_not_wait_for(tmp_path, children):
    """キューが待っていない回の完了は読まず、プランを流す。"""
    qdir = tmp_path / "q"
    a = _entry(tmp_path, "a", touches=["a.py"])
    _write_rows(qdir, {"a": {"status": "gate", "kind": None, "prs": [], "release": False, "run": "another"}})
    _store_plan_run(tmp_path, a, "K", _ok())
    fake = children({"a": _ok()})
    queue_run.run([[a]], qdir, tmp_path, queue_run.QueueOptions(resume=True))
    assert [n for kind, n in fake.log if kind == "start"] == ["a"]


def test_retry_does_not_count_the_cleared_stop_again(tmp_path, children):
    """`--retry` で消した停止は、プランの状態の保存先に残る同じ回の停止を再開で読んでも数え直さない。"""
    qdir = tmp_path / "q"
    a = _entry(tmp_path, "a", touches=["a.py"])
    run = durable.run_name("K")
    _write_rows(qdir, {"a": {**_stop_rows("s", 2), "stop": {"step": "s", "count": 2, "run": run}}})
    _store_plan_run(tmp_path, a, "K", _stopped("check_failed", "s"))
    children({"a": {**_stopped("check_failed", "s"), "run_id": "r2"}})
    queue_run.run([[a]], qdir, tmp_path, queue_run.QueueOptions(resume=True, retry=("a",)))
    assert _queue_rows(qdir)["a"]["stop"] == {"step": "s", "count": 1, "run": "r2"}


class _Peek(dict):
    """子 `b` の結果を読むときに、`queue.json` の中身を写しておく出力の表。"""

    def __init__(self, qdir: Path, outputs: dict):
        super().__init__(outputs)
        self.qdir = qdir
        self.seen: dict = {}

    def __getitem__(self, name):
        if name == "b" and (self.qdir / queue_run.QUEUE_FILE).exists():
            self.seen = _queue_rows(self.qdir)
        return super().__getitem__(name)


@pytest.mark.parametrize("size", [None, 1])
def test_run_records_each_child_when_it_is_read(tmp_path, children, size):
    """組のほかの子を待つ間も、先に回収した子の結果は `queue.json` に書いてある（中断しても停止を数え漏らさない。r1-2）。"""
    qdir = tmp_path / "q"
    outputs = _Peek(qdir, {"a": {**_stopped("check_failed", "s"), "run_id": "r1"}, "b": _ok()})
    children(outputs)
    a = _entry(tmp_path, "a", touches=["a.py"])
    b = _entry(tmp_path, "b", touches=["b.py"])
    queue_run.run([[a, b]], qdir, tmp_path, queue_run.QueueOptions(max_parallel=size))
    assert outputs.seen["a"]["stop"] == {"step": "s", "count": 1, "run": "r1"}


def test_run_without_resume_clears_every_count_including_unlaunched_plans(tmp_path, children):
    qdir = tmp_path / "q"
    _write_rows(qdir, {"a": _stop_rows("s", 1), "z": _stop_rows("s", 2)})
    children({"a": _stopped("input_missing", "s")})
    queue_run.run([[_entry(tmp_path, "a", touches=["a.py"])]], qdir, tmp_path, queue_run.QueueOptions())
    rows = _queue_rows(qdir)
    assert rows["z"]["stop"] == {"step": "s", "count": 0}
    assert rows["a"]["stop"] == {"step": "s", "count": 1}


def test_run_does_not_launch_a_stage_after_a_repeated_stop(tmp_path, children):
    qdir = tmp_path / "q"
    _write_rows(qdir, {"a": _stop_rows("s", 2)})
    fake = children({"a": _ok(), "b": _ok()})
    a = _entry(tmp_path, "a", touches=["a.py"])
    b = _entry(tmp_path, "b", touches=["b.py"])
    outs = queue_run.run([[a], [b]], qdir, tmp_path, queue_run.QueueOptions(resume=True))
    assert fake.log == []
    assert outs[1].status is None


def test_run_does_not_count_the_same_child_run_twice(tmp_path, children):
    """子が同じ回の停止の結果を返し直しても、回数を重ねない（同じキューの打ち直しで上限に達しない）。"""
    qdir = tmp_path / "q"
    a = _entry(tmp_path, "a", touches=["a.py"])
    children({"a": {**_stopped("check_failed", "s"), "run_id": "r0"}})
    queue_run.run([[a]], qdir, tmp_path, queue_run.QueueOptions())
    queue_run.run([[a]], qdir, tmp_path, queue_run.QueueOptions(resume=True))
    assert _queue_rows(qdir)["a"]["stop"] == {"step": "s", "count": 1, "run": "r0"}


def test_run_passes_rerun_stopped_and_not_fresh_to_each_child(tmp_path, children):
    """子へは常に --rerun-stopped を渡す（停止して終わった回だけを子のロックの中で新しい回にする）。--retry は --fresh を渡さない。"""
    qdir = tmp_path / "q"
    _write_rows(qdir, {"a": _stop_rows("s", 2)})
    fake = children({"a": _ok()})
    a = _entry(tmp_path, "a", start="s", touches=["a.py"])
    queue_run.run([[a]], qdir, tmp_path, queue_run.QueueOptions(resume=True, retry=("a",)))
    assert "--rerun-stopped" in fake.args["a"]
    assert "--fresh" not in fake.args["a"]


def test_retry_survives_a_run_that_did_not_launch_the_plan(tmp_path, children):
    """前段が承認ゲートで待って --retry のプランを起動しなかった回の後も、次の --resume で再指定なしに流す。"""
    qdir = tmp_path / "q"
    _write_rows(qdir, {"b": _stop_rows("s", 2)})
    a = _entry(tmp_path, "a", touches=["a.py"])
    b = _entry(tmp_path, "b", touches=["b.py"])
    fake = children({"a": {"status": "gate", "summary": "待つ", "items": []}, "b": _ok()})
    queue_run.run([[a], [b]], qdir, tmp_path, queue_run.QueueOptions(resume=True, retry=("b",)))
    assert [n for kind, n in fake.log if kind == "start"] == ["a"]
    fake = children({"a": _ok(), "b": _ok()})
    outs = queue_run.run([[a], [b]], qdir, tmp_path, queue_run.QueueOptions(resume=True))
    assert [n for kind, n in fake.log if kind == "start"] == ["a", "b"]
    assert outs[1].status == "ok"


def test_run_groups_launched_plans_without_the_refused_plan(tmp_path, children):
    """再開を拒んだプランとだけ触るファイルが重なるプランは、ほかのプランと同じ組で流す。拒んだプランを前提にするプランは流さない。"""
    qdir = tmp_path / "q"
    _write_rows(qdir, {"a": _stop_rows("s", 2)})
    fake = children({"b": _ok(), "c": _ok(), "d": _ok()})
    a = _entry(tmp_path, "a", touches=["x.py"])
    b = _entry(tmp_path, "b", touches=["x.py"])
    c = _entry(tmp_path, "c", touches=["y.py"])
    d = _entry(tmp_path, "d", touches=["z.py"], needs=["a"])
    outs = queue_run.run([[a, b, c, d]], qdir, tmp_path, queue_run.QueueOptions(resume=True))
    assert fake.log == [("start", "b"), ("start", "c"), ("read", "b"), ("read", "c")]
    assert [(o.name, o.status, o.kind) for o in outs] == [
        ("a", "stopped", "repeated_stop"),
        ("b", "ok", None),
        ("c", "ok", None),
        ("d", "stopped", "precondition"),
    ]


def test_run_groups_launched_plans_without_plans_needing_the_refused_plan(tmp_path, children):
    """拒んだプランを前提にして起動しないプラン（d）と触るファイルが重なるだけのプラン（b）も、最初の組で流す。"""
    qdir = tmp_path / "q"
    _write_rows(qdir, {"a": _stop_rows("s", 2)})
    fake = children({"b": _ok(), "c": _ok()})
    a = _entry(tmp_path, "a", touches=["x.py"])
    d = _entry(tmp_path, "d", touches=["y.py"], needs=["a"])
    b = _entry(tmp_path, "b", touches=["y.py"])
    c = _entry(tmp_path, "c", touches=["z.py"])
    outs = queue_run.run([[a, d, b, c]], qdir, tmp_path, queue_run.QueueOptions(resume=True))
    assert fake.log == [("start", "b"), ("start", "c"), ("read", "b"), ("read", "c")]
    assert [(o.name, o.kind) for o in outs] == [("a", "repeated_stop"), ("d", "precondition"), ("b", None), ("c", None)]


def test_queue_result_does_not_resume_from_a_step_missing_in_the_plan(tmp_path, children):
    """止まったステップを改名・削除したプランは、next の --from にそのステップを使わず、開始点の指定し直しを案内する。"""
    qdir = tmp_path / "q"
    _write_rows(qdir, {"a": _stop_rows("gone", 2)})
    children({})
    a = _entry(tmp_path, "a", touches=["a.py"])
    outs = queue_run.run([[a]], qdir, tmp_path, queue_run.QueueOptions(resume=True))
    assert "--from a=<現在の開始ステップ>" in outs[0].detail
    result = queue_run.queue_result("plan", outs, [[a]], qdir)
    assert "a=gone" not in str(result["next"])


def test_queue_result_keeps_a_given_start_missing_in_the_plan(tmp_path, children):
    """渡された開始点（gone）が今のプランに無ければ、next にも残す。next だけを打っても先頭から流さず、指定し直すまで止まる。"""
    qdir = tmp_path / "q"
    _write_rows(qdir, {"a": {"status": "stopped", "kind": "check_failed", "prs": [], "release": False}})
    fake = children({})
    a = _entry(tmp_path, "a", start="gone", touches=["a.py"])
    outs = queue_run.run([[a]], qdir, tmp_path, queue_run.QueueOptions(resume=True))
    result = queue_run.queue_result("plan", outs, [[a]], qdir)
    assert "a=gone" in str(result["next"])
    assert fake.log == []


def test_run_without_resume_keeps_the_stop_count_of_a_plan_with_a_stale_start(tmp_path, children):
    """`--resume` なしでも、開始点が今のプランに無いプランの停止回数は消さない（ほかのプランの回数は消す）。"""
    qdir = tmp_path / "q"
    _write_rows(qdir, {"a": _stop_rows("gone", 2), "b": _stop_rows("s", 1)})
    children({"b": _ok()})
    a = _entry(tmp_path, "a", start="gone", touches=["a.py"])
    b = _entry(tmp_path, "b", touches=["b.py"])
    queue_run.run([[a, b]], qdir, tmp_path, queue_run.QueueOptions())
    rows = _queue_rows(qdir)
    assert rows["a"]["stop"] == {"step": "gone", "count": 2}
    assert "stop" not in rows["b"]


def test_queue_result_items_carry_the_stopped_step_of_a_refused_plan(tmp_path, children):
    qdir = tmp_path / "q"
    _write_rows(qdir, {"a": _stop_rows("s", 2)})
    children({})
    a = _entry(tmp_path, "a", touches=["a.py"])
    outs = queue_run.run([[a]], qdir, tmp_path, queue_run.QueueOptions(resume=True))
    result = json.loads(json.dumps(queue_run.queue_result("plan", outs, [[a]], qdir)))
    assert result["items"][0]["step"] == "s"


def test_run_refuses_while_another_process_runs_the_same_queue(tmp_path, children):
    """同じキューの再開が重なっても、2 本目は子を起動せずに断る（停止の回数の上限を越えて流さない）。"""
    qdir = tmp_path / "q"
    fake = children({"a": _ok()})
    a = _entry(tmp_path, "a", touches=["a.py"])
    with durable_locks.file_run_lock(qdir / queue_run.QUEUE_LOCK, wait=False) as held:
        assert held is not None
        with pytest.raises(durable_locks.StoreInUse):
            queue_run.run([[a]], qdir, tmp_path, queue_run.QueueOptions(resume=True))
    assert fake.log == []


def test_run_keeps_a_finished_plan_needing_a_refused_plan(tmp_path, children):
    """拒んだプランを前提にしても、前の回で完了したプランは完了の記録と PR の番号を残す。"""
    qdir = tmp_path / "q"
    _write_rows(qdir, {"a": _stop_rows("s", 2), "d": {"status": "ok", "kind": None, "prs": [7], "release": False}})
    fake = children({})
    a = _entry(tmp_path, "a", touches=["a.py"])
    d = _entry(tmp_path, "d", touches=["d.py"], needs=["a"])
    outs = queue_run.run([[a, d]], qdir, tmp_path, queue_run.QueueOptions(resume=True))
    assert fake.log == []
    assert (outs[1].status, outs[1].prs) == ("ok", (7,))
    assert _queue_rows(qdir)["d"]["prs"] == [7]


def test_run_skips_only_the_plan_with_a_stale_start(tmp_path, children):
    """改名・削除したステップを --from に受けたプランだけを起動せず、回数を消さない。同じステップの独立したプランは流す。"""
    qdir = tmp_path / "q"
    _write_rows(qdir, {"a": _stop_rows("gone", 2)})
    fake = children({"b": _ok()})
    a = _entry(tmp_path, "a", start="gone", touches=["a.py"])
    b = _entry(tmp_path, "b", touches=["b.py"])
    outs = queue_run.run([[a, b]], qdir, tmp_path, queue_run.QueueOptions(resume=True, retry=("a",)))
    assert [n for kind, n in fake.log if kind == "start"] == ["b"]
    assert [(o.name, o.status, o.kind) for o in outs] == [("a", "stopped", "invalid"), ("b", "ok", None)]
    assert _queue_rows(qdir)["a"]["stop"] == {"step": "gone", "count": 2}
