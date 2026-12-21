"""#6754: 専用の開発用コンテナの `/tmp` に残った、終わった会話の作業用フォルダと直に作られたものを、定期の片付けで消す。"""

from __future__ import annotations

import os
import socket
import subprocess
import time
from pathlib import Path
from typing import Any, NamedTuple, Optional

import pytest
from ndf.core import settings as core_settings
from ndf.core.json_files import read_json
from ndf.domains.run import children, tmp_sweep

# 片付けの時刻: 作ったばかりのものが `run.tmp-sweep` の秒（6 時間）より長く変わっていないことになる
LATER = 7 * 3600


class _OpenFile(NamedTuple):
    path: str


class FakeProcess:
    """psutil.Process の代わり。起動・作業ディレクトリ・開いたファイルだけを持つ。"""

    def __init__(self, argv: list[str], started: float, cwd: str = "/", opened: tuple[str, ...] = ()) -> None:
        self.argv, self.started, self.dir, self.opened = argv, started, cwd, opened

    def cmdline(self) -> list[str]:
        return self.argv

    def create_time(self) -> float:
        return self.started

    def cwd(self) -> str:
        return self.dir

    def open_files(self) -> list[_OpenFile]:
        return [_OpenFile(p) for p in self.opened]

    def exe(self) -> str:
        return "/usr/bin/" + os.path.basename(self.argv[0])


def _write(path: Path, text: str = "x" * 100) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _sweep(root: Path, processes: Optional[list[Any]] = None, later: float = LATER) -> tmp_sweep.Swept:
    return tmp_sweep.sweep_tmp(root, time.time() + later, processes or [])


def _work_folder(root: Path, number: str) -> Path:
    """Claude Code の会話の作業用フォルダ（`/tmp/claude-<uid>/s/<番号>`）。"""
    folder = root / f"claude-{os.getuid()}" / "s" / number
    _write(folder / "scratchpad" / "notes.txt")
    return folder


def test_stale_files_directly_under_tmp_are_removed(tmp_path: Path) -> None:
    trace = _write(tmp_path / "trace.zip")
    folder = tmp_path / "ndf-benchmark-abc"
    _write(folder / "0" / "AGENTS.md")
    done = _sweep(tmp_path)
    assert not trace.exists() and not folder.exists()
    assert set(done.removed) == {trace, folder}
    assert done.size >= 200


def test_recently_changed_files_are_kept(tmp_path: Path) -> None:
    fresh = _write(tmp_path / "a.png")
    assert _sweep(tmp_path, later=3600).removed == []
    assert fresh.exists()


def test_files_a_process_has_open_or_works_in_are_kept(tmp_path: Path) -> None:
    held = _write(tmp_path / "uv-1.lock")
    cwd = tmp_path / "work"
    _write(cwd / "a.txt")
    processes = [FakeProcess(["uv"], 0, opened=(str(held),)), FakeProcess(["bash"], 0, cwd=str(cwd))]
    assert _sweep(tmp_path, processes).removed == []
    assert held.exists() and cwd.exists()


def test_sockets_and_mounts_are_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    holder = tmp_path / "tmux-0"
    holder.mkdir()
    server = socket.socket(socket.AF_UNIX)
    try:
        server.bind(str(holder / "default"))
        mounted = tmp_path / "mnt"
        _write(mounted / "a.txt")
        real = os.path.ismount
        monkeypatch.setattr(os.path, "ismount", lambda p: Path(p) == mounted or real(p))
        assert _sweep(tmp_path).removed == []
    finally:
        server.close()
    assert (holder / "default").exists() and mounted.exists()


def test_scratch_of_running_steps_is_left_to_its_own_records(tmp_path: Path) -> None:
    area = tmp_path / "ndf-6754-865483ae"
    _write(area / "x")
    assert _sweep(tmp_path).removed == []
    assert area.exists()


def test_work_folder_of_an_ended_conversation_is_removed(tmp_path: Path) -> None:
    """前の実行が落ちて残った作業用フォルダ: 動いている Claude Code はどれも、そのフォルダより後に起動した。"""
    left = _work_folder(tmp_path, "667662013774")
    organizer = FakeProcess(["/usr/local/bin/claude", "--session-id", "a"], time.time() + 1)
    assert _sweep(tmp_path, [organizer]).removed == [left]


def test_work_folder_of_a_running_conversation_is_kept(tmp_path: Path) -> None:
    """オーガナイザー・バトラーのように、長く変わらなくても動いている会話の作業用フォルダは消さない。"""
    kept = _work_folder(tmp_path, "064118378461")
    organizer = FakeProcess(["/usr/local/bin/claude", "--session-id", "a"], time.time() - 100)
    assert _sweep(tmp_path, [organizer]).removed == []
    assert kept.exists()


def test_work_folder_of_a_conversation_waiting_to_resume_is_kept(tmp_path: Path) -> None:
    """再開を待つ会話はプロセスが無いが、続けるのは前の呼び出しから `run.talk-resume` の秒の内なので、その間は変わったばかりとして残る。"""
    waiting = _work_folder(tmp_path, "389590215128")
    now = time.time() + LATER
    os.utime(waiting / "scratchpad" / "notes.txt", (now - 1800, now - 1800))
    assert tmp_sweep.sweep_tmp(tmp_path, now, []).removed == []
    assert waiting.exists()


def _git(cwd: Path, *args: str) -> None:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(["git", *who, *args], cwd=cwd, check=True, capture_output=True)


def _clone(tmp_path: Path, name: str) -> Path:
    remote = tmp_path.parent / f"{name}-remote.git"
    subprocess.run(["git", "init", "--bare", "-b", "main", str(remote)], check=True, capture_output=True)
    work = tmp_path / name
    subprocess.run(["git", "clone", "-q", str(remote), str(work)], check=True, capture_output=True)
    _write(work / "a.txt")
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", "a")
    _git(work, "push", "-q", "origin", "HEAD:main")
    return work


def test_git_work_trees_with_unsaved_changes_are_kept_and_reported(tmp_path: Path) -> None:
    root = tmp_path / "tmp"
    root.mkdir()
    dirty, unpushed, saved = _clone(root, "dirty"), _clone(root, "unpushed"), _clone(root, "saved")
    _write(dirty / "b.txt")
    _write(unpushed / "c.txt")
    _git(unpushed, "add", "-A")
    _git(unpushed, "commit", "-qm", "c")
    done = _sweep(root)
    assert done.removed == [saved]
    assert set(done.unsaved) == {dirty, unpushed}
    assert dirty.exists() and unpushed.exists()


def test_sweep_records_count_and_size_and_waits_for_the_interval(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(core_settings.CONTAINER_ENV, "1")
    root, folder = tmp_path / "tmp", tmp_path / "run"
    _write(root / "trace.zip")
    done = tmp_sweep.sweep_due(folder, root, time.time() + LATER)
    assert done is not None and len(done.removed) == 1
    record = read_json(folder / tmp_sweep.RECORD)
    assert record is not None
    assert (record["removed"], record["total_removed"], record["total_bytes"]) == (1, 1, done.size)
    _write(root / "again.png")
    assert tmp_sweep.sweep_due(folder, root, time.time() + LATER + 60) is None  # 間隔の内は打たない
    assert (root / "again.png").exists()


def test_sweep_does_nothing_outside_a_container(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """利用者の PC で直に動く NDF は、ほかのアプリの一時ファイルに触れない。"""
    monkeypatch.delenv(core_settings.CONTAINER_ENV, raising=False)
    monkeypatch.setattr(core_settings, "CONTAINER_MARKERS", ())
    left = _write(tmp_path / "tmp" / "other-app.tmp")
    assert tmp_sweep.sweep_due(tmp_path / "run", tmp_path / "tmp", time.time() + LATER) is None
    assert left.exists()


def test_work_folder_of_a_run_conversation_goes_when_the_step_ends(tmp_path: Path) -> None:
    """`ndf run` が起動した会話は `TMPDIR` の専用の一時領域に作業用フォルダを作るので、工程（会話）が終われば一緒に消える。"""
    with children.owned_by_issue(tmp_path / "run", 7):
        area = Path(children.scratch_env()["TMPDIR"])
        work = _write(area / f"claude-{os.getuid()}" / "s" / "123" / "scratchpad" / "notes.txt")
        assert work.exists()
    assert not area.exists()
