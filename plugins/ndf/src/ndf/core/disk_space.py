"""空きの確認: 渡されたディレクトリのファイルシステムごとに、空きと空きの下限を求める（#5008）。

下限は設定 `.ndf/worktree.json` の `disk.free_floor_gib`（メインディレクトリから読む）、無ければ上限の設定
`worktree.disk-floor` の割合をファイルシステムの大きさに掛け、最小・最大に収めた値である。設定の値の形が違えば
`FloorInvalid` にし、既定の値へ置き換えない。空きを読めないディレクトリは止めずに `unreadable` へ並べる。
"""

from __future__ import annotations

import json
import math
import os
import shutil
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from ndf import contracts
from ndf.contracts import limits
from ndf.core import durable_locks, places

GIB = 2**30
SETTINGS_SCHEMA = "schemas/ndf-settings/worktree.schema.json"
# 設定のキーごとの値のスキーマ（`worktree_setting` の `schema_def` の候補）
SETTING_DEFS = {
    "disk": f"{SETTINGS_SCHEMA}#/$defs/disk",
    "uv_sync_args": f"{SETTINGS_SCHEMA}#/$defs/uv_sync_args",
}
# 下限の既定の割合・最小・最大を持つ上限の設定
FLOOR_POLICY = "worktree.disk-floor"
# ディレクトリの装置番号を読む（テストが差し替える）
_stat = os.stat


class FloorInvalid(Exception):
    """下限の設定（`.ndf/worktree.json`）を読めない・形が違う。"""


@dataclass(frozen=True)
class Reading:
    """1 つのファイルシステムの空きと下限（GiB）。`path` はそのファイルシステムで最初に渡されたディレクトリ。"""

    path: Path
    free_gib: float
    floor_gib: float

    @property
    def low(self) -> bool:
        return self.free_gib < self.floor_gib


@dataclass(frozen=True)
class Checked:
    """確かめた結果の全体。`unreadable` は読めなかったディレクトリと理由。"""

    readings: tuple[Reading, ...]
    unreadable: tuple[tuple[Path, str], ...]

    @property
    def low(self) -> tuple[Reading, ...]:
        return tuple(r for r in self.readings if r.low)


def worktree_setting(cwd: Path, keys: Sequence[str], schema_def: str) -> Optional[Any]:
    """`.ndf/worktree.json` の入れ子のキー `keys` の値。ファイルかキーが無ければ None。

    途中のキー `schema_def` の値を、スキーマの `$defs/<schema_def>` で確かめる。合わなければ `FloorInvalid`。
    文には破ったスキーマの場所と規則だけを載せ、入力の値と知らないキーは載せない（誤って貼った秘密を出さない）。
    """
    path = places.settings_path("worktree", cwd)
    if not path.is_file():
        return None
    node: Any = _read_setting(path)
    for i, key in enumerate(keys):
        if not isinstance(node, dict):
            raise FloorInvalid(f"設定 {path} の {'.'.join(keys[:i])} は JSON の object でない")
        if key not in node:
            return None
        node = node[key]
        if key == schema_def:
            errors = contracts.broken_rules(node, SETTING_DEFS[schema_def])
            if errors:
                where = ".".join(keys[: i + 1])
                raise FloorInvalid(f"設定 {path} の {where} の値が {SETTING_DEFS[schema_def]} の規則に合わない: {'; '.join(errors)}")
    return node


def _read_setting(path: Path) -> Any:
    """設定ファイルの値。読めなければ、ファイルの場所と誤りの種類だけを載せた `FloorInvalid`（キーの名前も値も載せない）。"""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise FloorInvalid(f"設定 {path} を読めない: {exc.strerror or type(exc).__name__}") from None
    except UnicodeDecodeError:
        raise FloorInvalid(f"設定 {path} を UTF-8 として読めない") from None
    try:
        return contracts.parse_json(text)
    except contracts.ContractError:
        # 本文は重複したキーの名前を含むので出さない
        raise FloorInvalid(f"設定 {path} に同じキーが 2 つある") from None
    except json.JSONDecodeError as exc:
        raise FloorInvalid(f"設定 {path} が JSON として壊れている: {exc.lineno} 行 {exc.colno} 列") from None


def configured_floor(cwd: Path) -> Optional[float]:
    """設定 `disk.free_floor_gib` の値（GiB）。無ければ None。0 は「確かめない」。

    JSON の読み手は `NaN`・`Infinity` を数として通し、スキーマの `minimum` でも弾けないので、有限でなければ `FloorInvalid`。
    """
    value = worktree_setting(cwd, ("disk", "free_floor_gib"), "disk")
    if value is None:
        return None
    floor = float(value)
    if not math.isfinite(floor):
        path = places.settings_path("worktree", cwd)
        raise FloorInvalid(f"設定 {path} の disk.free_floor_gib は 0 以上の有限の数で書く（NaN・Infinity は受けない）")
    return floor


def floor_gib(total_bytes: int, configured: Optional[float]) -> float:
    """下限の GiB。設定があればその値、無ければ大きさの割合を最小・最大に収めた値。"""
    if configured is not None:
        return configured
    share = total_bytes * limits.value(FLOOR_POLICY, "ratio") / GIB
    return max(limits.value(FLOOR_POLICY, "min_gib"), min(share, limits.value(FLOOR_POLICY, "max_gib")))


def device(path: Path) -> tuple[Path, int]:
    """在る最も近い親（自分を含む）と、その装置番号。根まで無ければ `FileNotFoundError`。"""
    current = path
    while True:
        try:
            return current, _stat(current).st_dev
        except FileNotFoundError:
            if current.parent == current:
                raise
            current = current.parent


def check(dirs: Sequence[Optional[Path]], cwd: Path) -> Checked:
    """ディレクトリをファイルシステムごとにまとめ、空きと下限を読む。None は読み飛ばす。

    設定の下限が 0 なら何も読まない。設定の形が違えば `FloorInvalid`（空きを読む前に止める）。
    """
    configured = configured_floor(cwd)
    if configured == 0:
        return Checked((), ())
    groups: dict[int, tuple[Path, Path]] = {}
    unreadable: list[tuple[Path, str]] = []
    for given in dirs:
        if given is None:
            continue
        try:
            existing, dev = device(given)
        except OSError as exc:
            unreadable.append((given, exc.strerror or str(exc)))
            continue
        groups.setdefault(dev, (given, existing))
    readings: list[Reading] = []
    for given, existing in groups.values():
        try:
            usage = shutil.disk_usage(existing)
        except OSError as exc:
            unreadable.append((given, exc.strerror or str(exc)))
            continue
        readings.append(Reading(given, usage.free / GIB, floor_gib(usage.total, configured)))
    return Checked(tuple(readings), tuple(unreadable))


def db_dir(cwd: Path, environ: Optional[Mapping[str, str]] = None) -> Optional[Path]:
    """ステートマシンの DB のファイルを置くディレクトリ。ローカルの SQLite でなければ None。

    規則は `progress.store.default_url` と同じで、どちらの場合も DB の実ファイルの親を返す。`NDF_PROGRESS_DB` が無ければ
    状態の保存先の `progress.sqlite` の実パス、あれば接続と同じ `durable_locks.sqlite_file` で解いた実パスである。
    接続が断る URL は None（DB に書く前に接続が止める）。保存先を求めるだけなので、前のバージョンの記録の移し替えは
    実行しない（移し替えは DB を開く側が実行する）。
    """
    env = os.environ if environ is None else environ
    given = env.get("NDF_PROGRESS_DB")
    if not given:
        db = places.resolve(places.STATE, cwd, env, migrate=False) / durable_locks.PROGRESS_DB
        return Path(os.path.realpath(db)).parent
    return url_dir(given)


def url_dir(url: str) -> Optional[Path]:
    """DB の URL `url` が指す SQLite の実ファイルの親。SQLite でない URL と接続が断る URL は None。

    URL を選ぶのは呼び出し元（今の環境から求める `db_dir`、計画に記録済みの URL を使うレーンの起動）である。
    """
    try:
        found = durable_locks.sqlite_file(url)
    except durable_locks.UrlRefused:  # noqa: NDF401 利用者の入力: 接続が同じ URL を DB に書く前に断るので、空きを確かめる先が無い
        return None
    return None if found is None else found.parent


def low_summary(low: Sequence[Reading], what: str) -> str:
    """止めた理由の文。下回ったファイルシステムごとに 1 文で、空きと下限を GiB の小数 1 桁で示す。"""
    return "。".join(f"{r.path} の空き {r.free_gib:.1f} GiB が下限 {r.floor_gib:.1f} GiB を下回ったので、{what}" for r in low)


def disk_items(checked: Checked) -> list[dict[str, Any]]:
    """結果の `items` の `kind: disk` の並び。"""
    return [
        {
            "kind": "disk",
            "name": str(r.path),
            "free_gib": round(r.free_gib, 1),
            "floor_gib": round(r.floor_gib, 1),
            "result": "low" if r.low else "ok",
        }
        for r in checked.readings
    ]
