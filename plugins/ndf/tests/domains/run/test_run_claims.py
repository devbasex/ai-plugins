"""マシン間のロックを掛ける・外す手順の、外の操作が失敗したときの現状固定テスト（#5967）。"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from ndf.adapters import git
from ndf.domains.run import claims, design_ahead, design_gate, flow, leftover, lock, operation, owners, plan_identity

NEW = lock.Lock(7, "c1", "a", "今", "あと")
OLD = lock.Lock(7, "c0", "b", "前", "切れた")


def _broken(*_args: Any, **_kw: Any) -> Any:
    raise RuntimeError("届かない")


def _job(tmp_path: Path, **data: Any) -> flow.Job:
    return flow.Job(7, tmp_path, tmp_path, None, data)  # type: ignore[arg-type]


def _outside(**over: Any) -> Any:
    calls = {
        "issue_closed": lambda n: False,
        "is_operation": lambda n: False,
        "pull_merged": lambda pr: False,
        "mark_running": lambda *a: None,
        "take_charge": lambda n: None,
        "merged_pull": lambda b: None,
        "confirm_issue": lambda n: None,
    }
    return SimpleNamespace(**{**calls, "append_to_issue": lambda *a: None, **over})


@pytest.fixture
def claimed(monkeypatch: pytest.MonkeyPatch) -> None:
    """期限の切れた b のロックを a が取り直す。閉じた Issue は記録を書かずに終える。"""
    monkeypatch.setattr(git.Git, "remote", lambda self: "origin")
    monkeypatch.setattr(lock, "machine", lambda: "a")
    monkeypatch.setattr(plan_identity, "current", lambda main: plan_identity.Plan("p", "a"))
    monkeypatch.setattr(owners, "claim_issue", lambda *a: owners.Claim(True))
    monkeypatch.setattr(lock, "take_lock", lambda *a, **k: lock.Got(NEW, took_over=OLD))
    monkeypatch.setattr(lock, "read_locks", lambda *a: {7: NEW})
    monkeypatch.setattr(lock, "unlock", lambda *a: True)
    monkeypatch.setattr(owners, "release", lambda *a: True)
    monkeypatch.setattr(flow, "keep", lambda job: None)
    monkeypatch.setattr(flow, "skip_closed", lambda job: job.say("閉じている"))


def _said(capsys: pytest.CaptureFixture[str]) -> list[str]:
    return capsys.readouterr().err.splitlines()


def test_保存先が分からなければ_ロック無しで進まずにすべて止まる(
    tmp_path: Path, claimed: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken(self: git.Git) -> str:
        raise git.GitError("無い")

    monkeypatch.setattr(git.Git, "remote", broken)
    job = _job(tmp_path)
    assert claims.lock_all([job], tmp_path, _outside()) == {7}
    reason = "ロックの保存先か計画の識別値が分からないので進めない: 無い"
    assert (job.held, job.data) == (None, {"status": flow.STOPPED, "reason": reason, "step": claims.STEP})
    assert _said(capsys) == [f"#7 止まった: {reason}"]


def test_ロックを掛けられなければ_ロック無しで進まずに止まる(
    tmp_path: Path, claimed: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken(*_args: Any, **_kw: Any) -> Any:
        raise lock.LockError("届かない")

    monkeypatch.setattr(lock, "take_lock", broken)
    job = _job(tmp_path, status=flow.STOPPED, step="check")
    assert claims.lock_all([job], tmp_path, _outside()) == {7}
    reason = "ロックを掛けられないので進めない: 届かない"
    assert (job.held, job.data) == (None, {"status": flow.STOPPED, "reason": reason, "step": "check"})
    assert _said(capsys) == [f"#7 止まった: {reason}"]


@pytest.mark.parametrize(
    "holder, reason",
    [(OLD, "他のマシン b が流している（ロックの期限 切れた）"), (None, "他のマシンが流している")],
)
def test_負けたら理由を残して進めない(
    tmp_path: Path, claimed: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], holder: Any, reason: str
) -> None:
    monkeypatch.setattr(lock, "take_lock", lambda *a, **k: lock.Got(None, holder=holder))
    job = _job(tmp_path)
    assert claims.lock_all([job], tmp_path, _outside()) == {7}
    assert (job.held, job.data) == (None, {"status": flow.STOPPED, "reason": reason, "step": claims.STEP})
    assert _said(capsys) == [f"#7 止まった: {reason}"]


def test_別のマシンがロックを持つ承認待ちの記録は_止まりと理由にして残し_承認の質問として出さない(
    tmp_path: Path, claimed: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """古い先頭の承認の質問が残ると、承認しても戻ってくる（#6396）。止まった工程と承認の材料は変えない。"""
    monkeypatch.setattr(lock, "take_lock", lambda *a, **k: lock.Got(None, holder=OLD))
    kept: list[dict[str, Any]] = []
    monkeypatch.setattr(flow, "keep", lambda job: kept.append(dict(job.data)))
    job = _job(tmp_path, status=flow.WAITING, step="approve_merge", approval={"what": "マージ", "head": "54f8d991"})
    assert claims.lock_all([job], tmp_path, _outside()) == {7}
    reason = "他のマシン b が流している（ロックの期限 切れた）"
    assert kept == [{"status": flow.STOPPED, "reason": reason, "step": "approve_merge", "approval": {"what": "マージ", "head": "54f8d991"}}]
    assert not flow.takes_answer(job)  # 古い先頭への --approve は受けない


@pytest.mark.parametrize("status", [flow.STOPPED, flow.RUNNING])
def test_承認待ちでない続きの記録は_ロックを取れなくても書き換えない(
    tmp_path: Path, claimed: None, monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    monkeypatch.setattr(lock, "take_lock", lambda *a, **k: lock.Got(None, holder=OLD))
    kept: list[dict[str, Any]] = []
    monkeypatch.setattr(flow, "keep", lambda job: kept.append(dict(job.data)))
    assert claims.lock_all([_job(tmp_path, status=status, step="merge")], tmp_path, _outside()) == {7}
    assert kept == []


def test_ラベルも担当者も本文も触れなくても_ロックを取り直して進める(
    tmp_path: Path, claimed: None, capsys: pytest.CaptureFixture[str]
) -> None:
    job = _job(tmp_path)
    broken = _outside(mark_running=_broken, take_charge=_broken, append_to_issue=_broken)
    assert claims.lock_all([job], tmp_path, broken) == set()
    assert job.held is not None and job.held.lock == NEW
    assert job.data == {"took_over": {"machine": "b", "at": "前", "expires": "切れた"}}
    assert _said(capsys) == [
        "#7 ラベルを付けられない: 届かない",
        "#7 担当者を確かめられないが、そのまま流す: 届かない",
        "#7 期限の切れた b のロックを取り直した",
        "#7 取り直したことを本文に書けない: 届かない",
    ]


@pytest.mark.parametrize("read_before", [0, 1])
def test_ロックの前でも後でも_Issue_の状態を読めなければ_続きの記録を変えずに止まる(
    tmp_path: Path, claimed: None, read_before: int
) -> None:
    """ロックを取った後の読み直しで失敗したときも、開いているとみなさない（#8046）。"""
    states = iter([False] * read_before)
    outside = _outside(issue_closed=lambda n: next(states, True) and _broken(), take_charge=lambda n: pytest.fail("進めた"))
    job = _job(tmp_path, status=flow.STOPPED, step="check", pr=70)
    assert claims.lock_all([job], tmp_path, outside) == {7}
    assert job.data == {"status": flow.STOPPED, "step": "check", "pr": 70, "reason": "Issue の状態を読めないので進めない: 届かない"}


def test_現状固定_運用の_Issue_は_受け持たずに止まる(tmp_path: Path, claimed: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """NOTE: 現状固定。期待値は仕様からでなく、#7925 の時点のコードの出力から取った。"""
    monkeypatch.setattr(owners, "claim_issue", lambda *a: pytest.fail("受け持った"))
    job = _job(tmp_path)
    assert claims.lock_all([job], tmp_path, _outside(is_operation=lambda n: True)) == {7}
    assert (job.held, job.data["reason"]) == (None, operation.reason_not_run())


def test_現状固定_ロックを取った後に閉じていれば_ロックを外して進めない(
    tmp_path: Path, claimed: None, capsys: pytest.CaptureFixture[str]
) -> None:
    """NOTE: 現状固定。期待値は仕様からでなく、#7925 の時点のコードの出力から取った。"""
    states = iter([False, True])
    marks: list[Any] = []
    outside = _outside(issue_closed=lambda n: next(states), mark_running=lambda *a: marks.append(a))
    job = _job(tmp_path)
    assert claims.lock_all([job], tmp_path, outside) == {7}
    assert (job.held, "took_over" in job.data, marks) == (None, False, [])
    assert _said(capsys) == ["#7 閉じている"]


def test_現状固定_題と本文の承認が無ければ_ラベルも担当者も付けずに止まる(tmp_path: Path, claimed: None) -> None:
    """NOTE: 現状固定。期待値は仕様からでなく、#7925 の時点のコードの出力から取った。"""
    touched: list[Any] = []
    note = {"mark_running": lambda *a: touched.append(a), "take_charge": touched.append, "append_to_issue": lambda *a: touched.append(a)}
    assert claims.lock_all([_job(tmp_path)], tmp_path, _outside(confirm_issue=_broken, **note)) == {7}
    assert touched == []


def test_現状固定_担当者の知らせがあれば伝えて進める(tmp_path: Path, claimed: None, capsys: pytest.CaptureFixture[str]) -> None:
    """NOTE: 現状固定。期待値は仕様からでなく、#7925 の時点のコードの出力から取った。"""
    marks: list[Any] = []
    outside = _outside(take_charge=lambda n: "担当者を付けた", mark_running=lambda *a: marks.append(a))
    assert claims.lock_all([_job(tmp_path)], tmp_path, outside) == set()
    assert marks == [(7, "a", True)]
    assert _said(capsys) == ["#7 担当者を付けた", "#7 期限の切れた b のロックを取り直した"]


def test_閉じた_Issue_の_PR_を読めなければ_ロックとラベルを外して進めない(
    tmp_path: Path, claimed: None, capsys: pytest.CaptureFixture[str]
) -> None:
    job = _job(tmp_path, status=flow.STOPPED, pr=70)
    outside = _outside(issue_closed=lambda n: True, pull_merged=_broken, mark_running=_broken)
    assert claims.lock_all([job], tmp_path, outside) == {7}
    assert job.held is None
    assert _said(capsys) == ["#7 PR #70 の状態を読めない: 届かない", "#7 ラベルを外せない: 届かない", "#7 閉じている"]


def test_自分の_PR_のマージで閉じた_Issue_は_ラベルを付けずに進める(tmp_path: Path, claimed: None) -> None:
    marks: list[Any] = []
    outside = _outside(issue_closed=lambda n: True, pull_merged=lambda pr: pr == 70, mark_running=lambda *a: marks.append(a))
    job = _job(tmp_path, pr=70)
    assert claims.lock_all([job], tmp_path, outside) == set()
    assert job.held is not None and marks == [] and "took_over" in job.data


def test_ロックを外せなくても_ラベルは外す(
    tmp_path: Path, claimed: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def broken(*_args: Any, **_kw: Any) -> Any:
        raise git.GitError("届かない")

    monkeypatch.setattr(owners, "release", broken)
    marks: list[Any] = []
    job = _job(tmp_path, status=flow.DONE)
    job.held = lock.Held(git.Git(tmp_path), "origin", NEW)
    claims.unlock_finished([job], _outside(mark_running=lambda *a: marks.append(a)))
    assert job.held is None and marks == [(7, "a", False)]
    assert _said(capsys) == ["#7 ロックを外せない（期限で外れる）: 届かない"]


def _owner(machine: str) -> owners.Owner:
    return owners.Owner(7, "s", "q", machine, "2026-12-14T00:00:00+00:00")


def test_引き継いだ_Issue_は_手元に残る前の回の続きを流さず_記録を始めから作る(
    tmp_path: Path, claimed: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(owners, "claim_issue", lambda *a: owners.Claim(True, took_over=_owner("b")))
    monkeypatch.setattr(lock, "take_lock", lambda *a, **k: lock.Got(NEW))
    renewed: list[int] = []
    monkeypatch.setattr(claims, "renew_record", lambda job: renewed.append(job.number))
    written: list[Any] = []
    outside = _outside(append_to_issue=lambda *a: written.append(a))
    assert claims.lock_all([_job(tmp_path, status=flow.STOPPED, step="check", pr=70)], tmp_path, outside) == set()
    assert renewed == [7]
    assert "#7 b の計画から引き継いだ" in _said(capsys) and "前に受け持っていた計画のマシン: b" in written[0][1]


def test_ほかの計画が受け持つ_Issue_は_ロックを取らずに_受け持つマシンを理由に止まる(
    tmp_path: Path, claimed: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    held = owners.Holder("b", owners.held_text("b"))
    monkeypatch.setattr(owners, "claim_issue", lambda *a: owners.Claim(False, holder=held))
    monkeypatch.setattr(lock, "take_lock", lambda *a, **k: pytest.fail("ロックを取った"))
    job = _job(tmp_path)
    assert claims.lock_all([job], tmp_path, _outside()) == {7}
    assert job.data["reason"] == "b の計画が受け持っている"


def _merged_design(unmet: str) -> Any:
    """設計の PR #70 がマージ済みで、残りに `unmet` がある Issue。"""
    pull = SimpleNamespace(number=70, body=leftover.pull_note({"unmet": [unmet]}))
    return _outside(repo="o/r", merged_pull=lambda b: pull, issue=lambda n: {"body": "本文"}, start_settled=lambda n: False)


def test_設計の承認の行に残った置き換え記号は_マージ済みの_PR_の_URL_で埋めて残す(tmp_path: Path, claimed: None) -> None:
    job = _job(tmp_path)
    assert claims.lock_all([job], tmp_path, _merged_design(design_gate.THIS_PR)) == {7}
    assert job.data["unmet"] == [design_gate.condition("https://github.com/o/r/pull/70")]


def test_設計だけを作る回が自分の_PR_のマージの後に止まっていれば_残りを作る続きにせず止まった工程から進める(
    tmp_path: Path, claimed: None
) -> None:
    job = _job(tmp_path, status=flow.STOPPED, step="approve_merge", mode="light", pr=70, **{design_ahead.DRAWING: True})
    assert claims.lock_all([job], tmp_path, _merged_design("実装を書く")) == set()
    assert (job.data["pr"], job.data["step"], "before" in job.data) == (70, "approve_merge", False)
