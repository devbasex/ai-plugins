"""`release` の CLI がメインディレクトリと共通の git ディレクトリを `--root` から得る振る舞い（`_main_dir` と `_hands`）。"""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

import pytest

from ndf.core import places
from ndf.domains.release import cli as release_cli


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.email=t@e", "-c", "user.name=t", *args], cwd=cwd, check=True, capture_output=True)


def _repo(main: Path, *init: str) -> Path:
    main.mkdir()
    _git(main, "init", "-q", *init)
    _git(main, "commit", "-q", "--allow-empty", "-m", "init")
    return main


def _linked(main: Path, path: Path) -> Path:
    _git(main, "worktree", "add", "-q", "--detach", str(path))
    return path


def _args(root: Path) -> argparse.Namespace:
    return argparse.Namespace(root=str(root))


def test_main_dir_and_common_dir_of_a_linked_worktree_are_those_of_the_main_one(tmp_path: Path) -> None:
    main = _repo(tmp_path / "main")
    linked = _linked(main, tmp_path / "linked")
    assert release_cli._main_dir(_args(linked)) == main
    hands = release_cli._hands(_args(linked))
    assert hands.common == main / ".git"
    assert hands.repo_git.cwd == linked


def test_outside_git_main_dir_is_the_root_and_common_dir_is_unresolved(tmp_path: Path) -> None:
    assert release_cli._main_dir(_args(tmp_path)) == tmp_path
    assert release_cli._hands(_args(tmp_path)).common is None


def test_main_dir_that_cannot_be_found_stops_instead_of_reading_the_working_directory(tmp_path: Path) -> None:
    """`core.worktree` の無い `--separate-git-dir` の linked worktree は、作業場所の設定へ倒さずに止まる。"""
    main = _repo(tmp_path / "main", f"--separate-git-dir={tmp_path / 'store.git'}")
    linked = _linked(main, tmp_path / "linked")
    with pytest.raises(places.PlaceError) as caught:
        release_cli._main_dir(_args(linked))
    assert release_cli._stopped_of(caught.value)["cause"]["kind"] == "precondition"
