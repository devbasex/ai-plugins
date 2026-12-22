"""`ndf supervisor` が起動した `ndf run` は、マージを待つ間スロットを返し、AI の工程へ戻る前に取り直す（#6641）。"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf.contracts import result
from ndf.domains.queue import run_progress
from ndf.domains.run import flow, halt, order, queue_slot, report, steps
from ndf.domains.run.outside import Conflict, Failed

from .test_run import Fake, drive


class Watching(Fake):
    """AI を呼ぶときとマージを待つときの、スロットの状態を `seen` に残す。"""

    def __init__(self, main: Path):
        super().__init__(main)
        self.folder, self.seen = main / ".ndf/run", []

    def ask(self, *args: Any, **kw: Any) -> Any:
        self.seen.append(("ai", queue_slot.slot_state(self.folder, 7)))
        return super().ask(*args, **kw)

    def merge(self, *args: Any, **kw: Any) -> None:
        self.seen.append(("merge", queue_slot.slot_state(self.folder, 7)))
        super().merge(*args, **kw)


@pytest.fixture
def supervised(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Watching:
    """`ndf supervisor` がスロットを渡して起動した `ndf run`。"""
    monkeypatch.setenv(queue_slot.ENV, "1")
    outside = Watching(repo)
    queue_slot.hold_slot(outside.folder, 7)
    return outside


def _on_wait(monkeypatch: pytest.MonkeyPatch, act: Callable[[], None]) -> list[Optional[str]]:
    """スロットを待ち始めたら `act` を行い、待ちを終えてよいかを確かめる。待ち始めのスロットの状態を返す。"""
    asked: list[Optional[str]] = []

    def wait_until(check: Callable[[], bool], deadline: float) -> bool:
        assert not check()  # 渡されるまで進まない
        asked.append("wanted")
        act()
        assert check()
        return True

    # `halt` はほかの工程も使うので、スロットの待ちだけを差し替える
    monkeypatch.setattr(queue_slot, "halt", SimpleNamespace(wait_until=wait_until, requested=halt.requested))
    return asked


@pytest.mark.parametrize("error", [Failed("CI が落ちた", "だめな所"), Conflict("main と衝突した", "衝突した所")])
def test_マージを待つ間はスロットを返し_CI_か衝突で落ちたら取り直してから_AI_を呼ぶ(
    supervised: Watching, repo: Path, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    supervised.merge_errors = [error]
    asked = _on_wait(monkeypatch, lambda: queue_slot.hold_slot(supervised.folder, 7))
    assert drive(repo, supervised)["status"] == "done"
    assert supervised.seen == [("ai", "held"), ("merge", "freed"), ("ai", "held"), ("merge", "freed")]
    assert asked == ["wanted"]  # マージの後の片付けでは取り直さない


def test_スロットを待つ間に止める求めがあれば_AI_を呼ばずに_merge_の工程で止まる(
    supervised: Watching, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    supervised.merge_errors = [Failed("CI が落ちた", "だめな所")]
    _on_wait(monkeypatch, lambda: halt.request(supervised.folder, 7))
    data = drive(repo, supervised)
    assert (data["status"], data["step"], data["repairs"]) == (flow.USER_STOP, "merge", 0)
    assert [kind for kind, _ in supervised.seen] == ["ai", "merge"]


def test_計画の外で起動した_ndf_run_は_前の実行の状態が残っていても待たずに直す(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(queue_slot.ENV, raising=False)
    outside = Watching(repo)
    queue_slot.hold_slot(outside.folder, 7)
    outside.merge_errors = [Failed("CI が落ちた", "だめな所")]
    assert drive(repo, outside)["status"] == "done"
    assert {state for _, state in outside.seen} == {None}


def test_スロットを待つ実行は_長く待っても止まりとみなされず_理由に待ちが出る(
    supervised: Watching, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    supervised.merge_errors = [Failed("CI が落ちた", "だめな所")]
    rows: list[dict[str, Any]] = []

    def grant() -> None:
        rows.extend(report.progress_rows(supervised.folder, [7]))
        queue_slot.hold_slot(supervised.folder, 7)

    _on_wait(monkeypatch, grant)
    drive(repo, supervised)
    (row,) = rows
    assert result.emit(result.result("run", result.OK, "進み具合", items=[row])) == 0  # `ndf run --status` の形に通る
    assert row["waiting"]["kind"] == queue_slot.KIND and "ndf supervisor のスロット" in row["reason"]
    later = datetime.now(timezone.utc) + timedelta(days=2)
    assert run_progress.stalled_reason(row, later) is None


def _drive_moded(main: Path, outside: Fake) -> dict[str, Any]:
    """`drive` と同じに流す。実際の `ndf run` と同じく、マージの工程の前にモードを記録に持つ。"""
    job = flow.Job.open(7, main / ".ndf/run", main, outside)
    job.save(mode="prototype", mode_reason="試す")
    flow.drive(job, flow.load("prototype"), steps.ACTIONS)
    return job.data


class Seeing(Watching):
    """AI を呼ぶときとマージを待つときの、`ndf run --status` の行のスロットの状態とマージの工程の中の動きを `rows` に残す（#6766）。"""

    def __init__(self, main: Path):
        super().__init__(main)
        self.rows: list[tuple[str, Optional[str], Optional[str], Optional[str]]] = []

    def _see(self, kind: str) -> None:
        (row,) = report.progress_rows(self.folder, [7])
        assert result.emit(result.result("run", result.OK, "進み具合", items=[row])) == 0  # `ndf run --status` の形に通る
        self.rows.append((kind, row["step"], row.get("slot"), row.get("merge_phase")))

    def ask(self, *args: Any, **kw: Any) -> Any:
        self._see("ai")
        return super().ask(*args, **kw)

    def merge(self, *args: Any, **kw: Any) -> None:
        self._see("merge")
        super().merge(*args, **kw)


def test_status_の行は_スロットの状態と_merge_の工程で衝突を解いているか_CI_とマージを待っているかを出す(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(queue_slot.ENV, "1")
    seeing = Seeing(repo)
    queue_slot.hold_slot(seeing.folder, 7)
    seeing.merge_errors = [Conflict("main と衝突した", "衝突した所")]
    waited: list[dict[str, Any]] = []

    def grant() -> None:
        waited.extend(report.progress_rows(seeing.folder, [7]))
        queue_slot.hold_slot(seeing.folder, 7)

    _on_wait(monkeypatch, grant)
    assert _drive_moded(repo, seeing)["status"] == "done"
    merging = [r for r in seeing.rows if r[1] == "merge"]
    assert merging == [
        ("merge", "merge", "freed", report.WAITING_CI),  # スロットを返して CI とマージを待つ
        ("ai", "merge", "held", report.RESOLVING),  # 取り直したスロットで AI が衝突を解く
        ("merge", "merge", "freed", report.WAITING_CI),
    ]
    assert {r[2] for r in seeing.rows if r[1] != "merge"} == {"held"}
    (row,) = waited
    assert (row["slot"], row["merge_phase"]) == ("wanted", report.WAITING_SLOT)


def test_計画の外で起動した_ndf_run_の行は_スロットを持たない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(queue_slot.ENV, raising=False)
    seeing = Seeing(repo)
    queue_slot.hold_slot(seeing.folder, 7)  # 前の実行が残した状態
    assert drive(repo, seeing)["status"] == "done"
    assert {r[2] for r in seeing.rows} == {queue_slot.NONE}


def test_merge_の工程で先の_PR_のマージを待つ行は_ほかの_Issue_を待つと出す() -> None:
    data = {"mode": "standard", "times": [{"step": "merge", "start": "t", "end": None}]}
    assert report.merge_phase(data, {"kind": "turn", "issues": [5], "since": "t"}) == report.WAITING_OTHERS
    assert report.merge_phase(data, None) == report.WAITING_CI
    fixing = {**data, "times": [{"step": "merge", "start": "t", "end": "u"}, {"step": "fix", "start": "u", "end": None}]}
    assert report.merge_phase(fixing, None) == report.FIXING


@pytest.mark.parametrize(
    ("room", "text"),
    [
        (False, "ndf supervisor のスロットに空きが無い。空くのを待っている（3 分）"),
        (True, "ndf supervisor のスロットに空きはあり、渡されるのを待っている（3 分）"),
        (None, "ndf supervisor のスロットを求め、空きを確かめるのを待っている（3 分）"),
    ],
)
def test_スロットの待ちの文は_空きが無いのと_空きはあり渡されるのを待つのを分ける(tmp_path: Path, room: Optional[bool], text: str) -> None:
    """#7000: 空きがあるのに止まって見えないよう、ndf supervisor が書いた空きの有無で文を分ける。"""
    queue_slot.hold_slot(tmp_path, 7)
    queue_slot.give_back(tmp_path, 7)
    queue_slot._write_slot(tmp_path, 7, queue_slot.WANTED)  # ndf run が取り直しを求めた（`wait_slot` は渡されるまで戻らない）
    if room is not None:
        queue_slot.note_room(tmp_path, 7, room)
    waiting = queue_slot.slot_waiting(tmp_path, 7)
    assert waiting is not None
    later = datetime.fromisoformat(waiting["since"]) + timedelta(minutes=3)
    assert order.waiting_text(waiting, later) == text
