"""`ndf run --detach`（`detach`）: tmux の中の繰り返し・tmux が無いとき・ログインの確かめ・同じ Issue の排他（#5855）・止まりの記録（#5875）。"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from ndf import identity
from ndf.contracts import exit_codes
from ndf.core import places
from ndf.domains.run import detach, flow, login, report, stops


def _fake(tmp_path: Path, body: str) -> Path:
    """呼ばれるたびに pid と引数を残し、何回目かを `$n` に持って `body` を流す偽の ndf。"""
    exe = tmp_path / "fake-ndf"
    exe.write_text(f'#!/bin/sh\necho $$ >> "{tmp_path}/pids"\necho "$*" >> "{tmp_path}/args"\nn=$(wc -l < "{tmp_path}/pids")\n{body}\n')
    exe.chmod(0o755)
    return exe


def _loop(tmp_path: Path, exe: Path) -> list[str]:
    mark = tmp_path / "mark.json"
    mark.write_text("{}")
    subprocess.run(
        ["sh", "-c", detach.loop_script(), "t", str(mark), str(exe), "", "run", "1"], check=True, capture_output=True, timeout=30
    )
    assert not mark.exists()  # 抜けたら消す
    return (tmp_path / "args").read_text().splitlines()


def test_loop_restarts_after_abnormal_exit_and_ends_on_success(tmp_path: Path) -> None:
    exe = _fake(tmp_path, 'if [ "$n" -lt 3 ]; then kill -9 $$; fi\nexit 0')
    assert _loop(tmp_path, exe) == ["run 1"] * 3


def test_loop_ends_on_stopped_result_without_restart(tmp_path: Path) -> None:
    exe = _fake(tmp_path, f"exit {exit_codes.code_of('incomplete')}")
    assert len(_loop(tmp_path, exe)) == 1


def test_loop_gives_up_after_limit(tmp_path: Path) -> None:
    exe = _fake(tmp_path, "exit 1")
    limit = int(detach.limits.value(detach.LIMIT, "count"))
    assert len(_loop(tmp_path, exe)) == limit + 1


def test_relaunch_code_does_not_count_toward_limit(tmp_path: Path) -> None:
    limit = int(detach.limits.value(detach.LIMIT, "count"))
    handed = f'printf %s "$0" > "{tmp_path}/mark.json{detach.NEXT}"; '  # 新しいバージョンの bin/ndf として自分を渡す
    exe = _fake(tmp_path, f'if [ "$n" -le {limit + 2} ]; then {handed}exit {exit_codes.code_of("relaunch")}; fi\nexit 0')
    assert len(_loop(tmp_path, exe)) == limit + 3


def test_relaunch_code_without_new_entry_counts_as_abnormal(tmp_path: Path) -> None:
    limit = int(detach.limits.value(detach.LIMIT, "count"))
    exe = _fake(tmp_path, f"exit {exit_codes.code_of('relaunch')}")
    assert len(_loop(tmp_path, exe)) == limit + 1


def test_launch_without_tmux_stops_with_install_guide(tmp_path: Path) -> None:
    got = detach.tmux_missing({"NDF_RELAY_TMUX": str(tmp_path / "no-tmux")})
    assert got is not None and "brew install tmux" in got


def _auth(out: dict) -> object:
    return lambda *a, **k: SimpleNamespace(stdout=json.dumps(out), returncode=0)


def test_login_problem_accepts_login_in_expected_config_dir(tmp_path: Path) -> None:
    env = {"CLAUDE_CONFIG_DIR": str(tmp_path)}
    assert login.login_problem(env, _auth({"loggedIn": True, "configDirectory": str(tmp_path)})) is None


def test_login_problem_reports_missing_login_with_config_dir(tmp_path: Path) -> None:
    env = {"CLAUDE_CONFIG_DIR": str(tmp_path)}
    got = login.login_problem(env, _auth({"loggedIn": False, "configDirectory": str(tmp_path)}))
    assert got is not None and "ログインしていない" in got and str(tmp_path) in got


def test_login_problem_reports_other_config_dir(tmp_path: Path) -> None:
    env = {"CLAUDE_CONFIG_DIR": str(tmp_path / "a")}
    got = login.login_problem(env, _auth({"loggedIn": True, "configDirectory": str(tmp_path / "b")}))
    assert got is not None and "別の設定のディレクトリ" in got


def test_busy_elsewhere_only_for_running_record_of_other_live_process() -> None:
    me = {"status": flow.RUNNING, "pid": os.getpid(), "host": report.socket.gethostname()}
    me["pid_start"] = report.process_start.recorded_start(os.getpid())
    assert not report.busy_elsewhere(me)
    parent = os.getppid()
    other = {**me, "pid": parent, "pid_start": report.process_start.recorded_start(parent)}
    assert report.busy_elsewhere(other)
    assert not report.busy_elsewhere({**other, "status": flow.STOPPED})
    assert not report.busy_elsewhere({**other, "pid_start": "違う"})  # 落ちたプロセスの記録は続きから進めてよい


def _wait(check, seconds: float = 20.0) -> None:
    end = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < end, "待ちの上限を超えた"
        time.sleep(0.1)


@pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux が無い")
def test_detached_loop_in_tmux_restarts_killed_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """専用の tmux のサーバーの中で動かし、中の ndf run を kill すると同じ引数で起動し直し、終われば閉じる。"""
    monkeypatch.setenv("TMUX_TMPDIR", str(tmp_path))
    monkeypatch.delenv("TMUX", raising=False)
    exe = _fake(tmp_path, 'if [ "$n" -eq 1 ]; then sleep 60; fi\nexit 0')
    monkeypatch.setattr(identity, "entrypoint", lambda _root: exe)
    main, folder = tmp_path / "repo", tmp_path / "rec"
    main.mkdir()
    got = detach.start_detached(["5855"], [5855], main, folder, dict(os.environ))
    assert got.session is not None and got.session.name == "ndf-run-repo-1"
    _wait(lambda: (tmp_path / "pids").exists())
    [running] = detach.sessions(folder, os.environ)
    assert running.issues == [5855] and running.attach == "tmux -L ndf-run-repo-1 attach -t =ndf-run-repo-1"
    again = detach.start_detached(["5855"], [5855], main, folder, dict(os.environ))
    assert again.session is None and "ndf-run-repo-1" in again.detail  # 同じ Issue は 2 つ目のセッションで進めない
    os.kill(int((tmp_path / "pids").read_text().split()[0]), signal.SIGKILL)
    _wait(lambda: not (folder / detach.FOLDER / "ndf-run-repo-1.json").exists())
    mark = folder / detach.FOLDER / "ndf-run-repo-1.json"
    assert (tmp_path / "args").read_text().splitlines() == [f"run 5855 --detached {mark}"] * 2
    _wait(lambda: detach.sessions(folder, os.environ) == [] and not detach.server(os.environ, got.session.name).has(got.session.name))


@pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux が無い")
def test_detached_run_finishes_after_launching_session_is_killed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`--detach` を打った会話のプロセスの組を kill -9 しても、tmux の中の ndf run は起動し直さずに最後まで進む（#5778）。"""
    monkeypatch.setenv("TMUX_TMPDIR", str(tmp_path))
    monkeypatch.delenv("TMUX", raising=False)
    go, done = tmp_path / "go", tmp_path / "done"
    exe = _fake(tmp_path, f'while [ ! -e "{go}" ]; do sleep 0.1; done\ntouch "{done}"\nexit 0')
    main, folder = tmp_path / "repo", tmp_path / "rec"
    main.mkdir()
    talk = (
        "import os, sys, time; from pathlib import Path; from ndf import identity; from ndf.domains.run import detach\n"
        "identity.entrypoint = lambda _root: Path(sys.argv[1])\n"
        "detach.start_detached(['7'], [7], Path(sys.argv[2]), Path(sys.argv[3]), dict(os.environ)); time.sleep(60)"
    )
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
    conversation = subprocess.Popen([sys.executable, "-c", talk, str(exe), str(main), str(folder)], env=env, start_new_session=True)
    try:
        _wait(lambda: (tmp_path / "pids").exists())
    finally:
        os.killpg(conversation.pid, signal.SIGKILL)
        conversation.wait()
        go.touch()  # 会話が止まった後に、残りを進める
    _wait(lambda: not (folder / detach.FOLDER / "ndf-run-repo-1.json").exists())
    assert done.exists() and len((tmp_path / "pids").read_text().split()) == 1


def test_cli_detach_without_tmux_stops_before_any_work(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from ndf.domains.run import cli as run_cli

    monkeypatch.chdir(repo)
    monkeypatch.setenv("NDF_RELAY_TMUX", str(repo / "no-tmux"))
    monkeypatch.setattr(run_cli, "_sweep", lambda main: pytest.fail("--detach は片付けも Issue も進めない"))
    assert run_cli.main(["7", "--detach"]) == exit_codes.code_of("deps_missing")
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["status"] == "stopped" and "tmux" in out["summary"]
    assert not (repo / ".ndf").joinpath("run", detach.FOLDER).exists()


def test_cli_detached_stops_before_any_issue_without_login(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from ndf.domains.run import cli as run_cli

    monkeypatch.chdir(repo)
    monkeypatch.setattr(run_cli.login, "account_login_problem", lambda environ, cwd, wanted: "ログインしていない")
    monkeypatch.setattr(run_cli, "_sweep", lambda main: pytest.fail("ログインが無ければ始めない"))
    assert run_cli.main(["7", "--detached", str(repo / "mark.json")]) == exit_codes.code_of("precondition")
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert "ログインしていない" in out["summary"]


def _status(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *numbers: str) -> list[dict]:
    """別のプロセスと同じく、記録だけを読む `ndf run --status` の items。"""
    from ndf.domains.run import cli as run_cli

    monkeypatch.chdir(repo)
    capsys.readouterr()
    assert run_cli.main(["--status", *numbers]) == 0
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])["items"]


def test_cli_detached_without_login_leaves_login_missing_for_status(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """始める前に止まると Issue の記録は無いが、止まりの記録から種類と見ている設定のディレクトリを読める（#5875）。"""
    from ndf.domains.run import cli as run_cli

    monkeypatch.chdir(repo)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(repo / "conf"))
    monkeypatch.setattr(run_cli.login, "account_login_problem", lambda environ, cwd, wanted: "ログインしていない")
    monkeypatch.setattr(run_cli, "_sweep", lambda main: pytest.fail("ログインが無ければ始めない"))
    assert run_cli.main(["7", "--detached", str(repo / "mark.json")]) == exit_codes.code_of("precondition")

    [item] = _status(repo, monkeypatch, capsys, "7")
    assert item["name"] == "#7" and item["result"] == flow.STOPPED and "ログインしていない" in item["reason"]
    assert item["stop"]["kind"] == stops.LOGIN_MISSING and item["stop"]["config_dir"] == str(repo / "conf")


def test_loop_gives_up_and_leaves_relaunch_limit_for_listed_issues(tmp_path: Path) -> None:
    folder = tmp_path / "rec"
    mark = folder / detach.FOLDER / "t.json"
    mark.parent.mkdir(parents=True)
    mark.write_text(json.dumps({"issues": [7, 8]}))
    exe = _fake(tmp_path, "exit 1")
    subprocess.run(
        ["sh", "-c", detach.loop_script(), "t", str(mark), str(exe), "", "run", "7", "8"], check=True, capture_output=True, timeout=30
    )
    got = stops.read(folder)
    assert sorted(got) == [7, 8]
    limit = int(detach.limits.value(detach.LIMIT, "count"))
    assert got[7]["kind"] == stops.RELAUNCH_LIMIT and got[7]["limit"] == limit and got[7]["exit_code"] == 1
    assert "起動し直しても終わらない" in got[7]["detail"] and got[7]["at"]


def test_status_shows_each_kind_and_rerun_clears_it(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """4 つの種類はどれも、Issue の記録が無くても `--status` で種類の値つきで読め、同じ番号で始め直すと消える。"""
    folder = places.prepare("ndf-run", repo)
    notes = {
        1: stops.login_note(repo / "conf"),
        2: stops.limit_note("2026-12-13T10:00+09:00"),
        3: stops.input_note("tmux -L ndf-run-main-1 attach -t =ndf-run-main-1"),
        4: {"kind": stops.RELAUNCH_LIMIT, "limit": 5, "exit_code": 1},
    }
    for number, note in notes.items():
        stops.write(folder, [number], note, f"理由 {number}")
    items = _status(repo, monkeypatch, capsys)
    assert [(i["name"], i["stop"]["kind"]) for i in items] == [(f"#{n}", notes[n]["kind"]) for n in notes]
    assert items[1]["stop"]["resets_at"] == "2026-12-13T10:00+09:00" and items[2]["stop"]["attach"].startswith("tmux -L")
    detach.start_detached(["3"], [3], repo, folder, {"NDF_RELAY_TMUX": str(repo / "no-tmux")})  # 起動し直すと前の理由を消す
    assert 3 not in stops.read(folder)


def test_usage_limit_failure_is_kept_as_stop_note(repo: Path) -> None:
    from ndf.domains.run.outside import Failed

    folder = places.prepare("ndf-run", repo)
    job = flow.Job(9, folder, repo, None, {**flow.first_record(9), "step": "implement"})
    flow._record_stop(job, Failed("上限", note=stops.limit_note(None)))
    note = stops.read(folder)[9]
    assert job.data["status"] == flow.STOPPED and note["kind"] == stops.USAGE_LIMIT
    assert note["resets_at"] is None and note["detail"] == "上限"


@pytest.mark.skipif(shutil.which("tmux") is None, reason="tmux が無い")
def test_detach_without_login_is_readable_after_tmux_server_closes(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """ログインの無い claude で `--detach` を打つと、tmux のサーバーが閉じた後に番号の理由を種類の値つきで読める（#5875）。"""
    monkeypatch.setenv("TMUX_TMPDIR", str(tmp_path))
    monkeypatch.delenv("TMUX", raising=False)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake_claude = bin_dir / login.claude.CLAUDE
    fake_claude.write_text("#!/bin/sh\necho '{\"loggedIn\": false}'\n")
    fake_claude.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "conf"))
    folder = places.prepare("ndf-run", repo)
    got = detach.start_detached(["7"], [7], repo, folder, dict(os.environ))
    assert got.session is not None
    _wait(lambda: not detach.server(os.environ, got.session.name).has(got.session.name), 60)

    [item] = _status(repo, monkeypatch, capsys, "7")
    assert item["result"] == flow.STOPPED and item["stop"]["kind"] == stops.LOGIN_MISSING
    assert item["stop"]["config_dir"] == str(tmp_path / "conf")
