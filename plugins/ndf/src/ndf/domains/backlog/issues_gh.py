"""GitHub のアダプター（`ndf.adapters.github`）越しの Issue・マイルストーン・親の読み書き。

親の照会は、親が無いことを HTTP の状態（404）で読む。例外の文の字面では判定しない（#2701）。
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from typing import Any, Optional
from urllib.parse import quote

from ndf.adapters import github_create
from ndf.adapters.github import PER_PAGE, GitHub, GitHubError, text_of
from ndf.contracts import limits

# 担当者は 1 つの Issue に 10 人まで付く
ISSUE_FIELDS = (
    "number title body createdAt updatedAt milestone { title } labels(first: 50) { nodes { name } } parent { number }"
    " holders: assignees(first: 10) { nodes { databaseId } }"
)
_LINK_FIELDS = (
    "createdAt closedAt parent { number } subIssues(first: 100) { nodes { number } }"
    " closers: closedByPullRequestsReferences(first: 50, includeClosedPrs: true) { nodes { number } }"
)
_CLOSED_PAGE = (
    "query($owner: String!, $name: String!, $since: DateTime!, $after: String) { repository(owner: $owner, name: $name) {"
    f" issues(states: [CLOSED], filterBy: {{since: $since}}, first: {PER_PAGE}, after: $after) {{"
    " pageInfo { hasNextPage endCursor } nodes { number closedAt milestone { title } } } } }"
)
_MILESTONE_PAGE = (
    "query($owner: String!, $name: String!, $after: String) { repository(owner: $owner, name: $name) {"
    f" milestones(first: {PER_PAGE}, after: $after, states: [OPEN, CLOSED]) {{"
    " pageInfo { hasNextPage endCursor } nodes { number title description } } } }"
)
NOT_FOUND = 404
UNPROCESSABLE = 422


def get_or_none(gh: GitHub, path: str, params: Optional[dict[str, Any]] = None, missing: tuple[int, ...] = (NOT_FOUND,)) -> Any:
    """REST の GET の本文。HTTP の状態が `missing` なら無いとみなして None、ほかの失敗は `GitHubError` のまま投げる。"""
    try:
        return gh.rest("GET", path, params=params)
    except GitHubError as exc:
        if exc.status not in missing:
            raise
        return None


def _milestone_title(ms: Any) -> Optional[str]:
    """マイルストーンの題（無ければ None）。"""
    return text_of(ms["title"]) if isinstance(ms, dict) else None


def _issue_path(gh: GitHub, n: int, tail: str = "") -> str:
    """課題の REST のパス（`tail` は `/labels` などの続き）。"""
    return f"/repos/{gh.repo}/issues/{int(n)}{tail}"


def _issue_raw(gh: GitHub, n: int) -> dict[str, Any]:
    """課題の REST の GET の応答。"""
    return gh.rest("GET", _issue_path(gh, n))


def _issue(raw: dict[str, Any]) -> dict[str, Any]:
    parent = raw["parent"] if "parent" in raw else None
    return {
        "number": int(raw["number"]),
        "title": text_of(raw["title"]),
        "body": text_of(raw["body"]),
        # open の課題だけを読む（要約値が状態も含む）
        "state": "open",
        "milestone": _milestone_title(raw["milestone"]),
        "labels": [text_of(n["name"]) for n in raw["labels"]["nodes"]],
        "created_at": text_of(raw["createdAt"]),
        "updated_at": text_of(raw["updatedAt"]),
        "parent": int(parent["number"]) if isinstance(parent, dict) else None,
        "holders": [int(a["databaseId"]) for a in raw["holders"]["nodes"]],
    }


def open_issues(gh: GitHub) -> list[dict[str, Any]]:
    """open の Issue（PR を除く）を番号の順にすべて読む。"""
    numbers = gh.issue_numbers(state="OPEN")
    got = gh.nodes(numbers, "issue", ISSUE_FIELDS)
    return [_issue(raw) for _, raw in sorted(got.items()) if raw]


def _graphql_pages(gh: GitHub, query: str, variables: dict[str, Any], key: str, what: str) -> Iterator[list[dict[str, Any]]]:
    """GraphQL の接続 `key` を after のカーソルで送り、ページごとの nodes を返す。`github.list-pages` ページを超えたら `GitHubError`。"""
    pages = int(limits.value("github.list-pages", "count"))
    after: Optional[str] = None
    for _ in range(pages):
        conn = gh.repository(query, {**variables, "after": after})[key]
        yield conn["nodes"]
        if not conn["pageInfo"]["hasNextPage"]:
            return
        after = conn["pageInfo"]["endCursor"]
    raise GitHubError(f"{what}が {pages} ページを超えた（github.list-pages）")


def closed_since(gh: GitHub, since: str) -> list[dict[str, Any]]:
    """`since`（ISO 8601）より後に閉じた Issue の番号とマイルストーンの題。`github.list-pages` ページを超えたら `GitHubError`。"""
    out: list[dict[str, Any]] = []
    for nodes in _graphql_pages(gh, _CLOSED_PAGE, {"since": since}, "issues", "閉じた Issue の一覧"):
        for raw in nodes:
            if text_of(raw["closedAt"]) >= since:
                out.append({"number": int(raw["number"]), "milestone": _milestone_title(raw["milestone"])})
    return out


def milestone_rows(gh: GitHub) -> dict[str, dict[str, Any]]:
    """マイルストーンの題 → {number, description}（open と closed）。`github.list-pages` ページを超えたら `GitHubError`。"""
    out: dict[str, dict[str, Any]] = {}
    for nodes in _graphql_pages(gh, _MILESTONE_PAGE, {}, "milestones", "マイルストーンの一覧"):
        out.update({text_of(m["title"]): {"number": int(m["number"]), "description": text_of(m.get("description"))} for m in nodes})
    return out


def milestones(gh: GitHub) -> dict[str, int]:
    """マイルストーンの題 → 番号（open と closed）。"""
    return {title: row["number"] for title, row in milestone_rows(gh).items()}


def set_milestone_description(gh: GitHub, number: int, description: str) -> None:
    gh.rest("PATCH", f"/repos/{gh.repo}/milestones/{int(number)}", {"description": description})


def set_milestone(gh: GitHub, n: int, number: Optional[int]) -> None:
    gh.rest("PATCH", _issue_path(gh, n), {"milestone": number})


def issue(gh: GitHub, n: int) -> dict[str, Any]:
    """Issue の今の題・本文・状態・マイルストーン・ラベル・更新の時刻・担当者（REST）。"""
    raw = _issue_raw(gh, n)
    labels = raw["labels"] if isinstance(raw.get("labels"), list) else []
    return {
        "number": int(n),
        "title": text_of(raw.get("title")),
        "body": text_of(raw.get("body")),
        "state": text_of(raw.get("state")).lower(),
        "milestone": _milestone_title(raw.get("milestone")),
        "labels": [text_of(lb["name"]) if isinstance(lb, dict) else text_of(lb) for lb in labels],
        "updated_at": text_of(raw.get("updated_at")),
        "holders": [int(a["id"]) for a in github_create.assigned(raw)],
    }


def issue_links(gh: GitHub, n: int) -> dict[str, Any]:
    """Issue の親・子・実装の PR（閉じるもの）の番号と、作成した・閉じた時刻。"""
    raw = gh.nodes([n], "issue", _LINK_FIELDS)[int(n)]
    return dict(
        parent=None if raw["parent"] is None else int(raw["parent"]["number"]),
        children=[int(c["number"]) for c in raw["subIssues"]["nodes"]],
        pulls=[int(p["number"]) for p in raw["closers"]["nodes"]],
        created_at=text_of(raw["createdAt"]),
        closed_at=raw["closedAt"],
    )


def search_issues(gh: GitHub, words: str, most: int) -> tuple[list[dict[str, Any]], bool]:
    """`words` で探した Issue（閉じたものも）の番号・題・状態の先頭の `most` 件と、当たりをすべて返せたか。

    `words` に別のリポジトリの絞りを書いても、このリポジトリの Issue だけを返す。"""
    got = gh.rest("GET", "/search/issues", params={"q": f"{words} repo:{gh.repo} is:issue", "per_page": most})
    # Issue の画面の URL は `/<リポジトリ>/issues/<番号>`。PR（`/pull/<番号>`）と別のリポジトリの Issue は落とす
    here = f"/{gh.repo}/issues/".lower()
    mine = [r for r in got["items"] if here in text_of(r["html_url"]).lower()]
    rows = [{"number": int(r["number"]), "title": text_of(r["title"]), "state": text_of(r["state"])} for r in mine]
    return rows, not got["incomplete_results"] and got["total_count"] <= len(got["items"])


def my_id(gh: GitHub) -> Optional[int]:
    """Issue の担当者と照らす本人（token の利用者）の ID。読めないか、担当者になれないボットなら None（#7113）。"""
    me = gh.viewer()
    return None if me.account_id <= 0 or me.login.endswith("[bot]") else me.account_id


def patch_issue(gh: GitHub, n: int, patch: dict[str, Any]) -> None:
    gh.rest("PATCH", _issue_path(gh, n), patch)


def add_labels(gh: GitHub, n: int, labels: list[str]) -> None:
    gh.rest("POST", _issue_path(gh, n, "/labels"), {"labels": labels})


def remove_label(gh: GitHub, n: int, label: str) -> None:
    """ラベルを外す。名前の `/` を別のパスにしないため、パスの 1 区切りとして符号化する。"""
    gh.rest("DELETE", _issue_path(gh, n, f"/labels/{quote(label, safe='')}"))


def create_issue(gh: GitHub, title: str, body: str, labels: list[str]) -> int:
    """Issue を起票し、番号を返す。担当者は本人。"""
    return int(github_create.create_issue(gh, title, body, labels)["number"])


def issue_state(gh: GitHub, n: int) -> str:
    """Issue の状態（`open`・`closed`）。"""
    return text_of(_issue_raw(gh, n)["state"]).lower()


def _issue_id(gh: GitHub, n: int) -> int:
    return int(_issue_raw(gh, n)["id"])


def parent_of(gh: GitHub, n: int) -> Optional[int]:
    """Issue の親の番号。親が無ければ（HTTP 404）None。ほかの失敗は `GitHubError` のまま投げる。"""
    raw = get_or_none(gh, _issue_path(gh, n, "/parent"))
    return None if raw is None else int(raw["number"])


def set_parent(gh: GitHub, n: int, parent: Optional[int], current: Optional[int]) -> None:
    """Issue の親を `parent` へ付け直す。None なら今の親から外す。今と同じなら何もしない。"""
    if parent == current:
        return
    sub_id = _issue_id(gh, n)
    if parent is None:
        gh.rest("DELETE", _issue_path(gh, current, "/sub_issue"), {"sub_issue_id": sub_id})
        return
    gh.rest("POST", _issue_path(gh, parent, "/sub_issues"), {"sub_issue_id": sub_id, "replace_parent": True})


# REST の Issue の行の、閉じた時刻の項目（開いていれば None）
CLOSED_AT = "closed_at"
# `closed_state` の値: 完了で閉じた（理由の無い閉じ方を含む）・「やらない」で閉じた・開いている
COMPLETED, NOT_PLANNED, OPEN = STATES = ("completed", "not_planned", "open")


def closed_state(row: Mapping[str, Any]) -> str:
    """REST の Issue の行の状態（`STATES` のどれか）。"""
    if row["state"] == OPEN:
        return OPEN
    return NOT_PLANNED if row["state_reason"] == NOT_PLANNED else COMPLETED


def state_fields(state: str) -> dict[str, Optional[str]]:
    """状態 `state`（`STATES` のどれか）を表す、REST の Issue の行の項目（`closed_state` の逆）。"""
    return {"state": OPEN, "state_reason": None} if state == OPEN else {"state": "closed", "state_reason": state}


def close_with_comment(gh: GitHub, n: int, body: str) -> None:
    """証拠をコメントに書いてから Issue を閉じる。"""
    gh.rest("POST", _issue_path(gh, n, "/comments"), {"body": body})
    gh.rest("PATCH", _issue_path(gh, n), {"state": "closed", "state_reason": "completed"})
