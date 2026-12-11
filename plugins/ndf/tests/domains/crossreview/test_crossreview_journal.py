"""指摘のジャーナル（drive.FindingJournal）の規則。外部の起動・git を使わずに確かめる。"""

from __future__ import annotations

from ._axes import CTX, axes

import pytest

from ndf.domains.crossreview import drive, journal as journal_mod, prior_decide
from ndf.domains.records.mvv_decide import REVIEW_FIXED_AT
from ndf.domains.crossreview import finish_decide as fin

IMPACT = "保存が止まり、利用者の入力が消える"


def _row(fid: str, text: str, round_no: int, outcome: str = fin.UNRESOLVED, reason=None, by="codex", section=None) -> dict:
    return {
        "id": fid,
        "key": text.lower(),
        "text": text,
        "section": section,
        "round": round_no,
        "outcome": outcome,
        "reason": reason,
        "by": by,
    }


def _told(text: str = "A", severity: str | None = "major", **other) -> dict:
    """相手役の指摘。`severity` は重さそのものでなく、表を引くとその重さになる軸の値を書く。"""
    return {"text": text, **axes(severity), "impact": IMPACT, "by": "codex", **other}


def _plain(rows) -> list[dict]:
    """行から発生の値（乱数）と直した時刻を外す。新しい行と再発の行は 12 字の発生の値を持ち、修正担当が直したと返した行は
    直した時刻を持つ。"""
    out = []
    for row in rows:
        row = dict(row)
        row.pop(journal_mod.RAISERS, None)  # 挙げた席は test_crossreview_experiment が確かめる
        occurrence = row.pop(journal_mod.OCCURRENCE, None)
        assert occurrence is None or len(occurrence) == 12
        fixed_at = row.pop(REVIEW_FIXED_AT, None)
        assert fixed_at is None or isinstance(fixed_at, str)
        out.append(row)
    return out


def test_enter_numbers_new_findings_per_round_and_ignores_duplicates_and_blanks() -> None:
    journal = drive.FindingJournal()
    raised = [
        {"text": " 一つ目 ", **axes("major"), "by": "codex", "section": "a.md#セクション", "impact": IMPACT},
        {"text": "一つ目", "by": "kiro"},
        {"text": "  ", "by": "kiro"},
        {"text": 3, "by": "kiro"},
        {"text": "二つ目", **axes("major"), "by": "kiro", "section": " ", "impact": IMPACT},
    ]
    assert journal.enter(1, raised, ctx=CTX) == frozenset({"一つ目", "二つ目"})
    raised_rows = {**DECIDED_MAJOR, "impact": IMPACT}
    assert all(len(r[journal_mod.OCCURRENCE]) == 12 for r in journal.rows.values())
    assert _plain(journal.rows.values()) == [
        {**_row("r1-1", "一つ目", 1, section="a.md#セクション"), **raised_rows},
        {**_row("r1-2", "二つ目", 1, by="kiro"), **raised_rows},
    ]


def test_enter_skips_deferred_findings_and_reopens_fixed_ones() -> None:
    journal = drive.FindingJournal([_row("r1-1", "直した", 1, fin.FIXED), _row("r1-2", "見送った", 1, fin.SKIPPED, "別で直す")])
    assert journal.enter(2, [{"text": "直した", "by": "kiro"}, {"text": "見送った", "by": "kiro"}], ctx=CTX) == frozenset(
        {"直した", "見送った"}
    )
    assert _plain(journal.rows.values()) == [_row("r1-1", "直した", 2), _row("r1-2", "見送った", 1, fin.SKIPPED, "別で直す")]
    # 再発した指摘は新しい発生の値を持ち、見送り済みの行は書き換えない（#4016）
    assert journal_mod.OCCURRENCE in journal.rows["r1-1"] and journal_mod.OCCURRENCE not in journal.rows["r1-2"]
    assert journal.skipped_texts() == ["見送った"]


def test_rows_without_an_id_are_not_taken_in() -> None:
    assert list(drive.FindingJournal([_row("r1-1", "a", 1), {"text": "id が無い"}, "x"]).rows) == ["r1-1"]


def test_pending_lists_open_findings_and_undecided_handed_items() -> None:
    journal = drive.FindingJournal([_row("r1-1", "a", 1), _row("rebuild-1", "b", 1, fin.FIXED), _row("rebuild-2", "c", 1)])
    handed = [fin.Handed("rebuild-1", "b"), fin.Handed("rebuild-2", "c"), fin.Handed("rebuild-3", "d")]
    open_, undecided = journal.pending(handed)
    assert [f["id"] for f in open_] == ["r1-1", "rebuild-2"]
    assert undecided == [fin.Handed("rebuild-2", "c"), fin.Handed("rebuild-3", "d")]


def test_apply_fix_takes_decided_outcomes_and_ignores_unknown_ids() -> None:
    journal = drive.FindingJournal([_row("r1-1", "a", 1), _row("r1-2", "b", 1)])
    items = [
        {"id": "r1-1", "outcome": fin.FIXED, "reason": "  "},
        {"id": "r1-2", "outcome": fin.UNRESOLVED},
        {"id": "nope", "outcome": fin.FIXED},
        {"id": "rebuild-1", "outcome": fin.SKIPPED, "reason": "後で", "defer": "filed"},
        "x",
    ]
    reported = journal.apply_fix(items, [fin.Handed("rebuild-1", "足す")], 2)
    assert reported == [items[0], items[2], items[3]]
    assert len(journal.rows["rebuild-1"][journal_mod.OCCURRENCE]) == 12
    assert _plain(journal.rows.values()) == [
        _row("r1-1", "a", 1, fin.FIXED),
        _row("r1-2", "b", 1),
        {
            "id": "rebuild-1",
            "key": None,
            "text": "足す",
            "section": None,
            "round": 2,
            "outcome": fin.SKIPPED,
            "reason": "後で",
            "by": "handed",
            "defer": "filed",
        },
    ]


def test_reopen_and_findings() -> None:
    journal = drive.FindingJournal(
        [_row("r1-1", "a", 1, fin.FIXED), _row("r1-2", "b", 1, fin.SKIPPED, "理由"), {"id": "x", "outcome": "?"}]
    )
    journal.reopen(["r1-1", "nope"])
    assert journal.rows["r1-1"]["outcome"] == fin.UNRESOLVED
    assert journal.findings() == (fin.Finding("r1-1", "a", fin.UNRESOLVED, None), fin.Finding("r1-2", "b", fin.SKIPPED, "理由"))


def test_enter_keeps_the_heaviest_severity_within_one_round() -> None:
    """PR 3944 の r1-5: 同じラウンドで同じ指摘が minor の後に major で返れば major を残し、収束の妨げに数える。"""
    journal = drive.FindingJournal()
    keys = journal.enter(
        1,
        [
            {"text": "A が止まる", **axes("minor"), "by": "codex"},
            {"text": "A が止まる", **axes("major"), "impact": IMPACT, "by": "kiro"},
        ],
        ctx=CTX,
    )
    [row] = journal.rows.values()
    assert row["severity"] == "major" and len(keys) == 1
    open_, _ = journal.pending(())
    assert [f["id"] for f in open_] == ["r1-1"]


# 重さを決めた軸と表の行（`_told` の既定の major の指摘が行に残す値）
DECIDED_MAJOR = {
    "effect": "wrong",
    "where": "main",
    "defenses": 0,
    "target": "code",
    "rule": "open",
    "decided_severity": "major",
    "severity": "major",
    "topic": "other",
    "repro": "落ちるテスト",
    "design_fault": "contradicts",
}


def test_issue_5271_raised_of_decides_the_severity_from_the_axes_and_keeps_them_in_the_row() -> None:
    """#5271（受け入れ条件 25）: 行は位置・3 つの軸・対象の種類・表の行・表で決めた重さ・1 文（前後の空白を除く）を持つ。"""
    got = journal_mod._raised({"text": "a", **axes("major"), "impact": f" {IMPACT} ", "path": "x.py", "line": 3}, CTX)
    assert got == {"path": "x.py", "line": 3, **DECIDED_MAJOR, "impact": IMPACT}


def test_issue_5271_the_severity_the_reviewer_writes_is_not_read() -> None:
    """#5271（受け入れ条件 1）: 相手役が `severity` だけを返した指摘は、軸の欠けで minor・注意になる。重い値でも軽い値でも同じ。"""
    for told in ({"text": "a", "severity": "critical", "impact": IMPACT}, {"text": "a", "severity": "重い", "impact": 3}, {"text": "a"}):
        got = journal_mod._raised(told, CTX)
        assert (got["severity"], got["decided_severity"], got["rule"]) == ("minor", "minor", "invalid_axes")
        assert not {"effect", "where", "defenses"} & set(got)
    # 軸が決める重さは、相手役の `severity` の値によらない
    assert journal_mod._raised({"text": "a", "severity": "nit", **axes("critical")}, CTX)["severity"] == "critical"


def test_issue_5271_enter_puts_a_finding_without_axes_in_a_minor_row_and_warns() -> None:
    """#5271（受け入れ条件 6）: 軸の無い指摘は minor の行になり、収束の妨げのキーに入らず、修正担当へ渡らず、注意に番号が載る。"""
    journal = drive.FindingJournal()
    keys = journal.enter(
        1, [{"text": "A", "severity": "critical", "impact": IMPACT, "by": "codex"}, {"text": "B", **axes("minor"), "by": "kiro"}], ctx=CTX
    )
    assert keys == frozenset()
    assert [(r["severity"], r["rule"]) for r in journal.rows.values()] == [("minor", "invalid_axes"), ("minor", "not_main")]
    assert journal.pending(()) == ([], [])
    assert len(journal.warnings) == 1 and "r1-1" in journal.warnings[0] and "r1-2" not in journal.warnings[0]


def test_issue_5271_enter_requires_the_context() -> None:
    """呼び忘れた `ctx` を黙って通すと、重さの無い行ができる。"""
    with pytest.raises(ValueError):
        drive.FindingJournal().enter(1, [_told()])


def test_issue_5271_the_impact_does_not_change_the_severity() -> None:
    """#5271: 1 文の有無は重さに使わない（今までは 1 文の無い major を minor へ下げていた）。"""
    journal = drive.FindingJournal()
    keys = journal.enter(1, [_told("A", impact=None), {"text": "B", **axes("critical"), "impact": " ", "by": "kiro"}], ctx=CTX)
    assert [(r["severity"], "impact" in r) for r in journal.rows.values()] == [("major", False), ("critical", False)]
    assert keys == frozenset({"a", "b"}) and len(journal.pending(())[0]) == 2


def test_issue_5271_reraised_within_a_round_keeps_the_heavier_report_with_its_axes_in_either_order() -> None:
    """#5271: 同じラウンドで同じ指摘が軽い・重いの順でも重い・軽いの順でも、重さと軸の値と表の行は重い報告のものになる。"""
    light = {"text": "A が止まる", **axes("minor"), "by": "codex"}
    heavy = {"text": "A が止まる", **axes("major"), "impact": IMPACT, "by": "kiro"}
    rows = []
    for raised in ([light, heavy], [heavy, light]):
        journal = drive.FindingJournal()
        assert len(journal.enter(1, raised, ctx=CTX)) == 1
        [row] = journal.rows.values()
        assert {k: row[k] for k in DECIDED_MAJOR} == DECIDED_MAJOR
        rows.append({k: row[k] for k in ("severity", "decided_severity", "rule", "effect", "where", "defenses", "target")})
    assert rows[0] == rows[1]


def test_issue_5271_a_lighter_report_in_a_later_round_does_not_change_the_row() -> None:
    journal = drive.FindingJournal()
    journal.enter(1, [_told("A")], ctx=CTX)
    journal.enter(2, [{"text": "A", **axes("minor"), "by": "kiro"}], ctx=CTX)
    [row] = journal.rows.values()
    assert {k: row[k] for k in DECIDED_MAJOR} == DECIDED_MAJOR


def test_issue_5271_fixed_finding_coming_back_keeps_its_impact_and_the_heavier_severity() -> None:
    """1 文つきの major で入って直した指摘が 1 文の無い報告で戻ると、未解決・major のまま前の 1 文を持つ。"""
    journal = drive.FindingJournal()
    journal.enter(1, [{"text": "A", **axes("major"), "impact": IMPACT, "path": "x.py", "line": 3, "by": "codex"}], ctx=CTX)
    journal.rows["r1-1"]["outcome"] = fin.FIXED
    journal.enter(2, [{"text": "A", **axes("major"), "path": "x.py", "line": 9, "by": "kiro"}], ctx=CTX)
    row = journal.rows["r1-1"]
    assert (row["outcome"], row["severity"], row["impact"], row["line"]) == (fin.UNRESOLVED, "major", IMPACT, 9)
    open_, _ = journal.pending(())
    assert [f["id"] for f in open_] == ["r1-1"]


def test_issue_4363_fixed_finding_coming_back_takes_the_impact_of_this_time() -> None:
    """直した指摘が戻ると、本文は行のまま、1 文と位置は今回のものになり、内容が行と同じなら判定役へ渡る。"""
    journal = drive.FindingJournal()
    journal.enter(1, [_told(path="x.py", line=3)], ctx=CTX)
    journal.rows["r1-1"]["outcome"] = fin.FIXED
    journal.enter(2, [_told(impact="別の経路で保存が止まる", path="y.py", line=5, by="kiro")], ctx=CTX)
    row = journal.rows["r1-1"]
    assert (row["text"], row["impact"], row["path"], row["line"]) == ("A", "別の経路で保存が止まる", "y.py", 5)
    assert journal.fresh == ["r1-1"]


def test_issue_4363_finding_coming_back_without_impact_stays_major_and_is_not_asked() -> None:
    """今回の 1 文が無いまま戻った指摘は重さを保ち、前の経路の 1 文で下げられないように判定役へ渡さない。"""
    journal = drive.FindingJournal()
    journal.enter(1, [{"text": "A", **axes("major"), "impact": IMPACT, "path": "x.py", "line": 3, "by": "codex"}], ctx=CTX)
    journal.rows["r1-1"]["outcome"] = fin.FIXED
    journal.enter(2, [{"text": "A", **axes("major"), "path": "y.py", "line": 5, "by": "kiro"}], ctx=CTX)
    assert journal.rows["r1-1"]["severity"] == "major" and journal.fresh == []


def test_issue_5271_carried_rows_are_not_decided_again() -> None:
    """引き継いだ行は表を引かず、軸と `decided_severity` を持たない。重要度の無い行は今のまま収束の妨げになり、
    相手役から出し直されても重さと軸の値を足さない。"""
    journal = drive.FindingJournal()
    journal.carry([prior_decide.Carried("t1", None, "A", None, None, None, None)])
    row = journal.rows["t1"]
    assert not {"severity", "decided_severity", "rule", "effect", "impact"} & set(row)
    assert [f["id"] for f in journal.pending(())[0]] == ["t1"]
    journal.enter(1, [{"text": "A", **axes("major"), "by": "codex"}], ctx=CTX)
    assert not {"decided_severity", "severity"} & set(row) or row["decided_severity"] == "major"


def test_issue_4363_enter_keeps_the_protect_kinds_of_the_reviewer() -> None:
    """#4363: 相手役の `protect` のうち保護の種類だけを行に残し、当たらない指摘と形の違う値はキーを持たない。"""
    journal = drive.FindingJournal()
    journal.enter(
        1,
        [
            {"text": "A", "protect": ["user_data", "速さ", "secret", "secret"], "by": "codex"},
            {"text": "B", "protect": [], "by": "codex"},
            {"text": "C", "protect": "secret", "by": "codex"},
            {"text": "D", "by": "codex"},
        ],
        ctx=CTX,
    )
    assert [r.get("protect") for r in journal.rows.values()] == [["secret", "user_data"], None, None, None]
    assert ["protect" in r for r in journal.rows.values()] == [True, False, False, False]


@pytest.mark.parametrize("rounds", [(1, 1), (1, 2)])
def test_issue_4363_reraised_finding_adds_protect_kinds_and_never_drops_them(rounds: tuple[int, int]) -> None:
    """#4363: 同じ指摘の出し直し（同じラウンドでも後のラウンドでも）は保護の種類を足し、`protect` の無い出し直しでは外さない。"""
    first, second = rounds
    journal = drive.FindingJournal()
    one = {"text": "A", "protect": ["user_data"], "by": "codex"}
    two = {"text": "A", "protect": ["authz"], "by": "kiro"}
    if first == second:
        journal.enter(first, [one, two], ctx=CTX)
    else:
        journal.enter(first, [one], ctx=CTX)
        journal.enter(second, [two], ctx=CTX)
    [row] = journal.rows.values()
    assert row["protect"] == ["authz", "user_data"]
    journal.enter(3, [{"text": "A", "by": "kiro"}], ctx=CTX)
    assert row["protect"] == ["authz", "user_data"]


def test_issue_4363_fixed_finding_coming_back_keeps_protect() -> None:
    """#4363: 直した指摘が `protect` を書かずに戻っても、行の保護の種類は残る。"""
    journal = drive.FindingJournal()
    journal.enter(1, [{"text": "A", **axes("major"), "impact": IMPACT, "protect": ["secret"], "by": "codex"}], ctx=CTX)
    journal.rows["r1-1"]["outcome"] = fin.FIXED
    journal.enter(2, [{"text": "A", **axes("major"), "impact": IMPACT, "by": "kiro"}], ctx=CTX)
    row = journal.rows["r1-1"]
    assert (row["outcome"], row["protect"]) == (fin.UNRESOLVED, ["secret"])


@pytest.mark.parametrize(
    ("protect", "route", "rule", "severity", "closed"),
    [
        ([], {}, "open", "major", False),
        (["secret"], {"attacker": "利用者の操作", "route": "入力から保存まで"}, "protect_open", "major", False),
        (["secret"], {}, "protect_unrouted", "nit", True),
    ],
    ids=["plain", "routed", "unrouted"],
)
def test_issue_5271_protect_is_decided_by_the_table_with_its_route(
    protect: list[str], route: dict, rule: str, severity: str, closed: bool
) -> None:
    """#5271: 保護の種類の指摘は、被害の原因と道筋があれば止める行（防御が無いとき）、無ければ nit で閉じる行に当たる。"""
    journal = drive.FindingJournal()
    keys = journal.enter(1, [_told("A", impact=IMPACT, protect=protect, **route)], ctx=CTX)
    [row] = journal.rows.values()
    assert (row["rule"], row["severity"], row.get("closed", False)) == (rule, severity, closed)
    assert keys == (frozenset({"a"}) if severity == "major" else frozenset())
    assert [r["text"] for r in journal.handable()] == (["A"] if severity == "major" else [])


def test_occurrence_is_new_for_each_raise_and_written_for_older_rows() -> None:
    """#4016: 指摘を初めて記録するとき（`enter`・`carry`・`apply_fix`）と再発で発生の値を書き、前のバージョンの行には
    `with_occurrences` が書く。同じ指摘の出し直し（直していない）は値を変えない。"""
    journal = drive.FindingJournal()
    journal.enter(1, [{"text": "A", "by": "codex"}, {"text": "B", "by": "codex"}], ctx=CTX)
    first = journal.rows["r1-1"][journal_mod.OCCURRENCE]
    assert first != journal.rows["r1-2"][journal_mod.OCCURRENCE]
    journal.enter(2, [{"text": "A", "by": "kiro"}], ctx=CTX)
    assert journal.rows["r1-1"][journal_mod.OCCURRENCE] == first
    journal.rows["r1-1"]["outcome"] = fin.FIXED
    journal.enter(3, [{"text": "A", "by": "kiro"}], ctx=CTX)
    assert journal.rows["r1-1"][journal_mod.OCCURRENCE] != first
    journal.carry([prior_decide.Carried("t9", 9, "C", "codex", "major", "a.py", 1)])
    assert len(journal.rows["t9"][journal_mod.OCCURRENCE]) == 12
    data = {"findings": [_row("r1-1", "a", 1), {**_row("r1-2", "b", 1), journal_mod.OCCURRENCE: "kept00000000"}]}
    assert journal_mod.with_occurrences(data)
    assert len(data["findings"][0][journal_mod.OCCURRENCE]) == 12 and data["findings"][1][journal_mod.OCCURRENCE] == "kept00000000"
    assert not journal_mod.with_occurrences(data)


# --- プロジェクト MVV に反する指摘 -----------------------------------------------------------

ITEMS = ("Mission", "Value 1", "Value 5", "P1", "C7")
V11, V12, ABSENT = "approved:11:aaa:ccc", "approved:12:bbb:ccc", "absent:::"


def _named(text: str, mvv: object = None, severity: str | None = "major", **more: object) -> dict:
    """相手役の指摘。`mvv` があれば、反する MVV の項目として書く。"""
    named = {} if mvv is None else {"mvv": mvv}
    return {"text": text, **axes(severity), "impact": IMPACT, "by": "codex", **named, **more}


def _entered(*raised: dict, mvv: str = V11) -> journal_mod.FindingJournal:
    journal = journal_mod.FindingJournal()
    journal.enter(1, raised, ITEMS, mvv, ctx=CTX)
    return journal


def _decide(journal: journal_mod.FindingJournal, outcome: str, mvv: str | None = V11, round_no: int = 1) -> None:
    """指摘 `r1-1` の修正の結果をマージする。"""
    journal.apply_fix([{"id": "r1-1", "outcome": outcome, "reason": "反しない"}], (), round_no, mvv=mvv)


def test_issue_5271_the_mvv_item_is_recorded_and_does_not_change_the_severity() -> None:
    """#5271（受け入れ条件 8）: MVV の項目に反する指摘も、重さは軸だけで決まる。項目と判定した MVV の識別子は記録に残る。
    項目の区分だけが違う 2 件は同じ重さになる（不変条件 I2）。"""
    journal = journal_mod.FindingJournal()
    assert journal.enter(1, [_named("A", "Value 5", "minor"), _named("B", None, "minor")], ITEMS, V11, ctx=CTX) == frozenset()
    a, b = journal.rows.values()
    assert (a["mvv"], a["judged_mvv"]) == ("Value 5", V11) and "mvv" not in b
    assert {k: a[k] for k in ("severity", "decided_severity", "rule")} == {k: b[k] for k in ("severity", "decided_severity", "rule")}
    assert a["severity"] == "minor" and journal.handable() == [] and journal.warnings == []
    assert "mvv_pinned" not in a and "unpinned_severity" not in a


@pytest.mark.parametrize("severity", ["major", "critical"])
def test_issue_5271_a_blocking_mvv_finding_without_impact_is_not_warned_about(severity: str) -> None:
    """1 文は重さに使わないので、1 文の無い MVV の指摘も重いまま修正担当へ渡り、1 文についての注意は出ない。"""
    journal = _entered(_named("A", "Value 5", severity, impact=" "))
    [row] = journal.handable()
    assert row["severity"] == severity and journal.warnings == []


@pytest.mark.parametrize("value", ["P9", "Value", 5, ["Value 5"]])
def test_unknown_mvv_item_is_an_ordinary_finding_with_a_warning(value: object) -> None:
    journal = _entered(_named("A", value, "minor"), _named("B", " "))
    [a, b] = journal.rows.values()
    assert (a["severity"], "mvv" in a, "judged_mvv" in a) == ("minor", False, False)
    assert [r["text"] for r in journal.handable()] == ["B"]
    [warning] = journal.warnings
    assert "r1-1" in warning and "r1-2" not in warning
    # 注意は次のラウンドへ持ち越さない。MVV が承認されていなければ、項目が書かれていても注意しない
    journal.enter(2, [_named("A", value, "minor")], (), ABSENT, ctx=CTX)
    assert journal.warnings == []


def test_first_item_in_the_mvv_is_kept_for_a_finding_named_with_two_values() -> None:
    got = [_entered(*(_named("A", m) for m in order)).rows["r1-1"]["mvv"] for order in (("Value 5", "Value 1"), ("Value 1", "Value 5"))]
    assert got == ["Value 1", "Value 1"]


def test_handable_omits_decided_and_light_findings() -> None:
    journal = _entered(_named("A", "Value 5"), _named("B"), _named("C", severity="nit"), _named("D"))
    journal.apply_fix([{"id": "r1-2", "outcome": fin.FIXED}, {"id": "r1-4", "outcome": fin.SKIPPED, "reason": "別"}], (), 1, mvv=V11)
    assert [r["text"] for r in journal.handable()] == ["A"]


@pytest.mark.parametrize(
    ("skipped_at", "now", "listed"),
    [
        (V11, V11, True),
        (V11, V12, False),
        (V11, ABSENT, False),
        (ABSENT, V11, False),
        # 識別子の無い見送り（前のバージョンの NDF が書いた）は、MVV が無い間だけ同じとみなす
        (None, ABSENT, True),
        (None, V11, False),
        (None, "unapproved:::", False),
    ],
)
def test_only_findings_deferred_under_the_same_mvv_stay_deferred(skipped_at: str | None, now: str, listed: bool) -> None:
    """見送り済みの一覧に載せる（出し直さないよう求める）のは同じ MVV での見送りだけで、違う MVV での見送りは出し直されたら判定し直す。"""
    journal = _entered(_named("A"))
    _decide(journal, fin.SKIPPED, skipped_at)
    assert journal.skipped_texts(now) == (["A"] if listed else [])
    keys = journal.enter(2, [_named("A", path="b.py", line=3)], ITEMS, now, ctx=CTX)
    [row] = journal.rows.values()
    assert len(keys) == 1 and row["outcome"] == (fin.SKIPPED if listed else fin.UNRESOLVED)
    assert journal.revived == ([] if listed else ["r1-1"])
    assert ("path" in row, "skipped_mvv" in row) == (not listed, listed and skipped_at is not None)


def test_deferring_records_the_mvv_and_fixing_forgets_it() -> None:
    journal = _entered(_named("A"))
    for outcome, mvv, want in [(fin.SKIPPED, V11, V11), (fin.SKIPPED, V12, V12), (fin.SKIPPED, None, None), (fin.SKIPPED, V11, V11)]:
        _decide(journal, outcome, mvv)
        assert journal.rows["r1-1"].get("skipped_mvv") == want
    _decide(journal, fin.FIXED)
    assert "skipped_mvv" not in journal.rows["r1-1"]


def test_issue_4090_6_item_of_an_earlier_mvv_is_judged_again() -> None:
    """前の MVV で `P1` に当たった指摘が、今の MVV で Value の項目に反すると出し直されたら、今の項目で判定し直して修正担当へ渡す。"""
    journal = _entered(_named("A", "P1"))
    assert len(journal.enter(2, [_named("A", "Value 5")], ITEMS, V12, ctx=CTX)) == 1
    [row] = journal.handable()
    assert (row["mvv"], row["severity"], row["judged_mvv"]) == ("Value 5", "major", V12)
    assert row["mvv_history"] == [{"judged_mvv": V11, "mvv": "P1", "outcome": fin.UNRESOLVED}]
    # 同じ MVV で出し直されても履歴は増えない
    journal.enter(3, [_named("A", "Value 5")], ITEMS, V12, ctx=CTX)
    assert len(row["mvv_history"]) == 1
    # 次に MVV が変わったときは、前の履歴に足す
    journal.restate("approved:13:ddd:ccc")
    assert [h["mvv"] for h in row["mvv_history"]] == ["P1", "Value 5"]


@pytest.mark.parametrize("severity", ["minor", "major"])
def test_issue_4090_6_judgement_of_an_earlier_mvv_is_dropped_and_the_severity_stays(severity: str) -> None:
    """前の MVV の判定は、今の MVV で項目なしに出し直されたら外れて履歴に残る。重さは MVV によらず軸の値のまま（#5271）。"""
    journal = _entered(_named("A", "Value 5", severity))
    _decide(journal, fin.FIXED)
    keys = journal.enter(2, [_named("A", severity=severity)], ITEMS, V12, ctx=CTX)
    [row] = journal.rows.values()
    assert (row["severity"], row["outcome"], len(keys)) == (severity, fin.UNRESOLVED, int(severity == "major"))
    assert not {"mvv", "judged_mvv"} & set(row)
    assert row["mvv_history"] == [{"judged_mvv": V11, "mvv": "Value 5", "outcome": fin.FIXED}]


def test_held_severity_remembers_the_heaviest_one_before_holding() -> None:
    journal = _entered(_named("A", "Value 5", "minor"), _named("A", severity="critical"))
    journal.restate(V12)
    assert journal.rows["r1-1"]["severity"] == "critical"


def test_issue_4090_6_restate_drops_classifications_of_an_earlier_mvv() -> None:
    """MVV が変わったら、出し直されない指摘の分類も外して履歴に残す。終わり方は変えず、同じ MVV の指摘はそのまま残す。"""
    journal = _entered(_named("A", "P1", "minor"), _named("B", "Value 5", "minor"), _named("C"), _named("D", "Value 1"))
    journal.apply_fix([{"id": "r1-2", "outcome": fin.SKIPPED, "reason": "反しない"}, {"id": "r1-4", "outcome": fin.FIXED}], (), 1, mvv=V11)
    assert journal.restate(V11) == []
    assert journal.restate(V12) == ["r1-1", "r1-2", "r1-4"]
    rows = journal.rows
    assert all(not {"mvv", "mvv_pinned", "judged_mvv", "unpinned_severity"} & set(r) for r in rows.values())
    assert [(r["outcome"], r["severity"]) for r in rows.values()] == [
        (fin.UNRESOLVED, "minor"),
        (fin.SKIPPED, "minor"),
        (fin.UNRESOLVED, "major"),
        (fin.FIXED, "major"),
    ]
    assert rows["r1-2"]["mvv_history"] == [{"judged_mvv": V11, "mvv": "Value 5", "outcome": fin.SKIPPED, "skipped_mvv": V11}]
    assert "mvv_history" not in rows["r1-3"]
    assert [r["text"] for r in journal.handable()] == ["C"]
    assert journal.restate(V12) == []


def test_findings_carry_the_mvv_item() -> None:
    journal = _entered(_named("A", "Value 5"), _named("B", "P1"), _named("C"))
    assert [f.mvv for f in journal.findings()] == ["Value 5", "P1", None]


def test_result_for_a_finding_made_by_ndf_is_not_taken_as_its_outcome() -> None:
    """NDF が機械で確かめて作った指摘は、修正担当の結果では閉じない。理由だけ残し、マージした件に数えない（#4109）。"""
    rows = [_row("n1", "根拠の行の誤り", 1, by="ndf"), _row("n2", "もう 1 つの誤り", 1, by="ndf"), _row("r1-1", "a", 1)]
    journal = journal_mod.FindingJournal(rows)
    items = [
        {"id": "n1", "outcome": fin.FIXED},
        {"id": "r1-1", "outcome": fin.FIXED},
        {"id": "n2", "outcome": fin.SKIPPED, "reason": "誤りでない"},
    ]
    assert journal.apply_fix(items, (), 1, mvv=V11) == [items[1]]
    assert [(r["outcome"], r["reason"]) for r in journal.rows.values()] == [
        (fin.UNRESOLVED, None),
        (fin.UNRESOLVED, None),
        (fin.FIXED, None),
    ]
    assert (journal.rows["n2"]["fixer_reason"], "skipped_mvv" in journal.rows["n2"]) == ("誤りでない", False)


def test_finding_on_an_approval_required_operation_is_handed_to_the_fixer_and_closed_by_its_result() -> None:
    """必ず人の承認が要る操作（`P1`）に当たる指摘も、ほかの指摘と同じく修正担当へ渡り、未解決の間は収束を止め、結果で閉じる。"""
    journal = _entered(_named("A", "P1"), _named("B"))
    assert [r["text"] for r in journal.handable()] == ["A", "B"]
    items = [{"id": "r1-1", "outcome": fin.FIXED}, {"id": "r1-2", "outcome": fin.FIXED}]
    assert journal.apply_fix(items, (), 1, mvv=V11) == items
    assert [r["outcome"] for r in journal.rows.values()] == [fin.FIXED, fin.FIXED]


def test_reviewer_finding_with_the_same_text_does_not_classify_a_finding_made_by_ndf() -> None:
    row = _row("n1", "根拠の行の誤り", 1, by="ndf")
    journal = journal_mod.FindingJournal([row])
    journal.enter(2, [_named("根拠の行の誤り", "P1")], ITEMS, V11, ctx=CTX)
    assert "mvv" not in journal.rows["n1"] and [r["id"] for r in journal.handable()] == ["n1"]


# --- MVV の根拠の記述の誤り --------------------------------------------------------------------


def _error(path: str = "doc.md", line: int = 3, cited: str = "Value 5", kind: str = "version", **other) -> dict:
    return {"path": path, "line": line, "cited": cited, "kind": kind, "version": 1, "unknown": [], "text": f"{path} の {cited}", **other}


def test_citation_key_is_made_of_the_place_the_item_and_the_kind() -> None:
    """行・バージョン・指摘の文が変わっても同じ誤りとみなし、文書・引いた項目・種類のどれかが違えば別の誤りとみなす。"""
    key = journal_mod.citation_key(_error())
    assert key == journal_mod.citation_key(_error(line=9, version=2, text="別の文"))
    others = [_error(path="other.md"), _error(cited="Value 6"), _error(kind="format"), _error(path='doc.md","Value 5', cited="")]
    assert len({key, *map(journal_mod.citation_key, others)}) == 5


def test_citation_errors_become_findings_for_the_fixer() -> None:
    """誤りは、P の番号を引いていても MVV の項目の分類を持たない重い指摘になり、修正担当へ渡す。同じ誤りが 2 行にあれば 1 件で、
    最初の行を指す。"""
    journal = drive.FindingJournal([_row("r2-1", "相手役の指摘", 2)])
    errors = [_error(cited="P1", unknown=["P1"]), _error(cited="P1", line=8), _error(cited="Value 5")]
    assert journal.ingest_citations(errors, V11, 2)
    [first, second] = [journal.rows["r2-n1"], journal.rows["r2-n2"]]
    assert (first["cited"], first["unknown"], first["line"], second["cited"]) == ("P1", ["P1"], 3, "Value 5")
    assert (first["severity"], first["judged_mvv"], first["by"]) == ("major", V11, "ndf")
    assert not {"mvv", "mvv_pinned"} & set(first)
    assert [f["id"] for f in journal.handable()] == ["r2-1", "r2-n1", "r2-n2"]
    assert [f.by_ndf for f in journal.findings()] == [False, True, True]
    assert journal.enter(2, [{"text": "次の指摘", "by": "kiro"}], ctx=CTX) is not None and "r2-2" in journal.rows


def test_the_same_citation_errors_change_nothing() -> None:
    journal = drive.FindingJournal()
    assert journal.ingest_citations([_error()], V11, 1)
    assert not journal.ingest_citations([_error()], V11, 1)
    assert not journal.ingest_citations(None, V11, 1)
    assert not drive.FindingJournal([_row("r1-1", "a", 1)]).ingest_citations([], V11, 1)


def test_only_the_check_decides_whether_a_citation_error_is_fixed() -> None:
    """見つかった誤りは未解決のまま（位置は今のラウンドのもの）、見つからなければ直したとする。確かめられなければ変えない。
    MVV が変わっても、同じ誤りは元の指摘のまま今の MVV の指摘にする。"""
    journal = drive.FindingJournal()
    journal.ingest_citations([_error()], V11, 1)
    occurrence = journal.rows["r1-n1"][journal_mod.OCCURRENCE]
    assert journal.ingest_citations([_error(line=9)], V11, 2)
    row = journal.rows["r1-n1"]
    assert (row["outcome"], row["line"], row["round"], row[journal_mod.OCCURRENCE]) == (fin.UNRESOLVED, 9, 2, occurrence)
    assert not journal.ingest_citations(None, V11, 3) and row["outcome"] == fin.UNRESOLVED
    journal.restate(V12)
    assert journal.ingest_citations([_error(line=9)], V12, 2) and (list(journal.rows), row["judged_mvv"]) == (["r1-n1"], V12)
    assert journal.ingest_citations([], V11, 3)
    assert (row["outcome"], row["judged_mvv"]) == (fin.FIXED, V11)


def test_citation_error_that_comes_back_is_open_again_with_a_new_occurrence() -> None:
    """直ったとした誤りがまた見つかれば、新しい発生として未解決へ戻す（解決済みの古いスレッドに結び付けない）。"""
    journal = drive.FindingJournal()
    journal.ingest_citations([_error()], V11, 1)
    occurrence = journal.rows["r1-n1"][journal_mod.OCCURRENCE]
    journal.ingest_citations([], V11, 2)
    assert journal.ingest_citations([_error(line=9)], V11, 3)
    row = journal.rows["r1-n1"]
    assert (row["outcome"], row["line"], row["round"]) == (fin.UNRESOLVED, 9, 3)
    assert row[journal_mod.OCCURRENCE] != occurrence and journal.revived == ["r1-n1"]


def test_open_citation_error_keeps_its_place_when_the_head_has_no_round() -> None:
    """ラウンドの記録に無いコミットで見つけた行の番号は、未解決の指摘の位置にしない。"""
    journal = drive.FindingJournal()
    journal.ingest_citations([_error()], V11, 1)
    assert not journal.ingest_citations([_error(line=9)], V11, 2, recorded=False)
    assert (journal.rows["r1-n1"]["line"], journal.rows["r1-n1"]["round"]) == (3, 1)


def test_finding_without_a_key_is_replaced_by_a_new_one() -> None:
    """誤りを見分ける値を持たない NDF の指摘（PR の記録から戻したもの）は解決とし、同じ誤りは新しい指摘として 1 回だけ足す。"""
    journal = drive.FindingJournal([_row("t77", "doc.md の Value 5", 0, by="ndf")])
    assert journal.ingest_citations([_error()], V11, 1)
    assert not journal.ingest_citations([_error()], V11, 1)
    assert {fid: f["outcome"] for fid, f in journal.rows.items()} == {"t77": fin.FIXED, "r1-n1": fin.UNRESOLVED}


# --- 未解決の指摘の確かめ直し（#4850 の決定 9・不変条件 I7）----------------------------------


def _held(fid: str, severity: str = "major", **other) -> dict:
    return {**_row(fid, f"指摘 {fid}", 1, by="codex"), "severity": severity, **other}


def _resolved(*ids: str, seats=("codex", "kiro")) -> dict[str, frozenset[str]]:
    return {seat: frozenset(ids) for seat in seats}


def test_recheck_rows_are_the_open_findings_an_ai_may_close() -> None:
    journal = drive.FindingJournal(
        [
            _held("r1-1"),
            _held("r1-2", "critical"),
            _held("r1-3", "minor"),
            _held("r1-4", outcome=fin.FIXED),
            _held("r1-n1", by="ndf"),
            _held("r1-6", parked=True),
        ]
    )
    assert [r["id"] for r in journal.recheck_rows()] == ["r1-1", "r1-2"]


def test_apply_resolved_closes_the_findings_every_seat_listed() -> None:
    journal = drive.FindingJournal([_held("r1-1"), _held("r1-2")])
    got = journal.apply_resolved(_resolved("r1-1", "r9-9"), ["codex", "kiro"], True, frozenset())
    assert got == ["r1-1"]
    row = journal.rows["r1-1"]
    assert (row["outcome"], row["reason"]) == (fin.FIXED, journal_mod.RECHECKED)
    assert isinstance(row[REVIEW_FIXED_AT], str)
    assert journal.rows["r1-2"]["outcome"] == fin.UNRESOLVED


@pytest.mark.parametrize(
    ("resolved", "head_ok", "raised"),
    [
        ({"codex": frozenset({"r1-1"}), "kiro": frozenset()}, True, frozenset()),
        ({"codex": frozenset({"r1-1"})}, True, frozenset()),
        (_resolved("r1-1"), False, frozenset()),
        (_resolved("r1-1"), True, frozenset({"指摘 r1-1"})),
    ],
    ids=["1 席だけ", "1 席の結果が無い", "別の HEAD の回答", "同じラウンドで出し直し"],
)
def test_apply_resolved_keeps_the_finding_open_unless_every_condition_holds(resolved, head_ok, raised) -> None:
    journal = drive.FindingJournal([{**_held("r1-1"), "key": "指摘 r1-1"}])
    assert journal.apply_resolved(resolved, ["codex", "kiro"], head_ok, raised) == []
    assert journal.rows["r1-1"]["outcome"] == fin.UNRESOLVED


def test_apply_resolved_never_closes_ndf_or_parked_findings() -> None:
    rows = [_held("r1-n1", by="ndf"), _held("r1-2", parked=True)]
    journal = drive.FindingJournal(rows)
    before = [dict(r) for r in journal.rows.values()]
    assert journal.apply_resolved(_resolved("r1-n1", "r1-2"), ["codex", "kiro"], True, frozenset()) == []
    assert list(journal.rows.values()) == before


# --- 新しい指摘の出所（#4850 の決定 10）-------------------------------------------------------


def test_mark_origins_writes_the_origin_on_the_named_rows() -> None:
    journal = drive.FindingJournal([_held("r1-1"), _held("r2-1")])
    journal.mark_origins({"r2-1": "fix"})
    assert journal.rows["r2-1"]["origin"] == "fix" and "origin" not in journal.rows["r1-1"]


def test_arrived_lists_new_and_returned_findings_and_a_returned_one_drops_its_old_origin() -> None:
    journal = drive.FindingJournal([_row("r1-1", "直した", 1, fin.FIXED), _row("r1-2", "残る", 1)])
    journal.rows["r1-1"]["origin"] = "earlier"
    journal.enter(3, [_told("直した"), _told("残る"), _told("新しい")], ctx=CTX)
    # 戻った指摘は今のラウンドの行になるので、新しい指摘の番号はその次になる
    assert journal.arrived == frozenset({"r1-1", "r3-2"})
    assert "origin" not in journal.rows["r1-1"]


def test_issue_5271_a_routed_protect_finding_with_a_missing_axis_is_filled_with_the_heaviest_value_and_warned() -> None:
    """#5271（受け入れ条件 6）: 被害の原因と道筋を書いた保護の種類の指摘は、欠けた軸だけを最も重い側の値で補って重さを決め、補った軸の名前と
    注意（指摘の番号）が残る。書かれた軸の値はそのまま使う。"""
    journal = drive.FindingJournal()
    told = {"text": "A", "effect": "wrong", "protect": ["secret"], "attacker": "利用者の操作", "route": "入力から保存まで", "by": "codex"}
    assert journal.enter(1, [told], ctx=CTX) == frozenset({"a"})
    [row] = journal.rows.values()
    assert (row["effect"], row["where"], row["defenses"], row["filled"]) == ("wrong", "main", 0, ["where", "defenses"])
    assert (row["rule"], row["severity"]) == ("protect_open", "major")
    assert len(journal.warnings) == 1 and "r1-1" in journal.warnings[0]
