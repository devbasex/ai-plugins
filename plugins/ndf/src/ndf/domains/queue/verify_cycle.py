"""`ndf supervisor` の確かめのサイクル: マージ後に残る `check:` の行を集めて仕分け、環境ごとに確かめの Issue を起票し、確かめのスロットで
`ndf verify` を流す（#6386。設計は docs/ndf/detail/queue-verify.md の「`ndf supervisor` から流す」）。

周ごとの読み取り（`observe`。`queue_observe` の中で、条件待ちを読んだ後に呼ぶ）:

1. 終わった `ndf verify` の結果を読む。待つステップで終わったものは、次に起動してよい時刻まで待たせる
2. 条件待ちの Issue の `check:` の行を集め（`verify_plan.checkable_rows`）、まだ仕分けていない行と、手段が足りないと仕分けた後に
   その環境の設定が変わった行だけを AI で仕分ける（周に 1 回まで。#6619）。
   AI が確かめられない行は、仕分けごとに元の Issue へ書く（`verify_results.apply_sort`）
3. 確かめられる行を環境ごとにまとめ、確かめの Issue（ラベル `ndf: verify`）を起票する。まだ流していない同じ環境の確かめの Issue があれば、そこへ足す。
   確かめられなかった・通らなかった行は、`verify.retry` の秒が過ぎるまで集め直さない（AI を同じ行へ繰り返し使わない）
4. 検証困難から切り出した Issue（ラベル `ndf: watch`）の検知の行を `queue.count` の秒ごとに読み、正しく終わったら閉じ、期待と違ったら不具合を起票する。
   同じ時に、「確かめの手段が足りない」の Issue の待つ行から、元の Issue が閉じた行と済んだ行を外す（#6572）

起動（`picks`・`fill_picks`。`starts.plan_starts` が呼ぶ）は、待ち終わった続き・流していない確かめの Issue の順に、環境の `parallel` の中で選ぶ
（`verify_plan.pick_verify_runs`）。確かめのスロット `verify.slots` は下限で、その数まではキューの新しい Issue より先に取り（`picks`）、キューの新しい Issue を
起動して残った空きは数を限らず確かめに使う（`fill_picks`。#6532）。`verify.slots` が 0 なら何もせず、今と同じく人の作業待ちに残す。

計画の項目は `verify`（設定の値・確かめの Issue・仕分け・試した時刻・切り出した Issue）にまとめる。
"""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Optional

from ndf.contracts import limits
from ndf.core import settings
from ndf.domains.queue import start_waits, verify_plan, verify_results, verify_run, verify_steps
from ndf.domains.queue.shape import RUNNING, VERIFY, WAITING, WAITS

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 起動の種類（起動するサブコマンドの名前と同じ）
KIND = verify_run.TOOL
# 確かめの Issue の状態: 流すのを待つ（流していない）・流している（`shape.RUNNING`）・待つステップで終わった（`shape.WAITING`）
QUEUED = "filed"
# 確かめられなかった・通らなかった行を集め直すまでの秒の方針
RETRY = "verify.retry"
# 結果を出さずに終わった `ndf verify` を流し直す回数の上限
TRIES = 3


def new_verify() -> dict[str, Any]:
    """計画のリポジトリの `verify` の初めの値。`slots`・`envs` は設定の値（確かめのスロットの数と環境）、`runs` は確かめの Issue、`sorts` は行のキー →
    直した仕分け、`tried` は行のキー → 確かめられなかった・通らなかった時刻、`watch` は切り出した Issue、`watch_at` は検知を読んだ時刻。"""
    return {"slots": 0, "envs": {}, "runs": [], "sorts": {}, "tried": {}, "watch": [], "watch_at": None}


def verify_of(entry: Mapping[str, Any]) -> dict[str, Any]:
    """計画のリポジトリの `verify`。前の形の計画の途中の周と、まだ読んでいないリポジトリには項目が無いので、初めの値を補う。"""
    found = entry.get(VERIFY)
    return new_verify() if found is None else {**new_verify(), **found}


def _cycle_time() -> datetime:
    return datetime.now(timezone.utc)


def _warn(main: str, what: str, exc: Exception) -> None:
    print(f"{main} の確かめのサイクル: {what}: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)


def observe_verify(world: World, main: str, entry: dict[str, Any]) -> None:
    """確かめのサイクルの周ごとの読み取り。外の操作の失敗は、計画を止めずに次の周でやり直す。"""
    got = entry[VERIFY] = verify_of(entry)
    _read_verify_ends(world, main, got)
    if entry["leaving"]:
        return
    try:
        got["slots"], got["envs"] = world.verify_settings(main)
    except settings.SettingsError as exc:  # 読めない間は確かめを起動しない（既定へ倒さない）
        got["slots"] = 0
        _warn(main, "設定を読めない", exc)
        return
    if got["slots"] <= 0:
        return
    rows = verify_plan.checkable_rows(entry[WAITS])
    _sort_new(world, main, got, rows)
    _file_runs(world, main, got, rows)
    _read_watches(world, main, got)


def _read_verify_ends(world: World, main: str, got: dict[str, Any]) -> None:
    """流していた `ndf verify` が終わっていれば結果を読む。待つステップで終わったら待たせ、済んだら外す。"""
    kept = []
    for run in got["runs"]:
        if run["state"] != RUNNING or world.verifying(main, run["issue"]):
            kept.append(run)
            continue
        ended = world.verify_result(main, run["issue"])
        if ended is None:  # 結果を出さずに落ちた。記録から続きを流し直す
            run = {**run, "state": QUEUED, "tries": run["tries"] + 1}
            if run["tries"] < TRIES:
                kept.append(run)
            continue
        for row in ended["results"]:
            if row["result"] in (verify_results.UNVERIFIED, verify_results.FAILED):
                got["tried"][verify_plan.line_key(row)] = _cycle_time().isoformat(timespec="seconds")
        if ended["state"] == verify_steps.WAITING:
            kept.append({**run, "state": WAITING, "retry_at": ended["retry_at"]})
    got["runs"] = kept


def _sort_new(world: World, main: str, got: dict[str, Any], rows: Sequence[Mapping[str, Any]]) -> None:
    """まだ仕分けていない行と、「手段が足りない」と仕分けた後に環境の設定が変わった行を AI で 1 回だけ仕分けて直し、AI が確かめられない行を
    元の Issue へ書く。今の行に無い仕分けは捨てる。"""
    keys = {verify_plan.line_key(r) for r in rows}
    got["sorts"] = {k: v for k, v in got["sorts"].items() if k in keys}
    unsorted = verify_plan.unsorted_rows(rows, got["sorts"], got["envs"])
    if not unsorted:
        return
    try:
        answers = world.sort_rows(main, unsorted, got["envs"])
    except Exception as exc:  # noqa: BLE001 外部コマンド: AI の失敗は、次の周で仕分け直す
        _warn(main, "仕分けられない", exc)
        return
    for row in unsorted:
        key = verify_plan.line_key(row)
        if key not in answers:
            continue
        sorted_ = verify_plan.settle_sort(row, answers[key], got["envs"])
        if sorted_["sort"] != verify_plan.VERIFIABLE:  # 仕分けを残すので、手段が足りない行（行は残る）も 1 回だけ書く
            try:
                world.apply_sort(main, row, sorted_)
            except Exception as exc:  # noqa: BLE001 外部コマンド: 書けなければ仕分けを残さず、次の周で仕分け直す
                _warn(main, f"#{row['issue']} の仕分けを書けない", exc)
                continue
        got["sorts"][key] = sorted_


def _in_runs(got: Mapping[str, Any]) -> set[str]:
    return {verify_plan.line_key(r) for run in got["runs"] for r in run["rows"]}


def _file_runs(world: World, main: str, got: dict[str, Any], rows: Sequence[Mapping[str, Any]]) -> None:
    """確かめられる行を環境ごとにまとめ、確かめの Issue を起票するか、流していない同じ環境の確かめの Issue へ足す。"""
    now = _cycle_time()
    taken = _in_runs(got)

    def fresh(row: Mapping[str, Any]) -> bool:
        key = verify_plan.line_key(row)
        at = got["tried"].get(key)
        return key not in taken and (at is None or (now - datetime.fromisoformat(at)).total_seconds() >= limits.seconds(RETRY))

    for environment, found in verify_plan.by_environment([r for r in rows if fresh(r)], got["sorts"]).items():
        plain = [{k: r[k] for k in ("issue", "text", "environment", "what")} for r in found]
        queued = next(
            (run for run in got["runs"] if run["environment"] == environment and run["state"] == QUEUED and not run["tries"]), None
        )
        try:
            if queued is not None:
                world.extend_verify(main, queued["issue"], environment, [*queued["rows"], *plain])
                queued["rows"] = [*queued["rows"], *plain]
            else:
                number = world.file_verify(main, environment, plain)
                got["runs"].append(
                    {"issue": number, "environment": environment, "rows": plain, "state": QUEUED, "retry_at": None, "tries": 0}
                )
        except Exception as exc:  # noqa: BLE001 外部コマンド: 起票できなければ次の周で起票し直す
            _warn(main, f"環境 {environment} の確かめの Issue を起票できない", exc)


def _read_watches(world: World, main: str, got: dict[str, Any]) -> None:
    """切り出した Issue の検知の行を `queue.count` の秒ごとに読み、正しく終わったら閉じ、期待と違ったら不具合を起票する。
    手段が足りない Issue の待つ行の掃除も、同じ秒ごとにする（行を足す機会が無いまま残る行を外す）。"""
    now = _cycle_time()
    if got["watch_at"] is not None and (now - datetime.fromisoformat(got["watch_at"])).total_seconds() < limits.seconds(
        start_waits.COUNT_EVERY
    ):
        return
    try:
        rows = world.watch_rows(main)
        got["watch"] = [r["number"] for r in rows]
        queries = list(dict.fromkeys(q for r in rows for q in verify_results.watch_queries(r["body"])))
        counts = world.watch_counts(main, queries) if queries else {}
        for row in rows:
            verdict = verify_results.watch_verdict(row["body"], counts)
            if verdict is not None:
                world.settle_watch(main, row["number"], verdict)
        world.prune_lacking(main)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 読めなければ次の時期に読み直す
        _warn(main, "切り出した Issue を読めない", exc)
        return
    got["watch_at"] = now.isoformat(timespec="seconds")


def verify_held(entry: Mapping[str, Any]) -> set[int]:
    """`ndf run` で流さない Issue: 確かめの Issue と、切り出した Issue。"""
    got = verify_of(entry)
    return {run["issue"] for run in got["runs"]} | set(got["watch"])


def verify_waiting_count(entry: Mapping[str, Any]) -> int:
    """待つステップで止めている `ndf verify` の数（上限に数えない）。"""
    got = verify_of(entry)
    return sum(1 for run in got["runs"] if run["state"] == WAITING)


def _pending_active(got: Mapping[str, Any], at: datetime) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]]]:
    """流せる確かめの Issue（待ち終わった続きを先に、流していない確かめの Issue を後に）と、AI のステップを流している確かめの Issue。"""
    ready = [r for r in got["runs"] if r["state"] == WAITING and datetime.fromisoformat(r["retry_at"]) <= at]
    pending = [*ready, *(r for r in got["runs"] if r["state"] == QUEUED)]
    return pending, [r for r in got["runs"] if r["state"] == RUNNING]


def picks(entry: Mapping[str, Any], limit: int, free: int, now: Optional[datetime] = None) -> list[int]:
    """空き `free` で、キューの新しい Issue より先に今起動する確かめの Issue。待ち終わった続きを先に、流していない確かめの Issue を後に、
    確かめのスロット（`verify.slots` を上限 `limit` の中に収めた数。確かめに必ず回す下限）と環境の `parallel` を超えずに選ぶ。"""
    got = verify_of(entry)
    pending, active = _pending_active(got, _cycle_time() if now is None else now)
    slots = verify_plan.effective_slots(int(got["slots"]), limit)
    return [r["issue"] for r in verify_plan.pick_verify_runs(pending, active, got["envs"], slots, free)]


def fill_picks(entry: Mapping[str, Any], free: int, started: Sequence[int], now: Optional[datetime] = None) -> list[int]:
    """キューの新しい Issue を起動した後に残った空き `free` で起動する確かめの Issue（#6532）。確かめのスロットの数を超えてよく、
    環境の `parallel` だけを守る。`started` はこの周に `picks` で起動する確かめの Issue（流しているものと数える）。`verify.slots` が 0 なら流さない。"""
    got = verify_of(entry)
    if int(got["slots"]) <= 0 or free <= 0:
        return []
    pending, active = _pending_active(got, _cycle_time() if now is None else now)
    taken = set(started)
    active = [*active, *(r for r in pending if r["issue"] in taken)]
    pending = [r for r in pending if r["issue"] not in taken]
    return [r["issue"] for r in verify_plan.pick_verify_runs(pending, active, got["envs"], len(active) + free, free)]


def settle_verify_launch(state: dict[str, Any], main: str, number: int, failed: Optional[str]) -> None:
    """起動の結果を計画へ写す。起動できなければ流すのを待たせたままにし、次の空きで流し直す。"""
    entry = state["repos"][main]
    got = entry[VERIFY] = verify_of(entry)
    for run in got["runs"]:
        if run["issue"] == number:
            if failed is None:
                run["state"] = RUNNING
            else:
                print(f"{main} の確かめの Issue #{number} を起動できない: {failed}", file=sys.stderr, flush=True)
