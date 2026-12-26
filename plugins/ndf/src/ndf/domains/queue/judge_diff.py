"""`ndf supervisor` の判断の AI へ渡す材料を、前の判断から変わった分だけにする（#7197）。

材料の量の大半は、前の判断から変わっていない Issue・条件待ち・`ndf run` の結果の行である。前の判断に載せた行の指紋（中身の短い
ハッシュ）を計画の `last` の `shown` に残し、同じ指紋の行は中身を載せずに、材料の `unchanged` へ番号だけ（Issue は題も）を並べる。

次の行は、変わっていなくても中身を載せる。

- 人の要望か出来事が番号で挙げた Issue の行
- まだ捌いていない行: 止まった Issue の結果・レフェリーが決めていない `decide:` の行のある条件待ち・確かめの結果が書かれた確かめ待ち

初めての判断と棚卸しの周は、すべての行を載せる。判断に失敗したら `last` を書き換えないので、次の判断にも同じ行が載る。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from typing import Any, NamedTuple, Optional

from ndf.domains.queue import start_waits
from ndf.domains.queue.decisions import is_gate
from ndf.domains.queue.events import STOCKTAKE
from ndf.domains.queue.judge_materials import has_check_result
from ndf.domains.queue.referee import escalated_decisions
from ndf.domains.queue.shape import FACTS, THEMES, VERIFYING, WAITS
from ndf.domains.queue.wish_runs import mentioned_numbers

# 計画の `last` に残す、前の判断に載せた行の指紋の項目
SHOWN = "shown"
# 材料の、変わっていない行の番号を並べる項目
UNCHANGED = "unchanged"
# 判断に使わず、読むたびに変わるか量だけを増やす項目
_NOISE = frozenset({"checked_at", "tokens", "usd", "usd_estimated", "usd_metered"})
ENVIRONMENTS = "verify_environments"


class Changed(NamedTuple):
    """判断の AI へ渡す材料と、材料のすべての行の指紋。"""

    materials: dict[str, Any]
    shown: list[str]


def _without_noise(value: Any) -> Any:
    """`_NOISE` の項目を除いた値。"""
    if isinstance(value, Mapping):
        return {k: _without_noise(v) for k, v in value.items() if k not in _NOISE}
    return [_without_noise(v) for v in value] if isinstance(value, (list, tuple)) else value


def _fingerprint(value: Any) -> str:
    """値の指紋。"""
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]


def _awaits_referee(plan: Mapping[str, Any]) -> Callable[[Mapping[str, Any]], bool]:
    """条件待ちの行に、レフェリーがまだ決めていない `decide:` の行があるか。"""
    up = escalated_decisions(plan)
    return lambda w: any(not is_gate(c["text"]) and (w["issue"], c["text"]) not in up for c in start_waits.decisions_of(w))


def _unchanged_issue(row: Mapping[str, Any]) -> str:
    """変わっていない Issue の 1 行（番号・題と、順番を決める材料のラベルとマイルストーン）。"""
    marks = [*row["labels"], *([row["milestone"]] if row["milestone"] else [])]
    shown = f" [{', '.join(marks)}]" if marks else ""
    return f"#{row['number']} {row['title']}{shown}"


def _run_number(row: Mapping[str, Any]) -> int:
    """`ndf run` の結果の行の Issue の番号。"""
    return int(row["name"].lstrip("#"))


def _issue_number(row: Mapping[str, Any]) -> int:
    """行の Issue の番号。"""
    return int(row["issue"])


class _Sift:
    """行を、中身を残すものと、番号だけを並べるものに分ける。`before` は前の判断に載せた行の指紋、`named` は要望と出来事が挙げた番号。"""

    def __init__(self, before: set[str], named: set[int]) -> None:
        self._before, self._named = before, named
        self.marks: list[str] = []
        self.unchanged: dict[str, list[Any]] = {}

    def same(self, key: str, value: Any) -> bool:
        """値が前の判断に載せたものと同じか。指紋は次の判断のために残す。"""
        self.marks.append(_fingerprint([key, value]))
        return self.marks[-1] in self._before

    def rows(
        self,
        holder: dict[str, Any],
        key: str,
        keep: Callable[[Any], bool] = lambda _row: False,
        number: Callable[[Any], int] = _issue_number,
        line: Optional[Callable[[Any], Any]] = None,
    ) -> None:
        """`holder[key]` の行のうち、変わらず、`keep` にも挙げた番号にも当たらないものを `unchanged` へ `line`（省けば番号）で移す。"""
        if key not in holder:
            return
        kept, gone = [], []
        for row in holder[key]:
            seen = self.same(key, {k: v for k, v in row.items() if k != "body"})  # 本文は変わったときと棚卸しの周だけに付く
            (gone if seen and number(row) not in self._named and not keep(row) else kept).append(row)
        holder[key] = kept
        if gone:
            self.unchanged[key] = list(dict.fromkeys(map(line or number, gone)))


def changed(materials: Mapping[str, Any], last: Optional[Mapping[str, Any]]) -> Changed:
    """判断の材料 `materials` のうち、前の判断 `last` から変わった行だけに中身を残した材料。"""
    out: dict[str, Any] = _without_noise(materials)
    if "plan" not in out:
        return Changed(out, [])
    plan = out["plan"]
    whole = last is None or SHOWN not in last or out[STOCKTAKE]  # 前の形の計画は指紋を持たない
    sift = _Sift(
        set() if whole or last is None else set(last[SHOWN]), mentioned_numbers([{"text": t} for t in (*out["wishes"], *out["reasons"])])
    )
    stuck = {s["issue"] for s in plan["stuck"]}
    # 本文の先頭が付いた Issue は、前の判断の後に変わっている（`judge_materials.open_issues`）
    sift.rows(out, "issues", lambda r: r["body"] is not None, lambda r: int(r["number"]), _unchanged_issue)
    sift.rows(out, "runs", lambda r: _run_number(r) in stuck, _run_number)
    sift.rows(out, VERIFYING, has_check_result)
    sift.rows(out, "check_waits")
    sift.rows(plan, WAITS, _awaits_referee(plan))
    sift.rows(plan, FACTS)
    sift.rows(out, THEMES)
    known = sift.same(ENVIRONMENTS, out[ENVIRONMENTS])
    if known and not any(start_waits.human_work_of(w) for w in plan[WAITS]):  # `human:` の行を直すときだけ読む
        sift.unchanged[ENVIRONMENTS], out[ENVIRONMENTS] = list(out[ENVIRONMENTS]), {}
    return Changed({**out, UNCHANGED: sift.unchanged}, sift.marks)
