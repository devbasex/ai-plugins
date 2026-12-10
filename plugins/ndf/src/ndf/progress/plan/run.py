"""計画を進める耐久ワークフロー（#3097）: 計画とレーンのステートマシンを読み、止まっているレーンを起動し、計画を終える。

- オーガナイザーの `ndf lanes start` が `ndf lanes run <計画>` を切り離して起動し、計画が終わると抜ける。
  常駐を新しく置かない。同じ計画の `run` は実行のキーのロックで 1 本に限る
- 1 周ごと（`parallel-run.poll`。`NDF_PARALLEL_POLL` で秒を変えられる）に、計画とレーンのステートマシンを読む先にする。
  計画のジャーナルと `plan.json` の状態は読まない
- 判断は `run_decide.decide`（純粋な関数）が持ち、読み・起動・完了はそれぞれ耐久ステップで打つ。落ちた後の回復で
  済んだ起動を打ち直さない
- レーンを起動する前に、同じ名前の元のラッパー（前の行を終えた conductor など）を止めてから起動する
- 回答が載った後に conductor が next を打っていない実行中の行（3346-5）は、そのレーンの conductor を回答の後の
  `ndf progress next` を打つ入力で起動する。契機は回答の事象（`row_answered`）がレーンのステートマシンに載った後の最初の
  読み直しで、猶予（止まりの知らせ）を待たない。同じ回答では 1 回だけ起動する
- 止めた計画（`ndf lanes stop`）では、実行中の行が残るレーンをスプリントの中止の入力で起動し、実行中の行が
  無くなれば `stopped` で終わる。中止をすべて起動できなくなったら `cancel_failed` で終わる（終わった計画のステートマシンへは
  リクエストを書けない）。`cancel_failed` で終えた耐久ワークフローの ID は再び使わず、`ndf lanes run` を打ち直すと
  次の番号の ID で新しく始めて中止を試し直す
- 区切りで止めた計画（`ndf lanes stop` の既定）では次の行を起動せず、実行中の行が無くなれば `paused` で終わる。
  実行中の行の止まりは止める前と同じに判定して知らせる。`ndf lanes start` で再開すると、次の番号の ID で新しく始めて止めた所から続ける
- 起動できなかったレーン（回数が尽きた・開発ループの行・計画と別のリポジトリのレーン）は、計画のステートマシンへリクエスト
  （`request_opened`。中身の `kind` は `launch_failed`）を書いて `ndf lanes wait` へ知らせる。オーガナイザーが
  リクエストを閉じたら、打ち直せば起動できる失敗のレーンを再起動する。起動したのに期限（`parallel-run.launch` の秒）までに
  行が実行中にならないレーンも、起動の失敗の 1 回として数える
- 実行中の行を持つレーンの生死を読み直しのたびに判定し（`ndf.progress.lane.liveness`。材料はラッパーの一覧と
  スプリントの待ち）、止まり（`stalled`・`ended`・`idle_conductor`）を計画のステートマシンのリクエスト（中身の `kind` は `lane_stalled`）で知らせる。
  承認ゲートや質問の回答を待つ行は正常な待ちで知らせない。同じレーン・行・判定では 1 回だけ知らせる。知らせには
  最後に動いた時刻（レーンの行とスプリントのステートマシンの最後の事象の時刻）と起動の試みの回数・最後の結果を載せ、
  レーンが動き出したらリクエストを閉じる（#2585）
- 回答か結果を記録した開いたリクエスト（#4304）は、同じ質問が開いているラッパーへ `ndf relay answer` で、そうでなければ回答の後の
  起動し直しで返送し、レーンが受け取った記録（`row_resumed`）の後に閉じる。返送できなければ `delivery_failed` のリクエストで知らせる
- まとめたリリースの承認の回答の後は、マージの起動・結果の記録・却下の後の片付けを 1 周に 1 つ進める（`release_settle.advance_settle`。
  #4304）。結果を記録したリクエストは、下の返送と同じに閉じる
- 最後の行が終わったレーンのラッパーがまだ動いていれば止める（#3173）。止められなければリクエスト（中身の `kind` は
  `halt_failed`）で知らせる
- 登録簿に席が無い続きの起動（手で起動したレーンなど）は、リレーハブが `no-seat` で断る。行を始める起動と同じ起動の許可を通して、
  席の指定を外して打ち直す。上限に当たれば起動の待ちで、「起動に失敗した」のリクエストを開かない（#4575 の決定 6）
- 再開の指示（#4575）のある実行中の作業は、生死の判定の後に計画と順番表を 1 回読み直して分類する（`_recovering`）。分類の材料は
  ラッパーの一覧（生死の判定と同じ口）・そのレーンの質問とリリース承認のリクエスト・同じ読み直しの `ndf progress wait` の結果で、
  結果で分からない作業だけスプリントの記録と工程の排他を直接読む（決定 10）。指示による起動し直しは、打つ直前にラッパーの一覧を
  読み直し、動いていれば打たない（決定 5）。起動し直したら `run.log` へ 1 行残す
- 行を始める起動は、マシン全体のプランの本数の上限（`ndf.progress.lane.machine`。#2999）に収まるときだけ打つ。
  マシンの起動の排他の中で、同じマシンで動いているレーンのプランの本数を数えてから起動し、収まらなければその読み直しでは
  起動せずに待たせる（起動の失敗に数えない）
- リクエストは同じトランザクションで計画の状態を読み直してから書く。起動の最中に計画が止められたら書かない
- レーンは計画のリポジトリ（打った場所）で起動する。別のリポジトリを定義したレーン（`repo`。同じリポジトリかの
  判定は `PlanView.lane_repo`）の保存先を解決する経路はまだ無いので、打った場所で流さずに起動できない失敗にする
- 計画の行で始められるものが無く、マシンに空きがあれば、空いた時間にやることの一覧の先頭の課題を新しいレーンとして足す
  （`assign_idle`。#4050 の受け入れ条件 12）。足したレーンは次の読み直しで行を始める起動（上限の判定を通す）になる
- PR のマージの記録があるスプリントの作業は、触る場所を計画の検査の I13 の比較から外す（`touches_released`。#4304 の I6）。
  数えるのは、工程「Pull Request」のステップ `pr-merge` かデプロイのステップ `release` の結果の `metrics.merge` が
  `merged`・`already` の記録で、直近の工程の開き直しより後のものだけである。外した後に開き直された作業は比較へ戻す（`touches_restored`）
- 起動の最初に `NDF_LANES_RUN` を置き、耐久ワークフローが起動する子のプロセスへ書き手のマーカーを受け継がせる（決定 23）
"""

from __future__ import annotations

import contextlib
import functools
import math
import os
import sys
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
import dataclasses
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ndf.contracts import facts, limits, result
from ndf.core import durable, loop, places
from ndf.progress import command, lane, model, store
from ndf.progress import plan as table
from ndf.progress.lane import launch, lift, liveness, machine, rules, waits
from ndf.progress.lane.types import APPROVAL_WAIT, PHASE_WAIT, Standby, Wait
from ndf import identity
from ndf.progress.plan import deliver as delivery
from ndf.progress.plan import idle, leave_probe, release_assemble, release_shared, run_assemble, run_decide, run_order, touches
from ndf.progress.plan.run_merged import _live, last_moved, merged_rows
from ndf.progress.plan.run_decide import (
    Assemble,
    Assign,
    Complete,
    Deliver,
    Done,
    Launch,
    Leave,
    Lift,
    Observe,
    Order,
    Policy,
    Recovered,
    Release,
    Report,
    RunState,
    Sleep,
    Touches,
    Withdraw,
)

# 実行のキーの接頭辞（計画の名前を後ろに付ける）と、耐久ワークフローの ID の接尾辞
RUN_PREFIX = "lanes-"
WORKFLOW_SUFFIX = "-lanes"
# 並列の進行の番号。この耐久ワークフローの手の並びを変えるバージョンで上げる。耐久ワークフローの ID とアプリのバージョンに入り、
# 番号が違うバージョンは前の実行を回復せず、計画とレーンのステートマシンから読み直して始める（#4304）。形の番号には含めない
LANES_REVISION = 2
# 読み直しの待ちを早めに起動する話題（送り手はまだ無く、期限で起きる）
TOPIC_WAKE = "wake"
POLL_ENV = "NDF_PARALLEL_POLL"
# 起動できなかったレーン・止まったレーンの知らせ（計画のステートマシンのリクエストの中身の kind）と、リクエストを書く主体
LAUNCH_FAILED, LANE_STALLED, HALT_FAILED = run_decide.LAUNCH_FAILED, run_decide.LANE_STALLED, run_decide.HALT_FAILED
DELIVERY_FAILED = run_decide.DELIVERY_FAILED
RELIST_PENDING = run_decide.RELIST_PENDING
# リクエストの中身で、知らせのキーを持つ項目（知らせの kind → 項目）と、リクエストの理由。返送できない知らせのキーは
# 返送の対象のリクエストのキーで、返送の対象の選び方（`deliver.pending`）が同じ項目を読む
NOTICE_FIELDS = {
    LAUNCH_FAILED: "launch",
    LANE_STALLED: "stall",
    HALT_FAILED: "halt",
    DELIVERY_FAILED: delivery.DELIVERY_FIELD,
    RELIST_PENDING: "relist",
}
NOTICE_REASONS = {
    LAUNCH_FAILED: "レーン {} を起動できない",
    LANE_STALLED: "レーン {} が止まった",
    HALT_FAILED: "終わったレーン {} のラッパーを止められない",
    DELIVERY_FAILED: "レーン {} へ回答を返送できない",
    RELIST_PENDING: "最後の行の後の一覧の作り直しが済んでいない",
}
REPORT_ACTOR = model.WORKFLOW_ACTOR
# 切り離した `ndf lanes run` の出力を足していく、計画の記録の保存先の中のファイル
RUN_LOG = "run.log"
# 返送の打ち直しの回数と、渡してから受け取った記録を待つ秒の上限（#4304）
DELIVER_LIMITS = "parallel-run.deliver"


@dataclass(frozen=True)
class Where:
    """計画の保存先: チェックアウトの状態の保存先・ステートマシンの DB の URL・リポジトリの識別・打った場所。"""

    root: Path
    url: str
    repo: str
    cwd: Path


def run_key(plan: str) -> str:
    return f"{RUN_PREFIX}{plan}"


def workflow_id(plan: str, attempt: int = 1) -> str:
    """計画の耐久ワークフローの ID。2 本目以降（前の 1 本が `cancel_failed` で終わった後）は番号を付ける。"""
    base = f"{durable.run_name(run_key(plan))}{WORKFLOW_SUFFIX}-r{LANES_REVISION}"
    return base if attempt == 1 else f"{base}-{attempt}"


def policy() -> Policy:
    """読み直しの間隔と起動の回数。間隔は環境変数があればその秒にする。"""
    given = os.environ.get(POLL_ENV, "")
    poll = float(given) if given else limits.value("parallel-run.poll", "interval")
    return Policy(
        touches_every=max(1, math.ceil(limits.value(touches.TOUCHES, "interval") / poll)) if poll > 0 else 1,
        poll=poll,
        attempts=int(limits.value("parallel-run.launch", "attempts")),
        up=limits.seconds("parallel-run.launch"),
        deliver_attempts=int(limits.value(DELIVER_LIMITS, "attempts")),
        deliver_grace=limits.seconds(DELIVER_LIMITS),
    )


# --- 耐久ステップ -------------------------------------------------------------------------------


# 耐久ステップの接続。`release_shared` は `run` を import できないので、定義はそちらに置く
_conn = release_shared.plan_conn


def probes(repo: str, plan: str) -> liveness.Probes:
    """生死の判定の材料を、自分のサブコマンド（`ndf relay ls`・`ndf progress wait --timeout 0`）で読む口。

    ラッパーの一覧は 1 回の読み直しの中で 1 度だけ読む（生死の判定と終わったレーンのラッパーの判定と、conductor の
    活動が同じ一覧を使う）。
    """
    name = functools.partial(launch.wrapper_name, repo, plan)
    table = functools.cache(lambda: launch.wrappers(activity=True))

    def activity(lane_name: str) -> liveness.Activity | None:
        rows = table()
        return lane_activity(rows.get(name(lane_name)) if rows is not None else None)

    return liveness.Probes(
        wrapper_name=name, wrappers=table, sprint=launch.sprint_wait, account_ok=lambda: launch.account_ok(), activity=activity
    )


def lane_activity(row: Mapping[str, Any] | None) -> liveness.Activity | None:
    """ラッパーの一覧の行（`ndf relay ls`）に載った conductor の活動（#4036）。行が無い・活動を読めなければ None。

    活動は `domains/relay` が読んで一覧の行に載せる（層の規則で `progress` は `domains` を読まない）。ここはコピーするだけである。
    """
    done = row.get("turn_done") if row is not None else None
    if row is None or not isinstance(done, bool):
        return None
    return liveness.Activity(done, row.get("moved"), row.get("background"))


@dataclass(frozen=True)
class Judged:
    """読み直し 1 回の生死の判定。`stalls` は止まったレーンの（レーン, 知らせのキー, 理由, 最後に動いた時刻, 行,
    バックグラウンドの作業の数）。最後に動いた時刻は、`idle_conductor` では活動の UNIX 時刻、ほかでは記録の ISO 8601 の時刻。
    `unknown` は判定が unknown のレーン、`judged` は判定したか（計画が動いていない・材料の口が無ければ偽）、
    `relaunch` は `/goal` を入れ直して再起動できる（アカウントが使える）`stalled` のレーンの（レーン, 行, スプリントの ID）。"""

    stalls: list[tuple[str, str, str, str | float | None, str, int | None]]
    unknown: list[str]
    judged: bool
    relaunch: list[tuple[str, str, str]]


def _judge(
    rows: dict[str, list[lane.LaneRow]],
    state: str,
    found: liveness.Probes | None,
    moved: dict[str, str],
    spent: Sequence[str] = (),
) -> Judged:
    """生死を判定する。計画が動いていない・区切りで止めた計画でなければ判定しない（知らせを書けない・閉じられない）。

    `spent` は `/goal` の再起動を使い切ったスプリントの ID で、再起動する先に数えず、それだけならアカウントを
    確かめない（`ndf relay account show` を毎周打たない）。"""
    if found is None or state not in run_decide.WATCHED_STATES:
        return Judged([], [], False, [])
    verdicts = liveness.judge_lanes(rows, found)
    stalls = [
        (
            name,
            liveness.notice_key(name, v),
            f"レーン {name} の行 {v.row}: {v.reason}",
            _moved(v, moved.get(name)),
            str(v.row),
            v.background,
        )
        for name, v in verdicts.items()
        if v.stall
    ]
    auth = [
        (name, str(v.row), str(v.sprint_id)) for name, v in verdicts.items() if v.kind == liveness.STALLED and str(v.sprint_id) not in spent
    ]
    relaunch = auth if auth and found.account_ok() else []
    return Judged(stalls, [name for name, v in verdicts.items() if v.kind == liveness.UNKNOWN], True, relaunch)


def _moved(verdict: liveness.Liveness, recorded: str | None) -> str | float | None:
    """止まりの最後に動いた時刻。`idle_conductor` は判定が見た活動の時刻、ほかは記録の時刻。"""
    return verdict.moved_at if verdict.kind == liveness.IDLE_CONDUCTOR else recorded


def _halts(view: lane.PlanView, rows: dict[str, list[lane.LaneRow]], found: liveness.Probes | None) -> list[tuple[str, str]]:
    """最後の行が終わった（未着手と実行中の行が無い）のに、ラッパーが動いているレーンの（レーン, 最後の行）（#3173）。

    ラッパーの一覧を読めなければ空（止めるかを決めない）。
    """
    ended = [(name, rows[name][-1].key) for name in view.lanes if rows[name] and not any(r.live for r in rows[name])]
    table = found.wrappers() if found is not None and ended else None
    if table is None:
        return []
    return [(name, row) for name, row in ended if liveness.wrapper_running(table.get(found.wrapper_name(name)))]


def _require_final(spec: dict[str, Any]) -> bool:
    """触る場所を観測する耐久ワークフローだけが、完了に最後の観測を求める（前のバージョンが始めた入力は持たない。#4295）。"""
    return bool(spec.get("touches_every"))


def read_snapshot(conn: Any, plan_id: str, found: liveness.Probes | None = None, spent: Sequence[str] = ()) -> dict[str, Any]:
    """計画とレーンのステートマシンから、判断へ渡す写しを作る。`found` があればレーンの生死を判定して止まりを載せる。"""
    view, rows = lane.read_view(conn, plan_id)
    return run_decide.with_merged(snapshot_of(view, rows, found, last_moved(conn, view, rows), spent), merged_rows(conn, view, rows))


def _released(view: lane.PlanView, rows: dict[str, list[lane.LaneRow]], name: str, row: lane.LaneRow) -> bool:
    """フェーズの待ちが解けた行か: 待ちの行で、待ったフェーズのどれかの待つ先が空になり、回答の後の next を待っていない（#4050）。

    フェーズに入る（`row_entered`）まで真のままで、起動し直した conductor の `row_resumed` では外れない。"""
    if not row.holding or row.awaiting_next:
        return False
    return any(not waits for waits in lane.held_waits(view, rows, name, row).values())


def _free(view: lane.PlanView, rows: dict[str, list[lane.LaneRow]], found: liveness.Probes | None) -> int | None:
    """マシン全体の空き（`ndf lanes idle show` と同じ数え方。0 未満は 0。上限を読めなければ None）。"""
    got, _ = idle.free_of(view, rows, found.wrappers() if found is not None else None)
    return got["free"]


def _relist(view: lane.PlanView, now: datetime) -> dict[str, Any] | None:
    """作り直しの待ち: 最後の行の終わりの後の作り直しが済んでいないか・その番号・猶予の秒を越えたか・知らせの本文（#4050 の Task 12）。"""
    if view.idle.listed is None:
        return None
    pending = idle.relist_pending(view)
    ended_at = view.idle.ended_at
    overdue = pending and ended_at is not None and (now - ended_at).total_seconds() >= idle.relist_after()
    detail = f"最後の行の後（事象 {view.idle.ended_seq}）の一覧の作り直しが済んでいない。`ndf lanes idle refresh {view.name}` を打つ"
    return {"pending": pending, "ended": view.idle.ended_seq, "overdue": overdue, "detail": detail}


def snapshot_of(
    view: lane.PlanView,
    rows: dict[str, list[lane.LaneRow]],
    found: liveness.Probes | None = None,
    moved: dict[str, str] | None = None,
    spent: Sequence[str] = (),
    now: datetime | None = None,
) -> dict[str, Any]:
    """読んだ計画とレーンのステートマシンから写しを作る。`moved` はレーンの最後に動いた時刻（`last_moved`）、`spent` は
    `/goal` の再起動を使い切ったスプリントの ID（`Observe.spent`）、`now` は作り直しの待ちの猶予を測る時刻（既定は今）。
    触る場所を外す・比較へ戻す作業（`merged_rows`）は、呼び手が `run_decide.with_merged` で載せる。"""
    live = _live(view, rows)
    running = [(name, r.key, r.sprint_id) for name, r in live]
    deliveries = delivery.pending(view, rows)
    # 回答か結果を記録した開いたリクエストを持つ作業は返送だけが扱い、回答の後の起動の候補にしない（#4304）
    delivering = _delivering(deliveries)
    answered = [item for name, r in live if (name, r.key) not in delivering and (item := _answered_item(name, r, r.sprint_id)) is not None]
    released = [(name, r.key, r.sprint_id, r.held_seq) for name, r in live if _released(view, rows, name, r)]
    reported = [r.body[NOTICE_FIELDS[r.body["kind"]]] for r in view.open_requests() if r.body.get("kind") in NOTICE_FIELDS]
    stall_requests = [(r.key, r.lane, r.body["stall"]) for r in view.open_requests() if r.body.get("kind") == LANE_STALLED]
    free = _free(view, rows, found)
    wakeable = lane.wakeable_lanes(view, rows, free)
    got = _judge(rows, view.state, found, moved if moved is not None else {}, spent)
    snap = run_decide.snapshot(view.state, lane.plan_complete(view, rows, view.require_final), wakeable, running, reported, answered)
    snap = run_decide.with_released(snap, released)
    snap = run_decide.with_urgent(snap, lane.observation_urgent(view, rows))
    items = [(i.issue, i.item_seq) for i in idle.current(view, rows)]
    assigned = [n for n in view.lanes if view.lanes[n].idle is not None and any(r.state == lane.PENDING for r in rows[n])]
    snap = run_decide.with_idle(snap, items, view.idle.idle_seq, free, _relist(view, now or datetime.now(UTC)), assigned)
    snap = run_decide.with_stalls(snap, got.stalls, got.unknown, got.judged, got.relaunch)
    snap = run_decide.with_stall_requests(snap, stall_requests)
    overlaps = [r.key for r in view.open_requests() if r.body.get("kind") == rules.TOUCHES_OVERLAP]
    snap = run_decide.with_progress(snap, deliveries, overlaps)
    snap = run_decide.with_lifts(snap, view.state == lane.RUNNING and bool(lift.lift_candidates(view, rows)))
    standby, waiting = _standby_items(view, rows, found)
    snap = run_decide.with_standby(snap, standby, waiting)
    return run_decide.with_halts(snap, _halts(view, rows, found))


def _standby_items(
    view: lane.PlanView, rows: dict[str, list[lane.LaneRow]], found: liveness.Probes | None
) -> tuple[list[dict[str, Any]], list[str]]:
    """待機を出る手の対象（`Snapshot.standby`）と、待ちが残る待機レーンのスプリント（`Snapshot.waiting`）（#5151）。

    レーンごとに `waits.standby_of` を 1 回呼ぶ。未完了の予約を持つレーンは待ちの一致を見ずに予約から復元し、予約が無く待ちのすべてが
    解けたレーンは待ちから作る。待ちが残り予約が無いレーンは `waiting` に載せる。"""
    items: list[dict[str, Any]] = []
    waiting: list[str] = []
    table = found.wrappers() if found is not None else None
    for name in view.lanes:
        row = next((r for r in rows[name] if r.state == lane.RUNNING and r.sprint_id), None)
        got = waits.standby_of(view, rows, name)
        if row is None or (not got.waits and got.reserved is None):
            continue
        if got.reserved is None and set(got.released) != set(got.waits):
            waiting.append(str(row.sprint_id))
            continue
        items.append(_standby_item(view, name, row, got, table, found))
    return items, waiting


def _standby_item(
    view: lane.PlanView,
    name: str,
    row: lane.LaneRow,
    got: Standby,
    table: Mapping[str, Mapping[str, Any]] | None,
    found: liveness.Probes | None,
) -> dict[str, Any]:
    """`Snapshot.standby` の 1 件。`got.reserved` があればその予約の手と覆いを、無ければ解けた待ちを覆いにする。"""
    covers = got.reserved.covers if got.reserved is not None else got.waits
    approvals = {w.key for w in covers if w.reason == APPROVAL_WAIT}
    requests = [k for k in view.requests if k in approvals]
    marks = [view.standby_marks.get((name, w.reason, w.key)) for w in covers]
    seqs = [row.held_seq if w.reason == PHASE_WAIT else row.answered_seq for w in covers]
    seqs += [m.seq for m in marks if m is not None and m.kind == "returned-partial"]
    spent = [(w.key, m.act) for w, m in zip(covers, marks) if m is not None and m.kind == "returned-spent"]
    single = len(requests) == 1 and len(covers) == 1
    tool_use = view.requests[requests[0]].body.get("tool_use_id") if single else None
    deliver = bool(tool_use) and view.requests[requests[0]].delivered != delivery.VIA_SCREEN
    wrapper = found.wrapper_name(name) if found is not None else launch.view_wrapper(view, name)
    return {
        "lane": name,
        "row": row.key,
        "sid": row.sprint_id,
        "seq": max(seqs, default=0),
        "covers": [[w.reason, w.key] for w in covers],
        "requests": requests,
        "reserved": got.reserved.act if got.reserved is not None else None,
        "spent": [list(x) for x in spent],
        "vanished": table is not None and not liveness.wrapper_running(table.get(wrapper)),
        "route": "deliver" if deliver else "launch",
    }


def _delivering(deliveries: Sequence[delivery.Delivery]) -> set[tuple[str, str]]:
    """返送の対象のリクエストを持つ（レーン, 作業のキー）。作業を特定できなかったリクエストは数えない。"""
    return {(d.lane, d.row) for d in deliveries if d.row}


def _answered_item(name: str, row: lane.LaneRow, sid: Any) -> tuple[Any, ...] | None:
    """回答の後の続きの項目 `(レーン名, 作業のキー, 子の ID, 回答の番号)`。続きを待たない作業は None。"""
    return (name, row.key, sid, row.answered_seq) if row.awaiting_next else None


def _recording(
    sprint: Callable[[str], Mapping[str, Any] | None], record: dict[str, Mapping[str, Any] | None]
) -> Callable[[str], Mapping[str, Any] | None]:
    """スプリントの待ちを読む口を、受けた結果を `record` に残す形で包む。"""

    def read(sid: str) -> Mapping[str, Any] | None:
        record[sid] = out = sprint(sid)
        return out

    return read


@durable.step
def observe(spec: dict[str, Any], spent: Sequence[str] = (), settled: Sequence[str] = ()) -> dict[str, Any]:
    """計画とレーンのステートマシンを読む耐久ステップ。生死の材料は、ステートマシンの接続を閉じてから読む。`spent` は `Observe.spent`、
    `settled` は `Observe.settled`。

    判定の前の読みに、済んでいない再開の指示のある実行中の作業があれば、生死の判定の後に読み直して分類し（`_recovering`）、写しへ
    載せる（`run_decide.with_recovery`）。無ければ読み直さず、写しは指示の無いときと同じになる（指示の無い計画で、読み直しの
    たびに DB の読み取りを増やさない。#4575）。"""
    with _conn(spec) as conn:
        view, rows = lane.read_view(conn, spec["plan_id"])
        view = dataclasses.replace(view, require_final=_require_final(spec))
        moved = last_moved(conn, view, rows)
        merged = merged_rows(conn, view, rows)
        targets = _targets(view, rows, settled)
    found = probes(spec["repo"], spec["plan"])
    release = release_assemble.observed_phase(view, Path(spec["cwd"]))
    if not targets:
        return run_decide.with_release(run_decide.with_merged(snapshot_of(view, rows, found, moved, spent), merged), release)
    # 生死の判定が受けた `ndf progress wait` の結果を子の ID ごとに残す（再開の指示の分類が使う。1 回の読み直しの中だけで使う）
    record: dict[str, Mapping[str, Any] | None] = {}
    watching = dataclasses.replace(found, sprint=_recording(found.sprint, record))
    snap = snapshot_of(view, rows, watching, moved, spent)
    snap = run_decide.with_release(run_decide.with_merged(snap, merged), release)
    return run_decide.with_recovery(snap, _recovering(spec, found, settled, targets, record))


def _pending_instruction(row: lane.LaneRow, done: set[str]) -> bool:
    """実行中の作業に、済んでいない再開の指示があるか。済んだかは `<子の ID>:<番号>` が `done` に載るかで数える。"""
    return row.active and row.recovery_seq > 0 and run_decide.instruction_token(row.sprint_id, row.recovery_seq) not in done


def _targets(view: lane.PlanView, rows: dict[str, list[lane.LaneRow]], settled: Sequence[str]) -> tuple[str, ...]:
    """判定の前の読みで、済んでいない再開の指示のある実行中の作業の子の ID。"""
    done = set(settled)
    return tuple(str(r.sprint_id) for _name, r in _live(view, rows) if _pending_instruction(r, done))


# 分類の順 3 で、そのレーンを持ち越すリクエストの種類（レーンの質問とリリース承認）
ASKING_KINDS = (table.QUESTION_KIND, table.RELEASE_KIND)


def _recovering(
    spec: dict[str, Any],
    found: liveness.Probes,
    settled: Sequence[str],
    targets: Sequence[str],
    observed: Mapping[str, Mapping[str, Any] | None],
) -> Recovered:
    """生死の判定の後に計画と順番表を 1 回読み直し、済んでいない再開の指示のある実行中の作業を分類する（#4575）。

    判定の前の読みは受け取らず、対象は `targets` で受ける。判定の間に終わった作業・回答が載った作業・計画の止め方の変化を、
    この読みだけで決めるためである。ラッパーの一覧は `found.wrappers()` を明示して呼ぶ（1 回の読み直しの中で結果を覚えるので、
    生死の判定が読んでいれば打ち直さない。判定が一覧を読まない計画でも、一度は確かめる）。"""
    with _conn(spec) as conn:
        view, rows = lane.read_view(conn, spec["plan_id"])
    read = _Reread(spec, found, found.wrappers(), observed, view.state == run_decide.CANCELLED)
    asking = {r.lane for r in view.open_requests() if r.body.get("kind") in ASKING_KINDS}
    done = set(settled)
    active = {str(r.sprint_id): (name, r) for name, r in _live(view, rows)}
    delivering = _delivering(delivery.pending(view, rows))
    works: list[dict[str, Any]] = []
    # 回答の項目は、判定の前の対象とこの読みの対象の和について、この読みの値にする（実行中でない・続きを待たない作業と、
    # 返送だけが扱う作業は None）
    answered: dict[str, tuple[Any, ...] | None] = dict.fromkeys(targets)
    for sid, (name, r) in active.items():
        pending = _pending_instruction(r, done)
        if sid in answered or pending:
            answered[sid] = None if (name, r.key) in delivering else _answered_item(name, r, sid)
        if pending:
            works.append(_work_of(read, name, r, sid, name in asking))
    ended = tuple(sid for sid in targets if sid not in active)
    return Recovered(works, answered, ended, tuple(view.lanes), view.state, lane.wakeable_lanes(view, rows))


@dataclass(frozen=True)
class _Reread:
    """`_recovering` の 1 回の読み直しで、分類する作業のすべてが共有する値。`listing` はラッパーの一覧（読めなければ None）、
    `cancelled` は計画が中止されたか。"""

    spec: dict[str, Any]
    found: liveness.Probes
    listing: Mapping[str, Mapping[str, Any]] | None
    observed: Mapping[str, Mapping[str, Any] | None]
    cancelled: bool


def _work_of(read: _Reread, name: str, row: lane.LaneRow, sid: str, held: bool) -> dict[str, Any]:
    """済んでいない再開の指示のある実行中の作業 1 件を分類し、`Recovered.works` の記録を組み立てる。`held` はそのレーンに
    質問かリリース承認のリクエストが開いているか。"""
    listing = read.listing
    running = listing is not None and liveness.wrapper_running(listing.get(read.found.wrapper_name(name)))
    sprint = functools.partial(_sprint_of, read.spec, sid, read.observed)
    kind = liveness.classify(liveness.Materials(listing is not None, running, read.cancelled, row.awaiting_next, held, sprint))
    return {
        "lane": name,
        "row": row.key,
        "sid": sid,
        "seq": row.recovery_seq,
        "awaiting": row.awaiting_next,
        "answered_seq": row.answered_seq,
        "kind": kind,
    }


def _sprint_of(spec: dict[str, Any], sid: str, observed: Mapping[str, Mapping[str, Any] | None]) -> str:
    """分類の順 4 の値。同じ読み直しの `ndf progress wait` の結果で分かればその値、分からなければ記録と排他を直接読む（決定 10）。"""
    known = _observed_state(observed.get(sid))
    return known if known is not None else _sprint_state(spec, sid)


def _observed_state(out: Mapping[str, Any] | None) -> str | None:
    """生死の判定が受けた `ndf progress wait` の結果から、工程の処理が動いているか（`working`）、記録は読めて動いていないか
    （`idle`。成功か承認ゲートの回答待ち）。ほかの停止と結果なしは分からない（None）。`liveness.sprint_wait` はほかの停止も
    `idle` にするので使わない。"""
    if out is None:
        return None
    if liveness.working_result(out):
        return liveness.SPRINT_WORKING
    return liveness.SPRINT_IDLE if out.get("status") in (result.OK, result.GATE) else None


def _sprint_state(spec: dict[str, Any], sid: str) -> str:
    """スプリントの記録を読み（`command.read_current`）、工程の処理が動いているか（`ndf progress wait` と同じ `store.is_live`）を
    確かめる。`ndf progress wait` を打たず、回答の反映も GitHub の読み取りもしない。開けないか読めなければ `unknown`。"""
    try:
        with store.open_store(spec["url"], Path(spec["root"])) as st:
            with store.transaction(st) as conn:
                command.read_current(conn, sid)
            return liveness.SPRINT_WORKING if store.is_live(st, sid) else liveness.SPRINT_IDLE
    except (*command.STOPPABLE, OSError):  # noqa: NDF401 記録を読めない作業は分類の順 4 で持ち越す（次の読み直しで読み直す）
        return liveness.SPRINT_UNKNOWN


def first_input(conn: Any, plan_id: str, act: Launch) -> str:
    """起動するレーンへ渡す最初の入力。計画のリポジトリと別のリポジトリのレーンや、起動する入力を組めない
    行なら `launch.Unsupported`。"""
    view, _ = lane.read_plan(conn, plan_id)
    declared = view.lane_repo(act.lane)
    if declared != view.repo:
        raise launch.Unsupported(f"レーン {act.lane} はリポジトリ {declared} を定義しているが、保存先を解決できない（計画は {view.repo}）")
    rows = lane.fold_lane(store.read_events(conn, view.lanes[act.lane].machine_id))
    row = next(r for r in rows if r.key == act.row)
    # 開発ループの行のループの名前（レーン名）。続け方と中止の仕方がスプリントの行と違う（#3558）
    loop = launch.loop_of(act.lane, row)
    # 開発ループの起動し直しと、再開の指示を受けた作業の回答の後の起動は、消えた会話のキーを引き継ぐ（#4575 の決定 8）
    takeover = act.recovery or (act.resume is not None and row.recovery_seq > 0)
    if act.cancel is not None:
        return launch.prompt(view.name, act.lane, launch.cancel_commands(act.cancel, loop))
    if act.resume is not None:
        return launch.prompt(view.name, act.lane, launch.resume_commands(act.resume, loop, takeover))
    if act.goal is not None:
        return launch.goal_prompt(view.name, act.lane, act.goal, loop, takeover)
    return launch.start_prompt(view.name, act.lane, view.lanes[act.lane].machine_id, row)


@durable.step
def launch_lane(spec: dict[str, Any], lane_name: str, row: str, how: dict[str, Any]) -> dict[str, Any]:
    """レーンの conductor を起動する耐久ステップ。済んだ起動は回復のときに打ち直さない。`how` は `Launch` の
    cancel・resume・seq・halt・goal。`halt` なら起動せずに、最後の行が終わったレーンのラッパーを止める（#3173）。"""
    act = Launch(lane_name, row, **how)
    if act.halt:
        return launch.stop(spec["repo"], spec["plan"], lane_name)
    try:
        with _conn(spec) as conn:
            first = first_input(conn, spec["plan_id"], act)
            view, rows = lane.read_view(conn, spec["plan_id"])
            own = machine.lanes_of(view, rows)
            seat = _seat(view, lane_name, row)
            ran = next((r for r in rows[lane_name] if r.key == row), None) if lane_name in rows else None
    except launch.Unsupported as exc:
        return {"ok": False, "final": True, "detail": str(exc)}
    wrapper = launch.wrapper_name(spec["repo"], spec["plan"], lane_name)

    def go(
        held: tuple[str, ...] = (), standby: tuple[str, ...] = (), *, seated: bool = False, chosen: Path | None = None
    ) -> dict[str, Any]:
        # 前の行を終えた conductor のラッパーも同じ名前で残るので、置き換えて起動する。止めるのはハブが上限を判定した後（#3989 の決定 7）。
        # `held` は起動の許可が数えた、実行中の行を持つレーン（ラッパーの生死を問わない。ハブが動いているラッパーとの和集合を数える。決定 3）。
        # `standby` はそのうち待機レーンで、ハブが本数から引く（#5151）
        seat_args = launch.Seat(seat, seated, held, chosen, standby)
        got = launch.replace(spec["repo"], spec["plan"], lane_name, Path(spec["cwd"]), first, seat_args)
        if act.recovery and got.get("ok"):
            work = launch.loop_of(lane_name, ran) if ran is not None else None
            _log_recovery(spec, lane_name, wrapper, row, f"開発ループ {work}" if work else str(act.sprint), _recovery_reason(act))
        return got

    if act.recovery:
        # 再開の指示による起動し直しは、打つ直前に一覧を読み直し、動いている conductor を置き換えない（#4575 の決定 5）
        skipped = _relaunch_check(launch.wrappers(), wrapper)
        if skipped is not None:
            return skipped
    where = machine.indexed_place(spec)
    if not act.continues:
        return machine.admitted(own, wrapper, lambda: launch.wrappers(), go, where, starts=True)
    # 動いているレーンの続き（中止・回答の後の next・/goal の入れ直し）は、行を始めた起動の席を使い、上限で待たせない
    chosen = launch.installed_entry(Path(spec["cwd"]))
    got = go(seated=True, chosen=chosen)
    if not got.get("no_seat"):
        return got
    return _retry_without_seat(own, wrapper, where, act.recovery, lambda held, standby: go(held, standby, chosen=chosen))


def _seat(view: lane.PlanView, lane_name: str, row: str) -> str:
    """行を始めた起動の席（`マシン ID:行`）。続きの起動はこの席を使う（`launch_lane` と `_relaunch`）。"""
    return f"{view.lanes[lane_name].machine_id}:{row}"


def _retry_without_seat(
    own: machine.PlanLanes,
    wrapper: str,
    where: machine.PlanPlace,
    recovery: bool,
    go: machine.Go,
    counted: tuple[tuple[str, ...], tuple[str, ...]] | None = None,
) -> dict[str, Any]:
    """登録簿に席が無い（手で起動したレーンなど）続きの起動の打ち直し。起動の許可（レーン数の上限の判定）を通して、席の指定を
    外して打ち直す。導入先は選び直さない（#4575 の決定 6）。`counted`（呼んだ排他の中で数えた `held`・`standby`）があれば、許可を呼び直さず
    その値で打つ（待機を出る手は、すでに起動の排他の中にいる。#5151）。上限に当たれば起動の待ちで、失敗に数えない。起動し直し（`recovery`）
    は、許可が数えるために読んだ一覧でもう一度確かめてから打つ。結果には `no_seat` を付ける。"""
    if counted is not None:
        return {**go(*counted), "no_seat": True}
    seen: list[Mapping[str, Mapping[str, Any]] | None] = []

    def listed() -> Mapping[str, Mapping[str, Any]] | None:
        seen.append(launch.wrappers())
        return seen[-1]

    def again(held: tuple[str, ...], standby: tuple[str, ...]) -> dict[str, Any]:
        skipped = _relaunch_check(seen[-1], wrapper) if recovery and seen else None
        return skipped if skipped is not None else go(held, standby)

    retried = machine.admitted(own, wrapper, listed, again, where, starts=False)
    return {**retried, "no_seat": True}


def _relaunch_check(listing: Mapping[str, Mapping[str, Any]] | None, wrapper: str) -> dict[str, Any] | None:
    """再開の指示による起動し直しを打つ前の確かめ。一覧を読めなければ打たずに失敗、期待する名前のラッパーが動いていれば打たずに
    成功の結果を返す。打ってよければ None。"""
    if listing is None:
        return {"ok": False, "detail": f"ラッパーの一覧を読めないので、{wrapper} を起動し直さない"}
    if liveness.wrapper_running(listing.get(wrapper)):
        return {"ok": True, "detail": f"ラッパー {wrapper} が既に動いているので、起動し直さない"}
    return None


def _recovery_reason(act: Launch) -> str:
    """起動し直しの理由（`run.log` の 1 行）。"""
    if act.cancel is not None:
        return "止めた計画の中止"
    if act.resume is not None:
        return "回答の後の続き"
    return "ラッパーが無い"


def _log_recovery(spec: dict[str, Any], lane_name: str, name: str, row: str, work: str, reason: str) -> None:
    """起動し直したレーンを、計画の記録の保存先の `run.log` へ 1 行残す（#4575 の非機能の運用・保守性）。書けなければ標準エラーに
    警告して続ける（起動は済んでいる）。"""
    line = f"ndf lanes: レーン {lane_name} を起動し直した（ラッパー {name}・作業 {row}・続ける作業 {work}・理由 {reason}）\n"
    try:
        where = record_dir(Path(spec["cwd"]), spec["plan"])
        where.mkdir(parents=True, exist_ok=True)
        with (where / RUN_LOG).open("a", encoding="utf-8") as log:
            log.write(line)
    except (OSError, places.PlaceError) as exc:
        print(f"ndf lanes: 起動し直しを {RUN_LOG} に残せない: {exc}", file=sys.stderr)


def write_report(conn: Any, plan_id: str, notice: Report) -> str | None:
    """起動できなかったレーン・止まったレーン・止められないラッパー（`notice.kind`）を計画のステートマシンのリクエストとして書き、
    開いたリクエストのキーを返す。`notice.facts` はリクエストの中身へ足す。

    判断が使った写しは起動の前のもので、その間に計画が止められていることがある。同じトランザクションで計画の状態を
    読み直し、動いていない・区切りで止めた計画でなければ（終わった計画のステートマシンへは事象を書けない）書かずに None を返す。
    """
    view, _ = lane.read_plan(conn, plan_id)
    if view.state not in run_decide.WATCHED_STATES:
        return None
    facts = {str(k): v for k, v in notice.facts}
    body = {**facts, "lane": notice.lane, "kind": notice.kind, NOTICE_FIELDS[notice.kind]: notice.key, "detail": notice.detail}
    return table.open_request(conn, plan_id, body, NOTICE_REASONS[notice.kind].format(notice.lane), REPORT_ACTOR)


@durable.step
def report(spec: dict[str, Any], notice: dict[str, Any]) -> str | None:
    """レーンの知らせ（`Report` の項目の辞書）を計画のステートマシンのリクエストとして書く耐久ステップ（`write_report`）。"""
    got = Report(**{**notice, "facts": tuple(tuple(f) for f in notice["facts"])})
    with _conn(spec) as conn:
        return write_report(conn, spec["plan_id"], got)


def withdraw_report(conn: Any, plan_id: str, request: str, lane_name: str) -> bool | None:
    """止まりの知らせのリクエストを、レーンが動き出したので閉じる（#2585）。計画が動いていない・区切りで止めた計画でない・
    リクエストが既に閉じていれば書かずに None を返す。"""
    view, _ = lane.read_plan(conn, plan_id)
    if delivery.watched_open(view, request) is None:
        return None
    table.close_request(conn, plan_id, request, f"レーン {lane_name} が動き出した", REPORT_ACTOR)
    return True


@durable.step
def withdraw(spec: dict[str, Any], request: str, lane_name: str) -> bool | None:
    """止まりの知らせを閉じる耐久ステップ（`withdraw_report`）。"""
    with _conn(spec) as conn:
        return withdraw_report(conn, spec["plan_id"], request, lane_name)


def write_release(conn: Any, plan_id: str, act: Release) -> bool | None:
    """作業の触る場所を外す（`touches_released`）か、比較へ戻す（`touches_restored`）事象を書く（#4304 の I6）。書けたら真。

    同じトランザクションで計画を読み直し、動いていない・区切りで止めた計画でなければ書かずに None。外してある作業を外す・
    外していない作業を戻すときは書かずに偽（耐久ステップの回復で同じ記録を 2 回書かない）。"""
    lane.lock_plan(conn, plan_id)
    view, _ = lane.read_plan(conn, plan_id)
    if view.state not in run_decide.WATCHED_STATES:
        return None
    if ((act.lane, act.row) in view.released) != act.restore:
        return False
    kind = "touches_restored" if act.restore else "touches_released"
    table._append(conn, plan_id, [model.EventDraft(kind, REPORT_ACTOR, act.lane, payload={"row": act.row, "sprint_id": act.sprint_id})])
    return True


@durable.step
def release_touches(spec: dict[str, Any], lane_name: str, row: str, sprint_id: str, restore: bool) -> bool | None:
    """触る場所を外すか比較へ戻す耐久ステップ（`write_release`）。"""
    with _conn(spec) as conn:
        return write_release(conn, spec["plan_id"], Release(lane_name, row, sprint_id, restore))


@durable.step
def order_overlap(spec: dict[str, Any], request: str) -> dict[str, Any] | None:
    """重なりの知らせに既定の順序を付ける耐久ステップ（`run_order.write_order`）。"""
    with _conn(spec) as conn:
        return run_order.write_order(conn, spec["plan_id"], request)


@durable.step
def lift_order(spec: dict[str, Any]) -> dict[str, Any] | None:
    """既定の順序が足した `after` を外す耐久ステップ（`run_order.write_lift`）。"""
    with _conn(spec) as conn:
        return run_order.write_lift(conn, spec["plan_id"])


def _relaunch(spec: dict[str, Any], lane_name: str, row: str, first: str) -> dict[str, Any]:
    """動いているレーンの続きの起動（`launch_lane` の続きの分岐と同じ形）を、最初の入力 `first` で打つ。行を始めた起動の席を使い、
    登録簿に席が無ければ起動の許可を通して席の指定を外して打ち直す。"""
    with _conn(spec) as conn:
        view, rows = lane.read_view(conn, spec["plan_id"])
        own = machine.lanes_of(view, rows)
        seat = _seat(view, lane_name, row)
    wrapper = launch.wrapper_name(spec["repo"], spec["plan"], lane_name)
    chosen = launch.installed_entry(Path(spec["cwd"]))

    def go(held: tuple[str, ...] = (), standby: tuple[str, ...] = (), *, seated: bool = False) -> dict[str, Any]:
        return launch.replace(
            spec["repo"], spec["plan"], lane_name, Path(spec["cwd"]), first, launch.Seat(seat, seated, held, chosen, standby)
        )

    got = go(seated=True)
    if not got.get("no_seat"):
        return got
    where = machine.indexed_place(spec)
    return _retry_without_seat(own, wrapper, where, False, go)


# --- 待機を出る手（#5151） -------------------------------------------------------------------------


def _leave_of(doc: Mapping[str, Any]) -> Leave:
    """耐久の記録に残した `Leave` の項目の辞書（JSON を通ると組がリストになる）から `Leave` を作る。"""
    pairs = lambda key: tuple(tuple(p) for p in doc.get(key, ()))  # noqa: E731
    fields = {k: v for k, v in doc.items() if k not in ("covers", "requests", "spent")}
    return Leave(**fields, covers=pairs("covers"), requests=tuple(doc.get("requests", ())), spent=pairs("spent"))  # type: ignore[arg-type]


def _write_tried(conn: Any, plan_id: str, act: Leave, outcome: str, attempt: str | None = None) -> int:
    """予約の手が結果を確かめる試行を打った記録（`standby_tried`）を書き、その事象の番号を返す。"""
    body = {"lane": act.lane, "row": act.row, "act": act.key, "outcome": outcome, **({"attempt": attempt} if attempt else {})}
    return table._append(conn, plan_id, [model.EventDraft("standby_tried", REPORT_ACTOR, act.lane, payload=body)])[-1]


def _covers_doc(covers: Sequence[tuple[str, str]]) -> list[dict[str, str]]:
    return [{"reason": reason, "key": key} for reason, key in covers]


def _reserve(conn: Any, plan_id: str, act: Leave, wrapper: str) -> bool:
    """空きを予約する（`standby_left`）。計画を読み直し、動いていて、覆う待ちがすべて解けたまま覆われていなければ書いて真。
    `child` には、同じ排他の中で読んだラッパーの状態の `pid` と `child_pid` を載せる。"""
    lane.lock_plan(conn, plan_id)
    view, rows = lane.read_view(conn, plan_id)
    if view.state != run_decide.RUNNING:
        return False
    got = waits.standby_of(view, rows, act.lane)
    if any(Wait(reason, key) not in got.released for reason, key in act.covers):
        return False
    held = leave_probe.child(wrapper)
    body: dict[str, Any] = {"lane": act.lane, "row": act.row, "act": act.key, "covers": _covers_doc(act.covers)}
    body["child"] = None if held is None else {"pid": held[0], "child_pid": held[1]}
    table._append(conn, plan_id, [model.EventDraft("standby_left", REPORT_ACTOR, act.lane, payload=body)])
    return True


def _unreceived(view: lane.PlanView, rows: Mapping[str, list[lane.LaneRow]], act: Leave) -> list[tuple[str, str]]:
    """予約 `act` が覆い、まだ受領の記録が無い（予約のままの）待ちの（理由, キー）。"""
    row = next((r for r in rows[act.lane] if r.key == act.row), None)
    out = []
    for reason, key in act.covers:
        mark = view.standby_marks.get((act.lane, reason, key))
        if (
            mark is not None
            and mark.kind == "left"
            and mark.act == act.key
            and (row is None or not waits.received(view, row, mark, Wait(reason, key)))
        ):
            out.append((reason, key))
    return out


def _return_reservation(conn: Any, plan_id: str, act: Leave, cause: str) -> bool:
    """予約のうち受領の記録が無い待ちだけを戻す（`standby_returned`）。計画が止まっているか、どれも戻すものが無ければ書かずに偽。
    `cause` は一部受領なら `partial`、試行が尽きたか `final` の失敗なら `spent`。"""
    lane.lock_plan(conn, plan_id)
    view, rows = lane.read_view(conn, plan_id)
    back = _unreceived(view, rows, act) if view.state in run_decide.WATCHED_STATES else []
    if not back:
        return False
    body = {"lane": act.lane, "row": act.row, "act": act.key, "covers": _covers_doc(back), "cause": cause}
    table._append(conn, plan_id, [model.EventDraft("standby_returned", REPORT_ACTOR, act.lane, payload=body)])
    return True


def _launch_input(view: lane.PlanView, rows: Mapping[str, list[lane.LaneRow]], act: Leave) -> str:
    """続きの起動の最初の入力。承認を覆うなら覆った回答を並べた `leave_line`、フェーズの待ちだけなら待ちの解けた後の起動と同じ入力に
    `row resumed --act <予約の手のキー>` を付ける。"""
    row = next(r for r in rows[act.lane] if r.key == act.row)
    loop = launch.loop_of(act.lane, row)
    takeover = row.recovery_seq > 0
    requests = [view.requests[k] for k in act.requests if k in view.requests]
    if requests:
        return delivery.leave_line(view.name, requests, row, loop, act.key, takeover)
    return launch.prompt(view.name, act.lane, launch.resume_commands(act.sprint, loop, takeover, act.key))


def _send_leave(
    spec: dict[str, Any], act: Leave, counted: tuple[tuple[str, ...], tuple[str, ...]], launch_only: bool = False
) -> dict[str, Any]:
    """`act.route` に従って、返送か続きの起動を 1 回打つ。`counted` は呼んだ排他の中で数えた（`held`, `standby`）。

    返送（`deliver`）は `ndf relay answer --require-cache`。入れば受領として `answer_delivered` を書く。確定して入らなければ続きの起動へ、
    未確定（`pending`）なら取り下げてから決める（取り下げられなければ予約を残して待つ）。続きの起動の成功は受領の証拠にしない。
    起動を頼む前に `standby_tried`（`launching`）を書き、その番号を `tried` に載せる。結果の `sent` は返送か起動を打ったか。"""
    plan_id = spec["plan_id"]
    wrapper = launch.wrapper_name(spec["repo"], spec["plan"], act.lane)
    with _conn(spec) as conn:
        view, rows = lane.read_view(conn, plan_id)
        first = _launch_input(view, rows, act)
        row = next(r for r in rows[act.lane] if r.key == act.row)
        asked = view.requests.get(act.requests[0]) if act.requests else None
        seat = _seat(view, act.lane, act.row)
    if act.route == "deliver" and not launch_only and asked is not None:
        loop = launch.loop_of(act.lane, row)
        line = delivery.answer_line(spec["plan"], asked, row, loop, row.recovery_seq > 0, act.key)
        sent = delivery.to_wrapper(wrapper, str(asked.body["tool_use_id"]), line, require_cache=True)
        if sent["ok"]:
            with _conn(spec) as conn:
                delivery.record_delivered(conn, plan_id, asked.key, delivery.VIA_SCREEN)
            return {"ok": True, "sent": True, "via": delivery.VIA_SCREEN, "received": [asked.key], "detail": str(sent["detail"])}
        if sent.get("pending"):
            held_on = _pending_try(spec, act, wrapper, asked, sent.get("attempt"))
            if held_on is not None:
                return held_on
        elif not sent.get("settled"):
            return {"ok": False, "sent": True, "detail": str(sent["detail"])}
    with _conn(spec) as conn:
        tried = _write_tried(conn, plan_id, act, "launching")
    chosen = launch.installed_entry(Path(spec["cwd"]))

    def go(held: tuple[str, ...] = (), standby: tuple[str, ...] = (), *, seated: bool = False) -> dict[str, Any]:
        seat_args = launch.Seat(seat, seated, held, chosen, standby)
        return launch.replace(spec["repo"], spec["plan"], act.lane, Path(spec["cwd"]), first, seat_args)

    got = go(*counted, seated=True)
    if got.get("no_seat"):
        got = _retry_without_seat(machine.PlanLanes("", ()), wrapper, machine.indexed_place(spec), False, go, counted)
    return {**got, "sent": True, "launched": bool(got.get("ok")), "tried": tried}


def _pending_try(spec: dict[str, Any], act: Leave, wrapper: str, asked: lane.Request, attempt: Any) -> dict[str, Any] | None:
    """返送が未確定（`pending`）だった試行を記録して取り下げる。取り下げられれば None（続きの起動へ進む）、取り下げられなければ
    予約を残す待ち（`in-flight`）の結果を返す。ラッパーが要求を取った・結果がある・確かめられないときに起動すると、後から回答が
    入った会話を置き換えるおそれがある。"""
    with _conn(spec) as conn:
        _write_tried(conn, spec["plan_id"], act, "pending", str(attempt) if attempt else None)
    if attempt and delivery.withdraw_attempt(wrapper, str(asked.body["tool_use_id"]), str(attempt)) == "withdrawn":
        return None
    return {"ok": False, "sent": True, "waiting": {"reason": IN_FLIGHT}, "detail": "返送の結果が未確定なので、次の読み直しで照合する"}


IN_FLIGHT = "in-flight"


def _mark_of(view: lane.PlanView, act: Leave) -> Any:
    """予約 `act` の（覆いのどれかの）`standby_left` の記録。見つからなければ None。"""
    found = [view.standby_marks.get((act.lane, reason, key)) for reason, key in act.covers]
    return max((m for m in found if m is not None and m.kind == "left" and m.act == act.key), key=lambda m: m.seq, default=None)


def _reconcile(spec: dict[str, Any], act: Leave) -> tuple[str, int | None]:
    """引き継いだ予約を、受領の記録・ラッパーとハブの処理中の要求・予約の後の `standby_tried` と照合する（#5151）。

    返す語は `done`（すべて受領）・`partial`（一部だけ受領）・`in-flight`（処理中）・`fresh`（予約の後に打った試行が無い）・
    `continue`（前の試行の返送が入らないと確定したので続きの起動だけ）・`retry`（受領が無いまま終わった試行。2 つ目の値がその
    `standby_tried` の番号）・`stale`（予約が無くなった）。受領したキーには `answer_delivered`（経路 `reconcile`）を補う。
    続きの起動が成功しただけのキーは受領に数えない。予約の後かは計画の事象の番号で決める。"""
    plan_id, wrapper = spec["plan_id"], launch.wrapper_name(spec["repo"], spec["plan"], act.lane)
    with _conn(spec) as conn:
        view, rows = lane.read_view(conn, plan_id)
    mark, row = _mark_of(view, act), next((r for r in rows[act.lane] if r.key == act.row), None)
    if mark is None or row is None:
        return "stale", None
    got = _received_keys(spec, view, row, act, mark, wrapper)
    if len(got) == len(act.covers):
        return "done", None
    if _in_flight(view, act, mark, wrapper):
        return IN_FLIGHT, None
    if got:
        return "partial", None
    tried = view.standby_tries.get((act.lane, act.key))
    if tried is None or tried[0] < mark.seq:
        return "fresh", None
    seq, outcome, attempt = tried
    if outcome != "pending":
        return "retry", seq
    return _settled_try(view, act, wrapper, attempt)


def _received_keys(
    spec: dict[str, Any], view: lane.PlanView, row: lane.LaneRow, act: Leave, mark: Any, wrapper: str
) -> list[tuple[str, str]]:
    """予約が覆った待ちのうち受領したもの。承認は回答の結果が `entered` でも受領で、`answer_delivered` を補う。"""
    out, record = [], []
    for reason, key in act.covers:
        request = view.requests.get(key) if reason == APPROVAL_WAIT else None
        if waits.received(view, row, mark, Wait(reason, key)):
            out.append((reason, key))
        elif request is not None and request.body.get("tool_use_id") and leave_probe.entered(wrapper, str(request.body["tool_use_id"])):
            out.append((reason, key))
            record.append(key)
    if record:
        with _conn(spec) as conn:
            for key in record:
                delivery.record_delivered(conn, spec["plan_id"], key, VIA_RECONCILE)
    return out


VIA_RECONCILE = "reconcile"


def _in_flight(view: lane.PlanView, act: Leave, mark: Any, wrapper: str) -> bool:
    """処理中か: 生きているラッパーに回答の要求がある・ハブに未処理の要求がある・予約の後に起動した子が生きている。
    予約と同じ（`pid`, `child_pid`）の子は予約より前からいる子で、数えない。"""
    if leave_probe.hub_pending(wrapper):
        return True
    if not leave_probe.alive(wrapper):
        return False
    if leave_probe.answer_request(wrapper) is not None:
        return True
    now = leave_probe.child(wrapper)
    return now is not None and now != mark.child


def _settled_try(view: lane.PlanView, act: Leave, wrapper: str, attempt: str | None) -> tuple[str, int | None]:
    """返送が未確定（`pending`）だった試行の続き。結果が入らないと確定していれば `continue`。結果が無くラッパーが終わっていれば、
    残った要求を取り下げてから `continue`（取り下げられなければ `in-flight`）。ラッパーが動いている間は `in-flight`。"""
    asked = view.requests.get(act.requests[0]) if act.requests else None
    tool_use = str(asked.body.get("tool_use_id")) if asked is not None else ""
    outcome = leave_probe.attempt_result(wrapper, tool_use, attempt) if attempt else None
    if outcome is not None:
        return "continue", None
    if leave_probe.alive(wrapper):
        return IN_FLIGHT, None
    left = leave_probe.answer_request(wrapper)
    if attempt and left is not None and left.get("attempt") == attempt:
        if delivery.withdraw_attempt(wrapper, tool_use, attempt) == "busy":
            return IN_FLIGHT, None
    return "continue", None


@durable.step
def leave_standby(spec: dict[str, Any], leave: dict[str, Any]) -> dict[str, Any]:
    """待機を出る手を打つ耐久ステップ（#5151）。`leave` は `Leave` の項目の辞書。

    予約が無ければ `admitted(starts=False)` の中で `_reserve` して `_send_leave` を打つ。引き継いだ予約（`reserved`）は、先に
    排他の外で `_reconcile` し、打つなら枠を取り直さず `recounted` の中で `_send_leave` を打つ。残りの試行を使い切る失敗・一部だけの
    受領では、受領していないキーだけを `standby_returned` で戻す。結果の `sent` は返送か起動を打ったか。"""
    act = _leave_of(leave)
    plan_id = spec["plan_id"]
    with _conn(spec) as conn:
        view, rows = lane.read_view(conn, plan_id)
        own = machine.lanes_of(view, rows)
    wrapper = launch.wrapper_name(spec["repo"], spec["plan"], act.lane)
    where = machine.indexed_place(spec)
    extra: dict[str, Any] = {}
    left, launch_only = act.left, False
    if act.reserved is not None:
        verdict, number = _reconcile(spec, act)
        if verdict in ("done", "stale"):
            return {"ok": True, "sent": False, "stale": verdict == "stale", "detail": "予約はすべて受領済みか、もう無い"}
        if verdict == IN_FLIGHT:
            return {"ok": False, "sent": False, "waiting": {"reason": IN_FLIGHT}, "detail": "返送か起動した子の結果を待つ"}
        if verdict == "partial":
            with _conn(spec) as conn:
                _return_reservation(conn, plan_id, act, "partial")
            return {"ok": True, "sent": False, "partial": True, "detail": "一部だけ受領したので、受領していない待ちを戻した"}
        if verdict == "retry" and number != act.counted:
            left, extra = left - 1, {"unreceived": number}
        if left <= 0:
            with _conn(spec) as conn:
                _return_reservation(conn, plan_id, act, "spent")
            return {"ok": False, "sent": False, "detail": "試行を使い切ったので予約を戻した", **extra}
        launch_only = verdict == "continue"

    def send(held: tuple[str, ...], standby: tuple[str, ...]) -> dict[str, Any]:
        if act.reserved is None:
            with _conn(spec) as conn:
                if not _reserve(conn, plan_id, act, wrapper):
                    return {"ok": False, "sent": False, "stale": True, "detail": "待ちが解けたままでなくなったので予約しない"}
        return _send_leave(spec, act, (held, standby), launch_only)

    if act.reserved is None:
        got = machine.admitted(own, wrapper, launch.wrappers, send, where, starts=False)
    else:
        got = machine.recounted(own, wrapper, launch.wrappers, send)
    got = {"sent": False, **extra, **got} if got.get("waiting") else {**extra, **got}
    if not got.get("ok") and not got.get("waiting") and not got.get("stale") and (got.get("final") or left <= 1):
        with _conn(spec) as conn:
            _return_reservation(conn, plan_id, act, "spent")
    return got


@durable.step
def deliver(spec: dict[str, Any], request: str, lane_name: str, row: str, close: bool) -> dict[str, Any]:
    """回答か結果を記録したリクエストを返送する耐久ステップ（#4304）。`close` が真なら、受け取った記録を確かめて閉じる
    （`{"closed": 真偽}`）。

    偽なら、質問の `tool_use_id` を持ち、前に画面へ渡していないリクエストは、開いた質問のラッパーへ `ndf relay answer` で渡す。
    渡せなければ（質問が開いていない・入力できなかった）、回答の後の起動し直しで渡す。レーンの作業が空のリクエストは起動し直さない。
    渡せたら `answer_delivered` を書いて `{"ok": True, ...}`、渡せなければ `{"ok": False, "detail": ...}` を返す。計画が動いていない・
    リクエストが閉じていれば何もせずに `stale` を持つ結果を返す。"""
    plan_id = spec["plan_id"]
    if close:
        with _conn(spec) as conn:
            closed = delivery.close_delivered(conn, plan_id, request)
        return {"ok": bool(closed), "closed": closed, "stale": closed is None}
    with _conn(spec) as conn:
        view, rows = lane.read_view(conn, plan_id)
        found = delivery.watched_open(view, request)
        if found is None:
            return {"ok": False, "stale": True, "detail": f"リクエスト {request} は返送の対象でなくなった"}
        work = next((r for r in rows[lane_name] if r.key == row), None) if row else None
        loop = launch.loop_of(lane_name, work) if work is not None else None
        line = delivery.answer_line(spec["plan"], found, work, loop)
        # 起動し直しの新しい会話は、再開の指示を受けた作業なら消えた会話のキーを引き継ぐ（#4575 の決定 8。`first_input` と同じ条件）
        relaunch_line = delivery.answer_line(spec["plan"], found, work, loop, work is not None and work.recovery_seq > 0)
    tool_use_id = found.body.get("tool_use_id")
    detail = "画面へ渡す質問が無い"
    if tool_use_id and found.delivered != delivery.VIA_SCREEN:
        sent = delivery.to_wrapper(launch.wrapper_name(spec["repo"], spec["plan"], lane_name), str(tool_use_id), line)
        if sent["ok"]:
            return _delivered(spec, request, delivery.VIA_SCREEN, sent)
        detail = str(sent["detail"])
    if work is None or not work.sprint_id:
        return {"ok": False, "detail": f"{detail}。続ける作業が無いので起動し直せない"}
    got = _relaunch(spec, lane_name, row, relaunch_line)
    if not got.get("ok"):
        return got
    return _delivered(spec, request, delivery.VIA_LAUNCH, got)


def _delivered(spec: dict[str, Any], request: str, via: str, got: dict[str, Any]) -> dict[str, Any]:
    """渡せた返送の記録（`answer_delivered`）を書き、結果を返す。"""
    with _conn(spec) as conn:
        written = delivery.record_delivered(conn, spec["plan_id"], request, via)
    return {"ok": True, "via": via, "detail": str(got["detail"]), "stale": written is None}


@durable.step
def complete(spec: dict[str, Any], skipped: Sequence[Sequence[int]] = ()) -> bool:
    """計画を完了にする耐久ステップ（書けたら真）。`skipped` は割り当てを断られた（課題, 失敗の世代）（`Complete.skipped`）。"""
    with _conn(spec) as conn:
        return table.complete_plan(conn, spec["plan_id"], [(int(i), int(s)) for i, s in skipped], _require_final(spec))


def _idle_lane_name(view: lane.PlanView, issue: int) -> str:
    """割り当てで足すレーンの名前（`i<番号>`、重なれば `i<番号>-2`…）。"""
    name, n = f"i{issue}", 1
    while name in view.lanes:
        n += 1
        name = f"i{issue}-{n}"
    return name


def write_assign(conn: Any, plan_id: str, act: Assign, observed: bool) -> dict[str, Any]:
    """一覧の課題を新しいレーンとして足す（`assign_idle` の本体。1 つのトランザクション）。

    排他の中で計画と一覧を読み直し、計画が動いていない・飛ばす課題を除いた一覧の先頭が `act.issue` でない・一覧の世代が
    写しより新しいときは書かずに `stale` を返す（観測の後の `idle set`・`plan pause` を拾う）。レーンは課題のスプリントの行
    1 つ・`touches` は空・`after` は同じリポジトリの終わっていないレーンのすべてで、書き手は耐久ワークフローである。
    触る場所は設計で決まるので `touches_from_design` を付け、実装の前に設計の記録と重なりの比較を待たせる。`observed`
    （耐久ワークフローが触る場所を観測する）が偽なら、待ちが解けないので付けない（#4295）。"""
    lane.lock_plan(conn, plan_id)
    view, rows = lane.read_view(conn, plan_id)
    if view.state != run_decide.RUNNING or view.idle.idle_seq > act.listed_seq:
        return {"ok": False, "stale": True}
    items = idle.current(view, rows)
    left = [issue for issue, _ in run_decide.not_skipped([(i.issue, i.item_seq) for i in items], act.skipped)]
    if not left or left[0] != act.issue:
        return {"ok": False, "stale": True}
    after = [n for n in view.lanes if view.lane_repo(n) == view.repo and any(r.state not in lane.DONE_STATES for r in rows[n])]
    name = _idle_lane_name(view, act.issue)
    rows_decl = [{"kind": "sprint", "issues": [act.issue]}]
    decl = {"name": name, "touches": [], "touches_from_design": observed, "after": after, "rows": rows_decl}
    # 計画の決まりで断られたら `model.Refused` が上がり、呼び手がトランザクションごと戻す
    table.assign_lane(conn, plan_id, decl, act.issue)
    return {"ok": True, "lane": name}


@durable.step
def assign_idle(spec: dict[str, Any], issue: int, listed_seq: int, item_seq: int, skipped: Sequence[Sequence[int]]) -> dict[str, Any]:
    """一覧の課題を新しいレーンとして足す耐久ステップ（`write_assign`）。`skipped` は引数で運ぶので、再開しても同じ値を読む。"""
    act = Assign(issue, listed_seq, item_seq, tuple((int(i), int(s)) for i, s in skipped))
    try:
        with _conn(spec) as conn:
            return write_assign(conn, spec["plan_id"], act, _require_final(spec))
    except model.Refused as exc:
        return {"ok": False, "detail": str(exc)}


@durable.step
def observe_touches(spec: dict[str, Any]) -> dict[str, Any]:
    """レーンの触る場所の観測を 1 周打つ耐久ステップ（`touches.observe_cycle`）。かかった秒数 `elapsed` を足して返す。"""
    started = time.monotonic()
    try:
        out = touches.observe_cycle(spec, touches.memory_of(spec["plan_id"]))
    except Exception as exc:  # noqa: BLE001 外部コマンド: 観測の失敗でレーンの起動と生死の判定を止めない
        print(f"ndf lanes: 触る場所の観測を打ち切った: {type(exc).__name__}: {exc}", file=sys.stderr)
        out = {"completable": False}
    return {**out, "elapsed": time.monotonic() - started}


# リクエストと触る場所を扱う手（手の型 → 耐久ステップを打つ関数）
_REQUEST_STEPS: dict[type, Callable[[dict[str, Any], Any], Any]] = {
    Withdraw: lambda spec, act: withdraw(spec, act.request, act.lane),
    Deliver: lambda spec, act: deliver(spec, act.request, act.lane, act.row, act.close),
    Release: lambda spec, act: release_touches(spec, act.lane, act.row, act.sprint_id, act.restore),
    Order: lambda spec, act: order_overlap(spec, act.request),
    Lift: lambda spec, act: lift_order(spec),
    Touches: lambda spec, act: observe_touches(spec),
    Assemble: lambda spec, act: run_assemble.perform(spec, act, record_dir(Path(spec["cwd"]), spec["plan"])),
    run_decide.Settle: lambda spec, act: run_assemble.perform(spec, act, record_dir(Path(spec["cwd"]), spec["plan"])),
}


def _perform(spec: dict[str, Any], act: run_decide.Act) -> Done:
    if type(act) in _REQUEST_STEPS:
        return Done(act, _REQUEST_STEPS[type(act)](spec, act))
    if isinstance(act, Observe):
        return Done(act, observe(spec, list(act.spent), list(act.settled)))
    if isinstance(act, Launch):
        how = {k: v for k, v in dataclasses.asdict(act).items() if k not in ("lane", "row")}
        return Done(act, launch_lane(spec, act.lane, act.row, how))
    if isinstance(act, Leave):
        return Done(act, leave_standby(spec, dataclasses.asdict(act)))
    if isinstance(act, Complete):
        return Done(act, complete(spec, [list(s) for s in act.skipped]))
    if isinstance(act, Assign):
        return Done(act, assign_idle(spec, act.issue, act.listed_seq, act.item_seq, [list(s) for s in act.skipped]))
    if isinstance(act, Report):
        notice = {**dataclasses.asdict(act), "facts": [list(f) for f in act.facts]}
        return Done(act, report(spec, notice))
    if isinstance(act, Sleep):
        durable.recv(TOPIC_WAKE, act.seconds)
        return Done(act)
    raise TypeError(f"知らない手: {act!r}")


@durable.workflow
def lanes_workflow(spec: dict[str, Any]) -> dict[str, Any]:
    """計画が終わるまで、判断のループで読み直し・起動・完了を回す。"""
    pol = Policy(
        poll=float(spec["poll"]),
        attempts=int(spec["attempts"]),
        up=float(spec.get("up") or math.inf),
        touches_every=int(spec["touches_every"]) if "touches_every" in spec else 0,
        # 返送の上限を持たない前のバージョンの起動の値は、判断の既定値で読む
        deliver_attempts=int(spec.get("deliver_attempts") or Policy.deliver_attempts),
        deliver_grace=float(spec.get("deliver_grace") or math.inf),
    )
    final = loop.run(functools.partial(run_decide.decide, pol), functools.partial(_perform, spec), RunState())
    return final.as_result()


# --- 起動 ---------------------------------------------------------------------------------------


def spec_of(where: Where, plan_id: str, plan: str, pol: Policy) -> dict[str, Any]:
    return {
        "url": where.url,
        "root": str(where.root),
        "plan_id": plan_id,
        "plan": plan,
        "repo": where.repo,
        "cwd": str(where.cwd),
        "poll": pol.poll,
        "attempts": pol.attempts,
        # 耐久の記録へ書くので、期限の無い（無限の）秒は None にする
        "up": pol.up if math.isfinite(pol.up) else None,
        "touches_every": pol.touches_every,
        "deliver_attempts": pol.deliver_attempts,
        "deliver_grace": pol.deliver_grace if math.isfinite(pol.deliver_grace) else None,
    }


@contextlib.contextmanager
def _indexed_until_done(plan_id: str) -> Iterator[None]:
    """耐久ワークフローが終わったら（区切り・中止・完了・失敗のどれでも）マシンの計画の索引から外す（#3989 の決定 3）。"""
    try:
        yield
    finally:
        machine.unindex_plan(plan_id)


def advance(where: Where, plan: str, pol: Policy, before: Callable[[], None] | None = None) -> dict[str, Any]:
    """計画の耐久ワークフローを始めるか（途中なら回復して）続け、終わるまで流して結果を返す。

    最初に `NDF_LANES_RUN` を置く。切り離しても直接打っても、耐久ワークフローが起動する子のプロセスが書き手のマーカーを受け継ぐ（決定 23）。
    `before` は実行のキーのロックを取った後、DBOS を起動する前に打つ（`durable.session`）。完了した計画では打たない。
    """
    os.environ[identity.env_name("lanes-run")] = plan
    plan_id = table.plan_id(where.repo, plan)
    with store.open_store(where.url, where.root) as st, store.transaction(st) as conn:
        view, _ = lane.read_plan(conn, plan_id)
    if view.state == run_decide.COMPLETED:
        return RunState(outcome=run_decide.OUTCOME_COMPLETED).as_result()
    with durable.session(where.root, run_key(plan), before=before, revision=LANES_REVISION), _indexed_until_done(plan_id):
        attempt = 1
        while True:
            wid = workflow_id(plan, attempt)
            if durable.status(wid) is None:
                return durable.start(lanes_workflow, wid, spec_of(where, plan_id, plan, pol))
            done = durable.result(wid)
            # 中止を起動できずに終えた 1 本と区切りで止めて終えた 1 本は記録した結果を返すだけになるので、打ち直したら
            # 次の ID で中止を試し直す・再開した計画を続ける
            if done["outcome"] not in run_decide.OUTCOMES_RESTARTABLE:
                return done
            attempt += 1


def record_dir(cwd: Path, plan: str) -> Path:
    """計画の記録の保存先（`locations` の `ndf-parallel` の下の、`ndf-files` の `parallel` の `<id>` を計画の名前にしたもの）。

    メインディレクトリの下なので、どの worktree から求めても同じで、worktree を片付けても残る。親の保存先は用意し、
    計画のフォルダは作らない。求められなければ `places.PlaceError`。
    """
    return places.prepare("ndf-parallel", cwd) / facts.value("ndf-files", "parallel", "path").replace("<id>", plan)
