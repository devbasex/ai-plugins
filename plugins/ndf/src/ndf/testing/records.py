"""テストのスロットの記録（#2711）。重い処理 1 本の終わりと、待たせない軽いテスト 1 本に `events.jsonl` へ 1 行を足し、期間で集計する。

スロットのロックには依存しない（`slots` がこのモジュールを使い、逆向きの読み込みは無い）。
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path

from ndf import slot_pool
from ndf.contracts import limits

# 記録を残す日数と行数、記録と停止の時刻のロックを待つ上限の方針（contracts/limits/）
KEEP_DAYS = "test-slots.keep-days"
KEEP_ROWS = "test-slots.keep-rows"
RECORD_LOCK = "test-slots.record-lock"
SECONDS_PER_DAY = 86400

EVENTS_FILE = "events.jsonl"

# 記録の行の結果
FINISHED = "finished"
GAVE_UP = "gave_up"
MEMORY_STOPPED = "memory_stopped"
INTERRUPTED = "interrupted"
# 順番を待たせない軽いテストの行（種類と結果。始める前に書くので、終わり方は持たない。#7784）
LIGHT = "light"
NOT_QUEUED = "not_queued"


def now_iso(now: float) -> str:
    return datetime.fromtimestamp(now, timezone.utc).isoformat(timespec="seconds")


def _parse_iso(text: object) -> float | None:
    if not isinstance(text, str):
        return None
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:  # noqa: NDF401 ファイル: 記録の行の時刻を読めなければ時刻の無い行として扱う
        return None


def record_lock_seconds() -> float:
    """記録と停止の時刻のロックを待つ上限の秒。"""
    return limits.seconds(RECORD_LOCK)


def keep_rows() -> int:
    """記録を残す行数。"""
    return int(limits.value(KEEP_ROWS, "count"))


def append_event(directory: Path, row: Mapping[str, object], now: float | None = None) -> None:
    """記録へ 1 行を足す。`KEEP_DAYS` の日数より古い行と `KEEP_ROWS` の行数を超えた分は、足すときに古い方から消す（I11）。"""
    now = time.time() if now is None else now
    path = directory / EVENTS_FILE
    line = json.dumps(row, ensure_ascii=False)
    with slot_pool.lock(directory / (EVENTS_FILE + ".lock")).acquire(timeout=record_lock_seconds()):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except FileNotFoundError:
            lines = []
        kept = _prune(lines, now)
        rows = keep_rows()
        if len(kept) == len(lines) and len(lines) < rows:
            with path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
            return
        kept = (kept + [line])[-rows:]
        slot_pool.replace_text(path, "".join(ln + "\n" for ln in kept))


def _prune(lines: list[str], now: float) -> list[str]:
    """`KEEP_DAYS` の日数より古い行を除いた行（時刻の読めない行は残す）。"""
    cutoff = now - limits.value(KEEP_DAYS, "count") * SECONDS_PER_DAY
    return [ln for ln in lines if (_parse_iso(_loads(ln).get("at")) or now) >= cutoff]


def _loads(line: str) -> dict[str, object]:
    try:
        data = json.loads(line)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def read_events(directory: Path) -> list[dict[str, object]]:
    try:
        lines = (directory / EVENTS_FILE).read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return []
    return [row for row in map(_loads, lines) if row]


def report(directory: Path, since_seconds: float, now: float | None = None, current_oom: int | None = None) -> dict[str, int | float]:
    """期間の中で待った・止めた・諦めた回数と秒、待たせなかった軽いテストの数、OOM Killer の回数の増分を返す。"""
    now = time.time() if now is None else now
    found = _rows_since(directory, since_seconds, now)
    rows = [row for row in found if row.get("kind") != LIGHT]
    waited = [_waited_seconds(row) for row in rows]
    return {
        "runs": len(rows),
        "light_runs": len(found) - len(rows),
        "waited_runs": sum(1 for w in waited if w > 0),
        "waited_seconds": round(sum(waited), 1),
        "memory_stopped": sum(1 for row in rows if row.get("result") == MEMORY_STOPPED),
        "gave_up": sum(1 for row in rows if row.get("result") == GAVE_UP),
        "oom_kill_increase": _oom_increase([row.get("oom_kill") for row in found] + [current_oom]),
    }


def _waited_seconds(row: Mapping[str, object]) -> float:
    """記録の行の待った秒。値が無いか 0 なら 0。"""
    value = row.get("waited_seconds")
    return float(value) if value else 0.0


def _rows_since(directory: Path, since_seconds: float, now: float) -> list[dict[str, object]]:
    """期間の中の記録の行を時刻の順に返す。時刻の読めない行は除く。"""
    rows = [(at, row) for row in read_events(directory) if (at := _parse_iso(row.get("at"))) is not None and at >= now - since_seconds]
    rows.sort(key=lambda item: item[0])
    return [row for _, row in rows]


def _oom_increase(counts: Sequence[object]) -> int:
    """OOM Killer の回数の並びの増分。真偽値を除いた整数だけを取る。"""
    values = [c for c in counts if isinstance(c, int) and not isinstance(c, bool)]
    # 隣どうしの差のうち正の値だけを足す（再起動で回数が減っても負にならない）
    return sum(max(0, b - a) for a, b in zip(values, values[1:]))
