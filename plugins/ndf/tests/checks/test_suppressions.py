from __future__ import annotations

from ndf.checks import suppressions

CODES = frozenset({"NDF201", "NDF502", "NDF701", "BLE001"})


def test_read_suppressions_keeps_malformed_suppressions():
    text = "a = 1  # noqa: NDF502 利用者の入力: 未設定は空\nb = 2  # noqa: NDF502\nc = 3  # noqa: E501\n"
    found = suppressions.read_suppressions(text, CODES)
    assert found[1] == [suppressions.Suppression(1, ("NDF502",), "利用者の入力", "未設定は空")]
    assert found[2] == [suppressions.Suppression(2, ("NDF502",), "", "")]
    assert 3 not in found


def suppression(label: str, reason: str = "理由", codes=("NDF502",)) -> suppressions.Suppression:
    return suppressions.Suppression(1, codes, label, reason)


def test_suppression_problem(rules):
    assert suppressions.suppression_problem(suppression("ファイル"), "NDF502", None, rules) is None
    assert suppressions.suppression_problem(suppression("上限", codes=("NDF201",)), "NDF201", None, rules) is None
    assert "形" in suppressions.suppression_problem(suppression("ファイル", ""), "NDF502", None, rules)
    assert "外せない" in suppressions.suppression_problem(suppression("ファイル"), "NDF701", None, rules)
    assert "上限" in suppressions.suppression_problem(suppression("上限"), "NDF502", None, rules)
    assert "境界の種類" in suppressions.suppression_problem(suppression("どこか"), "NDF502", None, rules)
    assert "内部" in suppressions.suppression_problem(suppression("ファイル"), "BLE001", ("KeyError",), rules)


def test_apply_splits_counted_allowed_and_unused(rules):
    found = {
        1: [suppression("ファイル")],
        2: [suppressions.Suppression(2, ("NDF701",), "ファイル", "理由")],
        5: [suppressions.Suppression(5, ("NDF502",), "ファイル", "理由")],
    }
    applied = suppressions.apply([(1, "NDF502"), (2, "NDF701"), (3, "NDF502")], found, {}, rules)
    assert applied.counted == [(2, "NDF701", "この規則は抑制コメントで外せない。直す"), (3, "NDF502", None)]
    assert [(m.line, code) for m, code in applied.unused] == [(5, "NDF502")]


def test_apply_uses_any_valid_suppression_on_the_line_and_says_the_first_problem_otherwise(rules):
    """現状固定（#7444 のリファクタリングの前に固定する）。"""
    malformed, elsewhere, valid = suppression("", ""), suppression("どこか"), suppression("ファイル")
    other_code = suppression("ファイル", codes=("NDF201",))

    def counted(*own: suppressions.Suppression) -> list[tuple[int, str, str | None]]:
        return suppressions.apply([(1, "NDF502")], {1: list(own)}, {}, rules).counted

    assert counted(malformed, valid) == []
    assert counted(malformed, elsewhere) == [(1, "NDF502", "抑制コメントの形が `<規則> <境界の種類>: <理由>` でない")]
    assert counted(other_code) == [(1, "NDF502", None)]


def test_apply_judges_an_except_by_the_types_caught_on_its_line(rules):
    """現状固定（#7444 のリファクタリングの前に固定する）。"""
    found = {n: [suppressions.Suppression(n, ("BLE001",), "ファイル", "理由")] for n in (1, 2)}
    applied = suppressions.apply([(1, "BLE001"), (2, "BLE001")], found, {1: ("KeyError",)}, rules)
    assert applied.counted == [(1, "BLE001", "内部の型だけを受ける except は直す（握りつぶさずに送出する）")]
    assert applied.unused == []


def test_apply_lists_each_unhit_code_of_a_well_formed_suppression_as_unused(rules):
    """現状固定（#7444 のリファクタリングの前に固定する）。"""
    several = suppression("ファイル", codes=("NDF502", "NDF201"))
    malformed = [suppressions.Suppression(2, ("NDF502",), "", ""), suppressions.Suppression(2, ("NDF502",), "ファイル", "")]
    applied = suppressions.apply([(1, "NDF502")], {1: [several], 2: malformed}, {}, rules)
    assert applied.counted == []
    assert applied.unused == [(several, "NDF201")]
