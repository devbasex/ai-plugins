"""作業場所の差分: UTF-8 でないファイルがあっても読めて工程が止まらない（#6175）。途中のマージの相手によらず、この Issue の変更だけが載る（#6922）。
2 回目のレビューに載せる直した差分も、同じ読み方にする（#7087）。"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Callable

import pytest
from ndf.adapters.git import Git
from ndf.domains.run import flow, reviews

from .conftest import git
from .test_run import MAJOR, Fake, _with_phase, run_with_mode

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


def _second_review(repo: Path, fix: Callable[[Path], object]) -> str:
    """1 回目のレビューの指摘を、作業場所を渡した `fix` で直した後の、2 回目の指示の「直した差分」から後ろ。"""
    (repo / "old.php").write_bytes(SJIS)
    _commit(repo, "gone.txt", "消える本文\n")
    _with_phase(repo, "early")
    outside = Fake(repo)
    outside.findings = [[MAJOR], []]
    ask = outside.ask

    def ask_and_fix(prompt: str, worktree: Path, *args: object, **options: object) -> object:
        if outside.calls.count("review") == 1:
            fix(worktree)
        return ask(prompt, worktree, *args, **options)  # type: ignore[arg-type]

    outside.ask = ask_and_fix  # type: ignore[method-assign, assignment]
    data = run_with_mode(repo, outside)
    assert data["reviews"] == 2, data["reason"]
    return next(p for p in outside.prompts if "直した差分:" in p).split("直した差分:")[1]


def test_1_回目のレビューの後に_UTF8_でないファイルを直しても_2_回目の指示に置換文字で載る(repo: Path) -> None:
    fixed = _second_review(repo, lambda tree: (tree / "old.php").write_bytes(SJIS + "追記\n".encode("shift_jis")))

    assert "+++ b/old.php" in fixed and "\ufffd" in fixed


def test_直しで消したファイルは_2_回目の指示に消したことだけが載る(repo: Path) -> None:
    fixed = _second_review(repo, lambda tree: (tree / "gone.txt").unlink())

    assert "diff --git a/gone.txt b/gone.txt\ndeleted file mode" in fixed
    assert "消える本文" not in fixed


def test_前のレビューの_tree_が残っていなければ_直した差分は読めないと載せて止まらない(repo: Path) -> None:
    data = {"reviews": 1, "review_tree": "0" * 39 + "1"}

    assert "（読めない）" in reviews._previous_note(Git(repo), data, [], 2)
