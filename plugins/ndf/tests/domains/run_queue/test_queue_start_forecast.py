"""`ndf supervisor --status` の始まる見込みの順（#7228）: 計画の全体の順が、始める側（`plan_starts`）が続けて始める順と一致する。"""

from __future__ import annotations

import copy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from ndf.core.json_files import write_json
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import operations, plan, queue_order, shape, start_forecast, starts, status
from ndf.domains.queue.pause import PAUSE

from .test_queue_open_pulls import _pulls
from .test_queue_order import _verify_entry
from .test_queue_plan import MAIN, OTHER, Fake, _entry

RED = {"branch": "main", "commit": "c9", "failed": ["pytest"], "issue": 900}


def _state(limit: int, main: dict[str, Any], other: dict[str, Any], **over: Any) -> dict[str, Any]:
    """優先の高い MAIN と、次の OTHER の計画。"""
    repos = {OTHER: _entry(**{"authors": "all", "name": "o/other", "priority": 2, **other}), MAIN: _entry(**{"authors": "all", "name": "o/main", "priority": 1, **main})}  # fmt: skip
    return {**shape.initial(), "concurrency": limit, "repos": repos, **over}


def _really_started(state: dict[str, Any]) -> list[tuple[str, int]]:
    """始める側を続けて回し、先に始まったものから終わらせたときに始まった順。終わった Issue の PR はマージされて閉じる。"""
    state = copy.deepcopy(state)
    running = [(main, n) for main, entry in starts.priority.by_priority(state["repos"]) for n in entry["running"]]
    out: list[tuple[str, int]] = []
    while True:
        while begun := starts.plan_starts(state, Fake([]), False):  # type: ignore[arg-type]
            for main, number, kind in begun:
                starts.settle_start(state, main, number, kind, None)
                out += [(main, number)] if kind == starts.START else []
                running.append((main, number))
        if not running:
            return out
        main, number = running.pop(0)
        entry = state["repos"][main]
        shape.drop_number(entry, "running", number)
        if entry["open_pulls"]:
            entry["open_pulls"]["pulls"] = [p for p in entry["open_pulls"]["pulls"] if p["issue"] != number]


def _shown(state: dict[str, Any], folder: Path, monkeypatch: pytest.MonkeyPatch) -> dict[tuple[str, int], dict[str, Any]]:
    """`--status` の結果の、まだ流していない Issue の項目。"""
    monkeypatch.setattr(status.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "SUCCESS", 1, state))
    monkeypatch.setattr(status, "stopping_runs", lambda _main, _entry: 0)
    monkeypatch.setattr(status, "running_facts", lambda _main, _entry: {"reason": {}, "merge_phase": {}})
    monkeypatch.setattr(status.places, "resolve", lambda kind, _main: folder / kind)
    got = status.state_result("supervisor", folder, None)
    assert queue_cli.result.emit(got) == 0  # 結果のスキーマに通る
    return {(i["repo"], int(i["name"][1:])): i for i in got["items"] if i["result"] in ("queued", "blocked")}


def _order(shown: dict[tuple[str, int], dict[str, Any]]) -> list[tuple[str, int]]:
    """見込みの順に並べた Issue。番号が 1 から続いていることも確かめる。"""
    placed = {i["start_position"]: key for key, i in shown.items() if i["start_position"] is not None}
    assert sorted(placed) == list(range(1, len(placed) + 1))
    return [placed[place] for place in sorted(placed)]


NOW = datetime.now(timezone.utc).isoformat()
CASES: dict[str, dict[str, Any]] = {
    "優先の順": {"limit": 2, "main": {"queue": [1, 2, 3], "running": [50]}, "other": {"queue": [11, 12], "running": [60]}},
    "PR の残りまで": {"limit": 3, "main": {"queue": [1, 2, 3], "running": [0], "open_pulls": _pulls(1, limit=2)}, "other": {"queue": [11, 12, 13, 14]}},
    "急ぎ": {"limit": 2, "main": {"queue": [1, 2, 3], "running": [0], "urgent": [3], "open_pulls": _pulls(1, limit=1)}, "other": {"queue": [11, 12]}},
    "デフォルトブランチを直す": {"limit": 1, "main": {"queue": [1]}, "other": {"queue": [900, 11], "running": [60], "base_red": RED}},
    "ほかのリポジトリが起票": {
        "limit": 1,
        "main": {"queue": [1, 2, 3], "foreign": [{"issue": 1, "from": "o/else", "at": NOW}, {"issue": 3, "from": "o/other", "at": NOW}]},
        "other": {"queue": [11, 12]},
    },
    "続きが先": {"limit": 1, "main": {"queue": [1]}, "other": {"queue": [11], "running": [60, 61], "again": [61]}},
}  # fmt: skip


@pytest.mark.parametrize("case", CASES.values(), ids=CASES.keys())
def test_見込みの順は始める側を続けて回したときに始まる順と一致する(
    case: dict[str, Any], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = _state(**case)
    before = copy.deepcopy(state)
    order = _order(_shown(state, tmp_path, monkeypatch))
    assert order == _really_started(state)
    assert set(order) == {(main, n) for main, entry in state["repos"].items() for n in entry["queue"]}  # どの Issue も番号を持つ
    assert state == before  # 計画を変えない


def test_片方のリポジトリの_PR_が上限に達していれば_もう片方の先頭が_1_番になる(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = _state(4, {"queue": [1, 2], "open_pulls": _pulls(6)}, {"queue": [11]})  # PR はどれもほかのマシンのもの
    shown = _shown(state, tmp_path, monkeypatch)
    assert _order(shown) == [(OTHER, 11), (MAIN, 1), (MAIN, 2)]
    assert shown[MAIN, 1]["waits"] == [{"kind": "open_pulls"}]


@pytest.mark.parametrize(
    ("limit", "main", "other", "order"),
    [
        (2, {"queue": [1, 2, 3], "urgent": [3], "open_pulls": _pulls(1, limit=1)}, {"queue": [11]}, [(OTHER, 11), (MAIN, 3), (MAIN, 1), (MAIN, 2)]),
        (1, {"queue": [1]}, {"queue": [900, 11], "running": [60], "base_red": RED}, [(OTHER, 900), (MAIN, 1), (OTHER, 11)]),
        (1, {"queue": [1, 2], "foreign": [{"issue": 1, "from": "o/else", "at": NOW}]}, {"queue": [11]}, [(MAIN, 2), (OTHER, 11), (MAIN, 1)]),
    ],
    ids=["急ぎは PR の上限でも始まる", "直す Issue は空きを待たない", "ほかのリポジトリが起票した Issue は尽きてから"],
)  # fmt: skip
def test_急ぎ_デフォルトブランチを直す_ほかのリポジトリが起票した_Issue_の順(
    limit: int, main: dict[str, Any], other: dict[str, Any], order: list[tuple[str, int]]
) -> None:
    got = start_forecast.start_positions(_state(limit, main, other), False)
    assert sorted(got, key=lambda key: got[key]) == order


@pytest.mark.parametrize(
    ("over", "kind"),
    [
        ({"scope": {"kind": "label", "name": "go"}, "in_scope": [2]}, "outside_scope"),
        ({"locked": [{"issue": 1, "machine": "b"}]}, "other_machine"),
        ({"blocked": [1]}, "blocked_by"),
    ],
)
def test_始まらない_Issue_は見込みの数を持たず理由だけを持つ(
    over: dict[str, Any], kind: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shown = _shown(_state(1, {"queue": [1, 2], **over}, {"queue": [11]}), tmp_path, monkeypatch)
    assert shown[MAIN, 1]["start_position"] is None and shown[MAIN, 1]["waits"][0]["kind"] == kind
    assert _order(shown) == [(MAIN, 2), (OTHER, 11)]


def test_認証切れのリポジトリと中断中は見込みの数を持たず_アカウントの上限はリセットの後の順を出す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = _state(1, {"queue": [1], "auth": {"gh": "切れた"}}, {"queue": [11]})
    assert _order(_shown(broken, tmp_path, monkeypatch)) == [(OTHER, 11)]
    limited = _state(1, {"queue": [1]}, {"queue": [11]}, usage={"state": "limited", "slots": 0, "reset_at": None})
    assert _order(_shown(limited, tmp_path, monkeypatch)) == [(MAIN, 1), (OTHER, 11)]
    write_json(tmp_path / PAUSE, {"at": 0, "until": None})
    assert _order(_shown(limited, tmp_path, monkeypatch)) == []


def test_position_はリポジトリの中の順のままで_並べ替えると見込みの順も従う(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    state = _state(1, {"queue": [1, 2, 3]}, {"queue": [11]})
    assert queue_order.set_order(state["repos"][MAIN], [3, 1]) == [3, 2, 1]
    shown = _shown(state, tmp_path, monkeypatch)
    assert {key: (i["position"], i["start_position"]) for key, i in shown.items()} == {
        (MAIN, 3): (1, 1), (MAIN, 2): (2, 2), (MAIN, 1): (3, 3), (OTHER, 11): (1, 4),
    }  # fmt: skip


def test_確かめの_Issue_は環境が空いてから_運用の_Issue_は渡す数が空いてから始まる見込みになる() -> None:
    state = _state(3, {}, {})
    state["repos"][MAIN] = {**_verify_entry([5, 201, 202], [201, 202]), "priority": 1}
    got = start_forecast.start_positions(state, False)
    assert sorted(got, key=lambda key: got[key]) == [(MAIN, 5), (MAIN, 201), (MAIN, 202)]
    marked = [operations.brief(n, "題", None) for n in (7, 8)]
    state = _state(1, {"queue": [7, 8, 1], shape.OPERATIONS: marked}, {})
    assert start_forecast.start_positions(state, False) == {(MAIN, 1): 1, (MAIN, 7): 2, (MAIN, 8): 3}


def test_確かめの_Issue_は上限が空くのを待つ実装の_Issue_より前の見込みになり_上限までの残りを減らさない() -> None:
    def order(queue: list[int], pulls: int) -> list[int]:
        state = _state(3, {}, {})
        state["repos"][MAIN] = {**_verify_entry(queue, [201]), "priority": 1, "open_pulls": _pulls(pulls, limit=2)}
        got = start_forecast.start_positions(state, False)
        return [number for _main, number in sorted(got, key=lambda key: got[key])]

    assert order([11, 12, 201], 2) == [201, 11, 12]  # 実装は上限が空いてから
    assert order([201, 11, 12, 13], 1) == [201, 11, 12, 13]
    assert order([11, 12, 201], 1) == [11, 201, 12]  # 残りの 1 件は実装が使う


def test_確かめの_Issue_はマージ待ちの上限が空くのを待つ実装の_Issue_より前の見込みになる() -> None:
    state = _state(2, {}, {})
    full = {"running": [50, 51, 52, 53], "ci_waiting": [50, 51, 52, 53]}
    state["repos"][MAIN] = {**_verify_entry([11, 12, 201], [201]), "priority": 1, **full}
    got = start_forecast.start_positions(state, False)
    assert sorted(got, key=lambda key: got[key]) == [(MAIN, 201), (MAIN, 11), (MAIN, 12)]


def test_流しているもの_確かめ_運用_同じファイルの待ちが複数のリポジトリに混ざっても_始まる見込みの順は変わらない() -> None:
    state = _state(3, {}, {"queue": [11, 12, 13, 14], "running": [60], "blocked": [12], "open_pulls": _pulls(1, limit=2)})
    state["repos"][MAIN] = {
        **_verify_entry([1, 7, 2, 201, 3, 202, 8, 4], [201, 202]),
        **{"name": "o/main", "priority": 1, "running": [50, 51], "ci_waiting": [51], "urgent": [4]},
        shape.OPERATIONS: [operations.brief(n, "題", None) for n in (7, 8)],
        shape.THEMES: [{"left": [1, 2, 50]}, {"left": [3]}],
        shape.THEME_FILES: [{"issue": n, "files": ["src/plan.py"]} for n in (1, 2, 3, 50)],
        shape.THEME_CLASHES: [],
    }
    got = start_forecast.start_positions(state, False)
    # 2 は同じファイルを変える 50 と 1 が終わるまで待ち、202 は 201 の環境が、8 は先に渡した 7 が終わるまで待つ。blocked の 12 は番号を持たない
    order = [(MAIN, n) for n in (201, 7, 1, 3, 202, 8, 2, 4)] + [(OTHER, n) for n in (11, 13, 14)]
    assert sorted(got, key=lambda key: got[key]) == order
