"""`ndf supervisor` のデフォルトブランチの CI の見張り（`queue_guard`）: 閉じた直す Issue を開き直して流し、開けなければ続けて流さず、
定期実行・必須でないチェックの失敗ではマージを止めない（#6094）。外の口は `test_queue_plan` の偽物を使う。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import base_guard, plan, shape
from ndf.domains.run import record

from .test_queue_plan import MAIN, Fake, answer


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


@pytest.fixture(autouse=True)
def _quick_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    real = plan.limits.value
    monkeypatch.setattr(plan.limits, "value", lambda name, key: 0.05 if name == plan.LIMIT else real(name, key))


def _entry(**over: Any) -> dict[str, Any]:
    return {**shape.new_entry(), **over}


def test_直す_Issue_が閉じた後に別のチェックが落ちると_開き直して今の失敗を書き_流す(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1])], concurrency=1)
    world.red = {"branch": "main", "commit": "c9", "failed": ["pytest (2/6)"], "loose": []}
    state = plan.turn(tmp_path, world, [MAIN])
    assert state["repos"][MAIN]["running"] == [900]  # 直す Issue が先に流れる
    world.calls.clear()
    world.states[900] = ("skipped_closed", None, None)  # 直す Issue は直って閉じたが、先頭で別のチェックが落ちた
    world.closed.add(900)
    world.red = {"branch": "main", "commit": "c9", "failed": ["e2e"], "loose": []}
    state = plan.turn(tmp_path, world)
    entry = state["repos"][MAIN]
    assert ("append", 900) in world.calls and ("reopen", 900) in world.calls  # 本文に今の失敗を書き、開き直す
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 900)]  # 開いた直す Issue が流れる
    assert entry["base_red"] == {"branch": "main", "commit": "c9", "failed": ["e2e"], "issue": 900}


def test_閉じた直す_Issue_は開き直せなければキューに置かず_続けて流さない(monkeypatch: pytest.MonkeyPatch) -> None:
    world = Fake([])
    world.red = {"branch": "main", "commit": "c9", "failed": ["pytest"], "loose": []}
    entry = _entry(queue=[900, 3], base_red={"branch": "main", "commit": "c9", "failed": ["pytest"], "issue": 900})

    def broken(main: str, number: int) -> bool:
        raise RuntimeError("届かない")

    monkeypatch.setattr(world, "reopen", broken)
    for _ in range(3):  # 休みの読み直しが続いても
        base_guard.guard_repo(world, MAIN, entry)
        assert entry["queue"] == [3] and entry["base_red"]["issue"] is None
    assert ("hold_merges", None) in world.calls  # マージの止めは保つ


def test_定期実行の必須でないチェックが落ちても_マージを止めず_Issue_にするだけにする() -> None:
    world = Fake([])
    world.red = {"branch": "main", "commit": "c9", "failed": [], "loose": ["issues-stale"]}
    entry = _entry(queue=[3], base_red={"branch": "main", "commit": "c8", "failed": ["pytest"], "issue": 900})
    for _ in range(2):
        base_guard.guard_repo(world, MAIN, entry)
    assert [c for c in world.calls if c[0] == "umbrella"] == [("umbrella", "デフォルトブランチ main の必須でないチェックが落ちている")]
    assert not [c for c in world.calls if c[0] == "hold_merges"] and ("lift_merges",) in world.calls  # 前の止めも外す
    assert entry["base_red"] is None and entry["queue"] == [3]
    assert entry["base_loose"] == {"commit": "c9", "failed": ["issues-stale"], "issue": 900}


def test_必須でないチェックの_Issue_を開き直すとき_落ちたチェックの章を今のコミットと失敗に置き換える() -> None:
    world = Fake([])
    world.red = {"branch": "main", "commit": "c9", "failed": [], "loose": ["pytest (1/6)"]}
    entry = _entry()
    base_guard.guard_repo(world, MAIN, entry)
    world.calls.clear()
    world.closed.add(900)  # 判断が閉じた後に、別のコミットで別のチェックが落ちた
    world.red = {"branch": "main", "commit": "d1", "failed": [], "loose": ["Docs pages"]}
    base_guard.guard_repo(world, MAIN, entry)
    section = "## 落ちたチェック\n\nコミット d1 で落ちたチェック:\n\n- Docs pages\n"
    assert [c for c in world.calls if c[0] in ("rewrite", "reopen")] == [("rewrite", 900, section), ("reopen", 900)]
    assert entry["base_loose"] == {"commit": "d1", "failed": ["Docs pages"], "issue": 900}


def test_必須でないチェックが同じコミットで同じなら_本文を書き換えず開き直さない() -> None:
    world = Fake([])
    world.red = {"branch": "main", "commit": "c9", "failed": [], "loose": ["Docs pages"]}
    entry = _entry()
    base_guard.guard_repo(world, MAIN, entry)
    world.calls.clear()
    world.closed.add(900)
    base_guard.guard_repo(world, MAIN, entry)
    assert not [c for c in world.calls if c[0] in ("umbrella", "rewrite", "reopen")]


def test_現状固定_起票できなければ_標準エラーへ出し_次の間隔で起票し直す(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    world = Fake([])
    world.red = {"branch": "main", "commit": "c9", "failed": ["pytest"], "loose": ["issues-stale"]}
    bodies: list[str] = []

    def broken(main: str, title: str, body: str) -> int:
        bodies.append(body)
        raise RuntimeError("届かない")

    monkeypatch.setattr(world, "umbrella", broken)
    entry = _entry(queue=[3])
    base_guard.guard_repo(world, MAIN, entry)
    err = capsys.readouterr().err
    assert f"{MAIN} の必須でないチェックの失敗を起票できない: RuntimeError: 届かない" in err
    assert f"{MAIN} のデフォルトブランチを直す Issue を開けない: RuntimeError: 届かない" in err
    assert entry["base_loose"] is None and entry["base_red"]["issue"] is None
    assert bodies == [
        "デフォルトブランチ main の最新のコミットで、必須でないか定期実行（schedule）で動いたチェックが"
        "落ちている。ndf supervisor はほかの ndf run のマージを止めない。\n\n## 落ちたチェック\n\nコミット c9 で落ちたチェック:\n\n- issues-stale\n",
        "デフォルトブランチ main の最新のコミット c9 の CI が落ちている。直るまで ndf supervisor はほかの "
        "ndf run のマージを止めている。\n\n## 落ちたチェック\n\n- pytest\n",
    ]


def test_現状固定_続きの起動の結果は_続きと見回りから外し_失敗なら流している所からも外す() -> None:
    from ndf.domains.queue import starts

    entry = _entry(again=[4, 5], patrol=[4, 5], running=[4, 5], queue=[6, 7])
    state = {"repos": {MAIN: entry}}
    starts.settle_start(state, MAIN, 4, shape.AGAIN, "起動できない")
    starts.settle_start(state, MAIN, 5, shape.AGAIN, None)
    starts.settle_start(state, MAIN, 6, shape.START, None)
    assert (entry["again"], entry["patrol"], entry["running"], entry["queue"]) == ([], [], [5, 6], [7])
