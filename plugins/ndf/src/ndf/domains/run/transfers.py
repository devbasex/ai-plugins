"""渡した印（`ndf supervisor --transfer`。#7593）: 別のマシンの計画へ渡した Issue を、取り戻すまでこのマシンで流さない。

渡した印は `ndf run` の記録の保存先の `transfers.json` に、一緒に渡した Issue の組ごとに持つ。計画（`queue`）と `ndf run` の両方が読む。
受け取りは本文の章（`queue/transfer_section`）だけが持ち、ここには写さない。
受け取ったときに、ほかのマシンが終わらせるので保留した Issue は、終わらせるマシンを同じファイルの `kept` に持つ（#7732）。渡し返すと章が
書き換わり、人が自分で保留した Issue と見分けられなくなるためである。

- 順序: 渡す側は渡した印を書いてから、流している実行とロックを見る。`ndf run` はロックを取ってから、渡した印を見る（`claims.refuse_given`）。
  見た直後に渡されても、工程の前にロックを延ばせずに止まる（`keeping.keep_lock`）ので、渡した後に工程は始まらない
- 書き換えは `changing` の排他の中で行う。読むだけ（`group_by_issue`）は排他を取らない
"""

from __future__ import annotations

from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Optional

from ndf.core import durable_locks, places
from ndf.core.json_files import read_json, write_json

FILE, LOCK = "transfers.json", "transfers.lock"
KEPT = "kept"
# 組の状態: 流している実行が止まるのを待つ・渡し終えた
STOPPING, GIVEN = "stopping", "given"
# `--status` の項目の result
TRANSFERRED = "transferred"
WHY = "別のセッションへ渡した Issue なので流さない。元へ戻すなら ndf supervisor --take-back <番号>"


def read_groups(folder: Path) -> list[dict[str, Any]]:
    """渡した組（渡した順）。`lead`（章を書く Issue）・`issues`・`at`（渡すと決めた時刻）・`state`・`note`（伝えること）を持つ。"""
    found = read_json(folder / FILE)
    return [] if found is None else list(found["groups"])


def groups_at(main: str) -> list[dict[str, Any]]:
    """リポジトリ `main` の渡した組。保存先の無い（消えた）リポジトリでは空。"""
    try:
        return read_groups(places.resolve("ndf-run", Path(main)))
    except places.PlaceError:  # ファイル: 消えたリポジトリの記録は読めない
        return []


def group_by_issue(groups: Sequence[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """渡した印のある Issue → その組。"""
    return {number: group for group in groups for number in group["issues"]}


def given_reason(folder: Path, number: int) -> Optional[str]:
    """Issue `number` に渡した印があれば、流さない理由。"""
    return WHY if number in group_by_issue(read_groups(folder)) else None


@contextmanager
def changing(folder: Path) -> Iterator[None]:
    """渡す・渡し終える・取り戻すを 1 つずつにする排他。"""
    folder.mkdir(parents=True, exist_ok=True)
    with durable_locks.exclusive_lock(folder / LOCK):
        yield


def write_groups(folder: Path, groups: Sequence[dict[str, Any]]) -> None:
    """組を書く。Issue の残らない組は消す。`changing` の中で呼ぶ。"""
    write_json(folder / FILE, {"groups": [g for g in groups if g["issues"]], KEPT: _read_kept(folder)})


def _read_kept(folder: Path) -> dict[str, dict[str, str]]:
    found = read_json(folder / FILE)
    return found[KEPT] if found is not None and KEPT in found else {}  # 前の形のファイルには項目が無い


def kept_by(folder: Path, since: Mapping[int, str]) -> dict[int, str]:
    """ほかのマシンが終わらせるので保留した Issue → そのマシン。`since` は今の保留（番号 → 時刻）で、外した後に人が保留し直したものは含めない。"""
    return {int(n): row["machine"] for n, row in _read_kept(folder).items() if since.get(int(n)) == row["at"]}


def add_kept(folder: Path, machines: Mapping[int, str], since: Mapping[int, str]) -> None:
    """保留 `since` のうち、`machines`（番号 → 終わらせるマシン）の分を覚える。もう外れた保留の行は消す。`changing` の中で呼ぶ。"""
    rows = {**kept_by(folder, since), **machines}
    kept = {str(n): {"machine": machine, "at": since[n]} for n, machine in rows.items() if n in since}
    write_json(folder / FILE, {"groups": read_groups(folder), KEPT: kept})


def drop_issues(groups: Sequence[dict[str, Any]], numbers: Collection[int]) -> list[dict[str, Any]]:
    """`numbers` を外した組。"""
    return [{**g, "issues": [n for n in g["issues"] if n not in numbers]} for g in groups]
