"""`Rejudge._now_outside` の今の振る舞いを固定する（I-004 の前）。

承認を省いた PR を、送信の直前に読み直した設定 `now` と、`before_verify` が読んだ履歴の差分（`_since`・`_older`・`_read`）で見分け直す。
今の設定だけで工程の名前に合えば、マージ先の HEAD を比べる前に止まる。履歴の後にマージ先が進めば止まる。履歴のどれかで合えば止まる。
"""

from __future__ import annotations

from typing import Optional

import pytest

from ndf.adapters import github, github_merge
from ndf.core import merge_approval, release_config
from ndf.domains.release import merge_rejudge
from ndf.core.production_merge import Verdict

import merge_hub

OUTSIDE = merge_hub.project_text(merge_hub.strategy(base="main", production="main"))
# `branches.base` が `develop` で、head `develop` が工程の名前に合う設定
DEVELOP = merge_hub.project_text(merge_hub.strategy(base="develop", production="main"))
BROKEN = "not json"
MOVED_NOW = merge_rejudge.NEEDS_APPROVAL_NOW
MOVED_TIP = "のマージ先が履歴を読んだ後に更新された（判定からやり直す）"


def _rejudge(
    ref: str,
    since: Optional[release_config.Since] = None,
    older: Optional[list[Optional[str]]] = None,
    read: tuple[str, ...] = (),
) -> merge_rejudge.Rejudge:
    hub = merge_hub.MergeHub()
    pull = merge_hub.pull(ref=ref)
    target = merge_approval.MergeTarget(hub.repo, 7, "main", pull.head_sha)
    held = merge_rejudge.Held(OUTSIDE, None, None, True, release_config.Versions([], "t1", 1))
    rejudge = merge_rejudge.Rejudge(hub, pull, target, Verdict.AUTOMATIC, None, held)  # type: ignore[arg-type]
    if since is not None:
        rejudge._since, rejudge._read, rejudge._older = since, read, list(older or [])
    return rejudge


def _now(text: Optional[str], tip: str = "t1") -> github.FileAt:
    return github.FileAt(merge_hub.REPO, text, "c1", tip)


def _since(texts: list[Optional[str]], tip: str = "t1") -> release_config.Since:
    return release_config.Since(texts, [], tip, 1)


def _assert_moved(outcome: Optional[github.MergeOutcome], detail: str) -> None:
    assert outcome is not None and not outcome.merged
    assert outcome.kind == github_merge.TARGET_MOVED
    assert outcome.detail == f"#7 {detail}"
    assert outcome.head_sha == merge_hub.HEAD
    # 止まるときはいつも、キューの項目を残してよいかの確かめを添える
    assert outcome.keep_queue is not None


@pytest.mark.parametrize("ref,text", [("sprint/x", OUTSIDE), ("develop", DEVELOP)], ids=["prefix", "base-name"])
def test_a_name_that_fits_the_current_settings_stops_before_comparing_the_tip(ref, text) -> None:
    """今の設定だけで工程の PR と分かれば、マージ先が履歴の後に進んでいても「承認が要る」の文面で止まる。"""
    outcome = _rejudge(ref, _since([OUTSIDE], tip="t1"))._now_outside(_now(text, tip="t2"))
    _assert_moved(outcome, MOVED_NOW)


def test_a_moved_tip_stops_when_the_current_settings_do_not_fit() -> None:
    outcome = _rejudge("develop", _since([OUTSIDE], tip="t1"))._now_outside(_now(OUTSIDE, tip="t2"))
    _assert_moved(outcome, MOVED_TIP)


def test_without_history_an_outside_pull_keeps_skipping_the_approval() -> None:
    """`before_verify` が履歴を読んでいない（`_since` が None）なら、今の設定で合わない限り承認を省いたまま。"""
    assert _rejudge("develop")._now_outside(_now(OUTSIDE)) is None


def test_without_history_and_unreadable_settings_keeps_skipping_the_approval() -> None:
    assert _rejudge("develop")._now_outside(_now(BROKEN)) is None
    assert _rejudge("develop")._now_outside(_now(None)) is None


@pytest.mark.parametrize(
    "texts,older,read",
    [
        ([DEVELOP], [], ()),
        ([OUTSIDE], [DEVELOP], ()),
        ([OUTSIDE], [OUTSIDE, DEVELOP], ("c9",)),
    ],
    ids=["since-texts", "older", "older-with-unread"],
)
def test_a_version_in_the_history_that_fits_stops(texts, older, read) -> None:
    outcome = _rejudge("develop", _since(texts), older, read)._now_outside(_now(OUTSIDE))
    _assert_moved(outcome, MOVED_NOW)


@pytest.mark.parametrize("now_text", [BROKEN, None], ids=["broken", "missing"])
def test_unreadable_current_settings_still_stop_on_a_fitting_history(now_text) -> None:
    """今の設定を読めなくても、履歴の読めたバージョンで工程の名前に合えば止まる。"""
    outcome = _rejudge("develop", _since([DEVELOP]))._now_outside(_now(now_text))
    _assert_moved(outcome, MOVED_NOW)


@pytest.mark.parametrize(
    "texts,older,read",
    [
        ([OUTSIDE], [], ()),
        ([], [], ()),
        ([OUTSIDE], [OUTSIDE], ()),
        ([OUTSIDE], [], ("c9",)),
        ([None], [], ()),
        ([BROKEN], [], ()),
    ],
    ids=["outside", "no-versions", "older-outside", "unread-version", "missing-version", "broken-version"],
)
def test_no_fitting_version_keeps_skipping_the_approval(texts, older, read) -> None:
    """どのバージョンでも合わない（読めないバージョンを含んでも、工程の PR と決まらない）なら承認を省いたまま。"""
    assert _rejudge("develop", _since(texts), older, read)._now_outside(_now(OUTSIDE)) is None


def test_unreadable_current_settings_and_an_outside_history_keep_skipping_the_approval() -> None:
    assert _rejudge("develop", _since([OUTSIDE]))._now_outside(_now(BROKEN)) is None


def test_the_unread_versions_are_not_read_as_fitting() -> None:
    """確かめの照会で読めなかったバージョン（`_read` に残したもの）は、本文を読まずに読めないバージョンとして数える。"""
    rejudge = _rejudge("develop", _since([OUTSIDE]), [], ("c9", "c10"))
    assert rejudge._now_outside(_now(OUTSIDE)) is None
    assert "files_at" not in rejudge._hub.calls and "branch_file" not in rejudge._hub.calls
