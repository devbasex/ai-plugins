"""棚卸しが、対応する Issue の無い開いている PR を拾い、決めた扱いを反映する（#7121）。

拾うのは本人の担当と担当者のいない PR で、書き込み権限のある人か、このリポジトリのブランチから bot が出したもの。引数で制約を外せる。
次の PR は拾わない: closing keywords で閉じる Issue がある・開いている Issue の本文に `LINK` の行がある・`ndf run` が出した・
版上げの PR・流している・計画で流すともう決めた（`planned_pulls`）。

扱い（`HANDLINGS`）と理由は、規則で決まる依存の更新の PR は `stocktake_updates` が、ほかは AI が決め（#8175）、反映はここが行う。反映の直前に PR を読み直し、拾う対象から外れた PR は変えない。
進める PR はマージせずに計画へ渡す: 計画が流す棚卸し（`stocktake_run`）では結果の行を `stocktake` が、人が流す棚卸しでは
`ndf supervisor --settle-pulls` のメッセージが、計画へ入れる（`planned_pulls.plan_settled`）。
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.adapters import github_create, publish
from ndf.adapters.github import GitHub
from ndf.adapters.github_pulls import closing_keyword_issues, head_in_repo, pull_url, text_of
from ndf.core import branch_strategy, tracker
from ndf.domains.backlog import actions, sub_scope
from ndf.domains.queue import authors, dependency_services, start_waits, take_ready
from ndf.domains.queue.scope import is_issue, scope_of
from ndf.domains.release import names_decide
from ndf.domains.run import quickfix
from ndf.domains.run.issues import GitHubIssues
from ndf.domains.run.pr_text import ISSUE_LINE
from ndf.domains.run.spend import Spend
from ndf.domains.run.trackers import Tracker, scope_covers

LIST_OPTION, SETTLE_OPTION = "--pulls", "--settle-pulls"
# 扱いを決める AI の指示と回答の形
PROMPT, SCHEMA = "workflow/queue/stocktake-pulls.md", "workflow/queue/stocktake-pulls.schema.json"
# 計画へ PR を渡すメッセージの種類
MESSAGE = "pulls"
# 扱い（`SCHEMA` の `action`）→ 人が読む語
PROCEED, LINK_ISSUE, FILE, CLOSE, ASK = "proceed", "link", "file", "close", "ask"
HANDLINGS = {
    PROCEED: "そのまま進める",
    LINK_ISSUE: "関わる Issue に結び付ける",
    FILE: "Issue を作って計画に入れる",
    CLOSE: "閉じる",
    ASK: "人に聞く",
}
# 計画へ渡すもののある扱い
PLANNING = (PROCEED, FILE)
# Issue の本文に置く、対応する PR の行の頭。この行のある開いている Issue を、PR に対応する Issue とみなす
LINK = "- 対応する PR: "
# 材料に載せる PR の本文の文字数（1 件ごと）
BODY = 1000
UNREAD = "本人を GitHub から読めないので、担当者のいない PR だけを見て、担当者は付けない"
_FACTS = (
    "mergeable closingIssuesReferences(first: 1) { totalCount } files(first: 50) { nodes { path additions deletions } }"
    " commits(last: 1) { nodes { commit { statusCheckRollup { state } } } }"
)


class Refused(Exception):
    """決めた扱いを反映しない理由。"""


class Board(NamedTuple):
    """拾った PR と結び付けてよい Issue（番号 → REST の行）、PR ごとの GraphQL の事実（`_FACTS`）、本人の ID、知らせる文、
    依存の更新の外部サービスが出した開いている PR のすべて（番号 → REST の行。棚卸しが扱わないものも含む）。"""

    pulls: dict[int, dict[str, Any]]
    issues: dict[int, dict[str, Any]]
    facts: dict[int, dict[str, Any]]
    me: Optional[int]
    note: Optional[str]
    updates: dict[int, dict[str, Any]] = {}


class Settled(NamedTuple):
    """PR ごとの結果の行（`_row`）と、知らせる文（無ければ None）と、扱いを決めた AI の使用量。"""

    rows: list[dict[str, Any]]
    note: Optional[str] = None
    spent: Spend = Spend()


class Desk(NamedTuple):
    """棚卸しが PR を読み書きする口。`skip` は計画がもう持つ番号、`everyone` は担当者と作者の制約を外す指示。"""

    hub: GitHub
    issues: Tracker
    main: Path
    env: Mapping[str, str]
    skip: Collection[int] = ()
    everyone: bool = False


def _written_by_run(row: Mapping[str, Any], desk: Desk, formats: names_decide.NameFormats) -> bool:
    """`ndf run` が Issue・即時修正・版上げのために出した PR か。自分の工程が進めるので、棚卸しは扱わない。"""
    ref, body = str(row["head"]["ref"]), text_of(row["body"])
    made = tracker.run_issue(ref, desk.main) is not None or formats.is_assembled_branch(ref)
    return made or body.startswith(ISSUE_LINE) or quickfix.MARK in body


def _formats(main: Path) -> names_decide.NameFormats:
    """版上げのブランチの名前の書式。ブランチ戦略の設定が無いか壊れていれば既定の書式。"""
    try:
        return names_decide.formats_of(branch_strategy.load(main).section["release"])
    except branch_strategy.StrategyError:  # 設定の無いリポジトリでも、既定の名前の版上げの PR は見分ける
        return names_decide.NameFormats(None)


def _trusted(hub: GitHub, row: Mapping[str, Any]) -> bool:
    """書き込み権限のある人の PR か、このリポジトリのブランチから bot が出した PR か（ブランチを push できた bot は書き込み権限を持つ）。"""
    return (_is_bot(row) and head_in_repo(row["head"], hub.repo)) or authors.written_by_trusted(hub, row)


def _is_bot(row: Mapping[str, Any]) -> bool:
    return row["user"] is not None and row["user"]["type"] == "Bot"


def _closes_issue(row: Mapping[str, Any], facts: Mapping[str, Any], repo: str) -> bool:
    """マージで閉じる Issue のある PR か。GitHub は既定のブランチ宛ての PR だけを数えるので、本文の closing keywords も見る。"""
    return bool(facts["closingIssuesReferences"]["totalCount"] or closing_keyword_issues(text_of(row["body"]), repo))


def _linked(rows: Sequence[Mapping[str, Any]], repo: str) -> set[int]:
    """開いている Issue の本文の `LINK` の行が指す PR。"""
    line = re.compile(re.escape(LINK + pull_url(repo, 0)[:-1]) + r"(\d+)\b")
    return {int(n) for r in rows for n in line.findall(text_of(r["body"]))}


def _in_scope(scope: Optional[Mapping[str, str]], row: Mapping[str, Any]) -> bool:
    """Issue か PR が棚卸しの範囲の中か。範囲の設定が無ければすべて中。"""
    return scope is None or scope_covers(scope, row)


def _handled_pulls(
    desk: Desk,
    pulls: Sequence[dict[str, Any]],
    opened: Sequence[Mapping[str, Any]],
    scope: Optional[Mapping[str, str]],
    me: Optional[int],
) -> dict[int, dict[str, Any]]:
    """開いている PR `pulls` のうち、棚卸しが扱ってよいもの。飛ばすもの・流している最中のもの・`ndf run` が出したもの・範囲の外・ほかの人のものは除く。"""
    hub = desk.hub
    formats, skip = _formats(desk.main), {*desk.skip, *_linked(opened, hub.repo)}
    found = {}
    for row in pulls:
        if row["number"] in skip or start_waits.running_of(row) or _written_by_run(row, desk, formats):
            continue
        if _in_scope(scope, row) and (desk.everyone or (authors.is_free(row, me) and _trusted(hub, row))):
            found[int(row["number"])] = row
    return found


def read_board(desk: Desk) -> Board:
    """棚卸しが扱う PR と、結び付けてよい Issue（ほかの人の担当でない、開いている Issue）を読む。"""
    hub = desk.hub
    me, my_issue_id = GitHubIssues.of(hub).my_id(), desk.issues.my_id()
    opened = [r for r in desk.issues.open_rows() if is_issue(r)]
    scope = scope_of(str(desk.main), desk.env) if sub_scope.stocktake_scope(desk.main, desk.env) is not None else None
    pulls = hub.pages(f"/repos/{hub.repo}/pulls", {"state": "open"})
    found = _handled_pulls(desk, pulls, opened, scope, me)
    facts = hub.nodes(found, "pullRequest", _FACTS) if found else {}
    alone = {n: row for n, row in sorted(found.items()) if facts[n] and not _closes_issue(row, facts[n], hub.repo)}
    mine = {int(r["number"]): r for r in opened if (desk.everyone or authors.is_free(r, my_issue_id)) and _in_scope(scope, r)}
    updates = {int(row["number"]): row for row in pulls if dependency_services.service_of(row, hub.repo) is not None}
    return Board(alone, mine, facts, me, UNREAD if me is None else None, updates)


def _update_service(row: Mapping[str, Any], repo: str) -> Optional[str]:
    """PR を出した、依存の更新の外部サービスの名前。ほかの PR なら None。"""
    service = dependency_services.service_of(row, repo)
    return None if service is None else service.name


def material(board: Board, repo: str) -> dict[str, Any]:
    """扱いを決める材料: 拾った PR と、結び付けてよい Issue の番号と題。"""
    pulls = []
    for number, row in board.pulls.items():
        facts = board.facts[number]
        commits = facts["commits"]["nodes"]
        rollup = commits[-1]["commit"]["statusCheckRollup"] if commits else None
        pulls.append({
            "pr": number, "url": pull_url(repo, number), "title": row["title"], "author": row["user"] and row["user"]["login"],
            "bot": _is_bot(row), "draft": row["draft"], "fork": not head_in_repo(row["head"], repo),
            "update_service": _update_service(row, repo), "holders": [a["login"] for a in github_create.assigned(row)], "labels": [m["name"] for m in row["labels"]],
            "base": row["base"]["ref"], "head": row["head"]["ref"], "created_at": row["created_at"], "updated_at": row["updated_at"],
            "mergeable": facts["mergeable"], "ci": rollup and rollup["state"], "files": facts["files"]["nodes"],
            "body": text_of(row["body"])[:BODY],
        })  # fmt: skip
    return {"pulls": pulls, "issues": [{"issue": n, "title": r["title"]} for n, r in sorted(board.issues.items())]}


def decision_errors(answer: Any) -> list[str]:
    """人か会話が書いた扱いの JSON の誤り。無ければ空。"""
    return contracts.schema_errors(answer, SCHEMA)


def _row(decision: Mapping[str, Any], pull: Optional[Mapping[str, Any]], **more: Any) -> dict[str, Any]:
    """結果の 1 行。`error` は扱いを反映しなかった理由、`issue` は結び付けたか作った Issue、`assigned` は本人に付けたか。"""
    title, at = (None, None) if pull is None else (pull["title"], pull["updated_at"])
    base = {"pr": decision["pr"], "title": title, "action": decision["action"], "reason": decision["reason"]}
    return {**base, "issue": None, "assigned": False, "error": None, "updated_at": at, **more}


def _proceed(desk: Desk, board: Board, pull: Mapping[str, Any], decision: Mapping[str, Any]) -> dict[str, Any]:
    """進められる PR かを確かめ、担当者がいなければ本人を付ける。計画へは呼び手が渡す。"""
    if not head_in_repo(pull["head"], desk.hub.repo):
        raise Refused("フォークから出ているので、計画では流せない")
    if pull["draft"]:
        raise Refused("下書きなので進めない")
    if authors.holders(pull) or board.me is None:
        return {}
    assigned = take_ready.take_one(GitHubIssues.of(desk.hub), board.me, pull["number"])
    if assigned is None and not desk.everyone:
        raise Refused("読んだ後に、ほかの人が担当になった")
    if assigned is False:
        raise Refused("担当者に本人が付かなかった")
    return {"assigned": assigned is True}


def _link_section(desk: Desk, pull: Mapping[str, Any], reason: str) -> str:
    return (
        f"## 対応する PR\n\n{LINK}{pull_url(desk.hub.repo, pull['number'])}\n- 棚卸しの理由: {reason}\n"
        "- この Issue を実装するときは、PR の変更を使うか、使わないなら PR を閉じる\n"
    )


def _link(desk: Desk, board: Board, pull: Mapping[str, Any], decision: Mapping[str, Any]) -> dict[str, Any]:
    """関わる Issue の本文に、対応する PR として書く。作者の PR は変えない。"""
    number = decision["issue"]
    if number not in board.issues:
        raise Refused(f"結び付ける Issue が、開いている本人の担当か担当者のいない Issue でない: {number}")
    desk.issues.append(number, _link_section(desk, pull, decision["reason"]))
    return {"issue": number}


def _file_issue(desk: Desk, board: Board, pull: Mapping[str, Any], decision: Mapping[str, Any]) -> dict[str, Any]:
    """PR に対応する Issue を、本人の担当で作る。流してよい範囲へは計画が入れる（`planned_pulls.plan_settled`）。"""
    if (service := _update_service(pull, desk.hub.repo)) is not None:  # Issue を作ると、サービスの PR と同じ更新が 2 つになる（#7705）
        raise Refused(f"{service} の更新の PR なので、Issue を作らない。直しが必要なら、そのまま進めると計画が PR の中で直す")
    if not decision["issue_title"] or not decision["issue_body"]:
        raise Refused("作る Issue の題か本文が無い")
    body = f"{decision['issue_body']}\n\n{_link_section(desk, pull, decision['reason'])}"
    return {"issue": int(desk.issues.create(decision["issue_title"], body)["number"])}


def _close_pull(desk: Desk, board: Board, pull: Mapping[str, Any], decision: Mapping[str, Any]) -> dict[str, Any]:
    """置き換わったか不要だと示すものを PR に書いてから閉じる。ブランチは消さないので、開き直せる。"""
    if not decision["evidence"]:
        raise Refused("置き換わったか不要だと示すものが無いので閉じない")
    GitHubIssues.of(desk.hub).comment(pull["number"], f"棚卸しで閉じた。理由: {decision['reason']}\n\n示すもの: {decision['evidence']}")
    desk.hub.close_pull(pull["number"])
    return {}


def _leave_as_is(desk: Desk, board: Board, pull: Mapping[str, Any], decision: Mapping[str, Any]) -> dict[str, Any]:
    """何も変えない。理由は結果に出る。"""
    return {}


_SETTLERS: dict[str, Callable[[Desk, Board, Mapping[str, Any], Mapping[str, Any]], dict[str, Any]]] = {
    PROCEED: _proceed,
    LINK_ISSUE: _link,
    FILE: _file_issue,
    CLOSE: _close_pull,
    ASK: _leave_as_is,
}


def answered_rows(answer: Mapping[str, Any]) -> list[dict[str, Any]]:
    """扱いを決めた回答（`SCHEMA` の形）の、PR ごとの行。"""
    return list(answer["decisions"])


def needs_plan(answer: Mapping[str, Any]) -> bool:
    """決めた扱い（`SCHEMA` の形）に、計画へ渡すものがあるか。"""
    return any(d["action"] in PLANNING for d in answered_rows(answer))


def settle(desk: Desk, answer: Mapping[str, Any]) -> Settled:
    """決めた扱い（`SCHEMA` の形）を反映する。"""
    return settle_rows(desk, answered_rows(answer))


def settle_rows(desk: Desk, decisions: Sequence[Mapping[str, Any]]) -> Settled:
    """PR ごとの扱い（`answered_rows` の行）を反映する。今は対象でない PR（ほかの人の担当になった・閉じたなど）は変えず、1 件の失敗で残りを止めない。"""
    board = read_board(desk)
    rows = []
    for decision in {d["pr"]: d for d in decisions}.values():
        pull = board.pulls.get(decision["pr"])
        try:
            if pull is None:
                raise Refused("棚卸しが扱う PR でない（閉じた・対応する Issue がある・ほかの人の担当・書き込み権限の無い人の PR など）")
            rows.append(_row(decision, pull, **_SETTLERS[decision["action"]](desk, board, pull, decision)))
        except (*actions.ERRORS, publish.SteadySecret, Refused) as exc:
            rows.append(_row(decision, pull, error=str(exc)))
    left = [n for n in board.pulls if n not in {r["pr"] for r in rows}]
    notes = [board.note] if board.note else []
    notes += [f"扱いを決めていない PR: {' '.join(f'#{n}' for n in left)}"] if left else []
    return Settled(rows, "。".join(notes) if notes else None)


def handed(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """結果の行のうち、計画へ渡すもの（流す PR と、作った Issue）。"""
    return [dict(r) for r in rows if r["action"] in PLANNING and r["error"] is None]


def asking_text(row: Mapping[str, Any]) -> str:
    """人に聞くと決めた PR の文。回答の反映の仕方を添える。"""
    how = f"決めた扱いは ndf supervisor {SETTLE_OPTION} で反映する。不要なら GitHub で PR を閉じる"
    return f"対応する Issue の無い PR #{row['pr']}「{row['title']}」をどう扱うか: {row['reason']}。{how}"


def rows_text(rows: Sequence[Mapping[str, Any]], shown: Callable[[int], str] = tracker.issue_ref) -> str:
    """結果の行の文: PR ごとの扱いと理由、本人に付けた番号。無ければ空。`shown` は結び付けた Issue の番号の書き方で、PR には使わない。"""
    if not rows:
        return ""
    said = "・".join(_one_text(r, shown) for r in rows)
    mine = [f"#{r['pr']}" for r in rows if r["assigned"]]
    return f"対応する Issue の無い PR {len(rows)} 件: {said}" + (f"。本人に付けた PR: {' '.join(mine)}" if mine else "")


def _one_text(row: Mapping[str, Any], shown: Callable[[int], str]) -> str:
    to = f" {shown(row['issue'])}" if row["issue"] is not None else ""
    failed = f"。反映していない: {row['error']}" if row["error"] is not None else ""
    return f"#{row['pr']} {HANDLINGS[row['action']]}{to}（{row['reason']}{failed}）"
