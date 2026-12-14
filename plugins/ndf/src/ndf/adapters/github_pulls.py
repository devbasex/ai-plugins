"""GitHub の PR と本文の読み取りの型、マージ済みの PR の読み取り、GraphQL の問い合わせ文とその応答の読み取り（型は `ndf.adapters.github` が同じ名前で読み直す）。

gh が PR を作るリポジトリ（`default_repo`）もここで読む。
"""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple, Optional, Protocol

from ndf.adapters import cli_floor
from ndf.adapters.github_limits import GitHubError
from ndf.contracts import limits
from ndf.contracts.closing import CLOSING  # closing keywords の形（判断のモジュールも読むので contracts の層に置く。#4882）


# github.com の URL の先頭（PR の URL を組む・本文の URL からリポジトリを読む）
GITHUB_URL = "https://github.com/"


def pull_url(repo: str, number: int) -> str:
    """リポジトリ（`<所有者>/<リポジトリ>`）の PR の URL。"""
    return f"{GITHUB_URL}{repo}/pull/{number}"


def issue_link(repo: str, number: int) -> str:
    """リポジトリ（`<所有者>/<リポジトリ>`）の Issue の URL。"""
    return f"{GITHUB_URL}{repo}/issues/{number}"


def pr_url(repo: Optional[str], number: Optional[int]) -> Optional[str]:
    """PR の URL（`repo` は `<所有者>/<リポジトリ>`）。どちらかが無ければ None。"""
    return pull_url(repo, number) if repo and number else None


def same_repo(a: str, b: str) -> bool:
    """2 つのリポジトリ名（`<所有者>/<リポジトリ>`）が同じか。GitHub の名前は大文字小文字を区別しない。"""
    return a.lower() == b.lower()


def closing_keyword_issues(body: str, repo: str) -> list[int]:
    """本文の closing keywords が指す、リポジトリ `repo`（`<所有者>/<リポジトリ>`）の課題の番号（出た順・重複なし）。"""
    out: list[int] = []
    for m in CLOSING.finditer(body):
        ref = m.group(1)
        where, _sep, number = ref.rpartition("/issues/") if "/issues/" in ref else ref.rpartition("#")
        owner_repo = where.removeprefix(GITHUB_URL).removeprefix("http://github.com/")
        if owner_repo and not same_repo(owner_repo, repo):
            continue
        if int(number) not in out:
            out.append(int(number))
    return out


# 一覧の 1 ページの件数（REST と GraphQL の上限。ページ数の上限は contracts/limits/ の github.check-runs・github.list-pages）
PER_PAGE = 100

CREATED_AT = "createdAt"  # GraphQL の節点の作成時刻の項目（PR・コメント・イベント）
DATABASE_ID = "databaseId"  # GraphQL の節点の数値の ID の項目（アカウント・App・check suite・CheckRun）

PULL_FIELDS = (  # PR を読むときの GraphQL の選択（`Pull.from_graphql` が読む項目）
    "number state merged headRefOid headRefName baseRefName body mergeStateStatus author { login } authorAssociation mergeCommit { oid }"
    " title isInMergeQueue isCrossRepository mergeable createdAt closedAt"
)


# GraphQL の `mergeable`（MergeableState）→ REST の `mergeable` と同じ値。表に無い値（`UNKNOWN`）は None（計算中）
_GRAPHQL_MERGEABLE = {"MERGEABLE": True, "CONFLICTING": False}


def _mergeable_of(value: Any) -> Optional[bool]:
    """REST の `mergeable`。真偽値でなければ（null・無い）None。"""
    return value if isinstance(value, bool) else None


def text_of(value: Any) -> str:
    """文字列ならそのまま、ほかの値（None など）は空文字。"""
    return value if isinstance(value, str) else ""


def filled_text(value: Any) -> Optional[str]:
    """空でない文字列ならそのまま、ほかの値は None。"""
    return value if isinstance(value, str) and value else None


def merged_at_of(node: Mapping[str, Any]) -> Optional[str]:
    """GraphQL の PR の節点のマージの時刻（無ければ None）。"""
    return filled_text(node.get("mergedAt"))


_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$")


def _time_of(value: Any) -> datetime | None:
    """ISO 8601 の時刻の文字列（REST の `2026-01-01T00:00:00Z` の形）を読む。形が違えば None（時刻が分からない）。"""
    return datetime.fromisoformat(value) if isinstance(value, str) and _TIMESTAMP.match(value) else None


def _login(user: Any) -> str:
    """書き手の login。消えたアカウント（REST の `user`・GraphQL の `author` が null）は空文字。"""
    return text_of(user["login"]) if isinstance(user, dict) else ""


def _oid_of(commit: Any) -> str:
    """GraphQL の `mergeCommit` の oid。マージされていない（null）・形が違えば空文字。"""
    return text_of(commit.get("oid")) if isinstance(commit, dict) else ""


def merge_commit_of(node: dict) -> Optional[str]:
    """PR の GraphQL の応答 `node` のマージコミットの oid（応答にマージコミットが無ければ None）。"""
    commit = node.get("mergeCommit")
    return _oid_of(commit) if isinstance(commit, dict) else None


def account_id_of(raw: Any) -> int:
    """GitHub が発行するアカウント ID（REST の `user.id`・GraphQL の `databaseId`）。無い・読めなければ 0。"""
    if not isinstance(raw, dict):
        return 0
    got = raw["id"] if "id" in raw else raw[DATABASE_ID] if DATABASE_ID in raw else None
    return got if isinstance(got, int) and not isinstance(got, bool) and got > 0 else 0


def target_of(node: dict) -> tuple[str, str]:
    """GraphQL の PR の節点のマージ先のブランチと head の SHA（無ければ空文字）。"""
    return text_of(node.get("baseRefName")), text_of(node.get("headRefOid"))


def previous_name(row: Any) -> Optional[str]:
    """PR の変更ファイル 1 件の、改名・複製の元のパス（`previous_filename`）。無ければ None。"""
    got = row.get("previous_filename") if isinstance(row, dict) else None
    return got if isinstance(got, str) else None


def graphql_string(value: str) -> str:
    """GraphQL の文字列の値（JSON の文字列と同じ書き方）。"""
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


_FULL_SHA = re.compile(r"[0-9a-f]{40}")


def commit_pull_selections(shas: Iterable[str]) -> dict[str, str]:
    """コミットごとに紐づく PR の番号を読む `repository` の下の選択（`GitHub.commits_pulls`。#4580）。
    40 桁の 16 進でない SHA は `ValueError`（クエリへ埋め込むため）。"""
    wanted = list(dict.fromkeys(shas))
    bad = [s for s in wanted if not _FULL_SHA.fullmatch(s)]
    if bad:
        raise ValueError(f"40 桁の 16 進の SHA でない: {', '.join(bad)}")
    fields = f"... on Commit {{ associatedPullRequests(first: {PER_PAGE}) {{ nodes {{ number }} }} }}"
    return {s: f"object(oid: {graphql_string(s)}) {{ {fields} }}" for s in wanted}


def pull_numbers(node: Any) -> Optional[list[int]]:
    """`commit_pull_selections` の 1 つのコミットの節点から PR の番号。コミットが無い（null・Commit でない）なら None。"""
    linked = node.get("associatedPullRequests") if isinstance(node, dict) else None
    nodes = linked.get("nodes") if isinstance(linked, dict) else None
    if not isinstance(nodes, list):
        return None
    return [int(n["number"]) for n in nodes if isinstance(n, dict) and "number" in n]


def _from_fork(head: dict, base: dict) -> bool:
    """REST の PR の head のブランチがほかのリポジトリ（フォーク）にあるか。head の `repo` のキーが無ければ偽。

    head のリポジトリが null（消されたフォーク）なら真。
    """
    if "repo" not in head:
        return False
    if not isinstance(head["repo"], dict):
        return True
    ours = base.get("repo")
    return isinstance(ours, dict) and text_of(head["repo"].get("full_name")).lower() != text_of(ours.get("full_name")).lower()


def head_repo_name(head: Mapping[str, Any]) -> str:
    """REST の PR の head のリポジトリの `<所有者>/<名前>`。head のリポジトリが null（消されたフォーク）なら空の文字列。"""
    return str(head["repo"]["full_name"]) if head["repo"] else ""


def head_in_repo(head: Mapping[str, Any], repo: str) -> bool:
    """REST の PR の head のブランチがリポジトリ `repo` にあるか。head のリポジトリが null（消されたフォーク）なら偽。"""
    return head["repo"] is not None and same_repo(str(head["repo"]["full_name"]), repo)


class Authored(NamedTuple):
    """書き手の付いた本文（Issue・PR・コメント）。`association` は GitHub の author_association（大文字）。

    信用の区分は対象リポジトリでの権限で決まるため、`GitHub.trusts` が判定する（#3364）。
    """

    author: str
    association: str
    body: str
    # コメントの URL（REST の `html_url`。迂回の記録が照らした証跡を指す。#3506）。無ければ空
    url: str = ""
    # 作成の後に編集されたか（REST の `updated_at` が `created_at` と違う）。編集された証跡は承認に数えない（#3506）
    edited: bool = False
    # 書き手のアカウント ID（REST の `user.id`）。同じ名前の別のアカウントを分けるのに使う（#4409）。無ければ 0
    author_id: int = 0
    # 作成の時刻（REST の `created_at`。直近の開き直しより後に書かれたリリース記録かを見る。#4520）。無ければ None
    created: datetime | None = None
    # コメントの ID（REST の `id`。自分が書いたコメントを消すのに使う。#4580）。無ければ 0
    comment_id: int = 0
    # 作成の時刻（REST の `created_at`。追加の記録と項目の追加時刻を比べ（#4795）、最後のリリース記録より後の振り返りかを比べる（#4735））。無ければ空
    created_at: str = ""
    # GraphQL の節点 ID（REST の `node_id`）。`github_rules.comment_edits_of` で作成と同じ秒の編集を確かめるのに使う（#4990）。無ければ空
    node_id: str = ""

    @classmethod
    def from_rest(cls, raw: dict) -> Authored:
        url = text_of(raw["html_url"]) if isinstance(raw.get("html_url"), str) else ""
        created, updated = raw.get("created_at"), raw.get("updated_at")
        edited = isinstance(created, str) and isinstance(updated, str) and updated != created
        written = _time_of(created)
        user = raw["user"]
        association = text_of(raw["author_association"]).upper()
        comment_id = raw.get("id")
        comment_id = comment_id if isinstance(comment_id, int) and not isinstance(comment_id, bool) else 0
        return cls(
            _login(user),
            association,
            text_of(raw["body"]),
            url,
            edited,
            account_id_of(user),
            created=written,
            comment_id=comment_id,
            created_at=created if isinstance(created, str) else "",
            node_id=raw["node_id"] if isinstance(raw.get("node_id"), str) else "",
        )


class Pull(NamedTuple):
    """PR の状態。`state` は `open`・`closed`、`merge_state` は GitHub の mergeStateStatus の小文字。"""

    number: int
    state: str
    merged: bool
    head_sha: str
    head_ref: str
    base_ref: str
    body: str
    merge_state: str
    author: str
    association: str
    merge_sha: str = ""  # マージで本流へ入ったコミット（squash・rebase のマージでは head と別）。マージされていなければ空
    queued: bool = False  # マージキューに入っているか（GraphQL で読んだときだけ分かる。REST では偽。#4409 の決定 8）
    title: str = ""  # PR の題（承認の質問の文を作る。#4446）
    cross_repository: bool = False  # head のブランチがフォークにあるか
    mergeable: Optional[bool] = None  # 衝突の有無。真は衝突なし、偽は衝突あり、None は GitHub が計算中
    created_at: str = ""  # PR を開いた時刻（REST の `created_at`・GraphQL の `createdAt`）。設定のバージョンの起点（#5133）。無ければ空
    closed_at: str = ""  # PR を閉じた時刻（GraphQL の `closedAt`）。閉じた PR のブランチを片付ける時点（#5766。GraphQL で読んだときだけ分かる）。開いていれば空

    @property
    def authored(self) -> Authored:
        """PR の本文と書き手（信用の区分は `GitHub.trusts`）。"""
        return Authored(self.author, self.association, self.body)

    @classmethod
    def from_rest(cls, raw: dict) -> Pull:
        head, base = raw["head"], raw["base"]
        return cls(
            number=int(raw["number"]), state=text_of(raw["state"]).lower(), merged=bool(raw["merged"]), head_sha=text_of(head["sha"]),
            head_ref=text_of(head["ref"]), base_ref=text_of(base["ref"]), body=text_of(raw["body"]), title=text_of(raw.get("title")),
            merge_state=text_of(raw["mergeable_state"]).lower(), author=_login(raw["user"]),
            association=text_of(raw["author_association"]).upper(), merge_sha=text_of(raw.get("merge_commit_sha")) if raw["merged"] else "",
            cross_repository=_from_fork(head, base), mergeable=_mergeable_of(raw.get("mergeable")),
            created_at=text_of(raw.get("created_at")),
        )  # fmt: skip

    @classmethod
    def from_graphql(cls, raw: dict) -> Pull:
        return cls(
            number=int(raw["number"]), state="open" if text_of(raw["state"]).lower() == "open" else "closed", merged=bool(raw["merged"]),
            head_sha=text_of(raw["headRefOid"]), head_ref=text_of(raw["headRefName"]), base_ref=text_of(raw["baseRefName"]),
            body=text_of(raw["body"]), title=text_of(raw.get("title")), merge_state=text_of(raw["mergeStateStatus"]).lower(),
            author=_login(raw["author"]), association=text_of(raw["authorAssociation"]).upper(), queued=raw.get("isInMergeQueue") is True,
            merge_sha=_oid_of(raw.get("mergeCommit")),
            cross_repository=bool(raw.get("isCrossRepository")), mergeable=_GRAPHQL_MERGEABLE.get(text_of(raw.get("mergeable"))),
            created_at=text_of(raw.get(CREATED_AT)), closed_at=text_of(raw.get("closedAt")),
        )  # fmt: skip


# まとめたリリースの組み立てが PR を固定するときに読む項目（状態・HEAD・マージ先・マージコミット・フォークか。`pin_pull_of` が読む。#5119）
PIN_FIELDS = "number state merged headRefOid headRefName baseRefName isCrossRepository mergeCommit { oid }"


def pin_pull_of(raw: dict) -> Pull:
    """`PIN_FIELDS` の応答の PR。読まない項目（本文・書き手・マージの状態）は空にする。"""
    return Pull(
        number=int(raw["number"]), state="open" if text_of(raw.get("state")).lower() == "open" else "closed",
        merged=raw.get("merged") is True, head_sha=text_of(raw.get("headRefOid")), head_ref=text_of(raw.get("headRefName")),
        base_ref=text_of(raw.get("baseRefName")), body="", merge_state="", author="", association="",
        merge_sha=_oid_of(raw.get("mergeCommit")), cross_repository=raw.get("isCrossRepository") is True,
    )  # fmt: skip


class _Reader(Protocol):
    """`merged_pulls` が使う読み取り（`ndf.adapters.github.GitHub` が満たす。import の輪を作らないための形）。"""

    def aliased(self, selections: dict[str, str]) -> dict[str, Any]: ...
    def repository(self, query: str, variables: dict[str, Any]) -> dict[str, Any]: ...
    def too_many_pages(self, what: str, pages: int, name: str) -> Exception: ...


class MergedPull(NamedTuple):
    """マージ済みの PR の番号と、マージで本流へ入ったコミット（GitHub が返さなければ空）。"""

    number: int
    merge_sha: str


# マージ済みの PR の 1 ページの中身（番号・フォークから出たか・マージで本流へ入ったコミット）
_MERGED_FIELDS = "pageInfo { hasNextPage endCursor } nodes { number isCrossRepository mergeCommit { oid } }"
# head とマージ先で絞ったマージ済みの PR の続きのページ（新しい順）
_MERGED_PAGE = (
    "query($owner: String!, $name: String!, $head: String!, $base: String!, $after: String) {"
    f" repository(owner: $owner, name: $name) {{ pullRequests(headRefName: $head, baseRefName: $base, states: [MERGED],"
    f" first: {PER_PAGE}, after: $after, orderBy: {{field: CREATED_AT, direction: DESC}}) {{ {_MERGED_FIELDS} }} }} }}"
)


def _merged_selection(head: str, base: str) -> str:
    """`repository` の下の、最初のページの選択（`GitHub.aliased` へ渡す）。"""
    return (
        f"pullRequests(headRefName: {graphql_string(head)}, baseRefName: {graphql_string(base)}, states: [MERGED],"
        f" first: {PER_PAGE}, orderBy: {{field: CREATED_AT, direction: DESC}}) {{ {_MERGED_FIELDS} }}"
    )


def _merged_of(node: dict) -> MergedPull:
    return MergedPull(int(node["number"]), _oid_of(node.get("mergeCommit")))


def _own_pull(hub: _Reader, head: str, base: str, conn: dict) -> Optional[MergedPull]:
    """最初のページ `conn` から、このリポジトリのブランチから出た PR が見つかるか末尾に着くまで読んだ PR（無ければ None）。"""
    pages = int(limits.value("github.list-pages", "count"))
    for page in range(1, pages + 1):
        found = next((_merged_of(n) for n in conn["nodes"] if not n["isCrossRepository"]), None)
        if found is not None or not conn["pageInfo"]["hasNextPage"]:
            return found
        if page < pages:
            variables = {"head": head, "base": base, "after": conn["pageInfo"]["endCursor"]}
            conn = hub.repository(_MERGED_PAGE, variables)["pullRequests"]
    raise hub.too_many_pages(f"ブランチ {head} のマージ済みの PR の一覧が", pages, "github.list-pages")


def merged_pulls(hub: _Reader, heads: Iterable[str], base: str) -> dict[str, MergedPull]:
    """head のブランチごとの、マージ先が `base` でフォークでないマージ済み PR（新しいもの）。無い head はキーを持たない。

    最初のページは head をまとめて読む。一覧はリポジトリで絞れないので、フォークの PR しか無い head は続きを読み、
    `github.list-pages` ページを超えたら、未マージとは扱わずに失敗（`GitHubError`）にする。
    """
    first = hub.aliased({head: _merged_selection(head, base) for head in sorted(set(heads))})
    found = {head: _own_pull(hub, head, base, conn) for head, conn in first.items() if conn}
    return {head: pull for head, pull in found.items() if pull is not None}


def default_repo(cwd: Path, error: type[Exception]) -> str:
    """`cwd` で gh が PR を作るリポジトリ（`gh repo view --json nameWithOwner`）。調べられなければ `error(<理由>)`。

    `ndf.adapters.github` がこのモジュールを読むので、例外の型は呼び手から受け取る（`cli_floor.refuse_old` と同じ形）。
    """
    try:
        cli_floor.refuse_old("gh", "gh", error, cwd=cwd)
        argv = ["gh", "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"]
        done = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, check=False)
    except OSError as exc:
        raise error(f"gh を起動できない: {exc}") from None
    if done.returncode != 0 or not done.stdout.strip():
        raise error(f"gh の作り先を調べられない: {done.stderr.strip()}")
    return done.stdout.strip()


# GraphQL の問い合わせ文と、その応答の読み取り（`ndf.adapters.github.GitHub` が使う。送受信はしない）
# マージ先のブランチの HEAD のコミット ID と、そのコミットの設定 `$path` の blob の oid と本文（別名 `config`。`github_merge.file_at` が読む）。
# `$ref` は `refs/heads/` 付きの名前で、同名のタグをブランチと取り違えない（`object(expression:)` の rev-parse 形式はタグを優先する）。
# 本文は HEAD と同じ `target` の下で読み、照会の途中でブランチが更新されても、HEAD と本文が別々のコミットに由来しないようにする（#5133）
CONFIG_AT_TIP = (
    "config: ref(qualifiedName: $ref) { target { oid ... on Commit { file(path: $path) { object { ... on Blob { oid text } } } } } }"
)


# マージ先の設定の読み取りに、token の利用者の login とアカウント ID（`viewer`）も同じ 1 回の要求で載せる（承認の証跡の書き手を照らす。#4409）
def branch_file_query(body: str = "") -> str:
    """マージ先の設定を読む問い合わせ文。`body` は `repository` の下へ並べて載せる選択（空なら載せない）。"""
    extra = f" {body}" if body else ""
    return (
        "query($owner: String!, $name: String!, $ref: String!, $path: String!) { viewer { login databaseId } repository(owner: $owner, name: $name) {"
        f" nameWithOwner {CONFIG_AT_TIP}{extra} }} }}"
    )


def files_at_selections(commits: Sequence[str], path: str) -> dict[str, str]:
    """コミットごとの `path` の本文を読む `repository` の下の選択（コミット → 選択。`GitHub.files_at`）。ファイルが無いコミットは `file` が null。"""
    fields = f"... on Commit {{ file(path: {graphql_string(path)}) {{ object {{ ... on Blob {{ text }} }} }} }}"
    return {sha: f"object(oid: {graphql_string(sha)}) {{ {fields} }}" for sha in commits}


# 1 つのファイルの本文を切り詰めの有無と合わせて読む選択（`object(expression:)` の後ろに置く。`whole_text` で取り出す）
WHOLE_BLOB = "{ ... on Blob { oid text isTruncated } }"


def whole_blob_at(rev: str, path: str) -> str:
    """コミット `rev` のファイル `path` の本文を、切り詰めの有無と合わせて読む `repository` の下の選択（`WHOLE_BLOB`）。"""
    return f"object(expression: {json.dumps(f'{rev}:{path}')}) {WHOLE_BLOB}"


def whole_text(node: Any) -> Optional[str]:
    """`whole_blob_at` で読んだ応答の節点の本文。Blob でない・応答に無い・切り詰められた（`isTruncated`）本文は None。"""
    text = node.get("text") if isinstance(node, dict) and node.get("isTruncated") is False else None
    return text if isinstance(text, str) else None


def blob_text(node: Any) -> Optional[str]:
    """`files_at_selections` の 1 つのコミットの節点から本文。コミットが無い・ファイルが無い・Blob でないなら None。"""
    found = node.get("file") if isinstance(node, dict) else None
    blob = found.get("object") if isinstance(found, dict) else None
    text = blob.get("text") if isinstance(blob, dict) else None
    return text if isinstance(text, str) else None


BRANCH_FILE = branch_file_query()
# token の利用者の login だけを読む問い合わせ。REST の `/user` と違い、GitHub App のインストールトークンと Actions の
# `GITHUB_TOKEN` でもボットの login を返す
VIEWER = "query { viewer { login databaseId } }"
# リポジトリの公開範囲（GraphQL の `visibility`）。読めないリポジトリは UNKNOWN で、公開でないとして扱う
PUBLIC, UNKNOWN = "PUBLIC", "UNKNOWN"


def alias(i: int) -> str:
    """1 回のクエリの中の `i` 番目のエイリアスの名前（`a0`・`a1`…）。"""
    return f"a{i}"


def aliased_query(aliases: dict[str, str]) -> str:
    body = " ".join(f"{alias}: {selection}" for alias, selection in aliases.items())
    return f"query($owner: String!, $name: String!) {{ repository(owner: $owner, name: $name) {{ {body} }} }}"


class Unread(NamedTuple):
    """`GitHub.aliased_partial` で読めなかった選択。`names` は読めなかった選択の名前、`error` はその要求の失敗。"""

    names: tuple[str, ...]
    error: GitHubError


def _names_alias(path: Any) -> bool:
    """誤りの `path` が `repository` の下の別名（`path[1]`）を指すか。"""
    return path is not None and len(path) >= 2 and path[0] == "repository"


def named_aliases(exc: Any) -> set[str]:
    """誤り `exc`（`GitHubError`）の `path` が指す、`repository` の下の別名（`path[1]`）の集まり。"""
    return {path[1] for path in getattr(exc, "paths", ()) if _names_alias(path)}


def _missed_aliases(exc: GitHubError, repo: dict[str, Any], aliases: Iterable[str]) -> set[str]:
    """誤りと一緒に返った `repository` の値 `repo` のうち、`exc` で読めなかったエイリアス。誤りの `path` がエイリアスを指せば
    そのエイリアスを、指さない誤りがあれば値の無いエイリアスをすべて数える（値のあるエイリアスは GitHub が読めた分なので残す）。"""
    named = named_aliases(exc)
    loose = any(not _names_alias(path) for path in exc.paths)
    return {a for a in aliases if a in named or (loose and repo.get(a) is None)}


def repository_of(data: Any) -> Optional[dict[str, Any]]:
    """GraphQL の応答の `data` の `repository` の値。辞書でなければ None。"""
    got = data.get("repository") if isinstance(data, dict) else None
    return got if isinstance(got, dict) else None


def partial_repository(exc: Any) -> Optional[dict[str, Any]]:
    """誤り `exc`（`GitHubError`）と一緒に返った `repository` の値。無ければ None。"""
    return repository_of(getattr(exc, "partial", None))


def points_only_at(exc: Any, aliases: Iterable[str]) -> bool:
    """誤り `exc` の path がすべて、`repository` の下のエイリアス `aliases` のどれかを指すか（path が無い・`aliases` が空なら偽）。"""
    wanted = set(aliases)
    paths = getattr(exc, "paths", ())
    return bool(paths) and bool(wanted) and all(_names_alias(p) and p[1] in wanted for p in paths)


def _keep_partial(exc: GitHubError, names: dict[str, str], out: dict[str, Any]) -> tuple[str, ...]:
    """失敗した 1 回の読み取り（エイリアス → 名前の `names`）で GitHub が返した読めた分を `out` へ入れ、読めなかった名前を返す。"""
    got = repository_of(exc.partial)
    if not got:
        return tuple(names.values())
    missed = _missed_aliases(exc, got, names)
    out.update({k: got.get(a) for a, k in names.items() if a not in missed})
    return tuple(k for a, k in names.items() if a in missed)


def read_aliased(
    read: Callable[[str], dict[str, Any]], selections: dict[str, str], batches: list[list[str]], keep_going: bool
) -> tuple[dict[str, Any], list[Unread]]:
    """名前を分けた `batches` ごとに、`selections` をエイリアスのクエリ 1 回で読む（`read` はクエリ → `repository` の値）。

    返す辞書はすべての名前をキーに持ち、読めなかった名前の値は None。`keep_going` が偽なら最初の失敗を送出する。真なら送出せず、
    同じ応答で GitHub が返した読めた分（`GitHubError.partial`）を残し、読めなかった名前を `Unread` に入れる。残りも同じ理由で
    読めない失敗（`blocks_rest`）なら残りを送らない。"""
    out: dict[str, Any] = dict.fromkeys(selections)
    unread: list[Unread] = []
    for i, keys in enumerate(batches):
        names = {alias(j): k for j, k in enumerate(keys)}
        try:
            repo = read(aliased_query({a: selections[k] for a, k in names.items()}))
        except GitHubError as exc:
            if not keep_going:
                raise
            missed = _keep_partial(exc, names, out)
            later = tuple(k for b in batches[i + 1 :] for k in b) if exc.blocks_rest else ()
            if missed or later:
                unread.append(Unread((*missed, *later), exc))
            if exc.blocks_rest:
                break
            continue
        out.update({k: repo.get(a) for a, k in names.items()})
    return out, unread


def issue_filter(labels: Sequence[str], state: str) -> dict[str, Any]:
    """Issue の絞り込みの変数（`count_issues`・`issue_numbers`）。ラベルが無ければ null で渡し、絞り込まない。"""
    return {"labels": list(labels) if labels else None, "states": [state]}


# Issue の番号の 1 ページ（`GitHub.issue_numbers`）
ISSUE_PAGE = (
    "query($owner: String!, $name: String!, $labels: [String!], $states: [IssueState!], $after: String) {"
    f" repository(owner: $owner, name: $name) {{ issues(labels: $labels, states: $states, first: {PER_PAGE}, after: $after) {{"
    " totalCount pageInfo { hasNextPage endCursor } nodes { number } } } }"
)

# head のブランチの開いた PR の 1 ページ（`GitHub.open_pulls_of_head`。新しい順。`$base` が null ならマージ先で絞らない）。1 ブランチ専用の照会なので、
# フォークの同名ブランチが先に並んでも往復が増えないよう、上限の件数（`PER_PAGE`）で読む
OPEN_HEAD_PAGE = (
    "query($owner: String!, $name: String!, $head: String!, $base: String, $after: String) {"
    f" repository(owner: $owner, name: $name) {{ pullRequests(headRefName: $head, baseRefName: $base, states: [OPEN], first: {PER_PAGE},"
    f" after: $after, orderBy: {{field: CREATED_AT, direction: DESC}}) {{ pageInfo {{ hasNextPage endCursor }} nodes {{ {PULL_FIELDS} }} }} }} }}"
)


def visibility_query(repos: Sequence[str]) -> str:
    """リポジトリごとの `visibility` を、最上位のエイリアス（`a0`・`a1`…）で 1 回に読むクエリ。"""
    parts = []
    for i, repo in enumerate(repos):
        owner, name = repo.split("/", 1)
        parts.append(f"{alias(i)}: repository(owner: {graphql_string(owner)}, name: {graphql_string(name)}) {{ visibility }}")
    return "query { " + " ".join(parts) + " }"


def visibility_of(data: Any, i: int) -> str:
    """`visibility_query` の応答の `i` 番目のリポジトリの公開範囲（大文字）。読めなければ `UNKNOWN`。"""
    node = data[alias(i)] if isinstance(data, dict) and alias(i) in data else None
    return text_of(node["visibility"]).upper() if isinstance(node, dict) else UNKNOWN
