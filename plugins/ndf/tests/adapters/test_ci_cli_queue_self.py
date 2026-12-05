"""NDF だけで照らす経路（`ci_queue.merge_self`）: 検査の構成が欠けた merge queue で、入れる前に先行 PR を確かめて待ち、入れた後も承認を読み直す（#5099）。

通常の `ndf ci merge` はまだこの経路に入らない（経路の選択は後の単位が有効にする）ので、`merge_self` を直接呼ぶ。偽の GitHub と
偽の時計だけを使い、実際には待たない。
"""

from __future__ import annotations

import copy
from typing import Any, Optional

import pytest

from ndf import ci_plan, ci_queue
from ndf.adapters import github_merge
from ndf.adapters.github import GitHubError, MergeOutcome
from ndf.adapters.github_merge import MergeExpect
from ndf.contracts import result
from ndf.core import merge_approval, merge_method, production_merge, release_config
from ndf.domains.release import route_decide

import merge_hub

from .test_ci_cli_target import QUEUE_RULES, _bind_entry, _bound, _bound_hub, _marks, _merge_cmd, _section, _template, trail_publisher
from .test_ci_cli_target import _run as _run_cli

CONFIG = production_merge.PROJECT_FILE
OTHER_PR = 8


def _waiting(
    hub: merge_hub.MergeHub, bound: list[str], budget: float = 60.0, argv: tuple[str, ...] = ("merge", "--pr", "7")
) -> ci_queue.Waiting:
    """`ci_plan.queue_merge` が組むのと同じ待ちの値を、NDF だけで照らす経路で組む。"""
    pull = hub.pulls_of[7]
    now = merge_approval.BoundNow(int(bound[3]), int(bound[5]), pull.head_sha, pull.base_ref, "c1", route_decide.Merger.NDF_CI_MERGE.value)

    def send(before: Any) -> MergeOutcome:
        expect = MergeExpect(pull, pull.base_ref, pull.head_sha, CONFIG, "c1", lambda *_read: None, True, before, queue_only=True)
        return hub.merge(7, expect_head=pull.head_sha, method="merge", expect=expect)

    def finish(outcome: MergeOutcome) -> dict:
        return result.stopped(ci_queue.TOOL, "refused", outcome.detail)

    return ci_queue.Waiting(
        hub, pull, now, hub.viewer(), budget, send, finish, [ci_queue.TOOL, *argv], route=merge_method.SELF, expire=ci_plan.expire_entry
    )


def _run(hub: merge_hub.MergeHub, w: ci_queue.Waiting) -> dict:
    found = ci_queue.merge_self(w, release_config.read_pair_of(hub, w.pull))
    found["kind"] = found["cause"]["kind"] if found["status"] == "stopped" else found["status"]
    return found


def _setup(monkeypatch: pytest.MonkeyPatch, **hub_args: object) -> tuple[merge_hub.MergeHub, list[str], dict]:
    section = _section()
    hub = _bound_hub(monkeypatch, section, on_sleep=None, **hub_args)
    return hub, _bound(hub, section), section


def _blocks(hub: merge_hub.MergeHub, number: int = OTHER_PR, paths: Optional[list[str]] = None) -> None:
    """先行 PR `number` を、キューの先頭に置き、`paths`（既定はマージ先の設定）を変える PR にする。"""
    hub.ahead.append((number, "b" * 40))
    hub.changes[number] = paths if paths is not None else [CONFIG]


def _rules_without(change: Any) -> list[dict]:
    rules = copy.deepcopy(QUEUE_RULES)
    change(rules)
    return rules


# 構成の 3 つの条件を 1 つずつ欠いた規則と、すべて欠いた規則
MISSING = [
    ("grouping", lambda r: r[0]["parameters"].update(grouping_strategy="HEADGREEN")),
    ("check", lambda r: r[1]["parameters"].update(required_status_checks=[])),
    ("pinned", lambda r: r.pop(2)),
    ("all", lambda r: r.clear()),
]


@pytest.mark.parametrize(("name", "change"), MISSING, ids=[m[0] for m in MISSING])
def test_5099_a_missing_condition_enqueues_on_the_self_route(monkeypatch, name, change) -> None:
    """3 つの条件を 1 つずつ欠いた場合と、すべて欠いた場合に、キューへ追加の要求を送ってマージされ、`outputs.queue_check` が `self` になる。"""
    hub, bound, _ = _setup(monkeypatch)
    hub.rules_of = {"main": _rules_without(change)}
    assert merge_method.queue_checkable(hub.rules_of["main"], 15368, _template())  # 照らせない構成の場面だけを試す
    hub.on_sleep = lambda h: h.land_queue(7) if h.pulls_of[7].queued else None
    found = _run(hub, _waiting(hub, bound))
    assert found["status"] == "ok" and found["outputs"]["queue_check"] == "self"
    assert hub.enqueued == [7] and hub.merged == [7]


def test_5099_the_enqueue_record_names_the_kind_the_route_and_the_method(monkeypatch) -> None:
    """追加の記録は、種類（初回）・経路（`self`）・投入時のキューの方式を、追加の要求の前に書く。結び付けも 1 件書く。"""
    hub, bound, _ = _setup(monkeypatch)
    # merge queue の規則を残し、検査の条件だけを欠かせる。方式は SQUASH にして、記録に実際の方式が入ることを確かめる
    hub.rules_of = {
        "main": _rules_without(
            lambda r: (r[1]["parameters"].update(required_status_checks=[]), r[0]["parameters"].update(merge_method="SQUASH"))
        )
    }
    hub.on_sleep = lambda h: h.land_queue(7) if h.pulls_of[7].queued else None
    assert _run(hub, _waiting(hub, bound))["kind"] == "ok"
    (record,) = _marks(hub, merge_approval.ENQUEUE_MARK)
    assert "種類: first" in record and "経路: self" in record and "マージの方式: squash" in record
    assert len(_marks(hub, merge_approval.ENTRY_MARK)) == 1


def test_5099_an_earlier_entry_that_changes_the_config_keeps_the_pull_out_until_it_leaves(monkeypatch) -> None:
    """前に並ぶ項目が設定を変えるあいだは、追加の記録も追加の要求も送らず待ち、いなくなってから入れる。"""
    hub, bound, _ = _setup(monkeypatch)
    _blocks(hub)
    sleeps: list[float] = []
    enqueued_while_blocked: list[bool] = []

    def on_sleep(h: merge_hub.MergeHub) -> None:
        sleeps.append(h.now)
        if len(sleeps) == 2:
            h.ahead.clear()
        if h.pulls_of[7].queued:
            h.land_queue(7)

    def before_post(h: merge_hub.MergeHub, body: str) -> None:
        if merge_approval.ENQUEUE_MARK in body:
            enqueued_while_blocked.append(bool(h.ahead))

    hub.on_sleep, hub.before_post = on_sleep, before_post
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "ok" and found["outputs"]["queue_check"] == "self"
    assert len(sleeps) >= 2 and enqueued_while_blocked == [False] and hub.enqueued == [7]


def test_5099_an_earlier_entry_that_leaves_the_config_alone_does_not_make_it_wait(monkeypatch) -> None:
    hub, bound, _ = _setup(monkeypatch)
    _blocks(hub, paths=["README.md"])
    start = hub.now
    slept_before_enqueue: list[bool] = []
    hub.before_post = lambda h, body: slept_before_enqueue.append(h.now != start) if merge_approval.ENQUEUE_MARK in body else None
    hub.on_sleep = lambda h: h.land_queue(7) if h.pulls_of[7].queued else None
    assert _run(hub, _waiting(hub, bound))["kind"] == "ok"
    assert slept_before_enqueue == [False] and hub.enqueued == [7] and "pull_files" in hub.calls


def test_5099_the_earlier_entry_that_was_found_is_read_first_and_stops_the_reading(monkeypatch) -> None:
    """前の周期で待つ原因になった PR を先頭に読み、1 件見つかれば残りの PR の変更ファイルを読まない。"""
    hub, bound, _ = _setup(monkeypatch)
    hub.ahead = [(9, "c" * 40), (OTHER_PR, "b" * 40)]
    hub.changes = {9: ["README.md"], OTHER_PR: [CONFIG]}
    w = _waiting(hub, bound)
    first = ci_queue.earlier_entries(w, None, OTHER_PR)
    assert first.blocking == (OTHER_PR,) and not first.incomplete
    read = [c for c in hub.calls if c == "pull_files"]
    assert len(read) == 3  # 1 件分（読む前の本体・一覧・読み終わりの本体）だけ。先頭の 9 番は読んでいない


def test_5099_a_queue_that_cannot_be_read_to_the_end_is_treated_as_changing_the_config(monkeypatch) -> None:
    """変更ファイルの一覧を読み切れない先行 PR は、設定を変えうるものとして待つ。待ち切れなければ `ci_pending`。"""
    hub, bound, _ = _setup(monkeypatch)
    hub.ahead = [(OTHER_PR, "b" * 40)]  # `changes` が無い PR は本体を読めず、不完全になる
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "ci_pending" and hub.enqueued == [] and f"#{OTHER_PR}" in found["cause"]["detail"]


@pytest.mark.parametrize("which", ["queue_read_fails", "files_read_fails"])
def test_5099_a_failed_read_before_enqueueing_is_transient_and_enqueues_nothing(monkeypatch, which) -> None:
    hub, bound, _ = _setup(monkeypatch)
    _blocks(hub, paths=["README.md"])
    setattr(hub, which, True)
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "transient" and hub.enqueued == [] and not _marks(hub, merge_approval.ENQUEUE_MARK)


def test_5099_using_up_the_budget_returns_ci_pending_with_the_same_command_and_no_enqueue_record(monkeypatch) -> None:
    """待ち切れなければ `ci_pending`。一度も入れていないので、再投入の指定なしの同じ `ndf ci merge` を `next` に返し、記録も書かない。"""
    hub, bound, _ = _setup(monkeypatch)
    _blocks(hub)
    found = _run(hub, _waiting(hub, bound, argv=("merge", "--pr", "7", "--requeue")))
    assert found["kind"] == "ci_pending" and f"#{OTHER_PR}" in found["cause"]["detail"]
    assert found["next"]["argv"][:3] == ["ndf", "ci", "merge"] and "--requeue" not in found["next"]["argv"]
    assert hub.enqueued == [] and not _marks(hub, merge_approval.ENQUEUE_MARK)
    assert found["outputs"]["queue_check"] == "self"


def test_5099_the_command_returned_after_ci_pending_enqueues_once_the_earlier_entry_is_gone(monkeypatch) -> None:
    """`ci_pending` が返した同じコマンドを、先行 PR がいなくなってから打ち直すと、利用者の回答のほかの操作なしに入れて出せる。初回の追加として数える。"""
    hub, bound, _ = _setup(monkeypatch)
    _blocks(hub)
    assert _run(hub, _waiting(hub, bound))["kind"] == "ci_pending"
    hub.ahead.clear()
    hub.on_sleep = lambda h: h.land_queue(7) if h.pulls_of[7].queued else None
    assert _run(hub, _waiting(hub, bound))["kind"] == "ok"
    (record,) = _marks(hub, merge_approval.ENQUEUE_MARK)
    assert hub.enqueued == [7] and hub.merged == [7] and "種類: first" in record


def test_5099_the_wait_is_not_longer_than_the_budget_in_total(monkeypatch) -> None:
    hub, bound, _ = _setup(monkeypatch)
    _blocks(hub)
    start = hub.now
    assert _run(hub, _waiting(hub, bound, budget=60.0))["kind"] == "ci_pending"
    assert hub.now - start <= 60.0


def test_5099_a_config_change_while_waiting_is_approval_stale_without_enqueueing(monkeypatch) -> None:
    hub, bound, section = _setup(monkeypatch)
    _blocks(hub)
    hub.on_sleep = lambda h: h.files.update({"main": (merge_hub.project_text(section), "c2")})
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "approval_stale" and hub.enqueued == [] and hub.merged == []


def test_5099_a_rejection_while_waiting_is_approval_stale_without_enqueueing(monkeypatch) -> None:
    hub, bound, section = _setup(monkeypatch)
    _blocks(hub)
    rejected: list[object] = []
    hub.on_sleep = lambda h: rejected or rejected.append(_bound(h, section, "rejected", reask=True))
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "approval_stale" and hub.enqueued == [] and hub.merged == []


def test_5099_a_config_change_after_enqueueing_dequeues_and_is_approval_stale(monkeypatch) -> None:
    hub, bound, section = _setup(monkeypatch)
    hub.on_sleep = lambda h: h.files.update({"main": (merge_hub.project_text(section), "c2")})
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "approval_stale" and found["outputs"]["dequeue"] == "removed"
    assert found["outputs"]["queue_check"] == "self" and hub.merged == [] and not hub.pulls_of[7].queued


def test_5099_a_rejection_while_queued_is_read_again_and_is_approval_stale(monkeypatch) -> None:
    """キューに入った後の承認の読み直し: 却下された承認は、キューがマージする前に PR を外して `approval_stale` で止める。"""
    hub, bound, section = _setup(monkeypatch)
    rejected: list[bool] = []

    def reject(h: merge_hub.MergeHub) -> None:
        if not rejected:
            rejected.append(True)
            _reject_without_dequeue(h, section)  # 却下の `answer` は PR を外せず、項目が残る（読み直しだけが気づく）

    hub.on_sleep = reject
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "approval_stale" and hub.merged == [] and not hub.pulls_of[7].queued
    assert found["outputs"]["dequeue"] == "removed"


def _reject_without_dequeue(hub: merge_hub.MergeHub, section: dict) -> None:
    from ndf.domains.release import trail

    hub.dequeue_fails = True
    with pytest.raises(trail.CopyFailed):
        _bound(hub, section, "rejected", reask=True)
    hub.dequeue_fails = False


def test_5099_an_approval_that_cannot_be_read_while_queued_dequeues_at_the_deadline(monkeypatch) -> None:
    """承認のコメントを読めない間は待ちを続け、期限までに読めなければ、自分の項目を外して `transient` で止まる。"""
    hub, bound, _ = _setup(monkeypatch)
    w = _waiting(hub, bound)
    reading: list[bool] = []

    def failing(number: int) -> Any:
        if reading:
            raise GitHubError("コメントを読めない（偽の失敗）")
        return list(hub.comments_of.get(number, []))

    monkeypatch.setattr(hub, "comments", failing)
    hub.on_sleep = lambda h: reading.append(True)
    found = _run(hub, w)
    assert found["kind"] == "transient" and found["outputs"]["dequeue"] == "removed" and hub.merged == []


def test_5099_a_binding_that_cannot_be_written_takes_the_entry_out(monkeypatch) -> None:
    """結び付けを書けなければ、承認に結び付かない項目をキューに残さず、外して `transient` で止まる。"""
    hub, bound, _ = _setup(monkeypatch)
    hub.failing_posts = (merge_approval.ENTRY_MARK,)
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "transient" and hub.dequeued == [7] and not hub.pulls_of[7].queued and hub.merged == []


def test_5099_the_requeue_limit_does_not_count_after_earlier_entry_records(monkeypatch) -> None:
    """自己外しの後の入れ直し（`after-earlier-entry`）は、再投入の上限（`requeue`）に数えない。順番（`turn`）は進める。"""
    hub, bound, _ = _setup(monkeypatch)
    approval = int(bound[5])
    publish = [
        merge_approval.render_enqueue(approval, n, kind)
        for n, kind in ((1, "first"), (2, "after-earlier-entry"), (3, "after-earlier-entry"))
    ]
    from ndf.adapters.publish import Publisher

    for body in publish:
        Publisher(hub).comment(7, body)
    w = _waiting(hub, bound)
    assert w.hub.comments(7)
    sent = ci_queue._Enqueuer(w, 3, merge_approval.KIND_AFTER_EARLIER, "merge")()
    assert sent is None  # 上限（1 + requeue）に数える追加は first の 1 件だけなので、続けて追加できる
    last = _marks(hub, merge_approval.ENQUEUE_MARK)[-1]
    assert "順番: 4" in last and "種類: after-earlier-entry" in last


def test_5099_a_swapped_entry_is_not_dequeued_by_the_old_run(monkeypatch) -> None:
    """監視中に承認が失効しても、項目が別の追加に入れ替わっていれば除外せず、その事実（`entry_changed`）を返す。"""
    hub, bound, section = _setup(monkeypatch)
    swapped: list[bool] = []

    def swap(h: merge_hub.MergeHub) -> None:
        if not swapped:
            swapped.append(True)
            _reject_without_dequeue(h, section)
            h.entries[7] = "2099-01-01T00:00:00Z"  # 別の追加に入れ替わった

    hub.on_sleep = swap
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "transient" and found["outputs"]["dequeue"] == "entry_changed" and hub.pulls_of[7].queued


def test_5099_a_failed_dequeue_of_a_stale_approval_is_transient_and_can_be_retried(monkeypatch) -> None:
    """失効した承認の項目を外せなかったら `transient`。項目が残っていることと、同じコマンドで外し直せることを示す。"""
    hub, bound, section = _setup(monkeypatch)
    stale_once: list[bool] = []

    def reject(h: merge_hub.MergeHub) -> None:
        if not stale_once:
            stale_once.append(True)
            _reject_without_dequeue(h, section)
            h.dequeue_fails = True

    hub.on_sleep = reject
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "transient" and found["outputs"]["dequeue"] == "failed" and "同じコマンド" in found["cause"]["detail"]
    argv = found["next"]["argv"]
    assert argv[-5:-2] == ["merge", "--pr", "7"] and argv[-2:] == [ci_queue.QUEUED_AT, hub.entries[7]]
    assert ci_queue.REMAKE not in found["cause"]["detail"]


def test_5099_after_earlier_entry_records_do_not_use_up_the_normal_requeue_slots() -> None:
    """通常のエントリポイントの確認（`requeue_check`）も、`after-earlier-entry` を再投入のスロットに数えない。"""
    records = merge_approval.QueueRecords(
        enqueues=tuple(
            merge_approval.QueueEnqueue(i + 1, 1, i + 1, "", kind)
            for i, kind in enumerate(("first", "after-earlier-entry", "after-earlier-entry"))
        ),
    )
    assert merge_approval.counted_enqueues(records, 1) == 1
    assert [e.comment_id for e in merge_approval.counted_enqueue_records(records, 1)] == [1]


# --- 入れた後の確認と自己外し（#5099 Task 6） ----------------------------------------------------------------------------------


def _appears_after_enqueueing(hub: merge_hub.MergeHub, times: Optional[int] = 1, fail_dequeue: bool = False) -> None:
    """結び付けを書く（入れた直後）たびに、先行 PR が現れる。`times` は現れる回数（None なら毎回）。先行 PR は待つ間に去り、キューは PR をマージする。"""
    seen: list[bool] = []

    def before_post(h: merge_hub.MergeHub, body: str) -> None:
        if merge_approval.ENTRY_MARK in body and (times is None or len(seen) < times):
            seen.append(True)
            _blocks(h)
            h.dequeue_fails = fail_dequeue

    def on_sleep(h: merge_hub.MergeHub) -> None:
        h.ahead.clear()
        if h.pulls_of[7].queued:
            h.land_queue(7)

    hub.before_post, hub.on_sleep = before_post, on_sleep


def _kinds(hub: merge_hub.MergeHub) -> list[str]:
    return [
        line.split(": ", 1)[1]
        for body in _marks(hub, merge_approval.ENQUEUE_MARK)
        for line in body.splitlines()
        if line.startswith("種類: ")
    ]


def test_5099_an_earlier_entry_that_appears_right_after_enqueueing_takes_the_pull_out_and_waits(monkeypatch) -> None:
    """入れる前は空でも、入れた直後に先行 PR が現れたら、自分の項目を外し、入れる前の待ちへ戻って入れ直す。外した記録を外す前に書き、入れ直しは再投入に数えない。"""
    hub, bound, _ = _setup(monkeypatch)
    _appears_after_enqueueing(hub)
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "ok" and found["outputs"]["queue_check"] == "self"
    assert hub.enqueued == [7, 7] and hub.dequeued == [7] and hub.merged == [7]
    assert _kinds(hub) == ["first", "after-earlier-entry"]
    (removal,) = _marks(hub, merge_approval.REMOVAL_MARK)
    assert "理由: earlier-entry" in removal
    records = merge_approval.queue_records_of(hub.comments(7), hub.account_id)
    assert merge_approval.counted_enqueues(records, int(bound[5])) == 1  # 自己外しの後の入れ直しは、再投入の上限に数えない


def test_5099_the_removal_record_is_written_before_the_dequeue_request(monkeypatch) -> None:
    hub, bound, _ = _setup(monkeypatch)
    _appears_after_enqueueing(hub)
    order: list[str] = []
    real, post = hub.dequeue, hub.before_post
    hub.dequeue = lambda *a, **k: (order.append("dequeue"), real(*a, **k))[1]  # type: ignore[method-assign]
    hub.before_post = lambda h, body: (order.append("removal") if merge_approval.REMOVAL_MARK in body else None, post(h, body))[1]  # type: ignore[misc]
    assert _run(hub, _waiting(hub, bound))["kind"] == "ok"
    assert order == ["removal", "dequeue"]


def test_5099_the_third_self_removal_stops_with_ci_pending_and_no_next(monkeypatch) -> None:
    """自己外しが通算 3 回に当たると、キューの外で `ci_pending`。先行 PR の番号を書き、`next` は無い。承認は有効のまま、再投入の上限は使わない。"""
    hub, bound, _ = _setup(monkeypatch)
    _appears_after_enqueueing(hub, times=None)
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "ci_pending" and "next" not in found and f"#{OTHER_PR}" in found["cause"]["detail"]
    assert hub.enqueued == [7, 7, 7] and hub.merged == [] and not hub.pulls_of[7].queued
    assert len(_marks(hub, merge_approval.REMOVAL_MARK)) == 3
    assert found["outputs"]["queue_check"] == "self"
    records = merge_approval.queue_records_of(hub.comments(7), hub.account_id)
    assert merge_approval.counted_enqueues(records, int(bound[5])) == 1


def test_5099_a_rerun_after_the_limit_enqueues_once_more_and_then_not_at_all(monkeypatch) -> None:
    """上限に達した後の打ち直しは、先行 PR がいなくなってから入れ、入れた後にまた現れたら外す。投入は 1 つの承認で最大 4 回。"""
    hub, bound, _ = _setup(monkeypatch)
    _appears_after_enqueueing(hub, times=None)
    assert _run(hub, _waiting(hub, bound))["kind"] == "ci_pending"
    again = _run(hub, _waiting(hub, bound))
    assert again["kind"] == "ci_pending" and hub.enqueued == [7, 7, 7, 7] and len(_marks(hub, merge_approval.REMOVAL_MARK)) == 4
    last = _run(hub, _waiting(hub, bound))
    assert last["kind"] == "ci_pending" and "next" not in last and hub.enqueued == [7, 7, 7, 7]
    assert _kinds(hub) == ["first", "after-earlier-entry", "after-earlier-entry", "after-earlier-entry"]


def test_5099_a_failed_dequeue_request_keeps_the_pull_queued_and_the_rerun_takes_it_out_again(monkeypatch) -> None:
    """外す要求が失敗したら `transient`（PR はキューに残っている）。自動で再投入せず、打ち直しが入れた後の確認から外し直す。"""
    hub, bound, _ = _setup(monkeypatch)
    _appears_after_enqueueing(hub, fail_dequeue=True)
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "transient" and "キューに残っている" in found["cause"]["detail"]
    assert found["outputs"]["dequeue"] == "failed" and hub.pulls_of[7].queued and hub.enqueued == [7]
    assert len(_marks(hub, merge_approval.REMOVAL_MARK)) == 1  # 外す要求の前に書いた
    hub.dequeue_fails = False
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "ok" and hub.enqueued == [7, 7] and _kinds(hub) == ["first", "after-earlier-entry"]


@pytest.mark.parametrize("answered", ["other", "none"])
def test_5099_a_dequeue_answer_for_another_entry_stops_without_enqueueing_again(monkeypatch, answered) -> None:
    """外す要求の応答の追加時刻が結び付けた値と違う（または応答に項目が無い）ときは、別の項目を外した可能性があるので、自動で再投入せず `transient`。"""
    hub, bound, _ = _setup(monkeypatch)
    _appears_after_enqueueing(hub)
    real = hub.dequeue

    def changed(*a: Any, **k: Any) -> github_merge.Dequeued:
        got = real(*a, **k)
        return github_merge.Dequeued(got.result, None, "2099-01-01T00:00:00Z" if answered == "other" else None)

    hub.dequeue = changed  # type: ignore[method-assign]
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "transient" and "別の項目を外した可能性" in found["cause"]["detail"]
    assert found["outputs"]["dequeue"] == "entry_changed" and hub.enqueued == [7]


def test_5099_a_failed_read_after_enqueueing_takes_the_entry_out_with_a_read_failed_record(monkeypatch) -> None:
    """入れた後に先行 PR の読み取りが失敗したら、自分の項目を外して `transient`。外した記録の理由は `read-failed` で、次の追加は再投入に数える。"""
    hub, bound, _ = _setup(monkeypatch)
    hub.before_post = lambda h, body: setattr(h, "queue_read_fails", True) if merge_approval.ENTRY_MARK in body else None
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "transient" and found["outputs"]["dequeue"] == "removed" and not hub.pulls_of[7].queued
    assert "入れた後の先行 PR の確認を読めず" in found["cause"]["detail"] and "next" not in found
    assert "自分の項目をキューから外した（入れ直していない。打ち直せる）" in found["cause"]["detail"]
    (removal,) = _marks(hub, merge_approval.REMOVAL_MARK)
    assert "理由: read-failed" in removal and hub.enqueued == [7]
    records = merge_approval.queue_records_of(hub.comments(7), hub.account_id)
    assert merge_approval.enqueue_kind(records, int(bound[5]), None) == "requeue"


def test_5099_a_failed_read_after_enqueueing_that_cannot_dequeue_says_the_pull_stays_queued(monkeypatch) -> None:
    hub, bound, _ = _setup(monkeypatch)
    hub.dequeue_fails = True
    hub.before_post = lambda h, body: setattr(h, "queue_read_fails", True) if merge_approval.ENTRY_MARK in body else None
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "transient" and "キューに残っている" in found["cause"]["detail"] and hub.pulls_of[7].queued


def test_5099_an_entry_already_in_the_queue_is_checked_for_earlier_entries_too(monkeypatch) -> None:
    """既にキューにある項目で再開しても、入れた後の確認を行い、先行 PR がいれば外して待ちへ戻る。"""
    from ndf.adapters.publish import Publisher

    hub, bound, _ = _setup(monkeypatch)
    Publisher(hub).comment(7, merge_approval.render_enqueue(int(bound[5]), 1, "first", "self"))  # 過去の NDF の投入
    at = hub.put_in_queue(7)
    Publisher(hub).comment(7, merge_approval.render_entry(int(bound[5]), int(bound[3]), "c1", at))  # 投入の応答で書いた結び付け
    _blocks(hub)
    hub.on_sleep = lambda h: (h.ahead.clear(), h.land_queue(7) if h.pulls_of[7].queued else None)[0]
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "ok" and hub.dequeued == [7]
    assert hub.enqueued == [7, 7] and _kinds(hub) == ["first", "after-earlier-entry"]


def test_5099_an_entry_without_a_past_ndf_enqueue_is_not_taken_out_by_the_check(monkeypatch) -> None:
    """利用者が GitHub から入れた項目（過去の NDF の投入の記録と突き合わせできない）は、先行 PR がいても自己外しの対象にしない。"""
    hub, bound, _ = _setup(monkeypatch)
    hub.put_in_queue(7)
    _blocks(hub)
    hub.on_sleep = lambda h: (h.ahead.clear(), h.land_queue(7) if h.pulls_of[7].queued else None)[0]
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "ok" and hub.dequeued == [] and hub.enqueued == [7]
    assert _marks(hub, merge_approval.ENTRY_MARK) == []  # 投入元を確かめられない項目は結び付けない


def test_5099_a_pull_the_user_took_out_during_the_check_is_not_enqueued_again(monkeypatch) -> None:
    """入れた後の確認で外す前に利用者が PR を外していた（`not_queued`）なら、自己外しの入れ直しへ進まず、外した主体の突き合わせ（`_left`）へ渡す。"""
    hub, bound, _ = _setup(monkeypatch)
    _appears_after_enqueueing(hub)
    post = hub.before_post

    def user_removes(h: merge_hub.MergeHub, body: str) -> None:
        post(h, body)
        if merge_approval.REMOVAL_MARK in body:
            h.leave_queue(7)

    hub.before_post = user_removes
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "refused" and hub.enqueued == [7]


def test_5099_a_retry_of_the_same_dequeue_reuses_the_removal_record(monkeypatch) -> None:
    """同じ項目の外す要求を打ち直しても、外した記録は 1 件のまま（通算の回数を増やさない）。"""
    hub, bound, _ = _setup(monkeypatch)
    _appears_after_enqueueing(hub, fail_dequeue=True)
    assert _run(hub, _waiting(hub, bound))["kind"] == "transient"
    hub.dequeue_fails = False
    assert _run(hub, _waiting(hub, bound))["kind"] == "ok"
    assert len(_marks(hub, merge_approval.REMOVAL_MARK)) == 1


def test_5099_a_limit_known_from_the_records_stops_before_waiting_for_earlier_entries(monkeypatch) -> None:
    """自己外しの後の追加が上限に当たっている記録なら、先行 PR を待たずに止まる（待ちの読み取りも投稿もしない）。"""
    hub, bound, _ = _setup(monkeypatch)
    _appears_after_enqueueing(hub, times=None)
    for _ in range(2):
        assert _run(hub, _waiting(hub, bound))["kind"] == "ci_pending"
    posted, called = len(hub.comments(7)), len(hub.calls)
    last = _run(hub, _waiting(hub, bound))
    assert last["kind"] == "ci_pending" and "上限" in last["cause"]["detail"]
    assert len(hub.comments(7)) == posted and "queue_items" not in hub.calls[called:]


def test_5099_a_command_without_the_expire_function_is_stopped_as_a_precondition(monkeypatch) -> None:
    """失効した項目を外す関数（`Waiting.expire`）が無い呼び出しは、実装の誤りとして `precondition` で止まる。"""
    hub, bound, _ = _setup(monkeypatch)
    w = _waiting(hub, bound)._replace(expire=None)
    assert _run(hub, w)["kind"] == "precondition"


def test_5099_a_requeue_after_another_command_removed_the_entry_goes_through_the_earlier_entry_check(monkeypatch) -> None:
    """別のコマンドが自分の項目を外した後の自動の入れ直しも、入れる前の確認（先行 PR の待ち）と入れた後の確認を通り、追加の種類は `requeue`。"""
    from ndf.adapters.publish import Publisher

    hub, bound, _ = _setup(monkeypatch)
    sleeps: list[int] = []

    def on_sleep(h: merge_hub.MergeHub) -> None:
        sleeps.append(1)
        if len(sleeps) == 1:  # 別のコマンドが外した（意図と結果の記録は別の承認が根拠）。入れ直しの前に先行 PR が現れる
            at = h.entries[7]
            intent = Publisher(h).comment(7, merge_approval.render_intent(at, 999, "別のコマンド")).comment_id
            Publisher(h).comment(7, merge_approval.render_result(intent, "removed", at))
            h.leave_queue(7)
            _blocks(h)
        elif h.ahead and len(sleeps) == 3:
            h.ahead.clear()
        elif h.pulls_of[7].queued:
            h.land_queue(7)

    hub.on_sleep = on_sleep
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "ok" and hub.enqueued == [7, 7] and _kinds(hub) == ["first", "requeue"]
    assert len(sleeps) >= 3  # 先行 PR がいなくなるまで入れ直さずに待った


# --- 失効した投入済みの PR の外し方（検査付きの経路も同じ。#5099 Task 6） ---------------------------------------------------------


def test_5099_a_failed_dequeue_of_a_stale_approval_is_transient_and_says_the_pull_stays_queued(monkeypatch, capsys, last_result) -> None:
    """承認が失効した投入済みの PR を外せなかったら、`approval_stale` でなく `transient`（PR はキューに残っている）。外せたときだけ `approval_stale`。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section, queued=True, dequeue_fails=True)
    old = _bound(hub, section)
    _bind_entry(hub, old)
    _bound(hub, section, reask=True)
    found = _run_cli(_merge_cmd(*old), capsys, last_result)
    assert found["kind"] == "transient" and "キューに残っている" in found["cause"]["detail"]
    assert found["outputs"]["dequeue"] == "failed" and hub.pulls_of[7].queued and "next" in found
    hub.dequeue_fails = False
    found = _run_cli(_merge_cmd(*old), capsys, last_result)
    assert found["kind"] == "approval_stale" and found["outputs"]["dequeue"] == "removed" and not hub.pulls_of[7].queued


MISMATCH = ["merge", "--pr", "7", "--approved-head", "e" * 40, "--approved-base", "main"]


def test_5099_a_mismatched_approved_head_dequeues_and_a_failed_dequeue_is_transient(monkeypatch, capsys, last_result) -> None:
    """承認した HEAD が今の PR と違うときも、投入済みの PR を外し、外せなかったら `transient`。外せたら `approval_stale`。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section, queued=True, dequeue_fails=True)
    _bind_entry(hub, _bound(hub, section))  # NDF が入れた項目で、その承認は次の提示で失効する
    _bound(hub, section, reask=True)
    found = _run_cli(MISMATCH, capsys, last_result)
    assert found["kind"] == "transient" and "キューに残っている" in found["cause"]["detail"] and found["outputs"]["dequeue"] == "failed"
    hub.dequeue_fails = False
    found = _run_cli(MISMATCH, capsys, last_result)
    assert found["kind"] == "approval_stale" and found["outputs"]["dequeue"] == "removed" and not hub.pulls_of[7].queued


def test_5099_a_mismatched_approved_head_leaves_an_entry_bound_to_the_current_approval(monkeypatch, capsys, last_result) -> None:
    """承認した HEAD が違う古いコマンドも、今の有効な承認に結び付いた項目は外さない（`superseded`）。"""
    from ndf.core import merge_approval

    section = _section()
    hub = _bound_hub(monkeypatch, section, queued=True)
    new = _bound(hub, section)
    trail_publisher(hub).comment(7, merge_approval.render_entry(int(new[-1]), int(new[3]), "c1", hub.entries[7]))
    found = _run_cli(MISMATCH, capsys, last_result)
    assert found["kind"] == "approval_stale" and found["outputs"]["dequeue"] == "superseded"
    assert hub.pulls_of[7].queued and hub.dequeued == []


def test_5099_a_stop_just_before_the_self_enqueue_leaves_an_entry_bound_to_another_valid_approval(monkeypatch) -> None:
    """r1-1: NDF だけで照らす経路で投入の直前に止まっても、別の実行が別の有効な承認で入れた項目は PR の ID だけで外さない（`superseded`）。"""
    import argparse

    section = _section()
    hub = _bound_hub(monkeypatch, section, queued=True)
    new = _bound(hub, section)
    trail_publisher(hub).comment(7, merge_approval.render_entry(int(new[-1]), int(new[3]), "c1", hub.entries[7]))
    args = argparse.Namespace(approval=int(new[-1]) - 1, queued_at=None)
    kept: list[ci_queue.Expiry] = []
    assert ci_plan.releaser(args, hub, hub.pulls_of[7], merge_method.CHECKED, kept) is None
    release = ci_plan.releaser(args, hub, hub.pulls_of[7], merge_method.SELF, kept)
    assert release is not None
    assert release(hub.entries[7]).dequeue == "superseded" and hub.pulls_of[7].queued and hub.dequeued == []
    assert [k.dequeue for k in kept] == ["superseded"]


def test_5099_a_stop_just_before_the_self_enqueue_leaves_an_entry_queued_again_after_the_stop(monkeypatch) -> None:
    """r2-2: 停止を決めた照会で読んだ項目と、読み直した今の項目の追加時刻が違えば（同じ承認で入れ直された）、外さずに `entry_changed`。"""
    import argparse

    section = _section()
    hub = _bound_hub(monkeypatch, section, queued=True)
    bound = _bound(hub, section)
    _bind_entry(hub, bound)
    args = argparse.Namespace(approval=int(bound[5]), queued_at=None)
    release = ci_plan.releaser(args, hub, hub.pulls_of[7], merge_method.SELF, [])
    assert release is not None
    assert release("2026-01-01T00:00:00Z").dequeue == github_merge.ENTRY_CHANGED and hub.dequeued == []
    assert release(None).dequeue == github_merge.DEQUEUE_FAILED and hub.dequeued == []  # 追加時刻が分からなければ外さない


@pytest.mark.parametrize(
    ("dequeue", "kind"), [(github_merge.DEQUEUE_FAILED, "transient"), (github_merge.DEQUEUE_MERGED, "ok")], ids=["failed", "merged"]
)
def test_5099_a_failed_or_merged_release_before_the_self_enqueue_is_not_a_plain_stale(monkeypatch, dequeue, kind) -> None:
    """r2-1: 送る直前の停止で外せなければ、外した結果と打ち直しのコマンドを持つ `transient`。外す前にマージ済みなら突き合わせた成功。"""
    hub, bound, _ = _setup(monkeypatch, queued=True)
    entry_at = hub.entries[7]
    if dequeue == github_merge.DEQUEUE_MERGED:
        hub.land_queue(7)
    w = _waiting(hub, bound)
    found = ci_queue.released_stop(w, "承認が有効でなくなった", ci_queue.expiry_of(dequeue, entry_at))
    status = found["cause"]["kind"] if found["status"] == "stopped" else found["status"]
    assert status == kind
    if kind == "transient":
        assert found["outputs"]["dequeue"] == dequeue and "next" in found
    else:
        assert found["outputs"]["queue_check"] == "self"


def test_5099_a_config_change_while_queued_with_a_failed_dequeue_is_transient(monkeypatch, capsys, last_result) -> None:
    """検査付きキューの待ちで設定が変わったときも、外す要求が失敗したら `transient`（PR はキューに残っている）。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section)
    bound = _bound(hub, section)
    hub.on_sleep = lambda h: (h.files.update({"main": (merge_hub.project_text(section), "c2")}), setattr(h, "dequeue_fails", True))
    found = _run_cli(_merge_cmd(*bound), capsys, last_result)
    assert found["kind"] == "transient" and "キューに残っている" in found["cause"]["detail"]
    assert found["outputs"]["dequeue"] == "failed" and hub.pulls_of[7].queued and hub.merged == []


def test_5099_an_unread_first_comment_list_does_not_claim_the_entry_was_taken_out(monkeypatch) -> None:
    """最初のコメント取得の失敗は「外した」と言わず、レート制限の待ちの秒を `retry_after` に残す。自己外しの後の失敗だけが「外した」と言う。"""
    hub, bound, _ = _setup(monkeypatch)
    w = _waiting(hub, bound)
    first = ci_queue._unread_records(w, GitHubError("上限", status=429, retry_after=30.0), None)
    assert first["cause"]["kind"] == "transient" and "外した" not in first["cause"]["detail"] and first["cause"]["retry_after"] == 30.0
    after = ci_queue._unread_records(w, GitHubError("読めない"), ci_queue.Removed("理由、", "removed", "2026-12-02T01:00:00Z"))
    assert "自分の項目を外した" in after["cause"]["detail"] and after["outputs"]["dequeue"] == "removed"


def test_5099_an_entry_that_cannot_be_identified_is_not_dequeued() -> None:
    """承認に結び付いた経路で今の項目の追加時刻が分からなければ、結び付けを突き合わせできないので外す要求を送らずに `failed`。"""
    hub = merge_hub.MergeHub(pulls_of={7: merge_hub.pull(queued=True)})
    got = ci_queue.release_hold(hub, hub.pulls_of[7], 1, ci_queue.Held(), "古いマージのコマンド")
    assert got == github_merge.DEQUEUE_FAILED and hub.dequeued == [] and hub.pulls_of[7].queued


def test_5099_an_unread_approval_on_an_entry_of_unknown_origin_warns_that_it_may_merge(monkeypatch) -> None:
    """承認を読めない待ちの期限でも、投入元を確かめられない項目（結び付けも追加の記録も無い）は外さず、マージされ得ることと確かめ方を返す。"""
    hub, bound, _ = _setup(monkeypatch, queued=True)
    reading: list[bool] = []

    def failing(number: int) -> Any:
        if reading:
            raise GitHubError("コメントを読めない（偽の失敗）")
        return list(hub.comments_of.get(number, []))

    monkeypatch.setattr(hub, "comments", failing)
    hub.on_sleep = lambda h: reading.append(True)
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "transient" and found["outputs"]["dequeue"] == "origin_unknown"
    assert "期限までに読めなかった" in found["cause"]["detail"] and "マージされ得る" in found["cause"]["detail"]
    assert hub.dequeued == [] and hub.pulls_of[7].queued


def test_5099_a_pull_that_left_the_queue_before_the_cleanup_is_not_queued(monkeypatch) -> None:
    """最初に読んだときはキューにあっても、読み直した状態でキューを出ていれば `not_queued`（キューに残っていると伝えない）。"""
    import argparse

    hub, _, _ = _setup(monkeypatch)
    found = ci_plan.expire_queued(
        argparse.Namespace(approval=None), hub, hub.pulls_of[7]._replace(queued=True), "承認した対象が今の PR と違う"
    )
    assert found is not None and found.dequeue == github_merge.NOT_QUEUED and found.stale and hub.dequeued == []


@pytest.mark.parametrize(
    ("merged", "in_queue", "expected"),
    [(True, False, github_merge.DEQUEUE_MERGED), (False, False, github_merge.NOT_QUEUED), (False, True, None)],
)
def test_5099_the_state_read_again_settles_the_cleanup_before_the_entry(merged, in_queue, expected) -> None:
    """失効の経路は、読み直した状態でマージ済みなら `merged`、キューの外なら `not_queued` に決め、キューにあるときだけ項目を確かめる。"""
    state = release_config.PullState(7, "main", "sprint/x", "a" * 40, merged, in_queue, None, None)
    assert ci_queue.settled_result(state) == expected


def test_5099_an_unread_pull_state_does_not_claim_the_pull_is_still_queued() -> None:
    """PR の状態も読めなかった待ちの期限は、キューに残っていると断定せず、残っていればマージされ得ると知らせる。"""
    text = ci_queue._unread_outcome(github_merge.ORIGIN_UNKNOWN, state_read=False)
    assert "キューに残っているかも確かめられていない" in text and "マージされ得る" in text and "結び付けの記録が無く" not in text


# --- 除外の要求は、今の項目の追加時刻と、それを入れた承認を突き合わせできたときだけ送る（#5099 r1〜r8 の保留） -----------------------


@pytest.mark.parametrize("approval", [None, 5])
@pytest.mark.parametrize("error", [GitHubError("照会に失敗した（偽の失敗）"), release_config.PairMoved("PR が動いた（偽の失敗）")])
def test_5099_an_entry_that_cannot_be_read_again_is_not_dequeued_on_either_route(monkeypatch, approval, error) -> None:
    """失効の後始末で今の項目を読み直せなければ、旧来の経路（`--approval` なし）でも外す要求を送らず `failed`。外す項目の追加時刻が
    分からなければ打ち直しを案内せず（`--queued-at` の無い打ち直しは新しく投入し得る。#5099 r4-4）、`--queued-at` があれば引き継いで案内する。"""
    import argparse

    hub, _, _ = _setup(monkeypatch, queued=True)

    def unreadable(*_a: Any, **_k: Any) -> Any:
        raise error

    monkeypatch.setattr(release_config, "read_pair_of", unreadable)
    found = ci_plan.expire_queued(argparse.Namespace(approval=approval), hub, hub.pulls_of[7], "承認した対象が今の PR と違う")
    assert found is not None and found.dequeue == github_merge.DEQUEUE_FAILED and not found.stale and not found.retry
    at = hub.entries[7]
    known = ci_plan.expire_queued(argparse.Namespace(approval=approval, queued_at=at), hub, hub.pulls_of[7], "承認した対象が今の PR と違う")
    assert known is not None and known.dequeue == github_merge.DEQUEUE_FAILED and known.entry_at == at and known.retry
    assert hub.dequeued == [] and hub.pulls_of[7].queued


def test_5099_the_legacy_route_without_an_entry_time_does_not_send_a_dequeue() -> None:
    """結び付けの無い項目を外してよい旧来の経路でも、追加時刻が分からなければ外す要求を送らない（項目を特定せずに外さない）。"""
    hub = merge_hub.MergeHub(pulls_of={7: merge_hub.pull(queued=True)})
    got = ci_queue.release_hold(hub, hub.pulls_of[7], 0, ci_queue.Held(unbound_ok=True), "承認の証跡が無い")
    assert got == github_merge.DEQUEUE_FAILED and hub.dequeued == [] and hub.pulls_of[7].queued


def _rerun(found: dict) -> list[str]:
    """`next` の argv から、`ci_cli.main` に渡す引数（`merge` 以降）を取り出す。"""
    argv = found["next"]["argv"]
    return argv[argv.index("merge") :]


def test_5099_the_retry_of_a_failed_dequeue_carries_the_entry_and_leaves_a_swapped_one(monkeypatch, capsys, last_result) -> None:
    """外せなかった失効の `next` は外そうとした項目の追加時刻を引き継ぎ、打ち直す前に項目が差し替わっていれば外さずに状態だけを返す。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section, queued=True, dequeue_fails=True)
    old = _bound(hub, section)
    _bind_entry(hub, old)
    _bound(hub, section, reask=True)
    first = hub.entries[7]
    found = _run_cli(_merge_cmd(*old), capsys, last_result)
    assert found["kind"] == "transient" and found["outputs"]["dequeue"] == "failed"
    again = _rerun(found)
    assert again[again.index("--queued-at") + 1] == first
    hub.dequeue_fails = False
    hub.entries[7] = "2099-01-01T00:00:00Z"  # 打ち直す前に、別の追加に差し替わった（結び付けはまだ無い）
    sent = list(hub.dequeued)
    found = _run_cli(again, capsys, last_result)
    assert found["kind"] == "transient" and found["outputs"]["dequeue"] == "entry_changed" and "next" not in found
    assert hub.dequeued == sent and hub.pulls_of[7].queued


def test_5099_a_removal_record_that_cannot_be_written_still_takes_the_entry_out_and_stops(monkeypatch) -> None:
    """入れた後に先行 PR が現れ、外した記録を書けなくても、追加時刻を突き合わせた自分の項目は外す。記録が無いので自動では入れ直さずに止まる。"""
    hub, bound, _ = _setup(monkeypatch)
    _appears_after_enqueueing(hub)
    hub.failing_posts = (merge_approval.REMOVAL_MARK,)
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "transient" and found["outputs"]["dequeue"] == "removed" and "next" in found
    assert "外した記録を書けなかったので入れ直していない" in found["cause"]["detail"]
    assert hub.dequeued == [7] and not hub.pulls_of[7].queued and hub.enqueued == [7] and hub.merged == []


def test_5099_a_missing_trail_with_an_unconfirmed_dequeue_says_the_pull_may_stay_queued(monkeypatch, capsys, last_result) -> None:
    """承認の証跡が無い PR を外せなかったら、`--production-gate defer` でも成功にせず、キューに残り得ることと打ち直しを返す。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section, queued=True, dequeue_fails=True)
    found = _run_cli(["merge", "--pr", "7", "--method", "merge", "--production-gate", "defer"], capsys, last_result)
    assert found["kind"] == "transient" and "キューに残っている" in found["cause"]["detail"]
    assert found["outputs"]["dequeue"] == "failed" and "next" in found and hub.pulls_of[7].queued
    hub.dequeue_fails = False
    found = _run_cli(["merge", "--pr", "7", "--method", "merge", "--production-gate", "defer"], capsys, last_result)
    assert found["kind"] == "ok" and found["metrics"]["merge"] == "deferred" and not hub.pulls_of[7].queued


def test_5099_the_comments_read_while_watching_are_used_to_take_the_stale_entry_out(monkeypatch) -> None:
    """監視で読んだコメントで承認の失効を確かめたら、追加のコメントの取得が失敗しても、その一覧で項目を確かめて外す。"""
    hub, bound, section = _setup(monkeypatch)
    left: list[int] = []
    real = hub.comments

    def comments(number: int) -> Any:
        if left:
            left[0] -= 1
            if left[0] < 0:
                raise GitHubError("コメントを読めない（偽の失敗）")
        return real(number)

    def reject(h: merge_hub.MergeHub) -> None:
        if not left:
            _reject_without_dequeue(h, section)
            left.append(1)  # 監視の次の読み取り（失効を見つける）だけが読める

    monkeypatch.setattr(hub, "comments", comments)
    hub.on_sleep = reject
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "approval_stale" and found["outputs"]["dequeue"] == "removed" and not hub.pulls_of[7].queued


def test_5099_a_watched_entry_of_unknown_origin_is_not_put_in_again(monkeypatch) -> None:
    """投入元を確かめられない項目（利用者が入れた）を見守るだけの待ちは、別のコマンドが外した記録があっても入れ直さない。"""
    from ndf.adapters.publish import Publisher

    hub, bound, _ = _setup(monkeypatch)
    hub.put_in_queue(7)

    def other_removes(h: merge_hub.MergeHub) -> None:
        if h.pulls_of[7].queued:
            at = h.entries[7]
            intent = Publisher(h).comment(7, merge_approval.render_intent(at, 999, "別のコマンド")).comment_id
            Publisher(h).comment(7, merge_approval.render_result(intent, "removed", at))
            h.leave_queue(7)

    hub.on_sleep = other_removes
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "refused" and hub.enqueued == [7] and hub.merged == []


@pytest.mark.parametrize("stale", ["config", "rejected"])
def test_5099_a_binding_seen_while_watching_lets_the_stale_entry_be_taken_out(monkeypatch, stale) -> None:
    """再開の時点で結び付けが無くても、監視で読んだ一覧に今の項目と同じ承認の結び付けが現れれば、失効で項目を外す（r11-1）。"""
    hub, bound, section = _setup(monkeypatch)
    hub.put_in_queue(7)  # 結び付けを書く前に止まった投入（再開の時点では投入元を確かめられない）
    changed: list[bool] = []

    def bind_then_stale(h: merge_hub.MergeHub) -> None:
        if changed:
            return
        changed.append(True)
        _bind_entry(h, bound)
        if stale == "config":
            h.files.update({"main": (merge_hub.project_text(section), "c2")})
        else:
            _reject_without_dequeue(h, section)

    hub.on_sleep = bind_then_stale
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "approval_stale" and found["outputs"]["dequeue"] == "removed" and not hub.pulls_of[7].queued


def test_5099_a_binding_seen_while_watching_lets_the_entry_be_taken_out_at_the_deadline(monkeypatch) -> None:
    """再開の後の監視の間に同じ承認の結び付けが現れた項目は、待ちの期限でも外す（r11-1）。"""
    hub, bound, _ = _setup(monkeypatch)
    hub.put_in_queue(7)
    hub.on_sleep = lambda h: None if _marks(h, merge_approval.ENTRY_MARK) else _bind_entry(h, bound)
    found = _run(hub, _waiting(hub, bound))
    assert found["outputs"]["dequeue"] == "removed" and not hub.pulls_of[7].queued and hub.merged == []


def test_5099_an_enqueue_record_in_the_window_alone_does_not_make_the_entry_ndfs(monkeypatch) -> None:
    """追加の記録が追加時刻の直前にあっても、投入の応答か結び付けの無い項目は NDF の投入とみなさず、結び付けも自己外しもしない。"""
    from ndf.adapters.publish import Publisher

    hub, bound, _ = _setup(monkeypatch)
    Publisher(hub).comment(7, merge_approval.render_enqueue(int(bound[5]), 1, "first", "self"))  # 投入は失敗し、利用者が入れた
    hub.put_in_queue(7)
    _blocks(hub)
    hub.on_sleep = lambda h: (h.ahead.clear(), h.land_queue(7) if h.pulls_of[7].queued else None)[0]
    found = _run(hub, _waiting(hub, bound))
    assert found["kind"] == "ok" and hub.dequeued == [] and hub.enqueued == [7]
    assert _marks(hub, merge_approval.ENTRY_MARK) == []


def test_5099_an_old_command_leaves_an_entry_enqueued_by_a_newer_approval_before_its_binding(monkeypatch, capsys, last_result) -> None:
    """新しい承認の追加の記録だけがあり結び付けの無い項目は、古いコマンドの失効の後始末で外さない（承認を特定できない）。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section, queued=True)
    old = _bound(hub, section)
    new = _bound(hub, section, reask=True)
    trail_publisher(hub).comment(7, merge_approval.render_enqueue(int(new[-1]), 1, "first", "self"))
    found = _run_cli(_merge_cmd(*old), capsys, last_result)
    assert found["outputs"]["dequeue"] == "origin_unknown" and hub.dequeued == [] and hub.pulls_of[7].queued


# --- 外せなかった失効の打ち直し（`--queued-at`）と、待ちの読み取り（#5099 r11） ----------------------------------------------------

QUEUED_AT_OLD = "2026-12-02T01:00:00Z"


def test_5099_an_unreadable_retry_keeps_the_entry_time_it_was_given(monkeypatch) -> None:
    """`--queued-at` 付きの打ち直しで今の項目を読み直せなくても、外そうとした項目の追加時刻を次の `next` へ引き継ぐ。"""
    import argparse

    hub, _, _ = _setup(monkeypatch, queued=True)

    def unreadable(*_a: Any, **_k: Any) -> Any:
        raise GitHubError("照会に失敗した（偽の失敗）")

    monkeypatch.setattr(release_config, "read_pair_of", unreadable)
    args = argparse.Namespace(approval=5, queued_at=QUEUED_AT_OLD)
    found = ci_plan.expire_queued(args, hub, hub.pulls_of[7], "承認の証跡が無い")
    assert found is not None and found.dequeue == github_merge.DEQUEUE_FAILED and found.retry
    assert ci_queue.retry_argv(["merge", "--pr", "7", "--queued-at", QUEUED_AT_OLD], found.entry_at)[-2:] == ["--queued-at", QUEUED_AT_OLD]
    assert hub.dequeued == []


def test_5099_a_queued_entry_without_a_readable_time_is_not_taken_as_swapped() -> None:
    """キューにあるのに今の項目の追加時刻を読めなければ、差し替わったと決めず `failed` にし、`--queued-at` を保った打ち直しを案内する。"""
    import argparse

    state = release_config.PullState(7, "main", "sprint/x", "a" * 40, False, True, None, None)
    found = ci_plan._swapped(argparse.Namespace(queued_at=QUEUED_AT_OLD), state)
    assert found is not None and found.dequeue == github_merge.DEQUEUE_FAILED and found.retry and found.entry_at == QUEUED_AT_OLD


def test_5099_a_pull_that_entered_the_queue_after_the_first_read_is_taken_out(monkeypatch) -> None:
    """最初に読んだ PR がキューの外でも、呼び手が読み済みの設定の組でキューにあれば、外す（先送りを成功にしない）。"""
    import argparse

    hub, _, _ = _setup(monkeypatch, queued=True)
    first = hub.pulls_of[7]._replace(queued=False)
    pair = release_config.read_pair_of(hub, hub.pulls_of[7])
    found = ci_plan.expire_queued(argparse.Namespace(approval=None), hub, first, "承認の証跡が無い", pair)
    assert found is not None and found.dequeue == github_merge.REMOVED and hub.dequeued == [7]


def test_5099_a_retry_with_queued_at_neither_enqueues_nor_merges(monkeypatch, capsys, last_result) -> None:
    """`--queued-at` 付きの打ち直しは、失効を見つけなくても、外そうとした項目の状態を返すだけで、merge queue への追加もマージもしない。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section)
    found = _run_cli([*_merge_cmd(*_bound(hub, section)), "--queued-at", QUEUED_AT_OLD], capsys, last_result)
    assert found["kind"] == "approval_stale" and found["outputs"]["dequeue"] == "not_queued"
    assert hub.enqueued == [] and hub.merged == []


def test_5099_comments_unrelated_to_the_approval_do_not_shorten_the_wait_interval() -> None:
    """待ちの読み取りの比較（`poll` の間隔）は、承認と関係の無いコメントの違いを数えない。"""
    one = ci_queue._Look(None, None, False, seen=[])
    other = ci_queue._Look(None, None, False, seen=[object()])  # type: ignore[list-item]
    assert one == other


def test_5099_a_deadline_dequeue_of_another_entry_is_reported_as_transient(monkeypatch) -> None:
    """待ちの期限に外した応答の項目が監視してきた項目と違えば、`ci_pending` にせず `transient` で取り違えの可能性を知らせる。"""
    hub, bound, _ = _setup(monkeypatch, queued=True)
    _bind_entry(hub, bound)
    monkeypatch.setattr(ci_queue, "dequeue_matched", lambda *_a, **_k: github_merge.ENTRY_CHANGED)
    found = ci_queue._expired(_waiting(hub, bound), hub.entries[7])
    assert found["cause"]["kind"] == "transient" and found["outputs"]["dequeue"] == "entry_changed"
    assert "別の項目を外した可能性" in found["cause"]["detail"] and "next" not in found
