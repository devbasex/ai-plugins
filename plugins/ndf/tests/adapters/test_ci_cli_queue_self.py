"""NDF だけで照らす経路（`ci_queue.merge_self`）: 検査の構成が欠けた merge queue で、入れる前に先行 PR を確かめて待ち、入れた後も承認を読み直す（#5099）。

通常の `ndf ci merge` はまだこの経路に入らない（経路の選択は後の単位が有効にする）ので、`merge_self` を直接呼ぶ。偽の GitHub と
偽の時計だけを使い、実際には待たない。
"""

from __future__ import annotations

import copy
from typing import Any, Optional

import pytest

from ndf import ci_queue
from ndf.adapters.github import GitHubError, MergeOutcome
from ndf.adapters.github_merge import MergeExpect
from ndf.contracts import result
from ndf.core import merge_approval, merge_method, production_merge, release_config
from ndf.domains.release import route_decide

import merge_hub

from .test_ci_cli_target import QUEUE_RULES, _bound, _bound_hub, _marks, _section, _template

CONFIG = production_merge.PROJECT_FILE
OTHER_PR = 8


def _waiting(
    hub: merge_hub.MergeHub, bound: list[str], budget: float = 60.0, argv: tuple[str, ...] = ("merge", "--pr", "7")
) -> ci_queue.Waiting:
    """`ci_cli._queue_merge` が組むのと同じ待ちの値を、NDF だけで照らす経路で組む。"""
    pull = hub.pulls_of[7]
    now = merge_approval.BoundNow(int(bound[3]), int(bound[5]), pull.head_sha, pull.base_ref, "c1", route_decide.Merger.NDF_CI_MERGE.value)

    def send(before: Any) -> MergeOutcome:
        expect = MergeExpect(pull, pull.base_ref, pull.head_sha, CONFIG, "c1", lambda _text: None, True, before, queue_only=True)
        return hub.merge(7, expect_head=pull.head_sha, method="merge", expect=expect)

    def finish(outcome: MergeOutcome) -> dict:
        return result.stopped(ci_queue.TOOL, "refused", outcome.detail)

    return ci_queue.Waiting(hub, pull, now, hub.viewer(), budget, send, finish, [ci_queue.TOOL, *argv], route=merge_method.SELF)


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
    assert found["kind"] == "approval_stale" and found["outputs"]["dequeue"] == "entry_changed" and hub.pulls_of[7].queued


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
