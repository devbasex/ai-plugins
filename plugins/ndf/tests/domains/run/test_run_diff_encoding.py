"""作業場所の差分: UTF-8 でないファイルがあっても読めて工程が止まらない（#6175）。途中のマージの相手によらず、この Issue の変更だけが載る（#6922）。"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from ndf.domains.run import flow

from .conftest import git

SJIS = "日本語のテンプレート\n".encode("shift_jis")


def _job(tree: Path) -> flow.Job:
    data = {"worktree": str(tree), "remote": "origin", "base": "main"}
    return flow.Job(7, tree / ".ndf/run", tree, None, data)  # type: ignore[arg-type]


def test_UTF8_でないファイルの変更と削除があっても差分を返す(repo: Path) -> None:
    (repo / "old.php").write_bytes(SJIS)
    (repo / "kept.php").write_bytes(SJIS)
    git(repo, "add", "-A")
    git(repo, "commit", "-m", "Shift_JIS のファイル")
    git(repo, "push")
    (repo / "old.php").unlink()
    (repo / "kept.php").write_bytes(SJIS + "追記\n".encode("shift_jis"))

    diff = _job(repo).worktree_diff()

    assert "old.php" in diff and "kept.php" in diff
    assert "�" in diff  # 変更の行は置換文字で載る
    assert diff.split("diff --git a/old.php")[1].count("\n-") == 0  # 削除の本文は出さない


def _commit(tree: Path, name: str, text: str) -> None:
    (tree / name).write_text(text)
    git(tree, "add", "-A")
    git(tree, "commit", "-m", name)


def test_作業ブランチの続きをマージして衝突した間も_push_済みの変更を差分に載せ_マージ先の変更は載せない(
    repo: Path, tmp_path: Path
) -> None:
    other = tmp_path / "other"
    git(repo, "checkout", "-b", "run/7")
    _commit(repo, "shared.txt", "共有\n")
    git(repo, "push", "origin", "run/7")
    git(tmp_path, "clone", str(tmp_path / "origin.git"), str(other))
    _commit(other, "base.txt", "マージ先の変更\n")
    git(other, "push", "origin", "main")
    git(other, "checkout", "run/7")
    git(other, "merge", "-m", "main をマージする", "main")  # 続きは、手元より新しいマージ先も含む
    _commit(other, "pushed.txt", "push 済み\n")
    _commit(other, "a.txt", "続き\n")
    git(other, "push", "origin", "run/7")
    _commit(repo, "a.txt", "手元\n")
    git(repo, "fetch", "origin")
    with pytest.raises(subprocess.CalledProcessError):
        git(repo, "merge", "origin/run/7")
    (repo / "a.txt").write_text("解いた\n")

    diff = _job(repo).worktree_diff()

    assert all(f"+++ b/{name}" in diff for name in ("a.txt", "shared.txt", "pushed.txt"))
    assert "base.txt" not in diff
