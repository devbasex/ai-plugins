"""マージ先と PR の HEAD の設定（`.ndf/project.json`）と PR の状態を、1 回の照会で読む（#4795 の I2）。

質問と承認資料は PR の HEAD の設定から組み、マージを許す規則はマージ先の設定で決める。2 つを別の照会で読むと、
その間の更新で組み合わせが食い違うので、`GitHub.branch_file_with` の 1 回の要求に載せて同じ応答から取る。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
from itertools import chain
from types import MappingProxyType
from typing import Any, NamedTuple, Optional, Protocol

from ndf.adapters import github_merge, github_queue
from ndf.adapters.github import FileAt, GitHub, GitHubError, branch_file_room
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
    }


def pair_room() -> int:
    """`read_pair` の同じ照会に並べられるバージョンの本文の件数（`branch_file_room`。既存の選択 `_selections` の後ろに並べる）。
    これを超えて並べると、超えた分が PR とマージ先を確かめた後の要求へ回る。"""
    return branch_file_room(len(_selections(0, "", "")))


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


class StartFacts(NamedTuple):
    """既定ブランチの名前・先頭のコミット・設定の本文・定義（開発の起点を決める材料。1 回の応答から取る。#5037）。

    `project` は設定のファイルが無ければ None。`env_oid` は定義のファイルが無ければ None で、あって本文を読めなければ `env_text` が None。"""

    default: str
    tip: str
    project: Optional[str]
    env_oid: Optional[str]
    env_text: Optional[str]


class BranchEnv(NamedTuple):
    """ブランチの先頭のコミットと、その定義のファイルの oid・本文（`StartFacts` の `env_*` と同じ意味）。"""

    tip: str
    env_oid: Optional[str]
    env_text: Optional[str]


def _file_selection(path: str, fields: str) -> str:
    return f"file(path: {json.dumps(path)}) {{ {fields} }}"


_TEXT = "object { ... on Blob { text } }"


def _env_fields() -> str:
    return f"oid {_file_selection(production_merge.ENVIRONMENTS_FILE, f'oid {_TEXT}')}"


def start_selections() -> dict[str, str]:
    """既定ブランチの名前・先頭・`.ndf/project.json` の本文・`.ndf/environments.json` の oid と本文を読む選択式（名前 → 選択）。"""
    project = f"project: {_file_selection(production_merge.PROJECT_FILE, f'oid {_TEXT}')}"
    return {"start": f"defaultBranchRef {{ name target {{ ... on Commit {{ {_env_fields()} {project} }} }} }}"}


def _blob_of(node: object) -> tuple[Optional[str], Optional[str]]:
    """`file(path:)` の応答から（oid, 本文）。ファイルが無ければ（None, None）。"""
    if not isinstance(node, dict) or not isinstance(node.get("oid"), str):
        return None, None
    obj = node.get("object")
    text = obj.get("text") if isinstance(obj, dict) else None
    return node["oid"], text if isinstance(text, str) else None


def _env_commit_of(target: object) -> Optional[tuple[str, Optional[str], Optional[str]]]:
    if not isinstance(target, dict) or not isinstance(target.get("oid"), str):
        return None
    oid, text = _blob_of(target.get("file"))
    return target["oid"], oid, text


def start_facts_of(got: Mapping[str, Any]) -> Optional[StartFacts]:
    """`start_selections` の応答（名前 → 値）から `StartFacts` を作る。形が違えば None。"""
    node = got.get("start")
    target = node.get("target") if isinstance(node, dict) else None
    commit = _env_commit_of(target)
    if commit is None or not isinstance(node, dict) or not isinstance(node.get("name"), str):
        return None
    project = target.get("project") if isinstance(target, dict) else None
    project_oid, project_text = _blob_of(project)
    if project_oid is not None and project_text is None:
        return None  # 設定のファイルがあるのに本文を読めない（読めないものを無いものとして扱わない）
    return StartFacts(node["name"], commit[0], project_text, commit[1], commit[2])


def branch_env_selection(branch: str) -> str:
    """ブランチ `branch` の先頭のコミットと、その `.ndf/environments.json` の oid・本文を読む選択式。"""
    ref = json.dumps(f"refs/heads/{branch}")
    return f"ref(qualifiedName: {ref}) {{ target {{ ... on Commit {{ {_env_fields()} }} }} }}"


def commit_env_selection(sha: str) -> str:
    """コミット `sha` の `.ndf/environments.json` の oid・本文を読む選択式。"""
    return f"object(expression: {json.dumps(sha)}) {{ ... on Commit {{ {_env_fields()} }} }}"


def until_env_selection(branch: str, until: str) -> str:
    """ブランチ `branch` の、時刻 `until`（UTC）までの最後のコミットの `.ndf/environments.json` の oid・本文を読む選択式。"""
    ref = json.dumps(f"refs/heads/{branch}")
    return (
        f"ref(qualifiedName: {ref}) {{ target {{ ... on Commit {{ history(until: {json.dumps(until)}, first: 1) "
        f"{{ nodes {{ {_env_fields()} }} }} }} }} }}"
    )


def branch_env_of(node: object) -> Optional[BranchEnv]:
    """`branch_env_selection` の応答から `BranchEnv`。ブランチが無ければ None。"""
    return commit_env_of(node.get("target") if isinstance(node, dict) else None)


def commit_env_of(node: object) -> Optional[BranchEnv]:
    """`commit_env_selection` の応答（コミットの値）から `BranchEnv`。コミットが無ければ None。"""
    commit = _env_commit_of(node)
    return BranchEnv(*commit) if commit is not None else None


def until_env_of(node: object) -> Optional[BranchEnv]:
    """`until_env_selection` の応答から `BranchEnv`。時刻までのコミットが無ければ None。"""
    target = node.get("target") if isinstance(node, dict) else None
    history = target.get("history") if isinstance(target, dict) else None
    nodes = history.get("nodes") if isinstance(history, dict) else None
    commit = _env_commit_of(nodes[0]) if isinstance(nodes, list) and nodes else None
    return BranchEnv(*commit) if commit is not None else None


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


class Versions(NamedTuple):
    """PR を開いてから確かめた設定（`.ndf/project.json`）のバージョンの本文（ファイルが無いものは None、形が違うものは文字列のまま）と、
    履歴の HEAD（ID が `last_id` の項目の更新後のコミット）と、読んだ更新のうち最も新しい項目の ID。

    `unread` が空でなければ、本文の照会の一部が失敗し、`texts` は読めたバージョンだけ（古い順）で、`unread` は本文を読めなかった
    コミット（古い順）である。送信の直前の差分（`versions_since`）は、`unread` を新しい更新のコミットとともに返して読み直させる。読めた分には、失敗した要求の前の
    要求で読めた本文と、失敗と同じ応答で GitHub が返した本文の両方を含む。呼び手は、読めた分で工程の PR と確定できれば承認を求め、
    確定できなければ判定できないとき（設計書の決定 5）として扱う。読めた根拠を失敗で捨てない（#5133）。"""

    texts: list[Optional[str]]
    tip: str
    last_id: int
    unread: tuple[str, ...] = ()


class Since(NamedTuple):
    """送信の直前に履歴の差分を読んだ結果。本文を確かめ済みのバージョン（`texts`）、本文をまだ読んでいないコミット（`commits`）、
    読んだ履歴の最も新しい更新後のコミット（`tip`）とその項目の ID。"""

    texts: list[Optional[str]]
    commits: list[str]
    tip: str
    last_id: int


def _time(value: Any) -> Optional[datetime]:
    """ISO 8601 の時刻（`...Z` を含む）を読む。形が違えば None。"""
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else None
    except ValueError:  # noqa: NDF401 ネットワーク: GitHub が返した時刻の形が違えば None で返し、その項目を起点にしない
        return None


def _opened_before(update: dict, created_at: str) -> bool:
    """更新 `update` の時刻が PR を開いた時刻 `created_at` より前か。時刻を読めなければ偽。"""
    done, opened = _time(update.get("timestamp")), _time(created_at)
    if done is None or opened is None:
        return False
    return done < opened if done.tzinfo is not None and opened.tzinfo is not None else False


def effective_commits(updates: Iterable[dict], since: Callable[[dict], bool], tip: str) -> Optional[tuple[list[str], int, dict]]:
    """ブランチの更新（新しい順）から、起点（`since` が真を返す最初の項目）の時点のコミットとそれ以後のコミットを古い順に返し、
    読んだ最も新しい項目の ID と起点の項目を添える。起点より新しい項目が無ければコミットは空。

    特定できなければ None: 起点に当たらないまま一覧が終わる（空を含む）・隣り合う項目がつながらない（その時点で読むのをやめる）・
    読んだ項目の `after` のどれも `tip` でない。"""
    seen: list[dict] = []
    for item in updates:
        before, after = item.get("before"), item.get("after")
        if not isinstance(before, str) or not isinstance(after, str) or not isinstance(item.get("id"), int):
            return None
        if seen and seen[-1]["before"] != after:
            return None
        seen.append(item)
        if since(item):
            break
    else:
        return None
    if not any(i["after"] == tip for i in seen):
        return None
    origin = seen[-1]
    commits = [i["after"] for i in reversed(seen)] if len(seen) > 1 else []
    return commits, seen[0]["id"], origin


# `config_versions` の `known` の既定（呼び手が読み済みの本文が無い）
NOTHING_KNOWN: Mapping[str, Optional[str]] = MappingProxyType({})


def config_versions(
    hub: GitHub, base_ref: str, created_at: str, tip: Optional[str], known: Mapping[str, Optional[str]] = NOTHING_KNOWN
) -> Optional[Versions]:
    """PR を開いてからマージ先 `base_ref` で有効だった設定のバージョンを返す。更新履歴の照会の失敗と、有効だったバージョンを特定できないとき
    （履歴の抜け・開いた時点まで遡れない・`tip` が履歴に無い・`created_at` か `tip` が空）は None。
    読めないバージョン（ファイルが無い・形が違う）を含んでも None にせず、それも含めて返す。本文の照会が失敗したバージョンは
    除き、そのコミットを `unread` に入れて返す（最初の要求で失敗しても None にしない）。
    `known`（コミット → 呼び手が読み済みの設定の本文）にあるコミットは照会せず、その本文を使う（取得済みの本文を選び直さない）。"""
    if not created_at or not tip:
        return None
    try:
        found = effective_commits(hub.branch_activity(base_ref), lambda u: _opened_before(u, created_at), tip)
        if found is None:
            return None
        commits, last_id, origin = found
    except GitHubError:  # noqa: NDF401 ネットワーク: 照会に失敗したら None で返し、承認を求めない（設計書の決定 5）
        return None
    # 読み済みでない全履歴を 1 回で渡し、同じコミットの本文を履歴全体で 1 回だけ照会させる（分割は `files_at` が行う）
    need = [commit for commit in commits if commit not in known]
    texts, unread = hub.files_at(need, production_merge.PROJECT_FILE) if need else ([], set())
    by_commit = {**dict(zip(need, texts)), **known}
    read = [by_commit[commit] for commit in commits if commit not in unread]
    missed = tuple(dict.fromkeys(commit for commit in commits if commit in unread))
    return Versions(read, commits[-1] if commits else origin["after"], last_id, missed)


def versions_since(hub: GitHub, base_ref: str, created_at: str, held: Versions) -> Optional[Since]:
    """更新履歴を 1 回だけ読み、前回の確認位置（ID が `held.last_id` の項目）か PR を開く前の項目の、先に当たった方までの差分を返す。
    設定の本文は読まない。履歴に抜けがある・どちらにも当たらない・失敗したときは None（全件を読み直さない）。"""
    updates = iter(hub.branch_activity(base_ref))
    try:
        first = next(updates, None)
        if first is None or not isinstance(first.get("after"), str):
            return None
        found = effective_commits(
            chain([first], updates), lambda u: u.get("id") == held.last_id or _opened_before(u, created_at), first["after"]
        )
    except GitHubError:  # noqa: NDF401 ネットワーク: 照会に失敗したら None で返し、承認を求めない（設計書の決定 5）
        return None
    if found is None:
        return None
    commits, last_id, origin = found
    if origin["id"] == held.last_id:
        # 前回に本文を読めなかったコミットも読み直させる（確認位置を進めても未取得のバージョンを落とさない。#5133）
        return Since(held.texts, [*held.unread, *commits[1:]], first["after"], last_id)
    return Since([], commits, first["after"], last_id)
