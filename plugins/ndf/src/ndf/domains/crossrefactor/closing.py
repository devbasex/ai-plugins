"""cross-refactoring の 1 回の実行の終わり（最終ゲートの周・計画のコメント・完了報告）。`drive` から分けた（#4879）。

`drive` を import しない。修正担当の起動は呼び手が渡す関数（`Starter`）で行う。
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Mapping, Sequence
from typing import Any, Optional

from ndf.adapters import github
from ndf.core.converge import participants
from ndf.domains.crossrefactor import final_gate, launch, local_gate, prompt_decide, report_decide
from ndf.domains.crossrefactor.drive_types import DriveStopped, Finish, _Run
from ndf.testing import declared, means

# 最終ゲート修正担当を 1 回起動して結果を返す（工程の起点の記録は呼び手が行う）
Starter = Callable[[_Run, launch.Request], Optional[dict[str, Any]]]


def final(run: _Run, start: Starter, limit_minutes: float) -> None:
    """最終ゲートを回して記録する（済んでいれば何もしない）。手元の経路は `local_gate` で回す（#4566）。"""
    # 通った記録だけを済んだとみなす。止まった記録と、前のバージョンが残した `status` の無い記録は回し直す（#5335）
    final = run.state_get("final", None)
    if isinstance(final, Mapping) and final.get("status") == "passed":
        return
    if run.cfg.local_test:
        _final_local(run, start, limit_minutes)
        return
    cfg = run.cfg
    gate = final_gate.GateConfig(cfg.pr, cfg.branch, cfg.required, cfg.tests, cfg.scope, cfg.max_fix, _fixer_check(run))
    fix = _final_fixer(run, start, cfg.scope)
    hub = run.ports.github(run.work)
    _record_final(run, lambda: final_gate.run_gate(run.work, hub, gate, fix, run.ports.sleep, run.ports.ci))


def _final_fixer(run: _Run, start: Starter, scope: Sequence[str], *, local: bool = False) -> Callable[[Sequence[str], int], bool]:
    """最終ゲートの落ちた周で修正担当を起動する関数を返す（起動できれば真）。"""

    def fix(failed: Sequence[str], round_no: int) -> bool:
        prompt = prompt_decide.final_fix(run.cfg.pr, scope, failed, local=local)
        return start(run, launch.Request("final-fix", participants.FIXER, prompt, f"r{round_no}")) is not None

    return fix


def _fixer_check(run: _Run) -> final_gate.FixerCheck:
    """最終ゲートが修正を必要としたときに修正担当を確かめる関数を返す。始めに `_ready` で確かめた実行では確かめ直さない。"""
    return lambda: participants.unready_text((participants.FIXER,) if run.resumed_final else ())


def _record_final(run: _Run, gate: Callable[[], dict[str, Any]]) -> None:
    """最終ゲートを回して記録を保存する。止まれば止まった記録を保存して `DriveStopped` にする。"""
    try:
        run.state["final"] = gate()
    except final_gate.GateStopped as exc:
        run.state["final"] = exc.record
        run.save()
        raise DriveStopped(exc.kind, exc.detail) from None
    run.save()


def _final_local(run: _Run, start: Starter, limit_minutes: float) -> None:
    cfg = run.cfg
    scope = tuple(run.state["target_scope"]) or cfg.scope
    found = declared.read_ndf_settings(cfg.repo)
    work_project = found[1] if found is not None and isinstance(found[1], dict) else {}
    gate = local_gate.LocalGateConfig(
        cfg.pr, cfg.branch, scope, cfg.max_fix, cfg.repo, run.ws.root,
        local_gate.total_seconds(work_project, limit_minutes), local_gate.suite_seconds(work_project), _fixer_check(run),
    )  # fmt: skip
    fix = _final_fixer(run, start, scope, local=True)
    _record_final(run, lambda: local_gate.run_local_gate(run.work, gate, run.state, run.save, fix, run.ports.tests))


def gate_text(final: Mapping[str, Any]) -> str:
    """最終ゲートで確かめたもの（#4566）。必須のチェックの経路は「テストに合格した」と書かない。"""
    if final.get("means") == means.Kind.LOCAL_TEST.value:
        if final.get("tests") == "passed":
            return "最終ゲートを通った（手元のテスト全体が通った）"
        return "最終ゲートを通った（変更が無いのでテストは打っていない）"
    checks = final.get("checks")
    return f"最終ゲートを通った（必須のチェック {', '.join(checks)} が通った）" if checks else "最終ゲートを通った"


def post_plan_comment(run: _Run, outcome: str) -> str:
    """リファクタリング計画のコメントを書く。前に書いた本文と同じなら書かない。書けなくても結果は変えない。"""
    if "items" not in run.state:
        return "skipped"
    body = report_decide.plan_comment(run.cfg.pr, run.state, outcome)
    sent = run.state_get("plan_comment", None)
    if sent is not None and sent["digest"] == report_decide.plan_comment_digest(body):
        return "unchanged"
    try:
        url = run.ports.post(run.work, run.cfg.pr, body)
    except github.GitHubError as exc:
        print(f"⚠ リファクタリング計画のコメントを書けなかった（結果は変えない）: {exc}", file=sys.stderr)
        return "failed"
    run.state["plan_comment"] = {"digest": report_decide.plan_comment_digest(body), "url": url}
    run.save()
    return "written"


def publish_report(run: _Run, finish: Finish) -> Finish:
    """結果の出口（完了・止まった）で、計画のコメントを書き、完了報告を logs へ置く。"""
    outcome = "完了" if finish.kind == "ok" else f"止まった（{finish.kind}: {finish.detail}）"
    report = run.ws.logs / "report.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(report_decide.report(run.cfg.pr, run.state, outcome), encoding="utf-8")
    metrics = {**finish.metrics, "report": str(report), "plan_comment": post_plan_comment(run, outcome)}
    return Finish(finish.kind, finish.detail, finish.items, metrics, finish.notes)
