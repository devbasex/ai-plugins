"""設計どおりでは直せない指摘（設計の不足。#5304 の決定 6）の読み込み・結果への載せ方・PR へ書く内容。"""

from __future__ import annotations

import json
import re
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest

from ndf.adapters import agents
from ndf.domains.crossreview import criteria_decide, drive, fix_brief, fixer, journal, report_decide, store, threads
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.records import jsonl, mvv
from ndf.domains.records import mvv_decide as md

from ._repos import Repos, count_git, run_cli, sh
from .test_crossreview_mvv import REDLINE_BODY, _push_base
from .test_crossreview_run import IMPACT, PR, Fake, _run, _state

# 公開してはいけない文（指摘の本文・足りない点・修正担当の理由）
BODY, MISSING, REASON = "顧客甲の経路で止まる", "顧客乙の場合が決まっていない", "顧客丙の都合で直せない"
PRIVATE = (BODY, MISSING, REASON)
DECISION = "doc.md: セクション A"
DOCS = ("doc.md",)
GAP = {
    "outcome": fin.SKIPPED,
    "defer": md.DEFER_DESIGN_GAP,
    "reason": REASON,
    "design_decision": DECISION,
    "design_missing": MISSING,
}
CRITICAL = {"text": BODY, "severity": "critical", "impact": IMPACT, "path": "doc.md", "line": 3}


def _row(**extra: Any) -> dict[str, Any]:
    base = {"id": "r1-1", "text": BODY, "round": 1, "outcome": fin.UNRESOLVED, "reason": None, "by": "codex", "severity": "critical"}
    return {**base, report_decide.UNCLASSIFIED: True, **extra}


def _apply(
    row: dict[str, Any], answer: dict[str, Any], design_pr: bool = False, docs: tuple[str, ...] = DOCS
) -> tuple[dict[str, Any], journal.FindingJournal]:
    held = journal.FindingJournal([row])
    held.apply_fix([{"id": "r1-1", **answer}], (), 1, mvv="m", design_pr=design_pr, design_docs=docs)
    return held.rows["r1-1"], held


def _finished(held: journal.FindingJournal) -> fin.Verdict:
    return fin.finish(fin.Review(fin.CONVERGED, 1, held.findings()), stop_on_hold=True)


# --- 結果の読み込み -----------------------------------------------------------------------------


def test_a_critical_design_gap_is_neither_a_gap_nor_a_hold_and_keeps_its_basis() -> None:
    row, held = _apply(_row(mvv="Value 5"), GAP)
    assert (row["outcome"], row["defer"]) == (fin.SKIPPED, md.DEFER_DESIGN_GAP)
    assert (row["design_decision"], row["design_missing"], held.replaced) == (DECISION, MISSING, [])
    assert (_finished(held).status, _finished(held).gaps) == ("ok", ())
    assert not md.defer_holds(row["defer"])


@pytest.mark.parametrize("marks", [{"protect": ["authz"]}, {"mvv": "C2"}, {"mvv": "P1"}], ids=["protect", "common", "project"])
@pytest.mark.parametrize("defer", [md.DEFER_DESIGN_GAP, md.DEFER_HUMAN])
def test_an_exception_becomes_a_hold_for_a_human_with_its_origin(marks: dict[str, Any], defer: str) -> None:
    """保護の対象と必ず人の承認が要る操作は、`design_gap` で返っても、指示どおり人に問う区分で返っても、同じ出所の保留になる。"""
    row, held = _apply(_row(**marks), {**GAP, "defer": defer})
    assert (row["defer"], row[md.REVIEW_DEFER_ORIGIN]) == (md.DEFER_HUMAN, md.DEFER_DESIGN_GAP) and row[md.HOLD_UID]
    assert held.replaced == (["r1-1"] if defer == md.DEFER_DESIGN_GAP else [])
    [gap] = _finished(held).gaps
    assert gap["kind"] == fin.GAP_HELD and report_decide.GAP_TEXT in gap["reason"]
    # 承認資料は欠けの理由をそのまま写すので、要約を書いて読み直しても本文を持たない
    again = fin.finish(fin.as_review(fin.summary_of(fin.Review(fin.CONVERGED, 1, held.findings()), 7)), stop_on_hold=True)
    assert again.gaps == (gap,) and not any(word in gap["reason"] for word in PRIVATE)
    assert report_decide.design_gaps_of([row], "o/r", 7, 7, "h") == []


def test_a_plain_deferral_to_a_human_has_no_design_gap_origin() -> None:
    for row, answer in (
        (_row(protect=["authz"]), {"outcome": fin.SKIPPED, "defer": md.DEFER_HUMAN, "reason": REASON}),
        (_row(), {**GAP, "defer": md.DEFER_HUMAN}),
    ):
        got, _ = _apply(row, answer)
        assert got["defer"] == md.DEFER_HUMAN and md.REVIEW_DEFER_ORIGIN not in got and md.HOLD_UID not in got


@pytest.mark.parametrize("empty", ["design_decision", "design_missing"])
def test_a_design_gap_without_its_basis_is_a_deferral_without_a_reason_and_stays_private(empty: str) -> None:
    row, held = _apply(_row(), {**GAP, empty: " "})
    assert "defer" not in row and [g["kind"] for g in _finished(held).gaps] == [fin.GAP_NO_REASON]
    # 設計の不足として返った本文は、区分を認めなくても PR へ書かない
    assert BODY not in "\n".join(report_decide._finding_rows([row]))


@pytest.mark.parametrize(
    ("docs", "decision"),
    [
        ((), DECISION),
        (DOCS, "顧客甲のための決定"),
        (DOCS, "other.md: セクション A"),
        (DOCS, "doc.md"),
        (DOCS, "doc.md.bak: セクション A"),
        (DOCS, "doc.md補足: セクション A"),
        (DOCS, "doc.md 補足.md: セクション A"),
    ],
    ids=["no-design", "free-text", "another-document", "no-heading", "longer-name", "japanese-name", "spaced-name"],
)
def test_a_design_gap_that_names_no_given_design_is_not_settled(docs: tuple[str, ...], decision: str) -> None:
    """承認済みの設計を渡していない起動と、渡した文書の決定を挙げない応答は、理由の無い見送りの欠けにして収束させない。"""
    row, held = _apply(_row(), {**GAP, "design_decision": decision}, docs=docs)
    [gap] = _finished(held).gaps
    assert "defer" not in row and gap["kind"] == fin.GAP_NO_REASON
    assert not any(word in gap["reason"] for word in PRIVATE)


def test_a_design_pr_does_not_accept_a_design_gap() -> None:
    row, held = _apply(_row(), GAP, design_pr=True)
    assert (row["outcome"], held.replaced, "defer" in row) == (fin.UNRESOLVED, ["r1-1"], False)
    assert held.handable() == [row] and report_decide.is_withheld(row)
    assert not any(word in report_decide._finding_rows([row])[-1] for word in PRIVATE)


def test_deciding_again_drops_the_values_of_the_earlier_deferral() -> None:
    row, held = _apply(_row(protect=["authz"]), GAP)
    held.apply_fix([{"id": "r1-1", "outcome": fin.FIXED}], (), 2)
    assert not {md.REVIEW_DEFER, md.REVIEW_DEFER_ORIGIN, md.HOLD_UID, "design_decision", "design_missing"} & set(row)


def test_a_design_gap_raised_again_as_protected_becomes_a_hold() -> None:
    """見送った後に保護の種類が分かった指摘も、AI の見送りのまま残さない。"""
    held = journal.FindingJournal()
    said = {"text": BODY, "severity": "major", "impact": IMPACT, "by": "codex"}
    held.enter(1, [said])
    held.apply_fix([{"id": "r1-1", **GAP}], (), 1, design_docs=DOCS)
    held.enter(2, [{**said, "protect": ["user_data"]}])
    row = held.rows["r1-1"]
    assert (row["defer"], row[md.REVIEW_DEFER_ORIGIN]) == (md.DEFER_HUMAN, md.DEFER_DESIGN_GAP)
    assert any("r1-1" in w and BODY not in w for w in held.warnings)
    uid = row[md.HOLD_UID]
    held.enter(3, [{**said, "protect": ["user_data"]}])
    assert row[md.HOLD_UID] == uid


# --- 修正担当への指示 -----------------------------------------------------------------------


def test_only_an_implementation_pr_with_an_approved_design_offers_the_design_gap() -> None:
    code, design = (fixer._defer_shape(flag) for flag in (True, False))
    assert all(word in code and word not in design for word in (md.DEFER_DESIGN_GAP, "design_decision", "design_missing"))
    blocks = ["\n".join(criteria_decide.fixer_block((), None, flag)) for flag in (True, False)]
    assert [md.DEFER_DESIGN_GAP in b for b in blocks] == [True, False]
    docs = fix_brief.Docs((), DOCS, {"doc.md": "a" * 40})
    inputs = (fix_brief.BriefInput(docs), fix_brief.BriefInput(docs, design_pr=True), fix_brief.BriefInput())
    assert [fix_brief.offers_design_gap(i) for i in inputs] == [True, False, False]
    assert [criteria_decide.design_gap_howto() in "\n".join(fix_brief.fixer_lines(i)) for i in inputs] == [True, False, False]


# --- 結果の一覧と公開してよい参照 ---------------------------------------------------------------


def test_the_lists_name_the_finding_by_a_key_that_survives_a_new_pr_and_holds_carry_no_text() -> None:
    gap, _ = _apply(_row(), GAP)
    hold, _ = _apply(_row(id="r1-1", protect=["authz"]), GAP)
    moved = {**hold, "held_by": "conductor", md.HOLD_UID: "u"}
    [listed] = report_decide.design_gaps_of([gap, hold], "o/r", 7, 9, "h")
    assert listed == {
        **{"key": "o/r#7:r1-1", "id": "r1-1", "text": BODY, "design_decision": DECISION},
        **{"design_missing": MISSING, "pr": 9, "head": "h"},
    }
    plain, _ = _apply(_row(), {"outcome": fin.SKIPPED, "defer": md.DEFER_HUMAN, "reason": REASON})
    [held] = report_decide.exception_holds_of([gap, hold, moved, plain], "o/r", 7, 9, "h")
    assert held == {"key": "o/r#7:r1-1", "id": "r1-1", "pr": 9, "origin_pr": 7, "head": "h", "hold_uid": hold[md.HOLD_UID]}
    # 旧版の行のように根拠の欄が無くても、空文字で載せる
    old = {k: v for k, v in gap.items() if not k.startswith("design_")}
    assert report_decide.design_gaps_of([old], "o/r", 7, 9, "h")[0]["design_missing"] == ""


@pytest.mark.parametrize(
    ("decision", "public"),
    [
        ("a.md: 決定 1: 保存の形", "a.md: 決定 1: 保存の形"),
        ("`a.md` ## 決定 1: 保存の形", "a.md: 決定 1: 保存の形"),
        ("a.md#決定 1: 保存の形", "a.md: 決定 1: 保存の形"),
        ("a.md: 決定 1: 保存の形（顧客甲の都合）", None),
        ("a.md", None),
        ("b.md: 決定 1: 保存の形", None),
        ("../a.md: 決定 1: 保存の形", None),
        ("顧客甲のための決定", None),
    ],
)
def test_only_a_path_and_a_heading_of_the_given_documents_are_public(decision: str, public: Optional[str]) -> None:
    assert report_decide.public_decision(decision, ("a.md",), {"a.md": ["決定 1: 保存の形"]}) == public


@pytest.mark.parametrize("marks", [{}, {"protect": ["authz"]}], ids=["gap", "hold"])
@pytest.mark.parametrize("public", [None, DECISION])
def test_the_public_row_and_thread_show_only_fixed_text_and_the_reference(marks: dict[str, Any], public: Optional[str]) -> None:
    row, _ = _apply(_row(**marks), GAP)
    row |= {"hold_reason": "顧客丁の判断"} | ({} if public is None else {report_decide.DESIGN_PUBLIC: public})
    closed = threads.closing(row, [])
    table = report_decide._finding_rows([row])[-1]
    for text in (table, str(closed), threads.opening(row, closed), threads.replying(row, str(closed))):
        assert not any(word in text for word in (*PRIVATE, "顧客"))
        assert (DECISION in text) is (public is not None)
    assert report_decide.GAP_TEXT in table and "r1-1" in table


@pytest.mark.parametrize("place", [{"section": "顧客甲の見出し"}, {"path": "顧客甲の資料", "line": 3}], ids=["section", "path"])
def test_the_place_the_reviewer_wrote_is_public_only_with_the_text(place: dict[str, Any]) -> None:
    waiting = _row(**place)
    gap, _ = _apply(_row(**place), GAP)
    hold, _ = _apply(_row(protect=["authz"], **place), GAP)
    assert not any("顧客甲" in line for line in report_decide._finding_rows([waiting, gap, hold]))
    fixed, _ = _apply(_row(**place), {"outcome": fin.FIXED})
    assert "顧客甲の" in report_decide._finding_rows([fixed])[-1]


# --- `run` の起動から ----------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _mvv_state(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NDF_MVV_STATE_DIR", str(tmp_path / "mvv-state"))


def _brief_doc(monkeypatch: pytest.MonkeyPatch, wt: Path) -> None:
    """`doc.md` を、修正担当へ渡した設計の文書にする（`run` の引数から文書を探す経路は別のユニット）。"""
    start = drive._start

    def given(*args: Any) -> Any:
        run = start(*args)
        blob = sh(wt, "rev-parse", "HEAD:doc.md").strip()
        run.brief = replace(run.brief, docs=fix_brief.Docs((), ("doc.md",), {"doc.md": blob}))
        return run

    monkeypatch.setattr(drive, "_start", given)


def _published(hub: Any) -> str:
    """PR へ書いた本文のすべて（記録のコメント・スレッド・返信）。"""
    return "\n".join([*(c[2] for c in hub.comments), *(o[3] for o in hub.port.opened), *(body for _, body in hub.port.replies)])


def test_run_converges_with_a_critical_design_gap_and_lists_it_only_in_the_result(
    wt: Path, tmp_path: Path, capsys, monkeypatch, hub
) -> None:
    _brief_doc(monkeypatch, wt)
    # 作業場所にだけある見出しは公開済みでないので、参照に使わない
    fake = Fake(tmp_path / "st", {"codex": [[CRITICAL]], "kiro": [[]]}, decide=lambda fid: GAP)
    calls = count_git(monkeypatch)
    code, got = _run(capsys, monkeypatch, fake, wt, "--stop-on-hold")
    assert (code, got["status"], got["outputs"]["gaps"]) == (0, "ok", [])
    [gap] = got["outputs"]["design_gaps"]
    assert (gap["key"], gap["text"], gap["design_decision"], gap["design_missing"]) == (f"o/r#{PR}:r1-1", BODY, DECISION, MISSING)
    assert gap["head"] == sh(wt, "rev-parse", "HEAD").strip()
    assert (got["outputs"]["exception_holds"], got["outputs"]["withheld"]) == ([], [])
    text = _published(hub)
    assert hub.port.opened and hub.port.resolved and report_decide.GAP_TEXT in text and DECISION in text
    assert not any(word in text for word in PRIVATE)
    assert sum("cat-file" in " ".join(c) for c in calls) < 10
    # 前回の結果を返す起動も、同じ一覧を同じキーで返す
    _, again = _run(capsys, monkeypatch, fake, wt, "--stop-on-hold")
    assert again["outputs"]["design_gaps"] == [gap] and again["status"] == "ok"


def test_a_heading_only_in_the_worktree_is_not_published(wt: Path, tmp_path: Path, capsys, monkeypatch, hub) -> None:
    _brief_doc(monkeypatch, wt)
    secret = "社内だけの見出し"

    def decide(fid: str) -> dict[str, Any]:
        (wt / "doc.md").write_text(f"# {secret}\n", encoding="utf-8")
        return {**GAP, "design_decision": f"doc.md: {secret}"}

    fake = Fake(tmp_path / "st", {"codex": [[CRITICAL]], "kiro": [[]]}, decide=decide)
    _, got = _run(capsys, monkeypatch, fake, wt)
    assert got["outputs"]["design_gaps"][0]["design_decision"].endswith(secret)
    assert report_decide.GAP_TEXT in _published(hub) and secret not in _published(hub)


def test_a_reference_that_is_not_public_is_looked_up_only_once() -> None:
    """公開の見出しに一致しない参照が残っても、後の結果の読み込みで設計文書を読み直さない。"""
    row, held = _apply(_row(), {**GAP, "design_decision": "doc.md: 無い見出し"})
    reads: list[tuple[str, ...]] = []

    class Pinned:
        def pinned(self) -> Pinned:
            return self

        def blobs(self, *ids: str) -> list[bytes]:
            reads.append(ids)
            return ["# セクション A\n".encode()]

    run = SimpleNamespace(journal=held, g=Pinned())
    for _ in range(2):
        fixer._mark_public_decisions(run, {"doc.md": "a" * 40})  # type: ignore[arg-type]
    assert reads == [("a" * 40,)] and row[report_decide.DESIGN_PUBLIC] is None
    assert "無い見出し" not in report_decide._finding_rows([row])[-1]


def test_run_returns_the_hold_uid_of_an_exception_and_records_the_same_value(
    repos: Repos, wt: Path, tmp_path: Path, capsys, monkeypatch, hub
) -> None:
    _push_base(repos, text=REDLINE_BODY)
    fake = Fake(tmp_path / "st", {"codex": [[{**CRITICAL, "mvv": "P1", "protect": ["authz"]}]], "kiro": [[]]}, decide=lambda fid: GAP)
    code, got = _run(capsys, monkeypatch, fake, wt, "--base", "main", "--stop-on-hold")
    assert (code != 0, got["cause"]["kind"], [g["kind"] for g in got["gaps"]]) == (True, "incomplete", [fin.GAP_HELD])
    [hold] = got["outputs"]["exception_holds"]
    assert (hold["id"], hold["pr"], hold["origin_pr"], got["outputs"]["design_gaps"]) == ("r1-1", PR, PR, [])
    assert any(fixer.ASKED_GAP in w and "r1-1" in w for w in got["warnings"])
    assert any(fixer.ASKED_GAP in p["result"] for p in got["process"])
    [row] = [r for r in jsonl.read_rows(mvv.record_path("mvv-validation"), kind="mvv-validation")[0] if r["kind"] == md.MVV_REVIEW]
    assert (row["defer"], row["origin"], row["hold_uid"], row["protect"]) == ("needs_user", "design_gap", hold["hold_uid"], ["authz"])
    assert row["head"] == hold["head"]
    assert not any(word in _published(hub) for word in PRIVATE)


def test_a_design_pr_keeps_the_finding_open_when_the_fixer_returns_a_design_gap(wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    fake = Fake(tmp_path / "st", {"codex": [[CRITICAL]], "kiro": [[]]}, decide=lambda fid: GAP)
    code, got = _run(capsys, monkeypatch, fake, wt, "--purpose", "design", "--max-rounds", "1")
    assert code != 0 and got["outputs"]["design_gaps"] == []
    assert _state(fake.state_dir)["findings"][0]["outcome"] == fin.UNRESOLVED
    assert any(fixer.REFUSED_GAP in w for w in got["warnings"])


def _silent(fake: Fake) -> Any:
    """結果を書かずに終わる修正担当（相手役は `fake` のまま）。"""

    def launch(spec: agents.Launch) -> agents.AgentStatus:
        if spec.agent == "claude" and "--restricted" not in spec.argv and spec.paths.out.name.startswith("round"):
            if re.match(r"round\d+-fix", spec.paths.out.name):
                return agents.AgentStatus(spec.agent, agents.AgentState.TIMEOUT, None, "時間切れ", ())
        return fake(spec)

    launch.state_dir = fake.state_dir  # type: ignore[attr-defined]
    return launch


class _Interrupted(BaseException):
    """修正担当を起動する直前の中断。"""


@pytest.mark.parametrize("answer", ["gap", "fixed"])
@pytest.mark.parametrize("stop", ["before-launch", "no-result"])
def test_text_waits_for_the_classification_through_a_stop_and_a_resume(
    wt: Path, tmp_path: Path, capsys, monkeypatch, hub, stop: str, answer: str
) -> None:
    """修正担当の分類を受け取らずに公開しても本文を書かず、再開して分類を受け取った後の公開で初めて扱いを決める。"""
    _brief_doc(monkeypatch, wt)
    decide = {"gap": GAP, "fixed": {"outcome": fin.FIXED}}[answer]
    fake = Fake(tmp_path / "st", {"codex": [[CRITICAL], [], []], "kiro": [[], [], []]}, decide=lambda fid: decide)
    if stop == "no-result":
        _, got = _run(capsys, monkeypatch, _silent(fake), wt)
        assert got["outputs"]["withheld"] == [{"id": "r1-1", "severity": "critical", "text": BODY}]
        # 欠けは承認資料へ写るので、記録の表と同じく本文を持たない
        [gap] = got["outputs"]["gaps"]
        assert (gap["name"], gap["reason"]) == ("r1-1", report_decide.UNCLASSIFIED_GAP_TEXT)
        assert BODY not in json.dumps([got["summary"], got["outputs"]["gaps"], got.get("decisions")], ensure_ascii=False)
    else:
        with monkeypatch.context() as m:

            def interrupted(*args: Any, **named: Any) -> None:
                raise _Interrupted

            m.setattr(fixer, "run_fixer", interrupted)
            with pytest.raises(_Interrupted):
                _run(capsys, monkeypatch, fake, wt)
        assert run_cli(capsys, "report", "--state-dir", str(fake.state_dir), "--pr", str(PR))[0] == 0
    assert hub.port.opened == [] and report_decide.UNCLASSIFIED_TEXT in hub.comments[-1][2]
    # 末尾に埋めた一覧にも本文を書かない
    assert report_decide.open_items(hub.comments[-1][2]) == [] and BODY not in _published(hub)
    code, got = _run(capsys, monkeypatch, fake, wt)
    assert (code, got["outputs"]["withheld"]) == (0, [])
    assert len(hub.port.opened) == 1 and report_decide.UNCLASSIFIED_TEXT not in hub.comments[-1][2]
    assert (BODY in _published(hub)) is (answer == "fixed")
    assert bool(got["outputs"]["design_gaps"]) is (answer == "gap")


@pytest.mark.parametrize("accepted", [True, False], ids=["accepted", "refused"])
def test_a_handed_item_deferred_as_a_design_gap_keeps_its_text_out_of_the_decisions_and_gaps(
    wt: Path, tmp_path: Path, capsys, monkeypatch, hub, accepted: bool
) -> None:
    """足すべき内容（`--findings`）を設計の不足として見送っても、判断・根拠・欠け・PR の記録に本文と理由を書かない。"""
    _brief_doc(monkeypatch, wt)
    given = tmp_path / "given.json"
    given.write_text(json.dumps({"items": [{"id": "R1", "text": BODY}]}, ensure_ascii=False), encoding="utf-8")
    answer = GAP if accepted else {**GAP, "design_decision": "顧客甲のための決定"}
    fake = Fake(tmp_path / "st", {"codex": [[], []], "kiro": [[], []]}, decide=lambda fid: answer)
    _, got = _run(capsys, monkeypatch, fake, wt, "--findings", str(given))
    if accepted:
        [decision] = got["decisions"]
        assert "R1" in decision["decision"] and DECISION in decision["decision"] and decision["basis"] == "R1"
        assert got["outputs"]["design_gaps"][0]["text"] == BODY
    else:
        assert "R1" in [g["name"] for g in got["outputs"]["gaps"]]
        assert [w["text"] for w in got["outputs"]["withheld"]] == [BODY]
    shown = json.dumps([got["summary"], got.get("decisions"), got["outputs"]["gaps"]], ensure_ascii=False) + _published(hub)
    assert not any(word in shown for word in (*PRIVATE, "顧客"))


def test_a_handed_item_left_undecided_keeps_its_text_only_in_the_local_result(wt: Path, tmp_path: Path, capsys, monkeypatch, hub) -> None:
    """修正担当が結果を返さず、足すべき内容（`--findings`）の分類が決まらなくても、欠けには id と固定の文だけを書く。"""
    given = tmp_path / "given.json"
    given.write_text(json.dumps({"items": [{"id": "R1", "text": BODY}]}, ensure_ascii=False), encoding="utf-8")
    fake = Fake(tmp_path / "st", {"codex": [[]], "kiro": [[]]})
    code, got = _run(capsys, monkeypatch, _silent(fake), wt, "--findings", str(given))
    assert code != 0 and got["outputs"]["gaps"] == [{"kind": fin.GAP_UNHANDLED, "name": "R1", "reason": fin.UNHANDLED_TEXT}]
    assert got["outputs"]["withheld"] == [{"id": "R1", "severity": None, "text": BODY}]
    kept = {k: v for k, v in got.items() if k != "outputs"}
    assert BODY not in json.dumps(kept, ensure_ascii=False) + _published(hub)


def test_report_of_an_older_state_keeps_the_text_of_a_reopened_handed_item_private(tmp_path: Path, capsys, hub) -> None:
    """分類を待つ欄を持たない前のバージョンの状態から記録を書き直しても、未解決の足すべき内容の本文を、表にも末尾の一覧にも書かない。"""
    row = {"id": "R1", "text": BODY, "round": 1, "outcome": fin.UNRESOLVED, "reason": None, "by": md.BY_HANDED, "section": None}
    rounds = [{"round": 1, "verdict": fin.ERROR, "head": "a" * 40}]
    ref = store.state_pr(tmp_path / "st", PR)
    store.write_object(ref.path, {"pr": PR, "target_repo": "o/r", "rounds": rounds, "findings": [row]})
    assert run_cli(capsys, "report", "--state-dir", str(tmp_path / "st"), "--pr", str(PR))[0] == 0
    body = hub.comments[-1][2]
    assert "| R1 |" in body and report_decide.UNCLASSIFIED_TEXT in body
    assert report_decide.OPEN_MARK in body and report_decide.open_items(body) == []
    assert BODY not in _published(hub)


def test_every_result_of_run_carries_the_lists(wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    """レビューを始められない結果も空の配列を載せ、前の回の値を残さない。"""
    _, got = run_cli(capsys, "run", "--pr", "1", "--state-dir", str(tmp_path / "st"), "--base", "origin/main", "--worktree", "lost")
    assert got["status"] == "stopped"
    assert {k: got["outputs"][k] for k in report_decide.LocalFindings._fields} == {k: [] for k in report_decide.LocalFindings._fields}


def test_findings_that_never_reach_the_fixer_are_published_as_before(wt: Path, tmp_path: Path, capsys, monkeypatch, hub) -> None:
    minor = {**CRITICAL, "severity": "minor", "text": "言い回し"}
    fake = Fake(tmp_path / "st", {"codex": [[minor]], "kiro": [[]]})
    _, got = _run(capsys, monkeypatch, fake, wt)
    assert "言い回し" in hub.comments[-1][2] and got["outputs"]["withheld"] == []


def test_the_state_file_keeps_the_private_text(wt: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    _brief_doc(monkeypatch, wt)
    fake = Fake(tmp_path / "st", {"codex": [[CRITICAL]], "kiro": [[]]}, decide=lambda fid: GAP)
    _run(capsys, monkeypatch, fake, wt)
    [row] = store.read_object(store.state_pr(fake.state_dir, PR).path)["findings"]
    assert (row["text"], row["reason"], row["design_missing"]) == PRIVATE[:1] + (REASON, MISSING)


# --- 修正担当へ渡した設計の記録 -------------------------------------------------------------------


@pytest.mark.parametrize("taken_by", ["merge-fix", "resume"])
def test_a_result_taken_later_is_checked_against_the_designs_given_to_that_fixer(
    wt: Path, tmp_path: Path, capsys, monkeypatch, taken_by: str
) -> None:
    """PR 5722 の r2-6: 修正担当が結果を書いた後に中断しても、結果は起動したときに渡した設計で照らす。結果を読み込む起動が
    設計を渡していなくても（`merge-fix`、`--issue` を省いた再開）、有効な設計の不足を理由の無い見送りにしない。"""
    fake = Fake(tmp_path / "st", {"codex": [[CRITICAL], []], "kiro": [[], []]}, decide=lambda fid: GAP)

    def interrupted(*args: Any, **named: Any) -> None:
        raise _Interrupted

    with monkeypatch.context() as m:
        _brief_doc(m, wt)
        m.setattr(fixer, "take_fix", interrupted)
        with pytest.raises(_Interrupted):
            _run(capsys, monkeypatch, fake, wt)
    if taken_by == "merge-fix":
        ref = store.state_pr(fake.state_dir, PR)
        fixer.merge_fix(fake.state_dir, PR, store.fix_result_path(fake.state_dir, ref))
    else:
        _run(capsys, monkeypatch, fake, wt)
    [row] = _state(fake.state_dir)["findings"]
    assert (row["outcome"], row.get("defer"), row["design_decision"]) == (fin.SKIPPED, md.DEFER_DESIGN_GAP, DECISION)
