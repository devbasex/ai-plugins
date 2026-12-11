"""空いた時間にやることの一覧（#4050 の決定 7・23・24・27、#4088 の 4・5 点目）。

計画の行の課題のマイルストーンにある開いた Issue のうち、計画の行に無く設計の無いものを、優先順位で並べて計画のステートマシンへ
`idle_listed` で書く。書き手はオーガナイザーだけである（事象の `actors`。CLI の書き手は `caller_actor` が決める）。

- `relist`（`ndf lanes idle refresh`）は最初に使い回しの判定を行う。最後の `idle_listed` の後に計画の事象が無く、その取得の始まりから
  `parallel-run.idle-reuse` の秒を越えていなければ、GitHub と基のブランチを読まずに前の一覧を返し、何も書かない（I20）
- 作り直しの読み取りは束ねて読む（計画の行の課題の所属を 1 束・マイルストーンごとの Issue の一覧・開いた PR の一覧）。
  回数は計画の行の数にも `wait` の時間切れの回数にも比例しない
- 取得を始めた時点の計画の最後の事象の番号と時刻（取得の世代）を `idle_listed` に載せ、最後の `idle_listed` より古い世代の
  取得は書かない（I7）
- `current`・`show`・`relist_pending` は GitHub を読まない
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import sqlalchemy as sa

from ndf import identity
from ndf.adapters import github, launch_records
from ndf.adapters.git import Git, mask_urls
from ndf.contracts import limits, named_cap, result
from ndf.core import issue_docs, tracker
from ndf.progress import lane, model, store
from ndf.progress.lane import machine
from ndf.progress.lane.types import IDLE_ADJUSTED, IDLE_LISTED, BaseRef, Lanes, PlanView
from ndf import cli as top
from ndf.progress.plan import run_decide

# マイルストーンの連番（名前の先頭の 2 桁と空白）
MILESTONE_ORDER = re.compile(r"^(\d{2}) ")
# 一覧を使い回す秒の方針（contracts/limits/）
REUSE = "parallel-run.idle-reuse"
# 最後の行の終わりの後に作り直しが済まないまま、知らせ relist_pending を出すまでの秒の方針
RELIST_AFTER = "parallel-run.relist"
# 最後の行の終わりの後に作り直しが済まないことの知らせ（計画のリクエストの中身の kind）と、知らせのキーの接頭辞
RELIST_KIND = run_decide.RELIST_PENDING
RELIST_PREFIX = run_decide.RELIST_PREFIX
# 結果 JSON の tool の名前（`ndf lanes`）。`ndf.progress.plan` から読むと、完了の条件で一覧を読む `ndf.progress.plan` と import の輪になる
TOOL = top.tool_of(f"{__package__}.cli")
# 調整の種類
HOWS = ("pin", "exclude", "clear")
# 書ける計画の状態（閉じた計画には書かない）
WRITABLE = (lane.RUNNING, lane.PAUSED)

Now = Callable[[], datetime]


@dataclass(frozen=True)
class IdleItem:
    """一覧の項目。`milestone_order` はマイルストーンの連番（無ければ None）、`item_seq` は項目を書いた `idle_listed` の番号（項目の世代）。"""

    issue: int
    title: str
    milestone: str
    milestone_order: Optional[int]
    item_seq: int = 0

    def payload(self) -> dict[str, Any]:
        return {"issue": self.issue, "title": self.title, "milestone": self.milestone, "milestone_order": self.milestone_order}


def caller_actor(environ: Mapping[str, str]) -> str:
    """CLI を打った書き手（#4050 の決定 23）。オーガナイザーでないものを先に見て決め、`organizer` に決め打ちしない。

    (1) 中継の子（`NDF_RELAY_PLAN`）は conductor (2) 耐久ワークフローの起動経路（`NDF_LANES_RUN`）は workflow
    (3) NDF が起動した AI の子・人のいない実行・外のオーガナイザーのレーン（`launch_records.unattended`）は conductor (4) ほかは organizer。
    """
    if environ.get(identity.env_name("relay-plan")):
        return "conductor"
    if environ.get(identity.env_name("lanes-run")):
        return model.WORKFLOW_ACTOR
    if launch_records.unattended(environ):
        return "conductor"
    return "organizer"


def github_failure(exc: Exception) -> str:
    """GitHub の読み取りの失敗の文（作り直しと `ndf lanes` の止まり）。"""
    return f"GitHub の読み取りに失敗した（{exc}）"


@dataclass(frozen=True)
class Source:
    """作り直しが読む先: GitHub（読むだけ）・基のブランチを取得して `issues/` を読む作業場所の Git・基のブランチの参照。"""

    gh: github.GitHub
    git: Git
    base: BaseRef


class Stop(Exception):
    """作り直しを止める（`kind` は結果の止まりの種類）。前の一覧は残す。"""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(detail)
        self.kind = kind


def _series_of(name: str) -> Optional[int]:
    found = MILESTONE_ORDER.match(name)
    return int(found.group(1)) if found else None


def prioritized(items: Iterable[IdleItem]) -> list[IdleItem]:
    """マイルストーンの連番の昇順（連番の無いものは後ろで名前の昇順）、同じマイルストーンの中は課題の番号の昇順。"""

    def key(i: IdleItem) -> tuple[int, int, str, int]:
        if i.milestone_order is not None:
            return (0, i.milestone_order, "", i.issue)
        return (1, 0, i.milestone, i.issue)

    return sorted(items, key=key)


# --- 今の一覧（GitHub を読まない） ---------------------------------------------------------------------


def _in_plan(lanes: Lanes) -> set[int]:
    return {n for rows in lanes.values() for r in rows for n in r.issues()}


def _last_items(view: PlanView) -> list[IdleItem]:
    body = view.idle.listed
    if body is None:
        return []
    return [IdleItem(int(i["issue"]), i["title"], i["milestone"], i["milestone_order"], view.idle.listed_seq) for i in body["items"]]


def _excluded_of(view: PlanView) -> list[int]:
    return sorted(n for n, (how, _) in view.idle.adjusted.items() if how == "exclude")


def _pin_order(view: PlanView) -> list[int]:
    """先頭へ出す課題（`pin` を書いた順）。"""
    return [n for n, _ in sorted(((n, seq) for n, (how, seq) in view.idle.adjusted.items() if how == "pin"), key=lambda p: p[1])]


def current(view: PlanView, lanes: Lanes) -> list[IdleItem]:
    """最後の一覧から、計画の行に入った課題と外した課題を除き、先頭へ出す課題を書いた順で先頭へ出す（I6）。

    項目の世代（`item_seq`）は、最後の `idle_listed` の番号と、その課題の最後の `idle_adjusted`（`clear` も含む）の番号の大きいほう。"""
    drop = _in_plan(lanes) | set(_excluded_of(view))
    touched = view.idle.touched
    items = [
        replace(i, item_seq=max(i.item_seq, touched[i.issue])) if i.issue in touched else i
        for i in _last_items(view)
        if i.issue not in drop
    ]
    pins = _pin_order(view)
    first = [i for n in pins for i in items if i.issue == n]
    return first + [i for i in items if i.issue not in pins]


def relist_pending(view: PlanView) -> bool:
    """一覧を使う計画で、最後の行の終わりの後に取得を始めた作り直しが済まず、その知らせ（`relist:<番号>`）も閉じていないか（I7）。"""
    listed = view.idle.listed
    if listed is None or view.idle.ended_seq <= int(listed["ended_seq"]):
        return False
    key = f"{RELIST_PREFIX}{view.idle.ended_seq}"
    notices = [r for r in view.requests.values() if r.body.get("kind") == RELIST_KIND and r.body.get("relist") == key]
    return not any(r.closed is not None for r in notices)


def relist_after() -> float:
    """最後の行の終わりから、作り直しの待ちを知らせるまでの秒（耐久ワークフローの写しが `relist_pending` と組で読む）。"""
    return limits.seconds(RELIST_AFTER)


def _items_out(items: Sequence[IdleItem], view: PlanView) -> list[dict[str, Any]]:
    pins = set(_pin_order(view))
    return [{"order": k, **i.payload(), "item_seq": i.item_seq, "pinned": i.issue in pins} for k, i in enumerate(items, 1)]


def free_of(view: PlanView, rows: Lanes, listed: Optional[Mapping[str, Mapping[str, Any]]]) -> tuple[dict[str, Any], list[str]]:
    """マシン全体の空き（上限 − 稼働中の数。0 未満は 0）。`listed` はラッパーの一覧（読めなければ None。自分の計画だけを数える）。"""
    own = machine.lanes_of(view, rows)
    table = listed if listed is not None else {}
    plans = machine.machine_plans(own, table) if listed is not None else [own]
    got = machine.count(plans, table, "")
    try:
        cap = machine.cap()
    except named_cap.NamedCapError as exc:
        return {"free": None, "lanes": got.total, "cap": None}, [f"マシンの上限を読めない: {exc}"]
    return {"free": max(cap - got.total, 0), "lanes": got.total, "cap": cap}, []


def show_of(pid: str, view: PlanView, rows: Lanes, listed: Optional[Mapping[str, Mapping[str, Any]]] = None) -> dict[str, Any]:
    """読んだ計画とレーンから、今の一覧と空きを結果の形で返す（`show` の本体。ラッパーの一覧はトランザクションの外で読んで渡す）。"""
    items = current(view, rows)
    free, warnings = free_of(view, rows, listed)
    body = view.idle.listed
    metrics = dict(plan_id=pid, listed_at=None if body is None else body["listed_at"], **free, excluded=_excluded_of(view))
    head = f"先頭 #{items[0].issue}" if items else "空"
    summary = f"一覧 {len(items)} 件（{head}）・空き {free['free'] if free['free'] is not None else '不明'}"
    return result.result(TOOL, result.OK, summary, items=_items_out(items, view), metrics=metrics, warnings=warnings)


def show(conn: sa.Connection, pid: str) -> dict[str, Any]:
    """今の一覧と空き（自分の計画の稼働中の数で数える）。GitHub を読まない。"""
    view, rows = lane.read_view(conn, pid)
    return show_of(pid, view, rows)


# --- 調整 ------------------------------------------------------------------------------------------


def adjust(conn: sa.Connection, pid: str, issue: int, how: str, reason: str, actor: str) -> None:
    """課題を先頭へ出す・外す・調整を消す（`idle_adjusted`）。作り直しでも消えない。"""
    if how not in HOWS:
        raise model.Refused(f"一覧の調整 {how} は {' / '.join(HOWS)} のどれでもない")
    model.check_writer("plan", IDLE_ADJUSTED, actor)
    lane.lock_plan(conn, pid)
    _append(conn, pid, [model.EventDraft(IDLE_ADJUSTED, actor, reason=reason, payload={"issue": int(issue), "how": how})])


def _append(conn: sa.Connection, pid: str, drafts: list[model.EventDraft]) -> list[int]:
    return store.append_latest(conn, pid, drafts)


# --- 作り直し --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Start:
    """取得を始める前に読んだ計画: 最後の行の終わりの番号・取得の世代（最後の事象の番号と時刻）・計画の行の課題。"""

    ended_seq: int
    fetch_seq: int
    fetched_at: str
    planned: frozenset[int]


def _reuse_seconds(warnings: list[str]) -> Optional[float]:
    try:
        return limits.seconds(REUSE)
    except limits.LimitsError as exc:
        warnings.append(f"一覧を使い回す秒を読めないので作り直す: {exc}")
        return None


def _fresh_enough(view: PlanView, events: Sequence[model.Event], extra: Sequence[int], now: datetime, warnings: list[str]) -> bool:
    """最後の `idle_listed` の後に調整（`idle_adjusted`）のほかの事象が無く、渡されたマイルストーンをすべて読んでおり、
    取得の始まりから使い回しの秒を越えていないか（I20）。調整は `current` が表示のときに当てるので、変化と数えない。"""
    body = view.idle.listed
    if body is None or not events:
        return False
    if any(e.draft.kind != IDLE_ADJUSTED for e in events if e.seq > view.idle.listed_seq):
        return False
    # 前の一覧で読んでいないマイルストーンを足されたら、その課題を入れるために作り直す
    if not {int(m) for m in extra} <= {int(m) for m in body["milestones"]}:
        return False
    within = _reuse_seconds(warnings)
    return within is not None and (now - datetime.fromisoformat(body["fetched_at"])).total_seconds() <= within


def refuse_tickets(cwd: Path) -> None:
    """管理先が Redmine なら `Stop`。一覧はマイルストーンの GitHub の Issue から作るもので、番号の同じ Issue はチケットと別である（#5418）。"""
    if tracker.redmine_main(cwd) is not None:
        raise Stop("precondition", "Issue を Redmine で管理するリポジトリでは、空いた時間の一覧を GitHub の Issue から作らない")


def _milestones(gh: github.GitHub, planned: Iterable[int], extra: Sequence[int]) -> list[int]:
    """計画の行の課題の所属のマイルストーン（1 束で読む）と `extra` の和。"""
    wanted = sorted(set(planned))
    got = gh.nodes(wanted, "issue", "milestone { number }") if wanted else {}
    found = {int(n["milestone"]["number"]) for n in got.values() if isinstance(n.get("milestone"), dict)}
    return sorted(found | {int(m) for m in extra})


def _design_numbers(source: Source) -> set[int]:
    """設計のある課題: 基のブランチの `issues/<番号の並び>/` の設計文書の番号と、開いた設計ブランチの PR の番号の和。"""
    gh, git, base = source.gh, source.git, source.base
    done = git.fetch_branch(base.remote, base.branch)
    if done.returncode != 0:
        raise Stop("work_stopped", f"基のブランチ {base.ref} の取得に失敗した（{mask_urls(done.stderr.strip())}）")
    paths = git.run("ls-tree", "-r", "--name-only", base.ref, f"{issue_docs.folder()}/").splitlines()
    docs = {n for p in paths for n in issue_docs.design_issues(issue_docs.current_path(p.strip()))}
    heads = [str(p["head"]["ref"]) for p in gh.pages(f"/repos/{gh.repo}/pulls", {"state": "open"})]
    return docs | {n for h in heads if h.startswith(model.branch_prefix("design")) for n in model.design_branch_issues(h)}


def _open_issues(gh: github.GitHub, milestone: int) -> list[IdleItem]:
    rows = gh.pages(f"/repos/{gh.repo}/issues", {"milestone": str(milestone), "state": "open"})
    out = []
    for r in rows:
        if "pull_request" in r:
            continue
        name = str(r["milestone"]["title"]) if isinstance(r.get("milestone"), dict) else ""
        out.append(IdleItem(int(r["number"]), str(r["title"]), name, _series_of(name)))
    return out


def _read_start(
    st: store.Store, pid: str, extra: Sequence[int], now: datetime, warnings: list[str]
) -> tuple[Optional[dict[str, Any]], _Start]:
    """使い回せれば前の一覧の結果を、使い回せなければ取得の始まりを返す（排他の外で読む）。"""
    with store.transaction(st) as conn:
        view, events = lane.read_plan(conn, pid)
        rows = lane.folded(lane.read_lanes(conn, view))
    start = _Start(view.idle.ended_seq, events[-1].seq if events else 0, now.isoformat(), frozenset(_in_plan(rows)))
    if not _fresh_enough(view, events, extra, now, warnings):
        return None, start
    items = current(view, rows)
    metrics = {"plan_id": pid, "reused": True, "listed_at": view.idle.listed["listed_at"] if view.idle.listed else None}
    out = result.result(
        TOOL, result.OK, f"一覧 {len(items)} 件。計画に変化が無いので前の一覧を使った", items=_items_out(items, view), metrics=metrics
    )
    return out, start


def _stopped_with(kind: str, detail: str, warnings: list[str]) -> dict[str, Any]:
    out = result.stopped(TOOL, kind, detail)
    if warnings:
        out.setdefault("warnings", []).extend(warnings)
    return out


def relist(
    st: store.Store, pid: str, source_of: Callable[[], Source], extra_milestones: Sequence[int], actor: str, now: Now
) -> dict[str, Any]:
    """一覧を作り直す（使い回せれば前の一覧を返す）。GitHub は読むだけで書かない。結果 JSON を返す。

    `source_of` は作り直すときだけ呼ぶ（I20）。使い回すときは git・gh を起動せず、認証が無くても止まらない。

    取得の前の読み取りと書き込みは別のトランザクションで、書き込みは計画の排他の中で計画の状態と取得の世代を読み直してから行う。
    """
    model.check_writer("plan", IDLE_LISTED, actor)
    warnings: list[str] = []
    reused, start = _read_start(st, pid, extra_milestones, now(), warnings)
    if reused is not None:
        return reused
    try:
        source = source_of()
        milestones = _milestones(source.gh, start.planned, extra_milestones)
        if not milestones:
            raise Stop("precondition", "読むマイルストーンが無い（計画の行の課題がマイルストーンを持たない）。--milestone <番号> を渡す")
        designed = _design_numbers(source)
        found = {i.issue: i for m in milestones for i in _open_issues(source.gh, m)}
    except Stop as exc:
        return _stopped_with(exc.kind, str(exc), warnings)
    except github.GitHubError as exc:
        return _stopped_with("work_stopped", github_failure(exc), warnings)
    items = prioritized(i for n, i in found.items() if n not in start.planned and n not in designed)
    body = {
        "items": [i.payload() for i in items],
        "milestones": milestones,
        "listed_at": now().isoformat(),
        "ended_seq": start.ended_seq,
        "fetch_seq": start.fetch_seq,
        "fetched_at": start.fetched_at,
    }
    return _record(
        st, pid, actor, body, {"milestones": milestones, "items": len(items), "found": len(found), "designed": len(designed)}, warnings
    )


def _record(st: store.Store, pid: str, actor: str, body: dict[str, Any], counts: dict[str, Any], warnings: list[str]) -> dict[str, Any]:
    with store.transaction(st) as conn:
        lane.lock_plan(conn, pid)
        view, _ = lane.read_plan(conn, pid)
        if view.state not in WRITABLE:
            return _stopped_with("precondition", f"計画 {view.name} は{model.label(view.state)}で、一覧を書かない", warnings)
        last = view.idle.listed
        metrics = {"plan_id": pid, "reused": False, **counts, "listed_at": body["listed_at"]}
        if last is not None and (body["fetch_seq"], body["fetched_at"]) < (int(last["fetch_seq"]), str(last["fetched_at"])):
            summary = "後に始めた作り直しが先に一覧を書いたので、この作り直しの一覧は書かない"
            return result.result(TOOL, result.OK, summary, metrics={**metrics, "superseded": True}, warnings=warnings)
        _append(conn, pid, [model.EventDraft(IDLE_LISTED, actor, payload=body)])
        view, rows = lane.read_view(conn, pid)
    items = current(view, rows)
    head = f"先頭 #{items[0].issue}" if items else "空"
    out = result.result(TOOL, result.OK, f"一覧を作り直した（{len(items)} 件・{head}）", items=_items_out(items, view), metrics=metrics)
    if warnings:
        out["warnings"] = warnings
    return out
