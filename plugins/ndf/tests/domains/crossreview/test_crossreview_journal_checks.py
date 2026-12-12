"""ジャーナルの、判定役の確認で下げる・解除する規則（#4363）。"""

from __future__ import annotations

from ._axes import CTX, axes

import pytest

from ndf.domains.crossreview import drive, journal as journal_mod, leftover_decide, severity_decide, verify_decide
from ndf.domains.crossreview import finish_decide as fin

from .test_crossreview_journal import IMPACT, ITEMS, V11, _row, _told

# --- 判定役の確認（#4363） ---------------------------------------------------------------------


def _answered(fid: str = "r1-1", main_flow=False, tracks=(), **other) -> dict:
    return {fid: verify_decide.Verdict(fid, main_flow, reason="呼ぶ経路が無い", tracks=tuple(tracks), **other)}


def _lowered(**other):
    """判定役が成り立たないとして下げた指摘を 1 件持つジャーナルと、その行。"""
    journal = drive.FindingJournal()
    journal.enter(1, [_told(**other)], ITEMS, V11, ctx=CTX)
    journal.apply_checks(["r1-1"], _answered(), CTX)
    return journal, journal.rows["r1-1"]


def test_issue_4363_enter_remembers_the_new_and_revived_findings() -> None:
    journal = drive.FindingJournal()
    journal.enter(1, [_told("A"), _told("B"), _told("A")], ctx=CTX)
    assert journal.fresh == ["r1-1", "r1-2"]
    journal.apply_fix([{"id": "r1-1", "outcome": fin.FIXED}], [], 1)
    journal.enter(2, [_told("A"), _told("B"), _told("C")], ctx=CTX)
    # 戻った A はラウンド 2 の指摘に数えるので、新しい C の番号は r2-2 になる
    assert journal.fresh == ["r1-1", "r2-2"]
    assert [journal.rows[fid]["text"] for fid in journal.fresh] == ["A", "C"]
    journal.enter(3, [], ctx=CTX)
    assert journal.fresh == []


@pytest.mark.parametrize("severity", ["major", "critical"])
def test_issue_4363_3_finding_that_does_not_hold_is_lowered_and_not_handed(severity: str) -> None:
    journal = drive.FindingJournal()
    journal.enter(1, [_told(severity=severity)], ctx=CTX)
    checked = journal.apply_checks(["r1-1"], _answered(tracks=("delivered",)), CTX)
    row = journal.rows["r1-1"]
    assert (row["severity"], row["decided_severity"]) == ("minor", severity)
    assert row["check"] == {
        **{"main_flow": False, "no_defense": None, "defense_at": [], "route_holds": None, "causes": None},
        **{"attacker": "", "route": "", "reason": "呼ぶ経路が無い", "tracks": ["delivered"]},
        **{"lowered": True, "rule": "not_main"},
    }
    assert journal.pending([]) == ([], [])
    assert checked == journal_mod.Checked(frozenset({row["key"]}))


def test_issue_4363_4_finding_that_holds_keeps_its_severity() -> None:
    journal = drive.FindingJournal()
    journal.enter(1, [_told()], ctx=CTX)
    checked = journal.apply_checks(["r1-1"], _answered(main_flow=True), CTX)
    row = journal.rows["r1-1"]
    assert (row["severity"], row["check"]["main_flow"], row["check"]["lowered"]) == ("major", True, False)
    assert journal.handable() == [row] and checked == journal_mod.Checked(fresh=frozenset({"r1-1"}))


@pytest.mark.parametrize("verdicts", [{}, _answered(main_flow=None, tracks=("secret",))])
def test_issue_4363_unconfirmed_finding_keeps_its_severity(verdicts: dict) -> None:
    """判断できない回答は重さを変えない。示した保護の種類は、根拠（被害の原因と道筋）が無いので行に足さず `check` に残す。"""
    journal = drive.FindingJournal()
    journal.enter(1, [_told()], ctx=CTX)
    checked = journal.apply_checks(["r1-1"], verdicts, CTX)
    row = journal.rows["r1-1"]
    assert (row["severity"], "protect" in row) == ("major", False)
    assert leftover_decide.finding_kinds(row) == (frozenset({"secret"}) if verdicts else frozenset())
    assert checked == journal_mod.Checked(unconfirmed=frozenset({"r1-1"}), fresh=frozenset({"r1-1"}))


@pytest.mark.parametrize("answer", [{"main_flow": False, "reason": ""}, {"no_defense": False, "reason": "読んだ"}, {"main_flow": 1}])
def test_issue_4363_invalid_answer_leaves_only_its_protect_kinds(answer: dict) -> None:
    """#4363: 不正な回答は確認の結果にせず重要度を保つが、示した保護の種類は残す。"""
    journal = drive.FindingJournal()
    journal.enter(1, [_told()], ctx=CTX)
    answers = verify_decide.read([{"id": "r1-1", "tracks": ["secret", "delivered"], **answer}], ["r1-1"])
    checked = journal.apply_checks(["r1-1"], answers.verdicts, CTX)
    row = journal.rows["r1-1"]
    assert (row["severity"], row["check"]["tracks"], row["check"]["lowered"]) == ("major", ["secret"], False)
    assert "rule" not in row["check"] and len(answers.warnings) == 1
    assert checked.unconfirmed == frozenset({"r1-1"})


# --- 当て直しと引き直し（#5271 の決定 5） ---------------------------------------------------------

GROUNDS = {"attacker": "利用者の操作", "route": "入力から保存まで"}
PROTECTED = {"protect": ["user_data"], **GROUNDS}
PROCEDURE = {"path": "skills/a/SKILL.md", "effect": "wrong", "where": "rare", "defenses": 1}
NO_FACT = {"main_flow": None}
ONE, TWO = ({"main_flow": None, "no_defense": False, "defense_at": at} for at in (("a.py:1",), ("a.py:1", "b.py:2")))


@pytest.mark.parametrize(
    "severity, told, answer, after, rule",
    [
        ("major", {}, ONE, "minor", "defended"),
        ("major", {}, {}, "minor", "not_main"),
        ("critical", PROTECTED, ONE, "critical", "protect_open"),
        ("critical", PROTECTED, TWO, "minor", "protect_defended"),
        ("critical", PROTECTED, {}, "critical", "protect_open"),
        ("critical", {"path": "issues/1/design.md"}, {"tracks": ("user_data",), **GROUNDS}, "critical", "protect_open"),
        ("critical", {"path": "issues/1/design.md"}, {"tracks": ("user_data",), "attacker": "利用者の操作"}, "minor", "not_main"),
        ("major", PROCEDURE, {"causes": True, **ONE, "main_flow": False}, "major", "procedure"),
        ("major", PROCEDURE, {"causes": False, "main_flow": None}, "minor", "procedure_unfounded"),
        ("critical", PROTECTED, {"main_flow": None, "route_holds": False}, "minor", "protect_never"),
        ("critical", {}, {"main_flow": None, "tracks": ("user_data",), **GROUNDS}, "critical", "protect_open"),
        ("major", {"mvv": "C7"}, {}, "minor", "not_main"),
    ],
)
def test_issue_5271_7_answers_redraw_the_severity(severity: str, told: dict, answer: dict, after: str, rule: str) -> None:
    """設計書の「判定役の回答」の期待値の表（`found` の行は別のテスト）と、MVV の項目の付いた指摘。"""
    journal = drive.FindingJournal()
    journal.enter(1, [_told(**{**axes(severity), **told})], ITEMS, V11, ctx=CTX)
    row = journal.rows["r1-1"]
    before, drawn = row["severity"], row["rule"]
    assert before == severity and journal.fresh == ["r1-1"]
    checked = journal.apply_checks(["r1-1"], _answered(**answer), CTX)
    assert (row["severity"], severity_decide.rule_of(row), row["check"]["lowered"]) == (after, rule, after == "minor")
    assert (row["decided_severity"], row["rule"]) == (before, drawn)
    assert row.get("tracks", []) == [] and checked.fresh == (frozenset() if after == "minor" else frozenset({"r1-1"}))


def test_issue_5271_7_the_judges_kinds_with_grounds_are_written_to_the_row() -> None:
    journal = drive.FindingJournal()
    journal.enter(1, [_told(**axes("critical"))], ctx=CTX)
    journal.apply_checks(["r1-1"], _answered(main_flow=None, tracks=("user_data", "delivered"), **GROUNDS), CTX)
    row = journal.rows["r1-1"]
    assert {key: row[key] for key in PROTECTED} == PROTECTED
    assert (row["rule"], row["check"]["rule"], row["check"]["tracks"]) == ("open", "protect_open", ["user_data", "delivered"])


def test_issue_5271_7_inherited_protect_without_a_route_is_not_closed() -> None:
    """保護の種類だけを引き継いだ行は、引き直しで閉じず、保護の種類を除いた重さになり、種類は残る。"""
    journal = drive.FindingJournal()
    journal.enter(1, [_told()], ctx=CTX)
    journal.merge_marks("r1-1", {"protect": ["secret"]}, (), None)
    journal.apply_checks(["r1-1"], _answered(), CTX)
    row = journal.rows["r1-1"]
    assert (row["severity"], row["check"]["rule"], row["protect"]) == ("minor", "not_main", ["secret"])
    assert "closed" not in row and row["outcome"] == fin.UNRESOLVED


def test_issue_5271_revived_finding_carried_without_axes_is_redrawn_with_the_new_report() -> None:
    """前の実行から引き継いだ行は軸の値を持たないので、戻ったときに止める報告の値を受け取り、その値で引き直す。"""
    journal = drive.FindingJournal([{**_row("p-1", "A", 0), "severity": "critical", "outcome": fin.FIXED}])
    journal.enter(1, [_told(**PROTECTED)], ctx=CTX)
    row = journal.rows["p-1"]
    assert (row["severity"], row["decided_severity"], row["effect"], journal.fresh) == ("critical", "critical", "wrong", ["p-1"])
    checked = journal.apply_checks(["p-1"], _answered("p-1"), CTX)
    # `wrong` の保護の種類は稀な場合でも止める。止める重さのままでも、引き継いだ重さでなく引き直した重さにする
    assert (row["severity"], row["decided_severity"], row["check"]["rule"]) == ("major", "critical", "protect_open")
    assert row["check"]["lowered"] is False
    assert (checked.returned, checked.fresh) == (frozenset({"p-1"}), frozenset())


def _found(**other) -> dict:
    return {"text": "別の手順が利用者のデータを消す", **axes("critical"), **PROTECTED, "impact": "入力が消える", **other}


def _judged_procedure(told: list, found: dict, causes=False, **other) -> tuple:
    journal = drive.FindingJournal()
    journal.enter(1, [_told(**{**PROCEDURE, "where": "main"}), *told], ITEMS, V11, ctx=CTX)
    answer = _answered(main_flow=None, causes=causes, found=found, **other)
    return journal, journal.apply_checks(["r1-1"], answer, CTX)


@pytest.mark.parametrize("defenses, severity, rule", [(0, "critical", "protect_open"), (2, "minor", "protect_defended")])
@pytest.mark.parametrize("causes", [False, None])
def test_issue_5271_7_found_becomes_its_own_row(causes, defenses: int, severity: str, rule: str) -> None:
    """`found` は元の行に混ぜず、自分の値だけで表を引く。元の行に、同じ回答の保護の種類を足さない。"""
    grounds = {} if causes is None else {"tracks": ("user_data",), **GROUNDS}
    journal, checked = _judged_procedure([], _found(defenses=defenses, by="codex"), causes, **grounds)
    first, new = journal.rows["r1-1"], journal.rows["r1-1.found"]
    assert (first["severity"], severity_decide.rule_of(first)) == (
        ("minor", "procedure_unfounded") if causes is False else ("major", "procedure")
    )
    assert "protect" not in first and first["check"]["tracks"] == [] and "found" not in first["check"]
    assert (new["severity"], new["rule"], new["round"], new["by"]) == (severity, rule, 1, "verify")
    assert "raisers" not in new and "r1-1.found" not in journal.fresh
    heavy = severity == "critical"
    assert ("r1-1.found" in checked.fresh) is heavy and (new["key"] in journal.heavy_keys()) is heavy
    assert (new in journal.handable()) is heavy


@pytest.mark.parametrize("severity, after", [("minor", "critical"), ("critical", "critical")])
def test_issue_5271_7_found_with_a_known_text_is_merged_into_its_row(severity: str, after: str) -> None:
    same = _told("別の手順が利用者のデータを消す", severity, path="b.py")
    journal, checked = _judged_procedure([same], _found())
    assert list(journal.rows) == ["r1-1", "r1-2"]
    assert journal.rows["r1-2"]["severity"] == after and checked.fresh == frozenset({"r1-2"})
    assert journal.rows["r1-2"]["by"] == "codex"


def test_issue_5271_7_found_revives_a_fixed_finding_and_warns_for_missing_axes() -> None:
    journal = drive.FindingJournal([{**_row("r0-1", "別の手順が利用者のデータを消す", 0), "severity": "major", "outcome": fin.FIXED}])
    journal.enter(1, [_told(**PROCEDURE)], ctx=CTX)
    found = {k: v for k, v in _found().items() if k != "defenses"}
    checked = journal.apply_checks(["r1-1"], _answered(main_flow=None, causes=False, found=found), CTX)
    assert checked.returned == frozenset({"r0-1"}) and journal.revived == ["r0-1"]
    assert len(journal.warnings) == 1 and "r0-1" in journal.warnings[0]


@pytest.mark.parametrize(
    "change, asked",
    [({}, True), ({"outcome": fin.FIXED}, False), ({"parked": True}, False)],
    ids=["unresolved", "fixed", "parked"],
)
def test_issue_5271_found_left_unresolved_is_asked_once_in_the_next_round(change: dict, asked: bool) -> None:
    """前のラウンドの `found` は、相手役が出し直さなくても次のラウンドで判定役へ渡す候補に 1 度だけ入る。"""
    journal, _ = _judged_procedure([], _found())
    journal.rows["r1-1.found"] |= change
    journal.enter(2, [], ctx=CTX)
    assert journal.fresh == (["r1-1.found"] if asked else [])
    journal.enter(3, [], ctx=CTX)
    assert journal.fresh == []


@pytest.mark.parametrize("severity, asked", [("minor", True), ("critical", False)])
def test_issue_5271_found_that_makes_a_known_finding_stop_is_asked_once_in_the_next_round(severity: str, asked: bool) -> None:
    """軽い指摘が `found` とまとまって初めて止める重さになったら、出し直しが無くても、`found` の 1 文と位置で次のラウンドに 1 度だけ渡す。
    前から止める重さの指摘は、出たラウンドで渡す候補になっているので渡し直さない。"""
    same = _told("別の手順が利用者のデータを消す", severity, path="b.py", line=3)
    journal, _ = _judged_procedure([same], _found(path="c.py", line=8))
    row = journal.rows["r1-2"]
    assert (row["impact"], row["path"], row["line"]) == (("入力が消える", "c.py", 8) if asked else (IMPACT, "b.py", 3))
    journal.enter(2, [], ctx=CTX)
    assert journal.fresh == (["r1-2"] if asked else [])
    journal.enter(3, [], ctx=CTX)
    assert journal.fresh == []


@pytest.mark.parametrize("known", [True, False], ids=["known-row", "new-row"])
@pytest.mark.parametrize("route, asked", [("別の画面から保存まで", False), (GROUNDS["route"], True)], ids=["other-route", "same"])
def test_issue_5271_two_founds_of_different_routes_in_one_row_are_not_asked(known: bool, route: str, asked: bool) -> None:
    """同じ本文で別の道筋の `found` が 1 つの行にまとまれば、片方への否定で両方を下げないよう判定役へ渡さず、止める重さのまま残す。"""
    journal = drive.FindingJournal()
    light = [_told("別の手順が利用者のデータを消す", "minor")] if known else []
    journal.enter(1, [_told("A", **PROCEDURE), _told("B", **PROCEDURE), *light], ctx=CTX)
    first, second = (_answered(fid, None, causes=False, found=f) for fid, f in (("r1-1", _found()), ("r1-2", _found(route=route))))
    journal.apply_checks(["r1-1", "r1-2"], first | second, CTX)
    into = "r1-3" if known else "r1-1.found"
    journal.enter(2, [], ctx=CTX)
    assert journal.rows[into]["severity"] == "critical" and journal.fresh == ([into] if asked else [])


def test_issue_5271_known_finding_that_starts_to_stop_counts_as_fresh() -> None:
    """前のラウンドの軽い指摘が `found` で初めて止める重さになれば、そのラウンドの `Checked.fresh` に `found` の位置で入る。"""
    journal = drive.FindingJournal()
    journal.enter(1, [_told("別の手順が利用者のデータを消す", "minor", path="b.py", line=3)], ctx=CTX)
    journal.enter(2, [_told(**PROCEDURE)], ctx=CTX)
    answer = _answered("r2-1", None, causes=False, found=_found(path="c.py", line=8))
    checked = journal.apply_checks(["r2-1"], answer, CTX)
    assert (checked.fresh, checked.returned) == (frozenset({"r1-1"}), frozenset())
    assert (journal.rows["r1-1"]["path"], journal.rows["r1-1"]["line"]) == ("c.py", 8)
    journal.enter(3, [], ctx=CTX)
    assert journal.apply_checks((), {}, CTX).fresh == frozenset()


def test_issue_5271_found_that_stays_light_is_not_asked() -> None:
    journal, _ = _judged_procedure([_told("別の手順が利用者のデータを消す", "minor")], _found(defenses=2))
    assert journal_mod.FOUND_UNASKED not in journal.rows["r1-2"]


def test_issue_5271_found_raised_again_with_other_content_is_not_asked() -> None:
    journal, _ = _judged_procedure([], _found())
    journal.enter(2, [{**_found(), "impact": "設定が消える", "by": "codex"}], ctx=CTX)
    assert journal.fresh == []


def test_issue_5271_checked_without_answers_still_counts_the_new_findings() -> None:
    """判定役へ渡さなかった指摘（内容の違う報告がまとまったもの）も、止める重さなら新しい指摘に数える。"""
    journal = drive.FindingJournal()
    journal.enter(1, [_told(path="a.py", line=1), _told(path="a.py", line=2), _told("B", "minor")], ctx=CTX)
    assert "r1-1" not in journal.fresh
    assert journal.apply_checks((), {}, CTX) == journal_mod.Checked(fresh=frozenset({"r1-1"}))


@pytest.mark.parametrize(
    "row, rule",
    [
        ({"rule": "open", "check": {"rule": "defended"}}, "defended"),
        ({"rule": "open", "check": {}}, "open"),
        ({"rule": "open"}, "open"),
        ({}, ""),
    ],
)
def test_issue_5271_rule_of_prefers_the_redrawn_row(row: dict, rule: str) -> None:
    assert severity_decide.rule_of(row) == rule


def test_issue_4363_lowering_records_the_severity_of_a_row_without_the_decided_one() -> None:
    """前の実行から引き継いだ指摘は表で決めた重さを持たないので、下げる前の重さを残す。"""
    journal = drive.FindingJournal([{**_row("r0-1", "a", 0), "severity": "critical"}])
    journal.apply_checks(["r0-1"], _answered("r0-1"), CTX)
    assert [(r["severity"], r["decided_severity"]) for r in journal.rows.values()] == [("minor", "critical")]


def test_issue_4363_lowered_finding_stays_lowered_when_raised_again() -> None:
    journal, row = _lowered()
    assert journal.enter(2, [_told(severity="critical", by="kiro")], ctx=CTX) == frozenset()
    assert (row["severity"], row["decided_severity"], row["check"]["lowered"]) == ("minor", "critical", True)
    assert journal.fresh == []


@pytest.mark.parametrize("order", [1, -1])
@pytest.mark.parametrize(
    "other",
    [
        {"text": "a の別の経路"},
        {"impact": "既存の設定が消える"},
        {"path": "b.py"},
        {"section": "doc.md#移行"},
        # 道筋は別の経路を示す証拠（PR 5690 の r1-2）
        {"route": "設定の読み込みから保存まで"},
    ],
)
def test_issue_4363_lowered_finding_raised_with_other_content_is_unlowered_and_not_asked(other: dict, order: int) -> None:
    """下げた指摘は、行の番号だけが違う同じ内容の出し直しでは下げたまま、内容の違う重い出し直しでは元の重要度へ戻し、
    本文と位置は行のまま、判定役へ渡し直さない。"""
    # 道筋は行と出し直しの両方が書いたときだけ比べるので、行にも持たせる（PR 5690 の r1-2・r2-5）
    route = {"route": "入力から保存まで"}
    journal, row = _lowered(severity="critical", path="a.py", line=1, **route)
    journal.enter(2, [_told(severity="critical", path="a.py", line=9, **route)], ctx=CTX)
    assert (row["severity"], row["check"]["lowered"]) == ("minor", True)
    # 本文の違いは、指摘のキー（本文の先頭）より後ろに置く
    row.update(text="A" * 500, key=journal_mod.oscillation.finding_key("A" * 500))
    same = _told("A" * 500, path="a.py", line=1, **route)
    changed = {**same, **other}
    if "text" in other:
        changed["text"] = "A" * 500 + other["text"]
    journal.enter(3, [same, changed][::order], ctx=CTX)
    assert (row["severity"], row["check"]["lowered"], journal.fresh) == ("critical", False, [])
    assert (row["text"], row["impact"], row["path"], row["line"]) == ("A" * 500, IMPACT, "a.py", 1)


@pytest.mark.parametrize("order", [1, -1])
@pytest.mark.parametrize("other", [{"impact": "既存の設定が消える"}, {"line": 2}, {"route": "設定の読み込みから保存まで"}])
def test_issue_4363_finding_with_a_different_report_is_not_asked(other: dict, order: int) -> None:
    """同じ指摘にまとまる重い報告の内容が違えば、判定役へ渡さず重いままにする。"""
    journal = drive.FindingJournal()
    base = {"path": "a.py", "line": 1, "route": "入力から保存まで"}
    journal.enter(1, [_told(**base), _told(**{**base, **other})][::order], ctx=CTX)
    row = journal.rows["r1-1"]
    assert (row["severity"], journal.fresh) == ("major", [])


@pytest.mark.parametrize("order", [1, -1])
def test_pr_5690_a_report_that_only_adds_a_route_is_asked_in_either_order(order: int) -> None:
    """片方の報告だけが道筋を補った同じ内容の報告は、報告の順によらず判定役へ渡し、出し直しでも下げた指摘を戻さない（PR 5690 の
    r2-5）。"""
    base = {"path": "a.py", "line": 1}
    routed = {**base, "route": "入力から保存まで"}
    journal = drive.FindingJournal()
    journal.enter(1, [_told(**base), _told(**routed)][::order], ctx=CTX)
    assert journal.fresh == ["r1-1"]
    journal.apply_checks(["r1-1"], _answered(), CTX)
    row = journal.rows["r1-1"]
    journal.enter(2, [_told(**routed)], ctx=CTX)
    assert (row["severity"], row["check"]["lowered"]) == ("minor", True)


@pytest.mark.parametrize("order", [(0, 1, 2), (1, 0, 2), (2, 1, 0), (1, 2, 0)])
def test_pr_5690_reports_on_two_routes_are_not_asked_in_any_order(order: tuple) -> None:
    """道筋の無い報告・経路 A・経路 B が同じ指摘にまとまれば、報告の順によらず判定役へ渡さない（PR 5690 の r3-6）。"""
    base = {"path": "a.py", "line": 1}
    told = [_told(**base), _told(**base, route="通常の保存"), _told(**base, route="一括のマージ")]
    journal = drive.FindingJournal()
    journal.enter(1, [told[i] for i in order], ctx=CTX)
    assert (journal.rows["r1-1"]["severity"], journal.fresh) == ("major", [])


@pytest.mark.parametrize(
    "again, unlowered",
    [
        # 道筋を書かない報告どうしでは、再現の手順が経路を見分ける材料になる（PR 5690 の r3-7）
        ({"repro": "一括のマージで保存する"}, True),
        ({"repro": "test_save"}, False),
        # 言い換えは条件の違いと字面で見分けられないので、別の再現として止める側に倒す（PR 5690 の r4-7・r6-2・r7-3）
        ({"repro": "test_save を実行する"}, True),
        # 片方だけが道筋を補っても、再現の手順の示すエントリポイントが違えば別の経路（PR 5690 の r4-6・r5-7）
        ({"repro": "一括のマージで保存する", "route": "入力から保存まで"}, True),
        ({"repro": "test_save", "route": "入力から保存まで"}, False),
    ],
)
def test_pr_5690_a_lowered_finding_without_routes_is_unlowered_by_another_repro(again: dict, unlowered: bool) -> None:
    journal, row = _lowered(path="a.py", line=1, repro="test_save")
    journal.enter(2, [_told(path="a.py", line=1, **{"repro": "test_save", **again})], ctx=CTX)
    assert (row["severity"], row["check"]["lowered"]) == (("major", False) if unlowered else ("minor", True))


@pytest.mark.parametrize(
    "before, again, unlowered",
    [
        # コマンドの数字の引数も条件として比べる（PR 5690 の r6-1）
        ("app save --limit 1", "app save --limit 2", True),
        ("app save --limit 1", "app save --limit 1", False),
        # 同じテストでも、実行条件とパラメータが違えば別の再現（PR 5690 の r7-1）
        ("NDF_LIMIT=small pytest tests/test_save.py::test_save", "NDF_LIMIT=large pytest tests/test_save.py::test_save", True),
        ("pytest tests/test_save.py::test_save[a,b]", "pytest tests/test_save.py::test_save[a,c]", True),
        # 引数の中の空白と引数の境界は残す（PR 5690 の r7-2）
        ('app save --name "a b"', 'app save --name "ab"', True),
        # 引用符の中の連続した空白も値の違いとして残す（PR 5690 の r8-1）
        ('app save --name "a b"', 'app save --name "a  b"', True),
    ],
)
def test_pr_5690_a_lowered_finding_is_unlowered_by_another_argument_of_the_repro(before: str, again: str, unlowered: bool) -> None:
    journal, row = _lowered(path="a.py", line=1, repro=before)
    journal.enter(2, [_told(path="a.py", line=1, repro=again)], ctx=CTX)
    assert (row["severity"], row["check"]["lowered"]) == (("major", False) if unlowered else ("minor", True))


@pytest.mark.parametrize("before", ["major", "critical"])
def test_issue_5271_a_lowered_finding_raised_with_protect_stays_lowered(before: str) -> None:
    """#5271 の決定 5: 保護の種類を足した出し直しでは下げた扱いを解かない。保護の種類は行に足す。"""
    journal, row = _lowered(severity=before)
    journal.enter(2, [_told(severity=before, protect=["secret"])], ctx=CTX)
    assert (row["severity"], row["protect"], row["check"]["lowered"]) == ("minor", ["secret"], True)


@pytest.mark.parametrize("mvv", ["Value 5", "C7"])
def test_issue_5271_a_lowered_finding_raised_with_mvv_stays_lowered(mvv: str) -> None:
    """#5271 の決定 4・5: MVV の項目は記録だけで、下げた扱いを解かず、重さを固定しない（必ず人の承認が要る操作 `C7` も同じ）。"""
    journal, row = _lowered()
    journal.enter(2, [_told(mvv=mvv)], ITEMS, V11, ctx=CTX)
    assert (row["severity"], row["mvv"], row["check"]["lowered"]) == ("minor", mvv, True)
    assert "mvv_pinned" not in row and journal.fresh == []


@pytest.mark.parametrize("mvv_first", [False, True])
def test_issue_5271_a_lowered_finding_has_the_same_row_in_any_order_within_a_round(mvv_first: bool) -> None:
    """同じラウンドの重い出し直しと MVV の項目付きの軽い出し直しは、処理の順によらず下げたまま、表で決めた重さは重い方になる。"""
    journal, row = _lowered()
    told = [_told(severity="critical"), _told(severity="minor", mvv="Value 5")]
    journal.enter(2, told[::-1] if mvv_first else told, ITEMS, V11, ctx=CTX)
    assert (row["severity"], row["decided_severity"], row["check"]["lowered"], row["mvv"]) == ("minor", "critical", True, "Value 5")


def test_issue_4363_revived_finding_is_checked_again_and_keeps_protect() -> None:
    journal = drive.FindingJournal()
    journal.enter(1, [_told()], ctx=CTX)
    journal.apply_checks(["r1-1"], _answered(main_flow=True, tracks=("secret",), **GROUNDS), CTX)
    journal.apply_fix([{"id": "r1-1", "outcome": fin.FIXED}], [], 1)
    journal.enter(2, [_told()], ctx=CTX)
    row = journal.rows["r1-1"]
    assert "check" not in row and row["protect"] == ["secret"] and journal.fresh == ["r1-1"]
    checked = journal.apply_checks(["r1-1"], _answered(), CTX)
    assert (row["severity"], row["check"]["lowered"], checked.returned) == ("major", False, frozenset({"r1-1"}))
