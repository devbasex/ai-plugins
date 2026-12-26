"""同じファイルを変えそうな、同じテーマの Issue を同時に始めない（#7242）。"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import plan, shape, starts, status, theme_files, themes
from ndf.domains.run import record

from .test_queue_plan import MAIN, Fake, _entry, answer
from .test_queue_themes import REPO, issue


def _state(bodies: dict[int, str], changed: dict[int, list[str]] | None = None, **over: Any) -> dict[str, Any]:
    """1 つのテーマ（1〜4）と別のテーマの Issue 9 のある計画。`bodies` は本文、`changed` は始めた Issue の作業場所の差分。"""
    entry = _entry(**{"authors": "all", "name": REPO, **over})
    rows = [themes.theme_row(issue(n, f"棚 {n}/4", bodies.get(n, "")), REPO) for n in range(1, 5)]
    rows.append(themes.theme_row(issue(9, "窓を拭く", bodies.get(9, "")), REPO))
    themes.put_themes(entry, rows)
    theme_files.put_files(entry, rows, lambda numbers: {n: (changed or {}).get(n, []) for n in numbers})
    return {**shape.initial(), "repos": {MAIN: entry}}


def _starts(state: dict[str, Any], concurrency: int = 4) -> list[int]:
    return [number for _main, number, _kind in starts.plan_starts(state, Fake([], concurrency=concurrency), False)]


PLAN = "`src/plan.py` を直す"


@pytest.mark.parametrize("urgent", [[], [2]], ids=["ふつう", "急ぎ"])
def test_同じファイルを変えそうな同じテーマの_Issue_は_急ぎでも同時に始めず_空いたスロットで別の_Issue_を始める(urgent: list[int]) -> None:
    bodies = {1: PLAN, 2: PLAN, 3: "`src/view.py` を直す", 9: PLAN}
    # 3 は変えるファイルが分かれ、9 は違うテーマなので、どちらも待たない
    assert _starts(_state(bodies, running=[1], queue=[2, 3, 9], urgent=urgent)) == [3, 9]
    assert _starts(_state(bodies, queue=[1, 2, 3, 9], urgent=urgent)) == [1, 3, 9]  # この周に一緒に始めることもしない


def test_マージ待ちが満杯で急ぎの_Issue_だけを始められるときも_ぶつかる急ぎの_Issue_は始めない() -> None:
    over = {"running": [1, 3], "ci_waiting": [1, 3], "queue": [2, 9], "urgent": [2, 9]}
    assert _starts(_state({1: PLAN, 2: PLAN}, **over), concurrency=1) == [9]


def test_本文にパスが無くても_始めた_Issue_の作業場所の差分から見分ける() -> None:
    state = _state({2: "`plan.py` を直す"}, {1: ["src/plan.py"]}, running=[1], queue=[2])
    assert _starts(state) == []


@pytest.mark.parametrize(
    "held",
    [
        {"approvals": [{"issue": 1}]},
        {"stuck": [{"issue": 1, "state": "stopped_by_user", "reason": "人が止めた"}]},
        {"locked": [{"issue": 1, "machine": "pc2"}]},
    ],
    ids=["承認を待つ", "人が止めた", "ほかのマシンが流している"],
)
def test_始めてからまだ終わっていない_Issue_も待つ(held: dict[str, Any]) -> None:
    assert _starts(_state({1: PLAN, 2: PLAN}, queue=[2], **held)) == []


def test_デフォルトブランチを直す_Issue_は待たせない() -> None:
    red = {"branch": "main", "issue": 2, "commit": "c"}
    assert _starts(_state({1: PLAN, 2: PLAN}, running=[1], queue=[2], base_red=red)) == [2]


def test_本文にパスの無い_Issue_だけを_AI_に_1_度問い_回答の組を同時に始めない() -> None:
    state = _state({1: PLAN}, running=[1], queue=[2, 3])
    entry = state["repos"][MAIN]
    shown = [{"number": n, "body": body} for n, body in ((1, PLAN), (2, "棚を塗る"), (3, "棚を運ぶ"), (4, None), (9, "窓"))]
    assert _starts(state) == [2, 3]  # 分からない間は並べて流す
    asked = theme_files.clash_material(entry, shown)[theme_files.UNKNOWN]
    assert asked == [2, 3]  # 本文の載っていない 4 と、テーマの無い 9 は問わない
    theme_files.keep_clashes(entry, asked, [{"issue": 2, "with": 1}])
    assert _starts(state) == [3]
    assert theme_files.clash_material(entry, shown)[theme_files.UNKNOWN] == []


def test_待つ相手を_status_の_waits_に出す() -> None:
    entry = _state({1: PLAN, 2: PLAN}, running=[1], queue=[2])["repos"][MAIN]
    assert status._waiting_reasons(entry, 2, []) == [{"kind": "same_files", "issues": [{"repo": REPO, "number": 1}]}]


def test_本文のパスのうち_URL_と文書と設定のキーは数えない() -> None:
    body = "`domains/a.py`と./src/b.ts、`c.json`を直す。https://github.com/o/r/blob/main/x/z.py と docs/a.md と `queue.rest` と Next.js は見るだけ"
    assert theme_files.named_files(body) == ["c.json", "domains/a.py", "src/b.ts"]
    assert theme_files.named_files(None) == []


def test_作業場所の差分は_コミットの前と後の変更を合わせ_作業場所の無い記録は飛ばす(tmp_path: Path) -> None:
    def git(*args: str) -> None:
        subprocess.run(
            ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@example.com", *args], check=True, capture_output=True
        )

    git("init", "-q", "-b", "main")
    for name in ("done.py", "edited.py", "same.py"):
        (tmp_path / name).write_text("1\n", encoding="utf-8")
    git("add", "-A")
    git("commit", "-qm", "base")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    (tmp_path / "done.py").write_text("2\n", encoding="utf-8")
    git("commit", "-qam", "work")
    (tmp_path / "edited.py").write_text("2\n", encoding="utf-8")
    (tmp_path / "new.py").write_text("1\n", encoding="utf-8")
    place = {"remote": "origin", "base": "main"}
    rows = [{"issue": 1, "worktree": str(tmp_path), **place}, {"issue": 2, "worktree": str(tmp_path / "gone"), **place}, {"issue": 3}]
    assert theme_files.run_files(rows) == {1: ["done.py", "edited.py", "new.py"]}


def test_先の_Issue_が終わるまで始めず_終わった後に空いたスロットで始める(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2, 9]), answer(queue=[2]), answer(queue=[2])], concurrency=2)
    done: set[int] = set()

    def rows(_main: str) -> list[dict[str, Any]]:
        opened = [issue(1, "棚 1/2", PLAN, closed="2026-12-26" if 1 in done else None), issue(2, "棚 2/2", PLAN), issue(9, "窓を拭く")]
        return [themes.theme_row(i, REPO) for i in opened]

    world.theme_rows = rows
    try:
        plan.turn(tmp_path, world, [MAIN])
        assert [c for c in world.calls if c[0] == "launch"] == [("launch", 1), ("launch", 9)]
        world.states[9], world.lines = ("done", None, None), 10**6  # 別の Issue が終わってスロットが空いても、1 が流れている間は待つ
        entry = plan.turn(tmp_path, world)["repos"][MAIN]
        assert (entry["running"], entry["queue"]) == ([1], [2])
        world.states[1] = ("done", None, None)
        done.add(1)
        entry = plan.turn(tmp_path, world)["repos"][MAIN]
        assert (entry["running"], entry["queue"]) == ([2], [])
    finally:
        record.stop_dbos()
