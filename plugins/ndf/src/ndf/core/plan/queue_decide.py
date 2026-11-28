"""キューの判断（純粋な関数）: 前提のプラン・再開の前置き・触るファイルの重なり・同時に流す組。

- 前提のプランがすべて `ok` で終わっていなければ流さない（`blocked_reason`）
- 再開の開始点より前にある `RESUME_ALWAYS` のステップは毎回通す（`resume_prelude`。#3114・#3047）
- 触るファイルの設定（`touches`）の無いプランは、すべてのプランと重なるものとして直列にする（#2165）
- 設定の値は、リポジトリの根からの相対のパス。重なるのは同じファイルの設定どうしだけである。`/` で終わる値（ディレクトリ）は
  重なりに数えない。テストのディレクトリのような多くのプランが触る保存先で、別のファイルを触るプランを直列にしない（#1811）
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from pathlib import PurePosixPath
from typing import Any, NamedTuple, Optional

from ndf.contracts.exit_codes import GATE, OK, STOPPED

# 再開の開始点より前にあれば毎回通すステップ。ベースブランチと振り返りの範囲は前の実行の後に変わりうる
RESUME_ALWAYS = ("base-sync", "deep-due")


class Queued(NamedTuple):
    """キューの 1 本。`touches` が None なら設定が無い。"""

    name: str
    touches: Optional[tuple[str, ...]]
    needs: tuple[str, ...] = ()


def blocked_reason(plan: str, deps: Sequence[str], queued: Sequence[str], results: Mapping[str, Optional[str]]) -> Optional[str]:
    """前提のプランの結果から、流さない理由を返す。すべての前提が `ok` なら None。

    `queued` はキューの並び、`results` は前提の名前から結果の status（見つからなければ None）への対応。
    """
    reasons = []
    after = set(queued[queued.index(plan) + 1 :]) if plan in queued else set()
    for dep in deps:
        found = results[dep] if dep in results else None
        if dep in after:
            reasons.append(f"前提のプラン {dep} の結果が無い（後ろにある）")
        elif found is None:
            reasons.append(f"前提のプラン {dep} が見つからない")
        elif found != OK:
            reasons.append(f"前提のプランが完了でない: {dep}（{found}）")
    return "。".join(reasons) if reasons else None


def resume_prelude(order: Sequence[str], start: str, always: Collection[str] = RESUME_ALWAYS) -> tuple[str, ...]:
    """再開の開始点より前にある、毎回通すステップを並びのまま返す。`start` が並びに無ければ `ValueError`。"""
    if start not in order:
        raise ValueError(f"開始点 {start} はプランのステップに無い")
    return tuple(s for s in order[: order.index(start)] if s in always)


def _norm(path: str) -> str:
    """設定の値をリポジトリの根からの相対のパスにそろえる（`./` と重なった `/` を除く。ディレクトリの `/` は残す）。"""
    tail = "/" if path.endswith("/") else ""
    body = str(PurePosixPath(path.strip()))
    return "" if body in (".", "/") else body.removeprefix("./") + tail


def declares_dir(path: str) -> bool:
    """設定の値がディレクトリ（`/` で終わるか、根そのもの）か。"""
    return path.strip().endswith("/") or not _norm(path)


def contains(a: str, b: str) -> bool:
    """設定 `a` と `b` が同じファイルを指すか。ディレクトリの設定はどれとも重ならない（#1811）。"""
    if declares_dir(a) or declares_dir(b):
        return False
    return _norm(a) == _norm(b)


def shared_hits(a: Sequence[str], b: Sequence[str]) -> list[str]:
    """2 つの設定で重なる値（`a` の側）を並べる。"""
    return [x for x in a if any(contains(x, y) for y in b)]


def overlaps(a: Optional[Sequence[str]], b: Optional[Sequence[str]]) -> bool:
    """2 本のプランが同時に流せないか。どちらかに設定が無ければ重なる（#2165）。"""
    if a is None or b is None:
        return True
    return bool(shared_hits(a, b))


def _admits(batch: Sequence[Queued], item: Queued, placed: Collection[str]) -> bool:
    if any(dep not in placed for dep in item.needs):
        return False
    return not any(overlaps(item.touches, other.touches) for other in batch)


def waves(items: Sequence[Queued], before: Collection[str] = ()) -> list[list[str]]:
    """キューの並びを、同時に流してよい組の並びに分ける。

    並びの順に、前提がすべて前の組（か `before`。前のステップで流したプラン）にあり、組の中のどれとも重ならないものを今の組へ
    入れる。入らないものは次の組へ回す。
    前提がキューに無いものは、残りがすべて置けなくなった時点で 1 本ずつの組にする（流す前に `blocked_reason` が止める）。
    """
    rest = list(items)
    placed: set[str] = set(before)
    out: list[list[str]] = []
    while rest:
        batch: list[Queued] = []
        for item in rest:
            if _admits(batch, item, placed):
                batch.append(item)
        if not batch:
            batch = [rest[0]]
        out.append([b.name for b in batch])
        placed.update(b.name for b in batch)
        rest = [r for r in rest if r not in batch]
    return out


# 同じステップの停止の数えに入れない停止の種類（流さなかった結果）。前提のプランの未完了の `precondition` は起動しないので
# ステップを持たず数えない。起動したステップが返す `precondition` は数える
STOP_UNCOUNTED = ("repeated_stop",)


def next_stop(
    previous: Optional[Mapping[str, Any]], status: Optional[str], kind: Optional[str], step: Optional[str]
) -> Optional[dict[str, Any]]:
    """プランの結果から、`queue.json` に持つ次の `stop`（止まったステップと続けて止まった回数）を決める（#2468）。

    完了なら消す。止まったステップが分かる停止は、前と同じステップなら回数に 1 を足し、違えば 1 から数える。承認の待ち・流さなかった
    結果・ステップの分からない停止・`STOP_UNCOUNTED` は前のまま。
    """
    if status == OK:
        return None
    kept = dict(previous) if previous else None
    if status != STOPPED or step is None or kind in STOP_UNCOUNTED:
        return kept
    count = int(previous["count"]) + 1 if previous and previous.get("step") == step else 1
    return {"step": step, "count": count}


def received_stop(last_stop: Optional[Mapping[str, Any]], status: Optional[str], run: Optional[str]) -> bool:
    """前に受け取った回の停止の結果を、もう一度受け取ったか。真なら停止の回数を変えない（回数を消した後も数えない）。"""
    return status == STOPPED and run is not None and bool(last_stop) and last_stop["run"] == run


def next_last_stop(
    previous: Optional[Mapping[str, Any]], status: Optional[str], run: Optional[str], step: Optional[str]
) -> Optional[dict[str, Any]]:
    """`queue.json` に持つ次の `last_stop`（最後に受け取った停止の回の id とステップ）。完了なら消し、回の分からない結果は前のまま。

    ステップの分からない停止は、前のステップを残す。
    """
    if status == OK:
        return None
    if status != STOPPED or run is None:
        return dict(previous) if previous else None
    return {"run": run, "step": step if step is not None or not previous else previous["step"]}


def refused_repeat(row: Mapping[str, Any], limit: int) -> Optional[str]:
    """保存した行の停止の回数が `limit` 以上なら、止まったステップを返す。流してよければ None。"""
    stop = row.get("stop")
    if stop and int(stop["count"]) >= limit:
        return str(stop["step"])
    return None


class Outcome(NamedTuple):
    """キューの中の 1 本のプランの結果。`status` が None なら流していない（`detail` に理由）。`step` は止まったステップ。"""

    name: str
    status: Optional[str]
    kind: Optional[str] = None
    detail: str = ""
    routes: Optional[Mapping[str, Optional[dict[str, Any]]]] = None
    prs: tuple[int, ...] = ()
    release: bool = False
    step: Optional[str] = None
    run: Optional[str] = None


def stage_blocked(prior: Sequence[Outcome], accepts_gate: bool) -> Optional[str]:
    """前のステップの結果から、このステップを流さない理由を返す。流してよければ None。

    前のステップがすべて `ok` なら流す。承認ゲートで待つプランがあっても、このステップのプランがすべて前のステップの承認ゲートを
    人へ届ける役（`accepts_gate`）なら流す（#2876）。承認ゲートの待ちはキューの結果に残る。
    """
    held = [o for o in prior if o.status != OK and not (o.status == GATE and accepts_gate)]
    if not held:
        return None
    return "前のステップのプランが完了でない: " + "、".join(
        f"{o.name}（{o.status if o.status is not None else '流していない'}）" for o in held
    )


def queue_prs(prior: Sequence[Outcome], accepts_gate: bool = False) -> list[int]:
    """前のステップで完了したプランの PR の番号を、重ねずに番号の順で返す。リリースのプラン（`release`）の PR は入れない。

    承認ゲートを人へ届ける役（`accepts_gate`）のステップには、承認ゲートで待つプランの PR も入れる（#2876）。
    """
    taken = (OK, GATE) if accepts_gate else (OK,)
    return sorted({n for o in prior if o.status in taken and not o.release for n in o.prs})


def overall(outcomes: Sequence[Outcome]) -> tuple[str, Optional[Outcome]]:
    """キュー全体の status と、止まった（なければ承認ゲートで待つ・流していない）最初のプラン。

    止まったプランがあれば stopped、承認ゲートで待つプランか流していないプランがあれば gate、すべて完了なら ok。
    """
    for status in (STOPPED, GATE):
        found = [o for o in outcomes if o.status == status]
        if found:
            return status, found[0]
    waiting = [o for o in outcomes if o.status is None]
    return (GATE, waiting[0]) if waiting else (OK, None)
