"""修正の結果のマージ（`FindingJournal.apply_fix`）が、確かめ（`_check_handed`）と書き込みで同じ決定行だけを扱うこと。

決定行は「辞書で、終わり方が直した・見送ったのどちらか」の行で、id は文字列にして照らす。確かめで止めない行は書き込みでも
触れず、確かめで止める行があればどの行も書き換えない。"""

from __future__ import annotations

import copy

import pytest

from ndf.domains.crossreview import drive, journal as journal_mod, store
from ndf.domains.crossreview import finish_decide as fin


def _row(fid: str, text: str, outcome: str = fin.UNRESOLVED, by: str = "codex") -> dict:
    return {"id": fid, "key": None, "text": text, "section": None, "round": 1, "outcome": outcome, "reason": None, "by": by}


@pytest.mark.parametrize("outcome", [fin.UNRESOLVED, "unknown", None])
def test_undecided_rows_are_neither_checked_nor_written(outcome) -> None:
    """終わり方が決定でない行は、本文を決められない足すべき内容でも止めず、ジャーナルにも書かず、返す件にも入れない。"""
    journal = drive.FindingJournal([_row("r1-1", "a")])
    before = copy.deepcopy(journal.rows)
    items = [
        {"id": "rebuild-1", "outcome": outcome, "text": "渡していない本文"},
        {"id": "new-1", "outcome": outcome, "text": "一覧に無い本文"},
        {"id": "r1-1", "outcome": outcome},
    ]
    taken = journal.apply_fix(items, [fin.Handed("rebuild-1", "足す")], 2)
    assert taken == []
    assert journal.rows == before


@pytest.mark.parametrize("junk", ["x", 1, None, ["rebuild-1", fin.FIXED], ("rebuild-1",)])
def test_non_dict_rows_are_neither_checked_nor_written(junk) -> None:
    """辞書でない行は確かめでも書き込みでも読み飛ばす（決定行と並んでいても、決定行だけが当たる）。"""
    journal = drive.FindingJournal([_row("r1-1", "a")])
    items = [junk, {"id": "r1-1", "outcome": fin.FIXED}, junk]
    taken = journal.apply_fix(items, (), 2)
    assert taken == [items[1]]
    assert journal.rows["r1-1"]["outcome"] == fin.FIXED


def test_non_string_id_is_matched_as_string_in_check() -> None:
    """数の id は文字列にして渡した一覧と照らす。本文が合わなければその id で止まる。"""
    journal = drive.FindingJournal()
    with pytest.raises(store.FixResultMismatch, match="7"):
        journal.apply_fix([{"id": 7, "outcome": fin.FIXED, "text": "違う"}], [fin.Handed("7", "足す")], 2)
    assert journal.rows == {}


def test_non_string_id_is_matched_as_string_in_write() -> None:
    """数の id は文字列にして渡した一覧と照らし、文字列の id の行に書く。"""
    journal = drive.FindingJournal()
    items = [{"id": 7, "outcome": fin.SKIPPED, "reason": "後で"}]
    taken = journal.apply_fix(items, [fin.Handed("7", "足す")], 2)
    assert taken == items
    row = journal.rows["7"]
    assert (row["id"], row["text"], row["outcome"], row["reason"], row["by"]) == ("7", "足す", fin.SKIPPED, "後で", journal_mod.BY_HANDED)


def test_one_undecidable_decision_stops_before_any_row_changes() -> None:
    """決めた行の中に 1 件でも本文を決められない足すべき内容があれば、前に並ぶ確かめられた行も書き換えずに止める。"""
    journal = drive.FindingJournal([_row("r1-1", "a")])
    before = copy.deepcopy(journal.rows)
    items = [
        {"id": "r1-1", "outcome": fin.FIXED},
        {"id": "rebuild-1", "outcome": fin.FIXED, "text": "足す"},
        {"id": "rebuild-2", "outcome": fin.SKIPPED},
        {"id": "new-1", "outcome": fin.FIXED, "text": "一覧に無い"},
    ]
    handed = [fin.Handed("rebuild-1", "足す"), fin.Handed("rebuild-2", "甲"), fin.Handed("rebuild-2", "乙")]
    with pytest.raises(store.FixResultMismatch) as raised:
        journal.apply_fix(items, handed, 2)
    message = str(raised.value)
    assert "rebuild-2・new-1" in message and "rebuild-1" not in message and "r1-1" not in message
    assert journal.rows == before


def test_undecided_row_beside_decided_rows_does_not_stop_and_is_not_written() -> None:
    """本文を決められない足すべき内容でも未決定なら止めず、同じ結果の決定行だけを書く。"""
    journal = drive.FindingJournal([_row("r1-1", "a")])
    items = [
        {"id": "rebuild-2", "outcome": fin.UNRESOLVED},
        {"id": "rebuild-1", "outcome": fin.FIXED, "text": "乙"},
        {"id": "r1-1", "outcome": fin.SKIPPED, "reason": "別"},
    ]
    handed = [fin.Handed("rebuild-1", "甲"), fin.Handed("rebuild-1", "乙"), fin.Handed("rebuild-2", "丙"), fin.Handed("rebuild-2", "丁")]
    taken = journal.apply_fix(items, handed, 2)
    assert taken == [items[1], items[2]]
    assert set(journal.rows) == {"r1-1", "rebuild-1"}
    assert (journal.rows["rebuild-1"]["text"], journal.rows["rebuild-1"]["outcome"]) == ("乙", fin.FIXED)
    assert journal.rows["r1-1"]["outcome"] == fin.SKIPPED


def test_ndf_row_decision_is_checked_and_keeps_its_outcome() -> None:
    """NDF が作った行への決定も同じ決定行として扱い、終わり方は変えず修正担当の理由だけを残し、返す件に入れない。"""
    journal = drive.FindingJournal([_row("ndf-1", "機械", by=journal_mod.BY_NDF)])
    taken = journal.apply_fix([{"id": "ndf-1", "outcome": fin.FIXED, "reason": "直した"}, {"id": "ndf-1", "outcome": "x"}], (), 2)
    assert taken == []
    assert journal.rows["ndf-1"]["outcome"] == fin.UNRESOLVED
    assert journal.rows["ndf-1"][journal_mod.FIXER_REASON] == "直した"
