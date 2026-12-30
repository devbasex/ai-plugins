"""設計の承認から要求の承認への移し替え（#7077）: 承認を待つ設計だけを要求の承認に置き換え、同じ判断の質問を 2 つ出さない。

フィーチャートグルは既定のまま（On）で流す。`ndf run` の工程と `ndf supervisor` の周は、同じ 1 つの Issue の本文でつなぐ。"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf.adapters import github, github_queue
from ndf.adapters.github_limits import GitHubError
from ndf.domains.ask import store
from ndf.domains.queue import decisions, design_moves, observe, shape
from ndf.domains.run import criteria_marks, design_move, flow, requirement_gate, start_conditions, steps

from . import test_run_requirement_approval as approval
from .test_run import drive
from .test_run_requirement_approval import BODY, ROW, _answer, _asked, _cycle, _edit, _review, _Run
from .test_run_requirement_approval import _keep_labels as _keep_labels  # noqa: PLC0414 autouse の fixture

PR = "https://github.com/o/r/pull/12"
DESIGN = f"decide: 設計の承認: {PR}"
UNMADE = "- [ ] decide: 設計の承認: <この設計の PR の URL>（最初の PR は設計の文書だけにし、作りはこの承認の後に別の PR で入れる）\n"
MOVED = f"- [ ] {ROW}（材料の設計: {PR}）"
WAITING = f"{BODY}{UNMADE}\n## 着手の条件\n\n- {DESIGN}\n"
DESIGN_TEXT = "## 絞り込みの設計\n\n語が空なら全件を出す"


class World(approval.World):
    def replace_design(self, main: str, number: int) -> bool:
        return design_move.replace_design(self.issues, number)

    def design_merged(self, main: str, number: int, design: str) -> bool:
        return True

    def built_issues(self, main: str, numbers: Sequence[int], fresh: Sequence[int] = ()) -> set[int]:
        return set(numbers)  # 設計の PR がマージ済み

    @property
    def body(self) -> str:
        return self.issues.bodies[123]


class Run(_Run):
    """設計の PR 12 が `text` を持つ `ndf run`。設計の PR はマージ済みで、流すのは続きの回になる。"""

    text: Optional[str] = DESIGN_TEXT

    def design_text(self, design: str) -> Optional[str]:
        self.calls.append(f"design {design}")
        return self.text


def _continue(main: Path, outside: Run) -> dict[str, Any]:
    """設計の PR がマージ済みの Issue 7 の続きを流す。"""
    job = flow.Job.open(7, main / ".ndf/run", main, outside)
    job.save(before={"pr": 12, "unmet": [DESIGN, "作りの残りが未実装"], "unmet_code": True, "conditions": None})
    return drive(main, outside)


@pytest.fixture
def main(repo: Path) -> Path:
    (repo / ".ndf/run").mkdir(exist_ok=True)
    return repo


def test_設計の承認を待つ_Issue_は_質問を取り下げて要求の承認_1_件に置き換わり_承認の後に設計の_PR_を出さずに作る(
    main: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NDF_FEATURE_DESIGN_FIRST", "1")
    world = World(WAITING)
    entry = _cycle(world, main)
    (old,) = _asked(main)  # 設計書か画面モックを先に作るかの判定が働く間に出した設計の承認の質問
    assert old["decide"]["condition"] == DESIGN and old["state"] == store.WAITING

    monkeypatch.setenv("NDF_FEATURE_DESIGN_FIRST", "0")
    entry = _cycle(world, main, entry)
    assert [q["state"] for q in _asked(main)] == [store.RETRACTED]
    assert MOVED in world.body and UNMADE not in world.body
    assert f"- [x] {DESIGN}（{design_move.REPLACED}）" in world.body
    entry = _cycle(world, main, entry)
    assert entry["queue"] == [123]  # 要求の承認の材料をまとめるために流す

    outside = Run(main, world, "other", _review(_edit(1, "語が空なら全件が出る", False) | {"row": None}, to_decide=[]))
    assert _continue(main, outside)["status"] == "stopped" and not outside.coded
    assert f"# 材料の設計の PR {PR}\n\n{DESIGN_TEXT}" in outside.criteria_read[0]
    entry["queue"] = []
    for _ in range(2):
        entry = _cycle(world, main, entry)
    (waiting,) = [q for q in _asked(main) if q["state"] == store.WAITING]
    assert waiting["decide"]["condition"] == ROW and len(_asked(main)) == 2 and entry["queue"] == []
    assert "受け入れ条件: 語が空なら全件が出る" in waiting["findings"]
    assert {"kind": "pr", "url": PR, "title": "材料の設計の PR"} in waiting["links"]
    assert _continue(main, outside)["status"] == "stopped" and not outside.coded  # 計画の外で流し直しても進まない

    _answer(main, decisions.APPROVE)
    assert _cycle(world, main, entry)["queue"] == [123]
    data = _continue(main, outside)
    assert data["status"] == "done", data["reason"]
    assert outside.calls.count("ask") == 1 and outside.calls.count(f"design {PR}") == 1  # 1 本目の PR で作る
    assert "- [x] decide: 要求の承認（材料の設計" in world.body and len(_asked(main)) == 2


def test_設計の_PR_をまだ出していない_Issue_は_要求の承認で始め_設計だけの_PR_を求めない(main: Path) -> None:
    world = World(f"{BODY}{UNMADE}")
    outside = Run(main, world, "other", _review(to_decide=[]))
    assert drive(main, outside)["status"] == "stopped" and not outside.coded
    assert "設計の承認" not in world.body and "設計の文書だけ" not in world.body
    entry = _cycle(world, main)
    (asked,) = _asked(main)
    assert asked["decide"]["condition"] == ROW
    _answer(main, decisions.APPROVE)
    _cycle(world, main, entry)
    data = drive(main, outside)
    assert data["status"] == "done", data["reason"]
    assert outside.coded and not [c for c in outside.calls if c.startswith("design")]


@pytest.mark.parametrize(
    "approved",
    [
        f"{BODY}{UNMADE}\n## 着手の条件\n\n- [x] {DESIGN}（承認する: オーナー・2026-12-19）\n",
        f"{BODY}- [x] {DESIGN}（承認する: オーナー・2026-12-19）\n",
        f"{BODY}{UNMADE}\n## 進行\n\n- 承認する: {DESIGN}（オーナー・2026-12-19）\n",
    ],
)
def test_設計を承認済みの_Issue_は_聞き直さずに進む(main: Path, approved: str) -> None:
    world = World(approved)
    _cycle(world, main)
    outside = Run(main, world, "owner_wish")
    data = _continue(main, outside)
    assert data["status"] == "done", data["reason"]
    assert (outside.coded, outside.kinds_asked, _asked(main), world.body) == (True, [], [], approved)


def test_設計への変更要求がある_Issue_は_設計の_PR_を出し直さず_要求の承認で問う(main: Path) -> None:
    world = World(f"{BODY}\n## 着手の条件\n\n- [x] {DESIGN}（変更要求: オーナー・2026-12-25）\n\n## 直す所\n\n- 履歴を残す\n")
    assert _cycle(world, main)["queue"] == [123]
    outside = Run(main, world, "other", _review(to_decide=[]))
    assert _continue(main, outside)["status"] == "stopped" and not outside.coded
    assert criteria_marks.redesign_of(world.body) is None and requirement_gate.open_condition(world.body) == ROW
    assert "設計への変更要求（ndf run）" not in outside.criteria_read[0] and "- 履歴を残す" in outside.criteria_read[0]


@pytest.mark.parametrize(
    ("kind", "body", "mode"),
    [
        ("hotfix", WAITING, "standard"),
        ("light", f"{BODY}- [ ] {ROW}\n", "standard"),
        ("light", BODY, "light"),
        ("light", f"{BODY}- [x] {ROW}（承認する: オーナー・2026-12-26）\n", "light"),
    ],
)
def test_承認を待つ_Issue_は_見直しの工程の無いモードを選ばない(
    main: Path, monkeypatch: pytest.MonkeyPatch, kind: str, body: str, mode: str
) -> None:
    monkeypatch.setattr(steps.approval_route, "guarded", lambda phase: True)
    outside = Run(main, World(body), "other")
    outside.pick_mode = lambda *args: SimpleNamespace(mode=kind, files=[], reason="局所", spent=None, account=None)  # type: ignore[method-assign]
    job = flow.Job.open(7, main / ".ndf/run", main, outside)
    monkeypatch.setattr(job, "charge", lambda *args, **values: None)
    job.data["times"].append({"step": "mode"})  # モードは工程の中で選び、引いたフラグをその工程の記録に残す
    assert steps.choose_mode(job, {"initial": "prototype", "prompt": "mode.md", "schema": "mode.schema.json"}) == mode


def test_設計の_PR_の確かめの行が残っていても_要求の承認の後に流し_作る前に閉じない(main: Path) -> None:
    world = World(f"{WAITING}- check: 実機: 設計の表を読む\n")
    entry = _cycle(world, main)
    assert _cycle(world, main, entry)["queue"] == [123]
    outside = Run(main, world, "other", _review(to_decide=[]))
    _continue(main, outside)
    entry["queue"] = []
    _cycle(world, main, entry)
    _answer(main, decisions.APPROVE)
    assert _cycle(world, main, entry)["queue"] == [123]


def test_置き換えに失敗した設計の承認は_質問せず_次の周でやり直す(main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = World(WAITING)
    entry = {**shape.new_entry(), "authors": "all"}
    observe.read_waits(world, str(main), entry)  # type: ignore[arg-type]
    with monkeypatch.context() as patch:
        patch.setattr(World, "replace_design", lambda self, main, number: 1 / 0)
        with pytest.raises(RuntimeError, match="#123 の設計の承認を"):
            design_moves.replace_designs(world, str(main), entry)  # type: ignore[arg-type]
        observe.ask_decisions(world, str(main), entry)  # type: ignore[arg-type]
    assert _asked(main) == [] and world.body == WAITING
    entry = _cycle(world, main, entry)
    assert _asked(main) == [] and MOVED in world.body
    assert design_move.replace_design(world.issues, 123) is False  # 置き換えた後は何も変えない


def test_着手の条件を書く前に落ちても_やり直すと_1_回で置き換えたのと同じ本文になる() -> None:
    whole, broken = approval.Issues(WAITING), approval.Issues(WAITING)
    design_move.replace_design(whole, 123)
    put = broken.put_in_body

    def fall(number: int, heading: str, section: str) -> None:
        if heading == start_conditions.HEADING:
            raise RuntimeError("途中で落ちた")
        put(number, heading, section)

    broken.put_in_body = fall  # type: ignore[method-assign]
    with pytest.raises(RuntimeError):
        design_move.replace_design(broken, 123)
    broken.put_in_body = put  # type: ignore[method-assign]
    assert design_move.replace_design(broken, 123) and broken.bodies == whole.bodies


class _Pulls:
    def __init__(self, repo: str, client: object) -> None:
        self.repo = repo

    def pull(self, number: int) -> Any:
        if number != 12:
            raise GitHubError("無い", 404 if number == 404 else 502)
        return SimpleNamespace(title=f"{self.repo} の設計", body="本文")


def test_設計の_PR_の本文と文書の差分を読み_PR_が無ければ_None_で_ほかの失敗は止まる(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [
        {"filename": "docs/a.md", "status": "added", "patch": "+語が空なら全件"},
        {"filename": "src/a.py", "status": "added", "patch": "+code"},
        {"filename": "docs/big.md", "status": "added"},
    ]
    monkeypatch.setattr(github, "GitHub", _Pulls)
    monkeypatch.setattr(github, "client", lambda: None)
    monkeypatch.setattr(github_queue, "pull_file_rows", lambda hub, number: rows)
    want = "## o/r の設計\n\n本文\n\n### docs/a.md\n\n+語が空なら全件"
    assert design_move.design_text("o/r", "#12") == want == design_move.design_text("x/y", PR)
    assert design_move.design_text("o/r", "#404") is None
    with pytest.raises(GitHubError):
        design_move.design_text("o/r", "#13")
