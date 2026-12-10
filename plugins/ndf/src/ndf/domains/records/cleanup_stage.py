"""クリーンアップを終えた PR が閉じる課題に、工程「クリーンアップ」の記録を付ける口（N8a・#1893）。

クリーンアップの本体（`ndf worktree merged`）が終わった後に呼ぶ。課題ごとに本文の進行のセクションを読み、行が未チェックなら
チェックを付けて本文を書き直す（確認の記録・進捗記録と同じ `ndf.core.issue_body.rewrite` を通す）。記録済みの課題は
もう一度実行しない。管理先が Redmine のリポジトリでは、PR の本文の `Refs redmine#<番号>` のチケットの本文に記録し、記録を書けたチケットの
コピーと反映済みの下書きを消す（`cleanup_tickets`。#5418）。読めない・書けない・本文のロックを用意できないか取れない Issue は failed にし、クリーンアップの本体は戻さない（結果は欠けの
残る終わり）。
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional

from filelock import Timeout

from ndf.adapters.git import GitError
from ndf.adapters.github import GitHub, GitHubError, text_of
from ndf.core import issue_body, tracker
from ndf.domains import tickets
from ndf.domains.records import close_decide as cd
from ndf.domains.release import acceptance_record
from ndf.domains.tickets import read as tickets_read
from ndf.domains.tickets import write as tickets_write

# 結果の items の result の語
RECORDED, SKIPPED, FAILED = "recorded", "skipped", "failed"
# PR が閉じる課題を読むクエリ（上限は 1 つの PR が閉じる課題の数として十分な件数）
_CLOSING = "closingIssuesReferences(first: 50) { nodes { number } }"


def closing_issues(hub: GitHub, prs: Iterable[int], prefix: str = "") -> dict[int, list[int]]:
    """PR ごとの閉じる Issue の番号。読めなければ `GitHubError`。

    `prefix` があれば（`redmine`）、同じ 1 回の照会で PR の本文を読み、`Refs {prefix}#<番号>` の番号を集める。チケットを指す PR は
    GitHub の closing keywords を持たず、`closingIssuesReferences` は空になるためである。"""
    if prefix:
        found = hub.nodes(prs, "pullRequest", "body")
        return {pr: list(acceptance_record.referenced_issues(text_of(node.get("body")), hub.repo, prefix)) for pr, node in found.items()}
    got = hub.nodes(prs, "pullRequest", _CLOSING)
    out: dict[int, list[int]] = {}
    for pr, node in got.items():
        refs = node["closingIssuesReferences"] if "closingIssuesReferences" in node else None
        nodes = refs["nodes"] if isinstance(refs, dict) and isinstance(refs.get("nodes"), list) else []
        out[pr] = [int(n["number"]) for n in nodes if isinstance(n, dict) and isinstance(n.get("number"), int)]
    return out


def _stamp() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d %H:%M")


# 番号と、本文を書く間に上書きした履歴（`issue_body.Rewritten.overwritten`）
Overwritten = list[tuple[int, Optional[tuple[tracker.Overwrite, ...]]]]


def record_issue(
    store: issue_body.BodyStore, locks: issue_body.BodyLocks, issue: int, stamp: str, overwritten: Optional[Overwritten] = None
) -> dict[str, Any]:
    """Issue 1 件に工程「クリーンアップ」の記録を付け、結果の項目を返す。上書きした履歴は、`overwritten` を渡せばそこへ足す。"""
    try:
        got = issue_body.rewrite(store, locks, issue, lambda body: cd.mark_stage(body, cd.CLEANUP_STAGE, stamp) or body)
    except (GitError, GitHubError, *tickets.FAILURES, Timeout, issue_body.LockError) as exc:
        return {"issue": issue, "result": FAILED, "reason": str(exc)}
    if overwritten is not None:
        overwritten.append((issue, got.overwritten))
    if not got.wrote:
        return {"issue": issue, "result": SKIPPED, "reason": "記録済みか、進行のセクションに工程の行が無い"}
    return {"issue": issue, "result": RECORDED}


def item_name(item: Mapping[str, Any]) -> str:
    """結果の項目の名前（`#<番号>`）。課題の項目は課題の番号、閉じる課題を読めなかった PR の項目は PR の番号。"""
    return f"#{item['issue'] if 'issue' in item else item['pr']}"


def cleanup_tickets(main: Path, numbers: Collection[int]) -> list[str]:
    """チケットのコピーと反映済みの下書きを消す。送れていない下書き・書き込みの記録・本文へ書いていない確認の記録が残るチケットは残す。

    消せなければクリーンアップを止めず、保存先を書いた警告を返す（次のクリーンアップで消す）。"""
    if not numbers:
        return []
    ctx = tickets.context_of(main)
    done = [n for n in numbers if not tickets_read.has_pending(ctx, n)]
    try:
        tickets_read.prune_copies(ctx, done)
        tickets_write.prune_drafts(ctx, done)
    except OSError as exc:
        return [f"チケットのコピーか下書きを消せない（{ctx.state}）: {exc}"]
    return []


def record_cleanup_stage(
    hub: GitHub, prs: Iterable[int], cwd: Path, overwritten: Optional[Overwritten] = None, warnings: Optional[list[str]] = None
) -> list[dict[str, Any]]:
    """PR が閉じる課題ごとに記録を付ける。PR の閉じる課題を読めなければ、PR ごとに failed の項目を返す。

    `cwd` は本文のロックを置くリポジトリの作業場所である。上書きした履歴は `overwritten` へ、チケットの後始末の警告は `warnings` へ足す。
    """
    main = tracker.redmine_main(cwd)
    wanted = sorted({int(p) for p in prs})
    try:
        closing = closing_issues(hub, wanted, "" if main is None else tracker.REDMINE)
    except GitHubError as exc:
        return [{"pr": pr, "result": FAILED, "reason": f"閉じる課題を読めない: {exc}"} for pr in wanted]
    stamp = _stamp()
    seen: dict[int, None] = {}
    for pr in wanted:
        for issue in closing[pr]:
            seen.setdefault(issue, None)
    try:
        store = issue_body.GitHubBodies(hub) if main is None else issue_body.body_store(main, tickets.ticket_io)
    except tracker.ConfigError as exc:
        return [{"issue": issue, "result": FAILED, "reason": f"チケットの設定が正しくない: {exc}"} for issue in seen]
    locks = issue_body.BodyLocks(cwd)
    items = [record_issue(store, locks, issue, stamp, overwritten) for issue in seen]
    if main is not None:
        left = cleanup_tickets(main, [i["issue"] for i in items if i["result"] != FAILED])
        if warnings is not None:
            warnings.extend(left)
    return items
