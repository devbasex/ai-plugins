"""`ndf run` が呼ぶ外の口: AI（`claude -p`）・GitHub・検査のコマンド。テストは `Outside` を差し替える。"""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path
from typing import Any, NamedTuple, Optional, Sequence

from ndf import contracts, process_group
from ndf.adapters import ci, claude, github, github_merge

ANSWER_SCHEMA = "workflow/run/answer.schema.json"
SYSTEM = "あなたは、渡された作業場所の中だけでコードを書く開発者です。頼まれたことだけを行い、決められた JSON で返します。"
# 失敗の記録として AI へ渡す出力の末尾の文字数（失敗 1 件ごと）
TAIL = 12000


class Failed(Exception):
    """工程の失敗。`log` があれば AI に渡して直させる。無ければ、その Issue はここで止まる。"""

    def __init__(self, reason: str, log: Optional[str] = None):
        super().__init__(reason)
        self.reason, self.log = reason, log


class Answer(NamedTuple):
    summary: str
    title: str
    usd: float


class Behind(Exception):
    """PR がマージ先と衝突しているか、マージ先より遅れている。"""


def _sh(argv: Sequence[str], cwd: Path) -> str:
    done = subprocess.run(list(argv), cwd=cwd, capture_output=True, text=True, stdin=subprocess.DEVNULL, check=False)
    if done.returncode != 0:
        raise Failed(f"{' '.join(argv[:3])} が失敗した: {(done.stderr or done.stdout).strip()[-500:]}")
    return done.stdout


class Outside:
    """`main` はメインディレクトリ、`repo` は `<所有者>/<リポジトリ>`、`tools` は AI に許す Tool。"""

    def __init__(self, main: Path, repo: str, tools: str):
        self.main, self.repo, self.tools = main, repo, tools

    def ask(self, prompt: str, worktree: Path, seconds: float) -> Answer:
        """AI を 1 回呼ぶ。進められないと返したら `Failed`。"""
        schema = dict(contracts.load_schema(ANSWER_SCHEMA))
        call = claude.ClaudeCall(system=SYSTEM, permission=claude.Permission.TOOLS, tools=self.tools, json_schema=schema)
        # 同じプロセスの組で起動し、ndf run を Ctrl+C で止めたら AI も止まるようにする
        options = claude.LaunchOptions(new_group=False)
        reply = claude.call_claude(claude.claude_args(call, cwd=worktree), prompt, seconds, worktree, options)
        if not reply.ok:
            raise Failed(f"AI の呼び出しに失敗した: {reply.error}")
        if contracts.schema_errors(reply.answer, ANSWER_SCHEMA):
            raise Failed(f"AI の回答が決まった形でない: {reply.raw[-500:]}")
        if reply.answer["blocked"]:
            raise Failed(f"AI が進められないと返した: {reply.answer['blocked']}")
        return Answer(reply.answer["summary"], reply.answer["pr_title"], reply.cost)

    def command(self, command: str, worktree: Path, seconds: float) -> Optional[str]:
        """検査のコマンドを流す。通れば None、落ちれば出力の末尾。"""
        proc = subprocess.Popen(
            command, shell=True, cwd=worktree, text=True, errors="replace", start_new_session=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )  # fmt: skip
        try:
            out, _ = proc.communicate(timeout=seconds)
        except subprocess.TimeoutExpired:
            process_group.stop_group(proc)
            return f"{seconds:g} 秒で終わらない"
        except BaseException:
            process_group.stop_group(proc)
            raise
        return None if proc.returncode == 0 else f"終了コード {proc.returncode}\n{out[-TAIL:]}"

    def issue(self, number: int) -> dict[str, Any]:
        """Issue の `title`・`body`・`state`。"""
        return json.loads(_sh(["gh", "issue", "view", str(number), "--repo", self.repo, "--json", "title,body,state"], self.main))

    def close_issue(self, number: int) -> None:
        if self.issue(number)["state"] == "OPEN":
            _sh(["gh", "issue", "close", str(number), "--repo", self.repo], self.main)

    def create_pr(self, branch: str, base: str, title: str, body: str) -> int:
        """PR の番号。ブランチの開いた PR があれば、作らずにその番号を返す。"""
        to = ["--repo", self.repo, "--head", branch]
        found = json.loads(_sh(["gh", "pr", "list", *to, "--json", "number"], self.main))
        if found:
            return int(found[0]["number"])
        url = _sh(["gh", "pr", "create", *to, "--base", base, "--title", title, "--body", body], self.main)
        return int(url.strip().rpartition("/")[2])

    def merge(self, pr: int, checks: Sequence[str], seconds: float, interval: float) -> None:
        """必須のチェックを待ってマージし、merge queue ならマージされるまで待つ。先にマージ先を作業場所へマージする必要があれば `Behind`。"""
        hub = github.GitHub(self.repo, github.client())
        pull = hub.pull(pr)
        if pull.merged:
            return
        if not hub.in_merge_queue(pr):
            self._await_checks(hub, pull, checks, seconds)
            outcome = hub.merge(pr, expect_head=pull.head_sha)
            if outcome.behind or outcome.kind == "base_conflict":
                raise Behind(outcome.detail)
            if not outcome.merged and outcome.kind != github_merge.MERGE_QUEUE_PENDING:
                raise Failed(f"#{pr} をマージできない: {outcome.detail}")
        self._await_queue(hub, pr, seconds, interval)

    def _await_checks(self, hub: github.GitHub, pull: github.Pull, checks: Sequence[str], seconds: float) -> None:
        def on_round(reading: ci.Reading, elapsed: float) -> None:
            if hub.pull(pull.number).mergeable is False:  # 衝突した PR では CI が始まらない
                raise Behind(f"#{pull.number} がマージ先と衝突している")

        if not checks:
            return
        reading = ci.Watch(ci.watch_head(hub, pull.head_sha, list(checks), []), seconds, on_round=on_round).run().reading
        failed = [*reading.failed_tests, *reading.failed_other]
        if failed:
            logs = [f"## {c.name}: {c.conclusion}\n{self._log_of('--job', str(c.job)) if c.job else ''}" for c in failed]
            raise Failed(f"#{pull.number} の CI が {len(failed)} 件落ちた", "\n\n".join(logs))
        if reading.verdict != ci.Verdict.PASSED:
            raise Failed(f"#{pull.number} の CI が終わらない: {', '.join([*reading.running, *reading.queued, *reading.missing])}")

    def _await_queue(self, hub: github.GitHub, pr: int, seconds: float, interval: float) -> None:
        """PR がマージされるまで待つ。merge queue から外されたら `Failed`。"""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            waiting = hub.in_merge_queue(pr)  # PR より先に読む（間にマージされても、外れたと読み違えない）
            if hub.pull(pr).merged:
                return
            if not waiting:
                raise Failed(f"#{pr} が merge queue から外れた", self._queue_log(pr))
            time.sleep(interval)
        raise Failed(f"#{pr} が merge queue で {seconds:g} 秒のうちにマージされない")

    def _log_of(self, *which: str) -> str:
        got = subprocess.run(
            ["gh", "run", "view", "--repo", self.repo, *which, "--log-failed"], cwd=self.main, capture_output=True, text=True, check=False
        )
        return (got.stdout or got.stderr)[-TAIL:]

    def _queue_log(self, pr: int) -> str:
        """merge queue の CI のうち、この PR の落ちた実行のログ。"""
        fields = ["--event", "merge_group", "--status", "failure", "--limit", "30", "--json", "url,headBranch"]
        runs = json.loads(_sh(["gh", "run", "list", "--repo", self.repo, *fields], self.main))
        logs = [self._log_of(r["url"].rpartition("/")[2]) for r in runs if f"/pr-{pr}-" in r["headBranch"]]
        return "\n\n".join([f"merge queue の CI の後に #{pr} が外れた", *logs[:3]])
