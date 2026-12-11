"""通常の起動と再起動の前に読む、実行中の行を持つレーンのラッパーの名前（#4044）。

名前は計画のサブコマンド `ndf lanes seats` が出す結果 JSON の `items` である。中継は計画の DB を自分では開かず
（`ndf.domains.relay` は `ndf.progress` を読み込まない）、登録簿の一覧を標準入力に渡して結果を読むだけである。
サブコマンドが無い・落ちた・読めないときは送出せず、読めなかった理由を返す。打って読むのは `subcommand.call` である。

子は `ndf.child_command.ndf_command` で今の Python から直接打つ（`bin/ndf` を通さない）。頼む側は依存を用意した環境で動いているので、
`bin/ndf` のマニフェストの読み取り・`uv sync`・`uv run` を 1 回の起動ごとに繰り返さない。子の標準出力は
`ndf.child_command.CHILD_ENCODING` に決まり、読む側も同じ文字コードで読む。標準入力へ渡す一覧は `json.dumps` の既定で ASCII だけになり、
子のロケールの文字コードによらず読める。
"""

from __future__ import annotations

import json
import subprocess
from typing import Any, NamedTuple, Optional

from ndf.child_command import ndf_command
from ndf.contracts import named_cap
from ndf.domains.relay import subcommand


class Seats(NamedTuple):
    """`names` はレーンのラッパーの名前（読めなければ None）、`note` は読めなかった理由。

    `legacy` は数えていないバージョン 1 の索引の計画の数。読めないか形が違えば None（`names` が None のときも None）。
    `unreadable` は読めなかった計画（`metrics.unreadable`。バージョン 1 の索引の計画を含む）。形が違えば None で、読めない計画が
    あるかも分からない（PR 5137 の r5-1）。
    `standby` は待機レーンの名前（項目の `standby` がコントラクトの理由 `named_cap.STANDBY_REASONS` のどれかの名前。#5151）。形が違う項目と
    未知の理由の項目は待機と読まない（稼働中に数え、多い側に倒れる）。
    """

    names: Optional[tuple[str, ...]]
    note: str
    legacy: Optional[int]
    unreadable: Optional[tuple[str, ...]] = ()
    standby: tuple[str, ...] = ()


def read(timeout: float, listed: list[dict[str, Any]], runner: Any = subprocess.run) -> Seats:
    """`ndf lanes seats` を 1 回打ち、名前・バージョン 1 の索引の計画の数・読めなかった計画・待機レーンの名前を読む。"""
    got = subcommand.call(ndf_command(), ["lanes", "seats"], timeout, runner, stdin=json.dumps(listed))
    if got.result is None:
        return Seats(None, got.note, None)
    items = got.result.get("items")
    if not isinstance(items, list):
        return Seats(None, "サブコマンド lanes seats の items が配列でない", None)
    named = [i for i in items if isinstance(i, dict) and isinstance(i.get("name"), str) and i["name"]]
    standby = tuple(i["name"] for i in named if i.get("standby") in named_cap.STANDBY_REASONS)
    count, unreadable = _read_metrics(got.result.get("metrics"))
    return Seats(tuple(i["name"] for i in named), "", count, unreadable, standby)


def _read_metrics(metrics: Any) -> tuple[Optional[int], Optional[tuple[str, ...]]]:
    """結果 JSON の `metrics` から `legacy` の数と `unreadable` の計画を取り出す。形が違う値は None にする。"""
    legacy = metrics.get("legacy") if isinstance(metrics, dict) else None
    count = legacy if isinstance(legacy, int) and not isinstance(legacy, bool) and legacy >= 0 else None
    raw = metrics.get("unreadable") if isinstance(metrics, dict) else None
    unreadable = tuple(str(p) for p in raw) if isinstance(raw, list) else None
    return count, unreadable
