"""`ndf supervisor` の本体: マシンに 1 本の終わらない並行開発計画を、耐久ワークフロー（DBOS）の周の連なりで保つ（#5880）。

記録の DB は状態の保存先の `queue/dbos.sqlite`（WAL。起動と停止は `ndf run` の記録と同じ `record`）。周ごとの実行の ID は
`queue-cycle-<回>`。計画の SSOT はこの記録で、周ごとの実行のイベントに今の計画（`state`）を書く。次の周は前の周の最後の計画を入力に始める。

1 つの周:

1. 休む（確かめのサイクル。AI を使わない）: 流している `ndf run` の状態を読み（`queue_observe`）、起点を測る（`queue_look`。`trigger`）。
   判断の時期が来た・空いたスロットと流せる Issue があれば進む。無ければメッセージ（人の要望・中断・再開）を `queue.rest` の間隔まで待って読み直す
2. 判断する（判断のサイクル。AI を使う）: 起点に当たり、前の判断から上限の設定 `queue.judge-interval` の秒が経った（人の要望・範囲の変化・初めての判断は
   この間隔を待たない）リポジトリごとに、材料を集めて AI に判断させる（`queue_judge`。回答の形は `workflow/queue/judge.schema.json`）。
   材料は、前の判断から変わった分だけにする（`judge_diff`。#7197）。流す・順を変えるだけの要望は、判断の前に AI を呼ばずに反映し（`plain_wishes`）、
   ほかの要望は急ぎでなければ `queue.wish-gather` の秒だけ待って、続けて届いた要望と出来事を 1 回の判断にまとめる。
   判断する材料が前の判断と同じか、流せる候補が 1 件以下でほかに問うことも無ければ、AI を呼ばない（`judge_skip`。#7473・#7501）。
   間隔を待つ間の出来事は計画の `unjudged` に貯めて次の判断へまとめて渡すので、確かめを短い間隔で回しても判断の回数は増えない（#6185）。
   判断の間も、AI の工程へ戻るためにスロットを求めた `ndf run` へは、空いたスロットを判断の終わりを待たずに渡す（`_giving_slots`。#7000）
3. 実行する: Issue を閉じる・まとめ用の Issue を起票する・本文に追記する・キューを並べ替える（`queue_apply`）。流している Issue は止めない
4. 流す: スロットが空いていれば、止まった `ndf run` の続きとキューの先頭から `ndf run` を 1 件ずつ起動する（`queue_start_run`）

判断・実行・起動はそれぞれ耐久ステップなので、プロセスが落ちても同じコマンドで済んだステップを繰り返さずに続く。
測った値と判断（根拠の値）はステップの出力と計画の `judgments` に残る。Issue・PR・リリースの状態は写しを持たず、そのつど GitHub から読む。

流している `ndf run` が NDF の新しいバージョンのために止まったら、判断も起動もせずに周を終え、計画の `newer_version` に新しいバージョンを残す。
呼んだ側（`cli`）が新しいバージョンで起動し直し、次の周が止まった工程から続ける（#5966）。

リポジトリは別のディレクトリから回っている周へメッセージ（`join`）で足し、`leave` で外す（#5917）。外すとキューを捨てて新しく
判断も起動もせず、流している `ndf run` が終わってから計画から消える。同時に流す数の上限（`concurrency`）はすべてのリポジトリで分け合う。

この周の手順のほかは、計画の形（`shape`）・中断の求め（`pause`）・休みの間の読み取り（`observe`）・回答の実行（`settle`）・流すものの
選び方（`starts`）・人への知らせ（`notices`）・番号つきの事象（`events`）・後から数える履歴（`history`。#6642）に分ける。外の操作（GitHub・AI・`ndf run` の起動）は `world.World` が持ち、テストは差し替える。
"""

from __future__ import annotations

import copy
import functools
import os
import re
import sys
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple, Optional

from ndf.contracts import limits
from ndf.core import durable, durable_calls, durable_rebuild, tracker
from ndf.domains.hooks import out_of_scope
from ndf.domains.queue import (
    starts,
    acceptance,
    account_usage,
    answers,
    ci_time,
    concurrency,
    connections,
    debt_first,
    debt_patrol,
    discover,
    dependency_patrol,
    doc_patrol,
    doc_split,
    earlier_asks,
    events,
    filed,
    history,
    instructions,
    judge_compare,
    judge_diff,
    judge_needs,
    judge_skip,
    open_pulls,
    operations,
    owned,
    pair_settle,
    pairs,
    patrol_rules,
    patrol_times,
    person_holds,
    plain_wishes,
    plan_decisions,
    planned_pulls,
    priority,
    proposals,
    queue_order,
    rebuilt_start,
    referee,
    release_answer,
    replies,
    setting_patrol,
    settle_release,
    stocktake,
    stocktake_pulls,
    theme_files,
    theme_stalls,
    theme_order,
    themes,
    trigger,
    verify_cycle,
    watch_health,
    wish_runs,
)
from ndf.domains.queue.notices import notify_people
from ndf.domains.queue.base_guard import guard_repo
from ndf.domains.queue.observe import (
    hold_unready,
    look_repo,
    observe_repo,
    read_facts,
    read_release_hold,
    read_scope,
    read_slots,
    read_usage,
)
from ndf.domains.queue.pause import paused
from ndf.domains.queue.scope import ASSIGNEE, ASSIGNEE_UNREAD, AUTHORS, INSIDE, NAMED, SCOPE, limits_of, tells_out_of_scope
from ndf.domains.queue.settle import named_with, settle_answer
from ndf.domains.queue.shape import (
    DECISIONS_FAULT,
    AGAIN,
    DISCOVER_RANKS,
    CHECKS_BUSY,
    DISK,
    FILTER_FAULT,
    GONE_KEYS,
    MAIN_BEHIND,
    HANDED,
    NEWER_VERSION,
    OUTAGE,
    ORDER,  # 人が決めた待機中の並び順を渡すメッセージの種類も同じ語（#6624）
    PATROL,
    POLICY_ORDER,
    POSTPONED,
    RELEASE_ANSWER,
    RELEASE_ASK,
    RELEASE_WITHDRAWN,
    RELEASE_RUN,
    SLOT_WANTED,
    START,
    STOCKTAKE_AT,
    STOPPING_BUGS,
    STOCKTAKE_RUN,
    TALK_CALLS,
    TRACKER,
    UNBLOCK,
    UNJUDGED,
    VERIFYING,
    WAITING,
    escalated_rows,
    initial,
    issue_name,
    new_entry,
    release_state,
)
from ndf.domains.queue.starts import APPROVE, APPROVE_RELEASE, GIVE_SLOT, REJECT, answer_reason, plan_starts, settle_start, slot_gives
from ndf.domains.relay import queue_window
from ndf.domains.run import ai, on_github, operation, record, status_signal, talks, transfers
from ndf.domains.run.spend import Spend

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

TOPIC = "queue-message"
# 休む間に読んだメッセージを、次の読み取りの前に計画のイベントへ書く処理の名前（`durable_calls.patched`。#7772）
PUBLISH_READ = "publish-read-message"
PREFIX = "queue-cycle-"
LIMIT = "queue.rest"
# AI に問うことが無く、AI を呼ばなかった判断を示す項目（`queue_judge` の出力と、計画の `judgments` の行）
UNASKED = "nothing_to_judge"
# `queue_judge` の出力の、材料の `human:` の行の指紋（`judge_diff.Changed.humans`）
HUMANS = "humans"
# AI の判断の最短の間隔の上限の設定（#6185）
JUDGE_INTERVAL = "queue.judge-interval"
# 急ぎでない要望を、続けて届く要望とまとめるために待つ秒（#7197）
WISH_GATHER = "queue.wish-gather"
# 記録の DB に残す終わった周の数（#6234）
KEEP = "queue.keep-cycles"
_ID = re.compile(rf"^{PREFIX}(\d+)$")
# リポジトリを計画へ足す・外すメッセージの種類（#5917）
JOIN, LEAVE = "join", "leave"
# 計画の `judgments` に残す直近の判断の数（すべての判断は、時刻・成否・使用量を計画の履歴に残す。`history`）
KEPT = 20
# `ndf run` でない子の起動の種類（計画の履歴の処理の種類も同じ語）
CHILDREN = (stocktake.KIND, verify_cycle.KIND, discover.KIND, proposals.KIND)


class Cycle(NamedTuple):
    workflow_id: str
    status: str
    turn: int
    data: Optional[dict[str, Any]]


_ctx: dict[str, Any] = {}


# --- 記録の DB ---------------------------------------------------------------------------


def last_cycle(folder: Path) -> Optional[Cycle]:
    """最後の周。記録の DB が無いか、起動中でまだ表が無ければ None。DBOS を起動せず、書き込みの排他も取らない。

    周ができて最初の計画を書くまでの間は、計画（`data`）に前の周の最後の計画を返す（その周の入力と同じ。事象の番号を戻さない。#6235）。
    記録が壊れていれば、作り直すまで同じ文で止まる（`plan_decisions.guard_plan`。#8065）。"""
    with plan_decisions.guard_plan(folder):
        return _last_cycle(folder)


def _last_cycle(folder: Path) -> Optional[Cycle]:
    if not durable.schema_of(folder / record.FILE):
        return None
    with durable.status_reader(record.database_url(folder)) as client:
        rows = client.list_workflows(workflow_id_prefix=[PREFIX], load_input=False, load_output=False)
        cycles = sorted(((int(got[1]), row) for row in rows if (got := _ID.match(row.workflow_id))), key=lambda cycle: cycle[0])
        if not cycles:
            return None
        turn, row = cycles[-1]
        data = None
        for _n, newer in reversed(cycles[-2:]):
            data = client.get_event(newer.workflow_id, record.EVENT, timeout_seconds=0)
            if data:
                break
        return Cycle(row.workflow_id, row.status, turn, data)


def send_message(folder: Path, message: dict[str, Any], tries: int = 10) -> Optional[str]:
    """回っている周へメッセージを送り、送った周の ID を返す。回っている周が無ければ None（周の切り替えの間は少し待つ）。
    周が最後に読んだ後に届いたメッセージは、次の周が始めに読む（`turn`）。"""
    for _ in range(tries):
        found = last_cycle(folder)
        if found is not None and found.status in durable.WAITING:
            with durable.records_reader(record.database_url(folder)) as client:
                client.send(found.workflow_id, message, TOPIC)
            return found.workflow_id
        time.sleep(0.5)
    return None


# --- 周 -----------------------------------------------------------------------------------


def turn(folder: Path, world: World, repos: Sequence[str] = ()) -> dict[str, Any]:
    """周を 1 つ流し、最後の計画を返す。途中で落ちた周は同じ ID で流し直し、済んだステップを繰り返さない。

    `repos` は計画へ加えるリポジトリ（次に始める周から入る）。
    記録が壊れていれば、退避して止まる。作り直しを許した後なら、人が決めたことを入れた計画から始める（`plan_decisions`。#8065）。"""
    with plan_decisions.guard_plan(folder):
        try:
            return _run_turn(folder, world, repos)
        except Exception as exc:
            if durable_rebuild.is_unreadable(exc):  # 退避した後に、開いたままの DBOS が空の記録を作らないよう先に閉じる
                record.stop_dbos()
            raise


def _run_turn(folder: Path, world: World, repos: Sequence[str]) -> dict[str, Any]:
    record.launch_for(folder, told=functools.partial(plan_decisions.plan_lost_text, folder))
    _ctx.update(world=world, folder=folder)
    found = last_cycle(folder)
    if found is not None and found.status in durable.WAITING:
        return dict(durable_calls.resume_unfinished(found.workflow_id))
    state = {**initial(), **copy.deepcopy(found.data)} if found is not None and found.data else initial()
    state[queue_window.KEY] = queue_window.read_window(folder)  # 窓口の会話（#6162）を計画の記録に残す
    for main in repos:
        state["repos"].setdefault(main, new_entry())
    if found is None or not found.data:
        plan_decisions.restore_plan(folder, state)
    for main, entry in state["repos"].items():  # 前の形の計画に、後から足した項目を補う
        state["repos"][main] = {**new_entry(), **entry}
    if found is not None:  # 前の周が最後に読んだ後、終わるまでに届いたメッセージを捨てない（#6235）
        for message in durable.unread_messages(record.database_url(folder), found.workflow_id, TOPIC):
            _absorb(state, message)
    n = 1 if found is None else found.turn + 1
    forget_cycles(folder, n)
    history.prune(folder)
    judge_compare.prune_texts(folder)
    return dict(durable.start(queue_cycle, f"{PREFIX}{n}", n, state))


def forget_cycles(folder: Path, n: int, kept: Optional[int] = None) -> list[str]:
    """周 `n` を始める前に、終わった周のうち直近の `kept` 件（省けば `queue.keep-cycles`）より前を記録の DB から消し、消した ID を返す（#6234）。

    周は 1 回ごとに計画の全体を入力・出力・イベントとその履歴・ステップの出力へ書くので、消さないと DB が周の数に比例して太る。
    次の周は前の周の最後の計画だけを入力に始めるので、古い周を消しても計画は続く。"""
    kept = int(limits.value(KEEP, "count")) if kept is None else kept
    with durable.records_reader(record.database_url(folder)) as client:
        rows = client.list_workflows(workflow_id_prefix=[PREFIX], load_input=False, load_output=False)
        gone = [
            r.workflow_id for r in rows if (got := _ID.match(r.workflow_id)) and int(got[1]) < n - kept and r.status not in durable.WAITING
        ]
        if gone:
            client.delete_workflows(gone, delete_children=False)
    return gone


def _publish(state: dict[str, Any]) -> None:
    """今の計画を周のイベントへ書き、見える状態が変わっていれば状態の合図を置く（#7710）。人が決めたことが変わっていれば、ファイルにも残す（#8065）。"""
    state[DECISIONS_FAULT] = plan_decisions.save_decisions(_ctx["folder"], state)
    durable_calls.set_event(record.EVENT, dict(state))
    plan_decisions.finish_rebuild(_ctx["folder"])
    _guard_releases(state)
    status_signal.tell_change(status_signal.PLAN, _ctx["folder"], state)


def _guard_releases(state: Mapping[str, Any]) -> None:
    """承認を受けた版上げと衝突する PR のマージを、次の読み取りを待たずに止める（`answers.guard_release`。#7754）。"""
    for main, entry in state["repos"].items():
        answers.guard_release(_ctx["world"], main, entry)


def _absorb_decided(entry: dict[str, Any], message: Mapping[str, Any]) -> None:
    """人が決めた並び順（#6624）か、待ちを空にする操作（#6986）か、運用の Issue の操作（#7175）か、棚卸しが扱いを決めた PR（#7121）を、リポジトリの計画へ書く。"""
    if message["kind"] == ORDER:
        given = [int(n) for n in message["issues"]]
        queue_order.set_order(entry, given)
        instructions.note_order(entry, message)
        operations.recall(entry, given)
    elif message["kind"] == queue_order.CLEAR:
        queue_order.clear_queue(entry, [int(n) for n in message["issues"]])
    elif message["kind"] == operations.MESSAGE:
        operations.absorb(entry, message)
    else:
        planned_pulls.plan_settled(entry, message["rows"])


def _absorb_answer(state: dict[str, Any], main: str, entry: Optional[dict[str, Any]], message: Mapping[str, Any]) -> None:
    """人の承認の回答を計画へ書く。受けた回答も、受けなかった回答も、窓口へ知らせるために残す（`replies`。#7633）。"""
    if entry is None:
        why: Optional[str] = "計画に無い"
    else:
        # コマンドが断った回答は、知らせるだけで書かない。送った後に待ちが変わった回答は、ここで断る
        why = message[answers.REFUSED] if answers.REFUSED in message else answers.record_answer(entry, message)
        replies.keep_message(state, message, why)
    if why is not None:
        name = answers.shown_target_in(main, entry, message["target"])
        print(f"{main} の {name} への承認の回答を記録しない: {why}", file=sys.stderr, flush=True)
    elif entry is not None:
        instructions.note_rejected(entry, message)


def _absorb(state: dict[str, Any], message: Any) -> None:
    """メッセージを計画へ入れる。リポジトリを足す・外す、要望は次の判断で反映し、承認の回答と人が決めた並び順と
    棚卸しが扱いを決めた PR は判断を通さずにその場で書く（#6399・#6624・#7121）。ほか（中断・再開）は休みを終えるだけ。

    要望と足すメッセージは、そのリポジトリが計画に無ければ足す（外している途中なら戻す）。"""
    decided = (ORDER, queue_order.CLEAR, stocktake_pulls.MESSAGE, operations.MESSAGE)
    if not isinstance(message, dict) or message.get("kind") not in ("request", JOIN, LEAVE, answers.ANSWER, *decided):
        return
    main = str(message["repo"])
    if message["kind"] in decided:
        if main in state["repos"]:  # 送る前にコマンドが確かめている。送った後に外したリポジトリには当てはめない
            _absorb_decided(state["repos"][main], message)
        return
    if message["kind"] == answers.ANSWER:
        entry = state["repos"].get(main)
        _absorb_answer(state, main, entry, message)
        return
    if message["kind"] == LEAVE:
        if main in state["repos"]:
            dropped = {"queue": [], UNBLOCK: [], "release": None, RELEASE_ASK: None, RELEASE_ANSWER: None, RELEASE_RUN: None}
            dropped.update({RELEASE_WITHDRAWN: None, HANDED: [], POSTPONED: []})
            state["repos"][main].update({"leaving": True, **dropped})
            state["wishes"] = [w for w in state["wishes"] if w["repo"] != main]
        return
    entry = state["repos"].setdefault(main, new_entry())
    entry["leaving"] = False
    if message["kind"] == "request":
        state["wishes"].append(message)
        instructions.note_wish(entry, message)
        replies.keep_wish(state, entry, message)
        earlier_asks.take_person_reply(entry, message)
        operations.recall(entry, wish_runs.run_numbers(str(message["text"])))


def _absorb_resting(state: dict[str, Any], message: Any) -> None:
    """休む間に読んだメッセージを計画へ書き、次の読み取りが長引く間も、受け取った回答を状態に出す（#7772）。

    `_publish` は版上げと衝突する PR のマージも止める。計画のイベントを書かない前の形の周でも、止める方は行う（#7754）。"""
    _absorb(state, message)
    if durable_calls.patched(PUBLISH_READ):
        _publish(state)
    else:
        _guard_releases(state)


def _start_reason(entry: Mapping[str, Any], number: int, kind: str) -> Any:
    """起動 `kind` に添える値: 却下の理由・版上げのバージョン種別・棚卸しの起点・課題発見がほかの計画と共有する記録のコミット・計画で流す PR であること。無ければ None。"""
    if kind == REJECT:
        return answer_reason(entry, number)
    if kind == APPROVE_RELEASE:
        return entry["release"]
    if kind == stocktake.KIND:
        return entry[STOCKTAKE_RUN][stocktake.SINCE]
    if kind == discover.KIND:
        return discover.seen_commit(entry)
    if kind == proposals.KIND:
        return proposals.record_commit(entry)
    return open_pulls.PLANNED if kind in (START, AGAIN) and number in open_pulls.planned(entry) else None


@durable.workflow
def queue_cycle(n: int, state: dict[str, Any]) -> dict[str, Any]:
    """計画の 1 周。入力は前の周の最後の計画、出力はこの周の最後の計画。"""
    state = copy.deepcopy(state)
    state["cycle"] = n
    _publish(state)
    while True:
        state, happened = queue_observe(state)
        if state.get(NEWER_VERSION) is not None:
            return _carry_over(state)
        state = queue_guard(state)
        looked = queue_look(state, happened)
        state = _with_looked(state, looked)
        _hold_unjudged(state, happened)
        release_answer.withdraw_asks(state, looked)
        release_answer.follow_releases(state, looked)
        stocktake.note_releases(state, looked)  # 前のバージョンを書き換える前に、差分の棚卸しの起点にする（#6439）
        events.note_looked(state, looked)
        _publish(state)
        if looked["wake"]:
            break
        got = durable.recv(TOPIC, limits.value(LIMIT, "interval"))
        if got is not None:
            _absorb_resting(state, got)
    with _giving_slots(state):  # 判断は AI を呼んで長引くので、スロットを求めた ndf run を待たせない（#7000）
        for main, seen in looked["repos"].items():
            if seen["due"]:
                state = queue_apply(main, state, seen, queue_judge(main, state, seen))
                _publish(state)
    for main, number, kind in queue_plan_starts(state):
        entry = state["repos"][main]
        if kind == operations.HAND:  # 運用の Issue は起動せず、オーガナイザーへ渡す（#7175）
            operations.settle_hand(state, main, number, queue_take_operation(main, number))
            _publish(state)
            continue
        told = _start_reason(entry, number, kind)
        ranks = (
            list(entry[DISCOVER_RANKS]) if kind == stocktake.KIND and DISCOVER_RANKS in entry else []
        )  # 課題発見が起票した Issue に順位を付けさせる（#6576）
        resumed = number in dict(verify_cycle.waiting_verifies(entry))  # 起動の結果を写す前に読む（#7042）
        failed = queue_start_run(main, number, kind, told, ranks, starts.answered_by(entry, number, kind))
        state = _settle_launch(state, main, number, kind, failed, resumed)
        _publish(state)
    return _carry_over(state)


def _settle_launch(state: dict[str, Any], main: str, number: int, kind: str, failed: Optional[str], resumed: bool) -> dict[str, Any]:
    """起動の結果を計画へ写し、事象にする。起動の直前に人が保留した Issue は、失敗にも事象にもしない（#6986）。"""
    if failed == person_holds.NOT_STARTED:
        person_holds.settle_not_started(state["repos"][main], number)
        return state
    state = settle_start(state, main, number, kind, failed)
    if number or failed is None:  # 版上げを起動できなかったことは、人への知らせ（`notices`）が事象に足す
        events.note_start(state, main, f"#{number}", failed, resumed)
    return state


@contextmanager
def _giving_slots(state: Mapping[str, Any]) -> Iterator[None]:
    """この中（判断の間）、AI の工程へ戻るためにスロットを求めた `ndf run` へ、空いたスロットを `queue.rest` の間隔で渡し続ける（#7000）。
    渡す順と上限は周の最後の起動と同じ（`slot_gives`）。抜ける前に渡すのを止めるので、周の最後の起動と同時には渡さない。
    渡したことは計画に写さず、周の最後の起動と次の周がスロットの状態を読み直して数える。"""
    stop = threading.Event()
    giver = threading.Thread(target=_give_while, args=(copy.deepcopy(dict(state)), stop), name="queue-slot-giver", daemon=True)
    giver.start()
    try:
        yield
    finally:
        stop.set()
        giver.join()


def _give_while(state: dict[str, Any], stop: threading.Event) -> None:
    """`stop` まで、スロットの状態を読み直して空いたスロットを渡す。読めなければ渡すのをやめ、周の最後の起動に任せる。"""
    world: World = _ctx["world"]
    interval = limits.value(LIMIT, "interval")
    while True:
        try:
            for main, entry in state["repos"].items():
                read_slots(world, main, entry)
            gives = slot_gives(state, world, paused(_ctx["folder"]) is not None)
        except Exception as exc:  # noqa: BLE001 ファイル: スロットの状態が読めなくても判断は続け、周の最後の起動で渡す
            print(f"判断の間にスロットを渡すのをやめる（周の最後に渡す）: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            return
        for main, number, kind in gives:
            _launch(main, number, kind, None, ())
        if stop.wait(interval):
            return


def _note_slot_room(state: Mapping[str, Any], world: World, resting: bool) -> None:
    """スロットを求めている `ndf run` に、今の空きスロットで渡せるか（渡されるのを待つか、空きが無いか）を知らせる（#7000）。"""
    given = {(main, number) for main, number, _kind in slot_gives(state, world, resting)}
    for main, entry in state["repos"].items():
        for number in entry[SLOT_WANTED]:
            world.note_slot_room(main, number, (main, number) in given)


def _hold_unjudged(state: dict[str, Any], happened: Mapping[str, list[str]]) -> None:
    """確かめのサイクルが見つけた出来事を、判断へ渡すまで計画に貯める（同じ出来事は 1 回だけ）。判断すると `queue_apply` が空にする。"""
    for main, found in happened.items():
        if main in state["repos"]:
            entry = state["repos"][main]
            entry[UNJUDGED] = [*entry[UNJUDGED], *(e for e in found if e not in entry[UNJUDGED])]


def _carry_over(state: dict[str, Any]) -> dict[str, Any]:
    """周の間に届いたメッセージを次の周へ持ち越し、この周の最後の計画を返す。"""
    while (got := durable.recv(TOPIC, 0)) is not None:
        _absorb(state, got)
    _publish(state)
    return state


def _drop_left(repos: dict[str, dict[str, Any]]) -> list[str]:
    """外すリポジトリの続きを起動せず、流し終えたものを計画から消す。消したリポジトリを返す。"""
    leaving = [entry for entry in repos.values() if entry["leaving"]]
    for entry in leaving:
        entry["running"] = [n for n in entry["running"] if n not in entry[AGAIN]]
        entry[AGAIN], entry[PATROL] = [], []
    gone = [main for main, entry in repos.items() if entry["leaving"] and not entry["running"]]
    for main in gone:
        del repos[main]
    return gone


@durable.step
def queue_observe(state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, list[str]]]:
    """流している `ndf run` の状態を読み、計画を直す。判断へ渡す出来事をリポジトリごとに返す。

    新しいバージョンで起動し直すときは計画に `newer_version` だけを残し、状態は起動し直した後の周が読む。"""
    world: World = _ctx["world"]
    world.fresh_issues()  # 開いている Issue の一覧は、周の中で 1 回だけ GitHub と合わせる（#6155）
    pause = paused(_ctx["folder"])
    state = copy.deepcopy(state)
    newer = (world.newer_version(main, entry["running"]) for main, entry in state["repos"].items())
    state[NEWER_VERSION] = next((found for found in newer if found is not None), None)
    if state[NEWER_VERSION] is not None:
        return state, {}
    connections.watch_connections(world, state)  # 切れている間は新しく始めない（#7642）
    happened: dict[str, list[str]] = {}
    state[concurrency.LIMIT] = concurrency.saved_limit(os.environ) or world.concurrency
    state[operations.HAND_LIMIT] = operation.hand_limit(os.environ)
    for main, entry in state["repos"].items():
        # マージの後の設定を読む（#6619）。早送りを見送ったままなら知らせる（#7394）
        events.note_main_behind(state, main, world.sync_main(main, entry.get(MAIN_BEHIND)))
        patrol_rules.note_sub_rule(world, state, main, entry)  # この周の判定より先に決める（#7273）
        entry[TRACKER] = tracker.kind_of(Path(main))
        theme_order.put_mix(entry)
        entry[priority.RANK], allowed = world.rank(main), (world.scope(main), world.assignee(main))
        if limits_of(entry) != allowed:  # 前の範囲の Issue を残さない（読めない間は何も流さない）
            (entry[SCOPE], entry[ASSIGNEE]), entry[ASSIGNEE_UNREAD], entry[INSIDE] = allowed, False, []
        before, escalated, pulls = list(entry["running"]), escalated_rows(entry), open_pulls.planned(entry)
        replies.begin_cycle(state, main, entry)  # 回答を反映する前に呼ぶ（#7633）
        happened[main] = _observe_with_holds(world, main, entry, pause)
        rebuilt_start.queue_unfinished(world, main, entry)  # 作り直した計画の 1 周目（#8065）
        connections.note_waiting(world, state, main, entry)
        quiet = pause is not None or connections.is_cut(state, main)  # 巡回を新しく始めない間
        operations.observe_operations(world, state, main, entry)  # 渡している運用の Issue と、届いた回答（#7175）
        events.note_escalated(state, main, escalated)  # 片付けがオーガナイザーへリクエストした作業場所（#6751）
        stocktake.observe(world, state, main, entry)
        happened[main] += _observe_patrols(world, state, main, entry, quiet)
        patrol_times.note_patrol_times(world, state, main, entry)  # サブリポジトリの巡回の種類・頻度・次の時期を状態に出す（#7272）
        # 条件待ちを読んだ後に、check: の行を確かめの Issue にまとめる（#6386）
        if verify_cycle.observe_verify(world, main, entry):  # 待つだけで終わらなかった（#7042）
            events.end_idle(state)
        events.note_effects(state, main, verify_cycle.verify_of(entry)["effects"])  # Vision への提案の効き目が決まった（#7962）
        acceptance.observe_acceptance(world, main, entry)  # 受け入れテストの一覧に入れる Issue と、届くのを待つ行（#7246）
        filed.put_filed(world, state, main, entry)  # 版上げ・課題発見・確かめが起票した Issue を流してよい範囲へ入れる（#6683）
        _observe_pulls(world, state, main, entry, quiet)  # 流すと決めた PR をキューへ入れ、済んだ PR を外す（#7119）
        events.note_ended(state, main, before, pulls)
        ended = [n for n in before if n not in entry["running"]]
        for number, rows in world.found_outside(main, ended).items():  # ワーカーが見つけた範囲外の Issue（#7568）
            events.note_out_of_scope(state, main, f"#{number}", rows, number in pulls)
        history.write_ended(_ctx["folder"], main, entry)
    for main in _drop_left(state["repos"]):
        happened.pop(main)
    for main, found in pair_settle.observe_pairs(world, state, _ctx["folder"]).items():  # 主とサブで対になる Issue の順と待ち（#7229）
        happened[main] += found
    _arrange_queues(state)
    connections.tell_restored(world, state)
    _tell_changes(world, state, pause)
    return state, happened


def _observe_patrols(world: World, state: dict[str, Any], main: str, entry: dict[str, Any], quiet: bool) -> list[str]:
    """リポジトリの巡回を順に進め、判断へ渡す出来事を返す。`quiet` の間は新しく始めない。"""
    return [
        *debt_patrol.observe_debt(world, state, main, entry, quiet),  # バージョンを出さなくても負債を測る（#6685）
        *doc_split.observe_split(world, main, entry, quiet),  # 衝突しやすい文書を断片へ切り替える（#6837）
        *setting_patrol.observe_settings(world, state, main, entry, quiet),  # 設定の決め忘れと食い違いを探す（#7953）
        *watch_health.observe_health(world, state, main, entry, quiet),  # 測って直すか起票する（#7198）
        *doc_patrol.observe_docs(world, state, main, entry, quiet),  # 利用者向けの文書を巡回する（#7224）
        *dependency_patrol.observe_updates(world, state, main, entry, quiet),  # 依存の更新を探して起票する（#7778）
        *proposals.observe_proposals(world, state, main, entry),  # Vision への提案を人に聞き、「作る」を起票する（#7961）
        *discover.observe_discover(world, state, main, entry),  # 起票した Issue は判断が待機へ入れるかを決める（#6576）
    ]


def _observe_pulls(world: World, state: Mapping[str, Any], main: str, entry: dict[str, Any], quiet: bool) -> None:
    """依存の更新の担当を決め、CI で落ちた外部サービスの PR を流すと決めた PR に足してから（#7705）、キューへ入れる。"""
    dependency_patrol.observe_dependencies(world, state, main, entry, quiet)
    planned_pulls.observe_pulls(world, main, entry)


def _tell_changes(world: World, state: dict[str, Any], pause: Optional[Mapping[str, Any]]) -> None:
    """届いた回答を窓口へ（#7633）、人へ問うことを人へ、テーマの残りを待たせている止まりをオーガナイザーへだけ（#7242）知らせる。"""
    window = queue_window.last_window(_ctx["folder"])
    for main, entry in state["repos"].items():
        replies.note_replies(state, main, entry, window, pause is not None)
    notify_people(world, state, pause)
    theme_stalls.note_stalls(world, state)


def _observe_with_holds(world: World, main: str, entry: dict[str, Any], pause: Optional[Mapping[str, Any]]) -> list[str]:
    """人の保留を計画へ写してからリポジトリの状態を読み（`observe_repo`）、保留した Issue の流している `ndf run` を工程の境目で止める（#6986）。
    別のセッションへ渡した Issue も同じ所で計画から外し、止まったものを渡し終える（`transfers`。#7593）。"""
    folder, before = _ctx["folder"], list(entry["running"])
    given = transfers.group_by_issue(transfers.groups_at(main))
    since = person_holds.held_since(folder, main)
    freed = person_holds.copy_holds(entry, {**since, **{n: group["at"] for n, group in given.items()}})
    happened = observe_repo(world, main, entry, pause)
    person_holds.forget_ended(folder, main, entry, before)
    if stopping := [n for n in entry["running"] if n in since and n not in entry[AGAIN]]:
        world.hold_back(main, stopping)
    if given:
        for why in world.settle_transfers(folder, main, entry):
            print(f"渡した Issue を次の周で進め直す: {why}", file=sys.stderr, flush=True)
    return happened + [f"人が {issue_name(entry, n)} の保留を外したか、渡した先から取り戻した" for n in freed]


def _arrange_queues(state: Mapping[str, Any]) -> None:
    """どのリポジトリのキューも、人が保留した Issue を外し、Issue のテーマごとに続けて並べる（`theme_order`。#7241）。"""
    for entry in state["repos"].values():
        owned.park_owned(entry)  # ほかの計画が受け持つ Issue も、受け持ちが終わるまで外す（#7877）
        person_holds.park(entry)  # 判断・要望・着手の条件がキューへ入れた Issue も、人の保留が外れるまで流さない（#6986）
    ranks, now = pairs.front_ranks(state), datetime.now(timezone.utc)
    for main, entry in state["repos"].items():
        theme_order.arrange_themes(entry, now, ranks[main], watch_health.behind_issues(entry))
        rebuilt_start.put_first(entry)


def judge_gap() -> float:
    """AI の判断の最短の間隔の秒。"""
    return limits.seconds(JUDGE_INTERVAL)


@durable.step
def queue_guard(state: dict[str, Any]) -> dict[str, Any]:
    """デフォルトブランチの CI が落ちていればマージを止めて直す Issue を先頭に入れ、通っていれば止めを外す（#5894）。
    ジョブの所要時間が上限に近ければ Issue にする（`ci_time`。#6484）。流す・順を変えるだけの要望もここで反映する（`_reflect_wishes`。#7197。
    ステップを分けると、前のバージョンで始めた周を続けられない）。"""
    world: World = _ctx["world"]
    state = copy.deepcopy(state)
    for main, entry in state["repos"].items():
        guard_repo(world, main, entry)
        ci_time.watch_ci_time(world, main, entry)
    if paused(_ctx["folder"]) is None:
        for main in state["repos"]:
            _reflect_wishes(world, state, main)
    return state


def _reflect_wishes(world: World, state: dict[str, Any], main: str) -> None:
    """リポジトリに届いた要望が、流す・順を変えるだけのものばかりなら、AI を呼ばずに反映する（`plain_wishes`。#7197）。
    判断の基準点（`last`）と貯めた出来事は変えない。初めての判断の前・外している途中・認証が切れている間・管理先に接続できない間と、流してよい範囲をまだ読めていない間は、要望を残す。"""
    entry = state["repos"][main]
    wishes = [w for w in state["wishes"] if w["repo"] == main]
    cut = connections.is_lost(state, connections.TRACKER, main)
    if entry["last"] is None or entry["leaving"] or entry["auth"] or entry[AUTHORS] is None or cut:
        return
    queue = plain_wishes.reordered(entry, wishes)
    if queue is None:
        return
    state["wishes"] = [w for w in state["wishes"] if w["repo"] != main]
    escalated = escalated_rows(entry)
    errors = settle_answer(world, main, entry, {"answer": plain_wishes.answer_of(entry, queue)}, wishes)
    _arrange_queues(state)
    events.note_escalated(state, main, escalated)
    outcomes = wish_runs.outcomes(entry, wishes, errors, queued=queue)
    read_facts(world, main, entry)
    judgment = {"at": record.now(), "repo": main, "reasons": [f"{history.WISH}{w['text']}" for w in wishes], "metrics": None, "usd": 0.0}
    state["judgments"] = [*state["judgments"], {**judgment, "errors": errors, wish_runs.WISHES: outcomes}][-KEPT:]
    events.note_wishes(state, main, outcomes)


def _limits_moved(entry: Mapping[str, Any]) -> bool:
    """前の判断から、流してよい範囲が変わったか。初めての判断の前なら偽。"""
    return entry["last"] is not None and limits_of(entry["last"]) != limits_of(entry)


def _told_since(entry: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]], happened: Sequence[str]) -> list[str]:
    """起点を測る材料の出来事: まだ判断していない前の出来事・届いた出来事 `happened`・人の要望・流してよい範囲の変化。"""
    earlier = [e for e in entry[UNJUDGED] if e not in happened]
    moved = ["流してよい範囲が変わった"] if _limits_moved(entry) else []
    return [*earlier, *happened, *(f"{history.WISH}{w['text']}" for w in wishes), *moved]


def _wait_over(entry: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]], at: datetime, gap: float) -> bool:
    """判断の最短の間隔 `gap` を待ち終えたか。初めての判断と範囲の変化は待たない（#6185）。人の要望は、続けて届く要望と出来事をまとめる間だけ待つ（#7197）。"""
    if entry["last"] is None or _limits_moved(entry):
        return True
    return wish_runs.gathered(wishes, at, limits.seconds(WISH_GATHER)) if wishes else trigger.judge_due(entry["last"], at, gap)


@durable.step
def queue_look(state: Mapping[str, Any], happened: Mapping[str, list[str]]) -> dict[str, Any]:
    """認証を確かめ、起点を測る。中断の間は判断も起動もしない。測れない・認証が切れたリポジトリは、理由を残してこの回は判断しない。"""
    world: World = _ctx["world"]
    pause = paused(_ctx["folder"])
    at = datetime.now(timezone.utc)
    gap = judge_gap()
    repos: dict[str, Any] = {}
    for main, entry in state["repos"].items():
        if entry["leaving"]:
            continue
        wishes = [w for w in state["wishes"] if w["repo"] == main]
        seen = look_repo(world, main, entry, _told_since(entry, wishes, happened[main]), at, pause is not None)
        due = bool(seen["reasons"]) and not connections.is_cut(state, main)  # 接続できない間は判断しない（#7642）
        seen["due"] = due and _wait_over(entry, wishes, at, gap)
        repos[main] = seen
    usage = account_usage.throttle(read_usage(world), concurrency.effective_limit(state, world))
    measured = _with_looked(state, {"repos": repos, "usage": usage})
    _note_slot_room(measured, world, pause is not None)
    wake = any(r["due"] for r in repos.values()) or bool(plan_starts(measured, world, pause is not None))
    resting = not wake and pause is None and state.get(OUTAGE) is None  # 接続できない間は、流すものが無いと知らせない
    idle = events.idle_reason(state, any(world.releasing(main) for main in repos)) if resting else None
    return {"repos": repos, "usage": usage, "wake": wake, events.IDLE: idle}


def _with_looked(state: Mapping[str, Any], looked: Mapping[str, Any]) -> dict[str, Any]:
    """測った認証（切れた種類と理由。通れば空）とアカウントの使用率で絞る値を計画へ写す。確かめられなかったリポジトリの認証は前の値のまま。
    承認を待つ間に新しいバージョンが出ていれば、版上げの PR は人が直接マージしたので、待つのをやめる（#6010）。"""
    state = copy.deepcopy(dict(state))
    state["usage"] = looked["usage"]
    for main, seen in looked["repos"].items():
        if "auth" in seen:
            state["repos"][main]["auth"] = dict(seen["auth"])
        state["repos"][main].update({key: seen[key] for key in (DISK, CHECKS_BUSY, FILTER_FAULT, GONE_KEYS) if key in seen})
        entry = state["repos"][main]
        waiting = (
            release_state(entry) == WAITING and on_github.KEY not in entry[RELEASE_RUN]["approval"]
        )  # GitHub の上の待ちは、済めば続ける
        if waiting and events.new_version(entry, seen) is not None:
            entry[RELEASE_RUN] = None
    return state


@durable.step
def queue_judge(main: str, state: Mapping[str, Any], seen: Mapping[str, Any]) -> dict[str, Any]:
    """材料を集めて AI に判断させる。出力は回答と使用量（`Spend.fields` の項目）と、材料を読み始めた時刻（`began`。次の判断の基準点）と、
    会話の記録（`talk`。計画のリポジトリごとの `talk_calls` に残し、`--status` の `talks` が読む。#6564）。
    判断の AI には、同じリポジトリの前の判断の会話の記録を渡し、続ける会話ならその会話を続けさせる（#6565）。
    失敗は理由を返す（要望・溜めた出来事・基準点は残し、次の起点で判断し直す。#6231）。
    AI に問うことが無ければ（`judge_skip`）、AI を呼ばずに `UNASKED` と、決まったキューがあれば `queue` を返す（#7473・#7501）。"""
    world: World = _ctx["world"]
    clock, reason = time.monotonic(), history.judge_reason(seen["reasons"])
    row = history.Row(history.JUDGE, history.END, reason=reason)
    began = record.now()  # 判断の間に作られた Issue を次の判断で拾う
    wishes = [w for w in state["wishes"] if w["repo"] == main]
    entry = {**state["repos"][main], NAMED: named_with(state["repos"][main], wishes)}
    try:
        materials = {**world.materials(main, entry, seen, wishes), **pair_settle.to_judge(state, main)}
        if "issues" in materials:
            materials.update(themes.theme_material(entry, materials["issues"]))  # テーマの行と、AI にテーマを問う Issue（#7231）
            materials.update(theme_files.clash_material(entry, materials["issues"]))  # 同じファイルを変えそうかを問う Issue（#7242）
        lead: list[int] = []
        planned = "plan" in materials
        if planned:
            materials.update(settle_release.stop_marks(world, main, entry, seen["metrics"]["lines"]))
            lead = judge_skip.settled_lead(entry, materials)
            materials["plan"] = {**materials["plan"], judge_skip.LEAD: lead}
        prior = next(iter(reversed(entry[TALK_CALLS])), None)
        told = judge_diff.changed(materials, entry["last"])  # 前の判断から変わった分だけを渡す（#7197）
        if planned:
            if judge_skip.same_as_before(materials, entry["last"]):  # 判断する材料が前の判断と同じ（#7501）
                return {UNASKED: True, **Spend().fields()}
            queue = judge_skip.settled_queue(materials, told.materials, entry["last"])
            if queue is not None:  # 流せる候補が 1 件以下で、捌くものも無い（#7473・#7501）
                return {UNASKED: True, "queue": queue, **Spend().fields()}
        answer, spent, talk = world.judge(main, judge_needs.asked_only(told.materials), prior)
        answer = judge_skip.with_lead(answer, lead)
    except Exception as exc:  # noqa: BLE001 外部コマンド: AI と GitHub のどの失敗でも、計画は止めずに次の起点で判断し直す
        error = f"{type(exc).__name__}: {exc}"
        used = exc.spent if isinstance(exc, ai.Failed) else Spend()  # 失敗した呼び出しにも使用量がある
        history.write(_ctx["folder"], main, row._replace(seconds=time.monotonic() - clock, error=error, usage=used.fields()))
        return {"error": error, **Spend().fields()}
    kind = history.REFEREE if referee.settles(answer) else history.JUDGE
    history.write(_ctx["folder"], main, row._replace(kind=kind, seconds=time.monotonic() - clock, usage=spent.fields()))
    out = {
        "answer": answer,
        **spent.fields(),
        "began": began,
        judge_diff.SHOWN: told.shown,
        HUMANS: told.humans,
        **({"talk": talk} if talk else {}),
    }
    if planned:
        out.update({judge_skip.SUMMARY: judge_skip.summary_of(materials), judge_skip.CANDIDATES: judge_skip.candidate_numbers(materials)})
    # 開いている Issue のうち partial で終わったもの（材料を集めた時点の GitHub と ndf run の記録）・リポジトリの決まり（#5920）・
    # リポジトリの名前と起票元のラベルのある Issue（#5897）
    # 棚卸しの周か（#6155）・テーマを問うた Issue（#7231）・同じファイルを変えそうかを問うた Issue（#7242）
    keys = (VERIFYING, "rules", "repo", "foreign", "stocktake", themes.UNKNOWN, theme_files.UNKNOWN)
    out.update({key: copy.deepcopy(materials[key]) for key in keys if key in materials})
    return out


def _keep_order_facts(main: str, entry: dict[str, Any], answer: Mapping[str, Any], at: str) -> None:
    """回答のうち、並べ方に使う値を計画に残す: プロジェクトの指針の優先順位（#7241）と、動作を止めている不具合。
    動作を止めている不具合としてリファクタリングより前に置く Issue を計画に残し、理由を後から読めるよう履歴にも書く（#7254）。"""
    if POLICY_ORDER in answer:  # 前のバージョンの判断の回答は持たない
        entry[POLICY_ORDER] = answer[POLICY_ORDER]
    if STOPPING_BUGS in answer:  # 前のバージョンの判断の回答は持たない
        for row in debt_first.keep_stopping(entry, answer[STOPPING_BUGS], at):
            history.write(_ctx["folder"], main, history.Row(history.STOPPING_BUG, history.END, f"#{row['issue']}", reason=row["why"]))


def _judgment_row(main: str, seen: Mapping[str, Any], judged: Mapping[str, Any]) -> dict[str, Any]:
    """計画の `judgments` に残す、判断 1 回の行（回答と失敗は、写した後に足す）。"""
    return {"at": record.now(), "repo": main, "reasons": seen["reasons"], "metrics": seen["metrics"], "usd": judged["usd"]}


def _judged_limits(entry: Mapping[str, Any]) -> dict[str, Any]:
    """判断が見た流してよい範囲（計画の `last` に残す値）。"""
    allowed, assignee = limits_of(entry)
    return {SCOPE: allowed, ASSIGNEE: assignee, INSIDE: list(entry[INSIDE])}


def _judged_last(entry: Mapping[str, Any], seen: Mapping[str, Any], judged: Mapping[str, Any]) -> dict[str, Any]:
    """AI の判断が済んだ時点の基準点（計画の `last`）。前のバージョンのステップの出力が持たない項目は入れない。"""
    last = {"commit": seen["metrics"]["commit"], "at": judged["began"], **_judged_limits(entry)}
    if HUMANS in judged:
        last[judge_diff.SHOWN] = judge_diff.kept_marks(judged[judge_diff.SHOWN], judged[HUMANS], judged["answer"])
    return {**last, **{key: judged[key] for key in (judge_skip.CANDIDATES,) if key in judged}}


def _settle_unasked(state: dict[str, Any], main: str, judgment: Mapping[str, Any], judged: Mapping[str, Any]) -> dict[str, Any]:
    """AI を呼ばなかった判断を計画へ写す（#7473）。基準点（`last` の `commit`・`at`・指紋）は変えず、次に AI を呼ぶ判断へ変更の量と変わった行を
    すべて渡す。同じ理由で周ごとに回さないよう、見た範囲と測った量だけを残す（`trigger.CHECKED`）。流す候補が決まっていれば、キューへ入れる（#7501）。"""
    world, entry = _ctx["world"], state["repos"][main]
    measured, errors = judgment["metrics"], []
    if entry["last"] is not None:
        checked = {"at": judgment["at"], "lines": measured["lines"], "merged": measured["merged"]}
        entry["last"] = {**entry["last"], **_judged_limits(entry), trigger.CHECKED: checked}
    entry[UNJUDGED] = []
    if judged.get("queue"):
        answer = plain_wishes.answer_of(entry, judged["queue"], "流せる候補が 1 件だけなので、AI を呼ばずにキューへ入れた")
        errors = settle_answer(world, main, entry, {"answer": answer}, [])
        _arrange_queues(state)
        read_facts(world, main, entry)
    state["judgments"] = [*state["judgments"], {**judgment, UNASKED: True, "errors": errors}][-KEPT:]
    notify_people(_ctx["world"], state, paused(_ctx["folder"]))
    return state


@durable.step
def queue_apply(main: str, state: dict[str, Any], seen: Mapping[str, Any], judged: Mapping[str, Any]) -> dict[str, Any]:
    """判断を実行する。流している Issue には触れない。実行の失敗は判断の記録の `errors` に残して続ける。
    判断の失敗は記録に `error` を残すだけで、要望・溜めた出来事・基準点は次の判断へ渡すため変えない（#6231）。"""
    world: World = _ctx["world"]
    state = copy.deepcopy(state)
    entry = state["repos"][main]
    judgment = _judgment_row(main, seen, judged)
    if judged.get(UNASKED):
        return _settle_unasked(state, main, judgment, judged)
    if judged.get("talk"):  # 判断の会話の記録（#6564）。片付けまで残すので、件数で切る judgments ではなくリポジトリに持つ（#6565）
        entry[TALK_CALLS] = talks.judge_added(entry[TALK_CALLS], judged["talk"], judgment["at"], judged["usd"])
    state["usd"] = round(state["usd"] + judged["usd"], 4)
    outcomes: list[dict[str, Any]] = []  # 判断に失敗したら、要望は次の判断へ渡すので結果を出さない
    if "error" in judged:
        judgment["error"] = judged["error"]
    else:
        entry["last"] = _judged_last(entry, seen, judged)
        wishes = [w for w in state["wishes"] if w["repo"] == main]
        state["wishes"] = [w for w in state["wishes"] if w["repo"] != main]
        entry[UNJUDGED] = []  # 貯めた出来事は、この判断へ渡した
        judgment["answer"] = judged["answer"]
        if judged.get("stocktake"):
            entry[STOCKTAKE_AT] = record.now()
        if themes.UNKNOWN in judged:
            themes.keep_told(entry, judged[themes.UNKNOWN], judged["answer"]["themes"])
        if theme_files.UNKNOWN in judged:
            theme_files.keep_clashes(entry, judged[theme_files.UNKNOWN], judged["answer"]["theme_clashes"])
        escalated = escalated_rows(entry)
        judgment["errors"] = pair_settle.settle_judged(
            world, state, main, judged["answer"], lambda: settle_answer(world, main, entry, judged, wishes)
        )
        if judge_skip.SUMMARY in judged and not judgment["errors"]:  # 行えなかったことがあれば、同じ材料でももう一度判断する（#7501）
            entry["last"][judge_skip.SUMMARY] = judged[judge_skip.SUMMARY]
        _keep_order_facts(main, entry, judged["answer"], judgment["at"])
        _arrange_queues(state)
        events.note_escalated(state, main, escalated)
        answer = judged["answer"]
        if tells_out_of_scope(main, os.environ):  # レフェリーが見つけた範囲外の Issue（#7568）
            events.note_out_of_scope(state, main, events.JUDGE_NAME, out_of_scope.found_in(answer))
        outcomes = wish_runs.outcomes(  # 要望ごとの反映と断り（#6486・#6790・#6792）
            entry, wishes, judgment["errors"], queued=answer["queue"], moves=wish_runs.merge_first(answer)
        )
        judgment[wish_runs.WISHES] = outcomes
        read_release_hold(world, main, entry)
        read_facts(world, main, entry)  # キューに入った Issue の題を、次の周を待たずに出す
    state["judgments"] = [*state["judgments"], judgment][-KEPT:]
    events.note_judged(state, main, judged)
    events.note_wishes(state, main, outcomes)
    notify_people(world, state, paused(_ctx["folder"]))
    return state


@durable.step
def queue_plan_starts(state: Mapping[str, Any]) -> list[tuple[str, int, str]]:
    """これから起動するもの（リポジトリ・Issue の番号・種類）。判断の間に本文やラベルが変わった Issue を流さないよう、範囲を読み直して選ぶ（#6000）。
    本文の着手の条件が揃っていない Issue は始めずに条件待ちへ戻し、空いた分で次の Issue を選び直す（#7093）。計画の条件待ちの行は、次の周がラベルから読む。
    判断の間に渡したスロットと、新しく求められたスロットも数えるよう、スロットの状態を読み直す（#7000）。"""
    state = copy.deepcopy(dict(state))
    _ctx["world"].fresh_issues()  # 判断の間に変わった Issue を流さない（差分だけを読む）
    connections.watch_connections(_ctx["world"], state)  # 判断の間に切れていれば起動しない（#7642）
    for main, entry in state["repos"].items():
        read_slots(_ctx["world"], main, entry)
        if entry["queue"] and not connections.is_lost(state, connections.TRACKER, main):
            read_scope(_ctx["world"], main, entry)
            verify_cycle.read_watched(_ctx["world"], main, entry)
            operations.refresh_marked(_ctx["world"], main, entry)
    while True:
        out = plan_starts(state, _ctx["world"], paused(_ctx["folder"]) is not None)
        begun = {  # 計画で流す PR は、着手の条件を持たない（#7119）
            main: [n for m, n, kind in out if m == main and kind in (START, operations.HAND) and n not in open_pulls.planned(entry)]
            for main, entry in state["repos"].items()
        }
        held = [hold_unready(_ctx["world"], main, state["repos"][main], numbers) for main, numbers in begun.items() if numbers]
        if not any(held):
            return out


@durable.step
def queue_take_operation(main: str, number: int) -> dict[str, Any]:
    """運用の Issue のロックを取り、今の題と次の手順を読む（`operations.take_operation`。#7175）。"""
    return operations.take_operation(_ctx["world"], main, number)


@durable.step
def queue_start_run(
    main: str, number: int, kind: str, told: Optional[str] = None, ranks: Sequence[int] = (), by: Optional[str] = None
) -> Optional[str]:
    """`ndf run` を 1 件起動する（`kind` がバージョンの幅なら `ndf run --release`、承認の回答なら `--approve`・`--reject <理由>`、
    スロットを求めた `ndf run` ならスロットを渡すだけ。#6641。棚卸しなら棚卸しの子プロセス。#6439。確かめの Issue なら `ndf verify`。#6386。課題発見なら `ndf discover --plan`。#6576）。`told` は却下の理由か、
    承認した版上げの幅か、棚卸しの差分の起点か、課題発見がほかの計画と共有する記録のコミットか、計画で流す PR であること（`open_pulls.PLANNED`。#7119）。`ranks` は棚卸しで順位を付けさせる、課題発見が起票した番号。`by` は承認・却下に回答した人の名前。起動できなければ理由。
    起動できたかは計画の履歴に残す（`history`。#6642）。"""
    return _launch(main, number, kind, told, ranks, by)


def _launch(main: str, number: int, kind: str, told: Optional[str], ranks: Sequence[int], by: Optional[str] = None) -> Optional[str]:
    """`queue_start_run` の中身（判断の間にスロットを渡す口も使う。#7000）。人が保留した Issue は、起動の直前に読んで起動しない（#6986）。"""
    clock = time.monotonic()
    if number and kind != GIVE_SLOT:  # スロットの渡しは、動いている ndf run が続くだけで、新しく始めない
        with person_holds.start_guard(_ctx["folder"], main, number) as free:
            failed = _start(main, number, kind, told, ranks, by) if free else person_holds.NOT_STARTED
    else:
        failed = _start(main, number, kind, told, ranks, by)
    if failed == person_holds.NOT_STARTED:
        return failed
    run = history.RUN if kind in (START, AGAIN, APPROVE, REJECT, GIVE_SLOT) else history.RELEASE
    process = kind if kind in CHILDREN else run
    name = f"#{number}" if number else None
    history.write(_ctx["folder"], main, history.Row(process, history.LAUNCH, name, time.monotonic() - clock, kind, failed))
    return failed


def _start(main: str, number: int, kind: str, told: Optional[str], ranks: Sequence[int], by: Optional[str]) -> Optional[str]:
    """種類 `kind` の子を 1 件起動する。起動できなければ理由。"""
    world: World = _ctx["world"]
    # 計画が起動する子プロセス（棚卸し・確かめ）と、スロットの渡し
    children = {
        stocktake.KIND: lambda: world.stocktake(main, str(told), ranks),
        verify_cycle.KIND: lambda: world.verify(main, number),
        GIVE_SLOT: lambda: world.give_slot(main, number),
    }
    try:
        if kind == discover.KIND:
            return discover.launch_discover(world, main, told)  # ほかの計画が先に始めていれば起動しない（#7270）
        if kind == proposals.KIND:
            return proposals.launch_proposals(world, main, str(told))
        if kind in children:
            children[kind]()
        elif kind in (START, AGAIN):
            (world.launch_pull if told == open_pulls.PLANNED else world.launch)(main, number)
        elif kind in (APPROVE, REJECT):
            world.answer(main, number, kind == APPROVE, told, by)
        elif kind == APPROVE_RELEASE:
            world.release(main, str(told), approve=True, by=by)
        else:
            world.release(main, kind)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 起動の失敗はその Issue の止まりとして判断へ渡す
        return f"{type(exc).__name__}: {exc}"
    return None
