"""殻: 最終ゲート（PR の head へ送り、CI の全体テストを待ち、落ちたら対象範囲の中だけで直す）。

1. 作業ディレクトリを origin の先頭へ合わせて送る（`worktree.sync_worktree`。衝突したら `base_conflict` で止める）
2. CI を待つ前に PR がベースブランチと衝突していないかを見る。衝突していれば CI は始まらないので待たずに
   `base_conflict` で止める（#2680。`final_gate_decide.before_ci_wait`）。GitHub がまだ計算中なら間を置いて読み直す
3. 必須のチェックを待つ。テストが落ちたら最後の修正担当を起動し、直しのコミットがリファクタリング計画の対象範囲の
   外を変えていればマージせずに戻し、落ちたテストと範囲外のファイルを記録して `refused` で止める（#3038）
4. 検査（テスト以外）の落ち・待ちの上限は、そのまま停止理由にする

修正が必要だと判定した直後に修正担当を起動できるかを確かめ、できなければ何も変えずに `precondition` で止める（#5335）。
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Optional

from ndf.adapters import ci, git, github
from ndf.contracts import limits
from ndf.core.converge import worktree
from ndf.domains.crossrefactor import final_gate_decide, workspace
from ndf.testing import means

CI_WAIT_POLICY = "test-run.ci-wait"
CHECK_WAIT_POLICY = "test-triage.check-wait"
# GitHub が衝突をまだ計算しているときに読み直す回数
RECHECK_READS = 3
# 周ごとに CI を待つ前に標準エラーへ出す 1 行（#4716）
_WAITING = "最終ゲート: PR #{pr} の HEAD {sha} の CI を待つ（{round} 周目）"


class GateStopped(Exception):
    """最終ゲートが止まった。`kind` は停止理由の種類、`record` は最終ゲートの記録（`status` は常に `kind`）。"""

    def __init__(self, kind: str, detail: str, record: Optional[dict[str, Any]] = None) -> None:
        super().__init__(detail)
        self.kind = kind
        self.detail = detail
        # 記録を渡さない停止でも、再開が読む `status` を欠かさない（#5335）
        self.record: dict[str, Any] = dict(record) if record is not None else {}
        self.record["status"] = kind


# 最後の修正担当を起動できるかを確かめる（起動できなければ理由の文を返す）
FixerCheck = Callable[[], Optional[str]]


@dataclass(frozen=True)
class GateConfig:
    pr: int
    branch: str
    required: tuple[str, ...]
    tests: tuple[str, ...]
    target_scope: tuple[str, ...]
    max_fix: int
    # 直しが必要になった時点で呼ぶ
    ready: FixerCheck = lambda: None


# 最後の修正担当を起動する（落ちたテストを渡し、結果を出したかを返す）
FixLauncher = Callable[[Sequence[str], int], bool]


def require_fixer(check: FixerCheck, record: dict[str, Any]) -> None:
    """修正担当を起動できなければ `precondition` で止める。直しの準備（作業場所の変更）より前に呼ぶ。"""
    blocked = check()
    if blocked is not None:
        raise GateStopped("precondition", blocked, record)


def send(g: git.Git, branch: str) -> str:
    """リモート名のリモートの先頭へ合わせて送り、送った head を返す。"""
    remote = g.remote()  # 同期と送信で 1 回だけ求める
    workspace.drop_untracked_results(g)
    synced = worktree.sync_worktree(g, branch, remote)
    if synced.conflicts:
        raise GateStopped("base_conflict", worktree.conflict_detail(synced))
    done = g.attempt("push", "-q", "--", remote, f"HEAD:refs/heads/{branch}")
    if done.returncode != 0:
        raise GateStopped("push_rejected", f"PR のブランチ {branch} へ送れない: {done.stderr.strip()}")
    return g.rev_parse("HEAD")


def _mergeable(pull: github.Pull) -> str:
    """REST の `mergeable_state`（小文字）から `before_ci_wait` へ渡す `mergeable` を求める。"""
    return "UNKNOWN" if pull.merge_state in ("unknown", "") else "MERGEABLE"


def ensure_mergeable(hub: github.GitHub, pr: int, sleep: Callable[[float], None]) -> None:
    """PR がベースブランチと衝突していれば `base_conflict` で止める（#2680）。"""
    interval = float(limits.policy(CHECK_WAIT_POLICY).interval)
    for _ in range(RECHECK_READS):
        pull = hub.pull(pr)
        verdict = final_gate_decide.before_ci_wait(_mergeable(pull), pull.merge_state)
        if verdict.kind == "conflict":
            raise GateStopped("base_conflict", verdict.detail)
        if verdict.kind == "wait":
            return
        sleep(interval)


def wait_ci(hub: github.GitHub, sha: str, cfg: GateConfig) -> ci.WatchResult:
    watch = ci.Watch(ci.watch_head(hub, sha, list(cfg.required), list(cfg.tests)), limits.seconds(CI_WAIT_POLICY))
    return watch.run()


def changed_by_commit(g: git.Git, before: str) -> dict[str, list[str]]:
    """`before` から HEAD までのコミット（古い順）→ 変えたファイル。"""
    out: dict[str, list[str]] = {}
    for sha in g.run("rev-list", "--reverse", f"{before}..HEAD").split():
        out[sha] = [p for p in g.run("diff-tree", "--no-commit-id", "--name-only", "-r", "-z", sha).split("\0") if p]
    return out


def check_fix(
    g: git.Git,
    before: str,
    failed: Sequence[str],
    scope: Sequence[str],
    excluded: Optional[Callable[[str], bool]] = None,
    before_undo: Optional[Callable[[], None]] = None,
) -> None:
    """最後の修正の直しを確かめる。範囲外を変えていれば `before` へ戻して `refused` で止める（#3038）。

    `excluded` が真のファイル（手元の経路のテストの定義のファイル。#4566）は、範囲の中でも範囲の外として扱う。
    `before_undo` は戻すと決まった後・戻す前にだけ呼ぶ（戻すと失うものがあれば、そこで止める。#4566）。
    """
    verdict = final_gate_decide.verify_final_fix(changed_by_commit(g, before), scope, excluded)
    if verdict.ok:
        return
    if before_undo is not None:
        before_undo()
    g.run("reset", "-q", "--hard", before)
    record = {"status": "refused", "outside_failures": verdict.record(failed)}
    raise GateStopped("refused", str(verdict.cause()["detail"]), record)


def _failed_tests(hub: github.GitHub, watched: ci.WatchResult, source: ci.FailedTestSource) -> list[str]:
    """落ちたテストの node id を `ndf ci watch` と同じ組み立てで得る。読めなければ空（落ちたチェックの名前で直しを頼む）。"""
    return ci.failed_tests_of(hub, watched.reading.failed_tests, source).nodes


@dataclass(frozen=True)
class CiPort:
    """CI との接続: 必須のチェックの待ちと、落ちたテストの node id の取得（テストで差し替える）。"""

    wait: Callable[[github.GitHub, str, GateConfig], ci.WatchResult] = wait_ci
    failed_tests: Callable[[github.GitHub, ci.WatchResult, ci.FailedTestSource], list[str]] = _failed_tests


def fix_or_undo(g: git.Git, before: str, fix: Callable[[], bool], record: dict[str, Any]) -> None:
    """最後の修正担当を起動する。結果を出さずに終わるか途中で止まれば、検査していない変更を `before` へ戻す。

    戻さないと、同じコマンドの再開の送信が範囲外の変更を検査せずに PR へ送る。
    """
    done = False
    try:
        done = fix()
    finally:
        if not done:
            g.run("reset", "-q", "--hard", before)
    if not done:
        raise GateStopped("work_stopped", "最後の修正担当が結果を出さずに終わった（変更は起動の前へ戻した）", record)


def _names(checks: Sequence[ci.Check]) -> list[str]:
    return [c.name for c in checks]


# 最終ゲートの記録の `means`（必須のチェックの経路。手元の経路は `local_gate`）
MEANS = means.Kind.REQUIRED_CHECKS.value


def _record(status: str, round_no: int, sha: str) -> dict[str, Any]:
    """最終ゲートの記録（状態・回った回数・送った head）。"""
    return {"status": status, "rounds": round_no, "head": sha}


def run_gate(
    g: git.Git,
    hub: github.GitHub,
    cfg: GateConfig,
    fix: FixLauncher,
    sleep: Callable[[float], None],
    ci_port: Optional[CiPort] = None,
) -> dict[str, Any]:
    """最終ゲートを回し、通れば記録（`status` が `passed`・`rounds`）を返す。止まれば `GateStopped`。"""
    port = ci_port if ci_port is not None else CiPort()
    for round_no in range(cfg.max_fix + 1):  # noqa: NDF201 上限: 最終ゲートの周は cfg.max_fix + 1 回まで
        sha = send(g, cfg.branch)
        # 待ちの途中でステップの上限に打ち切られても、何を待っていたかがログに残るように、待つ前に出す（#4716）
        print(_WAITING.format(pr=cfg.pr, sha=sha, round=round_no + 1), file=sys.stderr, flush=True)
        ensure_mergeable(hub, cfg.pr, sleep)
        watched = port.wait(hub, sha, cfg)
        kind = watched.cause(cfg.tests)
        if kind is None:
            # 確かめたのは指定したチェックが通ったことまで（テストを含むかは NDF には分からない。#4566）
            return {**_record("passed", round_no, sha), "means": MEANS, "checks": list(cfg.required)}
        if kind != "test_failed" or round_no == cfg.max_fix:
            raise GateStopped(kind, f"最終ゲートの CI が通らない（{watched.reading.verdict}）", _record(kind, round_no, sha))
        require_fixer(cfg.ready, _record("precondition", round_no, sha))
        source = ci.FailedTestSource.from_work(g.workdir())
        nodes = port.failed_tests(hub, watched, source)
        failed = nodes if nodes else _names(watched.reading.failed_tests)
        workspace.reset_results(g, coding=True)
        before = g.rev_parse("HEAD")
        fix_or_undo(g, before, lambda: fix(failed, round_no + 1), _record("work_stopped", round_no, sha))
        check_fix(g, before, failed, cfg.target_scope)
    raise AssertionError("最終ゲートの回数の上限の後に戻った")
