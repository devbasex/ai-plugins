"""レーンの触る場所の観測の 1 周（#4295）: GitHub・git・ステートマシンを読み、設計で確定した触るファイルと単位の PR が
変えたファイルを行へ記録し、ほかの行との重なりを計画のリクエストで知らせる。

計画の耐久ワークフロー（`ndf.progress.plan.run`）が耐久ステップ 1 つで `observe_cycle` を呼ぶ。判断は `touches_decide` が持つ。

- 周の締め切りは 1 つで、自分の DB の読み書き・ほかの計画の DB の読み出し・GitHub と git の呼び出しのすべてに当てる
- どの失敗でも耐久ワークフローは止めない。読めなかった対象は標準エラー（切り離した実行では `run.log`）に 1 行残し、次の周で読み直す
- 取得の途中の値（一覧の読み取り済み時刻・読み残し・書き残し）はプロセスのメモリ（`Memory`）に持ち、再起動の後は読み直す
"""

from __future__ import annotations

import dataclasses
import email.utils
import json
import re
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import cli_floor
from ndf.adapters.git import Git, GitError
from ndf.adapters.github_pulls import head_repo_name
from ndf.contracts import limits
from ndf.core import design_results
from ndf.core.plan import units_files
from ndf.progress import command, lane, model, stages, store
from ndf.progress import plan as table
from ndf.progress.lane import launch, machine
from ndf.progress.plan import run_decide
from ndf.progress.plan import touches_decide as decide
from ndf.progress.store import TOUCHES

POLL = "parallel-run.poll"
DESIGN, DIFF = "design", "diff"
ACTOR = model.WORKFLOW_ACTOR
# PR の変えたファイルの名前（名前を変えたファイルは元の名前も）を 1 行ずつ取り出す式
FILE_NAMES = ".[] | .filename, (.previous_filename // empty)"
# 終わりの状態のうち、工程を終了していないもの
NOT_FINISHED = ("disabled", lane.CANCELLED)
STALLED_REASON = "確認の読み直しが進まない"
RowKey = decide.RowKey


class FetchError(Exception):
    """GitHub を読めない（`gh` の非 0 終了・時間切れ・形に合わない出力）。次の周で読み直す。"""


@dataclass
class Memory:
    """観測の周をまたいで持つ値。プロセスを起動し直すと消え、最初の周が作り直す。"""

    # リポジトリ → 一覧の読み取り済み時刻と、途中で止めた走査の（開始の時刻, 次に読むページ）
    since: dict[str, datetime] = field(default_factory=dict)
    scans: dict[str, tuple[datetime, int]] = field(default_factory=dict)
    # 行 → 読み残しの PR と、読み終えて書けていない組
    pending: dict[RowKey, dict[tuple[str, int], decide.Pull]] = field(default_factory=dict)
    done: dict[RowKey, list[dict[str, Any]]] = field(default_factory=dict)
    # 行 → 書けていない設計の記録（リポジトリ, 設計 PR の番号, 事象の中身）
    designs: dict[RowKey, tuple[str, Optional[int], dict[str, Any]]] = field(default_factory=dict)
    # 行 → 終わりの後の走査の時刻
    ended_scan: dict[RowKey, datetime] = field(default_factory=dict)
    # クローンのパス → （リポジトリの値, 名前を読めたか）
    repos: dict[str, tuple[str, bool]] = field(default_factory=dict)
    # 次の周は差分の取得を比較より先に打つ
    diff_first: bool = False


_MEMORIES: dict[str, Memory] = {}


def memory_of(plan_id: str) -> Memory:
    return _MEMORIES.setdefault(plan_id, Memory())


@dataclass
class Cycle:
    """観測の 1 周の文脈。締め切りは `time.monotonic()` の値。"""

    spec: dict[str, Any]
    memory: Memory
    deadline: float
    github_deadline: float = 0.0
    own_budget: float = 0.0
    attempts: int = 3
    fetches: int = 20
    pages: int = 10
    skew: float = 300.0
    peer_wait: float = 2.0
    view: Any = None
    rows: dict[str, list[lane.LaneRow]] = field(default_factory=dict)
    found: int = 0
    noticed: int = 0
    diff_calls: int = 0
    final_written: bool = False
    completable: bool = False
    failed_peers: set[str] = field(default_factory=set)
    # 直近の `_observed_rows` でスプリントの記録を読めなかった（レーン, 行, 理由）
    unreadable: list[tuple[str, lane.LaneRow, str]] = field(default_factory=list)

    @property
    def pid(self) -> str:
        return self.spec["plan_id"]


def _tell(text: str) -> None:
    print(f"ndf lanes: 触る場所の観測: {text}", file=sys.stderr)


def _on_own_db(ctx: Cycle, body: Any) -> Any:
    """自分の計画の DB で `body(conn)` を締め切りの中で打つ。"""
    with store.open_existing(ctx.spec["url"], Path(ctx.spec["root"]), deadline=ctx.deadline) as st:
        return store.run_within(st, body, ctx.deadline)


def record_touches(st: store.Store, pid: str, drafts: list[model.EventDraft], deadline: Optional[float] = None) -> None:
    """計画の排他の取得と観測の事象の追記を 1 つのトランザクションで打つ。締め切りに届けば `StoreBusy`。"""

    def body(conn: Any) -> None:
        lane.lock_plan(conn, pid)
        view, _ = lane.read_plan(conn, pid)
        if view.state not in run_decide.WATCHED_STATES:
            raise model.Refused(f"計画 {view.name} は動いていない")
        store.append_latest(conn, pid, drafts)

    if deadline is None:
        with store.transaction(st) as conn:
            body(conn)
        return
    store.run_within(st, body, deadline)


def _record(ctx: Cycle, drafts: list[model.EventDraft]) -> None:
    if not drafts:
        return
    with store.open_existing(ctx.spec["url"], Path(ctx.spec["root"]), deadline=ctx.deadline) as st:
        record_touches(st, ctx.pid, drafts, ctx.deadline)
    ctx.found += sum(1 for d in drafts if d.kind == lane.TOUCHES_FOUND)


def _event_of(kind: str, lane_name: str, payload: dict[str, Any]) -> model.EventDraft:
    return model.EventDraft(kind, ACTOR, lane_name, payload=payload)


def _retry_draft(
    lane_name: str, row: str, source: str, count: Optional[int], reason: str, extra: Optional[Mapping[str, Any]] = None
) -> model.EventDraft:
    """取得の失敗の回数の下書き。`extra` は `source` の後に足す項目。"""
    body: dict[str, Any] = {"row": row, "source": source}
    if extra is not None:
        body.update(extra)
    body.update({lane.FAILURES: count, "reason": reason})
    return _event_of(lane.TOUCHES_RETRY, lane_name, body)


# --- 行の対象 -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Target:
    """観測の対象の行（実行中か、終わって最後の観測の無いスプリントの行）。"""

    key: RowKey
    row: lane.LaneRow
    clone: str
    repo: str
    named: bool
    context: Mapping[str, Any]
    reviewed: bool

    @property
    def ended(self) -> bool:
        return self.row.state in lane.DONE_STATES


def _observed(ctx: Cycle, name: str, row: lane.LaneRow) -> bool:
    if row.input.get("kind") != "sprint" or not row.sprint_id:
        return False
    return row.state == lane.RUNNING or (row.state in lane.DONE_STATES and lane.final_seq(ctx.view, name, row.key) is None)


def _repository_of(ctx: Cycle, clone: str) -> tuple[str, bool]:
    """クローンの `<所有者>/<リポジトリ>`。読めなければクローンの絶対パスをリポジトリの値にする。"""
    if clone not in ctx.memory.repos:
        try:
            ctx.memory.repos[clone] = (Git(Path(clone)).remote_repo(), True)
        except GitError as exc:
            _tell(f"{clone} のリポジトリの名前を読めない: {exc}")
            ctx.memory.repos[clone] = (clone, False)
    return ctx.memory.repos[clone]


def _clone_of(ctx: Cycle, view: Any, name: str, cwd: str) -> str:
    declared = view.lanes[name].repo
    return declared if declared is not None else cwd


def _sprint(conn: Any, sprint_id: str) -> tuple[Mapping[str, Any], bool]:
    """スプリントの文脈と、工程「ドキュメントレビュー」が終了したか。"""
    current = command.read_current(conn, sprint_id)
    progress = model.fold(current.events, current.rev)
    reviewed = any(
        s.id == stages.REVIEW_STAGE_ID
        and s.name in progress
        and progress[s.name].state in model.table()["terminal"]
        and progress[s.name].state not in NOT_FINISHED
        for s in current.snapshot.stages
    )
    return lane.sprint_context(conn, sprint_id), reviewed


def _observed_rows(ctx: Cycle) -> list[_Target]:
    ctx.unreadable = []
    chosen = [(name, row) for name in ctx.view.lanes for row in ctx.rows[name] if _observed(ctx, name, row)]
    if not chosen:
        return []

    def read(conn: Any) -> list[Any]:
        out = []
        for name, row in chosen:
            try:
                out.append(_sprint(conn, str(row.sprint_id)))
            except command.STOPPABLE as exc:  # noqa: NDF401 読めないスプリントの行は次の周で読み直す
                reason = f"スプリント {row.sprint_id} を読めない: {type(exc).__name__}"
                _tell(reason)
                ctx.unreadable.append((name, row, reason))
                out.append(None)
        return out

    found = []
    for (name, row), sprint in zip(chosen, _on_own_db(ctx, read), strict=True):
        if sprint is None:
            continue
        clone = _clone_of(ctx, ctx.view, name, ctx.spec["cwd"])
        repo, named = _repository_of(ctx, clone)
        found.append(_Target((name, row.key), row, clone, repo, named, *sprint))
    return found


# --- 設計の触る場所 -------------------------------------------------------------------------------


def _design_payload(row: str, number: Optional[int], files: Optional[Sequence[str]], sources: Sequence[Any], reason: str) -> dict[str, Any]:
    body: dict[str, Any] = {
        "row": row,
        "source": DESIGN,
        stages.DESIGN_PR: number,
        "files": None if files is None else list(files),
        "from": list(sources),
    }
    if files is None:
        body["reason"] = reason
    return body


def _design_from_merge(ctx: Cycle, target: _Target, number: int) -> Optional[dict[str, Any]]:
    """設計 PR のマージのコミットを読んで記録の中身を作る。マージ済みでなければ None。取得できなければ `DocsUnreadable`。"""
    try:
        remote = Git(Path(target.clone), deadline=ctx.github_deadline).remote()
    except GitError as exc:
        raise design_results.DocsUnreadable(f"リモートの名前を読めない: {exc}") from None
    commit = design_results.design_commit(Path(target.clone), number, target.repo, remote, ctx.github_deadline)
    if commit is None:
        return None
    tree = units_files.Tree(Path(target.clone), commit, ctx.github_deadline)
    scope = design_results.scope_of(sorted(target.row.issues()), tree)
    for warning in scope.warnings:
        _tell(f"行 {target.key[0]}/{target.key[1]} の設計: {warning}")
    sources = [{"repo": target.repo, **s} for s in scope.sources]
    return _design_payload(target.key[1], number, scope.files, sources, scope.reason)


def _design_body(ctx: Cycle, target: _Target, number: Optional[int]) -> Optional[dict[str, Any]]:
    """書く設計の記録の中身（書き残しがあれば読まずに使う）。今の周に書けなければ None。"""
    row = target.key[1]
    if not target.named:
        return _design_payload(row, number, None, (), "リポジトリの名前を読めない")
    if number is None:
        return _design_payload(row, number, None, (), "文脈に design_pr が無い")
    left = ctx.memory.designs.get(target.key)
    if left is not None and left[:2] == (target.repo, number):
        return left[2]
    return None if time.monotonic() >= ctx.github_deadline else _design_from_merge(ctx, target, number)


def _design_failed(ctx: Cycle, target: _Target, number: Optional[int], failures: int, reason: str) -> None:
    """取得の失敗を数え、上限に届けば理由付きの `files: null` を書く（I9）。"""
    name, row = target.key
    _tell(f"行 {name}/{row} の設計を読めない: {reason}")
    count, reached = decide.counted_failures(failures, True, ctx.attempts)
    drafts = [_retry_draft(name, row, DESIGN, count, reason, {stages.DESIGN_PR: number})]
    if reached:
        drafts.append(_event_of(lane.TOUCHES_FOUND, name, _design_payload(row, number, None, (), reason)))
    _record(ctx, drafts)


def _design_of(ctx: Cycle, target: _Target) -> None:
    """行 1 件の設計の記録を、要るときだけ書く（記録の設計 PR が文脈の値と違うとき）。"""
    name, row = target.key
    number = lane.context_design_pr(target.context)
    got = ctx.view.touches.get(target.key)
    if got is not None and got.design_seq and got.design_pr == number:
        return
    held = ctx.view.retries.get((name, row, DESIGN))
    failures = held[0] if held is not None and held[1] == number else 0
    try:
        body = _design_body(ctx, target, number)
    except design_results.DocsUnreadable as exc:
        _design_failed(ctx, target, number, failures, str(exc))
        return
    if body is None:
        return
    try:
        _record(ctx, [_event_of(lane.TOUCHES_FOUND, name, body)])
    except store.StoreBusy:
        ctx.memory.designs[target.key] = (target.repo, number, body)
        raise
    ctx.memory.designs.pop(target.key, None)


def record_designs(ctx: Cycle) -> None:
    """ドキュメントレビューが済み、直近の記録の `design_pr` が文脈の値と違う行へ、設計の触る場所を記録する。"""
    for target in _observed_rows(ctx):
        if target.reviewed and lane.row_mode(target.row) in ctx.view.design_modes:
            _design_of(ctx, target)


# --- 変えたファイル -------------------------------------------------------------------------------


def gh_api(cwd: Path, path: str, *flags: str, timeout: float) -> str:
    """`gh api` を打ち、標準出力を返す。非 0 と時間切れと下限より古い `gh` は `FetchError`。"""
    cli_floor.refuse_old("gh", "gh", FetchError, cwd=cwd)
    try:
        done = subprocess.run(["gh", "api", *flags, path], cwd=str(cwd), capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise FetchError(f"gh api {path}: {type(exc).__name__}") from None
    if done.returncode != 0:
        raise FetchError(f"gh api {path}: 終了コード {done.returncode}")
    return done.stdout


def _gh_call(ctx: Cycle, cwd: str, path: str, *flags: str) -> str:
    """GitHub の呼び出しの締め切りまでの残りを時間切れにして打つ。残りが無ければ呼び手が打たない。"""
    left = ctx.github_deadline - time.monotonic()
    if left <= 0:
        raise FetchError(f"gh api {path}: 時間が残っていない")
    ctx.diff_calls += 1
    return gh_api(Path(cwd), path, *flags, timeout=left)


def _github_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _list_page(ctx: Cycle, cwd: str, repo: str, page: int) -> tuple[datetime, list[decide.Pull]]:
    """PR の一覧の 1 ページ（応答の `Date` の時刻と、更新の新しい順の PR）。"""
    path = f"repos/{repo}/pulls?state=all&sort=updated&direction=desc&per_page={decide.PAGE_SIZE}&page={page}"
    out = _gh_call(ctx, cwd, path, "-i")
    try:
        head, body = re.split(r"\r?\n\r?\n", out, maxsplit=1)
        date = next(line.split(":", 1)[1].strip() for line in head.splitlines() if line.lower().startswith("date:"))
        pulls = [
            decide.Pull(
                repo,
                int(p["number"]),
                p["base"]["ref"],
                p["head"]["ref"],
                head_repo_name(p["head"]),
                p["head"]["sha"],
                _github_time(p["updated_at"]),
            )
            for p in json.loads(body)
        ]
        return email.utils.parsedate_to_datetime(date), pulls
    except (ValueError, KeyError, TypeError, StopIteration, AttributeError) as exc:
        raise FetchError(f"PR の一覧の形が合わない（{repo}）: {type(exc).__name__}") from None


def _changed_files_of(ctx: Cycle, cwd: str, pull: decide.Pull) -> list[str]:
    """PR の変えたファイル（名前を変えたファイルは元の名前も）。"""
    path = f"repos/{pull.repo}/pulls/{pull.number}/files?per_page={decide.PAGE_SIZE}"
    out = _gh_call(ctx, cwd, path, "--paginate", "--jq", FILE_NAMES)
    return sorted({line for line in out.splitlines() if line})


def _head_and_base(ctx: Cycle, cwd: str, pull: decide.Pull) -> tuple[str, str]:
    out = _gh_call(ctx, cwd, f"repos/{pull.repo}/pulls/{pull.number}", "--jq", "[.head.sha, .base.ref]")
    try:
        sha, base = json.loads(out)
        return str(sha), str(base)
    except (ValueError, TypeError) as exc:
        raise FetchError(f"PR #{pull.number} の head の形が合わない: {type(exc).__name__}") from None


@dataclass
class _Scan:
    """リポジトリ 1 つの一覧の走査の結果。`listed` は確認の読み直しまで通ったか。"""

    pulls: list[decide.Pull] = field(default_factory=list)
    date: Optional[datetime] = None
    since: Optional[datetime] = None
    complete: bool = False
    listed: bool = False
    failed: Optional[str] = None


def _scan_pages(ctx: Cycle, cwd: str, repo: str, started: Optional[datetime], page: int, got: _Scan) -> tuple[Optional[datetime], int]:
    """`page` から上限と締め切りまでページを送って `got` へ足し、走査の開始時刻と次に読むページを返す。"""
    since = got.since
    assert since is not None
    read = 0
    while read < ctx.pages and time.monotonic() < ctx.github_deadline:
        try:
            date, items = _list_page(ctx, cwd, repo, page)
        except FetchError as exc:
            _tell(str(exc))
            got.failed = str(exc)
            break
        started = started or date
        got.date = got.date or (date if page == 1 else None)
        got.pulls += [p for p in items if p.updated >= since]
        read += 1
        if len(items) < decide.PAGE_SIZE or any(p.updated < since for p in items):
            got.complete = True
            break
        page += 1
    return started, page


def _list_pulls(ctx: Cycle, repo: str, targets: Sequence[_Target]) -> _Scan:
    """PR の一覧を更新の新しい順に読み取り済み時刻まで読む。途中で止めた走査は続きのページから読む。"""
    memory, cwd = ctx.memory, targets[0].clone
    starts = [t.row.started_at for t in targets if t.row.started_at is not None]
    if repo not in memory.since and starts:
        memory.since[repo] = min(starts) - timedelta(seconds=ctx.skew)
    since = memory.since[repo] if repo in memory.since else None
    if since is None:
        return _Scan()
    got = _Scan(since=since)
    started, page = memory.scans.pop(repo) if repo in memory.scans else (None, 1)
    started, page = _scan_pages(ctx, cwd, repo, started, page, got)
    if not got.complete:
        if started is not None:
            memory.scans[repo] = (started, page)
        return got
    assert started is not None
    if any(t.ended for t in targets):
        _confirm_first_page(ctx, cwd, repo, started, got)
        if got.failed is not None or not got.complete:
            return got
    memory.since[repo] = started
    return got


def _confirm_first_page(ctx: Cycle, cwd: str, repo: str, started: datetime, got: _Scan) -> None:
    """確認の読み直し: 走査の間に 1 ページ目へ動いた PR を足し、取りこぼしが無いと分かるかを見る（I6 の 1）。

    時間が残らなければ打たずに、走査が終わっていない周にする（取得の失敗に数えない）。"""
    if time.monotonic() >= ctx.github_deadline:
        got.complete = False
        return
    try:
        _, items = _list_page(ctx, cwd, repo, 1)
    except FetchError as exc:
        _tell(str(exc))
        got.failed = str(exc)
        return
    got.pulls += [p for p in items if p.updated >= started]
    got.listed = decide.relist_confirms([p.updated for p in items], started)


def _row_target(ctx: Cycle, target: _Target) -> decide.RowTarget:
    got = ctx.view.touches.get(target.key)
    branch = target.context["branch"] if "branch" in target.context else None
    return decide.RowTarget(
        target.repo,
        frozenset() if got is None else got.pulls,
        lane.context_design_pr(target.context),
        branch,
        branch,
    )


def _queue(ctx: Cycle, assigned: Mapping[RowKey, list[decide.Pull]]) -> None:
    """振り分けた PR のうち記録に無い組を読み残しに足す（同じ PR は新しい head とマージ先に置き換える）。"""
    for key, pulls in assigned.items():
        got = ctx.view.touches.get(key)
        read = frozenset() if got is None else got.read
        waiting = ctx.memory.pending.setdefault(key, dict())
        for pull in pulls:
            if (pull.repo, pull.number, pull.base, pull.sha) in read:
                waiting.pop((pull.repo, pull.number), None)
            else:
                waiting[(pull.repo, pull.number)] = pull


def _read_unread(ctx: Cycle, targets: Mapping[RowKey, _Target]) -> set[RowKey]:
    """読み残しの組の変えたファイルを上限まで読み、読み終えた組を `done` へ移す。読めなかった行を返す。"""
    waiting = [
        decide.Pending(key, pull, targets[key].ended)
        for key, held in ctx.memory.pending.items()
        if key in targets
        for pull in held.values()
    ]
    failed: set[RowKey] = set()
    for item in decide.pick_unread(waiting, ctx.fetches):
        if time.monotonic() >= ctx.github_deadline:
            break
        pull, cwd = item.pull, targets[item.row].clone
        name = (pull.repo, pull.number)
        try:
            files = _changed_files_of(ctx, cwd, pull)
            sha, base = _head_and_base(ctx, cwd, pull)
        except FetchError as exc:
            _tell(str(exc))
            failed.add(item.row)
            continue
        if (sha, base) != (pull.sha, pull.base):
            ctx.memory.pending[item.row][name] = pull._replace(sha=sha, base=base)
            continue
        source = {"repo": pull.repo, "pr": pull.number, "base": pull.base, "head": pull.sha}
        ctx.memory.done.setdefault(item.row, []).append({"from": source, "files": files})
        del ctx.memory.pending[item.row][name]
    return failed


def _diff_payload(ctx: Cycle, key: RowKey, assigned: Sequence[tuple[str, int]], final: bool) -> Optional[dict[str, Any]]:
    """行 1 件の差分の記録の中身。書くものが無ければ None。"""
    entries = ctx.memory.done[key] if key in ctx.memory.done else []
    got = ctx.view.touches.get(key)
    known = frozenset() if got is None else got.pulls
    named = [*assigned, *((e["from"]["repo"], e["from"]["pr"]) for e in entries)]
    pulls = [{"repo": repo, "pr": pr} for repo, pr in dict.fromkeys(named) if (repo, pr) not in known]
    if not entries and not pulls and not final:
        return None
    body = {
        "row": key[1],
        "source": DIFF,
        "files": sorted({f for e in entries for f in e["files"]}),
        "from": [e["from"] for e in entries],
        "pulls": pulls,
    }
    if final:
        body["final"] = True
    return body


def _unreadable_final(key: RowKey, reason: str) -> model.EventDraft:
    body = {"row": key[1], "source": DIFF, "files": None, "from": [], "pulls": [], "final": True, "reason": reason}
    return _event_of(lane.TOUCHES_FOUND, key[0], body)


def _unread_of(ctx: Cycle, key: RowKey) -> Mapping[tuple[str, int], decide.Pull]:
    """行の読み残し。"""
    return ctx.memory.pending[key] if key in ctx.memory.pending else dict()


def _closing(ctx: Cycle, target: _Target, scan: _Scan, file_failed: bool) -> tuple[bool, list[model.EventDraft]]:
    """終わった行の最後の観測を書けるかと、失敗の回数の下書き（上限に届けば理由付きの `files: null` も）。"""
    key = target.key
    remaining = len(_unread_of(ctx, key))
    failure = scan.failed or ("変えたファイルを読めない" if file_failed else None)
    stalled = STALLED_REASON if scan.complete and scan.failed is None and not scan.listed else None
    final = failure is None and decide.is_final(scan.listed, scan.since, ctx.memory.ended_scan.get(key), remaining)
    held = ctx.view.retries.get((key[0], key[1], DIFF))
    if not final and failure is None and stalled is None and not scan.listed:
        return False, []  # 上限で走査を続けた周は、失敗にも成功にも数えない
    count, reached = decide.counted_failures(0 if held is None else held[0], bool(failure or stalled), ctx.attempts)
    if count is None:
        return final, []
    reason = str(failure or stalled)
    drafts = [_retry_draft(key[0], key[1], DIFF, count, reason)]
    if reached:
        left = ", ".join(f"#{n}" for _, n in sorted(_unread_of(ctx, key)))
        drafts.append(_unreadable_final(key, f"{reason}（{target.repo}。読み残し: {left or '無し'}）"))
    return final, drafts


def _count_unreadable(ctx: Cycle) -> None:
    """スプリントの記録を読めない行を、取得の失敗に数える（I9）。

    終わった行は、上限に届けば理由付きの `files: null` で最後の観測を終える。設計の記録を待つ実行中の行は、回数だけを
    上限まで書き、待ちは解かない（`lane.observation_urgent` が上限に届いた行を急ぐ条件から外す）。
    """
    drafts: list[model.EventDraft] = []
    finals = False
    for name, row, reason in ctx.unreadable:
        ended = row.state in lane.DONE_STATES
        if not ended and not (row.holding and "touches_design" in lane.touches_wait(ctx.view, ctx.rows, name, row.key)):
            continue
        source = DIFF if ended else DESIGN
        held = ctx.view.retries.get((name, row.key, source))
        failures = 0 if held is None else held[0]
        if not ended and failures >= ctx.attempts:
            continue
        count, reached = decide.counted_failures(failures, True, ctx.attempts)
        drafts.append(_retry_draft(name, row.key, source, count, reason))
        if ended and reached:
            drafts.append(_unreadable_final((name, row.key), reason))
            finals = True
    _record(ctx, drafts)
    ctx.final_written = ctx.final_written or finals


def record_diffs(ctx: Cycle) -> None:
    """PR の一覧の差分を読み、読み残しの組の変えたファイルを記録し、最後の観測を書く。"""
    found = _observed_rows(ctx)
    _count_unreadable(ctx)
    unnamed = [_unreadable_final(t.key, "リポジトリの名前を読めない") for t in found if not t.named and t.ended]
    if unnamed:
        _record(ctx, unnamed)
        ctx.final_written = True
    targets = {t.key: t for t in found if t.named}
    held = [_event_of(lane.TOUCHES_FOUND, k[0], body) for k in targets if (body := _diff_payload(ctx, k, (), False))]
    if held and any(k in ctx.memory.done for k in targets):
        _record(ctx, held)
        for key in targets:
            ctx.memory.done.pop(key, None)
    repos: dict[str, list[_Target]] = {}
    for target in targets.values():
        repos.setdefault(target.repo, []).append(target)
    scans = {repo: _list_pulls(ctx, repo, rows) for repo, rows in repos.items()}
    rows = {key: _row_target(ctx, t) for key, t in targets.items()}
    assigned = decide.assign_pulls([p for scan in scans.values() for p in scan.pulls], rows)
    _queue(ctx, assigned)
    failed = _read_unread(ctx, targets)
    for repo, members in repos.items():
        _write_repo(ctx, repo, members, scans[repo], assigned, failed)
    unread = any(_unread_of(ctx, k) for k in targets) or any(t.ended for t in targets.values())
    ctx.memory.diff_first = unread and ctx.diff_calls == 0


def _write_repo(
    ctx: Cycle,
    repo: str,
    members: Sequence[_Target],
    scan: _Scan,
    assigned: Mapping[RowKey, list[decide.Pull]],
    failed: set[RowKey],
) -> None:
    """1 リポジトリの行の差分の記録を 1 つの追記で書く。締め切りに届けば読み終えた組を残し、読み取り済み時刻を戻す。"""
    drafts: list[model.EventDraft] = []
    finals = False
    for target in members:
        key = target.key
        final, closing = (False, [])
        if target.ended:
            final, closing = _closing(ctx, target, scan, key in failed)
        found = assigned[key] if key in assigned else []
        body = _diff_payload(ctx, key, [(p.repo, p.number) for p in found], final)
        if body is not None:
            drafts.append(_event_of(lane.TOUCHES_FOUND, key[0], body))
        drafts += closing
        finals = finals or final or any("final" in d.payload for d in closing)
    try:
        _record(ctx, drafts)
    except store.StoreBusy:
        if scan.since is not None:
            ctx.memory.since[repo] = scan.since
        raise
    for target in members:
        ctx.memory.done.pop(target.key, None)
        # この周の走査は行の終わりを読んだ後に始めたので、1 ページ目の時刻を終わりの後の走査の時刻にする
        if target.ended and scan.date is not None:
            ctx.memory.ended_scan.setdefault(target.key, scan.date)
    ctx.final_written = ctx.final_written or finals


# --- 比較 ---------------------------------------------------------------------------------------


def _peer_sources(ctx: Cycle) -> list[machine.PeerSource]:
    """マシンの索引・中継の登録簿・記録した所在の、ほかの計画の開き先。"""
    listed = launch.wrappers()
    if listed is None:
        listed = dict()
    places = [(str(cwd), name) for cwd, name in machine.discover(listed)]
    places += [(p.cwd, p.plan) for p in machine.indexed()]
    places += [(p["cwd"], p["plan"]) for p in ctx.view.places]
    return machine.peer_sources(ctx.pid, places)


def _named_side(ctx: Cycle, side: lane.PlanSide, cwd: str) -> lane.PlanSide:
    repos = {name: _repository_of(ctx, _clone_of(ctx, side.view, name, cwd))[0] for name in side.view.lanes}
    return dataclasses.replace(side, repos=repos)


@dataclass
class _Peers:
    sides: list[lane.PlanSide] = field(default_factory=list)
    places: dict[str, dict[str, str]] = field(default_factory=dict)
    unreadable: dict[str, str] = field(default_factory=dict)
    skipped: set[str] = field(default_factory=set)


def _read_peers(ctx: Cycle) -> _Peers:
    """ほかの計画を、開かなかった周が続いた順に読む。相手ごとの締め切りで区切り、自分の追記の予算を残す。"""
    got = _Peers()
    owed = ctx.view.owed
    sources = _peer_sources(ctx)
    for source in sorted(sources, key=lambda s: (-(owed[s.place.plan_id]["skipped"] if s.place.plan_id in owed else 0), s.place.plan_id)):
        pid, place = source.place.plan_id, source.place
        got.places[pid] = {"plan_id": pid, "cwd": place.cwd, "plan": place.plan}
        budget = store.budget(source.url, ctx.peer_wait)
        now = time.monotonic()
        last = ctx.deadline - ctx.own_budget
        if last - now < budget:
            got.skipped.add(pid)
            continue
        try:
            side = machine.read_peer(source, min(now + budget, last))
        except machine.UNREADABLE as exc:
            _tell(f"計画 {place.plan}（{place.cwd}）を読めない: {type(exc).__name__}")
            got.unreadable[pid] = type(exc).__name__
            continue
        got.sides.append(_named_side(ctx, side, place.cwd))
    return got


def _dirty(side: lane.PlanSide, seen: Mapping[str, int]) -> set[lane.RowRef]:
    """比較済みの事象番号より後に、比べ直す事象のある行（I7）。"""
    view = side.view
    plan_base = lane.seq_of(seen, view.machine_id)
    changed = {c.lane for c in view.scope_log if c.row is None and c.seq > plan_base}
    out: set[lane.RowRef] = set()
    for name, spec in view.lanes.items():
        base = lane.seq_of(seen, spec.machine_id)
        for row in side.lanes[name]:
            got = view.touches.get((name, row.key))
            found = got is not None and got.seq > plan_base
            # 比較から外した・戻した行は比べ直す（外した行の前の重なりを消し、戻した行を知らせ直せるようにする）
            found = found or ((name, row.key) in view.release_seqs and view.release_seqs[(name, row.key)] > plan_base)
            if name in changed or found or row.added_seq > base or row.started_seq > base:
                out.add(lane.RowRef(view.machine_id, name, row.key))
    return out


def _all_rows(side: lane.PlanSide) -> set[lane.RowRef]:
    return {lane.RowRef(side.view.machine_id, name, r.key) for name in side.view.lanes for r in side.lanes[name]}


def _final_tried(view: Any, rows: Mapping[str, list[lane.LaneRow]]) -> bool:
    """自分の計画の始まったスプリントの行すべてに最後の観測があるか。"""
    return all(
        lane.final_seq(view, name, r.key) is not None
        for name in view.lanes
        for r in rows[name]
        if r.input.get("kind") == "sprint" and r.started_seq > 0
    )


def _owed(ctx: Cycle, view: Any, rows: Mapping[str, list[lane.LaneRow]], peers: _Peers) -> dict[str, dict[str, Any]]:
    """読めなかった・開かなかった計画の持ち越し。読めた計画は外す。失敗の回数は周に 1 回だけ増やす。"""
    out = {k: dict(v) for k, v in view.owed.items()}
    mine = {view.machine_id, *(spec.machine_id for spec in view.lanes.values())}
    boundary = {k: v for k, v in view.seen.items() if k in mine}

    def entry(pid: str) -> dict[str, Any]:
        return out.setdefault(pid, {"plan_id": pid, "since": boundary, lane.FAILURES: 0, "reason": "", "skipped": 0})

    for side in peers.sides:
        out.pop(side.view.machine_id, None)
    for pid, reason in peers.unreadable.items():
        item = entry(pid)
        if pid not in ctx.failed_peers:
            item[lane.FAILURES] += 1
            ctx.failed_peers.add(pid)
        item.update(reason=reason, skipped=0)
        if _final_tried(view, rows):
            item["final_tried"] = True
    for pid in peers.skipped:
        entry(pid)["skipped"] += 1
    return out


def _seen_now(conn: Any, view: Any, sides: Sequence[lane.PlanSide], before: Mapping[str, int]) -> dict[str, int]:
    """比べ終える事象の番号（自分の計画とレーン、読んだほかの計画とレーン）。読まなかった計画の値は引き継ぐ。"""
    out = dict(before)
    out[view.machine_id] = store.last_seq(conn, view.machine_id)
    for spec in view.lanes.values():
        out[spec.machine_id] = store.last_seq(conn, spec.machine_id)
    for side in sides:
        out.update(side.seqs)
    return out


def _compared_pairs(own: lane.PlanSide, peers: _Peers) -> tuple[list[lane.Overlap], set[lane.RowRef]]:
    """比べ直す組の重なりと、比べ直しの対象の行。読み損ねた計画との組は、その境界より後の事象で決める。"""
    view = own.view
    since = lane.seq_of(view.seen, view.machine_id)
    mine = _dirty(own, view.seen)
    if any(c.after is not None and c.row is None and c.seq > since for c in view.scope_log):
        mine = _all_rows(own)
    dirty = set(mine)
    found = [o for o in lane.overlap_pairs(own, (), mine) if o.other.plan == view.machine_id]
    for side in peers.sides:
        other = side.view.machine_id
        base = view.owed[other]["since"] if other in view.owed else view.seen
        rows = _dirty(own, base) | _dirty(side, base)
        dirty |= rows
        found += [o for o in lane.overlap_pairs(own, [side], rows) if o.other.plan == other]
    return found, dirty


def _notice_context(view: Any, rows: Mapping[str, list[lane.LaneRow]], overlaps: Sequence[lane.Overlap], peers: _Peers) -> decide.Context:
    """知らせを決める文脈（`after` で付け直せる行は、未着手か、実装を始めていない実行中の行）。"""
    reorderable = {
        lane.RowRef(view.machine_id, name, r.key): r.state == lane.PENDING or (r.state == lane.RUNNING and not r.implementing)
        for name in view.lanes
        for r in rows[name]
    }
    since = lane.seq_of(view.seen, view.machine_id)
    names = {pid: p["plan"] for pid, p in peers.places.items()}
    names.update({side.view.machine_id: side.view.name for side in peers.sides})
    boundaries = {k: v["since"][view.machine_id] for k, v in view.owed.items() if view.machine_id in v["since"]}
    reordered = {(o.own, o.other) for o in overlaps if lane.ordered_since(view, rows, o.own, o.other, since)}
    return decide.Context(reorderable, reordered, names, boundaries)


def _written_places(own: lane.PlanSide, peers: _Peers, owed: Mapping[str, Any]) -> list[dict[str, str]]:
    """書くほかの計画の所在。完了して、持ち越しも相手に残る行も無い計画は外す。"""
    places = {p["plan_id"]: dict(p) for p in own.view.places}
    places.update(peers.places)
    for side in peers.sides:
        other = side.view.machine_id
        if side.view.state == lane.COMPLETED and other not in owed and not lane.rules.still_retained(own, side):
            places.pop(other, None)
    return [places[k] for k in sorted(places)]


def _behind(view: Any, rows: Mapping[str, list[lane.LaneRow]]) -> bool:
    """ほかの計画を読み直した比較が、最後の観測まで比べ終えていないか。"""
    finals = [f for name in view.lanes for r in rows[name] if (f := lane.final_seq(view, name, r.key)) is not None]
    return bool(finals) and lane.seq_of(view.fresh_seen, view.machine_id) < max(finals)


def _write_compared(ctx: Cycle, conn: Any, notice: decide.Notices, payload: dict[str, Any]) -> None:
    for key in notice.close:
        table.close_request(conn, ctx.pid, key, "重なるファイルが増えた", ACTOR)
    for body in notice.open:
        table.open_request(conn, ctx.pid, body, f"レーン {body['lane']} の触る場所が重なる", ACTOR)
    store.append_latest(conn, ctx.pid, [model.EventDraft(lane.TOUCHES_COMPARED, ACTOR, payload=payload)])
    ctx.noticed += len(notice.open)


def _compare_body(ctx: Cycle, conn: Any, peers: _Peers, fresh: bool) -> None:
    lane.lock_plan(conn, ctx.pid)
    view, rows = lane.read_view(conn, ctx.pid)
    if view.state not in run_decide.WATCHED_STATES:
        return
    repos = {name: _repository_of(ctx, _clone_of(ctx, view, name, ctx.spec["cwd"]))[0] for name in view.lanes}
    own = lane.PlanSide(view, rows, repos)
    overlaps, dirty = _compared_pairs(own, peers)
    notice = decide.overlap_notices(view, overlaps, dirty, _notice_context(view, rows, overlaps, peers))
    owed = _owed(ctx, view, rows, peers)
    listed_owed = [owed[k] for k in sorted(owed)]
    places = _written_places(own, peers, owed)
    # 比べ直すものが無ければ書かない（毎周の事象を増やさない）
    changed = (
        bool(dirty or notice.close or notice.open or (fresh and _behind(view, rows)))
        or [view.owed[k] for k in sorted(view.owed)] != listed_owed
        or list(view.places) != places
        or list(view.design_overlaps) != list(notice.design_overlaps)
    )
    if changed:
        payload = {
            "fresh": fresh,
            "seen": _seen_now(conn, view, peers.sides, view.seen),
            "design_overlaps": list(notice.design_overlaps),
            "places": places,
            "owed": listed_owed,
        }
        _write_compared(ctx, conn, notice, payload)
    after, after_rows = lane.read_view(conn, ctx.pid)
    ctx.completable = after.state == lane.RUNNING and lane.plan_complete(after, after_rows, True)


def compare_overlaps(ctx: Cycle, others: Optional[_Peers] = None) -> _Peers:
    """比べ直す組の知らせと比較済みの事象番号を 1 つのトランザクションで書く（I7）。

    `others` を渡せば、ほかの計画を探さず読み直さずに相手にする（`fresh: false`）。読んだほかの計画を返す。
    """
    fresh = others is None
    peers = _read_peers(ctx) if others is None else others
    try:
        if time.monotonic() >= ctx.deadline:
            raise store.StoreBusy("比較を始める前に周の締め切りに届いた")
        _on_own_db(ctx, lambda conn: _compare_body(ctx, conn, peers, fresh))
    except store.StoreBusy:
        ctx.completable = False
        raise
    return peers


# --- 1 周 ---------------------------------------------------------------------------------------


def _read_own(ctx: Cycle) -> None:
    ctx.view, ctx.rows = _on_own_db(ctx, lambda conn: lane.read_view(conn, ctx.pid))


def _cycle(spec: Mapping[str, Any], memory: Memory) -> Cycle:
    """周の締め切り（`max(min(seconds, poll), floor)`）と、GitHub の呼び出しの締め切りを決める。"""
    own = store.budget(spec["url"], limits.value(TOUCHES, "peer_wait"))
    poll = float(spec.get("poll") or limits.value(POLL, "interval"))
    base = min(limits.value(TOUCHES, "seconds"), poll)
    started = time.monotonic()
    ctx = Cycle(
        dict(spec),
        memory,
        deadline=started + max(base, 3 * own),
        own_budget=own,
        attempts=int(limits.value(TOUCHES, "attempts")),
        fetches=int(limits.value(TOUCHES, "fetches")),
        pages=int(limits.value(TOUCHES, "pages")),
        skew=limits.value(TOUCHES, "skew"),
        peer_wait=limits.value(TOUCHES, "peer_wait"),
    )
    ctx.github_deadline = ctx.deadline - own
    _read_own(ctx)
    sources = machine.peer_sources(ctx.pid, [(p["cwd"], p["plan"]) for p in ctx.view.places])
    peer = max((store.budget(s.url, ctx.peer_wait) for s in sources), default=own)
    ctx.deadline = started + max(base, 2 * own + peer)
    ctx.github_deadline = ctx.deadline - own
    return ctx


def _one_round(ctx: Cycle) -> None:
    record_designs(ctx)
    _read_own(ctx)
    if ctx.memory.diff_first:
        record_diffs(ctx)
        _read_own(ctx)
        compare_overlaps(ctx)
        return
    peers = compare_overlaps(ctx)
    _read_own(ctx)
    before = ctx.found
    record_diffs(ctx)
    if ctx.found > before:
        ctx.completable = False
        _read_own(ctx)
        # 最後の観測を書いた周は、ほかの計画を読み直して比べる（I6）
        compare_overlaps(ctx, None if ctx.final_written else peers)


def observe_cycle(spec: Mapping[str, Any], memory: Memory) -> dict[str, Any]:
    """観測の 1 周（設計の記録 → 比較 → 差分の記録 → 差分を書いたときだけもう一度比較）。件数の要約を返す。"""
    ctx: Optional[Cycle] = None
    try:
        ctx = _cycle(spec, memory)
        if ctx.view.state in run_decide.WATCHED_STATES:
            _one_round(ctx)
    except (store.Conflict, model.Refused, machine.UNREADABLE) as exc:
        _tell(f"この周を打ち切る: {type(exc).__name__}: {exc}")
        if ctx is not None:
            ctx.completable = False
    if ctx is None:
        return {"found": 0, "noticed": 0, "completable": False}
    return {"found": ctx.found, "noticed": ctx.noticed, "completable": ctx.completable}
