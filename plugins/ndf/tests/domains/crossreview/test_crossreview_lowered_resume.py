"""進行中に `extension_rounds` を下げた再開（#5120 の Task 4）。状態を辞書で組み、`drive._rounds_from` を直接呼ぶ。
ラウンドの本体・テストの実行・状態の保存・要約は差し替え、相手役・修正担当・Git を起動しない。"""

from __future__ import annotations

import copy
import json
from types import SimpleNamespace
from typing import Any, Optional

import pytest

from ndf.domains.crossreview import drive, drive_tests
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import rounds_decide as rd

CR = rd.CHANGES_REQUIRED
NOT_RUN = {"status": fin.TEST_NOT_RUN, "head": "h3", "from": "b0"}


class _Journal:
    """未解決の指摘もまだ決めていない足すべき内容も無いジャーナル。"""

    def pending(self, handed: Any) -> tuple[list, list]:
        return [], []


def _row(n: int, kind: str, pool: str, **extra: Any) -> dict[str, Any]:
    row: dict[str, Any] = {"round": n, "verdict": CR, rd.KIND: kind, rd.LAST: kind == rd.EXTENSION, "head": f"h{n}", **extra}
    if kind == rd.EXTENSION:
        row[rd.EXTENDED] = rd.CRITICAL_FIXED
    if pool:
        row[rd.POOL] = pool
    return row


def _rounds(pool: str, last: dict[str, Any]) -> list[dict[str, Any]]:
    """通常ラウンド 1 と延長ラウンド 2 つ（どれも critical を直した）。最後のラウンドは誤りで止めた記録にし、`last` で上書きする
    （`last` に `verdict` があればそれを使う）。"""
    fixed = {"fix": {"commit": "c", "fixed": ["r1-1"]}, rd.CRITICAL_KEY: True}
    rows = [_row(1, rd.NORMAL, pool, **fixed), _row(2, rd.EXTENSION, pool, **fixed), _row(3, rd.EXTENSION, pool, **fixed)]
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


def _stub_drive(monkeypatch) -> None:
    """前回の結果の再利用の判定・状態の保存・要約を差し替える（要約は終わり方・停止・延長枠切れの値を返す）。"""
    monkeypatch.setattr(drive, "_reusable", lambda run: (False, False))
    monkeypatch.setattr(drive, "_save", lambda run: None)
    monkeypatch.setattr(drive, "_summary", lambda run, final, n, reused=False: (final, run.stop, run.extension))


def _not_run_last(run: drive._Run, plan: rd.RoundPlan) -> Optional[dict[str, Any]]:
    """止まったテストの再開（`_tests_resume` の代わり）。区分の最後のラウンドが `not_run` で止まっていれば、その記録。"""
    last = rd.in_pool(run.data["rounds"], drive._run_pool(run))[-1]
    return last if (last.get(fin.TESTS) or {}).get("status") == fin.TEST_NOT_RUN else None


@pytest.fixture
def calls(monkeypatch) -> SimpleNamespace:
    """ラウンドの本体とテストの再開も差し替え、呼ばれたラウンドと再開したラウンドの番号を記録する。"""
    got = SimpleNamespace(rounds=[], resumed=[])

    def resume(run: Any, launch: Any, record: dict[str, Any]) -> Optional[str]:
        got.resumed.append(record["round"])
        return fin.CONVERGED

    def round_(run: drive._Run, slot: rd.Slot, launch: Any) -> Optional[str]:
        got.rounds.append(slot)
        return fin.CONVERGED

    _stub_drive(monkeypatch)
    monkeypatch.setattr(drive, "_tests_resume", _not_run_last)
    monkeypatch.setattr(drive_tests, "resume_tests", resume)
    monkeypatch.setattr(drive, "_round", round_)
    return got


@pytest.mark.parametrize("pool", ["", "p1"])
@pytest.mark.parametrize("last", [{}, {fin.TESTS: NOT_RUN}])
def test_lowered_extension_rounds_stop_before_resuming_the_tests(calls: SimpleNamespace, pool: str, last: dict) -> None:
    """設定 3 で延長を 2 つ使い、最後のラウンドで critical を直した後に設定を 2 へ下げると、テストの再開もラウンドもせずに
    `incomplete` で止まり、状態の `rounds` を変えない。続けるのに要る値（3）と、最後の修正が読まれていないことを返す。"""
    rounds = _rounds(pool, last)
    before = json.dumps(rounds, sort_keys=True)
    final, stop, extension = drive._rounds_from(_run(rounds, pool, 2), lambda *a, **k: None)
    assert (final, stop[0], extension) == (fin.MAX_ROUNDS, "incomplete", {"required": 3, "unreviewed_fix": True})
    assert "`limits.extension_rounds` を 3 以上" in stop[1]
    assert (calls.rounds, calls.resumed, json.dumps(rounds, sort_keys=True)) == ([], [], before)


@pytest.mark.parametrize("pool", ["", "p1"])
def test_raising_the_setting_back_continues_with_an_extension_round_of_the_same_pool(calls: SimpleNamespace, pool: str) -> None:
    """設定を要る値（3）へ戻すと、同じ区分の延長ラウンド（critical を直した修正を読む最後のラウンド）が選ばれる。"""
    final, stop, _ = drive._rounds_from(_run(_rounds(pool, {}), pool, 3), lambda *a, **k: None)
    assert (final, stop, calls.rounds) == (fin.CONVERGED, None, [rd.Slot(4, rd.EXTENSION, rd.CRITICAL_FIXED, True)])


@pytest.mark.parametrize(
    "last",
    [
        # 全件を見送ってコミットが進まなかった（修正の記録はあるが、読まれていない修正は無い）
        {"fix": {"commit": "h3", "fixed": []}, fin.TESTS: NOT_RUN},
        # 前の修正を読む延長ラウンドで、自分では直さずテストだけが止まった
        {"fix": None, rd.CRITICAL_KEY: False, fin.TESTS: NOT_RUN},
    ],
)
def test_a_round_without_an_unread_fix_resumes_its_tests_even_without_reserve(calls: SimpleNamespace, last: dict) -> None:
    """レビュー待ちの修正の無い記録は、延長を使い切っていても止めずにテストを再開する（`precondition` にもしない）。"""
    rounds = _rounds("", last)
    if last.get("fix") is None:
        rounds[-1].pop("fix")
    final, stop, _ = drive._rounds_from(_run(rounds, "", 2), lambda *a, **k: None)
    assert (final, stop, calls.resumed, calls.rounds) == (fin.CONVERGED, None, [3], [])


def _passed(run: Any, round_no: int, record: dict[str, Any], start: str, launch: Any) -> str:
    """ラウンドテストの実行の代わり。止まったテストと静的解析が通ったことにする。"""
    record[fin.TESTS] = {**record[fin.TESTS], "status": fin.TEST_PASSED}
    record[rd.LINT] = {"status": "passed"}
    return fin.TEST_PASSED


def _tested(monkeypatch, record: dict[str, Any], resume: bool, open_: Optional[list] = None) -> Optional[str]:
    """`record` のラウンドテストを実物の `after_tests` で回す（`resume` なら止まったテストの再開 `resume_tests` から）。テストの実行だけを
    差し替えて通ったことにする。`open_` はジャーナルに残る未解決の指摘。"""
    monkeypatch.setattr(drive_tests, "_round_tests", _passed)
    journal = SimpleNamespace(pending=lambda handed: (list(open_ or []), []))
    run = SimpleNamespace(data={"rounds": [record]}, journal=journal, cfg=SimpleNamespace(handed=()))
    if resume:
        return drive_tests.resume_tests(run, lambda *a, **k: None, record)
    return drive_tests.after_tests(run, record["round"], record, "b0", lambda *a, **k: None)


SKIPPED_ALL = {"fix": {"commit": "h3", "fixed": []}}


@pytest.mark.parametrize("resume", [False, True])
@pytest.mark.parametrize("critical", [True, False])
def test_a_last_round_that_skipped_every_finding_converges_first_time_and_on_resume(monkeypatch, resume: bool, critical: bool) -> None:
    """r1-1・r2-2・r2-3: 最後のラウンドで全件を理由付きで見送り（`fix.commit` が `head` と同じで何も送っていない）、テストが通れば、
    初回でも止まったテストの再開でも同じく収束する。同じ HEAD へ延長ラウンドを回さず、延長枠切れにもしない。"""
    record = _rounds("", {**copy.deepcopy(SKIPPED_ALL), rd.CRITICAL_KEY: critical, "verdict": CR, fin.TESTS: copy.deepcopy(NOT_RUN)})[-1]
    assert _tested(monkeypatch, record, resume) == fin.CONVERGED
    assert record["verdict"] == fin.CONVERGED


@pytest.mark.parametrize("resume", [False, True])
@pytest.mark.parametrize(
    ("fix", "open_"),
    [
        ({"commit": "c3", "fixed": ["r3-1"]}, []),  # コミットを進めた修正
        ({"commit": "h3", "pushed": "p3", "fixed": ["r3-1"]}, []),  # 報告は head のままだが、送ったコミットがある（r2-1）
        ({"commit": "", "pushed": "p3", "fixed": ["r3-1"]}, []),
        ({"commit": "h3", "fixed": []}, [{"id": "r3-2"}]),  # コミットは進まないが、決めていない指摘が残る
        ({"commit": "h3", "fixed": ["r3-1"]}, []),  # コミットの無い「直した」の報告（r3-2。相手役が確かめ直すまで済んだとしない）
        ({"commit": "h3", "fixed": [], "ci": True}, []),  # ラウンドの始めに読んだ CI の失敗が残る（r3-1。解消した根拠が無い）
    ],
)
def test_a_round_with_something_left_to_read_goes_on_first_time_and_on_resume(monkeypatch, resume: bool, fix: dict, open_: list) -> None:
    """r2-1・r2-2・r3-1・r3-2・r3-4: 相手役が読んでいない修正（報告したコミットか送ったコミット）か、確かめ直すもの（未解決の指摘・
    コミットの無い「直した」・CI の失敗）が残れば、テストが通っても収束にせず、初回でも再開でも同じく次のラウンドへ進む。
    最後の延長ラウンドでも責了の判定（自己レビューが無ければ errored）には入らない。"""
    fix = dict(fix)
    ci = {drive_tests.CI_KEY: {"failed": ["lint"]}} if fix.pop("ci", False) else {}
    record = _rounds("", {"fix": fix, "verdict": CR, fin.TESTS: copy.deepcopy(NOT_RUN), **ci})[-1]
    assert _tested(monkeypatch, record, resume, open_) is None
    assert record["verdict"] == CR


def test_a_sent_fix_with_an_unchanged_report_stops_before_resuming_without_reserve(calls: SimpleNamespace) -> None:
    """r2-1: 報告したコミットが `head` のままでも、送ったコミットがあれば延長の事前の判定もレビュー待ちとみなし、延長を使い切って
    いればテストを再開せずに止める（収束の判定と同じ `unreviewed_fix` を使う）。"""
    rounds = _rounds("", {"fix": {"commit": "h3", "pushed": "p3", "fixed": ["r3-1"]}, fin.TESTS: NOT_RUN})
    final, stop, extension = drive._rounds_from(_run(rounds, "", 2), lambda *a, **k: None)
    assert (stop[0], extension, calls.resumed) == ("incomplete", {"required": 3, "unreviewed_fix": True}, [])


def test_resumed_deferred_round_converges_through_rounds_from(monkeypatch) -> None:
    """r1-1: 全件見送りのラウンドで延長を使い切っていても、実物の `resume_tests` でテストを再開して通れば、`_rounds_from` は
    延長枠切れにせず収束で返す（ラウンドを足さない）。"""
    _stub_drive(monkeypatch)
    monkeypatch.setattr(drive, "_tests_resume", _not_run_last)
    monkeypatch.setattr(drive, "_round", lambda run, slot, launch: pytest.fail("ラウンドを回さない"))
    monkeypatch.setattr(drive_tests, "_round_tests", _passed)
    rounds = _rounds("", {**copy.deepcopy(SKIPPED_ALL), fin.TESTS: copy.deepcopy(NOT_RUN)})
    final, stop, extension = drive._rounds_from(_run(rounds, "", 2), lambda *a, **k: None)
    assert (final, stop, extension, rounds[-1]["verdict"]) == (fin.CONVERGED, None, None, fin.CONVERGED)


class _OpenJournal(_Journal):
    """未解決の指摘が 1 件残るジャーナル。"""

    def pending(self, handed: Any) -> tuple[list, list]:
        return [{"id": "r3-1", "severity": "major"}], []


def test_a_major_left_in_the_exhausted_last_round_stops_with_the_required_value_after_the_resumed_tests(monkeypatch) -> None:
    """r3-4: 最後の延長ラウンドで major が残り、コミットも進まなかった記録のテストを再開して通すと、責了の判定（自己レビューが無いので
    errored）に入らず、次の延長ラウンドを探して延長枠切れ（`incomplete`・続けるのに要る値 3）で止まる。"""
    _stub_drive(monkeypatch)
    monkeypatch.setattr(drive, "_tests_resume", _not_run_last)
    monkeypatch.setattr(drive, "_round", lambda run, slot, launch: pytest.fail("ラウンドを回さない"))
    monkeypatch.setattr(drive_tests, "_round_tests", _passed)
    last = {"fix": {"commit": "h3", "fixed": []}, rd.CRITICAL_KEY: False, fin.TESTS: copy.deepcopy(NOT_RUN)}
    rounds = _rounds("", last)
    final, stop, extension = drive._rounds_from(_run(rounds, "", 2, _OpenJournal()), lambda *a, **k: None)
    assert (stop[0], extension, rounds[-1]["verdict"]) == ("incomplete", {"required": 3, "unreviewed_fix": False}, CR)


@pytest.mark.parametrize(("moved_to", "reopened", "unread"), [("h3", ["r3-1"], False), ("c4", [], True)])
def test_a_fixed_report_without_a_commit_goes_back_to_unresolved(monkeypatch, moved_to: str, reopened: list, unread: bool) -> None:
    """r3-2・r4-5・r4-6: 修正担当の後に HEAD がラウンドの読んだ head から進まなければ、過去の SHA を報告していても修正にせず、
    「直した」の報告を未解決に戻す。戻した状態は修正の記録と同じ保存で書く（送信の前に中断して再開しても、未解決のまま続く）。
    HEAD が進んでいれば戻さない。"""
    back: list[str] = []
    saved: list[list[str]] = []
    fix = {"commit": "old0", "fixed": ["r3-1"]}  # 過去のコミットの SHA を報告した
    monkeypatch.setattr(drive, "_save", lambda run: saved.append(list(back)))
    monkeypatch.setattr(drive.fixer, "run_fixer", lambda *a, **k: fix)
    monkeypatch.setattr(drive.fixer, "consume", lambda *a, **k: None)
    monkeypatch.setattr(drive.fixer, "send_fix", lambda *a, **k: True)
    monkeypatch.setattr(drive.store, "fix_result_path", lambda *a, **k: None)
    run = _run([], "", 2, SimpleNamespace(reopen=back.extend))
    run.g = SimpleNamespace(rev_parse=lambda ref: moved_to)
    run.cfg.state_dir = None
    record = {"round": 3, "head": "h3", rd.KIND: rd.EXTENSION, rd.LAST: True}
    assert drive._fix_required(run, 3, "h3", record, ([], []), lambda *a, **k: None) is None
    assert (back, saved[1], fix[rd.ADVANCED], rd.unreviewed_fix(record)) == (reopened, reopened, unread, unread)


@pytest.mark.parametrize(("after", "unread"), [("h3", False), ("t4", True)])
def test_a_test_fix_records_whether_the_head_moved(monkeypatch, after: str, unread: bool) -> None:
    """r3-5・r4-1・r4-3: テストの修正担当の起動の前後で HEAD が進まなければ、過去の SHA を報告していても未読の修正に数えず、送らずに
    偽を返す（worktree で掛け直した成功を PR の HEAD の成功にしない）。進んでいれば数え、読んだ HEAD を送信の判定に渡す
    （HEAD を読む Git の起動は前後の 2 回）。"""
    heads = iter(["h3", after])
    fix: dict[str, Any] = {"commit": "old0"}  # 過去のコミットの SHA を報告した
    sent: list[Any] = []
    monkeypatch.setattr(drive_tests.fixer, "run_fixer", lambda *a, **k: fix)
    monkeypatch.setattr(drive_tests.fixer, "consume", lambda *a, **k: None)
    monkeypatch.setattr(drive_tests.fixer, "send_fix", lambda *a, **k: sent.append(k.get("head")) or True)
    monkeypatch.setattr(drive_tests.store, "fix_result_path", lambda *a, **k: None)
    run = SimpleNamespace(
        g=SimpleNamespace(rev_parse=lambda ref: next(heads)), save=lambda: None, cfg=SimpleNamespace(state_dir=None), ref=None
    )
    record: dict[str, Any] = {"round": 3, "head": "h3", rd.KIND: rd.EXTENSION}
    assert drive_tests._fix_tests(run, 3, record, (), lambda *a, **k: None) is unread
    assert (fix[rd.ADVANCED], rd.unreviewed_fix(record), sent) == (unread, unread, [after] if unread else [])
