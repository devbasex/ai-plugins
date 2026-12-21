"""ディスクの空きの確認（#5008）: 渡されたディレクトリのファイルシステムごとに空きと下限を読む。

worktree の作成と行を始めるレーンの起動の前に、worktree の保存先とステートマシンの DB の保存先を確かめ、空きが下限を
下回っていれば新しい作業を止める（満杯になってから AI の作業と DB の書き込みが失敗するのを避ける）。

- 下限は設定のキー `worktree.disk.free_floor_gib`（所有PC・メインディレクトリの `.ndf/worktree.json` のうち大きい値。#6247）。
  どこにも無ければファイルシステムの大きさに上限の設定
  `worktree.disk-floor` の `ratio` を掛け、`min_gib` 以上・`max_gib` 以下に収めた値。0 は確かめない
- 設定の形が違えば `FloorInvalid` で止める。既定の値に置き換えて進めない
- 読めないディレクトリ（無く、在る親も読めない・権限が無い）は `unreadable` に理由と並べ、呼び手は警告にして進める
- nd ランタイムが PC 本体の空きを環境変数 `NDF_HOST_DISK_FILE` のファイルで渡していれば、ファイルシステムごとの空きを
  PC 本体の空きと比べて小さい方にする（Docker Desktop ではコンテナから見える空きが仮想ディスクの空きで、PC 本体の不足が見えない。#6751）。
  渡されていなければ今までどおりコンテナから見える空きで判断し、読めなければその理由を `host_note` に残して同じく進める
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from shutil import disk_usage
from typing import Any, Optional

from ndf import contracts, identity
from ndf.contracts import limits
from ndf.core import places, settings

GIB = 2**30
# 設定の値を確かめるスキーマの定義の並び（後ろへ定義の名前を足す）
SETTINGS_DEFS = "schemas/ndf-settings/worktree.schema.json#/$defs/"
FLOOR_LIMITS = "worktree.disk-floor"
FLOOR_KEY = "worktree.disk.free_floor_gib"
# nd ランタイムが PC 本体の空きを書くファイル（環境変数のキー host-disk）の、空きのバイト数の項目
HOST_FREE = "free_bytes"


class FloorInvalid(Exception):
    """`.ndf/worktree.json` を読めない・下限などの設定の形が違う。"""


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
    """確かめた結果の全体。`unreadable` は読めなかった（ディレクトリ, 理由）。"""

    readings: tuple[Reading, ...] = ()
    unreadable: tuple[tuple[Path, str], ...] = ()
    host_note: Optional[str] = None  # PC 本体の空きを渡されたが読めなかった理由

    @property
    def low(self) -> tuple[Reading, ...]:
        return tuple(r for r in self.readings if r.low)


def worktree_setting(cwd: Path, keys: Sequence[str], schema_def: str) -> Optional[Any]:
    """`.ndf/worktree.json` の入れ子のキー `keys` の値を、スキーマの `$defs/<schema_def>` で確かめて返す。

    ファイルかキーが無ければ None。読めない・JSON でない・形が違えば `FloorInvalid`。"""
    path = places.settings_path("worktree", cwd)
    if not path.is_file():
        return None
    try:
        value: Any = contracts.read_json(path)
    except contracts.ContractError as exc:
        raise FloorInvalid(f"{path} を読めない: {exc}") from None
    for depth, key in enumerate(keys):
        if not isinstance(value, dict):
            raise FloorInvalid(f"{path} の {'.'.join(keys[:depth]) or '最上位'} がオブジェクトでない")
        if key not in value:
            return None
        value = value[key]
    errs = contracts.schema_errors(value, f"{SETTINGS_DEFS}{schema_def}")
    if errs:
        raise FloorInvalid(f"{path} の {'.'.join(keys)} が正しくない: {'; '.join(errs)}")
    return value


def configured_floor(cwd: Path) -> Optional[float]:
    """設定のキー `worktree.disk.free_floor_gib` の値（どこにも書いていなければ None）。読めない・形が違えば `FloorInvalid`。"""
    try:
        got = settings.opened_from(cwd, os.environ).resolve(FLOOR_KEY)
    except settings.SettingsError as exc:
        raise FloorInvalid(str(exc)) from None
    return None if got.scope == settings.DEFAULT else float(got.value)


def floor_gib(total_bytes: int, configured: Optional[float]) -> float:
    """下限の GiB。設定があればその値、無ければ大きさの割合を最小・最大に収めた値。"""
    if configured is not None:
        return configured
    ratio = limits.value(FLOOR_LIMITS, "ratio")
    low, high = limits.value(FLOOR_LIMITS, "min_gib"), limits.value(FLOOR_LIMITS, "max_gib")
    return max(low, min(total_bytes * ratio / GIB, high))


def existing_parent(path: Path) -> Path:
    """在る最も近い親（自分を含む）。根まで上っても無ければ根。"""
    here = path
    while not here.exists() and here.parent != here:
        here = here.parent
    return here


def host_free(environ: Optional[Mapping[str, str]] = None) -> tuple[Optional[int], Optional[str]]:
    """nd ランタイムが渡した PC 本体の空き（バイト）と、読めなかった理由。渡されていなければ (None, None)。"""
    env = os.environ if environ is None else environ
    name = env.get(identity.env_name("host-disk"))
    if not name:
        return None, None
    try:
        value = json.loads(Path(name).read_text(encoding="utf-8")).get(HOST_FREE)
    except (OSError, ValueError, AttributeError) as exc:
        return None, f"PC 本体の空きのファイル {name} を読めない（{exc}）"
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None, f"PC 本体の空きのファイル {name} の {HOST_FREE} が 0 以上の整数でない"
    return value, None


def check(dirs: Sequence[Optional[Path]], cwd: Path, environ: Optional[Mapping[str, str]] = None) -> Checked:
    """ディレクトリをファイルシステムごとにまとめ、空きと下限を読む。None は読み飛ばす。設定の下限が 0 なら何も読まない。
    PC 本体の空きを渡されていれば、それぞれの空きを PC 本体の空きと比べて小さい方にする。"""
    configured = configured_floor(cwd)
    if configured == 0:
        return Checked()
    host, host_note = host_free(environ)
    readings: list[Reading] = []
    unreadable: list[tuple[Path, str]] = []
    seen: set[int] = set()
    for given in dirs:
        if given is None:
            continue
        try:
            dev = os.stat(existing_parent(given)).st_dev
            if dev in seen:
                continue
            usage = disk_usage(existing_parent(given))
        except OSError as exc:
            unreadable.append((given, str(exc)))
            continue
        seen.add(dev)
        free = usage.free if host is None else min(usage.free, host)
        readings.append(Reading(given, free / GIB, floor_gib(usage.total, configured)))
    return Checked(tuple(readings), tuple(unreadable), host_note)


def stop_reason(low: Sequence[Reading], what: str) -> str:
    """止めた理由の文（下回ったファイルシステムごとに 1 文。GiB の小数 1 桁）。"""
    return " ".join(f"{r.path} の空き {r.free_gib:.1f} GiB が下限 {r.floor_gib:.1f} GiB を下回ったので、{what}。" for r in low)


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


def unreadable_lines(checked: Checked) -> list[str]:
    """読めなかったディレクトリと PC 本体の空きの警告の文。"""
    host = [f"{checked.host_note}。コンテナから見える空きだけで確かめる"] if checked.host_note else []
    return [f"ディスクの空きを読めない（{path}: {why}）。確かめずに進める" for path, why in checked.unreadable] + host
