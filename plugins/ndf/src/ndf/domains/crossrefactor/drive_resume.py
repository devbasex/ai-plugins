"""cross-refactoring の再開の引数の突き合わせ（`drive` から分けた。#5037）。

- 未完了の状態を続ける前に、記録の対象ブランチと結果を変える引数を今回と比べる（`_resume_mismatch`）
- 記録と今回で `--base` の表記（`<ブランチ>` と `<リモート>/<ブランチ>`）だけが違い、そのブランチを今回取得できたなら、同じ引数とみなす。
  範囲などほかの引数は文字列のまま比べる（#4634。`_compare_args`・`_fetch_if_spelling`・`_accepted_args`）

`drive` を import しない（`drive` がこのモジュールを読む）。
"""

from __future__ import annotations

import enum
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters import git, github
from ndf.core.converge import worktree
from ndf.domains.crossrefactor.drive_types import DriveStopped, Finish, Ports, RunConfig


def _resume_mismatch(cfg: RunConfig, state: Mapping[str, Any], path: Path, args: Sequence[str]) -> Optional[Finish]:
    """未完了の状態を続ける前に、記録の対象ブランチと結果を変える引数を今（`args`。`_accepted_args`）と比べる。違えば止まる。

    違う引数で続けると、前回の範囲で選んだ項目と予算をそのまま処理し、今回の範囲の外まで公開してしまう。
    """
    if "args" not in state:
        return None
    if state["branch"] == cfg.branch and list(state["args"]) == list(args):
        return None
    detail = f"未完了の状態の対象ブランチか結果を変える引数が今回と違う。前と同じ引数で打ち直すか、状態ファイル {path} を消してから打ち直す"
    return Finish("invalid", detail)


def _base_of_pr(cfg: RunConfig, ports: Ports, repo: git.Git) -> str:
    """PR のマージ先のブランチ（`--base` がコミットのときだけ読む）。読めなければ、MVV を決められないので止める。"""
    try:
        return ports.github(repo).pull(cfg.pr).base_ref
    except github.GitHubError as exc:
        raise DriveStopped("precondition", f"PR #{cfg.pr} のマージ先のブランチを読めないので、MVV を決められない: {exc}") from exc


class _Fetched(NamedTuple):
    """`_fetch_both` の戻り値。"""

    head: str  # PR の先頭のコミット
    base_branch: str  # MVV を読むブランチ
    base_tip: str  # MVV を読むブランチの先頭のコミット
    diff_base: str  # 差分の起点のコミット


def _fetch_both(cfg: RunConfig, ports: Ports, repo: git.Git) -> _Fetched:
    """PR のブランチと MVV を読むブランチを 1 回で取得し、PR の先頭・MVV を読むブランチ・その先頭のコミット・差分の起点の
    コミットを返す。取得が進めるのはリモート追跡参照だけなので、差分の起点に手元のブランチの名前は使わない。"""
    remote = repo.remote()

    def fetch(branch: str) -> tuple[str, str]:
        return worktree.fetch_tips(repo, cfg.branch, remote, branch)

    (head, tip), base = worktree.fetch_base(repo, cfg.base, remote, fetch, lambda: _base_of_pr(cfg, ports, repo))
    return _Fetched(
        head=head,
        base_branch=base.branch,
        base_tip=tip,
        diff_base=base.commit if base.commit is not None else tip,
    )


class ArgsMatch(enum.Enum):
    """記録の引数と今回の引数を、取得の前に比べた結果（#4634）。"""

    SAME = "same"
    BASE_SPELLING = "base_spelling"  # 違うのは `--base` の表記だけで、どちらも同じ名前のブランチをまず取得する
    DIFFERENT = "different"


def _compare_args(recorded: Sequence[str], current: Sequence[str], remote: str) -> ArgsMatch:
    """記録の引数と今回の引数を比べる（先頭が `--base`）。取得しない。

    `BASE_SPELLING` は、先頭より後ろがすべて同じで、先頭の 2 つの値が違い、どちらも完全な SHA でなく、`worktree.base_branch` を
    当てると同じ空でない名前になるときだけ（この変更の前の既定の起動の `<ブランチ>` と、後の `<リモート>/<ブランチ>` の組）。
    """
    recorded, current = list(recorded), list(current)
    if recorded == current:
        return ArgsMatch.SAME
    if not recorded or len(recorded) != len(current) or recorded[1:] != current[1:]:
        return ArgsMatch.DIFFERENT
    before, now = recorded[0], current[0]
    if git.FULL_SHA.match(before) or git.FULL_SHA.match(now):
        return ArgsMatch.DIFFERENT
    name = worktree.base_branch(before, remote)
    return ArgsMatch.BASE_SPELLING if name and name == worktree.base_branch(now, remote) else ArgsMatch.DIFFERENT


def _fetch_if_spelling(cfg: RunConfig, repo: git.Git, match: Optional[ArgsMatch], remote: str) -> Optional[_Fetched]:
    """比べた結果（`match`。記録が無ければ None）が `BASE_SPELLING` のときだけ、PR のブランチと `--base` のブランチを 1 回で取得して返す。

    取得しなかったときと、取得に失敗して取得先にブランチが無いと確かめたときは None。ブランチがあるのに取得できなかったときと、
    有無を照会できなかったときは取得の `GitError` を上げる（通信の失敗を引数の違いと取り違えない）。タグやコミットとして解決し直さず、
    GitHub にも照会しない。
    """
    if match is not ArgsMatch.BASE_SPELLING:
        return None
    branch = worktree.base_branch(cfg.base, remote)
    try:
        head, tip = worktree.fetch_tips(repo, cfg.branch, remote, branch)
    except git.GitError as exc:
        try:
            present = repo.remote_head(remote, branch) is not None
        except git.GitError:
            raise exc from None
        if present:
            raise
        return None
    return _Fetched(head=head, base_branch=branch, base_tip=tip, diff_base=tip)


def _accepted_args(cfg: RunConfig, recorded: Optional[Sequence[str]], fetched: Optional[_Fetched], match: Optional[ArgsMatch]) -> list[str]:
    """記録と比べる今回の引数の並び。`--base` の表記だけが違い（`match`）、そのブランチを取得できたなら記録の並び、ほかは `cfg.args()`。"""
    if recorded is not None and fetched is not None and match is ArgsMatch.BASE_SPELLING:
        return list(recorded)
    return cfg.args()


def _match_of(cfg: RunConfig, recorded: Optional[Sequence[str]], remote: str) -> Optional[ArgsMatch]:
    """記録の引数と今回の引数を 1 回だけ比べる。記録が無ければ None。"""
    return _compare_args(recorded, cfg.args(), remote) if recorded is not None else None
