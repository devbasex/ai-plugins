"""`ndf run` が進める Issue を、この計画が受け持ってから（`owners`。#7877）、マシン間のロック（`lock`）を掛け、終わったら外す（#5926）。

ほかの計画が受け持つ Issue は止める。引き継いだ Issue は、手元の前の記録を使わず、管理先の実物から続きを決める。
閉じて終わった Issue は、ロックと一緒に受け持ちも消す。確かめが残る・止まった Issue の受け持ちは残す。

ロックを掛けられなければ、その Issue を止める（二重に流さない。#6015）。
運用の Issue（`operation`）は、オーガナイザーが進めるので、ロックを取らずに止める（#7174）。
マージ済みの PR の残りが確かめだけの Issue は、どのマシンの PR でも流さない（`leftover`。#6059）。ラベルや本文を書けない失敗では止めず、知らせて進める。
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Optional

from ndf.adapters import git
from ndf.adapters.github import Pull
from ndf.adapters.github_pulls import pull_url
from ndf.core import places
from ndf.domains.run import (
    branches,
    condition_route,
    criteria_marks,
    design_ahead,
    design_gate,
    design_only,
    design_outside,
    flow,
    halt,
    keeping,
    leftover,
    lock,
    operation,
    order,
    outage,
    owners,
    plan_identity,
    start_conditions,
    transfers,
)
from ndf.domains.run.outside import Failed, Outside, TrackerUnread
from ndf.domains.run.plan_identity import Plan

# 並べて進める Issue のロックの読み書きは 1 つずつ行う（同じ ref を同時に取得すると git が断る）
_TAKING = threading.Lock()
# 工程を始める前に、ロックを取れずに止まったことを示す工程の名前
STEP = "claim"
# 記録の項目の名前: 流し始めた時の本文の `## 着手の条件` の、満たされていない `human:`・`decide:` の行の文（#6544）
START_WAITS = "start_waits"
# 流している間に着手の条件が足されて止まったときの理由の頭。`ndf supervisor` はこの止まりを失敗にせず、条件が揃うのを待つ（#6617）
ADDED_WAITS = "流している間に、本文の着手の条件へ満たされていない行が足された。揃うまで待つ"


def lock_all(jobs: list[flow.Job], main: Path, outside: Outside) -> set[int]:
    """工程を始める Issue にマシン間のロックを掛け（`lock`）、進めない Issue の番号を返す（#5926）。

    ほかの計画が受け持つか、他のマシンが流している Issue は止まりにする。閉じている Issue のロックは取らず、このマシンが持っていれば外して流さない（#5994）。
    ロックを取った後にも Issue を読み直し、別のマシンが流し終えるなどして閉じていれば、ロックを外して流さない（#5979）。このマシンの PR がマージされて閉じた Issue は、残りの工程（片付け）へ進める。

    期限の切れたロックは取り直し、取り直したことを Issue の本文に書く。保存先が分からない・書けないなら、ロック無しで進めずに止まりにする（#6015）。
    保存先に接続できなければ止まりにせず、戻るまで待って始めからやり直す（#7640）。"""
    try:
        repo_git = git.Git(main)
        remote = repo_git.remote()
        me = plan_identity.current(main)
    except (git.GitError, places.PlaceError, OSError) as exc:
        for job in jobs:
            _stop_unlocked(job, f"ロックの保存先か計画の識別値が分からないので進めない: {exc}")
        return {job.number for job in jobs}
    return {job.number for job in jobs if not _claim_connected(job, repo_git, remote, me, outside)}


class _Cut(Exception):
    """ロックを取る途中で、管理先に接続できなかった。"""


class _Unsure(Exception):
    """進めてよいかを確かめられない。文は止まりの理由（#8046）。"""


def _claim_connected(job: flow.Job, repo_git: git.Git, remote: str, me: Plan, outside: Outside) -> bool:
    """`_claim_issue` を行う。管理先に接続できなければ、戻るまで待って Issue の状態から読み直す（#7640）。待つ間に止める求めがあれば偽。"""
    while True:
        try:
            return _claim_issue(job, repo_git, remote, me, outside)
        except _Unsure as exc:
            _stop_unlocked(job, str(exc))
            return False
        except _Cut as cut:
            job.say(f"{outage.lost_text(outage.TRACKER)}: {cut}")
        with outage.noted(job.folder, job.number, outage.TRACKER):
            try:
                outage.wait_connected(
                    lambda: outage.is_connected(outage.TRACKER, job.main), lambda seconds: keeping.rest_or_halt(job, seconds)
                )
            except halt.Halted:
                flow.halt_unstarted(job, STEP)
                return False


def _raise_if_cut(exc: Exception) -> None:
    if outage.lost_place(exc) is not None:
        raise _Cut(str(exc)) from exc


def _sure(failure: str, call: Callable[[], Any]) -> Any:
    """管理先の操作 1 件の結果。失敗したら推測で進めず、`failure` を理由に止める（`_Unsure`。接続できなければ `_Cut`）。"""
    try:
        return call()
    except Exception as exc:
        _raise_if_cut(exc)
        raise _Unsure(f"{failure}ので進めない: {exc}") from exc


def _claim_issue(job: flow.Job, repo_git: git.Git, remote: str, me: Plan, outside: Outside) -> bool:
    """Issue 1 件を受け持ってロックを掛け、工程へ進めるかを返す。"""
    if _issue_closed(job, outside) and not own_pull_merged(job, outside):
        _hold_own_lock(job, repo_git, remote, me)
        return _skip_closed(job, outside)
    if call_or_say(job, "運用の Issue かを読めないので、そのまま流す", lambda: outside.is_operation(job.number)):
        _stop_unlocked(job, operation.reason_not_run())
        return False
    if (given := transfers.given_reason(job.folder, job.number)) is not None:  # 受け取った計画が止まっても、渡した側は引き継がない（#7903）
        _stop_unlocked(job, given)
        return False
    try:
        with _TAKING:
            claimed = owners.claim_issue(repo_git, remote, job.number, me)
            got = (
                lock.take_lock(repo_git, remote, job.number, me.machine, mark=lock.Mark(plan=me.id))
                if claimed.mine
                else lock.Got(None, holder=claimed.running)
            )
    except (lock.LockError, git.GitError) as exc:
        _raise_if_cut(exc)
        _stop_unlocked(job, f"ロックを掛けられないので進めない: {exc}")
        return False
    if got.lock is None:
        _stop_unlocked(job, _held_reason(claimed, got.holder), taken_over=True)
        return False
    job.held = lock.Held(repo_git, remote, got.lock, job.name)
    if _issue_closed(job, outside):
        if not own_pull_merged(job, outside):
            return _skip_closed(job, outside)
    elif not _begin_open(job, claimed, me, outside):
        return False
    _note_taken(job, claimed, got.took_over or claimed.took_lock, me, outside)
    return True


def _begin_open(job: flow.Job, claimed: owners.Claim, me: Plan, outside: Outside) -> bool:
    """ロックを取った、開いている Issue を流してよいかを確かめ、流すならラベルと担当者を付ける。流さなければ偽。"""
    if claimed.took_over is not None and "status" in job.data:
        renew_record(job)  # 前に流した続きは古い。マージ済みの PR・承認・作業ブランチから続ける
    if not (_is_admitted(job, outside) and _work_left(job, outside)):
        return False
    call_or_say(job, "ラベルを付けられない", lambda: outside.mark_running(job.number, me.machine, True))
    if note := call_or_say(job, "担当者を確かめられないが、そのまま流す", lambda: outside.take_charge(job.number)):
        job.say(note)
    return True


def _held_reason(claimed: owners.Claim, holder: Optional[lock.Lock]) -> str:
    """ほかの計画が受け持っているか、流しているので進めない理由。"""
    if claimed.holder is not None:
        return claimed.holder.text
    return f"他のマシン {holder.machine} が流している（ロックの期限 {holder.expires}）" if holder else "他のマシンが流している"


def _note_taken(job: flow.Job, claimed: owners.Claim, old: Optional[lock.Lock], me: Plan, outside: Outside) -> None:
    """期限の切れたロック `old` を取り直したか、受け持ちを引き継いだことを、記録と Issue の本文に残す。どちらでもなければ何もしない。"""
    if old is not None:
        job.data = {**job.data, "took_over": {"machine": old.machine, "at": old.at, "expires": old.expires}}
        job.say(f"期限の切れた {old.machine} のロックを取り直した")
        text = lock.took_over_text(old, me.machine)
    elif claimed.took_over is not None:
        job.say(f"{claimed.took_over.machine} の計画から引き継いだ")
        text = owners.taken_text(claimed.took_over, me)
    else:
        return
    call_or_say(job, "取り直したことを本文に書けない", lambda: outside.append_to_issue(job.number, text))


def _is_admitted(job: flow.Job, outside: Outside) -> bool:
    """題と本文を、AI を呼ぶ前に流してよいか。承認の無い内容があるか、管理先を読めなければ、止まりを記録に残して偽（`issue_gate`。#7595）。"""
    try:
        outside.confirm_issue(job.number)
    except flow.Edited:
        # 流れの始めの工程が、差分を理由に持って実装の工程へ戻る。本文の書き換えの検証（`redo_if_edited`）で、差分の無い理由に替えない
        job.data = {**job.data, leftover.AUTHORED: None}
    except Exception as exc:  # noqa: BLE001 外部コマンド: 管理先と AI のどの失敗でも、止まるのはこの Issue だけにする
        _raise_if_cut(exc)
        flow.stop_unstarted(job, STEP, exc)
        return False
    return True


def _work_left(job: flow.Job, outside: Outside) -> bool:
    """マージ済みの PR を読み、この Issue にまだ流す作業があるかを返す。残りが確かめだけなら、ロックを外して流さずに終える（#6059）。

    PR を出した後の続きは、自分の PR なので読まない（設計だけを作る回は読む）。残りを作る続きなら、PR と残りを記録の `before` に残して AI へ渡す。
    残りが無ければ、マージの後に落ちて開いたままの Issue なので、実装せずに閉じる（`_close_merged`。#8046）。
    PR を読めなければ、同じ内容の PR を出さないように止まりにする。"""
    if "pr" in job.data and not design_ahead.is_drawing(job.data):
        return True
    try:
        pull = branches.merged_pull(outside, job.main, job.number)
        left = None if pull is None else _merged_left(job, outside, pull)
        waits = left is not None and _awaits_answer(job, outside, left)
    except Exception as exc:  # noqa: BLE001 外部コマンド: GitHub のどの失敗でも、止まるのはこの Issue だけにする
        _raise_if_cut(exc)
        _stop_unlocked(job, f"マージ済みの PR を確かめられないので進めない: {exc}")
        return False
    if left is None:
        return pull is None or not _close_merged(job, outside, pull)
    if waits:
        _release_lock(job, outside, marked="status" in job.data)
        flow.skip_verifying(job, left)
        return False
    job.data = {**job.data, "before": left}
    return True


def _close_merged(job: flow.Job, outside: Outside, pull: Pull) -> bool:
    """残りの無いマージ済みの PR `pull` の後に開き直されていない Issue を、ロックを外して閉じるか（#8046）。
    設計の PR なら実装が残るので閉じない。開き直されたかを読めないか、閉じられなければ、実装せずに止まる（`_Unsure`）。"""
    if "pr" in job.data or _sure("マージ済みの PR が設計かを確かめられない", lambda: design_outside.is_design(job, pull, [])):
        return False
    if _sure("マージの後に Issue が開き直されたかを読めない", lambda: outside.reopened_since(job.number, pull.closed_at)):
        return False
    note = f"{pull_url(outside.repo, pull.number)} がマージ済みで残りが無いので、ndf run が実装せずに閉じた。"
    _sure("マージ済みで残りの無い Issue を閉じられない", lambda: outside.close_issue(job.number, note))
    _release_lock(job, outside, ended=True)
    flow.skip_closed(job, f"PR #{pull.number} がマージ済みで残りが無いので、実装せずに Issue を閉じた")
    return True


def _merged_left(job: flow.Job, outside: Outside, pull: Pull) -> Optional[dict[str, Any]]:
    """マージ済みの PR `pull` の番号と残り。残りの一覧が無いか、この回が自分の PR を持てば None。
    設計だけを作る回の途中で、その設計が外でマージされていれば、記録を始めからに戻す（`design_outside`。#7871）。"""
    found = leftover.read_note(pull.body)
    if found is not None:
        # 設計の PR の本文に残った置き換え記号は、PR の URL で埋めて読む（#7400）
        found["unmet"] = start_conditions.with_design_pr(found["unmet"], pull_url(outside.repo, pull.number))
    if design_outside.clear_if_merged(job, pull, [] if found is None else found["unmet"]):
        renew_record(job)
    if "pr" in job.data or found is None:
        return None
    return {**found, "pr": pull.number}


def _awaits_answer(job: flow.Job, outside: Outside, left: Mapping[str, Any]) -> bool:
    """残り `left` のある Issue を流さずに、確かめか回答を待つか。本文の `## 着手の条件` が揃った後なら、残りの確かめを行うので流す（#6154）。
    「変更要求」に沿って直した設計がマージ済みなら、その承認の回答があるまで流さない（`criteria_marks.redesigned_row`。#7639）。"""
    body = outside.issue(job.number)["body"]
    redesigned = criteria_marks.redesigned_row(body, left["unmet"])
    if redesigned is None:
        return _checks_only(left, body) and not outside.start_settled(job.number)
    # 直した設計の承認の行がまだ本文に無い。足して回答を待ち、同じ設計をもう一度直さない（#7639）
    outside.wait_on(job.number, [redesigned, *(c["text"] for c in start_conditions.read_conditions(body) if not c["checked"])])
    return True


def reopen_finished(job: flow.Job, outside: Outside) -> None:
    """このマシンの記録で終わったのに開いている Issue は、記録を始めからに戻して新しい実行にする（#6099）。

    `partial` の Issue は、流し直せるとき（`leftover.waits`）だけ戻す（#6059）。"""
    if job.data.get("status") != flow.DONE:
        return
    failure = "Issue を読めないので、終わったままにする"
    if call_or_say(job, failure, lambda: not outside.issue_closed(job.number) and not _still_waits(job, outside)):
        flow.reset_record(job)


def renew_record(job: flow.Job) -> None:
    """止まった Issue の記録を始めからに戻して残す。"""
    for _ in range(2):  # 落ちたままの前の回があれば、1 回目の保存はその回を前の記録で終えるだけなので、もう一度戻す
        flow.reset_record(job)
        flow.keep(job)
        if "step" not in job.data:
            break


def redo_if_edited(job: flow.Job, outside: Outside) -> None:
    """止まった Issue の本文の人が書いた所が、前の実装の工程で読んだ時から変わっていれば、実装の工程へ戻す（#6252）。

    `ndf supervisor` と `ndf run` が足す章では戻さない（`leftover.authored_hash`）。本文かモードの定義を読めなければ、知らせて続きから進める。
    マージの承認が済んだ Issue は戻さない。実装をやり直すと、承認した中身を書き換えるため（#6350）。やり直すなら人が `--reject` で求める。
    承認かマージを待つ間に PR がマージされた Issue も戻さない（#7180）。"""
    read = job.data.get(leftover.AUTHORED)
    if read is None:
        return
    failure = "本文の書き換えを確かめられないので、続きから進める"
    changed = lambda: flow.build_step(job) is not None and leftover.authored_hash(outside.issue(job.number)["body"]) != read  # noqa: E731
    if not call_or_say(job, failure, changed, otherwise=False):
        return
    if flow.approved(job.data):
        job.say("承認の後に Issue の本文が人の手で書き換えられたが、承認した中身を書き換えないよう、実装からやり直さずに続きから進める")
        return
    if job.data["status"] == flow.WAITING and own_pull_merged(job, outside):
        job.say("Issue の本文が人の手で書き換えられたが、待つ間に PR がマージされたので、実装からやり直さずに続きから進める")
        return
    flow.redo_build(job, "前の実装の工程の後に、Issue の本文が人の手で書き換えられた。今の本文の前提に合わせる")


def note_waits(job: flow.Job, outside: Outside) -> None:
    """流し始めた時の本文の `## 着手の条件` の、満たされていない `human:`・`decide:`・`check:` の行を記録に残す（`START_WAITS`。#6544）。
    もう残していれば変えない（実行が自分で書いた行と、流す前からあった行を、後から足された行と取り違えない）。
    本文を読めなければ知らせて残さない。残さない実行は、PR とマージの前に足された条件を確かめない。"""
    if START_WAITS in job.data:
        return
    body = call_or_say(
        job, "本文の着手の条件を読めないので、流している間に足された条件を確かめない", lambda: outside.issue(job.number)["body"]
    )
    if body is not None:
        job.save(**{START_WAITS: _open_waits(body)})


def recheck_body(job: flow.Job, outside: Outside) -> Optional[str]:
    """PR を出す直前とマージの直前に Issue の本文を読み直す（#6544）。

    流し始めた後に `## 着手の条件` へ満たされていない `human:`・`decide:`・`check:` の行が足されていれば、進まずに条件待ちで止まる
    （理由の頭が `ADDED_WAITS` の `Failed`。`ndf supervisor` は止まりにせず条件待ちにする。#6617）。
    人が書いた所（`leftover.authored_hash`）が実装の工程で読んだ時から変わっていれば、実装の工程へ戻す（`flow.Edited`）。
    ただし承認の済んだ実行は戻さず、書き換えを知らせて進む（#6350）。本文を読めなければ、知らせて今までどおり進む。
    読み直した本文を返す（読めなければ None）。
    先に、ほかの人の書き換えを確かめる。承認の無い内容があるか、管理先を読めなければ、知らせて進まずに止まる（`issue_gate`。#7595）。
    取り入れたか承認した頼みを、まだ実装の工程へ渡していなければ、承認の済んだ実行でも戻す（#7681）。"""
    outside.confirm_issue(job.number)
    unsettled = (TrackerUnread, halt.Halted)  # 待っても読めないか、待つ間に止める求めがあれば、読まないまま進まない（#7855）
    body = call_or_say(
        job, "Issue の本文を読み直せないので、今までどおり進む", lambda: outside.issue(job.number)["body"], through=unsettled
    )
    if body is None:
        return None
    before = job.data.get(START_WAITS)
    added = [] if before is None else [t for t in _open_waits(body) if t not in before]
    if added:
        reason = f"{ADDED_WAITS}: {' / '.join(added)}"
        condition_route.keep_route(job, reason, added, body)
        raise Failed(reason)
    read = job.data.get(leftover.AUTHORED)
    if read is None or leftover.authored_hash(body) == read:
        return body
    if flow.approved(job.data):
        job.say("承認の後に Issue の本文が人の手で書き換えられたが、承認した中身を書き換えないよう、実装からやり直さずに進む")
        return body
    raise flow.Edited("実装の工程の後に、Issue の本文が人の手で書き換えられた。今の本文の前提に合わせる")


def hold_for_design(job: flow.Job, body: Optional[str]) -> None:
    """マージ済みの PR の続き（記録の `before`）は、その残りか受け入れ条件に決まっていない設計の承認があれば、マージに進まず止まる（#6551）。
    設計の承認を待つ Issue は計画が流さないが、ラベルを手で外した・計画の外で流したときも、承認の前に作りを入れないためである。
    「変更要求」の回答で設計を直す PR は、承認の前にマージして、直した設計の承認を問うので止めない（#7192）。
    本文 `body` を読めなければ（None）止めない（`recheck_body` と同じく今までどおり進む）。
    止まりの理由には、待っている設計の PR と、承認を書く行の形を出す（#6554）。"""
    before = job.data.get("before")
    if body is None or before is None or criteria_marks.redesign_of(body) is not None:
        return
    if not leftover.design_waits(before["unmet"], body):
        return
    found = criteria_marks.waiting_design(body, before["unmet"])
    pr = found or "<設計の PR の URL>"
    known = f"待っている設計の PR: {pr}" if found else "待っている設計の PR を本文と残りから読めない"
    reason = (
        f"設計の承認がまだ決まっていないので、マージに進まない（{known}）。承認したら、Issue の本文の "
        f"`{start_conditions.HEADING}` に `- [x] {design_gate.condition(pr)}` の行を書けば、続きから流す"
    )
    condition_route.keep_route(job, reason, [design_gate.condition(pr)], body)
    raise Failed(reason)


def waits_added(reason: Optional[str]) -> bool:
    """止まりの理由 `reason` が、流している間に着手の条件が足されたことか（#6617）。"""
    return reason is not None and reason.startswith(ADDED_WAITS)


def _open_waits(body: str) -> list[str]:
    """本文の `## 着手の条件` の、満たされていない `human:`・`decide:`・`check:` の行の文。"""
    kinds = (start_conditions.HUMAN, start_conditions.DECIDE, start_conditions.CHECK)
    return start_conditions.unchecked_texts(body, kinds)


def _checks_only(left: Mapping[str, Any], body: str) -> bool:
    """残り `left` のある Issue を流さずに確かめを待つか。設計の承認が済んで実装の残らない Issue も、設計を作り直さないよう流さない（#7400）。"""
    return leftover.waits(left, body) or design_only.is_settled(body)


def _still_waits(job: flow.Job, outside: Outside) -> bool:
    """このマシンの記録の残りが確かめだけか。残りが無ければ偽。"""
    return (
        bool(job.data.get("unmet")) and _checks_only(job.data, outside.issue(job.number)["body"]) and not outside.start_settled(job.number)
    )


def _stop_unlocked(job: flow.Job, reason: str, taken_over: bool = False) -> None:
    """ロックを取れなかった Issue を止まりにする。初めて流す Issue は記録にも残す（`ndf supervisor` が理由を読む）。
    続きの Issue の記録は、止まった工程と承認待ちを失わないように変えない。

    ただし別のマシンがロックを持つ（`taken_over`）承認待ちの記録は、止まりと理由にして残す。先頭はそのマシンが進めるので、
    このマシンの古い先頭の承認の質問を出し続けると、承認しても戻ってくるうえ本物の質問と並ぶため（#6396）。
    止まった工程は変えないので、ロックが外れて続きを流せば、承認の工程が今の先頭で材料を作り直して聞き直す。"""
    first = "status" not in job.data
    stale = taken_over and job.data.get("status") == flow.WAITING
    job.data = {**job.data, "status": flow.STOPPED, "reason": reason, "step": job.data.get("step") or STEP}
    if first or stale:
        flow.keep(job)
    job.say(f"止まった: {reason}")


def _issue_closed(job: flow.Job, outside: Outside) -> bool:
    """Issue が閉じているか。読めなければ、開いているとみなさずに止まる（`_Unsure`。#8046）。"""
    return bool(_sure("Issue の状態を読めない", lambda: outside.issue_closed(job.number)))


def _hold_own_lock(job: flow.Job, repo_git: git.Git, remote: str, me: Plan) -> None:
    """この計画が前の回に掛けたままのロックがあれば、外せるように `job.held` へ置く。"""
    try:
        with _TAKING:
            found = lock.read_locks(repo_git, remote).get(job.number)
    except (lock.LockError, git.GitError) as exc:
        job.say(f"掛けたままのロックを確かめられない（期限で外れる）: {exc}")
        return
    if found is not None and found.held_by(me.machine, me.id):
        job.held = lock.Held(repo_git, remote, found, job.name)


def _skip_closed(job: flow.Job, outside: Outside) -> bool:
    """閉じた Issue のロックを外し、流さずに終える。工程へ進めないので偽を返す。"""
    _release_lock(job, outside, marked="status" in job.data, ended=True)  # 初めて流す Issue には、まだラベルを付けていない
    flow.skip_closed(job)
    return False


def let_go(job: flow.Job, main: Path, outside: Outside) -> None:
    """この計画が掛けたままのロックを外し、受け持ちを終える（閉じて、流さずに終える Issue。#6393）。保存先が分からなければ知らせて進める（期限で外れる）。"""
    try:
        repo_git = git.Git(main)
        remote = repo_git.remote()
        me = plan_identity.current(main)
    except (git.GitError, places.PlaceError, OSError) as exc:
        job.say(f"ロックを外せない（期限で外れる）: {exc}")
        return
    _hold_own_lock(job, repo_git, remote, me)
    _release_lock(job, outside, ended=True)


def refuse_given(job: flow.Job, outside: Outside) -> bool:
    """別のセッションへ渡した Issue（`transfers`。#7593）なら、取ったロックとラベルを外して流さないか。ロックを取った後に呼ぶ
    （取る前にも見るが、その直後に渡されることがある）。受け持ちは、受け取った計画が書き換えるまで残す。"""
    reason = transfers.given_reason(job.folder, job.number)
    if reason is None:
        return False
    _release_lock(job, outside)
    _stop_unlocked(job, reason)
    return True


def unlock_finished(jobs: list[flow.Job], outside: Outside) -> None:
    """終わった（done・partial）Issue のロックを外す。止まった Issue は掛けたままにし（同じマシンで続ける）、
    マージの順番の押さえだけを消す（ほかのマシンを待たせない。#6083）。残りの受け入れ条件が無ければ、Issue は閉じたので受け持ちも終える。"""
    for job in jobs:
        if job.data.get("status") == flow.DONE:
            _release_lock(job, outside, ended=not job.data.get("unmet"))
        else:
            order.share_turn(job, None)


def _release_lock(job: flow.Job, outside: Outside, marked: bool = True, ended: bool = False) -> None:
    """掛けているロックを外す。`marked` なら補助のラベルも外す。`ended` なら、この計画の受け持ちも一緒に消す
    （消せなければ、計画の周が閉じた Issue の分を消す）。"""
    held = job.held
    if held is None:
        return
    try:
        (owners.release if ended else lock.unlock)(held.g, held.remote, held.lock)
    except (git.GitError, lock.LockError) as exc:
        job.say(f"ロックを外せない（期限で外れる）: {exc}")
    job.held = None
    if marked and not held.unmarked:
        call_or_say(job, "ラベルを外せない", lambda: outside.mark_running(job.number, held.lock.machine, False))


def own_pull_merged(job: flow.Job, outside: Outside) -> bool:
    """このマシンの記録の PR がマージされているか。読めなければ偽（閉じた Issue は流さない）。"""
    pr = job.data.get("pr")
    return bool(pr) and call_or_say(job, f"PR #{pr} の状態を読めない", lambda: outside.pull_merged(pr), otherwise=False)


def call_or_say(
    job: flow.Job, failure: str, call: Callable[[], Any], otherwise: Any = None, through: tuple[type[Exception], ...] = ()
) -> Any:
    """GitHub の操作 1 件の結果。失敗したら Issue の作業を止めず、`failure` と理由を知らせて `otherwise` を返す。`through` の失敗だけは上げる。"""
    try:
        return call()
    except through:
        raise
    except Exception as exc:  # noqa: BLE001 外部コマンド: GitHub のどの失敗でも、Issue の作業は止めずに知らせる
        job.say(f"{failure}: {exc}")
        return otherwise
