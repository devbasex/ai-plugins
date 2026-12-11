"""`ndf lanes keep` のテストが使う偽の子と、`keep.Ports` の偽（#4304・#5550）。時間も子のプロセスも本物を使わない。"""

from __future__ import annotations

import json
import os
from pathlib import Path

from ndf.progress.plan import keep, keep_decide

PLAN = "p6"
WORKFLOW = keep.plan_run.workflow_id(PLAN, 2)


class _Child:
    """終わる時を決めた子の偽。`script` の値を 1 回の `poll` ごとに順に返し、終わったら出力（結果 JSON）を書く。"""

    pid = 7

    def __init__(self, polls, output=""):
        self.polls, self.output, self.stopped = list(polls), output, []

    def poll(self):
        return self.polls.pop(0) if len(self.polls) > 1 else self.polls[0]

    def terminate(self):
        self.stopped.append("term")

    def kill(self):
        self.stopped.append("kill")

    def wait(self, timeout=None):
        self.stopped.append(("wait", timeout))
        return 0


def _done(outcome):
    return json.dumps({"summary": "終わり", "metrics": {"outcome": outcome}}) + "\n"


class _Kit:
    """`keep.Ports` の偽。起動する子を順に渡し、睡眠・知らせ・置き換えを記録する。"""

    def __init__(self, tmp_path, children, installed=None, probes=()):
        self.children, self.sleeps, self.downs, self.replaced, self.probed = list(children), [], [], [], []
        self.reasons = []
        self.entry = installed or tmp_path / "own" / "bin" / "ndf"
        self.probes = list(probes)
        self.told, self.told_seq = False, 3
        # 知らせを開く書き込みの偽の動き（先頭から 1 回ずつ使う）。"busy" は `StoreBusy`、数は「start が先だった」ときの番号。呼ばれた引数も残す
        self.open_script, self.open_args = [], []
        # 実行記録で状態が `ERROR` の実行の ID（`Ports.failed_among` が絞って返す）。None なら記録を読めない
        self.failed = [keep.plan_run.workflow_id("p6")]
        # 読むたびに先頭から使う `failed` の値（空なら `failed` を使う）。読み直しで読めるようになる記録を作る
        self.reads = []
        # 開き直した知らせ（閉じたキー・本文・理由）。`still_open` が偽なら `start` が閉じた後として開き直さない
        self.replaced_downs, self.still_open = [], True
        # 知らせ直しの書き込みのうち、計画の DB の混雑（`StoreBusy`）で断る回数と、実行記録を照会した回数
        self.busy_writes, self.queries = 0, 0
        # この回数だけ照会した後に `start` が知らせを閉じる（None なら閉じない）
        self.close_after_queries = None
        self.clock_now = 0.0

    def _failed_among(self, where, plan, ids):
        self.queries += 1
        if self.queries == self.close_after_queries:
            self.still_open = False
        failed = self.reads.pop(0) if self.reads else self.failed
        return None if failed is None else [i for i in ids if i in failed]

    def _open(self, where, plan, body, reason, check=None):
        self.open_args.append((check.workflow, check.rerun, check.since) if check else (None, False, None))
        step = self.open_script.pop(0) if self.open_script else None
        if step == "busy":
            raise keep.store.StoreBusy("混雑")
        if isinstance(step, int):
            return step
        self.downs.append(body)
        self.reasons.append(reason)
        return f"r{len(self.downs)}"

    def _replace(self, where, plan, key, body, reason):
        if self.busy_writes:
            self.busy_writes -= 1
            raise keep.store.StoreBusy("混雑")
        if self.still_open:
            self.replaced_downs.append((key, body, reason))
        return self.still_open

    def ports(self):
        def spawn(argv, cwd, log):
            # 見守りプロセスの子は常に --instructed 付き（指示は start だけが書く）
            assert argv[1:] == ["lanes", "run", "p6", "--instructed"]
            child = self.children.pop(0)
            log.write(child.output.encode())
            return child

        def probe(entry, plan, cwd):
            self.probed.append(entry)
            return self.probes.pop(0)

        return keep.Ports(
            installed=lambda cwd: self.entry,
            own_entry=lambda: Path("/own/bin/ndf"),
            spawn=spawn,
            probe=probe,
            open_run_down=self._open,
            replace_run_down=self._replace,
            run_down_open=lambda where, plan, key: self.still_open,
            run_down_told=lambda where, plan: (self.told, self.told_seq),
            failed_among=self._failed_among,
            replace=lambda entry, argv: self.replaced.append((entry, argv, os.get_inheritable(int(argv[-1])))),
            sleep=self.sleeps.append,
            clock=lambda: self.clock_now,
            poll=lambda: 60.0,
        )


def _stopped(kind, failure=None, summary="止まった"):
    metrics = {"failure": failure} if failure is not None else {}
    return json.dumps({"summary": summary, "cause": {"kind": kind}, "metrics": metrics}) + "\n"


def _failure(step="launch_lane", error_type="AttributeError", workflow=WORKFLOW, rerun=False, **extra):
    return {
        "workflow": workflow,
        "step": step,
        "error": {"type": error_type, "summary": keep_decide.causes.row("store_busy").meaning},
        "rerun": rerun,
        **extra,
    }
