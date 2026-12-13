"""キューの項目に結び付いた承認が、今の HEAD・マージ先・設定のバージョンで有効か（`ci_queue_expiry.entry_approved`。#5133）。

`ndf ci merge` が送信の直前に止めたとき、キューにある項目を残してよいかをこの判定で決める。"""

from __future__ import annotations

from ndf import ci_queue_expiry
from ndf.adapters.github import Authored
from ndf.core import merge_approval

from .test_ci_cli_target import _queued_and_bound


def test_5133_a_queued_entry_is_kept_only_with_its_bound_approval_for_the_current_config(monkeypatch) -> None:
    """結び付けを書いたアカウントの承認で照らす。最終確認で読んだ設定のバージョンが承認と違う・追加時刻が違う項目は残さない。"""
    hub, _ = _queued_and_bound(monkeypatch)
    pull, seen, at = hub.pulls_of[7], hub.comments_of[7], hub.entries[7]
    assert ci_queue_expiry.entry_approved(hub, seen, pull, "c1", at)
    assert not ci_queue_expiry.entry_approved(hub, seen, pull, "c2", at)
    assert not ci_queue_expiry.entry_approved(hub, seen, pull, "c1", "2000-01-01T00:00:00Z")


def test_4795_a_forged_binding_by_a_writer_without_write_access_is_ignored(monkeypatch) -> None:
    """write の権限の無い人が同じ追加時刻の結び付けを後から書いても、本物の結び付けで照らす（偽の記録で項目の扱いを変えられない）。"""
    hub, bound = _queued_and_bound(monkeypatch)
    hub.made += 1
    forged = merge_approval.render_entry(int(bound[-1]) + 1, int(bound[3]), "c1", hub.entries[7])
    hub.comments_of[7].append(Authored("someone", "NONE", forged, author_id=hub.account_id + 1, comment_id=hub.made))
    pull, seen, at = hub.pulls_of[7], hub.comments_of[7], hub.entries[7]
    assert ci_queue_expiry.entry_approved(hub, seen, pull, "c1", at)
