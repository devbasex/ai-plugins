"""モードを決めて工程の定義を読み、1 つの Issue を最後まで進める。

始めにモードを決める工程（`mode`）でモードを記録の `mode` に残し、その名前の定義を読む。決めたモードは再実行でも決め直さない。
工程の並び・直す工程・回数（直す失敗と衝突で別々）はデータ（`contracts/workflow/run/<名前>.json`）が持ち、ここは読んで進めるだけにする。
次に行う工程は記録（`.ndf/run/<番号>.json` の `step`）に残すので、もう一度実行すると終わった工程を飛ばして続きから進む。
工程（直す工程も）を行うたびに、始まりと終わりの時刻（UTC の ISO 8601）・通ったかを記録の `times` へ足し、直した回数を `repairs` へ数える（`ndf run --report` が集計する）。
"""

from __future__ import annotations

import json
import os
import sys
from contextlib import contextmanager
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from ndf import contracts
from ndf.domains.run.outside import Conflict, Failed, Outside

DONE, STOPPED, RUNNING = "done", "stopped", "running"
Action = Callable[["Job", Mapping[str, Any], Optional[str]], None]


def load(name: str) -> dict[str, Any]:
    return contracts.load_json(f"workflow/run/{name}.json")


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


def read(path: Path, number: int) -> dict[str, Any]:
    """記録のファイルを読む。無ければ新しい記録。時刻・直した回数・レビューの回数を持たない前の記録には、空の値を足す。"""
    fresh: dict[str, Any] = {"issue": number, "usd": 0.0, "times": [], "repairs": 0, "reviews": 0, "review_fixes": 0}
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
        except Failed as failed:
            kind = "conflict" if isinstance(failed, Conflict) and "conflict" in step else "repair"
            if failed.log is None or kind not in step:
                raise
            limit = workflow["conflicts" if kind == "conflict" else "repairs"]
            if used[kind] >= limit:
                raise Failed(f"{used[kind]} 回直しても通らない: {failed.reason}") from failed
            used[kind] += 1
            if kind == "repair":
                job.save(repairs=job.data["repairs"] + 1)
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
