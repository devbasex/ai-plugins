"""`drive._summary` が終わり方を決める前の根拠の記述の確かめを、いつ行い、いつ省くか（I-005 の前に固定する）。
`drive_mvv._check_final_head` は差し替えず、その下の補助（`_final_head`・`_check_sent`・`_check_unsent`）だけを記録に差し替える。
省く判定が `_summary` から `_check_final_head` へ移っても、外から見た振る舞いは同じであることを確かめる。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest

from ndf.domains.crossreview import drive, drive_mvv, drive_reuse
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview.journal import FindingJournal

SENT = "sent1"
APPROVED = object()  # 承認済みの MVV の代わり（`criteria_decide.approved` が真を返す）


@pytest.fixture
def calls(monkeypatch) -> SimpleNamespace:
    """確かめの補助の呼び出しを記録する。`sent` と `unsent` は補助が返す値。"""
    seen = SimpleNamespace(final_head=[], sent=[], unsent=[], sent_result=(True, False), unsent_result=0)
    monkeypatch.setattr(drive_mvv.criteria_decide, "approved", lambda snap: snap if snap is APPROVED else None)

    def final_head(run: Any, final: str, rounds: int) -> str:
        seen.final_head.append((final, rounds))
        return "local1"

    def check_sent(run: Any, rounds: int) -> tuple[bool, bool]:
        seen.sent.append(rounds)
        return seen.sent_result

    def check_unsent(run: Any, head: str) -> Optional[int]:
        seen.unsent.append(head)
        return seen.unsent_result

    monkeypatch.setattr(drive_mvv, "_final_head", final_head)
    monkeypatch.setattr(drive_mvv, "_check_sent", check_sent)
    monkeypatch.setattr(drive_mvv, "_check_unsent", check_unsent)
    monkeypatch.setattr(drive_mvv, "_mvv_results", lambda run: (None, None))
    monkeypatch.setattr(drive.experiment, "record", lambda *a, **k: None)
    return seen


def _run(tmp_path: Path, snapshot: Any = APPROVED) -> Any:
    saved: list[bool] = []
    rows = [{"round": 1, "verdict": fin.CONVERGED, "head": SENT}]
    run = SimpleNamespace(
        snapshot=snapshot,
        sent=SENT,
        data={"rounds": rows},
        save=lambda: saved.append(True),
        journal=FindingJournal(),
        seats=(),
        cfg=SimpleNamespace(state_dir=tmp_path, check_pr=False, follow_base=False, handed=()),
        stop=None,
        extension=None,
        ref=SimpleNamespace(origin_pr=None, current_pr=None),
        warnings=[],
        process=[],
        mvv_branch="main",
        read_pr=None,
    )
    run.saved = saved
    return run


def _spent(head: str) -> drive_reuse.Exhausted:
    return drive_reuse.Exhausted("止まった", "", [], None, head, ())  # type: ignore[arg-type]  # 計画は要約で使わない


def test_reused_result_without_a_stop_skips_the_final_check(calls: SimpleNamespace, tmp_path: Path) -> None:
    """前回の収束・責了を返すだけ（`reused` で上限の停止が無い）なら確かめ直さず、確かめ終えた扱い・手元の誤り 0 件で返す。"""
    run = _run(tmp_path)
    out = drive._summary(run, fin.CONVERGED, run.data["rounds"], reused=True)
    assert (out.review.mvv_checked, out.review.unsent_citations) == (True, 0)
    assert (calls.final_head, calls.sent, calls.unsent, run.saved) == ([], [], [], [])
    assert out.reused is True


def test_reused_limit_stop_checks_at_the_stopped_head(calls: SimpleNamespace, tmp_path: Path) -> None:
    """上限で止まった結果を返すときは、止まったときの head で確かめ直す（記録から head を選ばない。#5108）。"""
    run = _run(tmp_path)
    calls.sent_result, calls.unsent_result = (False, False), 2
    out = drive._summary(run, fin.MAX_ROUNDS, run.data["rounds"], reused=True, spent=_spent("stop1"))
    assert (out.review.mvv_checked, out.review.unsent_citations) == (False, 2)
    assert (calls.final_head, calls.sent, calls.unsent) == ([], [1], ["stop1"])


def test_reused_limit_stop_at_the_sent_head_does_not_check_unsent(calls: SimpleNamespace, tmp_path: Path) -> None:
    """止まったときの head が PR に届いたコミットなら、手元だけのコミットは確かめない。"""
    run = _run(tmp_path)
    out = drive._summary(run, fin.MAX_ROUNDS, run.data["rounds"], reused=True, spent=_spent(SENT))
    assert (out.review.mvv_checked, out.review.unsent_citations) == (True, 0)
    assert (calls.sent, calls.unsent) == ([1], [])


def test_fresh_result_checks_at_the_recorded_head(calls: SimpleNamespace, tmp_path: Path) -> None:
    """今回の起動で回したラウンドの結果は、記録から選んだ head で確かめる。"""
    run = _run(tmp_path)
    calls.unsent_result = 3
    out = drive._summary(run, fin.CONVERGED, run.data["rounds"])
    assert (out.review.mvv_checked, out.review.unsent_citations) == (True, 3)
    assert (calls.final_head, calls.sent, calls.unsent) == ([(fin.CONVERGED, 1)], [1], ["local1"])


def test_fresh_result_with_unchecked_local_head_is_not_checked(calls: SimpleNamespace, tmp_path: Path) -> None:
    """手元のコミットを確かめられなければ、確かめ終えていない扱い・件数 0 で返す。"""
    run = _run(tmp_path)
    calls.unsent_result = None
    out = drive._summary(run, fin.CONVERGED, run.data["rounds"])
    assert (out.review.mvv_checked, out.review.unsent_citations) == (False, 0)


@pytest.mark.parametrize("reused", [False, True])
def test_without_an_approved_mvv_nothing_is_checked(calls: SimpleNamespace, tmp_path: Path, reused: bool) -> None:
    """承認済みの MVV が無ければ、起動の種類によらず確かめずに確かめ終えた扱いで返す。"""
    run = _run(tmp_path, snapshot=None)
    spent = _spent("stop1") if reused else None
    out = drive._summary(run, fin.MAX_ROUNDS, run.data["rounds"], reused=reused, spent=spent)
    assert (out.review.mvv_checked, out.review.unsent_citations) == (True, 0)
    assert (calls.final_head, calls.sent, calls.unsent, run.saved) == ([], [], [], [])
