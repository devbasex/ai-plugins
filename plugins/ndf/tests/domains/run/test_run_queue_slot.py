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
from ndf.domains.run import flow, halt, queue_slot, report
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
    assert row["waiting"]["kind"] == queue_slot.KIND and "スロットが空くのを待っている" in row["reason"]
    later = datetime.now(timezone.utc) + timedelta(days=2)
    assert run_progress.stalled_reason(row, later) is None
