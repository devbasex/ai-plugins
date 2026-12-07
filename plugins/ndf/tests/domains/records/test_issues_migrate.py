"""issues_migrate の片付けの単体テスト（Git を起動しない。`issues/` に見立てた一時のディレクトリで確かめる）。"""

from __future__ import annotations

import errno
from pathlib import Path

import pytest

from ndf.contracts import worker_paths
from ndf.domains.records import issues_migrate_moves
from ndf.domains.records.issues_decide import MigrateRecord


def _key(path: Path) -> tuple[int, int]:
    st = path.stat()
    return (st.st_dev, st.st_ino)


def test_remove_created_dir_removes_only_its_own_empty_directory_without_noreplace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("mine", "filled", "replaced"):
        (tmp_path / name).mkdir()
    (tmp_path / "filled/notes.md").write_text("user's work\n", encoding="utf-8")
    made = {name: _key(tmp_path / name) for name in ("mine", "filled")}
    # 上書きしない名前の変更をずっと使えない戻しでも片付けられる
    monkeypatch.setattr(issues_migrate_moves, "_renameat2", lambda *args: errno.EINVAL)
    with worker_paths.open_workdir(tmp_path) as issues:
        for name, key in {**made, "replaced": (0, 0)}.items():
            issues_migrate_moves.remove_created_dir(issues, name, key)
        issues_migrate_moves.remove_created_dir(issues, "missing", (0, 0))
    assert not (tmp_path / "mine").exists() and (tmp_path / "replaced").is_dir()
    assert (tmp_path / "filled/notes.md").read_text(encoding="utf-8") == "user's work\n"


def test_settle_staging_drops_a_created_entry_the_user_took_over_while_stopped(tmp_path: Path) -> None:
    temp = f"{issues_migrate_moves.STAGING_PREFIX}{'0' * 16}"
    for name in (temp, "4061-4062", "5"):
        (tmp_path / name).mkdir()
    created = {"5": _key(tmp_path / temp), "4061-4062": _key(tmp_path / "4061-4062"), "9": (0, 0)}
    # issues/5 は一時の名前のまま止まり、止まっている間に利用者が本来の名前を作った。issues/4061-4062 は公開済み、issues/9 は消えている
    record = MigrateRecord(head="h", commit="c", stage="built", created=created, staging={"5": temp, "4061-4062": "x", "9": "y"})
    with worker_paths.open_workdir(tmp_path) as issues:
        got = issues_migrate_moves.settle_staging(issues, record)
    assert got.staging == {} and got.created == {"4061-4062": created["4061-4062"]}
    assert not (tmp_path / temp).exists() and (tmp_path / "5").is_dir() and (tmp_path / "4061-4062").is_dir()
