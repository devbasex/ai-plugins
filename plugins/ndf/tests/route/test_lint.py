"""`ndf route lint`（設定の静的解析の suite を push の前に打つ）と、同じ原因のキーに入る落ちた suite の名前（#5007）。

コマンドを起動する関数・時計・木の照会を差し替え、子のプロセスを起動せず、実際の時間を待たない。
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest

from ndf.core import route
from ndf.core.route import lint, lint_group, lint_pending, lint_secret, repeat
from ndf.testing import scoped


def stamp(work: SimpleNamespace) -> Path:
    """合格の記録のファイル（キーごとに 1 つ。無ければ存在しないパス）。"""
    found = sorted((work.logs / lint.STAMP_DIR).glob("*.json"))
    return found[0] if found else work.logs / lint.STAMP_DIR / "none.json"


class Clock:
    """差し替える時計。起動の関数が打った時間だけ進む。"""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class Script:
    """差し替えるコマンドの起動の関数。コマンドごとに、打つたびの終了コードか "timeout" を順に返す。"""

    def __init__(self, clock: Clock, outcomes: dict[str, list[Any]], took: float = 1.0) -> None:
        self.clock, self.outcomes, self.took = clock, {k: list(v) for k, v in outcomes.items()}, took
        self.calls: list[tuple[str, float, dict[str, Any]]] = []

    def __call__(self, command: str, cwd: Path, timeout: float, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        self.calls.append((command, timeout, kwargs))
        queue = self.outcomes.get(command, [0])
        outcome = queue.pop(0) if len(queue) > 1 else queue[0]
        if outcome == "timeout":
            self.clock.now += timeout
            raise subprocess.TimeoutExpired(command, timeout, output=f"out {command}\n")
        self.clock.now += self.took
        return subprocess.CompletedProcess(command, outcome, f"out {command}\n", "err\n")

    @property
    def commands(self) -> list[str]:
        return [c for c, _, _ in self.calls]


def suite(name: str, command: Optional[str] = None, kind: str = "lint") -> dict[str, str]:
    return {"name": name, "command": command or f"run-{name}", "kind": kind}


def configure(work: SimpleNamespace, suites: list[dict[str, str]], **test: Any) -> None:
    (work.root / ".ndf" / "project.json").write_text(json.dumps({"test": {"suites": suites, **test}}), encoding="utf-8")


def lint_result(status: str) -> dict[str, Any]:
    """前の回の `ndf route lint` が書いた結果。"""
    return {"tool": "route", "status": status, "summary": "s", "items": [], "metrics": {"lint": True}}


def run(work: SimpleNamespace, script: Script, capsys, last_result, probe=lambda _cwd: None):  # noqa: ANN001
    code = lint.cmd_lint(work.args, runner=script, clock=script.clock, probe=probe)
    return code, last_result(capsys.readouterr().out)


def test_runs_lint_suites_in_config_order_and_never_a_test_suite(work, capsys, last_result):
    configure(work, [suite("b"), suite("unit", kind="test"), suite("a"), {"name": "plain", "command": "plain"}])
    script = Script(Clock(), {})
    code, found = run(work, script, capsys, last_result)
    assert code == 0 and found["status"] == "ok"
    assert script.commands == ["run-b", "run-a"]
    assert [i["suite"] for i in found["items"]] == ["b", "a"]
    assert found["summary"].startswith(str(work.logs / "001"))
    assert json.loads(Path(work.args.result).read_text())["items"] == found["items"]


def test_adding_or_removing_a_suite_changes_what_is_run(work, capsys, last_result):
    configure(work, [suite("a")])
    one = Script(Clock(), {})
    _, found = run(work, one, capsys, last_result)
    configure(work, [suite("a"), suite("b")])
    two = Script(Clock(), {})
    _, grown = run(work, two, capsys, last_result)
    assert (len(found["items"]), len(grown["items"])) == (1, 2) and two.commands == ["run-a", "run-b"]
    configure(work, [suite("b")])
    last = Script(Clock(), {})
    run(work, last, capsys, last_result)
    assert last.commands == ["run-b"]


def test_no_lint_suite_is_ok_and_clears_the_cause_log(work, capsys, last_result):
    configure(work, [suite("unit", kind="test")])
    Path(work.args.causes_log).write_text('{"key": "x"}\n')
    script = Script(Clock(), {})
    code, found = run(work, script, capsys, last_result)
    assert code == 0 and found["status"] == "ok" and script.calls == []
    assert not Path(work.args.causes_log).exists()


def test_broken_settings_is_invalid(work, capsys, last_result):
    (work.root / ".ndf" / "project.json").write_text("{", encoding="utf-8")
    code, found = run(work, Script(Clock(), {}), capsys, last_result)
    assert found["status"] == "stopped" and found["cause"]["kind"] == "invalid" and code != 0


def test_a_failed_suite_stops_with_check_failed_and_keeps_its_output(work, capsys, last_result):
    configure(work, [suite("a"), suite("b")])
    code, found = run(work, Script(Clock(), {"run-a": [3]}), capsys, last_result)
    assert code != 0 and found["status"] == "stopped" and found["cause"]["kind"] == "check_failed"
    assert found["metrics"]["failed_suites"] == ["a"] and found["metrics"]["failed_tests"] == []
    assert "a" in found["summary"] and found["summary"].startswith(str(work.logs / "001"))
    assert "out run-a" in (work.logs / "001" / "01-a.log").read_text()
    # 次の回でも前の回の出力が残る
    run(work, Script(Clock(), {"run-a": [3]}), capsys, last_result)
    assert (work.logs / "001" / "01-a.log").exists() and (work.logs / "002" / "01-a.log").exists()


def test_exit_127_stops_as_missing_after_the_rest_still_run(work, capsys, last_result):
    """見つからないコマンドを飛ばして通ったことにしない（r1-6）。ほかの suite は打ち、名前を添えて止める。"""
    configure(work, [suite("a"), suite("b")])
    script = Script(Clock(), {"run-a": [127]})
    code, found = run(work, script, capsys, last_result)
    assert code != 0 and found["status"] == "stopped" and found["cause"]["kind"] == "deps_missing"
    assert script.commands == ["run-a", "run-b"] and "a" in found["summary"]
    first = found["items"][0]
    assert first["skipped"] is True and first["skipped_by"] == "not_found" and found["metrics"]["skipped_suites"] == ["a"]


def test_exit_127_of_an_advisory_suite_does_not_stop(work, capsys, last_result):
    configure(work, [suite("a"), suite("adv")], lint_advisory_suites=["adv"])
    code, found = run(work, Script(Clock(), {"run-adv": [127]}), capsys, last_result)
    assert code == 0 and found["status"] == "ok"


def test_a_timeout_is_retried_once_and_a_pass_on_retry_is_marked(work, capsys, last_result):
    configure(work, [suite("a"), suite("b")])
    script = Script(Clock(), {"run-a": ["timeout", 0]})
    code, found = run(work, script, capsys, last_result)
    assert code == 0 and script.commands == ["run-a", "run-b", "run-a"]
    assert found["items"][0]["retried"] is True and found["items"][0]["passed"] is True
    log = (work.logs / "001" / "01-a.log").read_text()
    assert "上限 120 秒を超えた" in log and log.count("out run-a") == 2  # 打ち直しは同じファイルの後ろへ足す


def test_two_timeouts_stop_with_check_timeout_and_never_a_third_try(work, capsys, last_result):
    configure(work, [suite("a")])
    script = Script(Clock(), {"run-a": ["timeout"]})
    code, found = run(work, script, capsys, last_result)
    assert script.commands == ["run-a", "run-a"]
    assert found["cause"]["kind"] == "check_timeout" and code != 0
    assert "test.lint_suite_seconds" in found["summary"] and "a" in found["summary"]
    item = found["items"][0]
    assert item["timed_out"] is True and "exit_code" not in item and item["retried"] is True
    assert found["metrics"]["timed_out_suites"] == ["a"]


def test_the_seconds_override_is_the_limit_passed_to_the_runner(work, capsys, last_result):
    configure(work, [suite("a")], lint_suite_seconds=300)
    script = Script(Clock(), {})
    run(work, script, capsys, last_result)
    assert script.calls[0][1] == 300.0


def test_default_limit_comes_from_the_limits_table(work, capsys, last_result):
    configure(work, [suite("a")])
    script = Script(Clock(), {})
    run(work, script, capsys, last_result)
    assert script.calls[0][1] == 120.0


def test_a_failing_advisory_suite_is_ok_and_listed(work, capsys, last_result):
    configure(work, [suite("a"), suite("adv")], lint_advisory_suites=["adv"])
    code, found = run(work, Script(Clock(), {"run-adv": [1]}), capsys, last_result)
    assert code == 0 and found["status"] == "ok"
    assert found["metrics"]["advisory_failed_suites"] == ["adv"] and "adv" in found["summary"]
    assert found["items"][1]["advisory"] is True
    assert found["metrics"]["failed_suites"] == []


def test_hard_suites_and_their_retry_run_before_an_advisory_suite_that_comes_first(work, capsys, last_result):
    configure(work, [suite("adv"), suite("a")], lint_advisory_suites=["adv"])
    script = Script(Clock(), {"run-a": ["timeout", 0]})
    run(work, script, capsys, last_result)
    assert script.commands == ["run-a", "run-a", "run-adv"]


def test_the_limit_shrinks_to_what_is_left_of_the_whole_step(work, monkeypatch, capsys, last_result):
    configure(work, [suite("a"), suite("b")])
    monkeypatch.setattr(lint, "step_budget", lambda: 150.0)
    script = Script(Clock(), {}, took=100.0)
    run(work, script, capsys, last_result)
    assert [c[1] for c in script.calls] == [120.0, 50.0]


def test_suites_left_when_the_budget_runs_out_stop_with_check_timeout(work, monkeypatch, capsys, last_result):
    configure(work, [suite("a"), suite("b"), suite("adv")], lint_advisory_suites=["adv"])
    monkeypatch.setattr(lint, "step_budget", lambda: 100.0)
    script = Script(Clock(), {}, took=100.0)
    code, found = run(work, script, capsys, last_result)
    assert script.commands == ["run-a"]
    assert found["cause"]["kind"] == "check_timeout" and found["metrics"]["unrun_suites"] == ["b"]
    assert "supervise.run-step" in found["summary"] and "test.lint_suite_seconds" not in found["summary"]


def test_an_advisory_suite_left_unrun_is_skipped_and_the_result_stays_ok(work, monkeypatch, capsys, last_result):
    configure(work, [suite("a"), suite("adv")], lint_advisory_suites=["adv"])
    monkeypatch.setattr(lint, "step_budget", lambda: 100.0)
    code, found = run(work, Script(Clock(), {}, took=100.0), capsys, last_result)
    assert code == 0 and found["status"] == "ok"
    assert found["items"][1]["skipped_by"] == "budget"


def test_a_timeout_under_a_shrunk_limit_points_at_the_whole_step_and_is_not_retried(work, monkeypatch, capsys, last_result):
    configure(work, [suite("a"), suite("b")])
    monkeypatch.setattr(lint, "step_budget", lambda: 150.0)
    script = Script(Clock(), {"run-b": ["timeout"]}, took=100.0)
    code, found = run(work, script, capsys, last_result)
    assert script.commands == ["run-a", "run-b"]
    assert found["cause"]["kind"] == "check_timeout" and found["metrics"]["unrun_suites"] == []
    assert "supervise.run-step" in found["summary"] and "test.lint_suite_seconds" not in found["summary"]
    assert found["items"][1]["capped"] is True


def test_a_timeout_that_cannot_be_retried_for_lack_of_time_points_at_the_whole_step(work, monkeypatch, capsys, last_result):
    configure(work, [suite("a")])
    monkeypatch.setattr(lint, "step_budget", lambda: 120.0)
    script = Script(Clock(), {"run-a": ["timeout"]})
    code, found = run(work, script, capsys, last_result)
    assert script.commands == ["run-a"] and found["cause"]["kind"] == "check_timeout"
    assert found["metrics"]["unretried_suites"] == ["a"]
    assert "supervise.run-step" in found["summary"] and "test.lint_suite_seconds" not in found["summary"]


def test_the_whole_step_is_counted_from_the_start_of_the_command(work, monkeypatch, capsys, last_result):
    configure(work, [suite("a")])
    monkeypatch.setattr(lint, "step_budget", lambda: 150.0)
    script = Script(Clock(), {})

    def slow_probe(_cwd: Path) -> None:
        script.clock.now += 50.0  # Git の照会に時間がかかった
        return None

    run(work, script, capsys, last_result, slow_probe)
    assert script.calls[0][1] == 100.0


def test_suites_sharing_a_name_are_refused(work, capsys, last_result):
    configure(work, [suite("a", "one"), suite("a", "two")])
    script = Script(Clock(), {})
    code, found = run(work, script, capsys, last_result)
    assert code != 0 and found["cause"]["kind"] == "invalid" and "a" in found["summary"] and script.calls == []


def test_secrets_are_hidden_in_the_log_the_result_and_the_stamp(work, capsys, last_result):
    token = "ghp_" + "A" * 36
    configure(work, [suite("a", f"check --token {token}")])
    code, found = run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t1")
    assert code == 0
    written = [
        (work.logs / "001" / "01-a.log").read_text(),
        (work.logs / "001" / "lint.json").read_text(),
        stamp(work).read_text(),
        Path(work.args.result).read_text(),
        json.dumps(found),
    ]
    assert all(token not in text for text in written)


def test_a_name_that_collides_after_replacement_gets_its_own_file(work, capsys, last_result):
    configure(work, [suite("web/lint"), suite("web_lint")])
    run(work, Script(Clock(), {}), capsys, last_result)
    assert {p.name for p in (work.logs / "001").glob("*.log")} == {"01-web_lint.log", "02-web_lint.log"}


def test_log_path_stays_inside_the_run_directory(tmp_path):
    for name in ("../x", ".hidden", "a\\b", "a\0b"):
        got = lint.log_path(tmp_path, 3, name)
        assert got.parent == tmp_path and got.name.startswith("03-") and "/" not in got.name[3:]
    assert not lint.log_path(tmp_path, 1, ".h").name[3:].startswith(".")


def test_the_same_content_is_not_run_again(work, capsys, last_result):
    configure(work, [suite("a"), suite("b")])
    probe = lambda _cwd: "tree1"  # noqa: E731
    first = Script(Clock(), {})
    run(work, first, capsys, last_result, probe)
    second = Script(Clock(), {})
    code, found = run(work, second, capsys, last_result, probe)
    assert code == 0 and second.calls == []
    assert found["metrics"]["reused"] is True and found["metrics"]["runs"] == 0 and found["items"] == []
    body = json.loads(stamp(work).read_text())
    assert set(body) == {"tree", "timeout", "suites", "env", "run_dir"}
    assert body["env"] == lint.env_policy(())  # 渡してよい追加の変数が無い設定


def test_a_different_tree_command_or_limit_runs_again(work, capsys, last_result):
    configure(work, [suite("a")])
    run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t1")
    again = Script(Clock(), {})
    run(work, again, capsys, last_result, lambda _c: "t2")
    assert again.commands == ["run-a"]
    configure(work, [suite("a", "other")])
    third = Script(Clock(), {})
    run(work, third, capsys, last_result, lambda _c: "t2")
    assert third.commands == ["other"]
    configure(work, [suite("a", "other")], lint_suite_seconds=30)
    fourth = Script(Clock(), {})
    run(work, fourth, capsys, last_result, lambda _c: "t2")
    assert fourth.commands == ["other"]


def test_uncommitted_changes_never_reuse_and_never_stamp(work, capsys, last_result):
    configure(work, [suite("a")])
    run(work, Script(Clock(), {}), capsys, last_result, lambda _c: None)
    again = Script(Clock(), {})
    run(work, again, capsys, last_result, lambda _c: None)
    assert again.commands == ["run-a"] and not stamp(work).exists()


def test_pass_reusable_matches_the_stamp_with_the_current_settings_and_tree(work, tmp_path, capsys, last_result):
    """PR 5191 の指摘 r3-6: 合格の記録は、今の設定と木のキーに合うときだけ使えると返し、キーの無い保存先にキーを作らない。"""
    configure(work, [suite("a")])
    run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t1")
    assert lint.pass_reusable(work.logs, work.root, probe=lambda _c: "t1")
    assert not lint.pass_reusable(work.logs, work.root, probe=lambda _c: "t2")
    configure(work, [suite("a", "other")])
    assert not lint.pass_reusable(work.logs, work.root, probe=lambda _c: "t1")
    empty = tmp_path / "none"
    assert not lint.pass_reusable(empty, work.root, probe=lambda _c: "t1") and not empty.exists()


def test_a_failed_run_keeps_the_stamp_of_another_key(work, capsys, last_result):
    """合格の記録はキーごとのファイルで、別の木の落ちた回は先の合格を消さない（別の PR の記録で消えない）。"""
    configure(work, [suite("a")])
    run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t1")
    kept = stamp(work)
    assert kept.exists()
    run(work, Script(Clock(), {"run-a": [1]}), capsys, last_result, lambda _c: "t2")
    assert kept.exists()
    again = Script(Clock(), {})
    run(work, again, capsys, last_result, lambda _c: "t1")
    assert again.calls == []


def test_a_suite_moved_back_to_blocking_is_not_reused_when_it_failed_or_was_never_run(work, monkeypatch, capsys, last_result):
    configure(work, [suite("a"), suite("adv")], lint_advisory_suites=["adv"])
    probe = lambda _c: "t1"  # noqa: E731
    run(work, Script(Clock(), {"run-adv": [1]}), capsys, last_result, probe)
    configure(work, [suite("a"), suite("adv")])
    again = Script(Clock(), {})
    run(work, again, capsys, last_result, probe)
    assert "run-adv" in again.commands
    # 期限で打たれなかった止めない suite
    configure(work, [suite("a"), suite("adv")], lint_advisory_suites=["adv"])
    monkeypatch.setattr(lint, "step_budget", lambda: 100.0)
    run(work, Script(Clock(), {}, took=100.0), capsys, last_result, lambda _c: "t3")
    configure(work, [suite("a"), suite("adv")])
    third = Script(Clock(), {})
    run(work, third, capsys, last_result, lambda _c: "t3")
    assert "run-adv" in third.commands


def test_a_run_with_a_missing_command_is_not_reused(work, capsys, last_result):
    configure(work, [suite("a"), suite("b")])
    probe = lambda _c: "t1"  # noqa: E731
    run(work, Script(Clock(), {"run-a": [127]}), capsys, last_result, probe)
    again = Script(Clock(), {})
    code, found = run(work, again, capsys, last_result, probe)
    assert again.commands == ["run-a", "run-b"] and found["metrics"]["reused"] is False


def test_a_reused_pass_still_lists_the_advisory_failures_of_the_run_it_points_at(work, capsys, last_result):
    configure(work, [suite("a"), suite("adv")], lint_advisory_suites=["adv"])
    probe = lambda _c: "t1"  # noqa: E731
    run(work, Script(Clock(), {"run-adv": [1]}), capsys, last_result, probe)
    code, found = run(work, Script(Clock(), {}), capsys, last_result, probe)
    assert found["metrics"]["reused"] is True and found["metrics"]["advisory_failed_suites"] == ["adv"]
    assert "adv" in found["summary"]


def test_a_reused_pass_lists_an_advisory_suite_that_timed_out(work, capsys, last_result):
    configure(work, [suite("a"), suite("adv")], lint_advisory_suites=["adv"])
    probe = lambda _c: "t1"  # noqa: E731
    run(work, Script(Clock(), {"run-adv": ["timeout"]}), capsys, last_result, probe)
    code, found = run(work, Script(Clock(), {}), capsys, last_result, probe)
    assert found["metrics"]["advisory_failed_suites"] == ["adv"]


def test_an_unreadable_stamp_runs_the_suites(work, capsys, last_result):
    configure(work, [suite("a")])
    run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t1")
    stamp(work).write_text("not json")
    script = Script(Clock(), {})
    run(work, script, capsys, last_result, lambda _c: "t1")
    assert script.commands == ["run-a"]


def test_a_pass_removes_the_other_run_directories_and_keeps_the_last_three_while_failing(work, capsys, last_result):
    configure(work, [suite("a")])
    for _ in range(4):
        run(work, Script(Clock(), {"run-a": [1]}), capsys, last_result)
    assert sorted(p.name for p in work.logs.iterdir() if p.is_dir() and p.name.isdigit()) == ["002", "003", "004"]
    code, found = run(work, Script(Clock(), {}), capsys, last_result)
    assert code == 0 and sorted(p.name for p in work.logs.iterdir() if p.is_dir() and p.name.isdigit()) == ["005"]


def test_a_pass_clears_the_cause_log_so_the_next_stop_counts_from_one(work, capsys, last_result):
    configure(work, [suite("a")])
    log = Path(work.args.causes_log)
    stopped, _ = run(work, Script(Clock(), {"run-a": [1]}), capsys, last_result)
    assert stopped != 0
    repeat.append_key(log, "k")
    repeat.append_key(log, "k")
    run(work, Script(Clock(), {}), capsys, last_result)
    assert not log.exists() and repeat.read_keys(log) == []


def test_the_test_slot_stopping_is_reported_with_its_cause_not_as_a_failed_suite(work, capsys, last_result):
    from ndf.testing import slots

    configure(work, [suite("a")])

    def runner(*_a: Any, **_k: Any) -> Any:
        raise slots.Stopped(slots.GAVE_UP, 30.0, None)

    code = lint.cmd_lint(work.args, runner=runner, clock=Clock(), probe=lambda _c: None)
    found = last_result(capsys.readouterr().out)
    assert code != 0 and found["status"] == "stopped" and found["cause"]["kind"] == "wait_timeout"


def test_an_unlaunchable_suite_is_a_precondition_stop(work, capsys, last_result):
    configure(work, [suite("a")])

    def runner(*_a: Any, **_k: Any) -> Any:
        raise FileNotFoundError(2, "No such file or directory", "/gone")

    assert lint.cmd_lint(work.args, runner=runner, clock=Clock(), probe=lambda _c: None) != 0
    found = last_result(capsys.readouterr().out)
    assert found["status"] == "stopped" and found["cause"]["kind"] == "precondition"


def test_a_cause_log_that_cannot_be_removed_stops_instead_of_saying_ok(work, capsys, last_result):
    configure(work, [suite("a")])
    Path(work.args.causes_log).mkdir()  # ファイルでないので消せない
    Path(work.args.result).parent.mkdir(parents=True)
    Path(work.args.result).write_text(json.dumps(lint_result("ok")))  # 前の回の結果
    code = lint.cmd_lint(work.args, runner=Script(Clock(), {}), clock=Clock(), probe=lambda _c: None)
    found = last_result(capsys.readouterr().out)
    assert code != 0 and found["cause"]["kind"] == "precondition"
    assert json.loads(Path(work.args.result).read_text())["status"] == "stopped"


def test_a_stamp_that_cannot_be_written_keeps_the_cause_log(work, monkeypatch, capsys, last_result):
    configure(work, [suite("a")])
    Path(work.args.causes_log).write_text('{"key": "x"}\n')
    beside = lint_pending.temp_for

    def full(path: Path) -> lint_pending.Pending:
        if path.parent.name == lint.STAMP_DIR:
            raise OSError(28, "No space left on device", str(path))
        return beside(path)

    monkeypatch.setattr(lint_pending, "temp_for", full)
    code, found = run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t1")
    assert code != 0 and found["cause"]["kind"] == "precondition"
    assert Path(work.args.causes_log).read_text() == '{"key": "x"}\n'


def test_a_result_that_cannot_be_saved_removes_the_stamp_and_keeps_the_cause_log(work, monkeypatch, capsys, last_result):
    configure(work, [suite("a")])
    Path(work.args.causes_log).write_text('{"key": "x"}\n')
    saved = lint._save_result

    def save(path: str, found: Any) -> None:
        if found.get("status") == "ok":
            raise OSError(28, "No space left on device", path)
        saved(path, found)

    monkeypatch.setattr(lint, "_save_result", save)
    code, found = run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t1")
    assert code != 0 and found["cause"]["kind"] == "precondition"
    assert not stamp(work).exists() and Path(work.args.causes_log).exists()
    assert json.loads(Path(work.args.result).read_text())["status"] == "stopped"


def test_the_pass_is_visible_only_after_the_cause_log_is_cleared(work, monkeypatch, capsys, last_result):
    configure(work, [suite("a")])
    seen: list[bool] = []
    cleared = lint.clear_causes

    def clear(path: Path, data: Optional[bytes]) -> None:
        seen.append(Path(work.args.result).exists() or stamp(work).exists())
        cleared(path, data)

    monkeypatch.setattr(lint, "clear_causes", clear)
    code, found = run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t1")
    assert code == 0 and seen == [False]
    assert json.loads(Path(work.args.result).read_text())["status"] == "ok" and stamp(work).exists()


def test_a_run_stopped_while_publishing_is_never_reused(work, monkeypatch, capsys, last_result):
    configure(work, [suite("a")])
    original = lint.clear_causes

    def stopped(_path: Path, _data: Optional[bytes]) -> None:
        raise SystemExit(143)  # 後処理の途中で外から止められた

    monkeypatch.setattr(lint, "clear_causes", stopped)
    with pytest.raises(SystemExit):
        run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t1")
    assert not Path(work.args.result).exists() and not stamp(work).exists()
    monkeypatch.setattr(lint, "clear_causes", original)
    again = Script(Clock(), {})
    run(work, again, capsys, last_result, lambda _c: "t1")
    assert again.commands == ["run-a"]


def test_a_pass_whose_cause_log_cannot_be_removed_keeps_old_runs_and_leaves_no_stamp(work, capsys, last_result):
    configure(work, [suite("a")])
    run(work, Script(Clock(), {"run-a": [1]}), capsys, last_result, lambda _c: "t1")
    Path(work.args.causes_log).unlink(missing_ok=True)
    Path(work.args.causes_log).mkdir()  # ファイルでないので消せない
    code, found = run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t2")
    assert code != 0 and found["cause"]["kind"] == "precondition"
    assert (work.logs / "001").exists() and not stamp(work).exists()


def test_the_subcommand_is_wired_with_three_required_options(work, capsys, last_result):
    assert route.main(["lint"]) != 0  # 引数の誤りは使い方の誤りとして終わる
    configure(work, [])
    a = work.args
    assert route.main(["lint", "--result", a.result, "--log-dir", a.log_dir, "--causes-log", a.causes_log]) == 0
    assert last_result(capsys.readouterr().out)["summary"] == "静的解析の suite が無い"


def test_tree_state_asks_git_for_the_tree_id():
    calls: list[tuple[str, ...]] = []

    class FakeGit:
        def __init__(self, cwd: Path) -> None:
            self.dirty: list[str] = []

        def status_paths(self) -> list[str]:
            return self.dirty

        def run(self, *args: str) -> str:
            calls.append(args)
            return "abc123\n"

    assert lint.tree_state(Path("."), git_of=FakeGit) == "abc123"
    assert calls == [("rev-parse", "HEAD^{tree}")]

    class Dirty(FakeGit):
        def status_paths(self) -> list[str]:
            return ["a.py"]

    assert lint.tree_state(Path("."), git_of=Dirty) is None

    class Broken(FakeGit):
        def run(self, *args: str) -> str:
            raise lint.GitError("boom")

    assert lint.tree_state(Path("."), git_of=Broken) is None


def made(path: Path) -> None:
    """NDF が作った回のディレクトリ（`RUN_MARK` つき）を置く。"""
    path.mkdir(parents=True)
    (path / lint.RUN_MARK).touch()


def test_prune_runs(tmp_path):
    for n in ("001", "002", "003", "004"):
        made(tmp_path / n)
    lint.prune_runs(tmp_path, [tmp_path / "003"], limit=None)
    assert [p.name for p in sorted(tmp_path.iterdir())] == ["003"]
    for n in ("001", "002", "004"):
        made(tmp_path / n)
    lint.prune_runs(tmp_path, [], limit=3)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["002", "003", "004"]
    lint.prune_runs(tmp_path, [tmp_path / "002"], limit=1)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["002", "004"]


def test_prune_runs_ignores_a_directory_it_cannot_remove(tmp_path):
    stuck = tmp_path / "001"
    made(stuck)
    (stuck / "inner").mkdir()
    (stuck / "inner" / "x").write_text("x")
    made(tmp_path / "002")
    (stuck / "inner").chmod(0o500)  # 中のファイルを消せない
    try:
        lint.prune_runs(tmp_path, [tmp_path / "002"], limit=None)  # 例外を上げない
        assert stuck.exists()
    finally:
        (stuck / "inner").chmod(0o700)


def test_step_budget_is_the_whole_step_limit_minus_the_reserve(monkeypatch):
    assert lint.step_budget() == 3600.0 - 30.0
    monkeypatch.setattr(lint.limits, "seconds", lambda name: 5.0)
    assert lint.step_budget() == 0.0


HERE = {"host": "h", "boot": "b0e1", "pid_ns": "pid:[1]", "clock": "ticks"}
OWNER = {**HERE, "start": "12345"}
WALL_HERE = {"host": "h", "boot": "1700000000", "pid_ns": "-", "clock": "wall"}
WALL_OWNER = {**WALL_HERE, "start": "1700000100.000"}


def test_sigterm_kills_the_running_group_without_grace_and_exits(tmp_path):
    killed: list[tuple[int, int]] = []
    before = signal.getsignal(signal.SIGTERM)
    with lint.stop_on_sigterm(tmp_path, kill=lambda pgid, sig: killed.append((pgid, sig)), identify=lambda _p: OWNER) as guard:
        guard.track(SimpleNamespace(pid=4242, args="slow-check"))
        assert json.loads((tmp_path / "running.json").read_text()) == {"pgid": 4242, "group_owner": OWNER}
        with pytest.raises(SystemExit):
            signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)
    assert killed == [(4242, signal.SIGKILL)]
    assert signal.getsignal(signal.SIGTERM) == before


def test_sigterm_while_a_suite_is_being_started_kills_it_as_soon_as_its_group_is_known(tmp_path):
    killed: list[tuple[int, int]] = []
    with lint.stop_on_sigterm(tmp_path, kill=lambda pgid, sig: killed.append((pgid, sig)), identify=lambda _p: OWNER) as guard:
        guard.spawning = True
        signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)  # まだ組を知らない。終わらずに待つ
        assert killed == []
        with pytest.raises(SystemExit):
            guard.track(SimpleNamespace(pid=4242, args="slow-check"))
    assert killed == [(4242, signal.SIGKILL)]


def test_sigterm_while_waiting_for_a_slot_exits_after_the_runner_returns(work, capsys, last_result):
    configure(work, [suite("a")])

    def runner(command: str, cwd: Path, timeout: float, **kwargs: Any) -> Any:
        assert kwargs["launch"].interrupted() is False
        signal.getsignal(signal.SIGTERM)(signal.SIGTERM, None)  # 起動の前に受けた
        assert kwargs["launch"].interrupted() is True  # スロットの待ちを抜け、子を作らない
        raise KeyboardInterrupt

    with pytest.raises(SystemExit):
        lint.cmd_lint(work.args, runner=runner, clock=Clock(), probe=lambda _c: None)
    assert not Path(work.args.result).exists()


def probe_of(alive: bool = True, here: Optional[dict[str, str]] = HERE, start: Optional[str] = OWNER["start"]) -> lint.GroupProbe:
    return lint.GroupProbe(alive=lambda _p: alive, machine=lambda: here, start=lambda _p: start, parent=lambda _o: False)


@pytest.mark.parametrize(
    ("owner", "probe", "action"),
    [
        (OWNER, probe_of(), "stop"),
        (OWNER, probe_of(start=None), "stop"),  # 先頭が終わり子孫だけが残る組
        (OWNER, probe_of(start="99999"), "drop"),  # 番号が使い回された
        (OWNER, probe_of(alive=False), "drop"),
        (OWNER, probe_of(here={**HERE, "boot": "other"}), "drop"),  # 再起動した
        (OWNER, probe_of(here={**HERE, "host": "other"}), "unknown"),
        (OWNER, probe_of(alive=False, here={**HERE, "host": "other"}), "unknown"),  # 別のホストからは組を見られない
        (OWNER, probe_of(alive=False, here={**HERE, "pid_ns": "pid:[2]"}), "unknown"),
        (None, probe_of(), "unknown"),  # 確かめる値の無い記録
        (OWNER, probe_of(here=None), "unknown"),
        (OWNER, probe_of(here=WALL_HERE), "unknown"),  # 識別値の種類が違う
        (WALL_OWNER, probe_of(here=WALL_HERE, start=WALL_OWNER["start"]), "stop"),
        (WALL_OWNER, probe_of(here=WALL_HERE, start="1700000101.000"), "unknown"),  # 時計の補正で変わりうる
        (WALL_OWNER, probe_of(here={**WALL_HERE, "boot": "1700000005"}), "unknown"),
        (WALL_OWNER, probe_of(alive=False, here=WALL_HERE), "drop"),
    ],
)
def test_leftover_action(owner, probe, action):
    assert lint.leftover_action(4242, owner, probe) == action


def test_a_leftover_group_is_stopped_when_confirmed_and_kept_when_it_cannot_be(tmp_path):
    stopped: list[int] = []
    made(tmp_path / "001")
    running = tmp_path / "001" / "running.json"
    parent = {"cwd": str(tmp_path.resolve()), "pid": 1, "start": "x"}
    ours = json.dumps({"pgid": 4242, "group_owner": OWNER, "owner": parent})
    running.write_text(ours)
    assert lint.stop_leftover(tmp_path, cwd=tmp_path, stop=stopped.append, probe=probe_of()) is None
    assert stopped == [4242] and not running.exists()
    assert lint.stop_leftover(tmp_path, cwd=tmp_path, stop=stopped.append, probe=probe_of()) is None  # 無ければ何もしない
    running.write_text(ours)
    assert lint.stop_leftover(tmp_path, cwd=tmp_path, stop=stopped.append, probe=probe_of(alive=False)) is None
    assert stopped == [4242] and not running.exists()
    running.write_text(json.dumps({"pgid": 4242, "owner": parent}))
    note = lint.stop_leftover(tmp_path, cwd=tmp_path, stop=stopped.append, probe=probe_of())
    assert note is not None and "4242" in note and stopped == [4242] and running.exists()


def test_an_unconfirmed_leftover_stops_the_command_without_running_suites(work, monkeypatch, capsys, last_result):
    configure(work, [suite("a")])
    monkeypatch.setattr(lint, "stop_leftover", lambda _log_dir, **_k: "確かめられない")
    script = Script(Clock(), {})
    code, found = run(work, script, capsys, last_result)
    assert code != 0 and found["cause"]["kind"] == "precondition" and script.calls == []


def test_a_leftover_suite_is_checked_even_when_no_lint_suite_is_left(work, monkeypatch, capsys, last_result):
    configure(work, [suite("a")], lint_ci_only_suites=["a"])
    seen: list[Path] = []
    monkeypatch.setattr(lint, "stop_leftover", lambda log_dir, **_k: seen.append(log_dir))
    code, found = run(work, Script(Clock(), {}), capsys, last_result)
    assert code == 0 and found["summary"] == "静的解析の suite が無い" and seen == [work.logs]


def test_the_runner_receives_on_start_and_the_running_file_is_removed_after_each_suite(work, capsys, last_result):
    configure(work, [suite("a")])
    seen: list[Any] = []

    def runner(command: str, cwd: Path, timeout: float, **kwargs: Any) -> Any:
        seen.append(kwargs["launch"])
        kwargs["launch"].on_start(SimpleNamespace(pid=999999, args=command))
        assert (work.logs / "001" / "running.json").exists()
        return subprocess.CompletedProcess(command, 0, "", "")

    code = lint.cmd_lint(work.args, runner=runner, clock=Clock(), probe=lambda _c: None)
    assert code == 0 and callable(seen[0].on_start) and seen[0].count_wait is True
    assert not (work.logs / "001" / "running.json").exists()


def test_lint_suites_left_to_ci_are_never_run(work, capsys, last_result):
    configure(work, [suite("a"), suite("slow")], lint_ci_only_suites=["slow"])
    script = Script(Clock(), {})
    run(work, script, capsys, last_result)
    assert script.commands == ["run-a"]
    assert [s.name for s in scoped.lint_suites({"suites": [suite("a"), suite("slow")], "lint_ci_only_suites": ["slow"]})] == ["a"]


# --- 同じ原因のキー（Task 4） ---


def stopped_result(kind: str = "check_failed", **metrics: Any) -> dict[str, Any]:
    return {"tool": "route", "status": "stopped", "summary": "s", "items": [], "metrics": metrics, "cause": {"kind": kind, "detail": "d"}}


def test_the_key_includes_the_sorted_failed_suites():
    a = repeat.cause_key(stopped_result(failed_suites=["b", "a"], failed_tests=[]))
    assert json.loads(a) == ["check_failed", [], ["a", "b"]]
    assert repeat.cause_key(stopped_result(failed_suites=["a", "b"])) == a
    assert repeat.cause_key(stopped_result(failed_suites=["a"])) != a


def test_the_key_without_failed_suites_is_what_it_was():
    assert json.loads(repeat.cause_key(stopped_result("test_failed", failed_tests=["t::b", "t::a"]))) == ["test_failed", ["t::a", "t::b"]]
    assert json.loads(repeat.cause_key(stopped_result(failed_suites=[]))) == ["check_failed", []]
    assert json.loads(repeat.cause_key({**stopped_result(), "metrics": {"failed_suites": "a"}})) == ["check_failed", []]


def test_the_same_suite_failing_to_the_limit_names_it_in_the_fix_limit_summary(tmp_path, capsys, last_result):
    result = tmp_path / "r.json"
    log = tmp_path / "causes.jsonl"
    result.write_text(json.dumps(stopped_result(failed_suites=["markdown-link-check"], failed_tests=[])) + "\n")
    codes = [route.main(["repeat", "--result", str(result), "--log", str(log)]) for _ in range(3)]
    found = last_result(capsys.readouterr().out)
    assert codes[:2] == [0, 0] and codes[2] != 0
    assert found["cause"]["kind"] == "fix_limit" and "markdown-link-check" in found["summary"]


def test_a_changed_set_of_failed_suites_counts_again_from_one(tmp_path, capsys, last_result):
    result = tmp_path / "r.json"
    log = tmp_path / "causes.jsonl"
    for suites in (["a"], ["a"], ["b"]):
        result.write_text(json.dumps(stopped_result(failed_suites=suites)) + "\n")
        assert route.main(["repeat", "--result", str(result), "--log", str(log)]) == 0
    assert last_result(capsys.readouterr().out)["metrics"]["streak"] == 1


# --- PR 5158 のレビュー（r1-1・r1-2・r2-1・r2-7・r3-1・r4-1・r4-2） ---


def test_prune_runs_leaves_numbered_directories_ndf_did_not_create(tmp_path):
    mine = lint.next_run_dir(tmp_path)
    other = tmp_path / "042"  # 利用者の番号だけの名前のディレクトリ
    (other / "data").mkdir(parents=True)
    newest = lint.next_run_dir(tmp_path)
    lint.prune_runs(tmp_path, [newest], limit=None)
    assert not mine.exists() and (other / "data").exists() and newest.exists()


def test_suites_run_with_only_the_allowed_environment(work, monkeypatch, capsys, last_result):
    configure(work, [suite("a")])
    monkeypatch.setenv("GH_TOKEN", "parent-secret-value")
    monkeypatch.setenv("EXTRA_APPROVED", "1")
    monkeypatch.setenv("EXTRA_UNAPPROVED", "1")
    script = Script(Clock(), {})
    lint.cmd_lint(work.args, runner=script, clock=script.clock, probe=lambda _c: None, allow=lambda _c: ("EXTRA_APPROVED",))
    env = script.calls[0][2]["env"]
    assert "GH_TOKEN" not in env and "EXTRA_UNAPPROVED" not in env
    assert env["EXTRA_APPROVED"] == "1" and env["PATH"]


def test_the_extra_environment_is_read_from_the_remote_default_branch_not_the_work_tree():
    shown: list[tuple[str, ...]] = []

    class FakeGit:
        def __init__(self, cwd: Path) -> None:
            pass

        def remote(self) -> str:
            return "up"

        def run(self, *args: str) -> str:
            shown.append(args)
            return json.dumps({"test": {"env_allow": ["EXTRA", 3, ""]}})

    assert lint.default_branch_env_allow(Path("."), git_of=FakeGit) == ("EXTRA",)
    assert shown == [("show", "refs/remotes/up/HEAD:.ndf/project.json")]

    class NoDefault(FakeGit):
        def run(self, *args: str) -> str:
            raise lint.GitError("no HEAD")

    assert lint.default_branch_env_allow(Path("."), git_of=NoDefault) == ()


def test_a_secret_in_a_suite_name_never_reaches_the_files_or_the_result(work, capsys, last_result):
    token = "ghp_" + "N" * 36
    configure(work, [suite(f"lint-{token}"), suite("b")])
    code, found = run(work, Script(Clock(), {"run-b": [1]}), capsys, last_result, lambda _c: "t1")
    assert code != 0
    names = [p.name for p in (work.logs / "001").iterdir()]
    texts = [json.dumps(found), Path(work.args.result).read_text(), (work.logs / "001" / "lint.json").read_text()]
    assert all(token not in n for n in names) and all(token not in t for t in texts)
    code, found = run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t1")
    assert code == 0 and token not in stamp(work).read_text()
    code, found = run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t1")
    assert found["metrics"]["reused"] is True and token not in json.dumps(found)


def test_suites_whose_names_redact_alike_are_still_told_apart_when_reusing(work, capsys, last_result):
    configure(work, [suite("x-ghp_" + "A" * 36), suite("x-ghp_" + "B" * 36, "run-b")], lint_advisory_suites=[])
    run(work, Script(Clock(), {"run-b": [1]}), capsys, last_result, lambda _c: "t1")
    again = Script(Clock(), {"run-b": [1]})
    code, _ = run(work, again, capsys, last_result, lambda _c: "t1")
    assert code != 0 and len(again.calls) == 2


def test_a_result_file_that_is_not_an_ndf_result_is_neither_removed_nor_overwritten(work, capsys, last_result):
    configure(work, [suite("a")])
    out = Path(work.args.result)
    out.parent.mkdir(parents=True)
    out.write_text("利用者のメモ\n")
    script = Script(Clock(), {})
    code, found = run(work, script, capsys, last_result)
    assert code != 0 and found["cause"]["kind"] == "precondition" and script.calls == []
    assert out.read_text() == "利用者のメモ\n"


def test_a_read_only_previous_result_is_left_as_it_is(work, capsys, last_result):
    configure(work, [suite("a")])
    out = Path(work.args.result)
    out.parent.mkdir(parents=True)
    out.write_text(json.dumps(lint_result("ok")))
    out.chmod(0o444)
    try:
        code, found = run(work, Script(Clock(), {}), capsys, last_result)
        assert code != 0 and found["cause"]["kind"] == "precondition" and json.loads(out.read_text())["status"] == "ok"
    finally:
        out.chmod(0o644)


def test_a_previous_ndf_result_is_replaced(work, capsys, last_result):
    configure(work, [suite("a")])
    out = Path(work.args.result)
    out.parent.mkdir(parents=True)
    out.write_text(json.dumps(lint_result("stopped")))
    code, _ = run(work, Script(Clock(), {}), capsys, last_result)
    assert code == 0 and json.loads(out.read_text())["status"] == "ok"


def test_a_leader_that_cannot_be_read_is_not_stopped():
    assert lint.leftover_action(4242, OWNER, probe_of(start=lint.UNREADABLE)) == "unknown"


def test_leader_start_tells_a_gone_process_from_one_it_cannot_read(tmp_path, monkeypatch):
    proc = tmp_path / "proc"
    (proc / "sys/kernel/random").mkdir(parents=True)
    (proc / "sys/kernel/random/boot_id").write_text("b0e1\n")
    (proc / "self").mkdir()
    monkeypatch.setattr(lint_group, "_PROC", proc)
    assert lint.leader_start(4242) is None  # 無い
    (proc / "4242").mkdir()
    (proc / "4242" / "stat").write_text("4242 (x) S " + " ".join(["0"] * 18) + " 777 0\n")
    assert lint.leader_start(4242) == "777"
    (proc / "4242" / "stat").chmod(0o000)
    try:
        assert lint.leader_start(4242) == lint.UNREADABLE  # 読めない
    finally:
        (proc / "4242" / "stat").chmod(0o644)
    assert lint.process_identity(4243) is None


def test_linux_without_a_boot_id_cannot_be_identified(tmp_path, monkeypatch):
    proc = tmp_path / "proc"
    (proc / "self" / "ns").mkdir(parents=True)
    (proc / "self" / "ns" / "pid").symlink_to("pid:[4026531836]")
    monkeypatch.setattr(lint_group, "_PROC", proc)
    assert lint.machine_identity() is None
    (proc / "sys/kernel/random").mkdir(parents=True)
    (proc / "sys/kernel/random/boot_id").write_text("b0e1\n")
    assert lint.machine_identity() == {"host": socket.gethostname(), "boot": "b0e1", "pid_ns": "pid:[4026531836]", "clock": "ticks"}


def test_a_failed_publish_removes_only_the_files_this_run_made(work, monkeypatch, capsys, last_result):
    configure(work, [suite("a")])
    run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t1")
    before = stamp(work).read_text()
    lookalike = work.logs / "passed.json.pending"
    lookalike.write_text("利用者のファイル\n")
    saved = lint._save_result

    def save(path: str, found: Any) -> None:
        raise OSError(28, "No space left on device", path)

    monkeypatch.setattr(lint, "_save_result", save)
    run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t2")
    monkeypatch.setattr(lint, "_save_result", saved)
    assert lookalike.read_text() == "利用者のファイル\n"
    assert stamp(work).read_text() == before  # 書き込む前に失敗した。前の記録は残る
    assert sorted(p.name for p in work.logs.iterdir() if p.is_file()) == sorted(
        [lint_secret.HMAC_KEY_FILE, lint.LOCK_FILE, "passed.json.pending"]
    )


def _left_by(out: Path, pid: int, text: str = "") -> Path:
    """PID `pid` の回が `out` の保存先に残した仮のファイルを作る。"""
    path = lint_pending.staging_of(out) / f"{pid}.x{pid}{lint_pending.PENDING_SUFFIX}"
    path.write_text(text)
    return path


def test_temporary_files_left_by_a_run_stopped_while_publishing_are_reclaimed_next_time(tmp_path, monkeypatch):
    out = tmp_path / "result.json"
    monkeypatch.setattr(lint_pending, "owner_running", lambda pid: pid == 4242)
    mine = lint_pending.temp_for(out).path
    assert mine.parent == lint_pending.staging_of(out) and mine.name.startswith(f"{os.getpid()}.")
    dead_empty = _left_by(out, 999)  # 中身を書く前に強制終了した回
    dead_ours = _left_by(out, 998, json.dumps({"tool": lint.TOOL, "status": "ok"}))
    dead_half = _left_by(out, 996, '{"tool": "nd')  # 書き込みの途中で強制終了した回の不完全な JSON
    running = _left_by(out, 4242)
    users = tmp_path / f"999.x3{lint_pending.PENDING_SUFFIX}"  # 保存先の外の、仮のファイルと同じ形の名前の利用者のファイル
    users.write_text("利用者のバックアップ\n")

    lint_pending.reclaim_stale(out)

    assert not any(p.exists() for p in (dead_empty, dead_ours, dead_half))
    assert running.exists() and mine.exists() and users.read_text() == "利用者のバックアップ\n"


def test_the_staging_directory_is_removed_once_empty(tmp_path):
    out = tmp_path / "result.json"
    lint_pending.drop_pending(lint_pending.temp_for(out))
    assert not lint_pending.staging_of(out).exists()
    made = lint_pending.temp_for(out)
    made.path.replace(out)
    lint_pending.settled(made)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["result.json"]


def test_a_staging_directory_others_can_write_is_neither_used_nor_cleaned(tmp_path, monkeypatch):
    out = tmp_path / "result.json"
    monkeypatch.setattr(lint_pending, "owner_running", lambda _pid: False)
    staging = lint_pending.staging_of(out)
    staging.mkdir()
    staging.chmod(0o755)
    kept = _left_by(out, 999, "利用者のファイル\n")
    lint_pending.reclaim_stale(out)
    assert kept.read_text() == "利用者のファイル\n"
    with pytest.raises(FileExistsError):
        lint_pending.temp_for(out)


def test_a_stamp_file_that_is_not_ndf_s_is_never_replaced_or_removed(work, capsys, last_result):
    configure(work, [suite("a")])
    run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t1")
    stamp(work).write_text("利用者のファイル\n")
    code, _ = run(work, Script(Clock(), {"run-a": [1]}), capsys, last_result, lambda _c: "t1")
    assert code != 0 and stamp(work).read_text() == "利用者のファイル\n"
    code, _ = run(work, Script(Clock(), {}), capsys, last_result, lambda _c: "t1")
    assert code == 0 and stamp(work).read_text() == "利用者のファイル\n"
