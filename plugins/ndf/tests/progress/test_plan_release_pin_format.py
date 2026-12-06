"""スプリントの PR を起動へ渡す書式 `<番号>@<SHA>` の、作る側と読む側の今の振る舞い（I-008 の前の固定）。

作る側は `release_assemble.bundle_of`、読む側は `release_assemble._bundle_sent` と `release_settle._pinned_numbers`。
"""

from __future__ import annotations

import pytest

from ndf.progress import lane
from ndf.progress.plan import RELEASE_KIND
from ndf.progress.plan import release_assemble as ra
from ndf.progress.plan import release_settle as rs

H1, H2 = "1" * 40, "2" * 40


def _reqs(*pairs):
    return {k: lane.Request(k, None, {"kind": RELEASE_KIND, **body}, "理由") for k, body in pairs}


def _open(head=H1):
    return {"state": "open", "head": head}


# --- 作る側: bundle_of -------------------------------------------------------------------------------


def test_bundle_of_writes_number_at_saved_head_for_each_open_pr_in_number_order():
    reqs = _reqs(("a", {"prs": [12, 3], "heads": {"12": H2, "3": H1}}))
    got = ra.bundle_of(reqs, ["a"], {3: _open(H1), 12: _open(H2)})
    assert got.prs == (f"3@{H1}", f"12@{H2}")


def test_bundle_of_takes_numbers_from_heads_keys_too():
    reqs = _reqs(("a", {"heads": {"7": H1}}))
    got = ra.bundle_of(reqs, ["a"], {7: _open(H1)})
    assert got.prs == (f"7@{H1}",)


def test_bundle_of_sends_a_pr_shared_by_two_requests_once_in_batch_order():
    reqs = _reqs(
        ("a", {"prs": [5], "heads": {"5": H1}}),
        ("b", {"prs": [5, 2], "heads": {"5": H1, "2": H2}}),
    )
    got = ra.bundle_of(reqs, ["a", "b"], {5: _open(H1), 2: _open(H2)})
    assert got.prs == (f"5@{H1}", f"2@{H2}")
    assert got.kept == ("a", "b")


def test_bundle_of_drops_the_pins_of_a_returned_request():
    reqs = _reqs(("a", {"prs": [1, 2], "heads": {"1": H1, "2": H1}}))
    got = ra.bundle_of(reqs, ["a"], {1: _open(H1), 2: _open(H2)})
    assert got.prs == ()
    assert set(got.returned) == {"a"}


# --- 読む側: _bundle_sent（まとめの PR のブランチが渡した PR に収まるか） ----------------------------------


@pytest.mark.parametrize(
    ("branch", "prs", "expected"),
    [
        ("release/bundle-3-12", [f"3@{H1}", f"12@{H2}"], True),
        ("release/bundle-3-12", [f"3@{H1}"], False),
        ("release/bundle-3", [f"3@{H1}", f"12@{H2}"], True),
        ("release/bundle-3", [], False),
        ("release/v1.2.3", [], True),
        # 区切りは最初の `@` だけ。`@` の無い値は番号だけとして読む
        ("release/bundle-4", ["4@a@b"], True),
        ("release/bundle-4", ["4"], True),
        ("release/bundle-4", [4], True),
    ],
)
def test_bundle_sent_reads_numbers_before_the_first_at(branch, prs, expected):
    assert ra._bundle_sent(branch, {"prs": prs}) is expected


def test_bundle_sent_treats_missing_or_none_prs_as_nothing_sent():
    assert ra._bundle_sent("release/bundle-1", {}) is False
    assert ra._bundle_sent("release/bundle-1", {"prs": None}) is False


def test_bundle_sent_rejects_a_pin_whose_number_part_is_not_an_integer():
    with pytest.raises(ValueError):
        ra._bundle_sent("release/bundle-1", {"prs": [f"x@{H1}"]})


# --- 読む側: _pinned_numbers（開始の記録が載せた PR の番号） ----------------------------------------------


def test_pinned_numbers_is_empty_without_a_record_or_prs_key():
    assert rs._pinned_numbers(None) == set()
    assert rs._pinned_numbers({}) == set()
    assert rs._pinned_numbers({"prs": []}) == set()


def test_pinned_numbers_reads_numbers_before_the_first_at():
    assert rs._pinned_numbers({"prs": [f"3@{H1}", f"12@{H2}", "4@a@b", "9", 8]}) == {3, 12, 4, 9, 8}


def test_pinned_numbers_rejects_a_pin_whose_number_part_is_not_an_integer():
    with pytest.raises(ValueError):
        rs._pinned_numbers({"prs": [f"x@{H1}"]})


# --- 作る側と読む側の往復 --------------------------------------------------------------------------------


def test_pins_made_by_bundle_of_are_read_back_by_both_readers():
    reqs = _reqs(("a", {"prs": [3, 12], "heads": {"3": H1, "12": H2}}))
    started = {"prs": list(ra.bundle_of(reqs, ["a"], {3: _open(H1), 12: _open(H2)}).prs)}
    assert rs._pinned_numbers(started) == {3, 12}
    assert ra._bundle_sent("release/bundle-3-12", started) is True
    assert ra._bundle_sent("release/bundle-3-12-13", started) is False
