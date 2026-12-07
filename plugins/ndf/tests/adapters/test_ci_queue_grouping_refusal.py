"""キューの検査のグループの方式の判定（`ci_queue_check.grouping_refusal`）: 分岐ごとの結果と失敗の文を固定する（PR 5197）。

`ndf ci queue-check` を通したテスト（`test_ci_cli_queue_check.py`）は通す・通さないだけを見るので、ここでは関数を直接呼び、
先に並ぶ項目の分類（項目自身の HEAD の設定・読めない項目・この PR 自身）と、失敗の文の全文を確かめる。"""

from __future__ import annotations

from typing import Optional

import pytest

from ndf import ci_queue_check
from ndf.core import release_config

from .test_ci_cli_queue_check import _bundle_text

_PREFIX = "merge queue のグループの方式が ALLGREEN でない"


def _group(
    ahead: Optional[tuple[release_config.QueueAhead, ...]] = (),
    grouping: Optional[str] = "HEADGREEN",
    handles: bool = False,
    head_ref: str = "sprint/x",
    base_oid: Optional[str] = "c1",
    base_text: Optional[str] = "{}",
) -> release_config.QueueGroup:
    """PR #7（HEAD のブランチ `head_ref`）のキューのグループ。`handles` ならマージ先の設定がまとめの PR を扱い、偽なら扱わない
    （`strict`）。`base_text` を渡すとマージ先の本文をそれにする。PR の HEAD の設定のファイルは無い。"""
    pull = release_config.PullState(7, "main", head_ref, "h" * 40, False, True, None, "2026-12-06T00:00:00Z")
    text = base_text if base_text != "{}" else _bundle_text("merge-queue" if handles else "strict")
    return release_config.QueueGroup(pull, "g", base_oid, None, grouping=grouping, ahead=ahead, base_text=text, head_text=None)


def _ahead(head_ref: str, kind: Optional[str]) -> release_config.QueueAhead:
    """先に並ぶ項目。`kind` は項目自身の HEAD の設定: `bundle`（扱う）・`strict`（扱わない）・`broken`（JSON でない）・
    `missing`（ファイルが無い）・None（読めていない）。"""
    if kind is None:
        return release_config.QueueAhead(head_ref, None, False)
    texts = {"bundle": _bundle_text(), "strict": _bundle_text("strict"), "broken": "not json", "missing": None}
    return release_config.QueueAhead(head_ref, texts[kind], True)


@pytest.mark.parametrize("handles", [True, False])
def test_pr_5197_allgreen_passes_whatever_is_ahead(handles) -> None:
    """`ALLGREEN` なら、先の項目を確定できなくても、設定を読めなくても通す。"""
    assert ci_queue_check.grouping_refusal(_group(ahead=None, grouping="ALLGREEN", handles=handles)) is None
    assert ci_queue_check.grouping_refusal(_group(ahead=(_ahead("release/bundle-12", None),), grouping="ALLGREEN")) is None
    assert ci_queue_check.grouping_refusal(_group(grouping="ALLGREEN", base_text=None)) is None


@pytest.mark.parametrize(("grouping", "shown"), [("HEADGREEN", "HEADGREEN"), (None, "読めない")])
def test_pr_5197_unreadable_target_config_is_refused_with_the_reason(grouping, shown) -> None:
    """マージ先の設定の blob があるのに本文が無ければ、扱うかを決められないとして通さず、理由を添える。"""
    assert ci_queue_check.grouping_refusal(_group(grouping=grouping, base_text=None)) == (
        f"{_PREFIX}（{shown}）のに、マージ先か PR の HEAD の設定を読めず、まとめの PR を扱うか決められない"
        "（マージ先の .ndf/project.json の本文を読めない（blob c1））"
    )


def test_pr_5197_broken_target_config_is_refused() -> None:
    """マージ先の設定が JSON でなくても、扱うかを決められないとして通さない。"""
    got = ci_queue_check.grouping_refusal(_group(base_text="not json"))
    assert got is not None
    assert got.startswith(f"{_PREFIX}（HEADGREEN）のに、マージ先か PR の HEAD の設定を読めず、まとめの PR を扱うか決められない（")


@pytest.mark.parametrize(("grouping", "shown"), [("HEADGREEN", "HEADGREEN"), (None, "読めない")])
def test_pr_5197_unknown_entries_ahead_are_refused_only_where_bundles_are_handled(grouping, shown) -> None:
    """先に並ぶ項目を確定できなければ、まとめの PR を扱う設定では通さず、扱わなければ通す。"""
    assert ci_queue_check.grouping_refusal(_group(ahead=None, grouping=grouping, handles=False)) is None
    assert ci_queue_check.grouping_refusal(_group(ahead=None, grouping=grouping, handles=True)) == (
        f"{_PREFIX}（{shown}）のに、先に並ぶ項目を確定できない。"
        "先にまとめの PR があると、末尾の項目のチェックだけで一緒に入るので通さない。ALLGREEN にする"
    )


def test_pr_5197_unreadable_bundle_entries_ahead_are_listed_in_queue_order() -> None:
    """扱わない設定で、まとめの書式の項目の HEAD の設定を読めない・JSON でなければ、その項目をキューの順に並べて通さない。
    扱うと分かる項目が混じっていても、読めない項目の文を優先する。まとめの書式でない項目は設定を読めなくても挙げない。"""
    ahead = (
        _ahead("release/bundle-12", None),
        _ahead("feat/5", None),
        _ahead("release/bundle-13", "bundle"),
        _ahead("release/bundle-14", "broken"),
    )
    assert ci_queue_check.grouping_refusal(_group(ahead=ahead)) == (
        f"{_PREFIX}（HEADGREEN）のに、先に並ぶまとめの書式の項目（release/bundle-12, release/bundle-14）の"
        " PR の HEAD の設定を読めず、まとめの PR か決められない。ALLGREEN にする"
    )


def test_pr_5197_bundle_entries_ahead_are_classified_by_their_own_config() -> None:
    """扱わない設定では、まとめの書式の項目のうち、その項目自身の設定が扱うものだけを挙げて通さない。この PR 自身がまとめの
    書式でも、扱わない設定では挙げない。"""
    ahead = (
        _ahead("release/bundle-12", "strict"),
        _ahead("release/bundle-13", "bundle"),
        _ahead("feat/5", "bundle"),
        _ahead("release/bundle-14", "missing"),
        _ahead("release/bundle-15", "bundle"),
    )
    assert ci_queue_check.grouping_refusal(_group(ahead=ahead, head_ref="release/bundle-16")) == (
        f"{_PREFIX}（HEADGREEN）のに、まとめの PR（release/bundle-13, release/bundle-15）が並んでいる。"
        "末尾の項目のチェックだけで先のまとめの PR も入るので通さない。ALLGREEN にする"
    )


def test_pr_5197_bundle_entries_ahead_that_do_not_handle_bundles_pass() -> None:
    """扱わない設定で、まとめの書式の項目の設定もすべて扱わない（ファイルが無いを含む）なら通す。"""
    ahead = (_ahead("release/bundle-12", "strict"), _ahead("release/bundle-13", "missing"), _ahead("feat/5", None))
    assert ci_queue_check.grouping_refusal(_group(ahead=ahead, head_ref="release/bundle-16")) is None


def test_pr_5197_where_bundles_are_handled_every_bundle_name_counts_and_the_pull_comes_last() -> None:
    """扱う設定では、まとめの書式の項目は項目自身の設定を読めなくても扱わなくてもまとめの PR とし、この PR 自身も
    まとめの書式なら最後に挙げる。"""
    ahead = (
        _ahead("release/bundle-12", None),
        _ahead("feat/5", "bundle"),
        _ahead("release/bundle-13", "strict"),
        _ahead("release/bundle-14", "broken"),
    )
    assert ci_queue_check.grouping_refusal(_group(ahead=ahead, handles=True, head_ref="release/bundle-16")) == (
        f"{_PREFIX}（HEADGREEN）のに、まとめの PR（release/bundle-12, release/bundle-13, release/bundle-14, release/bundle-16）"
        "が並んでいる。末尾の項目のチェックだけで先のまとめの PR も入るので通さない。ALLGREEN にする"
    )


@pytest.mark.parametrize(("head_ref", "expected"), [("release/bundle-16", "release/bundle-16"), ("sprint/x", None)])
def test_pr_5197_where_bundles_are_handled_the_pull_alone_decides_an_empty_queue(head_ref, expected) -> None:
    """扱う設定で先に並ぶ項目が無ければ、この PR 自身がまとめの書式のときだけ通さない。"""
    got = ci_queue_check.grouping_refusal(_group(handles=True, head_ref=head_ref, ahead=(_ahead("feat/5", None),)))
    if expected is None:
        assert got is None
    else:
        assert got == (
            f"{_PREFIX}（HEADGREEN）のに、まとめの PR（{expected}）が並んでいる。"
            "末尾の項目のチェックだけで先のまとめの PR も入るので通さない。ALLGREEN にする"
        )


def test_pr_5197_unread_grouping_is_shown_in_the_bundle_refusal() -> None:
    """方式を読めなければ（None）、ALLGREEN と確かめられないので判定を続け、文には「読めない」と出す。"""
    got = ci_queue_check.grouping_refusal(_group(ahead=(_ahead("release/bundle-12", "bundle"),), grouping=None))
    assert got == (
        f"{_PREFIX}（読めない）のに、まとめの PR（release/bundle-12）が並んでいる。"
        "末尾の項目のチェックだけで先のまとめの PR も入るので通さない。ALLGREEN にする"
    )
