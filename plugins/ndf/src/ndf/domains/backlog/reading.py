"""棚卸しに要る読み取り（`ndf issues read`。#7596）。

どの読み取りも Issue の承認の検証（`approval.Gate`）を通す。本文は、渡してよい内容（基準の内容）だけを返す。確かめ待ちの Issue は、
番号・題・作成した人・確かめ待ちであることだけを返す。検索の一致した箇所と、PR の本文は、だれが書いたものでも返さない。
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from types import ModuleType
from typing import Any, NamedTuple, Optional

from ndf.adapters.git import Git
from ndf.adapters.github import GitHub
from ndf.domains.backlog import issues_gh, issues_redmine, settle
from ndf.domains.backlog.approval import Gate, Seen

# 行の `result`: 渡してよい内容のまま・ほかの人の書き換えを除いた内容・確かめ待ち（本文を伏せた）
READABLE, REWRITTEN, WAITING = "readable", "rewritten", "waiting"
_LOG_FORMAT = "--format=%H%x00%cI%x00%s"


class Page(NamedTuple):
    """読んだ行 `items` と、検証できなかった Issue の知らせ `notes`。`next` は続きの始まりの番号（残りが無ければ None）。"""

    items: list[dict[str, Any]]
    notes: list[str]
    next: Optional[int] = None


def _issue_row(issue: dict[str, Any], seen: Seen, module: ModuleType, with_body: bool = True) -> dict[str, Any]:
    """Issue 1 件の行。`issue` は管理先の今の値で、題と本文は検証の回答 `seen` のものだけを使う（確かめ待ちの題を除く）。"""
    n = issue["number"]
    head = {"kind": "issue", "name": f"#{n}", "number": n, "author": seen.author}
    if seen.content is None:
        return {**head, "result": WAITING, "title": issue["title"]}
    row = {**head, "result": READABLE if seen.is_settled else REWRITTEN, "title": seen.content.title}
    # 本文のほかに、そのまま写す項目
    facts = ("state", "milestone", "labels", "parent", "created_at", "updated_at")
    row.update({key: issue[key] for key in facts if key in issue})
    if with_body:
        body = seen.content.body
        row["body"] = issues_redmine.human_part(body) if module is issues_redmine else body
    return row


def _fault_notes(faults: Sequence[tuple[int, str]]) -> list[str]:
    return [f"#{n} は承認を検証できないので、本文を伏せた: {why}" for n, why in faults if why]


def open_page(issues: Sequence[dict[str, Any]], module: ModuleType, gate: Gate, start: int, most: int) -> Page:
    """開いた Issue `issues`（番号の順）のうち、番号が `start` 以上のもの。合わせて `most` 文字に収まる分だけを返す（1 件は必ず返す）。"""
    items: list[dict[str, Any]] = []
    faults: list[tuple[int, str]] = []
    for issue in issues:
        if issue["number"] < start:
            continue
        seen = gate.look(issue["number"])
        row = _issue_row(issue, seen, module)
        most -= len(json.dumps(row, ensure_ascii=False))
        if items and most < 0:
            return Page(items, _fault_notes(faults), issue["number"])
        items.append(row)
        faults.append((issue["number"], seen.fault))
    return Page(items, _fault_notes(faults))


def one_issue(module: ModuleType, target: Any, gate: Gate, number: int) -> Page:
    """Issue 1 件（開いたものも閉じたものも）。渡してよいものには、親子・実装の PR の番号と、渡せるコメントを添える。"""
    issue = module.issue(target, number)
    seen = gate.look(number)
    if seen.content is None:
        return Page([_issue_row(issue, seen, module)], _fault_notes([(number, seen.fault)]))
    links = issues_redmine.ticket_links(target, number) if module is issues_redmine else issues_gh.issue_links(target, number)
    return Page([{**_issue_row(issue, seen, module), **links, "comments": gate.comments(number)}], [])


def found_issues(module: ModuleType, target: Any, gate: Gate, words: str, most: int) -> tuple[Page, bool]:
    """`words` で探した Issue の題と状態（本文は付けない）の、先頭の `most` 件。2 つ目は、当たりをすべて返せたか。"""
    find = issues_redmine.search_tickets if module is issues_redmine else issues_gh.search_issues
    rows, complete = find(target, words, most)
    seen = [(row, gate.look(row["number"])) for row in rows]
    items = [_issue_row(row, answer, module, with_body=False) for row, answer in seen]
    return Page(items, _fault_notes([(row["number"], answer.fault) for row, answer in seen])), complete


def pull_row(gh: GitHub, number: int) -> dict[str, Any]:
    """PR の状態と、変えたファイル。本文は返さない。"""
    pull = gh.pull(number)
    return {"kind": "pull", "name": f"#{number}", "number": number, "title": pull.title, "author": pull.author,
            "result": "merged" if pull.merged else pull.state, "files": sorted(settle.pull_patches(gh, number))}  # fmt: skip


def commit_rows(git: Git, revs: str, path: Optional[str], most: int) -> list[dict[str, Any]]:
    """コミットの履歴（新しい順の `most` 件）。`revs` は ref か範囲、`path` は絞るパス。"""
    text = git.log_of(revs, f"-{most}", _LOG_FORMAT, paths=() if path is None else (path,))
    commits = [line.split("\0") for line in text.splitlines() if line]
    return [{"kind": "commit", "name": sha, "result": "commit", "title": subject, "at": at} for sha, at, subject in commits]
