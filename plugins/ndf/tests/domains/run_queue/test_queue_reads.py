"""`ndf supervisor` の読み取りの失敗と、計画の項目の置き換えの現状固定テスト（#6046）。"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from ndf.domains.queue import observe, settle, shape
from ndf.domains.queue import world as world_mod

from .test_queue_failures import _breaks, _broken
from .test_queue_plan import MAIN, WAITING, Fake, answer


def _entry(**over: Any) -> dict[str, Any]:
    return {**shape.new_entry(), **over}


def test_共有の読み取りがすべて失敗しても_前の値のまま理由を知らせて続ける(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    before = {"locked": [{"issue": 9, "machine": "b"}], "blocked": [8], "parents": [7], "authors": "write", "in_scope": [1]}
    before |= {"outside_why": {"scope": [3]}, "facts": ["前"]}
    entry = _entry(queue=[1], **before)
    assert (
        observe.observe_repo(
            _breaks(Fake([]), monkeypatch, "locks", "blocked", "parents", "issue_facts", "in_scope", "theme_rows"), MAIN, entry, None
        )
        == []
    )
    assert {k: entry[k] for k in before} == before and entry["facts_at"] is None
    assert capsys.readouterr().err.splitlines() == [
        "ロックを読めない: 届かない",
        "Issue の依存を読めない: 届かない",
        "子の Issue を持つ Issue を読めない: 届かない",
        "Issue の題と blocked by を読めない: 届かない",
        "流してよい範囲の Issue を読めない: 届かない",
        "テーマを読めない: 届かない",
    ]


def test_使用率と認証の読み取りの失敗は種類を添えて知らせ_起点の失敗は理由を返す(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    world = _breaks(Fake([]), monkeypatch, "usage", "auth", "measure")
    assert observe.read_usage(world) == []
    got = observe.look_repo(world, MAIN, _entry(), [], datetime.now(timezone.utc), False)
    assert got == {
        "metrics": None,
        "reasons": [],
        "error": "RuntimeError: 届かない",
        "disk": None,
        "checks_busy": None,
        "filter_fault": None,
        "gone_keys": None,
    }  # 空きは起点の失敗と別に確かめる（#6751）
    assert capsys.readouterr().err.splitlines() == [
        "アカウントの使用率を読めない: RuntimeError: 届かない",
        f"{MAIN} の認証を確かめられない: RuntimeError: 届かない",
    ]


def test_同じ_Issue_の行は置き換えて最後に並べる() -> None:
    world = Fake([])
    world.states = {1: ("partial", "merge", "新しい残り"), 2: ("stopped", "test", "新しい理由"), 3: WAITING}
    entry = _entry(
        running=[1, 2, 3],
        verifying=[{"issue": 1, "reason": "前"}, {"issue": 7, "reason": "別"}],
        stuck=[{"issue": 2, "reason": "前"}, {"issue": 8, "reason": "別"}],
        approvals=[{"issue": 3, "approval": {}}, {"issue": 9, "approval": {}}],
        answers=[{"issue": 9, "approved": False, "reason": "前"}, {"issue": 10}],
    )
    assert observe.observe_repo(world, MAIN, entry, None) == ["#2 が止まった（stopped: 新しい理由）", "キューが空いた"]
    assert entry["running"] == []
    assert entry["verifying"] == [{"issue": 7, "reason": "別"}, {"issue": 1, "reason": "新しい残り"}]
    assert entry["stuck"] == [{"issue": 8, "reason": "別"}, {"issue": 2, "state": "stopped", "step": "test", "reason": "新しい理由"}]
    assert [a["issue"] for a in entry["approvals"]] == [9, 3]
    judged = {"answer": answer(approvals=[{"issue": 9, "approved": True, "reason": None}])}
    assert settle.settle_answer(world, MAIN, entry, judged, [{"text": "#9 を承認する"}]) == []
    assert entry["answers"] == [{"issue": 10}, {"issue": 9, "approved": True, "reason": None}]
    assert [a["issue"] for a in entry["approvals"]] == [3]


def _world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> world_mod.World:
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda main: SimpleNamespace(repo="o/r", pages=lambda *_: []))
    monkeypatch.setattr(world, "_run_folder", lambda main: tmp_path)
    return world


def test_利用先と変更の量を読めなくても_理由を載せてほかの材料で判断を続ける(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = _world(tmp_path, monkeypatch)
    monkeypatch.setattr(world, "rules", lambda main: {})
    monkeypatch.setattr(world, "downstream", _broken)
    monkeypatch.setattr(world, "release_scope", _broken)
    rows = [{"name": "#1", "result": "running"}, {"name": "#2", "result": "done"}]
    monkeypatch.setattr(world_mod.report, "progress_rows", lambda folder, numbers=(): rows)
    got = world.materials(MAIN, _entry(), {"reasons": ["r"], "metrics": None}, [{"text": "要望"}])
    assert got["downstream"] == got["unreleased"] == {"error": "RuntimeError: 届かない"}
    assert got["runs"] == rows[:1] and (got["reasons"], got["wishes"]) == (["r"], ["要望"])


def test_流している_Issue_が無ければ記録を読まない(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """番号を渡さない読み取りはすべての記録を返すので、無いことと区別する。"""
    world = _world(tmp_path, monkeypatch)
    monkeypatch.setattr(world_mod.report, "progress_rows", _broken)
    assert world.run_states(MAIN, []) == {} and world.newer_version(MAIN, []) is None


def test_起点と前のバージョンからの変更の量は_追加と削除の和(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world, spans = _world(tmp_path, monkeypatch), []
    monkeypatch.setattr(world_mod.ndf_settings, "load", lambda root: SimpleNamespace(debt={}))
    base = world_mod.base_span.Base("git", "main", "c9")  # type: ignore[arg-type]
    monkeypatch.setattr(world, "_base", lambda main: base)
    monkeypatch.setattr(world_mod.base_span, "previous_version", lambda found: ("v1", "時刻"))
    monkeypatch.setattr(world_mod.base_span, "latest_version", lambda found: "v1")
    monkeypatch.setattr(world_mod.base_span, "pulls_merged_after", lambda hub, branch, at: [{"number": 7, "title": at, "body": "x"}])
    monkeypatch.setattr(world_mod.debt, "changed_lines", lambda git, since, until, debt: spans.append((git, since, until)) or (5, 2))
    assert world.measure(str(tmp_path), {"commit": "c1", "at": "前"}) == ("c9", 7, 1, "v1")
    assert world.release_scope(str(tmp_path)) == {"since": "v1", "lines": 7, "pulls": [{"number": 7, "title": "時刻"}]}
    assert spans == [("git", "c1", "c9"), ("git", "v1", "c9")]


@pytest.mark.parametrize(
    ("states", "queue", "expected"),
    [
        ({1: WAITING}, [], []),  # 承認待ちだけが終わったのは、キューが空いたことに数えない
        ({1: ("done", None, None)}, [5], []),  # キューが残る
        ({1: ("done", None, None), 2: WAITING}, [], ["キューが空いた"]),
    ],
)
def test_キューが空いた出来事は_承認待ち以外が終わり_キューが空のときだけ出る(
    states: dict[int, tuple[Any, ...]], queue: list[int], expected: list[str]
) -> None:
    # 現状固定（#6171）: 構造を直す前の出力をそのまま期待値にした
    world = Fake([])
    world.states = states
    assert observe.observe_repo(world, MAIN, _entry(running=sorted(states), queue=queue), None) == expected


def test_他のマシンがロックを取った_Issue_の承認の質問は出さず_出した質問も外してキューの先頭へ戻す(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """古い先頭の承認の質問を残すと、承認しても戻ってきて本物の質問と並ぶ（#6396）。他のマシンの行（locked）だけが出る。"""
    world = Fake([])
    taken = {n: SimpleNamespace(machine="b", step="approve_merge", progressed_at="t") for n in (3, 9)}
    monkeypatch.setattr(world, "locks", lambda main, handed: taken)
    world.states = {3: WAITING, 4: WAITING}
    entry = _entry(running=[3, 4], queue=[5], approvals=[{"issue": 9, "approval": {}}, {"issue": 7, "approval": {}}])
    observe.observe_repo(world, MAIN, entry, None)
    assert [a["issue"] for a in entry["approvals"]] == [7, 4]  # このマシンだけが流す Issue の質問は残る
    assert entry["queue"] == [3, 9, 5]  # ロックが外れたら流す
    assert [(lk["issue"], lk["machine"]) for lk in entry["locked"]] == [(3, "b"), (9, "b")]
