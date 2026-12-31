"""マージの直後に本文へ書けなかった設計の承認の行を、`ndf supervisor` が補って質問にする（#7801）。"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from ndf.domains.queue import decisions, design_moves, shape
from ndf.domains.queue import world as world_mod
from ndf.domains.run import flow, start_conditions

from .test_queue_decisions import World, _cycle

PR = "https://github.com/o/r/pull/70"
DESIGN = f"decide: 設計の承認: {PR}"
OLD = "decide: 設計の承認: https://github.com/o/r/pull/69"
BODY = "表を出す\n\n## 受け入れ条件\n\n- [ ] 一覧に出る\n"
CONDITIONS = f"{BODY}\n## 着手の条件\n\n"
CHECK = "check: sandbox-repo: 一覧を開く"
ROW = {
    "name": "#123",
    "result": flow.PARTIAL,
    "pr": 70,
    "unmet": ["decide: 設計の承認: <この設計の PR の URL>", "未実装"],
    "unmet_code": True,
}


@pytest.fixture
def main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = tmp_path / "main"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    monkeypatch.chdir(repo)
    return repo


class Lost(World):
    """確かめ待ちの Issue 123 の外の口。行を補う口は本物を使い、本文とラベルは偽の管理先が持つ。`listed` はサイクルの始めの写しの本文。"""

    restore_design_rows = world_mod.World.restore_design_rows

    def __init__(self, body: str, row: dict[str, Any]) -> None:
        super().__init__(body)
        self.listed, self.row, self.labels = body, row, set[str]()
        self.issues.add_label = lambda number, name: self.labels.add(name)  # type: ignore[attr-defined]

    def _issues(self, main: str) -> Any:
        return self.issues

    def _hub(self, main: str) -> Any:
        return SimpleNamespace(repo="o/r")

    def _open_rows(self, main: str, found: Any) -> list[dict[str, Any]]:
        return [{"number": 123, "body": self.listed}]

    def _rows(self, main: str, numbers: Sequence[int]) -> list[dict[str, Any]]:
        return [self.row]

    def waiting_rows(self, main: str) -> list[dict[str, Any]]:
        return super().waiting_rows(main) if start_conditions.LABEL in self.labels else []


def _entry(**over: Any) -> dict[str, Any]:
    return {**shape.new_entry(), "authors": "all", shape.VERIFYING: [{"issue": 123, "reason": "", "progress": None}], **over}


def _restored(main: Path, body: str, row: dict[str, Any], **over: Any) -> str:
    world = Lost(body, row)
    design_moves.restore_lost(world, str(main), _entry(**over))  # type: ignore[arg-type]
    return world.issues.bodies[123]


def test_マージ済みの設計の承認の行が無い_Issue_は_2_サイクル見ても行を_1_回だけ補い_承認の質問を出す(main: Path) -> None:
    world, entry = Lost(BODY, ROW), _entry()
    for _ in range(2):  # 一覧の写しが古いままでも、今の本文を読んで重ねない
        design_moves.restore_lost(world, str(main), entry)  # type: ignore[arg-type]
        entry = _cycle(world, main, entry)
    assert world.issues.bodies[123] == f"{CONDITIONS}- {DESIGN}\n"
    (asked,) = decisions.asked(str(main)).values()
    assert (asked["decide"]["issue"], asked["decide"]["condition"]) == (123, DESIGN)


@pytest.mark.parametrize(
    "body",
    [
        f"{CONDITIONS}- {DESIGN}\n",
        f"{CONDITIONS}- [x] {DESIGN}（承認する: オーナー・2026-12-30T00:00:00+00:00）\n",
        f"{BODY}\n## 進行\n\n- 承認する: {DESIGN}（オーナー・2026-12-30T00:00Z）\n",
        f"{BODY}- [x] {DESIGN}（承認する: オーナー・2026-12-30T00:00:00+00:00）\n",
        f"{CONDITIONS}- [x] {DESIGN}（変更要求: オーナー・2026-12-30T00:00:00+00:00）\n",
    ],
    ids=["承認を待つ行がある", "承認した行がある", "進行に承認がある", "受け入れ条件に承認がある", "変更要求の回答がある"],
)
def test_行か回答の記録があれば補わない(main: Path, body: str) -> None:
    assert _restored(main, body, ROW) == body


@pytest.mark.parametrize(
    ("row", "over"),
    [
        ({**ROW, "result": flow.RUNNING}, {}),
        ({**ROW, "unmet": [CHECK]}, {}),
        (ROW, {"running": [123]}),
        (ROW, {"locked": [{"issue": 123, "machine": "b"}]}),
        (ROW, {shape.VERIFYING: []}),
    ],
    ids=["マージまで終わっていない", "設計の承認が残っていない", "流れている", "ほかのマシンが流している", "確かめ待ちでない"],
)
def test_補う対象でない_Issue_の本文は変えない(main: Path, row: dict[str, Any], over: dict[str, Any]) -> None:
    assert _restored(main, BODY, row, **over) == BODY


def test_変更要求に沿って直した設計の承認の行と_残りの確かめを補い_ほかの行は残す(main: Path) -> None:
    body = f"{CONDITIONS}- [x] {OLD}（変更要求: オーナー・2026-12-30T00:00:00+00:00）\n"
    row = {**ROW, "unmet": [DESIGN, CHECK], "unmet_code": False}
    assert _restored(main, body, row) == f"{body}- {CHECK}\n- {DESIGN}\n"
