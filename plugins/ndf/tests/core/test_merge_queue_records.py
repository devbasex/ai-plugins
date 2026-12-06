"""キューへの追加の記録の種類と、自分で外した記録（#5099 の詳細設計「NDF だけで照らす経路」の記録の部分）。

自己外しの後の打ち直しが再投入の上限に当たらないこと、種類を持たない古い記録は数えること、外した記録が無いときは
`after-earlier-entry` にならないことを、コメントの形から確かめる。
"""

from __future__ import annotations

from typing import Optional, Sequence

import pytest

from ndf.adapters.github import Authored
from ndf.contracts import limits
from ndf.core import merge_approval as ma

WRITER = 11
APPROVAL = 500
AT_A, AT_B = "2026-12-02T01:00:00Z", "2026-12-02T02:00:00Z"
_next = [1000]


def _comment(body: str, writer: int = WRITER, edited: bool = False) -> Authored:
    _next[0] += 1
    return Authored("octocat", "OWNER", body, edited=edited, author_id=writer, comment_id=_next[0], created_at="2026-12-02T00:00:00Z")


def _records(*bodies: str) -> ma.QueueRecords:
    return ma.queue_records_of([_comment(b) for b in bodies], WRITER)


def _self_removed(entry_at: str, reason: str = ma.REMOVED_EARLIER) -> list[str]:
    """自分を外した 1 回分: 結び付け・外した記録・除外の意図・結果の記録。"""
    return [
        ma.render_entry(APPROVAL, 9, "cfg", entry_at),
        ma.render_removal(APPROVAL, entry_at, reason),
        ma.render_intent(entry_at, APPROVAL, ma.REMOVED_EARLIER),
    ]


def _after_removal(reason: str = ma.REMOVED_EARLIER, outcome: str = "removed", result_at: Optional[str] = AT_A) -> ma.QueueRecords:
    first = ma.render_enqueue(APPROVAL, 1, ma.KIND_FIRST)
    comments = [_comment(b) for b in [first, *_self_removed(AT_A, reason)]]
    intent_id = comments[-1].comment_id
    comments.append(_comment(ma.render_result(intent_id, outcome, result_at)))
    return ma.queue_records_of(comments, WRITER)


def test_an_enqueue_record_carries_kind_route_and_method_and_is_read_back():
    body = ma.render_enqueue(APPROVAL, 2, ma.KIND_AFTER_EARLIER, "self", "squash")

    got = _records(body).enqueues[0]

    assert (got.approval, got.turn, got.kind, got.route, got.merge_method) == (APPROVAL, 2, ma.KIND_AFTER_EARLIER, "self", "squash")


def test_an_enqueue_record_without_kind_keeps_the_old_shape():
    body = ma.render_enqueue(APPROVAL, 1)

    assert body == f"{ma.ENQUEUE_MARK}\n## キューへの追加の記録\n\n承認: {APPROVAL}\n順番: 1\n"
    assert _records(body).enqueues[0].kind == ""


def test_a_removal_record_is_read_back_with_its_entry_and_reason():
    got = _records(ma.render_removal(APPROVAL, AT_A, ma.REMOVED_READ_FAILED)).removals

    assert [(r.approval, r.entry_at, r.reason) for r in got] == [(APPROVAL, AT_A, ma.REMOVED_READ_FAILED)]


def test_a_removal_record_of_another_writer_or_an_edited_one_is_not_read():
    body = ma.render_removal(APPROVAL, AT_A, ma.REMOVED_EARLIER)

    assert ma.queue_records_of([_comment(body, writer=99)], WRITER).removals == ()
    assert ma.queue_records_of([_comment(body, edited=True)], WRITER).removals == ()


def _removed(entry_at: str, reason: str = ma.REMOVED_EARLIER, approval: int = APPROVAL, outcome: str = "removed") -> list[Authored]:
    """外した記録・除外の意図・結果の記録（1 回分）のコメント。"""
    removal = _comment(ma.render_removal(approval, entry_at, reason))
    intent = _comment(ma.render_intent(entry_at, approval, reason))
    return [removal, intent, _comment(ma.render_result(intent.comment_id, outcome, entry_at))]


def _total(*groups: list[Authored], also: Sequence[str] = ()) -> int:
    records = ma.queue_records_of([c for g in groups for c in g], WRITER)
    return ma.removal_total(records, APPROVAL, also)


def test_removal_total_counts_removed_items_of_the_same_approval_only():
    assert _total(_removed(AT_A), _removed(AT_B, ma.REMOVED_READ_FAILED), _removed(AT_B, approval=APPROVAL + 1)) == 2


def test_removal_total_counts_one_item_once_across_reasons_and_runs():
    # 外す要求が失敗した read-failed の記録と、同じ項目を外せた earlier-entry の記録は、1 つの項目
    assert _total(_removed(AT_A, ma.REMOVED_READ_FAILED, outcome="failed"), _removed(AT_A)) == 1
    assert _total(_removed(AT_A), _removed(AT_A)) == 1


def test_removal_total_does_not_count_an_item_whose_dequeue_failed_but_counts_the_one_just_removed():
    assert _total(_removed(AT_A, outcome="failed")) == 0
    assert _total(_removed(AT_A, outcome="failed"), also=(AT_A,)) == 1
    assert _total(also=(AT_A, AT_B, AT_A)) == 2  # 同じ実行で外せた項目はすべて数える


def test_counted_enqueues_skips_after_earlier_entry_but_counts_old_records_without_kind():
    records = _records(
        ma.render_enqueue(APPROVAL, 1),  # 種類の無い古い形は数える（安全側）
        ma.render_enqueue(APPROVAL, 2, ma.KIND_AFTER_EARLIER),
        ma.render_enqueue(APPROVAL, 3, ma.KIND_AFTER_EARLIER),
        ma.render_enqueue(APPROVAL, 4, ma.KIND_REQUEUE),
        ma.render_enqueue(APPROVAL + 1, 1, ma.KIND_FIRST),
    )

    assert ma.counted_enqueues(records, APPROVAL) == 2
    assert len(ma.valid_enqueues(records, APPROVAL)) == 4


def test_counted_enqueues_uses_the_valid_enqueue_of_each_turn_once():
    records = _records(ma.render_enqueue(APPROVAL, 1, ma.KIND_FIRST), ma.render_enqueue(APPROVAL, 1, ma.KIND_REQUEUE))

    assert ma.counted_enqueues(records, APPROVAL) == 1


def test_the_first_enqueue_is_first():
    assert ma.enqueue_kind(_records(), APPROVAL, None) == ma.KIND_FIRST


def test_after_a_confirmed_self_removal_the_kind_is_after_earlier_entry():
    assert ma.enqueue_kind(_after_removal(), APPROVAL, None) == ma.KIND_AFTER_EARLIER


def test_without_a_removal_record_an_earlier_enqueue_is_a_requeue():
    # 別の理由で外れた: 結び付けと除外の意図・結果はあるが、外した記録が無い
    first = ma.render_enqueue(APPROVAL, 1, ma.KIND_FIRST)
    comments = [_comment(b) for b in [first, ma.render_entry(APPROVAL, 9, "cfg", AT_A), ma.render_intent(AT_A, APPROVAL, "x")]]
    comments.append(_comment(ma.render_result(comments[-1].comment_id, "removed", AT_A)))

    assert ma.enqueue_kind(ma.queue_records_of(comments, WRITER), APPROVAL, None) == ma.KIND_REQUEUE


def test_a_removal_record_alone_does_not_make_after_earlier_entry():
    # 外した記録の後、外す要求を送る前に中断した: 意図も結果の記録も無い
    first = ma.render_enqueue(APPROVAL, 1, ma.KIND_FIRST)
    records = _records(first, ma.render_entry(APPROVAL, 9, "cfg", AT_A), ma.render_removal(APPROVAL, AT_A, ma.REMOVED_EARLIER))

    assert ma.enqueue_kind(records, APPROVAL, None) == ma.KIND_REQUEUE


@pytest.mark.parametrize("outcome", ["not_queued", "failed", "entry_changed"])
def test_a_result_other_than_removed_is_not_after_earlier_entry(outcome: str):
    assert ma.enqueue_kind(_after_removal(outcome=outcome), APPROVAL, None) == ma.KIND_REQUEUE


def test_an_item_that_is_still_queued_is_not_after_earlier_entry():
    assert ma.enqueue_kind(_after_removal(), APPROVAL, AT_A) == ma.KIND_REQUEUE


def test_a_removal_for_another_entry_than_the_latest_binding_is_a_requeue():
    first = ma.render_enqueue(APPROVAL, 1, ma.KIND_FIRST)
    comments = [_comment(b) for b in [first, *_self_removed(AT_A)]]
    comments.append(_comment(ma.render_result(comments[-1].comment_id, "removed", AT_A)))
    comments.append(_comment(ma.render_entry(APPROVAL, 9, "cfg", AT_B)))  # その後に入れ直した項目への結び付け

    assert ma.enqueue_kind(ma.queue_records_of(comments, WRITER), APPROVAL, None) == ma.KIND_REQUEUE


def test_a_read_failed_removal_is_a_requeue():
    assert ma.enqueue_kind(_after_removal(reason=ma.REMOVED_READ_FAILED), APPROVAL, None) == ma.KIND_REQUEUE


def test_the_retry_after_a_self_removal_does_not_hit_the_requeue_limit():
    # 3 回の自己外しの後の入れ直しでも、上限（1 + requeue）に数える追加は 1 回のまま
    bodies = [ma.render_enqueue(APPROVAL, 1, ma.KIND_FIRST)] + [ma.render_enqueue(APPROVAL, n, ma.KIND_AFTER_EARLIER) for n in (2, 3, 4)]
    records = _records(*bodies)

    assert ma.counted_enqueues(records, APPROVAL) < 1 + limits.value("release.dispatch-retry", "requeue")


def test_the_self_removal_limit_is_a_setting_of_three():
    assert limits.value("release.dispatch-retry", "earlier_removals") == 3


def test_a_self_removal_already_used_by_a_later_enqueue_is_not_counted_again():
    # 自己外しの後の入れ直しの記録があり、結び付けを書けずに外れた: 次の打ち直しは通常の再投入
    records = _after_removal()
    comments = [ma.render_enqueue(APPROVAL, 2, ma.KIND_AFTER_EARLIER)]
    later = ma.queue_records_of([_comment(b) for b in comments], WRITER)
    merged = ma.QueueRecords(*(a + b for a, b in zip(records, later)))

    assert ma.enqueue_kind(merged, APPROVAL, None) == ma.KIND_REQUEUE


def test_an_intent_with_another_reason_is_not_linked_to_the_self_removal():
    # 別の実行が待ち期限で同じ項目を外した: 外した記録はあるが、意図の理由が自己外しでない
    first = ma.render_enqueue(APPROVAL, 1, ma.KIND_FIRST)
    comments = [
        _comment(b) for b in [first, ma.render_entry(APPROVAL, 9, "cfg", AT_A), ma.render_removal(APPROVAL, AT_A, ma.REMOVED_EARLIER)]
    ]
    comments.append(_comment(ma.render_intent(AT_A, APPROVAL, "待ち期限")))
    comments.append(_comment(ma.render_result(comments[-1].comment_id, "removed", AT_A)))

    assert ma.enqueue_kind(ma.queue_records_of(comments, WRITER), APPROVAL, None) == ma.KIND_REQUEUE


def test_a_successful_intent_is_linked_even_when_a_later_run_wrote_its_removal_record_after_it():
    # 二つの実行が同じ項目の外した記録を書き、先の実行の意図（removed）が後の外した記録より前にある
    first = ma.render_enqueue(APPROVAL, 1, ma.KIND_FIRST)
    bodies = [first, ma.render_entry(APPROVAL, 9, "cfg", AT_A), ma.render_removal(APPROVAL, AT_A, ma.REMOVED_EARLIER)]
    comments = [_comment(b) for b in bodies]
    comments.append(_comment(ma.render_intent(AT_A, APPROVAL, ma.REMOVED_EARLIER)))
    comments.append(_comment(ma.render_result(comments[-1].comment_id, "removed", AT_A)))
    comments.append(_comment(ma.render_removal(APPROVAL, AT_A, ma.REMOVED_EARLIER)))
    comments.append(_comment(ma.render_intent(AT_A, APPROVAL, ma.REMOVED_EARLIER)))
    comments.append(_comment(ma.render_result(comments[-1].comment_id, "not_queued", None)))

    assert ma.enqueue_kind(ma.queue_records_of(comments, WRITER), APPROVAL, None) == ma.KIND_AFTER_EARLIER


def test_a_self_removal_whose_removal_record_was_not_written_is_still_after_earlier_entry():
    """外した記録だけを書けなかった自己外しも、同じ承認・追加時刻・理由の除外の意図と `removed` の結果で裏付けられれば、通常の再投入にしない。"""
    first = ma.render_enqueue(APPROVAL, 1, ma.KIND_FIRST)
    comments = [
        _comment(b) for b in [first, ma.render_entry(APPROVAL, 9, "cfg", AT_A), ma.render_intent(AT_A, APPROVAL, ma.REMOVED_EARLIER)]
    ]
    comments.append(_comment(ma.render_result(comments[-1].comment_id, "removed", AT_A)))

    assert ma.enqueue_kind(ma.queue_records_of(comments, WRITER), APPROVAL, None) == ma.KIND_AFTER_EARLIER


def test_an_earlier_entry_intent_of_another_approval_does_not_restore_a_self_removal():
    first = ma.render_enqueue(APPROVAL, 1, ma.KIND_FIRST)
    intent = ma.render_intent(AT_A, APPROVAL + 1, ma.REMOVED_EARLIER)
    comments = [_comment(b) for b in [first, ma.render_entry(APPROVAL, 9, "cfg", AT_A), intent]]
    comments.append(_comment(ma.render_result(comments[-1].comment_id, "removed", AT_A)))

    assert ma.enqueue_kind(ma.queue_records_of(comments, WRITER), APPROVAL, None) == ma.KIND_REQUEUE
