"""工程の定義の条件（`when`）の語のうち、git の差分から求める語（`ndf.progress.command` の行数の上限のため分けた）。

差分を文書とコードに分ける規則と、ユニットの PR を集めた後（つなぎ目）にコードレビューが必要かの判定（`code_in_unreviewed_diff`）を持つ。
呼ぶ側は `ndf.progress.command` の同じ名前で引く。
"""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf import contracts, identity
from ndf.adapters import git_merge, git_remote, github
from ndf.adapters.git import Git, GitError
from ndf.core import branch_strategy
from ndf.progress import definition, model
from ndf.progress.settings_roots import ndf_settings, settings_root

PROJECT_FILE = identity.FIXED_WORDS["ndf_settings_dir"] + "/project.json"


class FactUnknown(Exception):
    """工程の定義の条件（`when`）の語を、今の材料から求められない。"""

    def __init__(self, word: str) -> None:
        super().__init__(f"条件 {word} を求められない")
        self.word = word


DOC_FILES = ("**/*.md",)  # `.ndf/project.json` の `docs.files` を省いたときの文書のファイル
BEHAVIOR_DOCS: tuple[str, ...] = ()  # 同じく `docs.behavior`（振る舞いを決める文書。省けば無し）
# 差分の語（`diff_kinds` のキー）
DIFF_WORDS = contracts.schema_enum(model.NDF_SCHEMA, "/$defs/diff_word")


def diff_kinds(files: set[str], docs: set[str], behavior: set[str]) -> dict[str, bool]:
    """差分の語の値。振る舞いを決める文書は文書の部分集合。文書だけは、文書が 1 件以上でコードと振る舞いの文書が 0 件。"""
    code, behavior = files - docs, behavior & docs
    return {
        "code_in_diff": bool(code),
        "docs_only_diff": bool(files) and not code and not behavior,
        "behavior_docs_in_diff": bool(behavior),
    }


def _declared_patterns(project: Mapping[str, Any], key: str) -> Optional[list[str]]:
    """設定 `docs.<key>` のパターンの並び。文字列の並びでなければ None（定義していない）。"""
    value = definition.dig(project, "docs", key)
    return value if isinstance(value, list) and all(isinstance(p, str) for p in value) else None


def _doc_patterns(project: Mapping[str, Any], key: str, default: tuple[str, ...]) -> list[str]:
    """設定のパターン（根からのパス全体に当てる glob。`!` は前が当てたものを外す）。設定が並びの文字列でなければ `default`。"""
    value = _declared_patterns(project, key)
    return value if value is not None else list(default)


def _pathspecs(project: Mapping[str, Any], key: str, default: tuple[str, ...]) -> list[str]:
    """設定のパターンを git の pathspec にする。"""
    return [f":(exclude,glob){p[1:]}" if p.startswith("!") else f":(glob){p}" for p in _doc_patterns(project, key, default)]


def _code_pathspecs(cwd: Path) -> tuple[Optional[list[str]], Optional[list[str]]]:
    """コードのファイル（`docs.files` の文書でないファイル）を当てる 2 つの pathspec。どちらかが当てたパスがコードである（None は打たない）。

    文書は「外さないパターンのどれか（無ければすべて）に当たり、外すパターンのどれにも当たらない」パスなので、その補集合は
    「外さないパターンのどれにも当たらない」と「外すパターンのどれかに当たる」の和になる（git の pathspec は補集合を 1 つに書けない）。
    パターンが無ければ文書は無く、すべてがコード（空の pathspec）。既定の設定は外すパターンを持たず、2 つ目は None になる。
    """
    patterns = _doc_patterns(ndf_settings(cwd, PROJECT_FILE), "files", DOC_FILES)
    if not patterns:
        return [], None
    kept, dropped = [p for p in patterns if not p.startswith("!")], [p[1:] for p in patterns if p.startswith("!")]
    outside = [f":(exclude,glob){p}" for p in kept] if kept else None  # 外さないパターンが無ければ、文書はすべてのパス
    return outside, ([f":(glob){p}" for p in dropped] if dropped else None)


def behavior_declared(cwd: Path) -> bool:
    """`.ndf/project.json` が `docs.behavior`（振る舞いを決める文書のパターンの並び）を定義しているか。"""
    return _declared_patterns(ndf_settings(cwd, PROJECT_FILE), "behavior") is not None


def strategy(cwd: Path) -> branch_strategy.Strategy:
    """リポジトリの根のブランチ戦略の設定（`.ndf/project.json` の `branch_strategy`）。読めなければ `FactUnknown`。"""
    try:
        return branch_strategy.load(settings_root(cwd))
    except branch_strategy.StrategyError as exc:
        raise FactUnknown(f"ブランチ戦略の設定を読めない: {exc.reason}") from exc


def context_git_head(context: Mapping[str, Any], cwd: Path) -> tuple[Git, str]:
    """文脈の `worktree`（無ければ `cwd`）で打つ git と、文脈の `branch`（無ければ `HEAD`）の HEAD。"""
    return Git(Path(context.get("worktree") or cwd)), str(context.get("branch") or "HEAD")


def _listed_paths(git: Git, args: Sequence[str], specs: list[str] | None) -> set[str]:
    """git の `args` が NUL 区切りで出すパス。`specs` が `None` なら全体、空の並びなら空（git を打たない。打つと全体が返る）。"""
    if specs is None:
        specs = []
    elif not specs:
        return set()
    return {p for p in git.run(*args, "--", *specs).split("\0") if p}


def _classified(git: Git, args: Sequence[str], cwd: Path) -> tuple[set[str], set[str], set[str]]:
    """git の `args` が出すパスの、全体・文書・振る舞いを決める文書（`.ndf/project.json` の `docs.files`・`docs.behavior`）。"""
    project = ndf_settings(cwd, PROJECT_FILE)
    files = _listed_paths(git, args, None)
    docs = _listed_paths(git, args, _pathspecs(project, "files", DOC_FILES))
    return files, docs, _listed_paths(git, args, _pathspecs(project, "behavior", BEHAVIOR_DOCS))


def range_names(git: Git, rng: str, cwd: Path) -> tuple[set[str], set[str], set[str]]:
    """範囲 `rng` の差分のパスの、全体・文書・振る舞いを決める文書。

    改名は旧い名前と新しい名前の両方を出す（`--no-renames`。新しい名前だけだと、コードを `.md` へ改名した差分が文書だけになる）。
    """
    return _classified(git, ("diff", "--name-only", "--no-renames", "-z", rng), cwd)


def range_diff_kinds(git: Git, rng: str, cwd: Path) -> dict[str, bool]:
    """範囲 `rng` の差分を、`.ndf/project.json` の `docs.files`・`docs.behavior`（省けば既定）で分ける。git が読めなければ `GitError`。"""
    return diff_kinds(*range_names(git, rng, cwd))


def docs_only(git: Git, rng: str, cwd: Path) -> bool:
    """範囲の差分が文書だけか（工程の条件 `docs_only_diff` と同じ判定。#3617 の I8a）。"""
    return range_diff_kinds(git, rng, cwd)["docs_only_diff"]


# --- つなぎ目（ユニットの PR を集めた後の変更） -------------------------------------------------------


def unreviewed_range(context: Mapping[str, Any], cwd: Path) -> tuple[Git, str, str]:
    """つなぎ目（文脈の `gathered` からスプリントブランチの HEAD まで）の範囲を確かめて返す（git・範囲 `<gathered>..<HEAD>`・`gathered`）。

    HEAD は文脈の `branch`（無ければ `HEAD`）で、git は文脈の `worktree`（無ければ `cwd`）で打つ。`gathered` がコミットとして
    読めない・worktree のブランチが文脈の `branch` と違う・`gathered` が HEAD の祖先でなければ `FactUnknown`。ベースブランチへ
    倒さない（倒すと、つなぎ目だけを読む工程が全差分を読む。#3879 構成要素 3）。
    """
    git, head = context_git_head(context, cwd)
    try:
        gathered = git.rev_parse(str(context["gathered"]))
        checked = git.head_name()
        if "branch" in context and checked != head:
            raise FactUnknown(f"worktree のブランチ {checked} が文脈のブランチ {head} と違う")
        if not git.is_ancestor(gathered, head):
            raise FactUnknown(f"集めた時点 {gathered} が HEAD {git.rev_parse(head)} の祖先でない")
    except GitError as exc:
        raise FactUnknown(f"つなぎ目を求められない: {exc}") from exc
    return git, f"{gathered}..{head}", gathered


def code_in_unreviewed_diff(context: Mapping[str, Any], cwd: Path) -> bool:
    """つなぎ目にスプリントで足したコードがあるか（工程の条件 `code_in_unreviewed_diff`）。

    文脈に `gathered` が無ければ真（`gathered` を書く前に始まったスプリントは、今のとおり差分の中身を問わずにレビューする）。
    手元の HEAD に加えて、レビューする PR の HEAD（リモートのスプリントブランチ）も見て、どちらかにコードがあれば真にする。
    cross-review はリモートと同期してからレビューするので、別の作業場所から push されたコードを手元のブランチだけで見落として
    工程を飛ばさない（PR 3904 の指摘）。マージ先のマージで入っただけの変更は、cross-review が相手役へ渡す差分と同じ起点
    （`git_merge.merged_start`）で除く（#4721）。
    """
    if "gathered" not in context:
        return True
    git, _, gathered = unreviewed_range(context, cwd)
    try:
        local = git.rev_parse(context_git_head(context, cwd)[1])
        heads = dict.fromkeys(h for h in (local, _remote_tip(git, context, gathered)) if h)
        # どのコミットもコードを変えていなければ、マージ先（GitHub）を読まずに決まる。差分でなくコミットで見るのは、
        # マージ先の変更を集めた時点の中身へ戻すと差分から消えるが、相手役へ渡す差分には残るため
        touched = [h for h in heads if _code_touched(git, gathered, h, cwd)]
        if not touched:
            return False
        tip, opened = _merge_tip(git, context, cwd)
        return any(_code_since(git, gathered, h, git_merge.merged_start(git, gathered, h, tip, opened=opened), cwd) for h in touched)
    except GitError as exc:
        raise FactUnknown(f"つなぎ目の差分を求められない: {exc}") from exc


def _sprint_branch(git: Git, context: Mapping[str, Any]) -> str:
    """スプリントブランチの名前。文脈の `branch` が無ければ手元の HEAD のブランチ名（detached HEAD なら `HEAD`）。"""
    return str(context.get("branch") or git.head_name())


def _pr_remote(git: Git) -> Optional[str]:
    """PR を読むリモートの名前。リモートを持たないリポジトリ（PR が無い）では None。"""
    return git.remote() if git.run("remote").split() else None


def _remote_tip(git: Git, context: Mapping[str, Any], gathered: str) -> Optional[str]:
    """レビューする PR の HEAD（`<リモート>/<スプリントブランチ>`）を取得して返す。

    リモートを持たないリポジトリ（PR が無い）と detached HEAD（ブランチが決まらない）では手元だけを見るので None。
    取得できない・`gathered` が HEAD の祖先でなければ `FactUnknown`（PR の中身を確かめずに工程を飛ばさない）。
    """
    name = _sprint_branch(git, context)
    if name == "HEAD":
        return None
    far = _pr_remote(git)
    if far is None:
        return None
    try:
        git.fetch_branch_or_raise(far, name)
    except GitError as exc:
        raise FactUnknown(f"レビューする PR の HEAD を取得できない: {exc}") from exc
    tip = git.rev_parse(f"refs/remotes/{far}/{name}")
    if not git.is_ancestor(gathered, tip):
        raise FactUnknown(f"集めた時点 {gathered} が {far}/{name} の HEAD {tip} の祖先でない")
    return tip


def _merge_tip(git: Git, context: Mapping[str, Any], cwd: Path) -> tuple[str, bool]:
    """マージ先の先頭のコミットと、スプリントブランチの開いた PR があったか（#4721 の決定 3）。

    マージ先は開いた PR のマージ先（cross-review の比較元と同じ）で、PR が無ければブランチ戦略の設定のスプリントの PR のマージ先。
    手元のブランチは古いことがあるのでリモートから取得した SHA を読み、リモートを持たないリポジトリだけ手元のブランチを読む。
    """
    far = _pr_remote(git)
    name = _sprint_branch(git, context)
    found = _open_pr_target(git, far, name) if far and name != "HEAD" else None
    base = found or strategy(cwd).pr_target("sprint")
    if base.startswith("-"):
        raise FactUnknown(f"差分を求められない: ベースブランチ {base} が - で始まる")
    if far is None:
        return git.rev_parse(f"refs/heads/{base}"), False
    try:
        # 取得した SHA だけを使い、追跡参照も利用者の `remote.<名前>.fetch` の対応先も書き換えない（PR 5577 の r1-1）
        return git_remote.fetch_ref(git, far, f"refs/heads/{base}"), found is not None
    except GitError as exc:
        raise FactUnknown(f"マージ先のブランチ {base} を読み込めない: {exc}") from exc


def _open_pr_target(git: Git, remote: str, branch: str) -> Optional[str]:
    """`branch` を head に持つこのリポジトリの開いた PR（フォークを除く）のマージ先。PR が無ければ None。テストが差し替える。

    一覧を最後まで読み、マージ先が 2 つ以上に分かれれば `FactUnknown`（cross-review がどの PR を読むかは、この時点で決まらない）。
    """
    try:
        pulls = github.GitHub(git.remote_repo(remote), github.client()).open_pulls_of_head(branch, enough=sys.maxsize)
    except (GitError, github.GitHubError) as exc:
        raise FactUnknown(f"スプリントの PR のマージ先を読めない: {exc}") from exc
    bases = sorted({p.base_ref for p in pulls})
    if len(bases) > 1:
        raise FactUnknown(f"スプリントのブランチを head に持つ開いた PR のマージ先が 1 つに決まらない: {'・'.join(bases)}")
    return bases[0] if bases else None


def _code_touched(git: Git, gathered: str, head: str, cwd: Path) -> bool:
    """`<gathered>..<head>` のどれかのコミット（マージで入ったコミットを含む）がコードのファイルを変えたか。

    コードのファイルだけを pathspec で当てて（`_code_pathspecs`）、パスが 1 つでも出れば真。既定の設定では `git log` は 1 回で、
    振る舞いを決める文書の一覧は読まない。マージのコミットは第一親（スプリントの側）との差分だけを出す
    （`--diff-merges=first-parent`。マージ先の側の親との差分には、集めた時点までのスプリントの変更がすべて出る。PR 5577 の r1-3）。
    マージ先から入った変更は、マージ先のコミットとマージのコミットの第一親との差分に出る。パスで絞っても履歴を間引かせず
    （`--full-history`）、利用者の設定の署名の検証（`log.showSignature`）と名前の変更の追跡（`log.follow`）を継がない（PR 5577 の r1-5）。
    """
    shape = "--pretty=tformat:"  # コミットの見出しを出さず、パスだけにする
    log = (
        "log", shape, "--name-only", "--no-renames", "--diff-merges=first-parent", "--full-history",
        "--no-show-signature", "--no-follow", "-z", f"{gathered}..{head}",
    )  # fmt: skip
    outside, dropped = _code_pathspecs(cwd)
    if outside is not None and _any_path(git.run(*log, "--", *outside)):
        return True
    return dropped is not None and _any_path(git.run(*log, "--", *dropped))


def _any_path(listed: str) -> bool:
    """NUL 区切りの出力にパスが 1 つでもあるか。"""
    return any(p.strip() for p in listed.split("\0"))


def _code_since(git: Git, gathered: str, head: str, start: git_merge.MergedStart, cwd: Path) -> bool:
    """比較の起点 `start` から `head` までにコードのファイルがあるか。

    マージと衝突したファイルは、自動マージのツリーに残る中身が衝突の種類で変わるので、`gathered` からの差分で見る
    （cross-review の差分と同じ規則。#4721 の決定 1）。
    """
    since = f"{gathered}..{head}"
    if start.tree is None:
        return range_diff_kinds(git, since, cwd)["code_in_diff"]
    conflicted = set(start.conflicted)
    merged = range_names(git, f"{start.tree}..{head}", cwd)
    own = range_names(git, since, cwd) if conflicted else (set(), set(), set())
    return diff_kinds(*((m - conflicted) | (o & conflicted) for m, o in zip(merged, own)))["code_in_diff"]
