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

動いているのに記録が決まった時間変わらない `ndf run`（`STALLED`）は、`ndf run --stop` と同じ口で止めてから止まりとして判断へ渡す（#5892）。

リポジトリは別のディレクトリから回っている周へメッセージ（`join`）で足し、`leave` で外す（#5917）。外すと待ち行列を捨てて新しく
判断も起動もせず、流している `ndf run` が終わってから計画から消える。同時に流す数（`World.concurrency`）はすべてのリポジトリで分け合う。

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


class World(Protocol):
    """外の操作。`main` はリポジトリのメインディレクトリのパス（文字列）。"""

    concurrency: int

    def limits(self, main: str) -> Mapping[str, Any]: ...

    def measure(self, main: str, last: Optional[Mapping[str, Any]]) -> trigger.Measured: ...

    def run_states(self, main: str, numbers: Sequence[int]) -> dict[int, tuple[Optional[str], Optional[str], Optional[str]]]: ...

    def hold(self, main: str, numbers: Sequence[int], overdue: bool) -> None: ...

    def stop(self, main: str, numbers: Sequence[int]) -> None: ...

    def materials(self, main: str, entry: Mapping[str, Any], looked: Mapping[str, Any], wishes: Sequence[Any]) -> dict[str, Any]: ...

    def judge(self, main: str, materials: Mapping[str, Any]) -> tuple[dict[str, Any], float]: ...

    def close(self, main: str, number: int, why: str, evidence: str) -> None: ...

    def umbrella(self, main: str, title: str, body: str) -> int: ...

    def append(self, main: str, number: int, text: str) -> None: ...

    def launch(self, main: str, number: int) -> None: ...

    def approval(self, main: str, number: int) -> dict[str, Any]: ...

    def answer(self, main: str, number: int, approved: bool, reason: Optional[str]) -> None: ...

    def release(self, main: str, level: str) -> None: ...

    def releasing(self, main: str) -> bool: ...

    def release_scope(self, main: str) -> dict[str, Any]: ...


class Cycle(NamedTuple):
    workflow_id: str
    status: str
    turn: int
    data: Optional[dict[str, Any]]


_ctx: dict[str, Any] = {}


def initial() -> dict[str, Any]:
    return {"cycle": 0, "repos": {}, "wishes": [], "judgments": [], "usd": 0.0}


def new_entry() -> dict[str, Any]:
    """リポジトリ 1 つの計画。`last` は前に判断した時点、`queue` は待ち行列、`running` は流している Issue。

    `failures` は失敗の種類ごとの止まった Issue、`repeated` は回数に達して流すのをやめた種類と原因の Issue、
    `verifying` は partial で終わった確かめ待ちの Issue、`approvals` は承認を待つ Issue と材料、`answers` は渡す前の人の回答。"""
    return {
        "last": None, "queue": [], "running": [], AGAIN: [], "stuck": [], "asks": [], "release": None, "release_ask": None,
        "failures": {}, "repeated": [], "verifying": [], APPROVALS: [], ANSWERS: [], "leaving": False,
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
    state = copy.deepcopy(found.data) if found is not None and found.data else initial()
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
        looked = queue_look(state, events)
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
    """流している Issue 1 件の状態を計画へ写す。計画に残すか（流し続ける・続きを起動する）と、判断へ渡す出来事を返す。"""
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
    """起点を測る。中断の間は判断も起動もしない。測れないリポジトリは、理由を残してこの回は判断しない。"""
    world: World = _ctx["world"]
    pause = paused(_ctx["folder"])
    at = datetime.now(timezone.utc)
    repos: dict[str, Any] = {}
    for main, entry in state["repos"].items():
        if entry["leaving"]:
            continue
        try:
            measured = world.measure(main, entry["last"])
        except Exception as exc:  # noqa: BLE001 外部コマンド: git・GitHub のどの失敗でも、計画は止めずに次の間隔で測り直す
            repos[main] = {"metrics": None, "reasons": [], "error": f"{type(exc).__name__}: {exc}"}
            continue
        wished = [f"人の要望: {w['text']}" for w in state["wishes"] if w["repo"] == main]
        reasons = (
            [] if pause is not None else trigger.judge_reasons(measured, entry["last"], at, world.limits(main), [*events[main], *wished])
        )
        repos[main] = {"metrics": measured._asdict(), "reasons": reasons}
    wake = any(r["reasons"] for r in repos.values()) or bool(_starts(state, world))
    return {"repos": repos, "wake": wake}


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
    return out


def _settle_verifying(entry: dict[str, Any], judged: Mapping[str, Any]) -> set[int]:
    """確かめ待ちを材料で直し、閉じない・流さない Issue の番号を返す。`## 進行` が書かれた Issue は確かめ待ちを外れる。"""
    if "verifying" in judged:
        entry["verifying"] = [{"issue": v["issue"], "reason": v["reason"]} for v in judged["verifying"] if not v.get("progress")]
    return {v["issue"] for v in entry["verifying"]}


def _umbrella_body(merge: Mapping[str, Any]) -> str:
    members = "\n".join(f"- #{n}" for n in merge["issues"])
    return f"{merge['body']}\n\n## まとめた Issue\n\n{members}\n\n## まとめた根拠（ndf queue）\n\n{merge['evidence']}\n"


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
        _settle_approvals(entry, answer, [w for w in wishes if w["repo"] == main], errors)
        approving = {a["issue"] for a in entry[APPROVALS]} | {a["issue"] for a in entry[ANSWERS]}
        kept = running | closed | asked | verifying | repeated_issues(entry) | approving
        queue = _merge_all(world, main, answer, [n for n in dict.fromkeys(answer["queue"]) if n not in kept], errors)
        for item in answer["append"]:
            try:
                world.append(main, item["issue"], item["text"])
            except Exception as exc:  # noqa: BLE001 外部コマンド: 1 件の失敗で残りの判断を止めない
                errors.append(f"#{item['issue']} の本文に追記できない: {exc}")
        entry["queue"], entry["asks"] = queue, answer["ask"]
        entry["stuck"] = [s for s in entry["stuck"] if s["issue"] not in set(queue) | closed]
        _settle_release(world, main, entry, judged, answered=any(w["repo"] == main for w in wishes), errors=errors)
    state["judgments"] = [*state["judgments"], judgment][-KEPT:]
    return state


def release_needs_approval(judged: Mapping[str, Any]) -> bool:
    """判断の材料のリポジトリの決まり（`rules`）で、本番へ入れる前に人の承認が必要か。決まりが無ければ偽（#5920）。"""
    if "rules" not in judged:
        return False
    return bool(judged["rules"]["approval"]["production"])


def _settle_release(world: World, main: str, entry: dict[str, Any], judged: Mapping[str, Any], answered: bool, errors: list[str]) -> None:
    """バージョンを出す判断を計画へ写す。PATCH は出す。MINOR・MAJOR は質問（`release_ask`）にし、人の回答を受けたらそのバージョン種別で出す。
    リポジトリの決まりで本番へ入れる前に承認が必要（`release_needs_approval`。運用中のフェーズ）なら、PATCH も質問にする（#5920）。

    人の回答は `--ask` の要望で届き、判断の AI が `release_answered` で示す。要望が無い判断の `release_answered` は回答とみなさない。"""
    entry.setdefault("release_ask", None)
    answer = judged["answer"]
    level, approval = answer["release"], release_needs_approval(judged)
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
    pulls = "".join(f" #{p['number']}" for p in scope["pulls"])
    why = "本番へ入れる前に承認が必要なフェーズなので問う。" if approval else ""
    question = (
        f"{why}{level} でバージョンを出すか（前のバージョン {scope['since']} から {scope['lines']} 行・PR {len(scope['pulls'])} 本{pulls}）。"
        f"ndf queue --ask で回答する（例「{level} で出す」「PATCH で出す」「まだ出さない」）"
    )
    entry["release_ask"] = {"level": level, "question": question, "evidence": answer["evidence"], **scope}


@durable.step
def queue_plan_starts(state: Mapping[str, Any]) -> list[tuple[str, int, str]]:
    """これから起動するもの（リポジトリ・Issue の番号・種類）。"""
    return _starts(state, _ctx["world"])


def _starts(state: Mapping[str, Any], world: World) -> list[tuple[str, int, str]]:
    """これから起動するもの。止まった `ndf run` の続き・承認の回答を渡す続き・バージョンを出す・待ち行列の先頭の順。中断の間は空。"""
    if paused(_ctx["folder"]) is not None:
        return []
    out: list[tuple[str, int, str]] = []
    free = world.concurrency - _slots_used(state)
    for main, entry in state["repos"].items():
        out += [(main, n, AGAIN) for n in entry[AGAIN]]
        out += [(main, a["issue"], APPROVE if a["approved"] else REJECT) for a in entry[ANSWERS]]
        free -= len(entry[ANSWERS])
        if entry["release"] and not entry["running"] and not world.releasing(main):
            out.append((main, 0, str(entry["release"])))
    for main, entry in state["repos"].items():
        if entry["leaving"] or world.releasing(main):
            continue
        for number in entry["queue"][: max(free, 0)]:
            out.append((main, number, START))
            free -= 1
    return out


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
