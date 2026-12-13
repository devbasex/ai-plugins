"""モードを決めて工程の定義を読み、1 つの Issue を最後まで進める。

始めにモードを決める工程（`mode`）でモードを記録の `mode` に残し、その名前の定義を読む。決めたモードは再実行でも決め直さない。
工程の並び・直す工程・回数（直す失敗と衝突で別々）はデータ（`contracts/workflow/run/<名前>.json`）が持ち、ここは読んで進めるだけにする。
次に行う工程は記録（`.ndf/run/<番号>.json` の `step`）に残すので、もう一度実行すると終わった工程を飛ばして続きから進む。
工程（直す工程も）を行うたびに、始まりと終わりの時刻（UTC の ISO 8601）・通ったかを記録の `times` へ足し、直した回数を `repairs` へ数える（`ndf run --report` が集計する）。
進めるプロセスの番号・開始時刻・ホスト名を記録の `pid`・`pid_start`・`host` に残し、`ndf run --status` が落ちたプロセスの記録を見分ける。
解いた衝突の回数は `conflicts` へ数え、マージの順番（`order`）が読む。
承認の工程は、回答が無ければ `Waiting` を上げ、記録を `waiting` にして止まる（何を承認するかと読む材料は記録の `approval`）。
回答（`answer`）は記録の `approvals` に残し、承認なら次の工程へ、却下なら工程の `reject` の工程へ理由（記録の `feedback`）を持って戻る。
工程が `Unapproved`（承認した先頭とマージする先頭が違う）を上げたら、工程の `approve` の承認の工程へ戻り、もう一度承認を求める（#5851）。
"""

from __future__ import annotations

import json
import os
import socket
import sys
from contextlib import contextmanager
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from ndf import contracts
from ndf.domains.relay import account_registry
from ndf.domains.run.outside import Conflict, Failed, Outside

# 止まった結果の文で承認の打ち方を示すときに添える。会話の AI がうっかり承認を書かないため（#5851）
ANSWER_HINT = "利用者が回答した後にだけ --approve（却下なら --reject <理由>）を添える"
# 記録の状態と結果の items の result。PARTIAL は結果だけで使い、マージしたが満たしていない受け入れ条件が残り Issue を開いたまま残したもの
DONE, STOPPED, RUNNING, WAITING, PARTIAL = "done", "stopped", "running", "waiting", "partial"
Action = Callable[["Job", Mapping[str, Any], Optional[str]], None]


class Waiting(Exception):
    """承認の工程で回答を待つ。`approval` は何を承認するか（`what`）と読む材料。"""

    def __init__(self, approval: dict[str, Any]):
        super().__init__(f"{approval['what']}の承認を待っている")
        self.approval = approval


class Rejected(Exception):
    """承認の工程で却下された。`reason` は却下の理由。"""

    def __init__(self, reason: str):
        super().__init__(f"却下された: {reason}")
        self.reason = reason


class Unapproved(Exception):
    """承認した先頭と、これからマージする先頭が違う。工程の `approve` の承認の工程へ戻り、もう一度承認を求める。"""


class NotWaiting(ValueError):
    """承認を待っていない Issue へ回答を渡した。"""


def load(name: str) -> dict[str, Any]:
    return contracts.load_json(definition_file(f"{name}.json"))


def definition_file(name: str) -> str:
    """工程の定義と同じフォルダのファイル `name`（定義・指示・回答の形）。"""
    return f"workflow/run/{name}"


@dataclass
class Job:
    """1 つの Issue の作業。`data` は記録のファイルの中身。"""

    number: int
    path: Path
    main: Path
    outside: Outside
    data: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def open(cls, number: int, folder: Path, main: Path, outside: Outside) -> "Job":
        path = folder / f"{number}.json"
        return cls(number, path, main, outside, read(path, number))

    def save(self, **values: Any) -> None:
        self.data.update(values)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, self.path)

    def say(self, text: str) -> None:
        print(f"#{self.number} {text}", file=sys.stderr, flush=True)

    @property
    def tree(self) -> Path:
        """作業場所（`prepare` の工程が記録に残す）。"""
        return Path(self.data["worktree"])

    def charge(self, usd: float, **values: Any) -> None:
        """AI の費用 `usd` を記録の `usd` へ足し、ほかの値と一緒に残す。"""
        self.save(usd=round(self.data["usd"] + usd, 4), **values)

    def prompt(self, step: Mapping[str, Any], **values: Any) -> str:
        """工程の指示（`step` の `prompt`）へ、Issue の番号・題・本文と `values` を差し込む。"""
        issue = self.outside.issue(self.number)
        return contracts.load_text(definition_file(step["prompt"])).format(
            number=self.number, title=issue["title"], body=issue["body"], **values
        )


def answer(job: Job, approved: bool, reason: Optional[str] = None) -> None:
    """承認を待つ Issue へ回答を渡し、記録の `approvals` に残す。次の実行で承認の工程が読む（`answer`）。"""
    if job.data.get("status") != WAITING:
        raise NotWaiting(f"#{job.number} は承認を待っていない（状態: {job.data.get('status') or '未着手'}）")
    given = {"step": job.data["step"], "approved": approved, "reason": reason, "at": now()}
    job.save(answer=given, approvals=[*job.data["approvals"], given])
    job.say(f"{job.data['approval']['what']}を{'承認した' if approved else '却下した'}")


def read(path: Path, number: int) -> dict[str, Any]:
    """記録のファイルを読む。無ければ新しい記録。時刻・直した回数・解いた衝突の回数・レビューの回数・承認の回答を持たない前の記録には、空の値を足す。"""
    fresh: dict[str, Any] = {
        "issue": number,
        "usd": 0.0,
        "times": [],
        "repairs": 0,
        "conflicts": 0,
        "reviews": 0,
        "review_fixes": 0,
        "review_findings": [],
        "approvals": [],
    }
    return {**fresh, **json.loads(path.read_text(encoding="utf-8"))} if path.is_file() else fresh


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@contextmanager
def _clocked(job: Job, step: str) -> Iterator[None]:
    """工程の始まりを記録し、終わり（失敗で抜けたときも）と通ったか（`ok`）を書き足す。"""
    entry: dict[str, Any] = {"step": step, "start": now(), "end": None, "ok": False}
    job.data["times"].append(entry)
    job.save()
    try:
        yield
        entry["ok"] = True
    finally:
        entry["end"] = now()
        job.save()


def run(job: Job, choose: Callable[[Job, Mapping[str, Any]], str], actions: Mapping[str, Action]) -> None:
    """モードが記録に無ければ `choose` で決めて残し、そのモードの定義で最後まで進める。止まったら理由を記録して返る。"""
    if job.data.get("status") == DONE:
        job.say("は終わっている")
        return
    # 別のプロセスが、落ちて進んでいない記録を見分ける（`ndf run --status`）。開始時刻で pid の使い回しと区別する
    job.save(pid=os.getpid(), pid_start=account_registry.proc_start(os.getpid()), host=socket.gethostname())
    if "mode" not in job.data:
        step = load("mode")
        job.save(status=RUNNING, reason=None, step=step["id"])
        try:
            with _clocked(job, step["id"]):
                mode = choose(job, step)
        except Exception as exc:  # noqa: BLE001 外部コマンド: どの失敗でも、止まるのはこの Issue だけにする
            _record_stop(job, exc)
            return
        job.save(mode=mode, step=None)
    drive(job, load(job.data["mode"]), actions)


def drive(job: Job, workflow: Mapping[str, Any], actions: Mapping[str, Action]) -> None:
    """記録の工程から最後まで進める。止まったら理由を記録して返る（例外を上げない）。"""
    if job.data.get("status") == DONE:
        job.say("は終わっている")
        return
    try:
        _walk(job, workflow, actions)
    except Waiting as waiting:
        job.save(status=WAITING, reason=str(waiting), approval=waiting.approval)
        job.say(f"止まった（{job.data['step']}）: {waiting}。{ANSWER_HINT}と、同じコマンドで続きから進む")
    except Exception as exc:  # noqa: BLE001 外部コマンド: どの失敗でも、止まるのはこの Issue だけにする
        _record_stop(job, exc)


def _record_stop(job: Job, exc: Exception) -> None:
    reason = exc.reason if isinstance(exc, Failed) else f"{type(exc).__name__}: {exc}"
    job.save(status=STOPPED, reason=reason)
    job.say(f"止まった（{job.data['step']}）: {reason}")


def _walk(job: Job, workflow: Mapping[str, Any], actions: Mapping[str, Action]) -> None:
    steps = {s["id"]: s for s in workflow["steps"]}
    order = list(steps)
    job.save(status=RUNNING, reason=None, step=job.data.get("step") or order[0])
    used = {"repair": 0, "conflict": 0}  # 直した回数と、衝突を解いた回数
    while True:
        step = steps[job.data["step"]]
        job.say(step["label"])
        try:
            with _clocked(job, step["id"]):
                actions[step["run"]](job, step, None)
        except Rejected as rejected:
            if "reject" not in step:
                raise Failed(str(rejected)) from rejected
            job.say(f"{rejected} → {steps[step['reject']]['label']}")
            job.save(step=step["reject"], feedback=rejected.reason)
            continue
        except Unapproved as stale:
            if "approve" not in step:
                raise Failed(str(stale)) from stale
            job.say(f"{stale} → {steps[step['approve']]['label']}")
            job.save(step=step["approve"])
            continue
        except Failed as failed:
            kind = "conflict" if isinstance(failed, Conflict) and "conflict" in step else "repair"
            if failed.log is None or kind not in step:
                raise
            limit = workflow["conflicts" if kind == "conflict" else "repairs"]
            if used[kind] >= limit:
                raise Failed(f"{used[kind]} 回直しても通らない: {failed.reason}") from failed
            used[kind] += 1
            job.save(**{f"{kind}s": job.data[f"{kind}s"] + 1})  # 直した回数（repairs）と解いた衝突の回数（conflicts）
            repair = workflow["repair"][step[kind]]
            job.say(f"{failed.reason} → {repair['label']}（{used[kind]}/{limit} 回目）")
            with _clocked(job, step[kind]):
                actions[repair["run"]](job, repair, failed.log)
            job.save(step=repair["then"])
            continue
        at = order.index(step["id"]) + 1
        if at == len(order):
            job.save(status=DONE)
            job.say(f"終わった: PR #{job.data['pr']} をマージした")
            return
        job.save(step=order[at])
