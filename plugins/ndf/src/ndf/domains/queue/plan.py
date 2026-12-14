"""`ndf queue` の本体: マシンに 1 本の終わらない並行開発計画を、耐久ワークフロー（DBOS）の周の連なりで保つ（#5880）。

記録の DB は状態の保存先の `queue/dbos.sqlite`（WAL。起動と停止は `ndf run` の記録と同じ `record`）。周ごとの実行の ID は
`queue-cycle-<回>`。計画の SSOT はこの記録で、周ごとの実行のイベントに今の計画（`state`）を書く。次の周は前の周の最後の計画を入力に始める。

1 つの周:

1. 休む: 流している `ndf run` の状態を読み（`queue_observe`）、起点を測る（`queue_look`。`trigger`）。起点に当たる・空いたスロットと
   流せる Issue があれば進む。無ければメッセージ（人の要望・中断・再開）を `queue.rest` の間隔まで待って読み直す
2. 判断する: 起点に当たったリポジトリごとに、材料を集めて AI に判断させる（`queue_judge`。回答の形は `workflow/queue/judge.schema.json`）
3. 実行する: Issue を閉じる・まとめ用の Issue を起票する・本文に追記する・待ち行列を並べ替える（`queue_apply`）。流している Issue は止めない
4. 流す: スロットが空いていれば、止まった `ndf run` の続きと待ち行列の先頭から `ndf run` を 1 件ずつ起動する（`queue_start_run`）

同じ種類の失敗（同じ工程・同じ理由の止まり）が `queue.same_failures` 回続いたら、その種類で止まった Issue を待ち行列へ戻さず、
原因の Issue を 1 件だけ起票して計画の `repeated` に残す（#5893）。種類の違う Issue は流し続ける。

判断・実行・起動はそれぞれ耐久ステップなので、プロセスが落ちても同じコマンドで済んだステップを繰り返さずに続く。
測った値と判断（根拠の値）はステップの出力と計画の `judgments` に残る。Issue・PR・リリースの状態は写しを持たず、そのつど GitHub から読む。

`ndf run` が本番へのマージの承認を待つ（`waiting`）Issue は、止まりとして数えず、承認の材料を添えて計画の `approvals` に置き、
人に問う（`--status` の asking）。人が `--ask` の要望で `#番号` を挙げて回答し、判断の AI が承認か却下かを読み取ったときだけ、
回答（`answers`）にして `ndf run <番号> --approve`（却下なら `--reject <理由>`）で流し直す。要望の無い判断では回答を書かない（#5918）。

`partial`（マージしたが満たしていない受け入れ条件が残った）で終わった Issue は、閉じず、流し直さず、待ち行列の外の
確かめ待ち（`verifying`）に置く。判断の AI が閉じる・待ち行列へ入れると回答しても、スクリプトが行わない。Issue の本文の `## 進行` に
人か AI が確かめの結果を書くと、材料で分かり、確かめ待ちを外れる（#5906）。

中断（`pause.json` がある）の間は、新しい判断と新しい `ndf run` を始めず、流している `ndf run` に工程の境目で止まる求め（`ndf run --stop` と
同じ `halt`）を書く。時間の上限を過ぎたら今の工程の子を止める。人が止めた（`stopped_by_user`）`ndf run` は計画に残し、再開で続きを起動する。

デフォルトブランチの最新のコミットの CI が落ちている間は（`queue_guard`。周の休みの間も読み直す）、直す Issue のほかの `ndf run` の
マージを止める求め（`order.hold_merges`）を書き、直す Issue（無ければ起票。題が同じなら作らない）を待ち行列の先頭に入れ、バージョンを出さない。
直す Issue は計画の `base_red` に 1 件だけ持つ。CI が通ったら求めを消し、止めたマージが続く（#5894）。

動いているのに記録が決まった時間変わらない `ndf run`（`STALLED`）は、`ndf run --stop` と同じ口で止めてから止まりとして判断へ渡す（#5892）。

マシン間の取り合いは GitHub だけで防ぐ（#5926）。周の初めに、リポジトリごとにマシン間のロック（`ndf run` が掛ける git ref。
`domains.run.lock`）を 1 回で読み、他のマシンが流している Issue（計画の `locked`）を流さない。このマシンが持つ Issue のロックは
ここで延ばす（止まって持ち続けている間も掛けたままにする）。取り合いに負けた `ndf run` は止まりにせず待ち行列へ戻し、ロックが外れたら流す。
意味の順序は GitHub の Issue の依存（blocked by）で共有する。判断の AI が見つけた順序（回答の `blocked_by`）を依存へ足し、
開いた blocked by が残る Issue（計画の `blocked`）は流さない。依存は足すだけにする。

人に問うもの（判断の `asks`・バージョンを出すかの `release_ask`。待ち通知）・同じ失敗の繰り返し（`repeated`）・中断の完了は、状態に出すのに加えて
既存の知らせの口（`ndf notify` の Slack）で知らせる（#5896）。知らせたものは計画の `notified` にキーで残し、回答が来て消えるまで
同じ知らせを繰り返さない。知らせの口が設定されていなければ、状態に出すだけで計画は止めない。

認証（gh・`claude auth status`・クラウド）は休みの読み直しのたびに確かめる（#5895）。切れたリポジトリは判断と新しい `ndf run`（続きと
バージョンを出すものを含む）を始めず、計画の `auth` に種類と理由を残す（状態には attach のコマンドと一緒に出る）。流している `ndf run` は
止めず、ほかのリポジトリは流し続ける。認証を直すと、次の読み直しで止めた所（待ち行列・続き）から進む。

リポジトリは別のディレクトリから回っている周へメッセージ（`join`）で足し、`leave` で外す（#5917）。外すと待ち行列を捨てて新しく
判断も起動もせず、流している `ndf run` が終わってから計画から消える。同時に流す数（`World.concurrency`）はすべてのリポジトリで分け合う。

アカウントの使用率（5 時間・7 日の窓。`World.usage`）は休みの読み直しのたびに読み、計画の `usage` に残す（#5891）。登録した
すべてのアカウントが上限なら、新しい `ndf run`（続きとバージョンを出すものを含む）を始めず、いちばん早いリセットの時刻を
`usage.reset_at` に出して休む。すべてが `ndf run` の呼び出しの見込みの量（中継の `relay.launch-need` の call）を残りに入れられないなら、同時に流す数を
`NEAR_SLOTS` に減らす。リセットを過ぎると窓は 0% として読まれるので、次の読み直しで止めずに続きから流す。流している `ndf run` は止めない。

止まりを判断の AI が NDF の不具合と回答したら（`ndf_bugs`）、NDF のリポジトリへ起票し（同じ題なら本文に追記）、止まった Issue の
blocked by に足して待ち行列から外す（計画の `blocked` に入り、ほかの blocked by と同じく流さない）。起票元のラベルのある Issue（`foreign`）は、
起票したリポジトリをこのマシンの計画が持てば待ち行列の先頭へ出し、持たなければ後ろに置いて、ほかに流す Issue が無くスロットが空いたときだけ
流す。起票から `queue.foreign` の秒を過ぎても開いていれば、ほかの Issue と同じ順で流す（#5897）。

外の操作（GitHub・AI・`ndf run` の起動）は `World` が持ち、テストは差し替える。
"""

from __future__ import annotations

import copy
import json
import re
import sys
import time
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, NamedTuple, Optional, Protocol

from ndf.contracts import limits
from ndf.core import durable, durable_calls
from ndf.domains.queue import trigger
from ndf.domains.run import flow, halt, record, report

TOPIC = "queue-message"
PREFIX = "queue-cycle-"
PAUSE = "pause.json"
LIMIT = "queue.rest"
# ほかのリポジトリが起票した Issue を後ろに置く秒（#5897）
FOREIGN = "queue.foreign"
_ID = re.compile(rf"^{PREFIX}(\d+)$")
# `ndf run` の状態の語（`ndf run --status` の items の result）: 終わった・判断へ渡す止まり
FINISHED = frozenset({flow.DONE, flow.PARTIAL})
# 動いているが、記録が決まった時間（`queue.stall`）変わっていない `ndf run`。`ndf run --stop` の口で止めて判断へ渡す（#5892）
STALLED = "no_progress"
STUCK = frozenset({flow.STOPPED, flow.WAITING, halt.USER_STOP, STALLED})
# 止まった `ndf run` の続きを起動する種類（ほかは新しく流す `start` と、バージョンの幅の `ndf run --release`）
AGAIN, START = "again", "start"
# 承認待ちの `ndf run` へ人の回答を渡して続きを起動する種類（`ndf run <番号> --approve`・`--reject <理由>`。#5918）
APPROVE, REJECT = "approve", "reject"
# 計画のリポジトリの承認待ち（材料を添えて人に質問する Issue）と、`ndf run` へ渡す前の人の回答の項目
APPROVALS, ANSWERS = "approvals", "answers"
# 要望の中の Issue の番号
_ISSUE = re.compile(r"#(\d+)")
# リポジトリを計画へ足す・外すメッセージの種類（#5917）
JOIN, LEAVE = "join", "leave"
# 判断の AI が選べば自動で出すバージョン種別。ほかの種別と、承認が必要なフェーズでは人に問う（#5904・#5920）
AUTO_LEVEL = "patch"
# 計画の `judgments` に残す直近の判断の数（すべての判断はステップの出力に残る）
KEPT = 20
# アカウントの使用率の計画の `usage.state`: すべてが上限（新しく始めない）・すべてが `ndf run` の呼び出しの見込みの量を残りに入れられない（同時に流す数を減らす）（#5891）
LIMITED, NEAR = "limited", "near"
# すべてのアカウントが見込みの量を残りに入れられないときに同時に流す数
NEAR_SLOTS = 1
# アカウントの使用率の行と計画の `usage` の、上限が戻る時刻のキー
RESETS = "reset_at"


class World(Protocol):
    """外の操作。`main` はリポジトリのメインディレクトリのパス（文字列）。"""

    concurrency: int

    def limits(self, main: str) -> Mapping[str, Any]: ...

    def auth(self, main: str) -> dict[str, str]: ...

    def usage(self) -> list[dict[str, Any]]: ...

    def measure(self, main: str, last: Optional[Mapping[str, Any]]) -> trigger.Measured: ...

    def run_states(self, main: str, numbers: Sequence[int]) -> dict[int, tuple[Optional[str], Optional[str], Optional[str]]]: ...

    def locks(self, main: str, mine: Sequence[int]) -> dict[int, str]: ...

    def blocked(self, main: str) -> list[int]: ...

    def block(self, main: str, issue: int, by: int) -> None: ...

    def hold(self, main: str, numbers: Sequence[int], overdue: bool) -> None: ...

    def stop(self, main: str, numbers: Sequence[int]) -> None: ...

    def materials(self, main: str, entry: Mapping[str, Any], looked: Mapping[str, Any], wishes: Sequence[Any]) -> dict[str, Any]: ...

    def judge(self, main: str, materials: Mapping[str, Any]) -> tuple[dict[str, Any], float]: ...

    def close(self, main: str, number: int, why: str, evidence: str) -> None: ...

    def umbrella(self, main: str, title: str, body: str) -> int: ...

    def append(self, main: str, number: int, text: str) -> None: ...

    def report_ndf(self, main: str, source: int, title: str, text: str) -> int: ...

    def launch(self, main: str, number: int) -> None: ...

    def approval(self, main: str, number: int) -> dict[str, Any]: ...

    def answer(self, main: str, number: int, approved: bool, reason: Optional[str]) -> None: ...

    def release(self, main: str, level: str) -> None: ...

    def releasing(self, main: str) -> bool: ...

    def release_scope(self, main: str) -> dict[str, Any]: ...

    def notify(self, main: str, kind: str, text: str) -> bool: ...

    def base_ci(self, main: str) -> Optional[dict[str, Any]]: ...

    def hold_merges(self, main: str, fix: Optional[int], reason: str) -> None: ...

    def lift_merges(self, main: str) -> None: ...


class Cycle(NamedTuple):
    workflow_id: str
    status: str
    turn: int
    data: Optional[dict[str, Any]]


_ctx: dict[str, Any] = {}


def initial() -> dict[str, Any]:
    """計画の全体。`notified` は人へ知らせ済みの知らせのキー（`_notices`）、`usage` はアカウントの使用率で絞っている間の値（`throttle`）。"""
    return {"cycle": 0, "repos": {}, "wishes": [], "judgments": [], "usd": 0.0, "notified": [], "usage": None}


def new_entry() -> dict[str, Any]:
    """リポジトリ 1 つの計画。`last` は前に判断した時点、`queue` は待ち行列、`running` は流している Issue。

    `failures` は失敗の種類ごとの止まった Issue、`repeated` は回数に達して流すのをやめた種類と原因の Issue、
    `verifying` は partial で終わった確かめ待ちの Issue、`approvals` は承認を待つ Issue と材料、`answers` は渡す前の人の回答、
    `locked` は他のマシンが流している Issue とマシンの名前、`blocked` は開いた blocked by が残る Issue（#5926）。
    `name` は GitHub のリポジトリ（owner/name）、`foreign` は起票元のラベルのある Issue（#5897）。"""
    return {
        "last": None, "queue": [], "running": [], AGAIN: [], "stuck": [], "asks": [], "release": None, "release_ask": None,
        "failures": {}, "repeated": [], "verifying": [], APPROVALS: [], ANSWERS: [], "base_red": None, "leaving": False,
        "auth": {}, "locked": [], "blocked": [], "name": None, "foreign": [],
    }  # fmt: skip


# --- 中断の求め ----------------------------------------------------------------------------


def paused(folder: Path) -> Optional[dict[str, Any]]:
    """中断の求め（`at`・時間の上限 `until`）。無ければ None。読めなければ上限の無い中断とみなす。"""
    path = folder / PAUSE
    if not path.is_file():
        return None
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # 書きかけの求めも中断として扱う
        return {"at": None, "until": None}
    return got if isinstance(got, dict) else {"at": None, "until": None}


def overdue(pause: Mapping[str, Any]) -> bool:
    """中断の時間の上限を過ぎたか。"""
    return pause["until"] is not None and time.time() >= float(pause["until"])


# --- 記録の DB ---------------------------------------------------------------------------


def last_cycle(folder: Path) -> Optional[Cycle]:
    """最後の周。記録の DB が無ければ None。DBOS を起動せず、書き込みの排他も取らない。"""
    if not (folder / record.FILE).is_file():
        return None
    with durable.records_reader(record.database_url(folder)) as client:
        found: Optional[tuple[int, Any]] = None
        for row in client.list_workflows(workflow_id_prefix=[PREFIX], load_input=False, load_output=False):
            got = _ID.match(row.workflow_id)
            if got and (found is None or int(got[1]) > found[0]):
                found = (int(got[1]), row)
        if found is None:
            return None
        turn, row = found
        return Cycle(row.workflow_id, row.status, turn, client.get_event(row.workflow_id, record.EVENT, timeout_seconds=0))


def send_message(folder: Path, message: dict[str, Any], tries: int = 10) -> Optional[str]:
    """回っている周へメッセージを送り、送った周の ID を返す。回っている周が無ければ None（周の切り替えの間は少し待つ）。"""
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

    `repos` は計画へ加えるリポジトリ（次に始める周から入る）。"""
    record.launch_for(folder)
    _ctx.update(world=world, folder=folder)
    found = last_cycle(folder)
    if found is not None and found.status in durable.WAITING:
        return dict(durable_calls.resume_unfinished(found.workflow_id))
    state = {**initial(), **copy.deepcopy(found.data)} if found is not None and found.data else initial()
    for main in repos:
        state["repos"].setdefault(main, new_entry())
    for main, entry in state["repos"].items():  # 前の形の計画に、後から足した項目を補う
        state["repos"][main] = {**new_entry(), **entry}
    n = 1 if found is None else found.turn + 1
    return dict(durable.start(queue_cycle, f"{PREFIX}{n}", n, state))


def _publish(state: Mapping[str, Any]) -> None:
    durable_calls.set_event(record.EVENT, dict(state))


def _absorb(state: dict[str, Any], message: Any) -> None:
    """メッセージを計画へ入れる。リポジトリを足す・外す、要望は次の判断で反映し、ほか（中断・再開）は休みを終えるだけ。

    要望と足すメッセージは、そのリポジトリが計画に無ければ足す（外している途中なら戻す）。"""
    if not isinstance(message, dict) or message.get("kind") not in ("request", JOIN, LEAVE):
        return
    main = str(message["repo"])
    if message["kind"] == LEAVE:
        if main in state["repos"]:
            state["repos"][main].update(leaving=True, queue=[], release=None, release_ask=None)
            state["wishes"] = [w for w in state["wishes"] if w["repo"] != main]
        return
    entry = state["repos"].setdefault(main, new_entry())
    entry["leaving"] = False
    if message["kind"] == "request":
        state["wishes"].append(message)


@durable.workflow
def queue_cycle(n: int, state: dict[str, Any]) -> dict[str, Any]:
    """計画の 1 周。入力は前の周の最後の計画、出力はこの周の最後の計画。"""
    state = copy.deepcopy(state)
    state["cycle"] = n
    _publish(state)
    while True:
        state, events = queue_observe(state)
        state = queue_guard(state)
        looked = queue_look(state, events)
        state = _with_looked(state, looked)
        _publish(state)
        if looked["wake"]:
            break
        got = durable.recv(TOPIC, limits.value(LIMIT, "interval"))
        if got is not None:
            _absorb(state, got)
    for main, seen in looked["repos"].items():
        if seen["reasons"]:
            state = queue_apply(main, state, seen, queue_judge(main, state, seen))
            _publish(state)
    for main, number, kind in queue_plan_starts(state):
        reason = _answer_reason(state["repos"][main], number) if kind == REJECT else None
        state = _settle_start(state, main, number, kind, queue_start_run(main, number, kind, reason))
        _publish(state)
    while (got := durable.recv(TOPIC, 0)) is not None:  # 周の間に届いたメッセージを次の周へ持ち越す
        _absorb(state, got)
    _publish(state)
    return state


def _sort_run(
    entry: dict[str, Any], number: int, got: Optional[str], step: Optional[str], reason: Optional[str], pause: Any
) -> tuple[bool, Optional[str]]:
    """流している Issue 1 件の状態を計画へ写す。計画に残すか（流し続ける・続きを起動する）と、判断へ渡す出来事を返す。

    他のマシンがロックを持つ Issue で止まったのは取り合いに負けたので、止まりにせず待ち行列の先頭へ戻す（ロックが外れたら流す）。"""
    if got in STUCK and number in locked_issues(entry):
        if number not in entry["queue"]:
            entry["queue"].insert(0, number)
        return False, None
    if got == flow.PARTIAL:  # 確かめ待ちへ置く。判断は回さない（次の判断の材料に載る）
        entry["verifying"] = [v for v in entry["verifying"] if v["issue"] != number] + [{"issue": number, "reason": reason}]
        return False, None
    if got in FINISHED or got == flow.WAITING:  # 承認待ちは人に問う（`_hold_approval`）。失敗として数えず、判断も回さない
        return False, None
    if got == report.LOST or (got == halt.USER_STOP and pause is not None):
        if number not in entry[AGAIN]:
            entry[AGAIN].append(number)
        return True, None
    if got in STUCK:
        stuck = {"issue": number, "state": got, "step": step, "reason": reason}
        entry["stuck"] = [s for s in entry["stuck"] if s["issue"] != number] + [stuck]
        return False, f"#{number} が止まった（{got}: {reason}）"
    return True, None


@durable.step
def queue_observe(state: dict[str, Any]) -> tuple[dict[str, Any], dict[str, list[str]]]:
    """流している `ndf run` の状態を読み、計画を直す。判断へ渡す出来事をリポジトリごとに返す。"""
    world: World = _ctx["world"]
    pause = paused(_ctx["folder"])
    state = copy.deepcopy(state)
    events: dict[str, list[str]] = {}
    for main, entry in state["repos"].items():
        _read_shared(world, main, entry)
        states = world.run_states(main, entry["running"])
        stalled = [n for n in entry["running"] if states[n][0] == STALLED]
        if stalled:  # 進まない `ndf run` は止めてから判断へ渡す。止まりの記録が残るので、判断で戻せば止まった工程から続く
            world.stop(main, stalled)
        waiting = [n for n in entry["running"] if states[n][0] == flow.WAITING]
        for n in waiting:
            _hold_approval(world, main, entry, n, states[n][1])
        sorted_runs = [(n, *_sort_run(entry, n, *states[n], pause)) for n in entry["running"]]
        happened = [event for _n, _keep, event in sorted_runs if event is not None]
        for n, _keep, event in sorted_runs:
            if event is not None:
                _got, step, reason = states[n]
                happened += _count_failure(world, main, entry, n, step, reason)
        if any(not keep and event is None and n not in waiting for n, keep, event in sorted_runs) and not entry["queue"]:
            happened.append("待ち行列が空いた")
        entry["running"] = [n for n, keep, _event in sorted_runs if keep]
        if pause is not None and entry["running"]:
            world.hold(main, entry["running"], overdue(pause))
        events[main] = happened
    for main in [m for m, e in state["repos"].items() if e["leaving"]]:  # 外すリポジトリは続きを起動せず、流し終えたら消す
        entry = state["repos"][main]
        entry["running"] = [n for n in entry["running"] if n not in entry[AGAIN]]
        entry[AGAIN] = []
        if not entry["running"]:
            del state["repos"][main]
            events.pop(main)
    _notify(world, state, pause)
    return state, events


def _hold_approval(world: World, main: str, entry: dict[str, Any], number: int, step: Optional[str]) -> None:
    """承認を待つ `ndf run` を、承認の材料（`ndf run` の記録の `approval`。差分・確かめの結果・PR）を添えて人に問う。"""
    material = world.approval(main, number)
    question = (
        "本番へのマージを承認するか（何を承認するかと材料は approval）。ndf queue --ask で回答する"
        f"（例「#{number} を承認する」「#{number} を却下する。理由: …」）"
    )
    asked = {"issue": number, "step": step, "question": question, "approval": material}
    entry[APPROVALS] = [a for a in entry[APPROVALS] if a["issue"] != number] + [asked]


def _settle_approvals(entry: dict[str, Any], answer: Mapping[str, Any], wishes: Sequence[Mapping[str, Any]], errors: list[str]) -> None:
    """承認待ちへの回答を計画へ写す。回答とみなすのは、この判断に届いた人の要望が `#番号` で挙げた、承認を待つ Issue だけ。
    要望の無い判断で AI が回答しても、承認を書かない（AI が回答を作らない）。"""
    waiting = {a["issue"] for a in entry[APPROVALS]}
    named = {int(n) for w in wishes for n in _ISSUE.findall(str(w["text"]))}
    for item in answer[APPROVALS]:
        number = item["issue"]
        if number not in waiting or number not in named:
            errors.append(f"#{number} への承認の回答は、承認を待っていないか人の要望が #{number} を挙げていないので記録しない")
            continue
        given = {"issue": number, "approved": bool(item["approved"]), "reason": item["reason"]}
        entry[ANSWERS] = [a for a in entry[ANSWERS] if a["issue"] != number] + [given]
        entry[APPROVALS] = [a for a in entry[APPROVALS] if a["issue"] != number]


def locked_issues(entry: Mapping[str, Any]) -> set[int]:
    """他のマシンが流している Issue。"""
    return {lk["issue"] for lk in entry["locked"]}


def _held_here(entry: Mapping[str, Any]) -> list[int]:
    """このマシンの計画が持つ Issue（ロックを延ばす）。"""
    asked = [*entry["asks"], *entry[APPROVALS], *entry[ANSWERS]]  # 承認を待つ・回答を渡す前の Issue も、このマシンが流し直す
    return [*entry["running"], *entry[AGAIN], *(s["issue"] for s in entry["stuck"]), *(a["issue"] for a in asked), *entry["queue"]]


def _read_shared(world: World, main: str, entry: dict[str, Any]) -> None:
    """マシン間で共有するもの（他のマシンのロック・blocked by）を読んで計画へ写し、このマシンが持つロックを延ばす。
    読めなければ前の値のまま続ける（`ndf run` が掛けるロックが取り合いを防ぐ）。"""
    try:
        others = world.locks(main, _held_here(entry))
        entry["locked"] = [{"issue": n, "machine": m} for n, m in sorted(others.items())]
    except Exception as exc:  # noqa: BLE001 外部コマンド: git のどの失敗でも、計画は止めずに次の周で読み直す
        print(f"ロックを読めない: {exc}", file=sys.stderr, flush=True)
    try:
        entry["blocked"] = sorted(world.blocked(main))
    except Exception as exc:  # noqa: BLE001 外部コマンド: GitHub のどの失敗でも、計画は止めずに次の周で読み直す
        print(f"Issue の依存を読めない: {exc}", file=sys.stderr, flush=True)


def _notices(state: Mapping[str, Any], pause: Any) -> list[tuple[str, str, str, str]]:
    """今の計画で人へ知らせるもの（キー・リポジトリ・知らせの種類・本文）。キーは回答が来て消えるまで変わらない。"""
    out: list[tuple[str, str, str, str]] = []
    for main, entry in state["repos"].items():
        out += [
            (f"{main}|ask|{a['issue']}", main, "question", f"#{a['issue']}: {a['question']}（ndf queue --ask で回答する）")
            for a in entry["asks"]
        ]
        out += [(f"{main}|approval|{a['issue']}", main, "approval", f"#{a['issue']}: {a['question']}") for a in entry[APPROVALS]]
        if (ask := entry.get("release_ask")) is not None:
            out.append((f"{main}|release|{ask['level']}", main, "approval", ask["question"]))
        for r in entry["repeated"]:
            numbers = " ".join(f"#{n}" for n in r["issues"])
            out.append(
                (
                    f"{main}|repeated|{r['kind']}",
                    main,
                    "failure",
                    f"同じ失敗（{r['kind']}）で {numbers} を流すのをやめた。原因の Issue #{r['cause']}",
                )
            )
    if pause is not None and state["repos"] and _slots_used(state) == 0:
        first = next(iter(state["repos"]))
        out.append(("paused", first, "done", "中断が済んだ。流している ndf run はすべて止まった。ndf queue --resume で続ける"))
    return out


def _notify(world: World, state: dict[str, Any], pause: Any) -> None:
    """まだ知らせていないものだけを知らせ、`notified` を今の知らせのキーに置き換える（消えたキーは次に出たらまた知らせる）。

    知らせの口が無い・送れないときも知らせ済みとして扱い、計画は止めない（状態には `ndf queue --status` で出ている）。"""
    done = set(state["notified"])
    current = _notices(state, pause)
    for key, main, kind, text in current:
        if key in done:
            continue
        try:
            world.notify(main, kind, text)
        except Exception as exc:  # noqa: BLE001 外部コマンド: 知らせの失敗で計画を止めない
            print(f"知らせを送れない（{kind}）: {exc}", file=sys.stderr, flush=True)
    state["notified"] = [key for key, _main, _kind, _text in current]


def _fix_body(red: Mapping[str, Any]) -> str:
    failed = "\n".join(f"- {name}" for name in red["failed"])
    return (
        f"デフォルトブランチ {red['branch']} の最新のコミット {red['commit']} の CI が落ちている。直るまで ndf queue はほかの "
        f"ndf run のマージを止めている。\n\n## 落ちたチェック\n\n{failed}\n"
    )


def _guard_repo(world: World, main: str, entry: dict[str, Any]) -> None:
    """1 つのリポジトリのデフォルトブランチの CI を読み、マージの止めと直す Issue を計画へ写す。読めなければ前のまま。"""
    try:
        red = world.base_ci(main)
    except Exception:  # noqa: BLE001, NDF401 外部コマンド: git・GitHub のどの失敗でも、前の止めを保って次の間隔で読み直す
        return
    if red is None:
        if entry["base_red"] is not None:
            world.lift_merges(main)
            entry["base_red"] = None
        return
    fix = _fix_of(entry)
    if fix is None:
        try:
            fix = world.umbrella(main, f"デフォルトブランチ {red['branch']} の CI が落ちている", _fix_body(red))
        except Exception:  # noqa: BLE001 外部コマンド: 起票できなくてもマージは止め、次の間隔で起票し直す
            fix = None
    entry["base_red"] = {**red, "issue": fix}
    world.hold_merges(main, fix, f"デフォルトブランチ {red['branch']} の CI が落ちている（{', '.join(red['failed'])}）")
    _put_fix_first(entry)


def _fix_of(entry: Mapping[str, Any]) -> Optional[int]:
    """デフォルトブランチを直す Issue の番号。CI が通っている・まだ起票できていなければ None。"""
    return None if entry["base_red"] is None else entry["base_red"]["issue"]


def _put_fix_first(entry: dict[str, Any]) -> None:
    """直す Issue を待ち行列の先頭に 1 件だけ置く（流しているなら置かない）。"""
    fix = _fix_of(entry)
    if fix is None:
        return
    rest = [n for n in entry["queue"] if n != fix]
    entry["queue"] = rest if fix in entry["running"] else [fix, *rest]


@durable.step
def queue_guard(state: dict[str, Any]) -> dict[str, Any]:
    """デフォルトブランチの CI が落ちていればマージを止めて直す Issue を先頭に入れ、通っていれば止めを外す（#5894）。"""
    world: World = _ctx["world"]
    state = copy.deepcopy(state)
    for main, entry in state["repos"].items():
        _guard_repo(world, main, entry)
    return state


def _same_failure_key(step: Optional[str], reason: Optional[str]) -> str:
    """失敗の種類（同じ工程・同じ理由）。"""
    return f"{step}: {reason}"


def repeated_issues(entry: Mapping[str, Any]) -> set[int]:
    """流すのをやめた種類で止まった Issue。"""
    return {n for r in entry["repeated"] for n in r["issues"]}


def _count_failure(world: World, main: str, entry: dict[str, Any], number: int, step: Optional[str], reason: Optional[str]) -> list[str]:
    """止まりを種類ごとに数え、`queue.same_failures` 回に達したら原因の Issue を 1 件だけ起票する。判断へ渡す出来事を返す。"""
    kind = _same_failure_key(step, reason)
    repeated = entry["repeated"]
    for item in repeated:
        if item["kind"] == kind:  # 起票済みの種類: 止まった Issue を加えるだけ
            item["issues"] = sorted({*item["issues"], number})
            return []
    failures = entry["failures"]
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


def _cause_title(kind: str) -> str:
    return f"ndf queue: 同じ失敗が続いた（{kind[:80]}）"


def _cause_body(step: Optional[str], reason: Optional[str], stops: Sequence[int], limit: int) -> str:
    listed = "\n".join(f"- #{n}" for n in stops)
    return (
        f"同じ工程・同じ理由の止まりが {limit} 回続いたので、ndf queue はこの種類で止まった Issue を流すのをやめた（#5893）。\n\n"
        f"- 工程: {step}\n- 理由: {reason}\n\n## 止まった Issue（止まった順）\n\n{listed}\n"
    )


def _slots_used(state: Mapping[str, Any]) -> int:
    """流している `ndf run` の数（続きを待つものは数えない）。"""
    return sum(len(e["running"]) - len(e[AGAIN]) for e in state["repos"].values())


@durable.step
def queue_look(state: Mapping[str, Any], events: Mapping[str, list[str]]) -> dict[str, Any]:
    """認証を確かめ、起点を測る。中断の間は判断も起動もしない。測れない・認証が切れたリポジトリは、理由を残してこの回は判断しない。"""
    world: World = _ctx["world"]
    pause = paused(_ctx["folder"])
    at = datetime.now(timezone.utc)
    repos: dict[str, Any] = {}
    for main, entry in state["repos"].items():
        if entry["leaving"]:
            continue
        expired = _check_auth(world, main, entry)
        checked = {} if expired is None else {"auth": expired}  # 確かめられなければ計画の値を変えない
        if expired:
            repos[main] = {"metrics": None, "reasons": [], **checked}
            continue
        try:
            measured = world.measure(main, entry["last"])
        except Exception as exc:  # noqa: BLE001 外部コマンド: git・GitHub のどの失敗でも、計画は止めずに次の間隔で測り直す
            repos[main] = {"metrics": None, "reasons": [], "error": f"{type(exc).__name__}: {exc}", **checked}
            continue
        wished = [f"人の要望: {w['text']}" for w in state["wishes"] if w["repo"] == main]
        reasons = (
            [] if pause is not None else trigger.judge_reasons(measured, entry["last"], at, world.limits(main), [*events[main], *wished])
        )
        repos[main] = {"metrics": measured._asdict(), "reasons": reasons, **checked}
    usage = throttle(_read_usage(world), world.concurrency)
    wake = any(r["reasons"] for r in repos.values()) or bool(_starts(_with_looked(state, {"repos": repos, "usage": usage}), world))
    return {"repos": repos, "usage": usage, "wake": wake}


def _read_usage(world: World) -> list[dict[str, Any]]:
    """アカウントごとの使用率の行。読めなければ空（絞らない）。"""
    try:
        return world.usage()
    except Exception as exc:  # noqa: BLE001 ファイル: 使用率の記録が読めなくても計画は止めない
        print(f"アカウントの使用率を読めない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return []


def throttle(rows: Sequence[Mapping[str, Any]], concurrency: int) -> Optional[dict[str, Any]]:
    """アカウントの使用率の行（`limited`・`near`・上限が戻る時刻 `reset_at` の Unix 秒）から、絞る値。絞らなければ None。

    すべてが上限なら同時に流す数は 0 で、`reset_at` はいちばん早いリセットの時刻（分からなければ None）。
    すべてが見込みの量を残りに入れられなければ `NEAR_SLOTS`（`concurrency` より大きくしない）。アカウントが無ければ絞らない。"""
    if not rows:
        return None
    if all(r["limited"] for r in rows):
        resets = [float(r[RESETS]) for r in rows if r[RESETS] is not None]
        at = datetime.fromtimestamp(min(resets)).astimezone().isoformat(timespec="minutes") if resets else None
        return {"state": LIMITED, "slots": 0, RESETS: at}
    if all(r["limited"] or r["near"] for r in rows):
        return {"state": NEAR, "slots": min(NEAR_SLOTS, concurrency), RESETS: None}
    return None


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


def _with_looked(state: Mapping[str, Any], looked: Mapping[str, Any]) -> dict[str, Any]:
    """測った認証（切れた種類と理由。通れば空）とアカウントの使用率で絞る値を計画へ写す。確かめられなかったリポジトリの認証は前の値のまま。"""
    state = copy.deepcopy(dict(state))
    state["usage"] = looked["usage"]
    for main, seen in looked["repos"].items():
        if "auth" in seen:
            state["repos"][main]["auth"] = dict(seen["auth"])
    return state


@durable.step
def queue_judge(main: str, state: Mapping[str, Any], seen: Mapping[str, Any]) -> dict[str, Any]:
    """材料を集めて AI に判断させる。出力は回答と費用。失敗は理由を返す（次の起点で判断し直す）。"""
    world: World = _ctx["world"]
    wishes = [w for w in state["wishes"] if w["repo"] == main]
    try:
        materials = world.materials(main, state["repos"][main], seen, wishes)
        answer, usd = world.judge(main, materials)
    except Exception as exc:  # noqa: BLE001 外部コマンド: AI と GitHub のどの失敗でも、計画は止めずに次の起点で判断し直す
        return {"error": f"{type(exc).__name__}: {exc}", "usd": 0.0}
    out = {"answer": answer, "usd": usd}
    if "verifying" in materials:  # 開いている Issue のうち partial で終わったもの（材料を集めた時点の GitHub と ndf run の記録）
        out["verifying"] = list(materials["verifying"])
    if "rules" in materials:  # リポジトリの決まり（フェーズ・承認・リリースの形。#5920）
        out["rules"] = dict(materials["rules"])
    for key in ("repo", "foreign"):  # リポジトリの名前・起票元のラベルのある Issue（#5897）
        if key in materials:
            out[key] = copy.deepcopy(materials[key])
    return out


def _settle_verifying(entry: dict[str, Any], judged: Mapping[str, Any]) -> set[int]:
    """確かめ待ちを材料で直し、閉じない・流さない Issue の番号を返す。`## 進行` が書かれた Issue は確かめ待ちを外れる。"""
    if "verifying" in judged:
        entry["verifying"] = [{"issue": v["issue"], "reason": v["reason"]} for v in judged["verifying"] if not v.get("progress")]
    return {v["issue"] for v in entry["verifying"]}


def _umbrella_body(merge: Mapping[str, Any]) -> str:
    members = "\n".join(f"- #{n}" for n in merge["issues"])
    return f"{merge['body']}\n\n## まとめた Issue\n\n{members}\n\n## まとめた根拠（ndf queue）\n\n{merge['evidence']}\n"


def _bug_text(bug: Mapping[str, Any]) -> str:
    return f"{bug['body']}\n\n## NDF の不具合と判断した根拠（ndf queue）\n\n{bug['evidence']}"


def _report_bugs(world: World, main: str, entry: dict[str, Any], answer: Mapping[str, Any], errors: list[str]) -> set[int]:
    """NDF の不具合と判断した止まりを NDF のリポジトリへ起票し（同じ題なら追記）、起票できた止まりの Issue を計画の `blocked` に入れて
    番号を返す。次の周に GitHub の blocked by を読み直すまで流さない。"""
    reported: set[int] = set()
    for bug in answer["ndf_bugs"]:
        try:
            world.report_ndf(main, bug["issue"], bug["title"], _bug_text(bug))
        except Exception as exc:  # noqa: BLE001 外部コマンド: 1 件の失敗で残りの判断を止めない
            errors.append(f"#{bug['issue']} の止まりを NDF の不具合として起票できない: {exc}")
            continue
        entry["blocked"] = sorted({*entry["blocked"], bug["issue"]})
        reported.add(bug["issue"])
    return reported


def _settle_marks(entry: dict[str, Any], judged: Mapping[str, Any]) -> None:
    """材料のリポジトリの名前・起票元のラベルのある Issue を計画へ写す。"""
    if "repo" in judged:
        entry["name"] = judged["repo"]
    if "foreign" in judged:
        entry["foreign"] = list(judged["foreign"])


def _close_all(world: World, main: str, answer: Mapping[str, Any], kept: set[int], errors: list[str]) -> set[int]:
    """閉じると決めた Issue を閉じ、閉じた番号を返す。`kept`（流している・確かめ待ちの Issue）には触れない。"""
    closed: set[int] = set()
    for item in (c for c in answer["close"] if c["issue"] not in kept):
        try:
            world.close(main, item["issue"], item["why"], item["evidence"])
            closed.add(item["issue"])
        except Exception as exc:  # noqa: BLE001 外部コマンド: 1 件の失敗で残りの判断を止めない
            errors.append(f"#{item['issue']} を閉じられない: {exc}")
    return closed


def _merge_all(world: World, main: str, answer: Mapping[str, Any], queue: list[int], errors: list[str]) -> list[int]:
    """まとめ用の Issue を起票し、待ち行列の中の組をそれに置き換えた待ち行列を返す。"""
    for merge in answer["merge"]:
        try:
            number = world.umbrella(main, merge["title"], _umbrella_body(merge))
        except Exception as exc:  # noqa: BLE001 外部コマンド: 1 件の失敗で残りの判断を止めない
            errors.append(f"{', '.join(f'#{n}' for n in merge['issues'])} をまとめられない: {exc}")
            continue
        spots = [queue.index(n) for n in merge["issues"] if n in queue]
        queue = [n for n in queue if n not in merge["issues"]]
        queue.insert(min(spots) if spots else len(queue), number)
    return queue


@durable.step
def queue_apply(main: str, state: dict[str, Any], seen: Mapping[str, Any], judged: Mapping[str, Any]) -> dict[str, Any]:
    """判断を実行する。流している Issue には触れない。実行の失敗は判断の記録の `errors` に残して続ける。"""
    world: World = _ctx["world"]
    state = copy.deepcopy(state)
    entry = state["repos"][main]
    entry["last"] = {"commit": seen["metrics"]["commit"], "at": record.now()}
    wishes = state["wishes"]
    state["wishes"] = [w for w in state["wishes"] if w["repo"] != main]
    judgment: dict[str, Any] = {
        "at": record.now(),
        "repo": main,
        "reasons": seen["reasons"],
        "metrics": seen["metrics"],
        "usd": judged["usd"],
    }
    state["usd"] = round(state["usd"] + judged["usd"], 4)
    if "error" in judged:
        judgment["error"] = judged["error"]
    else:
        judgment["answer"] = answer = judged["answer"]
        judgment["errors"] = errors = []
        running = set(entry["running"])
        verifying = _settle_verifying(entry, judged)
        errors += [f"#{c['issue']} は partial で確かめ待ちなので閉じない" for c in answer["close"] if c["issue"] in verifying]
        closed = _close_all(world, main, answer, running | verifying, errors)
        asked = {a["issue"] for a in answer["ask"]}
        _settle_marks(entry, judged)
        _settle_approvals(entry, answer, [w for w in wishes if w["repo"] == main], errors)
        approving = {a["issue"] for a in entry[APPROVALS]} | {a["issue"] for a in entry[ANSWERS]}
        blocked = set(entry["blocked"]) | _report_bugs(world, main, entry, answer, errors)
        kept = running | closed | asked | verifying | repeated_issues(entry) | approving | blocked
        queue = _merge_all(world, main, answer, [n for n in dict.fromkeys(answer["queue"]) if n not in kept], errors)
        for item in answer["append"]:
            try:
                world.append(main, item["issue"], item["text"])
            except Exception as exc:  # noqa: BLE001 外部コマンド: 1 件の失敗で残りの判断を止めない
                errors.append(f"#{item['issue']} の本文に追記できない: {exc}")
        entry["queue"], entry["asks"] = queue, answer["ask"]
        entry["stuck"] = [s for s in entry["stuck"] if s["issue"] not in set(queue) | closed | blocked]
        _put_fix_first(entry)  # 判断の待ち行列でも、デフォルトブランチを直す Issue を先頭に保つ
        _settle_release(world, main, entry, judged, answered=any(w["repo"] == main for w in wishes), errors=errors)
        _add_blocked_by(world, main, entry, answer["blocked_by"], errors)
    state["judgments"] = [*state["judgments"], judgment][-KEPT:]
    _notify(world, state, paused(_ctx["folder"]))
    return state


def _add_blocked_by(world: World, main: str, entry: dict[str, Any], found: Sequence[Mapping[str, Any]], errors: list[str]) -> None:
    """判断の AI が見つけた順序（`issue` は `by` の結果を前提にする）を GitHub の blocked by へ足し、その Issue を流さない。"""
    for item in found:
        try:
            world.block(main, item["issue"], item["by"])
        except Exception as exc:  # noqa: BLE001 外部コマンド: 1 件の失敗で残りの判断を止めない
            errors.append(f"#{item['issue']} の blocked by に #{item['by']} を足せない: {exc}")
            continue
        entry["blocked"] = sorted({*entry["blocked"], item["issue"]})


def release_needs_approval(judged: Mapping[str, Any]) -> bool:
    """判断の材料のリポジトリの決まり（`rules`）で、本番へ入れる前に人の承認が必要か。決まりが無ければ偽（#5920）。"""
    if "rules" not in judged:
        return False
    return bool(judged["rules"]["approval"]["production"])


def release_unversioned(judged: Mapping[str, Any]) -> bool:
    """判断の材料のリポジトリの決まりで、版数を持たない（リリースの形の `versioned` が偽）か。決まりが無ければ偽（#5919）。"""
    form = judged["rules"].get("release") if "rules" in judged else None
    return form is not None and form["versioned"] is False


def _release_question(level: str, scope: Mapping[str, Any], approval: bool, unversioned: bool) -> str:
    """バージョンを出すかの質問の文。版数を持たないリポジトリでは幅を添えず、本番へ出すかだけを問う（#5919）。"""
    pulls = "".join(f" #{p['number']}" for p in scope["pulls"])
    why = "本番へ入れる前に承認が必要なフェーズなので問う。" if approval else ""
    if unversioned:
        return (
            f"{why}本番へ出すか（{scope['since']} から {scope['lines']} 行・PR {len(scope['pulls'])} 本{pulls}）。"
            "ndf queue --ask で回答する（例「本番へ出す」「まだ出さない」）"
        )
    return (
        f"{why}{level} でバージョンを出すか（前のバージョン {scope['since']} から {scope['lines']} 行・PR {len(scope['pulls'])} 本{pulls}）。"
        f"ndf queue --ask で回答する（例「{level} で出す」「PATCH で出す」「まだ出さない」）"
    )


def _settle_release(world: World, main: str, entry: dict[str, Any], judged: Mapping[str, Any], answered: bool, errors: list[str]) -> None:
    """バージョンを出す判断を計画へ写す。PATCH は出す。MINOR・MAJOR は質問（`release_ask`）にし、人の回答を受けたらそのバージョン種別で出す。
    リポジトリの決まりで本番へ入れる前に承認が必要（`release_needs_approval`。運用中のフェーズ）なら、PATCH も質問にする（#5920）。
    版数を持たないリポジトリ（`release_unversioned`）は幅を選ばず、出すかだけを決める。出すときは承認が必要なら質問にし、必要でなければ出す。
    `ndf run --release` は幅を求めるので PATCH で起動する（#5919）。

    人の回答は `--ask` の要望で届き、判断の AI が `release_answered` で示す。要望が無い判断の `release_answered` は回答とみなさない。"""
    entry.setdefault("release_ask", None)
    answer = judged["answer"]
    level, approval, unversioned = answer["release"], release_needs_approval(judged), release_unversioned(judged)
    if unversioned and level is not None:
        level = AUTO_LEVEL
    if entry["release_ask"] is not None and answered and answer.get("release_answered"):
        entry["release_ask"], entry["release"] = None, level  # 「まだ出さない」は null
        return
    if level is None or (level == AUTO_LEVEL and not approval):
        entry["release"] = level or entry["release"]
        return
    try:
        scope = world.release_scope(main)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 量が測れなくても質問は出す
        errors.append(f"前のバージョンからの変更の量を測れない: {exc}")
        scope = {"since": None, "lines": None, "pulls": []}
    question = _release_question(level, scope, approval, unversioned)
    entry["release_ask"] = {"level": level, "question": question, "evidence": answer["evidence"], **scope}


def release_outlook(state: Mapping[str, Any], main: str) -> dict[str, Any]:
    """リポジトリ 1 つの次のバージョンを出す見込み（`ndf queue --status` で利用先の会話が読む。#5938）。

    `state` は見込みの種類: `asking`（人の回答を待つ）・`starting`（次に起動する）・`held`（デフォルトブランチの CI か認証で止めている）・
    `not_yet`（直近の判断は出さないと決めた）・`unjudged`（まだ判断していない）。`level` はバージョン種別、`reason` は判断の根拠の値。"""
    entry = {**new_entry(), **state["repos"][main]}
    last = next((j for j in reversed(state["judgments"]) if j["repo"] == main and "answer" in j), None)
    out: dict[str, Any] = {
        "level": None,
        "reason": None if last is None else last["answer"]["evidence"],
        "judged_at": None if last is None else last["at"],
    }
    if (ask := entry["release_ask"]) is not None:
        return {**out, "state": "asking", "level": ask["level"], "reason": ask["question"]}
    if entry["release"]:
        held = [f"デフォルトブランチ {entry['base_red']['branch']} の CI が落ちている"] if entry["base_red"] else []
        held += [f"認証が切れている（{kind}）" for kind in entry["auth"]]
        return {**out, "state": "held" if held else "starting", "level": entry["release"], **({"held": held} if held else {})}
    return {**out, "state": "unjudged" if last is None else "not_yet"}


@durable.step
def queue_plan_starts(state: Mapping[str, Any]) -> list[tuple[str, int, str]]:
    """これから起動するもの（リポジトリ・Issue の番号・種類）。"""
    return _starts(state, _ctx["world"])


def _starts(state: Mapping[str, Any], world: World) -> list[tuple[str, int, str]]:
    """これから起動するもの。止まった `ndf run` の続き・承認の回答を渡す続き・バージョンを出す・待ち行列の先頭の順。中断の間と、すべてのアカウントが上限の間は空。

    バージョンを出す `ndf run --release` は、流している Issue を待たずに起動する。版上げの PR は main から切って
    バージョンの数字だけを変えるので流している PR とぶつからず、流している PR は後からマージされて次のバージョンに入る（#5938）。
    版上げが動いている間は 2 本目を起動しない。"""
    usage = state.get("usage")
    if paused(_ctx["folder"]) is not None or (usage is not None and usage["state"] == LIMITED):
        return []
    out: list[tuple[str, int, str]] = []
    free = (world.concurrency if usage is None else usage["slots"]) - _slots_used(state)
    ready = {main: entry for main, entry in state["repos"].items() if not entry.get("auth")}  # 認証が切れたリポジトリは始めない
    for main, entry in ready.items():
        out += [(main, n, AGAIN) for n in entry[AGAIN]]
        out += [(main, a["issue"], APPROVE if a["approved"] else REJECT) for a in entry[ANSWERS]]
        free -= len(entry[ANSWERS])
        if entry["release"] and not entry["base_red"] and not world.releasing(main):
            out.append((main, 0, str(entry["release"])))
    later: list[tuple[str, int, str]] = []
    own = {e["name"] for e in state["repos"].values() if e["name"]}
    for main, entry in ready.items():
        if entry["leaving"] or world.releasing(main):
            continue
        skip = locked_issues(entry) | set(entry["blocked"])  # 他のマシンが流している・開いた blocked by が残る
        queue = entry["queue"]
        fix = _fix_of(entry)
        # 流している ndf run はマージで待つので、スロットが空かなくても起動する
        if fix is not None and queue[:1] == [fix] and fix not in skip:
            out.append((main, fix, START))
            free, queue = free - 1, queue[1:]
        queue = [n for n in queue if n not in skip]
        mine, others = _foreign_split(entry, own)
        later += [(main, n, START) for n in queue if n in others]
        queue = [n for n in queue if n in mine] + [n for n in queue if n not in mine | others]
        for number in queue[: max(free, 0)]:
            out.append((main, number, START))
            free -= 1
    return out + later[: max(free, 0)]  # ほかのリポジトリが起票した Issue は、流す Issue が尽きてスロットが空いたときだけ


def _foreign_split(entry: Mapping[str, Any], own: set[str]) -> tuple[set[int], set[int]]:
    """起票元のラベルのある Issue を、このマシンの計画のリポジトリが起票したもの（先頭へ出す）と、ほかのリポジトリが起票して
    `queue.foreign` の秒を過ぎていないもの（後ろに置く）に分ける（#5897）。"""
    mine: set[int] = set()
    others: set[int] = set()
    now = datetime.now(timezone.utc)
    for item in entry["foreign"]:
        if item["from"] in own:
            mine.add(item["issue"])
        elif (now - datetime.fromisoformat(str(item["at"]).replace("Z", "+00:00"))).total_seconds() < limits.seconds(FOREIGN):
            others.add(item["issue"])
    return mine, others


def _answer_reason(entry: Mapping[str, Any], number: int) -> Optional[str]:
    """却下の回答の理由。理由の無い却下にも、却下したことが分かる理由を渡す。"""
    found = next(a for a in entry[ANSWERS] if a["issue"] == number)
    return found["reason"] or "人が却下した（理由の記載なし）"


@durable.step
def queue_start_run(main: str, number: int, kind: str, reason: Optional[str] = None) -> Optional[str]:
    """`ndf run` を 1 件起動する（`kind` がバージョンの幅なら `ndf run --release`、承認の回答なら `--approve`・`--reject <理由>`）。
    起動できなければ理由。"""
    world: World = _ctx["world"]
    try:
        if kind in (START, AGAIN):
            world.launch(main, number)
        elif kind in (APPROVE, REJECT):
            world.answer(main, number, kind == APPROVE, reason)
        else:
            world.release(main, kind)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 起動の失敗はその Issue の止まりとして判断へ渡す
        return f"{type(exc).__name__}: {exc}"
    return None


def _settle_start(state: dict[str, Any], main: str, number: int, kind: str, failed: Optional[str]) -> dict[str, Any]:
    """起動の結果を計画へ写す（耐久ステップの出力から決まるので、回復でも同じ計画になる）。"""
    entry = state["repos"][main]
    if kind == AGAIN:
        entry[AGAIN] = [n for n in entry[AGAIN] if n != number]
        if failed is not None:
            entry["running"] = [n for n in entry["running"] if n != number]
    elif kind == START:
        entry["queue"] = [n for n in entry["queue"] if n != number]
        if failed is None:
            entry["running"].append(number)
    elif kind in (APPROVE, REJECT):  # 起動できなければ回答を捨てて止まりにする（承認を残したまま流し直さない）
        entry[ANSWERS] = [a for a in entry[ANSWERS] if a["issue"] != number]
        if failed is None:
            entry["running"].append(number)
    else:
        entry["release"] = None
    if failed is not None:
        entry["stuck"].append({"issue": number, "state": "launch", "reason": failed})
    return state
