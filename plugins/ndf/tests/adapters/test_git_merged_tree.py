"""`merged_tree`: 2 つのコミットをメモリの上でマージしたツリーと衝突したファイル（`crossreview` とまとめの PR の確かめが共有する）。

`merge_check` は同じマージを、設定を持たない一時の bare リポジトリ（`scratch_repo`）で打つ。手元の git の設定で結果が変わらないことは
実 Git で、起動した git の終了コードの読み方は起動の関数を差し替えて確かめる（#5231）。
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path
from typing import NamedTuple

import git_sandbox
import pytest

from ndf.adapters import git as git_mod
from ndf.adapters import git_merge


def _commit(repo: Path, name: str, text: str, message: str) -> str:
    (repo / name).write_text(text, encoding="utf-8")
    git_sandbox.sh(repo, "add", "-A")
    git_sandbox.sh(repo, "commit", "-q", "-m", message)
    return git_sandbox.sh(repo, "rev-parse", "HEAD").strip()


def test_merged_tree_returns_the_tree_without_touching_the_working_copy(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    git_sandbox.sh(repo, "init", "-q", "-b", "main")
    git_sandbox.sh(repo, "config", "user.email", "t@example.com")
    git_sandbox.sh(repo, "config", "user.name", "t")
    base = _commit(repo, "a.txt", "a\n", "base")
    ours = _commit(repo, "b.txt", "b\n", "ours")
    git_sandbox.sh(repo, "switch", "-q", "-c", "theirs", base)
    theirs = _commit(repo, "c.txt", "c\n", "theirs")
    git_sandbox.sh(repo, "switch", "-q", "main")
    before = git_sandbox.sh(repo, "status", "--porcelain")
    tree, conflicted = git_merge.merged_tree(git_mod.Git(repo), ours, theirs)
    assert conflicted == () and git_mod.FULL_SHA.match(tree)
    assert sorted(git_sandbox.sh(repo, "ls-tree", "--name-only", tree).split()) == ["a.txt", "b.txt", "c.txt"]
    assert git_sandbox.sh(repo, "status", "--porcelain") == before


def test_merged_tree_reports_the_conflicting_files(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    git_sandbox.sh(repo, "init", "-q", "-b", "main")
    git_sandbox.sh(repo, "config", "user.email", "t@example.com")
    git_sandbox.sh(repo, "config", "user.name", "t")
    base = _commit(repo, "a.txt", "a\n", "base")
    ours = _commit(repo, "a.txt", "ours\n", "ours")
    git_sandbox.sh(repo, "switch", "-q", "-c", "theirs", base)
    theirs = _commit(repo, "a.txt", "theirs\n", "theirs")
    _, conflicted = git_merge.merged_tree(git_mod.Git(repo), ours, theirs)
    assert conflicted == ("a.txt",)


# 起動の関数を差し替えるテストの SHA（git を起動しないので実在しなくてよい）
UNIT, BASE, TREE = "a" * 40, "b" * 40, "c" * 40
BIG = "".join(f"line {n}\n" for n in range(20))
# 衝突を常に解いたことにするマージドライバと、改名を追わない設定
LOCAL_SETTINGS = (("merge.mine.driver", "true"), ("merge.renames", "false"))


class Pair(NamedTuple):
    repo: Path
    unit: str
    base: str


def _repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *init: str) -> Path:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    git_sandbox.sh(repo, "init", "-q", "-b", "main", *init)
    return repo


def _diverge(repo: Path, start: dict[str, str], unit: dict[str, str], base: dict[str, str], renamed: tuple[str, str] | None = None) -> Pair:
    """`start` のコミットから、ユニット（ブランチ `main`。`renamed` の改名もする）とマージ先（`base`）の 2 本を作る。"""

    def commit(files: dict[str, str], message: str) -> str:
        for name, text in files.items():
            (repo / name).write_text(text, encoding="utf-8")
        git_sandbox.sh(repo, "add", "-A")
        git_sandbox.sh(repo, "commit", "-q", "-m", message)
        return git_sandbox.sh(repo, "rev-parse", "HEAD", strip=True)

    commit(start, "start")
    git_sandbox.sh(repo, "switch", "-q", "-c", "base")
    theirs = commit(base, "base")
    git_sandbox.sh(repo, "switch", "-q", "main")
    if renamed:
        git_sandbox.sh(repo, "mv", *renamed)
    return Pair(repo, commit(unit, "unit"), theirs)


def _conflicting(repo: Path) -> Pair:
    """既定の設定では `f.txt` だけが衝突する組。ドライバ `mine` が効くと `f.txt` が解け、改名を追わないと `big.txt` が衝突する。"""
    start = {".gitattributes": "f.txt merge=mine\n", "f.txt": "f\n", "big.txt": BIG}
    return _diverge(repo, start, {"f.txt": "unit\n"}, {"f.txt": "base\n", "big.txt": BIG + "more\n"}, ("big.txt", "renamed.txt"))


def _check(pair: Pair) -> git_merge.MergeCheck:
    g = git_mod.Git(pair.repo)
    with git_merge.scratch_repo(g.common_dir() / "objects") as scratch:
        return git_merge.merge_check(scratch, pair.unit, pair.base)


def test_merge_check_returns_a_tree_the_original_repository_can_read(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pair = _diverge(_repo(tmp_path, monkeypatch), {"a.txt": "a\n"}, {"b.txt": "b\n"}, {"c.txt": "c\n"})
    before = git_sandbox.sh(pair.repo, "status", "--porcelain")
    got = _check(pair)
    assert not got.conflicted and got.files == ()
    git_sandbox.sh(pair.repo, "cat-file", "-e", f"{got.tree}^{{tree}}")  # 新しいツリーは元のリポジトリに書かれる
    assert sorted(git_sandbox.sh(pair.repo, "ls-tree", "--name-only", got.tree).split()) == ["a.txt", "b.txt", "c.txt"]
    assert git_sandbox.sh(pair.repo, "status", "--porcelain") == before


def test_merge_check_reports_the_conflicting_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    got = _check(_conflicting(_repo(tmp_path, monkeypatch)))
    assert got.conflicted and got.files == ("f.txt",)


def test_merge_check_ignores_the_settings_of_the_working_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pair = _conflicting(_repo(tmp_path, monkeypatch))
    for key, value in LOCAL_SETTINGS:
        git_sandbox.sh(pair.repo, "config", key, value)
    # 同じ作業場所の設定を読む merge-tree は別の結果を返す（設定が効く組であることの確かめ）
    assert git_merge.merged_tree(git_mod.Git(pair.repo), pair.unit, pair.base)[1] == ("big.txt",)
    got = _check(pair)
    assert got.conflicted and got.files == ("f.txt",)


def test_merge_check_ignores_the_settings_passed_by_the_parent_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pair = _conflicting(_repo(tmp_path, monkeypatch))
    monkeypatch.setenv("GIT_CONFIG_COUNT", str(len(LOCAL_SETTINGS)))
    for n, (key, value) in enumerate(LOCAL_SETTINGS):
        monkeypatch.setenv(f"GIT_CONFIG_KEY_{n}", key)
        monkeypatch.setenv(f"GIT_CONFIG_VALUE_{n}", value)
    got = _check(pair)
    assert got.conflicted and got.files == ("f.txt",)


def test_merge_check_follows_the_tracked_attributes_like_git_merge_in_the_unit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # `merge=union` は渡す順で結果が変わる。ユニットの作業場所で `git merge <マージ先>` を打ったツリーと同じになる
    start = {".gitattributes": "u.txt merge=union\n", "u.txt": "start\n"}
    pair = _diverge(_repo(tmp_path, monkeypatch), start, {"u.txt": "unit\n"}, {"u.txt": "base\n"})
    got = _check(pair)
    git_sandbox.sh(pair.repo, "merge", "-q", "--no-edit", pair.base)
    assert not got.conflicted and got.tree == git_sandbox.sh(pair.repo, "rev-parse", "HEAD^{tree}", strip=True)


def test_merge_check_fails_for_an_unknown_commit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pair = _diverge(_repo(tmp_path, monkeypatch), {"a.txt": "a\n"}, {"b.txt": "b\n"}, {"c.txt": "c\n"})
    with pytest.raises(git_mod.GitError):
        _check(pair._replace(base="0" * 40))


def _fake_scratch(tmp_path: Path, code: int, out: bytes) -> git_merge.Scratch:
    """merge-tree が終了コード `code` と出力 `out` を返し、`version` にはバージョンを返す `Scratch`（git を起動しない）。"""

    def launch(argv: list[str], **_: object) -> subprocess.CompletedProcess[bytes]:
        if argv[1:] == ["version"]:
            return subprocess.CompletedProcess(argv, 0, b"git version 2.40.1\n", b"")
        return subprocess.CompletedProcess(argv, code, out, b"error")

    return git_merge.Scratch(tmp_path, {}, launch)


def test_merge_check_takes_the_conflict_from_the_exit_code_even_without_files(tmp_path: Path) -> None:
    got = git_merge.merge_check(_fake_scratch(tmp_path, 1, f"{TREE}\0".encode()), UNIT, BASE)
    assert got == git_merge.MergeCheck(True, TREE, ())


def test_merge_check_names_the_git_version_that_lacks_attr_source(tmp_path: Path) -> None:
    with pytest.raises(git_merge.AttrSourceUnsupported, match=r"2\.40\.1"):
        git_merge.merge_check(_fake_scratch(tmp_path, 129, b""), UNIT, BASE)


@pytest.mark.parametrize(("code", "out"), [(1, b""), (128, f"{TREE}\0".encode())], ids=["no-tree", "unexpected-code"])
def test_merge_check_fails_without_a_tree_or_with_an_unexpected_exit_code(tmp_path: Path, code: int, out: bytes) -> None:
    with pytest.raises(git_mod.GitError) as caught:
        git_merge.merge_check(_fake_scratch(tmp_path, code, out), UNIT, BASE)
    assert not isinstance(caught.value, git_merge.AttrSourceUnsupported)


def test_scratch_env_does_not_inherit_the_parent_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_DIR", "/elsewhere")
    home, repo, objects = tmp_path / "home", tmp_path / "repo.git", tmp_path / "objects"
    assert git_merge.scratch_env(home, repo, objects) == {
        "PATH": "/usr/bin",
        "HOME": str(home),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_ATTR_NOSYSTEM": "1",
        "GIT_DIR": str(repo),
        "GIT_OBJECT_DIRECTORY": str(objects),
    }


@pytest.mark.parametrize(("id_length", "object_format"), [(40, "sha1"), (64, "sha256")])
def test_scratch_repo_makes_a_bare_repository_and_removes_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, id_length: int, object_format: str
) -> None:
    repo = _repo(tmp_path, monkeypatch, f"--object-format={object_format}")
    with git_merge.scratch_repo(repo / ".git" / "objects", id_length) as scratch:
        _, out = scratch.run("rev-parse", "--is-bare-repository", "--show-object-format")
        assert out.split() == [b"true", object_format.encode()]
        root = scratch.root
        assert root.is_dir()
        assert not (root / "repo.git" / "info").exists()  # テンプレート（`info/attributes` など）をコピーしない
    assert not root.exists()


@pytest.mark.parametrize("broken", ["tempdir", "git"])
def test_scratch_repo_fails_with_git_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, broken: str) -> None:
    if broken == "tempdir":  # 一時のディレクトリを作れない
        monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "missing"))
    else:  # git を起動できない
        monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(git_mod.GitError), git_merge.scratch_repo(tmp_path / "objects"):
        pass
