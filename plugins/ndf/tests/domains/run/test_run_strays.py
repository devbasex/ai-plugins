"""#7213: `ndf run` の工程が別の組・別のセッションで起動したプロセスを、工程が終わった後に残さない。"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Optional

import psutil
import pytest
from ndf.domains.queue import world as world_mod
from ndf.domains.run import children, scratch, strays
from ndf.domains.run.outside import Outside

Launch = Callable[[Path, Optional[Path]], subprocess.Popen]


@pytest.fixture
def launch() -> Iterator[Launch]:
    """作業ディレクトリと一時領域（無ければ人の環境）を渡して、別のセッションの sleep を起動する口。"""
    procs: list[subprocess.Popen] = []

    def start(cwd: Path, area: Optional[Path]) -> subprocess.Popen:
        env = {k: v for k, v in os.environ.items() if k not in scratch.NAMES}
        if area is not None:
            env.update(dict.fromkeys(scratch.NAMES, str(area)))
        procs.append(subprocess.Popen(["sleep", "60"], cwd=cwd, env=env, start_new_session=True))
        return procs[-1]

    yield start
    for proc in procs:
        proc.kill()
        proc.wait()


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    return tmp_path / "run"


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """メインディレクトリ `tmp_path/main` の下の、Issue 7 の作業場所。"""
    made = tmp_path / "main" / ".worktrees" / "run" / "7"
    made.mkdir(parents=True)
    return made


def _notes(folder: Path) -> list[tuple[int, int]]:
    """記録の、オーナーの Issue の番号と止めた数。"""
    path = folder / strays.RECORD
    rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    return [(row["issue"], row["stopped"]) for row in rows]


def _supervise(folder: Path, tree: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`ndf supervisor` の周の片付け。"""
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_run_folder", lambda main: folder)
    world.sweep_scratch(str(tree.parents[2]))


def test_工程のコマンドが別のセッションで起動したプロセスは工程が終わると止まり_数と番号が残る(folder: Path, tree: Path) -> None:
    with children.owned_by_issue(folder, 7):
        # コマンドは成功して先に終わり、別のセッションのサーバーの代わりだけが残る
        said = Outside(tree, "o/r", "Read").command("setsid sleep 60 >/dev/null 2>&1 & echo $! > pid", tree, 30)
        assert said is None
        left = int((tree / "pid").read_text())
        os.kill(left, 0)  # 工程の間は動いている
    assert not _running(left)
    assert _notes(folder) == [(7, 1)]


def test_止めている間に起動した子も残さない(folder: Path, tree: Path) -> None:
    (tree / "server.sh").write_text(
        """trap 'setsid sleep 60 >/dev/null 2>&1 & echo $! > pid; exit' TERM
sleep 60 &
touch ready
wait
"""
    )
    with children.owned_by_issue(folder, 7):
        start = "setsid bash server.sh >/dev/null 2>&1 & until [ -e ready ]; do sleep 0.01; done"
        assert Outside(tree, "o/r", "Read").command(start, tree, 30) is None
    assert not _running(int((tree / "pid").read_text()))
    assert [number for number, _ in _notes(folder)] == [7]


def _running(pid: int) -> bool:
    """`pid` が動いているか（親に回収されていない終わったプロセスは数えない）。"""
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


def test_工程が終わっても_流れているほかの実行と人のプロセスは止めない(folder: Path, tree: Path, launch: Launch) -> None:
    with children.owned_by_issue(folder, 8):
        other = launch(tree, Path(children.scratch_env()["TMPDIR"]))
        by_hand = launch(tree, None)
        with children.owned_by_issue(folder, 7):
            pass
        assert other.poll() is None and by_hand.poll() is None
        assert _notes(folder) == []


def test_一時領域を作業ディレクトリに持つプロセスも止める(folder: Path, launch: Launch) -> None:
    with children.owned_by_issue(folder, 7):
        left = launch(Path(children.scratch_env()["TMPDIR"]), None)
    assert left.poll() is not None and _notes(folder) == [(7, 1)]


def test_supervisor_は一時領域を消した後にも残る実行のプロセスを止める(
    folder: Path, tree: Path, launch: Launch, monkeypatch: pytest.MonkeyPatch
) -> None:
    left = [launch(tree, Path("/tmp/ndf-7-0123abcd")) for _ in range(2)]
    _supervise(folder, tree, monkeypatch)
    assert all(proc.poll() is not None for proc in left) and _notes(folder) == [(7, 2)]


def test_supervisor_は流れている実行と人とほかのリポジトリのプロセスを止めない(
    folder: Path, tree: Path, tmp_path: Path, launch: Launch, monkeypatch: pytest.MonkeyPatch
) -> None:
    with children.owned_by_issue(folder, 8):
        area = Path(children.scratch_env()["TMPDIR"])
        kept = [
            launch(tree, area),  # 流れている実行
            launch(tree, area / "ndf-7-0123abcd"),  # 流れている実行の中で動かした NDF のテスト
            launch(tree, None),  # 人が作業場所で起動した
            launch(tree, tmp_path),  # ほかの道具の一時の保存先
            launch(tmp_path, Path("/tmp/ndf-7-0123abcd")),  # このリポジトリの外で動く
        ]
        _supervise(folder, tree, monkeypatch)
        assert [proc.poll() for proc in kept] == [None] * len(kept) and _notes(folder) == []
