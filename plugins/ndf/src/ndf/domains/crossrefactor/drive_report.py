"""cross-refactoring の結果の出口（`drive` から分けた。#5037）。結果 JSON・PR の計画のコメント・手元の完了報告を組む。

どれも `report_decide.masked_view` を通した状態の写しと停止理由から組み、今の定義の値を伏せる。`drive` を import しない。
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from ndf.adapters import git, github
from ndf.domains.crossrefactor import budget_decide, cost_decide, flaky_decide, items_decide, report_decide
from ndf.domains.crossrefactor.drive_exempt import UNREAD_NOTE, cleaner_of, current_of, _masker
from ndf.domains.crossrefactor.drive_types import Finish, Ports, Snapshot, _Run
from ndf.testing import means

Status = items_decide.Status


def _net(run: _Run) -> budget_decide.SafetyNet:
    """安全網。上限は今の引数から毎回組む（--safety-net-minutes を大きくして実行し直すと続けられる）。"""
    budget = run.state_get("budget", None)
    effective = budget_decide.Budget(budget["minutes"], budget["extended_to"]).effective if budget is not None else run.cfg.budget
    used = float(run.state_get("coding_seconds", 0.0))
    return budget_decide.SafetyNet.of(effective, run.cfg.safety_net_minutes, used)


def _step_metrics(run: _Run) -> dict[str, Any]:
    """予算・安全網・成立の判定・フレーキーの直しの数・担当の起動の費用（不明は 0 と区別する）。"""
    items = run.state_get("items", [])
    net = _net(run)
    flaky = run.state_get("flaky_fixes", [])
    return {
        "budget_minutes": run.cfg.budget,
        "safety_net_minutes": round(net.limit_minutes, 1),
        "coding_minutes": round(net.used_seconds / 60, 1),
        "judged": sum(len(i["feasibility"]) for i in items if "feasibility" in i),
        "flaky_fixed": sum(1 for f in flaky if f["result"] == flaky_decide.KEPT),
        **cost_decide.totals(run.state_get("phase_cost", {})),
    }


def _summary(run: _Run) -> Finish:
    view, _ = report_decide.masked_view(run.state, "", _masker(run))
    items = view["items"]
    counts = items_decide.counts(items)
    metrics = {
        **counts,
        "items": len(items),
        "skipped": len(run.state["skipped"]),
        "fix_rounds": sum(max(len(i["history"]) - 1, 0) for i in items if "history" in i),
    }
    detail = f"項目 {len(items)} 件のうち採った {counts[Status.ADOPTED.value]} 件・戻した {counts[Status.REVERTED.value]} 件・見送った {counts[Status.DEFERRED.value]} 件。{_gate_text(run.state['final'])}"
    shown = [
        {
            "kind": "item",
            **{k: i[k] for k in ("id", "path", "symbol", "title", "status") if k in i},
            "reason": i["reason"] if "reason" in i else "",
        }
        for i in items
    ]
    return Finish("ok", detail, shown + [{"kind": "final", **view["final"]}], {**metrics, **_step_metrics(run)})


def _gate_text(final: Mapping[str, Any]) -> str:
    """最終ゲートで確かめたもの（#4566）。必須のチェックの経路は「テストに合格した」と書かない。"""
    if final.get("means") == means.Kind.LOCAL_TEST.value:
        if final.get("tests") == "passed":
            return "最終ゲートを通った（手元のテスト全体が通った）"
        return "最終ゲートを通った（変更が無いのでテストは打っていない）"
    checks = final.get("checks")
    return f"最終ゲートを通った（必須のチェック {', '.join(checks)} が通った）" if checks else "最終ゲートを通った"


def _repo_of_links(run: _Run) -> str:
    """当たらない判定の一覧のリンクに使う `<所有者>/<リポジトリ>`。受理した判定が無ければ読まずに空。"""
    return run.work.remote_repo() if any(items_decide.accepted(i) for i in run.state_get("items", [])) else ""


def _plan_comment(run: _Run, outcome: str) -> str:
    """リファクタリング計画のコメントを書く。前に書いた本文と同じなら書かない。書けなくても結果は変えない。"""
    if "items" not in run.state:
        return "skipped"
    if run.snapshot.definition.cause is not None:
        return "skipped"  # 定義を読めないと伏せる値が分からないので、PR へ書かない（#5037）
    body = report_decide.plan_comment(run.cfg.pr, run.state, outcome, _masker(run), _repo_of_links(run))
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


def _publish(run: _Run, finish: Finish) -> Finish:
    """結果の出口（完了・止まった）で、計画のコメントを書き、完了報告を logs へ置く。"""
    clean = _masker(run)
    detail = str(clean([finish.detail])[0])
    outcome = "完了" if finish.kind == "ok" else f"止まった（{finish.kind}: {finish.detail}）"
    report = run.ws.logs / "report.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(report_decide.report(run.cfg.pr, run.state, outcome, clean, _repo_of_links(run)), encoding="utf-8")
    metrics = {**finish.metrics, "report": str(report), "plan_comment": _plan_comment(run, outcome)}
    return Finish(finish.kind, detail, finish.items, metrics, finish.notes)


def _remasked(finish: Finish, repo: git.Git, ports: Ports) -> Finish:
    """記録から返す前回の結果を、今の定義で重ねて伏せる（保存した後に定義へ足された値も出さない。#5037）。"""
    if not finish.items:
        return finish
    held = Snapshot.of(current_of(repo, ports.github))
    clean = cleaner_of(held)
    notes = (*finish.notes, UNREAD_NOTE) if held.definition.cause is not None else finish.notes
    return replace(finish, detail=str(clean([finish.detail])[0]), items=report_decide.cleaned(finish.items, clean), notes=notes)
