"""承認に結び付いた通常のマージの、送る直前の保護の判定（#4990 の決定 6。通信をしない部品）。

マージを打つアカウントが保護を迂回できても、必須チェックや必須レビューの未達の PR を送らないよう、送る直前に読み直した規則と
PR の値を突き合わせる。ここは GraphQL・REST の応答の dict を受けて判定するだけの純粋な関数で、照会と REST の読み取りと
マージの要求は `ndf.adapters.github_guarded_merge` が打つ。判定は「キューへ切り替えない」送り方（承認に結び付いた `direct` と保護のある `strict`）だけが使う。

- 照会の文（`guarded_verify_query` と、後続のページの `commit_suites_query`・`suite_runs_query`・`reviews_query`）。
  フラグの無い送り方の `github_merge.verify_query` は変えない
- 規則の種類による扱いと、ルールセット・従来の保護の重ね方（`required_rules`）、従来の保護の読み漏れ（`classic_hidden`）
- 読めない結果の一覧（`lists_unread`）・読み残したページ（`pages_left`。check suite ごとの CheckRun の次ページは `suite_runs_query` で読む）
- 評価する結果の選び方（`chosen_results`）・結果を読むコミット（`evaluated_results`）・名前の索引（`results_by_name`）・
  必須チェック 1 つの合否（`check_verdict`）
- 条件 1 の判定対象（`flagged_required`・`required_targets`。規則の必須チェックと、GitHub が PR ごとに必須と返すチェックの和）
- 条件 3 の必須レビュー（`review_verdict`）・条件 4 の下書きとマージの状態（`state_verdict`）・最新化を求める規則（`requires_up_to_date`）
- ページの間で値が動いていないかを確かめる値（`Pin`・`guard_pin`）と、止める順（`protection_stop`。決定 5 の本番の先頭と条件 5 → 1 → 3 → 4）

`github_merge.py` は行数の上限に近いので、詳細設計書がそこへ置くとした保護の判定を、このファイルへ分けた。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.adapters.github_merge import _REFUSAL_KINDS, MERGE_COMMIT, TARGET_MOVED, MergeOutcome, _verify_fields, ruleset_merge_methods
from ndf.adapters.github_pulls import CREATED_AT, DATABASE_ID, _oid_of, _time_of, graphql_string, target_of, text_of
from ndf.adapters.github_rules import (
    INTEGRATION_ID,
    PROTECTION,
    PULL_REQUEST_RULE,
    REQUIRED_RULE,
    REVIEW_COUNT,
    _review_count,
    rule_facts_of,
)

# 必須チェックの結果の有効期間（秒）。GitHub は 7 日より前に完了した結果を必須チェックの合格に数えない
CHECK_TTL = 7 * 24 * 3600
# NDF が確かめる規則の種類と、PR のマージに関わらない種類（REST の `type` の表記）。どちらにも無い種類は確かめられない
LINEAR_RULE = "required_linear_history"
CHECKED_KINDS = frozenset({REQUIRED_RULE, PULL_REQUEST_RULE, LINEAR_RULE})
IGNORED_KINDS = frozenset({"creation", "deletion", "non_fast_forward", "branch_name_pattern", "tag_name_pattern"})
# 合格とする CheckRun の結論と、実行中とみなす状態（CheckRun の `status`・StatusContext の `state`）
PASSING_CONCLUSIONS = frozenset({"SUCCESS", "NEUTRAL", "SKIPPED"})
_RUNNING = frozenset({"QUEUED", "IN_PROGRESS", "WAITING", "REQUESTED", "PENDING", "EXPECTED"})
# GitHub が必須チェックに数える、ワークフローの実行を起動したイベント。イベントの `pull_request` は規則の種類と綴りが同じなので、
# 文字列を 1 か所（`PULL_REQUEST_RULE`）に持つ
ELIGIBLE_EVENTS = frozenset({"push", PULL_REQUEST_RULE, "pull_request_review", "pull_request_target", "deployment", "deployment_status"})
# NDF が満たしたと確かめられない規則で止めるときの案内
QUEUE_GUIDE = "merge.method を merge-queue にするか、merge.actor: human にしてください"
# `direct` なのにマージ先の規則が最新化を求めるときの案内。`strict` なら NDF が最新化を確かめられるので、キューへは案内しない。
# 初回の検査（`ci_plan.method_check`）と送る直前の確かめ（`protection_stop`）が同じ 1 つを使う
STRICT_GUIDE = "マージ先の規則が最新化を求めるので、merge.method を strict にしてください"
CHECK_RUN, STATUS = "check_run", "status"

# ルールセットの `pull_request` の項目のうち、承認の数より細かいレビューの条件にしない項目。表に無い項目が真か空でない値なら細かい条件。
# `dismiss_stale_reviews_on_push` は、GitHub が取り消した承認を最新のレビューで `DISMISSED` にするので、承認の数で確かめられる
_PLAIN_REVIEW_KEYS = frozenset({REVIEW_COUNT, "allowed_merge_methods", "dismiss_stale_reviews_on_push"})
# 従来の保護の、NDF が満たしたと確かめられない項目（照会の名前 → ブランチの GET の名前）
_CLASSIC_UNVERIFIABLE = {
    "requiresDeployments": "required_deployments",
    "requiresCommitSignatures": "required_signatures",
    "requiresConversationResolution": "required_conversation_resolution",
    "restrictsPushes": "restrictions",
    "lockBranch": "lock_branch",
}
# 従来の保護の細かいレビューの条件（照会の名前 → ブランチの GET の `required_pull_request_reviews` の名前）
_CLASSIC_FINE = {"requiresCodeOwnerReviews": "require_code_owner_reviews", "requireLastPushApproval": "require_last_push_approval"}


class Guard(NamedTuple):
    """保護の判定に使う承認側の値。`commit` は承認した方式（実際に送る方式でもある）、`strict` は入れ方が `strict` か、
    `base_tip` は最新化を確かめた本番ブランチの先頭。"""

    commit: str
    strict: bool
    base_tip: str


class RuleView(NamedTuple):
    """書き込みの順番を取った後に REST で読んだ、ブランチに適用される規則の一覧（`rules/branches/<branch>`。規則ごとの `type`・
    `parameters`・適用元をそのまま持つ）と、ブランチの GET の応答（`branches/<branch>`）。"""

    rules: tuple[dict, ...]
    branch: dict


class RequiredCheck(NamedTuple):
    """必須チェック 1 つ。`app_id` は送り手の GitHub App（None なら送り手を問わない）。"""

    context: str
    app_id: Optional[int]


class Required(NamedTuple):
    """読み直した規則を、NDF が確かめる形へまとめたもの。`checks` は規則に載る必須チェックだけ（PR ごとに GitHub が必須と返す
    チェックは `required_targets` で足す）。`approvals` は必須の承認の数（レビューの規則が無ければ None）、`fine` は承認の数より
    細かいレビューの条件の名前、`linear` は直線の履歴を求めるか、`methods` はどの規則も許すマージの方式（指定が無ければ None）、
    `unverifiable` は NDF が満たしたと確かめられない規則の名前。"""

    checks: tuple[RequiredCheck, ...]
    approvals: Optional[int]
    fine: tuple[str, ...]
    linear: bool
    methods: Optional[tuple[str, ...]]
    unverifiable: tuple[str, ...]


NOTHING_REQUIRED = Required((), None, (), False, None, ())


class CheckResult(NamedTuple):
    """評価に使う結果 1 つ。`kind` は `check_run` か `status`、`state` は CheckRun なら完了した結論か未完了の状態、StatusContext
    なら状態（読めなければ空）。`at` は結果の時刻（epoch 秒。読めなければ None）、`required` は GitHub が返した `isRequired` の値。"""

    name: str
    kind: str
    app_id: Optional[int]
    state: str
    at: Optional[float]
    required: bool


class PageCursors(NamedTuple):
    """保護つきの照会の後続のページのカーソル（無ければ先頭から読む）。"""

    merge_suites: Optional[str] = None
    head_suites: Optional[str] = None
    reviews: Optional[str] = None


_PROTECTION_FIELDS = (
    "requiresStatusChecks requiresStrictStatusChecks requiredStatusChecks { context app { databaseId } }"
    " requiresApprovingReviews requiredApprovingReviewCount requiresCodeOwnerReviews requireLastPushApproval"
    " requiresLinearHistory requiresDeployments requiresCommitSignatures requiresConversationResolution restrictsPushes lockBranch"
)


def _cursor_arg(cursor: Optional[str]) -> str:
    return f", after: {graphql_string(cursor)}" if cursor else ""


_RUN_FIELDS = "databaseId name status conclusion completedAt isRequired(pullRequestNumber: $number)"


def _runs_conn(cursor: Optional[str]) -> str:
    return (
        f"checkRuns(first: 100{_cursor_arg(cursor)}, filterBy: {{checkType: ALL}})"
        f" {{ pageInfo {{ hasNextPage endCursor }} nodes {{ {_RUN_FIELDS} }} }}"
    )


# `Pin`（`guard_pin`）の 5 つの値のうち、PR の節点とマージ先の ref から読む項目。後続のページの照会はどれもこれを並べる
_PIN_PULL = "baseRefName headRefOid updatedAt potentialMergeCommit { oid }"
_PIN_REF = "protection: ref(qualifiedName: $ref) { target { oid } }"
_PAGE_VARIABLES = "$owner: String!, $name: String!, $number: Int!, $ref: String!"


def _page_query(variables: str, root: str = "", pull: str = "", repository: str = "") -> str:
    """後続のページの照会。`Pin` の値を同じ応答に並べる。`root` は最上位に、`pull`・`repository` は PR と `repository` の下に足す。"""
    pinned = f"pullRequest(number: $number) {{ {_PIN_PULL}{pull} }} {_PIN_REF}{repository}"
    return f"query({variables}) {{ {root}repository(owner: $owner, name: $name) {{ {pinned} }} }}"


def suite_runs_query(after: str) -> str:
    """1 つの check suite の CheckRun の後続のページを読む照会。変数は `$suite`（check suite の `id`）・`$owner`・`$name`・
    `$number`（PR の番号）・`$ref`。
    コミットの照会は suite ごとの CheckRun の先頭のページしか読めないので、`checkRuns` の `hasNextPage` が真の suite はこれで続きを読む。"""
    root = "node(id: $suite) { ... on CheckSuite { " + _runs_conn(after) + " } } "
    return _page_query(f"$suite: ID!, {_PAGE_VARIABLES}", root=root)


def commit_suites_query(oid: str, after: str) -> str:
    """コミット `oid` の check suite の後続のページを読む照会（応答の `repository.object`）。先頭のページで読んだコミットを指定し、
    後で動いた head やテストマージコミットの結果を混ぜない。コミットステータスは先頭のページで全件を読んだ値を使うので、ここでは
    check suite だけを選ぶ（ページごとにステータスと `isRequired` を読み直さない）。"""
    commit = f" object(oid: {graphql_string(oid)}) {{ ... on Commit {{ oid {_suites_conn(after)} }} }}"
    return _page_query(_PAGE_VARIABLES, repository=commit)


def reviews_query(after: str) -> str:
    """最新のレビューの後続のページを読む照会（応答の `repository.pullRequest.latestOpinionatedReviews`）。"""
    return _page_query(_PAGE_VARIABLES, pull=f" {_reviews_conn(after)}")


def _suites_conn(cursor: Optional[str]) -> str:
    """1 つのコミットの check suite（suite ごとの CheckRun の先頭のページを含む）の 1 ページを読む選択。"""
    suite = f"id databaseId createdAt app {{ databaseId }} workflowRun {{ event workflow {{ databaseId }} }} {_runs_conn(None)}"
    return f"checkSuites(first: 100{_cursor_arg(cursor)}) {{ pageInfo {{ hasNextPage endCursor }} nodes {{ {suite} }} }}"


def _commit_checks(cursor: Optional[str]) -> str:
    """1 つのコミットのチェックの結果（check suite ごとの CheckRun と、コミットステータス）を読む選択。"""
    return f"oid {_suites_conn(cursor)} status {{ contexts {{ context state createdAt isRequired(pullRequestNumber: $number) }} }}"


def _reviews_conn(cursor: Optional[str]) -> str:
    return (
        f"latestOpinionatedReviews(first: 100, writersOnly: true{_cursor_arg(cursor)})"
        " { pageInfo { hasNextPage endCursor } nodes { state author { login } } }"
    )


def guarded_verify_query(body: str = "", after: PageCursors = PageCursors()) -> str:
    """承認に結び付いた通常のマージの、送る直前の確かめの照会。`verify_query` の項目に、従来の保護の細目（別名 `protection`）・
    テストマージコミットと head のチェックの結果（`isRequired` と check suite の起動イベントを含む）・レビュー・下書き・マージの
    状態・更新時刻・マージ済みかを並べる。フラグの無い送り方の照会（`verify_query`）は変えない。"""
    pull = (
        "pullRequest(number: $number) { isDraft mergeStateStatus reviewDecision updatedAt merged mergeCommit { oid }"
        f" potentialMergeCommit {{ {_commit_checks(after.merge_suites)} }}"
        f" commits(last: 1) {{ nodes {{ commit {{ {_commit_checks(after.head_suites)} }} }} }}"
        f" {_reviews_conn(after.reviews)} }}"
    )
    protection = f"protection: ref(qualifiedName: $ref) {{ target {{ oid }} branchProtectionRule {{ {_PROTECTION_FIELDS} }} }}"
    return (
        "query($owner: String!, $name: String!, $number: Int!, $ref: String!, $path: String!) { repository(owner: $owner, name: $name) { "
        + _verify_fields(body)
        + f" {pull} {protection} }} }}"
    )


def _whole(value: Any) -> Optional[int]:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _id_order(node: dict) -> int:
    """並べ替えに使う `databaseId`（読めなければ -1。読めた ID より前に並ぶ）。"""
    got = _whole(node.get(DATABASE_ID))
    return got if got is not None else -1


def _sender(value: Any) -> Optional[int]:
    """送り手の App の ID。値なし・0 以下（REST の「どの送り手でもよい」）は送り手を問わない（None）。"""
    got = _whole(value)
    return got if got is not None and got > 0 else None


def _app_id(node: dict) -> Optional[int]:
    app = node.get("app")
    return _sender(app.get(DATABASE_ID)) if isinstance(app, dict) else None


def _seconds_of(value: Any) -> Optional[float]:
    got = _time_of(value)
    return got.timestamp() if got is not None else None


def _dicts(value: Any) -> list[dict]:
    """辞書の並び（並びでなければ空。辞書でない要素は除く）。"""
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _node_list(conn: Any) -> list[dict]:
    return _dicts(conn.get("nodes")) if isinstance(conn, dict) else []


def _protection_of(repo: dict) -> tuple[bool, Optional[dict]]:
    """照会の応答の従来の保護の細目。読めたか（別名 `protection` が辞書か）と、`branchProtectionRule`（無ければ None）。"""
    ref = repo.get(PROTECTION)
    if not isinstance(ref, dict):
        return False, None
    rule = ref.get("branchProtectionRule")
    return True, rule if isinstance(rule, dict) else None


def _classic_get(view: RuleView) -> dict:
    """ブランチの GET の、有効な従来の保護（`protection.enabled` が真のときだけ。ほかは空）。"""
    protection = view.branch.get(PROTECTION) if isinstance(view.branch, dict) else None
    return protection if isinstance(protection, dict) and protection.get("enabled") is True else {}


class GetChecks(NamedTuple):
    """ブランチの GET の `required_status_checks` を 1 回読んだ結果。`checks` は必須チェック（`checks` の行を先にし、`contexts`
    だけの名前を送り手を問わずに足す）。`any_sender` は `checks` の行で送り手を問わないと明示した名前（`app_id` が -1 などの
    0 以下か値なし）。`contexts` だけに載る名前は、送り手の指定を返していないだけなので含めない。"""

    checks: tuple[RequiredCheck, ...]
    any_sender: frozenset[str]


def _get_checks(protection: dict) -> GetChecks:
    """ブランチの GET の `required_status_checks` の必須チェックと、送り手を問わないと明示した名前を一緒に読む。"""
    rsc = protection.get(REQUIRED_RULE)
    if not isinstance(rsc, dict):
        return GetChecks((), frozenset())
    found = [RequiredCheck(c["context"], _sender(c.get("app_id"))) for c in _dicts(rsc.get("checks")) if isinstance(c.get("context"), str)]
    named = {c.context for c in found}
    contexts = rsc.get("contexts")
    added = [RequiredCheck(n, None) for n in (contexts if isinstance(contexts, list) else []) if isinstance(n, str) and n not in named]
    return GetChecks(tuple(found + added), frozenset(c.context for c in found if c.app_id is None))


def _query_checks(rule: dict) -> Optional[list[RequiredCheck]]:
    """照会の `branchProtectionRule` の必須チェック（`requiresStatusChecks` が真のときだけ）。真なのに一覧を読めなければ None。"""
    if not rule.get("requiresStatusChecks"):
        return []
    rows = rule.get("requiredStatusChecks")
    if not isinstance(rows, list) or not all(isinstance(r, dict) and isinstance(r.get("context"), str) for r in rows):
        return None
    return [RequiredCheck(r["context"], _app_id(r)) for r in rows]


def _classic_checks(checks: Iterable[RequiredCheck], any_sender: frozenset[str]) -> tuple[RequiredCheck, ...]:
    """従来の保護の照会とブランチの GET の必須チェックを名前で突き合わせる。同じ名前で片方だけが送り手を指定していれば、その指定の
    1 件にまとめる（GET が `contexts` だけを返し、送り手の指定を省いただけの場合）。GET が送り手を問わないと明示した名前
    （`any_sender`）はまとめず、送り手を問わない条件と App の条件の両方を残す（食い違いは `classic_hidden` が理由を返す）。"""
    checks = list(checks)
    named = {c.context for c in checks if c.app_id is not None}
    return tuple(dict.fromkeys(c for c in checks if c.app_id is not None or c.context not in named or c.context in any_sender))


def _enabled(value: Any) -> bool:
    """ブランチの GET の項目が有効か（`{"enabled": 真偽}` の形はその値、ほかの辞書（`restrictions` など）と真の値は有効）。"""
    if isinstance(value, dict):
        return "enabled" not in value or value["enabled"] is True
    return bool(value)


def _ruleset_part(rules: Sequence[dict]) -> Optional[Required]:
    """ルールセットの規則を、決定 6 の「規則の種類による扱い」で分ける。必須チェックを読めなければ None。"""
    checks: list[RequiredCheck] = []
    counts: list[int] = []
    fine: list[str] = []
    other: list[str] = []
    for rule in rules:
        kind, params = rule.get("type"), rule.get("parameters")
        params = params if isinstance(params, dict) else {}
        if kind == REQUIRED_RULE:
            rows = params.get(REQUIRED_RULE)
            if not isinstance(rows, list) or not all(isinstance(r, dict) and isinstance(r.get("context"), str) for r in rows):
                return None
            checks += [RequiredCheck(r["context"], _sender(r.get(INTEGRATION_ID))) for r in rows]
        elif kind == PULL_REQUEST_RULE:
            counts.append(_review_count(params))
            fine += [k for k, v in params.items() if k not in _PLAIN_REVIEW_KEYS and v not in (False, None, 0, "", [], {})]
        elif kind != LINEAR_RULE:
            other.append(str(kind))
    unverifiable = tuple(k for k in other if k not in IGNORED_KINDS)
    linear = any(r.get("type") == LINEAR_RULE for r in rules)
    methods = ruleset_merge_methods(r for r in rules if isinstance(r.get("parameters"), dict))
    return Required(tuple(checks), max(counts) if counts else None, tuple(fine), linear, _tuple_or_none(methods), unverifiable)


def _tuple_or_none(methods: Optional[list[str]]) -> Optional[tuple[str, ...]]:
    return tuple(methods) if methods is not None else None


def _query_part(rule: dict) -> Optional[Required]:
    """照会の `branchProtectionRule` の条件。必須チェックの一覧を読めなければ None。"""
    checks = _query_checks(rule)
    if checks is None:
        return None
    count = _whole(rule.get("requiredApprovingReviewCount"))
    approvals = (count if count is not None else 0) if rule.get("requiresApprovingReviews") else None
    fine = tuple(name for name in _CLASSIC_FINE if rule.get(name))
    unverifiable = tuple(name for name in _CLASSIC_UNVERIFIABLE if rule.get(name))
    return Required(tuple(checks), approvals, fine, bool(rule.get("requiresLinearHistory")), None, unverifiable)


def _get_part(protection: dict, checks: tuple[RequiredCheck, ...]) -> Required:
    """ブランチの GET の有効な従来の保護の条件。GET が返さない項目（権限で省かれた項目）は条件にしない（照会の値だけを使う）。"""
    reviews = protection.get("required_pull_request_reviews")
    reviews = reviews if isinstance(reviews, dict) else None
    approvals = _review_count(reviews) if reviews is not None else None
    fine = tuple(name for name, key in _CLASSIC_FINE.items() if reviews is not None and reviews.get(key))
    unverifiable = tuple(name for name, key in _CLASSIC_UNVERIFIABLE.items() if _enabled(protection.get(key)))
    return Required(checks, approvals, fine, _enabled(protection.get(LINEAR_RULE)), None, unverifiable)


def _stricter(parts: Iterable[Required], methods: Optional[tuple[str, ...]]) -> Required:
    """条件を項目ごとに厳しい方へ重ねる。必須チェック・細かい条件・確かめられない規則は合わせ、承認の数は最大、直線の履歴はどれかが真なら真。"""
    parts = list(parts)
    counts = [p.approvals for p in parts if p.approvals is not None]
    return Required(
        tuple(dict.fromkeys(c for p in parts for c in p.checks)),
        max(counts) if counts else None,
        tuple(dict.fromkeys(f for p in parts for f in p.fine)),
        any(p.linear for p in parts),
        methods,
        tuple(dict.fromkeys(u for p in parts for u in p.unverifiable)),
    )


def required_rules(view: RuleView, repo: dict) -> Optional[Required]:
    """ルールセットの規則（`view.rules`。REST の表記のまま）と従来の保護（照会の `branchProtectionRule` とブランチの GET の
    `protection` を項目ごとに厳しい方へ重ねたもの）を、決定 6 の「規則の種類による扱い」で分ける。同じ種類の規則が適用元ごとに
    複数あれば、必須チェックはすべて足し、承認の数は最大、細かい条件はどれかが真なら真、方式はどの規則も許すものだけにする。
    従来の保護の必須チェックは、照会と GET を名前で突き合わせて 1 件にまとめる（`_classic_checks`）。読めなければ None。詳細設計書の `required_of`（同じ名前の関数が `contracts.review_gaps` にあるので名前を変えた）。"""
    readable, rule = _protection_of(repo)
    if not readable or not isinstance(view.branch, dict) or not all(isinstance(r, dict) for r in view.rules):
        return None
    ruleset = _ruleset_part(view.rules)
    if ruleset is None:
        return None
    query = _query_part(rule) if rule is not None else NOTHING_REQUIRED
    if query is None:
        return None
    get = _classic_get(view)
    rows = _get_checks(get) if get else GetChecks((), frozenset())
    got = _get_part(get, rows.checks) if get else NOTHING_REQUIRED
    classic = query._replace(checks=_classic_checks(query.checks + got.checks, rows.any_sender))
    return _stricter((ruleset, classic, got._replace(checks=())), ruleset.methods)


def classic_hidden(view: RuleView, repo: dict) -> Optional[str]:
    """従来の保護を照会で読めていないと見なす理由の文（無ければ None）。次のどれかに当たれば理由を返す。
    ブランチの GET が有効な保護を返すのに照会の `branchProtectionRule` が値なし。照会が必須チェックを求めるのにその一覧を読めない。
    GET の必須チェックが照会に無い。GET が送り手を指定した必須チェックの照会の `app` が値なしか違う。GET が `checks` で送り手を
    問わないと明示した必須チェックに、照会が App を指定している。`protected` が真なのに従来の保護もルールセットの規則も無い。
    ルールセットは `view.rules` を基準にし、ここでは見ない。"""
    get = _classic_get(view)
    _, rule = _protection_of(repo)
    if get and rule is None:
        return "ブランチの GET は従来の保護を返すが、照会の branchProtectionRule が値なし"
    queried = _query_checks(rule) if rule is not None else []
    if queried is None:
        return "照会の branchProtectionRule は必須チェックを求めるが、その一覧を読めない"
    if get and rule is not None:
        apps = {c.context: c.app_id for c in queried}
        got = _get_checks(get)
        for check in got.checks:
            if check.context not in apps:
                return f"ブランチの GET の必須チェック {check.context} が照会の branchProtectionRule に無い"
            if check.app_id is not None and apps[check.context] != check.app_id:
                return f"ブランチの GET の必須チェック {check.context} の送り手 {check.app_id} が照会では {apps[check.context]}"
        for name in sorted(got.any_sender):
            if apps.get(name) is not None:
                return f"ブランチの GET は必須チェック {name} の送り手を問わないと返すが、照会では App {apps[name]} を指定している"
    if isinstance(view.branch, dict) and view.branch.get("protected") is True and not get and not view.rules:
        return "ブランチは保護されているが、従来の保護もルールセットの規則も読めない"
    return None


def _run_state(run: dict) -> str:
    status = run.get("status")
    value = run.get("conclusion") if status == "COMPLETED" else status
    return value if isinstance(value, str) else ""


def _runs_of(suite: dict) -> list[dict]:
    return _node_list(suite.get("checkRuns"))


def _suites_of(commit: dict) -> list[dict]:
    return _node_list(commit.get("checkSuites"))


def _contexts_of(commit: dict) -> list[dict]:
    status = commit.get("status")
    return _dicts(status.get("contexts")) if isinstance(status, dict) else []


def _run_result(run: dict, app: Optional[int]) -> CheckResult:
    return CheckResult(
        text_of(run.get("name")), CHECK_RUN, app, _run_state(run), _seconds_of(run.get("completedAt")), run.get("isRequired") is True
    )


def _context_result(ctx: dict) -> CheckResult:
    state = ctx.get("state")
    state = state if isinstance(state, str) else ""
    return CheckResult(text_of(ctx.get("context")), STATUS, None, state, _seconds_of(ctx.get(CREATED_AT)), ctx.get("isRequired") is True)


def _latest_results(keyed: Iterable[tuple[Optional[int], int, dict]]) -> list[CheckResult]:
    """（送り手の App、まとめる範囲、CheckRun）の並びを、App・範囲・名前の組ごとに `databaseId` が最大（最後に作られた）の結果
    1 つにする。組に 2 つ以上の CheckRun があり、`databaseId` を読めないものがあれば、新旧を決められないので、状態を読めない結果
    （`state` が空）にする。古い成功を残すと、ID の無い新しい失敗を見落とすためである。"""
    groups: dict[tuple[Optional[int], int, str], list[dict]] = {}
    for app, scope, run in keyed:
        groups.setdefault((app, scope, text_of(run.get("name"))), []).append(run)
    results = []
    for (app, _, _), runs in groups.items():
        if len(runs) > 1 and any(_whole(r.get(DATABASE_ID)) is None for r in runs):
            results.append(_run_result(runs[-1], app)._replace(state=""))
        else:
            results.append(_run_result(max(runs, key=_id_order), app))
    return results


def _suite_order(suite: dict) -> tuple[float, int]:
    at = _seconds_of(suite.get(CREATED_AT))
    return (at if at is not None else 0.0, _id_order(suite))


def _workflow_id(suite: dict) -> Optional[int]:
    workflow = suite["workflowRun"].get("workflow")
    return _whole(workflow.get(DATABASE_ID)) if isinstance(workflow, dict) else None


def _listed(conn: Any, key: str = "nodes") -> bool:
    """辞書 `conn` の `key` の値が、辞書だけの一覧として読めたか。"""
    rows = conn.get(key) if isinstance(conn, dict) else None
    return isinstance(rows, list) and all(isinstance(r, dict) for r in rows)


def lists_unread(commit: Any) -> Optional[str]:
    """コミットのチェックの結果の一覧を読めなければ理由の文（読めれば None）。コミット・check suite の一覧・check suite ごとの
    `checkRuns` が一覧の形で返らないと、結果が無いのか取得できなかったのかを区別できないので、空の一覧とみなさず読めないとする。
    コミットステータスは 1 つも無いと `status` が明示的な null で返るので空の一覧とし、`status` の欄そのものが欠けているか、
    `status` があって `contexts` を読めなければ読めないとする。"""
    if not isinstance(commit, dict):
        return "コミットが無い"
    if not _listed(commit.get("checkSuites")):
        return "check suite の一覧が無い"
    for suite in commit["checkSuites"]["nodes"]:
        if not _listed(suite.get("checkRuns")):
            return f"check suite {text_of(suite.get('id'))} の CheckRun の一覧が無い"
    if "status" not in commit:
        return "コミットステータスの欄が無い"
    status = commit["status"]
    if status is not None and not _listed(status, "contexts"):
        return "コミットステータスの一覧が無い"
    return None


def pages_left(commit: dict) -> Optional[str]:
    """コミットの結果に読み残したページがあれば理由の文（無ければ None）。check suite の一覧の `hasNextPage` が真か、check suite の
    どれかの `checkRuns` の `hasNextPage` が真。読み残しがあると、後のページの失敗・再実行・`isRequired` を判定から漏らすので、
    `chosen_results`・`flagged_required` で判定するのは None のコミットだけにする（続きは `suite_runs_query` で読む）。"""
    conn = commit.get("checkSuites")
    if isinstance(conn, dict) and isinstance(conn.get("pageInfo"), dict) and conn["pageInfo"].get("hasNextPage") is True:
        return "check suite の一覧に読み残したページがある"
    for suite in _suites_of(commit):
        runs = suite.get("checkRuns")
        if isinstance(runs, dict) and isinstance(runs.get("pageInfo"), dict) and runs["pageInfo"].get("hasNextPage") is True:
            return f"check suite {text_of(suite.get('id'))} の CheckRun に読み残したページがある"
    return None


def chosen_results(commit: dict) -> list[CheckResult]:
    """1 つのコミットの結果から、決定 6 の「評価する結果の選び方」で評価する結果だけを残す。GitHub Actions の check suite は
    ワークフローごとに最新の 1 つ（作成の時刻、同じなら `databaseId` が最大）だけを選び、起動イベントが適格なときだけその
    CheckRun を名前ごとに最新の 1 つ残す。外部の App の CheckRun は check suite で絞らず、App と名前の組ごとに最新を残す。
    コミットステータスは GitHub が名前ごとに最新を返すのでそのまま使う。ワークフローを読めない Actions の check suite の結果は、
    状態を読めない結果（`state` が空）として残す（合格に数えず、読めないとして止める）。読み残したページの無いコミット
    （`pages_left` が None）だけを渡す。"""
    workflows: dict[int, dict] = {}
    unreadable: list[CheckResult] = []
    suites = _suites_of(commit)
    for suite in suites:
        if not isinstance(suite.get("workflowRun"), dict):
            continue
        wid = _workflow_id(suite)
        if wid is None:
            unreadable += [_run_result(r, _app_id(suite))._replace(state="") for r in _runs_of(suite)]
        elif wid not in workflows or _suite_order(suite) > _suite_order(workflows[wid]):
            workflows[wid] = suite
    # Actions は選んだ check suite ごとに名前で、外部の App は check suite をまたいで App と名前で最新を残す（範囲は suite の位置か -1）
    picked = {id(w) for w in workflows.values() if w["workflowRun"].get("event") in ELIGIBLE_EVENTS}
    keyed = [(_app_id(suite), at, run) for at, suite in enumerate(suites) if id(suite) in picked for run in _runs_of(suite)]
    keyed += [(_app_id(s), -1, r) for s in suites if not isinstance(s.get("workflowRun"), dict) for r in _runs_of(s)]
    return _latest_results(keyed) + unreadable + [_context_result(c) for c in _contexts_of(commit)]


def any_results(commit: dict) -> bool:
    """コミットに結果（CheckRun かコミットステータス）が 1 つでもあるか（選び方で残す前のすべての結果で数える）。"""
    return any(_runs_of(s) for s in _suites_of(commit)) or bool(_contexts_of(commit))


def flagged_required(commit: dict) -> frozenset[str]:
    """1 つのコミットのすべての結果（選び方で残す前）から、`isRequired` が真の結果の名前を集める。"""
    runs = {text_of(r.get("name")) for s in _suites_of(commit) for r in _runs_of(s) if r.get("isRequired") is True}
    contexts = {text_of(c.get("context")) for c in _contexts_of(commit) if c.get("isRequired") is True}
    return frozenset((runs | contexts) - {""})


def required_targets(req: Required, flagged: frozenset[str]) -> tuple[RequiredCheck, ...]:
    """決定 6 の条件 1 の判定対象。規則の必須チェックに、`flagged` のうち規則に同じ名前が無いものを送り手を問わずに足す。"""
    named = {c.context for c in req.checks}
    return req.checks + tuple(RequiredCheck(name, None) for name in sorted(flagged - named))


def results_by_name(results: Iterable[CheckResult]) -> dict[str, tuple[CheckResult, ...]]:
    """評価する結果を名前の索引にする。`evaluated_results` で結果を読むコミットを選んだ後に 1 回だけ作り、必須チェックごとの
    `check_verdict` で使い回す（必須チェックごとに全結果を探し直さない）。"""
    index: dict[str, list[CheckResult]] = {}
    for result in results:
        index.setdefault(result.name, []).append(result)
    return {name: tuple(rows) for name, rows in index.items()}


def evaluated_results(merge: dict, head: dict) -> list[CheckResult]:
    """結果を読むコミットを PR につき 1 つ選ぶ。テストマージコミットに結果が 1 つでもあればその結果、無ければ head の結果。
    選別（`chosen_results`）は選んだ側だけで行い、使わない側の結果は選別しない。"""
    return chosen_results(merge if any_results(merge) else head)


def _grade(result: CheckResult, now: float) -> str:
    """結果 1 つの区分（`pass`・`fail`・`running`・`stale`（期限切れか時刻なし）・`unread`（値を読めない））。"""
    if not result.state:
        return "unread"
    passing = result.state in PASSING_CONCLUSIONS if result.kind == CHECK_RUN else result.state == "SUCCESS"
    if not passing:
        return "running" if result.state in _RUNNING else "fail"
    return "pass" if result.at is not None and now - result.at < CHECK_TTL else "stale"


_GRADE_TEXT = {"fail": "失敗している", "running": "実行中", "stale": "7 日以内に合格していない"}


def _graded(req: RequiredCheck, results: Sequence[CheckResult], now: float, note: str = "") -> Optional[tuple[str, str]]:
    """結果がすべて合格なら None。失敗・実行中・読めない・期限切れの順に、最初に当たった区分の（拒否の分類, 理由の文）。"""
    grades = {_grade(r, now) for r in results}
    if "unread" in grades and not grades & {"fail", "running"}:
        return "unknown", f"必須チェック {req.context} の結果を読めない"
    for grade in ("fail", "running", "stale"):
        if grade in grades:
            return "not_ci", f"必須チェック {req.context} が{_GRADE_TEXT[grade]}{note}"
    return None


def check_verdict(req: RequiredCheck, by_name: Mapping[str, Sequence[CheckResult]], now: float) -> Optional[tuple[str, str]]:
    """必須チェック 1 つの合否（決定 6 の「合格とする結果」と「送り手と同じ名前の結果」の表）。`by_name` は `evaluated_results` が
    返した 1 つのコミットの結果を `results_by_name` で索引にしたもの。合格なら None、不合格なら（拒否の分類, 理由の文）。"""
    same = by_name[req.context] if req.context in by_name else ()
    if req.app_id is None:
        return _graded(req, same, now) if same else ("not_ci", f"必須チェック {req.context} が報告されていない")
    runs = [r for r in same if r.kind == CHECK_RUN and r.app_id == req.app_id]
    statuses = [r for r in same if r.kind == STATUS]
    if runs:
        note = "（同じ名前のコミットステータス。NDF はその送り手を確かめられない）"
        return _graded(req, runs, now) or _graded(req, statuses, now, note)
    if statuses:
        detail = (
            f"必須チェック {req.context} は送り手の App {req.app_id} を指定しているが、コミットステータスだけで報告されている。"
            f"NDF はコミットステータスの送り手を確かめられないので、この設定に対応しない。{QUEUE_GUIDE}"
        )
        return "refused", detail
    return "not_ci", f"必須チェック {req.context} が送り手の App {req.app_id} から報告されていない"


# 決定 6 の条件 3 の `reviewDecision` のうち、止めない値（値なしは最新のレビューの数え上げで判定できるので止めない）と、止める値
_DECISION_PASSES = frozenset({None, "APPROVED"})
_DECISION_SHORT = frozenset({"REVIEW_REQUIRED", "CHANGES_REQUESTED"})
# 決定 6 の条件 4 の送ってよいマージの状態。ほかの値の分類は `github_merge._REFUSAL_KINDS` の表を共有する（表に無ければ `unknown`）
_STATES_TO_SEND = frozenset({"CLEAN", "HAS_HOOKS", "UNSTABLE"})


def _review_states(reviews: Any) -> Optional[list[str]]:
    """最新のレビューの状態の並び。一覧でない・要素が辞書でない・状態が文字列でないものがあれば None（読めない）。"""
    if not isinstance(reviews, (list, tuple)) or not all(isinstance(r, dict) and isinstance(r.get("state"), str) for r in reviews):
        return None
    return [r["state"] for r in reviews]


def _fine_reason(req: Required) -> Optional[str]:
    """細かいレビューの条件（`Required.fine`）が規則にあれば拒否の理由の文（無ければ None）。`review_verdict` と、送る直前に
    必須チェックより先に確かめる `_rule_stop` の両方がこれを使う。"""
    return f"NDF が満たしたと確かめられないレビューの条件 {', '.join(req.fine)}" if req.fine else None


def review_verdict(req: Required, reviews: Optional[Sequence[dict]], decision: Optional[str]) -> Optional[tuple[str, str]]:
    """決定 6 の条件 3（必須レビュー）。レビューの規則が無ければ None。細かいレビューの条件が規則にあれば `refused`。レビューの
    一覧を読めない・`reviewDecision` が表に無い値なら `unknown`。最新のレビューの `APPROVED` の数が規則の承認の数に届かない・
    `CHANGES_REQUESTED` がある（承認の数が 0 でも）・`reviewDecision` が未達を示すなら `not_ci`。満たせば None。"""
    fine = _fine_reason(req)
    if fine is not None:
        return "refused", f"{fine}。{QUEUE_GUIDE}"
    if req.approvals is None:
        return None
    states = _review_states(reviews)
    if states is None:
        return "unknown", "レビューの一覧を読めない"
    if decision not in _DECISION_PASSES | _DECISION_SHORT:
        return "unknown", f"reviewDecision の値 {decision} を判定できない"
    approved = states.count("APPROVED")
    if approved < req.approvals:
        return "not_ci", f"承認が {approved} 件で、必須の {req.approvals} 件に届かない"
    if "CHANGES_REQUESTED" in states:
        return "not_ci", "変更の要求が残っている"
    if decision in _DECISION_SHORT:
        return "not_ci", f"GitHub がレビューの未達（{decision}）を返している"
    return None


def state_verdict(is_draft: Optional[bool], merge_state: Optional[str]) -> Optional[tuple[str, str]]:
    """決定 6 の条件 4（下書きとマージの状態）。下書きなら `mergeStateStatus` を問わず `not_ci`。`CLEAN`・`HAS_HOOKS`・`UNSTABLE` なら
    None。`BLOCKED`・`BEHIND` は `not_ci`、`DIRTY` は `base_conflict`、`UNKNOWN`・表に無い値・値なし・`isDraft` が値なしは `unknown`。"""
    if not isinstance(is_draft, bool):
        return "unknown", "下書きかを読めない"
    if is_draft:
        return "not_ci", "下書きの PR である"
    if merge_state in _STATES_TO_SEND:
        return None
    key = merge_state.lower() if isinstance(merge_state, str) else ""
    kind = _REFUSAL_KINDS[key] if key in _REFUSAL_KINDS else "unknown"
    return kind, f"マージの状態が {merge_state or '（値なし）'}"


def requires_up_to_date(view: RuleView, repo: dict) -> bool:
    """読み直した規則が最新化を求めるか。ルールセットの `required_status_checks` の `strict_required_status_checks_policy`
    （`github_rules.rule_facts_of` と同じ読み方）、ブランチの GET の `protection.required_status_checks.strict`、照会の
    `requiresStrictStatusChecks` のどれかが真なら真。"""
    rules = rule_facts_of([r for r in view.rules if isinstance(r, dict)], ()).up_to_date
    rsc = _classic_get(view).get(REQUIRED_RULE)
    _, rule = _protection_of(repo)
    return (
        rules
        or (isinstance(rsc, dict) and rsc.get("strict") is True)
        or (rule is not None and rule.get("requiresStrictStatusChecks") is True)
    )


class Pin(NamedTuple):
    """ページの間で変わっていないかを確かめる 5 つの値（決定 6 の「ページを足すときの結び付け」）。`test_merge` はテストマージ
    コミット（GitHub が返さなければ空。空どうしは一致とみなす）。"""

    head: str
    base: str
    base_tip: str
    test_merge: str
    updated_at: str


def _pull_node(repo: dict) -> dict:
    node = repo.get("pullRequest")
    return node if isinstance(node, dict) else {}


def guard_pin(repo: dict) -> Optional[Pin]:
    """照会の応答から `Pin` を読む。head・マージ先・本番ブランチの先頭（別名 `protection` の `target.oid`）・更新時刻のどれかが
    欠ければ None。テストマージコミットは計算中・下書き・競合のときに値なしで返ることがあるので、空のまま返す。詳細設計書の
    `pin_of`（同じ名前の関数が `progress.plan.release_shared` にあるので名前を変えた）。"""
    pull = _pull_node(repo)
    base, head = target_of(pull)
    ref = repo.get(PROTECTION)
    tip = _oid_of(ref.get("target")) if isinstance(ref, dict) else ""
    updated = text_of(pull.get("updatedAt"))
    if not (head and base and tip and updated):
        return None
    return Pin(head, base, tip, _oid_of(pull.get("potentialMergeCommit")), updated)


def _rule_stop(req: Required, view: RuleView, repo: dict, guard: Guard) -> Optional[str]:
    """決定 6 の条件 5（NDF が確かめられる規則だけ）の理由の文（通れば None）。`direct` なのに最新化を求める規則は、キューへの
    案内の判定より先に `STRICT_GUIDE` で返す。細かいレビューの条件も、実行し直しても進まないのでここで返す。"""
    if not guard.strict and requires_up_to_date(view, repo):
        return f"merge.method が direct で、{STRICT_GUIDE}"
    reasons = [f"NDF が満たしたと確かめられない規則 {', '.join(req.unverifiable)}"] if req.unverifiable else []
    if req.linear and guard.commit == MERGE_COMMIT:
        reasons.append(f"直線の履歴を求める規則があり、承認した方式 {guard.commit} では満たせない")
    if req.methods is not None and guard.commit not in req.methods:
        reasons.append(f"規則が許す方式 {', '.join(req.methods) or '（無し）'} に承認した方式 {guard.commit} が無い")
    fine = _fine_reason(req)
    if fine is not None:
        reasons.append(fine)
    return f"{'。'.join(reasons)}。{QUEUE_GUIDE}" if reasons else None


Verdict = Optional[tuple[str, str]]


def _target_stop(pin: Pin, req: Optional[Required], view: RuleView, repo: dict, guard: Guard) -> Verdict:
    """必須チェックより先に確かめる条件。規則を読めない・従来の保護の読み漏れ（`classic_hidden`）は `unknown`、決定 5 の本番の
    先頭（`strict` だけ）が動いていれば `TARGET_MOVED`、決定 6 の条件 5 は `refused`。"""
    if req is None:
        return "unknown", "マージ先の規則を読めない"
    hidden = classic_hidden(view, repo)
    if hidden is not None:
        return "unknown", hidden
    if guard.strict and pin.base_tip != guard.base_tip:
        return TARGET_MOVED, f"本番ブランチの先頭が最新化を確かめた {guard.base_tip[:12]} から {pin.base_tip[:12]} へ動いた"
    rule = _rule_stop(req, view, repo, guard)
    return ("refused", rule) if rule is not None else None


def _uncomputed_stop(pull: dict) -> tuple[str, str]:
    """テストマージコミットが値なしのとき。下書きと競合という確定した状態を先に返し、どちらでもなければ計算中の `unknown`。"""
    if pull.get("isDraft") is True:
        return "not_ci", "下書きの PR である"
    if pull.get("mergeStateStatus") == "DIRTY":
        return "base_conflict", "マージ先と競合している"
    return "unknown", "テストマージコミットが計算中"


def _check_stop(req: Required, pull: dict, pin: Pin, now: float) -> Verdict:
    """決定 6 の条件 1（保護の必須チェック）。結果を読むコミットを PR につき 1 回選び、判定対象のすべてを確かめる。`refused` が
    あればそれを、無ければ最初に当たった不合格を返す。結果の一覧を読めない（`lists_unread`）・結果を読んだ head が `Pin.head` と
    違う（照会の間に head が動いた）・読み残したページがあれば、評価する結果を確定できないので `unknown`。"""
    nodes = _node_list(pull.get("commits"))
    commits = (("テストマージコミット", pull.get("potentialMergeCommit")), ("head", nodes[-1].get("commit") if nodes else None))
    for label, commit in commits:
        unread = lists_unread(commit)
        if unread is not None:
            return "unknown", f"{label}のチェックの結果を読めない（{unread}）"
    merge_c, head_c = commits[0][1], commits[1][1]
    if _oid_of(head_c) != pin.head:
        return "unknown", f"チェックの結果を読んだ head {_oid_of(head_c)[:12]} が PR の head {pin.head[:12]} と違う"
    for commit in (merge_c, head_c):
        left = pages_left(commit)
        if left is not None:
            return "unknown", left
    by_name = results_by_name(evaluated_results(merge_c, head_c))
    targets = required_targets(req, flagged_required(merge_c) | flagged_required(head_c))
    verdicts = [v for v in (check_verdict(t, by_name, now) for t in targets) if v is not None]
    refused = [v for v in verdicts if v[0] == "refused"]
    return (refused or verdicts or [None])[0]


def _review_stop(req: Required, pull: dict) -> Verdict:
    """決定 6 の条件 3 を、照会の応答の PR から読んで確かめる。レビューの一覧に読み残したページがあれば `unknown`。"""
    conn = pull.get("latestOpinionatedReviews")
    page = conn.get("pageInfo") if isinstance(conn, dict) else None
    if req.approvals is not None and isinstance(page, dict) and page.get("hasNextPage") is True:
        return "unknown", "レビューの一覧に読み残したページがある"
    reviews = conn.get("nodes") if isinstance(conn, dict) else None
    decision = pull.get("reviewDecision")
    return review_verdict(req, reviews, decision if isinstance(decision, str) else None)


def _state_stop(pull: dict) -> Verdict:
    draft, merge_state = pull.get("isDraft"), pull.get("mergeStateStatus")
    return state_verdict(draft if isinstance(draft, bool) else None, merge_state if isinstance(merge_state, str) else None)


def protection_stop(number: int, repo: dict, view: RuleView, guard: Guard, now: float) -> Optional[MergeOutcome]:
    """送る直前の確かめ。`Pin` を読めない・規則を読めない・従来の保護の読み漏れ・決定 5 の本番の先頭（`strict` だけ）・決定 6 の
    条件 5 → テストマージコミットが未計算なら下書きと競合 → 条件 1 → 3 → 4 の順に確かめ、最初に止まった条件の結果を返す。
    すべて通れば None（送る）。条件 5 を先にするのは、実行し直しても進まない `refused` を、待って実行し直す `not_ci` より先に返すため。"""
    pull = _pull_node(repo)
    pin = guard_pin(repo)
    if pin is None:
        verdict: Verdict = ("unknown", "head・マージ先・本番ブランチの先頭・更新時刻のどれかを読めない")
    else:
        req = required_rules(view, repo)
        verdict = _target_stop(pin, req, view, repo, guard)
        if verdict is None and req is not None:
            verdict = (
                _uncomputed_stop(pull)
                if not pin.test_merge
                else _check_stop(req, pull, pin, now) or _review_stop(req, pull) or _state_stop(pull)
            )
    if verdict is None:
        return None
    kind, reason = verdict
    return MergeOutcome(False, kind, f"#{number} を送らない: {reason}", target_of(pull)[1])
