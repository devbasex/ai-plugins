"""`ndf run` の進み具合の行から、計画が読む Issue ごとの状態を決める。

動いている `ndf run` の記録が `queue.stall` の秒より長く変わっていなければ、固まった止まり（`shape.STALLED`）とする（#5892）。
マージの前で先の PR やデフォルトブランチの CI の直しを待っている（記録の `waiting`）間も、待つ側が記録の時刻を進め続けるので（`order`）、
記録が古いままなら待っているのでなく固まっている（#6424）。記録を進めるプロセスが落ちたと読める（`lost`）記録でも、計画が起動した
`ndf run` が動いていれば、起動し直した後に工程を 1 つも記録していないので、同じく固まっているとみなす（#6424）。
止まっていた長さは、記録の時刻と計画がその `ndf run` を起動した時刻の新しい方から数える。前の実行の古い記録の時刻で、流し直した
直後の `ndf run` を固まっていると読まないためである（#6756）。
工程の子がテストのスロットを待つ間（`slot_waits`）は、子が待っていることをマーカーが示すので、止まりとしない（#6374）。
返したスロットを取り直すのを待つ間（`queue_slot`）も、渡すのは計画なので止まりとしない（#6641）。
管理先か AI の API に接続できず、戻るのを待つ間（`outage`）も止まりとせず、計画の流しているものに残す（#7640）。
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from ndf.contracts import limits
from ndf.domains.queue.judge_materials import unmet_text
from ndf.domains.queue.shape import CHECK_MISSING, FINISHED, NEWER_VERSION, STALLED
from ndf.domains.run import flow, outage, queue_slot, report, slot_waits, stops

# 動いている `ndf run` を止まりとして扱う、記録が変わらない秒
STALL = "queue.stall"
# 状態の語・工程・理由
State = tuple[Optional[str], Optional[str], Optional[str]]


# 記録の無い `ndf run` の止まりの理由（止まった実行の記録があるかの見分けにも使う。#6523）
NO_RECORD = "ndf run が記録を残さずに終わった"


def stalled_reason(row: Mapping[str, Any], now: datetime, alive: bool = False, started: Optional[datetime] = None) -> Optional[str]:
    """進み具合の 1 行（`report.status_row`）が、動いているのに記録が `queue.stall` の秒より長く変わっていなければ、固まっている理由。
    `alive` は計画が起動した `ndf run` が動いているかで、真なら落ちたと読める（`lost`）行も見る。`started` はその `ndf run` を起動した
    時刻で、記録の時刻より新しければ、そこから数える（#6756）。ほかは None。"""
    looked = (flow.RUNNING, report.LOST) if alive else (flow.RUNNING,)
    if row["result"] not in looked or not row.get("updated_at") or _waits_known(row):
        return None
    recorded = datetime.fromisoformat(row["updated_at"])
    since = started if started is not None and started > recorded else recorded
    idle = (now - since).total_seconds()
    limit = limits.seconds(STALL)
    if idle < limit:
        return None
    what = "最後に工程を記録した時刻" if since is recorded else "ndf run を起動した時刻"
    return f"固まっている: 工程 {row['step']} が {idle / 60:.0f} 分進んでいない（上限 {limit / 60:.0f} 分。{what} {since.isoformat()}）"


def _waits_known(row: Mapping[str, Any]) -> bool:
    """工程の子がテストのスロットを待っているか（`slot_waits`）、`ndf supervisor` のスロットを取り直すのを待っているか（`queue_slot`）、
    切れた接続が戻るのを待っているか（`outage`。#7640）。どれも、待つ長さに上限の無い待ちで、固まっているのではない。"""
    waiting = row.get("waiting")
    return isinstance(waiting, Mapping) and waiting.get("kind") in (slot_waits.KIND, queue_slot.KIND, outage.KIND)


def confirmed_faults(rows: Sequence[Mapping[str, Any]], notes: Mapping[int, Mapping[str, Any]]) -> dict[int, Mapping[str, Any]]:
    """今の止まりの原因が NDF のコードにあると記録から確かめられる Issue と、その止まりの記録（`stops.NDF_FAULT`。#6075）。

    `rows` は進み具合の行、`notes` は止まりの記録（`stops.read`）。人の停止・新しいバージョンのための止まりと、
    今の停止理由と違う理由で書かれた前の止まりの記録は入らない。"""
    stopped = {int(r["name"][1:]): r["reason"] for r in rows if r["result"] == flow.STOPPED and NEWER_VERSION not in r}
    return {n: note for n, note in notes.items() if note["kind"] == stops.NDF_FAULT and n in stopped and stopped[n] == note["detail"]}


def read_states(
    rows: Sequence[Mapping[str, Any]],
    numbers: Sequence[int],
    alive: Callable[[int], bool],
    unseen: Collection[int] = (),
    started: Callable[[int], Optional[datetime]] = lambda number: None,
    noted: Optional[Mapping[int, str]] = None,
) -> dict[int, State]:
    """Issue ごとの `ndf run` の状態。`rows` は進み具合の行（`report.progress_rows`）、`unseen` は必須のチェックが現れずに止まった
    記録（`stops.CHECK_MISSING`）のある Issue、`started` は計画がその `ndf run` を起動した時刻（分からなければ None。#6756）、
    `noted` は止まりの記録の種類がそのまま状態になる Issue と状態（接続できない `CUT_OFF`。#7642・Issue の承認が無い `NOT_ADMITTED`。#7680）。

    `alive`（このプロセスが起動した `ndf run` が動いているか）が真なら、止まりのほかは記録に関わらず流している。"""
    found = {int(r["name"][1:]): r for r in rows}
    now = datetime.now(timezone.utc)
    states = {number: _progress_state(found.get(number), alive(number), now, number in unseen, started(number)) for number in numbers}
    kinds = {} if noted is None else noted
    return {n: (kinds[n], *got[1:]) if n in kinds and got[0] in (flow.STOPPED, report.LOST) else got for n, got in states.items()}


def _progress_state(row: Optional[Mapping[str, Any]], alive: bool, now: datetime, unseen: bool, started: Optional[datetime]) -> State:
    idle = None if row is None else stalled_reason(row, now, alive, started)
    if row is not None and idle is not None:
        return STALLED, row.get("step"), idle
    if alive:
        return flow.RUNNING, None, None
    if row is None:
        return flow.STOPPED, None, NO_RECORD
    if row["result"] == flow.PARTIAL:
        return flow.PARTIAL, row.get("step"), unmet_text(row)
    if NEWER_VERSION in row:
        return NEWER_VERSION, row["step"], row["reason"]
    if row["result"] == flow.STOPPED and unseen:
        return CHECK_MISSING, row["step"], row["reason"]
    return row["result"], row["step"], row["reason"]


def merging(found: Mapping[str, Any]) -> bool:
    """`ndf run` の記録 `found` が、マージの工程か、その後の工程にいるか。流し終えた記録は当たらない。"""
    if found.get("status") in FINISHED or not found.get("mode"):
        return False
    steps = [step["id"] for step in flow.load(found["mode"])["steps"]]
    return queue_slot.FREEING in steps and found.get("step") in steps[steps.index(queue_slot.FREEING) :]
