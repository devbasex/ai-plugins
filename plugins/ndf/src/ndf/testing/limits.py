"""テストのスロットの上限の値（#2711 のコントラクト「設定 `.ndf/resources.json`」・決定 5）。

設定は、呼ばれた位置から根へ向かって最初に見つかる `.ndf/` から読む（`ndf.testing.declared.find_setting`）。
設定を書き換えるコマンドは作らない。
"""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from ndf import slot_pool, values
from ndf.contracts import limits as policies
from ndf.testing import machine, weight
from ndf.testing.declared import find_setting, load_lint_suites

RESOURCES_FILE = "resources.json"
SECTION = "test_slots"
# 静的解析のスロットのセクション。無ければ静的解析は待たせない（#6714）
LINT_SECTION = "lint_slots"
# 1 本の全体テストが使う CPU の数（`-n 4`。決定 5）。メモリの見込みは重い起動のスロットのテストの重み
CPUS_PER_RUN = 4
# メモリの下限の最小と、全体のメモリに対する割合（earlyoom の既定に揃える）
FLOOR_MIN_MIB = 2 * 1024
FLOOR_RATIO = 0.10
# 待ちの上限の既定の方針（contracts/limits/）
WAIT_POLICY = "test-slots.wait"
# 並列の指定の無い範囲のテストもスロットに入れるかのキー（真偽値。既定は入れない。#6374）
SCOPED_KEY = "scoped"


def test_weight_mib() -> int:
    """テスト 1 本の重み（`contracts/limits/launch.weight.test.json`）。"""
    return slot_pool.weight_mib("test")


class SlotConfigError(Exception):
    """設定の値が誤っている。`items` に直す箇所を持つ。"""

    def __init__(self, message: str, items: list[str]):
        super().__init__(message)
        self.items = items


@dataclass(frozen=True)
class Limits:
    max_runs: int
    memory_floor_mib: int
    wait_limit_seconds: int

    @property
    def capacity_mib(self) -> int:
        """重い起動のスロットの容量。テスト `max_runs` 本の重みの合計で、LLM の CLI もこの中で数える（#3368）。"""
        return self.max_runs * test_weight_mib()


@dataclass(frozen=True)
class LintSlots:
    """設定の `lint_slots`: 同時に流す静的解析の本数と、待たせる suite の名前（None なら静的解析の suite すべて）。"""

    max_runs: int = 1
    suites: tuple[str, ...] | None = None


# 設定のキー（Limits のフィールドの名前と同じ）
_LIMIT_KEYS = tuple(f.name for f in dataclasses.fields(Limits))


def default_limits(cpus: int, total_mib: int | None) -> Limits:
    """CPU の数と全体のメモリから既定の上限を決める。全体のメモリが読めなければ CPU だけで決める。"""
    by_cpu = cpus // CPUS_PER_RUN
    by_memory = by_cpu if total_mib is None else total_mib // test_weight_mib()
    floor = FLOOR_MIN_MIB if total_mib is None else max(FLOOR_MIN_MIB, int(total_mib * FLOOR_RATIO))
    return Limits(max(1, min(by_cpu, by_memory)), floor, int(policies.seconds(WAIT_POLICY)))


def _positive(section: Mapping[str, object], key: str, path: Path, errors: list[str], name: str = SECTION) -> int | None:
    if key not in section:
        return None
    value = section[key]
    if not values.is_int(value) or value < 1:
        errors.append(f"{path}: {name}.{key} は 1 以上の整数にする（今の値: {value!r}）")
        return None
    return value


def load_limits(cwd: Path, *, cpus: int | None = None, total_mib: int | None = None) -> Limits:
    """設定と既定から上限を決める。誤った値は既定へ落とさず `SlotConfigError` を送る。"""
    base = default_limits(machine.cpu_count() if cpus is None else cpus, machine.total_mib() if total_mib is None else total_mib)
    path = find_setting(cwd, RESOURCES_FILE)
    section = None if path is None else _section(path)
    if section is None:
        return base
    errors: list[str] = []
    values = {key: _positive(section, key, path, errors) for key in _LIMIT_KEYS}
    if errors:
        raise SlotConfigError(f"設定の値が誤っている: {path}", errors)
    return dataclasses.replace(base, **{key: value for key, value in values.items() if value is not None})


def load_scoped(cwd: Path) -> bool:
    """設定の `test_slots.scoped`（範囲のテストもスロットに入れるか）。無ければ偽。真偽値でなければ `SlotConfigError`。"""
    path = find_setting(cwd, RESOURCES_FILE)
    section = None if path is None else _section(path)
    if section is None or SCOPED_KEY not in section:
        return False
    value = section[SCOPED_KEY]
    if not isinstance(value, bool):
        raise SlotConfigError(f"設定の値が誤っている: {path}", [f"{path}: {SECTION}.{SCOPED_KEY} は真偽値にする（今の値: {value!r}）"])
    return value


def load_lint_slots(cwd: Path) -> LintSlots | None:
    """設定の `lint_slots`。無ければ None（静的解析を待たせない）。誤った値は `SlotConfigError`。"""
    path = find_setting(cwd, RESOURCES_FILE)
    section = None if path is None else _section(path, LINT_SECTION)
    if path is None or section is None:
        return None
    errors: list[str] = []
    runs = _positive(section, "max_runs", path, errors, LINT_SECTION)
    names = section.get("suites")
    if names is not None and not (isinstance(names, list) and all(isinstance(n, str) for n in names)):
        errors.append(f"{path}: {LINT_SECTION}.suites は suite の名前の並びにする（今の値: {names!r}）")
    if errors:
        raise SlotConfigError(f"設定の値が誤っている: {path}", errors)
    return LintSlots(1 if runs is None else runs, None if names is None else tuple(names))


def lint_kind(command: str | Sequence[str], cwd: Path) -> str | None:
    """設定（`lint_slots`）が待たせる静的解析なら `slot_pool.LINT_KIND`、ほかは None。誤った設定は `SlotConfigError`。"""
    lint = load_lint_slots(cwd)
    if lint is None:
        return None
    suites = [s for s in load_lint_suites(cwd) if lint.suites is None or s.get("name") in lint.suites]
    return slot_pool.LINT_KIND if weight.is_lint(command, suites) else None


def _section(path: Path, name: str = SECTION) -> dict | None:
    """設定のセクション `name`。セクションが無ければ None。読めない・形が違えば `SlotConfigError`。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SlotConfigError(f"設定を読めない: {path}", [f"{path}: JSON として読めない（{exc}）"]) from exc
    if isinstance(data, dict) and name not in data:
        return None
    section = data[name] if isinstance(data, dict) else None
    if not isinstance(section, dict):
        raise SlotConfigError(f"設定の形が違う: {path}", [f"{path}: {name} はオブジェクトにする"])
    return section
