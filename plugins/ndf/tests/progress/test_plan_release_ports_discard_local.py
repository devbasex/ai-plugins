"""書き足しの作業場所とローカルのブランチの片付け（`release_ports._Real.discard_local`）の今の振る舞い。

実際の git のリポジトリで、作業場所 `.worktrees/<branch>` とローカルのブランチのうち失うものの無いものだけが消え、
残したものが理由の文字列に並ぶことを確かめる（I-010 で作業場所とブランチの削除を分ける前の固定）。"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from ndf.adapters import git_remote
from ndf.core import route
from ndf.progress import release_local
from ndf.progress.plan import release_ports

BRANCH = "release/v1.0.1"
KEPT = "未 push か未コミット・追跡していないファイルがあり得るので残した: "


def _git(cwd, *args):
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def _real(root):
    real = object.__new__(release_ports._Real)
    real.root, real.base = root, root
    return real


@pytest.fixture
def repo(tmp_path):
    """コミット 1 つの main と、そこから 1 つ進めたブランチ `BRANCH` を持つリポジトリ。"""
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    root.joinpath(".gitignore").write_text(".worktrees/\n", encoding="utf-8")
    _git(root, "add", ".gitignore")
    _git(root, "commit", "-q", "-m", "base")
    _git(root, "branch", BRANCH)
    return root


def _add_worktree(root, marked=True, created=True):
    """NDF の組み立てと同じく作業場所を作る。`marked` なら、テンプレートの手順 `guide-worktree` と同じく git ディレクトリへ目印を書く。
    `created` なら、目印の 2 行目にブランチを作業場所と一緒に作ったこと（`BRANCH_CREATED`）を、3 行目にブランチの作成の記録を書く。"""
    where = root / ".worktrees" / "release" / "v1.0.1"
    _git(root, "worktree", "add", "-q", str(where), BRANCH)
    if marked:
        mark = route.params()[release_local.WORKTREE_MARK].default
        made = f"{release_local.BRANCH_CREATED}\n{release_local.creation(root, BRANCH)}" if created else ""
        Path(_git(where, "rev-parse", "--absolute-git-dir"), str(mark)).write_text(f"{BRANCH}\n{made}\n", encoding="utf-8")
    where.joinpath("bump.txt").write_text("x\n", encoding="utf-8")
    _git(where, "add", "bump.txt")
    _git(where, "commit", "-q", "-m", "bump")
    return where


def _has_branch(root):
    return (
        subprocess.run(["git", "rev-parse", "--verify", "-q", f"refs/heads/{BRANCH}"], cwd=str(root), capture_output=True).returncode == 0
    )


def test_a_published_clean_worktree_and_its_branch_are_both_removed(repo):
    where = _add_worktree(repo)
    head = _git(where, "rev-parse", "HEAD")
    assert _real(repo).discard_local(BRANCH, [head]) == ""
    assert not where.exists()
    assert not _has_branch(repo)


def test_a_head_contained_in_a_later_published_commit_counts_as_published(repo):
    where = _add_worktree(repo)
    head = _git(where, "rev-parse", "HEAD")
    _git(repo, "merge", "-q", "--no-ff", "-m", "merge", head)
    later = _git(repo, "rev-parse", "HEAD")
    assert _real(repo).discard_local(BRANCH, ["unknown", later]) == ""
    assert not where.exists() and not _has_branch(repo)


def test_an_unpublished_worktree_and_branch_are_both_kept_with_the_reason(repo):
    where = _add_worktree(repo)
    base = _git(repo, "rev-parse", "main")
    got = _real(repo).discard_local(BRANCH, [base])
    assert got == f"{KEPT}作業場所 {where}・ローカルのブランチ {BRANCH}"
    assert where.exists() and _has_branch(repo)


def test_a_worktree_with_an_untracked_file_is_kept_and_so_is_its_checked_out_branch(repo):
    where = _add_worktree(repo)
    head = _git(where, "rev-parse", "HEAD")
    where.joinpath("note.txt").write_text("user\n", encoding="utf-8")
    got = _real(repo).discard_local(BRANCH, [head])
    assert got == f"{KEPT}作業場所 {where}・ローカルのブランチ {BRANCH}"
    assert where.joinpath("note.txt").exists() and _has_branch(repo)


def test_a_worktree_with_an_uncommitted_change_is_kept(repo):
    where = _add_worktree(repo)
    head = _git(where, "rev-parse", "HEAD")
    where.joinpath("bump.txt").write_text("changed\n", encoding="utf-8")
    got = _real(repo).discard_local(BRANCH, [head])
    assert got.startswith(KEPT) and f"作業場所 {where}" in got
    assert where.joinpath("bump.txt").read_text(encoding="utf-8") == "changed\n"


def test_pr_5319_without_a_worktree_a_published_branch_is_kept(repo):
    """r3-4: 作業場所の目印が無いと NDF が作ったブランチと確かめられない。HEAD が公開済みでも、利用者が同じ名前で作ったブランチの
    reflog だけに残る未公開のコミットを失わないよう残す。"""
    head = _git(repo, "rev-parse", BRANCH)
    assert _real(repo).discard_local(BRANCH, [head]) == f"{KEPT}ローカルのブランチ {BRANCH}"
    assert _has_branch(repo)


def test_pr_5319_a_branch_that_existed_before_the_worktree_is_kept(repo):
    """r3-4: 目印が作業場所を NDF が作ったと示しても、ブランチが前からあった（2 行目が無い）なら、作業場所だけを消してブランチは残す。"""
    where = _add_worktree(repo, created=False)
    head = _git(where, "rev-parse", "HEAD")
    assert _real(repo).discard_local(BRANCH, [head]) == f"{KEPT}ローカルのブランチ {BRANCH}"
    assert not where.exists() and _has_branch(repo)


def test_pr_5319_a_branch_the_user_made_again_under_the_same_name_is_kept(repo):
    """r4-1・r4-2: 目印の残る作業場所を別のブランチへ切り替え、利用者が同じ名前でブランチを作り直すと、作成の記録が目印と変わる。
    HEAD が公開済みでも、NDF が作った参照と確かめられないので残す（作業場所は目印が合い、失うものが無いので消す）。"""
    where = _add_worktree(repo)
    head = _git(where, "rev-parse", "HEAD")
    _git(where, "switch", "-q", "-c", "other")
    _git(repo, "branch", "-D", BRANCH)
    _git(repo, "branch", BRANCH, head)
    assert _real(repo).discard_local(BRANCH, [head]) == f"{KEPT}ローカルのブランチ {BRANCH}"
    assert not where.exists() and _has_branch(repo)


def test_without_a_worktree_an_unpublished_branch_is_kept(repo):
    _git(repo, "checkout", "-q", BRANCH)
    repo.joinpath("more.txt").write_text("y\n", encoding="utf-8")
    _git(repo, "add", "more.txt")
    _git(repo, "commit", "-q", "-m", "more")
    _git(repo, "checkout", "-q", "main")
    base = _git(repo, "rev-parse", "main")
    assert _real(repo).discard_local(BRANCH, [base]) == f"{KEPT}ローカルのブランチ {BRANCH}"
    assert _has_branch(repo)


def test_an_unreadable_worktree_list_keeps_the_branch(monkeypatch, repo):
    where = _add_worktree(repo)
    head = _git(where, "rev-parse", "HEAD")
    real_run = release_local.run

    def run(argv, cwd):
        if list(argv[:3]) == ["git", "worktree", "list"]:
            return subprocess.CompletedProcess(argv, 1, "", "broken")
        return real_run(argv, cwd)

    monkeypatch.setattr(release_local, "run", run)
    assert _real(repo).discard_local(BRANCH, [head]) == f"{KEPT}ローカルのブランチ {BRANCH}"
    assert _has_branch(repo)


def test_nothing_to_discard_returns_an_empty_reason(repo):
    _git(repo, "branch", "-D", BRANCH)
    assert _real(repo).discard_local(BRANCH, ["c1"]) == ""


def test_an_empty_published_list_keeps_everything(repo):
    where = _add_worktree(repo)
    assert _real(repo).discard_local(BRANCH, []) == f"{KEPT}作業場所 {where}・ローカルのブランチ {BRANCH}"
    assert where.exists() and _has_branch(repo)


def test_an_unreadable_branch_fails_as_a_port_error(monkeypatch, repo):
    _add_worktree(repo)

    def broken(self, ref):
        raise release_ports.git.GitError("壊れた参照")

    monkeypatch.setattr(release_ports.git.Git, "commit_or_none", broken)
    with pytest.raises(release_ports.shared.PortError, match=f"ローカルのブランチ {BRANCH} を読めない"):
        _real(repo).discard_local(BRANCH, ["c1"])


def test_pr_5319_a_worktree_the_user_made_again_at_the_same_path_is_kept(repo):
    """r1-8: NDF が作った作業場所を利用者が同じパスに作り直すと、git ディレクトリも作り直されて目印が無くなる。公開済みで変更が無くても
    消さない（ブランチはその作業場所がチェックアウトしているので残る）。"""
    where = _add_worktree(repo)
    head = _git(where, "rev-parse", "HEAD")
    _git(repo, "worktree", "remove", str(where))
    _git(repo, "worktree", "add", "-q", str(where), BRANCH)
    assert _real(repo).discard_local(BRANCH, [head]) == f"{KEPT}作業場所 {where}・ローカルのブランチ {BRANCH}"
    assert where.exists() and _has_branch(repo)


def test_pr_5319_a_branch_that_is_a_symbolic_ref_is_kept_and_its_target_is_untouched(repo):
    """r1-7: 片付けの対象のブランチがシンボリック参照なら、参照先（利用者の使うブランチ）とその reflog を消さないよう、参照ごと残す。"""
    _git(repo, "branch", "user-work", BRANCH)
    _git(repo, "branch", "-D", BRANCH)
    _git(repo, "symbolic-ref", f"refs/heads/{BRANCH}", "refs/heads/user-work")
    head = _git(repo, "rev-parse", "refs/heads/user-work")
    assert _real(repo).discard_local(BRANCH, [head]) == f"{KEPT}ローカルのブランチ {BRANCH}"
    assert _git(repo, "rev-parse", "--verify", "-q", "refs/heads/user-work") == head


def _origin(tmp_path, repo):
    """`repo` の `BRANCH` を push した bare のリモートを `origin` として足す。"""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "-q", "--bare", str(origin))
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "push", "-q", "origin", f"refs/heads/{BRANCH}")
    return origin


def test_pr_5319_the_check_after_the_guide_returns_the_pushed_head_and_removes_the_worktree_and_its_branch(tmp_path, repo):
    """r2-7・r2-8・r4-3: 書き足しの後の手順 `guide-head` は、リモートの版上げのブランチを 1 回取得して作業場所の HEAD が push 済みと
    確かめ、その HEAD を返して、失敗の後と同じ確かめで消す。"""
    where = _add_worktree(repo)
    head = _git(where, "rev-parse", "HEAD")
    _origin(tmp_path, repo)
    assert release_local.check_after_guide(repo, "origin", BRANCH, where) == (head, "")
    assert not where.exists() and not _has_branch(repo)


def test_pr_5319_the_check_after_the_guide_falls_back_on_a_git_without_fetch_porcelain(monkeypatch, tmp_path, repo):
    """r4-5: `fetch --porcelain` を知らない Git（2.41 未満。終了コード 129）でも、`ls-remote` で読んだ SHA を取得して同じく片付ける。"""
    where = _add_worktree(repo)
    head = _git(where, "rev-parse", "HEAD")
    _origin(tmp_path, repo)

    def old_git(self, remote, *refspecs):
        return subprocess.CompletedProcess([], git_remote.USAGE_ERROR, "", "error: unknown option `porcelain'")

    monkeypatch.setattr(release_local.git.Git, "fetch_reported", old_git)
    assert release_local.check_after_guide(repo, "origin", BRANCH, where) == (head, "")
    assert not where.exists() and not _has_branch(repo)


def test_pr_5319_the_check_after_the_guide_keeps_a_worktree_without_the_mark(tmp_path, repo):
    """r2-7: 成功の後でも、NDF が作った目印の無い作業場所（利用者が作り直したもの）は消さない。"""
    where = _add_worktree(repo, marked=False)
    head = _git(where, "rev-parse", "HEAD")
    _origin(tmp_path, repo)
    kept = f"{KEPT}作業場所 {where}・ローカルのブランチ {BRANCH}"
    assert release_local.check_after_guide(repo, "origin", BRANCH, where) == (head, kept)
    assert where.exists() and _has_branch(repo)


def test_pr_5319_the_check_after_the_guide_stops_on_an_unpushed_head_even_if_fetch_head_is_rewritten(monkeypatch, tmp_path, repo):
    """r3-5・r4-3: 取得した HEAD は取得の出力から読む。取得の直後にほかの取得が `FETCH_HEAD` を書き換えても、push していない HEAD を
    公開済みと取り違えて返さず、止まって何も消さない。"""
    where = _add_worktree(repo)
    _origin(tmp_path, repo)
    _git(where, "commit", "-q", "--allow-empty", "-m", "not pushed")
    other = _git(where, "rev-parse", "HEAD")
    fetch = release_local.git.Git.fetch_reported

    def raced(self, remote, *refspecs):
        done = fetch(self, remote, *refspecs)
        repo.joinpath(".git", "FETCH_HEAD").write_text(f"{other}\t\tbranch 'x' of elsewhere\n", encoding="utf-8")
        return done

    monkeypatch.setattr(release_local.git.Git, "fetch_reported", raced)
    with pytest.raises(release_local.LocalError, match="push されていない"):
        release_local.check_after_guide(repo, "origin", BRANCH, where)
    assert where.exists() and _has_branch(repo)


def test_pr_5319_the_check_after_the_guide_stops_when_the_branch_cannot_be_fetched(repo):
    where = _add_worktree(repo)
    with pytest.raises(release_local.LocalError, match="取得に失敗した"):
        release_local.check_after_guide(repo, "origin", BRANCH, where)
    assert where.exists() and _has_branch(repo)
