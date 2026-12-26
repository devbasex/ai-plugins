"""健全さの見張り（#7198）の測り: 見るものの定義と設定を読み、`ndf supervisor --health` の子プロセスで 1 回ずつ測る。AI を呼ばない。

見るものは、定義 `contracts/workflow/queue/health/<ID>.json` と、測るモジュール `health_<ID の - を _ へ替えたもの>.py` の 1 組を置くと増える。
モジュールは `measure_health(asked) -> Optional[Reading]`（測る材料が無く、見張らないなら None。しきい値と比べる値がまだ無ければ、値が None の `Reading`）を持ち、定義の `fixes` が真なら、自分で直して行ったことの文を返す `fix_health(asked) -> str` も持つ。

しきい値を超え、自分で直せるものは、承認を求めずに直して測り直す。Issue の読み書きはせず、結果 JSON を標準出力の最後の 1 行に出す。
起票するかは、結果を読む計画の側（`watch_health`）が決める。
"""

from __future__ import annotations

import importlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, NamedTuple, Optional

from ndf import cli, contracts
from ndf.contracts import limits, result
from ndf.core import branch_strategy, json_pointer
from ndf.domains.queue import debt_run, release_run
from ndf.domains.run import destination

# 結果 JSON の tool と、計画がこの子プロセスを起動するオプション（`ndf supervisor --health`）
TOOL = cli.tool_of(f"{__package__}.cli")
OPTION = "--health"
# 結果の metrics のキーと、計画のリポジトリの項目
KEY = "health"
POLICY = "queue.health"
# 起動したプロセスの記録・標準出力・標準エラーのファイル（`ndf run` の記録の保存先の中）
STARTED, OUT, ERR = "health-run.json", "health-run.out", "health-run.err"
# 見るものの定義の保存先（コントラクトの保存先の下）と形
ITEMS = "workflow/queue/health"
ITEM_SCHEMA = contracts.schema_path("health-item")
# 設定の位置と、その形
SETTING = "/workflow/health"
SETTING_SCHEMA = branch_strategy.SCHEMA + "#/$defs/Health"

# 根拠に名前を並べるファイルの数の上限
NAMED = 20
# 内訳に並べて計画に残すファイルとディレクトリの数の上限
MOST_PARTS = 10


def health_interval() -> float:
    """前に測ってから次に測るまでの間隔の秒。"""
    return limits.value(POLICY, "interval")


class Reading(NamedTuple):
    """1 回測った結果。`value` が None なら、しきい値と比べず、内訳と根拠だけを残す。`evidence` は Issue に載せる根拠の行、`broken` は値がしきい値の中でも直す理由（無ければ None）、
    `parts` は値の内訳（名前 → 数。計画に残し、前の値と並べて根拠に載せる）。"""

    value: Optional[float]
    evidence: tuple[str, ...] = ()
    broken: Optional[str] = None
    parts: Mapping[str, float] = MappingProxyType({})


class Asked(NamedTuple):
    """測るモジュールへ渡すもの。`main` はメインディレクトリ、`file` は読む数字のファイル、`ratio` は数える境の割合
    （どちらも決めていなければ None）、
    `least` は数える境の値（使わない見るものでは 0）、`log` は計画に残した、この見るものの前の記録（古い順）。
    `target` が None なら目標が無く、`threshold` も None で、測った値を記録するだけにする。"""

    main: Path
    target: Optional[float]
    threshold: Optional[float]
    file: Optional[Path]
    ratio: Optional[float] = None
    least: float = 0
    log: Sequence[Mapping[str, Any]] = ()


@dataclass(frozen=True)
class Item:
    """見るもの 1 つの定義。項目の意味は `health-item.schema.json` にある。"""

    id: str
    what: str
    title: str
    unit: str
    target: Optional[float]
    guide: tuple[str, ...]
    threshold: Optional[float] = None
    enabled: bool = True
    file: Optional[str] = None
    ratio: Optional[float] = None
    least: float = 0
    settle_days: float = 0
    fixes: bool = False
    operation: bool = False


def named_lines(lines: Sequence[str]) -> tuple[str, ...]:
    """根拠に並べるファイルの行。上限を超えた分は数だけにする。"""
    more = len(lines) - NAMED
    return (*lines[:NAMED], *([f"ほか {more} 個"] if more > 0 else []))


def health_items() -> dict[str, Item]:
    """見るものの ID → 定義。形の誤りは `ContractError`。"""
    found = {}
    for path in sorted((contracts.contracts_dir() / ITEMS).glob("*.json")):
        raw = contracts.load_json(f"{ITEMS}/{path.name}")
        contracts.require_schema(raw, ITEM_SCHEMA, contracts.ContractError, path.name)
        found[path.stem] = Item(id=path.stem, **{**raw, "guide": tuple(raw["guide"])})
    return found


def asked_of(main: Path, item: Item, chosen: Mapping[str, Any], log: Sequence[Mapping[str, Any]] = ()) -> Optional[Asked]:
    """見るもの `item` に、リポジトリの設定 `chosen` を重ねた値。見ないなら None。目標だけを緩めたら、しきい値も目標まで緩める。
    目標の既定を持たない見るものは、設定に目標を書くまでしきい値も使わない。"""
    got = {"enabled": item.enabled, "target": item.target, "file": item.file, "ratio": item.ratio, "least": item.least, **chosen}
    if not got["enabled"]:
        return None
    target = None if got["target"] is None else float(got["target"])
    threshold: Optional[float]
    if target is None:
        threshold = None
    elif "threshold" in chosen:
        threshold = float(chosen["threshold"])
    else:
        threshold = target if item.threshold is None else max(target, item.threshold)
    return Asked(main, target, threshold, None if got["file"] is None else main / got["file"], got["ratio"], got["least"], log)


def _exceeds(reading: Reading, asked: Asked) -> bool:
    beyond = reading.value is not None and asked.threshold is not None and reading.value > asked.threshold
    return reading.broken is not None or beyond


def _measure_item(item: Item, asked: Asked) -> Optional[dict[str, Any]]:
    """見るもの 1 つを測り、しきい値を超えて自分で直せるなら直して測り直した行。`fixed` は直す前の値と行ったこと（直さなければ None）。
    測る材料が無ければ None。"""
    module = importlib.import_module(f"{__package__}.health_{item.id.replace('-', '_')}")
    reading, fixed = module.measure_health(asked), None
    if reading is None:
        return None
    if item.fixes and _exceeds(reading, asked):
        before = reading.value
        try:
            said = module.fix_health(asked)
        except Exception as exc:  # noqa: BLE001 外部コマンド: 直せなかった理由を根拠に載せ、計画の側が起票する
            said = f"自分で直せなかった: {type(exc).__name__}: {exc}"
        reading, fixed = module.measure_health(asked), {"before": before, "said": said}
    over = _exceeds(reading, asked)
    return {
        "value": reading.value,
        "evidence": list(reading.evidence),
        "parts": dict(reading.parts),
        "broken": reading.broken,
        "over": over,
        "fixed": fixed,
    }


def _measured_row(item: Item, asked: Asked) -> Optional[dict[str, Any]]:
    base = {"id": item.id, "bounds": [asked.target, asked.threshold]}
    try:
        got = _measure_item(item, asked)
        return None if got is None else {**base, **got, "error": None}
    except Exception as exc:  # noqa: BLE001 外部コマンド: 1 つを測れなくても、ほかの見るものは測る
        return {**base, "error": f"{type(exc).__name__}: {exc}"}


def _logs(entry: Optional[Mapping[str, Any]]) -> dict[str, Sequence[Mapping[str, Any]]]:
    """計画のリポジトリの項目 `entry` に残した、見るものの ID → 前の記録。"""
    kept = None if entry is None else entry.get(KEY)  # 前のバージョンの計画は項目を持たない
    return {} if kept is None else {name: one["log"] for name, one in kept["items"].items()}


def measure_all(main: Path, entry: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
    """設定で見ることにしたものをすべて測る。結果 JSON を返す。設定はベースブランチの先頭から、前の記録は計画の項目 `entry` から読む。"""
    try:
        setting = json_pointer.value_of(destination.project_at(main, debt_run.patrol_base(main).head), SETTING, {})
        contracts.require_schema(setting, SETTING_SCHEMA, contracts.ContractError, SETTING)
        chosen = setting["items"] if "items" in setting else {}
        items, logs = health_items(), _logs(entry)
        asked = {
            i.id: asked_of(main, i, chosen[i.id] if i.id in chosen else {}, logs[i.id] if i.id in logs else ()) for i in items.values()
        }
        most = setting["max_open"] if "max_open" in setting else int(limits.value(POLICY, "count"))
    except Exception as exc:  # noqa: BLE001 外部コマンド: 設定・git のどの失敗でも、理由を返して測り直しを待つ
        said = f"健全さを測れない: {type(exc).__name__}: {exc}"
        return result.stopped(TOOL, "precondition", said, metrics={KEY: _unmeasured(said)})
    seen = [_measured_row(items[name], one) for name, one in asked.items() if one is not None]
    rows = [row for row in seen if row is not None]
    unknown = sorted(set(chosen) - set(items))
    over = [r["id"] for r in rows if r["error"] is None and r["over"]]
    said = (
        f"{len(rows)} 件を測り、{'・'.join(over)} がしきい値を超えている" if over else f"{len(rows)} 件を測り、しきい値を超えたものは無い"
    )
    return result.result(TOOL, result.OK, said, metrics={KEY: {"rows": rows, "unknown": unknown, "max_open": most, "error": None}})


def _unmeasured(reason: str) -> dict[str, Any]:
    return {"rows": [], "unknown": [], "max_open": 0, "error": reason}


def measured_result(folder: Path) -> dict[str, Any]:
    """計画が読む、終わった測りの結果（metrics の `health`）。測れていなければ `error` に理由。"""
    try:
        return dict(json.loads(release_run.written_last(folder / OUT))["metrics"][KEY])
    except (ValueError, KeyError, TypeError):  # noqa: NDF401 落ちた測りは結果 JSON を出さない
        return _unmeasured(f"健全さの測りが結果を出さずに終わった: {release_run.written_last(folder / ERR) or '標準エラーも空'}")
