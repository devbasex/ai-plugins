"""`release-steps dispatch-merge` の読み取り・記録・起動・待ち（#4795 の設計の「workflow の起動と待ち」）。

`merge_on: dispatch` の設定で、会話のセッションが承認の記録の後に CD の workflow（`release.cd.workflow`）を起動し、その実行と
PR のキューを待って結果を返す。何をするかは `dispatch_decide` と `approval_decide` が決め、ここは読んだ値を渡して従うだけである。

| 打ち方 | 振る舞い |
| --- | --- |
| フラグ無し・`--redispatch`・`--reopen`・`--after-cancel` | 読んで判定し、起動に当たれば `send_once` だけが起動の要求を送る |
| `--recheck` | 読んで判定するが、起動の要求を送らない（送る行は `next` に待ちのフラグの無い `dispatch-merge` を返す） |
| `--wait-run`・`--wait-listed`・`--wait-queue` | 実行・一覧・キューを `adapters.ci.poll` の間隔で待ち、終われば読み直して判定する。起動の要求は送らない |

記録はすべて PR のコメントに置く（起動の意図・応答・再開）。会話のセッションを入れ替えても、同じ `--approval` で打ち直せば続く。
"""

from __future__ import annotations

import argparse
import time
from collections.abc import Callable
from typing import Any, NamedTuple, Optional

from ndf import cli
from ndf.adapters import github_actions, github_merge
from ndf.adapters.ci import QUEUED_STATES, poll
from ndf.adapters.github import GitHub, GitHubError
from ndf.adapters.publish import Publisher
from ndf.ci_queue import OPERATIONAL, RETRY, actions_status, wait_seconds
from ndf.contracts import limits, result
from ndf.core import release_approval
from ndf.domains.release import approval_decide, done_read, land, record, route_decide
from ndf.domains.release import dispatch_decide as dd
from ndf.domains.release.approval_decide import RunFacts

TOOL = cli.tool_of("ndf.domains.release.cli")
# 待ちの時計と眠り（GitHub の時刻と比べるので壁時計。テストが差し替える）
clock: Callable[[], float] = time.time
sleep: Callable[[float], None] = time.sleep
# 判定の読み足し（取り消しの主体・稼働状況・再開の記録）の上限
_RESOLVE = 4


class DispatchArgs(NamedTuple):
    number: int
    approval: int
    flags: dd.Flags


class Read(NamedTuple):
    """読んだ値: 判定の値・起動する workflow（ファイル名）・既定のブランチ・同じ承認の SSOT の投稿時刻。"""

    state: dd.DispatchState
    workflow: str
    default_branch: str
    since: Optional[str]


def _limits() -> dd.Limits:
    def num(key: str) -> float:
        return float(limits.value(RETRY, key))

    # 待ちの通算の秒は、工程の `ci_budget` の既定（`ndf ci merge` のキューの待ちと同じ値。`--budget` は受けない）
    budget = wait_seconds(argparse.Namespace(budget=None))
    return dd.Limits(int(num("retry")), int(num("reopen")), num("listed_seconds"), budget, QUEUED_STATES)


def runs_of(hub: GitHub, workflow: str, since: Optional[str], number: int, approval: int) -> tuple[RunFacts, ...]:
    """同じ承認の実行（名前が `ndf merge pr=<番号> approval=<ID> dispatch=<数字>` に合うもの）。"""
    rows = github_actions.dispatched_runs(hub, workflow, since)
    got = (RunFacts.of(r) for r in rows if isinstance(r, dict) and isinstance(r.get("id"), int))
    return tuple(r for r in got if approval_decide.dispatch_of(r.display_title, number, approval) is not None)


def read_state(hub: GitHub, args: DispatchArgs) -> Read | dict:
    """PR・マージ先の設定（照会 1 回）・コメント・同じ承認の実行を読み、判定の値を組む。`merge_on: dispatch` でなければ `invalid`。"""
    pull = hub.pull(args.number)
    pair, strategy = land.config_of(hub, pull)
    workflow = route_decide.dispatch_workflow_of(strategy)
    if workflow is None:
        detail = f"#{args.number} のマージ先の設定は release.cd.merge_on が dispatch でない。release-workflow.md の手順 4 のとおり起動する"
        return result.stopped(TOOL, "invalid", detail)
    # `strict` の squash の早送りは PR をマージ済みにせず閉じる。本番に入っていれば、判定の PR の状態をマージ済みにする
    squashed = record.closed_squash(hub, strategy.production, pull) is not None
    state_pull = pair.pull._replace(merged=True) if squashed else pair.pull
    stale: Optional[tuple[str, Optional[str]]] = None
    if state_pull.merged:
        comments = tuple(hub.comments(args.number))
    else:
        judged = land.gauge(hub, pull, (pair, strategy), args.approval).read
        comments = judged.comments
        stale = None if judged.judgment.approved else (judged.judgment.detail, judged.judgment.stale)
    slots = approval_decide.dispatch_slots(comments, hub.viewer().account_id, args.approval)
    since = next((c.created_at for c in comments if c.comment_id == args.approval and c.created_at), None)
    runs = runs_of(hub, workflow, since, args.number, args.approval)
    intents = frozenset(i.comment_id for i in slots.intents)
    done = (
        done_read.read_done(hub, comments, state_pull, args.approval, (workflow, pair.default_branch, intents), runs)
        if state_pull.merged
        else None
    )
    state = dd.DispatchState(args.number, args.approval, state_pull, runs, slots, done, stale, clock(), args.flags, _limits())
    return Read(state, workflow, pair.default_branch, since)


def cancel_cause(hub: GitHub, run_id: int) -> str:
    """取り消された実行のジョブと、取り消されたジョブの注記を読み、取り消した主体を決める（読めなければ `unknown`）。"""
    try:
        jobs = github_actions.run_jobs(hub, run_id)
        notes = [
            n for j in jobs if j.get("conclusion") == dd.CANCELLED_CONCLUSION for n in github_actions.check_annotations(hub, int(j["id"]))
        ]
    except (GitHubError, KeyError, TypeError, ValueError):
        return dd.cancel_cause_of(None)
    return dd.cancel_cause_of(notes)


def outage_of(status: Optional[str]) -> Optional[str]:
    """GitHub Actions の稼働状況が平常でなければその状態（障害の情報が無い・平常なら None）。"""
    return status if status is not None and status != OPERATIONAL else None


def _next(hub: GitHub, args: DispatchArgs, flags: tuple[str, ...]) -> dict:
    return result.command(TOOL, "dispatch-merge", "--repo", hub.repo, "--pr", str(args.number), "--approval", str(args.approval), *flags)


def _result(hub: GitHub, args: DispatchArgs, action: dd.Action) -> dict:
    """判定の結果を結果 JSON にする。"""
    outputs: dict[str, Any] = {"repo": hub.repo}
    if action.dispatch is not None:
        outputs["dispatch"] = action.dispatch
    run_id = action.run.run_id if action.run is not None else action.run_id
    if run_id is not None:
        outputs["run_id"] = run_id
    if action.run is not None and action.run.url:
        outputs["run_url"] = action.run.url
    if action.stale is not None:
        outputs["stale"] = action.stale
    upcoming = _next(hub, args, action.next) if action.next is not None else None
    if action.kind == dd.OK:
        return result.result(TOOL, result.OK, action.detail, outputs=outputs, next=upcoming)
    kind = github_merge.MERGE_QUEUE_PENDING if action.cause == dd.PENDING else action.cause
    return result.stopped(TOOL, kind if kind else "unknown", action.detail, outputs=outputs, next=upcoming)


def _resolve(hub: GitHub, args: DispatchArgs, got: Read, judge: Callable[[dd.DispatchState], dd.Action]) -> tuple[Read, dd.Action]:
    """判定が読み足しを求めたら（取り消しの主体・稼働状況・再開の記録）、読んで判定し直す。"""
    action = judge(got.state)
    for _ in range(_RESOLVE):
        if action.kind == dd.NEED_CAUSE and action.run is not None:
            got = got._replace(state=got.state._replace(cancel=cancel_cause(hub, action.run.run_id)))
        elif action.kind == dd.NEED_STATUS:
            got = got._replace(state=got.state._replace(status=outage_of(actions_status(hub.api.config.base_url)), status_read=True))
        elif action.kind == dd.WRITE_REOPEN:
            Publisher(hub).comment(args.number, release_approval.render_dispatch_reopen(args.approval, int(action.run_id or 1)))
            args = args._replace(flags=dd.Flags())
            again = read_state(hub, args)
            if isinstance(again, dict):
                return got, dd.Action(dd.STOPPED, str(again["cause"]["detail"]), "unknown")
            got = again
        else:
            return got, action
        action = judge(got.state)
    return got, action


def _follow_action(hub: GitHub, args: DispatchArgs, got: Read, action: dd.Action) -> dict:
    """判定の行動に従う: 起動・待ちへ移る・結果を返す。"""
    if action.kind == dd.SEND and action.slot is not None:
        return send_once(hub, args._replace(flags=got.state.flags), got, action.slot)
    if action.kind == dd.KEEP_RUN and action.run is not None:
        return wait_run(hub, args, action.run.run_id)
    if action.kind == dd.KEEP_LISTED:
        return wait_listed(hub, args)
    return _result(hub, args, action)


def run(hub: GitHub, args: DispatchArgs) -> dict:
    """`dispatch-merge` のエントリポイント。待ちのフラグは待ちの関数へ、ほかは読んで判定する。"""
    mode = args.flags.mode
    if mode == dd.WAIT_RUN and args.flags.run_id is not None:
        return wait_run(hub, args, args.flags.run_id)
    if mode == dd.WAIT_LISTED:
        return wait_listed(hub, args)
    if mode == dd.WAIT_QUEUE:
        return wait_queue(hub, args)
    got = read_state(hub, args)
    if isinstance(got, dict):
        return got
    got, action = _resolve(hub, args, got, dd.decide)
    return _follow_action(hub, args, got, action)


def send_once(hub: GitHub, args: DispatchArgs, got: Read, slot: str) -> dict:
    """意図の記録を書き、一覧を読み直して自分の記録が有効なときだけ起動の要求を送り、応答の記録を書く。"""
    s = got.state
    body = release_approval.render_dispatch(args.approval, slot, s.slots.reopen, s.slots.used(slot) + 1)
    try:
        mine = Publisher(hub).comment(args.number, body).comment_id
    except GitHubError as exc:
        return result.stopped(
            TOOL, "unknown", f"#{args.number} の起動の意図の記録を書けない（起動していない）: {exc}", next=_next(hub, args, ())
        )
    seen = tuple(hub.comments(args.number))
    slots = approval_decide.dispatch_slots(seen, hub.viewer().account_id, args.approval)
    own_at = next((c.created_at for c in seen if c.comment_id == mine and c.created_at), None)
    s = s._replace(slots=slots)
    dl = dd.deadline_of(s, s.flags.deadline, own_at)
    deadline = ("--deadline", dl) if dl is not None else ()
    if mine not in {i.comment_id for i in slots.intents}:
        action = dd.Action(dd.OK, f"#{args.number} は別の打ち直しが同じ順番で起動する。その実行を待つ", dispatch=dd.RUNNING,
                           next=("--wait-listed", *deadline))  # fmt: skip
        return _result(hub, args, action)
    inputs = {"step": "merge", "pr": str(args.number), "approval": str(args.approval), "dispatch": str(mine)}
    sent = github_actions.dispatch_workflow(hub, got.workflow, got.default_branch, inputs)
    return _after_sent(hub, args, mine, sent, deadline)


def _after_sent(hub: GitHub, args: DispatchArgs, mine: int, sent: github_actions.DispatchResponse, deadline: tuple[str, ...]) -> dict:
    """起動の要求の応答を記録し、応答の分け方ごとに返す（4xx は打ち直しで送り、応答なし・5xx・204 は載るのを待つ）。"""
    note = ""
    if sent.status is not None:
        try:
            Publisher(hub).comment(args.number, release_approval.render_dispatch_result(mine, sent.status, sent.run_id, sent.url))
        except GitHubError as exc:
            note = f"（応答の記録を書けない: {exc}）"
    kind = dd.response_kind(sent.status, sent.run_id)
    if kind == dd.REJECTED_RESPONSE:
        detail = f"#{args.number} の起動の要求が {sent.status} で断られた{note}。原因を直して打ち直す"
        return _result(hub, args, dd.Action(dd.STOPPED, detail, dd.FAILED, next=deadline))
    if kind == dd.RUN and sent.run_id is not None:
        run = RunFacts(sent.run_id, sent.url, "queued", None, "", "", "", "", "")
        action = dd.Action(dd.OK, f"#{args.number} の workflow を起動した（{sent.url}）{note}", dispatch=dd.DISPATCHED, run=run,
                           next=("--wait-run", str(sent.run_id), *deadline))  # fmt: skip
        return _result(hub, args, action)
    what = "応答を受け取れなかった" if sent.status is None else f"{sent.status} で受け付けられた"
    action = dd.Action(dd.OK, f"#{args.number} の起動の要求は{what}{note}。実行が一覧に載るのを待つ", dispatch=dd.DISPATCHED,
                       next=("--wait-listed", *deadline))  # fmt: skip
    return _result(hub, args, action)


def _read_run(hub: GitHub, run_id: int) -> Optional[RunFacts]:
    try:
        return RunFacts.of(hub.workflow_run(run_id))
    except (GitHubError, KeyError, TypeError, ValueError):  # noqa: NDF401 ネットワーク: 読めなければ次の間隔で読み直す
        return None


def _until(given: Optional[str], start: Optional[str], budget: float) -> float:
    at = dd.epoch_of(given)
    if at is not None:
        return at
    began = dd.epoch_of(start)
    return (began if began is not None else clock()) + budget


def wait_run(hub: GitHub, args: DispatchArgs, run_id: int) -> dict:
    """実行 `run_id` の完了を待ち、読み直して `after_run` で返す。期限は `--deadline`（無ければ実行の作成時刻から `ci_budget`）。"""
    first = _read_run(hub, run_id)
    until = _until(args.flags.deadline, first.created_at if first is not None else None, _limits().budget)
    last, settled = poll(lambda: _read_run(hub, run_id), lambda r: r is not None and r.status == dd.COMPLETED, until, clock, sleep)
    if not settled or last is None:
        url = last.url if last is not None else f"実行 {run_id}"
        action = dd.Action(
            dd.STOPPED, f"#{args.number} の {url} の完了を期限まで待った。Actions の画面で実行の状態を確かめる", dd.PENDING, run=last
        )
        return _result(hub, args, action)
    got = read_state(hub, args)
    if isinstance(got, dict):
        return got
    got, action = _resolve(hub, args, got, lambda st: dd.after_run(st, last))
    return _follow_action(hub, args, got, action)


def _listed_reader(hub: GitHub, got: Read, args: DispatchArgs, intent: int) -> Callable[[], Optional[RunFacts]]:
    def look() -> Optional[RunFacts]:
        try:
            runs = runs_of(hub, got.workflow, got.since, args.number, args.approval)
        except GitHubError:  # noqa: NDF401 ネットワーク: 読めなければ次の間隔で読み直す
            return None
        return dd.dispatched_run(got.state._replace(runs=runs), intent)

    return look


def wait_listed(hub: GitHub, args: DispatchArgs) -> dict:
    """最も新しい意図の記録の ID を `dispatch=` に持つ実行が載るまで待ち、載れば `wait_run` へ移る。載るまでの上限の後は
    稼働状況で決める（障害の最中は送らずに待ち続ける）。"""
    got = read_state(hub, args)
    if isinstance(got, dict):
        return got
    latest = dd.latest_intent(got.state)
    if latest is None:
        return _result(hub, args, dd.Action(dd.STOPPED, f"#{args.number} に待つ起動の要求の記録が無い", dd.FAILED, next=()))
    look, limit = _listed_reader(hub, got, args, latest.comment_id), got.state.limits
    total = _until(args.flags.deadline, latest.created_at, limit.budget)
    listed = min(_until(None, latest.created_at, limit.listed), total)
    found, settled = poll(look, lambda r: r is not None, listed, clock, sleep)
    if settled and found is not None:
        return wait_run(hub, args, found.run_id)
    if listed >= total:
        return _result(
            hub, args, dd.Action(dd.STOPPED, f"#{args.number} の起動の要求（{latest.url}）の実行が期限まで一覧に載らない", dd.PENDING)
        )
    base_url = hub.api.config.base_url
    action = dd.after_listed(got.state, outage_of(actions_status(base_url)))
    if action.kind != dd.KEEP_LISTED:
        return _result(hub, args, action)
    seen, settled = poll(
        lambda: (look(), outage_of(actions_status(base_url))), lambda v: v[0] is not None or v[1] is None, total, clock, sleep
    )
    if seen[0] is not None:
        return wait_run(hub, args, seen[0].run_id)
    if settled:
        return _result(hub, args, dd.after_listed(got.state, seen[1]))
    why = f"GitHub Actions の障害（https://www.githubstatus.com/）が期限まで続いた。最後の起動の要求: {latest.url}"
    return _result(hub, args, dd.Action(dd.STOPPED, f"#{args.number}: {why}", dd.PENDING))


def wait_queue(hub: GitHub, args: DispatchArgs) -> dict:
    """PR がマージキューを出るまで待ち、読み直して `after_queue` で返す。起動の要求は送らない。"""
    got = read_state(hub, args)
    if isinstance(got, dict):
        return got
    until = _until(dd.deadline_of(got.state, args.flags.deadline, None), got.state.pull.enqueued_at, got.state.limits.budget)
    _queued, settled = poll(lambda: hub.in_merge_queue(args.number), lambda queued: not queued, until, clock, sleep)
    if not settled:
        return _result(
            hub, args, dd.Action(dd.STOPPED, f"#{args.number} は期限までマージキューを出なかった", dd.PENDING, dispatch=dd.QUEUED)
        )
    again = read_state(hub, args)
    if isinstance(again, dict):
        return again
    return _result(hub, args, dd.after_queue(again.state))
