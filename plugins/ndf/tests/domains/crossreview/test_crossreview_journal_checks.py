"""ジャーナルの、判定役の確認で下げる・解除する規則（#4363）。"""

from __future__ import annotations

from ._axes import CTX

import pytest

from ndf.domains.crossreview import drive, journal as journal_mod, verify_decide
from ndf.domains.crossreview import finish_decide as fin

from .test_crossreview_journal import IMPACT, ITEMS, V11, _row, _told

# --- 判定役の確認（#4363） ---------------------------------------------------------------------


def _answered(fid: str = "r1-1", holds=False, tracks=()) -> dict:
    return {fid: verify_decide.Verdict(fid, holds, reason="呼ぶ経路が無い", tracks=tuple(tracks))}


def _lowered(**other):
    """判定役が成り立たないとして下げた指摘を 1 件持つジャーナルと、その行。"""
    journal = drive.FindingJournal()
    journal.enter(1, [_told(**other)], ITEMS, V11, ctx=CTX)
    journal.apply_checks(["r1-1"], _answered())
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
    checked = journal.apply_checks(["r1-1"], _answered(tracks=("delivered",)))
    row = journal.rows["r1-1"]
    assert (row["severity"], row["decided_severity"]) == ("minor", severity)
    assert row["check"] == {
        "holds": False,
        "condition": "",
        "path": "",
        "result": "",
        "reason": "呼ぶ経路が無い",
        "tracks": ["delivered"],
        "lowered": True,
    }
    assert journal.pending([]) == ([], [])
    assert checked == journal_mod.Checked(frozenset({row["key"]}), frozenset())


def test_issue_4363_4_finding_that_holds_keeps_its_severity() -> None:
    journal = drive.FindingJournal()
    journal.enter(1, [_told()], ctx=CTX)
    checked = journal.apply_checks(["r1-1"], _answered(holds=True))
    row = journal.rows["r1-1"]
    assert (row["severity"], row["check"]["holds"], row["check"]["lowered"]) == ("major", True, False)
    assert journal.handable() == [row] and checked == journal_mod.Checked(frozenset(), frozenset())


@pytest.mark.parametrize("verdicts", [{}, _answered(holds=None, tracks=("secret",))])
def test_issue_4363_unconfirmed_finding_keeps_its_severity(verdicts: dict) -> None:
    journal = drive.FindingJournal()
    journal.enter(1, [_told()], ctx=CTX)
    checked = journal.apply_checks(["r1-1"], verdicts)
    row = journal.rows["r1-1"]
    assert row["severity"] == "major" and "check" not in row
    assert row.get("protect") == (["secret"] if verdicts else None)
    assert checked == journal_mod.Checked(frozenset(), frozenset({"r1-1"}))


@pytest.mark.parametrize("answer", [{"holds": False, "reason": ""}, {"holds": True}, {}])
def test_issue_4363_invalid_answer_leaves_only_its_protect_kinds(answer: dict) -> None:
    """#4363: 不正な回答は確認の結果にせず重要度を保つが、示した保護の種類は行に残す。"""
    journal = drive.FindingJournal()
    journal.enter(1, [_told()], ctx=CTX)
    answers = verify_decide.read([{"id": "r1-1", "tracks": ["secret", "delivered"], **answer}], ["r1-1"])
    checked = journal.apply_checks(["r1-1"], answers.verdicts)
    row = journal.rows["r1-1"]
    assert (row["severity"], row["protect"]) == ("major", ["secret"]) and "check" not in row
    assert answers.verdicts["r1-1"].tracks == ("secret",) and len(answers.warnings) == 1
    assert checked.unconfirmed == frozenset({"r1-1"})


def test_issue_4363_tracks_of_the_judge_stay_as_protect_kinds() -> None:
    journal = drive.FindingJournal()
    journal.enter(1, [_told()], ctx=CTX)
    journal.apply_checks(["r1-1"], _answered(tracks=("authz", "user_data", "delivered")))
    row = journal.rows["r1-1"]
    assert (row["severity"], row["protect"], row["check"]["lowered"]) == ("major", ["authz", "user_data"], False)


@pytest.mark.parametrize(
    "told", [{"mvv": "Value 5"}, {"mvv": "C7"}, {"protect": ["secret"], "attacker": "利用者の操作", "route": "入力から保存まで"}]
)
def test_issue_4363_5_marked_finding_is_not_lowered_by_the_check(told: dict) -> None:
    journal = drive.FindingJournal()
    journal.enter(1, [_told(**told)], ITEMS, V11, ctx=CTX)
    journal.apply_checks(["r1-1"], _answered())
    row = journal.rows["r1-1"]
    assert (row["severity"], row["check"]["lowered"]) == ("major", False)


def test_issue_4363_lowering_records_the_severity_of_a_row_without_the_decided_one() -> None:
    """前の実行から引き継いだ指摘は表で決めた重さを持たないので、下げる前の重さを残す。"""
    journal = drive.FindingJournal([{**_row("r0-1", "a", 0), "severity": "critical"}])
    journal.apply_checks(["r0-1"], _answered("r0-1"))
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
    journal.apply_checks(["r1-1"], _answered())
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
    journal.apply_checks(["r1-1"], _answered(holds=True, tracks=("secret",)))
    journal.apply_fix([{"id": "r1-1", "outcome": fin.FIXED}], [], 1)
    journal.enter(2, [_told()], ctx=CTX)
    row = journal.rows["r1-1"]
    assert "check" not in row and row["protect"] == ["secret"] and journal.fresh == ["r1-1"]
    journal.apply_checks(["r1-1"], _answered())
    assert (row["severity"], row["check"]["lowered"]) == ("major", False)
