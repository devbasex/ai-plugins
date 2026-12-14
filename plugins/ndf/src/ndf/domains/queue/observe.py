"""`ndf queue` の休みの間の読み取り: 流している `ndf run` の状態・マシン間で共有するもの・デフォルトブランチの CI・認証・使用率を計画へ写す。

外の読み取りの失敗では計画を止めず、前の値のまま次の読み直しに任せる。

同じ種類の失敗（同じ工程・同じ理由の止まり）が `queue.same_failures` 回続いたら、その種類で止まった Issue を待ち行列へ戻さず、
原因の Issue を 1 件だけ起票して計画の `repeated` に残す（#5893）。種類の違う Issue は流し続ける。人が `ndf run --stop` で止めたものは
失敗ではないので、止まりとして判断へ渡すだけで数えない。前のバージョンが数えた分は計画から外す（`_forget_user_stops`。#6017）。

デフォルトブランチの最新のコミットの CI が落ちている間は（`queue_guard`。周の休みの間も読み直す）、直す Issue のほかの `ndf run` の
マージを止める求め（`order.hold_merges`）を書き、直す Issue（無ければ起票。題が同じなら作らない）を待ち行列の先頭に入れ、バージョンを出さない。
直す Issue は計画の `base_red` に 1 件だけ持つ。CI が通ったら求めを消し、止めたマージが続く（#5894）。

NDF の新しいバージョンのために止まった `ndf run`（`NEWER_VERSION`）は、どの工程でも止まりとして数えず、続きを起動する。前のバージョンの
`ndf queue` が同じ失敗として数えた分は計画から外す（`_release_version_stops`。#5966）。

動いているのに記録が決まった時間変わらない `ndf run`（`STALLED`）は、`ndf run --stop` と同じ口で止めてから止まりとして判断へ渡す（#5892）。

マシン間の取り合いは GitHub だけで防ぐ（#5926）。周の初めに、リポジトリごとにマシン間のロック（`ndf run` が掛ける git ref。
`domains.run.lock`）を 1 回で読み、他のマシンが流している Issue（計画の `locked`）を流さない。このマシンのロックのうち、流している・
止まって持ち続けている Issue のものはここで延ばし、待ち行列の Issue のものは延ばさず、閉じた Issue のものは外す（`own_locks`。#5994）。取り合いに負けた `ndf run` は止まりにせず待ち行列へ戻し、ロックが外れたら流す。
意味の順序は GitHub の Issue の依存（blocked by）で共有する。判断の AI が見つけた順序（回答の `blocked_by`）を依存へ足し、
開いた blocked by が残る Issue（計画の `blocked`）は流さない。依存は足すだけにする。

認証（gh・`claude auth status`・クラウド）は休みの読み直しのたびに確かめる（#5895）。切れたリポジトリは判断と新しい `ndf run`（続きと
バージョンを出すものを含む）を始めず、計画の `auth` に種類と理由を残す（状態には attach のコマンドと一緒に出る）。流している `ndf run` は
止めず、ほかのリポジトリは流し続ける。認証を直すと、次の読み直しで止めた所（待ち行列・続き）から進む。
"""

from __future__ import annotations

import re
import sys
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Optional

from ndf.domains.queue import trigger
from ndf.domains.queue.pause import overdue
from ndf.domains.queue.port import World
from ndf.domains.queue.scope import AUTHORS, INSIDE, OUTSIDE, SCOPE
from ndf.domains.queue.shape import (
    AGAIN,
    APPROVALS,
    BASE_RED,
    FACTS,
    FACTS_AT,
    FAILURES,
    FINISHED,
    NEWER_VERSION,
    REPEATED,
    STALLED,
    STUCK,
    VERIFYING,
    fix_of,
    held_here,
    locked_issues,
    locks_to_renew,
    put_fix_first,
    repeated_issues,
    shown_issues,
)
from ndf.domains.run import flow, halt, record, report

# 前のバージョンの `ndf queue` が失敗として計画に残した、新しいバージョンのための止まりの理由（`flow.Relaunch` の文）
_VERSION_STOP = re.compile(r"NDF の新しいバージョン \S+ がある（動いているのは ")


def _sort_run(
    entry: dict[str, Any], number: int, got: Optional[str], step: Optional[str], reason: Optional[str]
) -> tuple[bool, Optional[str]]:
    """流している Issue 1 件の状態を計画へ写す。計画に残すか（流し続ける・続きを起動する）と、判断へ渡す出来事を返す。

    中断で止まったものは、再開の後に初めて読んでも止まりにせず続きを起動する（止まりの理由で個別の `--stop` と見分ける。#5974）。
    他のマシンがロックを持つ Issue で止まったのは取り合いに負けたので、止まりにせず待ち行列の先頭へ戻す（ロックが外れたら流す）。
    スロットを待つ続きは続きのまま残し、動き出したか終わったものは続きから外す（スロットの数を実際に合わせる。#5976）。"""
    entry[AGAIN] = [n for n in entry[AGAIN] if n != number]
    if got in STUCK and number in locked_issues(entry):
        if number not in entry["queue"]:
            entry["queue"].insert(0, number)
        return False, None
    if got == flow.PARTIAL:  # 確かめ待ちへ置く。判断は回さない（次の判断の材料に載る）
        entry[VERIFYING] = [v for v in entry[VERIFYING] if v["issue"] != number] + [{"issue": number, "reason": reason}]
        return False, None
    if got in FINISHED or got == flow.WAITING:  # 承認待ちは人に問う（`_hold_approval`）。失敗として数えず、判断も回さない
        return False, None
    if got in (report.LOST, NEWER_VERSION) or (got == halt.USER_STOP and reason == halt.PAUSE_REASON):
        entry[AGAIN].append(number)
        return True, None
    if got in STUCK:
        stuck = {"issue": number, "state": got, "step": step, "reason": reason}
        entry["stuck"] = [s for s in entry["stuck"] if s["issue"] != number] + [stuck]
        return False, f"#{number} が止まった（{got}: {reason}）"
    return True, None


def _hold_approval(world: World, main: str, entry: dict[str, Any], number: int, step: Optional[str]) -> None:
    """承認を待つ `ndf run` を、承認の材料（`ndf run` の記録の `approval`。差分・確かめの結果・PR）を添えて人に問う。"""
    material = world.approval(main, number)
    question = (
        "本番へのマージを承認するか（何を承認するかと材料は approval）。ndf queue --ask で回答する"
        f"（例「#{number} を承認する」「#{number} を却下する。理由: …」）"
    )
    asked = {"issue": number, "step": step, "question": question, "approval": material}
    entry[APPROVALS] = [a for a in entry[APPROVALS] if a["issue"] != number] + [asked]


def _read_shared(world: World, main: str, entry: dict[str, Any]) -> None:
    """マシン間で共有するもの（他のマシンのロック・blocked by・流してよい範囲の中の Issue）を読んで計画へ写し、このマシンが持つロックを延ばす。
    読めなければ前の値のまま続ける（`ndf run` が掛けるロックが取り合いを防ぐ）。"""
    try:
        others = world.locks(main, locks_to_renew(entry))
        entry["locked"] = [{"issue": n, "machine": m} for n, m in sorted(others.items())]
    except Exception as exc:  # noqa: BLE001 外部コマンド: git のどの失敗でも、計画は止めずに次の周で読み直す
        print(f"ロックを読めない: {exc}", file=sys.stderr, flush=True)
    try:
        entry["blocked"] = sorted(world.blocked(main))
    except Exception as exc:  # noqa: BLE001 外部コマンド: GitHub のどの失敗でも、計画は止めずに次の周で読み直す
        print(f"Issue の依存を読めない: {exc}", file=sys.stderr, flush=True)
    read_facts(world, main, entry)
    read_scope(world, main, entry)


def read_scope(world: World, main: str, entry: dict[str, Any]) -> None:
    """流してよい範囲の中の Issue を読んで計画へ写す。読めなければ前の値のまま続ける（前の値が無ければ何も流さない）。"""
    try:
        entry[AUTHORS], entry[INSIDE], entry[OUTSIDE] = world.in_scope(main, entry[SCOPE])
    except Exception as exc:  # noqa: BLE001 外部コマンド: GitHub のどの失敗でも、計画は止めずに次の周で読み直す
        print(f"流してよい範囲の Issue を読めない: {exc}", file=sys.stderr, flush=True)


def read_facts(world: World, main: str, entry: dict[str, Any]) -> None:
    """計画に出る Issue の題と blocked by の相手を、読んだ時刻と一緒に計画へ残す（`--status` が使う。#5998）。読めなければ前の値のまま。"""
    numbers = shown_issues(entry)
    if not numbers:
        return
    try:
        entry[FACTS] = world.issue_facts(main, numbers)
        entry[FACTS_AT] = record.now()
    except Exception as exc:  # noqa: BLE001 外部コマンド: GitHub のどの失敗でも、計画は止めずに次の周で読み直す
        print(f"Issue の題と blocked by を読めない: {exc}", file=sys.stderr, flush=True)


def _same_failure_key(step: Optional[str], reason: Optional[str]) -> str:
    """失敗の種類（同じ工程・同じ理由）。"""
    return f"{step}: {reason}"


def _count_failure(world: World, main: str, entry: dict[str, Any], number: int, step: Optional[str], reason: Optional[str]) -> list[str]:
    """止まりを種類ごとに数え、`queue.same_failures` 回に達したら原因の Issue を 1 件だけ起票する。判断へ渡す出来事を返す。"""
    kind = _same_failure_key(step, reason)
    repeated = entry[REPEATED]
    for item in repeated:
        if item["kind"] == kind:  # 起票済みの種類: 止まった Issue を加えるだけ
            item["issues"] = sorted({*item["issues"], number})
            return []
    failures = entry[FAILURES]
    failures.setdefault(kind, []).append(number)
    limit = int(world.limits(main)["same_failures"])
    if len(failures[kind]) < limit:
        return []
    issues = sorted(set(failures[kind]))
    try:
        cause = world.umbrella(main, _cause_title(kind), _cause_body(step, reason, failures[kind], limit))
    except Exception as exc:  # noqa: BLE001 外部コマンド: 起票できなければ数を残し、次の止まりで起票し直す
        return [f"同じ失敗（{kind}）が {limit} 回続いたが、原因の Issue を起票できない: {exc}"]
    del failures[kind]
    repeated.append({"kind": kind, "step": step, "reason": reason, "issues": issues, "cause": cause})
    numbers = " ".join(f"#{n}" for n in issues)
    message = f"同じ失敗（{kind}）が {limit} 回続いた。{numbers} を流すのをやめ、原因の Issue #{cause} を起票した"
    print(message, file=sys.stderr, flush=True)
    return [message]


def _release_version_stops(entry: dict[str, Any]) -> None:
    """新しいバージョンのための止まりを失敗の数と流すのをやめた種類から外し、止めていた Issue を待ち行列の先頭へ戻す（#5966）。"""
    entry[FAILURES] = {kind: stops for kind, stops in entry[FAILURES].items() if not _VERSION_STOP.search(kind)}
    freed = {n for r in entry[REPEATED] if _VERSION_STOP.search(r["kind"]) for n in r["issues"]}
    freed |= {s["issue"] for s in entry["stuck"] if _VERSION_STOP.search(str(s["reason"]))}
    if not freed:
        return
    entry[REPEATED] = [r for r in entry[REPEATED] if not _VERSION_STOP.search(r["kind"])]
    entry["stuck"] = [s for s in entry["stuck"] if not _VERSION_STOP.search(str(s["reason"]))]
    held = {*held_here(entry), *repeated_issues(entry), *(v["issue"] for v in entry[VERIFYING])}
    entry["queue"] = [*sorted(freed - held), *entry["queue"]]


def _forget_user_stops(entry: dict[str, Any]) -> None:
    """人の `ndf run --stop` による止まりを、失敗の数と流すのをやめた種類から外す。人が意図して止めたので待ち行列へは戻さず、
    判断が入れたときに流す（#6017）。"""
    entry[FAILURES] = {kind: stops for kind, stops in entry[FAILURES].items() if not kind.endswith(_same_failure_key("", halt.REASON))}
    entry[REPEATED] = [r for r in entry[REPEATED] if r["reason"] != halt.REASON]


def _cause_title(kind: str) -> str:
    return f"ndf queue: 同じ失敗が続いた（{kind[:80]}）"


def _cause_body(step: Optional[str], reason: Optional[str], stops: Sequence[int], limit: int) -> str:
    listed = "\n".join(f"- #{n}" for n in stops)
    return (
        f"同じ工程・同じ理由の止まりが {limit} 回続いたので、ndf queue はこの種類で止まった Issue を流すのをやめた（#5893）。\n\n"
        f"- 工程: {step}\n- 理由: {reason}\n\n## 止まった Issue（止まった順）\n\n{listed}\n"
    )


def _fix_body(red: Mapping[str, Any]) -> str:
    failed = "\n".join(f"- {name}" for name in red["failed"])
    return (
        f"デフォルトブランチ {red['branch']} の最新のコミット {red['commit']} の CI が落ちている。直るまで ndf queue はほかの "
        f"ndf run のマージを止めている。\n\n## 落ちたチェック\n\n{failed}\n"
    )


def guard_repo(world: World, main: str, entry: dict[str, Any]) -> None:
    """1 つのリポジトリのデフォルトブランチの CI を読み、マージの止めと直す Issue を計画へ写す。読めなければ前のまま。"""
    try:
        red = world.base_ci(main)
    except Exception:  # noqa: BLE001, NDF401 外部コマンド: git・GitHub のどの失敗でも、前の止めを保って次の間隔で読み直す
        return
    if red is None:
        if entry[BASE_RED] is not None:
            world.lift_merges(main)
            entry[BASE_RED] = None
        return
    fix = fix_of(entry)
    if fix is None:
        try:
            fix = world.umbrella(main, f"デフォルトブランチ {red['branch']} の CI が落ちている", _fix_body(red))
        except Exception:  # noqa: BLE001 外部コマンド: 起票できなくてもマージは止め、次の間隔で起票し直す
            fix = None
    entry[BASE_RED] = {**red, "issue": fix}
    world.hold_merges(main, fix, f"デフォルトブランチ {red['branch']} の CI が落ちている（{', '.join(red['failed'])}）")
    put_fix_first(entry)


def read_usage(world: World) -> list[dict[str, Any]]:
    """アカウントごとの使用率の行。読めなければ空（絞らない）。"""
    try:
        return world.usage()
    except Exception as exc:  # noqa: BLE001 ファイル: 使用率の記録が読めなくても計画は止めない
        print(f"アカウントの使用率を読めない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return []


def _check_auth(world: World, main: str, entry: Mapping[str, Any]) -> Optional[dict[str, str]]:
    """切れている認証の種類と理由（通れば空）。確かめられなければ None。切れ方が変わったら標準エラーで知らせる。"""
    try:
        expired = world.auth(main)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 確かめの失敗は切れとみなさず、測る側の失敗として扱う
        print(f"{main} の認証を確かめられない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return None
    if expired and expired != entry["auth"]:
        print(f"{main} の認証が切れたので、判断と新しい ndf run を止める: {expired}", file=sys.stderr, flush=True)
    return expired


def observe_repo(world: World, main: str, entry: dict[str, Any], pause: Optional[Mapping[str, Any]]) -> list[str]:
    """1 つのリポジトリの流している `ndf run` の状態を読んで計画を直し、判断へ渡す出来事を返す。"""
    _release_version_stops(entry)
    _forget_user_stops(entry)
    _read_shared(world, main, entry)
    world.sweep_scratch(main)
    states = world.run_states(main, entry["running"])
    stalled = [n for n in entry["running"] if states[n][0] == STALLED]
    if stalled:  # 進まない `ndf run` は止めてから判断へ渡す。止まりの記録が残るので、判断で戻せば止まった工程から続く
        world.stop(main, stalled)
    waiting = [n for n in entry["running"] if states[n][0] == flow.WAITING]
    for n in waiting:
        _hold_approval(world, main, entry, n, states[n][1])
    sorted_runs = [(n, *_sort_run(entry, n, *states[n])) for n in entry["running"]]
    happened = [event for _n, _keep, event in sorted_runs if event is not None]
    for n, _keep, event in sorted_runs:
        if event is not None:
            got, step, reason = states[n]
            if got == halt.USER_STOP:  # 人が意図して止めた。失敗として数えない
                continue
            happened += _count_failure(world, main, entry, n, step, reason)
    if any(not keep and event is None and n not in waiting for n, keep, event in sorted_runs) and not entry["queue"]:
        happened.append("待ち行列が空いた")
    entry["running"] = [n for n, keep, _event in sorted_runs if keep]
    if pause is not None and entry["running"]:
        world.hold(main, entry["running"], overdue(pause))
    return happened


def look_repo(world: World, main: str, entry: Mapping[str, Any], happened: Sequence[str], at: datetime, resting: bool) -> dict[str, Any]:
    """1 つのリポジトリの認証を確かめ、起点を測る。`happened` は出来事と人の要望、`resting` は中断の間（判断しない）。"""
    expired = _check_auth(world, main, entry)
    checked = {} if expired is None else {"auth": expired}  # 確かめられなければ計画の値を変えない
    if expired:
        return {"metrics": None, "reasons": [], **checked}
    try:
        measured = world.measure(main, entry["last"])
    except Exception as exc:  # noqa: BLE001 外部コマンド: git・GitHub のどの失敗でも、計画は止めずに次の間隔で測り直す
        return {"metrics": None, "reasons": [], "error": f"{type(exc).__name__}: {exc}", **checked}
    reasons = [] if resting else trigger.judge_reasons(measured, entry["last"], at, world.limits(main), happened)
    return {"metrics": measured._asdict(), "reasons": reasons, **checked}
