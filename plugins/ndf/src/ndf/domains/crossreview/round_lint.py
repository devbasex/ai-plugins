"""ラウンドの静的解析: マージ先の設定の suite を作業場所で実行し、結果を判定して記録する（#5304 の決定 9・不変条件 I3）。

- エントリポイントは `check` だけ。`local_ok`（フォークでなく書き込みの権限のある作者の PR か）が偽なら suite を起動せず `untrusted` を返す
- 設定（`test.suites` の `kind: lint`・`test.lint_*`）はマージ先のコミットから読み、作業場所の設定は読まない
- 実行は `lint.run_tracked`（`ndf route lint` と同じ手順）。前の回の組の回収・実行ディレクトリの割り当て・追跡を共有する
- 結果は止める suite だけで `passed`・`failed`・`not_run` に分ける。止めない suite（`test.lint_advisory_suites`）の落ちは数えない
- 全部通った回は、push の前の静的解析（`ndf route lint`）と同じ形の結果と合格の記録を書き、後段の `lint-reviewed` が省けるようにする

`round_tests` を import し、`round_tests` は import しない（静的解析は呼び出しの関数として受け取る）。
"""

from __future__ import annotations

import hashlib
import json
import os
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional, Protocol

from ndf.adapters import git
from ndf.core.route import lint
from ndf.domains.crossreview import round_tests
from ndf.testing import scoped, slots

PASSED, NONE, FAILED, NOT_RUN = "passed", "none", "failed", "not_run"
UNTRUSTED = round_tests.UNTRUSTED


class _Config(Protocol):
    worktree: Path


class LintRun(Protocol):
    """静的解析が読む 1 回の起動の値。`log_dir` は出力と合格の記録の保存先、`record_pass` が偽なら合格の記録を書かない。"""

    cfg: _Config
    log_dir: Path
    record_pass: bool
    runner: lint.Runner
    clock: Callable[[], float]
    env_allow: Sequence[str]


class Approved(NamedTuple):
    """マージ先から読んだ静的解析の設定: suite（設定の順）・止めない suite と上限・設定の suite の記述（重さの判定に渡す）。"""

    suites: tuple[scoped.LintSuite, ...]
    bounds: lint.LintBounds
    declared: tuple[Mapping[str, object], ...] = ()


class Judged(NamedTuple):
    """`judge` の結果。`failed` は落ちた止める suite。"""

    status: str
    failed: tuple[lint.Ran, ...] = ()


class Checked(NamedTuple):
    """`check` の結果。`ran` は打った suite の結果（`passed`・`failed` のとき）。"""

    status: str
    ran: tuple[lint.Ran, ...] = ()


class LintNotRun(Exception):
    """止める suite を最後まで実行できなかった。`cause` は結果 JSON の原因の種類、`ran` は終えた suite の結果。"""

    def __init__(self, cause: str, detail: str, ran: Sequence[lint.Ran] = ()):
        self.cause, self.detail, self.ran = cause, detail, tuple(ran)
        super().__init__(detail)


class Budget:
    """1 ラウンドの静的解析に使った時間の合計。残りは `lint.step_budget()` から合計を引いた値（修正担当と関連テストの時間は数えない）。"""

    def __init__(self) -> None:
        self.used = 0.0

    def left(self) -> float:
        return max(0.0, lint.step_budget() - self.used)

    def spend(self, seconds: float) -> None:
        self.used += max(0.0, seconds)


def approved_suites(g: git.Git, base: str) -> Approved:
    """マージ先のコミットの設定を読む。読めなければ `DriveStopped("precondition")`。"""
    test = round_tests.approved_test(g, base)
    raw = test.get("suites")
    declared = tuple(s for s in raw if isinstance(s, Mapping)) if isinstance(raw, list) else ()
    return Approved(tuple(scoped.lint_suites(test)), lint.LintBounds.of({"test": test}), declared)


def settings_digest(a: Approved) -> str:
    """suite の名前とコマンドの組と上限、止めない suite の名前の集合の sha256。"""
    body = [[[s.name, s.command] for s in a.suites], a.bounds.timeout, sorted(a.bounds.advisory)]
    return hashlib.sha256(json.dumps(body, ensure_ascii=False).encode("utf-8")).hexdigest()


def judge(ran: Sequence[lint.Ran], a: Approved) -> Judged:
    """止める suite の結果を `passed`・`failed`・`not_run` に分ける（純粋）。落ちと未実行が混ざれば `not_run`。"""
    seen = {r.suite: r for r in ran}
    hard = [s.name for s in a.suites if s.name not in a.bounds.advisory]
    failed: list[lint.Ran] = []
    for name in hard:
        r = seen.get(name)
        if r is None or r.timed_out or r.unretried or r.skipped:
            return Judged(NOT_RUN)
        if not r.passed:
            failed.append(r)
    return Judged(FAILED, tuple(failed)) if failed else Judged(PASSED)


def _log_tail(path: Optional[str]) -> str:
    if not path:
        return ""
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:  # noqa: NDF401 ファイル: 出力を読めなければ、出力なしで渡す
        return ""
    return "\n".join(lines[-round_tests.OUTPUT_TAIL :])


def as_executed(ran: Sequence[lint.Ran], head: str) -> list[round_tests.Executed]:
    """落ちた止める suite を、出力の末尾つきでテストの失敗と同じ形にする。出力は認証情報を伏せたログから読む。"""
    return [
        round_tests.Executed(
            lint.shown(r.suite), lint.shown(r.command), (), head, r.exit_code, False, False, lint.shown(_log_tail(r.log)), True
        )
        for r in ran
        if not r.advisory and not r.passed and not r.skipped and not r.timed_out
    ]


def lint_record(status: str, head: str, digest: str, ran: Sequence[lint.Ran], attempts: int) -> dict[str, Any]:
    """`rounds[].lint` の記録（純粋）。suite の出力は入れない。"""
    suites = [
        {"suite": lint.shown(r.suite), "position": r.position, "passed": r.passed, "advisory": r.advisory, "code": r.exit_code} for r in ran
    ]
    return {"status": status, "head": head, "settings": digest, "suites": suites, "attempts": attempts}


def run_once(run: LintRun, a: Approved, budget: Budget) -> lint.Tracked:
    """`lint.run_tracked` を 1 回呼ぶ（`check` からだけ呼ぶ）。期限は今の時刻 + `budget.left()`。経過した秒を `budget` へ足す。"""
    cwd = run.cfg.worktree
    env = slots.allowed_env(os.environ, allow=tuple(run.env_allow))
    started = run.clock()
    try:
        hands = lint.Hands(a.declared, run.runner, run.clock, env)
        return lint.run_tracked(run.log_dir, cwd, a.suites, hands, a.bounds, started + budget.left())
    finally:
        budget.spend(run.clock() - started)


def write_pass(run: LintRun, key: lint.Key, ran: Sequence[lint.Ran], run_dir: Path) -> None:
    """すべて通った回に、`ndf route lint` と同じ形の結果（`lint.json`）と合格の記録を書く。書けなければ書かずに続ける。

    実行の後にもう一度木を読み、実行の前のキーの木と同じで未コミットの変更が無いときだけ書く。結果を先に書くのは、
    `lint.passed_before` が記録の指す `lint.json` の `items` を照らし合わせるため。
    """
    if not run.record_pass:
        return
    if lint.tree_state(run.cfg.worktree) != key.tree:
        return
    found = lint.as_lint(lint.verdict(ran, run_dir, key.timeout, sum(r.seconds for r in ran), unrun=[]))
    try:
        (run_dir / lint.RESULT_COPY).write_text(json.dumps(found, ensure_ascii=False) + "\n", encoding="utf-8")
        pending = lint.write_stamp(run.log_dir, key, run_dir, ok=found.get("status") == "ok")
    except OSError:  # noqa: NDF401 ファイル: 記録が無くても、後段が suite をもう一度実行するだけで結果は変わらない
        return
    if pending is not None:
        lint.promote_stamp(pending)


def check(run: LintRun, a: Approved, budget: Budget, local_ok: bool) -> Checked:
    """静的解析の唯一のエントリポイント。`local_ok` が偽なら suite を起動せず `untrusted`。

    真なら、実行の前に作業場所の木を読んで合格のキーを決め、実行して判定する。止める suite を最後まで実行できなければ
    `LintNotRun`。すべて通れば合格の記録を書く。suite が無ければ `none`。
    """
    if not local_ok:
        return Checked(UNTRUSTED)
    if not a.suites:
        return Checked(NONE)
    twice = [n for n, c in Counter(s.name for s in a.suites).items() if c > 1]
    if twice:
        raise LintNotRun("invalid", f"静的解析の suite の名前が重なっている: {', '.join(lint.shown(n) for n in twice)}")
    cwd = run.cfg.worktree
    tree = lint.tree_state(cwd)
    key, _ = lint.current_key(a.suites, a.bounds, tree, lint.stamp_secret(run.log_dir) if tree is not None else None)
    tracked = run_once(run, a, budget)
    if tracked.run_dir is None:
        raise LintNotRun("precondition", tracked.blocked or "前の回の静的解析を止められない")
    judged = judge(tracked.ran, a)
    if judged.status == NOT_RUN:
        raise LintNotRun("check_failed", "止める suite を最後まで実行できなかった（時間切れ・コマンドが無い・期限切れ）", tracked.ran)
    if judged.status == PASSED and key is not None:
        write_pass(run, key, tracked.ran, tracked.run_dir)
    return Checked(judged.status, tracked.ran)
