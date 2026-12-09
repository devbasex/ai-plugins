"""`issues_migrate_moves.noreplace_usable` の今の振る舞い（上書きしない名前の変更を `issues/` の中で試す。I-005 の前に固定する）。"""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path

import pytest

from ndf.contracts import noreplace
from ndf.domains.records import issues_migrate_moves
from ndf.domains.records.issues_decide import Move
from ndf.domains.records.issues_migrate_record import MigrateError


def _root(tmp_path: Path) -> Path:
    issues = tmp_path / "issues"
    issues.mkdir(mode=0o755)
    os.chmod(issues, 0o755)
    (issues / "keep.md").write_text("user\n", encoding="utf-8")
    return tmp_path


def _names(root: Path) -> list[str]:
    return sorted(p.name for p in (root / "issues").iterdir())


def _move(folder: str, *, worktree: bool = True) -> Move:
    return Move(source=f"issues/issue-{folder}-design.md", target=f"issues/{folder}/design.md", index=True, worktree=worktree)


def test_usable_returns_true_and_leaves_no_probe_files(tmp_path: Path) -> None:
    root = _root(tmp_path)
    assert issues_migrate_moves.noreplace_usable(root, []) is True
    assert _names(root) == ["keep.md"]


@pytest.mark.parametrize("code", [errno.ENOSYS, errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP])
def test_unsupported_returns_false_and_leaves_no_probe_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: int) -> None:
    root = _root(tmp_path)
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(noreplace, "renameat", lambda _s, name, _d, new: (calls.append((name, new)), code)[1])
    assert issues_migrate_moves.noreplace_usable(root, []) is False
    assert _names(root) == ["keep.md"]
    # 試すのは 1 回だけで、作った試験のファイルを別の名前へ移す（名前の付け方は固定しない）
    assert len(calls) == 1 and calls[0][0] != calls[0][1]


def test_other_errors_propagate_and_the_probe_files_are_dropped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _root(tmp_path)
    monkeypatch.setattr(noreplace, "renameat", lambda *_a: errno.EXDEV)
    with pytest.raises(OSError) as raised:
        issues_migrate_moves.noreplace_usable(root, [])
    assert raised.value.errno == errno.EXDEV and not isinstance(raised.value, noreplace.NoReplaceUnsupported)
    assert _names(root) == ["keep.md"]


def test_an_existing_name_at_the_probe_target_is_not_treated_as_unsupported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _root(tmp_path)
    monkeypatch.setattr(noreplace, "renameat", lambda *_a: errno.EEXIST)
    with pytest.raises(FileExistsError):
        issues_migrate_moves.noreplace_usable(root, [])
    assert _names(root) == ["keep.md"]


def test_an_existing_target_in_the_probe_directory_is_kept_with_its_content(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _root(tmp_path)
    boxes: list[str] = []
    targets: list[str] = []

    def collide(_src_fd: int, _name: str, dst_fd: int, new: str) -> int:
        # 同じ利用者の別のプロセスが、試験専用のディレクトリの移し先の名前へ先にファイルを置いた
        fd = os.open(new, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=dst_fd)
        os.write(fd, b"other process\n")
        os.close(fd)
        boxes.extend(n for n in _names(root) if n != "keep.md")
        targets.append(new)
        return errno.EEXIST

    monkeypatch.setattr(noreplace, "renameat", collide)
    with pytest.raises(FileExistsError):
        issues_migrate_moves.noreplace_usable(root, [])
    # 作った試験のファイルだけを消し、元からあった移し先はディレクトリごと中身も残す
    assert len(boxes) == 1 and _names(root) == sorted(["keep.md", boxes[0]])
    box = root / "issues" / boxes[0]
    assert [p.name for p in box.iterdir()] == targets
    assert (box / targets[0]).read_text(encoding="utf-8") == "other process\n"


def test_files_placed_in_issues_under_the_probe_names_are_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _root(tmp_path)
    placed: list[str] = []

    def race(_src_fd: int, name: str, _dst_fd: int, new: str) -> int:
        # 試験の最中に、ほかの書き手が試験と同じ名前のファイルを issues/ の直下へ置く
        for n in (name, new):
            (root / "issues" / n).write_text("user's file\n", encoding="utf-8")
            placed.append(n)
        return errno.EEXIST

    monkeypatch.setattr(noreplace, "renameat", race)
    with pytest.raises(FileExistsError):
        issues_migrate_moves.noreplace_usable(root, [])
    # 消すのは試験専用のディレクトリの中だけで、issues/ の直下に置かれたファイルは中身ごと残る
    assert _names(root) == sorted(["keep.md", *placed])
    assert all((root / "issues" / n).read_text(encoding="utf-8") == "user's file\n" for n in placed)


def test_the_probe_is_a_regular_file_in_a_private_directory_under_issues(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _root(tmp_path)
    seen: list[tuple[bool, int, int, bool]] = []

    def check(src_fd: int, name: str, dst_fd: int, _new: str) -> int:
        st = os.stat(name, dir_fd=src_fd, follow_symlinks=False)
        box = os.fstat(src_fd)
        under_issues = os.path.samestat(os.stat("..", dir_fd=src_fd), os.stat(root / "issues"))
        seen.append((under_issues, box.st_mode & 0o777, st.st_mode & 0o777, src_fd == dst_fd))
        assert st.st_size == 0 and stat.S_ISREG(st.st_mode)
        return errno.EINVAL

    monkeypatch.setattr(noreplace, "renameat", check)
    assert issues_migrate_moves.noreplace_usable(root, []) is False
    assert seen == [(True, 0o700 & ~_umask(), 0o600 & ~_umask(), True)]
    assert _names(root) == ["keep.md"]


def _umask() -> int:
    old = os.umask(0)
    os.umask(old)
    return old


def test_existing_target_issue_directories_are_opened_and_missing_ones_are_skipped(tmp_path: Path) -> None:
    root = _root(tmp_path)
    (root / "issues" / "5").mkdir(mode=0o755)
    os.chmod(root / "issues" / "5", 0o755)
    assert issues_migrate_moves.noreplace_usable(root, [_move("5"), _move("9")]) is True
    assert _names(root) == ["5", "keep.md"]  # 無い Issue のディレクトリは作らない


def test_an_unsafe_target_issue_directory_stops_before_the_probe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _root(tmp_path)
    (tmp_path / "elsewhere").mkdir()
    (root / "issues" / "5").symlink_to(tmp_path / "elsewhere")
    calls: list[object] = []
    monkeypatch.setattr(noreplace, "renameat", lambda *a: calls.append(a) or 0)
    with pytest.raises(MigrateError) as raised:
        issues_migrate_moves.noreplace_usable(root, [_move("5")])
    assert raised.value.kind == "precondition" and "issues/5" in str(raised.value)
    assert calls == [] and _names(root) == ["5", "keep.md"]


def test_a_shared_target_issue_directory_stops(tmp_path: Path) -> None:
    root = _root(tmp_path)
    (root / "issues" / "5").mkdir()
    os.chmod(root / "issues" / "5", 0o777)
    with pytest.raises(MigrateError) as raised:
        issues_migrate_moves.noreplace_usable(root, [_move("5")])
    assert raised.value.kind == "precondition"


def test_moves_without_a_worktree_file_are_not_checked(tmp_path: Path) -> None:
    root = _root(tmp_path)
    (tmp_path / "elsewhere").mkdir()
    (root / "issues" / "5").symlink_to(tmp_path / "elsewhere")
    assert issues_migrate_moves.noreplace_usable(root, [_move("5", worktree=False)]) is True


def test_an_issues_link_stops_as_a_precondition(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "issues").symlink_to(tmp_path / "real")
    with pytest.raises(MigrateError) as raised:
        issues_migrate_moves.noreplace_usable(tmp_path, [])
    assert raised.value.kind == "precondition"
    assert list((tmp_path / "real").iterdir()) == []


def test_a_missing_issues_directory_stops_as_a_precondition(tmp_path: Path) -> None:
    with pytest.raises(MigrateError) as raised:
        issues_migrate_moves.noreplace_usable(tmp_path, [])
    assert raised.value.kind == "precondition"
