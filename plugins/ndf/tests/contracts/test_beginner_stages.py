"""ビギナーモードの段階の決まり（`contracts/beginner/stages.json`）。

段階 `starter`（ビギナーモード: 13 歳以上・自分のアカウント・できることは通常と同じ）の 3 つの振る舞いを示す（#6728。
devbasex/nd-factory#1689 の「NDF に求めること」の 1〜3）。設計は docs/ndf/detail/beginner-mode.md の「段階」にある。
"""

from __future__ import annotations

import json

import pytest

from ndf import place_paths

ALLOWED = {
    "mode": {"beginner", "kids"},
    "question": {"choose_one", "current"},
    "terms": {"replace", "alongside", "explain_once"},
    "guard": {"block", "ask"},
    "workflow": {None, "game"},
}


def _rows() -> dict[str, dict]:
    data = json.loads((place_paths.CONTRACTS_DIR / "beginner" / "stages.json").read_text(encoding="utf-8"))
    return {row["stage"]: row for row in data["stages"]}


def test_stages_keep_the_seven_names_in_enum_order():
    assert list(_rows()) == ["grade2", "grade3", "grade4", "grade5", "grade6", "starter", "familiar"]


@pytest.mark.parametrize("key", sorted(ALLOWED))
def test_every_row_uses_known_values(key):
    assert {row[key] for row in _rows().values()} <= ALLOWED[key]


def test_starter_is_the_beginner_mode_stage():
    beginner = [name for name, row in _rows().items() if row["mode"] == "beginner"]
    assert beginner == ["starter"]


def test_starter_asks_before_outbound_like_normal_mode():
    """1: starter は外へ出る操作を止めず、通常と同じく直前に人へ聞く。"""
    assert _rows()["starter"]["guard"] == "ask"


def test_starter_does_not_force_the_game_workflow():
    """2: starter では工程 game を強いず、段階の無い利用者と同じに選ぶ。"""
    assert _rows()["starter"]["workflow"] is None


def test_starter_writes_terms_alongside_plain_words():
    """3: starter では専門の語を消さず、言い換えと並べて書く。"""
    assert _rows()["starter"]["terms"] == "alongside"


@pytest.mark.parametrize("stage", ["grade2", "grade3", "grade4", "grade5", "grade6"])
def test_kids_grades_keep_the_approved_rules(stage):
    """キッズモードの学年の段階は、devbasex/nd-factory#1695 の設計の承認まで承認済みの決まりのまま。"""
    row = _rows()[stage]
    assert (row["mode"], row["guard"], row["workflow"], row["terms"]) == ("kids", "block", "game", "replace")
