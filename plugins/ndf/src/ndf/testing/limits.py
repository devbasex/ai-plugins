"""テストのスロットの上限の値（#2711 のコントラクト「設定 `.ndf/resources.json`」・決定 5）。

値は設定のキー `resources.test_slots.*`（#6716）と `resources.checks.*`（CPU の割り当て。#8176）で、スコープの重ね方と既定は設定の部品（`ndf.core.settings`）が決める。
リポジトリの値はメインディレクトリの `.ndf/resources.json` から読み、そこに無ければ、呼ばれた位置から根へ向かって最初に
見つかるもの（`ndf.testing.declared.find_setting`）を読む。作業場所にだけあるファイルと、git の外の `.ndf/` も効かせるためである。
"""

from __future__ import annotations

import dataclasses
import os
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from ndf.contracts import limits as policies
from ndf.core import settings
from ndf.testing import cpu_budget, machine
from ndf.testing.capacity import test_weight_mib
from ndf.testing.declared import find_setting

RESOURCES_FILE = "resources.json"
SECTION = "test_slots"
# 設定のキーの、項目の名前の前の部分
KEY_PREFIX = f"resources.{SECTION}."
# 手元の検査の CPU の割り当てのキーの、項目の名前の前の部分（#8176）
CHECKS_PREFIX = "resources.checks."
CPU_PERCENT, TEST_CPUS = "cpu_percent", "test_cpus"
FREE_PERCENT, OUTSIDE_WAIT = "free_cpu_percent", "outside_wait_seconds"
# 計画が新しい Issue を始めなくなる、検査の待ちの長さの項目（#8212）
HOLD_STARTS = "hold_starts_seconds"
# 待ちの上限の項目と、書いていないときの方針（contracts/limits/）
WAIT_KEY = "wait_limit_seconds"
WAIT_POLICY = "test-slots.wait"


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


# 設定のキー（Limits のフィールドの名前と同じ）
_LIMIT_KEYS = tuple(f.name for f in dataclasses.fields(Limits))


def load_limits(cwd: Path) -> Limits:
    """設定と既定から上限を決める。誤った値は既定へ落とさず `SlotConfigError` を送る。"""
    found = _resolved(cwd, _LIMIT_KEYS)
    chosen = {name: one.value for name, one in found.items()}
    if found[WAIT_KEY].scope == settings.DEFAULT:
        chosen[WAIT_KEY] = int(policies.seconds(WAIT_POLICY))
    return Limits(**chosen)


def load_budget(cwd: Path, limits: Limits) -> cpu_budget.Budget:
    """設定（`resources.checks`）とこのマシンのコアの数から、検査の CPU の割り当てを決める。誤った値は `SlotConfigError`。"""
    found = _resolved(cwd, (CPU_PERCENT, TEST_CPUS, FREE_PERCENT, OUTSIDE_WAIT), CHECKS_PREFIX)
    total = cpu_budget.total_cpus(machine.cpu_count(), found[CPU_PERCENT].value)
    return cpu_budget.Budget(total, found[TEST_CPUS].value, limits.max_runs, found[FREE_PERCENT].value, found[OUTSIDE_WAIT].value)


def load_hold_starts_seconds(cwd: Path) -> int:
    """検査の待ちがこの秒を超えて続く間、計画は新しい Issue を始めない。誤った値は `SlotConfigError`。"""
    return _resolved(cwd, (HOLD_STARTS,), CHECKS_PREFIX)[HOLD_STARTS].value


def _resolved(cwd: Path, names: Iterable[str], prefix: str = KEY_PREFIX) -> dict[str, settings.Resolved]:
    """名前が `prefix` で始まる項目 `names` の、今効いている値と決めたスコープ。誤った値は、直す箇所をすべて並べた `SlotConfigError` にする。"""
    opened = _settings_from(cwd)
    found: dict[str, settings.Resolved] = {}
    errors: list[str] = []
    for name in names:
        try:
            found[name] = opened.resolve(prefix + name)
        except settings.SettingsError as exc:
            errors.append(str(exc))
    if errors:
        errors = list(dict.fromkeys(errors))  # 読めないファイルは、どの項目でも同じ文になる
        raise SlotConfigError(f"スロットの設定が誤っている: {'; '.join(errors)}", errors)
    return found


def _settings_from(cwd: Path) -> settings.Settings:
    """`cwd` から見た設定。メインディレクトリに `.ndf/resources.json` が無ければ、根へ向かって見つかった `.ndf/` を使う。"""
    opened = settings.opened_from(cwd, os.environ)
    if opened.main is not None and (opened.main / settings.SETTINGS_DIR / RESOURCES_FILE).is_file():
        return opened
    path = find_setting(cwd, RESOURCES_FILE)
    return opened if path is None else settings.Settings(path.parent.parent, path.parent.parent, os.environ)
