"""空のディレクトリの `rmdir` と errno の分け方（#I-003 の共通化の前に今の振る舞いを固定する）。

`issues_migrate_moves.remove_created_dir`・`issues_cleanup._remove_empty`・`spec._remove_empty_dirs` は、それぞれ
許す errno の組が違う。共通の関数へ寄せても呼び出し側ごとの結果が変わらないことを確かめる。
"""

from __future__ import annotations

import errno
import os
from pathlib import Path
from typing import Any

import pytest

from ndf.contracts import worker_paths
from ndf.domains.records import issues_cleanup, issues_migrate_moves, spec

_UNRELATED = (errno.EACCES, errno.EBUSY, errno.EPERM)


def _fail_rmdir(monkeypatch: pytest.MonkeyPatch, code: int) -> list[str]:
    """`os.rmdir` を errno `code` で失敗させ、呼ばれた名前を記録する。"""
    calls: list[str] = []

    def fake(path: Any, *args: Any, **kwargs: Any) -> None:
        calls.append(str(path))
        raise OSError(code, os.strerror(code), str(path))

    monkeypatch.setattr(os, "rmdir", fake)
    return calls


def _key(path: Path) -> tuple[int, int]:
    st = path.stat()
    return (st.st_dev, st.st_ino)


# --- issues_migrate_moves.remove_created_dir ---


def test_remove_created_dir_removes_its_empty_dir_and_keeps_a_filled_one(tmp_path: Path) -> None:
    (tmp_path / "mine").mkdir()
    (tmp_path / "filled").mkdir()
    (tmp_path / "filled/a.md").write_text("x", encoding="utf-8")
    with worker_paths.open_workdir(tmp_path) as issues:
        issues_migrate_moves.remove_created_dir(issues, "mine", _key(tmp_path / "mine"))
        issues_migrate_moves.remove_created_dir(issues, "filled", _key(tmp_path / "filled"))
    assert not (tmp_path / "mine").exists()
    assert (tmp_path / "filled/a.md").exists()


def test_remove_created_dir_does_not_call_rmdir_without_a_matching_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "d").mkdir()
    calls = _fail_rmdir(monkeypatch, errno.EACCES)
    with worker_paths.open_workdir(tmp_path) as issues:
        issues_migrate_moves.remove_created_dir(issues, "d", None)
        issues_migrate_moves.remove_created_dir(issues, "d", (0, 0))
    assert calls == []


@pytest.mark.parametrize("code", [errno.ENOTEMPTY, errno.EEXIST, errno.ENOENT, errno.ENOTDIR])
def test_remove_created_dir_ignores_the_errnos_of_a_dir_it_must_leave(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int) -> None:
    (tmp_path / "d").mkdir()
    made = _key(tmp_path / "d")
    calls = _fail_rmdir(monkeypatch, code)
    with worker_paths.open_workdir(tmp_path) as issues:
        issues_migrate_moves.remove_created_dir(issues, "d", made)
    assert calls == ["d"]


@pytest.mark.parametrize("code", _UNRELATED)
def test_remove_created_dir_raises_other_errnos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int) -> None:
    (tmp_path / "d").mkdir()
    made = _key(tmp_path / "d")
    _fail_rmdir(monkeypatch, code)
    with worker_paths.open_workdir(tmp_path) as issues, pytest.raises(OSError) as info:
        issues_migrate_moves.remove_created_dir(issues, "d", made)
    assert info.value.errno == code


# --- issues_cleanup._remove_empty ---


def test_remove_empty_removes_an_empty_dir_and_keeps_a_filled_one(tmp_path: Path) -> None:
    (tmp_path / "issues/1/empty").mkdir(parents=True)
    (tmp_path / "issues/1/a.md").write_text("x", encoding="utf-8")
    assert issues_cleanup._remove_empty(tmp_path, "issues/1/empty") is True
    assert not (tmp_path / "issues/1/empty").exists()
    assert issues_cleanup._remove_empty(tmp_path, "issues/1") is False
    assert (tmp_path / "issues/1/a.md").exists()


def test_remove_empty_treats_a_missing_dir_or_parent_as_done(tmp_path: Path) -> None:
    (tmp_path / "issues").mkdir()
    assert issues_cleanup._remove_empty(tmp_path, "issues/1") is True
    assert issues_cleanup._remove_empty(tmp_path, "issues/2/sub") is True


@pytest.mark.parametrize(
    ("code", "expected"), [(errno.ENOENT, True), (errno.ENOTEMPTY, False), (errno.EEXIST, False), (errno.ENOTDIR, False)]
)
def test_remove_empty_maps_errnos_to_whether_to_go_on_to_the_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int, expected: bool
) -> None:
    (tmp_path / "issues/1").mkdir(parents=True)
    calls = _fail_rmdir(monkeypatch, code)
    assert issues_cleanup._remove_empty(tmp_path, "issues/1") is expected
    assert calls == ["1"]


@pytest.mark.parametrize("code", _UNRELATED)
def test_remove_empty_raises_other_errnos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int) -> None:
    (tmp_path / "issues/1").mkdir(parents=True)
    _fail_rmdir(monkeypatch, code)
    with pytest.raises(OSError) as info:
        issues_cleanup._remove_empty(tmp_path, "issues/1")
    assert info.value.errno == code


# --- spec._remove_empty_dirs ---


def _spec_dirs(tmp_path: Path) -> None:
    for n in ("5300", "5301"):
        (tmp_path / "issues" / n).mkdir(parents=True)


def test_remove_empty_dirs_removes_empty_issue_dirs_and_keeps_filled_ones(tmp_path: Path) -> None:
    _spec_dirs(tmp_path)
    (tmp_path / "issues/5301/left.md").write_text("x", encoding="utf-8")
    with worker_paths.open_workdir(tmp_path) as root, worker_paths.open_workdir(tmp_path / "issues") as issues:
        dirs = {(): root, ("issues",): issues}
        got = spec._remove_empty_dirs(dirs, ["issues/5300/design.md", "issues/5301/design.md"])
    assert got == ["issues/5300"]
    assert not (tmp_path / "issues/5300").exists() and (tmp_path / "issues/5301/left.md").exists()


@pytest.mark.parametrize("code", [errno.ENOTEMPTY, errno.EEXIST, errno.ENOENT])
def test_remove_empty_dirs_skips_the_errnos_of_a_dir_it_must_leave(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int) -> None:
    _spec_dirs(tmp_path)
    calls = _fail_rmdir(monkeypatch, code)
    with worker_paths.open_workdir(tmp_path) as root, worker_paths.open_workdir(tmp_path / "issues") as issues:
        got = spec._remove_empty_dirs({(): root, ("issues",): issues}, ["issues/5300/design.md", "issues/5301/design.md"])
    assert got == [] and calls == ["5300", "5301"]


@pytest.mark.parametrize("code", (errno.ENOTDIR, *_UNRELATED))
def test_remove_empty_dirs_raises_other_errnos_including_enotdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int) -> None:
    _spec_dirs(tmp_path)
    _fail_rmdir(monkeypatch, code)
    with (
        worker_paths.open_workdir(tmp_path) as root,
        worker_paths.open_workdir(tmp_path / "issues") as issues,
        pytest.raises(OSError) as info,
    ):
        spec._remove_empty_dirs({(): root, ("issues",): issues}, ["issues/5300/design.md"])
    assert info.value.errno == code
