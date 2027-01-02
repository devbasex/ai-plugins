"""外の負荷: マシンで使われている CPU のうち、検査の割り当てに入らない分（#8210）。

スロットの保存先の `cpu.json` に、直近 1 分あまりの、使われた CPU の秒と検査の割り当ての合計を残し、次の式で空いている CPU を決める。

    外の負荷   = 使われている CPU の平均 − 検査の割り当ての平均（直近 1 分。0 より小さければ 0）
    空いている CPU = コアの数 − 外の負荷 − 今の割り当ての合計

割り当ての平均を引くのは、検査が始まった直後と終わった直後に、1 分の平均の遅れで空きを読み違えないためである。
測れない・記録を書けないときは「分からない」（None）を返し、呼び手は外の負荷を見ずに検査を始める。
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from ndf import slot_pool
from ndf.contracts import limits
from ndf.testing.machine import CpuUse

log = logging.getLogger(__name__)

FILE = "cpu.json"
WINDOW = "test-slots.load-window"
MEASURE = "test-slots.load-measure"
# 平均を取る長さの何倍まで、古い標本を使うか
KEEP_RATIO = 1.5
# 割り当てが変わらない間に標本を足す間隔の、`MEASURE` の秒に対する割合
SPACING_RATIO = 0.5

# 測る所（マシン・cgroup）ごとの、使われた CPU の秒。測れなければ None
ReadCpu = Callable[[], "Mapping[str, CpuUse] | None"]


def measure_seconds() -> float:
    """直近の標本が無いときに、その場で測る長さの秒。"""
    return limits.seconds(MEASURE)


class Sample(NamedTuple):
    """`at`（UNIX 時刻）までに使われた CPU の秒 `used`（測る所ごと）と、そこから次の標本までの検査の割り当ての合計 `checks`。"""

    at: float
    checks: int
    used: Mapping[str, float]


class Free(NamedTuple):
    """空いている CPU の数 `cpus` と、測った所のうち、いちばん少ないコアの数 `cores`。"""

    cpus: float
    cores: float

    def has_room(self, cpus: int, percent: int) -> bool:
        """割り当て `cpus` の `percent` % が空いているか。

        1 コア少ない所までで足りるとする。コアの数と同じ空きを求めると、ほかに何か 1 つでも動いていれば永く始まらないためである。
        """
        return self.cpus >= min(cpus * percent / 100, self.cores - 1)


@dataclass(frozen=True)
class Meter:
    """保存先 `directory` の標本と、CPU の読み取り `read_cpu`。標本を書くのは、スロットを取る判定の排他の中だけである。"""

    directory: Path
    read_cpu: ReadCpu

    def is_ready(self) -> bool:
        """平均を取れるだけ前の標本があるか。無ければ、標本を足してから `measure_seconds` だけ待つ。"""
        return any(time.time() - one.at >= measure_seconds() for one in self._samples(time.time()))

    def free(self, assigned: int) -> Free | None:
        """空いている CPU。`assigned` は今の割り当ての合計。測れないか、比べる標本が無ければ None。"""
        now, reading = time.time(), self.read_cpu()
        samples = self._samples(now)
        return None if reading is None else free_cpus(samples, now, reading, assigned)

    def note(self, assigned: int) -> None:
        """今の標本を足す。書けなくても検査を止めない。"""
        now, reading = time.time(), self.read_cpu()
        if reading is None:
            return
        samples = self._samples(now)
        if samples and samples[-1].checks == assigned and now - samples[-1].at < measure_seconds() * SPACING_RATIO:
            return
        samples.append(Sample(now, assigned, {name: use.seconds for name, use in reading.items()}))
        try:
            slot_pool.write_json(self.directory / FILE, {"samples": [one._asdict() for one in samples]})
        except OSError as exc:
            log.warning("CPU の記録を書けないので、外の負荷を見ずに検査を始める", extra={"error": str(exc)})

    def _samples(self, now: float) -> list[Sample]:
        """使える標本（古い順）。読めないもの・古すぎるもの・今より後の時刻のものは捨てる。"""
        rows = slot_pool.read_field(self.directory / FILE, "samples")
        oldest = now - limits.seconds(WINDOW) * KEEP_RATIO
        found = [one for row in rows if (one := _sample(row)) is not None] if isinstance(rows, list) else []
        return sorted((one for one in found if oldest <= one.at <= now), key=lambda one: one.at)


def _sample(row: object) -> Sample | None:
    """記録の 1 件。形が違えば None。"""
    if not isinstance(row, dict):
        return None
    try:
        return Sample(float(row["at"]), int(row["checks"]), {name: float(value) for name, value in row["used"].items()})
    except (AttributeError, KeyError, TypeError, ValueError):  # noqa: NDF401 ファイル: 形の違う標本は捨てて測り直す
        return None


def free_cpus(samples: Sequence[Sample], now: float, reading: Mapping[str, CpuUse], assigned: int) -> Free | None:
    """標本（古い順）と今の値から、空いている CPU を決める。測る所のうち、空きの少ない方を採る。

    比べる元は、`WINDOW` の秒より前の標本のうちいちばん新しいもの。無ければ、いちばん古いものにする。
    """
    past = [one for one in samples if one.at < now]
    if not past:
        return None
    window = now - limits.seconds(WINDOW)
    base = next((i for i in range(len(past) - 1, -1, -1) if past[i].at <= window), 0)
    seen = past[base:]
    span = now - seen[0].at
    ends = [*(one.at for one in seen[1:]), now]
    checks = sum(one.checks * (end - one.at) for one, end in zip(seen, ends)) / span
    free = [
        use.cores - max(0.0, (use.seconds - seen[0].used[name]) / span - checks) - assigned
        for name, use in reading.items()
        if name in seen[0].used and use.seconds >= seen[0].used[name]  # 再起動で戻った値は比べない
    ]
    return Free(min(free), min(use.cores for use in reading.values())) if free else None
