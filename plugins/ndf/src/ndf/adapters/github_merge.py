"""マージの部品（`ndf.adapters.github` から分けた。通信をしない部品）。

- マージの方式の唯一の定義（`_MERGE_METHOD_SPECS`）と、規則・リポジトリの設定・マージキューが許す方式の選び方
- マージの要求・確かめ・マージキューの GraphQL の形と、マージの結果の値（`MergeOutcome`・`FileAt`・`Verified`）
- 要求を送らずに返すマージの結果（`preflight`・`method_refusal`・`queue_method_refusal`）と、キューの方式の判定（`queue_method_mismatch`）
- 送る直前の確かめの応答の読み方（`verified_of`・`verify`）、断りの種類（`refusal_kind`）と、基底に含まれたかの確かめ（`landed`）

GitHub への読み書きは `ndf.adapters.github.GitHub` が持ち、ここは送る形と、応答の値から方式を決める規則だけを持つ。
ruleset と従来のブランチ保護の事実は `ndf.adapters.github_rules` が持つ。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, NamedTuple, Optional, Protocol

from ndf.adapters import git, github_pulls
from ndf.adapters.github_pulls import (
    CONFIG_AT_TIP,
    PIN_FIELDS,
    Pull,
    blob_text,
    files_at_selections,
    merge_commit_of,
    same_repo,
    target_of,
    text_of,
)
from ndf.adapters.github_rules import PULL_REQUEST_RULE

# マージの方式 → 「基底に含まれたか」の確かめ方（3378-2）。ancestry は head が基底の祖先か、merged は PR がマージ済み
# （`merged_at` がある）か。squash と rebase は新しいコミットを作り、head は基底の祖先にならない。
# 並びは、設定が無いときに許された方式から選ぶ順
ANCESTRY, MERGED = "ancestry", "merged"


class _MergeMethod(NamedTuple):
    """マージの方式 1 つ。`landing` は基底に含まれたかの確かめ方、`setting` はリポジトリの設定の許可のキー
    （ruleset に許す方式の指定が無いときに読む）、`graphql` は GraphQL の mergePullRequest の方式（PullRequestMergeMethod。#3506）。"""

    landing: str
    setting: str
    graphql: str


# マージの方式の唯一の定義（並びは設定が無いときに選ぶ順）。キーは REST の `merge_method` の名前で、GraphQL の方式の名前の
# 小文字（マージキューの方式を読む `queue_merge_method` と同じ対応）。`MERGE_METHODS` は方式 → 確かめ方
_MERGE_METHOD_SPECS = {
    spec.graphql.lower(): spec
    for spec in (
        _MergeMethod(MERGED, "allow_squash_merge", "SQUASH"),
        _MergeMethod(ANCESTRY, "allow_merge_commit", "MERGE"),
        _MergeMethod(MERGED, "allow_rebase_merge", "REBASE"),
    )
}
# merge commit の方式の名前（祖先の関係を保つただ 1 つの方式。呼び出し側が方式を固定するときに参照する）
MERGE_COMMIT = next(name for name, spec in _MERGE_METHOD_SPECS.items() if spec.landing == ANCESTRY)
MERGE_METHODS = {name: spec.landing for name, spec in _MERGE_METHOD_SPECS.items()}
# GraphQL の mergePullRequest のマージの方式（REST の merge_method → GraphQL の PullRequestMergeMethod。#3506）
GRAPHQL_MERGE_METHODS = {name: spec.graphql for name, spec in _MERGE_METHOD_SPECS.items()}


# マージの要求を GitHub が断ったときの HTTP の状態（405: 規則・衝突、409: HEAD が変わった、422: 形）
MERGE_REFUSED_STATUS = (405, 409, 422)
# PR の node の ID と、迂回のマージ（`gh pr merge --admin` が呼ぶのと同じ mergePullRequest を、HEAD を添えて打つ。#3506 の決定 5）
PULL_ID_QUERY = "query($owner: String!, $name: String!, $number: Int!) { repository(owner: $owner, name: $name) { pullRequest(number: $number) { id } } }"
ADMIN_MERGE_MUTATION = (
    "mutation($id: ID!, $head: GitObjectID!, $method: PullRequestMergeMethod!) {"
    " mergePullRequest(input: {pullRequestId: $id, expectedHeadOid: $head, mergeMethod: $method})"
    " { pullRequest { merged mergeCommit { oid } } } }"
)
# マージの方式が基底で許されていない断りの停止理由の種類（方式を渡した呼び手が、ほかの断りと分けて方式を決め直す）
METHOD_REFUSED = "merge_method"
# マージの直前の確かめで、判定した対象からマージ先か HEAD が動いたときの種類（`expect` を渡した呼び手だけが受ける。#4409 の r1-6）。
# 呼び手（`ndf ci merge`）は承認の対象を持つなら `approval_stale`（承認の取り直し）に、持たなければ `refused` に写す
TARGET_MOVED = "target_moved"
# マージキューが必須の基底で直接のマージを断る状態（GitHub は 405 で返す）。このときはキューへ入れ、待ちとして返す
MERGE_QUEUE_REFUSED_STATUS = 405
# マージキューへ入れた後の停止理由の種類（実際のマージまでは CI の待ちとして扱う）
MERGE_QUEUE_PENDING = "ci_pending"
MERGE_QUEUE_STATE_QUERY = (
    "query($owner: String!, $name: String!, $number: Int!, $branch: String!) { repository(owner: $owner, name: $name) {"
    " pullRequest(number: $number) { id isMergeQueueEnabled isInMergeQueue mergeQueueEntry { enqueuedAt } baseRefName }"
    " mergeQueue(branch: $branch) { configuration { mergeMethod } } } }"
)


# 確かめの項目（PR のマージ先・HEAD・ベースリポジトリと、マージ先の HEAD と設定の blob の oid と本文。#4409 の決定 8・#5133）。
# キューの項目（外す要求に使うノード ID・キューにあるか・追加時刻）も PR の節点へ並べる。
# `queue_enabled` はキューが有効かも足すか。`body` は確かめの照会に並べる、送信の直前の差分のバージョンの本文の選択（`versions_body`）
def _verify_fields(body: str, *, queue_enabled: bool = False) -> str:
    enabled = " isMergeQueueEnabled" if queue_enabled else ""
    queue = f" id{enabled} isInMergeQueue mergeQueueEntry {{ enqueuedAt }}"
    return f"nameWithOwner pullRequest(number: $number) {{ baseRefName headRefOid{queue} }} {CONFIG_AT_TIP}{(' ' + body) if body else ''}"


def verify_query(body: str = "") -> str:
    """マージの直前の確かめの問い合わせ文。`body` は同じ照会に並べる選択（`versions_body`）。"""
    return (
        "query($owner: String!, $name: String!, $number: Int!, $ref: String!, $path: String!) { repository(owner: $owner, name: $name) { "
        + _verify_fields(body)
        + " } }"
    )


def queue_verify_query(body: str = "") -> str:
    """キューの状態の問い合わせに確かめの項目を足したもの（要求を増やさずに照らす）。"""
    return (
        "query($owner: String!, $name: String!, $number: Int!, $branch: String!, $ref: String!, $path: String!) { repository(owner: $owner, name: $name) { "
        + _verify_fields(body, queue_enabled=True)
        + " mergeQueue(branch: $branch) { configuration { mergeMethod } } } }"
    )


VERIFY_QUERY = verify_query()
MERGE_QUEUE_VERIFY_QUERY = queue_verify_query()
# 確かめの照会に並べるバージョンの本文の別名の接頭辞（`v0`・`v1`…。`GitHubError.paths` が指す別名の見分けに使う）
VERSION_ALIAS = "v"
# `partial_repo` が応答に足す、誤りが指した別名の並びのキー（`__` で始まる名前は GraphQL が予約するので、別名とぶつからない）
UNREAD_KEY = "__unread"


def version_alias(i: int) -> str:
    return f"{VERSION_ALIAS}{i}"


def version_selection(sha: str, path: str) -> str:
    """コミット `sha` の `path` の本文を読む選択（`repository` の下に別名を付けて並べる）。"""
    return files_at_selections([sha], path)[sha]


def versions_body(commits: Sequence[str], path: str) -> str:
    """コミットごとの `path` の本文を、確かめの照会に並べる選択（別名 `v0`・`v1`…。ファイルが無いコミットは `file` が null）。"""
    return " ".join(f"{version_alias(i)}: {version_selection(sha, path)}" for i, sha in enumerate(commits))


def _config_target(repo: dict) -> Optional[dict]:
    """`CONFIG_AT_TIP` の応答（別名 `config`）の `target`。`config` か `target` が辞書でなければ None。"""
    config = repo.get("config")
    target = config.get("target") if isinstance(config, dict) else None
    return target if isinstance(target, dict) else None


def _config_complete(repo: dict) -> bool:
    """部分応答 `repo` に、マージ先の HEAD と今の設定がそろっているか。設定のファイルが無い応答（`file` が null）はそろっているとし、
    項目そのものが欠けた応答（`file` のキーが無い・blob の oid か本文のキーが無い）はそろっていないとする。"""
    target = _config_target(repo)
    if target is None or not isinstance(target.get("oid"), str) or "file" not in target:
        return False
    entry = target["file"]
    if entry is None:
        return True
    blob = entry.get("object") if isinstance(entry, dict) else None
    return isinstance(blob, dict) and isinstance(blob.get("oid"), str) and "text" in blob


def partial_repo(exc: Failure, aliases: Iterable[str], required: Iterable[str] = (), optional: Iterable[str] = ()) -> Optional[dict]:
    """確かめの照会の誤り `exc` がすべて並べたバージョンの本文の別名 `aliases` だけを指し、確認に要る項目が同じ応答の `data` に
    そろっていれば、その応答の `repository`。誤りが指したバージョンの本文は null のまま残る（読めないバージョン）。
    それ以外は None（呼び手は誤りを送出し、確認できないまま送らない）。

    確認に要る項目は、ベースリポジトリ・マージ先の HEAD・今の設定（`_config_complete`）と、呼び手が `required` で渡す `repository` の
    下のキー（PR など。値が null でもキーがあれば応答に含まれたとみなす）である。`optional` の別名は、その下のファイルが無いという
    誤りだけを許す（`github_pulls.points_only_at`）。"""
    repo = github_pulls.partial_repository(exc)
    wanted = tuple(aliases)
    if repo is None or not github_pulls.points_only_at(exc, wanted, optional):
        return None
    if not isinstance(repo.get("nameWithOwner"), str) or not _config_complete(repo) or any(k not in repo for k in required):
        return None
    # 誤りが指した選択の別名を残す（節点が返っても、`file` や本文の取得に失敗したバージョンを読めたものと取り違えない）
    # `points_only_at` が真なので、path はすべて `repository` の下の別名を指す（`named_aliases` で漏れが無い）
    return {**repo, UNREAD_KEY: tuple(github_pulls.named_aliases(exc))}


def partial_or_raise(exc: Failure, aliases: Iterable[str], required: Iterable[str] = (), optional: Iterable[str] = ()) -> dict:
    """`partial_repo` の応答。使えなければ `exc` をそのまま送出する（呼び手の `except` の中で呼ぶ）。"""
    repo = partial_repo(exc, aliases, required, optional)
    if repo is None:
        raise exc
    return repo


# `GitHub.branch_file_with` の `tolerate` の値。選択の誤りをすべて許す・選択の下のファイルの不在（`NOT_FOUND`）だけを許す
ANY_ERROR, ABSENT_FILE = "any_error", "absent_file"


def first_partial(exc: Failure, aliases: Mapping[str, str], tolerate: Optional[Mapping[str, str]]) -> dict:
    """`GitHub.branch_file_with` の最初の要求の誤り `exc` と一緒に返った `repository`。使えなければ `exc` を送出する。`aliases` は別名 → 選択名。

    使うのは、誤りがどれも `tolerate`（選択名 → `ANY_ERROR` か `ABSENT_FILE`）の許すもので、設定とほかの選択のキーが同じ応答に
    そろっているときだけである（誤りが指した選択かファイルは None）。`tolerate` が None なら、どの誤りも許さない。"""
    told = {alias: tolerate.get(name) if tolerate is not None else None for alias, name in aliases.items()}
    loose, absent = ([a for a, kind in told.items() if kind == want] for want in (ANY_ERROR, ABSENT_FILE))
    return partial_or_raise(exc, loose, [a for a in told if a not in loose], absent)


def unread_of(repo: dict, count: int) -> tuple[int, ...]:
    """確かめの応答 `repo` で、並べた `count` 件のバージョンのうち読めなかった位置。誤りが指した別名（`partial_repo` が残す `UNREAD_KEY`）と、
    節点が返らなかった別名を数える。誤りの無い `file: null`（ファイルが無いバージョン）は読めたものとする。"""
    return tuple(i for i in range(count) if _errored(repo, version_alias(i)) or not isinstance(repo.get(version_alias(i)), dict))


def _errored(repo: dict, alias: str) -> bool:
    """`partial_repo` が残した、誤りが指した別名の並びに `alias` があるか。"""
    found = repo.get(UNREAD_KEY)
    return isinstance(found, tuple) and alias in found


def versions_of(repo: dict, count: int) -> tuple[Optional[str], ...]:
    """確かめの応答 `repo` から、`versions_body` で並べた `count` 件のバージョンの本文を並べた順に返す。読めない・ファイルが無いバージョンは None。"""
    return tuple(blob_text(repo.get(version_alias(i))) for i in range(count))


# キューから外す前の照会（#4795）。マージ済み・キューに無い・項目が入れ替わったを見分け、外す項目の追加時刻を確かめる
IN_MERGE_QUEUE_QUERY = (
    "query($owner: String!, $name: String!, $number: Int!) { repository(owner: $owner, name: $name) {"
    " pullRequest(number: $number) { id isInMergeQueue merged mergeCommit { oid } mergeQueueEntry { enqueuedAt } baseRefName headRefOid } } }"
)
# `jump` は版上げの PR をキューの先頭へ入れる指定（#3672 の決定 18。承認の範囲を版上げの PR の head に固定する）
ENQUEUE_MUTATION = (
    "mutation($id: ID!, $head: GitObjectID!, $jump: Boolean) {"
    " enqueuePullRequest(input: {pullRequestId: $id, expectedHeadOid: $head, jump: $jump}) { mergeQueueEntry { enqueuedAt } } }"
)
# 応答は実際に外れた項目の追加時刻を返す（確かめた後に項目が入れ替わっても、外れた側の承認が入れ直せる。#4795）
DEQUEUE_MUTATION = "mutation($id: ID!) { dequeuePullRequest(input: {id: $id}) { mergeQueueEntry { enqueuedAt } } }"
# 早送りで参照を進める（#4795）。`beforeOid` を付け、参照が確かめた HEAD から 1 字でも動いていれば GitHub が拒む。`updateRefs` は
# リポジトリのノード ID を求めるので、`REPOSITORY_ID_QUERY` で読む
REPOSITORY_ID_QUERY = "query($owner: String!, $name: String!) { repository(owner: $owner, name: $name) { id } }"
UPDATE_REFS_MUTATION = (
    "mutation($repo: ID!, $name: GitRefname!, $after: GitObjectID!, $before: GitObjectID!) {"
    " updateRefs(input: {repositoryId: $repo, refUpdates: [{name: $name, afterOid: $after, beforeOid: $before, force: false}]})"
    " { clientMutationId } }"
)
# PR 本文の「マージの前に決める」残リスクのマーカーと、決めたことを表すチェック済みの項目（#2602）
PREMERGE_MARK = "マージの前に決める"
_CHECKED_ITEM = re.compile(r"^\s*[-*+]\s+\[[xX]\]\s")


def already_merged(number: int) -> str:
    """マージの要求を送る前にマージ済みだったときの知らせの文。"""
    return f"#{number} は既にマージ済み"


class PullFacts(Protocol):
    """要求を送らずに返す結果が読む PR の欄（`ndf.adapters.github.Pull` が満たす。import の輪を作らないための形）。"""

    @property
    def number(self) -> int: ...
    @property
    def merged(self) -> bool: ...
    @property
    def head_sha(self) -> str: ...
    @property
    def base_ref(self) -> str: ...
    @property
    def body(self) -> str: ...
    @property
    def merge_sha(self) -> str: ...


class MergeOutcome(NamedTuple):
    """マージの結果。`kind` は断りの停止理由の種類（`refused`・`METHOD_REFUSED`・`base_conflict`・`not_ci`・`unknown`）か待ち（`MERGE_QUEUE_PENDING`）。

    `merge_sha` はマージで本流へ入ったコミット（GitHub がマージの応答か PR の欄で返したときだけ。ほかは空）。
    `behind` は、head が最新でないので断られたか。拒否の後に読み直した PR の head とマージ先が要求を送ったときと同じで、`kind` が
    `not_ci`、`mergeStateStatus` が `behind` のときだけ真である。`not_ci` は `blocked`・`draft` も含むので、最新化すれば通る断りは
    この値で見分ける。
    """

    merged: bool
    kind: Optional[str]
    detail: str
    head_sha: str
    merge_sha: str = ""
    behind: bool = False
    # キューへ入れた・既にあった項目の追加時刻（`mergeQueueEntry { enqueuedAt }`。キューの待ちだけが持つ。#4795）
    entry_at: Optional[str] = None
    # 送信の直前の確かめで止めたとき、キューにある項目（引数は確かめの照会で読んだ追加時刻）を残してよいかを確かめる関数（真なら外さない）。
    # キューに PR があるときだけ呼ぶ（#5133）
    keep_queue: Optional[Callable[[Optional[str]], bool]] = None
    # `entry_at` の項目が、この要求の前からキューにあったか（偽ならこの要求が入れた項目。外すときの根拠が違う）
    queued_before: bool = False
    # 空でなければ、この実行の要求がマージしたと決められないマージ済みで、値はマージ済みを見つけた経路（`ALREADY_*`。#4990）
    already: str = ""


# `MergeOutcome.already` の値（#4990）。書き込みの順番の中の照会で見つけた（送っていない）・結果の分からない要求の後に見つけた
# （送ったが結果が分からない）・GitHub が要求を断った後に見つけた（この要求はマージしていない）
ALREADY_IN_TURN, ALREADY_SETTLED, ALREADY_REJECTED = "in_turn", "settled", "rejected"


class FileAt(NamedTuple):
    """ブランチのファイルの読み取り（`GitHub.branch_file`）。`repo` は応答のリポジトリ名、無いファイルは `text`・`oid` が None。"""

    repo: str
    text: Optional[str]
    oid: Optional[str]
    # 本文を読んだマージ先のブランチの HEAD のコミット ID（`CONFIG_AT_TIP` の `target { oid }`。本文と同じコミット）。読まなければ None。
    # 設定のバージョンの履歴が判定に使ったコミットまでつながるかを確かめるのに使う（#5133）
    tip: Optional[str] = None


class Verified(NamedTuple):
    """マージとmerge queue への追加の直前の確かめの応答（PR のマージ先・HEAD・ベースリポジトリと、マージ先の設定）。"""

    base: str
    head: str
    repo: str
    config: FileAt
    # 確かめの照会に並べて読んだバージョンの本文（`MergeExpect.before_verify` が返した順。読めないバージョンは None）
    versions: tuple[Optional[str], ...] = ()
    # `versions` のうち誤りで読めなかった位置（節点が null。ファイルが無いバージョンは節点があり `file` が null なので含めない）
    unread: tuple[int, ...] = ()


# キューから外した結果（`GitHub.dequeue`・`outputs.dequeue`。#4795）。`superseded` は外す側の判定が外さないと決めた結果
REMOVED, NOT_QUEUED, DEQUEUE_FAILED, DEQUEUE_MERGED, SUPERSEDED, ENTRY_CHANGED = (
    "removed", "not_queued", "failed", "merged", "superseded", "entry_changed",
)  # fmt: skip
# 失効の後始末（`ci_queue_expiry.release_hold`）だけが返す値。キューの項目に NDF の結び付けの記録が無く、投入元を確かめられないので外さなかった
ORIGIN_UNKNOWN = "origin_unknown"


# 外せなかった失敗の種類（`outputs.dequeue_cause`。#4795）。`transient` は通信の失敗・5xx・上限・一時的な GraphQL の誤り、
# `permission` は 401・403 か権限の不足の GraphQL の誤り
TRANSIENT, PERMISSION, OTHER_CAUSE = "transient", "permission", "other"


class Dequeued(NamedTuple):
    """キューから外した結果。`merge_sha` はマージ済みのときのマージのコミット、`entry_at` は `removed` なら実際に外れた項目の
    追加時刻（応答に無ければ None）、`entry_changed` なら照会で読んだ今の項目の追加時刻。`cause` は `failed` のときの失敗の種類、
    `retry_after` は失敗が上限のときの解除までの秒。"""

    result: str
    merge_sha: Optional[str] = None
    entry_at: Optional[str] = None
    cause: Optional[str] = None
    retry_after: Optional[float] = None


def queued_in(node: Any) -> bool:
    """PR の節点が、今マージキューに入っていると読めるか（`isInMergeQueue` が真。読めなければ偽）。"""
    return isinstance(node, dict) and node.get("isInMergeQueue") is True


def entry_of(node: Any) -> Optional[str]:
    """PR の節点か応答の `mergeQueueEntry { enqueuedAt }`（無ければ None）。"""
    entry = node.get("mergeQueueEntry") if isinstance(node, dict) else None
    at = entry.get("enqueuedAt") if isinstance(entry, dict) else None
    return at if isinstance(at, str) and at else None


# PR の HEAD を読む項目（`PIN_FIELDS`）と、キューに入っているかを同じ応答で読む照会（`github_queue.queued_pull`。照会の間にキューが
# マージした PR を、開いたままキューに無いと読み違えない。#5119）
QUEUED_PULL_QUERY = (
    "query($owner: String!, $name: String!, $number: Int!) { repository(owner: $owner, name: $name) {"
    f" pullRequest(number: $number) {{ {PIN_FIELDS} isInMergeQueue }} }} }}"
)


def queued_of(node: Any) -> Optional[bool]:
    """PR の節点の、キューに入っているか（読めなければ None）。"""
    got = node.get("isInMergeQueue") if isinstance(node, dict) else None
    return got if isinstance(got, bool) else None


def queued_node(node: Any) -> bool:
    """確かめの応答の PR の節点が、キューにある PR を指すか（`isInMergeQueue` が真で、外す要求に使うノード ID がある）。"""
    return isinstance(node, dict) and node.get("isInMergeQueue") is True and bool(node.get("id"))


def dequeue_decision(node: Any, entry_at: Optional[str]) -> Optional[Dequeued]:
    """外す前の照会の PR の節点から、外す変更を送らずに返す結果。送るなら None。`merged` か `isInMergeQueue` を読めなければ失敗
    （キューに残ってマージされうる PR を、キューに無いと扱わない）。`entry_at` を渡したら、今の項目の追加時刻が違えば外さない。"""
    if not isinstance(node, dict) or not isinstance(node.get("merged"), bool) or not isinstance(node.get("isInMergeQueue"), bool):
        return Dequeued(DEQUEUE_FAILED, cause=OTHER_CAUSE)
    if node["merged"]:
        return Dequeued(DEQUEUE_MERGED, merge_commit_of(node))
    if not node["isInMergeQueue"]:
        return Dequeued(NOT_QUEUED)
    now = entry_of(node)
    if entry_at is not None and now != entry_at:
        return Dequeued(ENTRY_CHANGED, None, now)
    return None


def premerge_risks(body: str) -> list[str]:
    """PR 本文の「マージの前に決める」残リスクの行のうち、決めたマーカー（チェック済みの項目 `- [x]`）の無いもの（#2602）。"""
    return [line.strip() for line in body.splitlines() if PREMERGE_MARK in line and not _CHECKED_ITEM.match(line)]


def pick_merge_method(declared: Optional[str], allowed: Sequence[str]) -> Optional[str]:
    """マージの方式を決める（3378-2）。設定の値があればそれ（許されていなければ None）、無ければ許された方式の先頭。"""
    if declared is not None:
        return declared if declared in allowed else None
    return allowed[0] if allowed else None


def ruleset_merge_methods(rules: Iterable[dict]) -> Optional[list[str]]:
    """ブランチに当たる規則（`GET /repos/{repo}/rules/branches/{branch}`）が許すマージの方式（`MERGE_METHODS` の並び）。

    PR の規則が許す方式を指定していなければ None（リポジトリの設定を読む）。規則が 2 つ以上なら、どれもが許す方式だけ。
    """
    found: Optional[set[str]] = None
    for rule in rules:
        if rule["type"] != PULL_REQUEST_RULE or "allowed_merge_methods" not in rule["parameters"]:
            continue
        methods = set(rule["parameters"]["allowed_merge_methods"])
        found = methods if found is None else found & methods
    return None if found is None else [m for m in MERGE_METHODS if m in found]


def settings_merge_methods(raw: Any, named: Optional[Sequence[str]]) -> list[str]:
    """リポジトリの設定（`GET /repos/{repo}` の生の応答）と ruleset が許す方式 `named` の両方が許すマージの方式。

    設定の項目が無い方式は候補に残し、項目があれば値が True の方式だけを許す。`named` が None なら設定だけで決める。
    """
    settings = raw if isinstance(raw, dict) else {}
    allowed = [m for m, spec in _MERGE_METHOD_SPECS.items() if spec.setting not in settings or settings[spec.setting] is True]
    return allowed if named is None else [m for m in allowed if m in named]


def queue_merge_method(queue: Any) -> Optional[str]:
    """`mergeQueue { configuration { mergeMethod } }` のマージの方式（`MERGE_METHODS` の名前。読めなければ None）。"""
    config = queue.get("configuration") if isinstance(queue, dict) else None
    got = config.get("mergeMethod") if isinstance(config, dict) else None
    return got.lower() if isinstance(got, str) else None


def preflight(pull: PullFacts, number: int, expect_head: Optional[str], expect_base: Optional[str] = None) -> Optional[MergeOutcome]:
    """マージの要求を送らずに返す結果（マージ済み・HEAD かマージ先の食い違い・決めていない残リスク）。送ってよければ None。
    マージ先 `expect_base` を決めた呼び手（`merge_onto`）には、マージ済みの PR も、マージ先と HEAD が決めたものと同じときだけ
    マージ済みと返す（別のブランチか別の HEAD のマージを、決めたマージの完了としない）。"""
    if pull.merged:
        moved = expect_head is not None and not git.sha_matches(expect_head, pull.head_sha)
        if expect_base is not None and (pull.base_ref != expect_base or moved):
            detail = f"#{number} は {pull.base_ref} へ HEAD {pull.head_sha[:12]} でマージ済みで、決めたマージ先 {expect_base}・HEAD {expect_head} のマージでない"
            return MergeOutcome(False, "refused", detail, pull.head_sha)
        return MergeOutcome(True, None, already_merged(number), pull.head_sha, pull.merge_sha)
    if expect_head and not git.sha_matches(expect_head, pull.head_sha):
        return MergeOutcome(False, "refused", f"#{number} の HEAD が {expect_head} でない（今は {pull.head_sha}）", pull.head_sha)
    if expect_base is not None and pull.base_ref != expect_base:
        return MergeOutcome(False, "refused", f"#{number} のマージ先が {expect_base} でない（今は {pull.base_ref}）", pull.head_sha)
    risks = premerge_risks(pull.body)
    if risks:
        return MergeOutcome(False, "refused", f"#{number} の本文にマージの前に決める残リスクがある: {' / '.join(risks)}", pull.head_sha)
    return None


def method_refusal(pull: PullFacts, number: int, method: Optional[str], allowed: Sequence[str]) -> MergeOutcome:
    """マージの方式が基底のブランチで許されていないときの、要求を送らずに返す断り（3378-2）。"""
    want = method if method is not None else "（設定なし）"
    detail = f"#{number} のマージの方式 {want} は {pull.base_ref} で許されていない（許す方式: {', '.join(allowed)}）"
    return MergeOutcome(False, METHOD_REFUSED, detail, pull.head_sha)


def queue_method_mismatch(pull: PullFacts, method: str, queue_method: Optional[str]) -> Optional[str]:
    """キューのマージの方式 `queue_method`（大文字・小文字を問わない）が求めた方式 `method` と違う（読めないときも）ときの停止理由。
    同じなら None。送る直前の確かめ（`queue_method_refusal`）と、キューにある PR の再開の確かめ（`ci_plan`）が同じ判定と文を使う。"""
    queued = queue_method.lower() if queue_method else None
    if queued == method:
        return None
    return (
        f"#{pull.number} の基底 {pull.base_ref} のマージキューは {queued or '（読めない）'} でマージし、"
        f"求めた {method} と違う。キューへ入れず、キューにある項目にも手を加えずに止める（キューのマージの方式を {method} にする）"
    )


def queue_method_refusal(pull: PullFacts, method: str, queue_method: Optional[str]) -> Optional[MergeOutcome]:
    """キューのマージの方式が求めた方式と違う（読めないときも）ときの、キューへ入れずに返す断り（`queue_method_mismatch`）。"""
    detail = queue_method_mismatch(pull, method, queue_method)
    return MergeOutcome(False, "refused", detail, pull.head_sha) if detail is not None else None


# マージの拒否を、拒否の後に読み直した `mergeStateStatus` で種類へ分ける（SF4）。標準エラーの文は読まない
_REFUSAL_KINDS = {"dirty": "base_conflict", "blocked": "not_ci", "behind": "not_ci", "draft": "not_ci"}


class MergeExpect(NamedTuple):
    """`ndf ci merge` が判定に使った値（#4409 の決定 8）。`pull` は判定の前に読んだ PR で、先の確認と方式の選択に使う。

    `rejudge` は確かめの応答の設定（`FileAt`）と、並べて読んだバージョンの本文で判定をやり直し、送ってよければ None、止めるなら結果を返す。
    """

    pull: "Pull"
    base: str
    head: str
    config_path: str
    config_oid: Optional[str]
    rejudge: Callable[..., Optional["MergeOutcome"]]
    # 真なら設定の oid が同じでも `rejudge` を呼ぶ（`--approval` を受けた `ndf ci merge` が送る直前に回答を照らし直す。#4795）
    always: bool = False
    # キューへの追加の要求の直前（確かめの後）に呼ぶ。止めるなら結果を返す（追加の記録を書き、追加を 1 回に確定する。#4795）
    before_enqueue: Optional[Callable[[], Optional["MergeOutcome"]]] = None
    # 真なら REST のマージを送らず、キューへの追加だけを送る（提示に結び付いたマージ。#4795）
    queue_only: bool = False
    # 確かめの照会の前に呼び、返ったコミットの設定の本文を同じ照会に並べて読む（承認を省く送信の直前の履歴の差分。#5133）
    before_verify: Callable[[], tuple[str, ...]] = lambda: ()
    # 送る直前の確かめで止まり、PR がキューにあるときに、停止を決めた照会で読んだ項目の追加時刻（読めなければ None）を渡して呼ぶ
    # （その項目だけを承認と追加時刻で確かめて外す。NDF だけで照らす経路。#5099）。無ければ PR の ID で外す（キューの検査の経路）
    release: Optional[Callable[[Optional[str]], Any]] = None
    # 承認に結び付いた通常のマージの、保護の判定に使う値（`github_guard.Guard`。#4990）。あれば保護つきの照会で確かめてから送り、
    # キューへ切り替えない
    guard: Optional[Any] = None
    # `guard` がある送り方で、送る直前の照会の前に 1 回呼ぶ（送信の記録を書く。止める結果を返せば照会も要求も送らない）
    record_send: Optional[Callable[[], Optional["MergeOutcome"]]] = None


def landed(pull: Pull, method: str, base_ref: str, repo: git.Git) -> bool:
    """PR の head が基底 `base_ref`（`origin/develop` など）に含まれたかを、マージの方式ごとに確かめる（3378-2）。

    merge は head が基底の祖先か（git）、squash と rebase は PR がマージ済みか（`merged_at`）で読む。
    """
    if method not in MERGE_METHODS:
        raise ValueError(f"知らないマージの方式: {method}（{', '.join(MERGE_METHODS)}）")
    if MERGE_METHODS[method] == ANCESTRY:
        return repo.is_ancestor(pull.head_sha, base_ref)
    return pull.merged


def refusal_kind(after: Pull, sent_sha: str) -> str:
    """マージを断られた後に読み直した PR から、停止理由の種類を決める（SF4）。"""
    if after.head_sha != sent_sha:
        return "refused"
    return _REFUSAL_KINDS.get(after.merge_state, "unknown")  # noqa: NDF502 ネットワーク: 表に無い mergeStateStatus（clean・unstable・unknown）は種類を決められない


def refused_outcome(pull: Pull, after: Pull, detail: str) -> MergeOutcome:
    """`pull` で送ったマージを断られた後に読み直した `after` から、断りの結果（種類と `behind`）を組む。"""
    kind = refusal_kind(after, pull.head_sha)
    behind = kind == "not_ci" and after.base_ref == pull.base_ref and after.merge_state == "behind"
    return MergeOutcome(False, kind, detail, after.head_sha, behind=behind)


class Failure(Protocol):
    """断りかを読む失敗の欄（`ndf.adapters.github.GitHubError` が満たす。import の輪を作らないための形）。"""

    status: int
    unreached: bool
    quota: Optional[str]


class NotSent(Exception):
    """送る直前の照らし合わせ（`github_queue.send_guard`）で、読み直した PR がマージ済みか、HEAD かマージ先が決めたものから
    変わっていた。`outcome` は送らずに返す結果（`preflight`）。"""

    def __init__(self, outcome: "MergeOutcome") -> None:
        super().__init__(outcome.detail)
        self.outcome = outcome


@dataclass(frozen=True)
class MergeRoute:
    """マージの要求の打ち方。`send` が要求を打ってマージコミット（応答に無ければ空）を返し、`refused` が真とみなした誤りは断られたとして扱う。`how` は成功の文に
    添える迂回のマーカー。`require_method` が真なら、キューの方式が選んだ方式と違うときキューへ入れずに断る。"""

    send: Callable[[int, "Pull", str], str]
    refused: Callable[[Failure], bool]
    how: str
    require_method: bool = False
    jump: bool = False
    # 真なら `send` を打たず、キューへの追加だけを送る（`GitHub.merge` の `queue_only`。#4795）
    queue_only: bool = False
    # 決めたマージ先（`merge_onto`。マージ先が違えば送らない）と、呼び手が読んだ PR（あれば最初の読み直しをやめる）
    base: Optional[str] = None
    held: Optional["Pull"] = None
    # 書き込みを送り直す前に、今の設定と承認を照らす（`Onto.recheck`）
    recheck: Optional[Callable[[Any], Optional["MergeOutcome"]]] = None
    # 真なら断り（405）を受けてもキューへ入れない（承認に結び付いた通常のマージ。#4990）
    no_queue: bool = False


class Onto(NamedTuple):
    """`GitHub.merge_onto` の送り方。マージ先 `base` へ、HEAD `expect_head` のまま方式 `method` で入れる。`jump` はキューの
    先頭へ、`queue_only` はキューへの追加だけを送る。`pull` は呼び手が読んだ PR（あれば最初の読み直しをやめる。送る直前の照らし
    合わせが、書き込みの順番を取った後に読み直す）。`recheck` は、書き込みを送り直すときに、書き込みの順番を取る前に、渡した
    送り直さない接続で今の設定と承認を照らし、送らずに返す結果を返す（`github_queue.send_guarded`。その後のマージ先と HEAD の
    変化は、順番を取った後の照らし合わせが PR を読み直して照らす）。"""

    base: str
    expect_head: str
    method: str
    jump: bool = False
    queue_only: bool = False
    pull: Optional["Pull"] = None
    recheck: Optional[Callable[[Any], Optional["MergeOutcome"]]] = None


def refused_by_graphql(exc: Failure) -> bool:
    """GraphQL の誤りが GitHub の断り（届いて断られた。上限でない）か。届かなかった・上限なら偽（呼び手が投げ直す）。"""
    return exc.status == 0 and not exc.unreached and exc.quota is None


def file_at(repo: dict) -> FileAt:
    """`CONFIG_AT_TIP` の応答（別名 `config`）を `FileAt` にする。HEAD と本文は同じ `target` の下から読む。

    ブランチが無ければ HEAD も本文も None。ファイルが無い・Blob でないなら本文と oid が None。"""
    target = _config_target(repo)
    if target is None:
        return _blob_at(text_of(repo.get("nameWithOwner")), None, None)
    oid = target.get("oid")
    entry = target.get("file")
    blob = entry.get("object") if isinstance(entry, dict) else None
    return _blob_at(text_of(repo.get("nameWithOwner")), blob, oid if isinstance(oid, str) and oid else None)


def config_variables(base: str, path: str) -> dict[str, str]:
    """マージ先 `base` の HEAD（`$ref`。`refs/heads/` 付きでタグと取り違えない）と、その設定 `path`（`$path`）を読む問い合わせの変数。"""
    return {"ref": f"refs/heads/{base}", "path": path}


def _blob_at(name: str, node: object, tip: Optional[str]) -> FileAt:
    blob = node if isinstance(node, dict) and isinstance(node.get("oid"), str) else None
    text = blob.get("text") if blob is not None and isinstance(blob.get("text"), str) else None
    return FileAt(name, text, blob["oid"] if blob is not None else None, tip)


def file_in(name: str, node: object) -> FileAt:
    """リポジトリ `name` の `object(expression) { ... on Blob { oid text } }` の応答 `node` を `FileAt` にする（HEAD は None）。"""
    return _blob_at(name, node, None)


def verified_of(repo: dict, versions: int = 0) -> Verified:
    node = repo.get("pullRequest") if isinstance(repo.get("pullRequest"), dict) else {}
    config = file_at(repo)
    return Verified(*target_of(node), config.repo, config, versions_of(repo, versions), unread_of(repo, versions))


def verify(number: int, fresh: Verified, expect: MergeExpect, repo: str) -> Optional[MergeOutcome]:
    """確かめの応答 `fresh` と判定に使った値を比べる。マージ先・HEAD が違えば `TARGET_MOVED`、
    ベースリポジトリが違えば `refused`。設定の oid だけが違えば（`expect.always` なら同じでも）、同じ応答の本文で判定をやり直す
    （設定を読み直す要求を足さない）。送ってよければ None。"""
    moved = TARGET_MOVED
    if fresh.base != expect.base:
        return MergeOutcome(
            False, moved, f"#{number} のマージ先が判定した {expect.base} から {fresh.base} へ変わった（判定からやり直す）", fresh.head
        )
    if not git.sha_matches(expect.head, fresh.head):
        return MergeOutcome(False, moved, f"#{number} の HEAD が判定した {expect.head[:12]} から {fresh.head[:12]} へ動いた", fresh.head)
    if not same_repo(fresh.repo, repo):
        return MergeOutcome(False, "refused", f"#{number} のベースリポジトリ {fresh.repo} が {repo} と違う", fresh.head)
    if fresh.config.oid != expect.config_oid or expect.always:
        # 読めなかったバージョンがあるときだけ位置を渡す（判定し直しが、キューへ切り替えた 2 回目の照会にそのバージョンを並べ直す）
        if fresh.unread:
            return expect.rejudge(fresh.config, fresh.versions, unread=fresh.unread)
        return expect.rejudge(fresh.config, fresh.versions)
    return None
