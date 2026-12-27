"""健全さの見張り（#7198）の測り: 見るものの定義と設定を読み、`ndf supervisor --health` の子プロセスで 1 回ずつ測る。測るのに AI を呼ばない。

見るものは、定義 `contracts/workflow/queue/health/<ID>.json` と、測るモジュール `health_<ID の - を _ へ替えたもの>.py` の 1 組を置くと増える。
モジュールは `measure_health(asked) -> Optional[Reading]`（測る材料が無く、見張らないなら None。しきい値と比べる値がまだ無ければ、値が None の `Reading`）を持ち、定義の `fixes` が真なら、自分で直して行ったことの文を返す `fix_health(asked) -> str` も持つ（AI を呼んで直すなら、使用量を添えた `Fixed` を返す）。

しきい値を超え、自分で直せるものは、承認を求めずに直して測り直す。Issue の読み書きはせず、結果 JSON を標準出力の最後の 1 行に出す。
起票するかは、結果を読む計画の側（`watch_health`）が決める。

1 つの見るものを、使った先ごとのように分けて起票するときは、`Reading` の代わりに `Split`（分けた行と、`--status` に出す表）を返す（#7275）。
見るものごとに測る間隔を持ち（設定 `every_hours`。既定は 1 日 1 回）、間隔のたったものだけを測る（`due_items`）。
"""

from __future__ import annotations

import importlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, NamedTuple, Optional, Union

from ndf import cli, contracts
from ndf.adapters import git
from ndf.contracts import limits, result
from ndf.core import branch_strategy, json_files, json_pointer
from ndf.domains.queue import debt_run, elapsed, release_run
from ndf.domains.run import destination
from ndf.domains.run.spend import Spend

# 結果 JSON の tool と、計画がこの子プロセスを起動するオプション（`ndf supervisor --health`）
TOOL = cli.tool_of(f"{__package__}.cli")
OPTION = "--health"
# 結果の metrics のキーと、計画のリポジトリの項目
KEY = "health"
# 計画のリポジトリの項目 `health` の、見るものごとの最後に測った時刻（結果の metrics では、測った見るものの ID）と、見るものごとの `--status` に出す表
LOOKED, TABLES = "looked", "tables"
POLICY = "queue.health"
# 起動したプロセスの記録・標準出力・標準エラーのファイル（`ndf run` の記録の保存先の中）
STARTED, OUT, ERR = "health-run.json", "health-run.out", "health-run.err"
# 測るものを計画が決めたときの入力のファイル（`ndf run` の記録の保存先の中）
IN = "health-run.in.json"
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


def on_one_line(text: str) -> str:
    """改行と続く空白を 1 つの空白にした文（根拠と本文の 1 行に載せる）。"""
    return " ".join(text.split())


class Reading(NamedTuple):
    """1 回測った結果。`value` が None なら、しきい値と比べず、内訳と根拠だけを残す。`evidence` は Issue に載せる根拠の行、`broken` は値がしきい値の中でも直す理由（無ければ None）、
    `parts` は値の内訳（名前 → 数。計画に残し、前の値と並べて根拠に載せる）。`note` は `--status` の値の後に出す文。"""

    value: Optional[float]
    evidence: tuple[str, ...] = ()
    broken: Optional[str] = None
    parts: Mapping[str, float] = MappingProxyType({})
    note: Optional[str] = None


class Fixed(NamedTuple):
    """AI を呼んで直した結果。`said` は行ったことの文、`spent` は AI の使用量（呼ばなければ None）。"""

    said: str
    spent: Optional[Spend] = None


class Part(NamedTuple):
    """見るものを分けた 1 行。`id` は見るものの中で行を見分ける名前、`label` は Issue の題に添える名前。
    `bounds`（目標としきい値）と `unit` は、行ごとに違う見るものだけが持つ（無ければ見るもののもの）。`names` は Issue に書かない資源の名前。
    `base` は、値が増え方のときに比べた元の量（起票したら計画に残し、`Asked.tracked` で次の測りへ渡す。Issue には書かない）。
    `ages` は、時間がたつだけで値が増えるときのフラグ（値の増加を悪化とみなさない）。`until_within` は、しきい値の中に戻るまで良くなったとみなさないフラグ。"""

    id: str
    label: str
    reading: Reading
    bounds: Optional[tuple[float, float]] = None
    unit: Optional[str] = None
    names: tuple[str, ...] = ()
    base: Optional[float] = None
    ages: bool = False
    until_within: bool = False


class Split(NamedTuple):
    """分けて測った結果。`table` は `--status` に出す表の行で、起票しない相手も含む。"""

    parts: tuple[Part, ...]
    table: tuple[Mapping[str, Any], ...] = ()


class Asked(NamedTuple):
    """測るモジュールへ渡すもの。`main` はメインディレクトリ、`file` は読む数字のファイル、`ratio` は数える境の割合
    （どちらも決めていなければ None）、
    `least` は数える境の値（使わない見るものでは 0）、`log` は計画に残した、この見るものの前の記録（古い順）。
    `target` が None なら目標が無く、`threshold` も None で、測った値を記録するだけにする。
    `command` と `expected` は設定に書いた測り方のコマンドと見込みの値、`tracked` は続きを見ている行（起票した Issue があるか、
    閉じても良くならなかったもの）の `Part.id` → 起票したときの `Part.base`（Issue が無いか、量を持たない行は None）。"""

    main: Path
    target: Optional[float]
    threshold: Optional[float]
    file: Optional[Path]
    ratio: Optional[float] = None
    least: float = 0
    log: Sequence[Mapping[str, Any]] = ()
    command: Optional[Sequence[str]] = None
    expected: Mapping[str, float] = MappingProxyType({})
    tracked: Mapping[str, Optional[float]] = MappingProxyType({})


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
    every_hours: Optional[float] = None
    cost: bool = False
    advice: bool = False
    status_only: bool = False

    @property
    def module(self) -> str:
        """測るモジュールの名前。"""
        return f"{__package__}.health_{self.id.replace('-', '_')}"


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
    got = {"enabled": item.enabled, "target": item.target, "file": item.file, "ratio": item.ratio, "least": item.least}
    got |= {"command": None, "expected": {}, **chosen}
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
    file = None if got["file"] is None else main / got["file"]
    return Asked(main, target, threshold, file, got["ratio"], got["least"], log, got["command"], got["expected"])


def _exceeds(reading: Reading, asked: Asked) -> bool:
    beyond = reading.value is not None and asked.threshold is not None and reading.value > asked.threshold
    return reading.broken is not None or beyond


def _row_values(reading: Reading, asked: Asked, fixed: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """測った結果の、行に書く値。`fixed` は直す前の値と行ったこと（直さなければ None）。"""
    return {
        "value": reading.value,
        "evidence": list(reading.evidence),
        "parts": dict(reading.parts),
        "broken": reading.broken,
        "note": reading.note,
        "over": _exceeds(reading, asked),
        "fixed": fixed,
        "error": None,
    }


def _measure_item(item: Item, asked: Asked) -> Union[None, dict[str, Any], Split]:
    """見るもの 1 つを測り、しきい値を超えて自分で直せるなら直して測り直した値。分けて測るものは `Split` のまま返す。測る材料が無ければ None。"""
    module = importlib.import_module(item.module)
    reading, fixed = module.measure_health(asked), None
    if reading is None or isinstance(reading, Split):
        return reading
    if item.fixes and _exceeds(reading, asked):
        before, usage = reading.value, None
        try:
            said = module.fix_health(asked)
            if isinstance(said, Fixed):
                said, usage = said.said, None if said.spent is None else said.spent.fields()
        except Exception as exc:  # noqa: BLE001 外部コマンド: 直せなかった理由を根拠に載せ、計画の側が起票する
            said = f"自分で直せなかった: {type(exc).__name__}: {exc}"
        reading, fixed = module.measure_health(asked), {"before": before, "said": said, "usage": usage}
    return _row_values(reading, asked, fixed)


def _measured_rows(item: Item, asked: Asked) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """見るもの 1 つの行と、`--status` に出す表の行。"""
    base = {"id": item.id, "item": item.id, "label": None, "bounds": [asked.target, asked.threshold]}
    try:
        got = _measure_item(item, asked)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 1 つを測れなくても、ほかの見るものは測る
        return [{**base, "error": f"{type(exc).__name__}: {exc}"}], []
    if isinstance(got, Split):
        return [_part_row(base, p, asked) for p in got.parts], [dict(row) for row in got.table]
    return ([] if got is None else [{**base, **got}]), []


def _part_row(base: Mapping[str, Any], part: Part, asked: Asked) -> dict[str, Any]:
    """分けて測った 1 行。目標・しきい値を行が持てば、それと比べる。"""
    if part.bounds is not None:
        asked = asked._replace(target=part.bounds[0], threshold=part.bounds[1])
    own = {"id": f"{base['id']}/{part.id}", "label": part.label, "bounds": [asked.target, asked.threshold]}
    marks = {"base": part.base, "ages": part.ages, "until_within": part.until_within}
    return {**base, **own, "unit": part.unit, "names": list(part.names), **marks, **_row_values(part.reading, asked)}


def _tracked_parts(entry: Optional[Mapping[str, Any]], name: str) -> dict[str, Optional[float]]:
    """見るもの `name` を分けた行のうち、計画の項目 `entry` で続きを見ているもの（`Asked.tracked` の形）。"""
    kept = None if entry is None else entry.get(KEY)  # 前のバージョンの計画は項目を持たない
    items = {} if kept is None else kept["items"]
    return {
        row.removeprefix(f"{name}/"): one["base"] if "base" in one else None  # 前のバージョンの記録は持たない
        for row, one in items.items()
        if row.startswith(f"{name}/") and (one["issue"] is not None or one["unhelped"] is not None)
    }


def _logs(entry: Optional[Mapping[str, Any]]) -> dict[str, Sequence[Mapping[str, Any]]]:
    """計画のリポジトリの項目 `entry` に残した、見るものの ID → 前の記録。"""
    kept = None if entry is None else entry.get(KEY)  # 前のバージョンの計画は項目を持たない
    return {} if kept is None else {name: one["log"] for name, one in kept["items"].items()}


def _chosen_items(raw: Any) -> Mapping[str, Mapping[str, Any]]:
    """設定 `workflow.health` に書いた、見るものの ID → 設定。形の誤りは `ContractError`。"""
    contracts.require_schema(raw, SETTING_SCHEMA, contracts.ContractError, SETTING)
    return raw["items"] if "items" in raw else {}


def _measure_every(items: Mapping[str, Item], chosen: Mapping[str, Mapping[str, Any]]) -> dict[str, float]:
    """見ることにしたものの ID → 測る間隔の秒。"""
    out = {}
    for item in items.values():
        got = {"enabled": item.enabled, "every_hours": item.every_hours, **(chosen[item.id] if item.id in chosen else {})}
        if got["enabled"]:
            out[item.id] = health_interval() if got["every_hours"] is None else got["every_hours"] * 3600
    return out


def _base_chosen(main: Path) -> Mapping[str, Mapping[str, Any]]:
    """取得してあるベースブランチの先頭の設定に書いた、見るものの ID → 設定。"""
    repo_git = git.Git(main)
    remote = repo_git.remote()
    raw = json_pointer.value_of(destination.project_at(main, f"{remote}/{destination.main_base(main, repo_git, remote)}"), SETTING, {})
    return _chosen_items(raw)


def base_intervals(main: Path) -> dict[str, float]:
    """見ることにしたものの ID → 測る間隔の秒。設定は、取得してあるベースブランチの先頭から読む。"""
    return _measure_every(health_items(), _base_chosen(main))


def own_intervals(main: Path) -> dict[str, float]:
    """自分の間隔（`every_hours`）を持つ見るものの ID → 測る間隔の秒。"""
    items = health_items()
    own = {
        **{item.id: item.every_hours for item in items.values()},
        **{name: one["every_hours"] for name, one in _base_chosen(main).items() if name in items and "every_hours" in one},
    }
    return {name: hours * 3600 for name, hours in own.items() if hours is not None}


def write_due(folder: Path, due: Optional[Sequence[str]]) -> None:
    """起動する測りに、測るもの `due` を渡す。None なら、間隔のたったものを測りの側で決めさせる。"""
    json_files.write_json(folder / IN, {"due": due})


def _told_due(folder: Path) -> Optional[list[str]]:
    told = json_files.read_json(folder / IN)
    return None if told is None else told["due"]


def due_items(kept: Optional[Mapping[str, Any]], every: Mapping[str, float]) -> list[str]:
    """前に測ってから間隔のたった見るもの。`kept` は計画のリポジトリの項目 `health`（無ければすべて測る）。

    見るものごとの時刻（`looked`）を持たない前のバージョンの項目は、全体を測った時刻を使う。"""
    if kept is None:
        return list(every)
    looked = kept[LOOKED] if LOOKED in kept else {}
    whole = kept["at"] if not looked and kept["error"] is None else None
    return [
        name for name, seconds in every.items() if not elapsed.looked_lately({"at": looked[name] if name in looked else whole}, seconds)
    ]


class _MeasurePlan(NamedTuple):
    """1 回の測りで測るもの。`asked` は測るものの ID → 渡すもの（見ないものは None）、`unknown` は設定にあって定義に無い ID、`max_open` は開いておく Issue の件数の上限。"""

    items: Mapping[str, Item]
    asked: Mapping[str, Optional[Asked]]
    unknown: list[str]
    max_open: int


def _measure_plan(main: Path, entry: Optional[Mapping[str, Any]]) -> _MeasurePlan:
    """ベースブランチの先頭の設定と、計画の項目 `entry` の前の記録から決めた、測るもの。設定・git の失敗は投げる。"""
    setting = json_pointer.value_of(destination.project_at(main, debt_run.patrol_base(main).head), SETTING, {})
    chosen, items, logs = _chosen_items(setting), health_items(), _logs(entry)
    every, told = _measure_every(items, chosen), _told_due(debt_run.patrol_folder(main))
    due = due_items(None if entry is None else entry.get(KEY), every) if told is None else [name for name in told if name in every]
    asked = {name: asked_of(main, items[name], chosen[name] if name in chosen else {}, logs[name] if name in logs else ()) for name in due}
    most = setting["max_open"] if "max_open" in setting else int(limits.value(POLICY, "count"))
    return _MeasurePlan(items, asked, sorted(set(chosen) - set(items)), most)


def _over_sentence(rows: Sequence[Mapping[str, Any]]) -> str:
    """測った行の数と、しきい値を超えた行の ID を言う 1 文。"""
    over = [r["id"] for r in rows if r["error"] is None and r["over"]]
    return f"{len(rows)} 件を測り、" + (f"{'・'.join(over)} がしきい値を超えている" if over else "しきい値を超えたものは無い")


def measure_all(main: Path, entry: Optional[Mapping[str, Any]] = None) -> dict[str, Any]:
    """設定で見ることにしたもののうち、間隔のたったものか、計画が決めたもの（`write_due`）を測る。結果 JSON を返す。設定はベースブランチの先頭から、前の記録は計画の項目 `entry` から読む。"""
    try:
        plan = _measure_plan(main, entry)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 設定・git のどの失敗でも、理由を返して測り直しを待つ
        said = f"健全さを測れない: {type(exc).__name__}: {exc}"
        return result.stopped(TOOL, "precondition", said, metrics={KEY: _unmeasured(said)})
    seen = {
        name: _measured_rows(plan.items[name], one._replace(tracked=_tracked_parts(entry, name)))
        for name, one in plan.asked.items()
        if one is not None
    }
    rows = [row for found, _table in seen.values() for row in found]
    tables = {name: table for name, (_rows, table) in seen.items() if table}
    metrics = {"rows": rows, "unknown": plan.unknown, "max_open": plan.max_open, "error": None, LOOKED: list(seen), TABLES: tables}
    return result.result(TOOL, result.OK, _over_sentence(rows), metrics={KEY: metrics})


def _unmeasured(reason: str) -> dict[str, Any]:
    return {"rows": [], "unknown": [], "max_open": 0, "error": reason, LOOKED: [], TABLES: {}}


def measured_result(folder: Path) -> dict[str, Any]:
    """計画が読む、終わった測りの結果（metrics の `health`）。測れていなければ `error` に理由。"""
    try:
        got = dict(json.loads(release_run.written_last(folder / OUT))["metrics"][KEY])
    except (ValueError, KeyError, TypeError):  # noqa: NDF401 落ちた測りは結果 JSON を出さない
        return _unmeasured(f"健全さの測りが結果を出さずに終わった: {release_run.written_last(folder / ERR) or '標準エラーも空'}")
    if missing := _unmeasured("").keys() - got.keys():  # 測りの途中か、結果を読む前にバージョンを上げた
        return _unmeasured(f"前のバージョンの測りの結果なので測り直す（無い項目: {'・'.join(sorted(missing))}）")
    return got
