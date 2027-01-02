"""`ndf run` の工程のテストとテストのスロット（#6374）: 検査の工程も AI と同じスロットで待ち、待った時間は AI の時間の上限に数えない。"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

import ndf
from ndf.adapters import claude
from ndf.contracts import limits
from ndf.domains.queue import run_progress
from ndf.domains.run import ai, children, order, pulse, slot_waits
from ndf.domains.run.ai import Failed
from ndf.domains.run.outside import Outside
from ndf.testing import command as slot_command
from ndf.testing import limits as limits_mod
from ndf.testing import machine, outside_load, slots, wait_marks
from ndf.testing.limits import Limits

NUMBER = 6374


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """runner が `fakerun`（呼ばれたらマーカーのファイルを書く）のプロジェクト。スロットは 1 本で、待たずに 1 度だけ取りに行く。"""
    root = tmp_path / "project"
    (root / ".ndf").mkdir(parents=True)
    suites = [{"name": "fake", "runner": "fakerun", "command": "fakerun ."}]
    (root / ".ndf" / "project.json").write_text(json.dumps({"test": {"suites": suites}}))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "fakerun"
    fake.write_text('#!/bin/sh\necho ran >> "$FAKERUN_OUT"\n')
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKERUN_OUT", str(tmp_path / "ran.txt"))
    monkeypatch.setenv(slots.SLOTS_DIR_ENV, str(tmp_path / "slots"))
    for name in (slots.HELD_ENV, slots.CI_ENV):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(limits_mod, "load_limits", lambda cwd, **_: Limits(1, 1, 0))
    return root


def test_check_step_test_and_ai_test_count_the_same_slot(project, tmp_path):
    outside = Outside(tmp_path, "o/r", "Read")
    # AI のテスト（`ndf test-slot run` が取るのと同じスロット）が持つ間、検査の工程のテストは流れない
    with slots.gate("fakerun .", project, options=slots.GateOptions(environ=dict(os.environ))):
        with pytest.raises(Failed) as stopped:
            outside.command("fakerun .", project, 30)
    assert stopped.value.transient  # 落ちた検査でなく、同じ工程を繰り返す一時的な失敗
    assert not (tmp_path / "ran.txt").exists()

    assert outside.command("fakerun .", project, 30) is None
    assert (tmp_path / "ran.txt").read_text() == "ran\n"


def test_check_step_runs_without_a_slot_when_the_slot_setting_is_broken(project, tmp_path, monkeypatch):
    def broken(cwd, **_):
        raise limits_mod.SlotConfigError("設定が読めない", ["x"])

    monkeypatch.setattr(limits_mod, "load_limits", broken)

    assert Outside(tmp_path, "o/r", "Read").command("fakerun .", project, 30) is None
    assert (tmp_path / "ran.txt").read_text() == "ran\n"


class _SlowAnswer:
    """1 回目の読みは期限切れ、2 回目に回答を返す claude の子。"""

    pid = returncode = 0
    stdin = stdout = stderr = None

    def __init__(self) -> None:
        self.reads = 0

    def communicate(self, sent=None, timeout=None):
        self.reads += 1
        if self.reads == 1:
            raise subprocess.TimeoutExpired("claude", timeout)
        return json.dumps({"result": "{}"}), ""


def test_time_waited_for_the_test_slot_does_not_time_the_ai_out(tmp_path, monkeypatch):
    stopped: list = []
    monkeypatch.setattr(claude.process_group, "stop_group", lambda proc, **_: stopped.append(proc))
    with children.owned_by_issue(tmp_path / "records", NUMBER), slot_waits.call_marks() as (env, paused):
        assert paused is not None
        with wait_marks.marking(env) as mark:  # AI のテストが 600 秒スロットを待った
            mark.done(600)
        assert paused() == pytest.approx(600)
        reply = claude._read_answer(_SlowAnswer(), "p", 0.0, None, paused)
    assert reply.ok and not stopped

    timed_out = claude._read_answer(_SlowAnswer(), "p", 0.0, None, None)  # 待ちを数えなければ時間切れ
    assert timed_out.failure is claude.Failure.TIMEOUT and stopped


def test_status_shows_waiting_for_a_test_only_while_the_test_waits(project, tmp_path):
    folder = tmp_path / "records"
    with children.owned_by_issue(folder, NUMBER), slot_waits.call_marks() as (env, _paused):
        with wait_marks.marking(env):
            with slots.gate("fakerun .", project, options=slots.GateOptions(environ=dict(os.environ))):
                got = slot_waits.waiting(folder, NUMBER)
            assert got is not None and got["kind"] == slot_waits.KIND
            assert order.waiting_text(got, datetime.now(timezone.utc)).startswith("テストのスロットの待機")
            assert str(project) in order.waiting_text(got, datetime.now(timezone.utc))  # スロットを使っている実行（#7737）
        assert slot_waits.waiting(folder, NUMBER) is None


@pytest.mark.parametrize("through", ["ai", "step"])
def test_status_says_that_the_outside_load_is_high_while_it_is_the_reason(project, tmp_path, monkeypatch, through):
    # AI が打つ検査（`ndf test-slot run`）も、検査の工程の検査も、外の負荷を理由に待つ間だけ、待つ理由にそう出る（#8210）
    folder, now = tmp_path / "records", [1000.0]
    shown: list[str] = []

    def sleep(seconds: float) -> None:
        now[0] += seconds
        found = slot_waits.waiting(folder, NUMBER)
        if found is not None:
            shown.append(order.waiting_text(found, datetime.now(timezone.utc)))

    clock = SimpleNamespace(time=lambda: now[0], monotonic=lambda: now[0], sleep=sleep)
    monkeypatch.setattr(slots, "time", clock)
    monkeypatch.setattr(outside_load, "time", clock)
    monkeypatch.setattr(machine, "cpu_count", lambda: 9)
    monkeypatch.setattr(machine, "cpu_use", lambda: {"machine": machine.CpuUse(9, now[0] * 8)})  # 9 コアのうち 8 コアが使われている
    monkeypatch.setattr(limits_mod, "load_limits", lambda cwd, **_: Limits(1, 1, 1800))
    monkeypatch.chdir(project)
    with children.owned_by_issue(folder, NUMBER), slot_waits.call_marks() as (env, _paused):
        if through == "ai":
            monkeypatch.setenv(wait_marks.ENV, env[wait_marks.ENV])
            assert slot_command.main(["run", "--", "fakerun ."]) == 0
        else:
            assert Outside(tmp_path, "o/r", "Read").command("fakerun .", project, 30) is None
        assert slot_waits.waiting(folder, NUMBER) is None
    assert slot_waits.OUTSIDE_TEXT in shown[-1] and shown[-1].startswith("テストのスロットの待機")


def test_folder_test_waiting_for_the_slot_is_not_judged_stalled(project, tmp_path, monkeypatch):
    # 記録が止まりの上限を超えて変わらなくても、子がスロットを待つ間は固まっていると読まない（#7784）
    folder, now, judged = tmp_path / "records", datetime.now(timezone.utc), []
    row = {"result": "running", "step": "build", "updated_at": (now - timedelta(days=1)).isoformat()}
    real_gate = slots.gate

    def looked_at_while_waiting(*args, **kwargs):
        judged.append(run_progress.stalled_reason({**row, "waiting": slot_waits.waiting(folder, NUMBER)}, now))
        return real_gate(*args, **kwargs)

    monkeypatch.setattr(slots, "gate", looked_at_while_waiting)
    monkeypatch.chdir(project)
    with children.owned_by_issue(folder, NUMBER), slot_waits.call_marks() as (env, _paused):
        monkeypatch.setenv(wait_marks.ENV, env[wait_marks.ENV])
        assert slot_command.main(["run", "--", "fakerun tests/unit"]) == 0

    assert judged == [None]
    assert run_progress.stalled_reason({**row, "waiting": None}, now)  # 待っていなければ固まっている


class _AiStep:
    """AI の工程の見張りと偽の時計。`idle_for` は時計を進めながら AI の動きを読み、`ndf supervisor` が見る止まりの理由を返す。"""

    START = datetime(2026, 1, 1, tzinfo=timezone.utc)
    beat: claude.Beat

    def __init__(self) -> None:
        self.elapsed = self.recorded = 0.0

    def moved(self) -> None:
        self.recorded = self.elapsed

    def idle_for(self, seconds: float) -> str | None:
        until = self.elapsed + seconds
        while self.elapsed < until:
            self.elapsed += self.beat.every
            self.beat.call()
        updated = self.START + timedelta(seconds=self.recorded)
        row = {"result": "running", "step": "build", "updated_at": updated.isoformat()}
        return run_progress.stalled_reason(row, self.START + timedelta(seconds=self.elapsed))


@pytest.fixture
def ai_step(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_AiStep]:
    step = _AiStep()
    monkeypatch.setattr(pulse, "clock", lambda: step.elapsed)
    with children.owned_by_issue(tmp_path / "records", NUMBER), slot_waits.call_marks() as (env, _), pulse.watch_step(step.moved):
        monkeypatch.setenv(wait_marks.ENV, env[wait_marks.ENV])
        beat = ai._talk_beat({"CLAUDE_CONFIG_DIR": str(tmp_path / "config")}, tmp_path)
        assert beat is not None
        step.beat = beat
        yield step


def test_ai_running_a_test_longer_than_the_stall_limit_is_not_judged_stalled(project, ai_step, monkeypatch):
    # AI が打つテストは Bash の終わりまで会話の記録を伸ばさない。子は動かさず、CPU 時間の進まないテストにする（#8087）
    judged, stall = [], limits.seconds(run_progress.STALL)

    def long_test(*_args):
        judged.append(ai_step.idle_for(stall * 2))
        return 0

    monkeypatch.setattr(slot_command, "_run_child", long_test)
    monkeypatch.chdir(project)

    assert slot_command.main(["run", "--", "fakerun tests/unit"]) == 0
    assert judged == [None]
    assert ai_step.idle_for(stall + 60)  # テストが終わった後に何も動かなければ、固まっている


def test_ai_without_a_test_or_a_talk_is_judged_stalled_at_the_limit(ai_step):
    stall = limits.seconds(run_progress.STALL)

    assert ai_step.idle_for(stall - ai_step.beat.every) is None
    assert ai_step.idle_for(ai_step.beat.every)


def test_a_test_whose_slot_owner_died_is_not_counted_as_movement(ai_step):
    # スロットを取って流している途中のプロセスを SIGKILL で落とす（待ち終わりは書いてあり、後始末は動かない）
    code = "from ndf.testing import wait_marks\nwith wait_marks.marking() as m:\n m.done(0)\n print('up', flush=True)\n input()"
    stall = limits.seconds(run_progress.STALL)
    env = {**os.environ, "PYTHONPATH": str(Path(ndf.__file__).parents[1])}
    with subprocess.Popen([sys.executable, "-c", code], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as owner:
        assert owner.stdout is not None and owner.stdout.readline() == "up\n"
        assert ai_step.idle_for(stall * 2) is None
        owner.send_signal(signal.SIGKILL)
    died = ai_step.elapsed

    assert ai_step.idle_for(stall)
    assert ai_step.recorded <= died


def test_a_mark_left_by_a_dead_process_is_neither_waiting_nor_paused(tmp_path):
    # 待っていたプロセスが落ちて待ち終わりを書けなくても、ロックが解けるので待ちとして数え続けない
    place = slot_waits.marks_folder(tmp_path, NUMBER)
    place.mkdir(parents=True)
    (place / f"{wait_marks.PREFIX}1-dead.json").write_text(json.dumps({"start": 0.0}))

    assert wait_marks.paused_seconds(place) == 0.0
    assert slot_waits.waiting(tmp_path, NUMBER) is None


def test_ai_allowed_to_use_bash_is_launched_with_the_bash_hook_only():
    call = claude.ClaudeCall(system="s", permission=claude.Permission.TOOLS, tools="Read,Bash", settings=ai._test_gate("Read,Bash"))
    argv = claude.claude_args(call)

    settings = json.loads(argv[argv.index("--settings") + 1])
    assert list(settings["hooks"]) == ["PreToolUse"] and settings["hooks"]["PreToolUse"][0]["matcher"] == "Bash"
    assert argv[argv.index("--setting-sources") + 1] == ""  # ほかの設定とプラグインの hook は今までどおり読まない
    assert ai._test_gate("Read,Grep") is None


@pytest.mark.parametrize("tools, capped", [("Read,Bash", True), ("Read,Grep", False)])
def test_bash_output_is_capped_only_for_an_ai_allowed_to_use_bash(tmp_path, monkeypatch, tools, capped):
    seen = []

    def fake_call(args, prompt, seconds, cwd, options):
        seen.append((options.env.get(ai.OUTPUT_ENV), args[args.index("--system-prompt") + 1]))
        return claude.ClaudeReply(True, {"findings": []}, "", 0.1)

    monkeypatch.setattr(claude, "call_claude", fake_call)
    ai.call_ai("p", tmp_path, 1, "workflow/run/review.schema.json", ai.Launch(None, tools))
    limit = str(int(limits.value(ai.OUTPUT_LIMIT, "count")))
    [(env, system)] = seen
    assert (env, limit in system) == ((limit, True) if capped else (None, False))
