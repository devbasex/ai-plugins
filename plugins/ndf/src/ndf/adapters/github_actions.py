"""GitHub Actions の workflow の起動と、起動した実行・ジョブ・注記の読み取り（`release-steps dispatch-merge` が使う。#4795）。

- 起動の要求（`POST /actions/workflows/<workflow>/dispatches`）は API のバージョンの見出し `2022-11-28` と `return_run_details` で送り、応答の
  状態コード・実行の ID・URL を返す。届かなかった要求は状態コードを None で返し、送出しない（呼び手が受け付けの不確定と扱う）
- 実行の一覧は `event=workflow_dispatch` と `created>=<時刻>` で絞り、`per_page=100` で最後のページまで読む
- 取り消された実行の、取り消されたジョブの注記（`cancelled_notes`）を読む。主体の判定（`release_approval.cancel_cause_of`）は呼び手が
  行い、`release-steps dispatch-merge` と耐久ワークフローの承認の後のマージ（#5119）が同じ集め方を使う
- `adapters/github.py` の `GitHub` の REST の 1 回の要求（`rest`）で送り、子のプロセス（`gh workflow run`）は起動しない
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import NamedTuple, Optional
from urllib.parse import quote

from ndf.adapters.ci import CANCELLED
from ndf.adapters.github import GitHub, GitHubError
from ndf.adapters.github_pulls import PER_PAGE
from ndf.contracts import limits
from ndf.values import DISPATCH_EVENT

# `return_run_details` を持つ API のバージョン（`2026-03-10` はこの項目を廃止して常に実行の ID を返す）
API_VERSION = {"X-GitHub-Api-Version": "2022-11-28"}


class DispatchResponse(NamedTuple):
    """起動の要求の応答。`status` は状態コード（応答を受け取れなければ None）、`run_id`・`url` は `200` の応答の実行（無ければ None・空）。"""

    status: Optional[int]
    run_id: Optional[int]
    url: str


def dispatch_workflow(hub: GitHub, workflow: str, ref: str, inputs: Mapping[str, str]) -> DispatchResponse:
    """workflow `workflow`（`.github/workflows/` の下のファイル名）を `ref` で起動する要求を 1 回送る。"""
    path = f"/repos/{hub.repo}/actions/workflows/{quote(workflow, safe='')}/dispatches"
    body = {"ref": ref, "inputs": dict(inputs), "return_run_details": True}
    try:
        got = hub.rest("POST", path, body, headers=API_VERSION)
    except GitHubError as exc:
        return DispatchResponse(exc.status if exc.status and not exc.unreached else None, None, "")
    run = got.get("workflow_run_id") if isinstance(got, dict) else None
    if isinstance(run, int) and not isinstance(run, bool):
        url = got.get("html_url")
        return DispatchResponse(200, run, url if isinstance(url, str) else "")
    return DispatchResponse(204, None, "")


def dispatched_runs(hub: GitHub, workflow: str, since: Optional[str]) -> list[dict]:
    """workflow `workflow` を `workflow_dispatch` で起動した実行のうち、`since`（ISO 8601。None なら絞らない）以後に作られたもの。
    `total_count` に届くまでページを読み、`github.list-pages` ページを超えたら `GitHubError`。"""
    path = f"/repos/{hub.repo}/actions/workflows/{quote(workflow, safe='')}/runs"
    params: dict[str, object] = {"event": DISPATCH_EVENT, "per_page": PER_PAGE}
    if since:
        params["created"] = f">={since}"
    pages = int(limits.value("github.list-pages", "count"))
    out: list[dict] = []
    for page in range(1, pages + 1):
        body = hub.rest("GET", path, params={**params, "page": page})
        rows = body.get("workflow_runs") if isinstance(body, dict) else None
        if not isinstance(rows, list):
            raise GitHubError(f"{path} の応答に workflow_runs が無い")
        out.extend(rows)
        total = body.get("total_count")
        if not rows or not isinstance(total, int) or len(out) >= total:
            return out
    raise GitHubError(f"{path} の実行が {pages} ページを超える（上限 github.list-pages）")


def cancelled_notes(hub: GitHub, run_id: int) -> Optional[list[str]]:
    """取り消された実行 `run_id` のジョブのうち、結論が取り消し（`ci.CANCELLED`）のジョブの注記。読めなければ None。"""
    try:
        jobs = hub.run_jobs(run_id)
        return [n for j in jobs if j.get("conclusion") == CANCELLED for n in hub.check_annotations(int(j["id"]))]
    except (GitHubError, KeyError, TypeError, ValueError):  # noqa: NDF401 ネットワーク: 読めない注記は主体の決まらない取り消しにする
        return None
