"""`issues_migrate_moves.move_back`・`stuck_sources` の今の振る舞い（I-006 で Issue のディレクトリの走査をまとめる前に固定する）。"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from ndf.contracts import worker_paths
from ndf.domains.records import issues_migrate_moves
from ndf.domains.records.issues_decide import MigrateRecord, Move
from ndf.domains.records.issues_migrate_record import MigrateError


def _root(tmp_path: Path) -> Path:
    issues = tmp_path / "issues"
    issues.mkdir(mode=0o755)
    os.chmod(issues, 0o755)
    return tmp_path


def _dir(root: Path, name: str) -> Path:
    path = root / "issues" / name
    path.mkdir(mode=0o755)
    os.chmod(path, 0o755)
    return path


def _key(path: Path) -> tuple[int, int]:
    st = path.lstat()
    return (st.st_dev, st.st_ino)


def _move(folder: str, doc: str = "design") -> Move:
    return Move(source=f"issues/issue-{folder}-{doc}.md", target=f"issues/{folder}/{doc}.md", index=True, worktree=True)


def _moved(root: Path, m: Move, text: str = "doc\n") -> tuple[int, int]:
    """`m` を移し終えた状態を作り、移し先のファイルの（デバイス, i ノード）を返す。"""
    target = root / m.target
    target.write_text(text, encoding="utf-8")
    return _key(target)


def _record(moves: tuple[Move, ...], **kw: object) -> MigrateRecord:
    return MigrateRecord(head="h", commit="c", stage="built", moves=moves, **kw)  # type: ignore[arg-type]


def _names(path: Path) -> list[str]:
    return sorted(p.name for p in path.iterdir())


@pytest.fixture
def opened(monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """`issues/` の下で開いた Issue のディレクトリの順と、同時に開いていた数の最大を記録する。"""
    seen: dict[str, object] = {"order": [], "max": 0, "now": 0}
    real = worker_paths.open_subdir

    @contextlib.contextmanager
    def tracking(parent: worker_paths.WorkDir, name: str, *a: object, **kw: object) -> Iterator[worker_paths.WorkDir]:
        with real(parent, name, *a, **kw) as folder:  # type: ignore[arg-type]
            seen["order"].append(name)  # type: ignore[union-attr]
            seen["now"] = int(seen["now"]) + 1  # type: ignore[arg-type]
            seen["max"] = max(int(seen["max"]), int(seen["now"]))  # type: ignore[arg-type]
            try:
                yield folder
            finally:
                seen["now"] = int(seen["now"]) - 1  # type: ignore[arg-type]

    monkeypatch.setattr(worker_paths, "open_subdir", tracking)
    return seen


def test_without_inodes_created_or_staging_returns_empty_and_does_not_open_issues(tmp_path: Path) -> None:
    # issues/ が無くても戻せる（開かない）
    assert issues_migrate_moves.move_back(tmp_path, _record((_move("5"),))) == []
    assert issues_migrate_moves.stuck_sources(tmp_path, _record((_move("5"),))) == set()
    assert not (tmp_path / "issues").exists()


def test_moves_files_back_and_removes_the_created_empty_directories(tmp_path: Path, opened: dict[str, object]) -> None:
    root = _root(tmp_path)
    a, b, c = _move("5"), _move("5", "plan"), _move("9")
    folder5, folder9 = _dir(root, "5"), _dir(root, "9")
    inodes = {m.source: _moved(root, m, m.source) for m in (a, b, c)}
    record = _record((a, b, c), inodes=inodes, created={"5": _key(folder5)})
    assert issues_migrate_moves.move_back(root, record) == []
    for m in (a, b, c):
        assert (root / m.source).read_text(encoding="utf-8") == m.source
        assert _key(root / m.source) == inodes[m.source]
    # 作った issues/5 は空になって消え、前からあった issues/9 は残る
    assert _names(root / "issues") == ["9", "issue-5-design.md", "issue-5-plan.md", "issue-9-design.md"]
    assert _names(folder9) == []
    # Issue のディレクトリは最初に現れた順に 1 つずつ開いて閉じる
    assert opened["order"] == ["5", "9"] and opened["max"] == 1 and opened["now"] == 0


def test_a_pair_present_at_both_paths_is_stuck_and_left_in_place(tmp_path: Path) -> None:
    root = _root(tmp_path)
    a, b = _move("5"), _move("7")
    folder5 = _dir(root, "5")
    _dir(root, "7")
    inodes = {m.source: _moved(root, m) for m in (a, b)}
    (root / a.source).write_text("user\n", encoding="utf-8")
    (root / b.source).write_text("user\n", encoding="utf-8")
    record = _record((b, a), inodes=inodes, created={"5": _key(folder5)})
    assert issues_migrate_moves.stuck_sources(root, record) == {a.source, b.source}
    assert issues_migrate_moves.move_back(root, record) == [b.source, a.source]  # 組の現れた順
    assert (root / a.target).read_text(encoding="utf-8") == "doc\n"
    assert (root / a.source).read_text(encoding="utf-8") == "user\n"
    assert folder5.is_dir()  # 空でない作ったディレクトリは残す


def test_a_different_file_at_the_target_and_a_missing_folder_are_skipped(tmp_path: Path) -> None:
    root = _root(tmp_path)
    a, b, c = _move("5"), _move("8"), _move("6")
    _dir(root, "5")
    _dir(root, "6")
    (root / a.target).write_text("user's file\n", encoding="utf-8")
    inodes = {a.source: (0, 0), b.source: (0, 1), c.source: _moved(root, c)}
    (root / c.target).unlink()  # 戻し済み（移し先が無い）
    record = _record((a, b, c), inodes=inodes)
    assert issues_migrate_moves.stuck_sources(root, record) == set()
    assert issues_migrate_moves.move_back(root, record) == []
    assert (root / a.target).read_text(encoding="utf-8") == "user's file\n" and not (root / a.source).exists()
    assert not (root / "issues" / "8").exists() and not (root / c.source).exists()


def test_moves_without_an_inode_record_are_not_visited(tmp_path: Path, opened: dict[str, object]) -> None:
    root = _root(tmp_path)
    a, b = _move("5"), _move("9")
    _dir(root, "5")
    (tmp_path / "elsewhere").mkdir()
    (root / "issues" / "9").symlink_to(tmp_path / "elsewhere")  # 開けば止まるが、記録の無い組は開かない
    record = _record((a, b), inodes={a.source: _moved(root, a)})
    assert issues_migrate_moves.stuck_sources(root, record) == set()
    assert issues_migrate_moves.move_back(root, record) == []
    assert (root / a.source).is_file()
    assert opened["order"] == ["5", "5"]


def test_created_only_record_removes_directories_without_visiting_moves(tmp_path: Path, opened: dict[str, object]) -> None:
    root = _root(tmp_path)
    folder = _dir(root, "5")
    record = _record((_move("5"),), created={"5": _key(folder), "6": (0, 0)})
    assert issues_migrate_moves.move_back(root, record) == []
    assert _names(root / "issues") == [] and opened["order"] == []


def test_a_leftover_staging_directory_is_removed(tmp_path: Path) -> None:
    root = _root(tmp_path)
    temp = f"{issues_migrate_moves.STAGING_PREFIX}{'0' * 16}"
    staged = _dir(root, temp)
    record = _record((_move("5"),), created={"5": _key(staged)}, staging={"5": temp})
    assert issues_migrate_moves.move_back(root, record) == []
    assert _names(root / "issues") == []


def test_an_unsafe_issue_directory_stops_as_a_precondition(tmp_path: Path) -> None:
    root = _root(tmp_path)
    a = _move("5")
    (tmp_path / "elsewhere").mkdir()
    (root / "issues" / "5").symlink_to(tmp_path / "elsewhere")
    record = _record((a,), inodes={a.source: (0, 0)})
    for call in (issues_migrate_moves.move_back, issues_migrate_moves.stuck_sources):
        with pytest.raises(MigrateError) as raised:
            call(root, record)
        assert raised.value.kind == "precondition" and "issues/5" in str(raised.value)


def test_a_missing_issues_directory_stops_as_a_precondition(tmp_path: Path) -> None:
    a = _move("5")
    record = _record((a,), inodes={a.source: (0, 0)})
    for call in (issues_migrate_moves.move_back, issues_migrate_moves.stuck_sources):
        with pytest.raises(MigrateError) as raised:
            call(tmp_path, record)
        assert raised.value.kind == "precondition"
