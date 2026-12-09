"""通常のマージの送信と突き合わせの記録（#4990 の Task 6。受け入れ条件 8）: 書式の読み書きと、もう一度実行したときの記録の選び方。

コメントの一覧と編集の情報だけを入力にする。取り消しの判定と組み合わせるテストだけ偽の GitHub を使う。
"""

from __future__ import annotations

import pytest

from ndf import ci_queue_merged
from ndf.adapters.github import Authored, Viewer
from ndf.core import merge_approval, release_approval

import merge_hub

from .test_ci_cli_queue_merged import _plain, _revoke


_ME = Viewer("ndf", 11)
_BINDING = ci_queue_merged.PlainBinding(100, 90, "c1", "squash", "main", merge_hub.HEAD)
_MERGED_AT = "2026-11-30T00:00:10Z"
_BEFORE, _SAME_SECOND, _AFTER = "2026-11-30T00:00:09Z", _MERGED_AT, "2026-11-30T00:00:11Z"
# 秒未満・別のタイムゾーンの境界（マージの時刻 `_MERGED_AT` と比べて前・同じ時刻・後）
_SUBSECOND_BEFORE, _SUBSECOND_AFTER = "2026-11-30T00:00:09.5Z", "2026-11-30T00:00:10.5Z"
_ZONED_BEFORE, _ZONED_SAME, _ZONED_AFTER = "2026-11-30T09:00:09+09:00", "2026-11-30T09:00:10+09:00", "2026-11-30T09:00:11+09:00"


def _comment(comment_id: int, body: str, *, author_id: int = _ME.account_id, edited: bool = False, created_at: str = _BEFORE) -> Authored:
    return Authored(
        "ndf", "OWNER", body, edited=edited, author_id=author_id, comment_id=comment_id, created_at=created_at, node_id=f"IC_{comment_id}"
    )


def _sent(comment_id: int, binding: object = _BINDING, **kw: object) -> Authored:
    return _comment(comment_id, ci_queue_merged.render_send(binding), **kw)


def _checked(
    comment_id: int,
    outputs: dict | None = None,
    *,
    binding: object = _BINDING,
    sha: str = merge_hub.MERGE_SHA,
    attributed: bool = True,
    revoked_by: tuple[int, ...] = (),
    **kw: object,
) -> Authored:
    found = ci_queue_merged.PlainFound(outputs or {}, [], revoked_by)
    return _comment(comment_id, ci_queue_merged.render_check(binding, sha, found, None, attributed), **kw)


def _read(*comments: Authored, edited: object = None) -> object:
    """`edited` を渡さなければ、REST で編集されていないコメントを、GraphQL でも編集されていないと読めたものとする。"""
    flags = edited if edited is not None else {c.comment_id: False for c in comments if not c.edited}
    return ci_queue_merged.plain_records(comments, _ME, flags)


def test_4990_a_written_record_reads_back_as_the_same_values() -> None:
    """書いた本文を読み直すと同じ値になる。違いが無い突き合わせの記録は、空の `outputs` になる。"""
    outputs = {"base_drift": "drift", "config_drift": "unknown", "approval_revoked": True, "stale_base": True}
    found = ci_queue_merged.PlainFound(outputs, ["注意"], (7, 8))
    body = ci_queue_merged.render_check(_BINDING, merge_hub.MERGE_SHA, found, 1, False)
    got = _read(_sent(1), _comment(2, body), _checked(3))
    assert got.sends == (ci_queue_merged.PlainSend(1, _BEFORE, _BINDING),)
    assert got.checks == (
        ci_queue_merged.PlainCheck(2, _BINDING, merge_hub.MERGE_SHA, outputs, (7, 8), 1, False),
        ci_queue_merged.PlainCheck(3, _BINDING, merge_hub.MERGE_SHA, {}, (), None, True),
    )
    assert got.edited_checks == 0


def test_4990_only_unedited_records_of_the_running_account_are_values() -> None:
    """別のアカウント・編集された記録・承認の証跡のマーカーを含む本文・壊れた本文は数えない。編集された突き合わせの記録は数だけ持つ。"""
    trail = ci_queue_merged.render_send(_BINDING) + f"{release_approval.TRAIL_MARK}\n"
    broken = ci_queue_merged.render_send(_BINDING).replace("承認:", "承認？")
    got = _read(
        _sent(1, author_id=12),
        _sent(2, edited=True),
        _comment(3, trail),
        _comment(4, broken),
        _checked(5, author_id=12),
        _checked(6, author_id=12, edited=True),
        _checked(7, edited=True),
        _comment(
            8,
            ci_queue_merged.render_check(_BINDING, merge_hub.MERGE_SHA, ci_queue_merged.PlainFound({}, [], ()), None).replace(
                "違い無し", "{"
            ),
        ),
    )
    assert got == ci_queue_merged.PlainRecords((), (), 1)
    assert ci_queue_merged.plain_records([_sent(1, author_id=0)], Viewer("", 0), {1: False}) == ci_queue_merged.PlainRecords((), (), 0)


def test_4990_a_record_edited_in_the_second_it_was_written_is_not_a_value() -> None:
    """REST の時刻では見分けられない作成と同じ秒の編集も、GraphQL の編集の情報で編集されたと分かれば値に使わず `edited_checks` に数える。
    編集の情報が返らなかった記録は、編集されたとは言えないので `unconfirmed_checks`・`unconfirmed_sends` に分けて持ち、値には使わない。"""
    edits = [
        {"comment_id": 1, "last_edited_at": None, "includes_created_edit": False},
        {"comment_id": 2, "last_edited_at": _BEFORE, "includes_created_edit": False},
        {"comment_id": 3, "last_edited_at": None, "includes_created_edit": True},
    ]
    flags = ci_queue_merged.edit_flags(edits)
    assert flags == {1: False, 2: True, 3: True}
    got = _read(_sent(1), _checked(2, {"approval_revoked": True}), _checked(3), _checked(4), _sent(5), edited=flags)
    assert got == ci_queue_merged.PlainRecords(
        (ci_queue_merged.PlainSend(1, _BEFORE, _BINDING),),
        (),
        2,
        (ci_queue_merged.Unconfirmed(4, _BEFORE),),
        (ci_queue_merged.Unconfirmed(5, _BEFORE),),
    )
    assert ci_queue_merged.pick_check(got, _BINDING, merge_hub.MERGE_SHA) is None


def test_4990_an_unconfirmed_check_record_holds_back_only_when_it_can_change_the_first_record() -> None:
    """編集の有無が分からない突き合わせの記録は、選んだ最初の記録より前に書かれたときだけ確定値を保留させる。後から書かれた記録の欠けでは、
    初回の確定値をそのまま返す。"""
    records = _read(_checked(2), _checked(1), _checked(3), edited={2: False})
    chosen = ci_queue_merged.pick_check(records, _BINDING, merge_hub.MERGE_SHA)
    assert chosen.comment_id == 2
    assert ci_queue_merged.check_unsettled(records, chosen)
    later_only = _read(_checked(2), _checked(3), edited={2: False})
    assert not ci_queue_merged.check_unsettled(later_only, ci_queue_merged.pick_check(later_only, _BINDING, merge_hub.MERGE_SHA))
    assert ci_queue_merged.check_unsettled(_read(_checked(3), edited={}), None)
    assert not ci_queue_merged.check_unsettled(_read(_checked(3)), None)


def test_4990_an_unconfirmed_later_record_keeps_the_value_and_flags_the_later_notices() -> None:
    """最初の記録より後の未確認の記録は、返す値を変えない。ただし、後の記録に頼る知らせ（取り消しの確認・主体の確認）が欠けうることを示す。"""
    first = _checked(2, {"approval_revoked": "unknown"}, attributed=False)
    later = _checked(3, {"approval_revoked": True})
    records = _read(first, later, edited={2: False})
    chosen = ci_queue_merged.pick_check(records, _BINDING, merge_hub.MERGE_SHA)
    assert (chosen.comment_id, chosen.outputs) == (2, {"approval_revoked": "unknown"})
    assert not ci_queue_merged.check_unsettled(records, chosen)
    assert ci_queue_merged.later_unsettled(records, chosen)
    assert ci_queue_merged.later_confirmed(records, _BINDING, merge_hub.MERGE_SHA, chosen) == {}
    assert not ci_queue_merged.attributed_check(records, _BINDING, merge_hub.MERGE_SHA)
    confirmed = _read(first, later)
    assert not ci_queue_merged.later_unsettled(confirmed, ci_queue_merged.pick_check(confirmed, _BINDING, merge_hub.MERGE_SHA))


@pytest.mark.parametrize(
    ("created_at", "merged_at", "unsettled"),
    [
        (_BEFORE, _MERGED_AT, True),
        (_SUBSECOND_BEFORE, _MERGED_AT, True),
        (_ZONED_BEFORE, _MERGED_AT, True),
        (_SAME_SECOND, _MERGED_AT, True),
        (_ZONED_SAME, _MERGED_AT, True),
        ("", _MERGED_AT, True),
        ("not-a-time", _MERGED_AT, True),
        (_BEFORE, "not-a-time", True),
        (_AFTER, None, True),
        (_AFTER, _MERGED_AT, False),
        (_SUBSECOND_AFTER, _MERGED_AT, False),
        (_ZONED_AFTER, _MERGED_AT, False),
    ],
)
def test_4990_an_unconfirmed_send_record_holds_back_only_when_it_can_be_evidence(created_at, merged_at, unsettled) -> None:
    """編集の有無が分からない送信の記録は、マージより後と確かめられないときだけ保留させる。マージより後の記録だけなら、送信の記録が無いときと同じ。"""
    records = _read(_sent(5, created_at=created_at), edited={})
    assert ci_queue_merged.send_unsettled(records, merged_at) is unsettled


def test_4990_only_record_candidates_are_sent_to_the_edit_lookup() -> None:
    """編集の情報を読むのは、実行アカウントが書き、REST で編集されていない記録のコメントだけ。記録が無ければ照会しない。"""
    trail = ci_queue_merged.render_send(_BINDING) + f"{release_approval.TRAIL_MARK}\n"
    comments = [
        _sent(1),
        _checked(2),
        _sent(3, author_id=12),
        _checked(4, edited=True),
        _comment(5, trail),
        _comment(6, "ただのコメント"),
        _sent(7)._replace(node_id=""),
    ]
    assert ci_queue_merged.edit_targets(comments, _ME) == [{"node_id": "IC_1"}, {"node_id": "IC_2"}]
    assert ci_queue_merged.edit_targets([_comment(6, "ただのコメント")], _ME) == []


def test_4990_before_sending_only_send_records_of_the_same_six_values_are_looked_up() -> None:
    """送る前は、今回と 6 つの値が同じ送信の記録だけを照会する。突き合わせの記録と別の承認の送信の記録は照会しない。"""
    comments = [_sent(1), _checked(2), _sent(3, _BINDING._replace(approval=101)), _sent(4, _BINDING._replace(method="merge"))]
    assert ci_queue_merged.edit_targets(comments, _ME, _BINDING) == [{"node_id": "IC_1"}]
    assert ci_queue_merged.edit_targets(comments[1:], _ME, _BINDING) == []


def test_4990_the_records_are_not_read_as_queue_records_or_approvals() -> None:
    """通常のマージの記録は、キューの記録にも承認の証跡にも数えない。"""
    comments = [_sent(1), _checked(2)]
    assert merge_approval.queue_records_of(comments, _ME.account_id) == merge_approval.QueueRecords()
    assert all(release_approval.TRAIL_MARK not in c.body and merge_approval.MERGE_MARK not in c.body for c in comments)


def test_4990_the_same_send_record_is_reused_only_for_the_same_six_values() -> None:
    """同じ 6 つの値の送信の記録は使い回し、どれか 1 つでも違えば使わない。"""
    records = _read(_sent(1), _sent(2))
    assert ci_queue_merged.reusable_send(records, _BINDING).comment_id == 2
    for field, value in (
        ("approval", 101),
        ("presentation", 91),
        ("config", "c2"),
        ("method", "merge"),
        ("base", "develop"),
        ("head", "e" * 40),
    ):
        assert ci_queue_merged.reusable_send(records, _BINDING._replace(**{field: value})) is None, field


def test_4990_the_check_record_is_chosen_by_the_merge_commit_and_the_first_one_wins() -> None:
    """時刻を使わず、マージのコミットが一致する最初の記録を選ぶ。後から主体を確定した記録が書かれても返す値は変えない。"""
    records = _read(
        _checked(1, sha="e" * 40),
        _checked(3, {}, created_at=_AFTER),
        _checked(2, {"approval_revoked": "unknown"}, attributed=False, created_at=_AFTER),
    )
    chosen = ci_queue_merged.pick_check(records, _BINDING, merge_hub.MERGE_SHA)
    assert (chosen.comment_id, chosen.outputs, chosen.attributed) == (2, {"approval_revoked": "unknown"}, False)
    assert ci_queue_merged.attributed_check(records, _BINDING, merge_hub.MERGE_SHA)
    assert ci_queue_merged.pick_check(records, _BINDING, "f" * 40) is None
    assert not ci_queue_merged.attributed_check(records, _BINDING, "f" * 40)
    assert not ci_queue_merged.attributed_check(_read(_checked(1, attributed=False)), _BINDING, merge_hub.MERGE_SHA)


def test_4990_a_rerun_without_the_method_matches_the_other_five_values() -> None:
    """方式が空の値（もう一度の実行）は残りの 5 つで照らし、方式があれば 6 つで照らす。"""
    records = _read(_sent(1), _checked(2))
    rerun = _BINDING._replace(method="")
    assert ci_queue_merged.pick_check(records, rerun, merge_hub.MERGE_SHA).comment_id == 2
    assert ci_queue_merged.pick_send(records, rerun, _MERGED_AT)[0].binding.method == "squash"
    other = _BINDING._replace(method="merge")
    assert ci_queue_merged.pick_check(records, other, merge_hub.MERGE_SHA) is None
    assert ci_queue_merged.pick_send(records, other, _MERGED_AT) == (None, 0)
    assert ci_queue_merged.pick_check(records, rerun._replace(approval=101), merge_hub.MERGE_SHA) is None
    assert ci_queue_merged.pick_send(records, rerun._replace(head="e" * 40), _MERGED_AT) == (None, 0)


@pytest.mark.parametrize("created_at", [_BEFORE, _SUBSECOND_BEFORE, _ZONED_BEFORE])
def test_4990_the_newest_send_record_before_the_merge_is_the_anchor(created_at) -> None:
    """マージより前の送信の記録の最も新しいものと、その ID。マージの後に書かれた記録は使わない。"""
    records = _read(_sent(1), _sent(2, created_at=created_at), _sent(3, created_at=_SAME_SECOND), _sent(4, created_at=_AFTER))
    chosen, anchor = ci_queue_merged.pick_send(records, _BINDING, _MERGED_AT)
    assert (chosen.comment_id, anchor) == (2, 2)


@pytest.mark.parametrize(
    ("created_at", "merged_at"),
    [
        (_SAME_SECOND, _MERGED_AT),
        (_ZONED_SAME, _MERGED_AT),
        (_BEFORE, None),
        (_AFTER, None),
        (_BEFORE, "not-a-time"),
        ("", _MERGED_AT),
        ("not-a-time", _MERGED_AT),
    ],
)
def test_4990_a_send_record_of_unknown_order_is_evidence_without_an_anchor(created_at, merged_at) -> None:
    """同じ秒・時刻を読めない記録しか無ければ、経路の証拠には使い、そのうち最も新しいものを選んで `anchor` は 0。"""
    chosen, anchor = ci_queue_merged.pick_send(_read(_sent(4, created_at=""), _sent(5, created_at=created_at)), _BINDING, merged_at)
    assert (chosen.comment_id, anchor) == (5, 0)


@pytest.mark.parametrize("created_at", [_AFTER, _SUBSECOND_AFTER, _ZONED_AFTER])
def test_4990_a_send_record_written_after_the_merge_is_no_evidence(created_at) -> None:
    """マージより後の送信の記録しか無ければ、経路の証拠に使わない。"""
    assert ci_queue_merged.pick_send(_read(_sent(5, created_at=created_at)), _BINDING, _MERGED_AT) == (None, 0)


def test_4990_a_rejection_after_the_merge_is_not_taken_in_by_a_late_send_record(monkeypatch) -> None:
    """マージの後に別の実行が書いた送信の記録を `anchor` にせず、マージの後の却下を取り消しにしない。"""
    hub, w, binding, bound, section = _plain(monkeypatch)
    before = _comment(
        int(bound[5]) + 1, ci_queue_merged.render_send(binding), author_id=w.viewer.account_id, created_at=merge_hub.iso(hub.now - 50)
    )
    hub.pulls_of[7] = hub.pulls_of[7]._replace(merged=False, state="open")
    hub.now += 50
    rejected = _revoke(hub, section, bound)
    hub.pulls_of[7] = hub.pulls_of[7]._replace(merged=True, state="closed")
    late = _comment(rejected + 1, ci_queue_merged.render_send(binding), author_id=w.viewer.account_id, created_at=merge_hub.iso(hub.now))
    records = ci_queue_merged.plain_records([before, late], w.viewer, {before.comment_id: False, late.comment_id: False})
    _, anchor = ci_queue_merged.pick_send(records, binding, hub.merged_at[7])
    assert anchor == before.comment_id
    assert ci_queue_merged.revoked_before(w, hub.merged_at[7], hub.comments(7), anchor) != "yes"


def test_4990_unconfirmed_send_records_that_can_replace_the_anchor_are_chosen_by_time_and_id() -> None:
    """`anchor` の代わりになりうるのは、マージより前と確かめられ、今の `anchor` より新しい未確認の送信の記録。別の承認の値が書かれていても、
    本文は確かめていないので除かない。"""
    records = _read(_sent(3, created_at=_SAME_SECOND), _sent(4), _sent(6, _BINDING._replace(approval=101)), edited={3: False})
    chosen, anchor = ci_queue_merged.pick_send(records, _BINDING, _MERGED_AT)
    assert (chosen.comment_id, anchor) == (3, 0)
    assert ci_queue_merged.anchor_candidates(records, _MERGED_AT, anchor) == (4, 6)
    older = _read(_sent(1), _sent(2), edited={2: False})
    assert ci_queue_merged.pick_send(older, _BINDING, _MERGED_AT)[1] == 2
    assert ci_queue_merged.anchor_candidates(older, _MERGED_AT, 2) == ()
    for created_at in (_SAME_SECOND, _ZONED_SAME, _AFTER, _SUBSECOND_AFTER, "", "not-a-time"):
        assert ci_queue_merged.anchor_candidates(_read(_sent(5, created_at=created_at), edited={}), _MERGED_AT, 0) == (), created_at
    for created_at in (_SUBSECOND_BEFORE, _ZONED_BEFORE):
        assert ci_queue_merged.anchor_candidates(_read(_sent(5, created_at=created_at), edited={}), _MERGED_AT, 0) == (5,), created_at
    for merged_at in (None, "not-a-time"):
        assert ci_queue_merged.anchor_candidates(_read(_sent(5), edited={}), merged_at, 0) == (), merged_at


def test_4990_an_unconfirmed_send_record_holds_back_only_when_it_changes_the_revocation(monkeypatch) -> None:
    """未確認の送信の記録を `anchor` に採ると取り消しの判定が変わるときだけ保留する。同じ PR に残った別の承認の送信の記録が未確認でも、
    却下を挟まず判定が変わらなければ保留しない。"""
    hub, w, binding, bound, section = _plain(monkeypatch)
    mine = w.viewer.account_id
    early = merge_hub.iso(hub.now - 50)
    before = _comment(int(bound[5]) + 1, ci_queue_merged.render_send(binding), author_id=mine, created_at=early)
    other = _comment(int(bound[5]) + 2, ci_queue_merged.render_send(binding._replace(approval=1)), author_id=mine, created_at=early)
    records = ci_queue_merged.plain_records([before, other], w.viewer, {before.comment_id: False})
    _, anchor = ci_queue_merged.pick_send(records, binding, hub.merged_at[7])
    assert anchor == before.comment_id and ci_queue_merged.anchor_candidates(records, hub.merged_at[7], anchor) == (other.comment_id,)
    assert not ci_queue_merged.anchor_unsettled(w, records, hub.merged_at[7], hub.comments(7), anchor)

    hub.pulls_of[7] = hub.pulls_of[7]._replace(merged=False, state="open")
    hub.now += 50
    rejected = _revoke(hub, section, bound)
    hub.pulls_of[7] = hub.pulls_of[7]._replace(merged=True, state="closed")
    late = _comment(rejected + 1, ci_queue_merged.render_send(binding), author_id=mine, created_at=early)
    records = ci_queue_merged.plain_records([before, late], w.viewer, {before.comment_id: False})
    assert ci_queue_merged.anchor_unsettled(w, records, hub.merged_at[7], hub.comments(7), anchor)


def test_4990_candidates_that_keep_the_same_comments_are_not_judged_again(monkeypatch) -> None:
    """候補を `anchor` に採っても判定に使うコメントの範囲が変わらなければ、取り消しを判定し直さない。判定済みの値を渡せば、今の `anchor`
    の判定もし直さず、範囲の変わる候補だけを判定する。"""
    hub, w, binding, bound, _ = _plain(monkeypatch)
    mine, early = w.viewer.account_id, merge_hub.iso(hub.now - 50)
    before = _comment(int(bound[5]) + 1, ci_queue_merged.render_send(binding), author_id=mine, created_at=early)
    other = _comment(int(bound[5]) + 2, ci_queue_merged.render_send(binding._replace(approval=1)), author_id=mine, created_at=early)
    records = ci_queue_merged.plain_records([before, other], w.viewer, {before.comment_id: False})
    real, calls = ci_queue_merged.revocation, []

    def counted(*args, **kwargs):  # type: ignore[no-untyped-def]
        calls.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(ci_queue_merged, "revocation", counted)
    merged_at = hub.merged_at[7]
    assert not ci_queue_merged.anchor_unsettled(w, records, merged_at, hub.comments(7), before.comment_id)
    assert calls == []
    seen = [*hub.comments(7), before, other]
    now = real(w, merged_at, seen, before.comment_id)
    assert not ci_queue_merged.anchor_unsettled(w, records, merged_at, seen, before.comment_id, now)
    assert len(calls) == 1


def test_4990_a_held_merge_record_counts_only_for_the_actor() -> None:
    """判定を保留したマージの記録は、突き合わせの記録のマーカーと「違い:」を持たず、返す値の選択と後の違いの知らせに使わない。
    主体の確認にだけ数え、編集の有無を確かめられなければ数えない。"""
    body = ci_queue_merged.render_held(_BINDING, merge_hub.MERGE_SHA, 1)
    assert merge_approval.PLAIN_CHECK_MARK not in body and "違い:" not in body
    records = _read(_comment(1, body))
    assert records.checks == () and records.held == (ci_queue_merged.PlainHeld(1, _BINDING, merge_hub.MERGE_SHA),)
    assert ci_queue_merged.pick_check(records, _BINDING, merge_hub.MERGE_SHA) is None
    assert ci_queue_merged.attributed_check(records, _BINDING, merge_hub.MERGE_SHA)
    assert not ci_queue_merged.attributed_check(_read(_comment(1, body), edited={}), _BINDING, merge_hub.MERGE_SHA)
    settled = _read(_comment(1, body), _checked(2, attributed=False))
    chosen = ci_queue_merged.pick_check(settled, _BINDING, merge_hub.MERGE_SHA)
    assert chosen.comment_id == 2 and ci_queue_merged.later_confirmed(settled, _BINDING, merge_hub.MERGE_SHA, chosen) == {}


def test_4990_differences_confirmed_by_later_records_are_collected_with_their_types() -> None:
    """返す記録で `unknown` か違い無しの項目のうち、後の記録が確かめた違いを、同じ型で古い順に集める。"""
    records = _read(
        _checked(1, {"approval_revoked": "unknown", "base_drift": "drift"}, attributed=False),
        _checked(2, {"approval_revoked": True, "base_drift": "unknown", "stale_base": "unknown"}),
        _checked(3, {"config_drift": "drift"}),
    )
    chosen = ci_queue_merged.pick_check(records, _BINDING, merge_hub.MERGE_SHA)
    later = ci_queue_merged.later_confirmed(records, _BINDING, merge_hub.MERGE_SHA, chosen)
    assert later == {"approval_revoked": True, "config_drift": "drift"} and later["approval_revoked"] is True
    assert chosen.outputs["approval_revoked"] == "unknown"


def test_4990_later_records_without_a_difference_or_of_another_merge_add_nothing() -> None:
    """後の記録が無い・違い無しか `unknown`・別の承認か別のマージのコミット・編集された記録なら、何も載せない。"""
    first = _checked(2, {"approval_revoked": "unknown"})
    chosen = _read(first).checks[0]
    differing = {"approval_revoked": True}
    others = (
        [],
        [_checked(3, {}), _checked(4, {"config_drift": "unknown"})],
        [_checked(1, differing, sha="e" * 40), _checked(3, differing, sha="e" * 40)],
        [_checked(3, differing, binding=_BINDING._replace(approval=101))],
        [_checked(3, differing, edited=True)],
    )
    for after in others:
        assert ci_queue_merged.later_confirmed(_read(first, *after), _BINDING, merge_hub.MERGE_SHA, chosen) == {}


def test_4990_a_stored_judgment_is_restored_for_the_same_command() -> None:
    """受け入れ条件 8: 保存した突き合わせの判定は、同じ承認でもう一度実行する（方式を渡さない）と、記録を読み直して同じ値に戻る。
    CLI で保存値を返すことは、マージ済みの PR への再実行をつなぐ Task 8 で確かめる。"""
    stored = {"base_drift": "drift", "config_drift": "unknown", "approval_revoked": True, "stale_base": True}
    found = ci_queue_merged.PlainFound(stored, [], (7,))
    body = ci_queue_merged.render_check(_BINDING, merge_hub.MERGE_SHA, found, 1, False)
    rerun = _BINDING._replace(method="")
    chosen = ci_queue_merged.pick_check(_read(_sent(1), _comment(2, body), _checked(3)), rerun, merge_hub.MERGE_SHA)
    assert (chosen.comment_id, chosen.outputs, chosen.revoked_by, chosen.send_id, chosen.attributed) == (2, stored, (7,), 1, False)
    assert chosen.outputs["approval_revoked"] is True
    assert ci_queue_merged.pick_check(_read(_sent(1)), rerun, merge_hub.MERGE_SHA) is None
