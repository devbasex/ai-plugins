"""通常の起動と再起動の前に読む、実行中の行を持つレーンのラッパーの名前（#4044）。

名前は計画のサブコマンド `ndf lanes seats` が出す結果 JSON の `items` である。中継は計画の DB を自分では開かず
（`ndf.domains.relay` は `ndf.progress` を読み込まない）、登録簿の一覧を標準入力に渡して結果を読むだけである。
サブコマンドが無い・落ちた・読めないときは送出せず、読めなかった理由を返す。打って読むのは `subcommand.call` である。
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.domains.relay import subcommand


class Seats(NamedTuple):
    """`names` はレーンのラッパーの名前（読めなければ None）、`note` は読めなかった理由。

    `legacy` は数えていないバージョン 1 の索引の計画の数。読めないか形が違えば None（`names` が None のときも None）。
    """

    names: Optional[tuple[str, ...]]
    note: str
    legacy: Optional[int]


def read(plugin_root: Path, timeout: float, listed: list[dict[str, Any]], runner: Any = subprocess.run) -> Seats:
    """`ndf lanes seats` を 1 回打ち、名前とバージョン 1 の索引の計画の数を読む。"""
    got = subcommand.call(plugin_root, ["lanes", "seats"], timeout, runner, stdin=json.dumps(listed))
    if got.result is None:
        return Seats(None, got.note, None)
    items = got.result.get("items")
    if not isinstance(items, list):
        return Seats(None, "サブコマンド lanes seats の items が配列でない", None)
    names = tuple(i["name"] for i in items if isinstance(i, dict) and isinstance(i.get("name"), str) and i["name"])
    metrics = got.result.get("metrics")
    legacy = metrics.get("legacy") if isinstance(metrics, dict) else None
    count = legacy if isinstance(legacy, int) and not isinstance(legacy, bool) and legacy >= 0 else None
    return Seats(names, "", count)
