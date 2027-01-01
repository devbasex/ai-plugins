"""`ndf supervisor` の判断の AI へ渡す材料を、前の判断から変わった分だけにする（#7197）。

材料の量の大半は、前の判断から変わっていない Issue・条件待ち・`ndf run` の結果の行である。前の判断に載せた行の指紋（中身の短い
ハッシュ）を計画の `last` の `shown` に残し、同じ指紋の行は中身を載せずに、材料の `unchanged` へ番号だけ（Issue は題も）を並べる。

次の行は、変わっていなくても中身を載せる。

- 人の要望か出来事が番号で挙げた Issue の行
- まだ捌いていない行: 止まった Issue の結果・レフェリーが決めていない `decide:` の行のある条件待ち・確かめの結果が書かれた確かめ待ち

済んでいない `human:` の行は、行の文と確かめる環境のどちらも前の判断と同じなら、条件待ちの行から外して件数（`HUMAN_JUDGED`）だけを残す
（確かめの環境で確かめられるかは、前の判断が済ませている。#7501）。要望か出来事が挙げた Issue の行は外さない。

初めての判断と棚卸しの周は、`human:` の行を除いて、すべての行を載せる。判断に失敗したら `last` を書き換えないので、次の判断にも同じ行が載る。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Collection, Iterable, Mapping
from typing import Any, NamedTuple, Optional

from ndf.domains.queue import start_waits
from ndf.domains.queue.decisions import is_gate
from ndf.domains.queue.events import STOCKTAKE
from ndf.domains.queue.judge_materials import ENVIRONMENTS, UNCHANGED, has_check_result
from ndf.domains.queue.referee import escalated_decisions
from ndf.domains.queue.shape import FACTS, THEMES, VERIFYING, WAITS
from ndf.domains.queue.wish_runs import mentioned_numbers

# 計画の `last` に残す、前の判断に載せた行の指紋の項目
SHOWN = "shown"
# 条件待ちの行の、前の判断が見て材料から外した `human:` の行の件数の項目
HUMAN_JUDGED = "human_judged"
# 判断に使わず、読むたびに変わるか量だけを増やす項目
_NOISE = frozenset({"checked_at", "tokens", "usd", "usd_estimated", "usd_metered"})


class Changed(NamedTuple):
    """判断の AI へ渡す材料と、材料のすべての行の指紋。`humans` は `shown` のうち `human:` の行の指紋（Issue ごとの `issue` と `marks`）。"""

    materials: dict[str, Any]
    shown: list[str]
    humans: list[dict[str, Any]]


def kept_marks(shown: Iterable[str], humans: Iterable[Mapping[str, Any]], answer: Mapping[str, Any]) -> list[str]:
    """計画に残す指紋。環境で確かめられると回答した（`to_check`）Issue の `human:` の行は、書き換えに失敗しても次に見直せるよう除く。"""
    answered = {row["issue"] for row in answer["to_check"]}
    again = {mark for row in humans if row["issue"] in answered for mark in row["marks"]}
    return [mark for mark in shown if mark not in again]


def without_noise(value: Any) -> Any:
    """`_NOISE` の項目を除いた値。"""
    if isinstance(value, Mapping):
        return {k: without_noise(v) for k, v in value.items() if k not in _NOISE}
    return [without_noise(v) for v in value] if isinstance(value, (list, tuple)) else value


def content_mark(value: Any) -> str:
    """値の指紋。"""
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]


def _awaits_referee(plan: Mapping[str, Any]) -> Callable[[Mapping[str, Any]], bool]:
    """条件待ちの行に、レフェリーがまだ決めていない `decide:` の行があるか。"""
    up = escalated_decisions(plan)
    return lambda w: any(not is_gate(c["text"]) and (w["issue"], c["text"]) not in up for c in start_waits.decisions_of(w))


def _human_mark(row: Mapping[str, Any], environments: Any) -> str:
    """`human:` の行の文と確かめる環境の組の指紋。"""
    return content_mark(["human", row["text"], environments])


def _without_judged(row: Mapping[str, Any], marks: Mapping[str, str], before: Collection[str]) -> dict[str, Any]:
    """条件待ちの行から、前の判断が見た `human:` の行を外し、外した件数を残した行。外すものが無ければ同じ中身。"""
    done = {text for text, mark in marks.items() if mark in before}
    kept = [c for c in row[start_waits.AWAITING] if c["text"] not in done]
    return {**row, start_waits.AWAITING: kept, HUMAN_JUDGED: len(done)} if done else dict(row)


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
        self.marks.append(content_mark([key, value]))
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


def _sift_waits(sift: _Sift, plan: dict[str, Any], environments: Any, before: set[str], named: set[int]) -> list[dict[str, Any]]:
    """`plan` の条件待ちの行を、変わった分と捌いていない分だけにし、すべての `human:` の行の指紋（`Changed.humans`）を返す。"""
    humans = {w["issue"]: {c["text"]: _human_mark(c, environments) for c in start_waits.human_work_of(w)} for w in plan[WAITS]}
    undecided = _awaits_referee(plan)
    sift.rows(plan, WAITS, lambda w: undecided(w) or not before.issuperset(humans[w["issue"]].values()))
    plan[WAITS] = [w if w["issue"] in named else _without_judged(w, humans[w["issue"]], before) for w in plan[WAITS]]
    return [{"issue": issue, "marks": list(rows.values())} for issue, rows in humans.items() if rows]


def changed(materials: Mapping[str, Any], last: Optional[Mapping[str, Any]]) -> Changed:
    """判断の材料 `materials` のうち、前の判断 `last` から変わった行だけに中身を残した材料。"""
    out: dict[str, Any] = without_noise(materials)
    if "plan" not in out:
        return Changed(out, [], [])
    plan = out["plan"]
    before = set() if last is None or SHOWN not in last else set(last[SHOWN])  # 前の形の計画は指紋を持たない
    named = mentioned_numbers([{"text": t} for t in (*out["wishes"], *out["reasons"])])
    sift = _Sift(set() if out[STOCKTAKE] else before, named)
    stuck = {s["issue"] for s in plan["stuck"]}
    # 本文の先頭が付いた Issue は、前の判断の後に変わっている（`judge_materials.open_issues`）
    sift.rows(out, "issues", lambda r: r["body"] is not None, lambda r: int(r["number"]), _unchanged_issue)
    sift.rows(out, "runs", lambda r: _run_number(r) in stuck, _run_number)
    sift.rows(out, VERIFYING, has_check_result)
    sift.rows(out, "check_waits")
    humans = _sift_waits(sift, plan, out[ENVIRONMENTS], before, named)
    sift.rows(plan, FACTS)
    sift.rows(out, THEMES)
    known = sift.same(ENVIRONMENTS, out[ENVIRONMENTS])
    if known and not any(start_waits.human_work_of(w) for w in plan[WAITS]):  # `human:` の行を直すときだけ読む
        sift.unchanged[ENVIRONMENTS], out[ENVIRONMENTS] = list(out[ENVIRONMENTS]), {}
    return Changed({**out, UNCHANGED: sift.unchanged}, [*sift.marks, *(m for row in humans for m in row["marks"])], humans)
