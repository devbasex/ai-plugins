"""モードを決めて工程の定義を読み、1 つの Issue を最後まで進める。

始めにモードを決める工程（`mode`）でモード（軸の値の組）を記録の `mode` に残し、その値から工程の定義を組み立てる（`procedures`。#6033）。
決めたモードは再実行でも決め直さない。途中の見直しの工程（`switch`）が記録の `switch` に新しいモードを残したら、後の工程を組み立て直して
続ける（`_switch`。#5739）。済んだ工程はやり直さず、後から必要になった承認とレビューだけを補う（`_detour`）。
工程の並び・直す工程・回数（直す失敗と衝突で別々）はデータ（`contracts/workflow/run/steps.json`）が持ち、ここは読んで進めるだけにする。
流れは耐久ワークフロー、工程（直す工程も）は耐久ステップで、記録は DBOS に残す（`record`。#5858）。
次に行う工程は記録の `step` に残すので、もう一度実行すると、落ちた実行は済んだ工程を飛ばし、止まった実行は止まった工程から進む。
AI を起動したアカウントは工程と一緒に記録の `accounts` へ足す（#5857）。
工程を行うたびに、始まりと終わりの時刻（UTC の ISO 8601）・通ったかを記録の `times` へ足し、直した回数を `repairs` へ数える（`ndf run --report` が集計する）。
記録を変えるたびに時刻を `updated_at` に残す（`ndf run --status` の最後に変わった時刻）。
進めるプロセスの番号・開始時刻・ホスト名を記録の `pid`・`pid_start`・`host` に残し、`ndf run --status` が落ちたプロセスの記録を見分ける。
解いた衝突の回数は `conflicts` へ数え、マージの順番（`order`）が読む。
承認の工程は、回答が無ければ `Waiting` を上げ、記録を `waiting` にして止まる（何を承認するかと読む材料は記録の `approval`）。
回答（`answer`）は記録の `approvals` に残し、承認なら次の工程へ、却下なら工程の `reject` の工程へ理由（記録の `feedback`）を持って戻る。
工程が `Unapproved`（承認した先頭とマージする先頭が違う）を上げたら、工程の `approve` の承認の工程へ戻り、もう一度承認を求める（#5851）。
工程を始める前ごとに、今有効な NDF の導入のバージョンを読み（`upgrade`）、新しければ新しい工程を始めずに止まり、記録の `relaunch` と
`upgrades` に残す（#5856）。呼んだ側（`cli`）は終了コードの表の `relaunch` で終わり、`--detach` の繰り返しが新しいバージョンで起動し直す。
この確かめは DBOS の patch（`PATCH`）の後ろに置き、確かめを入れる前の形で記録した実行の回復では行わない。
記録の形を読めない（工程の定義に無い工程・読めないモード・値の型の違い）なら、続けずに理由を記録して止まる。
工程の境目ごとに、マシン間のロック（`lock`）を掛けていれば期限を延ばし、別のマシンに取り直されていれば止まる（#5926）。
工程の境目・直す工程の前・工程が失敗したときに、外から止める求め（`ndf run --stop`。`halt`）を読み、あれば記録を `stopped_by_user` にして止まる（#5874）。
"""

from __future__ import annotations

import os
import socket
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from ndf import contracts, process_start
from ndf.core import durable_calls, durable_locks
from ndf.domains.run import children, halt, lock, procedures, record, stops, upgrade
from ndf.domains.run.outside import Conflict, Failed, Outside

# 止まった結果の文で承認の打ち方を示すときに添える。会話の AI がうっかり承認を書かないため（#5851）
ANSWER_HINT = "利用者が回答した後にだけ --approve（却下なら --reject <理由>）を添える"
# 記録の状態と結果の items の result。PARTIAL は結果だけで使い、マージしたが満たしていない受け入れ条件が残り Issue を開いたまま残したもの
DONE, STOPPED, RUNNING, WAITING, PARTIAL = "done", "stopped", "running", "waiting", "partial"
# 工程を始める前に Issue が閉じていたので流さなかった（#5979）
CLOSED = "skipped_closed"
# 人が `ndf run --stop` で止めた（失敗・異常終了の `stopped`・`lost` と見分ける。#5874）
USER_STOP = halt.USER_STOP
Action = Callable[["Job", Mapping[str, Any], Optional[str]], None]
# 工程の境目でバージョンを確かめる処理の DBOS の patch の名前（#5856）
PATCH = "run-relaunch"
# 記録の値の型（読めない形の記録を見分ける）
_TYPES: dict[str, type | tuple[type, ...]] = {"usd": (int, float), "times": list, "repairs": int, "conflicts": int, "approvals": list}


class Waiting(Exception):
    """承認の工程で回答を待つ。`approval` は何を承認するか（`what`）と読む材料。"""

    def __init__(self, approval: dict[str, Any]):
        super().__init__(f"{approval['what']}の承認を待っている")
        self.approval = approval

    def __reduce__(self) -> tuple[Any, ...]:
        return (Waiting, (self.approval,))  # 工程の失敗として記録へ書き、回復で読み戻す


class Rejected(Exception):
    """承認の工程で却下された。`reason` は却下の理由。"""

    def __init__(self, reason: str):
        super().__init__(f"却下された: {reason}")
        self.reason = reason

    def __reduce__(self) -> tuple[Any, ...]:
        return (Rejected, (self.reason,))  # 工程の失敗として記録へ書き、回復で読み戻す


class Unapproved(Exception):
    """承認した先頭と、これからマージする先頭が違う。工程の `approve` の承認の工程へ戻り、もう一度承認を求める。"""


class NotWaiting(ValueError):
    """承認を待っていない Issue へ回答を渡した。"""


class NotApprover(ValueError):
    """承認の回答を渡したのが、リポジトリが設定したサービスの責任者でない。"""


class Relaunch(Exception):
    """今有効な NDF の導入が動いているコードより新しい。新しい工程を始めずに止まり、新しいバージョンで起動し直す。"""

    def __init__(self, newer: upgrade.Newer):
        super().__init__(
            f"NDF の新しいバージョン {newer.after} がある（動いているのは {newer.before}）。新しいバージョンで起動し直して続ける"
        )
        self.newer = newer


class Unreadable(Exception):
    """記録の形を読めない。続けずに止まる。"""


class Halted(Exception):
    """外から `ndf run --stop` で止める求めがある。新しい工程を始めずに止まる。"""


def record_problem(data: Mapping[str, Any], workflow: Mapping[str, Any]) -> Optional[str]:
    """記録 `data` を工程の定義 `workflow` で続けられないなら、その理由。続けられれば None。"""
    wrong = [k for k, kind in _TYPES.items() if not isinstance(data.get(k), kind) or isinstance(data.get(k), bool)]
    if wrong:
        return f"値の型が違う: {', '.join(wrong)}"
    step = data.get("step")
    if step is not None and step not in {s["id"] for s in workflow["steps"]}:
        return f"工程 {step} がモード（{data.get('mode')}）の工程の定義に無い"
    return None


def load(name: str) -> dict[str, Any]:
    return contracts.load_json(definition_file(f"{name}.json"))


def definition_file(name: str) -> str:
    """工程の定義と同じフォルダのファイル `name`（定義・指示・回答の形）。"""
    return f"workflow/run/{name}"


@dataclass
class Job:
    """1 つの Issue の作業。`folder` は記録の DB の保存先、`data` は今の記録。"""

    number: int
    folder: Path
    main: Path
    outside: Outside
    data: dict[str, Any] = field(default_factory=dict)
    # マシン間のロック（`lock`）。掛けていなければ None。工程の境目で延ばす（#5926）
    held: Optional[lock.Held] = None

    @classmethod
    def open(cls, number: int, folder: Path, main: Path, outside: Outside) -> "Job":
        found = record.read(folder, number)
        return cls(number, folder, main, outside, first_record(number) if found is None else {**first_record(number), **found})

    def save(self, **values: Any) -> None:
        """記録を変える。流れの中なら、今の記録を実行のイベントへ書く（読み出しはこれを読む）。"""
        self.data.update(values, updated_at=now())
        record.write_event(self.data)

    def say(self, text: str) -> None:
        print(f"#{self.number} {text}", file=sys.stderr, flush=True)

    @property
    def tree(self) -> Path:
        """作業場所（`prepare` の工程が記録に残す）。"""
        return Path(self.data["worktree"])

    def charge(self, usd: float, account: Optional[str] = None, **values: Any) -> None:
        """AI の費用 `usd` を記録の `usd` へ足し、ほかの値と一緒に残す。

        `account` は AI を起動したアカウントで、あれば工程と一緒に記録の `accounts` へ足す（費用の集計と照らす。#5857）。"""
        used = [*self.data["accounts"], {"step": self.data.get("step"), "account": account}] if account else None
        self.save(usd=round(self.data["usd"] + usd, 4), **values, **({"accounts": used} if used else {}))

    def prompt(self, step: Mapping[str, Any], **values: Any) -> str:
        """工程の指示（`step` の `prompt`）へ、Issue の番号・題・本文と `values` を差し込む。"""
        issue = self.outside.issue(self.number)
        return contracts.load_text(definition_file(step["prompt"])).format(
            number=self.number, title=issue["title"], body=issue["body"], **values
        )


def answer(job: Job, approved: bool, reason: Optional[str] = None, by: Optional[str] = None) -> None:
    """承認を待つ Issue へ回答を渡し、記録の `approvals` に残す。次の実行で承認の工程が読む（`answer`）。

    `by` は承認したサービスの責任者（設定のあるリポジトリだけ）。"""
    if job.data.get("status") != WAITING:
        raise NotWaiting(f"#{job.number} は承認を待っていない（状態: {job.data.get('status') or '未着手'}）")
    given = {"step": job.data["step"], "approved": approved, "reason": reason, "by": by, "at": now()}
    job.save(answer=given, approvals=[*job.data["approvals"], given])
    keep(job)
    job.say(f"{job.data['approval']['what']}を{'承認した' if approved else '却下した'}")


def refuse_approval(job: Job, text: str) -> None:
    """受け取らなかった承認の理由 `text` を記録の `approval` の `refused` に残し、承認を待ったままにする。

    `ndf queue` が代わりに打った承認は、プロセスの結果を誰も読まないので、承認の材料に載せて人へ届ける（#6033）。"""
    job.save(approval={**job.data["approval"], "refused": text})
    keep(job)
    job.say(f"の承認を受け取らなかった: {text}")


def first_record(number: int) -> dict[str, Any]:
    """まだ実行の無い Issue の記録。"""
    return {
        "issue": number,
        "usd": 0.0,
        "times": [],
        "repairs": 0,
        "conflicts": 0,
        "reviews": 0,
        "review_fixes": 0,
        "review_findings": [],
        "approvals": [],
        "upgrades": [],
        "accounts": [],
        "mode_switches": [],
        "controls": [],
    }


def keep(job: Job) -> None:
    """流れの外で変えた記録（承認の回答・リリースしたフラグ）を残す。"""
    record.run_turn(job, None)


def skip_closed(job: Job) -> None:
    """閉じている Issue を流さずに終え、記録に残す（`ndf queue` が待ち行列へ戻さない。#5979）。"""
    for _ in range(2):  # 落ちたままの前の回があれば、1 回目の保存はその回を前の記録で終えるだけなので、もう一度残す
        job.save(status=CLOSED, reason="Issue が閉じているので流さない")
        keep(job)
        if job.data["status"] == CLOSED:
            break
    job.say("は閉じているので流さない")


now = record.now


def _step(job: Job, name: str, call: Callable[[], Any]) -> Any:
    """工程 `name` を耐久ステップで行い、記録を工程の後の記録にして値を返す。工程の失敗はここで上げ直す。

    回復で済んだ工程は流さず、記録した出力から記録と失敗を戻す。流れ（`_walk`）の外の型の失敗は `Failed` にして記録する。"""

    def guarded() -> Any:
        try:
            with children.owned_by_issue(job.folder, job.number):  # 工程が起動した子を、この Issue の子として記録する（#5882）
                return call()
        except (Failed, Waiting, Rejected, Unapproved, durable_locks.StoreBusy):  # 混雑は耐久ステップがリトライする
            raise
        except Exception as exc:  # どの失敗でも、記録に残せる形にして流れへ返す
            raise Failed(f"{type(exc).__name__}: {exc}") from exc

    out = record.act(job, name, guarded)
    job.data = out["data"]
    if out["error"] is not None:
        raise out["error"]
    return out["value"]


# 宛て先のフェーズを読む関数。モードを 1 つの名前で持っていたバージョンの記録の、利用者を埋めるのに使う
Phase = Callable[["Job"], Optional[str]]


def run(
    job: Job,
    choose: Callable[[Job, Mapping[str, Any]], procedures.Mode],
    actions: Mapping[str, Action],
    phase: Optional[Phase] = None,
) -> None:
    """モードが記録に無ければ `choose` で決めて残し、そのモードの工程の定義で最後まで進める。止まったら理由を記録して返る。流れは耐久ワークフローで流す。

    `phase` は宛て先のフェーズを読む関数で、前のバージョンの記録の利用者を埋める（無ければ分からないときの値）。"""
    record.run_turn(job, lambda j: _run(j, choose, actions, phase))


def _run(
    job: Job, choose: Callable[[Job, Mapping[str, Any]], procedures.Mode], actions: Mapping[str, Action], phase: Optional[Phase]
) -> None:
    if job.data.get("status") == DONE:
        job.say("は終わっている")
        return
    # 別のプロセスが、落ちて進んでいない記録を見分ける（`ndf run --status`）。開始時刻で pid の使い回しと区別する
    job.save(pid=os.getpid(), pid_start=process_start.recorded_start(os.getpid()), host=socket.gethostname())
    if "mode" not in job.data:
        step = load("mode")
        job.save(status=RUNNING, reason=None, step=step["id"])
        try:
            mode = _step(job, step["id"], lambda: choose(job, step))
        except Exception as exc:  # noqa: BLE001 外部コマンド: どの失敗でも、止まるのはこの Issue だけにする
            _record_stop(job, exc)
            return
        job.save(mode=mode, step=None)
        if halt.requested(job.folder, job.number):  # もう一度実行すると、決めたモードの最初の工程から進む
            _record_stop(job, Halted())
            return
    try:
        old = isinstance(job.data["mode"], str)  # モードを 1 つの名前で持っていたバージョンの記録
        mode = procedures.of_record(job.data["mode"], phase(job) if old and phase is not None else None)
    except ValueError as exc:
        _record_stop(job, Unreadable(str(exc)))
        return
    except Exception as exc:  # noqa: BLE001 外部コマンド: 宛て先のフェーズを読めなくても、止まるのはこの Issue だけにする
        _record_stop(job, exc)
        return
    if mode != job.data["mode"]:  # モードを 1 つの名前で持っていたバージョンの記録
        job.save(mode=mode)
    workflow = procedures.workflow_of(mode)
    _drive_from(job, workflow, actions)


def drive(job: Job, workflow: Mapping[str, Any], actions: Mapping[str, Action]) -> None:
    """記録の工程から最後まで進める。止まったら理由を記録して返る（例外を上げない）。流れは耐久ワークフローで流す。"""
    record.run_turn(job, lambda j: _drive_from(j, workflow, actions))


def _drive_from(job: Job, workflow: Mapping[str, Any], actions: Mapping[str, Action]) -> None:
    if job.data.get("status") == DONE:
        job.say("は終わっている")
        return
    try:
        problem = record_problem(job.data, workflow)
        if problem is not None:
            raise Unreadable(problem)
        _walk(job, workflow, actions)
    except Relaunch as up:
        moved = {"from": up.newer.before, "to": up.newer.after, "step": job.data["step"], "at": now()}
        job.save(status=STOPPED, reason=str(up), relaunch=up.newer.fields(), upgrades=[*job.data["upgrades"], moved])
        job.say(f"止まった（{job.data['step']}）: {up}")
    except Waiting as waiting:
        job.save(status=WAITING, reason=str(waiting), approval=waiting.approval)
        job.say(f"止まった（{job.data['step']}）: {waiting}。{ANSWER_HINT}と、同じコマンドで続きから進む")
    except Exception as exc:  # noqa: BLE001 外部コマンド: どの失敗でも、止まるのはこの Issue だけにする
        _record_stop(job, exc)


def _record_stop(job: Job, exc: Exception) -> None:
    if isinstance(exc, Halted) or halt.requested(job.folder, job.number):  # 止める求めで子が止まって工程が失敗したのも、人が止めたとする
        reason = halt.reason_of(job.folder, job.number)
        job.save(status=USER_STOP, reason=reason)
        halt.withdraw_request(job.folder, job.number)
        job.say(f"止まった（{job.data.get('step')}）: {reason}")
        return
    if isinstance(exc, Unreadable):
        reason = (
            f"記録の形を読めないので続けない（NDF {upgrade.OWN_VERSION}）: {exc}。記録を書いたバージョンの NDF で続けるか、記録を確かめる"
        )
    else:
        reason = exc.reason if isinstance(exc, Failed) else f"{type(exc).__name__}: {exc}"
    if isinstance(exc, Failed) and exc.note is not None:  # 種類の値で読めるように、止まりの記録にも残す（#5875）
        stops.write(job.folder, [job.number], exc.note, reason)
    job.save(status=STOPPED, reason=reason)
    job.say(f"止まった（{job.data.get('step')}）: {reason}")  # 読めない記録は工程を持たないことがある


def _check_halt(job: Job) -> None:
    """外から止める求め（`ndf run --stop`）があれば `Halted` を上げる。"""
    if halt.requested(job.folder, job.number):
        raise Halted()


def _keep_lock(job: Job) -> None:
    """ロックの期限を延ばす。別のマシンに取り直されていれば、新しい工程を始めずに止まる。"""
    if job.held is not None and not job.held.keep():
        job.held = None
        raise Failed(f"#{job.number} のロックを別のマシンが取り直した（期限が切れていた）。そのマシンが続きを流す")


def _check_version(job: Job, watch: bool) -> None:
    """`watch` なら、今有効な NDF の導入が動いているコードより新しいかを読み、新しければ `Relaunch` を上げる。"""
    found = upgrade.installed_newer(job.main) if watch else None
    if found is not None:
        raise Relaunch(found)


def _switch(job: Job) -> dict[str, Any]:
    """見直しの工程が記録の `switch` に残した新しいモード（`mode` と理由）へ移り、組み立て直した工程の定義を返す。

    切り替えは、元のモード（`from`）と見直した工程（`after`）・時刻を添えて記録の `mode_switches` へ足す。"""
    to, before = job.data["switch"], job.data["mode"]
    mode = procedures.of_record(to["mode"])
    job.save(
        mode=mode,
        mode_reason=f"途中で見直した: {to['reason']}",
        mode_switches=[*job.data["mode_switches"], {**to, "from": before, "after": job.data["step"], "at": now()}],
        switch=None,
    )
    job.say(f"モードを見直した: {procedures.mode_text(before)} → {procedures.mode_text(mode)}（{to['reason']}）")
    return procedures.workflow_of(mode)


def _detour(job: Job, workflow: Mapping[str, Any], done: str) -> list[str]:
    """見直しの工程 `done` より前にあり、後から必要になってまだ通っていない工程（工程の `catch_up`。承認とレビュー）。"""
    passed = {t["step"] for t in job.data["times"] if t["ok"]}
    earlier = workflow["order"][: workflow["order"].index(done)]
    return [s["id"] for s in workflow["steps"] if s.get("catch_up") and s["id"] in earlier and s["id"] not in passed]


def _next_workflow(job: Job, workflow: Mapping[str, Any], done: str) -> Optional[Mapping[str, Any]]:
    """工程 `done` の後に進む工程を記録に残し、続きを進める工程の定義を返す。最後の工程を終えたら記録を終わりにして None。

    見直しの工程が記録の `switch` を残していれば、組み立て直した工程の定義を返す（`_switch`）。補う工程（`_detour`）があれば先に
    流し、元の続きの工程と一緒に記録の `detour` に残す。"""
    if job.data.get("switch"):
        workflow = _switch(job)
        after = procedures.step_after(workflow, done)
        detour = [*_detour(job, workflow, done), *([after] if after else [])]
    else:
        detour = job.data.get("detour") or [procedures.step_after(workflow, done)]
    if detour[0] is None:
        job.save(status=DONE)
        job.say(f"終わった: PR #{job.data['pr']} をマージした")
        return None
    job.save(step=detour[0], detour=detour[1:])
    return workflow


def _walk(job: Job, workflow: Mapping[str, Any], actions: Mapping[str, Action]) -> None:
    job.save(status=RUNNING, reason=None, relaunch=None, step=job.data.get("step") or workflow["steps"][0]["id"])
    used = {"repair": 0, "conflict": 0}  # 直した回数と、衝突を解いた回数
    watch = durable_calls.patched(PATCH)  # 確かめを入れる前の形で記録した実行の回復では偽
    while True:
        _check_halt(job)
        _keep_lock(job)
        _check_version(job, watch)
        steps = {s["id"]: s for s in workflow["steps"]}
        step = steps[job.data["step"]]
        job.say(step["label"])
        try:
            _step(job, step["id"], lambda: actions[step["run"]](job, step, None))
        except Rejected as rejected:
            if "reject" not in step:
                raise Failed(str(rejected)) from rejected
            job.say(f"{rejected} → {steps[step['reject']]['label']}")
            job.save(step=step["reject"], feedback=rejected.reason, detour=None)
            continue
        except Unapproved as stale:
            if "approve" not in step:
                raise Failed(str(stale)) from stale
            job.say(f"{stale} → {steps[step['approve']]['label']}")
            job.save(step=step["approve"], detour=None)
            continue
        except Failed as failed:
            _repair(job, workflow, actions, step, failed, used)
            continue
        following = _next_workflow(job, workflow, step["id"])
        if following is None:
            return
        workflow = following


def _repair(
    job: Job, workflow: Mapping[str, Any], actions: Mapping[str, Action], step: Mapping[str, Any], failed: Failed, used: dict[str, int]
) -> None:
    """失敗した工程 `step` を直す工程で直し、記録の工程を直した後の工程にする。直せない・上限なら失敗を上げる。

    `used` は直した回数と衝突を解いた回数で、ここで数える。"""
    kind = "conflict" if isinstance(failed, Conflict) and "conflict" in step else "repair"
    _check_halt(job)  # 止める求めで子が止まった失敗を直しに回さない
    if failed.log is None or kind not in step:
        raise failed
    limit = workflow["conflicts" if kind == "conflict" else "repairs"]
    if used[kind] >= limit:
        raise Failed(f"{used[kind]} 回直しても通らない: {failed.reason}") from failed
    used[kind] += 1
    job.save(**{f"{kind}s": job.data[f"{kind}s"] + 1})  # 直した回数（repairs）と解いた衝突の回数（conflicts）
    repair = workflow["repair"][step[kind]]
    job.say(f"{failed.reason} → {repair['label']}（{used[kind]}/{limit} 回目）")
    log = failed.log
    _step(job, step[kind], lambda: actions[repair["run"]](job, repair, log))
    job.save(step=repair["then"], detour=None)
