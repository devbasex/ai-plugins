"""作業場所の差分に UTF-8 でないファイルがあっても、差分を読めて工程が止まらない（#6175）。"""

from __future__ import annotations

from pathlib import Path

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
