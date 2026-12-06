"""`ndf ci watch` が読んだ PR を `--head`・`--base` と照らす判定（`_target_changed`・`_undecided`）の結果の形。

止める理由の順（閉じた PR → HEAD の違い → マージ先の違い → 衝突）と、結果 JSON の説明・`instance`・`items` を固定する。
"""

from __future__ import annotations

import argparse
from typing import Optional

import pytest

from ndf import ci_cli
from ndf.adapters.github_pulls import Pull
from ndf.contracts import result

HEAD = "a" * 40
OTHER = "b" * 40
BASE = "develop"


def _pull(**changed: object) -> Pull:
    base = Pull(7, "open", False, HEAD, "unit/a", BASE, "", "clean", "octocat", "OWNER", mergeable=True)
    return base._replace(**changed)


def _args(head: Optional[str] = HEAD, base: Optional[str] = BASE) -> argparse.Namespace:
    return argparse.Namespace(head=head, base=base)


def _stopped(kind: str, detail: str, sha: str = HEAD) -> dict:
    return result.stopped(ci_cli.TOOL, kind, detail, instance=sha, items=[{"kind": "pr", "number": 7}])


STALE = "（承認ゲートから質問し直す）"


@pytest.mark.parametrize(
    ("args", "pull"),
    [
        (_args(), _pull()),
        (_args(head=HEAD[:12]), _pull()),  # 短い SHA は先頭の一致で比べる
        (_args(head=None, base=None), _pull(base_ref="main", mergeable=False)),  # どちらも無ければ照らさない
        (_args(base=None), _pull(base_ref="main", mergeable=False, state="closed")),  # --base が無ければ状態・マージ先・衝突を見ない
        (_args(), _pull(state="closed", merged=True, mergeable=False)),  # マージ済みは衝突を読まない
        (_args(), _pull(mergeable=None)),  # 計算中は衝突としない
    ],
    ids=["match", "short-head", "no-options", "no-base", "merged", "undecided"],
)
def test_a_matching_pull_is_none(args, pull) -> None:
    assert ci_cli._target_changed(args, pull) is None


def test_a_closed_unmerged_pull_with_base_is_a_precondition_before_anything_else() -> None:
    pull = _pull(state="closed", head_sha=OTHER, base_ref="main", mergeable=False)
    assert ci_cli._target_changed(_args(), pull) == _stopped("precondition", "#7 はマージされないまま閉じている", OTHER)


def test_a_different_head_is_approval_stale_and_wins_over_the_base_and_the_conflict() -> None:
    pull = _pull(head_sha=OTHER, base_ref="main", mergeable=False)
    detail = f"#7 の HEAD {OTHER[:12]} が待つ HEAD {HEAD[:12]} と違う{STALE}"
    assert ci_cli._target_changed(_args(), pull) == _stopped("approval_stale", detail, OTHER)


def test_a_different_head_without_base_is_approval_stale() -> None:
    pull = _pull(head_sha=OTHER, state="closed")
    detail = f"#7 の HEAD {OTHER[:12]} が待つ HEAD {HEAD[:12]} と違う{STALE}"
    assert ci_cli._target_changed(_args(base=None), pull) == _stopped("approval_stale", detail, OTHER)


@pytest.mark.parametrize("pull", [_pull(base_ref="main", mergeable=False), _pull(base_ref="main", state="closed", merged=True)])
def test_a_different_base_is_approval_stale_and_wins_over_the_conflict(pull) -> None:
    detail = f"#7 のマージ先 main が期待するマージ先 {BASE} と違う{STALE}"
    assert ci_cli._target_changed(_args(), pull) == _stopped("approval_stale", detail)


@pytest.mark.parametrize("head", [HEAD, None])
def test_a_conflict_with_the_same_base_is_base_conflict(head) -> None:
    detail = f"#7 がマージ先 {BASE} と衝突している"
    assert ci_cli._target_changed(_args(head=head), _pull(mergeable=False)) == _stopped("base_conflict", detail)


@pytest.mark.parametrize(
    ("args", "pull", "undecided"),
    [
        (_args(), _pull(mergeable=None), True),
        (_args(), _pull(mergeable=True), False),
        (_args(), _pull(mergeable=False), False),
        (_args(base=None), _pull(mergeable=None), False),
        (_args(), _pull(mergeable=None, state="closed", merged=True), False),
        (_args(), _pull(mergeable=None, head_sha=OTHER), False),  # 対象が違えば決まりを待たない
        (_args(), _pull(mergeable=None, base_ref="main"), False),
    ],
    ids=["unknown", "clean", "dirty", "no-base", "merged", "head-moved", "retargeted"],
)
def test_undecided_is_only_an_open_matching_pull_with_unknown_mergeability(args, pull, undecided: bool) -> None:
    assert ci_cli._undecided(args, pull) is undecided
