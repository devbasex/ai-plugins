"""マージ先と PR の HEAD の設定（`.ndf/project.json`）と PR の状態を、1 回の照会で読む（#4795 の I2）。

質問と承認資料は PR の HEAD の設定から組み、マージを許す規則はマージ先の設定で決める。2 つを別の照会で読むと、
その間の更新で組み合わせが食い違うので、`GitHub.branch_file_with` の 1 回の要求に載せて同じ応答から取る。
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple, Optional, Protocol

from ndf.adapters import github_merge
from ndf.adapters.github import FileAt, GitHub, GitHubError
from ndf.adapters.github_pulls import PULL_FIELDS, Pull, merged_at_of, text_of
from ndf.core import production_merge


class PullState(NamedTuple):
    """照会で読んだ PR の状態。"""

    number: int
    base_ref: str
    head_ref: str
    head_sha: str
    merged: bool
    in_queue: bool
    merged_at: Optional[str]
    enqueued_at: Optional[str]
    # マージのコミット（`mergeCommit { oid }`。マージされていなければ空。マージ後の突き合わせが PR を読み直さずに使う。#5099）
    merge_sha: str = ""


class ConfigPair(NamedTuple):
    """1 回の応答から取った、マージ先（`base`）と PR の HEAD（`head`）の設定と PR の状態。"""

    base: FileAt
    head: FileAt
    pull: PullState
    default_branch: str
    strict_protected: bool
    # マージ先に従来のブランチ保護があるか（`merge.method` の確かめで、規則の無い `strict` の早送りと分ける。#4795）
    protected: bool = False
    # 同じ照会に並べて読んだバージョンの本文（`read_pair` の `extra` の順。読めないバージョンは None。#5133）
    versions: tuple[Optional[str], ...] = ()


class BaseConfig(NamedTuple):
    """PR を作る前の集計で読む、マージ先 `base_ref` の設定と HEAD のコミットの SHA（同じ応答から取る）。"""

    base: FileAt
    base_ref: str
    tip_sha: str


class PullRefs(Protocol):
    """設定の組を読むのに使う PR の番号・マージ先・HEAD（`Pull`・`PullView`・`PullState` が満たす）。"""

    @property
    def number(self) -> int: ...

    @property
    def base_ref(self) -> str: ...

    @property
    def head_sha(self) -> str: ...


class PairMoved(GitHubError):
    """照会に使った `base_ref`・`head_sha` が、同じ応答の PR の状態と違った（照会の間に PR が更新された）。"""


_PULL = f"{PULL_FIELDS} mergedAt mergeQueueEntry {{ enqueuedAt }}"


def _selections(number: int, base_ref: str, head_sha: str) -> dict[str, str]:
    path = json.dumps(f"{head_sha}:{production_merge.PROJECT_FILE}")
    ref = json.dumps(f"refs/heads/{base_ref}")
    return {
        "head": f"object(expression: {path}) {{ ... on Blob {{ oid text }} }}",
        "pull": f"pullRequest(number: {int(number)}) {{ {_PULL} }}",
        "default": "defaultBranchRef { name }",
        "strict": f"ref(qualifiedName: {ref}) {{ branchProtectionRule {{ requiresStrictStatusChecks }} }}",
    }


def read_pair_of(hub: GitHub, pull: PullRefs, extra: Sequence[str] = (), every_error: bool = False) -> ConfigPair:
    """PR `pull` の番号・マージ先・HEAD で `read_pair` を読む。`extra` は同じ照会に並べて本文を読むコミット。

    `every_error` は、送信の直前の最終確認（早送り）が渡す。`NOT_FOUND` も誤りとして扱い、今の設定の取得の誤りで返った `file: null` を
    ファイルが無い応答と取り違えない（`GitHub.graphql` の `every_error`）。"""
    return read_pair(hub, pull.number, pull.base_ref, pull.head_sha, extra, every_error)


def read_pair(hub: GitHub, number: int, base_ref: str, head_sha: str, extra: Sequence[str] = (), every_error: bool = False) -> ConfigPair:
    """PR `number` のマージ先 `base_ref` と HEAD `head_sha` の設定・PR の状態・既定のブランチ・従来の保護の最新化の要否を 1 回で読む。

    照会の失敗は `GitHubError`、応答に PR が無ければ `GitHubError`、応答の PR のマージ先か HEAD が引数と違えば `PairMoved`
    （打ち直さない。呼び出し元が止まり、コマンドを打ち直すと新しい ref と SHA で読む）。"""
    selections = _selections(number, base_ref, head_sha)
    aliases = [github_merge.version_alias(i) for i in range(len(extra))]
    for alias, sha in zip(aliases, extra):
        selections[alias] = github_merge.version_selection(sha, production_merge.PROJECT_FILE)
    # 並べたバージョンの本文だけに誤りが返っても、設定と PR がそろっていれば使う（読めないバージョンは None）
    tolerate: dict[str, Any] = {"tolerate": aliases} if extra else {}
    if every_error:
        tolerate["every_error"] = True
    base, got, _ = hub.branch_file_with(base_ref, production_merge.PROJECT_FILE, selections, **tolerate)
    node = got.get("pull")
    if not isinstance(node, dict):
        raise GitHubError(f"#{number} の PR の状態を読めない")
    pull = _pull_of(node)
    if (pull.base_ref, pull.head_sha) != (base_ref, head_sha):
        raise PairMoved(
            f"#{number} の照会の間に PR が更新された（読んだマージ先 {base_ref}・HEAD {head_sha[:12]}、今は {pull.base_ref}・"
            f"{pull.head_sha[:12]}）。打ち直す"
        )
    default = got.get("default")
    strict = got.get("strict")
    rule = strict.get("branchProtectionRule") if isinstance(strict, dict) else None
    return ConfigPair(
        base,
        github_merge.file_in(base.repo, got.get("head")),
        pull,
        text_of(default.get("name")) if isinstance(default, dict) else "",
        isinstance(rule, dict) and rule.get("requiresStrictStatusChecks") is True,
        isinstance(rule, dict),
        github_merge.versions_of(got, len(extra)),
    )


def _pull_of(node: dict[str, Any]) -> PullState:
    pull = Pull.from_graphql(node)
    entry = node.get("mergeQueueEntry")
    return PullState(
        pull.number,
        pull.base_ref,
        pull.head_ref,
        pull.head_sha,
        pull.merged,
        pull.queued,
        merged_at_of(node),
        entry.get("enqueuedAt") if isinstance(entry, dict) and isinstance(entry.get("enqueuedAt"), str) else None,
        pull.merge_sha,
    )


def read_base(hub: GitHub, base_ref: str) -> BaseConfig:
    """マージ先 `base_ref` の `.ndf/project.json` と HEAD のコミットの SHA を 1 回の照会で読む（PR がまだ無い集計で使う）。

    照会の失敗は `GitHubError`、応答に HEAD の SHA が無ければ `GitHubError`。HEAD は設定と同じ照会が読む `FileAt.tip` を使う。"""
    base, _, _ = hub.branch_file_with(base_ref, production_merge.PROJECT_FILE, {})
    if not base.tip:
        raise GitHubError(f"マージ先 {base_ref} の HEAD のコミットを読めない")
    return BaseConfig(base, base_ref, base.tip)


def release_differs(base: Mapping[str, Any], head: Mapping[str, Any]) -> bool:
    """マージ先と HEAD の `branch_strategy` のセクション（検査済み）で、リリースの設定（`release`）が違うか（キーの順は見ない）。"""
    return json.dumps(base.get("release"), sort_keys=True) != json.dumps(head.get("release"), sort_keys=True)
