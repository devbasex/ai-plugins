"""健全さの見張りの見るもののうち、`ndf run` の記録から数えるものと、リポジトリが数えた数字を読むもの（#7204）。
記録は一時の記録の DB に置き、PR のコミットは一時の Git のリポジトリに作る。AI は呼ばない。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import git_sandbox
import pytest
from ndf.adapters import claude
from ndf.core import places
from ndf.domains.queue import health, shape, watch_health
from ndf.domains.run import flow, record

from .test_queue_health import Watching, _clone, _observe, _set  # noqa: F401 fixture も持ち込む

PER_ISSUE, PER_LINES, IDLE, UNUSED = "read-per-issue", "read-per-1000-lines", "idle-steps", "unused-features"


@pytest.fixture(autouse=True)
def _no_ai(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_args: Any, **_more: Any) -> None:
        raise AssertionError("測るのに AI を呼んだ")

    monkeypatch.setattr(claude, "_launch_once", refuse)


def _tokens(thousands: int) -> dict[str, int]:
    """新しく読ませた量が `thousands` 千トークンの使用量。出力とキャッシュの読み取りは数えない。"""
    new = {"input_tokens": 1_000, "cache_creation_input_tokens": thousands * 1_000 - 1_000}
    return {**new, "output_tokens": 9_000_000, "cache_read_input_tokens": 9_000_000, "unread": 0}


def _record(number: int, thousands: int, steps: tuple[str, ...] = ("build",), days: float = 1, **more: Any) -> dict[str, Any]:
    """`days` 日前にマージした Issue の記録。読ませた量はすべて build の工程の分。"""
    at = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    spent = {"usd": 1.0, "usd_estimated": 0.0, "usd_metered": 0.0, "tokens": _tokens(thousands)}
    times: list[dict[str, Any]] = [{"step": s, "start": at, "end": at, "ok": True} for s in (*steps, "merge")]
    times[0][flow.STEP_SPENT] = spent
    return {**flow.first_record(number), **spent, "times": times, "mode": "prototype", "pr": number + 1000, "status": "done", **more}


def _keep(place: Path, monkeypatch: pytest.MonkeyPatch, records: list[dict[str, Any]]) -> None:
    """記録の DB の代わりに、退避の表に記録を置く。"""
    folder = places.resolve("ndf-run", place)
    folder.mkdir(parents=True, exist_ok=True)
    record.archive(folder, {data["issue"]: data for data in records})
    monkeypatch.setattr(record, "_latest_runs", lambda *_args: {})  # DBOS の実行は無い


def _row(place: Path, name: str) -> Optional[dict[str, Any]]:
    got = health.measure_all(place)["metrics"][health.KEY]
    assert got["error"] is None
    return next((row for row in got["rows"] if row["id"] == name), None)


def _merge(place: Path, number: int, lines: int) -> None:
    """`lines` 行を足した PR `number` を、マージコミットで入れる。"""
    git_sandbox.sh(place, "checkout", "-qb", f"run/{number}")
    (place / f"{number}.py").write_text("x\n" * lines)
    git_sandbox.sh(place, "add", "-A")
    git_sandbox.sh(place, "commit", "-qm", "変更", identity=True)
    git_sandbox.sh(place, "checkout", "-q", "main")
    subject = f"Merge pull request #{number} from o/run/{number}"
    git_sandbox.sh(place, "merge", "-q", "--no-ff", f"run/{number}", "-m", subject, identity=True)


# --- 読ませた量 -----------------------------------------------------------------


def test_1_件あたりの読ませた量は_期間の中でマージした_Issue_の中央値で測り_工程の内訳を持つ(
    clone: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = _record(90, 9_000, days=30)
    unmerged = _record(91, 9_000)
    unmerged["times"][-1]["ok"] = False
    quick = _record(92, 9_000, **{record.QUICK_FIX: {}})
    _keep(clone, monkeypatch, [*(_record(n, 100) for n in range(1, 11)), _record(11, 5_000), old, unmerged, quick])
    row = _row(clone, PER_ISSUE)
    assert row is not None and (row["value"], row["over"]) == (100, False)
    assert row["parts"] == {"工程 build の中央値（千トークン）": 100}
    assert "11 件" in row["evidence"][0] and "#11（5,000.0）" in row["evidence"][1]


def test_1000_行あたりの読ませた量は_PR_の行数で割り_行数の分からない_Issue_を除く(clone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _merge(clone, 1001, 100)
    _merge(clone, 1002, 300)
    _keep(clone, monkeypatch, [_record(1, 100), _record(2, 500), *(_record(n, 9_000) for n in range(3, 12))])
    row = _row(clone, PER_LINES)
    assert row is not None and row["value"] == pytest.approx(600 / 400 * 1000) and row["over"]
    assert "2 件" in row["evidence"][0] and "400 行" in row["evidence"][1]


def test_マージした_Issue_が少なければ測らない(clone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _set(clone, {IDLE: {"enabled": True}})
    _keep(clone, monkeypatch, [_record(n, 9_000) for n in range(1, 10)])
    assert [_row(clone, name) for name in (PER_ISSUE, PER_LINES, IDLE)] == [None, None, None]


# --- ほとんど動かない工程 -----------------------------------------------------------


def _with_idle_review(count: int, reviewed: int) -> list[dict[str, Any]]:
    """`count` 件のうち `reviewed` 件だけでレビューの工程が動き、ほかでは省いた記録。"""
    records = [_record(n, 100, ("build", "review")) for n in range(1, count + 1)]
    for data in records[reviewed:]:
        data["times"][1]["skipped"] = True
    return records


def test_AI_の工程ごとに動いた割合を測り_境の割合以下の工程を数える(clone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    records = _with_idle_review(20, 1)
    others = tuple(s["id"] for s in flow.load("prototype")["steps"] if "prompt" in s and s["id"] not in ("build", "review"))
    for data in records:
        data["times"] += [{**data["times"][0], "step": step} for step in others]
    _keep(clone, monkeypatch, records)
    assert _row(clone, IDLE) is None  # 設定で有効にしたリポジトリだけで見る
    _set(clone, {IDLE: {"enabled": True}})
    row = _row(clone, IDLE)
    assert row is not None and (row["value"], row["over"]) == (1, True)
    assert "review: 20 件のうち 1 件" in row["evidence"][1]
    parts = row["parts"]
    assert (parts["工程 build が動いた割合（%）"], parts["工程 review が動いた割合（%）"]) == (100, 5)
    assert not any("approve_merge" in name or "resolve" in name for name in parts)  # AI を呼ばない工程と直す工程
    _set(clone, {IDLE: {"enabled": True, "ratio": 0.04}})
    row = _row(clone, IDLE)
    assert row is not None and (row["value"], row["over"]) == (0, False)


# --- 使われない機能 --------------------------------------------------------------


def _unused(place: Path, **found: Any) -> None:
    (place / "counted.json").write_text(json.dumps({"counted_at": "2026-12-26T00:00:00+00:00", **found}))


def test_使われない機能の数は_設定の場所のファイルから読む(clone: Path) -> None:
    _unused(clone, unused=7, total=40, days=30, names=["下書きの共有"])
    _set(clone, {UNUSED: {"file": "counted.json"}})
    row = _row(clone, UNUSED)
    assert row is not None and (row["value"], row["bounds"], row["over"]) == (7, [0, 5], True)
    assert "2026-12-26" in row["evidence"][0] and "下書きの共有" in row["evidence"][1]


def test_ファイルの場所を決めていないか_ファイルが無ければ見張らない(clone: Path) -> None:
    assert _row(clone, UNUSED) is None
    _set(clone, {UNUSED: {"file": "counted.json"}})
    assert _row(clone, UNUSED) is None


def test_ファイルの形が違えば_測れない理由を返す(clone: Path) -> None:
    _unused(clone, unused="7")
    _set(clone, {UNUSED: {"file": "counted.json"}})
    row = _row(clone, UNUSED)
    assert row is not None and "counted.json" in row["error"]


# --- しきい値・記録・起票 -----------------------------------------------------------


@pytest.mark.parametrize("name", [PER_ISSUE, PER_LINES, IDLE, UNUSED])
def test_しきい値は見るものごとに設定で決められる(name: str) -> None:
    asked = health.asked_of(Path("/r"), health.health_items()[name], {"enabled": True, "target": 3, "threshold": 9})
    assert asked is not None and (asked.target, asked.threshold) == (3, 9)


def _measured(name: str, value: float, parts: dict[str, float]) -> dict[str, Any]:
    base = {
        "id": name,
        "item": name,
        "label": None,
        "bounds": [1, 5],
        "evidence": ["根拠の行"],
        "broken": None,
        "fixed": None,
        "error": None,
    }
    return {**base, "value": value, "over": value > 5, "parts": parts}


@pytest.mark.parametrize("name", [PER_ISSUE, PER_LINES, IDLE, UNUSED])
def test_超えたら内訳を前の値と並べた_Issue_を_1_件だけ起票し_開いていれば数値を足す(name: str) -> None:
    world, entry = Watching(_measured(name, 4, {"工程 build": 10})), shape.new_entry()
    _observe(world, entry)
    world.row = _measured(name, 8, {"工程 build": 30, "工程 docs": 2})
    assert len(_observe(world, entry)) == 1
    title, body, labels = world.filed[0]
    assert title == f"{watch_health.TITLE_HEAD}{health.health_items()[name].title}" and labels == []
    for part in ("根拠の行", "工程 build: 30.0（前の値 10.0）", "工程 docs: 2.0（前の値 —）"):
        assert part in body
    world.row = _measured(name, 9, {"工程 build": 40})
    assert _observe(world, entry) == [] and len(world.filed) == 1
    assert "9.0" in world.comments[0][1] and "工程 build: 40.0（前の値 30.0）" in world.comments[0][1]
    kept = entry[health.KEY]["items"][name]["log"]
    assert [(seen["value"], seen["parts"]["工程 build"]) for seen in kept] == [(4, 10), (8, 30), (9, 40)]


def test_内訳を残していない前の記録があっても反映する() -> None:
    world, entry = Watching(_measured(PER_ISSUE, 8, {"工程 build": 30})), shape.new_entry()
    entry[health.KEY] = {
        **watch_health.EMPTY,
        "items": {PER_ISSUE: {**watch_health.FRESH, "log": [{"at": "x", "value": 4, "over": False}]}},
    }
    assert len(_observe(world, entry)) == 1 and "工程 build: 30.0（前の値 —）" in world.filed[0][1]
