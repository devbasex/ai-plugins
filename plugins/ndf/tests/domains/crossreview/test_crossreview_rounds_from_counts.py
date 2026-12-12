"""`drive._rounds_from` が要約へ渡す「この起動で終えたラウンド数」と、延長枠切れの判定に使う区分のラウンド一覧（I-001 の前に固定する）。
状態を辞書で組み、ラウンドの本体・テストの再開・保存・要約を差し替える。要約は渡された数と停止・延長の値を返す。"""

from __future__ import annotations

import copy
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest

from ndf.domains.crossreview import drive, drive_tests
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import rounds_decide as rd

CR = rd.CHANGES_REQUIRED
SUMMARY = drive._summary  # 差し替える前の要約（最終出力まで確かめるテストで使う）
NOT_RUN = {"status": fin.TEST_NOT_RUN, "head": "h3", "from": "b0"}
FIXED = {"fix": {"commit": "c", "fixed": ["r1-1"]}, rd.CRITICAL_KEY: True}


class _Journal:
    def __init__(self, open_: Optional[list] = None) -> None:
        self.open_ = list(open_ or [])

    def pending(self, handed: Any) -> tuple[list, list]:
        return list(self.open_), []


def _row(n: int, kind: str, pool: str, **extra: Any) -> dict[str, Any]:
    row: dict[str, Any] = {"round": n, "verdict": CR, rd.KIND: kind, rd.LAST: kind == rd.EXTENSION, "head": f"h{n}", **extra}
    if kind == rd.EXTENSION:
        row[rd.EXTENDED] = rd.CRITICAL_FIXED
    if pool:
        row[rd.POOL] = pool
    return row


def _exhausted(pool: str, last: dict[str, Any]) -> list[dict[str, Any]]:
    """通常 1・延長 2 を使い切った区分の記録（最後は誤りで止め、`last` で上書きする）。"""
    rows = [_row(1, rd.NORMAL, pool, **FIXED), _row(2, rd.EXTENSION, pool, **FIXED), _row(3, rd.EXTENSION, pool, **FIXED)]
    rows[-1].update({"verdict": fin.ERROR, **last})
    return rows


def _run(rounds: list[dict[str, Any]], pool: str, extension_rounds: int, journal: Any = None) -> drive._Run:
    cfg = SimpleNamespace(
        round_pool=pool,
        max_rounds=1,
        extension_rounds=extension_rounds,
        gate_rejections=0,
        handed=(),
        settings=SimpleNamespace(limits_ignored=False),
    )
    return drive._Run(
        cfg=cfg, g=None, ref=None, data={"rounds": rounds}, journal=journal or _Journal(), warnings=[], process=[], history=[]
    )  # type: ignore[arg-type]


def _not_run_last(run: drive._Run, plan: rd.RoundPlan) -> Optional[dict[str, Any]]:
    pooled = rd.in_pool(run.data["rounds"], drive._run_pool(run))
    last = pooled[-1] if pooled else {}
    return last if (last.get(fin.TESTS) or {}).get("status") == fin.TEST_NOT_RUN else None


@pytest.fixture
def got(monkeypatch) -> SimpleNamespace:
    """要約へ渡した数を記録し、ラウンドの本体は記録を 1 つ足して `outcome` を返す。テストの再開は `resumed_to` を返す。"""
    seen = SimpleNamespace(counts=[], rounds=[], resumed=[], outcome=fin.CONVERGED, resumed_to=fin.CONVERGED)

    def summary(run: drive._Run, final: str, ran: list, reused: bool = False) -> tuple:
        seen.counts.append(len(ran))
        return final, run.stop, run.extension

    def round_(run: drive._Run, slot: rd.Slot, launch: Any) -> Optional[str]:
        seen.rounds.append(slot.round)
        run.data["rounds"].append(_row(slot.round, slot.kind, drive._run_pool(run)))
        return seen.outcome

    def resume(run: Any, launch: Any, record: dict[str, Any]) -> Optional[str]:
        seen.resumed.append(record["round"])
        return seen.resumed_to

    monkeypatch.setattr(drive, "_reusable", lambda run: (False, False))
    monkeypatch.setattr(drive, "_save", lambda run: None)
    monkeypatch.setattr(drive, "_summary", summary)
    monkeypatch.setattr(drive, "_tests_resume", _not_run_last)
    monkeypatch.setattr(drive_tests, "resume_tests", resume)
    monkeypatch.setattr(drive, "_round", round_)
    return seen


def _launch(*a: Any, **k: Any) -> None:
    return None


@pytest.mark.parametrize("pool", ["", "p1"])
def test_stop_before_resuming_counts_no_round(got: SimpleNamespace, pool: str) -> None:
    """延長枠切れでテストの再開より前に止まると、終えたラウンド数は 0。過程の注意は次のラウンドの番号（4）で残す。"""
    run = _run(_exhausted(pool, {fin.TESTS: copy.deepcopy(NOT_RUN)}), pool, 2)
    final, stop, extension = drive._rounds_from(run, _launch)
    assert (final, stop[0], extension, got.counts) == (fin.MAX_ROUNDS, "incomplete", {"required": 3, "unreviewed_fix": True}, [0])
    assert run.process[-1]["run"] == "round 4 plan"
    assert run.warnings == [stop[1]]


def test_a_new_round_counts_one(got: SimpleNamespace) -> None:
    """記録の無い状態から 1 ラウンドを回して収束すると、終えたラウンド数は 1。"""
    final, stop, extension = drive._rounds_from(_run([], "", 2), _launch)
    assert (final, stop, extension, got.rounds, got.counts) == (fin.CONVERGED, None, None, [1], [1])


def test_rounds_after_existing_ones_count_only_this_run(got: SimpleNamespace) -> None:
    """既に 1 ラウンドある状態から回すと、この起動で足したラウンドだけを数える。"""
    rows = [_row(1, rd.NORMAL, "", **FIXED)]
    final, _, _ = drive._rounds_from(_run(rows, "", 2), _launch)
    assert (final, got.rounds, got.counts) == (fin.CONVERGED, [2], [1])


def test_resumed_tests_that_end_count_the_resumed_round(got: SimpleNamespace) -> None:
    """止まったテストを再開してそのまま終わると、再開したラウンドを 1 と数える。"""
    rows = _exhausted("", {"fix": {"commit": "h3", "fixed": []}, fin.TESTS: copy.deepcopy(NOT_RUN)})
    final, stop, _ = drive._rounds_from(_run(rows, "", 2), _launch)
    assert (final, stop, got.resumed, got.rounds, got.counts) == (fin.CONVERGED, None, [3], [], [1])


def test_resumed_tests_then_a_new_round_count_both(got: SimpleNamespace) -> None:
    """再開したテストが終わらず次のラウンドを回すと、再開分の 1 と足したラウンドの 1 で 2。"""
    rows = [_row(1, rd.NORMAL, "", fix={"commit": "h1", "fixed": []}, **{fin.TESTS: {**NOT_RUN, "head": "h1"}})]
    got.resumed_to = None
    final, _, _ = drive._rounds_from(_run(rows, "", 2), _launch)
    assert (final, got.resumed, got.rounds, got.counts) == (fin.CONVERGED, [1], [2], [2])


def test_no_reserve_after_resumed_tests_counts_the_resumed_round(got: SimpleNamespace) -> None:
    """再開したテストの後に回せるラウンドが無ければ延長枠切れで止まり、終えたラウンド数は再開分の 1。修正の無い最後の記録なので
    読まれていない修正は無い。"""
    rows = _exhausted("", {"fix": {"commit": "h3", "fixed": []}, rd.CRITICAL_KEY: False, fin.TESTS: copy.deepcopy(NOT_RUN)})
    got.resumed_to = None
    final, stop, extension = drive._rounds_from(_run(rows, "", 2, _Journal([{"id": "r3-1", "severity": "major"}])), _launch)
    assert (final, stop[0], extension) == (fin.MAX_ROUNDS, "incomplete", {"required": 3, "unreviewed_fix": False})
    assert (got.resumed, got.rounds, got.counts) == ([3], [], [1])


def test_other_pools_are_not_counted_for_the_reserve(got: SimpleNamespace) -> None:
    """別の区分の記録が後ろにあっても、延長枠切れの判定と読まれていない修正は起動の区分の最後の記録で決める。"""
    rows = _exhausted("p1", {fin.TESTS: copy.deepcopy(NOT_RUN)}) + [_row(4, rd.NORMAL, "p2")]
    run = _run(rows, "p1", 2)
    final, stop, extension = drive._rounds_from(run, _launch)
    assert (final, stop[0], extension, got.counts) == (fin.MAX_ROUNDS, "incomplete", {"required": 3, "unreviewed_fix": True}, [0])
    assert run.process[-1]["run"] == "round 5 plan"  # 番号は区分を問わず全体の続き


def test_a_fresh_pool_runs_despite_another_pool_being_exhausted(got: SimpleNamespace) -> None:
    """別の区分が延長を使い切っていても、記録の無い区分は止めずに回し、番号は全体の続き（4）から振る。"""
    final, stop, _ = drive._rounds_from(_run(_exhausted("p1", {}), "p2", 2), _launch)
    assert (final, stop, got.rounds, got.counts) == (fin.CONVERGED, None, [4], [1])


def test_no_reserve_after_resumed_tests_reads_the_unreviewed_fix_from_its_own_pool(got: SimpleNamespace) -> None:
    """再開したテストの後の延長枠切れでも、読まれていない修正は起動の区分の最後の記録で決める（後ろにある別の区分の critical の
    修正は数えない）。"""
    last = {"fix": {"commit": "h3", "fixed": []}, rd.CRITICAL_KEY: False, fin.TESTS: copy.deepcopy(NOT_RUN)}
    rows = _exhausted("p1", last) + [_row(4, rd.NORMAL, "p2", **FIXED)]
    got.resumed_to = None
    final, stop, extension = drive._rounds_from(_run(rows, "p1", 2, _Journal([{"id": "r3-1", "severity": "major"}])), _launch)
    assert (final, stop[0], extension) == (fin.MAX_ROUNDS, "incomplete", {"required": 3, "unreviewed_fix": False})
    assert (got.resumed, got.rounds, got.counts) == ([3], [], [1])


def test_resumed_tests_followed_by_another_pool_report_the_resumed_head(got: SimpleNamespace, monkeypatch, tmp_path: Path) -> None:
    """r1-4: 再開した区分のラウンドの後ろに、別の区分の `incomplete_reviewers` のラウンドがあっても、テストを再開して収束すれば、
    結果のレビュー済み HEAD は再開したラウンドの head（h3）になる。状態ファイルの末尾（別の区分）からは選ばない。要約は実物を通す。"""
    monkeypatch.setattr(drive, "_summary", SUMMARY)
    monkeypatch.setattr(
        drive.drive_mvv, "_check_final_head", lambda run, final, n, local=None, reused=False: drive.drive_mvv._FinalCheck(True)
    )
    monkeypatch.setattr(drive.drive_mvv, "_mvv_results", lambda run: (None, None))
    monkeypatch.setattr(drive.experiment, "record", lambda *a, **k: None)
    last = {"fix": {"commit": "h3", "fixed": []}, fin.TESTS: copy.deepcopy(NOT_RUN)}
    rows = _exhausted("p1", last) + [_row(4, rd.NORMAL, "p2", verdict=fin.INCOMPLETE_REVIEWERS)]
    run = _run(rows, "p1", 2, SimpleNamespace(pending=lambda handed: ([], []), findings=lambda: (), rows={}))
    run.cfg.state_dir, run.cfg.check_pr, run.cfg.follow_base = tmp_path, False, False
    run.ref = SimpleNamespace(origin_pr=None, current_pr=None)
    out = drive._rounds_from(run, _launch)
    assert (out.review.final, out.review.rounds, out.reviewed_head, got.resumed, got.rounds) == (fin.CONVERGED, 1, "h3", [3], [])


def test_no_reserve_after_an_errored_major_fix_reports_the_unreviewed_fix(got: SimpleNamespace) -> None:
    """r1-5: 最後の延長ラウンドで major を直して送り（critical ではない）、責了の条件がそろわず誤りで止まった区分は、延長枠切れで
    止まるときに重要度を問わず、読まれていない修正を載せる。critical の修正ではないので、テストの再開の前には止めない。"""
    rows = _exhausted("", {rd.CRITICAL_KEY: False})
    final, stop, extension = drive._rounds_from(_run(rows, "", 2), _launch)
    assert (final, stop[0], extension["unreviewed_fix"], got.rounds) == (fin.MAX_ROUNDS, "incomplete", True, [])


def test_no_reserve_after_a_signed_off_round_reports_no_unreviewed_fix(got: SimpleNamespace) -> None:
    """責了で終えたラウンドの修正は、直した側の責任でレビュー済みと同じに扱うので、延長枠切れでも読まれていない修正に数えない。"""
    rows = _exhausted("", {rd.CRITICAL_KEY: False, "verdict": fin.SIGNED_OFF})
    final, stop, extension = drive._rounds_from(_run(rows, "", 2), _launch)
    assert (stop[0], extension["unreviewed_fix"], got.rounds) == ("incomplete", False, [])
