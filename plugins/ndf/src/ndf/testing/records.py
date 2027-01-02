"""テストのスロットの記録（#2711）。検査 1 本の終わりに `events.jsonl` へ 1 行を足し、期間で集計する。

スロットのロックには依存しない（`slots` がこのモジュールを使い、逆向きの読み込みは無い）。
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

from ndf import slot_pool
from ndf.contracts import limits

# 記録を残す日数と行数、記録と停止の時刻のロックを待つ上限の方針（contracts/limits/）
KEEP_DAYS = "test-slots.keep-days"
KEEP_ROWS = "test-slots.keep-rows"
RECORD_LOCK = "test-slots.record-lock"
SECONDS_PER_DAY = 86400
# 割り当ての割合の合計を 1 と比べるときの、計算の誤差の幅
_ROUNDING = 1e-9

EVENTS_FILE = "events.jsonl"

# 記録の行の結果
FINISHED = "finished"
GAVE_UP = "gave_up"
MEMORY_STOPPED = "memory_stopped"
INTERRUPTED = "interrupted"
# 軽いテストの行の種類（#7784）。前のバージョンが書いた行は、待たずに流したもので、結果が not_queued である
LIGHT = "light"
# 行の種類 → スロットの種類。ほかはどれも重いテストとして数える
_SLOT_KINDS = {LIGHT: slot_pool.LIGHT_KIND, slot_pool.LINT_KIND: slot_pool.LINT_KIND}
# 流した suite の名前・そのときの割り当ての上限の項目（#8210）
SUITES_KEY, LIMIT_KEY = "suites", "limit"


def slot_kind(kind: object) -> str:
    """検査の種類 `kind` の、スロットの種類（重いテスト・軽いテスト・静的解析）。"""
    return _SLOT_KINDS[kind] if isinstance(kind, str) and kind in _SLOT_KINDS else slot_pool.TEST_KIND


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


def report(directory: Path, since_seconds: float, now: float | None = None, current_oom: int | None = None) -> dict[str, object]:
    """期間の中で待った・止めた・諦めた回数と秒、軽いテストの数、OOM Killer の回数の増分を返す。`runs` は軽いテストを除いた本数。

    `kinds` と `suites` は、種類ごと・suite の名前ごとの、本数・使った CPU の秒・待った秒（#8210）。`full_ratio` は割り当てが上限に
    達していた時間、`waiting_ratio` は空きを待つ検査があった時間の、期間に対する割合である。
    """
    now = time.time() if now is None else now
    rows = _rows_since(directory, since_seconds, now)
    light = sum(1 for row in rows if row.get("kind") == LIGHT)
    waited = [_waited_seconds(row) for row in rows]
    return {
        "runs": len(rows) - light,
        "light_runs": light,
        "waited_runs": sum(1 for w in waited if w > 0),
        "waited_seconds": round(sum(waited), 1),
        "memory_stopped": sum(1 for row in rows if row.get("result") == MEMORY_STOPPED),
        "gave_up": sum(1 for row in rows if row.get("result") == GAVE_UP),
        "oom_kill_increase": _oom_increase([row.get("oom_kill") for row in rows] + [current_oom]),
        "kinds": _group_totals(rows, "kind", lambda row: [slot_kind(row.get("kind"))]),
        "suites": _group_totals(rows, "suite", _suites_of),
        "full_ratio": _time_share([span for row in rows if (span := _running_span(row))], now - since_seconds, now),
        "waiting_ratio": _time_share([span for row in rows if (span := _waiting_span(row))], now - since_seconds, now),
    }


def _suites_of(row: Mapping[str, object]) -> list[str]:
    names = row.get(SUITES_KEY)
    return [name for name in names if isinstance(name, str)] if isinstance(names, list) else []


def _group_totals(
    rows: Sequence[Mapping[str, object]], label: str, names_of: Callable[[Mapping[str, object]], list[str]]
) -> list[dict[str, object]]:
    """`names_of` の名前ごとの集計（名前の順）。1 本に名前がいくつもあれば、それぞれに数える。CPU を測れなかった本数を `unmeasured_runs` に分ける。"""
    groups: dict[str, list[Mapping[str, object]]] = {}
    for row in rows:
        for name in names_of(row):
            groups.setdefault(name, []).append(row)
    return [{label: name, **_total(groups[name])} for name in sorted(groups)]


def _total(rows: Sequence[Mapping[str, object]]) -> dict[str, object]:
    measured = [seconds for row in rows if (seconds := _number(row, "cpu_seconds")) is not None]
    return {
        "runs": len(rows),
        "cpu_seconds": round(sum(measured), 1),
        "unmeasured_runs": len(rows) - len(measured),
        "waited_seconds": round(sum(map(_waited_seconds, rows)), 1),
    }


def _number(row: Mapping[str, object], key: str) -> float | None:
    """記録の行の数の項目。無いか、数でなければ None。"""
    value = row.get(key)
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


class _Span(NamedTuple):
    """始まりと終わりの時刻と、その間の重み。同時にある重みの合計が 1 以上の時間を数える。"""

    start: float
    end: float
    weight: float


def _running_span(row: Mapping[str, object]) -> _Span | None:
    """検査が流れていた間。重みは、割り当ての上限に対する割り当て。前のバージョンが書いた、項目の無い行は None。"""
    start, ran = _number(row, "started_at"), _number(row, "ran_seconds")
    cpus, limit = _number(row, "cpus"), _number(row, LIMIT_KEY)
    if start is None or ran is None or cpus is None or not limit:
        return None
    return _Span(start, start + ran, cpus / limit)


def _waiting_span(row: Mapping[str, object]) -> _Span | None:
    """検査が空きを待っていた間。待った後に流れなければ、行の時刻を待ちの終わりとする。"""
    started = _number(row, "started_at")
    end = _parse_iso(row.get("at")) if started is None else started
    waited = _waited_seconds(row)
    return None if end is None or waited <= 0 else _Span(end - waited, end, 1.0)


def _time_share(spans: Sequence[_Span], start: float, end: float) -> float:
    """`start` から `end` までのうち、重なる重みの合計が 1 以上だった時間の割合。重なった時間は 1 回だけ数える。"""
    edges = sorted(
        (min(max(at, start), end), change)
        for one in spans
        if one.end > one.start
        for at, change in ((one.start, one.weight), (one.end, -one.weight))
    )
    total = held = 0.0
    for (at, change), (following, _) in zip(edges, edges[1:]):
        held += change
        if held >= 1 - _ROUNDING:
            total += following - at
    return round(total / (end - start), 3)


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
