"""ラウンドの静的解析: マージ先の設定の suite を作業場所で実行し、結果を判定して記録する（#5304 の決定 9・不変条件 I3）。

- エントリポイントは `check` だけ。`local_ok`（フォークでなく書き込みの権限のある作者の PR か）が偽なら suite を起動せず `untrusted` を返す
- 設定（`test.suites` の `kind: lint`・`test.lint_*`）はマージ先のコミットから読み、作業場所の設定は読まない
- suite へ渡す環境は `ndf route lint` と同じ決め方にする: `slots.allowed_env` で絞り、足す変数はリモートの既定ブランチの
  `test.env_allow`（`lint.default_branch_env_allow`）だけが許す。親の環境をすべて渡すと、人の承認を経ずに実行者の認証情報が
  PR のコードへ渡る。絞り方を変えるかは #5591 で、`ndf route lint` と一緒に決める
- 実行は `lint.run_tracked`（`ndf route lint` と同じ手順）。前の回の組の回収・実行ディレクトリの割り当て・追跡を共有する
- 結果は止める suite だけで `passed`・`failed`・`not_run` に分ける。止めない suite（`test.lint_advisory_suites`）の落ちは数えない
- 全部通った回は、push の前の静的解析（`ndf route lint`）と同じ形の結果と合格の記録を書き、後段の `lint-reviewed` が省けるようにする

`round_tests` を import し、`round_tests` は import しない（静的解析は呼び出しの関数として受け取る）。
"""

from __future__ import annotations

import json
import os
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional, Protocol

from ndf.core.route import lint
from ndf.domains.crossreview import round_tests
from ndf.testing import scoped, slots

PASSED, NONE, FAILED, NOT_RUN = "passed", "none", "failed", "not_run"
UNTRUSTED = round_tests.UNTRUSTED


class _Config(Protocol):
    worktree: Path


class LintRun(Protocol):
    """静的解析が読む 1 回の起動の値。`log_dir` は出力と合格の記録の保存先、`record_pass` が偽なら合格の記録を書かない。

    `lint_env_allow` は子へ渡してよい追加の変数の名前で、`lint.default_branch_env_allow` の値を 1 回の起動で 1 回だけ読んで入れる。
    関連テストの `env_allow`（マージ先の設定）とは読む場所が違うので、欄を分ける。"""

    cfg: _Config
    log_dir: Path
    record_pass: bool
    runner: lint.Runner
    clock: Callable[[], float]
    lint_env_allow: Sequence[str]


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
    """1 ラウンドの静的解析（`check` の全体。合格のキーの準備と結果の保存を含む）に使った時間の合計。残りは `lint.step_budget()` から合計を引いた値（修正担当と関連テストの時間は数えない）。"""

    def __init__(self) -> None:
        self.used = 0.0

    def left(self) -> float:
        return max(0.0, lint.step_budget() - self.used)

    def spend(self, seconds: float) -> None:
        self.used += max(0.0, seconds)


def approved_suites(test: Mapping[str, Any]) -> Approved:
    """マージ先のコミットの `test` のセクション（`round_tests.approved_tests` が 1 回だけ読んだ `test`）から静的解析の設定を取り出す（純粋）。"""
    raw = test.get("suites")
    declared = tuple(s for s in raw if isinstance(s, Mapping)) if isinstance(raw, list) else ()
    return Approved(tuple(scoped.lint_suites(test)), lint.LintBounds.of({"test": test}), declared)


def settings_digest(a: Approved, secret: Optional[bytes]) -> Optional[str]:
    """suite の名前とコマンドの組と上限、止めない suite の名前の集合の HMAC。`secret` は合格の記録と同じキー（`lint.stamp_secret`）。

    コマンドは認証情報を含みうるので、記録を読める人が候補と照らし合わせられるキーの無いハッシュにしない。キーが無ければ None で、
    前の記録と同じ設定とは見なさない。
    """
    if secret is None:
        return None
    body = [[[s.name, s.command] for s in a.suites], a.bounds.timeout, sorted(a.bounds.advisory)]
    return lint.stamp_digest(secret, json.dumps(body, ensure_ascii=False))


def judge(ran: Sequence[lint.Ran], a: Approved) -> Judged:
    """止める suite の結果を `passed`・`failed`・`not_run` に分ける（純粋）。落ちと未実行が混ざれば `not_run`。

    止める suite が無いときも、止めない suite が期限で 1 本も打たれていなければ `not_run`（確かめていない回を合格にしない）。
    """
    seen = {r.suite: r for r in ran}
    hard = [s.name for s in a.suites if s.name not in a.bounds.advisory]
    if not hard and all(r.skipped_by == "budget" for r in ran):
        return Judged(NOT_RUN)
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


def lint_record(status: str, head: str, digest: Optional[str], ran: Sequence[lint.Ran], attempts: int) -> dict[str, Any]:
    """`rounds[].lint` の記録（純粋）。suite の出力は入れない。"""
    suites = [
        {"name": lint.shown(r.suite), "position": r.position, "passed": r.passed, "advisory": r.advisory, "exit": r.exit_code} for r in ran
    ]
    return {"status": status, "head": head, "settings": digest, "suites": suites, "attempts": attempts}


def run_once(run: LintRun, a: Approved, deadline: float) -> lint.Tracked:
    """`lint.run_tracked` を 1 回呼ぶ（`check` からだけ呼ぶ）。`deadline` は `run.clock` の時刻。"""
    env = slots.allowed_env(os.environ, allow=tuple(run.lint_env_allow))
    hands = lint.Hands(a.declared, run.runner, run.clock, env)
    return lint.run_tracked(run.log_dir, run.cfg.worktree, a.suites, hands, a.bounds, deadline)


def _left(run: LintRun, deadline: float) -> float:
    return max(0.0, deadline - run.clock())


def _pass_key(run: LintRun, a: Approved, deadline: float) -> Optional[lint.Key]:
    """実行の前の木の合格のキー。期限までに木を読めなければ None（合格を記録しないだけで、suite は残りの時間で打つ）。

    合格の記録を書かない起動では、Git もキーの準備も起動しないで None。
    """
    if not run.record_pass:
        return None
    tree = lint.tree_state(run.cfg.worktree, within=_left(run, deadline))
    secret = lint.stamp_secret(run.log_dir) if tree is not None else None
    return lint.current_key(a.suites, a.bounds, tree, secret, lint.env_policy(run.lint_env_allow))[0]


def write_pass(run: LintRun, key: lint.Key, ran: Sequence[lint.Ran], run_dir: Path, deadline: float) -> None:
    """すべて通った回に、`ndf route lint` と同じ形の結果（`lint.json`）と合格の記録を書く。書けなければ書かずに続ける。

    実行の後にもう一度木を読み、実行の前のキーの木と同じで未コミットの変更が無いときだけ書く。結果を先に書くのは、
    `lint.passed_before` が記録の指す `lint.json` の `items` を照らし合わせるため。`deadline` までに終わらなければ記録を残さず、
    後段の再実行に任せる。
    """
    if lint.tree_state(run.cfg.worktree, within=_left(run, deadline)) != key.tree:
        return
    found = lint.as_lint(lint.verdict(ran, run_dir, key.timeout, sum(r.seconds for r in ran), unrun=[]))
    try:
        (run_dir / lint.RESULT_COPY).write_text(json.dumps(found, ensure_ascii=False) + "\n", encoding="utf-8")
        pending = lint.write_stamp(run.log_dir, key, run_dir, ok=found.get("status") == "ok")
    except OSError:  # noqa: NDF401 ファイル: 記録が無くても、後段が suite をもう一度実行するだけで結果は変わらない
        return
    if pending is not None:
        lint.promote_stamp(pending, _left(run, deadline))


def check(run: LintRun, a: Approved, budget: Budget, local_ok: bool) -> Checked:
    """静的解析の唯一のエントリポイント。`local_ok` が偽なら suite を起動せず `untrusted`。

    真なら、時間が残っていることを確かめ、実行の前に作業場所の木を読んで合格のキーを決め、実行して判定する。
    使った時間はすべて `budget` に足す。止める suite を最後まで実行できなければ `LintNotRun`。すべて通れば合格の記録を書く。suite が無ければ `none`。
    """
    if not local_ok:
        return Checked(UNTRUSTED)
    if not a.suites:
        return Checked(NONE)
    twice = [n for n, c in Counter(s.name for s in a.suites).items() if c > 1]
    if twice:
        raise LintNotRun("invalid", f"静的解析の suite の名前が重なっている: {', '.join(lint.shown(n) for n in twice)}")
    left = budget.left()
    if left <= 0:
        raise LintNotRun("check_failed", "このラウンドの静的解析の時間が残っていないので、suite を起動しなかった")
    started = run.clock()
    try:
        return _checked(run, a, started + left)
    finally:
        budget.spend(run.clock() - started)


def _checked(run: LintRun, a: Approved, deadline: float) -> Checked:
    key = _pass_key(run, a, deadline)
    tracked = run_once(run, a, deadline)
    if tracked.run_dir is None:
        raise LintNotRun("precondition", tracked.blocked or "前の回の静的解析を止められない")
    judged = judge(tracked.ran, a)
    if judged.status == NOT_RUN:
        raise LintNotRun("check_failed", "止める suite を最後まで実行できなかった（時間切れ・コマンドが無い・期限切れ）", tracked.ran)
    if judged.status == PASSED and key is not None and _left(run, deadline) > 0:  # 時間が残っていなければ、記録を書かずに終える
        write_pass(run, key, tracked.ran, tracked.run_dir, deadline)
    return Checked(judged.status, tracked.ran)
