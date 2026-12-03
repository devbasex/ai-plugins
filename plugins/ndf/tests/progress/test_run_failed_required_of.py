"""延長枠切れの欠けの名前 `extension_rounds>=<要る値>` を作る側と読む側の今の振る舞い（#5120）。

作る側は cross-review の結果の欠け（`finish_decide.finish`）、読む側は工程の層の `run_failed.required_of`。
両者を並べて置き直す前に、往復と読む側の境界の扱いを固定する。
"""

from __future__ import annotations

import json

import pytest

from ndf.contracts import review_gaps
from ndf.domains.crossreview import finish_decide as fin
from ndf.progress import run_failed


def _gaps_of(extension: dict | None) -> list[dict]:
    review = fin.Review(fin.MAX_ROUNDS, 0, (), stop=("incomplete", "使い切った"), extension=extension)
    return list(fin.finish(review).gaps)


def _no_ext(name: object) -> dict:
    return {"kind": review_gaps.GAP_NO_EXTENSION, "name": name, "reason": "使い切った"}


@pytest.mark.parametrize("required", [1, 3, 12])
@pytest.mark.parametrize("unreviewed_fix", [True, False])
def test_required_value_written_by_finish_is_read_back_by_required_of(required: int, unreviewed_fix: bool) -> None:
    gaps = _gaps_of({"required": required, "unreviewed_fix": unreviewed_fix})
    assert run_failed.required_of(gaps) == required


def test_required_value_survives_the_summary_round_trip() -> None:
    review = fin.Review(fin.MAX_ROUNDS, 0, (), stop=("incomplete", "使い切った"), extension={"required": 4, "unreviewed_fix": True})
    again = fin.as_review(json.loads(json.dumps(fin.summary_of(review, 7))))
    assert run_failed.required_of(list(fin.finish(again).gaps)) == 4


@pytest.mark.parametrize("extension", [None, {}, {"required": "3"}, {"required": 3.0}])
def test_without_an_int_required_value_finish_uses_the_legacy_name_and_required_of_is_none(extension: dict | None) -> None:
    gaps = _gaps_of(extension)
    assert [g["name"] for g in gaps if g["kind"] == review_gaps.GAP_NO_EXTENSION] == ["rounds"]
    assert run_failed.required_of(gaps) is None


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("extension_rounds>=1", 1),
        ("extension_rounds>=03", 3),
        ("extension_rounds>=0", None),
        ("extension_rounds>=-1", None),
        ("extension_rounds>=", None),
        ("extension_rounds>=3x", None),
        ("extension_rounds>= 3", None),
        ("extension_rounds>abc", None),
        ("rounds", None),
        (3, None),
        (None, None),
    ],
)
def test_required_of_reads_only_a_positive_integer_after_the_prefix(name: object, expected: int | None) -> None:
    assert run_failed.required_of([_no_ext(name)]) == expected


def test_required_of_ignores_gaps_of_other_kinds() -> None:
    gaps = [
        {"kind": "unresolved_finding", "name": "extension_rounds>=5"},
        {"kind": review_gaps.GAP_UNREVIEWED_FIX, "name": "extension_rounds>=6"},
        {"name": "extension_rounds>=7"},
    ]
    assert run_failed.required_of(gaps) is None
    assert run_failed.required_of([]) is None


def test_required_of_skips_non_prefixed_names_and_takes_the_first_prefixed_one() -> None:
    assert run_failed.required_of([_no_ext("rounds"), _no_ext("extension_rounds>=4"), _no_ext("extension_rounds>=9")]) == 4


def test_required_of_stops_at_the_first_prefixed_name_even_when_it_is_malformed() -> None:
    assert run_failed.required_of([_no_ext("extension_rounds>=x"), _no_ext("extension_rounds>=5")]) is None
