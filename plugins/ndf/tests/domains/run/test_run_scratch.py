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
import time
from pathlib import Path
from typing import Iterator, Optional

import psutil
import pytest
from ndf import process_group
from ndf.adapters import claude
from ndf.core.json_files import write_json
from ndf.domains.queue import world as world_mod
from ndf.domains.run import advance, children, flow, scratch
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


def _child_records(folder: Path) -> list[Path]:
    return list(children.issue_folder(folder, 7).glob(f"*{children.SUFFIX}"))


def _running_child(folder: Path) -> tuple[Optional[Path], int]:
    """子が書き始めた一時領域と子の pid。

    子の記録は子を起動した後に書くので、子が一時領域に書き始めた時点では記録がまだ無いことがある。両方が揃うまで待つ。
    """
    _wait_for(lambda: _written(folder) is not None and len(_child_records(folder)) == 1)
    [record] = _child_records(folder)
    return _written(folder), json.loads(record.read_text())["pid"]


def _group_running(pgid: int) -> bool:
    """組 `pgid` に動いている成員が残るか。

    本体が落ちた子は init が回収する。回収の時期は止めた側に決められないので、終わって回収を待つものは数えない。
    """
    return any(_runs_in(proc, pgid) for proc in psutil.process_iter())


def _runs_in(proc: psutil.Process, pgid: int) -> bool:
    try:
        return os.getpgid(proc.pid) == pgid and proc.status() != psutil.STATUS_ZOMBIE
    except (psutil.NoSuchProcess, ProcessLookupError):
        return False


@pytest.fixture
def dead_run(tmp_path: Path) -> Iterator[tuple[Path, Path, int]]:
    """工程の途中で本体が SIGKILL で落ち、Issue 7 の子が書き続けている記録の保存先・一時領域・子の pid。"""
    folder = tmp_path / "run"
    folder.mkdir()
    body = _start_body(folder)
    try:
        area, child = _running_child(folder)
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


def test_SIGTERM_で終わる本体は一時領域を消してから終わる(tmp_path: Path) -> None:
    folder = tmp_path / "run"
    folder.mkdir()
    body = _start_body(folder)
    area, child = _running_child(folder)
    body.terminate()
    assert body.wait(timeout=30) == -signal.SIGTERM
    assert area is not None and not area.exists() and _areas(folder) == []
    assert not _group_running(child)  # SIGTERM を無視する子も、本体が止めてから終わる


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
    assert not _group_running(child) and not area.exists() and _areas(folder) == []


def test_SIGKILL_で落ちた本体の子と一時領域は_supervisor_の周で消える(
    dead_run: tuple[Path, Path, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, area, child = dead_run
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_run_folder", lambda main: folder)
    world.sweep_scratch("/repo")
    assert not _group_running(child) and not area.exists() and _areas(folder) == []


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


def test_AI_にも一時領域とコンテナにラベルを付ける_docker_の差し込みを渡す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = []

    def fake_call(args, prompt, seconds, cwd, options):
        seen.append({k: options.env[k] for k in (*scratch.NAMES, "PATH")})
        return claude.ClaudeReply(True, {"findings": []}, "", 0.1)

    monkeypatch.setattr(claude, "call_claude", fake_call)
    with children.owned_by_issue(tmp_path / "run", 7):
        Outside(tmp_path, "o/r", "Read").review("p", tmp_path, {"seconds": 1}, "workflow/run/review.schema.json")
        assert seen == [children.scratch_env()]
        shim = Path(seen[0]["TMPDIR"]) / "bin"
        assert seen[0]["PATH"].startswith(f"{shim}{os.pathsep}") and (shim / "docker").is_file()  # #6751
    assert children.scratch_env() == {}


def test_書けないディレクトリの残る一時領域も消す(tmp_path: Path) -> None:
    with children.owned_by_issue(tmp_path / "run", 7):
        area = Path(children.scratch_env()["TMPDIR"])
        (area / "ro/in").mkdir(parents=True)
        (area / "ro/in/f").write_text("x")
        (area / "ro/in").chmod(0o500)
        (area / "ro").chmod(0o500)
    assert not area.exists()
