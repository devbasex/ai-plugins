"""キューの検査（`ndf ci queue-check`）: キューのグループのコミットを、項目に結び付いた承認と設定のバージョンに照らす（#4795）。"""

from __future__ import annotations

import pytest

from ndf import ci_cli
from ndf.contracts import causes

import merge_hub

from .test_ci_cli_target import _bound, _bound_hub, _marks, _queued_and_bound, _section, trail_publisher


def _queue_check(hub: merge_hub.MergeHub, base_oid: str = "c1", group_oid: str = "c1") -> int:
    hub.head_files.update({"1" * 40: ("{}", group_oid), "2" * 40: ("{}", base_oid)})
    ref = f"refs/heads/gh-readonly-queue/main/pr-7-{merge_hub.HEAD}"
    return ci_cli.main(["queue-check", "--repo", merge_hub.REPO, "--group-head", "1" * 40, "--group-base", "2" * 40, "--head-ref", ref])


def test_4795_the_queue_check_passes_a_bound_entry_with_the_approved_config(monkeypatch, capsys, last_result) -> None:
    hub, _ = _queued_and_bound(monkeypatch)
    assert _queue_check(hub) == 0


def test_4795_the_queue_check_ignores_a_forged_binding_by_a_writer_without_write_access(monkeypatch) -> None:
    """write の権限の無い人が同じ追加時刻の結び付けを後から書いても、本物の結び付けで照らして通す（偽の記録で必須チェックを落とせない）。"""
    from ndf.adapters.github import Authored
    from ndf.core import merge_approval

    hub, bound = _queued_and_bound(monkeypatch)
    hub.made += 1
    forged = merge_approval.render_entry(int(bound[-1]) + 1, int(bound[3]), "c1", hub.entries[7])
    hub.comments_of[7].append(Authored("someone", "NONE", forged, author_id=hub.account_id + 1, comment_id=hub.made))
    assert _queue_check(hub) == 0


@pytest.mark.parametrize(("base_oid", "group_oid"), [("c2", "c2"), ("c1", "c9")])
def test_4795_the_queue_check_fails_when_an_earlier_entry_changed_the_config(monkeypatch, base_oid, group_oid) -> None:
    """キューの先に設定を変える PR があると、`base_sha` かグループのコミットの oid が承認と違い、失敗で終える。"""
    hub, _ = _queued_and_bound(monkeypatch)
    hub.head_files[merge_hub.HEAD] = ("{}", "c1")
    assert _queue_check(hub, base_oid, group_oid) == causes.exit_code("refused")


def test_4795_the_queue_check_fails_an_entry_bound_to_a_rejected_approval(monkeypatch) -> None:
    """承認 A の項目に、後から却下を記録すると、A は今の有効な承認でないので失敗する（キューに入った後の却下がマージの前に効く）。"""
    hub, _ = _queued_and_bound(monkeypatch)
    hub.dequeue_fails = True  # 却下の `answer` がキューから外せず、項目が残った状態
    from ndf.domains.release import trail

    with pytest.raises(trail.CopyFailed):
        _bound(hub, _section(), "rejected", reask=True)
    assert _queue_check(hub) == causes.exit_code("refused")


def test_4795_the_queue_check_waits_for_a_binding_after_a_recent_enqueue_record(monkeypatch) -> None:
    """追加の記録だけがあり結び付けがまだ無い項目は、待つ間に結び付けが現れれば、その承認で照らして通す。"""
    from ndf.core import merge_approval

    section = _section()
    hub = _bound_hub(monkeypatch, section, queued=True)
    bound = _bound(hub, section)
    trail_publisher(hub).comment(7, merge_approval.render_enqueue(int(bound[-1]), 1))
    body = merge_approval.render_entry(int(bound[-1]), int(bound[3]), "c1", hub.entries[7])
    hub.on_sleep = lambda h: trail_publisher(h).comment(7, body) if not _marks(h, merge_approval.ENTRY_MARK) else None
    assert _queue_check(hub) == 0


@pytest.mark.parametrize("ndf_merges", [True, False])
def test_4795_the_queue_check_without_a_binding_depends_on_the_latest_presentation(monkeypatch, ndf_merges) -> None:
    """結び付けの無い項目: 最新の提示が `ndf ci merge` の主体を固定していれば失敗、提示が無ければ照らさずに通す。"""
    section = _section()
    hub = _bound_hub(monkeypatch, section, queued=True)
    if ndf_merges:
        _bound(hub, section)
    assert _queue_check(hub) == (causes.exit_code("refused") if ndf_merges else 0)


def test_pr_5197_the_queue_check_checks_a_bundle_entry_without_a_binding(monkeypatch) -> None:
    """PR 5197 の r1-2: `release-steps merge` の `Lander` がキューへ入れた項目は承認との結び付けを持たないが、まとめの PR の版数の確かめは
    結び付けの有無によらず走り、変えていれば失敗にする（結び付けの無い項目として照らさずに通さない）。"""
    from ndf import ci_queue

    hub = _bound_hub(monkeypatch, _section(), queued=True)
    seen: list[tuple[str, str]] = []

    def refusal(_hub, head_ref: str, group_head: str) -> str:
        seen.append((head_ref, group_head))
        return "まとめの PR のグループのコミットが版数を変えている（b: 9.9.9）"

    monkeypatch.setattr(ci_queue, "bundle_refusal", refusal)
    assert _queue_check(hub) == causes.exit_code("refused")
    assert seen and seen[0][1] == "1" * 40


def _queue(grouping: str, ahead_ref: str) -> dict:
    """`mergeQueue` の応答: 先頭に `ahead_ref` の PR #5、その後ろにこの PR #7 が並ぶ。"""
    nodes = [
        {"position": 1, "pullRequest": {"number": 5, "headRefName": ahead_ref}},
        {"position": 2, "pullRequest": {"number": 7, "headRefName": "sprint/x"}},
    ]
    return {"configuration": {"mergingStrategy": grouping}, "entries": {"nodes": nodes}}


@pytest.mark.parametrize(
    ("grouping", "ahead_ref", "passes"),
    [("HEADGREEN", "release/bundle-12", False), ("ALLGREEN", "release/bundle-12", True), ("HEADGREEN", "feat/5", True)],
)
def test_pr_5197_the_queue_check_fails_behind_a_bundle_pull_in_a_headgreen_queue(monkeypatch, grouping, ahead_ref, passes) -> None:
    """PR 5197 の r4-2: グループの方式が `ALLGREEN` でないキューで、先にまとめの PR が並んでいれば、後ろの項目も通さない（末尾の項目の
    チェックだけでグループが入り、人が GitHub からキューへ入れて版数の確かめに落ちたまとめの PR も一緒に本番へ入るため）。
    `ALLGREEN` か、先にまとめの PR が無ければ通す。"""
    hub, _ = _queued_and_bound(monkeypatch)
    hub.merge_queue = _queue(grouping, ahead_ref)
    assert (_queue_check(hub) == 0) is passes
