"""キューの検査（`ndf ci queue-check`）: キューのグループのコミットを、項目に結び付いた承認と設定のバージョンに照らす（#4795）。"""

from __future__ import annotations

from typing import Optional

import pytest

from ndf import ci_cli, ci_queue_check
from ndf.contracts import causes

import merge_hub
import strategy_fixture

from .test_ci_cli_target import _bound, _bound_hub, _marks, _queued_and_bound, _section, trail_publisher


def _queue_check(hub: merge_hub.MergeHub, base_oid: str = "c1", group_oid: str = "c1", base_text: Optional[str] = "{}") -> int:
    hub.head_files.update({"1" * 40: ("{}", group_oid), "2" * 40: (base_text, base_oid)})
    if hub.merge_queue is None:  # キューの照会の既定は `ALLGREEN`（並びで判定が変わらない）
        hub.merge_queue = {"configuration": {"mergingStrategy": "ALLGREEN"}, "entries": None}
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
    hub = _bound_hub(monkeypatch, _section(), queued=True)
    seen: list[tuple[str, str]] = []

    def refusal(_hub, head_ref: str, group_head: str, handles: object = None) -> str:
        seen.append((head_ref, group_head))
        return "まとめの PR のグループのコミットが版数を変えている（b: 9.9.9）"

    monkeypatch.setattr(ci_queue_check, "bundle_refusal", refusal)
    assert _queue_check(hub) == causes.exit_code("refused")
    assert seen and seen[0][1] == "1" * 40


def _queue(
    grouping: str, ahead_ref: str, more: bool = False, own_commit: str = "1" * 40, ahead_text: Optional[str] = None, ahead_head: bool = True
) -> dict:
    """`mergeQueue` の応答: 先頭に `ahead_ref` の PR #5、その後ろにこの PR #7（グループのコミット `own_commit`）が並ぶ。
    `more` なら次のページがある（1 ページで読み切れない）。#5 の PR の HEAD の設定の本文は `ahead_text`（None ならファイルが無い）。
    `ahead_head` が偽なら #5 の HEAD の参照が無い（設定を読めない）。"""
    found = None if ahead_text is None else {"oid": "a" * 40, "object": {"text": ahead_text}}
    head = {"target": {"oid": "6" * 40, "file": found}} if ahead_head else None
    ahead = {"number": 5, "aheadName": ahead_ref, "aheadSha": "6" * 40, "headRef": head}
    nodes = [
        {"position": 1, "headCommit": {"oid": "5" * 40}, "pullRequest": ahead},
        {"position": 2, "headCommit": {"oid": own_commit}, "pullRequest": {"number": 7, "aheadName": "sprint/x"}},
    ]
    page = {"hasNextPage": more, "endCursor": "c" if more else None}
    return {"configuration": {"mergingStrategy": grouping}, "entries": {"nodes": nodes, "pageInfo": page}}


def _bundle_text(method: str = "merge-queue") -> str:
    """`plugin` の種類の設定（`trunk`・`merge`・バージョン番号あり）で、`merge.method` を `method` にした `.ndf/project.json` の本文。
    `merge-queue` ならまとめの PR を扱い、`strict` なら扱わない（`route_decide.bundle_pull_unsupported`）。"""
    sec = strategy_fixture.section("plugin")
    sec["merge"]["method"] = method
    return merge_hub.project_text(sec)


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
    assert (_queue_check(hub, base_text=_bundle_text()) == 0) is passes


@pytest.mark.parametrize(
    "queue",
    [{}, {"configuration": {"mergingStrategy": "HEADGREEN"}, "entries": None}, "more", "rebuilt"],
)
def test_pr_5197_the_queue_check_fails_when_the_entries_ahead_are_unknown(monkeypatch, queue) -> None:
    """PR 5197 の r5-1: `ALLGREEN` と確かめられず、先に並ぶ項目も確定できない（キューを読めない・項目が無い・1 ページで読み切れない・
    自分の項目のコミットが検査するグループのコミットでない）なら、まとめの PR を扱う設定では通さない。"""
    hub, _ = _queued_and_bound(monkeypatch)
    shapes = {"more": _queue("HEADGREEN", "feat/5", more=True), "rebuilt": _queue("HEADGREEN", "feat/5", own_commit="9" * 40)}
    hub.merge_queue = shapes[queue] if isinstance(queue, str) else queue  # `{}` は方式も項目も読めない応答
    assert _queue_check(hub, base_text=_bundle_text()) == causes.exit_code("refused")


def test_pr_5197_the_queue_check_ignores_bundle_names_where_the_target_does_not_use_bundles(monkeypatch) -> None:
    """PR 5197 の r5-2: マージ先の設定がまとめの PR を扱わない（`strict`）なら、まとめの書式の名前のブランチが先に並んでも、
    後ろの通常の PR を止めない。"""
    hub, _ = _queued_and_bound(monkeypatch)
    hub.merge_queue = _queue("HEADGREEN", "release/bundle-12")
    assert _queue_check(hub, base_text=_bundle_text("strict")) == 0


@pytest.mark.parametrize(("ahead_text", "ahead_head", "passes"), [("bundle", True, False), (None, False, False), ("strict", True, True)])
def test_pr_5197_the_queue_check_classifies_an_entry_ahead_by_its_own_head_config(monkeypatch, ahead_text, ahead_head, passes) -> None:
    """PR 5197 の r7-2: マージ先とこの PR の HEAD の設定がまとめの PR を扱わなくても、先に並ぶまとめの書式の項目は、その項目自身の
    PR の HEAD の設定でも分類する。その設定が扱えば通さず、読めなければ分類できないので通さない。扱わなければ通す。"""
    hub, _ = _queued_and_bound(monkeypatch)
    text = {"bundle": _bundle_text(), "strict": _bundle_text("strict"), None: None}[ahead_text]
    hub.merge_queue = _queue("HEADGREEN", "release/bundle-12", ahead_text=text, ahead_head=ahead_head)
    assert (_queue_check(hub, base_text=_bundle_text("strict")) == 0) is passes


def test_pr_5197_the_queue_check_classifies_by_the_pull_head_config_too(monkeypatch) -> None:
    """PR 5197 の r6-4: 先に本番へ入った変更でマージ先の設定がまとめの PR を扱わなくなっても（GitHub がグループを作り直した場合）、
    組み立てた時の本番ブランチの先頭を含む PR の HEAD の設定が扱うなら、まとめの PR を扱うリポジトリとして分類し、確かめを省かない。"""
    hub, _ = _queued_and_bound(monkeypatch)
    hub.merge_queue = _queue("HEADGREEN", "release/bundle-12")
    hub.head_files[merge_hub.HEAD] = (_bundle_text(), "c2")
    assert _queue_check(hub, base_text=_bundle_text("strict")) == causes.exit_code("refused")


@pytest.mark.parametrize("side", ["base", "head"])
def test_pr_5197_the_queue_check_fails_when_an_existing_config_blob_has_no_text(monkeypatch, side) -> None:
    """PR 5197 の r6-5: 設定の blob があるのに本文を読めなかった応答は、ファイルが無いのと同じに扱わず、まとめの PR を扱うかを
    決められないとして通さない。"""
    hub, _ = _queued_and_bound(monkeypatch)
    hub.merge_queue = _queue("HEADGREEN", "feat/5")
    if side == "head":
        hub.head_files[merge_hub.HEAD] = (None, "c2")
    assert _queue_check(hub, base_text=None if side == "base" else _bundle_text("strict")) == causes.exit_code("refused")


def test_pr_5197_the_queue_check_fetches_nothing_for_a_bundle_name_where_the_target_does_not_use_bundles(monkeypatch) -> None:
    """PR 5197 の r6-14: マージ先と PR の HEAD の設定がまとめの PR を扱わない（`strict` と `web-trunk`）なら、まとめの書式の名前の
    項目も通常の PR として、グループのコミットを取得せずに通す。設定は照会の応答から読み、実物の Git のリポジトリを作らない。"""
    hub, _ = _queued_and_bound(monkeypatch)
    hub.pulls_of[7] = hub.pulls_of[7]._replace(head_ref="release/bundle-12")
    asked: list[str] = []
    monkeypatch.setattr(ci_queue_check, "_group_source", lambda repo: asked.append(repo) or "")
    assert _queue_check(hub, base_text=_bundle_text("strict")) == 0
    assert asked == []


def test_5133_a_queued_entry_is_kept_only_with_its_bound_approval_for_the_current_config(monkeypatch) -> None:
    """`ndf ci merge` が送信の直前に止めたときの項目の保持は、キューの検査と同じく結び付けを書いたアカウントの承認で照らす。
    最終確認で読んだ設定のバージョンが承認と違う・追加時刻が違う項目は残さない（#5133）。"""
    hub, _ = _queued_and_bound(monkeypatch)
    pull, seen, at = hub.pulls_of[7], hub.comments_of[7], hub.entries[7]
    assert ci_queue_check.entry_approved(hub, seen, pull, "c1", at)
    assert not ci_queue_check.entry_approved(hub, seen, pull, "c2", at)
    assert not ci_queue_check.entry_approved(hub, seen, pull, "c1", "2000-01-01T00:00:00Z")
