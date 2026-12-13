"""計画を進める耐久ワークフローの判断（#3097）。DB も DBOS も読まない純粋な関数である。

耐久ワークフロー（`ndf.progress.plan.run`）は、計画とレーンのステートマシンを読んだ写し（`Observe` の結果）を
この判断へ渡し、次の手を 1 つ受ける。手は次のとおりである。

- `Observe`: 計画とレーンのステートマシンを読み直す
- `Launch`: 止まっているレーンの conductor を起動する。`cancel` があれば、止めた計画で実行中のスプリントを
  中止させる入力で起動する。`resume` があれば、回答が載った後に next が打たれていない実行中の行（3346-5）を、
  回答の後の `ndf progress next` を打つ入力で起動する。耐久ワークフローは conductor へメッセージを送らず、起動するだけである。
  `halt` なら起動せずに、最後の行が終わったレーンのまだ動いているラッパーを止める（#3173）。`goal` があれば、認証の
  失敗で `/goal` が外れた（判定が `stalled`）レーンを、`/goal` を入れ直してそのスプリントを続ける入力で再起動する（#3243）
- `Complete`: 全レーンの行が終わり、回答していないリクエストが無いので計画を完了にする（I16）
- `Assign`: 計画の行で始められるものが無く、マシンに空きがあるとき、空いた時間にやることの一覧の先頭の課題を
  新しいレーンとして足す（#4050 の受け入れ条件 12）。1 回の読み直しで足すのは 1 本で、足したレーンは次の読み直しで起動する
- `Report`: 起動できなかったレーンと、止まったレーン（生死の判定が `stalled`・`ended`・`idle_conductor`。`ndf.progress.lane.liveness`）を、
  計画のステートマシンのリクエスト（`request_opened`）としてオーガナイザーへ知らせる
- `Withdraw`: 止まりを知らせたリクエストのうち、レーンが動き出した（判定が止まりでなくなった）ものを閉じる（#2585）
- `Deliver`: 回答か結果を記録した開いたリクエストをレーンへ返送し、レーンが受け取った記録の後に閉じる（#4304）。渡してからの
  猶予（`Policy.deliver_grace`）の間は打ち直さず、失敗が `Policy.deliver_attempts` 回に達したら `delivery_failed` で知らせる。
  知らせが閉じたら回数を戻して返送し直す。返送の対象を持つ作業は、回答の後の起動（`Launch.resume`）の候補にならない
- `Release`: PR のマージの記録があるスプリントの作業の触る場所を、計画の検査の I13 の比較から外す。外した後に工程を開き直した
  作業は比較へ戻す（#4304 の I6）。動いている計画（区切りで止めた計画を含む）で、返送の後・起動の前に 1 件ずつ出す
- `Order`: 開いている触る場所の重なりの知らせ（`touches_overlap`）に既定の順序を付ける（#4304 の決定 10）。動いている計画で、
  触る場所の手の後・起動の前に 1 件ずつ出す。輪になって開いたまま残った知らせ（`{"left": True}`）には出し直さない（`noticed`）
- `Lift`: 既定の順序が足した `after` のうち、元の重なりが無くなったかマージで解けるものを外す（#5298）。動いている計画で、
  写しの `lifts` が真のときに、順序の手の後・起動の前に 1 回の観測で 1 回だけ出す。外したら読み直す
- `Assemble`: まとめたリリースの組み立てを 1 つ進める（#4304 の決定 11）。動いている計画で、写しの `release` の進みが組み立ての前
  （対象がある）か組み立て中のときに、順序の手の後・起動の前に 1 回の観測で 1 回だけ出す。承認待ち・止まり・残ったブランチの
  知らせの間は出さない（I10）
- `Settle`: 回答を記録したまとめたリリースの、マージの起動・結果の記録・片付けを 1 つ進める（#4304 の決定 11）。動いている計画
  （区切りで止めた計画を含む）で、順序の手の後・組み立ての手の前に 1 回の観測で 1 回だけ出す。回答の記録が無い間は出さない（I10）
- `Touches`: レーンの触る場所の観測を 1 周打つ（#4295）。起動などの手が無い読み直しで、`Sleep` の代わりに出す
- `Sleep`: 次に読み直すまで待つ

回答の後の再起動のキーは回答の事象の番号を含む。同じ回答では 1 回だけ起動し、次の回答が載れば新しいキーで起動する。

同じ読み直しの間に同じレーンの行を 2 回起動しない。起動したレーンの行は、行が実行中になるか終わるまで
再起動しない（`launched`）。ただし起動してから期限（`Policy.up` の秒）までに行が実行中にならなければ
（conductor が `row start` に着く前に落ちた・`row start` が断った など）、起動の失敗の 1 回として数える。
起動の失敗は読み直すたびに打ち直し、回数が尽きたら（打ち直しても起動できない失敗 `final` ならその場で）`failed` に
残し、`Report` で計画のステートマシンへ書いて `ndf lanes wait` に届ける（知らせる前の起動は `unreported`）。オーガナイザーが
そのリクエストを閉じたら（写しの `reported` から消えたら）、打ち直せば起動できる失敗は `failed` と回数から外して起動の候補へ
戻す。`final` の失敗は打ち直しても同じ失敗になるので `failed` に残し、行が動くか中止されるまで起動しない。

止まりの知らせのキーはレーン・行・判定の種類から作り（`liveness.notice_key`）、同じキーでは 1 回だけ知らせる（`noticed`）。
動いている行の続き（回答の後の next・`/goal` の入れ直し）を起動した直後の読み直しでは、ラッパーの一覧に前の起動の
止まった姿が残りうるので、その行の止まりを知らせない（#2629）。次の読み直しでも止まっていれば知らせる。
承認ゲートや質問の回答を待つ行は判定が止まりにならないので知らせない。止まりの知らせには、最後に動いた時刻と、
その行の起動の試みの回数と最後の結果（`history`）を載せる（#2585）。止まりは経過の秒でなく状態で決めるので、
再起動が失敗していた時間を数えない。知らせた後にレーンが動き出せば（判定を読めた読み直しで、そのキーの止まりが
消えたら）リクエストを閉じ（`Withdraw`）、同じキーがまた止まりになれば知らせ直す。

行を始める起動がマシン全体のプランの本数の上限で待たされた（結果に `waiting` を持つ。#2999）ときは、起動の失敗に
数えず、その読み直しでは打ち直さない。次の読み直しで数え直して起動する。

認証の失敗で `/goal` が外れたレーン（`stalled`）は、子を起動するアカウントが使えれば（写しの `relaunch`）止まりとして
知らせずに `/goal` を入れ直して再起動する（#3243）。同じスプリントで再起動できるのは `Policy.attempts` 回までで、
尽きたら（または再起動の起動が尽きたら）止まりとして知らせる。アカウントが使えなければ写しに載らず、知らせる。

区切りで止めた計画（`paused`）では次の行を起動しない。実行中の行は終わりまで流すので、回答の後の再起動は
続ける。実行中の行が無くなれば `paused` で終える。起動できなかった起動は、計画が再開してから知らせる。実行中の行の
生死は止める前と同じに判定し、止まり（`lane_stalled`）は止めた計画でも知らせ、動き出したら閉じる（`WATCHED_STATES`。
知らせないと実行中の行が残り続け、`paused` で終われない）。

止めた計画のステートマシンは終わっていてリクエストを書けないので、中止の起動が尽きても `Report` を打たない。実行中の行の中止を
すべて起動できなくなったら、`failed` と `errors` を載せて `cancel_failed` で終える。

最後の行が終わった（未着手と実行中の行が無い）レーンのラッパーがまだ動いていれば、止める（`halt`。#3173）。計画を
完了にする前と、耐久ワークフローを終える前にも先に止める。止める手も起動と同じに回数を数え、尽きたら（計画が動いて
いれば）`halt_failed` のリクエストで知らせ、打ち直さない（オーガナイザーが手で止めてリクエストを閉じれば、計画は完了できる）。

全行が終わった後も、終わったレーンのラッパーを止める手を割り当てより先に打つ（上限 1 で最後のラッパーが残ると空きが
0 のまま眠り続けるため。#4050 の決定 26・#4088 の 3 点目）。その後、作り直しの待ちが猶予を越えていれば `relist_pending` を
1 回だけ知らせ、一覧に飛ばさない課題が残れば割り当てる（空きが無ければ眠る）。一覧が空でも作り直しが済んでいなければ眠り、
どちらも無ければ完了にする。断られた割り当ては（課題, 項目の世代）で覚えて飛ばし、項目の世代が進めば候補へ戻す。
再開の指示（#4575）のあった実行中の作業は、写しの `works` に分類（`liveness.classify`）とともに載る。指示は作業と指示の
番号の組（`<子の ID>:<番号>`）で数える。済ませる（`done`）作業は指示を済み（`handled`）にし、以後は指示が無い場合と同じに
候補を作る。持ち越す（`carry`）作業は続きの起動を候補にせず、次の読み直しで分類し直す。消えた（`lost`）作業は、同じ指示で
初めて消えたと分けた読み直しで一度だけ続きの起動の記録を忘れ（`forgotten`）、起動し直しの候補（`Launch.recovery`）を 1 つ
作る。起動し直しが成功すれば指示を済みにし、同じ指示で再び消えても止まりを知らせるだけにする（不変条件 I2・I3）。
前のバージョンの写しは `works` が空なので、操作の列は前と同じになる。
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
import dataclasses
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any, NamedTuple, Optional

from ndf.core import loop
from ndf.progress.lane import liveness
from ndf.progress.lane.machine import CAP_WAITS, DISK

# 計画の状態（コントラクト progress.json の table_states.plan）は、レーンの行の状態と同じ語の定数を使う
from ndf.progress.lane.types import CANCELLED, COMPLETED, PAUSED, RUNNING

# 手と知らせの種類・起動のキーは `run_acts` にあり、ここからも読める
from ndf.progress.plan.run_acts import (
    Act as Act,
    Assemble as Assemble,
    ASSEMBLE_PHASES as ASSEMBLE_PHASES,
    SETTLE_PHASES as SETTLE_PHASES,
    WATCHED as WATCHED,
    PHASE_READY as PHASE_READY,
    Settle as Settle,
    Assign as Assign,
    CloseDisk as CloseDisk,
    DISK_LOW as DISK_LOW,
    ASSIGN_PREFIX as ASSIGN_PREFIX,
    _cancel_key as _cancel_key,
    CANCEL_PREFIX as CANCEL_PREFIX,
    Complete as Complete,
    _continue_key as _continue_key,
    Deliver as Deliver,
    DELIVERY_FAILED as DELIVERY_FAILED,
    _goal_key as _goal_key,
    GOAL_PREFIX as GOAL_PREFIX,
    _goal_sprint as _goal_sprint,
    HALT_FAILED as HALT_FAILED,
    instruction_sprint as instruction_sprint,
    instruction_token as instruction_token,
    LANE_STALLED as LANE_STALLED,
    Launch as Launch,
    Leave as Leave,
    LAUNCH_FAILED as LAUNCH_FAILED,
    _next_key as _next_key,
    NEXT_PREFIX as NEXT_PREFIX,
    _next_stem as _next_stem,
    _of_work as _of_work,
    Observe as Observe,
    OUTCOME_CANCEL_FAILED as OUTCOME_CANCEL_FAILED,
    OUTCOME_COMPLETED as OUTCOME_COMPLETED,
    OUTCOME_PAUSED as OUTCOME_PAUSED,
    OUTCOME_STOPPED as OUTCOME_STOPPED,
    OUTCOMES_RESTARTABLE as OUTCOMES_RESTARTABLE,
    PARTIAL as PARTIAL,
    RECOVER_PREFIX as RECOVER_PREFIX,
    RELEASE_READY as RELEASE_READY,
    RELIST_PENDING as RELIST_PENDING,
    RELIST_PREFIX as RELIST_PREFIX,
    Order as Order,
    Lift as Lift,
    Release as Release,
    Report as Report,
    Sleep as Sleep,
    Touches as Touches,
    VANISHED as VANISHED,
    Withdraw as Withdraw,
)

# 写しの形と、写しへ観測を載せる関数は `run_snapshot` にあり、ここからも読める
from ndf.progress.plan.run_snapshot import (
    Snapshot as Snapshot,
    snapshot as snapshot,
    with_stalls as with_stalls,
    with_stall_requests as with_stall_requests,
    with_halts as with_halts,
    with_lifts as with_lifts,
    with_standby as with_standby,
    with_progress as with_progress,
    with_release as with_release,
    with_merged as with_merged,
    with_released as with_released,
    with_urgent as with_urgent,
    with_idle as with_idle,
)


# 判断の状態と設定の型は `run_state` にあり、ここからも読める
from ndf.progress.plan.run_state import (
    LaunchTry as LaunchTry,
    Policy as Policy,
    RunState as RunState,
    Stall as Stall,
    WATCHED_STATES as WATCHED_STATES,
    _snap as _snap,
)

# 返送の判断は `deliver_decide` にある
from ndf.progress.plan.deliver_decide import _after_deliver, _deliveries, _reportable, _tick_deliveries
from ndf.progress.plan import run_disk_decide


@dataclass(frozen=True)
class Done:
    """手の結果。`Observe` は写し（`snapshot` の形）、`Launch` は `{"ok": 真偽, "detail": 文}`（打ち直しても起動できない
    失敗は `"final": True` を持つ）、`Complete` は真偽、`Assign` は `{"ok": true, "lane": …}`・`{"ok": false, "stale": true}`・
    `{"ok": false, "detail": …}` のどれか、`Report` は開いたリクエストのキー（計画が終わっていて書けなければ None）、
    `Withdraw` は閉じたら真（計画が動いていないかリクエストが既に閉じていれば None）。"""

    act: Act
    value: Any = None


def still_skipped(items: Sequence[Sequence[int]], failed: Sequence[Sequence[int]]) -> set[int]:
    """一覧の項目の（課題, 項目の世代）と、割り当ての失敗の（課題, 失敗を記録した項目の世代）から、まだ飛ばす課題を返す。

    失敗の世代が項目の世代以上の課題だけを飛ばす（一覧を作り直したか、その課題の調整が書かれたら候補へ戻す）。
    DB を読まない純粋な関数で、判断・割り当ての耐久ステップ・計画の完了が同じこの関数を読む。"""
    worst: dict[int, int] = {}
    for issue, seq in failed:
        worst[int(issue)] = max(worst[int(issue)], int(seq)) if int(issue) in worst else int(seq)
    return {int(issue) for issue, seq in items if int(issue) in worst and worst[int(issue)] >= int(seq)}


def not_skipped(items: Sequence[Sequence[int]], failed: Sequence[Sequence[int]]) -> list[tuple[int, int]]:
    """一覧の項目の（課題, 項目の世代）のうち、`still_skipped` で飛ばす課題を除いた残り（一覧の順）。

    DB を読まない純粋な関数で、判断・割り当ての耐久ステップ・計画の完了が同じこの関数を読む。"""
    skip = still_skipped(items, failed)
    return [(int(i), int(s)) for i, s in items if int(i) not in skip]


def _assignable(snap: Snapshot, acts: list[Launch | Leave], failed: Sequence[tuple[int, int]]) -> Optional[Assign]:
    """手が 1 つも無く、計画が動いていて、マシンの空きが 1 以上なら、一覧のうち飛ばさない最初の課題を足す手（#4050 の受け入れ条件 12）。

    前に一覧から割り当てたレーンがまだ行を始めていなければ足さない。足すレーンの `after` は終わっていないレーンのすべてで、
    空きが 2 未満のあいだは前のレーンと同じく空きで絞られる（決定 15）ので、足しても始まらず、読み直しのたびに一覧の課題が
    未着手のレーンとして積み上がる。"""
    if acts or snap.state != RUNNING or snap.free is None or snap.free < 1 or snap.assigned:
        return None
    left = not_skipped(snap.idle, failed)
    if not left:
        return None
    issue, item_seq = left[0]
    skip = still_skipped(snap.idle, failed)
    skipped = tuple((int(i), int(s)) for i, s in failed if int(i) in skip)
    return Assign(issue, snap.listed_seq, item_seq, skipped)


class Recovered(NamedTuple):
    """再開の指示（#4575）のある作業を、生死の判定の後に計画とレーンの順番表を 1 回読み直して分類した結果。読むのは耐久
    ワークフロー（`ndf.progress.plan.run`）で、`with_recovery` が写しへ載せる。

    `works` は写しの `works` の並び、`answered` は子の ID → この読みの回答の項目（レーン, 行, 子の ID, 回答の番号。回答の後の
    続きを待たない作業は None）、`ended` は判定の前の読みの対象のうち、この読みで実行中でなくなった作業の子の ID、`lanes` は
    この読みの計画のレーンの順、`state` はこの読みの計画の状態、`wakeable` はこの読みの起動できる未着手の作業の（レーン, 行）
    （計画が実行中でなければ空）。"""

    works: list[dict[str, Any]]
    answered: dict[str, Optional[tuple[Any, ...]]]
    ended: tuple[str, ...]
    lanes: tuple[str, ...]
    state: str
    wakeable: list[tuple[str, str]]


def with_recovery(snap: dict[str, Any], rec: Recovered) -> dict[str, Any]:
    """写しへ、生死の判定の後に読み直した 1 回の読み（`rec`）を載せる（#4575）。

    指示のある作業（`rec.works`）を載せ、判定の間に終わった作業（`rec.ended`）を回答の後・目標の再設定・中止の起動の元の
    並びから除く。回答は `rec.answered` の項目へ差し替え（None なら除き）、まだ無い項目は足して、計画のレーンの順（`rec.lanes`）に
    並べ直す（起動の候補は並びの順に作るので、末尾に足すと回答の後の起動の順が変わる）。計画の状態と起動できる未着手の作業も
    この読みの値にし、分類と候補の選択が同じ計画の状態を使うようにする。ほかの項目は変えない。"""
    got = Snapshot.of(snap)
    ended = set(rec.ended)
    answered = {a[2]: list(a) for a in got.answered if a[2] not in ended}
    for sid, item in rec.answered.items():
        if item is None:
            answered.pop(sid, None)
        else:
            answered[sid] = list(item)
    return replace(
        got,
        works=[dict(w) for w in rec.works],
        answered=sorted(answered.values(), key=lambda a: _lane_order(rec.lanes, a[0])),
        relaunch=[r for r in got.relaunch if r[2] not in ended],
        running=[r for r in got.running if r[2] not in ended],
        state=rec.state,
        wakeable=[list(w) for w in rec.wakeable],
    ).as_dict()


def _lane_order(lanes: tuple[str, ...], name: str) -> int:
    """計画のレーンの順での位置。計画の読みに無いレーンは末尾に置く。"""
    return lanes.index(name) if name in lanes else len(lanes)


def _instruction(work: dict[str, Any]) -> str:
    """再開の指示の数え方（作業と指示の番号の組）。"""
    return instruction_token(work["sid"], work["seq"])


def _open_works(state: RunState) -> list[dict[str, Any]]:
    """写しの指示のある作業のうち、指示がまだ済んでいないもの。"""
    return [w for w in _snap(state).works if _instruction(w) not in state.handled]


def _recoveries(state: RunState) -> list[Launch]:
    """消えた作業の起動し直しの手（1 作業に 1 つ）。中止した計画は中止させる入力、回答の後の続きを待つ作業は回答の後の
    入力、ほかは `/goal` の行と続きの入力（目標の再設定のアカウントの確認と回数の上限は当てない）。"""
    snap = _snap(state)
    cancelling = snap.state == CANCELLED
    leaving = {str(i["sid"]) for i in snap.standby}
    waiting = {str(sid) for sid in snap.waiting}
    acts = []
    for w in _open_works(state):
        if w["kind"] != liveness.LOST:
            continue
        lane, row, sid = w["lane"], w["row"], w["sid"]
        if cancelling:
            acts.append(Launch(lane, row, cancel=sid, recovery=True))
        elif sid in leaving:
            continue
        elif w["awaiting"] and sid not in waiting:
            acts.append(Launch(lane, row, resume=sid, seq=w["answered_seq"], recovery=True))
        else:
            # 待ちが残る待機レーンは回答済みでも回答の後の起動をせず、待機を保つ回復として `/goal` を入れ直す
            acts.append(Launch(lane, row, goal=sid, recovery=True))
    return acts


def _forget(state: RunState, work: dict[str, Any]) -> RunState:
    """消えた作業の続きの起動の記録（`launched`・`waits`・`tried`・`attempts`・`failed`・`final`・`unreported`・`reported`）と、
    その作業の止まりの知らせのキー（`noticed`）を取り除く。`history` は目標の再設定の起動の回数の元なので変えない。"""
    sid, stall = work["sid"], liveness.notice_prefix(work["lane"], work["row"])

    def keep(items: tuple[Any, ...], key: Callable[[Any], str] = lambda k: k) -> tuple[Any, ...]:
        return tuple(i for i in items if not _of_work(key(i), sid))

    return replace(
        state,
        launched=keep(state.launched),
        waits=keep(state.waits, lambda w: w[0]),
        tried=keep(state.tried),
        attempts=keep(state.attempts, lambda a: a[0]),
        failed=keep(state.failed),
        final=keep(state.final),
        unreported=keep(state.unreported, lambda u: u.key),
        reported=keep(state.reported),
        noticed=tuple(k for k in state.noticed if not k.startswith(stall)),
    )


def _settle(state: RunState) -> RunState:
    """読み直しの直後に、指示を済ませる作業を `handled` に足し、初めて消えたと分けた指示の前の起動の記録を忘れる。"""
    for work in _open_works(state):
        token = _instruction(work)
        if work["kind"] == liveness.DONE:
            state = replace(state, handled=(*state.handled, token))
        elif work["kind"] == liveness.LOST and token not in state.forgotten:
            state = replace(_forget(state, work), forgotten=(*state.forgotten, token))
    return state


def _skip(state: RunState) -> set[str]:
    return set(state.launched) | set(state.tried) | set(state.failed)


def _leaving(snap: Snapshot) -> set[str]:
    """待機を出る手か待ちの解消を待つ待機レーンのスプリントの ID（写しの `standby` と `waiting`）。回答の後の起動と待ちの解けた後の
    起動は `Leave` が代わるか、待ちが残るので作らない（#5151）。"""
    return {str(item["sid"]) for item in snap.standby} | {str(sid) for sid in snap.waiting}


def tupled(value: Any) -> Any:
    """JSON を通ってリストになった組（入れ子も）を組へ戻す。"""
    return tuple(tupled(v) for v in value) if isinstance(value, list) else value


def _leave_limit(act: Leave, policy: Policy) -> tuple[int, str]:
    """待機を出る手の試行の上限と、尽きたときの知らせの種類。返送を試す手は（`deliver_attempts`, `delivery_failed`）、続きの起動だけの手は
    （`Policy.attempts`, `launch_failed`）。`_leave_acts` の `left`・`_after_leave` の失敗の数え方は、どれもこの 1 つの関数から得る。"""
    return (policy.deliver_attempts, DELIVERY_FAILED) if act.route == "deliver" else (policy.attempts, LAUNCH_FAILED)


def _leave_acts(state: RunState, policy: Policy) -> list[Leave]:
    """写しの待機を出る手の対象から、待機を出る手を計画の並びの順に作る（#5151）。動いている計画と区切りで止めた計画（`WATCHED_STATES`）で
    作る。区切りで止めた計画でも実行中の行は終わりまで流すので、待ちの解けた待機レーンを出さないと `paused` で終われない。

    打った手（`launched`・`tried`）と失敗が尽きた手（`failed`）は作らない。ただし未完了の予約（`reserved` を持つ項目）は、受領の確認を
    続けるので打った手（`launched`）でも作り、その周に試した手（`tried`）だけ除く。`spent` の手のキーのどれかが `failed` にある項目も作らない。
    `left` は上限からそのキーの失敗の回数を引いた値で、0 以下の手は作らない。"""
    snap = _snap(state)
    if snap.state not in WATCHED_STATES:
        return []
    counted = dict(state.unreceived)
    found: list[Leave] = []
    for item in snap.standby:
        fields = {f.name: tupled(item[f.name]) for f in dataclasses.fields(Leave) if f.name in item}
        act = Leave(sprint=item["sid"], **fields)
        skipped = {*state.tried, *state.failed} if act.reserved is not None else _skip(state)
        left = _leave_limit(act, policy)[0] - state.count(act.key)
        if act.key in skipped or left <= 0 or any(mark in state.failed for _, mark in act.spent):
            continue
        found.append(replace(act, left=left, counted=counted.get(act.key)))
    return found


def _launches(snap: Snapshot) -> list[Launch]:
    """写しから作る起動の手。終わったレーンのラッパーを止める手・起動できる行を始める手・回答の後の next を打たせる手と
    待ちが解けた行を起動し直す手・実行中のスプリントを中止させる手（それぞれ計画の並びの順）。

    待ちが解けた行の起動し直しは、回答の後の next と同じ続きの起動（行を始めた席のまま。上限の判定を通さない）で、
    キーは待ちの事象の番号を含む。同じスプリントに回答の後の next があれば作らない（1 行に続きの手は 1 つ。#4050 の I10）。
    待ちが残るままラッパーが消えた待機レーン（写しの `lost`）は、`/goal` の入れ直しの手にする（回数の上限は `_relaunchable`）。"""
    starts = [Launch(lane, row) for lane, row in snap.wakeable]
    standing = _leaving(snap)
    resumes = [Launch(lane, row, resume=sid, seq=seq) for lane, row, sid, seq in snap.answered if sid not in standing]
    answered = {sid for _, _, sid, _ in snap.answered}
    resumes += [Launch(lane, row, resume=sid, seq=seq) for lane, row, sid, seq in snap.released if sid not in answered | standing]
    halts = [Launch(lane, row, halt=True) for lane, row in snap.halts]
    goals = [Launch(lane, row, goal=sid) for lane, row, sid in snap.relaunch]
    # 待ちが残るままラッパーが消えた待機レーンは、再開の指示が無くても待機を保つ回復として `/goal` を入れ直す（#5151）
    relaunching = {g.sprint for g in goals}
    goals += [Launch(lane, row, goal=sid, lost=True) for lane, row, sid in snap.lost if sid not in relaunching]
    return halts + starts + resumes + goals + [Launch(lane, row, cancel=sid) for lane, row, sid in snap.running]


def _relaunchable(state: RunState, act: Launch, policy: Policy) -> bool:
    """`/goal` を入れ直す再起動が、まだ打てるか（同じスプリントで起動できた回数が `Policy.attempts` 未満で、尽きていない）。"""
    done = sum(1 for h in state.history if h.key == act.key and h.ok)
    return act.key not in state.failed and done < policy.attempts


def _candidates(state: RunState, policy: Policy) -> list[Launch | Leave]:
    """起動してよいレーンの手。並びは止める手 → 待機を出る手 → 行を始める手 → 回答の後の起動・`/goal` の入れ直し・中止 → 消えた作業の起動し直し
    （それぞれ計画の並びの順。#5151）。止めた計画では、実行中のスプリントを中止させる手になる。この周に待機を出る手が稼働上限で待ったなら
    （`standby_waited`）、行を始める手を除く。

    指示がまだ済んでいない作業（#4575）は、回答の後・目標の再設定・中止の起動を候補にせず、消えた作業にだけ起動し直しの手を
    末尾に足す。"""
    snap = _snap(state)
    cancelling = snap.state == CANCELLED
    pending = {w["sid"] for w in _open_works(state)}
    acts = [a for a in _launches(snap) if a.halt or ((a.cancel is not None) == cancelling and a.sprint not in pending)]
    skip = _skip(state)
    acts += _recoveries(state)
    kept = [a for a in acts if a.key not in skip and (a.goal is None or a.recovery or _relaunchable(state, a, policy))]
    if state.standby_waited:
        kept = [a for a in kept if a.halt or a.continues]
    halts = [a for a in kept if a.halt]
    # 分類を持ち越した作業（工程の処理がまだ動いている・確かめられない）は、ほかの続きの起動と同じに待機を出る手も作らない
    carried = {w["sid"] for w in _open_works(state) if w["kind"] == liveness.CARRY}
    leaves = [a for a in _leave_acts(state, policy) if a.sprint not in carried]
    return [*halts, *leaves, *(a for a in kept if not a.halt)]


def _finish(state: RunState, outcome: str) -> loop.Next[Act, RunState]:
    return loop.Next.finish(replace(state, outcome=outcome))


# 起動の候補を探す計画の状態
OBSERVED_STATES = (RUNNING, PAUSED, CANCELLED, COMPLETED)


def _end_of(snap: Snapshot) -> Optional[str]:
    """写しの計画が耐久ワークフローを終える状態なら、終わりの語。"""
    if snap.state == COMPLETED:
        return OUTCOME_COMPLETED
    if snap.state == CANCELLED and not snap.running:
        return OUTCOME_STOPPED
    if snap.state == PAUSED and not snap.running:
        return OUTCOME_PAUSED
    return None


def _after_observe(state: RunState, policy: Policy) -> loop.Next[Act, RunState]:
    snap = _snap(state)
    running = snap.state == RUNNING
    found = _candidates(state, policy) if snap.state in OBSERVED_STATES else []
    # 終わったレーンのラッパーは、計画を完了にする前と耐久ワークフローを終える前に止める（#3173）
    end = _end_of(snap)
    if end is not None:
        first = _before_end(state, snap, found, policy)
        return first if first is not None else _finish(state, end)
    if running and snap.complete:
        first = _before_end(state, snap, found, policy)
        return first if first is not None else _after_all_ended(state, snap, policy)
    gone = _withdrawable(snap) if snap.state in WATCHED_STATES else []
    if gone:
        return loop.Next.step(gone[0], state)
    notices = _reportable(state, snap)
    if notices:
        return loop.Next.step(notices[0], state)
    # `disk_low` を閉じる手（#5008）・返送・触る場所・既定の順序・順序を外す・まとめたリリースの手（#4304・#5298）を、起動の前に
    # この順で 1 件ずつ出す
    close = run_disk_decide.disk_clear(state, found)
    pending = [
        *([] if close is None else [close]),
        *_deliveries(state, snap, policy),
        *_touch_moves(snap),
        *_orders(state, snap),
        *_lifts(state, snap),
        *_release_act(snap),
    ]
    if pending:
        return loop.Next.step(pending[0], state)
    if found:
        return loop.Next.step(found[0], state)
    assign = None if state.standby_waited else _assignable(snap, found, state.assign_failed)
    if assign is not None:
        return loop.Next.step(assign, state)
    if snap.state == CANCELLED and _cancels_given_up(state, snap):
        return _finish(state, OUTCOME_CANCEL_FAILED)
    if _touches_due(state, snap, policy):
        return loop.Next.step(Touches(), state)
    return loop.Next.step(Sleep(policy.poll), state)


def _touches_due(state: RunState, snap: Snapshot, policy: Policy) -> bool:
    """この読み直しで観測を打つか（最初の読み直しを含み `touches_every` 回に 1 回。写しの `urgent` が真なら毎回。同じ
    読み直しでは 1 回だけ）。"""
    every = policy.touches_every
    if not every or snap.state not in WATCHED_STATES or state.touched == state.observed:
        return False
    return snap.urgent or (state.observed - 1) % every == 0


def _after_touches(state: RunState, value: dict[str, Any], policy: Policy) -> loop.Next[Act, RunState]:
    """観測の後は読み直しの間隔の残りを待つ。その周で計画を完了できると分かれば、待たずに読み直す。"""
    state = replace(state, touched=state.observed)
    if value.get("completable"):
        return loop.Next.step(_observe(state, policy), state)
    elapsed = float(value["elapsed"]) if "elapsed" in value else 0.0
    return loop.Next.step(Sleep(max(0.0, policy.poll - elapsed)), state)


def _after_all_ended(state: RunState, snap: Snapshot, policy: Policy) -> loop.Next[Act, RunState]:
    """全行が終わり、終わったレーンのラッパーを止め終えた後の手（#4050 の決定 26・I7）。

    (1) 作り直しの待ちが猶予を越えていれば知らせを 1 回だけ打つ (2) 一覧に飛ばさない課題が残れば割り当てるか眠る
    (3) 一覧が空でも作り直しが済んでいなければ眠る (4) どれでもなければ完了にする。"""
    notice = _relist_notice(state, snap)
    if notice is not None:
        return loop.Next.step(notice, replace(state, noticed=(*state.noticed, notice.key)))
    if not_skipped(snap.idle, state.assign_failed):
        assign = _assignable(snap, [], state.assign_failed)
        return loop.Next.step(assign if assign is not None else Sleep(policy.poll), state)
    if snap.relist is not None and snap.relist.get("pending"):
        return loop.Next.step(Sleep(policy.poll), state)
    return loop.Next.step(Complete(skipped=state.assign_failed), state)


def _relist_notice(state: RunState, snap: Snapshot) -> Optional[Report]:
    """作り直しの待ちが猶予を越えた知らせ（開いた知らせと、知らせると決めたキーでは 2 回打たない）。"""
    got = snap.relist
    if got is None or not got.get("pending") or not got.get("overdue"):
        return None
    key = f"{RELIST_PREFIX}{got['ended']}"
    if key in state.noticed or key in snap.reported:
        return None
    return Report("", key, str(got.get("detail") or "最後の行の後の一覧の作り直しが済んでいない"), RELIST_PENDING)


def _after_assign(state: RunState, act: Assign, value: dict[str, Any], policy: Policy) -> loop.Next[Act, RunState]:
    """割り当ての結果。足せた・写しが古い（観測の後に一覧の調整か計画の停止が書かれた）なら読み直す。断られたら
    （課題, 項目の世代）を覚えて飛ばし、同じ世代では 1 回だけ知らせる。"""
    if value.get("ok") or value.get("stale"):
        return loop.Next.step(_observe(state, policy), state)
    state = replace(state, assign_failed=(*state.assign_failed, (act.issue, act.item_seq)))
    error = f"{act.key}: {value.get('detail')}"
    state = replace(state, errors=(*state.errors, error))
    if act.key not in state.noticed:
        notice = Report(f"i{act.issue}", act.key, f"一覧の課題 #{act.issue} をレーンとして足せない: {value.get('detail')}", LAUNCH_FAILED)
        state = replace(state, unreported=(*state.unreported, notice), noticed=(*state.noticed, act.key))
    pending = [u for u in state.unreported if u.key == act.key]
    if pending:
        return loop.Next.step(pending[0], state)
    return loop.Next.step(_observe(state, policy), state)


def _before_end(state: RunState, snap: Snapshot, found: list[Launch | Leave], policy: Policy) -> Optional[loop.Next[Act, RunState]]:
    """計画を完了にする前・耐久ワークフローを終える前に打つ手（#3173）。無ければ None。

    終わったレーンのラッパーを止める。止める手が失敗して回数が残っていれば、読み直して止め直すまで完了も終わりも
    しない。尽きた止める手の知らせ（`halt_failed`）は、計画が動いていれば完了より先に書く（リクエストが開けば完了しない）。
    """
    halts = [a for a in found if isinstance(a, Launch) and a.halt]
    if halts:
        return loop.Next.step(halts[0], state)
    notices = [u for u in state.unreported if u.kind == HALT_FAILED] if snap.state == RUNNING else []
    if notices:
        return loop.Next.step(notices[0], state)
    retrying = {a.key for a in _launches(snap) if a.halt} & set(state.tried)
    if retrying - set(state.launched) - set(state.failed):
        return loop.Next.step(Sleep(policy.poll), state)
    # 開いた `disk_low` が残る計画は完了しないので、完了より先に閉じる（#5008）
    close = run_disk_decide.disk_clear(state, found)
    return None if close is None else loop.Next.step(close, state)


def _withdrawable(snap: Snapshot) -> list[Withdraw]:
    """開いている止まりの知らせのうち、判定を読めた読み直しでそのキーの止まりが消えたもの（レーンが動き出した）。"""
    if not snap.judged:
        return []
    # 消えた待機レーンの止まり（`_lost_stalls`）は、レーンが写しの `lost` に残る間は閉じない
    now = {Stall(*s).key for s in snap.stalls} | {s.key for s in _lost_stalls(snap)}
    unknown = set(snap.unknown)
    return [Withdraw(lane, req, key) for req, lane, key in snap.stall_requests if key not in now and lane not in unknown]


def _cancels_given_up(state: RunState, snap: Snapshot) -> bool:
    """止めた計画で、実行中の行の中止の起動がすべて尽きたか（もう起動できる中止が無い）。"""
    keys = {a.key for a in _launches(snap) if a.cancel is not None}
    return bool(keys) and keys <= set(state.failed)


def _reopen_closed(state: RunState, snap: Snapshot) -> RunState:
    """知らせたリクエストをオーガナイザーが閉じた起動を、`failed` と回数から外して起動の候補へ戻す。

    打ち直しても起動できない失敗（`final`）は戻さない。戻すと同じ失敗でリクエストが開き直し、閉じるたびに起動続ける。
    """
    still = set(snap.reported)
    closed = {k for k in state.reported if k not in still}
    if not closed:
        return state
    back = closed - set(state.final)
    return replace(
        state,
        failed=tuple(k for k in state.failed if k not in back),
        attempts=tuple((k, n) for k, n in state.attempts if k not in back),
        unreceived=tuple((k, n) for k, n in state.unreceived if k not in back),
        reported=tuple(k for k in state.reported if k not in closed),
    )


def _fail(state: RunState, act: Launch | Leave, detail: str, policy: Policy, final: bool) -> RunState:
    """起動の失敗を 1 回数える。回数が尽きたか打ち直しても起動できない失敗なら `failed` に残し、計画が動いていれば
    知らせる前の起動（`unreported`）に置く（止めた計画のステートマシンへはリクエストを書けない）。

    待機を出る手（`Leave`）の上限と知らせの種類は `_leave_limit` が決める。`Leave` の `final` の失敗も `failed` にだけ入れ `final` に入れない
    （予約を戻したレーンには待機を出る手のほかに再開の経路が無く、`final` に残すと知らせを閉じても動かないため。#5151）。"""
    lane, key = act.lane, act.key
    halting = isinstance(act, Launch) and act.halt
    limit, kind = _leave_limit(act, policy) if isinstance(act, Leave) else (policy.attempts, HALT_FAILED if halting else LAUNCH_FAILED)
    count = state.count(key) + 1
    attempts = tuple((k, n) for k, n in state.attempts if k != key) + ((key, count),)
    error = f"{key}: {detail}"
    state = replace(state, attempts=attempts, errors=(*state.errors, error))
    if count < limit and not final:
        return state
    # 尽きた止める手は打ち直さない（オーガナイザーが手で止めてリクエストを閉じる。閉じた後に止め直してリクエストを開き直さない）
    gave_up = (final and not isinstance(act, Leave)) or halting
    state = replace(state, failed=(*state.failed, key), final=(*state.final, key) if gave_up else state.final)
    if _snap(state).state == CANCELLED:
        return state
    return replace(state, unreported=(*state.unreported, Report(lane, key, error, kind)))


def _stall_report(state: RunState, stall: Stall) -> Report:
    """止まりの知らせ。最後に動いた時刻と、その行の起動の試みの回数と最後の結果を本文と中身に載せる（#2585）。

    最後に動いた時刻が UNIX 時刻の数なら ISO 8601 の文字列（UTC）へ直す。バックグラウンドの作業の数（#4036）も中身に載せる。"""
    moved = stall.moved
    if isinstance(moved, (int, float)):
        moved = datetime.fromtimestamp(moved, timezone.utc).isoformat()
    tries = [h for h in state.history if h.lane == stall.lane and h.row == stall.row]
    latest = tries[-1] if tries else None
    last = None if latest is None else ("起動できた" if latest.ok else f"起動できなかった: {latest.detail}")
    detail = f"{stall.reason}（最後に動いた時刻 {moved or '不明'}・起動の試み {len(tries)} 回・最後の結果 {last or '無し'}）"
    facts = (("moved", moved), ("launches", len(tries)), ("last_launch", last), ("background", stall.background))
    return Report(stall.lane, stall.key, detail, LANE_STALLED, facts)


# 動いている行の続きの起動（回答の後の next・/goal の入れ直し・再開の指示による起動し直し）のキーの接頭辞
CONTINUE_PREFIXES = (NEXT_PREFIX, GOAL_PREFIX, RECOVER_PREFIX)


def _continued(state: RunState) -> frozenset[tuple[str, str]]:
    """前の読み直しの後に起動できた、動いている行の続きの起動の（レーン, 行）。"""
    last = {h.key: h for h in state.history if h.key in state.tried}
    return frozenset((h.lane, h.row) for h in last.values() if h.ok and h.key.startswith(CONTINUE_PREFIXES))


def _notice_stalls(state: RunState, policy: Policy, continued: frozenset[tuple[str, str]] = frozenset()) -> RunState:
    """写しの止まりのうち、まだ知らせると決めていないものを知らせる前の知らせ（`unreported`）に置く。

    `/goal` を入れ直して再起動できるレーン（#3243）と、再開の指示で起動し直すレーン（#4575）は、起動し直しが尽きるまで
    知らせない。続きを起動した直後の読み直しでは、ラッパーの一覧に前の起動の止まった姿が残るので、その行の止まりを
    知らせない（`continued`。#2629）。次の読み直しでも止まっていれば知らせる。
    """
    snap = _snap(state)
    goals = (Launch(lane, row, goal=sid) for lane, row, sid in snap.relaunch)
    relaunching = {a.lane for a in goals if _relaunchable(state, a, policy)}
    relaunching |= {a.lane for a in _recoveries(state) if a.key not in state.failed}
    stalls = [Stall(*s) for s in snap.stalls] + _spent_lost(state, policy)
    fresh = [s for s in stalls if s.key not in state.noticed and s.lane not in relaunching and (s.lane, s.row) not in continued]
    if not fresh:
        return state
    queued = tuple(_stall_report(state, s) for s in fresh)
    return replace(state, unreported=(*state.unreported, *queued), noticed=(*state.noticed, *(s.key for s in fresh)))


# 待ちが残るままラッパーが消え、`/goal` の入れ直しを使い切った待機レーンの止まりの種類（知らせのキーの末尾。#5151）
STANDBY_LOST = "standby_lost"


def _lost_stalls(snap: Snapshot) -> list[Stall]:
    """待ちが残るままラッパーが消えた待機レーン（写しの `lost`）の止まり。待機中の行は生死の判定で止まりにならないので、ここで作る（#5151）。"""
    why = "待機中にラッパーが消え、`/goal` の入れ直しを使い切っても戻らない"
    return [Stall(lane, f"{liveness.notice_prefix(lane, row)}{STANDBY_LOST}", why, None, row) for lane, row, _ in snap.lost]


def _spent_lost(state: RunState, policy: Policy) -> list[Stall]:
    """消えた待機レーンのうち、`/goal` の入れ直しが起動できた回数で尽きた（`Policy.attempts` 回）レーンの止まり。起動の失敗で尽きた
    レーンは `launch_failed` で知らせるので含めない（#5151）。"""
    snap = _snap(state)
    spent = {
        (lane, row)
        for lane, row, sid in snap.lost
        if (act := Launch(lane, row, goal=sid, lost=True)).key not in state.failed and not _relaunchable(state, act, policy)
    }
    return [s for s in _lost_stalls(snap) if (s.lane, s.row) in spent]


def _expire_launched(state: RunState, policy: Policy) -> RunState:
    """起動したマーカーのうち、まだ起動したまま待っている行（まだ起動できる行に残っているもの）だけを残し、読み直しの回数を
    1 つ進める。期限（`Policy.up`）までに行が実行中にならなかった起動は、起動の失敗の 1 回として数える。"""
    waiting = {a.key: a for a in _launches(_snap(state))}
    kept, waits, expired = _tick_waits(state, waiting, policy)
    state = replace(state, launched=tuple(kept), waits=tuple(waits))
    for act in expired:
        state = _fail(state, act, _expiry_reason(act, policy), policy, False)
    return state


def _tick_waits(state: RunState, waiting: dict[str, Launch], policy: Policy) -> tuple[list[str], list[tuple[str, int]], list[Launch]]:
    """起動したマーカーのうち、まだ起動できる行に残るものの読み直しの回数を 1 つ進め、待ち続けるマーカー（と回数）と期限切れに分ける。"""
    counts = dict(state.waits)
    kept: list[str] = []
    waits: list[tuple[str, int]] = []
    expired: list[Launch] = []
    for key in state.launched:
        if key not in waiting:
            continue
        n = counts[key] + 1 if key in counts else 1
        if n * policy.poll >= policy.up:
            expired.append(waiting[key])
        else:
            kept.append(key)
            waits.append((key, n))
    return kept, waits, expired


def _expiry_reason(act: Launch, policy: Policy) -> str:
    """期限までに行が実行中にならなかった（止める手なら、ラッパーが止まらなかった）起動の失敗の文面。"""
    why = "止めたラッパーが {:g} 秒たっても動いている" if act.halt else "起動した conductor が {:g} 秒の間に行を始めない"
    return why.format(policy.up)


def _after_launch(state: RunState, act: Launch, value: dict[str, Any], policy: Policy) -> RunState:
    state = replace(state, tried=(*state.tried, act.key))
    if value.get("waiting"):
        # マシンの上限・ディスクの空きで待たされた起動は失敗でも起動でもない（次の読み直しで数え直す）。空きの待ちは `disk_low` で知らせる
        return run_disk_decide.disk_notice(state, act, value) if value["waiting"].get("reason") == DISK else state
    if not act.halt:
        state = replace(state, history=(*state.history, LaunchTry(act.lane, act.row, act.key, bool(value["ok"]), str(value["detail"]))))
    if value["ok"]:
        if act.recovery:
            # 起動し直しが成功した（ラッパーが既に動いていて打たなかった場合も含む）。同じ指示では起動し直さない（I2）
            done = [_instruction(w) for w in _open_works(state) if w["sid"] == act.sprint]
            state = replace(state, handled=(*state.handled, *done))
        # 止める手は起動していないので `started`（起動した起動）に数えず、止まるのを待つマーカーだけを残す
        started = state.started if act.halt else (*state.started, act.key)
        return replace(state, launched=(*state.launched, act.key), started=started)
    return _fail(state, act, value["detail"], policy, bool(value.get("final")))


def _wait_for_cap(value: dict[str, Any]) -> bool:
    """待機を出る手の結果が、稼働上限（`machine-lanes`・`machine-total`）の待ちか。排他の待ち `lock` と確認の待ち `in-flight` は含まない。"""
    waiting = value.get("waiting")
    return bool(waiting) and waiting.get("reason") in CAP_WAITS


def _record_unreceived(state: RunState, key: str, number: int) -> RunState:
    """`unreceived` から同じキーの記録を外し、受領されなかった試行の番号を末尾へ足す。"""
    return replace(state, unreceived=(*((k, n) for k, n in state.unreceived if k != key), (key, number)))


def _after_leave(state: RunState, act: Leave, value: dict[str, Any], policy: Policy) -> loop.Next[Act, RunState]:
    """待機を出る手の結果を受けて次の手を返す（#5151）。

    (1) 前の試行が受領されずに終わった（`unreceived`）なら、その試行の番号が前に数えた番号と違うときだけ失敗を 1 回数える。
    (2) 待ち（`waiting`）か写しが古かった（`stale`）なら失敗に数えない。稼働上限の待ちだけ、この周の行を始める手と割り当てを止める。
    予約を戻した（`vanished`・`partial`）なら、計画を読み直してから次の手を選ぶ。
    (3) 打っていない（`sent` が偽）なら、打つ前の失敗（`ok` が偽）だけ 1 回数えて終える。(4) 打ったなら、成功は `launched`・`started` に足し、失敗は 1 回数える。"""
    state = replace(state, tried=(*state.tried, act.key))
    number = value.get("unreceived")
    if number is not None and dict(state.unreceived).get(act.key) != number:
        state = _record_unreceived(state, act.key, number)
        state = _fail(state, act, str(value.get("detail")), policy, False)
    if value.get("waiting") or value.get("stale"):
        return _after_observe(replace(state, standby_waited=state.standby_waited or _wait_for_cap(value)), policy)
    if value.get(VANISHED) or value.get(PARTIAL):
        # 予約を戻した。戻した待ちは今の写しに無いので、行を始める手や割り当てを選ぶ前に読み直し、回復の手を先に並べる（#5151 の r8-1）
        return loop.Next.step(_observe(state, policy), state)
    if not value.get("sent"):
        # 打つ前の失敗（索引を書けない・上限の設定が壊れている など）も 1 回数える。(1) で既に尽きた手は数え直さない
        if value.get("ok") is False and act.key not in state.failed:
            state = _fail(state, act, str(value.get("detail")), policy, bool(value.get("final")))
        return _after_observe(state, policy)
    ok = bool(value.get("ok"))
    history = LaunchTry(act.lane, act.row, act.key, ok, str(value.get("detail")))
    state = replace(state, history=(*state.history, history))
    if ok:
        return _after_observe(replace(state, launched=(*state.launched, act.key), started=(*state.started, act.key)), policy)
    state = _fail(state, act, str(value.get("detail")), policy, bool(value.get("final")))
    if value.get("tried") is not None:
        state = _record_unreceived(state, act.key, value["tried"])
    return _after_observe(state, policy)


def _after_withdraw(state: RunState, act: Withdraw, value: Any, policy: Policy) -> loop.Next[Act, RunState]:
    """閉じた止まりの知らせを写しとマーカーから外す。同じキーがまた止まりになれば知らせ直す。"""
    snap = _snap(state)
    left = [r for r in snap.stall_requests if r[0] != act.request]
    state = replace(
        state,
        snapshot=replace(snap, stall_requests=left),
        noticed=tuple(k for k in state.noticed if k != act.key),
        reported=tuple(k for k in state.reported if k != act.key),
    )
    if value is None:
        # 計画が動いていないか、リクエストが既に閉じていた（写しが古い）。読み直して従う
        return loop.Next.step(_observe(state, policy), state)
    return _after_observe(state, policy)


def _after_close_disk(state: RunState, act: CloseDisk, value: Optional[bool], policy: Policy) -> loop.Next[Act, RunState]:
    """`disk_low` を閉じた手の結果。写しから外し、閉じられなかった（計画が動いていない・既に閉じていた）なら読み直す。"""
    return _reobserve_or_continue(run_disk_decide.closed(state), value is None, policy)


def _observe(state: RunState, policy: Policy) -> Observe:
    """読み直しの手。`/goal` の再起動を使い切ったスプリントを `spent` に載せ（アカウントを確かめ直さない）、済んだ再開の
    指示を `settled` に載せる（分類し直さない）。"""
    goals = dict.fromkeys(sid for h in state.history if (sid := _goal_sprint(h.key)) is not None)
    return Observe(tuple(sid for sid in goals if not _relaunchable(state, Launch("", "", goal=sid), policy)), state.handled)


def _after_delivered(state: RunState, act: Deliver, value: dict[str, Any], policy: Policy) -> loop.Next[Act, RunState]:
    """返送の手の結果を受けて次の手を返す。"""
    after = _after_deliver(state, act, value, policy)
    if value.get("stale"):
        # 計画が動いていないか、リクエストが既に閉じていた（写しが古い）。読み直して従う
        return loop.Next.step(_observe(after, policy), after)
    return _after_observe(after, policy)


def _touch_moves(snap: Snapshot) -> list[Release]:
    """触る場所を外す・比較へ戻す手（写しの並びの順）。動いている計画（区切りで止めた計画を含む）だけで出す。"""
    if snap.state not in WATCHED_STATES:
        return []
    return [Release(lane, row, sid, bool(restore)) for lane, row, sid, restore in snap.merged]


def _after_release(state: RunState, act: Release, value: Optional[bool], policy: Policy) -> loop.Next[Act, RunState]:
    """触る場所の手の結果を受けて次の手を返す。同じ観測で同じ手を 2 回出さないよう、写しから当の作業を外す。"""
    snap = _snap(state)
    rest = [m for m in snap.merged if (m[0], m[1]) != (act.lane, act.row)]
    after = replace(state, snapshot=replace(snap, merged=rest))
    # None は計画が動いていなかった（写しが古い）
    return _reobserve_or_continue(after, value is None, policy)


def _reobserve_or_continue(after: RunState, stale: bool, policy: Policy) -> loop.Next[Act, RunState]:
    """写しが古ければ読み直して従い、そうでなければ今の写しで次の手を決める。"""
    if stale:
        return loop.Next.step(_observe(after, policy), after)
    return _after_observe(after, policy)


def _orders(state: RunState, snap: Snapshot) -> list[Order]:
    """既定の順序を付ける手（写しの並びの順）。動いている計画だけで、開いたまま残すと決めた知らせには出さない。"""
    if snap.state != RUNNING:
        return []
    return [Order(request) for request in snap.overlaps if request not in state.noticed]


def _after_order(state: RunState, act: Order, value: Optional[dict[str, Any]], policy: Policy) -> loop.Next[Act, RunState]:
    """順序の手の結果を受けて次の手を返す。写しから当の知らせを外し、開いたまま残した知らせは `noticed` に入れて出し直さない。"""
    after = replace(state, snapshot=replace(_snap(state), overlaps=[r for r in _snap(state).overlaps if r != act.request]))
    if value is None:
        # 計画が動いていないか、知らせが既に閉じていた（写しが古い）。読み直して従う
        return loop.Next.step(_observe(after, policy), after)
    if value.get("left"):
        after = replace(after, noticed=(*after.noticed, act.request))
    return _after_observe(after, policy)


def _lifts(state: RunState, snap: Snapshot) -> list[Lift]:
    """足した `after` を外す手。動いている計画で、写しに外す候補があり、この観測の後にまだ打っていないときだけ出す（#5298）。"""
    if snap.state != RUNNING or not snap.lifts or state.lifted:
        return []
    return [Lift()]


def _after_lift(state: RunState, act: Lift, value: Optional[dict[str, Any]], policy: Policy) -> loop.Next[Act, RunState]:
    """外す手の結果を受けて次の手を返す。外したか、計画が動いていなかった（値が None）なら写しが古いので読み直す。"""
    after = replace(state, lifted=True)
    return _reobserve_or_continue(after, value is None or value["lifted"] > 0, policy)


def _release_act(snap: Snapshot) -> list[Assemble | Settle]:
    """写しの `release` から出すまとめたリリースの手（#4304 の決定 11）。承認の質問を出している間と回答の記録の後（`ready`・`answered`・
    `settling`）は、区切りで止めた計画を含む動いている計画で `Settle`（質問の間は、まとめた PR の HEAD が動いていないかを照らす。
    #5119 の I6。照らす PR が無い世代では、質問の間は出さない）。組み立ての前（対象がある）か組み立て中は、動いている計画で `Assemble`。
    止まり（`stuck`）・残ったブランチの知らせ（`leftover`）の間は何もしない（I10）。"""
    got = snap.release
    if got is None:
        return []
    if got["phase"] in SETTLE_PHASES:
        # 質問の間に照らす PR が無い世代は、外へ接続する手を出さない（回答の記録の後は常に出す）
        idle = got["phase"] == PHASE_READY and not got.get(WATCHED)
        return [Settle(got["ready"])] if snap.state in WATCHED_STATES and not idle else []
    if snap.state != RUNNING or got["phase"] not in ASSEMBLE_PHASES or not got["batch"]:
        return []
    return [Assemble(tuple(got["batch"]))]


def _after_release_step(state: RunState, act: Assemble | Settle, value: dict[str, Any], policy: Policy) -> loop.Next[Act, RunState]:
    """まとめたリリースの手の結果を受けて次の手を返す。1 回の観測で 1 回だけ出すよう、写しから進みを外す。進められなかった手は
    `errors` に残し、次の観測で打ち直す。続けて `Policy.attempts` 回失敗したら、打ち切るか知らせる手（`failure` 付き。
    `release_assemble.give_up`・`give_up_settle`）を出す。写しが古ければ読み直す。"""
    after = replace(state, snapshot=replace(_snap(state), release=None))
    if value.get("stale"):
        return loop.Next.step(_observe(after, policy), after)
    if value.get("ok"):
        return _after_observe(replace(after, assemble_fails=0), policy)
    fails = after.assemble_fails + 1
    label = "assemble" if isinstance(act, Assemble) else "release"
    error = f"{label}: {value.get('detail')}"
    # 打ち切らずに打ち直し続ける失敗があるので、直前と同じ文は積まない
    errors = after.errors if after.errors[-1:] == (error,) else (*after.errors, error)
    after = replace(after, assemble_fails=fails, errors=errors)
    if fails >= policy.attempts:
        return loop.Next.step(replace(act, failure=value), after)
    return _after_observe(after, policy)


def _after_report(state: RunState, act: Report, value: Any, policy: Policy) -> loop.Next[Act, RunState]:
    """知らせの手の結果を受けて次の手を返す。"""
    rest = replace(state, unreported=tuple(u for u in state.unreported if u.key != act.key))
    if value is None:
        # 計画が終わっていてリクエストを書けなかった（写しが古い）。読み直して計画の状態に従う
        return loop.Next.step(_observe(rest, policy), rest)
    return _after_observe(replace(rest, reported=(*rest.reported, act.key)), policy)


# 結果を受けて次の手を返す関数（手の型 → 関数）
_AFTER: dict[type, Callable[[RunState, Any, Any, Policy], loop.Next[Act, RunState]]] = {
    Deliver: _after_delivered,
    Leave: _after_leave,
    Release: _after_release,
    Order: _after_order,
    Lift: _after_lift,
    Assemble: _after_release_step,
    Settle: _after_release_step,
    Report: _after_report,
    Withdraw: _after_withdraw,
    CloseDisk: _after_close_disk,
    Assign: _after_assign,
    Touches: lambda state, _act, value, policy: _after_touches(state, value, policy),
}


def decide(policy: Policy, state: RunState, done: Optional[Done]) -> loop.Next[Act, RunState]:
    """前の手の結果を受けて次の手を返す。"""
    if done is None or isinstance(done.act, Sleep):
        return loop.Next.step(_observe(state, policy), state)
    if isinstance(done.act, Observe):
        snap = Snapshot.of(done.value)
        continued = _continued(state)
        reread = replace(
            _reopen_closed(state, snap),
            snapshot=snap,
            tried=(),
            disk_waits=(),
            observed=state.observed + 1,
            lifted=False,
            standby_waited=False,
        )
        fresh = _expire_launched(_settle(reread), policy)
        return _after_observe(_notice_stalls(_tick_deliveries(fresh, policy), policy, continued), policy)
    if isinstance(done.act, Launch):
        return _after_observe(_after_launch(state, done.act, done.value, policy), policy)
    if type(done.act) in _AFTER:
        return _AFTER[type(done.act)](state, done.act, done.value, policy)
    if isinstance(done.act, Complete):
        # 完了を書けなかった（排他の中の読み直しで、一覧か作り直しの待ちが残った）ら、次の観測までの間を置く
        return _finish(state, OUTCOME_COMPLETED) if done.value else loop.Next.step(Sleep(policy.poll), state)
    raise TypeError(f"知らない手: {done.act!r}")
