"""通常のマージの送信と突き合わせの記録（#4990 の Task 6。受け入れ条件 8）: 書式の読み書きと、もう一度実行したときの記録の選び方。

コメントの一覧だけを入力にする。取り消しの判定と組み合わせるテストと、`ndf ci merge` から通すテストだけ偽の GitHub を使う。
"""

from __future__ import annotations

import pytest

from ndf import ci_queue_merged
from ndf.adapters.github import Authored, Viewer
from ndf.core import merge_approval, release_approval

import merge_hub

from .test_ci_cli_queue_merged import _cmd, _plain, _revoke
from .test_ci_cli_target import _bound, _bound_hub, _section
from .test_ci_cli_target import _run as _run_cli


_ME = Viewer("ndf", 11)
_BINDING = ci_queue_merged.PlainBinding(100, 90, "c1", "squash", "main", merge_hub.HEAD)
_MERGED_AT = "2026-11-30T00:00:10Z"
_BEFORE, _SAME_SECOND, _AFTER = "2026-11-30T00:00:09Z", _MERGED_AT, "2026-11-30T00:00:11Z"


def _comment(comment_id: int, body: str, *, author_id: int = _ME.account_id, edited: bool = False, created_at: str = _BEFORE) -> Authored:
    return Authored("ndf", "OWNER", body, edited=edited, author_id=author_id, comment_id=comment_id, created_at=created_at)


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


def _read(*comments: Authored) -> object:
    return ci_queue_merged.plain_records(comments, _ME)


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
    assert ci_queue_merged.plain_records([_sent(1, author_id=0)], Viewer("", 0)) == ci_queue_merged.PlainRecords((), (), 0)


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


def test_4990_the_newest_send_record_before_the_merge_is_the_anchor() -> None:
    """マージより前の送信の記録の最も新しいものと、その ID。マージの後に書かれた記録は使わない。"""
    records = _read(_sent(1), _sent(2), _sent(3, created_at=_SAME_SECOND), _sent(4, created_at=_AFTER))
    chosen, anchor = ci_queue_merged.pick_send(records, _BINDING, _MERGED_AT)
    assert (chosen.comment_id, anchor) == (2, 2)


@pytest.mark.parametrize(("created_at", "merged_at"), [(_SAME_SECOND, _MERGED_AT), (_BEFORE, None), ("", _MERGED_AT)])
def test_4990_a_send_record_of_unknown_order_is_evidence_without_an_anchor(created_at, merged_at) -> None:
    """同じ秒・時刻を読めない記録しか無ければ、経路の証拠には使い、`anchor` は 0。"""
    chosen, anchor = ci_queue_merged.pick_send(_read(_sent(5, created_at=created_at)), _BINDING, merged_at)
    assert (chosen.comment_id, anchor) == (5, 0)


def test_4990_a_send_record_written_after_the_merge_is_no_evidence() -> None:
    """マージより後の送信の記録しか無ければ、経路の証拠に使わない。"""
    assert ci_queue_merged.pick_send(_read(_sent(5, created_at=_AFTER)), _BINDING, _MERGED_AT) == (None, 0)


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
    records = ci_queue_merged.plain_records([before, late], w.viewer)
    _, anchor = ci_queue_merged.pick_send(records, binding, hub.merged_at[7])
    assert anchor == before.comment_id
    assert ci_queue_merged.revoked_before(w, hub.merged_at[7], hub.comments(7), anchor) != "yes"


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


@pytest.mark.parametrize("method", ["direct", "strict"])
def test_4990_the_same_command_on_a_merged_pull_sends_no_merge_request(monkeypatch, capsys, last_result, method) -> None:
    """受け入れ条件 8: 通常のマージの記録が付いたマージ済みの PR へ同じコマンドを実行すると、要求を送らずに成功で返る。"""
    section = _section(method=method)
    hub = _bound_hub(monkeypatch, section)
    bound = _bound(hub, section)
    binding = ci_queue_merged.PlainBinding(int(bound[5]), int(bound[3]), "c1", "merge", "main", merge_hub.HEAD)
    found_nothing = ci_queue_merged.PlainFound({}, [], ())
    for body in (ci_queue_merged.render_send(binding), ci_queue_merged.render_check(binding, merge_hub.MERGE_SHA, found_nothing, None)):
        hub.comments_of[7].append(_comment(int(bound[5]) + len(hub.comments_of[7]) + 1, body, author_id=hub.viewer().account_id))
    hub.pulls_of[7] = hub.pulls_of[7]._replace(merged=True, state="closed", merge_sha=merge_hub.MERGE_SHA)
    found = _run_cli(_cmd(bound), capsys, last_result)
    assert found["status"] == "ok" and found["metrics"] == {"merge": "already"} and "マージ済み" in found["summary"]
    assert hub.merged == []
