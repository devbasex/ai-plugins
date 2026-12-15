"""#5970: 工程の子へ渡す専用の一時領域を、子を止めた後・本体が落ちた後に残さない。"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
from pathlib import Path
from typing import Iterator, Optional

import pytest
from ndf import process_group
from ndf.adapters import claude
from ndf.core.json_files import write_json
from ndf.domains.queue import world as world_mod
from ndf.domains.run import advance, children, flow, halt, scratch
from ndf.domains.run import cli as run_cli
from ndf.domains.run.outside import Outside

from .test_run import Fake, _with_phase

# 一時領域にファイルを作り続ける子。SIGTERM を無視するので SIGKILL で止まる
WRITER = 'trap "" TERM; i=0; while :; do mktemp "$TMPDIR/x.XXXXXXXX" >/dev/null; i=$((i+1)); sleep 0.01; done'


def _wait_for(check, seconds: float = 30.0) -> None:
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, "待ち切れない"
        time.sleep(0.05)


def _areas(folder: Path) -> list[Path]:
    """記録に残る一時領域。一覧の後に消えた記録（止めた `ndf run` が消す）は無いものとして数える（#6104）。"""
    found = []
    for record in (folder / scratch.FOLDER).glob("*.json"):
        try:
            found.append(Path(json.loads(record.read_text())["path"]))
        except FileNotFoundError:
            continue
    return found


def _written(folder: Path) -> Optional[Path]:
    """子がファイルを作り始めた一時領域。"""
    return next((a for a in _areas(folder) if a.is_dir() and any(a.iterdir())), None)


@pytest.fixture
def dead_run(tmp_path: Path) -> Iterator[tuple[Path, Path, int]]:
    """工程の途中で本体が SIGKILL で落ち、Issue 7 の子が書き続けている記録の保存先・一時領域・子の pid。"""
    folder = tmp_path / "run"
    folder.mkdir()
    body = _start_body(folder)
    try:
        _wait_for(lambda: _written(folder) is not None)
        area = _written(folder)
        [record] = children.issue_folder(folder, 7).glob(f"*{children.SUFFIX}")
        child = json.loads(record.read_text())["pid"]
    finally:
        body.kill()
        body.wait(timeout=30)
    assert area is not None
    yield folder, area, child
    process_group.signal_group(child, signal.SIGKILL)


def _start_body(folder: Path) -> subprocess.Popen:
    """本体の代わり: Issue 7 の検査のコマンドとして、一時領域に書き続ける子を流す。"""
    body = textwrap.dedent(
        """
        import sys
        from pathlib import Path
        from ndf.domains.run import children
        from ndf.domains.run.outside import Outside
        folder = Path(sys.argv[1])
        with children.handling_signals(), children.owned_by_issue(folder, 7):
            Outside(folder, "o/r", "Read").command(sys.argv[2], folder, 120)
        """
    )
    env = {**os.environ, "PYTHONPATH": str(Path(children.__file__).parents[3])}
    return subprocess.Popen([sys.executable, "-c", body, str(folder), WRITER], env=env)


def test_一覧の後に消えた記録は無いものとして数える(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "run"
    listed = Path.glob

    def vanishing(self: Path, pattern: str) -> Iterator[Path]:
        found = list(listed(self, pattern))
        for record in found:  # 一覧と読みの間に、止めた側が記録を消す
            record.unlink()
        return iter(found)

    with children.owned_by_issue(folder, 7):
        assert len(_areas(folder)) == 1
        with monkeypatch.context() as patched:
            patched.setattr(Path, "glob", vanishing)
            assert _areas(folder) == []


def test_時間の上限で止めた子の一時領域が残らない(tmp_path: Path) -> None:
    folder = tmp_path / "run"
    with children.owned_by_issue(folder, 7):
        [area] = _areas(folder)
        assert Outside(tmp_path, "o/r", "Read").command(WRITER, tmp_path, 1) == "1 秒で終わらない"
        assert any(area.iterdir())
    assert not area.exists() and _areas(folder) == []


def test_stop_で止めた_Issue_の一時領域が残らない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    class Writing(Fake):
        def command(self, command: str, worktree: Path, seconds: float, env: Optional[dict] = None) -> Optional[str]:
            return Outside.command(self, WRITER, worktree, 120, env)

    _with_phase(repo, "initial")
    monkeypatch.chdir(repo)
    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: Writing(main))
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda self: "o/r")
    folder = repo / ".ndf/run"
    got: list[flow.Job] = []
    runner = threading.Thread(target=lambda: got.extend(advance.run_all([7], 1, repo)))
    runner.start()
    try:
        _wait_for(lambda: _written(folder) is not None)
        area = _written(folder)
        with monkeypatch.context() as patched:  # 本番では --stop は別のプロセスから打つ
            patched.setattr(run_cli.report, "busy_elsewhere", lambda data: data.get("status") == flow.RUNNING)
            assert run_cli._stop_issues([7], repo) == 0
        assert area is not None and not area.exists()
    finally:
        halt.request(folder, 7)
        children.stop_recorded(folder, 7)
        runner.join(timeout=60)
    assert got[0].data["status"] == halt.USER_STOP and _areas(folder) == []


def test_SIGTERM_で終わる本体は一時領域を消してから終わる(tmp_path: Path) -> None:
    folder = tmp_path / "run"
    folder.mkdir()
    body = _start_body(folder)
    _wait_for(lambda: _written(folder) is not None)
    area = _written(folder)
    body.terminate()
    assert body.wait(timeout=30) == -signal.SIGTERM
    assert area is not None and not area.exists() and _areas(folder) == []


def test_SIGKILL_で落ちた本体の一時領域は次の起動で消える(
    dead_run: tuple[Path, Path, int], repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, area, child = dead_run
    _with_phase(repo, "initial")
    monkeypatch.setattr(run_cli.places, "prepare", lambda _id, _main: folder)
    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: Fake(main))
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda self: "o/r")
    assert area.exists()
    [job] = advance.run_all([7], None, repo)
    assert job.data["status"] == flow.DONE
    assert not process_group.group_alive(child) and not area.exists() and _areas(folder) == []


def test_SIGKILL_で落ちた本体の一時領域は子が終わった後の_queue_の周で消える(
    dead_run: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, area, child = dead_run
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_run_folder", lambda main: folder)
    world.sweep_scratch("/repo")
    assert area.exists()  # 残った子がまだ使っている
    process_group.signal_group(child, signal.SIGKILL)
    _wait_for(lambda: not process_group.group_alive(child))
    world.sweep_scratch("/repo")
    assert not area.exists() and _areas(folder) == []


def test_動いているほかの_Issue_と別のホストの一時領域は消さない(tmp_path: Path) -> None:
    folder = tmp_path / "run"
    body = _start_body_in(folder)
    elsewhere = tmp_path / "ndf-9-elsewhere"
    elsewhere.mkdir()
    record = {"path": str(elsewhere), "issue": 9, "pid": 1, "start": 0, "host": "other-host"}
    write_json(folder / scratch.FOLDER / f"{elsewhere.name}.json", record)
    try:
        with children.owned_by_issue(folder, 8):  # 並行して動く Issue。終わるときは自分の分だけを消す
            assert len(_areas(folder)) == 3
            assert children.sweep_scratch(folder) == []
            assert all(a.is_dir() for a in _areas(folder)) and len(_areas(folder)) == 3
        assert len(_areas(folder)) == 2 and _written(folder) is not None and elsewhere.is_dir()
    finally:
        body.terminate()
        body.wait(timeout=30)


def _start_body_in(folder: Path) -> subprocess.Popen:
    folder.mkdir()
    body = _start_body(folder)
    _wait_for(lambda: _written(folder) is not None)
    return body


@pytest.mark.parametrize("deep", [False, True])
def test_一時領域のパスは_UNIX_ドメインソケットを作れる長さに収まる(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, deep: bool) -> None:
    if deep:
        long = tmp_path / ("d" * 80)
        long.mkdir()
        monkeypatch.setattr(tempfile, "tempdir", str(long))
    with children.owned_by_issue(tmp_path / "run", 1234567):
        area = Path(children.scratch_env()["TMPDIR"])
        assert len(os.fsencode(area)) <= scratch.PATH_LIMIT
        with socket.socket(socket.AF_UNIX) as sock:
            sock.bind(str(area / ("s" * 40)))
    assert not area.exists()


def test_AI_にも一時領域を渡す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = []

    def fake_call(args, prompt, seconds, cwd, options):
        seen.append({k: options.env[k] for k in scratch.NAMES})
        return type("Reply", (), {"ok": True, "answer": {"findings": []}, "cost": 0.1, "raw": "", "error": None, "account": None})()

    monkeypatch.setattr(claude, "call_claude", fake_call)
    with children.owned_by_issue(tmp_path / "run", 7):
        Outside(tmp_path, "o/r", "Read").review("p", tmp_path, {"seconds": 1}, "workflow/run/review.schema.json")
        assert seen == [children.scratch_env()]
    assert children.scratch_env() == {}


def test_書けないディレクトリの残る一時領域も消す(tmp_path: Path) -> None:
    with children.owned_by_issue(tmp_path / "run", 7):
        area = Path(children.scratch_env()["TMPDIR"])
        (area / "ro/in").mkdir(parents=True)
        (area / "ro/in/f").write_text("x")
        (area / "ro/in").chmod(0o500)
        (area / "ro").chmod(0o500)
    assert not area.exists()
