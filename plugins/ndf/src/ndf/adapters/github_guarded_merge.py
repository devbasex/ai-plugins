"""承認に結び付いた通常のマージ（`MergeExpect.guard`）の送信（#4990。`GitHub._merge_with` が呼ぶ）。

方式を `guard.commit` に固定し、送信の記録（`record_send`）の後に `github_queue.send_guarded` で送る。マージの要求は
クライアントの再試行を使わずに 1 回打ち、書き込みの順番を取った後・送る直前に、試行ごとに次を確かめる（`_check_in_turn`）。

0. 書き込みの順番が送信のロックを持つか（同じマシンの並行の実行と確認・送信を重ねない）。ほかの書き込みが持っていて取れ
   なければ順番を放して取り直し、ロックのファイルを使えないなど待っても直らない失敗は、その理由で止める
1. 保護つきの照会の最初の応答。マージ済みなら、マージ先と HEAD を照らして送らずに返す（ここで終わる）
2. ブランチに適用される規則の一覧とブランチの GET（`_rule_view`。並行の 2 本）
3. 後続のページ（`_read_pages`。ページごとに `Pin` の値が先頭のページから動いていないかを確かめる）
4. 承認の再検査（`github_merge.verify`。`Rejudge.reading` で送り直さない接続で読む）
5. 保護の判定（`github_guard.protection_stop`）

要求が断られても、キューへは切り替えない（`_refused_result`）。照会に失敗しても、キューにある PR は外さない（この経路はキューへ
入れないので、キューの項目は別の実行のものである）。`GitHub` は引数で受け、`ndf.adapters.github` を読まない（輪を作らない）。
`github.py` は行数の上限に近いので、詳細設計書が `GitHub` のメソッドとした手順をこのファイルへ分けた。
"""

from __future__ import annotations

import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, NamedTuple, Optional

from ndf.adapters import git, github_guard, github_merge, github_queue, github_rules, write_gate
from ndf.adapters.github_limits import GitHubError
from ndf.adapters.github_merge import MergeExpect, MergeOutcome, MergeRoute, NotSent
from ndf.adapters.github_pulls import Pull, merge_commit_of, target_of, text_of
from ndf.contracts import limits


class _Bound(NamedTuple):
    """1 回の送信で変わらない値。`head` は承認した HEAD、`commits` は照会に並べる設定のバージョンのコミット。"""

    hub: Any
    pull: Pull
    expect: MergeExpect
    head: str
    variables: dict[str, Any]
    commits: tuple[str, ...]


def _stop(bound: _Bound, kind: str, reason: str) -> NotSent:
    return NotSent(MergeOutcome(False, kind, f"#{bound.pull.number} を送らない: {reason}", bound.head))


def first_stop(
    pull: Pull, number: int, expect_head: Optional[str], expect_base: Optional[str], expect: Optional[MergeExpect]
) -> Optional[MergeOutcome]:
    """`GitHub._merge_with` の先の確かめ。`expect`（承認に結び付いた送り方）が無ければ `github_merge.preflight` のまま。

    あれば送信の記録の前に、呼び手が HEAD `expect_head` を明示していれば承認した HEAD `expect.head` と同じかを先に確かめ、
    違えば送らずに断る（片方だけで照らすと、承認と PR が別の HEAD で一致したときにそのコミットが入る）。続けて、承認した
    マージ先と HEAD で `github_merge.preflight` を通す（マージ済みの PR も、承認したものと同じときだけ成功）。"""
    if expect is None:
        return github_merge.preflight(pull, number, expect_head, expect_base)
    if expect_head and not git.sha_matches(expect_head, expect.head):
        detail = f"#{number} の指定の HEAD {expect_head} が承認した HEAD {expect.head} と違う（どちらのコミットもマージしない）"
        return MergeOutcome(False, "refused", detail, pull.head_sha)
    return github_merge.preflight(pull, number, expect.head, expect.base)


def send(hub: Any, pull: Pull, method: Optional[str], route: MergeRoute, expect: MergeExpect) -> MergeOutcome:
    """`expect.guard` のある送り方でマージする。`method` が承認した方式 `guard.commit` と違うか、その方式をリポジトリの設定が
    許さなければ、記録を書く前に断る。送信の記録（`expect.record_send`）を書く手段が無ければ、照会も要求も送らずに止める
    （記録の無いマージを本番ブランチへ送らない）。規則が方式を絞るかは、送る直前に読む規則の一覧で `protection_stop` が
    確かめる（規則の一覧を事前と送る直前で 2 度読まない）。"""
    assert expect.guard is not None
    chosen = expect.guard.commit
    if method is not None and method != chosen:
        return github_merge.method_refusal(pull, pull.number, method, [chosen])
    if expect.record_send is None:
        detail = f"#{pull.number} を送らない: 送信の記録を書く手段が渡されていない（承認と送信を照らせる記録の無いマージは送らない）"
        return MergeOutcome(False, "unknown", detail, expect.head)
    allowed = github_merge.settings_merge_methods(hub.rest("GET", f"/repos/{hub.repo}"), None)
    if chosen not in allowed:
        return github_merge.method_refusal(pull, pull.number, chosen, allowed)
    stop = expect.record_send()
    if stop is not None:
        return stop
    variables = {"number": pull.number, **github_merge.config_variables(expect.base, expect.config_path)}
    bound = _Bound(hub, pull, expect, expect.head, variables, expect.before_verify())

    def request(sender: Any) -> str:
        return sender._send_rest_merge(pull.number, pull, chosen)

    dest = github_queue.Destination(expect.base, check=lambda reader: lambda: _check_in_turn(bound, reader))
    try:
        landed = github_queue.send_guarded(hub, pull.number, dest, bound.head, request, _settled_by_reread(bound))
    except NotSent as stopped:
        return stopped.outcome
    except GitHubError as exc:
        if not route.refused(exc):
            raise
        return _refused_result(bound, exc)
    return MergeOutcome(True, None, f"#{pull.number} を {chosen} でマージした", pull.head_sha, landed)


def _settled_by_reread(bound: _Bound) -> Callable[[], Optional[str]]:
    """結果の分からない要求の後の読み直し。承認したマージ先と HEAD でマージ済みなら、この要求がマージしたとは決めずに
    `ALREADY_SETTLED` を返して終える。別のマージ先か HEAD なら `merged_onto` が断る。マージされていなければ None（送り直す）。"""
    merged = github_queue.merged_onto(bound.hub, bound.pull.number, bound.expect.base, bound.head)

    def settled() -> Optional[str]:
        sha = merged()
        if sha is None:
            return None
        raise NotSent(_already(bound.pull.number, bound.pull.head_sha, sha, github_merge.ALREADY_SETTLED))

    return settled


def _already(number: int, head: str, merge_sha: str, route: str) -> MergeOutcome:
    return MergeOutcome(True, None, github_merge.already_merged(number), head, merge_sha, already=route)


def _merged_result(bound: _Bound, after: Pull, route: str) -> MergeOutcome:
    """マージ済みの PR `after` の結果。承認したマージ先と HEAD なら `route` の成功、違えば `preflight` の断り。"""
    early = github_merge.preflight(after, bound.pull.number, bound.head, bound.expect.base)
    if early is not None and not early.merged:
        return early
    return _already(bound.pull.number, after.head_sha, after.merge_sha, route)


def _check_in_turn(bound: _Bound, reader: Any) -> None:
    """書き込みの順番を取った後・送る直前の確かめ（モジュールの説明の順）。送らないときは `NotSent`、時間を置けば読める失敗は
    `GuardUnread`（`send_guarded` が順番を放してから取り直し、上限は呼び手へ返す）。

    書き込みの順番が送信のロックを取れずに進んだとき（I5）は、確かめも送信もしない。同じマシンの先行の実行がマージを確定する
    前に、後続が確認を通して要求を打たない。ほかの書き込みが持っていて待ちの上限（`github.write-send-lock`）に達したときだけ
    `GuardUnread` で順番を放して取り直し、ロックのファイルを使えないなど待っても直らない失敗は、その理由で `unknown` に止める。"""
    lock = write_gate.send_lock()
    if lock is not None and not lock.held:
        if lock.contended:
            busy = GitHubError(
                f"書き込みの送信のロックを取れない（同じマシンの先行の書き込みが終わっていない。{lock.reason}）", unreached=True
            )
            raise github_queue.GuardUnread(busy)
        raise _stop(bound, "unknown", f"書き込みの送信のロックを取れない（{lock.reason}）。ロックのファイルの権限と保存先を確かめる")
    try:
        _check(bound, reader)
    except GitHubError as exc:
        if exc.quota is not None or exc.retry_after is not None or github_queue.unsure_failure(exc):
            raise github_queue.GuardUnread(exc) from None
        raise _stop(bound, "unknown", f"送る直前の確かめを読めない（{exc}）") from None


def _check(bound: _Bound, reader: Any) -> None:
    number, expect = bound.pull.number, bound.expect
    assert expect.guard is not None
    repo = _first_guarded_read(bound, reader)
    node = repo.get("pullRequest")
    if not isinstance(node, dict) or not isinstance(node.get("merged"), bool):
        raise _stop(bound, "unknown", "PR がマージ済みかを読めない")
    if node["merged"]:
        base, head = target_of(node)
        merge_sha = text_of(merge_commit_of(node))
        after = bound.pull._replace(merged=True, base_ref=base, head_sha=head, merge_sha=merge_sha)
        raise NotSent(_merged_result(bound, after, github_merge.ALREADY_IN_TURN))
    view = _rule_view(reader, expect.base)
    _read_pages(bound, reader, repo)
    # 承認の再検査は、設定が同じでも試行ごとに必ず通し、送り直さない接続で読む
    reading = getattr(expect.rejudge, "reading", None)
    judged = expect._replace(always=True, rejudge=reading(reader) if reading is not None else expect.rejudge)
    stop = github_merge.verify(number, github_merge.verified_of(repo, len(bound.commits)), judged, bound.hub.repo)
    if stop is None:
        stop = github_guard.protection_stop(number, repo, view, expect.guard, time.time())
    if stop is not None:
        raise NotSent(stop)


def _first_guarded_read(bound: _Bound, reader: Any) -> dict[str, Any]:
    """保護つきの照会の最初の応答の `repository`。並べた設定のバージョンの本文だけの誤りは、読めた分を使う。"""
    count = len(bound.commits)
    query = github_guard.guarded_verify_query(github_merge.versions_body(bound.commits, bound.expect.config_path))
    try:
        return reader.repository(query, bound.variables, every_error=True)
    except GitHubError as exc:
        aliases = [github_merge.version_alias(i) for i in range(count)]
        return github_merge.partial_or_raise(exc, aliases, ("pullRequest", github_guard.PROTECTION))


def _rule_view(reader: Any, branch: str) -> github_guard.RuleView:
    """ブランチに適用される規則の一覧（全ページ）とブランチの GET を並行で読む。両方の終わりを待ってから扱いを決め、
    送り直しても読めない失敗があればそれを先に投げる。"""
    path = github_rules.branch_path(reader.repo, branch)
    with ThreadPoolExecutor(max_workers=2) as pool:
        rules = pool.submit(reader.branch_rules, branch)
        info = pool.submit(reader.rest, "GET", path)
    failed = [e for e in (rules.exception(), info.exception()) if e is not None]
    if failed:
        lasting = [e for e in failed if isinstance(e, GitHubError) and e.quota is None and not github_queue.unsure_failure(e)]
        raise (lasting or failed)[0]
    return github_guard.RuleView(tuple(rules.result()), info.result())


class _Pages(NamedTuple):
    """後続のページを持つ一覧 1 つ。`conn` は先頭のページの接続（`pageInfo` と `nodes`）で、読んだページを足していく。
    `read` はカーソルを受けて次のページの接続を返す。"""

    conn: dict
    read: Callable[[str], Any]


def _connection_cap() -> int:
    """一覧 1 つにつき読むページ数の上限。"""
    return int(limits.value("github.list-pages", "count"))


def _cursor_after(conn: Any) -> Optional[str]:
    """接続の次のページのカーソル。次のページが無ければ None、あるのにカーソルが無ければ空。"""
    if not github_guard.has_next_page(conn):
        return None
    return text_of(conn["pageInfo"].get("endCursor"))


def _read_pages(bound: _Bound, reader: Any, repo: dict[str, Any]) -> None:
    """check suite・check suite ごとの CheckRun・レビューの後続のページを読み、`repo` の一覧へ足す。ページごとに `Pin` の値が
    先頭のページと同じかを確かめ、動いていれば `TARGET_MOVED`。ページ数の上限を超えたら `unknown`。"""
    pin = github_guard.guard_pin(repo)
    if pin is None:
        raise _stop(bound, "unknown", "head・マージ先・本番ブランチの先頭・更新時刻のどれかを読めない")

    def paged(query: str, extra: Optional[dict] = None) -> tuple[dict, dict]:
        # 後続のページの照会は設定のファイル（`$path`）を読まないので渡さない
        variables = {k: v for k, v in bound.variables.items() if k != "path"}
        data = reader.graphql(query, {**reader._owner_name(), **variables, **(extra if extra is not None else {})}, every_error=True)
        page = reader._repository_of(data)
        now = github_guard.guard_pin(page)
        if now != pin:
            kind = github_merge.TARGET_MOVED if now is not None else "unknown"
            raise _stop(bound, kind, "ページを読む間に PR かマージ先が動いた（判定からやり直す）")
        return data, page

    cap = _connection_cap()

    def drain(pages: _Pages) -> list[_Pages]:
        """接続 1 件の続きのページを読み切り、読んだページで見つけた接続を見つけた順で返す。"""
        found: list[_Pages] = []
        for read in range(1, cap + 1):
            cursor = _cursor_after(pages.conn)
            if cursor is None:
                break
            if read == cap:
                over = reader.too_many_pages("チェックの結果かレビューが", cap, "github.list-pages")
                raise _stop(bound, "unknown", str(over))
            got = pages.read(cursor) if cursor else None
            readable = isinstance(got, dict) and isinstance(got.get("nodes"), list) and isinstance(got.get("pageInfo"), dict)
            if not readable or not isinstance(pages.conn.get("nodes"), list):
                raise _stop(bound, "unknown", "後続のページを読めない")
            found += _suite_connections(got["nodes"], paged)
            pages.conn["nodes"] += got["nodes"]
            pages.conn["pageInfo"] = got["pageInfo"]
        return found

    pending = _first_connections(repo, pin, paged)
    while pending:
        pending += drain(pending.pop(0))


Paged = Callable[..., tuple[dict, dict]]


def _first_connections(repo: dict[str, Any], pin: github_guard.Pin, paged: Paged) -> list[_Pages]:
    """先頭のページの応答にある、後続のページを持つ一覧。コミットの結果は先頭のページで読んだコミットを指定して読む。"""
    pull = repo["pullRequest"]
    commits = pull.get("commits")
    nodes = commits.get("nodes") if isinstance(commits, dict) else None
    head = nodes[-1].get("commit") if nodes and isinstance(nodes[-1], dict) else None
    found: list[_Pages] = []
    for oid, commit in ((pin.test_merge, pull.get("potentialMergeCommit")), (pin.head, head)):
        suites = commit.get("checkSuites") if isinstance(commit, dict) else None
        if not oid or not isinstance(suites, dict):
            continue
        found.append(_Pages(suites, _commit_reader(oid, paged)))
        found += _suite_connections(suites.get("nodes"), paged)
    reviews = pull.get("latestOpinionatedReviews")
    if isinstance(reviews, dict):
        found.append(
            _Pages(reviews, lambda cursor: paged(github_guard.reviews_query(cursor))[1]["pullRequest"].get("latestOpinionatedReviews"))
        )
    return found


def _commit_reader(oid: str, paged: Paged) -> Callable[[str], Any]:
    def read(cursor: str) -> Any:
        commit = paged(github_guard.commit_suites_query(oid, cursor))[1].get("object")
        return commit.get("checkSuites") if isinstance(commit, dict) else None

    return read


def _suite_connections(suites: Any, paged: Paged) -> list[_Pages]:
    """check suite の並びのうち、CheckRun の後続のページを持つもの。"""

    def reader_of(suite_id: str) -> Callable[[str], Any]:
        def read(cursor: str) -> Any:
            node = paged(github_guard.suite_runs_query(cursor), {"suite": suite_id})[0].get("node")
            return node.get("checkRuns") if isinstance(node, dict) else None

        return read

    rows = suites if isinstance(suites, list) else []
    return [
        _Pages(s["checkRuns"], reader_of(text_of(s.get("id"))))
        for s in rows
        if isinstance(s, dict) and _cursor_after(s.get("checkRuns")) is not None
    ]


def _refused_result(bound: _Bound, exc: GitHubError) -> MergeOutcome:
    """要求を断られた後の結果。PR を 1 回だけ読み、その応答で決める。別の実行が承認したとおりにマージしていれば
    `ALREADY_REJECTED` の成功、別のマージ先か HEAD でマージ済みなら断り。マージされていない 405 はキューの有無で分ける。"""
    after = bound.hub.pull(bound.pull.number)
    if after.merged:
        return _merged_result(bound, after, github_merge.ALREADY_REJECTED)
    if exc.status == github_merge.MERGE_QUEUE_REFUSED_STATUS:
        return _queue_refusal(bound, after, exc)
    return github_merge.refused_outcome(bound.pull, after, str(exc))


def _queue_refusal(bound: _Bound, after: Pull, exc: GitHubError) -> MergeOutcome:
    """405 の後にキューの状態を 1 回読み、マージ先にキューがあれば入れずに断る。無いか読めなければ今の拒否の分類。"""
    try:
        node = bound.hub._queue_state(bound.pull, None)[0].get("pullRequest")
    except GitHubError:  # 読めないキューは「あると確かめられない」とし、今の拒否の分類を返す
        node = None
    if isinstance(node, dict) and node.get("isMergeQueueEnabled") is True:
        detail = (
            f"#{bound.pull.number} のマージ先 {bound.pull.base_ref} には merge queue があるので、キューへ入れずに止める。"
            "merge.method を merge-queue に直して、承認し直してください"
        )
        return MergeOutcome(False, "refused", detail, after.head_sha)
    return github_merge.refused_outcome(bound.pull, after, str(exc))
