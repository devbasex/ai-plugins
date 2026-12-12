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
    # 同じ照会で読んだ、定義を変えるマージかの判定に要る値（`definition_selections`。読めなければ None。#5037）
    definition: Optional[DefinitionFacts] = None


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
    return branch_file_room(len(_selections(0, "", "")) + len(definition_selections(0, "", "")))


def read_pair_of(hub: GitHub, pull: PullRefs, extra: Sequence[str] = (), every_error: bool = False) -> ConfigPair:
    """PR `pull` の番号・マージ先・HEAD で `read_pair` を読む。`extra` は同じ照会に並べて本文を読むコミット。

    `every_error` は、送信の直前の最終確認（早送り）が渡す。`NOT_FOUND` も誤りとして扱い、今の設定の取得の誤りで返った `file: null` を
    ファイルが無い応答と取り違えない（`GitHub.graphql` の `every_error`）。"""
    return read_pair(hub, pull.number, pull.base_ref, pull.head_sha, extra, every_error)


def read_pair(hub: GitHub, number: int, base_ref: str, head_sha: str, extra: Sequence[str] = (), every_error: bool = False) -> ConfigPair:
    """PR `number` のマージ先 `base_ref` と HEAD `head_sha` の設定・PR の状態・既定のブランチ・従来の保護の最新化の要否を 1 回で読む。

    照会の失敗は `GitHubError`、応答に PR が無ければ `GitHubError`、応答の PR のマージ先か HEAD が引数と違えば `PairMoved`
    （打ち直さない。呼び出し元が止まり、コマンドを打ち直すと新しい ref と SHA で読む）。

    `extra` か `every_error` を渡すと `NOT_FOUND` も失敗にするが、定義の選択の下のファイルの不在だけは許す。GitHub は定義のファイルが
    無いだけでも `NOT_FOUND` を返すので、許さないと定義を置いていないリポジトリの最終確認が必ず失敗する。"""
    selections, definition = _selections(number, base_ref, head_sha), definition_selections(number, base_ref, head_sha)
    selections.update(definition)
    aliases = [github_merge.version_alias(i) for i in range(len(extra))]
    for alias, sha in zip(aliases, extra):
        selections[alias] = github_merge.version_selection(sha, production_merge.PROJECT_FILE)
    # 並べたバージョンの本文だけに誤りが返っても、設定と PR がそろっていれば使う（読めないバージョンは None）
    options: dict[str, Any] = {}
    if extra or every_error:
        loose = {**dict.fromkeys(aliases, github_merge.ANY_ERROR), **dict.fromkeys(definition, github_merge.ABSENT_FILE)}
        options = {"tolerate": loose, "every_error": every_error}
    base, got, _ = hub.branch_file_with(base_ref, production_merge.PROJECT_FILE, selections, **options)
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
        definition_facts_of(got),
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


class DefinitionFacts(NamedTuple):
    """1 回の照会で取った、定義を変えるマージかの判定と識別子に要る値（#5037）。`*_env` は `.ndf/environments.json` の blob の oid（ファイルが無ければ None。
    読めないときは None にせず、`definition_facts_of` がこの値の組を作らない）。

    `start` は既定ブランチの値で、読めなければ None（起点を決められない）。
    `trial_commit` は GitHub が PR ごとに作る試しのマージのコミットの oid で、衝突していれば None。"""

    start: Optional[StartFacts]
    base_env: Optional[str]
    head_env: Optional[str]
    trial_commit: Optional[str]
    trial_env: Optional[str]
    trial_project: Optional[str]


class DefinitionId(NamedTuple):
    """定義の識別子。マージによって定義が書き込まれるブランチ `base` とその定義の blob の oid（無ければ None）、
    マージの後の起点がマージ先と違えばその名前 `start` と定義の oid。起点がマージ先と同じなら `start` は空。"""

    base: str
    base_blob: Optional[str]
    start: str = ""
    start_blob: Optional[str] = None

    def render(self) -> str:
        """承認の証跡に残す 1 行の文字列。"""
        text = f"{self.base}@{self.base_blob or '無し'}"
        return f"{text} / {self.start}@{self.start_blob or '無し'}" if self.start else text


class DefinitionMerge(NamedTuple):
    """PR のマージが定義を変えるかの判定。`changes` は承認の証跡を必須にする条件、`touches` は承認ゲートを省かせない条件
    （`changes` が真なら `touches` も真）。`ident` は `changes` か `start_moves` が真のときだけ求め、求められなければ None。`start_moves` は PR が起点を別のブランチへ切り替えるか。"""

    changes: bool
    touches: bool
    reasons: tuple[str, ...]
    ident: Optional[DefinitionId]
    start_moves: bool


class _Unread(Exception):
    """判定に要る値を読めなかった（`definition_merge` が定義を変えるマージとして扱う）。"""


def _commit_selection(expression: str, fields: str = "") -> str:
    """`expression` が指すコミットの oid と定義の oid（と `fields`）を読む選択式。

    ファイルの Blob を直接選ぶと、コミットを読めないときもファイルが無いときも null になる。コミットを選んで 2 つを分ける。
    コミットを読めてファイルが無いとき、GitHub は `file: null` に `NOT_FOUND` の誤りを添える（2026-12-12 に実測）。これは読み取りの失敗でなく、
    ファイルが無いときのふだんの応答である。ほかの種類の誤りは `GitHub.graphql` が `GitHubError` にする。"""
    env = _file_selection(production_merge.ENVIRONMENTS_FILE, "oid")
    return f"object(expression: {json.dumps(expression)}) {{ ... on Commit {{ oid {env} {fields} }} }}"


def _env_oid_of(commit: object) -> Optional[str]:
    """コミットの応答 `commit` の定義の oid。ファイルが無ければ None、コミットかファイルの値を読めなければ `_Unread`。"""
    if not isinstance(commit, dict) or _node_oid(commit) is None or "file" not in commit:
        raise _Unread("定義のコミットを読めない")
    oid = _node_oid(commit["file"])
    if oid is None and commit["file"] is not None:
        raise _Unread("定義のファイルを読めない")
    return oid


def _project_text_of(commit: Mapping[str, Any]) -> Optional[str]:
    """コミットの応答 `commit` の設定の本文。ファイルが無ければ None、あるのに本文を読めなければ `_Unread`。"""
    oid, text = _blob_of(commit.get("project"))
    if oid is not None and text is None:
        raise _Unread("設定の本文を読めない")
    return text


def definition_selections(number: int, base_ref: str, head_sha: str) -> dict[str, str]:
    """マージ先と head の定義の oid、試しのマージのコミットの oid・定義の oid・設定の本文、既定ブランチの起点の材料（`start_selections`）を読む選択式。"""
    env, project = production_merge.ENVIRONMENTS_FILE, production_merge.PROJECT_FILE
    trial = (
        f"pullRequest(number: {int(number)}) {{ potentialMergeCommit {{ oid {_file_selection(env, 'oid')} "
        f"project: {_file_selection(project, f'oid {_TEXT}')} }} }}"
    )
    return {
        "base_env": _commit_selection(f"refs/heads/{base_ref}"),
        "head_env": _commit_selection(head_sha),
        "trial": trial,
        **start_selections(),
    }


def _node_oid(node: object) -> Optional[str]:
    return node["oid"] if isinstance(node, dict) and isinstance(node.get("oid"), str) else None


def definition_facts_of(got: Mapping[str, Any]) -> Optional[DefinitionFacts]:
    """`definition_selections` の応答（名前 → 値）から `DefinitionFacts` を作る。

    マージ先・head のコミットか、試しのマージのコミットの中身を読めなければ None（読めないものを無いものとして扱わない）。"""
    trial_node = got.get("trial")
    merged = trial_node.get("potentialMergeCommit") if isinstance(trial_node, dict) else None
    commit = _node_oid(merged)
    env_oid, project = None, None
    try:
        base_env, head_env = _env_oid_of(got.get("base_env")), _env_oid_of(got.get("head_env"))
        if commit is not None and isinstance(merged, dict):
            env_oid, project = _env_oid_of(merged), _project_text_of(merged)
    except _Unread:  # noqa: NDF401 ネットワーク: 応答を読めなければ None で返し、呼び出し元は定義を変えるマージとして扱う
        return None
    return DefinitionFacts(start_facts_of(got), base_env, head_env, commit, env_oid, project)


class _Fork(NamedTuple):
    env: Optional[str]
    project: Optional[str]


class _Reader:
    """判定に必要な値を、必要なときだけ読む（同じ値は 1 回しか読まない）。読めなければ `_Unread`。"""

    def __init__(self, hub: GitHub, facts: DefinitionFacts, start: StartFacts, pull: PullState) -> None:
        self.hub, self.facts, self.start, self.head_sha = hub, facts, start, pull.head_sha
        # 初めの照会で読んだマージ先と既定ブランチの定義は読み直さない
        self._envs: dict[str, Optional[str]] = {pull.base_ref: facts.base_env, start.default: start.env_oid}
        self._forks: dict[str, _Fork] = {}

    def env(self, branch: str) -> Optional[str]:
        """ブランチ `branch` の先頭の定義の oid。ブランチが無ければ `_Unread`。"""
        if branch not in self._envs:
            found = branch_env_of(self.hub.aliased({"b": branch_env_selection(branch)})["b"])
            if found is None:
                raise _Unread(f"ブランチ {branch} が無い")
            if found.env_oid is not None and found.env_text is None:
                raise _Unread(f"ブランチ {branch} の定義の本文を読めない")
            self._envs[branch] = found.env_oid
        return self._envs[branch]

    def fork(self, branch: str) -> _Fork:
        """ブランチ `branch` と head の分岐点のコミットの定義の oid と設定の本文。"""
        if branch not in self._forks:
            sha = self.hub.merge_base(branch, self.head_sha)
            if not sha:
                raise _Unread(f"{branch} と head の分岐点を読めない")
            project = f"project: {_file_selection(production_merge.PROJECT_FILE, f'oid {_TEXT}')}"
            found = self.hub.aliased({"fork": _commit_selection(sha, project)})["fork"]
            env = _env_oid_of(found)  # コミットを読めなければ、設定を見る前に `_Unread`
            self._forks[branch] = _Fork(env, _project_text_of(found))
        return self._forks[branch]

    def name_at_fork(self, branch: str) -> str:
        """分岐点の設定が指す起点の名前。決められなければ `_Unread`。"""
        name = production_merge.start_of(self.fork(branch).project, self.start.default)
        if name is None:
            raise _Unread("分岐点の設定から起点を決められない")
        return name


_UNREAD_REASON = "定義を変えるかを確かめられない"


def _start_name_changes(reader: _Reader, old: str, new: str, base: str) -> bool:
    """起点の指定を `old` から `new` へ変える PR で、読まれる定義の内容が変わるか（変更の後の起点がマージ先なら試しのマージの定義）。"""
    if new == base:
        if reader.facts.trial_commit is None:
            raise _Unread("試しのマージのコミットが無い")
        after = reader.facts.trial_env
    else:
        after = reader.env(new)
    return reader.env(old) != after


def _judge_definition(pair: ConfigPair, reader: _Reader, start_name: str) -> tuple[bool, bool, list[str], bool]:
    facts, start, base = reader.facts, reader.start, pair.pull.base_ref
    default = start.default
    production = production_merge.production_of(start.project)
    is_prod = production is not None and base == production and base != start_name
    base_touch = production_merge.pr_touches(facts.base_env, facts.head_env, lambda: reader.fork(base).env)
    reasons: list[str] = []
    moves = False
    if base == start_name and base_touch:
        reasons.append("開発の起点の定義を変える")
    if base == default or is_prod:
        old = production_merge.start_of(pair.base.text, default) if is_prod else start_name
        new = production_merge.start_of(pair.head.text, default)
        if old is None or new is None:
            raise _Unread("設定から起点を決められない")
        named = production_merge.pr_touches(old, new, lambda: reader.name_at_fork(base))
        if base == default:
            moves = named
            if named and _start_name_changes(reader, start_name, new, base):
                reasons.append("起点の指定を変え、読まれる定義の内容が変わる")
        elif named and new != start_name and reader.env(new) != reader.env(start_name):
            reasons.append("起点の指定を変え、起点に無い定義を持ち込む")
    if is_prod and base_touch and production_merge.pr_touches(reader.env(start_name), facts.head_env, lambda: reader.fork(start_name).env):
        reasons.append("起点に無い定義を持ち込む")
    changes = bool(reasons)
    if not changes and not is_prod and base_touch:
        reasons.append("マージ先の定義を変える")
    return changes, changes or (not is_prod and base_touch), reasons, moves


def _definition_id(pair: ConfigPair, reader: _Reader, start_name: str) -> Optional[DefinitionId]:
    facts, base = reader.facts, pair.pull.base_ref
    if facts.trial_commit is None:
        return None
    name = production_merge.start_of(facts.trial_project, reader.start.default) if base == reader.start.default else start_name
    if name is None:
        raise _Unread("試しのマージの設定から起点を決められない")
    if name == base:
        return DefinitionId(base, facts.trial_env)
    return DefinitionId(base, facts.trial_env, name, reader.env(name))


def definition_merge(hub: GitHub, pair: ConfigPair) -> DefinitionMerge:
    """PR のマージが定義を変えるか（`changes`・`touches`）と、承認を結び付ける定義の識別子を決める。

    値が違うときだけ分岐点と起点の先頭を読む。判定に必要な値を 1 つでも読めなければ、定義を変えるマージとして扱う。
    `ident` は承認の証跡と照らす値なので、定義を変えるか起点を切り替えるときだけ求める（どちらでもない PR で起点の先頭を読む要求を増やさない）。
    試しのマージのコミットが無ければ None で、呼び出し元は回答を受けず、マージもしない。起点の名前か先頭の定義を読めなければ、
    None に加えて定義を変えるマージとして扱う。"""
    facts = pair.definition
    start = facts.start if facts is not None else None
    name = production_merge.start_of(start.project, start.default) if start is not None else None
    if facts is None or start is None or name is None:
        return DefinitionMerge(True, True, (_UNREAD_REASON,), None, False)
    reader = _Reader(hub, facts, start, pair.pull)
    try:
        changes, touches, reasons, moves = _judge_definition(pair, reader, name)
    except (GitHubError, _Unread):
        changes, touches, reasons, moves = True, True, [_UNREAD_REASON], False
    try:
        ident = _definition_id(pair, reader, name) if changes or moves else None
    except (GitHubError, _Unread):
        ident, changes, touches = None, True, True
        if _UNREAD_REASON not in reasons:
            reasons.append(_UNREAD_REASON)
    return DefinitionMerge(changes, touches, tuple(reasons), ident, moves)


def read_definition_merge(hub: GitHub, number: int, base_ref: str, head_sha: str) -> DefinitionMerge:
    """`read_pair` を打って `definition_merge` を返す。"""
    return definition_merge(hub, read_pair(hub, number, base_ref, head_sha))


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
