"""本番ブランチの ruleset と従来のブランチ保護の事実（外部との接続の層。#3672 の I10。`github.py` から分けた）。

事実を組む関数（`rule_facts_of` など）は GitHub へつながない。読み取りは `ndf.adapters.github.GitHub.rule_facts` が行い、
ここは応答の配列と辞書から事実を組んで重ねる。

コメントの編集の情報・設定の blob の読み取り（`comment_edits_of` など）は、GitHub の読み書き（`hub`）を引数で受ける
（`github.py` がこのモジュールを読むので、`github` を import しない）。
"""

from __future__ import annotations

import functools
import re
from collections.abc import Iterable, Sequence
from typing import Any, NamedTuple, Optional
from urllib.parse import quote

from ndf.adapters.github_limits import GitHubError
from ndf.adapters.github_pulls import WHOLE_BLOB, account_id_of, whole_text

# 迂回の可否（ruleset の `current_user_can_bypass`）の強さ。弱いほうを全体の値にする。`always`・`pull_requests_only` だけが
# 本番の PR を越えられる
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
# 規則のパラメータの項目・merge queue の規則の種類・merge queue のマージの方式の項目
PARAMETERS, QUEUE_RULE, QUEUE_METHOD = "parameters", "merge_queue", "merge_method"


class RuleFacts(NamedTuple):
    """本番ブランチの ruleset と従来のブランチ保護を重ねた事実（#3672 の I10）。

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
    params = [(r.get("type"), r.get(PARAMETERS) if isinstance(r.get(PARAMETERS), dict) else {}) for r in rules]
    reviews = [_review_count(p) for kind, p in params if kind == PULL_REQUEST_RULE]
    up_to_date = any(kind == REQUIRED_RULE and p.get("strict_required_status_checks_policy") for kind, p in params)
    queues = [p for kind, p in params if kind == QUEUE_RULE]
    queue_method = queues[0].get(QUEUE_METHOD) if queues else None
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


# --- GitHub のルールセットのパターン（画面モックの規則と共有する） ---------------------------------------------------------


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
# `comment_edits_of` が返す辞書のキー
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
