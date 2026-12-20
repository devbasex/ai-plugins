"""hook の計測（docs/ndf/detail/hooks.md の「決めたことと理由」）。

エントリポイントは起動ごとに `<状態の保存先>/hooks/<日付>.jsonl` へ 1 行を 1 回の追記（`O_APPEND`）で書く。書けなくても
判定は変えない。古い日のファイルを消すのは SessionStart のエントリポイントだけ（`prune`）で、ほかの事象ではディレクトリを
走査しない。注入のバックアップ・セッションの数え手・送信待ちの古いファイルも同じ時に消す（`prune_state`）。
`stats` は記録から事象・guard ごとの p50・p95・拒否と変更要求の数・注入の最大を返す。
"""

from __future__ import annotations

import json
import math
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

from ndf.domains.hooks import tables


def keep_days() -> float:
    """計測を残す日数（`hook.metrics-keep` の秒を日へ換算）。prune と stats の窓の既定。"""
    return float(tables.policy_value("hook.metrics-keep", "seconds")) / 86400


def new_record(path: str) -> dict[str, Any]:
    """計測の 1 行のテンプレート。`path` はエントリポイント（`entry`・`boot`）。"""
    return {"runtime": None, "event": None, "tool": None, "path": path, "guards": [], "verdict": "pass", "error": ""}


def state_dir_or_none() -> Optional[Path]:
    """計測を書く状態の保存先。plugin.json を読めなければ None（計測を書かない）。"""
    from ndf import identity

    try:
        return identity.load().state_dir
    except identity.IdentityError:  # noqa: NDF401 ファイル: plugin.json を読めなければ状態を書かずに通す
        return None


def metrics_dir(state_dir: Path) -> Path:
    return tables.hooks_dir(state_dir)


def _day_file(state_dir: Path, now: datetime) -> Path:
    return metrics_dir(state_dir) / f"{now.astimezone(timezone.utc).strftime('%Y-%m-%d')}.jsonl"


def write_line(state_dir: Path, record: dict[str, Any], now: Optional[datetime] = None) -> bool:
    """1 行を追記する。書けたら真。失敗は捨てる（判定を変えない）。"""
    at = now or datetime.now(timezone.utc)
    line = json.dumps({"at": at.isoformat(timespec="milliseconds"), **record}, ensure_ascii=False) + "\n"
    path = _day_file(state_dir, at)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    except OSError:  # noqa: NDF401 ファイル: 計測を書けなくても判定は変えない（IH9）
        return False
    try:
        os.write(fd, line.encode("utf-8"))
    except OSError:  # noqa: NDF401 ファイル: 計測を書けなくても判定は変えない（IH9）
        return False
    finally:
        os.close(fd)
    return True


def prune(state_dir: Path, days: float, now: Optional[datetime] = None) -> int:
    """`days` 日より古い日のファイルを消し、消した数を返す。SessionStart のエントリポイントだけが呼ぶ。"""
    removed = 0
    for path, old in _day_files(state_dir, days, now):
        if old:
            path.unlink(missing_ok=True)
            removed += 1
    return removed


# 状態の保存先のうち、SessionStart で古いファイルを消す保存先（注入のバックアップ・セッションの数え手・送信待ち・学習の設定の見張りの記録）と名前の形
_AGED = (("notes", "*.md"), ("sessions", "*.json"), ("outbox", "*/*.json"), ("training", "*.json"))


def prune_state(state_dir: Path, days: float, now: Optional[float] = None) -> int:
    """注入のバックアップ・セッションの数え手・送信待ち・学習の設定の見張りの記録のうち、`days` 日より前から更新の無いファイルを消し、消した数を返す。

    SessionStart のエントリポイントだけが呼ぶ。錠のファイル（`.` で始まる名前）は消さない。
    """
    cutoff = (time.time() if now is None else now) - days * 86400
    removed = 0
    for path in _aged_files(state_dir):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
                removed += 1
        except OSError:  # noqa: S112 ファイル: 別の起動が先に消した・読めないファイルは次の SessionStart で見る
            continue
    return removed


def _aged_files(state_dir: Path) -> Iterator[Path]:
    """`_AGED` の保存先ごとの、名前の形に合うファイル。"""
    for sub, pattern in _AGED:
        yield from sorted((tables.hooks_dir(state_dir) / sub).glob(pattern))


def _day_files(state_dir: Path, days: float, now: Optional[datetime]) -> Iterator[tuple[Path, bool]]:
    """日付の名前の計測のファイルと、`days` 日の窓の外か。日付の名前でないファイルは返さない。"""
    cutoff = (now or datetime.now(timezone.utc)).astimezone(timezone.utc) - timedelta(days=days)
    for path in sorted(metrics_dir(state_dir).glob("*.jsonl")):
        day = _day_of(path)
        if day is not None:
            yield path, day + timedelta(days=1) <= cutoff


def _day_of(path: Path) -> Optional[datetime]:
    try:
        return datetime.strptime(path.stem, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:  # noqa: NDF401 ファイル: 日付の名前でないファイルは計測の記録でない
        return None


def read_records(state_dir: Path, days: float, now: Optional[datetime] = None) -> list[dict[str, Any]]:
    """`days` 日の中の記録。壊れた行は飛ばす。"""
    records = []
    for path, old in _day_files(state_dir, days, now):
        if not old:
            records += [r for r in map(tables.json_object, path.read_text(encoding="utf-8").splitlines()) if r is not None]
    return records


def percentile(values: Iterable[float], q: float) -> Optional[float]:
    """最近傍の順位の百分位（q は 0〜100）。値が無ければ None。"""
    ordered = sorted(values)
    if not ordered:
        return None
    rank = max(1, math.ceil(q / 100 * len(ordered)))
    return ordered[rank - 1]


def stats(records: list[dict[str, Any]]) -> dict[str, Any]:
    """事象ごとと guard ごとの p50・p95（ミリ秒）・拒否と変更要求の数・注入の最大の字数。"""
    events: dict[str, list[dict[str, Any]]] = {}
    guards: dict[str, list[dict[str, Any]]] = {}
    for rec in records:
        events.setdefault(f"{rec.get('runtime')}:{rec.get('event')}", []).append(rec)
        for g in rec.get("guards") or ():  # noqa: NDF501 ファイル: guard を呼ばなかった行は空
            guards.setdefault(str(g.get("name")), []).append({"total_ms": g.get("ms"), "verdict": g.get("kind")})
    return {
        "events": {k: _summary(v, inject=True) for k, v in sorted(events.items())},
        "guards": {k: _summary(v, inject=False) for k, v in sorted(guards.items())},
    }


def _counted() -> dict[str, str]:
    """判定のうち数えるものと、stats の欄の名前。"""
    return {"deny": "denies", "pushback": "pushbacks", "limited": "limited"}


def _summary(rows: list[dict[str, Any]], inject: bool) -> dict[str, Any]:
    times = [float(r["total_ms"]) for r in rows if isinstance(r.get("total_ms"), (int, float))]
    out: dict[str, Any] = {"count": len(rows), "p50_ms": percentile(times, 50), "p95_ms": percentile(times, 95)}
    for kind, col in _counted().items():
        out[col] = sum(1 for r in rows if r.get("verdict") == kind)
    if inject:
        out["inject_max"] = max((int(r.get("inject_chars") or 0) for r in rows), default=0)  # noqa: NDF501 ファイル: 注入の無い行は 0
    return out
