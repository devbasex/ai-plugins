"""マージ先と PR の HEAD の設定（`.ndf/project.json`）と PR の状態を、1 回の照会で読む（#4795 の I2）。

質問と承認資料は PR の HEAD の設定から組み、マージを許す規則はマージ先の設定で決める。2 つを別の照会で読むと、
その間の更新で組み合わせが食い違うので、`GitHub.branch_file_with` の 1 回の要求に載せて同じ応答から取る。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, NamedTuple, Optional, Protocol

from ndf.adapters import github_merge, github_queue
from ndf.adapters.github import FileAt, GitHub, GitHubError
from ndf.adapters.github_pulls import PULL_FIELDS, Pull, text_of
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


class ConfigPair(NamedTuple):
    """1 回の応答から取った、マージ先（`base`）と PR の HEAD（`head`）の設定と PR の状態。"""

    base: FileAt
    head: FileAt
    pull: PullState
    default_branch: str
    strict_protected: bool
    # マージ先に従来のブランチ保護があるか（`merge.method` の確かめで、規則の無い `strict` の早送りと分ける。#4795）
    protected: bool = False
    # 同じ応答で読んだマージ先の先頭のコミットの SHA（読めなければ空。承認資料の設定と同じコミットで確かめる。PR 5197 の r3-8）
    base_sha: str = ""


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


def _blob_selection(sha: str, fields: str = "oid") -> str:
    """コミット `sha` の `.ndf/project.json` の Blob から `fields` を読む選択式。"""
    return f"object(expression: {json.dumps(f'{sha}:{production_merge.PROJECT_FILE}')}) {{ ... on Blob {{ {fields} }} }}"


def _selections(number: int, base_ref: str, head_sha: str) -> dict[str, str]:
    path = json.dumps(f"{head_sha}:{production_merge.PROJECT_FILE}")
    ref = json.dumps(f"refs/heads/{base_ref}")
    return {
        "head": f"object(expression: {path}) {{ ... on Blob {{ oid text }} }}",
        "pull": f"pullRequest(number: {int(number)}) {{ {_PULL} }}",
        "default": "defaultBranchRef { name }",
        "strict": f"ref(qualifiedName: {ref}) {{ branchProtectionRule {{ requiresStrictStatusChecks }} }}",
        "tip": f"ref(qualifiedName: {ref}) {{ target {{ oid }} }}",
    }


def read_pair_of(hub: GitHub, pull: PullRefs) -> ConfigPair:
    """PR `pull` の番号・マージ先・HEAD で `read_pair` を読む。"""
    return read_pair(hub, pull.number, pull.base_ref, pull.head_sha)


def read_pair(hub: GitHub, number: int, base_ref: str, head_sha: str) -> ConfigPair:
    """PR `number` のマージ先 `base_ref` と HEAD `head_sha` の設定・PR の状態・既定のブランチ・従来の保護の最新化の要否を 1 回で読む。

    照会の失敗は `GitHubError`、応答に PR が無ければ `GitHubError`、応答の PR のマージ先か HEAD が引数と違えば `PairMoved`
    （打ち直さない。呼び出し元が止まり、コマンドを打ち直すと新しい ref と SHA で読む）。"""
    base, got, _ = hub.branch_file_with(base_ref, production_merge.PROJECT_FILE, _selections(number, base_ref, head_sha))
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
    tip = got.get("tip")
    target = tip.get("target") if isinstance(tip, dict) else None
    return ConfigPair(
        base,
        github_merge.file_in(base.repo, got.get("head")),
        pull,
        text_of(default.get("name")) if isinstance(default, dict) else "",
        isinstance(rule, dict) and rule.get("requiresStrictStatusChecks") is True,
        isinstance(rule, dict),
        text_of(target.get("oid")) if isinstance(target, dict) else "",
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
        node.get("mergedAt") if isinstance(node.get("mergedAt"), str) else None,
        entry.get("enqueuedAt") if isinstance(entry, dict) and isinstance(entry.get("enqueuedAt"), str) else None,
    )


def read_base(hub: GitHub, base_ref: str) -> BaseConfig:
    """マージ先 `base_ref` の `.ndf/project.json` と HEAD のコミットの SHA を 1 回の照会で読む（PR がまだ無い集計で使う）。

    照会の失敗は `GitHubError`、応答に HEAD の SHA が無ければ `GitHubError`。"""
    ref = json.dumps(f"refs/heads/{base_ref}")
    base, got, _ = hub.branch_file_with(
        base_ref, production_merge.PROJECT_FILE, {"tip": f"ref(qualifiedName: {ref}) {{ target {{ oid }} }}"}
    )
    tip = got.get("tip")
    target = tip.get("target") if isinstance(tip, dict) else None
    oid = target.get("oid") if isinstance(target, dict) else None
    if not isinstance(oid, str) or not oid:
        raise GitHubError(f"マージ先 {base_ref} の HEAD のコミットを読めない")
    return BaseConfig(base, base_ref, oid)


def release_differs(base: Mapping[str, Any], head: Mapping[str, Any]) -> bool:
    """マージ先と HEAD の `branch_strategy` のセクション（検査済み）で、リリースの設定（`release`）が違うか（キーの順は見ない）。"""
    return json.dumps(base.get("release"), sort_keys=True) != json.dumps(head.get("release"), sort_keys=True)


def pair_reaches(pair: ConfigPair, repo: str) -> bool:
    """マージ先と PR の HEAD の両方の設定で判定し、どちらかでマージが本番へ反映されるなら真（#4795 の I4）。

    設定を読めない（`unknown`）・本番の設定が無い（`unset`）ときも、`ndf ci merge` と同じく反映されるとみなす。"""
    return any(
        production_merge.reaches_production(
            production_merge.judge_project_text(found.text, pair.pull.base_ref, source_repo=found.repo, repo=repo)
        )
        for found in (pair.base, pair.head)
    )


class QueueAhead(NamedTuple):
    """キューでこの PR より先に並ぶ項目。`text` はその PR の HEAD の `.ndf/project.json` の本文（ファイルが無ければ None）。

    `known` が偽なら、HEAD の設定を読めていない（HEAD の参照が無い・参照の先が PR の HEAD と違う・blob があるのに本文が無い）。
    まとめの書式の項目を、その項目自身の設定で分類するのに使う（PR 5197 の r7-2）。"""

    head_ref: str
    text: Optional[str]
    known: bool


class QueueGroup(NamedTuple):
    """キューの検査（`ndf ci queue-check`）が 1 回の照会で読む値。`*_oid` は各コミットの `.ndf/project.json` の blob の oid。"""

    pull: PullState
    group_oid: Optional[str]
    base_oid: Optional[str]
    head_oid: Optional[str]
    # マージ先の merge queue のグループの方式（`ALLGREEN`・`HEADGREEN`。読めなければ None）と、この PR より先に並ぶ項目
    # （キューの位置の順）。先に並ぶ項目を確定できなければ None（PR 5197 の r4-2・r5-1・r7-2）
    grouping: Optional[str] = None
    ahead: Optional[tuple[QueueAhead, ...]] = ()
    # `merge_group.base_sha` と PR の HEAD の `.ndf/project.json` の本文（ファイルが無いか、blob があっても本文を読めなければ None。
    # どちらかは `*_oid` で見分ける）。まとめの PR かを分類するのに使う（PR 5197 の r5-2・r6-4・r6-5）
    base_text: Optional[str] = None
    head_text: Optional[str] = None


def read_queue_group(hub: GitHub, number: int, base_ref: str, group_head: str, group_base: str, pr_head: str) -> QueueGroup:
    """PR `number` の状態（キューの項目の追加時刻を含む）と、グループのコミット・`merge_group.base_sha`・PR の HEAD の設定の oid を
    1 回の照会で読む（#4795）。照会の失敗・PR が無ければ `GitHubError`。

    キューの方式と並びも同じ照会で読む。並びは `ALLGREEN` でないキューでだけ使うが、方式が分かる前に読む別の照会を足すより、
    1 ページ（`github_queue.QUEUE_ENTRIES_PER_PAGE` 件）を同じ要求に含めるほうが、GitHub への要求の回数も待ち時間も増えない（PR 5197 の r5-8）。"""
    selections = {
        "pull": f"pullRequest(number: {int(number)}) {{ {_PULL} }}",
        "group": _blob_selection(group_head),
        "base": _blob_selection(group_base, "oid text"),
        "head": _blob_selection(pr_head, "oid text"),
    }
    config = f"file(path: {json.dumps(production_merge.PROJECT_FILE)}) {{ oid object {{ ... on Blob {{ text }} }} }}"
    # 別名（`aheadName`・`aheadSha`）で受け、PR の読み手（`github_pulls`）と同じ名前の値をここで読み直さない
    pull = f"number aheadName: headRefName aheadSha: headRefOid headRef {{ target {{ oid ... on Commit {{ {config} }} }} }}"
    entries = github_queue.entries_selection(f"position headCommit {{ oid }} pullRequest {{ {pull} }}", "null")
    selections["queue"] = f"mergeQueue(branch: {json.dumps(base_ref)}) {{ configuration {{ mergingStrategy }} {entries} }}"
    _, got, _ = hub.branch_file_with(base_ref, production_merge.PROJECT_FILE, selections)
    node = got.get("pull")
    if not isinstance(node, dict):
        raise GitHubError(f"#{number} の PR の状態を読めない")

    def oid(key: str) -> Optional[str]:
        found = got.get(key)
        return found.get("oid") if isinstance(found, dict) and isinstance(found.get("oid"), str) else None

    def text(key: str) -> Optional[str]:
        found = got.get(key)
        return found.get("text") if isinstance(found, dict) and isinstance(found.get("text"), str) else None

    grouping, ahead = _queue_order(got.get("queue"), number, group_head)
    return QueueGroup(_pull_of(node), oid("group"), oid("base"), oid("head"), grouping, ahead, text("base"), text("head"))


def _queue_order(queue: Any, number: int, group_head: str) -> tuple[Optional[str], Optional[tuple[QueueAhead, ...]]]:
    """`mergeQueue` の応答から、グループの方式と、PR `number` より先に並ぶ項目（位置の順。`_ahead_of`）を取る。

    先に並ぶ項目は、応答がこのグループを覆うと確かめられたときだけ返す。キューが無い・項目の形が違う・1 ページで読み切れない
    （`github_queue.read_page`）・自分の項目が無いか、自分の項目のコミットが検査するグループのコミット `group_head` でない
    （照会の前にキューが組み直された）なら None（先に並ぶ項目を確定できない。PR 5197 の r5-1）。"""
    if not isinstance(queue, dict):
        return None, None
    config = queue.get("configuration")
    found = config.get("mergingStrategy") if isinstance(config, dict) else None
    grouping = found if isinstance(found, str) else None
    try:
        nodes, after = github_queue.read_page(queue.get("entries"))
    except GitHubError:
        return grouping, None
    if after is not None:
        return grouping, None
    rows = []
    for n in nodes:
        pr, pos, commit = n.get("pullRequest"), n.get("position"), n.get("headCommit")
        if not isinstance(pr, dict) or not isinstance(pos, int) or not isinstance(pr.get("number"), int):
            return grouping, None
        rows.append((pos, pr["number"], _ahead_of(pr), commit.get("oid") if isinstance(commit, dict) else None))
    own = next(((pos, sha) for pos, num, _, sha in rows if num == number), None)
    if own is None or own[1] != group_head:
        return grouping, None
    return grouping, tuple(item for pos, _, item, _ in sorted(rows, key=lambda row: row[0]) if pos < own[0])


def _ahead_of(pr: dict[str, Any]) -> QueueAhead:
    """キューの項目の PR の応答から、ブランチ名と、その PR の HEAD の設定の本文（`QueueAhead`）を取る。"""
    ref, head = text_of(pr.get("aheadName")), pr.get("headRef")
    target = head.get("target") if isinstance(head, dict) else None
    sha = pr.get("aheadSha")
    if not isinstance(target, dict) or not isinstance(sha, str) or target.get("oid") != sha or "file" not in target:
        return QueueAhead(ref, None, False)
    found = target["file"]
    if found is None:
        return QueueAhead(ref, None, True)
    blob = found.get("object") if isinstance(found, dict) else None
    text = blob.get("text") if isinstance(blob, dict) else None
    return QueueAhead(ref, text if isinstance(text, str) else None, isinstance(text, str))
