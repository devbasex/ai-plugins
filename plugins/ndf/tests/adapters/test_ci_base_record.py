"""マージ先の確かめの記録（`ci_base_record`）: ブランチごとの保存先と、欄ごとの更新と、古い組を書かない規則（#5231 の決定 7）。"""

from __future__ import annotations

from pathlib import Path

import filelock
import git_sandbox
import pytest

from ndf import ci_base_record as record
from ndf.adapters.git import Git
from ndf.core import places
from ndf.domains.worktree import merged

BRANCH = "sprint/x-u1-aaaaaaaa"
# git を起動しないテストの SHA（実在しなくてよい）
SHA_A, SHA_B = "a" * 40, "b" * 40


def _repo(path: Path) -> Path:
    path.mkdir()
    git_sandbox.sh(path, "init", "-q", "-b", "main")
    _commit(path, "base")
    return path


def _commit(repo: Path, message: str) -> str:
    git_sandbox.sh(repo, "commit", "-q", "--allow-empty", "-m", message, identity=True)
    return git_sandbox.sh(repo, "rev-parse", "HEAD", strip=True)


class History:
    """`base` の後に `child` があり、`other` は `base` から分かれた別の枝のコミット。"""

    def __init__(self, repo: Path) -> None:
        self.git = Git(repo)
        self.base = git_sandbox.sh(repo, "rev-parse", "HEAD", strip=True)
        self.child = _commit(repo, "child")
        git_sandbox.sh(repo, "switch", "-q", "-c", "other", self.base)
        self.other = _commit(repo, "other")
        git_sandbox.sh(repo, "switch", "-q", "main")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return _repo(tmp_path / "repo")


@pytest.fixture
def history(repo: Path) -> History:
    return History(repo)


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "record.json"


def _check(base: str, unit: str, result: str = record.CLEAN, at: float = 10.0) -> record.CheckField:
    return record.CheckField(at, record.Pair(base, unit), result, (), "")


OUTSIDE = record.OutsideField(SHA_A, ("other/file.py",), "")


class NoGit:
    """git を起動したら失敗する `Git`。"""

    def is_ancestor(self, ancestor: str, descendant: str) -> bool:
        raise AssertionError("git を起動しない")


def test_branch_key_is_the_head_of_the_sha256_of_the_whole_name() -> None:
    assert record.branch_key("design/5214-ndf-cli-u1") == "8ad5168e920843e6"
    assert record.branch_key("a/b") != record.branch_key("a__b")


def test_base_record_path_is_the_same_from_every_worktree_and_creates_nothing(repo: Path, tmp_path: Path) -> None:
    linked = tmp_path / "linked"
    git_sandbox.sh(repo, "worktree", "add", "-q", "-b", "side", str(linked))
    got = record.base_record_path(repo, "o/r", BRANCH)
    assert got == repo / ".ndf" / "var" / "base-check" / "o__r" / f"{record.branch_key(BRANCH)}.json"
    assert record.base_record_path(linked, "o/r", BRANCH) == got
    assert record.record_branches(repo, "o/r", "sprint/x-u") == ()
    assert not (repo / ".ndf").exists()


def test_writable_path_creates_the_ignored_folder(repo: Path) -> None:
    got = record.writable_path(repo, "o/r", BRANCH)
    assert got == record.base_record_path(repo, "o/r", BRANCH) and got.parent.is_dir()
    assert (repo / ".ndf" / "var" / ".gitignore").read_text(encoding="utf-8").strip() == "*"
    assert git_sandbox.sh(repo, "status", "--porcelain") == ""


def test_record_branches_does_not_start_git(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    record.put_outside(record.writable_path(repo, "o/r", BRANCH), BRANCH, OUTSIDE)
    places.forget()

    def no_git(cwd: Path) -> Path:
        raise AssertionError("git を起動しない")

    monkeypatch.setattr(places, "main_dir", no_git)
    monkeypatch.setattr(places, "common_dir", no_git)
    assert record.record_branches(repo, "o/r", "sprint/x-u") == (BRANCH,)


def test_record_branches_returns_only_the_branches_with_the_prefix(repo: Path) -> None:
    for branch in (BRANCH, "sprint/x-u2-bbbbbbbb", "sprint/y-u1-cccccccc", "sprint/x"):
        record.put_outside(record.writable_path(repo, "o/r", branch), branch, OUTSIDE)
    record.put_outside(record.writable_path(repo, "o/other", "sprint/x-u9"), "sprint/x-u9", OUTSIDE)
    assert sorted(record.record_branches(repo, "o/r", "sprint/x" + record.UNIT_INFIX)) == [BRANCH, "sprint/x-u2-bbbbbbbb"]


def test_each_field_is_written_without_dropping_the_others(path: Path) -> None:
    record.put_outside(path, BRANCH, OUTSIDE)
    check = record.CheckField(10.0, record.Pair(SHA_A, SHA_B), record.CONFLICT, ("a.py",), "")
    assert record.put_check(path, BRANCH, check, NoGit()) is True
    assert record.read_base_record(path) == record.Record(BRANCH, check, OUTSIDE, None)

    failure = record.FailField(20.0, "取得できない")
    record.put_failure(path, BRANCH, failure)
    assert record.read_base_record(path) == record.Record(BRANCH, check, OUTSIDE, failure)

    newer = record.OutsideField(SHA_B, (), "")
    record.put_outside(path, BRANCH, newer)
    assert record.read_base_record(path) == record.Record(BRANCH, check, newer, failure)


def test_put_check_overwrites_the_same_pair_without_git(path: Path) -> None:
    record.put_check(path, BRANCH, _check(SHA_A, SHA_B), NoGit())
    again = _check(SHA_A, SHA_B, record.CONFLICT, 11.0)
    assert record.put_check(path, BRANCH, again, NoGit()) is True
    assert record.read_base_record(path).check == again


@pytest.mark.parametrize("stale", ["base", "unit"])
def test_put_check_does_not_write_an_older_pair(path: Path, history: History, stale: str) -> None:
    held = _check(history.child, history.child)
    record.put_check(path, BRANCH, held, history.git)
    old = _check(history.base, history.child) if stale == "base" else _check(history.child, history.base)
    assert record.put_check(path, BRANCH, old, history.git) is False
    assert record.read_base_record(path).check == held


@pytest.mark.parametrize("moved", ["base", "unit"])
def test_put_check_writes_a_newer_pair(path: Path, history: History, moved: str) -> None:
    record.put_check(path, BRANCH, _check(history.base, history.base), history.git)
    new = _check(history.child, history.base) if moved == "base" else _check(history.base, history.child)
    assert record.put_check(path, BRANCH, new, history.git) is True
    assert record.read_base_record(path).check == new


def test_is_older_follows_the_ancestry(history: History) -> None:
    base, child, other = history.base, history.child, history.other
    held = record.Pair(child, child)
    assert record.is_older(history.git, held, record.Pair(base, child))
    assert record.is_older(history.git, held, record.Pair(child, base))
    assert not record.is_older(history.git, record.Pair(base, base), record.Pair(child, base))
    assert not record.is_older(history.git, held, record.Pair(other, child))
    assert not record.is_older(history.git, held, held)


def test_is_older_treats_an_unreadable_sha_as_not_older(history: History) -> None:
    held = record.Pair(history.child, history.child)
    assert not record.is_older(history.git, held, record.Pair("0" * 40, history.child))


def test_a_lock_timeout_raises_and_leaves_the_file(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    record.put_outside(path, BRANCH, OUTSIDE)
    before = path.read_bytes()

    class Busy:
        def __enter__(self) -> None:
            raise filelock.Timeout("held")

        def __exit__(self, *exc: object) -> None:
            return None

    monkeypatch.setattr(record, "_file_lock", lambda _path: Busy())
    with pytest.raises(filelock.Timeout):
        record.put_failure(path, BRANCH, record.FailField(1.0, "x"))
    assert path.read_bytes() == before


def test_a_failed_replace_raises_and_leaves_no_temporary_file(path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    record.put_outside(path, BRANCH, OUTSIDE)
    before = path.read_bytes()

    def full(src: str, dst: str) -> None:
        raise OSError("空きが無い")

    monkeypatch.setattr(record.os, "replace", full)
    with pytest.raises(OSError):
        record.put_failure(path, BRANCH, record.FailField(1.0, "x"))
    assert path.read_bytes() == before
    assert not list(path.parent.glob("*.tmp"))


@pytest.mark.parametrize("text", ["{", "[]", '{"branch": 1}', '{"branch": "b", "check": {"at": 1}, "outside": null, "failure": null}'])
def test_a_broken_record_reads_as_empty_and_is_overwritten(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")
    assert record.read_base_record(path) == record.EMPTY
    record.put_outside(path, BRANCH, OUTSIDE)
    assert record.read_base_record(path) == record.Record(BRANCH, None, OUTSIDE, None)


def test_outside_files_reads_only_the_outside_field(path: Path) -> None:
    assert record.outside_files(path) == ()
    record.put_failure(path, BRANCH, record.FailField(1.0, "x"))
    assert record.outside_files(path) == ()
    record.put_outside(path, BRANCH, OUTSIDE)
    assert record.outside_files(path) == ("other/file.py",)


@pytest.fixture
def main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """記録の保存先の起点（Git を起動しない。メインディレクトリを求める処理を差し替える）。"""
    root = tmp_path / "main"
    root.mkdir()
    monkeypatch.setattr(places, "layout_main_dir", lambda cwd: root)
    return root


def _stored(main: Path, branch: str = BRANCH) -> Path:
    """`branch` の記録を、`writable_path` と同じ位置へ書く。"""
    target = record.base_record_path(main, "o/r", branch)
    target.parent.mkdir(parents=True, exist_ok=True)
    record.put_outside(target, branch, OUTSIDE)
    return target


def test_remove_record_deletes_only_the_branch_record(main: Path) -> None:
    target, kept = _stored(main), _stored(main, "sprint/x-u2-bbbbbbbb")
    record.remove_record(main, "o/r", BRANCH)
    record.remove_record(main, "o/r", BRANCH)  # 無い記録は何もしない
    assert not target.exists() and kept.exists()


def test_remove_record_ignores_a_file_it_cannot_delete(main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = _stored(main)

    def denied(*args: object, **kwargs: object) -> None:
        raise PermissionError("denied")

    monkeypatch.setattr(record.os, "rename", denied)
    record.remove_record(main, "o/r", BRANCH)
    assert target.exists()


def _replace_with_copy(target: Path, text: bytes) -> None:
    """同じ利用者が、同じ名前へ別のファイル（新しい inode）を置き換える。"""
    fresh = target.parent / "fresh"
    fresh.write_bytes(text)
    fresh.chmod(0o600)
    fresh.replace(target)


def test_remove_record_puts_back_a_file_swapped_in_after_the_check(main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = _stored(main)
    copy = target.read_bytes()
    real_rename = record.os.rename

    def swapped_then_renamed(src: str, dst: str, **kwargs: int) -> None:
        _replace_with_copy(target, copy)  # 確かめた後、取り出す直前に差し替える（中身は記録と同じ）
        real_rename(src, dst, **kwargs)

    monkeypatch.setattr(record.os, "rename", swapped_then_renamed)
    record.remove_record(main, "o/r", BRANCH)
    assert target.read_bytes() == copy
    assert sorted(p.name for p in target.parent.iterdir()) == [".lock", target.name]


def _left(target: Path, inode: tuple[int, int]) -> Path:
    return target.parent / f".{target.name}.{inode[0]}-{inode[1]}.{'0' * 32}.removing"


def _inode_of(path: Path) -> tuple[int, int]:
    st = path.lstat()
    return (st.st_dev, st.st_ino)


def test_remove_record_finishes_a_removal_stopped_after_taking_the_record(main: Path) -> None:
    target = _stored(main)
    left = _left(target, _inode_of(target))
    target.rename(left)
    record.remove_record(main, "o/r", BRANCH)
    assert sorted(p.name for p in target.parent.iterdir()) == [".lock"]


def test_remove_record_leaves_a_taken_file_whose_inode_was_not_checked(main: Path) -> None:
    target = _stored(main)
    left = _left(target, (0, 0))  # 名前の inode と違う（取り出す直前に差し替えられたファイル）
    target.rename(left)
    record.remove_record(main, "o/r", BRANCH)
    assert left.exists() and not target.exists()


def test_remove_record_drops_only_the_extra_name_left_while_putting_back(main: Path) -> None:
    target = _stored(main)
    target.write_text("利用者のファイル", encoding="utf-8")
    left = _left(target, (0, 0))
    left.hardlink_to(target)  # 戻す途中（link の後、unlink の前）で止まった
    record.remove_record(main, "o/r", BRANCH)
    assert target.read_text(encoding="utf-8") == "利用者のファイル" and not left.exists()


def test_remove_record_keeps_a_file_swapped_in_while_reading(main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = _stored(main)
    real_read = record.worker_paths.read_bytes

    def swapped(wd: record.worker_paths.WorkDir, name: str, **kwargs: bool) -> object:
        data = real_read(wd, name, **kwargs)
        # 読んだ後に、同じ利用者が同じ名前へ別のファイル（中身は記録と同じ）を置き換える
        fresh = target.parent / "fresh"
        fresh.write_bytes(data or b"")
        fresh.chmod(0o600)
        fresh.replace(target)
        return data

    monkeypatch.setattr(record.worker_paths, "read_bytes", swapped)
    record.remove_record(main, "o/r", BRANCH)
    assert target.exists()


def test_remove_record_keeps_a_file_others_can_write(main: Path) -> None:
    target = _stored(main)
    target.chmod(0o666)  # ほかの利用者が書き込めるファイルは、NDF の記録と確かめられない
    record.remove_record(main, "o/r", BRANCH)
    assert target.exists()


def test_remove_record_skips_a_folder_others_can_write(main: Path) -> None:
    target = _stored(main)
    target.parent.chmod(0o777)
    try:
        record.remove_record(main, "o/r", BRANCH)
    finally:
        target.parent.chmod(0o755)
    assert target.exists()


def test_remove_record_keeps_the_users_files_beside_the_records(main: Path, tmp_path: Path) -> None:
    target = _stored(main)
    saved = target.read_bytes()
    beside, elsewhere = target.parent / "diagnosis.json", tmp_path / "diagnosis.json"
    beside.write_bytes(saved)
    elsewhere.write_bytes(saved)
    record.remove_record(main, "o/r", BRANCH)
    assert not target.exists() and beside.read_bytes() == saved and elsewhere.read_bytes() == saved
    assert sorted(p.name for p in target.parent.iterdir()) == [".lock", "diagnosis.json"]


def test_a_write_without_create_does_not_bring_back_a_removed_record(main: Path) -> None:
    target = _stored(main)
    record.remove_record(main, "o/r", BRANCH)
    assert record.put_check(target, BRANCH, _check(SHA_A, SHA_B), NoGit(), create=False) is False
    assert record.put_failure(target, BRANCH, record.FailField(1.0, "x"), create=False) is False
    assert not target.exists()
    assert record.put_outside(target, BRANCH, OUTSIDE, create=False) is False
    assert record.put_outside(target, BRANCH, OUTSIDE) is True and target.exists()
    assert record.put_failure(target, BRANCH, record.FailField(1.0, "x"), create=False) is True


def test_remove_record_does_not_follow_a_linked_folder(main: Path, tmp_path: Path) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    name = f"{record.branch_key(BRANCH)}.json"
    (elsewhere / name).write_text('{"branch": "%s", "check": null, "outside": null, "failure": null}' % BRANCH, encoding="utf-8")
    folder = record.base_record_path(main, "o/r", BRANCH).parent
    folder.parent.mkdir(parents=True)
    folder.symlink_to(elsewhere)
    record.remove_record(main, "o/r", BRANCH)
    assert (elsewhere / name).exists()


def test_remove_record_keeps_a_file_that_is_not_the_branch_record(main: Path) -> None:
    target = _stored(main)
    target.write_text("利用者のファイル", encoding="utf-8")
    record.remove_record(main, "o/r", BRANCH)
    assert target.read_text(encoding="utf-8") == "利用者のファイル"
    record.put_outside(target, "sprint/x-u9-other", OUTSIDE)
    record.remove_record(main, "o/r", BRANCH)
    assert target.exists()


def test_remove_record_takes_the_writers_lock(main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = _stored(main)
    seen: list[Path] = []

    class Held:
        def __init__(self, path: Path) -> None:
            seen.append(path)

        def __enter__(self) -> None:
            raise filelock.Timeout("held")

        def __exit__(self, *exc: object) -> None:
            return None

    monkeypatch.setattr(record, "_file_lock", Held)
    record.remove_record(main, "o/r", BRANCH)
    assert target.exists() and seen == [target]


def test_row_fields_of_an_empty_record_is_empty() -> None:
    assert record.row_fields(record.EMPTY) == {}


def test_row_fields_shows_the_check_and_the_outside_files() -> None:
    check = record.CheckField(10.0, record.Pair(SHA_A, SHA_B), record.CONFLICT, ("a.py",), "")
    got = record.row_fields(record.Record(BRANCH, check, OUTSIDE, None))
    assert got == {
        "base_check": {"result": record.CONFLICT, "at": 10.0, "files": ["a.py"], "reason": ""},
        "outside": {"files": ["other/file.py"], "reason": ""},
    }


@pytest.mark.parametrize("failed_at,shown", [(11.0, True), (9.0, False)])
def test_row_fields_shows_the_failure_only_when_newer_than_the_check(failed_at: float, shown: bool) -> None:
    rec = record.Record(BRANCH, _check(SHA_A, SHA_B), None, record.FailField(failed_at, "取得できない"))
    got = record.row_fields(rec)["base_check"]
    assert got["result"] == record.CLEAN
    assert (got.get("failed_at"), got.get("failed_reason")) == ((failed_at, "取得できない") if shown else (None, None))


def test_row_fields_shows_a_failure_without_a_check() -> None:
    rec = record.Record(BRANCH, None, None, record.FailField(5.0, "取得できない"))
    assert record.row_fields(rec) == {"base_check": {"failed_at": 5.0, "failed_reason": "取得できない"}}


def test_deleting_a_merged_branch_removes_its_record(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    git_sandbox.sh(repo, "branch", BRANCH)
    target = record.writable_path(repo, "o/r", BRANCH)
    record.put_outside(target, BRANCH, OUTSIDE)
    monkeypatch.setattr(Git, "remote_repo", lambda self, remote=None: pytest.fail("PR のリポジトリ名を使い、git を起動しない"))
    rec = merged.Record()
    merged._delete_branch(Git(repo), BRANCH, rec, "o/r")
    assert [i["result"] for i in rec.items] == ["deleted"] and not target.exists()


def test_an_absent_branch_still_removes_its_leftover_record(repo: Path) -> None:
    target = record.writable_path(repo, "o/r", BRANCH)
    record.put_outside(target, BRANCH, OUTSIDE)
    rec = merged.Record()
    merged._delete_branch(Git(repo), BRANCH, rec, "o/r")
    assert [i["result"] for i in rec.items] == ["absent"] and not target.exists()


def test_a_kept_branch_keeps_its_record(repo: Path) -> None:
    git_sandbox.sh(repo, "switch", "-q", "-c", BRANCH)
    _commit(repo, "not merged")
    git_sandbox.sh(repo, "switch", "-q", "main")
    target = record.writable_path(repo, "o/r", BRANCH)
    record.put_outside(target, BRANCH, OUTSIDE)
    rec = merged.Record()
    merged._delete_branch(Git(repo), BRANCH, rec, "o/r")
    assert [i["result"] for i in rec.items] == ["kept"] and target.exists()


def test_a_branch_without_a_repo_name_keeps_the_records(repo: Path) -> None:
    git_sandbox.sh(repo, "branch", BRANCH)
    target = record.writable_path(repo, "o/r", BRANCH)
    record.put_outside(target, BRANCH, OUTSIDE)
    rec = merged.Record()
    merged._delete_branch(Git(repo), BRANCH, rec)
    assert [i["result"] for i in rec.items] == ["deleted"] and target.exists()
