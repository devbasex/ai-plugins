"""工程の条件 `code_in_unreviewed_diff`: ユニットの PR を集めた後（つなぎ目）にコードレビューが必要か（#3879・#4721）。

履歴は一時のリポジトリに作る。ベースブランチは develop（ブランチ戦略 web-develop）、スプリントブランチは sprint/s1。
PR のマージ先の読み込みは `_open_pr_target` の差し替えで済ませ、GitHub を読まない。
"""

from __future__ import annotations

import dataclasses
import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest
import strategy_fixture

from ndf.adapters import git as git_mod
from ndf.adapters import git_merge, github
from ndf.domains.crossreview import changes
from ndf.progress import command, definition, diff_facts, stages

SPRINT = {"branch": "sprint/s1"}
SEAM = ("code_in_unreviewed_diff",)


def _git(repo: Path, *args: str) -> str:
    env = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    return subprocess.run(["git", "-C", str(repo), *env, *args], check=True, capture_output=True, text=True).stdout.strip()


def _commit(repo: Path, changed: Mapping[str, str | bytes | None]) -> str:
    """`changed` を書いて（None は消して）コミットし、そのコミットを返す。"""
    for name, content in changed.items():
        path = repo / name
        if content is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "change")
    return _git(repo, "rev-parse", "HEAD")


def _sprint_branch_repo(repo: Path, base: Mapping[str, str | bytes] | None = None) -> None:
    """ベースブランチ develop（`base` のファイルを持つ）から切ったスプリントブランチ sprint/s1 に居るリポジトリにする。"""
    _git(repo, "checkout", "-q", "-b", "develop")
    strategy_fixture.write(repo, "web-develop")
    _commit(repo, {"README.md": "base\n", **(base or {})})
    _git(repo, "checkout", "-q", "-b", "sprint/s1")


def _gathered(repo: Path, base: Mapping[str, str | bytes] | None = None, unit: Mapping[str, str | bytes | None] | None = None) -> str:
    """ユニットの変更を 1 つ集めたスプリントブランチにし、集めた時点のコミットを返す。"""
    _sprint_branch_repo(repo, base)
    return _commit(repo, unit or {"src/unit.py": "u = 1\n"})


def _on(repo: Path, branch: str, changed: Mapping[str, str | bytes | None]) -> str:
    """`branch` にコミットを足して sprint/s1 へ戻る。"""
    _git(repo, "checkout", "-q", branch)
    sha = _commit(repo, changed)
    _git(repo, "checkout", "-q", "sprint/s1")
    return sha


def _merge(repo: Path, branch: str = "develop") -> None:
    _git(repo, "merge", "-q", "--no-ff", "--no-edit", branch)


def _merge_resolving(repo: Path, resolved: Mapping[str, str | bytes]) -> None:
    """develop をマージして衝突させ、`resolved` の中身で解消する。"""
    done = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", "merge", "-q", "--no-edit", "develop"],
        capture_output=True,
    )
    assert done.returncode != 0, "衝突しなかった"
    _commit(repo, resolved)


def _add_origin(repo: Path, tmp_path: Path, *branches: str) -> Path:
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    _git(repo, "remote", "add", "origin", str(origin))
    _git(repo, "push", "-q", "origin", *(branches or ("develop", "sprint/s1")))
    return origin


def _pr(monkeypatch, target: str | None) -> None:
    """スプリントブランチの開いた PR のマージ先（None は PR が無い）。"""
    monkeypatch.setattr(diff_facts, "_open_pr_target", lambda _git, remote, branch: target)


def _no_github(monkeypatch) -> None:
    monkeypatch.setattr(diff_facts, "_open_pr_target", lambda *_a: pytest.fail("PR を読んだ"))


def _seam(repo: Path, context: dict) -> bool:
    return command.facts_of(SEAM, {"worktree": str(repo), **context}, repo)["code_in_unreviewed_diff"]


def _judged(repo: Path, gathered: str) -> bool:
    return _seam(repo, {**SPRINT, "gathered": gathered})


# --- 集めた後に main をマージしていない（#3879。#4721 の受け入れ条件 5・6） ------------------------------


def _code_review_enabled(context: dict, repo: Path) -> bool:
    """工程「コードレビュー」が定義の条件（when）で有効か（条件の語は `facts_of` で求める）。"""
    snap = definition.load_definition("standard")
    stage = snap.stage("コードレビュー")
    facts = command.facts_of(stage.when, context, repo)
    return stages.resolve_enabled(dataclasses.replace(snap, stages=(stage,)), facts, {}, {})["コードレビュー"].enabled


def test_current_code_review_runs_on_a_docs_only_sprint_diff(repo):
    # 現状固定（#3879 Task 8）: 文脈に gathered が無いスプリントは、文書だけの差分でも工程「コードレビュー」を流す
    _sprint_branch_repo(repo)
    _commit(repo, {"docs/a.md": "# a\n"})
    assert _code_review_enabled({"worktree": str(repo), "branch": "sprint/s1"}, repo) is True


@pytest.mark.parametrize(
    ("after", "expect"),
    [
        ({"src/a.py": "a = 1\n"}, True),  # 集めた後にコードのコミットがある
        ({"docs/b.md": "# b\n"}, False),  # 集めた後は文書のコミットだけ
        (None, False),  # 集めた後にコミットが無い
    ],
)
def test_code_in_unreviewed_diff_reads_only_the_commits_after_gathered(repo, after, expect):
    # #3879 構成要素 3: つなぎ目（gathered..<HEAD>）にコードのファイルがあるか。集める前のコードは見ない
    gathered = _gathered(repo)
    if after is not None:
        _commit(repo, after)
    assert _judged(repo, gathered) is expect


def test_unreviewed_code_counts_from_gathered_when_the_base_moved_but_was_not_merged(repo):
    # #4721 の受け入れ条件 5: マージしていなければ、集めた時点からの差分で決める
    gathered = _gathered(repo)
    _on(repo, "develop", {"src/main.py": "m = 1\n"})
    _commit(repo, {"src/a.py": "a = 1\n"})
    assert _judged(repo, gathered) is True


@pytest.mark.parametrize("changed", [{"src/a.py": "a = 1\n"}, {"docs/a.md": "# a\n"}])
def test_code_in_unreviewed_diff_without_gathered_is_true_whatever_the_sprint_diff_holds(repo, changed):
    # gathered を書く前に始まったスプリントは、今のとおり差分の中身を問わずにコードレビューを流す
    _sprint_branch_repo(repo)
    _commit(repo, changed)
    assert _seam(repo, SPRINT) is True


def test_code_in_unreviewed_diff_cannot_be_decided_from_a_gathered_that_is_not_a_commit(repo):
    _sprint_branch_repo(repo)
    _commit(repo, {"src/a.py": "a = 1\n"})
    with pytest.raises(command.FactUnknown, match="code_in_unreviewed_diff"):
        _seam(repo, {**SPRINT, "gathered": "0" * 40})


def test_code_in_unreviewed_diff_cannot_be_decided_when_the_sprint_branch_was_rewritten(repo):
    # 集めた後にスプリントブランチを作り直し、gathered が HEAD の祖先でない。理由に gathered と HEAD を書く
    gathered = _gathered(repo)
    _git(repo, "reset", "-q", "--hard", "HEAD~1")
    tip = _commit(repo, {"src/b.py": "b = 1\n"})
    with pytest.raises(command.FactUnknown) as info:
        _judged(repo, gathered)
    assert gathered in str(info.value) and tip in str(info.value)


def test_code_in_unreviewed_diff_cannot_be_decided_on_another_branch_of_the_worktree(repo):
    # worktree のブランチが文脈の branch と違う。理由に 2 つのブランチ名を書く
    gathered = _gathered(repo)
    _git(repo, "checkout", "-q", "-b", "other")
    with pytest.raises(command.FactUnknown) as info:
        _judged(repo, gathered)
    assert "sprint/s1" in str(info.value) and "other" in str(info.value)


def test_unreviewed_range_is_from_gathered_to_the_tip_of_the_sprint_branch(repo):
    gathered = _gathered(repo)
    _, rng, got = command.unreviewed_range({"worktree": str(repo), **SPRINT, "gathered": gathered}, repo)
    assert (rng, got) == (f"{gathered}..sprint/s1", gathered)


# --- レビューする PR の HEAD（リモートのスプリントブランチ） ------------------------------------------


def _pushed_from_elsewhere(repo: Path, tmp_path: Path, changed: dict[str, str]) -> str:
    """sprint/s1 を origin へ push して gathered にし、別の作業場所から `changed` のコミットを push する（手元は gathered のまま）。"""
    gathered = _gathered(repo)
    origin = _add_origin(repo, tmp_path)
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", "-b", "sprint/s1", str(origin), str(other)], check=True)
    _commit(other, changed)
    _git(other, "push", "-q", "origin", "sprint/s1")
    return gathered


@pytest.mark.parametrize(("changed", "expect"), [({"src/b.py": "b = 1\n"}, True), ({"docs/b.md": "# b\n"}, False)])
def test_code_in_unreviewed_diff_reads_the_tip_of_the_pr_pushed_from_another_worktree(repo, tmp_path, monkeypatch, changed, expect):
    # PR 3904 の指摘: 手元が gathered のままでも、別の作業場所から push されたコードがあれば工程「コードレビュー」を飛ばさない
    gathered = _pushed_from_elsewhere(repo, tmp_path, changed)
    _pr(monkeypatch, "develop")
    assert _judged(repo, gathered) is expect


def test_code_in_unreviewed_diff_cannot_be_decided_when_the_pr_tip_lost_gathered(repo, tmp_path):
    # リモートのスプリントブランチを書き換えて gathered が PR の HEAD の祖先でなければ、PR の中身を確かめずに飛ばさない
    gathered = _pushed_from_elsewhere(repo, tmp_path, {"src/b.py": "b = 1\n"})
    _git(repo, "push", "-q", "--force", "origin", "HEAD~1:refs/heads/sprint/s1")
    with pytest.raises(command.FactUnknown, match="祖先でない"):
        _judged(repo, gathered)


# --- main をマージした履歴（#4721 の受け入れ条件 1・3・4） ------------------------------------------


def test_unreviewed_diff_leaves_out_code_that_only_came_with_the_merge_of_the_base(repo):
    # 判定は不要で、相手役へ渡す差分にもファイルが 1 つも無い（不変条件 I1）
    gathered = _gathered(repo)
    _on(repo, "develop", {"src/main.py": "m = 1\n"})
    _merge(repo)
    assert _judged(repo, gathered) is False
    g = git_mod.Git(repo)
    handed = changes.merged_since(g, gathered, _git(repo, "rev-parse", "HEAD"), "develop")
    assert handed.text == "" and changes.handed_files(g, handed) == ()


def test_unreviewed_diff_leaves_out_the_merge_that_only_the_pr_head_has(repo, tmp_path, monkeypatch):
    gathered = _gathered(repo)
    _on(repo, "develop", {"src/main.py": "m = 1\n"})
    _add_origin(repo, tmp_path)
    _merge(repo)
    _git(repo, "push", "-q", "origin", "sprint/s1")
    _git(repo, "reset", "-q", "--hard", gathered)
    _pr(monkeypatch, "develop")
    assert _judged(repo, gathered) is False


def test_unreviewed_diff_keeps_the_code_the_sprint_added_after_the_merge(repo):
    gathered = _gathered(repo)
    _on(repo, "develop", {"src/main.py": "m = 1\n"})
    _merge(repo)
    _commit(repo, {"src/a.py": "a = 1\n"})
    assert _judged(repo, gathered) is True


def test_unreviewed_diff_keeps_the_resolution_of_a_conflict_in_code(repo):
    gathered = _gathered(repo, base={"src/shared.py": "s = 0\n"}, unit={"src/shared.py": "s = 1\n"})
    _on(repo, "develop", {"src/shared.py": "s = 2\n"})
    _merge_resolving(repo, {"src/shared.py": "s = 3\n"})
    assert _judged(repo, gathered) is True


def test_unreviewed_diff_keeps_a_conflict_resolved_with_the_side_git_left_in_the_tree(repo):
    # 集めた時点で消し、main が変えたバイナリは衝突し、自動マージのツリーには main の側が残る。それを採る解消も、
    # 集めた時点からの差分にあるので数え、相手役へ渡す差分にも入る（#4721 の不変条件 I2）
    gathered = _gathered(repo, base={"src/data.bin": b"\x00base"}, unit={"src/data.bin": None})
    _on(repo, "develop", {"src/data.bin": b"\x00main"})
    _merge_resolving(repo, {"src/data.bin": b"\x00main"})
    assert _judged(repo, gathered) is True
    merged = changes.merged_since(git_mod.Git(repo), gathered, _git(repo, "rev-parse", "HEAD"), "develop")
    assert merged.tree is not None and "src/data.bin" in merged.text


def test_unreviewed_diff_is_false_when_only_documents_conflicted(repo):
    gathered = _gathered(repo, base={"docs/a.md": "# 0\n"}, unit={"docs/a.md": "# 1\n"})
    _on(repo, "develop", {"docs/a.md": "# 2\n", "src/main.py": "m = 1\n"})
    _merge_resolving(repo, {"docs/a.md": "# 3\n"})
    assert _judged(repo, gathered) is False


def test_unreviewed_diff_keeps_a_change_of_the_base_that_the_sprint_reverted(repo):
    # 集めた時点からの差分には出ないが、マージ先の変更を戻した変更はレビューしていない
    gathered = _gathered(repo, base={"src/shared.py": "s = 0\n"})
    _on(repo, "develop", {"src/shared.py": "s = 2\n"})
    _merge(repo)
    head = _commit(repo, {"src/shared.py": "s = 0\n"})
    assert _judged(repo, gathered) is True
    assert "src/shared.py" in changes.merged_since(git_mod.Git(repo), gathered, head, "develop").text


def test_unreviewed_diff_keeps_the_sprint_changes_after_the_pr_was_merged_into_the_base(repo):
    # マージしたマージ先の最新が HEAD そのもので PR が開いていなければ、差し引かない
    gathered = _gathered(repo)
    _commit(repo, {"src/a.py": "a = 1\n"})
    _git(repo, "branch", "-f", "develop", "sprint/s1")
    assert _judged(repo, gathered) is True


def _fast_forwarded(repo: Path) -> str:
    """集めた後に、スプリントのコミットを足さずに develop を fast-forward でマージした履歴にし、集めた時点を返す。"""
    gathered = _gathered(repo)
    _git(repo, "branch", "-f", "develop", "sprint/s1")
    _on(repo, "develop", {"src/main.py": "m = 1\n"})
    _git(repo, "merge", "-q", "--ff-only", "develop")
    return gathered


@pytest.mark.parametrize(("target", "expect"), [("develop", False), (None, True)])
def test_unreviewed_diff_right_after_a_fast_forward_depends_on_the_pr_being_open(repo, tmp_path, monkeypatch, target, expect):
    gathered = _fast_forwarded(repo)
    _add_origin(repo, tmp_path)
    _pr(monkeypatch, target)
    assert _judged(repo, gathered) is expect


def test_unreviewed_diff_after_a_fast_forward_counts_only_the_later_commits(repo):
    # 履歴にマージのコミットが無くても、fast-forward で入ったマージ先の変更は数えない
    gathered = _fast_forwarded(repo)
    _commit(repo, {"docs/after.md": "# after\n"})
    assert _judged(repo, gathered) is False


# --- マージ先の読み方（#4721 の決定 3） -----------------------------------------------------------


def test_unreviewed_diff_reads_the_base_from_the_remote_when_the_local_branch_is_old(repo, tmp_path, monkeypatch):
    gathered = _gathered(repo)
    old = _git(repo, "rev-parse", "develop")
    _on(repo, "develop", {"src/main.py": "m = 1\n"})
    _merge(repo)
    _add_origin(repo, tmp_path)
    _git(repo, "branch", "-f", "develop", old)
    _git(repo, "update-ref", "refs/remotes/origin/develop", old)
    _pr(monkeypatch, None)
    assert _judged(repo, gathered) is False
    # 取得した SHA だけを使い、追跡参照は書き換えない（PR 5577 の r1-1）
    assert _git(repo, "rev-parse", "refs/remotes/origin/develop") == old


def test_unreviewed_diff_follows_the_base_of_the_pr_over_the_declared_one(repo, tmp_path, monkeypatch):
    gathered = _gathered(repo)
    _git(repo, "branch", "release", "develop")
    _on(repo, "release", {"src/rel.py": "r = 1\n"})
    _merge(repo, "release")
    _add_origin(repo, tmp_path, "develop", "release", "sprint/s1")
    _pr(monkeypatch, "release")
    assert _judged(repo, gathered) is False


def test_unreviewed_diff_does_not_read_the_pr_when_no_commit_changed_code(repo, tmp_path, monkeypatch):
    # 集めたユニットのコードは、マージのコミットのマージ先の側の親との差分にだけ出るので数えない（PR 5577 の r1-3）
    gathered = _gathered(repo)
    _on(repo, "develop", {"docs/main.md": "# m\n"})
    _merge(repo)
    _commit(repo, {"docs/a.md": "# a\n"})
    _add_origin(repo, tmp_path)
    _no_github(monkeypatch)
    assert _judged(repo, gathered) is False


def test_unreviewed_diff_cannot_be_decided_when_the_base_cannot_be_fetched(repo, tmp_path, monkeypatch):
    gathered = _gathered(repo)
    _commit(repo, {"src/a.py": "a = 1\n"})
    _add_origin(repo, tmp_path)
    _pr(monkeypatch, "gone")
    with pytest.raises(command.FactUnknown, match="マージ先のブランチ gone を読み込めない"):
        _judged(repo, gathered)


def test_unreviewed_diff_cannot_be_decided_without_merge_tree(repo, monkeypatch):
    gathered = _gathered(repo)
    _on(repo, "develop", {"src/main.py": "m = 1\n"})
    _merge(repo)

    def broken(*_a: object) -> None:
        raise git_mod.GitError("merge-tree が使えない")

    monkeypatch.setattr(git_merge, "merged_tree", broken)
    with pytest.raises(command.FactUnknown, match="merge-tree が使えない"):
        _judged(repo, gathered)


# --- 開いた PR のマージ先の読み込み ---------------------------------------------------------------


def _node(base: str, fork: bool = False) -> dict:
    return {
        "number": 1, "state": "OPEN", "merged": False, "headRefOid": "0" * 40, "headRefName": "sprint/s1", "baseRefName": base,
        "body": "", "title": "", "mergeStateStatus": "CLEAN", "author": {"login": "a"}, "authorAssociation": "MEMBER",
        "isCrossRepository": fork,
    }  # fmt: skip


def _pages(monkeypatch, *pages: list[dict]) -> None:
    """GitHub の PR の一覧の応答を `pages` の順に返す。"""
    left = list(pages)

    def repository(_self, _query: str, _variables: dict, **_kw: object) -> dict:
        nodes = left.pop(0)
        return {"pullRequests": {"nodes": nodes, "pageInfo": {"hasNextPage": bool(left), "endCursor": "c"}}}

    real = github.client
    monkeypatch.setattr(github, "client", lambda: real(auth="t"))
    monkeypatch.setattr(github.GitHub, "repository", repository)
    monkeypatch.setattr(git_mod.Git, "remote_repo", lambda _self, remote=None: "o/r")


@pytest.mark.parametrize(
    ("pages", "expect"),
    [
        (([],), None),
        (([_node("main")],), "main"),
        (([_node("main"), _node("main")],), "main"),
        (([_node("release", fork=True), _node("main")],), "main"),
    ],
)
def test_pr_target_of_the_sprint_branch(repo, monkeypatch, pages, expect):
    _pages(monkeypatch, *pages)
    assert diff_facts._open_pr_target(git_mod.Git(repo), "origin", "sprint/s1") == expect


@pytest.mark.parametrize(
    "pages",
    [
        ([_node("main"), _node("release")],),
        ([_node("main"), _node("main")], [_node("release")]),  # 3 件目（次のページ）だけが違う
    ],
)
def test_pr_target_cannot_be_decided_when_the_open_prs_differ(repo, monkeypatch, pages):
    _pages(monkeypatch, *pages)
    with pytest.raises(command.FactUnknown, match="1 つに決まらない: main・release"):
        diff_facts._open_pr_target(git_mod.Git(repo), "origin", "sprint/s1")


def test_unreviewed_diff_cannot_be_decided_when_the_pr_cannot_be_read(repo, tmp_path, monkeypatch):
    gathered = _gathered(repo)
    _commit(repo, {"src/a.py": "a = 1\n"})
    _add_origin(repo, tmp_path)

    def unreadable(*_a: object, **_kw: object) -> None:
        raise github.GitHubError("認証が無い")

    _pages(monkeypatch)
    monkeypatch.setattr(github.GitHub, "repository", unreadable)
    with pytest.raises(command.FactUnknown, match="マージ先を読めない: 認証が無い"):
        _judged(repo, gathered)
