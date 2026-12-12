"""収束ループの終わり方から結果を決める（#2370・#2444・PR #3462 の保留）。"""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from ndf.contracts import result
from ndf.domains.crossreview import carry, cli, drive, drive_tests, fixer, journal, report_decide, reviewed_pr, scope_decide, store, threads
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview.settings import RunConfig

from ._repos import previous_output, run_cli


def _summary(tmp_path: Path, final: str, rounds: int, findings: list[dict]) -> Path:
    path = tmp_path / "summary.json"
    path.write_text(json.dumps({"final": final, "rounds": rounds, "findings": findings}), encoding="utf-8")
    return path


def _rebuild(tmp_path: Path, items: list) -> Path:
    path = tmp_path / "rebuild.json"
    path.write_text(json.dumps(result.result("rebuild", "ok", "足すべき内容", items)), encoding="utf-8")
    return path


FIXED = {"id": "F1", "text": "語の定義が無い", "outcome": fin.FIXED}
DEFERRED = {"id": "F2", "text": "読み順", "outcome": fin.SKIPPED, "reason": "認可に当たるため #9 で扱う"}


@pytest.mark.parametrize("final", [fin.MAX_ROUNDS, fin.ERROR])
def test_issue_2370_limit_with_no_unresolved_findings_moves_on_and_records_why(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], final: str
) -> None:
    """#2370: 上限や途中の誤りで終わっても、未解決 0 件・見送りに理由があれば ok で次の工程へ進み、理由を decisions に残す。"""
    code, got = run_cli(capsys, "finish", "--summary", str(_summary(tmp_path, final, 4, [FIXED, DEFERRED])))
    assert code == 0 and got["status"] == "ok"
    assert any(final in d["decision"] and "次の工程へ進む" in d["decision"] for d in got["decisions"])
    assert got["warnings"]


@pytest.mark.parametrize("more", [{}, {"mvv": "Value 1"}], ids=["plain", "mvv"])
def test_issue_3780_2_parked_findings_are_not_gaps(tmp_path: Path, capsys: pytest.CaptureFixture[str], more: dict) -> None:
    parked = {"id": "F5", "text": "変えていない行", "outcome": fin.UNRESOLVED, "parked": True, **more}
    code, got = run_cli(capsys, "finish", "--summary", str(_summary(tmp_path, fin.CONVERGED, 2, [FIXED, parked])))
    assert (code, got["status"]) == (0, "ok")
    assert got["outputs"]["gaps"] == [] and "未解決 0" in got["summary"]


def test_issue_2370_unresolved_findings_stop_as_incomplete_with_gaps(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """#2370: 未解決が残れば incomplete（gaps つき）で止まり、プランの incomplete のルートが受ける。"""
    open_one = {"id": "F3", "text": "コントラクトが食い違う", "outcome": fin.UNRESOLVED}
    no_reason = {"id": "F4", "text": "名前", "outcome": fin.SKIPPED}
    code, got = run_cli(capsys, "finish", "--summary", str(_summary(tmp_path, fin.MAX_ROUNDS, 4, [FIXED, open_one, no_reason])))
    assert got["cause"]["kind"] == "incomplete" and code == result.code_for(got)
    assert [(g["kind"], g["name"]) for g in got["gaps"]] == [(fin.GAP_UNRESOLVED, "F3"), (fin.GAP_NO_REASON, "F4")]


def test_issue_2444_rebuild_findings_each_become_fixed_or_deferred(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """#2444 の残り: 組み直しの読み手役の「足すべき内容」は、レビューで 1 件ずつ「直した」「見送った（理由）」になり、
    どちらにもならなかった件は欠けとして結果に残る。"""
    rebuild = _rebuild(tmp_path, [{"id": "R1", "text": "出すコミットの固定"}, {"id": "R2", "text": "項目名の対応"}, "記録の行のキー"])
    handled = [
        {"id": "R1", "text": "出すコミットの固定", "outcome": fin.FIXED},
        {"id": "R2", "text": "項目名の対応", "outcome": fin.SKIPPED, "reason": "別の設計で決める"},
    ]
    code, got = run_cli(capsys, "finish", "--summary", str(_summary(tmp_path, fin.CONVERGED, 2, handled)), "--findings", str(rebuild))
    assert got["cause"]["kind"] == "incomplete"
    assert [d["decision"] for d in got["decisions"]] == ["足すべき内容 R1 を直した", "足すべき内容 R2 を見送った（理由: 別の設計で決める）"]
    assert got["gaps"] == [{"kind": fin.GAP_UNHANDLED, "name": "rebuild-3", "reason": fin.UNHANDLED_TEXT}]
    # 欠けに書かない本文は、同じ結果の outputs.withheld にだけ載る（#5304）
    assert got["outputs"]["withheld"] == [{"id": "rebuild-3", "severity": None, "text": "記録の行のキー"}]
    handled.append({"id": "rebuild-3", "text": "記録の行のキー", "outcome": fin.FIXED})
    code, got = run_cli(capsys, "finish", "--summary", str(_summary(tmp_path, fin.CONVERGED, 2, handled)), "--findings", str(rebuild))
    assert code == 0 and len(got["decisions"]) == 3 and "warnings" not in got
    assert got["outputs"]["withheld"] == []


def test_issue_5304_finish_returns_the_texts_it_leaves_out_of_the_gaps(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """要約から判定し直しても、分類を待つ指摘と引き継いだ足すべき内容の本文は outputs.withheld だけに載る。"""
    waiting = fin.Finding("F1", "分類を待つ本文", fin.UNRESOLVED, None, "major", shown="公開用の文")
    settled = fin.Finding("F2", "設計の不足の本文", fin.SKIPPED, "理由", "major", defer="design_gap", shown="公開用の文")
    review = fin.Review(fin.MAX_ROUNDS, 1, (waiting, settled), carried=(fin.Handed("R1", "引き継いだ本文"),))
    path = tmp_path / "summary.json"
    path.write_text(json.dumps(fin.summary_of(review, 7)), encoding="utf-8")
    _, got = run_cli(capsys, "finish", "--summary", str(path))
    assert [(w["id"], w["severity"], w["text"]) for w in got["outputs"]["withheld"]] == [
        ("F1", "major", "分類を待つ本文"),
        ("R1", None, "引き継いだ本文"),
    ]
    assert [g["name"] for g in got["gaps"]] == ["F1", "R1"]
    assert not any(text in g["reason"] for g in got["gaps"] for text in ("分類を待つ本文", "引き継いだ本文"))


def test_issue_5304_run_and_finish_leave_the_same_handed_items_undecided(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """修正を送れずに未解決へ戻した足すべき内容は、`run` と同じく `finish --summary … --findings …` でも outputs.withheld に残る。"""
    handed = [fin.Handed("R1", "戻した本文"), fin.Handed("R2", "直した本文"), fin.Handed("R3", "認めなかった本文")]
    rows = journal.FindingJournal()
    answers = [{"id": h.id, "outcome": fin.FIXED} for h in handed[:2]]
    rows.apply_fix([*answers, {"id": "R3", "outcome": fin.SKIPPED, "defer": "design_gap", "reason": "理由"}], handed, 1, design_pr=True)
    rows.reopen(["R1"])
    path = tmp_path / "summary.json"
    path.write_text(json.dumps(fin.summary_of(fin.Review(fin.ERROR, 1, rows.findings()), 7)), encoding="utf-8")
    given = _rebuild(tmp_path, [dict(h._asdict()) for h in handed])
    _, got = run_cli(capsys, "finish", "--summary", str(path), "--findings", str(given))
    in_run = report_decide.withheld_of(list(rows.rows.values()), rows.pending(handed)[1])
    assert got["outputs"]["withheld"] == in_run
    # 分類を待つ行と重なる足すべき内容（R3）は 1 件だけ載る
    assert sorted(w["id"] for w in in_run) == ["R1", "R3"]
    # 戻した足すべき内容は分類し直すまで、欠けにも PR の指摘の表にも本文を出さない
    assert sorted(g["name"] for g in got["gaps"]) == ["R1", "R3"]
    table = "\n".join(report_decide._finding_rows(list(rows.rows.values())))
    shown = json.dumps(got["gaps"], ensure_ascii=False) + table
    assert not any(text in shown for text in ("戻した本文", "認めなかった本文")) and "直した本文" in table
    # 送り直せたら直したへ戻り、分類を待たない
    rows.restore_fixed(["R1"])
    assert "戻した本文" in report_decide._finding_rows([rows.rows["R1"]])[-1] and rows.pending(handed)[1] == [handed[2]]


def test_pr_3462_incomplete_review_keeps_gaps_in_its_result_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """PR #3462 の保留: incomplete を返すとき、未解決の gaps を結果 JSON に載せる（プランの結果へ引き継ぐ元）。"""
    open_one = {"id": "F3", "text": "コントラクトが食い違う", "outcome": fin.UNRESOLVED}
    code, got = run_cli(capsys, "finish", "--summary", str(_summary(tmp_path, fin.CONVERGED, 1, [open_one])))
    assert result.errors(got, code) == []
    assert got["gaps"][0]["name"] == "F3"
    assert got["outputs"] == {"gaps": got["gaps"], "withheld": []}


def test_mvv_findings_left_open_are_a_gap_of_their_own(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """MVV に反する指摘の未解決は、ほかの未解決と別の種類の欠けにする。"""
    mvv = {"id": "F1", "text": "反する", "outcome": fin.UNRESOLVED, "severity": "major", "mvv": "Value 5"}
    other = {"id": "F2", "text": "止まる", "outcome": fin.UNRESOLVED, "severity": "major"}
    deferred = {**mvv, "id": "F3", "outcome": fin.SKIPPED, "reason": "反しない"}
    _, got = run_cli(capsys, "finish", "--summary", str(_summary(tmp_path, fin.MAX_ROUNDS, 2, [mvv, other, deferred])))
    assert [(g["kind"], g["name"]) for g in got["outputs"]["gaps"]] == [(fin.GAP_MVV, "F1"), (fin.GAP_UNRESOLVED, "F2")]
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "mvv_unresolved") and "F1（Value 5）" in got["summary"]


@pytest.mark.parametrize("final", [fin.CONVERGED, fin.MAX_ROUNDS])
def test_unfixed_citation_errors_and_a_failed_check_stop_the_review(tmp_path: Path, capsys: pytest.CaptureFixture[str], final: str) -> None:
    """根拠の記述の誤りが残るか、最後のコミットで確かめられなければ、指摘が 0 件でも止まる。直っていれば止まらない。"""
    wrong = {"id": "r1-n1", "text": "誤り", "outcome": fin.UNRESOLVED, "severity": "major", "by_ndf": True}
    for findings, checked, names in [
        ([wrong], True, ["r1-n1"]),
        ([], False, [fin.CITATION_CHECK]),
        ([wrong], False, ["r1-n1", fin.CITATION_CHECK]),
        ([{**wrong, "outcome": fin.FIXED}], True, []),
    ]:
        path = _summary(tmp_path, final, 2, findings)
        path.write_text(json.dumps({**json.loads(path.read_text(encoding="utf-8")), "mvv_checked": checked}), encoding="utf-8")
        _, got = run_cli(capsys, "finish", "--summary", str(path))
        assert [(g["kind"], g["name"]) for g in got["outputs"]["gaps"]] == [(fin.GAP_MVV, n) for n in names]
        assert got["status"] == ("stopped" if names else "ok")
        assert not names or got["cause"]["kind"] == "mvv_unresolved"


def test_secrets_in_findings_do_not_reach_the_result(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """指摘の本文・見送った理由の中の秘密は結果 JSON に出さない。根拠の記述の誤りの本文（文書のパスと根拠欄の中身）は載せない。"""
    token = "ghp_" + "a" * 20
    left = {"id": "F1", "text": f"止まる {token}", "outcome": fin.UNRESOLVED, "severity": "major"}
    wrong = {"id": "r1-n1", "text": "secret.md の「owner/private」", "outcome": fin.UNRESOLVED, "severity": "major", "by_ndf": True}
    # 足すべき内容を扱った行の本文は、渡した足すべき内容の本文と同じになる（本文が違えば別の内容とみなす。PR 5584 の r2-2）
    done = {"id": "R1", "text": f"足す {token}", "outcome": fin.SKIPPED, "reason": f"別で扱う {token}"}
    rebuild = _rebuild(tmp_path, [{"id": "R1", "text": f"足す {token}"}])
    for findings in ([left, done], [left, wrong, done]):
        path = _summary(tmp_path, fin.MAX_ROUNDS, 2, findings)
        code, got = run_cli(capsys, "finish", "--summary", str(path), "--findings", str(rebuild))
        shown = json.dumps(got, ensure_ascii=False)
        assert result.errors(got, code) == [] and "止まる" in shown and "別で扱う" in shown
        assert not [word for word in (token, "secret.md", "owner/private") if word in shown]


def test_unread_reviewer_with_findings_left_is_still_a_valid_result(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """相手役が差分を読めずに止まったときの欠けは、結果 JSON の outputs にだけ載せる（最上位の gaps は incomplete だけが持てる）。"""
    left = {"id": "F1", "text": "止まる", "outcome": fin.UNRESOLVED, "severity": "major"}
    code, got = run_cli(capsys, "finish", "--summary", str(_summary(tmp_path, fin.INCOMPLETE_REVIEWERS, 1, [left])))
    assert result.errors(got, code) == [] and got["cause"]["kind"] == "work_stopped"
    assert [g["name"] for g in got["outputs"]["gaps"]] == ["F1"]


def test_an_open_finding_on_an_approval_required_operation_stops_the_review(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """必ず人の承認が要る操作（`P1`）に当たる未解決の major は、ほかの MVV に反する指摘と同じく止まる（収束にしない）。"""
    left = {"id": "F1", "text": "消す", "outcome": fin.UNRESOLVED, "severity": "major", "mvv": "P1"}
    _, got = run_cli(capsys, "finish", "--summary", str(_summary(tmp_path, fin.CONVERGED, 1, [left])))
    assert (got["status"], got["cause"]["kind"]) == ("stopped", "mvv_unresolved")
    assert [g["name"] for g in got["outputs"]["gaps"]] == ["F1"]


FAILED = {"rows": [{"key": "k", "outcome": "deferred"}], "cause": "MVV の記録を書けない"}
OPEN_MVV = fin.Finding("F1", "反する", fin.UNRESOLVED, None, "major", "Value 5")


@pytest.mark.parametrize(
    ("findings", "handed", "failed", "kind", "within", "gaps"),
    [
        ((), (), None, None, "converged", []),
        # 受け入れ条件 5: 収束でも、承認ゲートの判定に要る記録を書けなければ止まる
        ((), (), FAILED, fin.RECORD_FAILED, "本来の終わり方は ok", []),
        ((OPEN_MVV,), (), FAILED, fin.RECORD_FAILED, "本来の終わり方は mvv_unresolved", ["F1"]),
        ((), (fin.Handed("R1", "足す"),), FAILED, fin.RECORD_FAILED, "本来の終わり方は incomplete", ["R1"]),
    ],
)
def test_rows_left_unwritten_stop_before_any_other_ending(findings, handed, failed, kind, within, gaps) -> None:
    got = fin.finish(fin.Review(fin.CONVERGED, 2, findings), handed, record_failed=failed)
    assert (got.kind, [g["name"] for g in got.gaps]) == (kind, gaps) and within in got.summary
    assert ("MVV の記録を書けない" in got.warnings) is (failed is not None)


@pytest.mark.parametrize(
    ("final", "rounds", "outcome", "kind"),
    [("done", 1, fin.FIXED, "invalid"), (fin.CONVERGED, 1, "maybe", "invalid"), (fin.ERROR, 0, fin.FIXED, "work_stopped")],
)
def test_unknown_words_are_invalid_and_an_error_before_any_round_is_work_stopped(final: str, rounds: int, outcome: str, kind: str) -> None:
    review = fin.Review(final, rounds, (fin.Finding("F1", "x", outcome, None),) if rounds else ())
    assert fin.finish(review).kind == kind


def test_malformed_summary_is_invalid(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, got = run_cli(capsys, "finish", "--summary", str(_summary(tmp_path, fin.CONVERGED, 1, ["x"])))
    assert code != 0 and got["cause"]["kind"] == "invalid"


def _held(outcome: str, defer: str | None = None, *, fid: str = "F1") -> fin.Finding:
    reason = "理由" if outcome == fin.SKIPPED else None
    return fin.Finding(fid, f"指摘 {fid}", outcome, reason, "major", defer=defer)


@pytest.mark.parametrize(
    ("found", "held"),
    [
        (_held(fin.SKIPPED, "needs_user"), True),
        (_held(fin.SKIPPED), True),
        (_held(fin.SKIPPED, "later"), True),
        (_held(fin.SKIPPED, "filed"), False),
        (_held(fin.SKIPPED, "not_applicable"), False),
        (_held(fin.FIXED), False),
    ],
)
def test_stop_on_hold_turns_findings_waiting_for_a_person_into_gaps(found: fin.Finding, held: bool) -> None:
    """#4369 の決定 14: 区分が needs_user・無い・知らない値の見送りで incomplete になる。"""
    review = fin.Review(fin.CONVERGED, 1, (found,))
    assert fin.finish(review).status == "ok"
    got = fin.finish(review, stop_on_hold=True)
    assert (got.status == "ok", got.kind) == (not held, "incomplete" if held else None)
    assert list(got.gaps) == ([{"kind": "held_finding", "name": "F1", "reason": "指摘 F1"}] if held else [])


def test_stop_on_hold_adds_only_missing_names_and_leaves_other_endings() -> None:
    """incomplete には同じ名前の欠けが無い指摘だけを足し、ほかの停止は変えない。記録の失敗はその後に当てる。"""
    open_one = fin.Finding("F1", "止まる", fin.UNRESOLVED, None, "major")
    red = _held(fin.SKIPPED, fid="F2")
    no_reason = fin.Finding("F3", "名前", fin.SKIPPED, None)
    got = fin.finish(fin.Review(fin.MAX_ROUNDS, 2, (open_one, red, no_reason)), stop_on_hold=True)
    assert [(g["kind"], g["name"]) for g in got.gaps] == [
        (fin.GAP_UNRESOLVED, "F1"),
        (fin.GAP_NO_REASON, "F3"),
        (fin.GAP_HELD, "F2"),
    ]
    limit = fin.finish(fin.Review(fin.MAX_ROUNDS, 2, (red,)), stop_on_hold=True)
    assert limit.kind == "incomplete" and not limit.decisions and not limit.warnings
    for review in (
        fin.Review(fin.INCOMPLETE_REVIEWERS, 1, (red,)),
        fin.Review(fin.CONVERGED, 1, (red, fin.Finding("F4", "反する", fin.UNRESOLVED, None, "major", "Value 5"))),
    ):
        assert fin.finish(review, stop_on_hold=True) == fin.finish(review)
    failed = fin.finish(fin.Review(fin.CONVERGED, 1, (red,)), record_failed=FAILED, stop_on_hold=True)
    assert failed.kind == fin.RECORD_FAILED and [g["name"] for g in failed.gaps] == ["F2"]


def test_the_defer_kind_reaches_the_verdict_through_the_journal_and_the_summary() -> None:
    """ジャーナルの行の区分は、要約を経ても残る。"""
    rows = [{"id": "F1", "text": "止まる", "outcome": fin.SKIPPED, "reason": "後で", "defer": "filed"}]
    found = journal.FindingJournal(rows).findings()
    summary = fin.summary_of(fin.Review(fin.CONVERGED, 1, found), 7)
    assert [f.defer for f in fin.as_review(summary).findings] == ["filed"]


def _in_process_run(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    *extra: str,
    head: str | None = "a" * 40,
    read: str | None = "o/r#9",
    saved: str | None = "saved/repo",
) -> tuple[int, dict, list]:
    """駆動と PR への記録を差し替えて `run` を打つ（git も相手役も起動しない）。HUB に渡った引数も返す。"""
    state = tmp_path / "state"
    state.mkdir(exist_ok=True)
    cfg = RunConfig(tmp_path, "feat/x", "origin/main", 7, state, False, ("codex",))
    made: list = []
    review = fin.Review(fin.CONVERGED, 1, (_held(fin.SKIPPED, "needs_user"),))

    def fake_drive(cfg_, launch, reader, clean, ci_for=None):
        reader(7)
        return drive.Outcome(review, state / "summary.json", (), (), head, reviewed_pr=read)

    monkeypatch.setattr(cli, "_ready", lambda args, stack: (cfg, saved, SimpleNamespace(held=None)))
    monkeypatch.setattr(cli.drive, "drive", fake_drive)
    monkeypatch.setattr(cli, "_report", lambda *a: ([], []))
    monkeypatch.setattr(cli, "HUB", lambda *a: made.append(a) or cli.Hub(None, None, lambda pr: None))
    code, got = run_cli(capsys, "run", "--pr", "7", "--state-dir", str(state), "--base", "origin/main", *extra)
    assert result.errors(got, code) == []
    return code, got, made


def test_issue_3780_run_stops_before_the_review_when_the_repository_differs_from_the_saved_state(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    code, got, made = _in_process_run(monkeypatch, capsys, tmp_path, "--repo", "o/r")
    assert got["cause"]["kind"] == "precondition" and "--state-dir" in got["summary"] and not made


def test_run_takes_the_given_repository(tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch) -> None:
    """`--repo` は HUB と子の `gh` へ渡り（状態の対象は大文字小文字を区別せずに照らす）、読んだ PR は駆動の結果の値で書く。"""
    monkeypatch.setenv("GH_REPO", "before/repo")
    pr_out = tmp_path / "reviewed-pr"
    head_out = tmp_path / "reviewed-head"
    code, got, made = _in_process_run(
        monkeypatch,
        capsys,
        tmp_path,
        "--repo",
        "o/r",
        "--stop-on-hold",
        "--reviewed-pr-out",
        str(pr_out),
        "--reviewed-out",
        str(head_out),
        saved="O/R",
    )
    assert (code, got["cause"]["kind"]) == (6, "incomplete") and got["gaps"][0]["kind"] == fin.GAP_HELD
    assert made == [("o/r", "O/R", tmp_path)] and os.environ["GH_REPO"] == "o/r"
    assert pr_out.read_text(encoding="utf-8") == "o/r#9\n" and head_out.read_text(encoding="utf-8") == "a" * 40 + "\n"


def test_run_empties_the_previous_reviewed_pr_and_writes_it_only_with_the_head(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """前の起動のファイルは空に戻し、HEAD を書かない起動は PR も書かない。引数が無ければ結果は今のまま。"""
    pr_out = tmp_path / "reviewed-pr"
    previous_output(pr_out, "o/r#1\n")
    code, got, made = _in_process_run(
        monkeypatch, capsys, tmp_path, "--reviewed-pr-out", str(pr_out), "--reviewed-out", str(tmp_path / "head"), head=None
    )
    assert (code, got["status"]) == (0, "ok") and pr_out.read_text(encoding="utf-8") == ""  # 同じファイルのまま空に戻す（r1-3）
    assert made == [(None, "saved/repo", tmp_path)]


@pytest.mark.parametrize("slug", ["norepo", "a/b/c", "/r"])
def test_run_refuses_a_malformed_repository_and_keeps_the_previous_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch, slug: str
) -> None:
    """起動できない打ち方では、前の起動の出力も消さない（PR 4638 の C4）。"""
    monkeypatch.setenv("GH_REPO", "before/repo")
    pr_out = tmp_path / "reviewed-pr"
    (tmp_path / "state").mkdir()
    previous_output(pr_out, "o/r#1\n")
    code, got, made = _in_process_run(monkeypatch, capsys, tmp_path, "--repo", slug, "--reviewed-pr-out", str(pr_out))
    assert got["cause"]["kind"] == "invalid" and not made and pr_out.read_text(encoding="utf-8") == "o/r#1\n"
    assert os.environ["GH_REPO"] == "before/repo"


def test_run_stops_when_the_reviewed_pr_cannot_be_written(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    code, got, _ = _in_process_run(
        monkeypatch,
        capsys,
        tmp_path,
        "--repo",
        "o/r",
        "--reviewed-pr-out",
        str(tmp_path / "no-such-dir" / "reviewed-pr"),
        "--reviewed-out",
        str(tmp_path / "head"),
        saved=None,
    )
    assert got["cause"]["kind"] == "precondition"


def test_run_writes_no_reviewed_pr_when_the_review_did_not_confirm_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR を読めないか head が一致しない回は、HEAD だけを書く。"""
    pr_out, head_out = tmp_path / "reviewed-pr", tmp_path / "head"
    _in_process_run(monkeypatch, capsys, tmp_path, "--reviewed-pr-out", str(pr_out), "--reviewed-out", str(head_out), read=None)
    assert head_out.exists() and not pr_out.exists()


def _reading_run(targets: list[str | None], pushed: set[str]) -> SimpleNamespace:
    """読んだ PR を持つ起動（push の送り先は Git の境界を差し替える）。"""
    pr = threads.ReadPr("o/r#9", "feat/x", "h0", "o/r")
    g = SimpleNamespace(push_repos=lambda remote: targets)
    return SimpleNamespace(cfg=SimpleNamespace(check_pr=True), read_pr=pr, pushed=pushed, g=g, remote="origin", warnings=[])


@pytest.mark.parametrize(
    ("head", "targets", "want"),
    [
        ("h0", ["other/r"], "o/r#9"),
        ("h1", ["O/R"], "o/r#9"),
        ("h1", ["other/r"], None),
        ("h1", ["o/r", None], None),
        ("h1", [], None),
        ("local", ["o/r"], None),
        (None, ["o/r"], None),
    ],
)
def test_the_reviewed_pr_needs_the_reviewed_head_to_be_in_the_pull_request(
    head: str | None, targets: list[str | None], want: str | None
) -> None:
    """読んだ head か、PR の head のリポジトリへ送った修正のコミットだけを PR の head と認める。"""
    run = _reading_run(targets, {"h1"})
    assert reviewed_pr.confirmed(run, head) == want
    assert bool(run.warnings) == (head == "h1" and want is None)
    run.read_pr = None
    assert reviewed_pr.confirmed(run, head) is None


@pytest.mark.parametrize(("read", "seen"), [("before", True), ("resent", True), ("elsewhere", False)])
def test_the_pull_request_read_before_a_resend_is_still_the_reviewed_one(read: str, seen: bool) -> None:
    """同期の前に読んだ head も、送り直した後に読んだ head も、同じ PR として扱う。"""
    run = SimpleNamespace(cfg=SimpleNamespace(branch="feat/x"), synced_head="before", sent="resent")
    pr = threads.ReadPr("o/r#9", "feat/x", read, "o/r")
    assert reviewed_pr.seen(run, pr) == (pr if seen else None)
    assert reviewed_pr.seen(run, pr._replace(branch="feat/y")) is None


def test_a_round_of_another_pull_request_is_not_reused() -> None:
    """読んだ PR の確認を求める起動は、同じ PR を読んだラウンドだけを使う。リポジトリ名の大文字小文字は区別しない。"""
    state = {store.ROUNDS: [{"head": "h1", scope_decide.PR: "o/r#9"}]}
    for pr, want in (("o/r#9", "h1"), ("o/r#10", None), (None, "h1")):
        assert scope_decide.read_by_all_head(state, scope_decide.Basis(pr=pr)) == want
    assert scope_decide.read_by_all_head({store.ROUNDS: [{"head": "h1"}]}, scope_decide.Basis(pr="o/r#9")) is None
    assert scope_decide.read_by_all_head(state, scope_decide.Basis(pr="O/R#9")) == "h1"


def test_without_the_request_the_push_targets_are_not_read() -> None:
    """読んだ PR の確認を求めない起動は、git を起動せず、記録も出さない。"""
    run = _reading_run(["o/r"], {"h1"})
    run.cfg.check_pr = False
    run.g.push_repos = lambda remote: pytest.fail("push の送り先を調べた")
    assert reviewed_pr.confirmed(run, "h1") is None


@pytest.mark.parametrize(
    ("pr", "reason"),
    [(None, "読めない"), (threads.ReadPr("o/r#9", "feat/x", "elsewhere", "o/r"), "elsewhere"[:9])],
)
def test_an_unconfirmed_pull_request_stops_before_the_reviewers(
    monkeypatch: pytest.MonkeyPatch, pr: threads.ReadPr | None, reason: str
) -> None:
    """確認を求める起動は、PR を読めないか head が違えば、相手役を起動せずに理由を返す。"""
    monkeypatch.setattr(carry, "reader", lambda cfg, reader_for, warnings: None)
    monkeypatch.setattr(carry, "read_threads", lambda prs, warnings, window: carry.Prior(pr=pr))
    cfg = SimpleNamespace(check_pr=True, branch="feat/x")
    g = SimpleNamespace()
    run = SimpleNamespace(cfg=cfg, g=g, data={}, synced_head="h0", sent="h0", read_pr=None, warnings=[], catch_up_until=None)
    monkeypatch.setattr(reviewed_pr, "behind", lambda run, pr, until: False)
    timer = reviewed_pr.Timer(lambda s: pytest.fail("待った"))
    with pytest.raises(drive.DriveStopped, match=reason) as stopped:
        drive._drive_rounds(run, lambda spec: pytest.fail("相手役を起動した"), None, timer)
    assert stopped.value.kind == "precondition"
    run.cfg.check_pr = False
    assert reviewed_pr.why_unread(run, pr) is not None  # 状態に対象のリポジトリが無いので、確認が要る
    run.data = {store.REPO_KEY: "o/r"}
    assert reviewed_pr.why_unread(run, pr) is None


def test_the_port_reports_the_pull_request_read_with_the_threads() -> None:
    page = {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": []}
    pull = {"baseRefName": "main", "headRefName": "feat/x", "headRefOid": "h0", "reviewThreads": page}
    pull["headRepository"] = {"nameWithOwner": "fork/r"}
    hub = SimpleNamespace(repo="o/r", repository=lambda query, variables: {"pullRequest": pull})
    port = threads.GitHubPort(hub, None, 9, RuntimeError)
    assert port.read_pr() is None
    port.open_threads()
    assert port.read_pr() == threads.ReadPr("o/r#9", "feat/x", "h0", "fork/r")


@pytest.mark.parametrize(("state", "opened"), [("OPEN", True), ("MERGED", False), ("CLOSED", False), (None, False)])
def test_the_port_reports_whether_the_pull_request_read_with_the_threads_is_open(state: object, opened: bool) -> None:
    page = {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": []}
    pull = {"baseRefName": "main", "headRefName": "feat/x", "headRefOid": "h0", "reviewThreads": page}
    if state is not None:
        pull["state"] = state
    port = threads.GitHubPort(SimpleNamespace(repo="o/r", repository=lambda query, variables: {"pullRequest": pull}), None, 9, RuntimeError)
    port.open_threads()
    assert port.read_pr().opened is opened


def test_the_pull_request_stays_identified_when_a_later_thread_page_fails() -> None:
    """一覧の続きを読めなくても、最初の応答で分かった PR は返し、一覧の失敗は注意にする。"""
    page = {"pageInfo": {"hasNextPage": True, "endCursor": "c1"}, "nodes": []}
    pull = {"baseRefName": "main", "headRefName": "feat/x", "headRefOid": "h0", "reviewThreads": page}
    pull["headRepository"] = {"nameWithOwner": "o/r"}

    def repository(query: str, variables: dict) -> dict:
        if "c1" in variables.values():
            raise RuntimeError("続きを読めない")
        return {"pullRequest": pull}

    port = threads.GitHubPort(SimpleNamespace(repo="o/r", repository=repository), None, 9, RuntimeError)
    warnings: list[str] = []
    prior = carry.read_threads(port, warnings)
    assert prior.pr == threads.ReadPr("o/r#9", "feat/x", "h0", "o/r") and prior.threads == []
    assert len(warnings) == 1 and "続きを読めない" in warnings[0]


# --- ラウンドテストの終わり方と前回の結果（#4850 の決定 6・不変条件 I3） -------------------------------


def test_issue_4850_test_failed_stops_with_its_own_cause_and_keeps_the_gaps() -> None:
    open_ = fin.Finding("r1-1", "止まる", fin.UNRESOLVED, None, "major")
    verdict = fin.finish(fin.Review(fin.TEST_FAILED, 1, (open_,)))
    assert (verdict.status, verdict.kind) == (result.STOPPED, fin.TEST_FAILED)
    assert [g["name"] for g in verdict.gaps] == ["r1-1"]
    assert fin.finish(fin.Review(fin.TEST_FAILED, 1, ())).kind == fin.TEST_FAILED


def test_issue_4850_a_stop_from_the_round_tests_comes_before_every_other_ending() -> None:
    """テストを実行できずに止まったら、終わり方や欠けによらずその停止理由で止まる。要約を書いて読み戻しても同じ。"""
    review = fin.Review(
        fin.ERROR, 1, (), stop=("deps_missing", "ラウンドテストを実行できずに止まった: pytest: 見つからない"), tests={"status": "not_run"}
    )
    verdict = fin.finish(fin.as_review(fin.summary_of(review, 7)))
    assert (verdict.status, verdict.kind) == (result.STOPPED, "deps_missing") and "pytest" in verdict.summary
    assert fin.as_review(fin.summary_of(review, 7)).tests == {"status": "not_run"}


def _converged(tests: object = None, head: str = "h1") -> dict:
    record = {"verdict": fin.CONVERGED, "head": head}
    return record if tests is None else {**record, fin.TESTS: tests}


@pytest.mark.parametrize("status", fin.TESTS_SETTLED)
def test_issue_4850_reusable_record_needs_settled_tests_on_the_same_head_and_settings(status: str) -> None:
    basis = scope_decide.Basis()
    assert scope_decide.reusable_record(_converged({"head": "h1", "settings": "d", "status": status}), basis, "h1", "d")


def test_an_earlier_version_record_is_reread_only_when_the_missing_left_out_is_the_only_gap() -> None:
    """PR 5577 の r8-4: 差し引いた範囲の記録が無いことだけが前回の結果を返せない理由なら、読み直し（計画の `reread`）にする。"""
    passed = {"head": "h1", "settings": "d", "status": "passed"}
    basis = scope_decide.Basis(left_out="")
    old = _converged(passed)
    assert not scope_decide.reusable_record(old, basis, "h1", "d")
    assert scope_decide.rereads_earlier_version(old, basis, "h1", "d")
    # 範囲の記録がある・範囲を照らさない起動・ほかの条件も違う（head・テストの設定）なら読み直しではない
    assert not scope_decide.rereads_earlier_version({**old, scope_decide.LEFT_OUT: "m"}, basis, "h1", "d")
    assert not scope_decide.rereads_earlier_version(old, scope_decide.Basis(), "h1", "d")
    assert not scope_decide.rereads_earlier_version(old, basis, "h2", "d")
    assert not scope_decide.rereads_earlier_version(old, basis, "h1", "other")


@pytest.mark.parametrize(
    "record",
    [
        _converged(),  # ラウンドテストを足す前の記録（テストの記録が無い）
        _converged({"head": "h0", "settings": "d", "status": "passed"}),
        _converged({"head": "h1", "settings": "other", "status": "passed"}),
        _converged({"head": "h1", "settings": "d", "status": "failed"}),
        _converged({"head": "h1", "settings": "d", "status": "passed"}, head="h0"),
        {"verdict": drive.CHANGES_REQUIRED, "head": "h1", fin.TESTS: {"head": "h1", "settings": "d", "status": "passed"}},
    ],
)
def test_issue_4850_reusable_record_refuses_a_record_without_matching_tests(record: dict) -> None:
    assert not scope_decide.reusable_record(record, scope_decide.Basis(), "h1", "d")


# --- 責了（#4850 の決定 3・不変条件 I4） ----------------------------------------------------------------

SIGNED = {"commit": "h2", "self_review": "直した差分を読み直した", fin.MVV_CHECKED: True}


def test_issue_4850_signed_off_is_ok_like_convergence_and_adds_no_notice() -> None:
    """受け入れ条件 7: 責了はレビュー済みと同じに扱い、収束と同じく `status: ok` で判断も注意も足さない。"""
    light = fin.Finding("r1-1", "語の揺れ", fin.UNRESOLVED, None, "minor")
    verdict = fin.finish(fin.Review(fin.SIGNED_OFF, 4, (light,)))
    assert (verdict.status, verdict.kind, verdict.decisions, verdict.warnings) == (result.OK, None, (), ())
    assert fin.SIGNED_OFF in verdict.summary


def test_issue_4850_the_summary_keeps_the_signed_off_commit() -> None:
    review = fin.Review(fin.SIGNED_OFF, 1, (), signed_off=SIGNED, tests={"status": "passed"})
    assert fin.as_review(fin.summary_of(review, 7)).signed_off == SIGNED
    assert fin.as_review(fin.summary_of(fin.Review(fin.CONVERGED, 1, ()), 7)).signed_off is None


def _signed(tests: object, commit: str = "h2", head: str = "h1", **extra: object) -> dict:
    return {"verdict": fin.SIGNED_OFF, "head": head, fin.TESTS: tests, "signed_off": {**SIGNED, "commit": commit, **extra}}


def test_issue_4850_reusable_record_reads_the_signed_off_commit_not_the_reviewed_head() -> None:
    """前回の結果を返す条件の `signed_off` の列: 修正の前に読んだ head が今の HEAD と違っても、責了のコミットが等しければ真。"""
    passed = {"head": "h2", "settings": "d", "status": "passed"}
    assert scope_decide.reusable_record(_signed(passed), scope_decide.Basis(), "h2", "d")


@pytest.mark.parametrize(
    "record",
    [
        _signed({"head": "h2", "settings": "d", "status": "passed"}, commit="h3"),
        _signed({"head": "h1", "settings": "d", "status": "passed"}),  # 修正の前のテストでは代えない
        _signed({"head": "h2", "settings": "other", "status": "passed"}),
        _signed({"head": "h2", "settings": "d", "status": "failed"}),
        _signed(None),
        {"verdict": fin.SIGNED_OFF, "head": "h2", fin.TESTS: {"head": "h2", "settings": "d", "status": "passed"}},
    ],
)
def test_issue_4850_reusable_record_refuses_a_signed_off_record_that_does_not_match(record: dict) -> None:
    assert not scope_decide.reusable_record(record, scope_decide.Basis(), "h2", "d")


def test_issue_4850_signed_off_reuse_needs_the_mvv_check_on_the_signed_off_commit() -> None:
    """承認済みの MVV があるとき、責了のコミットで根拠の記述を確かめ終えていなければ返さない（修正の前の head の確かめでは代えない）。"""
    approved = "approved:v1"
    basis = scope_decide.Basis(mvv=approved)
    passed = {"head": "h2", "settings": "d", "status": "passed"}
    row = _signed(passed, **{fin.MVV_CHECKED: False})
    row |= {fin.MVV_CHECKED: True, scope_decide.MVV: {scope_decide.MVV_ID: approved}}
    assert not scope_decide.reusable_record(row, basis, "h2", "d")
    row["signed_off"][fin.MVV_CHECKED] = True
    assert scope_decide.reusable_record(row, basis, "h2", "d")


def _pull(head_repo: object, login: object = "dev") -> dict:
    return {"head": {"repo": head_repo}, "base": {"repo": {"full_name": "o/r"}}, "user": {"login": login}}


@pytest.mark.parametrize(
    ("pull", "want"),
    [
        (_pull({"full_name": "o/r"}), (False, "write")),
        (_pull({"full_name": "fork/r"}), (True, "write")),
        (_pull(None), (True, "write")),  # 消したフォークの PR は head の repo が null
        (_pull({"full_name": "o/r"}, login=None), (False, None)),
    ],
)
def test_issue_4850_the_port_reads_whether_the_pr_is_a_fork_and_the_author_permission(pull: dict, want: tuple) -> None:
    """決定 5: ラウンドテストを手元で実行してよいかの材料（フォークか・作者の権限）を PR の REST の応答 1 回から読む。"""
    asked: list[str] = []
    hub = SimpleNamespace(repo="o/r", rest=lambda method, path: pull, permission=lambda login: asked.append(login) or "write")
    assert threads.GitHubPort(hub, None, 9, RuntimeError).author_access() == want
    assert asked == ([] if want[1] is None else ["dev"])


@pytest.mark.parametrize("key", ["fix", drive_tests.TEST_FIXES])
def test_issue_4850_a_rebased_send_is_not_signed_off(monkeypatch: pytest.MonkeyPatch, key: str) -> None:
    """指摘の修正でもテストの修正でも、origin の先頭へ載せ直して送れば、下に入ったコミットを誰も読んでいないので責了にしない。"""
    pushed = fixer.push.PushResult(True, True, "theirs", "h2", None, ())
    monkeypatch.setattr(fixer.push, "push_fix", lambda *_: pushed)
    git_ = SimpleNamespace(rev_parse=lambda _: "h2", run=lambda *_: "h2\n")
    run = SimpleNamespace(g=git_, cfg=SimpleNamespace(branch="b"), sent="h0", note=lambda *_: None, data={})
    fix = {"self_review": "直した差分を読み直した"}
    assert fixer.send_fix(run, 1, "h1", fix)
    record = {key: fix if key == "fix" else [fix], fin.TESTS: {"head": "h2"}}
    assert not drive_tests._sign_off(run, record)
    assert fin.SIGNED not in record


@pytest.mark.parametrize(
    ("extension", "names"),
    [
        ({"required": 3, "unreviewed_fix": True}, [("no_extension_round", "extension_rounds>=3"), ("unreviewed_fix", "last_round")]),
        ({"required": 1, "unreviewed_fix": False}, [("no_extension_round", "extension_rounds>=1")]),
    ],
)
def test_issue_5120_extension_gap_carries_the_required_value_and_the_unread_fix(extension: dict, names: list) -> None:
    """延長枠切れの欠けの名前は続けるのに要る値を持ち、最後の修正が読まれていなければ `last_round` の欠けを足す。要約を通しても変わらない。"""
    review = fin.Review(fin.MAX_ROUNDS, 0, (), stop=("incomplete", "使い切った"), extension=extension)
    again = fin.as_review(json.loads(json.dumps(fin.summary_of(review, 7))))
    for item in (review, again):
        got = fin.finish(item)
        assert (got.status, got.kind) == ("stopped", "incomplete")
        assert [(g["kind"], g["name"]) for g in got.gaps] == names
