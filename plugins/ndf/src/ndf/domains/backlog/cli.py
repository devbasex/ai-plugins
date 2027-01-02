"""`ndf issues` のサブコマンド（課題の棚卸しと、解消する Issue を閉じる操作）。

    ndf issues read [--from N | --issue N | --search <語> | --pull N | --log <ref か範囲> [--path <パス>]] [--all-assignees]
    ndf issues candidates [--add 12,34] [--limit 10] [--depth diff|review] [--since-ref <ref>] [--all-assignees]
    ndf issues rank --scores <JSON> [--sizes <JSON>] [--capacity N] [--milestones <題>,<題>] [--approved 12,34] [--depth diff|review]
                    [--since-ref <ref>] [--all-assignees]
    ndf issues apply --plan <JSON> [--run-id <id>] [--all-assignees]
    ndf issues revert --run <id>
    ndf issues depth-limits <review|overhaul>
    ndf issues depth-record --depth <review|overhaul> --event <timed_out|ran> [--left 12,34]
    ndf issues due <review|overhaul> [--manual]
    ndf issues settle --file <JSON> [--base <ブランチ>] [--dry-run]
    ndf issues handoff-check --file <文> [--names <名前の一覧>]

`read` は、棚卸しに要る読み取りをすべて返す（`reading`）。承認の済んでいない Issue の本文は、どの読み取りでも伏せる。
`rank`・`apply`・`settle` は、その Issue への見積・順位・本文の訂正・閉じる操作を断る（`approval`）。
`read` の一覧と `candidates`・`rank`・`apply` は、本人の担当と担当者のいない Issue だけを扱う。`--all-assignees` を付けると、担当者に関わらず扱う（`charge`）。
`handoff-check` のほかのサブコマンドは `--repo`（省けば origin のリモート）と `--state-dir`（省けばメインディレクトリの保存先）を受ける。
`handoff-check` は外へ渡す文から、渡せないもの（内輪の名前・URL・パス・秘密の形）と人が決めるもの（金額・割合・メールアドレス・
敬称の付いた名前）を見つける（`handoff`）。GitHub もファイルの書き込みも使わず、文と名前を結果にもログにも写さない。
"""

from __future__ import annotations

import argparse
import json
import os
import uuid
from collections.abc import Callable
from pathlib import Path
from types import ModuleType
from typing import Any, NamedTuple, Optional

from ndf import cli as top
from ndf.adapters import github
from ndf.adapters.git import Git, GitError
from ndf.adapters.redmine import PASSING_KINDS as _TRANSIENT
from ndf.adapters.redmine import RedmineError
from ndf.contracts import causes, limits, result
from ndf.core import places, tracker
from ndf.core.settings import SettingsError
from ndf.domains.backlog import (
    actions,
    actions_decide,
    charge,
    collect,
    depth,
    due_decide,
    estimates_decide,
    handoff,
    issues_gh,
    issues_redmine,
    model,
    plan_decide,
    rank_decide,
    reading,
    reparent,
    settle,
    settle_decide,
    state,
    sub_scope,
)
from ndf.domains.backlog import tables as tables_mod
from ndf.domains.backlog import selection_decide as sel
from ndf.domains.backlog.approval import Gate, waiting_faults
from ndf.domains.backlog.cli_input import Ranked, Stop, given_rows, ndf_settings, rank_board, read_json
from ndf.domains.tickets import TicketsContext, context_of

TOOL = top.tool_of("ndf.domains.run.issues_cli")
# 集める候補の件数の上限の既定の方針（contracts/limits/）
CANDIDATES = "backlog.candidates"
# `read` の一覧の 1 回の文字数の上限と、検索・履歴の件数の上限の方針
READ_TEXT = "backlog.read-text"
READ_ROWS = "backlog.read-rows"
# plan のうち、今ある Issue へ書く並びのキーと、plan のすべてのキー
WRITTEN = ("rejected", "reschedule", "reparent", "actions")
PLAN_KEYS = {"repo", "rank", "create", *WRITTEN}


def hub(repo: str) -> github.GitHub:
    """`repo` への GitHub の読み書き（テストが差し替える）。"""
    return github.GitHub(repo, github.client())


def numbers(text: str) -> list[int]:
    try:
        return [int(x) for x in text.replace(" ", "").split(",") if x]
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"番号の並びはカンマ区切りの整数で書く: {text!r}") from exc


def ticket_context(main: Path) -> TicketsContext:
    """Redmine のチケットの読み書きの文脈（テストが差し替える）。"""
    return context_of(main)


def _redmine_main() -> Optional[Path]:
    """管理先が Redmine ならメインディレクトリ。git の外などで求められなければ GitHub として扱う（今までの振る舞い）。"""
    return tracker.redmine_main(Path.cwd())


class Source(NamedTuple):
    """Issue の読み書き先。`issues` のモジュールの関数は、第 1 引数に `target`（GitHub か Redmine の文脈）を取る。

    `repo` は状態の保存先・記録のキー・書き込み先と記録のリポジトリを比べる名前（Redmine は `redmine/<プロジェクト>`。GitHub の番号と混ぜない）。
    """

    issues: ModuleType
    target: Any
    repo: str


# 読み書き先から、Issue の承認の検証を作る関数（エントリポイントが渡す）
Opener = Callable[[Source], Gate]


def source_of(named: Optional[str] = None) -> Source:
    """今の作業ディレクトリの Issue の読み書き先。`named` は `--repo` で名指ししたリポジトリ。"""
    main = _redmine_main()
    if main is None:
        repo = named if named else Git(Path.cwd()).remote_repo()
        return Source(issues_gh, hub(repo), repo)
    ctx = ticket_context(main)
    return Source(issues_redmine, ctx, named if named else f"redmine/{ctx.cfg.project}")


def _tracker_source(a: argparse.Namespace) -> Source:
    return source_of(a.repo)


def _repo(a: argparse.Namespace) -> str:
    return a.repo if a.repo else Git(Path.cwd()).remote_repo()


def _stocktake_scope(src: Source) -> Optional[str]:
    """サブリポジトリの棚卸しが見てよい範囲。絞らなければ None（#7103）。

    設定は実行した所の clone のものなので、`--repo` で別のリポジトリを名指ししたときと、git の外では当てない。"""
    try:
        main = places.main_dir(Path.cwd())
    except places.PlaceError:  # noqa: NDF401 外部コマンド: git の外では clone の設定が無いので、絞らない
        return None
    found = sub_scope.stocktake_scope(main, os.environ)
    named_other = found is not None and src.issues is issues_gh and src.repo != Git(main).remote_repo()
    return None if named_other else found


def _sd(a: argparse.Namespace, repo: str) -> Path:
    return state.state_dir(Path.cwd(), repo, a.state_dir)


def _previous_metrics(sd: Path) -> dict[str, Any]:
    """前回の候補の収集の metrics（形が違えば空）。"""
    prev = state.read(sd, "backlog-candidates", {})
    return prev["metrics"] if isinstance(prev, dict) and isinstance(prev.get("metrics"), dict) else {}


# ---------------- candidates ----------------


def _carried(sd: Path) -> tuple[list[int], frozenset[int]]:
    """前回の候補の収集の持ち越しと、前回の深さの打ち切りの残り。と、そのうち見積の欠けだけで持ち越した課題。"""
    metrics = _previous_metrics(sd)
    deferred = metrics["deferred"] if isinstance(metrics.get("deferred"), list) else []
    weak = metrics["deferred_unscored"] if isinstance(metrics.get("deferred_unscored"), list) else []
    left = set(depth.left_over(sd))
    return sorted({n for n in deferred if isinstance(n, int)} | left), frozenset(n for n in weak if isinstance(n, int) and n not in left)


def _candidate_item(issue: dict[str, Any], routes: set[str]) -> dict[str, Any]:
    n = issue["number"]
    return {"kind": "issue", "name": f"#{n}", "result": "candidate", "number": n, "title": issue["title"],
            "routes": [r for r in sel.ROUTES if r in routes], "updated_at": issue["updated_at"],
            "digest": model.snapshot_digest(issue)}  # fmt: skip


class Gathering(NamedTuple):
    """候補の収集の求め。`add` は必ず候補に入れる番号、`everyone` は担当者の制約を外す指示、`skip` は候補に入れない番号、
    `is_seen` は Issue と経路から、前の棚卸しが見たままで候補に入れないかを決める口（#8167）。"""

    since_ref: Optional[str]
    add: list[int]
    depth: str = model.DIFF
    limit: int = int(limits.value(CANDIDATES, "count"))
    everyone: bool = False
    skip: frozenset[int] = frozenset()
    is_seen: Callable[[dict[str, Any], set[str]], bool] = lambda _issue, _routes: False


class Gathered(NamedTuple):
    """候補の収集の結果 JSON と、棚卸しが見てよい Issue と、前の棚卸しが見たままなので外した番号。"""

    result: dict[str, Any]
    view: charge.View
    seen: list[int]


def visible_issues(src: Source, everyone: bool = False) -> charge.View:
    """棚卸しが見てよい、開いた Issue（流してよい範囲と担当者で絞る）。"""
    return charge.view_of(src.issues, src.target, sub_scope.covered(_stocktake_scope(src), src.issues.open_issues(src.target)), everyone)


def _split_seen(want: Gathering, by_num: dict[int, dict[str, Any]], found: dict[int, set[str]]) -> tuple[dict[int, set[str]], list[int]]:
    """`want.skip` を除いた `found`（番号と経路）を、候補に入れるものと、前の棚卸しが見たままなので外す番号に分ける。"""
    left = {n: r for n, r in found.items() if n not in want.skip}
    seen = [n for n, r in left.items() if want.is_seen(by_num[n], r)]
    return {n: r for n, r in left.items() if n not in seen}, seen


def gather_candidates(src: Source, sd: Path, want: Gathering) -> Gathered:
    """候補を集めて記録へ書く（手順 1）。`ndf supervisor` の棚卸しも同じ処理を使う（#8166）。"""
    repo = src.repo
    carried, weak_carry = _carried(sd)
    scope = _stocktake_scope(src)
    in_scope = sub_scope.covered(scope, src.issues.open_issues(src.target))
    view = charge.view_of(src.issues, src.target, in_scope, want.everyone)
    issues = view.issues
    by_num = {i["number"]: i for i in issues}
    stored = state.read(sd, "backlog-estimates", {})
    since = collect.ref_time(Git(Path.cwd()), want.since_ref) if want.since_ref else None
    closed = tuple(src.issues.closed_since(src.target, since)) if since else ()
    found = collect.collect(issues, Path.cwd(), collect.Ask(want.since_ref, want.add, carried, want.depth, closed, since), stored)
    routes, seen = _split_seen(want, by_num, found.routes)
    picked = sel.select(routes, want.limit, want.depth, {n: i["updated_at"] for n, i in by_num.items()}, weak_carry)
    items = [_candidate_item(by_num[n], routes[n]) for n in picked.keep]
    counts = sel.by_route(routes, picked.keep)
    notes = found.notes + (
        [f"--add の {picked.manual_over} 件が上限 {want.limit} 件を超えたが、すべて候補に残した"] if picked.manual_over else []
    )
    metrics = {"repo": repo, "open": len(issues), "candidates": len(picked.keep), "limit": want.limit, "depth": want.depth,
               "since_ref": want.since_ref, "since": since, "deferred": picked.deferred, "carry": picked.carry, "deferred_unscored": picked.unscored_only,
               "carried": sorted(set(carried) & set(by_num)), "by_route": counts, "notes": notes}  # fmt: skip
    if scope is not None:
        notes.append(f"サブリポジトリなので、範囲（{scope}）の中の Issue だけを見た")
        metrics[sub_scope.IN_SCOPE] = sorted(i["number"] for i in in_scope)  # apply は、ここに無い Issue へ書かない
    state.write(sd, "backlog-candidates", {"metrics": metrics, "items": items})
    summary = f"候補 {len(picked.keep)} 件（open {len(issues)} 件中）: " + "・".join(f"{r} {c}" for r, c in counts.items() if c)
    if picked.deferred:
        summary += f"。上限 {want.limit} 件を超えた {len(picked.deferred)} 件は次の回が持ち越しとして拾う"
    return Gathered(result.result(TOOL, result.OK, summary, items, metrics, warnings=view.notes), view, seen)


def cmd_candidates(a: argparse.Namespace) -> dict[str, Any]:
    src = _tracker_source(a)
    return gather_candidates(src, _sd(a, src.repo), Gathering(a.since_ref, a.add, a.depth, a.limit, a.all_assignees)).result


# ---------------- rank ----------------


def _rank_metrics(repo: str, depth: str, board: rank_decide.Board, got: dict[str, Any], ranked: Ranked) -> dict[str, Any]:
    """順位の metrics と、metrics と表を合わせた digest（plan が照らす値）。見直しへ回した課題と戻した見積の課題は digest に入れない。"""
    metrics = {"repo": repo, "depth": depth, "order": board.order, "forward": got["forward"], "backward": got["backward"],
               "dropped": got["dropped"], "rejected_stale": got["rejected_stale"], "excluded": ranked.excluded, "sized": ranked.sized}  # fmt: skip
    digest = model.stable_digest({"metrics": metrics, "milestones": got["milestones"]})
    return {
        **metrics,
        "digest": digest,
        estimates_decide.LEFT_FOR_REVIEW: ranked.left_for_review,
        estimates_decide.RESTORED: ranked.restored,
    }


def _save_rank(sd: Path, metrics: dict[str, Any], got: dict[str, Any], kept: dict[str, Any], shared: list[str]) -> None:
    state.write(sd, "backlog-rank", {"metrics": metrics, "milestones": got["milestones"], "board": got["board"], charge.SHARED: shared})
    state.write(sd, "backlog-estimates", kept)


def _since(a: argparse.Namespace) -> str | None:
    """差分の棚卸しの起点のコミットの時刻（`--depth diff` で `--since-ref` を渡したときだけ）。起点を読めなければ invalid で止める。"""
    if not a.since_ref or a.depth != model.DIFF:
        return None
    try:
        return collect.ref_time(Git(Path.cwd()), a.since_ref)
    except (GitError, ValueError) as exc:
        raise Stop("invalid", f"--since-ref {a.since_ref} のコミットの時刻を読めない: {exc}") from exc


def _shown_waiting(faults: dict[int, str]) -> str:
    """確かめ待ちの Issue の並び。検証できなかったものには理由を添える。"""
    ref = tracker.ref_in(Path.cwd())
    return ", ".join(ref(n) + (f"（承認を検証できない: {why}）" if why else "") for n, why in faults.items())


def _rankable(a: argparse.Namespace, gate: Gate, issues: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """順位を付けてよい Issue と、除いた知らせ。確かめ待ちの Issue に見積か承認を渡していれば precondition で止める。"""
    waiting = waiting_faults(gate, (i["number"] for i in issues))
    given = {*given_rows(a.scores), *given_rows(a.sizes), *a.approved}
    refused = {n: why for n, why in waiting.items() if n in given}
    if refused:
        raise Stop("precondition", f"確かめ待ちの Issue には見積も順位も付けない（何も記録していない）: {_shown_waiting(refused)}")
    notes = [f"確かめ待ちの Issue {len(waiting)} 件には順位を付けていない: {_shown_waiting(waiting)}"] if waiting else []
    return [i for i in issues if i["number"] not in waiting], notes


def cmd_rank(a: argparse.Namespace, opener: Opener) -> dict[str, Any]:
    src = _tracker_source(a)
    repo = src.repo
    sd = _sd(a, repo)
    since = _since(a)
    in_scope = sub_scope.covered(_stocktake_scope(src), src.issues.open_issues(src.target))
    view = charge.view_of(src.issues, src.target, in_scope, a.all_assignees)
    issues, held_back = _rankable(a, opener(src), view.issues)
    redmine = src.issues is issues_redmine
    ranked = rank_board(a, sd, issues, None if redmine else src.target, since)
    warnings = [*view.notes, *held_back, *([issues_redmine.UNSUPPORTED["rank_table"]] if redmine else [])]
    board = ranked.board
    try:
        got = rank_decide.compute(board)
    except rank_decide.CycleError as exc:
        raise Stop("invalid", exc.text(tracker.ref_in(Path.cwd())), [{"number": n} for n in exc.numbers]) from exc
    metrics = _rank_metrics(repo, a.depth, board, got, ranked)
    _save_rank(sd, metrics, got, ranked.kept, view.shared)
    excluded = ranked.excluded
    summary = (f"順位を {len(board.estimates)} 件で算出した: 前倒し {len(got['forward'])} 件・後ろ倒し {len(got['backward'])} 件・"
               f"外した {len(excluded)} 件・見直しへ回した {len(ranked.left_for_review)} 件・戻した見積 {len(ranked.restored)} 件")  # fmt: skip
    if excluded:
        # 差分の棚卸しでも、外した課題（この回に採点すべき課題）を残したまま順位を反映しない（#3854 の決定 10）
        gaps = [{"kind": "estimate", "name": f"#{e['number']}", "reason": e["reason"]} for e in excluded]
        return result.stopped(TOOL, "incomplete", summary + "。外した課題に段階を付けて rank を打ち直す", gaps=gaps, metrics=metrics,
                              warnings=warnings)  # fmt: skip
    return result.result(TOOL, result.OK, summary, got["milestones"], metrics, warnings=warnings)


# ---------------- apply / revert ----------------


class _CheckedRank(NamedTuple):
    """plan が照らす rank.json の metrics と、検証で保留にした番号（移動を承認待ちで止める課題）と、表を組み直す値と、表を書かないマイルストーンの題。"""

    metrics: dict[str, Any]
    holds: set[int]
    board: dict[str, Any]
    shared: list[str]


def _checked_rank(sd: Path, plan: dict[str, Any]) -> _CheckedRank:
    """plan が照らす rank.json の metrics と保留。順位（rank）・却下・移動を持つ plan は rank.json と同じ digest を要る。"""
    if not (plan.get("rank") or plan.get("rejected") or plan.get("reschedule")):
        return _CheckedRank({}, set(), {}, [])
    rank = state.read(sd, "backlog-rank", None)
    if not isinstance(rank, dict) or not isinstance(rank.get("metrics"), dict):
        raise Stop("precondition", "rank.json が無い（rank を打ってから plan を作る）")
    metrics = rank["metrics"]
    if not isinstance(rank.get("board"), dict):
        raise Stop("precondition", "rank.json に表を組み直す値が無い（rank を打ち直して plan を作り直す）")
    if plan.get("rank") != metrics.get("digest"):
        raise Stop("invalid", "plan の rank が rank.json の digest と違う（rank を打ち直して plan を作り直す）")
    if metrics.get("excluded"):
        raise Stop("precondition", "rank.json の順位は外した課題を持つ（外した課題に段階を付けて rank を打ち直してから plan を作る）")
    checked = plan_decide.check(plan, metrics, tracker.ref_in(Path.cwd()))
    if checked.errors:
        raise Stop("invalid", "plan の誤り（1 件も書いていない）: " + " / ".join(checked.errors))
    return _CheckedRank(metrics, checked.holds if metrics else set(), rank["board"], rank[charge.SHARED] if charge.SHARED in rank else [])


def _check_repo(sd: Path, repo: str, plan: dict[str, Any]) -> None:
    """書き込み先と plan の repo を、記録（candidates.json）のリポジトリと照らす。記録が無い・違えば precondition で止める。"""
    recorded = _previous_metrics(sd).get("repo")
    if not isinstance(recorded, str):
        raise Stop("precondition", f"書き込み先 {repo} の記録（candidates.json）が無い（candidates を打ってから plan を作る）")
    if repo != recorded:
        raise Stop("precondition", f"書き込み先 {repo} は記録のリポジトリ {recorded} と違う（1 件も書いていない）")
    if plan.get("repo") not in (None, recorded):
        raise Stop("precondition", f"plan の repo {plan['repo']} は記録のリポジトリ {recorded} と違う（1 件も書いていない）")


def _check_scope(sd: Path, plan: dict[str, Any]) -> None:
    """範囲で絞った候補の記録があり、plan が範囲の外の Issue へ書くなら、1 件も書かずに precondition で止める（#7103）。"""
    metrics = _previous_metrics(sd)
    outside = sub_scope.outside_numbers(plan, WRITTEN, metrics[sub_scope.IN_SCOPE]) if sub_scope.IN_SCOPE in metrics else []
    if outside:
        shown = ", ".join(map(tracker.ref_in(Path.cwd()), outside))
        raise Stop("precondition", f"サブリポジトリの棚卸しは範囲の外の Issue へ書かない（1 件も書いていない）: {shown}")


def _check_charge(src: Source, plan: dict[str, Any]) -> None:
    """plan が、今ほかの人だけが担当している Issue へ書くなら、1 件も書かずに precondition で止める（#7118）。"""
    others = charge.held_by_others(src.issues, src.target, sub_scope.outside_numbers(plan, WRITTEN, ()))
    if others:
        shown = ", ".join(map(tracker.ref_in(Path.cwd()), others))
        raise Stop("precondition", f"ほかの人の担当の Issue へは書かない（1 件も書いていない。書くなら {charge.OPTION} を付ける）: {shown}")


def _check_approval(gate: Gate, plan: dict[str, Any]) -> None:
    """plan が確かめ待ちの Issue へ書くなら、1 件も書かずに precondition で止める（#7596）。"""
    waiting = waiting_faults(gate, sub_scope.outside_numbers(plan, WRITTEN, ()))
    if waiting:
        raise Stop("precondition", f"確かめ待ちの Issue へは書かない（1 件も書いていない）: {_shown_waiting(waiting)}")


def _write_tables(src: Source, tables: list[dict[str, Any]], shared: list[str]) -> dict[str, Any]:
    """順位の表を書く。Redmine と、ほかの人の担当の Issue があるマイルストーン `shared` の表は、書かずに理由を返す。"""
    if src.issues is issues_redmine:
        return tables_mod.not_written(tables)
    left = [t["title"] for t in tables if t["title"] in shared]
    got = tables_mod.write(src.target, [t for t in tables if t["title"] not in shared])
    return {**got, issues_redmine.NOT_DONE: issues_redmine.not_done("rank_table", charge.SHARED_TABLE, milestones=left)} if left else got


def _read_plan(path: str) -> dict[str, Any]:
    """plan を読み、形を確かめる（オブジェクトであること・知らないキー・actions と create の形）。"""
    plan = read_json(path)
    if not isinstance(plan, dict):
        raise Stop("invalid", "plan は JSON のオブジェクトで書く")
    unknown = sorted(set(plan) - PLAN_KEYS)
    if unknown:
        raise Stop("invalid", f"plan の知らないキー（1 件も書いていない）: {', '.join(unknown)}")
    if "repo" in plan and not isinstance(plan["repo"], str):
        raise Stop("invalid", "plan の repo は <所有者>/<名前> の文字列で書く（1 件も書いていない）")
    wrong = actions_decide.plan_errors(plan, tracker.ref_in(Path.cwd()))
    if wrong:
        raise Stop("invalid", "plan の誤り（1 件も書いていない）: " + " / ".join(wrong))
    return plan


def cmd_apply(a: argparse.Namespace, opener: Opener) -> dict[str, Any]:
    plan = _read_plan(a.plan)
    src = _tracker_source(a)
    repo = src.repo
    sd = _sd(a, repo)
    _check_repo(sd, repo, plan)
    reparent.entries_of(plan)
    _check_scope(sd, plan)
    if not a.all_assignees:
        _check_charge(src, plan)
    _check_approval(opener(src), plan)
    metrics, holds, board, shared = _checked_rank(sd, plan)
    journal = actions.Journal(sd)
    if metrics:
        state.write(sd, "backlog-rejected", plan_decide.rejected_after(state.read(sd, "backlog-rejected", []), plan, metrics))
    gh, mod = src.target, src.issues
    acted = actions.apply_actions(gh, journal, plan, mod, repo)
    made = actions.create(gh, journal, plan, mod)
    moves = actions.reschedule(gh, plan, holds, rank_decide.origin(board) if board else {}, mod)
    run_id = a.run_id if a.run_id else uuid.uuid4().hex
    parents = reparent.apply(gh, sd, plan, run_id, mod, repo)
    # 表は rank の時点の所属に、実際に済んだ移動を重ね、閉じた Issue を除いて組み直す（退けた・保留の移動は動かさない）。Redmine は書かない
    retable = rank_decide.retable(board, moves.placed, set(acted["gone"])) if plan.get("rank") else None
    tables = {} if retable is None else _write_tables(src, retable, shared)
    # sd は <保存先>/<repo> なので、打ち直しには保存先（親）を渡す
    again = ["--repo", repo, "--plan", str(Path(a.plan).resolve()), "--run-id", run_id, "--state-dir", str(sd.parent),
             *([charge.OPTION] if a.all_assignees else [])]  # fmt: skip
    return _apply_outcome(repo, run_id, again, {"acted": acted, "made": made, "moved": moves.moved, "move_failed": moves.failed,
                                                "holds": holds, "parents": parents, "tables": tables, "unmoved": moves.unmoved})  # fmt: skip


def _apply_failures(got: dict[str, Any]) -> list[dict[str, Any]]:
    """移動・付け直し・判定・起票・表の失敗を 1 つの列にする。"""
    tables = got["tables"]
    return [*got["move_failed"], *got["parents"]["failed"], *got["acted"]["failed"],
            *({"title": f["title"], "error": f["reason"]} for f in got["made"]["failed"]),
            *({"milestone": t, "error": "順位の表を書けない"} for t in (tables["failed"] if tables else []))]  # fmt: skip


def _not_done(got: dict[str, Any]) -> list[dict[str, Any]]:
    """行わなかった操作（ほかの人の担当の Issue があるマイルストーンの順位の表・Redmine に対応先が無い・名前から 1 つに決められない対象バージョン）と理由。"""
    key = issues_redmine.NOT_DONE
    table = [got["tables"][key]] if got["tables"] and key in got["tables"] else []
    return [*got["acted"][key], *got["made"][key], *table, *got["unmoved"]]


def _apply_warnings(got: dict[str, Any]) -> list[str]:
    """行わなかった操作の理由（同じ理由は 1 回）と、本文の訂正が上書きした人の編集があったこと。"""
    reasons = list(dict.fromkeys(str(x["reason"]) for x in _not_done(got)))
    over = got["acted"]["overwritten"]
    return [*reasons, *([f"本文の訂正が、読んだ後の人の本文の変更 {len(over)} 件を上書きした（overwritten）"] if over else [])]


def _apply_summary(got: dict[str, Any]) -> str:
    acted, made, parents = got["acted"], got["made"], got["parents"]
    buckets = acted["buckets"]
    return (f"反映した: 判定の反映 {len(buckets[actions_decide.APPLIED])} 件（閉じた {len(acted['closed'])} 件）・"
            f"起票 {len(made['created'])} 件・移動 {len(got['moved'])} 件・保留 {len(got['holds'])} 件・"
            f"付け直し {len(parents['applied'])} 件・承認待ち {len(buckets[actions_decide.WAITING])} 件・"
            f"人へ返した {len(buckets[actions_decide.RETURNED_BUCKET])} 件"
            + (f"・行わなかった操作 {len(not_done)} 件（理由は not_done）" if (not_done := _not_done(got)) else ""))  # fmt: skip


def _next_steps(waiting: list[int], skipped: list[int], holds: list[int]) -> list[str]:
    nxt, shown = [], tracker.ref_in(Path.cwd())
    if waiting:
        nxt.append('承認を得た課題に "approved": true を付けて同じ plan で apply を打ち直す')
    if holds:
        nxt.append("承認を待つ移動 " + " ".join(map(shown, holds))
                   + " は、承認を得たら rank を --approved で打ち直し、その rank で plan を作り直して apply を打つ")  # fmt: skip
    if skipped:
        nxt.append("plan の後に書き換わった " + " ".join(map(shown, skipped)) + " を判定し直す")
    return nxt


def _apply_outcome(repo: str, run_id: str, again_args: list[str], got: dict[str, Any]) -> dict[str, Any]:
    """反映の結果から status・要約・metrics を作る。失敗は止め、承認待ちと検証で飛ばした課題は gate で返す。"""
    acted, made, parents, tables = got["acted"], got["made"], got["parents"], got["tables"]
    buckets = acted["buckets"]
    failed = _apply_failures(got)
    out = {"repo": repo, **buckets, "closed": acted["closed"], "created": made["created"], "create_rejected": made["rejected"],
           "moved": got["moved"], "held": sorted(got["holds"]), "reparented": parents["applied"], "failed": failed,
           "before": parents["before"], "tables": tables, issues_redmine.NOT_DONE: _not_done(got), "overwritten": acted["overwritten"]}  # fmt: skip
    summary = _apply_summary(got)
    if failed:
        raise Stop("incomplete", f"{summary}。{len(failed)} 件が失敗した（同じ plan で打ち直せば済んだものは記録で飛ぶ。"
                   f"付け直しを戻すは ndf issues revert --run {run_id}）", acted["items"], failed)  # fmt: skip
    waiting, skipped, holds = buckets[actions_decide.WAITING], buckets[actions_decide.SKIPPED], sorted(got["holds"])
    if waiting or skipped or holds:
        nxt = _next_steps(waiting, skipped, holds)
        again = result.command(TOOL, "apply", *again_args)
        out["next_steps"] = nxt
        return result.result(TOOL, result.GATE, summary + "。" + "。".join(nxt), acted["items"], out, run_id=run_id,
                             routes={"approved": again, "finish": None}, warnings=_apply_warnings(got))  # fmt: skip
    return result.result(TOOL, result.OK, summary, acted["items"], out, run_id=run_id, warnings=_apply_warnings(got))


def cmd_revert(a: argparse.Namespace) -> dict[str, Any]:
    src = _tracker_source(a)
    got = reparent.revert(src.target, _sd(a, src.repo), a.run, src.issues, src.repo)
    if got["failed"]:
        raise Stop("incomplete", f"戻しの {len(got['failed'])} 件が失敗した", got["failed"], got["failed"])
    return result.result(TOOL, result.OK, f"付け直しを {len(got['reverted'])} 件戻した", metrics=got, run_id=a.run)


# ---------------- depth / settle ----------------


def cmd_depth_limits(a: argparse.Namespace) -> dict[str, Any]:
    seconds = depth.depth_seconds(ndf_settings(), a.depth)
    return result.result(TOOL, result.OK, f"{a.depth} の 1 回の秒の上限は {seconds} 秒", metrics={"depth": a.depth, "seconds": seconds})


def cmd_depth_record(a: argparse.Namespace) -> dict[str, Any]:
    repo = _repo(a)
    row = depth.record(_sd(a, repo), a.depth, a.event, a.left)
    return result.result(TOOL, result.OK, f"{a.depth} の {a.event} を記録した（残り {len(row['left'])} 件）", metrics=row)


def due_now(sd: Path, name: str, manual: bool = False) -> tuple[list[str], dict[str, Any]]:
    """深さ `name`（見直し・大整理）を起動する条件と判定に使った値（`due_decide.due`）。`sd` は状態の保存先。
    `ndf supervisor` の棚卸し（#6439）も同じ判定を使う。設定の形が違えば `Stop`。"""
    decl = ndf_settings()
    depth.depth_seconds(decl, name)  # 設定の形を確かめる
    try:
        cfg = due_decide.settings(name, depth.depth_entry(decl, name))
    except ValueError as exc:
        raise Stop("invalid", str(exc)) from exc
    return due_decide.due(name, state.read_lines(sd, "backlog-depths"), _previous_metrics(sd), cfg, manual)


def cmd_due(a: argparse.Namespace) -> dict[str, Any]:
    """見直し・大整理を起動するか。起動しなければ not_applicable で止まる（読み手は status で分ける）。"""
    trig, values = due_now(_sd(a, _repo(a)), a.depth, a.manual)
    out = {"depth": a.depth, "trigger": trig, "values": values}
    if not trig:
        return result.stopped(TOOL, "not_applicable", f"{a.depth} は起動しない（{json.dumps(values, ensure_ascii=False)}）", metrics=out)
    return result.result(TOOL, result.OK, f"{a.depth} を起動する（{'・'.join(trig)}）", metrics=out)


def _redmine_closer(ctx: TicketsContext) -> settle.Closer:
    """管理先が Redmine のとき、状態の読み取りと証拠の注記つきの完了（`done`）をチケットへ行う。"""
    return settle.Closer(lambda n: issues_redmine.issue_state(ctx, n), lambda n, body: issues_redmine.close_as_done(ctx, n, body))


def cmd_settle(a: argparse.Namespace, opener: Opener) -> dict[str, Any]:
    try:
        rows, bad = settle_decide.parse(read_json(a.file))
    except ValueError as exc:
        raise Stop("invalid", str(exc)) from exc
    repo = _repo(a)
    gh = hub(repo)  # 証拠（PR・コミット・ファイル）は管理先によらず GitHub のリポジトリで確かめる
    src = _tracker_source(a)
    closer = _redmine_closer(src.target) if src.issues is issues_redmine else None
    gate = opener(src)

    def refusal(n: int) -> Optional[str]:
        waiting = waiting_faults(gate, [n])
        return f"確かめ待ちの Issue は閉じない: {_shown_waiting(waiting)}" if waiting else None

    base = a.base if a.base else settle.default_branch(gh)
    items = [{"kind": "issue", "name": f"#{b['issue']}", "result": settle_decide.UNVERIFIED, **b} for b in bad]
    items += settle.settle(gh, rows, base, a.dry_run, closer, refusal)
    left = [i for i in items if i["result"] == settle_decide.UNVERIFIED]
    done = sum(1 for i in items if i["result"] in (settle_decide.CLOSED, settle_decide.VERIFIED))
    summary = f"証拠を確かめた Issue {done} 件を{'確かめた（閉じていない）' if a.dry_run else '閉じた'}"
    if left:
        raise Stop("refused", f"{summary}。証拠を確かめられない {len(left)} 件は閉じていない（IY5）", items)
    return result.result(TOOL, result.OK, summary, items, {"repo": repo, "base": base})


def _handoff_input(path: str, what: str) -> str:
    """文か名前の一覧のファイルを読む。読めない理由には中身を写さない（`UnicodeDecodeError` の文は中身の一部を持つ）。"""
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise Stop("invalid", f"{what}のファイルを UTF-8 で読めない（{type(exc).__name__}）: {path}") from None


def cmd_handoff_check(a: argparse.Namespace) -> dict[str, Any]:
    """外へ渡す文を調べる。渡せないものがあれば precondition で止まり、人が決めるものだけなら ok で並べる。"""
    text = _handoff_input(a.file, "文")
    names = handoff.names_from(_handoff_input(a.names, "名前の一覧")) if a.names else []
    items = handoff.find(text, names)
    blocked = sum(1 for i in items if i["handling"] == handoff.BLOCKED)
    metrics = {"blocked": blocked, "human": len(items) - blocked, "names": len(names), "undetectable": handoff.undetectable()}
    if blocked:
        detail = f"渡せないもの {blocked} 件を消してから渡す（人が決めるもの {len(items) - blocked} 件）"
        return result.stopped(TOOL, "precondition", detail, items=items, metrics=metrics)
    summary = f"渡せないものは無い。人が決めるもの {len(items) - blocked} 件を並べた。形で見つけられない種類は人が読んで確かめる"
    return result.result(TOOL, result.OK, summary, items, metrics)


# ---------------- read ----------------


def _read_open(a: argparse.Namespace, src: Source, gate: Gate) -> dict[str, Any]:
    in_scope = sub_scope.covered(_stocktake_scope(src), src.issues.open_issues(src.target))
    view = charge.view_of(src.issues, src.target, in_scope, a.all_assignees)
    page = reading.open_page(view.issues, src.issues, gate, a.start, int(limits.value(READ_TEXT, "count")))
    more = "" if page.next is None else f"。続きは --from {page.next} で読む"
    metrics = {"repo": src.repo, "open": len(view.issues), "next_from": page.next}
    return result.result(TOOL, result.OK, f"開いた Issue {len(view.issues)} 件のうち {len(page.items)} 件を読んだ{more}", page.items, metrics,
                         warnings=[*view.notes, *page.notes])  # fmt: skip


def _read_found(a: argparse.Namespace, src: Source, gate: Gate) -> dict[str, Any]:
    page, complete = reading.found_issues(src.issues, src.target, gate, a.search, int(limits.value(READ_ROWS, "count")))
    cut = [] if complete else ["当たりをすべては返していない。これだけで重複が無いとは判断せず、語を絞って探し直す"]
    return result.result(TOOL, result.OK, f"{len(page.items)} 件見つけた", page.items, {"repo": src.repo, "complete": complete},
                         warnings=[*cut, *page.notes])  # fmt: skip


def cmd_read(a: argparse.Namespace, opener: Opener) -> dict[str, Any]:
    """棚卸しに要る読み取り。Issue は承認の検証を通し、確かめ待ちの本文を伏せる。"""
    if a.path is not None and a.log is None:
        raise Stop("invalid", "--path は --log と一緒に使う")
    if a.log is not None:
        commits = reading.commit_rows(Git(Path.cwd()), a.log, a.path, int(limits.value(READ_ROWS, "count")))
        return result.result(TOOL, result.OK, f"コミットを新しい順に {len(commits)} 件読んだ", commits)
    if a.pull is not None:
        repo = _repo(a)
        return result.result(
            TOOL, result.OK, f"PR #{a.pull} を読んだ（本文は返さない）", [reading.pull_row(hub(repo), a.pull)], {"repo": repo}
        )
    src = _tracker_source(a)
    gate = opener(src)
    if a.search is not None:
        return _read_found(a, src, gate)
    if a.issue is None:
        return _read_open(a, src, gate)
    page = reading.one_issue(src.issues, src.target, gate, a.issue)
    return result.result(TOOL, result.OK, f"Issue #{a.issue} を読んだ", page.items, {"repo": src.repo}, warnings=page.notes)


HANDLERS: dict[str, Callable[[argparse.Namespace], dict[str, Any]]] = {
    "candidates": cmd_candidates,
    "revert": cmd_revert,
    "depth-limits": cmd_depth_limits,
    "depth-record": cmd_depth_record,
    "due": cmd_due,
    "handoff-check": cmd_handoff_check,
}
# Issue の承認の検証を通すサブコマンド
GATED_HANDLERS: dict[str, Callable[[argparse.Namespace, Opener], dict[str, Any]]] = {
    "read": cmd_read,
    "rank": cmd_rank,
    "apply": cmd_apply,
    "settle": cmd_settle,
}


def _add_depth_and_since_ref(p: argparse.ArgumentParser, since_ref_help: str) -> None:
    """candidates と rank が共有する --depth と --since-ref を足す。"""
    p.add_argument("--depth", choices=(model.DIFF, model.REVIEW), default=model.DIFF)
    p.add_argument("--since-ref", help=since_ref_help)


def _add_all_assignees(p: argparse.ArgumentParser) -> None:
    """read・candidates・rank・apply が共有する、担当者の制約を外す引数を足す。"""
    p.add_argument(charge.OPTION, action="store_true", help="ほかの人の担当の Issue も扱う（省けば本人の担当と担当者のいない Issue だけ）")


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--repo", help="<所有者>/<名前>（省けば origin）")
    common.add_argument("--state-dir", help="状態の保存先（省けば環境変数の保存先かメインディレクトリの既定の保存先）")
    parser = argparse.ArgumentParser(prog=f"ndf {TOOL}", description="課題の棚卸しと、解消する Issue を閉じる操作")
    sub = parser.add_subparsers(dest="action", required=True)
    rd = sub.add_parser(
        "read", parents=[common], help="棚卸しに要る読み取り（引数が無ければ、開いた Issue を番号の順に。確かめ待ちの本文は伏せる）"
    )
    what = rd.add_mutually_exclusive_group()
    what.add_argument(
        "--from", dest="start", type=int, default=0, help="開いた Issue の続きを読み始める番号（前の結果の metrics.next_from）"
    )
    what.add_argument("--issue", type=int, help="Issue 1 件と、渡せるコメント・親子と実装の PR の番号")
    what.add_argument("--search", help="探す語（閉じた Issue も探す。題と状態だけを返す）")
    what.add_argument("--pull", type=int, help="PR の状態と変えたファイル")
    what.add_argument("--log", help="コミットの履歴（ref か範囲 a..b）")
    rd.add_argument("--path", help="--log を絞るパス")
    _add_all_assignees(rd)
    c = sub.add_parser("candidates", parents=[common], help="候補を集める（手順 1）")
    c.add_argument("--add", type=numbers, default=[], help="必ず候補に入れる番号（カンマ区切り。上限で切らない）")
    c.add_argument("--limit", type=int, default=int(limits.value(CANDIDATES, "count")))
    _add_depth_and_since_ref(c, "差分の起点（タグか SHA）")
    _add_all_assignees(c)
    r = sub.add_parser("rank", parents=[common], help="順位を算出する")
    r.add_argument("--scores", help='見積の入力（{"issues": [...]}）')
    r.add_argument("--sizes", help='見積もりの記録から決めた Size（{"issues": [{"number", "size"}]}。size は尺度の値か "over"）')
    r.add_argument("--capacity", type=int)
    r.add_argument(
        "--milestones", type=lambda t: [x for x in t.split(",") if x], default=None, help="着手の順のマイルストーンの題（カンマ区切り）"
    )
    r.add_argument("--approved", type=numbers, default=[])
    _add_depth_and_since_ref(r, "差分の棚卸しの起点（タグか SHA）。見積が無く起点以前に作られた課題を見直しへ回す（diff だけ）")
    _add_all_assignees(r)
    ap = sub.add_parser("apply", parents=[common], help="plan を反映する（手順 3）")
    ap.add_argument("--plan", required=True)
    ap.add_argument("--run-id")
    _add_all_assignees(ap)
    rv = sub.add_parser("revert", parents=[common], help="付け直しを戻す")
    rv.add_argument("--run", required=True)
    dl = sub.add_parser("depth-limits", parents=[common], help="深さの 1 回の秒の上限")
    dl.add_argument("depth", choices=depth.DEPTHS)
    dr = sub.add_parser("depth-record", parents=[common], help="深さの実行を記録する（打ち切りは残りの番号を持つ）")
    dr.add_argument("--depth", choices=depth.DEPTHS, required=True)
    dr.add_argument("--event", choices=depth.EVENTS, required=True)
    dr.add_argument("--left", type=numbers, default=[])
    du = sub.add_parser("due", parents=[common], help="見直し・大整理を起動するか（起動しなければ not_applicable）")
    du.add_argument("depth", choices=depth.DEPTHS)
    du.add_argument("--manual", action="store_true", help="利用者が求めた")
    st = sub.add_parser("settle", parents=[common], help="解消する Issue を、閉じる証拠を確かめてから閉じる")
    st.add_argument("--file", required=True, help='入力（{"settle": [...]}）')
    st.add_argument("--base", help="基底のブランチ（省けば既定のブランチ）")
    st.add_argument("--dry-run", action="store_true", help="確かめるだけで閉じない")
    hc = sub.add_parser(
        "handoff-check", help="外へ渡す文から、内輪の名前・URL・パス・秘密の形と、金額・割合・メールアドレス・敬称の付いた名前を見つける"
    )
    hc.add_argument("--file", required=True, help="調べる文のファイル（UTF-8）")
    hc.add_argument("--names", help="内輪の名前（リポジトリ・フォルダ・プロジェクト）の一覧のファイル。1 行に 1 つ")
    return parser


def _github_kind(exc: github.GitHubError) -> str:
    if exc.quota is not None:
        return "infra_wait"
    return "transient" if exc.status == 0 or exc.status >= 500 else "precondition"


def _redmine_kind(exc: RedmineError) -> str:
    return "transient" if exc.kind in _TRANSIENT else "precondition"


def run(a: argparse.Namespace, opener: Opener) -> dict[str, Any]:
    """サブコマンドを打ち、結果を返す。分かっている失敗は停止理由の種類へ写す。"""
    try:
        return GATED_HANDLERS[a.action](a, opener) if a.action in GATED_HANDLERS else HANDLERS[a.action](a)
    except Stop as exc:
        extra = {"gaps": exc.gaps() or [{"kind": "write", "name": TOOL, "reason": str(exc)}]} if exc.kind == "incomplete" else {}
        return result.stopped(TOOL, exc.kind, str(exc), items=exc.items, **extra)
    except state.StateError as exc:
        return result.stopped(TOOL, exc.kind, str(exc))
    except (depth.DepthError, reparent.ReparentError) as exc:
        return result.stopped(TOOL, "invalid", str(exc))
    except GitError as exc:
        return result.stopped(TOOL, "precondition", str(exc))
    except github.GitHubError as exc:
        return result.stopped(TOOL, _github_kind(exc), str(exc), retry_after=exc.retry_after)
    except RedmineError as exc:
        return result.stopped(TOOL, _redmine_kind(exc), str(exc))
    except tracker.WriteError as exc:
        return result.stopped(TOOL, "transient" if exc.kind == "unknown" else "precondition", str(exc))
    except SettingsError as exc:
        return result.stopped(TOOL, "invalid", str(exc))
    except (tracker.ConfigError, tracker.CopyUnavailable) as exc:
        return result.stopped(TOOL, "invalid" if isinstance(exc, tracker.ConfigError) else "precondition", str(exc))


def main(argv: list[str], opener: Opener) -> int:
    """`opener` は Issue の承認の検証を作る関数。`ndf issues` のエントリポイント（`domains/run/issues_cli`）が渡す。"""
    try:
        a = build_parser().parse_args(argv)
    except SystemExit as exc:
        return causes.exit_code("invalid") if exc.code else 0
    return result.emit(run(a, opener))
