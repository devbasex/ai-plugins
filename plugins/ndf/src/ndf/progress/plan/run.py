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
- 最後の行が終わったレーンのラッパーがまだ動いていれば止める（#3173）。止められなければリクエスト（中身の `kind` は
  `halt_failed`）で知らせる
- 行を始める起動は、マシン全体のプランの本数の上限（`ndf.progress.lane.machine`。#2999）に収まるときだけ打つ。
  マシンの起動の排他の中で、同じマシンで動いているレーンのプランの本数を数えてから起動し、収まらなければその読み直しでは
  起動せずに待たせる（起動の失敗に数えない）
- リクエストは同じトランザクションで計画の状態を読み直してから書く。起動の最中に計画が止められたら書かない
- レーンは計画のリポジトリ（打った場所）で起動する。別のリポジトリを定義したレーン（`repo`。同じリポジトリかの
  判定は `PlanView.lane_repo`）の保存先を解決する経路はまだ無いので、打った場所で流さずに起動できない失敗にする
- 計画の行で始められるものが無く、マシンに空きがあれば、空いた時間にやることの一覧の先頭の課題を新しいレーンとして足す
  （`assign_idle`。#4050 の受け入れ条件 12）。足したレーンは次の読み直しで行を始める起動（上限の判定を通す）になる
- 起動の最初に `NDF_LANES_RUN` を置き、耐久ワークフローが起動する子のプロセスへ書き手のマーカーを受け継がせる（決定 23）
"""

from __future__ import annotations

import contextlib
import functools
import math
import os
import subprocess
from collections.abc import Iterator, Mapping, Sequence
import dataclasses
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ndf.contracts import facts, limits
from ndf.core import durable, loop
from ndf.progress import lane, model, settings_roots, store
from ndf.progress import plan as table
from ndf.progress.lane import launch, liveness, machine
from ndf import identity
from ndf.progress.plan import idle, run_decide
from ndf.progress.plan.run_decide import Assign, Complete, Done, Launch, Observe, Policy, Report, RunState, Sleep, Withdraw

# 実行のキーの接頭辞（計画の名前を後ろに付ける）と、耐久ワークフローの ID の接尾辞
RUN_PREFIX = "lanes-"
WORKFLOW_SUFFIX = "-lanes"
# 読み直しの待ちを早めに起動する話題（送り手はまだ無く、期限で起きる）
TOPIC_WAKE = "wake"
POLL_ENV = "NDF_PARALLEL_POLL"
# 起動できなかったレーン・止まったレーンの知らせ（計画のステートマシンのリクエストの中身の kind）と、リクエストを書く主体
LAUNCH_FAILED, LANE_STALLED, HALT_FAILED = run_decide.LAUNCH_FAILED, run_decide.LANE_STALLED, run_decide.HALT_FAILED
# リクエストの中身で、知らせのキーを持つ項目（知らせの kind → 項目）と、リクエストの理由
RELIST_PENDING = run_decide.RELIST_PENDING
NOTICE_FIELDS = {LAUNCH_FAILED: "launch", LANE_STALLED: "stall", HALT_FAILED: "halt", RELIST_PENDING: "relist"}
NOTICE_REASONS = {
    LAUNCH_FAILED: "レーン {} を起動できない",
    LANE_STALLED: "レーン {} が止まった",
    HALT_FAILED: "終わったレーン {} のラッパーを止められない",
    RELIST_PENDING: "最後の行の後の一覧の作り直しが済んでいない",
}
REPORT_ACTOR = model.WORKFLOW_ACTOR
# 切り離した `ndf lanes run` の出力を足していく、計画の記録の保存先の中のファイル
RUN_LOG = "run.log"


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
    base = f"{durable.run_name(run_key(plan))}{WORKFLOW_SUFFIX}"
    return base if attempt == 1 else f"{base}-{attempt}"


def policy() -> Policy:
    """読み直しの間隔と起動の回数。間隔は環境変数があればその秒にする。"""
    given = os.environ.get(POLL_ENV, "")
    poll = float(given) if given else limits.value("parallel-run.poll", "interval")
    return Policy(
        poll=poll,
        attempts=int(limits.value("parallel-run.launch", "attempts")),
        up=limits.seconds("parallel-run.launch"),
    )


# --- 耐久ステップ -------------------------------------------------------------------------------


@contextlib.contextmanager
def _conn(spec: dict[str, Any]) -> Iterator[Any]:
    """耐久ステップがステートマシンを読み書きする接続（保存先を開き、トランザクションを張る）。"""
    with store.open_store(spec["url"], Path(spec["root"])) as st, store.transaction(st) as conn:
        yield conn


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


def last_moved(conn: Any, view: lane.PlanView, rows: dict[str, list[lane.LaneRow]]) -> dict[str, str]:
    """実行中の行を持つレーンの、最後に動いた時刻（その行の事象とスプリントのステートマシンの事象の最後の時刻。#2585）。"""
    out = {}
    for name in view.lanes:
        row = liveness.running_row(rows[name])
        if row is None or row.sprint_id is None:
            continue
        lane_at = [e.at for e in store.read_events(conn, view.lanes[name].machine_id) if e.draft.row_key == row.key]
        times = lane_at + [e.at for e in store.read_events(conn, row.sprint_id)]
        if times:
            out[name] = max(times).isoformat()
    return out


def _halts(view: lane.PlanView, rows: dict[str, list[lane.LaneRow]], found: liveness.Probes | None) -> list[tuple[str, str]]:
    """最後の行が終わった（未着手と実行中の行が無い）のに、ラッパーが動いているレーンの（レーン, 最後の行）（#3173）。

    ラッパーの一覧を読めなければ空（止めるかを決めない）。
    """
    ended = [(name, rows[name][-1].key) for name in view.lanes if rows[name] and not any(r.live for r in rows[name])]
    table = found.wrappers() if found is not None and ended else None
    if table is None:
        return []
    return [(name, row) for name, row in ended if liveness.wrapper_running(table.get(found.wrapper_name(name)))]


def read_snapshot(conn: Any, plan_id: str, found: liveness.Probes | None = None, spent: Sequence[str] = ()) -> dict[str, Any]:
    """計画とレーンのステートマシンから、判断へ渡す写しを作る。`found` があればレーンの生死を判定して止まりを載せる。"""
    view, rows = lane.read_view(conn, plan_id)
    return snapshot_of(view, rows, found, last_moved(conn, view, rows), spent)


def _released(view: lane.PlanView, rows: dict[str, list[lane.LaneRow]], name: str, row: lane.LaneRow) -> bool:
    """フェーズの待ちが解けた行か: 待ちの行で、待ったフェーズのどれかの待つ先が空になり、回答の後の next を待っていない（#4050）。

    フェーズに入る（`row_entered`）まで真のままで、起動し直した conductor の `row_resumed` では外れない。"""
    if not row.holding or row.awaiting_next:
        return False
    return any(not lane.phase_wait(view, rows, name, row, p, row.held_paths) for p in row.held_phase)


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
    `/goal` の再起動を使い切ったスプリントの ID（`Observe.spent`）、`now` は作り直しの待ちの猶予を測る時刻（既定は今）。"""
    live = [(name, r) for name in view.lanes for r in rows[name] if r.active]
    running = [(name, r.key, r.sprint_id) for name, r in live]
    answered = [(name, r.key, r.sprint_id, r.answered_seq) for name, r in live if r.awaiting_next]
    released = [(name, r.key, r.sprint_id, r.held_seq) for name, r in live if _released(view, rows, name, r)]
    reported = [r.body[NOTICE_FIELDS[r.body["kind"]]] for r in view.open_requests() if r.body.get("kind") in NOTICE_FIELDS]
    stall_requests = [(r.key, r.lane, r.body["stall"]) for r in view.open_requests() if r.body.get("kind") == LANE_STALLED]
    free = _free(view, rows, found)
    wakeable = lane.wakeable_lanes(view, rows, free)
    got = _judge(rows, view.state, found, moved if moved is not None else {}, spent)
    snap = run_decide.snapshot(view.state, lane.plan_complete(view, rows), wakeable, running, reported, answered)
    snap = run_decide.with_released(snap, released)
    items = [(i.issue, i.item_seq) for i in idle.current(view, rows)]
    assigned = [n for n in view.lanes if view.lanes[n].idle is not None and any(r.state == lane.PENDING for r in rows[n])]
    snap = run_decide.with_idle(snap, items, view.idle.idle_seq, free, _relist(view, now or datetime.now(UTC)), assigned)
    snap = run_decide.with_stalls(snap, got.stalls, got.unknown, got.judged, got.relaunch)
    snap = run_decide.with_stall_requests(snap, stall_requests)
    return run_decide.with_halts(snap, _halts(view, rows, found))


@durable.step
def observe(spec: dict[str, Any], spent: Sequence[str] = ()) -> dict[str, Any]:
    """計画とレーンのステートマシンを読む耐久ステップ。生死の材料は、ステートマシンの接続を閉じてから読む。`spent` は `Observe.spent`。"""
    with _conn(spec) as conn:
        view, rows = lane.read_view(conn, spec["plan_id"])
        moved = last_moved(conn, view, rows)
    return snapshot_of(view, rows, probes(spec["repo"], spec["plan"]), moved, spent)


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
    if act.cancel is not None:
        return launch.prompt(view.name, act.lane, launch.cancel_commands(act.cancel, loop))
    if act.resume is not None:
        return launch.prompt(view.name, act.lane, launch.resume_commands(act.resume, loop))
    if act.goal is not None:
        return launch.goal_prompt(view.name, act.lane, act.goal, loop)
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
            seat = f"{view.lanes[lane_name].machine_id}:{row}"
    except launch.Unsupported as exc:
        return {"ok": False, "final": True, "detail": str(exc)}

    def go(held: tuple[str, ...] = (), seated: bool = False) -> dict[str, Any]:
        # 前の行を終えた conductor のラッパーも同じ名前で残るので、置き換えて起動する。止めるのはハブが上限を判定した後（#3989 の決定 7）。
        # `held` は起動の許可が数えた、実行中の行を持つレーン（ラッパーの生死を問わない。ハブが動いているラッパーとの和集合を数える。決定 3）
        return launch.replace(spec["repo"], spec["plan"], lane_name, Path(spec["cwd"]), first, launch.Seat(seat, seated, held))

    def admitted() -> dict[str, Any]:
        wrapper = launch.wrapper_name(spec["repo"], spec["plan"], lane_name)
        where = machine.PlanPlace(spec["plan_id"], spec["cwd"], spec["plan"])
        return machine.admitted(own, wrapper, lambda: launch.wrappers(), go, where)

    if act.continues:
        # 動いているレーンの続き（中止・回答の後の next・/goal の入れ直し）は、行を始めた起動の席を使い、上限で待たせない。
        # ハブが席で断ったら（登録簿の行が席を持たない・行が無い）、行を始める起動と同じ許可を通して席を書き直す（#4836）
        return launch.continued(lambda: go(seated=True), admitted)
    return admitted()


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
    found = view.requests.get(request)
    if view.state not in run_decide.WATCHED_STATES or found is None or found.closed is not None:
        return None
    table.close_request(conn, plan_id, request, f"レーン {lane_name} が動き出した", REPORT_ACTOR)
    return True


@durable.step
def withdraw(spec: dict[str, Any], request: str, lane_name: str) -> bool | None:
    """止まりの知らせを閉じる耐久ステップ（`withdraw_report`）。"""
    with _conn(spec) as conn:
        return withdraw_report(conn, spec["plan_id"], request, lane_name)


@durable.step
def complete(spec: dict[str, Any], skipped: Sequence[Sequence[int]] = ()) -> bool:
    """計画を完了にする耐久ステップ（書けたら真）。`skipped` は割り当てを断られた（課題, 失敗の世代）（`Complete.skipped`）。"""
    with _conn(spec) as conn:
        return table.complete_plan(conn, spec["plan_id"], [(int(i), int(s)) for i, s in skipped])


def _idle_lane_name(view: lane.PlanView, issue: int) -> str:
    """割り当てで足すレーンの名前（`i<番号>`、重なれば `i<番号>-2`…）。"""
    name, n = f"i{issue}", 1
    while name in view.lanes:
        n += 1
        name = f"i{issue}-{n}"
    return name


def write_assign(conn: Any, plan_id: str, act: Assign) -> dict[str, Any]:
    """一覧の課題を新しいレーンとして足す（`assign_idle` の本体。1 つのトランザクション）。

    排他の中で計画と一覧を読み直し、計画が動いていない・飛ばす課題を除いた一覧の先頭が `act.issue` でない・一覧の世代が
    写しより新しいときは書かずに `stale` を返す（観測の後の `idle set`・`plan pause` を拾う）。レーンは課題のスプリントの行
    1 つ・`touches` は空・`after` は同じリポジトリの終わっていないレーンのすべてで、書き手は耐久ワークフローである。"""
    lane.lock_plan(conn, plan_id)
    view, rows = lane.read_view(conn, plan_id)
    if view.state != run_decide.RUNNING or view.idle.idle_seq > act.listed_seq:
        return {"ok": False, "stale": True}
    items = idle.current(view, rows)
    skip = run_decide.still_skipped([(i.issue, i.item_seq) for i in items], act.skipped)
    left = [i.issue for i in items if i.issue not in skip]
    if not left or left[0] != act.issue:
        return {"ok": False, "stale": True}
    after = [n for n in view.lanes if view.lane_repo(n) == view.repo and any(r.state not in lane.DONE_STATES for r in rows[n])]
    name = _idle_lane_name(view, act.issue)
    decl = {"name": name, "touches": [], "after": after, "rows": [{"kind": "sprint", "issues": [act.issue]}]}
    # 計画の決まりで断られたら `model.Refused` が上がり、呼び手がトランザクションごと戻す
    table.add_lane(conn, plan_id, decl, actor=model.WORKFLOW_ACTOR, idle=act.issue)
    return {"ok": True, "lane": name}


@durable.step
def assign_idle(spec: dict[str, Any], issue: int, listed_seq: int, item_seq: int, skipped: Sequence[Sequence[int]]) -> dict[str, Any]:
    """一覧の課題を新しいレーンとして足す耐久ステップ（`write_assign`）。`skipped` は引数で運ぶので、再開しても同じ値を読む。"""
    act = Assign(issue, listed_seq, item_seq, tuple((int(i), int(s)) for i, s in skipped))
    try:
        with _conn(spec) as conn:
            return write_assign(conn, spec["plan_id"], act)
    except model.Refused as exc:
        return {"ok": False, "detail": str(exc)}


def _perform(spec: dict[str, Any], act: run_decide.Act) -> Done:
    if isinstance(act, Observe):
        return Done(act, observe(spec, list(act.spent)))
    if isinstance(act, Launch):
        how = {k: v for k, v in dataclasses.asdict(act).items() if k not in ("lane", "row")}
        return Done(act, launch_lane(spec, act.lane, act.row, how))
    if isinstance(act, Complete):
        return Done(act, complete(spec, [list(s) for s in act.skipped]))
    if isinstance(act, Assign):
        return Done(act, assign_idle(spec, act.issue, act.listed_seq, act.item_seq, [list(s) for s in act.skipped]))
    if isinstance(act, Report):
        notice = {**dataclasses.asdict(act), "facts": [list(f) for f in act.facts]}
        return Done(act, report(spec, notice))
    if isinstance(act, Withdraw):
        return Done(act, withdraw(spec, act.request, act.lane))
    if isinstance(act, Sleep):
        durable.recv(TOPIC_WAKE, act.seconds)
        return Done(act)
    raise TypeError(f"知らない手: {act!r}")


@durable.workflow
def lanes_workflow(spec: dict[str, Any]) -> dict[str, Any]:
    """計画が終わるまで、判断のループで読み直し・起動・完了を回す。"""
    pol = Policy(poll=float(spec["poll"]), attempts=int(spec["attempts"]), up=float(spec.get("up") or math.inf))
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
    }


@contextlib.contextmanager
def _indexed_until_done(plan_id: str) -> Iterator[None]:
    """耐久ワークフローが終わったら（区切り・中止・完了・失敗のどれでも）マシンの計画の索引から外す（#3989 の決定 3）。"""
    try:
        yield
    finally:
        machine.unindex_plan(plan_id)


def advance(where: Where, plan: str, pol: Policy) -> dict[str, Any]:
    """計画の耐久ワークフローを始めるか（途中なら回復して）続け、終わるまで流して結果を返す。

    最初に `NDF_LANES_RUN` を置く。切り離しても直接打っても、耐久ワークフローが起動する子のプロセスが書き手のマーカーを受け継ぐ（決定 23）。"""
    os.environ[identity.env_name("lanes-run")] = plan
    plan_id = table.plan_id(where.repo, plan)
    with store.open_store(where.url, where.root) as st, store.transaction(st) as conn:
        view, _ = lane.read_plan(conn, plan_id)
    if view.state == run_decide.COMPLETED:
        return RunState(outcome=run_decide.OUTCOME_COMPLETED).as_result()
    with durable.session(where.root, run_key(plan)), _indexed_until_done(plan_id):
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
    """計画の記録の保存先（`locations` の `ndf-parallel` の下の、`ndf-files` の `parallel` の `<id>` を計画の名前にしたもの）。"""
    base = settings_roots.ndf_settings_path(cwd, facts.value("locations", "ndf-parallel", "path"))
    return base / facts.value("ndf-files", "parallel", "path").replace("<id>", plan)


def detach(plan: str, cwd: Path) -> int:
    """`ndf lanes run <計画>` を切り離して起動し、pid を返す。結果はステートマシンと耐久の記録に残る。

    切り離した実行の標準出力と標準エラーは、計画の記録の保存先の `RUN_LOG` へ足していく（落ちた理由を後から読める）。
    """
    where = record_dir(cwd, plan)
    where.mkdir(parents=True, exist_ok=True)
    with (where / RUN_LOG).open("ab") as log:
        proc = subprocess.Popen(
            [str(launch.entry()), "lanes", "run", plan],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
            cwd=str(cwd),
            env=dict(os.environ),
        )
    return proc.pid
