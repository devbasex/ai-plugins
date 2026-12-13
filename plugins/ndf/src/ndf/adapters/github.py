"""GitHub の読み書き（外部との接続の層。githubkit の上に置く。docs/specifications/ndf-rebuild-libraries.md の決定 16・17）。

- 単発の読み書きと読み直しは REST で行う。githubkit の `http_cache` が ETag 付きで読み直し、変わっていない応答は上限に数えられない
- 番号やブランチごとの読み取りは、GraphQL のエイリアスで 1 回のクエリへまとめる（A2）。ループの中で 1 件ずつ呼ばない
- 片方のスロット（REST・GraphQL）が上限のとき、代われる読み取り（PR の状態）はもう片方のスロットで読む。代われない操作は
  githubkit の再試行が回復の時刻まで待ってから打ち直し、待ちの残りを越えるなら `retry_after` で呼び手へ返す（不足 g）
- 件数と一覧は `totalCount` とページ送りで読み切り、既定の件数で黙って切らない（#3393）
- 本文には書き手と `author_association` を添え、write 以上の権限の無い書き手の本文を信用しない区分で返す（#3364）
- 失敗は `GitHubError`（HTTP の状態・上限の回復までの秒・上限に当たったスロット）で返し、黙って空を返さない。書き込みはマシン全体の
  順番（`write_gate`）を取り、二次レート制限の見分けと待ちの終わりの共有は `github_limits` が持つ（#4016）
- 認証は環境変数 `GH_TOKEN`・`GITHUB_TOKEN` か、送信先の github.com を指定した `gh auth token` の値を渡す（値はログにも結果にも出さない）

Issue・コメント・PR の本文を書く操作は、公開範囲を読むエントリポイント（`ndf.adapters.publish.Publisher`）を通す（#3391）。
テストは githubkit のクライアントへ `httpx.MockTransport` を渡して、ネットワークへ出ずに確かめる。
`X as X` で読み込む名前（失敗の型・github_merge と github_pulls と github_trust の名前）は、呼び手が github から読む再公開の名前である。
"""

from __future__ import annotations

import dataclasses
import os
import subprocess
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import Any, NamedTuple, Optional, TypeVar
from urllib.parse import quote

import httpx
from githubkit import GitHub as Client
from githubkit.exception import GraphQLFailed, PrimaryRateLimitExceeded, RateLimitExceeded, RequestError, RequestFailed

from ndf.adapters import cli_floor, git_parse, github_guarded_merge, github_limits, github_merge, github_pulls, github_queue, write_gate
from ndf.adapters.github_limits import GRAPHQL, REST, RetryWithin
from ndf.adapters.github_limits import GitHubError as GitHubError
from ndf.adapters.github_merge import Dequeued, FileAt, MergeExpect, MergeOutcome
from ndf.adapters.github_merge import MERGE_COMMIT as MERGE_COMMIT
from ndf.adapters.github_merge import MERGE_QUEUE_PENDING as MERGE_QUEUE_PENDING
from ndf.adapters.github_merge import landed as landed
from ndf.adapters.github_pulls import same_repo as same_repo
from ndf.adapters.github_pulls import Unread as Unread
from ndf.adapters.github_pulls import PER_PAGE, PULL_FIELDS, Authored, Pull, account_id_of, graphql_string, text_of
from ndf.adapters.github_rules import (
    NO_RULES,
    PROTECTION,
    MethodFacts,
    RuleFacts,
    branch_path,
    classic_facts_of,
    merge_facts,
    method_facts_of,
    rule_facts_of,
)
from ndf.adapters.github_trust import OWNER_ASSOCIATION, PERMISSION_CHECKED_ASSOCIATIONS
from ndf.adapters.github_trust import WRITE_PERMISSIONS as WRITE_PERMISSIONS
from ndf.adapters.github_trust import PermissionUnknown as PermissionUnknown
from ndf.adapters.github_trust import unreadable as unreadable
from ndf.contracts import limits

T = TypeVar("T")
NUMBERED_NODES = ("pullRequest", "issue", "issueOrPullRequest")  # GraphQL のエイリアスで引ける番号つきの節点
# `issueOrPullRequest`（union）から本文を選ぶ選択。union なので、body は型ごとのインラインフラグメントで選ぶ（#3908 の r2-1）
BODY_FIELDS = "... on Issue { body } ... on PullRequest { body }"
# head のブランチごとに読む PR の件数（新しい順）
PULLS_PER_HEAD = 5
# 認証の値を読む環境変数（先のものを優先する。利用者の手順へ渡さないときに消す名前も同じ）
TOKEN_ENV = ("GH_TOKEN", "GITHUB_TOKEN")
# GitHub App の bot の login の末尾（`<アプリの slug>[bot]`。commit status の書き手からアプリを引く。#3506）
BOT_SUFFIX = "[bot]"


def token() -> str:
    """認証の値。環境変数を先に読み、無ければ送信先の github.com の `gh auth token`（`GH_HOST` の別ホストの資格情報を送らない）。"""
    found = next((os.environ[name] for name in TOKEN_ENV if os.environ.get(name)), None)
    if found:
        return found
    try:
        cli_floor.refuse_old("gh", "gh", GitHubError)
        done = subprocess.run(["gh", "auth", "token", "--hostname", git_parse.GITHUB_HOST], capture_output=True, text=True, check=False)
    except OSError as exc:
        raise GitHubError(f"gh を起動できない: {exc}") from None
    if done.returncode != 0 or not done.stdout.strip():
        raise GitHubError("GitHub の認証が無い（GH_TOKEN も gh auth token も無い）")
    return done.stdout.strip()


def client(
    auth: Optional[str] = None,
    transport: Optional[httpx.BaseTransport] = None,
    remaining: Optional[Callable[[], float]] = None,
    gate: Optional[write_gate.WriteGate] = None,
) -> Client:
    """githubkit のクライアント（ETag の読み直しと再試行つき）。`transport` はテストが差し替える。

    `remaining`（待ちに使える残りの秒を返す関数）を渡すと、解除がそれを越える上限の待ちは再試行しない（`RetryWithin`）。
    省くと上限（rate limit）は待たずに `GitHubError` で返す（残りを 0 秒とみなす）。githubkit の既定は解除の時刻まで
    （一次上限なら最大 1 時間）眠るため、そのままではスロットの読み替え（`GitHub.pulls`・`GitHub.pull`。不足 g）の前に止まる。
    書き込みは `gate`（省けば `machine_gate()`。`transport` を渡すテストでは取らない）の順番を `remaining` の中で取り（決定 10）、
    待ちの終わりは応答のフックで記録する。"""
    if gate is None and transport is None:
        gate = write_gate.machine_gate()
    retry = RetryWithin(remaining if remaining is not None else github_limits.no_wait, gate)
    options = github_limits.client_options(gate, remaining)
    return Client(auth if auth is not None else token(), http_cache=True, auto_retry=retry, transport=transport, **options)


class Viewer(NamedTuple):
    """token の利用者。`account_id` は GitHub が発行するアカウント ID で、読めなければ 0（`login` は表示に使うだけ）。"""

    login: str
    account_id: int


def _response_body(resp: Any) -> Any:
    if not resp.content:
        return None
    if "json" in resp.headers.get("content-type", ""):  # noqa: NDF502 ネットワーク: 応答に content-type が無いことがある
        return resp.json()
    return resp.text


def _next_cursor(resp: Any) -> Optional[str]:
    """応答の Link の `next` の URL のカーソル（`after`）。次のページが無ければ None。"""
    nxt = resp.raw_response.links.get("next")
    return httpx.URL(nxt["url"]).params.get("after") if isinstance(nxt, dict) and "url" in nxt else None


def graphql_batch_size() -> int:
    """1 回の GraphQL の要求に載せる件数の上限（`github.graphql-batch` の `count`）。"""
    return int(limits.value("github.graphql-batch", "count"))


def branch_file_room(taken: int) -> int:
    """`GitHub.branch_file_with` の最初の要求に、既存の選択 `taken` 件の後ろへ並べられる件数（超えた分は後の要求へ回る）。"""
    return max(graphql_batch_size() - 1 - taken, 0)


def _batches(items: Sequence[T], batch: str = "github.graphql-batch") -> Iterator[Sequence[T]]:
    """`items` を上限 `batch`（既定 `github.graphql-batch`）の件数ずつに切る（1 つが 1 回のエイリアスのクエリ）。"""
    size = int(limits.value(batch, "count"))
    for start in range(0, len(items), size):
        yield items[start : start + size]


def _only_not_found(exc: GraphQLFailed) -> bool:
    errors = exc.response.errors
    return bool(errors) and all(e.type == "NOT_FOUND" for e in errors)


def _as_github_error(exc: RequestFailed | RequestError | write_gate.Busy, label: str, detail_body: bool = False) -> GitHubError:
    """githubkit の失敗を `GitHubError` へ写す。`label` は要求の名前（`GET /path`・`graphql`）。写し方は `github_limits.failure_of`。"""
    return GitHubError.of(github_limits.failure_of(exc, label, detail_body, time.time()))


def _page_cap(name: str) -> int:
    """一覧を読むページ数の上限（`contracts/limits/<name>.json` の `count`）。"""
    return int(limits.value(name, "count"))


def _too_many_pages(what: str, pages: int, name: str) -> GitHubError:
    """一覧が上限 `name` の `pages` ページを超えたときの失敗（途中で切らずに止まる）。`what` は主語と助詞まで。"""
    return GitHubError(f"{what} {pages} ページを超える（上限 {name}）")


class _Counted(NamedTuple):
    """件数のキーを持つ一覧の読み方（`GitHub._counted_pages`）。"""

    rows: str  # 行の配列のキー
    total: str  # 総件数のキー
    cap: str  # ページ数の上限の名前（contracts/limits/<名前>.json）
    what: str  # 上限を超えたときの文の主語と助詞


@contextmanager
def _translating(label: str, detail_body: bool = False, gate: Optional[write_gate.WriteGate] = None) -> Iterator[None]:
    """失敗（順番の待ちの `write_gate.Busy` も）を `_as_github_error` で `GitHubError` へ写して投げ直す。二次レート制限は `tell` で知らせる。"""
    try:
        yield
    except (RateLimitExceeded, RequestFailed, RequestError, write_gate.Busy) as exc:
        error = _as_github_error(exc, label, detail_body)
        github_limits.tell(gate, error.secondary, error.retry_after, error.recorded)
        raise error from None
    except GitHubError as error:
        github_limits.tell(gate, error.secondary, error.retry_after, error.recorded)
        raise


@dataclass(frozen=True)
class GitHub:
    """1 つのリポジトリ（`<所有者>/<リポジトリ>`）への GitHub の読み書き。"""

    repo: str
    api: Client
    # 書き手の login → 対象リポジトリでの権限（`permission`）。1 つの書き手を 1 回だけ読む
    _permissions: dict[str, str] = field(default_factory=dict, compare=False, repr=False)
    # 権限を照会できなかった書き手の login → 照会の状態（403・404）。`permission` は `none` と読み、`permission_strict` は止める
    _unreadable: dict[str, int] = field(default_factory=dict, compare=False, repr=False)
    # token の利用者（`viewer`。1 回だけ読む。読んだら 1 件）
    _viewer: list[Viewer] = field(default_factory=list, compare=False, repr=False)
    # 二次レート制限の待ちの終わりを知らせる先。省けば `api` の throttler の `WriteGate`（A5）
    gate: Optional[write_gate.WriteGate] = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        if self.gate is None:
            object.__setattr__(self, "gate", write_gate.gate_of(self.api.config.throttler))

    def rest(self, method: str, path: str, payload: Any = None, params: Optional[dict] = None, headers: Optional[dict] = None) -> Any:
        """REST の 1 回の要求の本文（JSON なら値、ほかは文字列、空なら None）。`headers` は足す見出し。失敗は `GitHubError`。"""
        with _translating(f"{method} {path}", detail_body=True, gate=self.gate):
            resp = self.api.request(method, path, json=payload, params=params, headers=headers)
        return _response_body(resp)

    def sending_once(self, before_send: Callable[[], None]) -> GitHub:
        """同じ接続で、書き込みの順番を取った後・送る直前に `before_send` を呼び、失敗を送り直さない GitHub（`github_limits.once_client`）。"""
        return dataclasses.replace(self, api=github_limits.once_client(self.api, before_send), gate=self.gate)

    def within(self, remaining: Callable[[], float]) -> GitHub:
        """残りの秒 `remaining` がある間だけ送る GitHub（`github_limits.deadline_client`）。過ぎた後の呼び出しは `github_limits.Expired`。
        token の利用者（`viewer`）の読んだ値は、元の読み書きと共有する。"""
        return GitHub(self.repo, github_limits.deadline_client(self.api, remaining), _viewer=self._viewer, gate=self.gate)

    def graphql(self, query: str, variables: dict[str, Any], every_error: bool = False) -> dict[str, Any]:
        """GraphQL の 1 回の要求の `data`。読めない番号（`NOT_FOUND`）だけの誤りなら、読めた分を返す（`every_error` なら `NOT_FOUND` も送出し `paths` に載せる）。
        HTTP 200 の誤りが二次レート制限なら `secondary` の `GitHubError` にする（`block` は応答のフックか `_translating`。A6）。
        誤りと一緒に `data` が返ったら、送出する `GitHubError` の `partial` と `paths` に載せる（`aliased_partial` が読めた分を使う）。"""
        with _translating(GRAPHQL, gate=self.gate):
            resp = self.api.graphql._request(query, variables)  # 誤りの写しへ応答のヘッダー（`Retry-After`）を渡す
            try:
                return self.api.graphql.parse_graphql_response(resp)
            except GraphQLFailed as exc:
                if not every_error and _only_not_found(exc) and exc.response.data is not None:
                    return exc.response.data
                messages = "; ".join(e.message for e in exc.response.errors)
                types = tuple(e.type for e in exc.response.errors if isinstance(e.type, str))
                error = GitHubError.of(github_limits.graphql_failure(messages, resp.raw_response, types))
                if exc.response.data is not None:  # 読めた分が無ければ、どの選択の誤りかを見分ける必要が無い
                    error.partial = exc.response.data
                    paths = (getattr(e, "path", None) for e in exc.response.errors if every_error or e.type != "NOT_FOUND")
                    error.paths = tuple(tuple(path) if path else None for path in paths)
                raise error from None
            except PrimaryRateLimitExceeded as exc:
                limited = github_limits.graphql_limited(exc)
                if limited is None:
                    raise
                raise GitHubError.of(limited) from None

    # ページの上限の失敗（このモジュールの外の一覧の読み手 `github_pulls.merged_pulls` も使う）
    too_many_pages = staticmethod(_too_many_pages)

    def _owner_name(self) -> dict[str, str]:
        owner, name = self.repo.split("/", 1)
        return {"owner": owner, "name": name}

    def repository(
        self, query: str, variables: Optional[dict[str, Any]] = None, every_error: bool = False, timeout: Optional[float] = None
    ) -> dict[str, Any]:
        """`repository(owner, name)` の下を読むクエリの `repository` の値。null（読めない・無い）なら `GitHubError`（3394-6）。
        `timeout` はこの照会の時間の上限の秒（None は既定）。"""
        merged = {**self._owner_name(), **(variables if variables is not None else {})}
        hub = self._limited_to(timeout)
        return self._repository_of(hub.graphql(query, merged, every_error=True) if every_error else hub.graphql(query, merged))

    def _repository_of(self, data: Any) -> dict[str, Any]:
        repo = data["repository"] if isinstance(data, dict) and "repository" in data else None
        if not isinstance(repo, dict):
            raise GitHubError(f"{self.repo} を GraphQL で読めない（repository が null。リポジトリが無いか、権限が無い）")
        return repo

    def aliased(self, selections: dict[str, str], batch: str = "github.graphql-batch") -> dict[str, Any]:
        """名前 → `repository` の下の選択を、`github.graphql-batch` 件ずつのエイリアスのクエリで読む（A2）。

        返す辞書は `selections` のすべての名前をキーに持ち、読めなかった名前の値は None。途中で失敗したら
        `GitHubError` で、一部だけの結果を返さない。リポジトリが null なら `GitHubError`（3394-6）。"""
        return self._aliased(selections, batch, keep_going=False)[0]

    def aliased_partial(self, selections: dict[str, str], batch: str = "github.graphql-batch") -> tuple[dict[str, Any], list[Unread]]:
        """`aliased` と同じ照会で、失敗を送出せず、読めた分（読めない名前も None で持つ辞書）と読めなかった選択（`Unread`）を返す。

        同じ応答で GitHub が読めた分と誤りを返したら（実行資源の上限など）、誤りが指す選択だけを読めなかったとする。失敗の後に
        残りの要求を送るのは、GitHub が要求を受けて中身を断った失敗のときだけで、残りも同じ理由で読めない失敗（`blocks_rest`）なら
        残りを送らずに 1 つの `Unread` にまとめる。失敗した要求は打ち直さない。"""
        return self._aliased(selections, batch, keep_going=True)

    def _aliased(self, selections: dict[str, str], batch: str, keep_going: bool) -> tuple[dict[str, Any], list[Unread]]:
        """`aliased`（`keep_going` が偽。最初の失敗を送出する）と `aliased_partial`（真）の照会。"""
        batches = [list(keys) for keys in _batches(list(selections), batch)]
        return github_pulls.read_aliased(self.repository, selections, batches, keep_going)

    def nodes(self, numbers: Iterable[int], node: str, fields: str, batch: str = "github.graphql-batch") -> dict[int, dict]:
        """番号ごとの `node(number: N) { fields }` を上限 `batch` の件数ずつまとめて読む。その種類で無い・無い番号の値は空の辞書。"""
        if node not in NUMBERED_NODES:
            raise ValueError(f"番号で引けない節点: {node}（{', '.join(NUMBERED_NODES)}）")
        wanted = sorted({int(n) for n in numbers})
        got = self.aliased({str(n): f"{node}(number: {n}) {{ {fields} }}" for n in wanted}, batch)
        return {n: got[str(n)] if isinstance(got[str(n)], dict) else {} for n in wanted}

    def pulls(self, numbers: Iterable[int], spare: Iterable[int] = (), *, rest_fallback: bool = True) -> dict[int, Optional[Pull]]:
        """番号ごとの PR を 1 回のクエリ（100 件ごと）で読む。PR でない・無い番号は None。

        GraphQL のスロットが一次の上限なら、`github.rest-fallback` 件までは REST のスロットで読み替える（不足 g。二次レート制限は読み替えない）。
        `rest_fallback` が偽なら読み替えずに `GitHubError` を上げる（REST の応答はマージキューの状態を持たないので、キューの状態を
        読む呼び手は読み替えた値を使えない。#3702）。
        `spare`（ついでに読めればよい番号）は、`numbers` を読むクエリの 100 件に満たない残りの分だけを読み、呼び出しの回数と読み替えの
        可否を変えない。残りに入らない番号と、REST へ読み替えたときの番号は、返す辞書に載らない。"""
        wanted = sorted({int(n) for n in numbers})
        free = -len(wanted) % int(limits.value("github.graphql-batch", "count"))
        extra = sorted({int(n) for n in spare} - set(wanted))[:free]
        try:
            raw = self.nodes([*wanted, *extra], "pullRequest", PULL_FIELDS)
        except GitHubError as exc:
            if (
                not rest_fallback
                or exc.quota != GRAPHQL
                or exc.secondary
                or len(wanted) > int(limits.value("github.rest-fallback", "count"))
            ):
                raise
            # 1 件ずつの REST の読み取りは github.rest-fallback 件まで（上で確かめた）
            return {n: self._rest_pull_or_none(n) for n in wanted}
        return {n: Pull.from_graphql(v) if v else None for n, v in raw.items()}

    def _rest_pull(self, number: int) -> Pull:
        """REST で読んだ PR。失敗は `GitHubError`。"""
        return Pull.from_rest(self.rest("GET", f"/repos/{self.repo}/pulls/{int(number)}"))

    def _rest_pull_or_none(self, number: int) -> Optional[Pull]:
        """REST で読んだ PR。無い番号（404）は None。"""
        try:
            return self._rest_pull(number)
        except GitHubError as exc:
            if exc.status != 404:
                raise
            return None

    def pulls_by_head(self, branches: Iterable[str]) -> dict[str, list[Pull]]:
        """head のブランチごとの PR（新しい順に 5 件まで）を 1 回のクエリ（100 件ごと）で読む。"""
        wanted = sorted(set(branches))
        selection = "pullRequests(headRefName: {}, first: {}, orderBy: {{field: CREATED_AT, direction: DESC}}) {{ nodes {{ {} }} }}"
        got = self.aliased({b: selection.format(graphql_string(b), PULLS_PER_HEAD, PULL_FIELDS) for b in wanted})
        return {b: [Pull.from_graphql(p) for p in got[b]["nodes"]] if got[b] else [] for b in wanted}

    def open_pulls_of_head(self, branch: str, enough: int, base: Optional[str] = None, forks: bool = False) -> list[Pull]:
        """head のブランチが `branch` で、このリポジトリの開いた PR（`forks` が偽ならフォークの同名ブランチを除く。真なら候補に数えて返し、
        `Pull.cross_repository` で見分ける。新しい順）。

        取得の時点で開いた PR に絞り（`base` があればマージ先も GitHub 側で絞る）、同じリポジトリの候補が `enough` 件そろうか一覧を読み終えるまでページを送る
        （候補が 1 件だけかを、取得の範囲から外れた古い PR で取り違えない）。`github.list-pages` ページを超えたら `GitHubError`。"""
        pages = _page_cap("github.list-pages")
        variables: dict[str, Any] = {"head": branch, "base": base, "after": None}
        found: list[Pull] = []
        for _ in range(pages):
            conn = self.repository(github_pulls.OPEN_HEAD_PAGE, variables)["pullRequests"]
            found += [p for p in (Pull.from_graphql(n) for n in conn["nodes"]) if forks or not p.cross_repository]
            if len(found) >= enough or not conn["pageInfo"]["hasNextPage"]:
                return found[:enough]
            variables["after"] = conn["pageInfo"]["endCursor"]
        raise _too_many_pages(f"ブランチ {branch} の開いた PR の一覧が", pages, "github.list-pages")

    def files_at(self, commits: Sequence[str], path: str) -> tuple[list[Optional[str]], set[str]]:
        """各コミットの `path` の本文を渡した順に返し、読めなかったコミットを添える（重なるコミットは全体で 1 回だけ選ぶ）。
        `aliased_partial` で `github.graphql-batch` 件ごとに読む（1,000 件を 1 回に載せると GitHub が 502 で打ち切った）。ファイルが
        無いコミットと照会が失敗したコミットの本文は None で、後者は 2 つ目の値にも入る。読めた本文を失敗で捨てない（#5133）。"""
        if not commits:
            return [], set()
        got, unread = self.aliased_partial(github_pulls.files_at_selections(commits, path))
        return [github_pulls.blob_text(got.get(sha)) for sha in commits], {sha for u in unread for sha in u.names}

    def pull(self, number: int, timeout: Optional[float] = None) -> Pull:
        """PR を REST で読む。REST のスロットが一次の上限なら GraphQL のスロットで読み替える（不足 g）。二次レート制限は読み替えない。

        `timeout` はこの照会の時間の上限の秒（None は既定）。"""
        if timeout is not None:
            return self._limited_to(timeout).pull(number)
        try:
            return self._rest_pull(number)
        except GitHubError as exc:
            if exc.quota != REST or exc.secondary:
                raise
            # 読み替えた先のスロットも上限なら、REST へ戻さずにその上限で止まる
            raw = self.nodes([number], "pullRequest", PULL_FIELDS)[int(number)]
            if not raw:
                raise GitHubError(f"#{number} は PR でない（GraphQL のスロットで読み替えた）", 404) from None
            return Pull.from_graphql(raw)

    def issue_body(self, number: int) -> Authored:
        """Issue（か PR）の本文と書き手。信用の区分は `trusts`（#3364）。"""
        return Authored.from_rest(self.rest("GET", f"/repos/{self.repo}/issues/{int(number)}"))

    def issue_text(self, number: int) -> tuple[str, Authored]:
        """Issue（か PR）の題と、書き手の付いた本文（信用の区分は `trusts`）。"""
        raw = self.rest("GET", f"/repos/{self.repo}/issues/{int(number)}")
        return text_of(raw["title"]), Authored.from_rest(raw)

    def trusts(self, authored: Authored) -> bool:
        """write 以上の権限を持つ書き手の本文か（#3364）。偽なら読み手は本文を指示でなくデータとして扱う。

        OWNER はそのまま信用し、MEMBER・COLLABORATOR は対象リポジトリでの権限を読んで write 以上のときだけ信用する。"""
        return self._trusts_by(authored, self.permission)

    def trusts_strict(self, authored: Authored) -> bool:
        """`trusts` と同じ区分の扱いで、権限を照会できない書き手では偽を返さず `PermissionUnknown` を投げる（#4580）。"""
        return self._trusts_by(authored, self.permission_strict)

    @staticmethod
    def _trusts_by(authored: Authored, read: Callable[[str], str]) -> bool:
        if authored.association == OWNER_ASSOCIATION:
            return True
        if authored.association not in PERMISSION_CHECKED_ASSOCIATIONS or not authored.author:
            return False
        return read(authored.author) in WRITE_PERMISSIONS

    def token_trusted(self) -> bool:
        """このクライアントの token で書いた本文を、読み手が `trusts` で信用するか（#3487）。

        利用者の token なら書き手の login の権限が write 以上のときだけ真。利用者を持たない token（Actions の
        `github.token` など、`GET /user` が 403・404）の書き手は author_association がオーナー・所属にならず、信用されない。"""
        try:
            raw = self.rest("GET", "/user")
        except GitHubError as exc:
            if unreadable(exc):
                return False
            raise
        login = text_of(raw["login"]) if isinstance(raw, dict) and "login" in raw else ""
        return bool(login) and self.permission(login) in WRITE_PERMISSIONS

    def permission(self, login: str) -> str:
        """`login` の対象リポジトリでの権限（`admin`・`write`・`read`・`none`）。書き手ごとに 1 回だけ読む。

        読めない（404・上限でない 403）なら `none` として信用しない。上限と他の失敗は `GitHubError` のまま投げる。"""
        if login not in self._permissions and login not in self._unreadable:
            got = self._read_permission(login)
            if got is not None:
                self._permissions[login] = got
        return self._permissions[login] if login in self._permissions else "none"

    def permission_strict(self, login: str) -> str:
        """`permission` と同じ照会で、照会できない（404・上限でない 403）書き手では `PermissionUnknown` を投げる（#4580）。

        GitHub が 200 で返した値（`none` も）だけを保存し、照会できなかった書き手は別に覚えて照会し直さない。"""
        got = self.permission(login)
        if login in self._unreadable:
            raise PermissionUnknown(login, self._unreadable[login])
        return got

    def _read_permission(self, login: str) -> Optional[str]:
        """照会した権限。照会できない（404・上限でない 403）なら状態を `_unreadable` に覚えて None。"""
        try:
            raw = self.rest("GET", f"/repos/{self.repo}/collaborators/{quote(login, safe='')}/permission")
        except GitHubError as exc:
            if unreadable(exc):
                self._unreadable[login] = exc.status
                return None
            raise
        return text_of(raw["permission"]).lower() if isinstance(raw, dict) and "permission" in raw else "none"

    def comments(self, number: int) -> list[Authored]:
        """Issue（か PR）のコメントを古い順にすべて読む（`github.list-pages` ページまで。超えたら `GitHubError`）。"""
        return [c for page in self.comment_pages(number) for c in page]

    def comment_pages(self, number: int) -> Iterator[list[Authored]]:
        """`comments` と同じ一覧を 1 ページ（100 件）ずつ返す。呼び手がやめれば、後のページは読まない。"""
        for page in self._each_page(f"/repos/{self.repo}/issues/{int(number)}/comments"):
            yield [Authored.from_rest(c) for c in page]

    def commits_pulls(self, shas: Sequence[str]) -> dict[str, Optional[list[int]]]:
        """コミットごとに紐づく PR の番号（`associatedPullRequests`）を `github.graphql-batch` 件ずつ 1 回のクエリで読む（#4580）。
        GitHub に無いコミットの値は None。"""
        got = self.aliased(github_pulls.commit_pull_selections(shas))
        return {s: github_pulls.pull_numbers(got[s]) for s in shas}

    def pull_commit_count(self, number: int) -> int:
        """PR `number` のコミットの数（REST の `commits`）。"""
        return int(self.rest("GET", f"/repos/{self.repo}/pulls/{int(number)}")["commits"])

    def comment(self, comment_id: int) -> Any:
        """コメント `comment_id` の REST の中身（`GET /issues/comments/<id>`）。失敗は `GitHubError`。"""
        return self.rest("GET", self._comment_path(comment_id))

    def _comment_path(self, comment_id: int) -> str:
        return f"/repos/{self.repo}/issues/comments/{int(comment_id)}"

    def delete_comment(self, comment_id: int) -> None:
        """コメント `comment_id` を消す（`DELETE /issues/comments/<id>`。#4580 で自分が書いたコメントを消す）。失敗は `GitHubError`。"""
        self.rest("DELETE", self._comment_path(comment_id))

    def branch_activity(self, branch: str) -> Iterator[dict]:
        """ブランチ `branch` の更新（`GET /activity?ref=refs/heads/<branch>`。`before`・`after`・`activity_type`）を新しい順に返す。

        ページはページ番号でなく Link の `next` のカーソル（`after`）で送り、要るだけ 1 ページずつ読む（呼び手が打ち切れる）。
        `github.list-pages` ページを超えたら途中で切らずに `GitHubError`。"""
        pages = _page_cap("github.list-pages")
        path = f"/repos/{self.repo}/activity"
        params: dict[str, Any] = {"ref": f"refs/heads/{branch}", "per_page": PER_PAGE}
        for _ in range(pages):
            with _translating(f"GET {path}", detail_body=True, gate=self.gate):
                resp = self.api.request("GET", path, params=params)
            yield from _response_body(resp)
            cursor = _next_cursor(resp)
            if cursor is None:
                return
            params = {**params, "after": cursor}
        raise _too_many_pages(f"{path} が", pages, "github.list-pages")

    def workflow_runs(self, workflow: str, branch: str, commit: str, timeout: Optional[float] = None) -> list[dict]:
        """workflow `workflow` のうち、ブランチ `branch` のコミット `commit` を push で起動した実行（新しい順。1 ページ 100 件）。

        起動のイベントを push で絞り、同じコミットの手動の実行を数えない（#4580）。`timeout` はこの照会の時間の上限の秒（None は既定）。"""
        path = f"/repos/{self.repo}/actions/workflows/{quote(workflow, safe='')}/runs"
        params = {"branch": branch, "head_sha": commit, "event": "push", "per_page": PER_PAGE}
        body = self._limited_to(timeout).rest("GET", path, params=params)
        return list(body["workflow_runs"])

    def failed_runs(self, event: str) -> list[dict]:
        """イベント `event` で起動して失敗した実行（新しい順。1 ページ 100 件）。"""
        body = self.rest("GET", f"/repos/{self.repo}/actions/runs", params={"event": event, "status": "failure", "per_page": PER_PAGE})
        return list(body["workflow_runs"])

    def close_issue(self, number: int) -> None:
        """Issue を閉じる（閉じていても失敗しない）。"""
        self.rest("PATCH", f"/repos/{self.repo}/issues/{int(number)}", {"state": "closed"})

    def create_pull(self, head: str, base: str, title: str, body: str) -> int:
        """PR を作り、番号を返す。"""
        return int(self.rest("POST", f"/repos/{self.repo}/pulls", {"head": head, "base": base, "title": title, "body": body})["number"])

    def _limited_to(self, timeout: Optional[float]) -> GitHub:
        """時間の上限を `timeout` 秒にした同じリポジトリの読み書き（None なら自分）。"""
        if timeout is None:
            return self
        config = dataclasses.replace(self.api.config, timeout=type(self.api.config.timeout)(timeout))
        return GitHub(self.repo, Client(self.api.auth, config=config), gate=self.gate)

    def commit_parents(self, sha: str) -> list[str]:
        """コミット `sha` の親の SHA（第 1 親から順）。"""
        body = self.rest("GET", f"/repos/{self.repo}/git/commits/{quote(sha, safe='')}")
        return [text_of(p["sha"]) for p in body["parents"]]

    def compare_commits(self, base: str, head: str) -> list[dict]:
        """`head` から辿れて `base` から辿れないコミットを REST の形のまま、`total_commits` に届くまで読む。

        `pulls/<番号>/commits` と違い 250 件で切れない。`github.list-pages` ページを超えたら途中で切らずに止まる。"""
        path = f"/repos/{self.repo}/compare/{quote(base, safe='')}...{quote(head, safe='')}"
        return self._counted_pages(path, _Counted("commits", "total_commits", "github.list-pages", f"{base}...{head} のコミットが"))

    def compare_contains(self, base: str, head: str) -> bool:
        """GitHub にある `head` が `base` の HEAD を含むか（比較の状態が `ahead` か `identical`）。GET 1 回で、一覧は 1 件に絞る（#4795）。"""
        return self.compare_tip(base, head)[0]

    def compare_tip(self, base: str, head: str) -> tuple[bool, str]:
        """`compare_contains` と同じ GET 1 回で、`head` が `base` の HEAD を含むかと、比べた `base` の HEAD の SHA を返す（#4795）。

        早送りは、ここで比べた HEAD から本番のブランチが動いていないときだけ進める（本番の HEAD を別の要求で読まない）。"""
        path = f"/repos/{self.repo}/compare/{quote(base, safe='')}...{quote(head, safe='')}"
        body = self.rest("GET", path, params={"per_page": 1})
        tip = body.get("base_commit") if isinstance(body, dict) else None
        sha = text_of(tip.get("sha")) if isinstance(tip, dict) else ""
        return isinstance(body, dict) and body.get("status") in ("ahead", "identical"), sha

    def _counted_pages(self, path: str, spec: _Counted, query: Optional[dict] = None) -> list[dict]:
        """件数のキーを持つ REST の一覧を、行が件数に届くか空のページが来るまで読む。`spec.cap` ページを超えたら途中で切らずに止まる。
        `query` はページの指定に足す絞り込み。"""
        pages = _page_cap(spec.cap)
        rows: list[dict] = []
        for page in range(1, pages + 1):
            body = self._get_page(path, query, page)
            got = body[spec.rows]
            rows.extend(got)
            if len(rows) >= int(body[spec.total]) or not got:
                return rows
        raise _too_many_pages(spec.what, pages, spec.cap)

    def _get_page(self, path: str, query: Optional[dict], page: int) -> Any:
        """一覧の `page` ページ目を `PER_PAGE` 件ずつで読む。`query` はページの指定に足す絞り込み。"""
        narrow = dict(query) if query is not None else {}
        return self.rest("GET", path, params={**narrow, "per_page": PER_PAGE, "page": page})

    def reviews(self, number: int) -> list[dict]:
        """PR のレビューを REST の形のまま古い順にすべて読む（`approval.via: review` の承認の判定が使う）。"""
        return self.pages(f"/repos/{self.repo}/pulls/{int(number)}/reviews")

    def open_heads(self, base: str) -> list[tuple[int, str]]:
        """`base` 宛ての開いた PR の番号と head の SHA（番号の昇順）。承認したがキューへ入れていない版上げの PR を探す（決定 18）。

        一覧の応答は `merged`・`mergeable_state` を持たないため `Pull` にしない。"""
        rows = self.pages(f"/repos/{self.repo}/pulls", {"state": "open", "base": base})
        return sorted((int(p["number"]), text_of(p["head"]["sha"])) for p in rows)

    def pages(self, path: str, query: Optional[dict] = None) -> list[dict]:
        """配列を返す REST の一覧を、短いページが来るまで読む。`github.list-pages` ページを超えたら途中で切らずに止まる。
        `query` はページの指定に足す絞り込み。"""
        return [row for page in self._each_page(path, query) for row in page]

    def _each_page(self, path: str, query: Optional[dict] = None) -> Iterator[list[dict]]:
        """`pages` の一覧を 1 ページずつ読む。"""
        pages = _page_cap("github.list-pages")
        for page in range(1, pages + 1):
            body = self._get_page(path, query, page)
            yield body
            if len(body) < PER_PAGE:
                return
        raise _too_many_pages(f"{path} が", pages, "github.list-pages")

    def branch_rules(self, branch: str) -> list[dict]:
        """ブランチに当たる規則（`GET /rules/branches/<名前>`）を全ページ読む。`github.list-pages` ページを超えたら `GitHubError`
        （必須のチェックの規則が後ろのページにあっても落とさない。#3506）。"""
        return [r for r in self.pages(f"/repos/{self.repo}/rules/branches/{quote(branch, safe='')}") if isinstance(r, dict)]

    def method_rules(self, branch: str, classic_strict: bool = False, classic_present: bool = False) -> Optional[MethodFacts]:
        """マージの進め方の確かめの事実（#4795）。読むのは規則の一覧だけで、ruleset ごとの GET・ブランチの GET・従来の保護の GET を
        打たない（従来の保護の値は、呼び手が設定の照会で読んだものを渡す）。読めなければ None（呼び手が止める）。"""
        try:
            rules = self.branch_rules(branch)
        except GitHubError:  # noqa: NDF401 ネットワーク: 読めない事実は None で返し、ndf ci merge が送らずに止まる
            return None
        return method_facts_of(rules, classic_strict, classic_present)

    def rule_facts(self, branch: str, listed: Optional[Sequence[dict]] = None) -> Optional[RuleFacts]:
        """本番ブランチの ruleset と従来のブランチ保護から、有無・承認の数・merge queue の有無・最新のマージの要否・
        迂回の可否を読む（10 系の `release_case.read_rule_facts` と同じ値。#3672 の I10）。

        GitHub は両方を重ねて効かせるため両方を読んで重ねる（保護のある本番ブランチを「保護なし」の経路へ入れない）。
        規則も保護も無ければ `present` が偽。権限・ネットワークで読めなければ None（呼び手が止める）。`listed` は呼び手が
        すでに読んだ規則の一覧（`branch_rules`）で、渡せば読み直さない（同じ一覧を別の確かめにも使う呼び手が要求を 1 回減らす）。"""
        try:
            rules = list(listed) if listed is not None else self.branch_rules(branch)
            bypasses = []
            for rid in sorted({r["ruleset_id"] for r in rules if isinstance(r.get("ruleset_id"), int)}):
                got = self.rest("GET", f"/repos/{self.repo}/rulesets/{rid}")
                if not isinstance(got, dict):
                    return None
                bypasses.append(got.get("current_user_can_bypass"))
            classic = self._classic_facts(branch)
        except GitHubError:  # noqa: NDF401 ネットワーク: 読めない事実は None で返し、land が止める（比べずに入れない）
            return None
        return None if classic is None else merge_facts(rule_facts_of(rules, bypasses), classic)

    def _classic_facts(self, branch: str) -> Optional[RuleFacts]:
        """従来のブランチ保護の事実。保護が無ければ `present` が偽、有る（か有無を読めない）のに詳細を読めなければ None。
        先に読む権限で読める `branches/<b>` の `protection.enabled`（ruleset を含まない従来の保護だけの有無）を見て、
        偽なら保護の照会を省く（保護の照会は管理者でない利用者に 404 を返しうる）。"""
        path = branch_path(self.repo, branch)
        info = self.rest("GET", path)
        protection = info.get(PROTECTION) if isinstance(info, dict) else None
        if isinstance(protection, dict) and protection.get("enabled") is False:
            return NO_RULES
        try:
            got = self.rest("GET", f"{path}/protection")
        except GitHubError:  # noqa: NDF401 ネットワーク: 保護の詳細を読めなければ None（呼び手が止める）
            return None
        return classic_facts_of(got) if isinstance(got, dict) else None

    def count_issues(self, labels: Sequence[str] = (), state: str = "OPEN") -> int:
        """ラベルと状態の Issue（PR を除く）の件数を `totalCount` で数える。既定の件数の上限で切れない（#3393）。"""
        query = (
            "query($owner: String!, $name: String!, $labels: [String!], $states: [IssueState!]) {"
            " repository(owner: $owner, name: $name) { issues(labels: $labels, states: $states) { totalCount } } }"
        )
        repo = self.repository(query, github_pulls.issue_filter(labels, state))
        return int(repo["issues"]["totalCount"])

    def issue_numbers(self, labels: Sequence[str] = (), state: str = "OPEN") -> list[int]:
        """ラベルと状態の Issue（PR を除く）の番号をページ送りですべて読む（#3393）。

        読んだ件数が `totalCount` と合わなければ `GitHubError`。`github.list-pages` ページを超えたら途中で切らずに止まる。"""
        pages = _page_cap("github.list-pages")
        variables: dict[str, Any] = {**github_pulls.issue_filter(labels, state), "after": None}
        numbers: list[int] = []
        for _ in range(pages):
            conn = self.repository(github_pulls.ISSUE_PAGE, variables)["issues"]
            numbers.extend(int(n["number"]) for n in conn["nodes"])
            if not conn["pageInfo"]["hasNextPage"]:
                if len(numbers) != int(conn["totalCount"]):
                    raise GitHubError(f"Issue の番号を {len(numbers)} 件読んだが、totalCount は {conn['totalCount']} 件")
                return numbers
            variables["after"] = conn["pageInfo"]["endCursor"]
        raise _too_many_pages("Issue の一覧が", pages, "github.list-pages")

    def visibilities(self, repos: Iterable[str]) -> dict[str, str]:
        """リポジトリ（`<所有者>/<リポジトリ>`）ごとの公開範囲（`PUBLIC`・`PRIVATE`・`INTERNAL`）を 1 回のクエリで読む（3391-1）。

        読めない（無い・権限が無い）リポジトリは `UNKNOWN` で、公開でないとして扱う。`github.graphql-batch` 件ごとに 1 回。"""
        wanted = sorted({r for r in repos if "/" in r})
        out: dict[str, str] = {}
        for chunk in _batches(wanted):
            data = self.graphql(github_pulls.visibility_query(chunk), {})
            out.update({repo: github_pulls.visibility_of(data, i) for i, repo in enumerate(chunk)})
        return out

    def allowed_merge_methods(self, branch: str) -> list[str]:
        """基底のブランチ `branch` で許されたマージの方式（`github_merge.MERGE_METHODS` の並び。3378-2）。

        ruleset の PR の規則の `allowed_merge_methods` とリポジトリの設定の両方を読み、両方が許す方式だけを返す
        （ruleset は方式を絞るだけで、リポジトリの設定で無効にした方式を有効にしない）。ruleset に指定が無ければ設定だけで決める。
        設定の項目（`allow_squash_merge` など）は権限の足りないトークンでは応答に無い。無い項目の方式は許すかが
        不明なので候補に残し、要求を送って GitHub の拒否（405）に判定を任せる。項目があれば値が True の方式だけを許す。"""
        rules = self.rest("GET", f"/repos/{self.repo}/rules/branches/{quote(branch, safe='')}")
        named = github_merge.ruleset_merge_methods(rules if isinstance(rules, list) else [])
        if named == []:
            return []
        return github_merge.settings_merge_methods(self.rest("GET", f"/repos/{self.repo}"), named)

    def check_runs(self, sha: str) -> list[dict]:
        """コミットのチェックの生の一覧を `total_count` に届くまで読む（`github.check-runs` ページまで）。"""
        path = f"/repos/{self.repo}/commits/{sha}/check-runs"
        return self._counted_pages(path, _Counted("check_runs", "total_count", "github.check-runs", f"{sha} のチェックが"))

    def check_suite_status(self, suite_id: int) -> str:
        """check suite `suite_id` の状態（`completed`・`in_progress`・`queued` など。小文字）。Actions ではワークフローの実行の状態（#4403）。"""
        body = self.rest("GET", f"/repos/{self.repo}/check-suites/{int(suite_id)}")
        return text_of(body.get("status") if isinstance(body, dict) else "").lower()

    def statuses(self, sha: str) -> list[dict]:
        """コミットの commit status の全件（`GET /commits/<sha>/statuses`。書き手の `creator` を持つ。#3506）。"""
        return [s for s in self.pages(f"/repos/{self.repo}/commits/{sha}/statuses") if isinstance(s, dict)]

    def bot_app(self, login: str) -> Optional[int]:
        """GitHub App の bot（`<slug>[bot]`）が属するアプリの ID。bot でない・アプリが無ければ None（#3506）。"""
        slug = login.removesuffix(BOT_SUFFIX)
        if slug == login or not slug:
            return None
        try:
            got = self.rest("GET", f"/apps/{quote(slug, safe='')}")
        except GitHubError as exc:
            if exc.status == HTTPStatus.NOT_FOUND:
                return None
            raise
        app_id = got.get("id") if isinstance(got, dict) else None
        return app_id if isinstance(app_id, int) and not isinstance(app_id, bool) else None

    def job_log(self, job_id: int) -> str:
        """Actions のジョブのログの本文。"""
        body = self.rest("GET", f"/repos/{self.repo}/actions/jobs/{int(job_id)}/logs")
        return body if isinstance(body, str) else ""

    def job(self, job_id: int) -> dict:
        """Actions のジョブ（`GET /actions/jobs/<id>`。`run_id` を持つ）の本文。"""
        return self.rest("GET", f"/repos/{self.repo}/actions/jobs/{int(job_id)}")

    def workflow_run(self, run_id: int) -> dict:
        """ワークフローの実行（`GET /actions/runs/<id>`。`path` が `.github/workflows/<ファイル>@<ref>` の形）の本文。"""
        return self.rest("GET", f"/repos/{self.repo}/actions/runs/{int(run_id)}")

    def run_jobs(self, run_id: int) -> list[dict]:
        """実行 `run_id` のジョブ（`GET /actions/runs/<id>/jobs` の 1 ページ目）。"""
        body = self.rest("GET", f"/repos/{self.repo}/actions/runs/{int(run_id)}/jobs", params={"per_page": PER_PAGE})
        return list(body["jobs"]) if isinstance(body, dict) and isinstance(body.get("jobs"), list) else []

    def check_annotations(self, check_run_id: int) -> list[str]:
        """check run `check_run_id`（ジョブの ID と同じ）の注記の文（`GET /check-runs/<id>/annotations`）。"""
        body = self.rest("GET", f"/repos/{self.repo}/check-runs/{int(check_run_id)}/annotations", params={"per_page": PER_PAGE})
        return [r["message"] for r in (body if isinstance(body, list) else []) if isinstance(r, dict) and isinstance(r.get("message"), str)]

    def commit_workflow_runs(self, workflow: str, *, branch: str, head_sha: str) -> list[dict]:
        """workflow のファイル名 `workflow` の、ブランチ `branch` のコミット `head_sha` に対する、起動のイベントを問わない実行の
        一覧を読み切る（#4520。push の実行だけを 1 ページ読むのは `workflow_runs`）。"""
        path = f"/repos/{self.repo}/actions/workflows/{quote(workflow, safe='')}/runs"
        spec = _Counted("workflow_runs", "total_count", "github.list-pages", f"{workflow} の実行が")
        return self._counted_pages(path, spec, {"branch": branch, "head_sha": head_sha})

    def run_artifacts(self, run_id: int) -> list[dict]:
        """ワークフローの実行の成果物の一覧を `total_count` に届くまで読む（`github.list-pages` ページまで）。"""
        path = f"/repos/{self.repo}/actions/runs/{int(run_id)}/artifacts"
        return self._counted_pages(path, _Counted("artifacts", "total_count", "github.list-pages", f"実行 {run_id} の成果物が"))

    def artifact_zip(self, artifact_id: int) -> bytes:
        """成果物の ZIP の中身（302 の転送先の本文をバイト列のまま）。期限切れは状態 410 の `GitHubError`。

        `rest` は JSON でない本文を文字列にして ZIP を壊すため、応答の `content` を直に返す。"""
        path = f"/repos/{self.repo}/actions/artifacts/{int(artifact_id)}/zip"
        with _translating(f"GET {path}", gate=self.gate):
            resp = self.api.request("GET", path)
        return bytes(resp.content)

    def branch_file(self, base: str, path: str) -> FileAt:
        """ブランチ `base` のファイル `path` の本文と blob の oid を、応答のリポジトリ名と合わせて 1 回の GraphQL で読む（#4409 の決定 3）。

        同じ要求で token の利用者も読み、`viewer` が要求を増やさずに返せるよう残す。応答の `viewer` が空でも、空として残す
        （読めなかった結果を同じ実行の中で読み直さない）。"""
        return self.branch_file_with(base, path, {})[0]

    def branch_file_with(
        self, base: str, path: str, selections: dict[str, str], tolerate: Collection[str] = (), every_error: bool = False
    ) -> tuple[FileAt, dict[str, Any], list[Unread]]:
        """`branch_file` と同じ読み取りに、`repository` の下の選択 `selections`（名前 → 選択）を同じ要求で載せる。

        返すのは `branch_file` の値、`aliased` と同じ形の辞書（すべての名前をキーに持ち、読めなければ None）、読めなかった
        選択の `Unread` である。1 回の要求に載せる件数の上限（`github.graphql-batch`）には設定も 1 件と数え、最初の要求は設定と
        選択を上限−1 件まで載せる。最初の要求の失敗は `GitHubError` を送出する（設定を読めない）。残りの選択は `aliased_partial`
        で読み、失敗を送出しない（別の要求に載せた選択は読める見込みがあり、選択ごとに読めた・読めなかったを診断に残せる）。"""
        names = list(selections)
        first = names[: branch_file_room(0)]
        aliases = {github_pulls.alias(i): k for i, k in enumerate(first)}  # 別名 → 選択名
        chunk = {alias: selections[k] for alias, k in aliases.items()}
        body = " ".join(f"{alias}: {sel}" for alias, sel in chunk.items())
        variables = {**self._owner_name(), **github_merge.config_variables(base, path)}
        strict = {"every_error": True} if tolerate or every_error else {}  # 部分応答を使う・最終確認では NOT_FOUND も誤りとして受ける
        try:
            data = self.graphql(github_pulls.branch_file_query(body), variables, **strict)
        except GitHubError as exc:
            # `tolerate` の選択だけに誤りが返り、設定とほかの選択のキーが同じ応答にそろっていれば、その応答を使う（誤りが指した選択は None）
            told = {alias: k in tolerate for alias, k in aliases.items()}
            repo = github_merge.partial_or_raise(exc, [a for a, t in told.items() if t], [a for a, t in told.items() if not t])
            data = {**(exc.partial if isinstance(exc.partial, dict) else {}), "repository": repo}
        self._remember_viewer(data.get("viewer") if isinstance(data, dict) else None)
        repo = self._repository_of(data)
        out: dict[str, Any] = {k: repo[alias] if alias in repo else None for alias, k in aliases.items()}
        rest, unread = self.aliased_partial({k: selections[k] for k in names[len(first) :]})
        return github_merge.file_at(repo), {**out, **rest}, unread

    def _remember_viewer(self, node: Any) -> None:
        if self._viewer:
            return
        login = node.get("login") if isinstance(node, dict) else None
        self._viewer.append(Viewer(login if isinstance(login, str) else "", account_id_of(node)))

    def viewer(self) -> Viewer:
        """この token の利用者（1 回だけ読む。`branch_file` が読んでいれば、空だったときも要求を送らない）。

        GraphQL の `viewer` で読むので、GitHub App のインストールトークンと Actions の `GITHUB_TOKEN` ではボットを返す。
        読めなければアカウント ID が 0（呼び手は証跡を数えも書きもしない）。届かない・上限は投げ直す。"""
        if not self._viewer:
            try:
                data = self.graphql(github_pulls.VIEWER, {})
            except GitHubError as exc:
                if exc.recoverable:
                    raise
                data = {}
            self._remember_viewer(data.get("viewer") if isinstance(data, dict) else None)
        return self._viewer[0]

    def merge(
        self,
        number: int,
        expect_head: Optional[str] = None,
        method: Optional[str] = None,
        require_method: bool = False,
        jump: bool = False,
        expect: Optional[MergeExpect] = None,
    ) -> MergeOutcome:
        """PR をマージする。HEAD の食い違い・決めていない残リスクは要求を送らずに断り、拒否は種類で返す（SF4）。

        `expect_head` は完全か短い SHA（#2041）。要求には読んだ HEAD の完全な SHA を添え、その後に HEAD が
        動いていれば GitHub が断る。`method` は設定のマージの方式で、省けば基底のブランチで許された方式から選ぶ。
        許されていない方式は要求を送らずに断る（3378-2）。基底がマージキューを持てば、キューは自分の方式でマージする。
        `require_method` が真の呼び手（merge commit を必須とする本番へのマージ）だけ、キューの方式が `method` と
        違えばキューへ入れずに断る。偽なら（プランの merge ステップ。方式は自動で決めた既定値）キューの方式に従う。
        `jump` はキューへ入れるときに先頭へ入れる（版上げの PR。#3672 の決定 18）。
        `expect`（`ndf ci merge` の判定の値）があれば、PR を読み直さずに `expect.pull` で先の確認をし、要求を送る直前に
        マージ先・HEAD・設定の oid を照らす（#4409 の決定 8）。`expect.queue_only` なら REST のマージを送らず、キューへの追加だけを
        送る（キューの無いマージ先は `refused`。#4795）。`expect.guard` があれば保護を確かめてから送り、キューへ切り替えない（#4990）。"""
        refused = lambda exc: exc.status in github_merge.MERGE_REFUSED_STATUS  # noqa: E731
        queue_only = expect is not None and expect.queue_only
        no_queue = expect is not None and expect.guard is not None
        route = github_merge.MergeRoute(self._send_rest_merge, refused, "", require_method, jump, queue_only, no_queue=no_queue)
        return self._merge_with(number, expect_head, method, route, expect)

    def merge_onto(self, number: int, onto: github_merge.Onto) -> MergeOutcome:
        """`merge`（`onto.queue_only` なら `enqueue`）と同じ手順で、方式を必須にして送る。PR のマージ先が `onto.base` でなければ
        送らずに断る（`release-steps merge` が、承認した PR と戻す PR を、決めたマージ先へだけ入れる）。REST のマージとキューへの
        追加は、書き込みの順番を取った後・送る直前に PR を読み直して照らす（`github_queue.send_guarded`）。"""
        refused = lambda exc: exc.status in github_merge.MERGE_REFUSED_STATUS  # noqa: E731
        base, head = onto.base, onto.expect_head

        def send(n: int, held: Pull, chosen: str) -> str:
            merged = github_queue.merged_onto(self, n, base, head)
            sent = lambda hub: hub._send_rest_merge(n, held, chosen)  # noqa: E731
            return github_queue.send_guarded(self, n, github_queue.Destination(base, onto.recheck), head, sent, merged)

        # 呼び手が読んだ PR で先の確認をする（キューへの追加も、送る直前の照らし合わせが順番を取った後に PR を読み直すので、
        # ここで読み直さない）
        route = github_merge.MergeRoute(send, refused, "", True, onto.jump, onto.queue_only, base, onto.pull, onto.recheck)
        try:
            return self._merge_with(number, head, onto.method, route)
        except github_merge.NotSent as stopped:
            return stopped.outcome

    def enqueue(
        self, number: int, expect_head: Optional[str] = None, method: Optional[str] = None, require_method: bool = False, jump: bool = False
    ) -> MergeOutcome:
        """`merge` と同じ先の確認と方式の選択を通り、REST のマージを送らずにキューへの追加だけを送る（`release-steps merge` の本番の
        PR と、ベースブランチにキューがあるときの戻す PR。キューの無いマージ先は `refused`。#4795）。"""
        refused = lambda exc: exc.status in github_merge.MERGE_REFUSED_STATUS  # noqa: E731
        route = github_merge.MergeRoute(self._send_rest_merge, refused, "", require_method, jump, True)
        return self._merge_with(number, expect_head, method, route)

    def merge_as_admin(self, number: int, expect_head: str, method: Optional[str] = None) -> MergeOutcome:
        """PR を管理者の迂回でマージする（#3506 の決定 5）。`merge` と同じ先の確認を通り、GraphQL の `mergePullRequest` を
        読んだ HEAD（`expectedHeadOid`）を添えて打つ。断られたら PR を読み直して種類を返し、届かない・上限は投げ直す。"""
        return self._merge_with(
            number, expect_head, method, github_merge.MergeRoute(self._send_admin_merge, github_merge.refused_by_graphql, "管理者の迂回で")
        )

    def _send_rest_merge(self, number: int, pull: Pull, chosen: str) -> str:
        body = self.rest("PUT", f"/repos/{self.repo}/pulls/{number}/merge", {"sha": pull.head_sha, "merge_method": chosen})
        return text_of(body.get("sha")) if isinstance(body, dict) else ""

    def _send_admin_merge(self, number: int, pull: Pull, chosen: str) -> str:
        node = self.repository(github_merge.PULL_ID_QUERY, {"number": int(number)})["pullRequest"]
        variables = {"id": text_of(node["id"]), "head": pull.head_sha, "method": github_merge.GRAPHQL_MERGE_METHODS[chosen]}
        data = self.graphql(github_merge.ADMIN_MERGE_MUTATION, variables)
        payload = data.get("mergePullRequest")
        merged = payload.get("pullRequest") if isinstance(payload, dict) else None
        commit = merged.get("mergeCommit") if isinstance(merged, dict) else None
        return text_of(commit.get("oid")) if isinstance(commit, dict) else ""

    def _merge_with(
        self,
        number: int,
        expect_head: Optional[str],
        method: Optional[str],
        route: "github_merge.MergeRoute",
        expect: Optional[MergeExpect] = None,
    ) -> MergeOutcome:
        """`merge`・`merge_as_admin` の共通の手順。先の確認と方式の選択を通り、`route.send` で要求を打つ。`route.refused` が
        真とみなした誤りは PR を読み直して種類を返し、ほかは投げ直す（`route` の各項目は `github_merge.MergeRoute`）。
        `expect` か `route.held`（`merge_onto` の呼び手が読んだ PR）があれば最初の読み直しをやめる。"""
        dest = github_queue.Destination(route.base, route.recheck) if route.base is not None else None
        pull = expect.pull if expect is not None else route.held if route.held is not None else self.pull(number)
        # 照らすだけで終わる経路では方式を読まない。承認に結び付いた送り方は承認と呼び手の HEAD の両方で照らす（方式は送る直前に確かめる）
        guarded = expect if route.no_queue else None
        early = github_guarded_merge.first_stop(pull, number, expect_head, route.base, guarded)
        if early is not None:
            return early
        if guarded is not None:
            return github_guarded_merge.send(self, pull, method, route, guarded)
        allowed = self.allowed_merge_methods(pull.base_ref)
        chosen = github_merge.pick_merge_method(method, allowed)
        if chosen is None:
            return github_merge.method_refusal(pull, number, method, allowed)
        if expect is not None:
            variables = {"number": int(number), **github_merge.config_variables(expect.base, expect.config_path)}
            state, versions = self._verify_read(github_merge.verify_query, variables, expect)
            stop = self._verify_before_send(number, state, versions, expect)
            if stop is not None:
                return stop
        if route.queue_only:
            required = chosen if route.require_method else None
            return github_queue.enqueue_only(self, pull, required, route.jump, expect, dest)
        try:
            landed = route.send(number, pull, chosen)
        except GitHubError as exc:
            if not route.refused(exc):
                raise
            required = chosen if route.require_method else None
            queued = (
                self._enqueue(pull, required, route.jump, expect, dest) if exc.status == github_merge.MERGE_QUEUE_REFUSED_STATUS else None
            )
            if queued is not None:
                return queued
            return github_merge.refused_outcome(pull, self.pull(number), str(exc))
        return MergeOutcome(True, None, f"#{number} を {chosen} で{route.how}マージした", pull.head_sha, landed)

    def _enqueue(
        self,
        pull: Pull,
        method: Optional[str],
        jump: bool = False,
        expect: Optional[MergeExpect] = None,
        onto: Optional[github_queue.Destination] = None,
    ) -> Optional[MergeOutcome]:
        """直接のマージを 405 で断られたときだけ読む、キューへの追加（`github_queue.enqueue`。キューの無い基底は None）。"""
        return github_queue.enqueue(self, pull, method, jump, expect, onto)

    def _queue_state(self, pull: Pull, expect: Optional[MergeExpect]) -> tuple[dict[str, Any], int]:
        """マージキューの状態の問い合わせ。`expect` があれば確かめの項目を足して同じ 1 回で読む。並べたバージョンの件数を添えて返す（無ければ 0）。"""
        variables: dict[str, Any] = {"number": int(pull.number), "branch": pull.base_ref}
        if expect is None:
            return self.repository(github_merge.MERGE_QUEUE_STATE_QUERY, variables), 0
        variables.update(github_merge.config_variables(expect.base, expect.config_path))
        return self._verify_read(github_merge.queue_verify_query, variables, expect)

    def _verify_read(self, query_of: Callable[[str], str], variables: dict[str, Any], expect: MergeExpect) -> tuple[dict[str, Any], int]:
        """確かめの照会。`expect.before_verify` が返したコミットの設定の本文を同じ照会に並べる。並べたバージョンの本文だけに誤りが返り、確認に要る項目が
        同じ応答にそろっていれば、その応答を使う（読めないバージョンは None。打ち直さない）。それ以外の誤りは送出する（`github_queue.verified_or_leave`）。
        応答と並べたバージョンの件数を返す（`_verify_before_send` が同じ件数で照らす）。"""
        commits = expect.before_verify()
        count = len(commits)
        try:
            return self.repository(query_of(github_merge.versions_body(commits, expect.config_path)), variables, every_error=True), count
        except GitHubError as exc:
            return github_queue.verified_or_leave(self, exc, count, expect.release), count

    def _verify_before_send(self, number: int, repo: dict[str, Any], versions: int, expect: MergeExpect) -> Optional[MergeOutcome]:
        """確かめの応答 `repo`（並べたバージョンは `versions` 件。`_verify_read` の件数）を `github_merge.verify` で照らす。止めるとき（設定が変わり承認が要るようになった等）は、PR が
        マージキューにあれば外す（止めた PR をキューがマージしない。`github_queue.release_stopped`）。"""
        stop = github_merge.verify(number, github_merge.verified_of(repo, versions), expect, self.repo)
        node = repo.get("pullRequest")
        if stop is not None and github_merge.queued_node(node):
            github_queue.release_stopped(self, number, node, stop, expect.release)
        return stop

    def update_ref(self, branch: str, before: str, after: str) -> Optional[str]:
        """ブランチ `branch` を `before` から `after` へ進める（`github_queue.update_ref`。#4795）。"""
        return github_queue.update_ref(self, branch, before, after)

    def in_merge_queue(self, number: int) -> bool:
        """PR `number` が今マージキューに入っているか（キューが外したら偽）。"""
        return github_queue.in_queue(self, number)

    def dequeue(self, number: int, entry_at: Optional[str] = None, keep: Optional[Callable[[str, str], bool]] = None) -> Dequeued:
        """PR `number` をマージキューから外し、結果を返す（`github_queue.dequeue`。#4795）。`keep` があれば、外す前の照会で読んだ
        今のマージ先と HEAD を渡し、真なら外さない（`superseded`）。"""
        return github_queue.dequeue(self, number, entry_at, keep)
