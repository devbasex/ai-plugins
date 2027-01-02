"""手元の検査（重いテスト・軽いテスト・静的解析）の CPU の割り当てと、始めてよいかの判定（#8176）。

検査 1 本に CPU の数を割り当て、同時に流す検査の合計を、使えるコアの `resources.checks.cpu_percent` % までにする。
設定もロックも読まず、渡された値だけで決める。記述を読むのと、判定を 1 つずつにする排他は `slots` が持つ。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import NamedTuple

from ndf import slot_pool
from ndf.testing import check_waits
from ndf.testing.outside_load import Free
from ndf.values import is_int

# 割り当ての上限の最小。1 にすると、重いテストと軽い検査を同時に流せない
LEAST_TOTAL = 2
# 軽いテストと静的解析の割り当て。suite に `cpus` があれば、静的解析はその数
SMALL_CPUS = 1
# スロットの記述の、割り当ての項目
CPUS_KEY = "cpus"


def total_cpus(cores: int, percent: int) -> int:
    """割り当ての上限: 使えるコアの `percent` % の端数を切り捨てた数（最小 `LEAST_TOTAL`）。"""
    return max(LEAST_TOTAL, cores * percent // 100)


@dataclass(frozen=True)
class Demand:
    """検査 1 本が求めるもの。`kind` はスロットの種類（`slot_pool.CHECK_KINDS` のどれか）、`cpus` は割り当て。"""

    kind: str
    cpus: int

    @property
    def is_big(self) -> bool:
        """大きい検査か。重いテストは、上限が小さくて割り当てが 1 でも大きい検査に数える（軽い検査の分を残すため）。"""
        return self.kind == slot_pool.TEST_KIND or self.cpus > SMALL_CPUS


class Running(NamedTuple):
    """流れている検査の集計。`unreadable` は、スロットは持たれているのに記述を読めない実行の数。"""

    checks: tuple[Demand, ...]
    unreadable: int

    def cpus(self, big: bool) -> int:
        return sum(check.cpus for check in self.checks if check.is_big == big)

    def assigned(self) -> int:
        """今の割り当ての合計。記述を読めない実行は 1 CPU と数える。"""
        return self.cpus(big=True) + self.cpus(big=False) + self.unreadable


class Verdict(NamedTuple):
    """始めてよいかの判定。`is_outside` は、CPU の割り当ては足りていて、外の負荷だけが高いか。"""

    starts: bool
    is_outside: bool


@dataclass(frozen=True)
class Budget:
    """割り当ての上限 `total`・重いテスト 1 本の割り当て `test_cpus`・同時に流す重いテストの本数 `max_runs`。

    `free_percent` は始めるのに要る空いている CPU（割り当てに対する割合。0 なら外の負荷を見ない）、`outside_wait_seconds` は
    外の負荷だけを理由に待たせる上限の秒。
    """

    total: int
    test_cpus: int
    max_runs: int
    free_percent: int
    outside_wait_seconds: int

    def default_cpus(self, kind: str) -> int:
        """suite に `cpus` が無いときの割り当て。"""
        return self.test_cpus if kind == slot_pool.TEST_KIND else SMALL_CPUS

    def demand(self, kind: str, written: int | None = None, declared: int | None = None) -> Demand:
        """種類 `kind` の検査 1 本の割り当て。

        `written` はコマンドに書いた並列の数（重いテストだけが使う）、`declared` は suite の `cpus`。どの検査も「上限 − 1」を超えない。
        """
        cpus = self.default_cpus(kind)
        if declared is not None and kind != slot_pool.LIGHT_KIND:
            cpus = declared
        if written is not None and kind == slot_pool.TEST_KIND:
            cpus = min(cpus, written)
        return Demand(kind, max(SMALL_CPUS, min(cpus, self.total - 1)))

    def running(self, owners: Iterable[Mapping[str, object]]) -> Running:
        """生きたスロットの記述から、流れている検査を集める。AI の起動は数えない。割り当ての無い記述（前のバージョンの NDF が書いたもの）は、種類の既定で数える。"""
        checks, unreadable = [], 0
        for owner in owners:
            kind, cpus = owner.get("kind"), owner.get(CPUS_KEY)
            if isinstance(kind, str) and kind in slot_pool.CHECK_KINDS:
                checks.append(Demand(kind, cpus) if is_int(cpus) and cpus > 0 else self.demand(kind))
            elif kind != slot_pool.CLI_KIND:
                unreadable += 1
        return Running(tuple(checks), unreadable)

    def admits(self, mine: Demand, running: Running, waiting: Iterable[check_waits.Waiter], since: float) -> bool:
        """`mine` を今始めてよいか。`waiting` はほかに待っている検査、`since` は自分が待ち始めた時刻。

        大きい検査の合計は「上限 − 1」までなので、軽い検査は重いテストの終わりを待たない。大きい検査が待つ間は小さい検査の合計も
        抑えるので、軽い検査が次々に来ても重いテストの番が来る。
        """
        queue = [one for one in waiting if one.reason != check_waits.MEMORY]  # メモリを待つ検査は、もうスロットを取っている
        if any(one.is_big == mine.is_big and one.since < since for one in queue):
            return False  # 大きい検査どうし・小さい検査どうしは、先に待ち始めたものから始める
        if not running.checks:
            return True  # 読めない記述だけが残っていても、検査を待たせ続けない
        big, small = running.cpus(big=True), running.cpus(big=False)
        if running.assigned() + mine.cpus > self.total:
            return False
        if mine.is_big:
            heavy = sum(check.kind == slot_pool.TEST_KIND for check in running.checks)
            return big + mine.cpus <= self.total - 1 and (mine.kind != slot_pool.TEST_KIND or heavy < self.max_runs)
        first = min((one for one in queue if one.is_big), key=lambda one: one.since, default=None)
        return first is None or small + mine.cpus <= self.total - min(first.cpus, self.total - 1)

    def verdict(
        self, mine: Demand, running: Running, waiting: Iterable[check_waits.Waiter], since: float, free: Free | None, outside_waited: float
    ) -> Verdict:
        """`admits` に、外の負荷の判定を重ねる（#8210）。`free` は空いている CPU（測れなければ None で、見ずに始める）。

        `outside_waited` は、外の負荷だけを理由に待った秒。上限を超えたら、ほかに流れている検査が無いときに限り始める。
        先に待つ検査の番を待つ分も「外の負荷だけ」に数える。数えないと、先の検査が始まるたびに、次の検査が上限まで待ち直す。
        """
        is_outside = free is not None and not free.has_room(mine.cpus, self.free_percent) and self.admits(mine, running, (), since)
        is_overdue = outside_waited >= self.outside_wait_seconds and not running.checks
        return Verdict((not is_outside or is_overdue) and self.admits(mine, running, waiting, since), is_outside)
