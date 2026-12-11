"""承認の取り消し（`merge_revocations.write_revocations`）の、対象 1 件ごとの行と、リポジトリの検査の振る舞い（I-004 の分割の前に固定する）。"""

from __future__ import annotations

import merge_hub
import pytest

from ndf.core import merge_approval, merge_revocations
from ndf.core.merge_approval import MergeRow, MergeTarget, Revocation, TrailError

TARGET = MergeTarget(merge_hub.REPO, 7, "main", merge_hub.HEAD)


def _approve(hub: merge_hub.MergeHub, record: str, target: MergeTarget = TARGET, answer: str = "approved") -> None:
    merge_approval.write_merge_row(hub, MergeRow(answer, "user", target, True, record), hub.viewer())


def _posted(hub: merge_hub.MergeHub, number: int = 7) -> list[str]:
    return [c.body for c in hub.comments_of.get(number, [])]


def test_several_other_repositories_are_named_once_in_order_and_nothing_is_read():
    hub = merge_hub.MergeHub()
    revocations = [
        Revocation(MergeTarget(merge_hub.REPO, 7, "main", merge_hub.HEAD), frozenset({"a"}), "reopen:a"),
        Revocation(MergeTarget("z/two", 8, "main", merge_hub.HEAD), frozenset({"b"}), "reopen:b"),
        Revocation(MergeTarget("a/one", 9, "main", merge_hub.HEAD), frozenset({"c"}), "reopen:c"),
        Revocation(MergeTarget("z/two", 10, "main", merge_hub.HEAD), frozenset({"d"}), "reopen:d"),
    ]

    with pytest.raises(TrailError) as raised:
        merge_revocations.write_revocations(hub, revocations, hub.viewer())

    assert str(raised.value) == f"承認の対象のリポジトリ a/one・z/two が今の {merge_hub.REPO} と違う。承認の対象のリポジトリで打ち直す"
    # 同じリポジトリの対象が先にあっても、コメントを読まず、キューも触らない
    assert hub.calls == [] and hub.dequeued == []


def test_the_repository_is_compared_without_case():
    hub = merge_hub.MergeHub()
    _approve(hub, "r0")
    upper = TARGET._replace(repo=merge_hub.REPO.upper())

    merge_revocations.write_revocations(hub, [Revocation(upper, frozenset({"r0"}), "reopen:x")], hub.viewer())

    assert len(_posted(hub)) == 2 and hub.dequeued == [7]


def test_an_unreadable_viewer_reads_nothing_even_with_another_repository():
    hub = merge_hub.MergeHub()
    hub.account_id = 0
    other = Revocation(MergeTarget("o/other", 7, "main", merge_hub.HEAD), frozenset({"r0"}), "reopen:x")

    with pytest.raises(TrailError) as raised:
        merge_revocations.write_revocations(hub, [other], hub.viewer())

    assert str(raised.value) == merge_approval.NO_LOGIN
    assert hub.calls == [] and hub.dequeued == []


def test_no_revocations_touch_nothing():
    hub = merge_hub.MergeHub()

    merge_revocations.write_revocations(hub, [], hub.viewer())

    assert hub.calls == [] and hub.dequeued == []


def test_revoking_the_latest_approval_writes_a_rejection_of_all_and_dequeues():
    hub = merge_hub.MergeHub()
    _approve(hub, "r0")
    hub.calls.clear()

    merge_revocations.write_revocations(hub, [Revocation(TARGET, frozenset({"r0"}), "reopen:x")], hub.viewer())

    assert hub.calls == ["comments", "post_comment"]
    assert _posted(hub)[-1] == merge_approval.render_merge_row(MergeRow("rejected", "reopen", TARGET, True, "reopen:x"))
    assert merge_approval.VOIDS_LINE not in _posted(hub)[-1]
    assert hub.dequeued == [7]


def test_revoking_an_older_approval_voids_only_it_and_keeps_the_pr_queued():
    hub = merge_hub.MergeHub()
    _approve(hub, "old")
    _approve(hub, "new")

    merge_revocations.write_revocations(hub, [Revocation(TARGET, frozenset({"old"}), "reopen:x")], hub.viewer())

    voids = MergeRow("rejected", "reopen", TARGET, True, "reopen:x", voids=frozenset({"old"}))
    assert _posted(hub)[-1] == merge_approval.render_merge_row(voids)
    assert hub.dequeued == []
    judged = merge_approval.merge_judgment(merge_approval.merge_rows(hub, 7, hub.viewer()), TARGET)
    assert judged is not None and judged.record_id == "new"


def test_an_approval_that_is_absent_writes_nothing_but_dequeues():
    hub = merge_hub.MergeHub()

    merge_revocations.write_revocations(hub, [Revocation(TARGET, frozenset({"missing"}), "reopen:x")], hub.viewer())

    assert hub.calls == ["comments"] and _posted(hub) == []
    assert hub.dequeued == [7]


def test_an_unconfirmed_approval_without_a_trace_is_skipped():
    hub = merge_hub.MergeHub()
    _approve(hub, "kept")
    hub.calls.clear()

    revocation = Revocation(TARGET, frozenset({"never-posted"}), "reopen:x", unconfirmed=True)
    merge_revocations.write_revocations(hub, [revocation], hub.viewer())

    assert hub.calls == ["comments"] and len(_posted(hub)) == 1
    assert hub.dequeued == []


def test_an_unconfirmed_approval_with_a_trace_is_revoked():
    hub = merge_hub.MergeHub()
    _approve(hub, "posted")

    revocation = Revocation(TARGET, frozenset({"posted"}), "reopen:x", unconfirmed=True)
    merge_revocations.write_revocations(hub, [revocation], hub.viewer())

    assert len(_posted(hub)) == 2 and hub.dequeued == [7]
    assert merge_approval.merge_judgment(merge_approval.merge_rows(hub, 7, hub.viewer()), TARGET) is None


def test_an_unconfirmed_retry_after_the_row_still_dequeues_without_a_new_row():
    """取り消しの行を書いた後にキューから外せなかった打ち直しは、行を足さずに外す。"""
    hub = merge_hub.MergeHub()
    _approve(hub, "posted")
    revocation = Revocation(TARGET, frozenset({"posted"}), "reopen:x", unconfirmed=True)
    merge_revocations.write_revocations(hub, [revocation], hub.viewer())
    hub.dequeued.clear()

    merge_revocations.write_revocations(hub, [revocation], hub.viewer())

    assert len(_posted(hub)) == 2 and hub.dequeued == [7]


def test_each_pr_is_read_once_and_dequeued_in_order():
    hub = merge_hub.MergeHub()
    hub.pulls_of[8] = merge_hub.pull(8)
    second = TARGET._replace(number=8)
    _approve(hub, "a", second)
    _approve(hub, "b", TARGET)
    hub.calls.clear()

    revocations = [
        Revocation(second, frozenset({"a"}), "reopen:a"),
        Revocation(TARGET, frozenset({"b"}), "reopen:b"),
        Revocation(second, frozenset({"a"}), "reopen:a"),
    ]
    merge_revocations.write_revocations(hub, revocations, hub.viewer())

    assert hub.calls == ["comments", "post_comment", "comments", "post_comment", "post_comment"]
    assert hub.dequeued == [8, 7]


def test_rows_are_written_for_every_target_before_another_account_is_reported():
    """別のアカウントの承認があっても、token の利用者の分の行を全部書いてキューから外してから断る。"""
    hub = merge_hub.MergeHub()
    hub.pulls_of[8] = merge_hub.pull(8)
    second = TARGET._replace(number=8)
    hub.account_id, hub.login = 2, "other"
    _approve(hub, "theirs", TARGET)
    hub.account_id, hub.login = 1, "octocat"
    _approve(hub, "mine", second)

    revocations = [Revocation(TARGET, frozenset({"theirs"}), "reopen:a"), Revocation(second, frozenset({"mine"}), "reopen:b")]
    with pytest.raises(TrailError, match="別のアカウント（other）"):
        merge_revocations.write_revocations(hub, revocations, hub.viewer())

    assert len(_posted(hub, 8)) == 2
    assert hub.dequeued == [7, 8]
