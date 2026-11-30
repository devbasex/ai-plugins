"""`release-steps dispatch-merge` の判定（入出力の無い関数。#4795 の設計の「workflow の起動と待ち」）。

読み取り・記録・起動・待ちは `dispatch` が持ち、ここは読んだ値（`DispatchState`）から何をするか（`Action`）だけを決める。
`decide` は設計の表を次の順に当てる。

| 順 | 当てる表・条件 | 結果 |
| --- | --- | --- |
| 1 | PR がマージ済みで、後処理の完了の記録がある | `done` |
| 2 | PR が未マージで、`--approval` の承認が今は有効でない（どのフラグでも） | `approval_stale`。送らず書かない |
| 3 | `--reopen` | 上限の停止の後で再開の回数が残れば再開の記録を書く（以後は新しいセグメントの記録だけで数える） |
| 4 | 最も新しい有効な意図の記録から起動した実行が一覧に無い | 「起動の要求の記録」の表（`response_kind`） |
| 5 | 「`dispatch-merge` の打ち直し」の表 | `running`・`queued`・起動（スロット `merge`・`post`） |
| 6〜8 | 起動に当たったとき | スロットの上限・通算の期限で止まる。`--recheck` は送らない。置き換え先の無い取り消しは主体で分ける |

時刻は GitHub の時刻（ISO 8601）で受け、壁時計の秒（`now`）と比べる。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import NamedTuple, Optional

from ndf.contracts import facts
from ndf.core.merge_approval import STALE_KIND
from ndf.core.release_approval import SLOT_MERGE, SLOT_POST, DispatchIntent, DoneRecord
from ndf.core.release_config import PullState
from ndf.domains.release.approval_decide import DispatchSlots, RunFacts, dispatch_of
from ndf.domains.release.checks_decide import OUTCOMES

# 待ちのフラグ（互いに排他。`PLAIN` はフラグの無い `dispatch-merge`）
PLAIN, WAIT_RUN, WAIT_LISTED, WAIT_QUEUE = "", "wait_run", "wait_listed", "wait_queue"
RECHECK, REDISPATCH, REOPEN, AFTER_CANCEL = "recheck", "redispatch", "reopen", "after_cancel"
# `outputs.dispatch`
# 実行の結論の取り消し（結論の区分の表で、区分が通過・失敗・待ちのどれでもない 1 行。`outputs.dispatch` の取り消しも同じ値）
CANCELLED_CONCLUSION = next(r["id"] for r in facts.rows(OUTCOMES) if r["outcome"] not in ("passed", "failed", "pending"))
DISPATCHED, RUNNING, DONE, QUEUED, CANCELLED = "dispatched", "running", "done", "queued", CANCELLED_CONCLUSION
# `Action.kind`（`OK`・`STOPPED` は結果、ほかは `dispatch` が続ける行動）
OK, STOPPED, SEND, WRITE_REOPEN = "ok", "stopped", "send", "write_reopen"
NEED_CAUSE, NEED_STATUS, KEEP_RUN, KEEP_LISTED = "need_cause", "need_status", "keep_run", "keep_listed"
# 停止の種別。`PENDING` は待ちの期限で、`dispatch` が `ci_pending` へ写す。上限の停止は `refused` にし、待ちの期限と見分ける
STALE, PENDING, FAILED, REFUSED = STALE_KIND, "pending", "deploy_failed", "refused"
LIMIT = REFUSED
# 起動の応答の分け方（`response_kind`）と取り消した主体（`cancel_cause_of`）
REJECTED_RESPONSE, UNCERTAIN, RUN, ACCEPTED = "rejected", "uncertain", "run", "accepted"
HUMAN, OPERATIONAL, UNKNOWN = "human", "operational", "unknown"
COMPLETED = "completed"
_HUMAN_NOTE = re.compile(r"^The run was canceled by @[^ ]+\.$")
_OPERATIONAL_NOTES = ("has exceeded the maximum execution time of", "The runner has received a shutdown signal")


class Flags(NamedTuple):
    """受けたフラグ。`run_id` は `--wait-run`・`--after-cancel` の実行、`deadline` は `--deadline`（ISO 8601）。"""

    mode: str = PLAIN
    run_id: Optional[int] = None
    deadline: Optional[str] = None


class Limits(NamedTuple):
    """起動し直しの上限 `retry`・再開の上限 `reopen`（`contracts/limits/release.dispatch-retry.json`）、載るまでの秒 `listed`、
    待ちの通算の秒 `budget`（`ci_budget` の既定）、ランナーの割り当てを待つ状態 `waiting`（`adapters.ci.QUEUED_STATES`）。"""

    retry: int
    reopen: int
    listed: float
    budget: float
    waiting: frozenset[str] = frozenset()


class DispatchState(NamedTuple):
    """判定に要る値。`runs` は同じ承認の実行（名前が合うもの）、`stale` は PR が未マージで承認が有効でないときの理由の文と
    `outputs.stale`、`cancel` は取り消された実行の主体（読んだときだけ）、`status` は平常でない Actions の稼働状況（`status_read` が真のときだけ読んだ値）。"""

    number: int
    approval: int
    pull: PullState
    runs: tuple[RunFacts, ...]
    slots: DispatchSlots
    done: Optional[DoneRecord]
    stale: Optional[tuple[str, Optional[str]]]
    now: float
    flags: Flags
    limits: Limits
    cancel: Optional[str] = None
    status: Optional[str] = None
    status_read: bool = False


class Action(NamedTuple):
    """何をするか。`next` は次に打つ `dispatch-merge` のフラグ（None は返さない。空は待ちのフラグの無い `dispatch-merge`）。"""

    kind: str
    detail: str = ""
    cause: Optional[str] = None
    dispatch: Optional[str] = None
    run: Optional[RunFacts] = None
    next: Optional[tuple[str, ...]] = None
    slot: Optional[str] = None
    stale: Optional[str] = None
    run_id: Optional[int] = None


def epoch_of(at: Optional[str]) -> Optional[float]:
    """GitHub の時刻の壁時計の秒（読めなければ None）。"""
    try:
        return datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp() if at else None
    except ValueError:  # noqa: NDF401 利用者の入力: 読めない時刻は起点に使わない
        return None


def iso_of(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def response_kind(status: Optional[int], run_id: Optional[int]) -> str:
    """起動の応答の分け方。4xx だけが確実な拒否で、応答なし・5xx は受け付けられたかが確定しない。"""
    if status is None or status >= 500:
        return UNCERTAIN
    if 400 <= status < 500:
        return REJECTED_RESPONSE
    return RUN if status == 200 and run_id is not None else ACCEPTED


def pick_running(runs: Sequence[RunFacts], waiting: frozenset[str]) -> Optional[RunFacts]:
    """未完了の実行のうち、ランナーを待つ状態 `waiting` でない（実行中の）ものを優先し、無ければ最も遅く作られたもの
    （同じ組で待機できるのは後の 1 件）。"""
    pending = [r for r in runs if r.status != COMPLETED]
    if not pending:
        return None
    going = [r for r in pending if r.status not in waiting]
    return max(going if going else pending, key=lambda r: (r.created_at, r.run_id))


def cancel_cause_of(annotations: Optional[Sequence[str]]) -> str:
    """取り消されたジョブの注記から取り消した主体を決める。人の形が 1 つでもあれば人、時間の上限かランナーの停止の形だけなら
    運用上の原因、読めない・無い・どの形にも合わなければ `unknown`（人が止めた場合と同じに扱う）。"""
    if not annotations:
        return UNKNOWN
    if any(_HUMAN_NOTE.match(a) for a in annotations):
        return HUMAN
    return OPERATIONAL if any(n in a for a in annotations for n in _OPERATIONAL_NOTES) else UNKNOWN


def _dl(deadline: Optional[str]) -> tuple[str, ...]:
    return ("--deadline", deadline) if deadline is not None else ()


def latest_intent(s: DispatchState) -> Optional[DispatchIntent]:
    seg = s.slots.segment()
    return seg[-1] if seg else None


def dispatched_run(s: DispatchState, intent: int) -> Optional[RunFacts]:
    """意図の記録 `intent` から起動した実行（`dispatch=` がその ID。複数あれば最も遅く作られたもの）。"""
    got = [r for r in s.runs if dispatch_of(r.display_title, s.number, s.approval) == intent]
    return max(got, key=lambda r: (r.created_at, r.run_id)) if got else None


def deadline_of(s: DispatchState, given: Optional[str], own_intent_at: Optional[str]) -> Optional[str]:
    """期限（設計の「期限の起点」）。マージ済みでは None。`--reopen` 以外で `given` があればそれ。無ければ今の再開のセグメントの最も早い
    意図の記録・自分が書いた意図の記録・キューへの追加時刻の順に起点を決め、`budget` を足す。"""
    if s.pull.merged:
        return None
    if given is not None and s.flags.mode != REOPEN:
        return given
    starts = [t for t in (epoch_of(i.created_at) for i in s.slots.segment()) if t is not None]
    start = min(starts) if starts else epoch_of(own_intent_at if own_intent_at is not None else s.pull.enqueued_at)
    return iso_of(start + s.limits.budget) if start is not None else None


def _checks_passed(s: DispatchState, deadline: Optional[str]) -> bool:
    at = epoch_of(deadline)
    return at is not None and s.now >= at


def _last_url(s: DispatchState) -> str:
    """最後に完了した実行の URL（無ければ最後の意図の記録の URL）。"""
    done = [r for r in s.runs if r.status == COMPLETED]
    if done:
        return max(done, key=lambda r: (r.created_at, r.run_id)).url
    latest = latest_intent(s)
    return latest.url if latest is not None else ""


def _done_action(s: DispatchState) -> Action:
    url = s.done.run_url if s.done is not None else ""
    return Action(OK, f"#{s.number} は承認 {s.approval} でマージと後処理を終えた（{url}）", dispatch=DONE)


def _stale_stop(s: DispatchState) -> Action:
    detail, kind = s.stale if s.stale is not None else ("", None)
    return Action(STOPPED, f"#{s.number}: {detail}（資料を作り直して承認を取り直す）", STALE, stale=kind)


def _limit_stop(s: DispatchState, why: str) -> Action:
    return Action(
        STOPPED,
        f"#{s.number} の承認 {s.approval} で{why}。最後の失敗の記録: {_last_url(s)}。原因を直した後に同じ承認で --reopen を打てば再開できる",
        LIMIT,
    )


def decide(s: DispatchState) -> Action:
    """待ちのフラグの無い `dispatch-merge`・`--recheck`・`--redispatch`・`--reopen`・`--after-cancel` の判定（モジュールの説明の表）。"""
    if s.pull.merged and s.done is not None:
        return _done_action(s)
    if not s.pull.merged and s.stale is not None:
        return _stale_stop(s)
    if s.flags.mode == REOPEN:
        return _reopen_action(s)
    latest = latest_intent(s)
    if latest is not None and dispatched_run(s, latest.comment_id) is None:
        got = _unlisted(s, latest)
        if got is not None:
            return got
    return _table(s)


def _reopen_action(s: DispatchState) -> Action:
    """`--reopen`: 上限の停止（スロットを使い切ったか、未マージで今の再開から数えた通算の期限を過ぎた）の後で、再開の回数が残るときだけ
    再開の記録を書く。どちらの停止も `_limit_stop` が `--reopen` を案内する（設計の「上限の後の再開」の (2)）。"""
    exhausted = any(s.slots.used(slot) >= s.limits.retry + 1 for slot in (SLOT_MERGE, SLOT_POST))
    expired = not s.pull.merged and _checks_passed(s, deadline_of(s, None, None))
    if not (exhausted or expired):
        return Action(
            STOPPED,
            f"#{s.number} の承認 {s.approval} は起動の回数の上限でも通算の期限でも止まっていない（--reopen はどちらかで止まった後に打つ）",
            REFUSED,
        )
    if len(s.slots.reopens) >= s.limits.reopen:
        return Action(STOPPED, f"#{s.number} は同じ承認で再開できる回数を使い切った。最後の失敗の記録: {_last_url(s)}", LIMIT)
    return Action(WRITE_REOPEN, f"#{s.number} の承認 {s.approval} の起動の上限を数え直す", run_id=len(s.slots.reopens) + 1)


def _unlisted(s: DispatchState, latest: DispatchIntent) -> Optional[Action]:
    """最も新しい意図の記録の実行が一覧に無いときの「起動の要求の記録」の表。受け付けられた要求が無ければ None（表へ進む）。"""
    got = s.slots.results.get(latest.comment_id)
    kind = response_kind(got.status if got is not None else None, got.run_id if got is not None else None)
    dl = deadline_of(s, s.flags.deadline, None)
    if kind == REJECTED_RESPONSE:
        return None
    if kind == RUN and got is not None and got.run_id is not None:
        flags = ("--wait-run", str(got.run_id), *_dl(dl))
        return Action(OK, f"#{s.number} の起動は実行 {got.run_id} に決まっている", dispatch=RUNNING, next=flags, run_id=got.run_id)
    if s.flags.mode == REDISPATCH:
        return None
    listed = epoch_of(latest.created_at)
    if listed is None or s.now < listed + s.limits.listed:
        return Action(
            OK, f"#{s.number} の起動の要求（{latest.url}）の実行が一覧に載るのを待つ", dispatch=RUNNING, next=("--wait-listed", *_dl(dl))
        )
    if not s.status_read:
        return Action(NEED_STATUS)
    return after_listed(s, s.status)


def after_listed(s: DispatchState, outage: Optional[str]) -> Action:
    """載るまでの上限に当たった後。GitHub Actions の障害の最中（`outage` は平常でない稼働状況）なら送らずに待ち続け、障害の情報が
    無いか平常（None）なら `--redispatch`。"""
    if outage is not None:
        return Action(KEEP_LISTED, f"GitHub Actions の稼働状況が {outage}（https://www.githubstatus.com/）。送り直さずに待つ")
    latest = latest_intent(s)
    url = latest.url if latest is not None else ""
    dl = deadline_of(s, s.flags.deadline, None)
    return Action(
        STOPPED,
        f"#{s.number} の起動の要求（{url}）から実行が作られなかった。--redispatch で起動し直す",
        FAILED,
        next=("--redispatch", *_dl(dl)),
    )


def _table(s: DispatchState) -> Action:
    """「`dispatch-merge` の打ち直し」の表。"""
    dl = deadline_of(s, s.flags.deadline, None)
    late = not s.pull.merged and _checks_passed(s, dl)
    running = pick_running(s.runs, s.limits.waiting)
    if running is not None:
        if s.flags.mode == RECHECK and late:
            return Action(STOPPED, f"#{s.number} の実行 {running.url}（{running.status}）は期限を過ぎた", PENDING, run=running)
        return Action(OK, f"#{s.number} は同じ承認の実行 {running.url} が動いている", dispatch=RUNNING, run=running,
                      next=("--wait-run", str(running.run_id), *_dl(dl)))  # fmt: skip
    if not s.pull.merged and s.pull.in_queue:
        if s.flags.mode == RECHECK and late:
            return Action(STOPPED, f"#{s.number} はマージキューにあり、期限を過ぎた", PENDING)
        return Action(OK, f"#{s.number} はマージキューにある。キューを出るまで待つ", dispatch=QUEUED, next=("--wait-queue", *_dl(dl)))
    return _send_or_stop(s, SLOT_POST if s.pull.merged else SLOT_MERGE, dl)


def _send_or_stop(s: DispatchState, slot: str, dl: Optional[str]) -> Action:
    """起動の要求を送る行に当たったとき（順 6〜8）。"""
    if s.slots.used(slot) >= s.limits.retry + 1:
        return _limit_stop(s, f"スロット {slot} の起動の回数を使い切った")
    if not s.pull.merged and _checks_passed(s, s.flags.deadline):
        return Action(STOPPED, f"#{s.number} の承認 {s.approval} の待ちの期限 {s.flags.deadline} を過ぎた", PENDING)
    if not s.pull.merged and _checks_passed(s, dl):
        return _limit_stop(s, f"通算の期限 {dl} を過ぎた")
    if s.flags.mode == RECHECK:
        return _recheck_stop(s, dl)
    cancelled = _unreplaced_cancel(s)
    if cancelled is not None and not (s.flags.mode == AFTER_CANCEL and s.flags.run_id == cancelled.run_id):
        if s.cancel is None:
            return Action(NEED_CAUSE, run=cancelled)
        if s.cancel != OPERATIONAL:
            return _cancelled_stop(s, cancelled)
    return Action(SEND, f"#{s.number} の承認 {s.approval} で workflow を起動する（スロット {slot}）", slot=slot)


def _recheck_stop(s: DispatchState, dl: Optional[str]) -> Action:
    """`--recheck` が起動の行に当たったとき。送らずに、待ちのフラグの無い `dispatch-merge` を返す。"""
    what = "同じ承認の実行が無い" if not s.runs else "同じ承認の実行は終わったがマージと後処理が済んでいない"
    flags = () if s.pull.merged else _dl(dl)
    return Action(STOPPED, f"#{s.number}: {what}。次の dispatch-merge で起動するかを決める", FAILED, next=flags)


def _unreplaced_cancel(s: DispatchState) -> Optional[RunFacts]:
    """最も新しい有効な意図の記録から起動した実行が取り消され、置き換え先（後に作られた同じ承認の実行）が無ければその実行。"""
    latest = latest_intent(s)
    run = dispatched_run(s, latest.comment_id) if latest is not None else None
    if run is None or run.conclusion != CANCELLED_CONCLUSION:
        return None
    later = [r for r in s.runs if r.run_id != run.run_id and r.created_at > run.created_at]
    return None if later else run


def _cancelled_stop(s: DispatchState, run: RunFacts) -> Action:
    who = "人が取り消した" if s.cancel == HUMAN else "取り消した主体を確かめられなかった"
    return Action(
        STOPPED,
        f"#{s.number} の実行 {run.url} は{who}。自動では起動し直さない（続けるときは --after-cancel {run.run_id}）",
        FAILED,
        dispatch=CANCELLED,
        run=run,
    )


def _replacement(s: DispatchState, run: RunFacts) -> Optional[Action]:
    """取り消された実行 `run` の置き換え先（後に作られた同じ承認の実行か、後に書かれた 4xx でない有効な意図の記録）。"""
    later = [r for r in s.runs if r.run_id != run.run_id and r.created_at > run.created_at]
    if later:
        repl = max(later, key=lambda r: (r.created_at, r.run_id))
        return Action(KEEP_RUN, run=repl) if repl.status != COMPLETED else after_run(s._replace(cancel=None), repl)
    origin = dispatch_of(run.display_title, s.number, s.approval)
    for i in s.slots.intents:
        got = s.slots.results.get(i.comment_id)
        rejected = got is not None and response_kind(got.status, got.run_id) == REJECTED_RESPONSE
        if origin is not None and i.comment_id > origin and not rejected:
            return Action(KEEP_LISTED, f"取り消された実行 {run.url} の後の起動の要求（{i.url}）を待つ")
    return None


def after_run(s: DispatchState, run: RunFacts) -> Action:
    """`--wait-run` が実行 `run` の完了を読んだ後の表（`s` は完了の後に読み直した値）。"""
    if s.pull.merged and s.done is not None:
        return _done_action(s)
    if run.conclusion == CANCELLED_CONCLUSION:
        got = _replacement(s, run)
        if got is not None:
            return got
        if s.cancel is None:
            return Action(NEED_CAUSE, run=run)
        if s.cancel != OPERATIONAL:
            return _cancelled_stop(s, run)
    if not s.pull.merged and s.stale is not None:
        return _stale_stop(s)
    if not s.pull.merged and s.pull.in_queue:
        return Action(OK, f"#{s.number} はまだマージキューにある", dispatch=QUEUED, run=run, next=("--wait-queue", *_dl(s.flags.deadline)))
    if s.pull.merged:
        return Action(STOPPED, f"#{s.number} は本番へ入ったが、戻す PR か記録が残った（{run.url}）", FAILED, run=run, next=())
    return Action(STOPPED, f"#{s.number} は実行 {run.url}（{run.conclusion}）の後も未マージ", FAILED, run=run, next=_dl(s.flags.deadline))


def after_queue(s: DispatchState) -> Action:
    """`--wait-queue` が PR がキューを出たのを読んだ後の表。"""
    if s.pull.merged:
        if s.done is not None:
            return _done_action(s)
        return Action(STOPPED, f"#{s.number} はキューでマージされた。戻す PR と記録が残っている", FAILED, next=())
    if s.stale is not None:
        return _stale_stop(s)
    return Action(STOPPED, f"#{s.number} はキューの検査で外れて未マージ", FAILED, next=_dl(s.flags.deadline))
