"""本番ブランチの ruleset と従来のブランチ保護の事実（外部との接続の層。#3672 の I10。`github.py` から分けた）。

事実を組む関数（`rule_facts_of` など）は GitHub へつながない。読み取りは `ndf.adapters.github.GitHub.rule_facts` が行い、
ここは応答の配列と辞書から事実を組んで重ねる。

`ruleset_path` から下は、`ndf ci queue-setup`（#5099 の決定 4）がルールセット・適用範囲・コメントの編集の情報・書き手の権限を
読むためのもので、GitHub の読み書き（`hub`）を引数で受ける（`github.py` がこのモジュールを読むので、`github` を import しない）。
対象（`scope`）は `repo`・`org`・`ruleset_id` を持つ値（`core.ruleset_permission.Scope`）で、返す値は素の値にし、
識別子や信用の判定の型（`core.ruleset_permission`）へは呼び手が詰め替える。
"""

from __future__ import annotations

import functools
import re
from collections.abc import Callable, Iterable, Sequence
from typing import Any, NamedTuple, Optional
from urllib.parse import quote

from ndf.adapters.github_limits import GitHubError
from ndf.adapters.github_pulls import WHOLE_BLOB, account_id_of, whole_text

# 迂回の可否（ruleset の `current_user_can_bypass`）の強さ。弱いほうを全体の値にする。`always`・`pull_requests_only` だけが
# 本番の PR を越えられる（10 系の `release_case._BYPASS_ORDER` と同じ並び）
BYPASS_ORDER = ("never", "exempt", "pull_requests_only", "always")
# PR の規則の種類（`rules/branches/<branch>` の `type`）。承認の数とマージの方式の指定を持つ
PULL_REQUEST_RULE = "pull_request"
# 規則の種類（必須のチェック）。従来のブランチ保護の必須のチェックのキーも同じ名前
REQUIRED_RULE = "required_status_checks"
# 必須の承認の数の項目（ルールセットの `pull_request` の `parameters` と、従来の保護の `required_pull_request_reviews`）
REVIEW_COUNT = "required_approving_review_count"
# ブランチの GET（`branches/<branch>`）の従来の保護の項目
PROTECTION = "protection"
# ルールセットの必須チェックの送り手の GitHub App の項目（`parameters.required_status_checks` の要素）
INTEGRATION_ID = "integration_id"


class RuleFacts(NamedTuple):
    """本番ブランチの ruleset と従来のブランチ保護を重ねた事実（#3672 の I10。10 系の `release_case.RuleFacts` と同じ値）。

    `bypass` は当たった ruleset の `current_user_can_bypass`（どれか 1 つでも越えられない値なら、その値。ruleset が無ければ None）。
    `queue_merge_method` は merge queue の規則の `parameters.merge_method`（`MERGE`・`SQUASH`・`REBASE`）。
    `queue_grouping` は merge queue の規則の `parameters.grouping_strategy`（`ALLGREEN`・`HEADGREEN`）。
    """

    present: bool
    approvals: int
    queue: bool
    up_to_date: bool
    bypass: Optional[str]
    queue_merge_method: Optional[str] = None
    queue_grouping: Optional[str] = None


NO_RULES = RuleFacts(False, 0, False, False, None)


def branch_path(repo: str, branch: str) -> str:
    """ブランチの GET（`branches/<branch>`）のパス。ブランチ名の `/` もエンコードする。"""
    return f"/repos/{repo}/branches/{quote(branch, safe='')}"


def _weakest(bypasses: Iterable[Optional[str]]) -> Optional[str]:
    known = [b for b in bypasses if b in BYPASS_ORDER]
    return min(known, key=BYPASS_ORDER.index) if known else None


def _review_count(raw: Any) -> int:
    value = raw.get(REVIEW_COUNT) if isinstance(raw, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def rule_facts_of(rules: Sequence[dict], bypasses: Sequence[Optional[str]]) -> RuleFacts:
    """`rules/branches/<branch>` の規則の配列と、当たった ruleset ごとの迂回の可否から事実を組む。"""
    if not rules:
        return NO_RULES
    params = [(r.get("type"), r.get("parameters") if isinstance(r.get("parameters"), dict) else {}) for r in rules]
    reviews = [_review_count(p) for kind, p in params if kind == PULL_REQUEST_RULE]
    up_to_date = any(kind == REQUIRED_RULE and p.get("strict_required_status_checks_policy") for kind, p in params)
    queues = [p for kind, p in params if kind == "merge_queue"]
    queue_method = queues[0].get("merge_method") if queues else None
    grouping = queues[0].get("grouping_strategy") if queues else None
    queue = bool(queues)
    return RuleFacts(True, max(reviews) if reviews else 0, queue, bool(up_to_date), _weakest(bypasses), queue_method, grouping)


def classic_facts_of(protection: dict) -> RuleFacts:
    """従来のブランチ保護（`branches/<branch>/protection`）から事実を組む。保護を読めるのは管理者だけなので、
    管理者に保護を課さない（`enforce_admins` が偽）ときは迂回できる（`always`）とみなす。"""
    checks = protection.get(REQUIRED_RULE)
    enforce = protection.get("enforce_admins")
    up_to_date = isinstance(checks, dict) and bool(checks.get("strict"))
    enforced = isinstance(enforce, dict) and bool(enforce.get("enabled"))
    approvals = _review_count(protection.get("required_pull_request_reviews"))
    return RuleFacts(True, approvals, False, up_to_date, "never" if enforced else "always")


def merge_facts(a: RuleFacts, b: RuleFacts) -> RuleFacts:
    """ruleset と従来のブランチ保護の事実を重ねる。GitHub は両方を効かせるため、厳しいほうを採る（迂回は弱いほう）。"""
    if not a.present or not b.present:
        return a if a.present else b
    bypass, queue_method = _weakest((a.bypass, b.bypass)), a.queue_merge_method or b.queue_merge_method
    grouping = a.queue_grouping or b.queue_grouping
    return RuleFacts(True, max(a.approvals, b.approvals), a.queue or b.queue, a.up_to_date or b.up_to_date, bypass, queue_method, grouping)


class MethodFacts(NamedTuple):
    """マージの進め方（`merge.method`）の確かめに使う事実（#4795）。規則の一覧だけから組み、最新のマージの要否と保護の有無は
    従来のブランチ保護の値と論理和で重ねる（`merge_facts` と同じ規則）。`queue_method` はキューの `merge_method`（読めなければ None）。"""

    queue: bool
    queue_method: Optional[str]
    up_to_date: bool
    present: bool


def method_facts_of(rules: Sequence[dict], classic_strict: bool, classic_present: bool = False) -> MethodFacts:
    """規則の一覧 `rules` と、従来のブランチ保護の最新化の要否 `classic_strict`・保護の有無 `classic_present` から事実を組む。"""
    facts = rule_facts_of(rules, ())
    return MethodFacts(
        facts.queue, facts.queue_merge_method, facts.up_to_date or classic_strict, facts.present or classic_present or classic_strict
    )


# --- ルールセットの読み取り（`ndf ci queue-setup`。#5099 の決定 4） -----------------------------------------------------------

# ルールセットを読む・変えるのに要る権限（停止理由に書く）
REPO_ADMIN = "リポジトリの管理者（admin）"
ORG_ADMIN = "組織の管理者（オーナー）"
# ルールセットの適用条件のキー（`conditions`）のうち、ブランチの条件
REF_NAME = "ref_name"


class Reached(NamedTuple):
    """読んだ適用範囲。`branches` はリポジトリから当たるブランチの一覧への対応（読めないリポジトリは None）。
    `complete` は適用先を最後まで読めたときだけ真。`core.ruleset_permission.RulesetReach` と同じ並び。"""

    conditions: dict
    branches: dict
    complete: bool


class Reach(NamedTuple):
    """固定先のリポジトリの公開範囲（`public`・`private`・`internal`）と、Actions の共有設定（`none`・`user`・`organization`・`enterprise`）。
    読めなければ `access` は空。"""

    visibility: str
    access: str


def ruleset_path(scope: Any) -> str:
    """ルールセットの API のパス（組織は `/orgs/{org}/rulesets/{id}`、リポジトリは `/repos/{repo}/rulesets/{id}`）。"""
    if scope.org:
        return f"/orgs/{quote(scope.org, safe='')}/rulesets/{int(scope.ruleset_id)}"
    return f"/repos/{scope.repo}/rulesets/{int(scope.ruleset_id)}"


def need_of(scope: Any) -> str:
    """ルールセットを読み書きするのに要る権限（停止理由に書く語）。"""
    return ORG_ADMIN if scope.org else REPO_ADMIN


def token_need_of(scope: Any, access: str) -> str:
    """ルールセットを読み書きするトークンに要る権限（fine-grained の権限の名前と、その権限を付ける先）。`access` は `read` か `write`。
    組織のルールセットは組織の権限の `Administration`、リポジトリのルールセットはリポジトリの権限の `Administration` である。"""
    where = f"組織 {scope.org} の組織の権限" if scope.org else f"リポジトリ {scope.repo} のリポジトリの権限"
    return f"{where} `Administration: {access}`"


def admin_lookup_need_of(scope: Any) -> str:
    """書き手が管理者かを照会するトークンに要る権限。組織は `GET /orgs/{org}/memberships/{login}`（組織の権限 `Members: read`）、
    リポジトリは `GET /repos/{repo}/collaborators/{login}/permission`（リポジトリの権限 `Metadata: read`）を読む。"""
    if scope.org:
        return f"組織 {scope.org} の組織の権限 `Members: read`"
    return f"リポジトリ {scope.repo} のリポジトリの権限 `Metadata: read`"


def read_ruleset(hub: Any, scope: Any) -> dict:
    """ルールセットの本体（`GET`）。辞書でなければ `GitHubError`。権限が無いときの 403・404 も `GitHubError` のまま投げる（呼び手が要る権限を示す）。"""
    got = hub.rest("GET", ruleset_path(scope))
    if not isinstance(got, dict):
        raise GitHubError(f"{ruleset_path(scope)} の応答がルールセットの形でない")
    return got


def put_ruleset(hub: Any, scope: Any, body: dict, before_send: Callable[[], None]) -> dict:
    """ルールセットを `body` の値で置き換える（`PUT`。規則の配列は全体を置き換える）。`body` は更新が受ける項目だけを持つ形で渡す。
    `before_send` は書き込みの順番を取った後、送る直前に呼ぶ（呼び手の突き合わせ。例外なら送らない）。結果の分からない失敗（5xx など）を
    共通の再試行で送り直さない（`sending_once`。呼び手が今の状態を読み直して確かめる）。
    失敗は `GitHubError` のまま投げる（呼び手が 403 は要る権限、422 は GitHub の応答を停止理由に書く）。"""
    got = hub.sending_once(before_send).rest("PUT", ruleset_path(scope), body)
    return got if isinstance(got, dict) else {}


def with_rules(ruleset: dict, added: Sequence[dict], removed: Sequence[dict] = ()) -> dict:
    """今のルールセット `ruleset` に、足す規則 `added` だけを加えた本体。同じ種類の規則は置き換え（位置は保つ）、ほかの規則と項目は
    変えない。`removed`（変更 C で外す必須のチェック）は、必須のチェックの規則から同じ項目だけを外す。`ruleset` は書き換えない。"""
    current = ruleset["rules"] if "rules" in ruleset and isinstance(ruleset["rules"], list) else []
    rules = [dict(r) for r in current if isinstance(r, dict)]
    for rule in added:
        at = next((i for i, r in enumerate(rules) if r.get("type") == rule.get("type")), None)
        if at is None:
            rules.append(rule)
        else:
            rules[at] = rule
    for i, r in enumerate(rules):
        params = r.get("parameters")
        if removed and r.get("type") == REQUIRED_RULE and isinstance(params, dict) and isinstance(params.get(REQUIRED_RULE), list):
            rules[i] = {**r, "parameters": {**params, REQUIRED_RULE: [c for c in params[REQUIRED_RULE] if c not in removed]}}
    return {**ruleset, "rules": rules}


def find_rulesets(hub: Any, repo: str, org: Optional[str], branch: str, rules: Optional[Sequence[dict]] = None) -> list[dict]:
    """本番ブランチ `branch` に当たるルールセット（`{"id", "types"}`。ID の昇順）。`org` があればその組織のルールセットだけ、
    無ければリポジトリのルールセットだけを返す。`types` はそのルールセットがブランチに当てる規則の種類。`rules` は読み済みの
    `rules/branches/<branch>` の一覧で、渡されれば読み直さない（リポジトリと組織の候補選びで同じ一覧を使う）。"""
    found: dict[int, dict] = {}
    listed = rules if rules is not None else hub.pages(f"/repos/{repo}/rules/branches/{quote(branch, safe='')}")
    for r in (x for x in listed if isinstance(x, dict)):
        rid, kind, source = r.get("ruleset_id"), r.get("ruleset_source_type"), r.get("ruleset_source")
        if not isinstance(rid, int) or isinstance(rid, bool):
            continue
        ours = kind == "Organization" and isinstance(source, str) and source.lower() == org.lower() if org else kind == "Repository"
        if ours:
            found.setdefault(rid, {"id": rid, "types": set()})["types"].add(r.get("type"))
    return [found[k] for k in sorted(found)]


def _patterns(cond: Any, key: str) -> list[str]:
    got = cond[key] if isinstance(cond, dict) and key in cond else None
    return [p for p in got if isinstance(p, str)] if isinstance(got, list) else []


@functools.lru_cache(maxsize=256)
def _glob(pattern: str) -> re.Pattern[str]:
    """GitHub のルールセットのパターン（Ruby の `File.fnmatch` に `FNM_PATHNAME` を付けた一致の判定）を正規表現にする。
    `*`・`?`・`[...]` は `/` をまたがず、`**/` だけが 0 個以上の階層に当たる（`release/*` は `release/team/v1` に当たらない）。"""
    out, i = [], 0
    while i < len(pattern):
        ch = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:[^/]*/)*")
            i += 3
            continue
        if ch == "*":
            out.append("[^/]*")
        elif ch == "?":
            out.append("[^/]")
        elif ch == "\\" and i + 1 < len(pattern):
            i += 1
            out.append(re.escape(pattern[i]))
        elif ch == "[" and (end := pattern.find("]", i + 2)) != -1:
            body = pattern[i + 1 : end]
            negate = body[:1] in ("!", "^")
            inner = re.sub(r"([\\\[\]^])", r"\\\1", body[1:] if negate else body)
            out.append(f"[^/{inner}]" if negate else f"(?!/)[{inner}]")
            i = end
        else:
            out.append(re.escape(ch))
        i += 1
    return re.compile("".join(out))


def glob_match(name: str, pattern: str) -> bool:
    """`name` が GitHub のルールセットのパターン `pattern` に当たるか（大文字と小文字を区別する。`_glob`）。"""
    return _glob(pattern).fullmatch(name) is not None


def _ref_match(name: str, pattern: str, default: str) -> bool:
    """ブランチ名 `name` が条件のパターンに当たるか。`~DEFAULT_BRANCH`・`~ALL`・`refs/heads/` 付きの GitHub のパターン。"""
    if pattern == "~ALL":
        return True
    if pattern == "~DEFAULT_BRANCH":
        return name == default
    return glob_match(name, pattern.removeprefix("refs/heads/"))


def _wild(pattern: str) -> bool:
    return pattern == "~ALL" or any(ch in pattern for ch in "*?[")


def _branch_exists(hub: Any, repo: str, name: str) -> bool:
    try:
        hub.rest("GET", branch_path(repo, name))
    except GitHubError as exc:
        if exc.status == 404:
            return False
        raise
    return True


def _branches_of(hub: Any, repo: str, default: str, ref_name: Any) -> Optional[list[str]]:
    """リポジトリ `repo` で、条件 `ref_name` に当たるブランチ（昇順）。読めなければ None。
    `~DEFAULT_BRANCH` は既定ブランチ、字面の名前は 1 件ずつ有無を読み、`~ALL`・ワイルドカードはブランチの一覧を 1 回だけ読む。"""
    include, exclude = _patterns(ref_name, "include"), _patterns(ref_name, "exclude")
    try:
        if any(_wild(p) for p in include + exclude):
            names = [b["name"] for b in hub.pages(f"/repos/{repo}/branches") if isinstance(b, dict) and isinstance(b.get("name"), str)]
        else:
            literal = {p.removeprefix("refs/heads/") for p in include + exclude if p != "~DEFAULT_BRANCH"}
            names = [default] if default else []
            names += [n for n in sorted(literal) if n != default and _branch_exists(hub, repo, n)]
    except GitHubError:  # noqa: NDF401 ネットワーク: 読めないリポジトリは None にし、適用範囲を解決できないとして呼び手が止まる
        return None
    hit = {n for n in names if any(_ref_match(n, p, default) for p in include) and not any(_ref_match(n, p, default) for p in exclude)}
    return sorted(hit)


def _has_property(props: dict, rule: Any) -> bool:
    """リポジトリのカスタムプロパティ `props` が、条件の 1 件（`name` と `property_values`）に当たるか。"""
    if not isinstance(rule, dict) or not isinstance(rule.get("property_values"), list):
        return False
    got = props[rule.get("name")] if rule.get("name") in props else None
    return any(g in rule["property_values"] for g in (got if isinstance(got, list) else [got]))


def _rules_in(cond: Any, key: str) -> list:
    got = cond[key] if isinstance(cond, dict) and key in cond else None
    return got if isinstance(got, list) else []


def _by_property(hub: Any, org: str, repos: list[dict], cond: Any) -> list[dict]:
    """組織のリポジトリを、カスタムプロパティの条件（`repository_property` の `include`・`exclude`）で絞る。"""
    values: dict[str, dict] = {}
    for v in hub.pages(f"/orgs/{quote(org, safe='')}/properties/values"):
        props = v.get("properties") if isinstance(v, dict) and isinstance(v.get("properties"), list) else []
        values[str(v.get("repository_name"))] = {p.get("property_name"): p.get("value") for p in props if isinstance(p, dict)}
    include, exclude = _rules_in(cond, "include"), _rules_in(cond, "exclude")
    picked = []
    for r in repos:
        props = values[r["name"]] if r["name"] in values else {}
        if all(_has_property(props, i) for i in include) and not any(_has_property(props, e) for e in exclude):
            picked.append(r)
    return picked


def _count_of(info: Any, key: str) -> Optional[int]:
    got = info[key] if isinstance(info, dict) and key in info else None
    return got if isinstance(got, int) and not isinstance(got, bool) else None


def _listed_all(hub: Any, org: str, repos: list[dict], conditions: dict, wanted: str) -> bool:
    """組織のリポジトリの一覧 `repos` が、トークンから見えないリポジトリを欠いていないか。組織の情報の公開と非公開の件数
    （`public_repos`・`total_private_repos`。組織の管理者にだけ返る）以上の件数があり、条件で ID を名指ししたリポジトリと
    対象のリポジトリ `wanted`（名前）が一覧にあるときだけ真。"""
    info = hub.rest("GET", f"/orgs/{quote(org, safe='')}")
    public, private = _count_of(info, "public_repos"), _count_of(info, "total_private_repos")
    if public is None or private is None or len(repos) < public + private:
        return False
    cond = conditions["repository_id"] if "repository_id" in conditions else None
    ids = cond["repository_ids"] if isinstance(cond, dict) and isinstance(cond.get("repository_ids"), list) else []
    seen_ids, names = {r.get("id") for r in repos}, {r["name"].lower() for r in repos}
    return all(i in seen_ids for i in ids) and (not wanted or wanted.lower() in names)


def _org_repos(hub: Any, org: str, conditions: dict, wanted: str = "") -> tuple[list[dict], bool]:
    """組織のルールセットの条件（`repository_name`・`repository_id`・`repository_property`）に当たる組織のリポジトリと、
    組織のリポジトリを全部列挙できたか（`_listed_all`）。"""
    repos = [r for r in hub.pages(f"/orgs/{quote(org, safe='')}/repos") if isinstance(r, dict) and isinstance(r.get("name"), str)]
    whole = _listed_all(hub, org, repos, conditions, wanted)
    if "repository_name" in conditions:
        inc, exc = _patterns(conditions["repository_name"], "include"), _patterns(conditions["repository_name"], "exclude")
        repos = [
            r for r in repos
            if any(p == "~ALL" or glob_match(r["name"], p) for p in inc) and not any(glob_match(r["name"], p) for p in exc)
        ]  # fmt: skip
    if "repository_id" in conditions:
        cond = conditions["repository_id"]
        ids = cond["repository_ids"] if isinstance(cond, dict) and isinstance(cond.get("repository_ids"), list) else []
        repos = [r for r in repos if r.get("id") in ids]
    if "repository_property" in conditions:
        repos = _by_property(hub, org, repos, conditions["repository_property"])
    return repos, whole


def default_branch_of(info: Any) -> str:
    """リポジトリの情報（`GET /repos/{repo}` の応答）の既定ブランチ。無ければ空。"""
    got = info["default_branch"] if isinstance(info, dict) and "default_branch" in info else None
    return got if isinstance(got, str) else ""


def ruleset_reach(hub: Any, scope: Any, conditions: Any, repo_info: Optional[dict] = None) -> Reached:
    """ルールセットの適用条件 `conditions` から、実際の適用範囲（リポジトリごとに当たるブランチ）を読む。`repo_info` は読み済みの
    `GET /repos/{repo}` の応答（リポジトリのルールセットのとき、渡されれば読み直さない）。ブランチを読めないリポジトリは None にし、
    組織のリポジトリの一覧を読めなければ空の対応で、どちらも `complete` を偽にする（識別子を作る側が止まる）。組織のリポジトリを
    全部は列挙できない（トークンから見えないリポジトリがある・名指しの ID や対象 `scope.repo` が一覧に無い）ときも `complete` は偽。"""
    cond = dict(conditions) if isinstance(conditions, dict) else {}
    whole = True
    try:
        if scope.org:
            found, whole = _org_repos(hub, scope.org, cond, str(scope.repo).rsplit("/", 1)[-1] if scope.repo else "")
            repos = [(f"{scope.org}/{r['name']}", r) for r in found]
        else:
            repos = [(scope.repo, repo_info if isinstance(repo_info, dict) else hub.rest("GET", f"/repos/{scope.repo}"))]
    except GitHubError:  # 適用先を読めなければ解決できない適用範囲として返し、呼び手が止まる
        return Reached(cond, {}, False)
    ref_name = cond[REF_NAME] if REF_NAME in cond else None
    branches = {name: _branches_of(hub, name, default_branch_of(info), ref_name) for name, info in repos}
    return Reached(cond, branches, whole and all(v is not None for v in branches.values()))


# GraphQL の別名で欄を読む（応答のキーをこのモジュールの語にそろえる）。REST で読んだコメントの `node_id` で、編集の情報だけを読む
COMMENT_EDIT_NODES = """
query($ids: [ID!]!) {
  nodes(ids: $ids) {
    ... on IssueComment {
      comment_id: databaseId body url last_edited_at: lastEditedAt includes_created_edit: includesCreatedEdit created_at: createdAt
      author { login ... on User { databaseId } ... on Bot { databaseId } }
    }
  }
}
"""
# GraphQL の `nodes` に 1 回で渡せる ID の数
_NODES_PER_QUERY = 100
# `comment_edits_of` が返す辞書のキー（`core.ruleset_permission.CommentEdit` の欄と同じ）
EDIT_KEYS = ("comment_id", "author", "author_id", "body", "url", "last_edited_at", "includes_created_edit", "created_at")


def _comment_edit(node: Any) -> Optional[dict]:
    """GraphQL のコメントの節点。編集の欄（`lastEditedAt`・`includesCreatedEdit`）が返らない節点は、編集されていないと確かめられないので None。"""
    if not isinstance(node, dict) or "last_edited_at" not in node or not isinstance(node.get("includes_created_edit"), bool):
        return None
    cid, body, url = node.get("comment_id"), node.get("body"), node.get("url")
    if not (isinstance(cid, int) and isinstance(body, str) and isinstance(url, str)):
        return None
    author = node["author"] if isinstance(node.get("author"), dict) else {}
    login = author["login"] if isinstance(author.get("login"), str) else ""
    edited, created = node["last_edited_at"], node.get("created_at")
    values = (cid, login, account_id_of(author), body, url, edited if isinstance(edited, str) else None, node["includes_created_edit"])
    return dict(zip(EDIT_KEYS, (*values, created if isinstance(created, str) else None)))


# blob を oid で読む照会。無い oid は `object` が null で返る
BLOB_TEXT_QUERY = (
    "query($owner: String!, $name: String!, $oid: GitObjectID!) { repository(owner: $owner, name: $name) {"
    f" object(oid: $oid) {WHOLE_BLOB} }} }}"
)


def blob_text_by_oid(hub: Any, oid: str) -> Optional[str]:
    """blob `oid` の本文（承認したバージョンの設定を、今のブランチによらず読む。#4990）。無い・Blob でない・切り詰められた本文は None、
    照会の失敗は `GitHubError`。"""
    return whole_text(hub.repository(BLOB_TEXT_QUERY, {"oid": oid}).get("object"))


def comments_since(hub: Any, number: int, since: str = "") -> list[dict]:
    """Issue か PR `number` のコメントを、REST の形のまま古い順に読む。`since`（ISO 8601）を渡せば、その時刻より後に作成か更新された
    コメントだけを GitHub が絞って返す（`GET /issues/{number}/comments?since=`）。`github.list-pages` ページを超えたら、途中で切らずに
    `GitHubError`（`hub.pages`）。呼び手は、超えたときに「見つからなかった」と扱わず止まる。"""
    query = {"since": since} if since else None
    return [c for c in hub.pages(f"/repos/{hub.repo}/issues/{int(number)}/comments", query) if isinstance(c, dict)]


def comment_edits_of(hub: Any, comments: Sequence[dict]) -> list[dict]:
    """REST で読んだコメント `comments` の編集の情報（`lastEditedAt`・`includesCreatedEdit`）と作成時刻を、`node_id` で GraphQL から
    読む（100 件ごとに 1 回。キーは `EDIT_KEYS`）。編集の欄を取得できなかったコメントは渡さない（証跡として受け付けない）。
    `comments` が空なら要求しない。"""
    ids = [c["node_id"] for c in comments if isinstance(c.get("node_id"), str)]
    out: list[dict] = []
    for at in range(0, len(ids), _NODES_PER_QUERY):
        data = hub.graphql(COMMENT_EDIT_NODES, {"ids": ids[at : at + _NODES_PER_QUERY]})
        nodes = data.get("nodes") if isinstance(data, dict) else None
        if not isinstance(nodes, list):
            raise GitHubError(f"{hub.repo} のコメントの編集の情報を読めない")
        out += [c for n in nodes if (c := _comment_edit(n)) is not None]
    return out


def is_admin(hub: Any, scope: Any, login: str) -> bool:
    """`login` がルールセットを変えられる管理者か。リポジトリのルールセットは対象のリポジトリの admin 権限、組織のルールセットは
    組織のメンバーシップの役割がオーナー（`admin`）で有効（`active`）か。組織に属さない・アカウントが無い（上限でない 404）なら偽。
    トークンに照会の権限が無い（403）ときと API の上限のときは、管理者でないとは言えないので `GitHubError` のまま投げる
    （呼び手が、上限なら打ち直しを、403 なら `admin_lookup_need_of` の権限を示す）。リポジトリは照会できないときに `none` へ
    変えない `permission_strict` で読む。"""
    if not login:
        return False
    if not scope.org:
        try:
            return hub.permission_strict(login) == "admin"
        except GitHubError as exc:
            if exc.status == 404 and exc.quota is None:
                return False
            raise
    try:
        got = hub.rest("GET", f"/orgs/{quote(scope.org, safe='')}/memberships/{quote(login, safe='')}")
    except GitHubError as exc:
        if exc.status == 404 and exc.quota is None:
            return False
        raise
    return isinstance(got, dict) and got.get("role") == "admin" and got.get("state") == "active"


def workflow_reach(hub: Any, repo: str) -> Reach:
    """固定先 `repo` の公開範囲と、Actions の共有設定（`GET /repos/{repo}/actions/permissions/access`）。
    公開のリポジトリは共有設定を読まない（どのリポジトリからも実行できる）。共有設定を読めなければ `access` は空。"""
    info = hub.rest("GET", f"/repos/{repo}")
    visibility = info["visibility"] if isinstance(info, dict) and isinstance(info.get("visibility"), str) else ""
    if visibility == "public":
        return Reach(visibility, "")
    try:
        got = hub.rest("GET", f"/repos/{repo}/actions/permissions/access")
    except GitHubError:  # 共有設定を読めなければ空にし、呼び手が B4 を満たさないとして止まる
        return Reach(visibility, "")
    level = got.get("access_level") if isinstance(got, dict) else None
    return Reach(visibility, level if isinstance(level, str) else "")
