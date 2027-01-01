"""`ndf supervisor` の確かめのサイクル: マージ後に残る `check:` の行を集めて仕分け、環境ごとに確かめの Issue を起票して待機中のキューに入れ、
キューの順で `ndf verify` を流す（#6386。設計は docs/ndf/detail/queue-verify.md の「`ndf supervisor` から流す」）。

周ごとの読み取り（`observe`。`queue_observe` の中で、条件待ちを読んだ後に呼ぶ）:

1. 終わった `ndf verify` の結果を読む。待つステップで終わったものは、次に起動してよい時刻まで待たせる。続けて、確かめに行く前に、
   利用の記録で済んだ行を拾う（`observe_usage`・`verify_usage`。#6675）。チェックを付けた行は、この周の仕分けにも確かめの Issue にも入れない
2. 条件待ちの Issue の `check:` の行を集め（`verify_plan.checkable_rows`）、まだ仕分けていない行と、手段が足りないと仕分けた後に
   その環境の設定が変わった行だけを AI で仕分ける（周に 1 回まで。#6619）。
   AI が確かめられない行は、仕分けごとに元の Issue へ書く（`verify_results.apply_sort`）
3. 確かめられる行を環境ごとにまとめ、確かめの Issue（ラベル `ndf: verify`）を起票する。まだ流していない同じ環境の確かめの Issue があれば、そこへ足す。
   起票は開いている同じ題の Issue のうち計画の記録に無いものだけを使い回し（本文の行を書き直す。#6923）、計画に残る閉じた確かめの Issue は、起票の前に計画とキューから外す（#6643）。
   確かめの Issue に入れた行が次のバージョンの確認のまとめ へ移ったら（同じ文の行が別の Issue に現れ、元の行が無くなった）、起票し直さずに
   その確かめの Issue の行を移った先へ付け替え、移る前の行に書いた結果は移った先の行へ写す（#6961）。
   確かめられなかった・通らなかった行と、`ndf verify` が結果を出さずに終わることが上限の回数（`TRIES`）続いた行（#7550）は、
   `verify.retry` の秒が過ぎるまで集め直さない（AI を同じ行へ繰り返し使わない）。
   AI のステップが時間切れになった行は、集め直すときにマーカーを付け、次の回でほかの行と組ませない（#7188）。
   流すのを待つ確かめの Issue はキューの後ろに入れ、通常の Issue との並びが目安（3 : 2）からかたよったら並べ直す（`queue_order`。#6624）
4. 検証困難から切り出した Issue（ラベル `ndf: watch`）の検知の行を `queue.count` の秒ごとに読み、正しく終わったら閉じ、期待と違ったら不具合を起票する。
   同じ時に、「確かめの手段が足りない」の Issue の待つ行から、元の Issue が閉じた行と済んだ行を外す（#6572）

起動（`starts.plan_starts` が呼ぶ）は、待ち終わった続き（`resumes`）を新しい Issue より先に、流していない確かめの Issue をキューの順に
（`fits`）、どちらも環境の `parallel` の中で選ぶ。確かめのための別枠と下限は持たない（#6624）。`verify.enabled` が偽なら何もせず、
`check:` の行は人の作業待ちに残る。

環境の設定の `needs_env` の環境変数が 1 つでも渡っていない環境（`missing_env`）の行は、AI で仕分けず、確かめの Issue を起票せず、
待っている確かめの Issue も起動しない。足りないことは環境ごとに 1 回だけ人へ知らせ（`notices`）、渡った後の周で流す（#6665）。

変更が確かめる環境に届いていない行（`unarrived`。判定は `arrival`、読み取りは `arrival_world`）も同じに待たせ、まだ始めていない
確かめの Issue からは外す。周ごとに今の環境で決め直すので、前のバージョンへ戻すと待つ形に戻る（#7245）。

計画の項目は `verify`（設定の値・確かめの Issue・仕分け・試した時刻・切り出した Issue）にまとめる。

確かめが起票した Issue（通らなかった不具合・切り出した作業と検知・手段が足りない・検知で期待と違った不具合）は、周の終わりに
流してよい範囲へ入れる（`filed`。#6683）。
"""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Optional

from ndf.contracts import limits
from ndf.core import settings, tracker
from ndf.domains.queue import (
    arrival,
    filed,
    history,
    queue_order,
    start_waits,
    verify_plan,
    verify_results,
    verify_retry,
    verify_run,
    verify_steps,
    verify_usage,
)
from ndf.domains.queue.failures import drop_closed_failures
from ndf.domains.queue.shape import (
    CONTINUES,
    ESCALATED,
    HOLDS,
    ORDER,
    PEOPLE,
    RUNNING,
    STUCK_KIND,
    UNBLOCK,
    VERIFY,
    VERIFY_FILED,
    VERIFYING,
    WAITING,
    WAITS,
    drop_rows,
    escalated_rows,
)
from ndf.domains.queue.verify_plan import new_verify, verify_of
from ndf.domains.run import ai, release_checks, remeasure
from ndf.domains.run.spend import Spend

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 起動の種類（起動するサブコマンドの名前と同じ）
KIND = verify_run.TOOL
# 確かめの Issue の状態: 流すのを待つ（流していない）・流している（`shape.RUNNING`）・待つステップで終わった（`shape.WAITING`）
QUEUED = VERIFY_FILED
# 結果を出さずに終わった `ndf verify` を流し直す回数の上限
TRIES = 3


def _cycle_time() -> datetime:
    return datetime.now(timezone.utc)


def _warn(main: str, what: str, exc: Exception) -> None:
    print(f"{main} の確かめのサイクル: {what}: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)


def observe_verify(world: World, main: str, entry: dict[str, Any]) -> bool:
    """確かめのサイクルの周ごとの読み取り。外の操作の失敗は、計画を止めずに次の周でやり直す。終わった `ndf verify` に、待ち終わったかを
    見ただけでないものがあれば真（`_read_verify_ends`）。"""
    got = entry[VERIFY] = {**verify_of(entry), "effects": []}
    _fold_runs(world, main, got)
    moved = _read_verify_ends(world, main, entry, got)
    if entry["leaving"]:
        return moved
    try:
        got["enabled"], got["envs"] = world.verify_settings(main)
    except settings.SettingsError as exc:  # 読めない間は確かめを起動しない（既定へ倒さない）
        got["enabled"] = False
        _warn(main, "設定を読めない", exc)
    got["missing_env"] = verify_plan.missing_env(got["envs"], os.environ) if got["enabled"] else {}
    if got["enabled"]:
        started = {verify_plan.line_key(r) for run in got["runs"] if not _unstarted(run) for r in run["rows"]}
        got["unarrived"] = unarrived(world, main, [r for r in _due_checks(entry) if verify_plan.line_key(r) not in started])
        _measure_effects(world, main, entry, got)  # AI を呼ぶ前に、スクリプトで測れる行を済ませる（#7962）
        observe_usage(world, main, entry, got)  # 確かめに行く前に、利用の記録で済んだ行を拾う（#6675）
        rows = [r for r in _due_checks(entry) if not remeasure.is_records(r["text"])]
        _drop_closed(world, main, entry, got)
        _follow_moves(world, main, got, rows)
        _unfile_unarrived(world, main, got)
        _sort_new(world, main, entry, got, rows)
        _file_runs(world, main, got, rows)
        _read_watches(world, main, entry, got)
    _sync_queue(entry, got)
    return moved


def unarrived(world: World, main: str, rows: Sequence[Mapping[str, Any]]) -> dict[str, arrival.Wait]:
    """確かめる行 `rows` のうち、変更が確かめる環境に届いていないものの、行のキー → 待っているものと説明（#7245）。毎回、今の環境で
    決めるので、前のバージョンへ戻せば待つ形に戻る。読めなければ、どの行も届いていないとする。"""
    try:
        return dict(world.arrivals(main, rows))
    except Exception as exc:  # noqa: BLE001 外部コマンド: 読めなければ確かめを始めず、次の周で読み直す
        _warn(main, "変更が届いたかを読めない", exc)
        unread = arrival.held_until(arrival.ARRIVAL, f"届いたかを読めない: {type(exc).__name__}: {exc}")
        return {verify_plan.line_key(r): unread for r in rows}


def _due_checks(entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """まだ済んでいない `check:` の行。日が来ていない行は待たせる（#6713）。"""
    return remeasure.due_rows(verify_plan.checkable_rows(entry[WAITS]), _cycle_time().date())


def _measure_effects(world: World, main: str, entry: dict[str, Any], got: dict[str, Any]) -> None:
    """日が来て変更も届いた `ndf-records` の行を、AI を呼ばずに測って元の Issue と提案の台帳へ書く（#7962）。測れない理由が決まらない失敗
    （提案の台帳を読めないなど）の行は残し、次の周で測り直す。"""
    for row in _due_checks(entry):
        if not remeasure.is_records(row["text"]) or verify_plan.line_key(row) in got["unarrived"]:
            continue
        try:
            written = world.measure_effect(main, row)
        except Exception as exc:  # noqa: BLE001 外部コマンド: 次の周で測り直す
            _warn(main, f"{tracker.shown_ref(main, row['issue'])} の提案の効き目を測れない", exc)
            continue
        _keep_effects(got, [{"issue": row["issue"], **written}])
        _mark_met(entry, {(row["issue"], row["text"])})


def _keep_effects(got: dict[str, Any], results: Sequence[Mapping[str, Any]]) -> None:
    """行の結果 `results` のうち、Vision への提案の効き目が決まったものを、この周の知らせに足す。"""
    found = [{"issue": r["issue"], verify_results.EFFECT: r[verify_results.EFFECT]} for r in results if verify_results.EFFECT in r]
    got["effects"] = [*got["effects"], *found]


def _unfile_unarrived(world: World, main: str, got: dict[str, Any]) -> None:
    """まだ始めていない確かめの Issue から、変更が届いていない行を外す（届いた後の周で起票し直す）。全部の行が届いていない確かめの Issue は
    そのまま待たせる（`_held_for_arrival`）。始めた確かめは戻さない。"""
    for run in got["runs"]:
        late = {(r["issue"], r["text"]) for r in run["rows"] if verify_plan.line_key(r) in got["unarrived"]}
        if late and len(late) < len(run["rows"]):
            _drop_from_runs(world, main, {"runs": [run]}, late)


def _unstarted(run: Mapping[str, Any]) -> bool:
    """`ndf verify` をまだ 1 度も起動していない確かめの Issue か（落ちて流し直すものは始めている）。"""
    return run["state"] == QUEUED and not run["tries"]


def _held_for_arrival(got: Mapping[str, Any], run: Mapping[str, Any]) -> bool:
    """変更が届くのを待つので、確かめの Issue を始めないか。始めた確かめの行は `unarrived` に入らない。"""
    return any(verify_plan.line_key(r) in got["unarrived"] for r in run["rows"])


def _write_matches(
    world: World, main: str, rows: Sequence[Mapping[str, Any]], answers: Mapping[str, Any], ids: Mapping[str, str]
) -> tuple[list[dict[str, Any]], Optional[str]]:
    """検査を通した回答を元の Issue に書く。書いた結果と、書けずにやめた理由。"""
    written: list[dict[str, Any]] = []
    for rid, row in verify_usage.row_ids(rows).items():
        settled = verify_usage.settle_match(row, answers[rid], ids) if rid in answers else None
        if settled is None:
            continue
        try:
            written.append({"issue": row["issue"], "text": row["text"], **world.apply_usage(main, row, settled)})
        except Exception as exc:  # noqa: BLE001 外部コマンド: 書けなければ位置を進めず、次の周で書き直す（同じ結果を 2 回書いても 1 回と同じ）
            _warn(main, f"{tracker.shown_ref(main, row['issue'])} に利用の記録の確かめを書けない", exc)
            return written, f"{tracker.shown_ref(main, row['issue'])} に書けない: {type(exc).__name__}: {exc}"
    return written, None


def _rows_to_observe(entry: Mapping[str, Any], got: Mapping[str, Any]) -> list[dict[str, Any]]:
    """利用の記録と突き合わせる行。届く前の記録では確かめず（#7245）、`ndf-records` の行は AI に渡さない（#7962）。"""
    due = remeasure.due_rows(verify_usage.rows_to_match(entry[WAITS]), _cycle_time().date())
    return [r for r in due if verify_plan.line_key(r) not in got["unarrived"] and not remeasure.is_records(r["text"])]


def observe_usage(world: World, main: str, entry: dict[str, Any], got: dict[str, Any]) -> list[dict[str, Any]]:
    """利用の記録で拾う（`ndf verify --usage`。#6675）: 確認の Issue の済んでいない行と、読んだ位置から後に増えた利用の記録を、AI に 1 回で
    突き合わせさせ、スクリプトが検査を通した回答を `verify_results.apply_result` で元の Issue に書く。チェックを付けた行は、この周の条件待ちで
    済んだことにし、流していない確かめの Issue からも外す（確かめに行かない）。

    行が無いか、増えた記録が無ければ AI を呼ばない。AI か書き込みが失敗したら読んだ位置を進めず、後の周で同じ記録を渡し直す（AI の失敗が
    続けば間隔を延ばし、上限の回数でやめる。`verify_retry`）。書いた結果を返す。"""
    rows = _rows_to_observe(entry, got)
    if not rows:
        return []
    try:
        records, read_to = world.usage_records(main, got["usage_at"])
    except Exception as exc:  # noqa: BLE001 ファイル: 読めなければ次の周で読み直す
        _warn(main, "利用の記録を読めない", exc)
        return []
    if not records:
        got["usage_at"] = read_to
        return []
    material = verify_retry.material_digest(sorted(verify_plan.line_key(r) for r in rows), [r.text for r in records])
    if verify_retry.held(got["ai_failures"][verify_retry.MATCHING], material, _cycle_time()):
        return []
    clock = time.monotonic()
    try:
        answers, usage = world.match_usage(main, rows, records)
    except Exception as exc:  # noqa: BLE001 外部コマンド: AI の失敗は、待った後の周で同じ記録を渡し直す
        _warn(main, "利用の記録と突き合わせられない", exc)
        verify_retry.note_failed(got, verify_retry.MATCHING, material, exc, _cycle_time())
        used = exc.spent if isinstance(exc, ai.Failed) else Spend()  # 失敗した呼び出しにも使用量がある
        _note_usage(entry, clock, verify_usage.match_counts(len(rows), len(records), {}, 0), f"{type(exc).__name__}: {exc}", used.fields())
        return []
    verify_retry.note_succeeded(got, verify_retry.MATCHING)
    written, error = _write_matches(world, main, rows, answers, verify_usage.evidence_ids(records))
    _note_usage(entry, clock, verify_usage.match_counts(len(rows), len(records), answers, len(written)), error, usage)
    _keep_effects(got, written)
    for w in written:
        filed.note_filed(entry, [w.get("filed")], w["issue"])  # 通らなかった行の不具合も範囲へ入れる（#6683）
    if error is not None:
        return written
    done = {(w["issue"], w["text"]) for w in written if w["checked"]}
    _mark_met(entry, done)
    _drop_from_runs(world, main, got, done)
    got["usage_at"] = read_to
    return written


def _note_usage(entry: dict[str, Any], clock: float, reason: str, error: Optional[str], usage: Mapping[str, Any]) -> None:
    """AI に突き合わせさせた 1 回を、内訳と使用量を添えて計画の履歴に残す（周の終わりに `history.write_ended` が書く。#6966）。"""
    history.keep_ended(entry, history.Row(history.USAGE, history.END, None, time.monotonic() - clock, reason, error, usage))


def usage_once(world: World, main: str) -> list[dict[str, Any]]:
    """`ndf verify --usage` を人や任せた AI が打ったときの 1 回: 条件待ちの Issue を読み（`after:`・`count:` も 1 回読む）、新しい順に
    `verify.usage` の件数の記録で拾う。計画の読んだ位置は進めない（同じ記録をもう一度渡しても、書く結果は 1 回と同じ）。書いた結果を返す。"""
    waits = start_waits.refreshed_waits(world.waiting_rows(main), [])
    refs, queries = start_waits.due_reads(waits, _cycle_time(), 0)
    if refs or queries:
        start_waits.mark_reads(waits, *world.condition_states(main, refs, queries), _cycle_time().isoformat(timespec="seconds"))
    late = unarrived(world, main, verify_plan.checkable_rows(waits))
    return observe_usage(world, main, {WAITS: waits}, {**new_verify(), "unarrived": late})


def _mark_met(entry: dict[str, Any], done: set[tuple[int, str]]) -> None:
    """チェックを付けた行を、この周の条件待ちで済んだことにする（仕分けにも確かめの Issue にも入れない）。"""
    for wait in entry[WAITS]:
        for c in wait["awaiting"]:
            if (wait["issue"], c["text"]) in done:
                c["met"] = True


def _drop_from_runs(world: World, main: str, got: dict[str, Any], done: set[tuple[int, str]]) -> None:
    """流していない確かめの Issue から、利用の記録で済んだ行を外す。"""
    for run in got["runs"]:
        kept = [r for r in run["rows"] if (r["issue"], r["text"]) not in done]
        if run["state"] != QUEUED or len(kept) == len(run["rows"]):
            continue
        try:
            world.extend_verify(main, run["issue"], run["environment"], kept)
            run["rows"] = kept
        except Exception as exc:  # noqa: BLE001 外部コマンド: 外せなければ、ndf verify が確かめ直す（結果は同じ行に重ねない）
            _warn(main, f"確かめの Issue {tracker.shown_ref(main, run['issue'])} から済んだ行を外せない", exc)


def _sync_queue(entry: dict[str, Any], got: Mapping[str, Any]) -> None:
    """流すのを待つ確かめの Issue をキューに揃える（#6624）。キューに無ければ後ろに足し、足したら通常の Issue との並びのかたよりを
    直す（人が並べた Issue は動かさない）。確かめを流さない設定の間は、キューから外す（確かめの Issue は残り、流す設定に戻すと入り直す）。"""
    filed = [run["issue"] for run in got["runs"] if run["state"] == QUEUED]
    if not got["enabled"]:
        entry["queue"] = [n for n in entry["queue"] if n not in filed]
        return
    added = [n for n in filed if n not in entry["queue"]]
    if added:
        queue = [*entry["queue"], *added]
        entry["queue"] = queue_order.balance(queue, set(filed), set(entry[ORDER]))


# 同じ番号の記録が重なったとき、残す記録の状態の順（前に来るほど残す）
_KEEP_FIRST = (RUNNING, WAITING, QUEUED)


def _kept_runs(runs: Sequence[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """番号ごとに、`_KEEP_FIRST` の前の状態の記録を 1 件残す。並びは番号が最初に出た順。"""
    kept: dict[int, dict[str, Any]] = {}
    for run in runs:
        other = kept.get(run["issue"])
        if other is None or _KEEP_FIRST.index(run["state"]) < _KEEP_FIRST.index(other["state"]):
            kept[run["issue"]] = run
    return kept


def _fold_runs(world: World, main: str, got: dict[str, Any]) -> None:
    """前のバージョンが同じ確かめの Issue を使い回して重ねた記録（#6923）を 1 番号 1 件に畳む。残すのは流している・待つステップ・流すのを待つの順に
    前の状態の記録で、行は Issue の本文の確かめる行に合わせる。本文に無い行は確かめの Issue から外れるので、この周の起票で新しい確かめの Issue に入る。
    本文を読めなければ、残す記録の行のままにする。"""
    numbers = [run["issue"] for run in got["runs"]]
    doubled = {n for n in numbers if numbers.count(n) > 1}
    if not doubled:
        return
    folded = _kept_runs(got["runs"])
    for number in doubled:
        run = folded[number]
        try:
            listed = {(r["issue"], r["text"]) for r in world.verify_rows(main, number)}
        except Exception as exc:  # noqa: BLE001 外部コマンド: 読めなければ残す記録の行のままにする
            _warn(main, f"確かめの Issue {tracker.shown_ref(main, number)} の本文を読めない", exc)
            continue
        rows = {(r["issue"], r["text"]): r for other in got["runs"] if other["issue"] == number for r in other["rows"]}
        folded[number] = {**run, "rows": [r for key, r in rows.items() if key in listed]}
    got["runs"] = list(folded.values())


def _read_verify_ends(world: World, main: str, entry: dict[str, Any], got: dict[str, Any]) -> bool:
    """流していた `ndf verify` が終わっていれば結果を読む。待つステップで終わったら待たせ、済んだら外す。行の結果を書いた・手順を終えた・
    落ちたものが 1 つでもあれば真、待ち終わったかを見ただけなら偽（#7042）。"""
    kept, moved = [], False
    for run in got["runs"]:
        if run["state"] != RUNNING or world.verifying(main, run["issue"]):
            kept.append(run)
            continue
        ended = world.verify_result(main, run["issue"])
        error = f"{KIND} が結果を出さずに終わった" if ended is None else None
        history.note_end(entry, KIND, f"#{run['issue']}", error, history.child_usage(ended))
        moved = moved or ended is None or ended["state"] != verify_steps.WAITING or bool(ended["results"])
        if ended is None:  # 結果を出さずに落ちた。記録から続きを流し直す
            if run["tries"] + 1 < TRIES:
                kept.append({**run, "state": QUEUED, "tries": run["tries"] + 1})
            else:
                _give_up(world, main, got, run, f"ndf {KIND} が結果を出さずに終わった（{TRIES} 回続き、流し直しの上限に達した）")
            continue
        _take_results(world, main, entry, got, run, ended["results"])
        if ended["state"] == verify_steps.WAITING:
            kept.append({**run, "state": WAITING, "retry_at": ended["retry_at"]})
    got["runs"] = kept
    return moved


def _give_up(world: World, main: str, got: dict[str, Any], run: Mapping[str, Any], reason: str) -> None:
    """流し直しの上限に達した確かめの Issue `run` の行を、理由 `reason` を残して `verify.retry` の秒が過ぎるまで集め直さない（#7550）。
    計画から外れた Issue を `ndf run` で流さないよう閉じる。行は、集め直すときに新しい確かめの Issue へ入る。"""
    now = _cycle_time().isoformat(timespec="seconds")
    for row in run["rows"]:
        key = verify_plan.line_key(row)
        got["tried"][key], got["crashed"][key] = now, reason
    try:
        world.close(main, run["issue"], "流し直しの上限", reason)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 閉じられなくても行は待たせる。開いたままの Issue は集め直すときに使い回す
        _warn(main, f"確かめの Issue {tracker.shown_ref(main, run['issue'])} を閉じられない", exc)


def _take_results(
    world: World, main: str, entry: dict[str, Any], got: dict[str, Any], run: Mapping[str, Any], results: Sequence[Mapping[str, Any]]
) -> None:
    """`ndf verify` の行の結果 `results` を計画へ写す（起票したもの・移った先の行の結果・集め直すのを待つ行）。"""
    for row in results:
        filed.note_filed(entry, [row.get("filed")], row["issue"])  # 前のバージョンの結果の行は起票を持たない
    _keep_effects(got, results)
    copied = _copy_moved(world, main, run, results)
    for row in copied:
        filed.note_filed(entry, [row.get("filed")], row["issue"])
    _mark_met(entry, {(row["issue"], row["text"]) for row in copied if row["checked"]})  # 写して済んだ行を、この周に起票し直さない
    late = {verify_plan.line_key(r) for r in [*results, *copied] if r.get(verify_results.TIMED_OUT)}  # 前のバージョンの結果の行は持たない
    got["late"].update(
        {key: (got["late"][key] if key in got["late"] else 0) + 1 for key in late}
    )  # 1 回の ndf verify で 2 つのステップが時間切れになっても 1 回と数える
    got["forms"].update(
        {verify_plan.line_key(r): r[verify_results.NEXT_FORM] for r in [*results, *copied] if verify_results.NEXT_FORM in r}
    )
    for row in [*results, *copied]:  # 写した行も、`verify.retry` の秒が過ぎるまで集め直さない
        if row["result"] in (verify_results.UNVERIFIED, verify_results.FAILED):
            got["tried"][verify_plan.line_key(row)] = _cycle_time().isoformat(timespec="seconds")


def _moved_rows(rows: Sequence[dict[str, Any]], by_text: Mapping[str, Mapping[str, Any]], current: set[str]) -> list[dict[str, Any]]:
    """確かめの Issue の行 `rows` のうち、元の行が今の行 `current` に無く、同じ文の行が別の Issue にある（`by_text`）ものを、移った先の
    Issue へ付け替えた行。移った行が無ければ `rows` のまま。"""
    out = []
    for row in rows:
        moved = by_text.get(_same_text(row))
        gone = verify_plan.line_key(row) not in current
        out.append({**row, "issue": moved["issue"]} if gone and moved is not None and moved["issue"] != row["issue"] else row)
    return out


def _same_text(row: Mapping[str, Any]) -> str:
    return " ".join(str(row["text"]).split())


def _follow_moves(world: World, main: str, got: dict[str, Any], rows: Sequence[Mapping[str, Any]]) -> None:
    """確かめの Issue に入れた行が次のバージョンの確認のまとめ へ移ったら、新しく起票せずに行を移った先へ付け替える（#6961）。仕分けと
    試した時刻も移った先の行へ引き継ぐ（AI で仕分け直さない）。確かめの Issue の本文の行も書き換え、次の回の `ndf verify` は移った先へ
    結果を書く。書き換えられなくても、移る前の行に書いた結果は終わったときに写す（`_copy_moved`）。"""
    current = {verify_plan.line_key(r) for r in rows}
    taken = _in_runs(got)
    by_text = {_same_text(r): r for r in rows if verify_plan.line_key(r) not in taken}
    for run in got["runs"]:
        moved = _moved_rows(run["rows"], by_text, current)
        if moved == run["rows"]:
            continue
        _carry_keys(got, run["rows"], moved)
        run["rows"] = moved
        try:
            world.extend_verify(main, run["issue"], run["environment"], moved)
        except Exception as exc:  # noqa: BLE001 外部コマンド: 書き換えられなければ、終わったときに結果を写す
            _warn(main, f"確かめの Issue {tracker.shown_ref(main, run['issue'])} の移った行を書き換えられない", exc)


def _carry_keys(got: dict[str, Any], rows: Sequence[Mapping[str, Any]], moved: Sequence[Mapping[str, Any]]) -> None:
    """移る前の行 `rows` の仕分けと試した時刻を、移った先の行 `moved`（同じ並び）へ引き継ぐ。"""
    keys = {verify_plan.line_key(old): verify_plan.line_key(new) for old, new in zip(rows, moved)}
    for kept in (got["sorts"], got["tried"], got["crashed"], got["late"], got["forms"]):
        for old, new in keys.items():
            if old != new and old in kept:
                kept[new] = kept.pop(old)


def _copy_moved(world: World, main: str, run: Mapping[str, Any], results: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """`ndf verify` が移る前の行に書いた結果 `results` を、確かめの Issue `run` の移った先の行へ写し、写した結果を返す（#6961）。"""
    rows = {_same_text(r): r for r in run["rows"]}
    copied = []
    for result in results:
        row = rows.get(_same_text(result))
        if row is None or row["issue"] == result["issue"]:
            continue
        try:
            got = world.copy_verified(main, run, row, result)
            copied.append({"issue": row["issue"], "text": row["text"], **got, **verify_results.timeout_marks(result)})
        except Exception as exc:  # noqa: BLE001 外部コマンド: 写せなければ移った先の行は残り、次の確かめで確かめ直す
            _warn(main, f"{tracker.shown_ref(main, row['issue'])} へ確かめの結果を写せない", exc)
    return copied


def _drop_closed(world: World, main: str, entry: dict[str, Any], got: dict[str, Any]) -> None:
    """流していない確かめの Issue のうち閉じたもの（人が閉じた・前の計画が閉じた Issue を使い回した。#6643）を計画とキューから外す。
    その行は確かめの Issue から外れるので、この周の起票で新しい確かめの Issue に入り直す。"""
    closed = set()
    for run in got["runs"]:
        if run["state"] == RUNNING:
            continue
        try:
            if world.issue_closed(main, run["issue"]):
                closed.add(run["issue"])
        except Exception as exc:  # noqa: BLE001 外部コマンド: 読めなければ外さず、次の周で読み直す
            _warn(main, f"確かめの Issue {tracker.shown_ref(main, run['issue'])} が閉じたかを読めない", exc)
    if closed:
        got["runs"] = [run for run in got["runs"] if run["issue"] not in closed]
        entry["queue"] = [n for n in entry["queue"] if n not in closed]


def _sort_new(world: World, main: str, entry: dict[str, Any], got: dict[str, Any], rows: Sequence[Mapping[str, Any]]) -> None:
    """まだ仕分けていない行と、「手段が足りない」と仕分けた後に環境の設定が変わった行を AI で 1 回だけ仕分けて直し、AI が確かめられない行を
    元の Issue へ書く。今の行に無い仕分けは捨てる。AI の失敗が続けば間隔を延ばし、上限の回数でやめる（`verify_retry`）。"""
    keys = {verify_plan.line_key(r) for r in rows}
    got["sorts"] = {k: v for k, v in got["sorts"].items() if k in keys}
    # 手段の環境変数が無い環境の行と、変更が届いていない行は AI に渡さない
    ready = [r for r in rows if r["environment"] not in got["missing_env"] and verify_plan.line_key(r) not in got["unarrived"]]
    unsorted = verify_plan.unsorted_rows(ready, got["sorts"], got["envs"])
    if not unsorted:
        return
    unsorted_keys = sorted(verify_plan.line_key(r) for r in unsorted)
    material = verify_retry.material_digest(unsorted_keys, got["envs"])
    if verify_retry.held(got["ai_failures"][verify_retry.SORTING], material, _cycle_time()):
        return
    try:
        answers = world.sort_rows(main, unsorted, got["envs"])
        if answers.keys().isdisjoint(unsorted_keys):  # 1 行も進まないまま成功と数えると、毎周呼び直す
            raise ValueError("回答に、仕分ける行が 1 つも無い")
    except Exception as exc:  # noqa: BLE001 外部コマンド: AI の失敗は、待った後の周で仕分け直す
        _warn(main, "仕分けられない", exc)
        verify_retry.note_failed(got, verify_retry.SORTING, material, exc, _cycle_time())
        return
    verify_retry.note_succeeded(got, verify_retry.SORTING)
    _write_sorts(world, main, entry, got, unsorted, answers)


def _write_sorts(
    world: World,
    main: str,
    entry: dict[str, Any],
    got: dict[str, Any],
    rows: Sequence[Mapping[str, Any]],
    answers: Mapping[str, Mapping[str, Any]],
) -> None:
    """AI の仕分け `answers` を直して残し、AI が確かめられない行を元の Issue へ書く。回答に無い行は次の周で仕分け直す。"""
    for row in rows:
        key = verify_plan.line_key(row)
        if key not in answers:
            continue
        sorted_ = verify_plan.settle_sort(row, answers[key], got["envs"])
        if sorted_["sort"] != verify_plan.VERIFIABLE:  # 仕分けを残すので、手段が足りない行（行は残る）も 1 回だけ書く
            try:
                written = world.apply_sort(main, row, sorted_)
                filed.note_filed(entry, [written["filed"]], row["issue"])
                _keep_effects(got, [{"issue": row["issue"], **written}])
            except Exception as exc:  # noqa: BLE001 外部コマンド: 書けなければ仕分けを残さず、次の周で仕分け直す
                _warn(main, f"{tracker.shown_ref(main, row['issue'])} の仕分けを書けない", exc)
                continue
        got["sorts"][key] = sorted_


def _in_runs(got: Mapping[str, Any]) -> set[str]:
    return {verify_plan.line_key(r) for run in got["runs"] for r in run["rows"]}


def _file_runs(world: World, main: str, got: dict[str, Any], rows: Sequence[Mapping[str, Any]]) -> None:
    """確かめられる行を環境ごとにまとめ、確かめの Issue を起票するか、流していない同じ環境の確かめの Issue へ足す。起票は計画の記録に
    ある確かめの Issue を使い回さない（流している・待つステップで止めている Issue の本文は書き換えず、足した行を確かめないため。#6923）。"""
    now = _cycle_time()
    taken = _in_runs(got)

    def fresh(row: Mapping[str, Any]) -> bool:
        key = verify_plan.line_key(row)
        at = got["tried"].get(key)
        if row["environment"] in got["missing_env"] or key in got["unarrived"]:  # 手段の環境変数が渡り、変更が届くまで起票しない
            return False
        if verify_plan.next_form(got, key) == verify_plan.STOPPED:  # 場面ごとに分けても収まらない行は、文が変わるまで流さない（#7348）
            return False
        return key not in taken and (at is None or now >= verify_plan.regather_at(at))

    for environment, found in verify_plan.by_environment([r for r in rows if fresh(r)], got["sorts"]).items():
        plain = [
            {
                **{k: r[k] for k in ("issue", "text", "environment", "what")},
                **({form: True} if (form := verify_plan.next_form(got, verify_plan.line_key(r))) is not None else {}),
            }
            for r in found
        ]
        queued = next(
            (run for run in got["runs"] if run["environment"] == environment and run["state"] == QUEUED and not run["tries"]), None
        )
        try:
            if queued is not None:
                world.extend_verify(main, queued["issue"], environment, [*queued["rows"], *plain])
                queued["rows"] = [*queued["rows"], *plain]
            else:
                number = world.file_verify(main, environment, plain, {run["issue"] for run in got["runs"]})
                got["runs"].append(
                    {"issue": number, "environment": environment, "rows": plain, "state": QUEUED, "retry_at": None, "tries": 0}
                )
        except Exception as exc:  # noqa: BLE001 外部コマンド: 起票できなければ次の周で起票し直す
            _warn(main, f"環境 {environment} の確かめの Issue を起票できない", exc)
            continue
        for row in plain:  # 集め直した行は、前の上限の理由を持たない
            got["crashed"].pop(verify_plan.line_key(row), None)


def _read_watches(world: World, main: str, entry: dict[str, Any], got: dict[str, Any]) -> None:
    """切り出した Issue の検知の行を `queue.count` の秒ごとに読み、正しく終わったら閉じ、期待と違ったら不具合を起票する。
    手段が足りない Issue の待つ行の掃除も、同じ秒ごとにする（行を足す機会が無いまま残る行を外す）。"""
    now = _cycle_time()
    if got["watch_at"] is not None and (now - datetime.fromisoformat(got["watch_at"])).total_seconds() < limits.seconds(
        start_waits.COUNT_EVERY
    ):
        return
    try:
        rows = world.watch_rows(main)
        queries = list(dict.fromkeys(q for r in rows for q in verify_results.watch_queries(r["body"])))
        counts = world.watch_counts(main, queries) if queries else {}
        for row in rows:
            verdict = verify_results.watch_verdict(row["body"], counts)
            if verdict is not None:
                filed.note_filed(entry, [world.settle_watch(main, row["number"], verdict)], row["number"])
        world.prune_lacking(main)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 読めなければ次の時期に読み直す
        _warn(main, "切り出した Issue を読めない", exc)
        return
    got["watch_at"] = now.isoformat(timespec="seconds")


def read_watched(world: World, main: str, entry: dict[str, Any]) -> None:
    """切り出した Issue の番号を計画へ写す。検知の間隔を待たず、確かめを流さない設定でも読む。読めなければ前の値のまま続ける（#6890）。"""
    try:
        entry[VERIFY] = {**verify_of(entry), "watch": [r["number"] for r in world.watch_rows(main)]}
    except Exception as exc:  # noqa: BLE001 外部コマンド: 読めなければ次の周で読み直す
        _warn(main, "切り出した Issue の番号を読めない", exc)


def watched_issues(entry: Mapping[str, Any]) -> set[int]:
    """検証困難から切り出した Issue。検知だけを行い、`ndf run` では流さない。"""
    return set(verify_of(entry)["watch"])


def drop_watched(entry: dict[str, Any]) -> None:
    """切り出した Issue を、キュー・止まり・待ち・人への質問・続いた失敗から外す。検知は GitHub の一覧から読むので続く（#6890）。"""
    watched = watched_issues(entry)
    if not watched:
        return
    for key in ("queue", UNBLOCK, PEOPLE):
        entry[key] = [n for n in entry[key] if n not in watched]
    for key in ("stuck", "asks", WAITS, VERIFYING, CONTINUES, HOLDS):
        if key in entry:  # 前の形の計画の途中の周には無い項目がある
            drop_rows(entry, key, watched)
    drop_closed_failures(entry, watched)
    entry[ESCALATED] = [e for e in escalated_rows(entry) if e["kind"] != STUCK_KIND or e["issue"] not in watched]


def verify_held(entry: Mapping[str, Any]) -> set[int]:
    """`ndf run` で流さない Issue: 流している・待たせている確かめの Issue と、切り出した Issue。流すのを待つ確かめの Issue は、キューの順に
    `ndf verify` で流す（`kind_of`）。"""
    got = verify_of(entry)
    return {run["issue"] for run in got["runs"] if run["state"] != QUEUED} | watched_issues(entry)


def kind_of(entry: Mapping[str, Any], number: int) -> Optional[str]:
    """キューの Issue `number` を流す種類。流すのを待つ確かめの Issue なら `ndf verify`（`KIND`）、ほかは None（`ndf run`）。"""
    return KIND if any(r["issue"] == number and r["state"] == QUEUED for r in verify_of(entry)["runs"]) else None


def verify_waiting_count(entry: Mapping[str, Any]) -> int:
    """待つステップで止めている `ndf verify` の数（上限に数えない）。"""
    got = verify_of(entry)
    return sum(1 for run in got["runs"] if run["state"] == WAITING)


def verified_origins(entry: Mapping[str, Any]) -> dict[int, dict[str, Any]]:
    """確認の Issue の番号 → 確かめる元の Issue の番号（重ねず、小さい順）の `verifies`。確かめの Issue は環境の名前 `environment` も持つ（#6667）。
    バージョンの確認のまとめは、確認がまだ残る元の Issue だけを持ち、行ごとに環境が違うので `environment` を持たない（#6720）。"""
    summaries = {
        w["issue"]: {"verifies": release_checks.row_origins(c["text"] for c in start_waits.unmet_of(w))}
        for w in entry[WAITS]
        if w.get("confirms")
    }
    return summaries | {
        run["issue"]: {"verifies": sorted({r["issue"] for r in run["rows"]}), "environment": run["environment"]}
        for run in verify_of(entry)["runs"]
    }


def running_verifies(entry: Mapping[str, Any]) -> list[int]:
    """`ndf verify` が AI のステップを流している確かめの Issue（キューと流している ndf run の外にある）。"""
    return [run["issue"] for run in verify_of(entry)["runs"] if run["state"] == RUNNING]


def waiting_verifies(entry: Mapping[str, Any]) -> list[tuple[int, str]]:
    """待つステップで止めている確かめの Issue と、次に起動してよい時刻。"""
    return [(run["issue"], run["retry_at"]) for run in verify_of(entry)["runs"] if run["state"] == WAITING]


def _active(got: Mapping[str, Any], taken: Sequence[int] = ()) -> list[Mapping[str, Any]]:
    """AI のステップを流している確かめの Issue と、この周に起動すると決めた確かめの Issue `taken`。"""
    return [r for r in got["runs"] if r["state"] == RUNNING or r["issue"] in taken]


def resumes(entry: Mapping[str, Any], free: int, now: Optional[datetime] = None) -> list[int]:
    """空き `free` で、キューの新しい Issue より先に今起動する、待ち終わった `ndf verify` の続き（環境の `parallel` の中）。"""
    got = verify_of(entry)
    at = _cycle_time() if now is None else now
    ready = [
        r
        for r in got["runs"]
        if r["state"] == WAITING and datetime.fromisoformat(r["retry_at"]) <= at and r["environment"] not in got["missing_env"]
    ]
    return [r["issue"] for r in verify_plan.pick_verify_runs(ready, _active(got), got["envs"], free)]


def busy_environment(entry: Mapping[str, Any], number: int, taken: Sequence[int] = ()) -> Optional[str]:
    """キューの確かめの Issue `number` の環境が `parallel` に達しているか、手段の環境変数が足りなくて今流せなければ、その環境の名前。流せるか確かめの Issue でなければ None。
    `taken` はこの周に起動すると決めた確かめの Issue（流しているものと数える）。"""
    got = verify_of(entry)
    run = next((r for r in got["runs"] if r["issue"] == number and r["state"] == QUEUED), None)
    if run is None or (run["environment"] not in got["missing_env"] and verify_plan.fits(run, _active(got, taken), got["envs"])):
        return None
    return str(run["environment"])


def held_for_arrival(entry: Mapping[str, Any], number: int) -> bool:
    """キューの確かめの Issue `number` を、変更が確かめる環境に届くまで始めないか（#7245）。"""
    got = verify_of(entry)
    return any(run["issue"] == number and _held_for_arrival(got, run) for run in got["runs"])


def verify_blocked(entry: Mapping[str, Any], number: int, taken: Sequence[int] = ()) -> bool:
    """キューの確かめの Issue `number` を今は流せないか（環境が空かない・手段が足りない・変更が届いていない）。"""
    return busy_environment(entry, number, taken) is not None or held_for_arrival(entry, number)


def arrivals_by_issue(entry: Mapping[str, Any]) -> dict[int, list[dict[str, str]]]:
    """変更が届くのを待つ `check:` の行を持つ Issue（元の Issue と、始めていない確かめの Issue）→ 行の文・待っているもの・説明（#7245）。"""
    got = verify_of(entry)
    if not got["enabled"]:
        return {}
    rows: dict[int, list[Mapping[str, Any]]] = {}
    for row in verify_plan.checkable_rows(entry[WAITS]):
        rows.setdefault(row["issue"], []).append(row)
    rows.update({run["issue"]: run["rows"] for run in got["runs"] if _unstarted(run)})
    return {n: late for n, found in rows.items() if (late := verify_plan.unarrived_rows(found, got["unarrived"]))}


def settle_verify_launch(state: dict[str, Any], main: str, number: int, failed: Optional[str]) -> None:
    """起動の結果を計画へ写す。起動できればキューから外し、起動できなければキューに残して次の空きで流し直す。"""
    entry = state["repos"][main]
    got = entry[VERIFY] = verify_of(entry)
    for run in got["runs"]:
        if run["issue"] == number:
            if failed is None:
                run["state"] = RUNNING
                entry["queue"] = [n for n in entry["queue"] if n != number]
            else:
                print(f"{main} の確かめの Issue {tracker.shown_ref(main, number)} を起動できない: {failed}", file=sys.stderr, flush=True)
