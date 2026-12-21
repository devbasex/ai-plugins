"""作業マシンの CPU とメモリから決める、テストのスロットの既定の値（決定 5）。

設定のキー `resources.test_slots.*` の既定で、設定の部品（`ndf.core.settings`）が `default_from` の表 `machine-capacity` として引く。
このモジュールを読むと、設定の部品へ登録する（`ndf settings` と、値の読み手の `ndf.testing.limits` が読む）。
"""

from __future__ import annotations

from ndf import slot_pool
from ndf.core import settings
from ndf.testing import machine

# 1 本の全体テストが使う CPU の数（`-n 4`。決定 5）。メモリの見込みは重い起動のスロットのテストの重み
CPUS_PER_RUN = 4
# メモリの下限の最小と、全体のメモリに対する割合（earlyoom の既定に揃える）
FLOOR_MIN_MIB = 2 * 1024
FLOOR_RATIO = 0.10


def test_weight_mib() -> int:
    """テスト 1 本の重み（`contracts/limits/launch.weight.test.json`）。"""
    return slot_pool.weight_mib("test")


def default_values(cpus: int, total_mib: int | None) -> dict[str, int]:
    """CPU の数と全体のメモリから決める、同時に流す本数とメモリの下限。全体のメモリが読めなければ CPU だけで決める。"""
    by_cpu = cpus // CPUS_PER_RUN
    by_memory = by_cpu if total_mib is None else total_mib // test_weight_mib()
    floor = FLOOR_MIN_MIB if total_mib is None else max(FLOOR_MIN_MIB, int(total_mib * FLOOR_RATIO))
    return {"max_runs": max(1, min(by_cpu, by_memory)), "memory_floor_mib": floor}


def machine_values() -> dict[str, int]:
    """この作業マシンの既定の値。"""
    return default_values(machine.cpu_count(), machine.total_mib())


settings.COMPUTED[settings.MACHINE] = machine_values
