"""テンプレートから組んだプランの流れ（遷移の判断を台本の結果で回す）。各テストの docstring に確かめる Issue を書く。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ndf.contracts.exit_codes import GATE, OK, STOPPED
from ndf.core import route
from ndf.core.plan.transition_decide import Outcome

from ndf.domains.crossreview import changes

from ._flow import fake_bin, gate, git, plan_of, repo_with_base, run_step, step_of, stopped, values, walk

import scenes
from impl_plan_shape import assert_no_local_tests, impl_routes, no_lint_ndf_settings, routes_of


def test_fix_plan_runs_test_then_pr_then_merge_when_green():
    """C3-1（#1142 の要求の不足 a）: 即時修正のテンプレートは、テスト → PR → merge-when-green を順に流して終わる。"""
    visited, state = walk(plan_of("immediate_fix"), {})
    assert visited == ["test", "push", "pr", "conflict-check", "ci", "merge"]
    assert state.status == OK


def test_fix_plan_stops_on_failed_test_before_pr():
    """C3-1: 即時修正のテストが落ちたら PR を作らずに止まる（ルートは conductor）。"""
    visited, state = walk(plan_of("immediate_fix"), {"test": [stopped("test_failed")]})
    assert visited == ["test"]
    assert (state.status, state.kind) == (STOPPED, "test_failed")


def test_ci_fix_runs_failed_tests_locally_before_push():
    """#3188: CI の修正は、落ちたテストを手元で打って通してから push する（#3879 から push-fixed。レビューを経ずに CI へ戻る）。

    手元で落ちれば同じ原因の数え（repeat-check）を通って ci-fix へ戻り（push しない）、同じ原因で CI を往復しない。
    レビューの後に CI を待つのは修正の前と後の 2 回だけ。
    """
    script = {"ci": [stopped("test_failed")], "ci-local": [stopped("test_failed")]}
    visited, state = walk(plan_of("implement"), script)
    first_ci = visited.index("ci")
    after = visited[first_ci + 1 :]
    assert after[:6] == ["repeat-check", "ci-fix", "ci-local", "repeat-check", "ci-fix", "ci-local"]
    assert after[6:8] == ["lint-fixed", "push-fixed"]
    assert visited.count("ci") == 2
    assert state.status == OK


def test_push_retries_once_on_transient_rejection():
    """#1653: pr の前の push が一時的な拒否で落ちても、待ってから打ち直して続ける（プランを止めない）。"""
    visited, state = walk(plan_of("implement"), {"push": [stopped("push_rejected")]})
    assert visited[visited.index("push") + 1] == "push"
    assert state.status == OK


def test_push_rejected_twice_goes_to_fix_push():
    """#1653: 打ち直しても断られれば、push 前の検査の指摘を worker が直す（fix-push）へ進む。"""
    visited, _ = walk(plan_of("implement"), {"push": [stopped("push_rejected"), stopped("push_rejected")]})
    i = visited.index("fix-push")
    assert visited[i - 2 : i + 3] == ["push", "push", "fix-push", "lint", "push"]


def _design_merge_returns_to_base_sync_on_conflict():
    """#2273: 設計 PR のマージのプランは、マージ先との衝突（DIRTY）で止まらず、マージ → 直し → push → 確かめ直しへ戻る。"""
    script = {"conflict-check": [stopped("base_conflict")], "base-sync": [stopped("base_conflict")], "merge-gate": [gate()]}
    visited, state = walk(plan_of("design_merge"), script, answers=["approved"])
    assert visited == ["conflict-check", "base-sync", "fix-base", "push", "conflict-check", "merge-gate", "approve-gate", "merge"]
    assert state.status == OK


def test_conflicted_pr_is_synced_instead_of_waiting_for_ci():
    """#2752・#2680: 衝突して CI の始まらない PR を待たない。CI の待ちの前に衝突を確かめ、マージ先のマージへ進む。"""
    for purpose in ("implement", "check", "close"):
        visited, state = walk(plan_of(purpose), {"conflict-check": [stopped("base_conflict")]})
        i = visited.index("conflict-check")
        assert visited[i + 1] == "base-sync", purpose
        assert visited.index("ci") > i
        assert state.status == OK


def test_docs_ci_syncs_a_conflicted_pr_and_returns_to_review():
    """#3702: 承認の前の衝突は解いて push し、HEAD が変われば CI の待ちを起動せず approval_stale でレビューへ戻す。"""
    script = {"ci": [stopped("base_conflict")], "head-check": [stopped("approval_stale")]}
    visited, state = walk(plan_of("docs_ci"), script)
    assert visited == ["ci", "base-sync", "push", "head-check"]
    assert (state.status, state.kind) == (STOPPED, "approval_stale")


def test_design_worker_gate_ends_plan_at_gate():
    """#2867: 設計のプランで worker が承認ゲートを返すと、失敗でなく承認ゲートで終わる（人の判断待ちへ移せる）。"""
    visited, state = walk(plan_of("design"), {"design": [gate()]})
    assert visited == ["design"]
    assert state.status == GATE


def test_close_plan_ends_without_pr_when_nothing_changed():
    """#3039: 閉じのプランは、確定仕様化が変更を作らなければ PR を作らずに終える（No commits between で止まらない）。"""
    visited, state = walk(plan_of("close"), {"changes-check": [stopped("not_applicable")]})
    assert visited == ["work-start", "spec", "changes-check"]
    assert state.status == OK


def test_merge_plan_fixes_non_test_check_failures_and_pushes():
    """#3474: マージのプランは、テスト以外のチェックの落ち（check_failed）でも止まらず、直して push し直してからマージする。

    落ちたテストが無いので、手元のテスト（ci-local）を打たずに push する。
    """
    visited, state = walk(plan_of("merge"), {"ci": [stopped("check_failed")]})
    assert visited == ["conflict-check", "ci", "check-repeat", "check-fix", "push", "conflict-check", "ci", "merge"]
    assert state.status == OK


def test_plan_to_spec_plan_delivers_the_spec_through_pr_and_merge():
    """#3474: 確定仕様化のプランは、書いた確定仕様を作業場所から push → PR → CI → マージでマージ先へ届ける。"""
    visited, state = walk(plan_of("plan_to_spec"), {})
    assert visited == ["work-start", "work", "changes-check", "push", "pr", "conflict-check", "ci", "merge"]
    assert state.status == OK


def test_docs_only_check_skips_whole_tests():
    """#3023: 文書だけの PR の検査は、全体テストとリファクタリングを打たずにコードレビューへ進む。"""
    visited, state = walk(plan_of("check"), {"assess": [stopped("not_applicable")], "merge-gate": [gate()]}, answers=["approved"])
    assert visited[:2] == ["assess", "review"]
    assert "test-all" not in visited and "refactor" not in visited
    assert state.status == OK


def test_merged_impl_plan_is_not_rerun():
    """#2349: マージ済みの実装のプランを流し直しても、worker も PR の作成も打たずに終える。"""
    visited, state = walk(plan_of("implement"), {"done-check": [stopped("not_applicable")]})
    assert visited == ["done-check"]
    assert state.status == OK


def test_behavior_is_rechecked_right_before_merge_gate():
    """#3003: 振る舞いの確認の後に head が進んでも（CI の修正の push）、マージの承認ゲートの直前に確かめ直す。"""
    script = {"ci": [stopped("test_failed")]}
    visited, _ = walk(plan_of("check"), script, answers=["approved"])
    gate_at = visited.index("merge-gate")
    assert visited[gate_at - 2 : gate_at] == ["ci", "behavior-recheck"]
    assert visited.index("ci-fix") < gate_at


def test_review_incomplete_continues_check():
    """#2370: コードレビューが欠けを残して終わっても（incomplete）、検査ごと落とさずに振る舞いの確認へ進む。"""
    visited, state = walk(plan_of("check"), {"review": [stopped("incomplete")]}, answers=["approved"])
    assert visited[visited.index("review") + 1] == "behavior"
    assert state.status == OK


def test_refactor_gets_sync_command():
    """#2049: 検査のプランのリファクタリングに --sync-command を渡す（生成元に触れる改善が push で止まらない）。"""
    step = step_of(plan_of("check", refactor=["ndf-refactor"], sync_command="make gen"), "refactor")
    assert step.run[step.run.index("--sync-command") + 1] == "make gen"


def test_same_ci_failure_streak_stops_to_human():
    """#2844: CI の落ちが同じ原因で続いたら（repeat-check が fix_limit）、修正を返す循環を止めて人へ戻す。"""
    visited, state = walk(plan_of("implement"), {"ci": [stopped("test_failed")], "repeat-check": [stopped("fix_limit")]})
    assert visited[-2:] == ["ci", "repeat-check"]
    assert (state.status, state.kind) == (STOPPED, "fix_limit")


# 現状固定（I-001）: 検査と設計 PR のマージのテンプレートが同じ形で持つマージの承認ゲートとマージ。
# 部品へまとめても、埋めたプランのステップと遷移が変わらないことを確かめる。
# 回答の後は回答の証跡を書くステップ（approve-gate・reject-gate）を通る（#4409 の決定 7）
_MERGE_GATE = {"id": "merge-gate", "run": ["<gate>"], "on_answer": {"approved": "approve-gate", "rejected": "reject-gate"}}


def _merge_gate_and_merge_steps_are_fixed_in_check_and_design_merge():
    """現状固定: check と design_merge の merge-gate と merge は、埋めた後に同じステップになる。"""
    found = {p: [s for s in plan_of(p)["steps"] if s["id"] in ("merge-gate", "merge")] for p in ("check", "design_merge")}
    assert found["check"] == found["design_merge"]
    gate_step, merge = found["check"]
    assert gate_step == _MERGE_GATE
    assert (merge["run"], merge["next"]) == (
        [
            "ndf", "ci", "merge", "--branch", "<branch>", "--method", "<merge_method>", "<merge_method_require>",
            "--production-gate", "<production_gate>", "--presented-out", "{state_dir}/presented-merge.json",
        ],
        "end",
    )  # fmt: skip


def _merge_gate_rejected_ends_without_merge():
    """現状固定: マージの承認ゲートで rejected と回答すると、却下の証跡を書いて（reject-gate）merge を打たずに ok で終わる。"""
    expected_tail = {
        "check": ["ci", "behavior-recheck", "merge-gate", "reject-gate"],
        "design_merge": ["conflict-check", "merge-gate", "reject-gate"],
    }
    for purpose, tail in expected_tail.items():
        visited, state = walk(plan_of(purpose), {"merge-gate": [gate()]}, answers=["rejected"])
        assert visited[-len(tail) :] == tail, purpose
        assert "merge" not in visited, purpose
        assert state.status == OK, purpose


def _merge_gate_approved_merges_then_ends():
    """現状固定: マージの承認ゲートで approved と回答すると、承認の証跡を書いて（approve-gate）merge を打って終わる。
    merge は 1 回だけで、もう一度承認待ちにならない（受け入れ条件 6）。"""
    for purpose in ("check", "design_merge"):
        visited, state = walk(plan_of(purpose), {"merge-gate": [gate()]}, answers=["approved"])
        assert visited[-3:] == ["merge-gate", "approve-gate", "merge"], purpose
        assert visited.count("merge") == 1, purpose
        assert state.status == OK, purpose


def test_same_local_test_failure_streak_stops_to_human():
    """手元のテストの落ち（test → fix → test、検査では test-all → fix → test-all）も同じ原因の数え（test-repeat）を通り、
    続けば fix_limit で人へ戻す（プラン全体のステップの上限まで worker とテストを繰り返さない）。"""
    for purpose, test_id in (("implement", "test"), ("check", "test-all")):
        script = {test_id: [stopped("test_failed")] * 5, "test-repeat": [Outcome(OK), stopped("fix_limit")]}
        visited, state = walk(plan_of(purpose), script)
        i = visited.index(test_id)
        assert visited[i:] == [test_id, "test-repeat", "fix", test_id, "test-repeat"], purpose
        assert (state.status, state.kind) == (STOPPED, "fix_limit"), purpose


def test_design_plan_checks_ci_after_push():
    """#2932（#2741 の形）: 設計のプランは push の後に CI を待つ。CI の合格は push の前の worker（design）でなく、
    push → PR → レビュー → push の後の CI の待ちが確かめる。"""
    visited, state = walk(plan_of("design"), {})
    assert visited == [
        "design", "rebuild", "design-check", "base-merge", "push", "pr", "head-check", "ci-before-review", "review",
        "design-check-reviewed", "push-reviewed", "conflict-check", "ci",
    ]  # fmt: skip
    assert state.status == OK


@pytest.mark.parametrize("kind", ["test_failed", "check_failed"])
def test_design_plan_ci_failure_is_fixed_then_pushed_and_rechecked(kind):
    """#2932: 設計の CI が落ちたら（テストでも、設計文書の検査・静的解析などテスト以外のチェックでも）同じ原因の数えを
    通って worker が直し、push してから CI を待ち直す（止まらない）。"""
    visited, state = walk(plan_of("design"), {"ci": [stopped(kind)]})
    i = visited.index("ci")
    assert visited[i + 1 :] == ["repeat-check", "ci-fix", "design-check-reviewed", "push-reviewed", "conflict-check", "ci"]
    assert state.status == OK


def test_design_plan_stops_before_review_when_pr_head_lags():
    """#2932（#2721 の形）: PR の作成の後、手元のコミットが PR の head に入っていなければ、間を置いて 3 回まで読み直し、
    それでも違えばレビューへ進まずに止まる。"""
    visited, state = walk(plan_of("design"), {"head-check": [stopped("precondition")] * 4})
    assert visited[-5:] == ["pr", "head-check", "head-check", "head-check", "head-check"]
    assert "review" not in visited
    assert (state.status, state.kind) == (STOPPED, "precondition")


def test_design_plan_rereads_pr_head_until_github_catches_up():
    """#3292: 既存の PR へ push した直後は GitHub の PR の head の更新が遅れる。読み直して揃えばレビューへ進む。"""
    visited, state = walk(plan_of("design"), {"head-check": [stopped("precondition")]})
    i = visited.index("head-check")
    assert visited[i : i + 4] == ["head-check", "head-check", "ci-before-review", "review"]
    assert state.status == OK


def test_design_review_gets_rebuild_findings():
    """#2444: 組み直しが残した「足すべき内容」（rebuild の --out のファイル）を、後のレビューの --findings へ渡す。

    レビューが欠けを残して終わっても（incomplete）設計のプランを落とさずに push と CI へ進む。
    """
    plan = plan_of("design", rebuild=["ndf-rebuild"], review=["ndf-review"])
    rebuild, review = step_of(plan, "rebuild"), step_of(plan, "review")
    out = rebuild.run[rebuild.run.index("--out") + 1]
    assert review.run[review.run.index("--findings") + 1] == out
    visited, state = walk(plan, {"review": [stopped("incomplete")]})
    assert visited.index("rebuild") < visited.index("review")
    assert visited[visited.index("review") + 1] == "design-check-reviewed"
    assert state.status == OK


FAILED_CHECK = stopped("check_failed")


@pytest.mark.parametrize("purpose", ["implement", "design"])
def test_ci_passes_after_merging_the_base_before_the_review_starts(purpose):
    """#4850 の決定 14: レビューの前に、マージ先をマージして push し、CI を待ってから review へ進む。レビューの後の CI も待つ。"""
    visited, state = walk(plan_of(purpose), {})
    at = visited.index("review")
    assert visited.index("base-merge") < visited.index("push") < visited.index("ci-before-review") < at
    assert "ci" in visited[at:] and state.status == OK


def test_impl_ci_failure_before_the_review_is_fixed_without_reviewing():
    """#4850 の決定 14: レビューの前の CI が落ちたら review へ進まずに ci-fix が直し、手元のテストと push の後に CI を待ち直す。"""
    script = {"ci-before-review": [stopped("test_failed")], "ci-local-before-review": [stopped("test_failed")]}
    visited, state = walk(plan_of("implement"), script)
    i = visited.index("ci-before-review")
    assert visited[i + 1 : visited.index("review")] == [
        "repeat-check-before-review", "ci-fix-before-review", "ci-local-before-review", "repeat-check-before-review",
        "ci-fix-before-review", "ci-local-before-review", "lint", "push", "pr", "conflict-check", "ci-before-review", "base-fetch",
    ]  # fmt: skip
    assert state.status == OK


def test_impl_check_failure_before_the_review_is_fixed_and_pushed_without_the_local_test():
    """#4850 の決定 14: テスト以外のチェックの落ちも review へ進まずに ci-fix が直す。落ちたテストが無いので
    ci-local-before-review（--failed-from）を通らずに push し、CI を待ち直す。"""
    visited, state = walk(plan_of("implement"), {"ci-before-review": [stopped("check_failed")]})
    i = visited.index("ci-before-review")
    assert visited[i + 1 : visited.index("review")] == [
        "repeat-check-lint-before-review", "ci-fix-lint-before-review", "lint", "push", "pr", "conflict-check", "ci-before-review",
        "base-fetch",
    ]  # fmt: skip
    assert state.status == OK


@pytest.mark.parametrize("kind", ["test_failed", "check_failed"])
def test_design_ci_failure_before_the_review_is_fixed_without_reviewing(kind):
    """#4850 の決定 14: 設計のプランも、レビューの前の CI の落ちは review へ進まずに直し、設計の検査を通して push し直す。"""
    visited, state = walk(plan_of("design"), {"ci-before-review": [stopped(kind)]})
    i = visited.index("ci-before-review")
    assert visited[i + 1 : visited.index("review")] == [
        "repeat-check-before-review", "ci-fix-before-review", "design-check", "base-merge", "push", "pr", "head-check",
        "ci-before-review",
    ]  # fmt: skip
    assert state.status == OK


@pytest.mark.parametrize("purpose", ["implement", "design"])
def test_same_ci_failure_streak_before_the_review_stops_to_human(purpose):
    """#2844: レビューの前の CI の落ちが同じ原因で続いたら、review へ進まずに fix_limit で人へ戻す。"""
    script = {"ci-before-review": [stopped("test_failed")], "repeat-check-before-review": [stopped("fix_limit")]}
    visited, state = walk(plan_of(purpose), script)
    assert "review" not in visited
    assert (state.status, state.kind) == (STOPPED, "fix_limit")


@pytest.mark.parametrize("purpose", ["implement", "design"])
def test_base_merge_conflict_is_fixed_before_the_first_push(purpose):
    """#4850 の決定 14: マージ先のマージが衝突したら worker が解いてから push する（設計は設計の検査を通る）。"""
    visited, state = walk(plan_of(purpose), {"base-merge": [stopped("base_conflict")]})
    i = visited.index("base-merge")
    between = visited[i + 1 : visited.index("push")]
    assert between == (["fix-base", "lint"] if purpose == "implement" else ["fix-base-merge", "design-check", "base-merge"])
    assert state.status == OK


def test_conflicted_pr_before_the_review_is_synced_instead_of_waiting_for_ci():
    """#2752: レビューの前の CI の待ちが衝突を返したら、マージ先をマージして push し直し、CI を待ってからレビューする。"""
    for purpose, sync in (("implement", "base-sync"), ("design", "base-merge")):
        visited, state = walk(plan_of(purpose), {"ci-before-review": [stopped("base_conflict")]})
        i = visited.index("ci-before-review")
        assert visited[i + 1 : i + 3] == [sync, "lint" if purpose == "implement" else "push"], purpose
        assert visited.index("review") > i and state.status == OK, purpose


def test_design_plan_fixes_a_failed_design_check_and_checks_again():
    """#2912 決定 2: 設計のプランは push の前に設計の検査を打ち、落ちれば同じ原因を数えて worker が直し、検査へ戻る。"""
    visited, state = walk(plan_of("design"), {"design-check": [FAILED_CHECK]})
    i = visited.index("design-check")
    assert visited[i : i + 5] == ["design-check", "design-check-repeat", "design-check-fix", "design-check", "base-merge"]
    assert state.status == OK


def test_design_plan_reviews_the_fixed_version_before_pushing_it():
    """#2912 決定 2: レビューの後の検査が落ちたら、直したバージョンをレビューし直し（review-fixed）、検査に合格してから push する。"""
    visited, state = walk(plan_of("design"), {"design-check-reviewed": [FAILED_CHECK]})
    i = visited.index("design-check-reviewed")
    assert visited[i:] == [
        "design-check-reviewed", "design-check-reviewed-repeat", "design-check-reviewed-fix", "review-fixed",
        "design-check-reviewed", "push-reviewed", "conflict-check", "ci",
    ]  # fmt: skip
    assert state.status == OK


def test_design_plan_stops_at_the_limit_and_when_the_fixed_review_does_not_finish():
    """#2912 決定 2: 同じ原因の 3 回目で fix_limit に止まる。直したバージョンのレビューが incomplete なら検査と push へ進まずに止まる。
    precondition は直しへ回さない。"""
    script = {"design-check": [FAILED_CHECK] * 3, "design-check-repeat": [Outcome(OK), Outcome(OK), stopped("fix_limit")]}
    visited, state = walk(plan_of("design"), script)
    assert visited.count("design-check-fix") == 2 and "push" not in visited
    assert (state.status, state.kind) == (STOPPED, "fix_limit")
    visited, state = walk(plan_of("design"), {"design-check-reviewed": [FAILED_CHECK], "review-fixed": [stopped("incomplete")]})
    assert visited[-1] == "review-fixed" and "push-reviewed" not in visited
    assert (state.status, state.kind) == (STOPPED, "incomplete")
    visited, state = walk(plan_of("design"), {"design-check": [stopped("precondition")]})
    assert visited[-1] == "design-check" and (state.status, state.kind) == (STOPPED, "precondition")


@pytest.mark.parametrize(
    ("step", "check"),
    [
        ("fix-push", "design-check"),
        ("fix-push-reviewed", "design-check-reviewed"),
        ("ci-fix", "design-check-reviewed"),
        ("base-sync", "design-check-reviewed"),
        ("fix-base", "design-check-reviewed"),
    ],
)
def test_design_plan_never_pushes_without_passing_the_check(step: str, check: str):
    """#2912 決定 2: push へ向かう分岐（直し・マージ先の反映）はすべて、手前の検査を通ってから push する。"""
    assert step_of(plan_of("design"), step).next == check


def test_fixed_review_runs_the_same_review_as_the_first():
    """#2912: 直したバージョンのレビューは最初のレビューと同じ起動・同じ指摘ファイルで打つ（解決済みの指摘は cross-review が再送しない）。"""
    plan = plan_of("design", rebuild=["ndf-rebuild"], review=["ndf-review"])
    assert step_of(plan, "review-fixed").run == step_of(plan, "review").run
    check = step_of(plan, "design-check").run
    assert tuple(check[:4]) == ("ndf", "records", "design", "check") and "--base" in check and "--remote" in check


def test_design_detail_plan_checks_before_pushing():
    """#2912 決定 2: 詳細設計のプランは worker の後、push の前に検査し、fix-push の後も検査へ戻る。"""
    visited, state = walk(plan_of("design_detail"), {})
    assert visited == ["work", "design-check", "push"] and state.status == OK
    visited, _ = walk(plan_of("design_detail"), {"push": [stopped("push_rejected")] * 2})
    i = visited.index("fix-push")
    assert visited[i : i + 3] == ["fix-push", "design-check", "push"]
    visited, _ = walk(plan_of("design_detail"), {"design-check": [FAILED_CHECK]})
    assert visited == ["work", "design-check", "design-check-repeat", "design-check-fix", "design-check", "push"]


def test_document_review_plan_checks_after_the_review():
    """#2912 決定 2: 文書のレビューのプランは、レビュー（incomplete を含む）の後に検査し、直したバージョンをレビューし直してから検査へ戻る。"""
    visited, state = walk(plan_of("document_review"), {"review": [stopped("incomplete")]})
    assert visited == ["review", "design-check", "push"] and state.status == OK
    visited, state = walk(plan_of("document_review"), {"design-check": [FAILED_CHECK]})
    assert visited == ["review", "design-check", "design-check-repeat", "design-check-fix", "review-fixed", "design-check", "push"]
    visited, state = walk(plan_of("document_review"), {"design-check": [FAILED_CHECK], "review-fixed": [stopped("incomplete")]})
    assert "push" not in visited and (state.status, state.kind) == (STOPPED, "incomplete")
    script = {"design-check": [FAILED_CHECK] * 3, "design-check-repeat": [Outcome(OK), Outcome(OK), stopped("fix_limit")]}
    _, state = walk(plan_of("document_review"), script)
    assert (state.status, state.kind) == (STOPPED, "fix_limit")


def test_impl_plan_ends_when_ci_passes_at_the_reviewed_head():
    """#3879 決定 2: 実装のプランは単位の PR をレビューしてから CI を待ち、CI が通った HEAD がレビューした HEAD なら終える。"""
    visited, state = walk(plan_of("implement"), {})
    assert visited == [
        "done-check", "guard", "work", "acceptance", "test", "base-merge", "lint", "push", "pr", "conflict-check", "ci-before-review",
        "base-fetch", "review", "lint-reviewed", "push-reviewed", "review-head", "ci", "head-reviewed", "resolved",
    ]  # fmt: skip
    assert state.status == OK


def test_impl_plan_reviews_the_commits_after_the_reviewed_head():
    """#3879 決定 2: CI の修正の後に CI が通っても、レビューした HEAD の後のコミットがあれば、レビューを掛け直して
    レビューした HEAD を書き直し、CI を待ち直してから終える。"""
    script = {"ci": [stopped("test_failed")], "head-reviewed": [stopped("unreviewed")]}
    visited, state = walk(plan_of("implement"), script)
    first = visited.index("head-reviewed")
    assert visited[visited.index("ci") + 1 : first] == ["repeat-check", "ci-fix", "ci-local", "lint-fixed", "push-fixed", "ci"]
    assert visited[first:] == [
        "head-reviewed", "review", "lint-reviewed", "push-reviewed", "review-head", "ci", "head-reviewed", "resolved"
    ]  # fmt: skip
    assert state.status == OK


def test_impl_reviews_the_fix_of_the_last_round_before_ci():
    """PR 3888 の指摘: レビューが最後のラウンドの修正のコミットを残して incomplete で終えると、review-head が HEAD の
    食い違い（unreviewed）を見つけ、CI の前にレビューを掛け直す。PR 3904 の指摘: 未解決のフラグを置いて CI まで進め、
    最後の resolved がフラグを見つけて incomplete で止まる（未解決のまま終えない）。"""
    script = {"review": [stopped("incomplete")], "review-head": [stopped("unreviewed")], "resolved": [stopped("incomplete")]}
    visited, state = walk(plan_of("implement"), script)
    first = visited.index("review")
    assert visited[first:] == [
        "review", "mark-unresolved", "lint-reviewed", "push-reviewed", "review-head", "review", "lint-reviewed", "push-reviewed",
        "review-head", "ci", "head-reviewed", "resolved",
    ]  # fmt: skip
    assert (state.status, state.kind) == (STOPPED, "incomplete")


# 偽のレビュー: $0.code があればその終了コードで終え、無ければ今の HEAD を --reviewed-out へ書いて ok
_FAKE_REVIEW = (
    'printf "%s\\n" "$@" > "$0.out"; [ ! -e "$0.code" ] || exit "$(cat "$0.code")"; '
    'while [ "$1" != --reviewed-out ]; do shift; done; git rev-parse HEAD > "$2"'
)


def _review_scene(tmp_path, body=_FAKE_REVIEW):
    repo = repo_with_base(tmp_path, {"a.py": "a\n"})
    state = tmp_path / "state"
    state.mkdir()
    bindir = fake_bin(tmp_path, "review", body)
    return repo, state, bindir, plan_of("implement", review=[str(bindir / "review")])


def test_impl_review_that_passes_clears_the_unresolved_flag(tmp_path):
    """#4850 の決定 11: 未解決のフラグは、レビューのステップが終了コード 0 で終わったときだけ消す。0 以外で終われば残り、終了コードは
    そのまま返す。"""
    repo, state, bindir, plan = _review_scene(tmp_path)
    fill = {"state_dir": str(state)}
    assert run_step(step_of(plan, "mark-unresolved"), repo, fill=fill)["status"] == OK
    for code in (1, 6):
        (bindir / "review.code").write_text(f"{code}\n", encoding="utf-8")
        found = run_step(step_of(plan, "review"), repo, fill=fill)
        assert (found["status"], found["code"]) == (STOPPED, code)
        assert run_step(step_of(plan, "resolved"), repo, fill=fill)["kind"] == "incomplete"
    (bindir / "review.code").unlink()
    assert run_step(step_of(plan, "review"), repo, fill=fill)["status"] == OK
    assert not (state / "unresolved").exists()
    assert run_step(step_of(plan, "resolved"), repo, fill=fill)["status"] == OK


def test_impl_goes_on_to_ci_and_ends_incomplete_when_the_review_reads_no_commit(tmp_path):
    """#4850 の決定 4: 延長ラウンドが残らない掛け直しは、どのコミットも読まずに incomplete で終わる。review-head・head-reviewed は
    通し（CI まで進む）、resolved が incomplete で止める。"""
    repo, state, bindir, plan = _review_scene(tmp_path)
    fill = {"state_dir": str(state)}
    (bindir / "review.code").write_text("6\n", encoding="utf-8")
    assert run_step(step_of(plan, "review"), repo, fill=fill)["code"] == 6
    assert run_step(step_of(plan, "mark-unresolved"), repo, fill=fill)["status"] == OK
    for step_id in ("review-head", "head-reviewed"):
        assert run_step(step_of(plan, step_id), repo, fill=fill)["status"] == OK
    assert run_step(step_of(plan, "resolved"), repo, fill=fill)["kind"] == "incomplete"


def test_impl_review_stops_when_the_flag_cannot_be_cleared(tmp_path):
    """詳細設計の異常系: レビューが通ってもフラグを消せなければ、レビューの成功の結果 JSON より後に止まる結果を出す。"""
    body = _FAKE_REVIEW + '; echo \'{"status": "ok", "summary": "レビューは通った"}\''
    repo, state, _, plan = _review_scene(tmp_path, body)
    # 消せないフラグ（中身のあるディレクトリは rm -f で消えない）
    (state / "unresolved").mkdir()
    (state / "unresolved" / "keep").touch()
    found = run_step(step_of(plan, "review"), repo, fill={"state_dir": str(state)})
    assert (found["status"], found["kind"], found["code"]) == (STOPPED, "precondition", 1)


def test_impl_review_records_the_head_the_review_read(tmp_path):
    """#3879 構成要素 1・#4850 の決定 11: review はレビューの起動に --reviewed-out を足し、レビューした HEAD を起動に書かせる。
    review-head・head-reviewed は書かれた HEAD と今の HEAD を比べ、進めば unreviewed（review の掛け直し）、記録が無ければ止まる。
    掛け直しは最初と同じ起動で、--base も --state-dir も足さない。"""
    repo, state, bindir, plan = _review_scene(tmp_path)
    fill = {"state_dir": str(state)}
    for step_id in ("review-head", "head-reviewed"):
        assert run_step(step_of(plan, step_id), repo, fill=fill)["status"] == STOPPED
    assert run_step(step_of(plan, "review"), repo, fill=fill)["status"] == OK
    assert (state / "reviewed-head").read_text().strip() == git(repo, "rev-parse", "HEAD").strip()
    for step_id in ("review-head", "head-reviewed"):
        assert run_step(step_of(plan, step_id), repo, fill=fill)["status"] == OK
    (repo / "b.py").write_text("b\n", encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "fix")
    for step_id in ("review-head", "head-reviewed"):
        found = run_step(step_of(plan, step_id), repo, fill=fill)
        assert (found["status"], found["kind"]) == (STOPPED, "unreviewed")
    assert run_step(step_of(plan, "review"), repo, fill=fill)["status"] == OK
    assert (bindir / "review.out").read_text().split() == ["--reviewed-out", f"{state}/reviewed-head"]
    assert run_step(step_of(plan, "head-reviewed"), repo, fill=fill)["status"] == OK


def test_cross_review_takes_a_remote_ref_or_a_commit_as_the_base(tmp_path):
    """#3879 の未確認の 1 行: cross-review は --base を差分（base...HEAD）の起点にだけ使い、ブランチ名として扱わない。
    実装のプランが渡す <リモート>/<base> と、工程が渡すコミット（gathered）のどちらでも、変わったファイルを読める。"""
    repo = repo_with_base(tmp_path, {"doc.md": "# 見出し\n"})
    sha = git(repo, "rev-parse", "origin/develop").strip()
    for base in ("origin/develop", sha):
        assert changes.changed_sections(changes.git.Git(repo), base, repo) == ["doc.md#見出し"]


# --- 本番チャネルへのマージの承認（#4409） ---

_ANSWER_STEPS = ("approve-merge", "reject-merge", "approve-gate", "reject-gate")


def _merge_ok_including_deferred_does_not_flow_into_the_answer_steps(purpose):
    """受け入れ条件 2・6: merge の ok（先送りを含む）は今の next で終わり、approve-merge へ流れない。"""
    visited, state = walk(plan_of(purpose), {"merge-gate": [gate()]}, answers=["approved"])
    assert "merge" in visited and state.status == OK, purpose
    assert not {"approve-merge", "reject-merge"} & set(visited), purpose


def _answer_steps_are_reached_only_from_on_answer(purpose):
    """approve-*・reject-* はどのステップの next・on_cause・on_fail からも到達せず、on_answer からだけ到達する。"""
    steps = plan_of(purpose)["steps"]
    for s in steps:
        targets = [s.get("next"), s.get("on_fail"), *(s.get("on_cause") or {}).values()]
        assert not set(_ANSWER_STEPS) & {t for t in targets if isinstance(t, str)}, (purpose, s["id"])
    reached = {t for s in steps for t in (s.get("on_answer") or {}).values()}
    assert {s["id"] for s in steps if s["id"] in _ANSWER_STEPS} <= reached, purpose


def _single_plans_wait_at_merge_then_write_the_answer(purpose, answer, tail):
    """受け入れ条件 4・5: 単発のプランは merge の承認待ちで止まり、承認なら証跡を書いて merge を打ち直し、却下なら証跡を書いて終わる。"""
    visited, state = walk(plan_of(purpose), {"merge": [gate()]}, answers=[answer])
    assert visited[-len(tail) :] == tail
    assert state.status == OK


def _release_merges_the_sprint_pr_first_without_a_merge_method():
    """決定 5: デプロイのプランは最初に、承認した HEAD とマージ先を添えてマージし、方式を渡さない。必須のチェックの設定が無ければ渡さない。"""
    steps = plan_of("release", pr="12", approved_head="h", approved_base="main")["steps"]
    assert [s["id"] for s in steps] == ["release-merge", "work"]
    run = steps[0]["run"]
    assert run[:11] == ["ndf", "ci", "merge", "--pr", "12", "--production-gate", "stale", "--approved-head", "h", "--approved-base", "main"]
    undeclared = plan_of("release", release_required=[], tests=[])["steps"][0]["run"]
    assert not [a for a in undeclared if a.startswith(("--required", "--test"))]


@pytest.mark.parametrize(
    scenes.ARGS,
    [
        scenes.scene(_design_merge_returns_to_base_sync_on_conflict, id="design_merge_returns_to_base_sync_on_conflict"),
        scenes.scene(
            _merge_gate_and_merge_steps_are_fixed_in_check_and_design_merge,
            id="merge_gate_and_merge_steps_are_fixed_in_check_and_design_merge",
        ),
        scenes.scene(_merge_gate_rejected_ends_without_merge, id="merge_gate_rejected_ends_without_merge"),
        scenes.scene(_merge_gate_approved_merges_then_ends, id="merge_gate_approved_merges_then_ends"),
        *[
            scenes.scene(
                _merge_ok_including_deferred_does_not_flow_into_the_answer_steps,
                id=scenes.label("merge_ok_including_deferred_does_not_flow_into_the_answer_steps", i, (v,)),
                purpose=v,
            )
            for i, v in enumerate(["immediate_fix", "close", "merge", "plan_to_spec", "check", "design_merge"])
        ],
        *[
            scenes.scene(
                _answer_steps_are_reached_only_from_on_answer,
                id=scenes.label("answer_steps_are_reached_only_from_on_answer", i, (v,)),
                purpose=v,
            )
            for i, v in enumerate(["immediate_fix", "close", "merge", "plan_to_spec", "check", "design_merge"])
        ],
        *[
            scenes.scene(
                _single_plans_wait_at_merge_then_write_the_answer,
                id=f"single_plans_wait_at_merge_then_write_the_answer-{label}",
                **dict(zip(("purpose", "answer", "tail"), v)),
            )
            for label, v in zip(
                ["approved-immediate_fix", "approved-close", "rejected-immediate_fix", "rejected-close"],
                [
                    (purpose, answer, tail)
                    for answer, tail in [("approved", ["merge", "approve-merge", "merge"]), ("rejected", ["merge", "reject-merge"])]
                    for purpose in ["immediate_fix", "close"]
                ],
                strict=True,
            )
        ],
        scenes.scene(
            _release_merges_the_sprint_pr_first_without_a_merge_method, id="release_merges_the_sprint_pr_first_without_a_merge_method"
        ),
    ],
)
def test_merge_answer_flow_scenes(request, scene, values):
    """マージの承認待ちと回答のステップの流れの場面（#4409）。"""
    scenes.play(request, scene, values)


# --- 静的解析の suite を持たない設定の実装のプラン（#5007） -------------------------------------


@pytest.mark.parametrize("ci_only", [False, True])
def test_single_render_of_the_impl_plan_without_lint_suites_keeps_its_steps(tmp_path: Path, ci_only: bool):
    """#5007 の条件 7・8: 静的解析の suite を持たない設定では、`ndf route render implement` が組むステップとルートは変わらず、
    CI テストの設定があれば手元でテストを打たない（テストのコマンドを渡しても載らない）。
    """
    (tmp_path / ".ndf").mkdir()
    (tmp_path / ".ndf" / "project.json").write_text(json.dumps({"test": no_lint_ndf_settings(ci_only)}), encoding="utf-8")
    out = tmp_path / "impl.json"
    args = [
        "render", "implement", "--out", str(out), "--set", "branch=u1", "--set", "base=sprint/x", "--set", "issue=1",
        "--set", "title=単位 1", "--set", "body_file=b.md", "--set", "test_command=pytest -q", "--add", "worker=ndf-worker",
        "--add", "required=test", "--set", f"repo={tmp_path}", "--set", f"worktree={tmp_path}",
    ]  # fmt: skip
    assert route.main(args) == 0
    plan = json.loads(out.read_text(encoding="utf-8"))
    assert routes_of(plan) == impl_routes(ci_only)
    if ci_only:
        assert_no_local_tests(plan)


# --- push の前の静的解析のステップ（#5007） -----------------------------------------------------


def test_impl_plan_does_not_push_until_the_lint_passes():
    """#5007 の条件 3: 静的解析が落ちると、同じ原因の続きを数えて直す worker を起動し、静的解析を打ち直す。通るまで push を打たない。"""
    visited, state = walk(plan_of("implement"), {"lint": [stopped("check_failed"), stopped("check_failed")]})
    i = visited.index("lint")
    assert visited[i : i + 10] == [
        "lint",
        "lint-repeat",
        "lint-fix",
        "lint-test",
        "lint",
        "lint-repeat",
        "lint-fix",
        "lint-test",
        "lint",
        "push",
    ]
    assert state.status == OK


def test_a_lint_fix_after_the_review_that_breaks_the_tests_returns_to_the_reviewed_push():
    """PR 5191 の指摘 r2-1: レビューの後の静的解析の修正がテストを壊したら、直して同じテストへ戻り、元の push（push-reviewed）へ進む。
    pr と ci-before-review を通り直さない。"""
    script = {"lint-reviewed": [stopped("check_failed")], "lint-test-reviewed": [stopped("test_failed")]}
    visited, state = walk(plan_of("implement"), script)
    i = visited.index("lint-test-reviewed")
    assert visited[i : i + 6] == [
        "lint-test-reviewed",
        "lint-test-repeat-reviewed",
        "lint-test-fix-reviewed",
        "lint-test-reviewed",
        "lint-reviewed",
        "push-reviewed",
    ]
    assert visited.count("pr") == 1 and visited.count("ci-before-review") == 1 and state.status == OK


def test_a_lint_fix_after_the_ci_fix_that_breaks_the_tests_returns_to_the_fixed_push():
    """PR 5191 の指摘 r2-1: CI の修正の後の静的解析の修正がテストを壊したら、直して同じテストへ戻り、元の push（push-fixed）へ進む。"""
    script = {"ci": [stopped("test_failed")], "lint-fixed": [stopped("check_failed")], "lint-test-fixed": [stopped("test_failed")]}
    visited, state = walk(plan_of("implement"), script)
    i = visited.index("lint-test-fixed")
    assert visited[i : i + 6] == [
        "lint-test-fixed",
        "lint-test-repeat-fixed",
        "lint-test-fix-fixed",
        "lint-test-fixed",
        "lint-fixed",
        "push-fixed",
    ]
    assert visited.count("pr") == 1 and visited.count("ci-before-review") == 1 and state.status == OK


@pytest.mark.parametrize("suffix", ["reviewed", "fixed"])
def test_lint_test_failures_after_the_first_push_count_apart_and_resume_from_their_test(suffix):
    """PR 5191 の指摘 r3-4・r3-5: レビューの後・CI の修正の後のテストの落ちは、最初の push の前の落ちと別の記録で数え、テストが通れば
    区切る。上限で止まった回は、数えるステップでなく同じテストから流し直す。"""
    plan = plan_of("implement")
    test, repeat = step_of(plan, f"lint-test-{suffix}"), step_of(plan, f"lint-test-repeat-{suffix}")
    log = f"{{state_dir}}/lint-test-{suffix}-causes.jsonl"
    assert test.run[test.run.index("--causes-log") + 1] == log and repeat.run[repeat.run.index("--log") + 1] == log
    assert repeat.resume == f"lint-test-{suffix}"


def test_a_round_stopped_at_counting_lint_failures_resumes_from_the_lint():
    """PR 5191 の指摘 r2-4: 静的解析の落ちを数えるステップは、打ち直しを対応する静的解析のステップから始める（前の lint.json を数え直さない）。"""
    by_id = {s["id"]: s for s in plan_of("implement")["steps"]}
    assert {x: by_id[f"lint-repeat{x}"]["resume"] for x in ("", "-reviewed", "-fixed")} == {
        "": "lint",
        "-reviewed": "lint-reviewed",
        "-fixed": "lint-fixed",
    }


def test_a_lint_fix_that_breaks_the_tests_goes_to_the_test_fix_before_the_push():
    """PR 5191 の指摘 r1-5: 静的解析の修正がテストを壊したら、手元のテストの修正へ進み、テストが通るまで push を打たない。"""
    script = {"lint": [stopped("check_failed")], "lint-test": [stopped("test_failed")]}
    visited, state = walk(plan_of("implement"), script)
    i = visited.index("lint-test")
    assert visited[i : i + 7] == ["lint-test", "test-repeat", "fix", "test", "base-merge", "lint", "push"]
    assert state.status == OK


def test_the_ci_only_plan_goes_from_the_lint_fix_straight_to_the_lint():
    """PR 5191 の指摘 r1-5: CI テストの設定がある（手元のテストを外す）プランでは、静的解析の修正の後に手元のテストを打たない。"""
    plan = route.render(route.choose("implement"), values("implement"), local_tests=False)
    assert not {s["id"] for s in plan["steps"]} & set(route.LINT_TEST_STEPS)
    assert [_next_of(plan, f"lint-fix{x}") for x in ("", "-reviewed", "-fixed")] == ["lint", "lint-reviewed", "lint-fixed"]


def test_impl_plan_stops_when_the_same_lint_failure_goes_past_the_limit():
    """#5007 の条件 4: 同じ原因の続きが上限を超えたら、直す worker を起動せずに fix_limit で止まる。"""
    visited, state = walk(plan_of("implement"), {"lint": [stopped("check_failed")], "lint-repeat": [stopped("fix_limit")]})
    assert visited[-2:] == ["lint", "lint-repeat"] and "push" not in visited
    assert (state.status, state.kind) == (STOPPED, "fix_limit")


def test_the_lint_fix_before_the_reviewed_push_returns_to_the_reviewed_push():
    """#5007 の条件 3: レビューの後の静的解析の落ちを直したら、元の push（push-reviewed）へ進み、pr と ci-before-review を通り直さない。
    直したコミットは、レビューした HEAD と違うので review-head がレビューへ戻す。"""
    script = {"lint-reviewed": [stopped("check_failed")], "review-head": [stopped("unreviewed")]}
    visited, state = walk(plan_of("implement"), script)
    first = visited.index("lint-reviewed")
    assert visited[first : first + 7] == [
        "lint-reviewed",
        "lint-repeat-reviewed",
        "lint-fix-reviewed",
        "lint-test-reviewed",
        "lint-reviewed",
        "push-reviewed",
        "review-head",
    ]
    assert visited[first + 7] == "review"
    assert visited.count("pr") == 1 and visited.count("ci-before-review") == 1 and state.status == OK


def test_the_lint_fix_after_the_ci_fix_returns_to_the_fixed_push():
    """#5007 の条件 3: CI の修正の後の静的解析の落ちを直したら、元の push（push-fixed）へ進む。"""
    script = {"ci": [stopped("test_failed")], "lint-fixed": [stopped("check_failed")]}
    visited, state = walk(plan_of("implement"), script)
    i = visited.index("ci-local")
    assert visited[i + 1 : i + 7] == ["lint-fixed", "lint-repeat-fixed", "lint-fix-fixed", "lint-test-fixed", "lint-fixed", "push-fixed"]
    assert visited.count("pr") == 1 and state.status == OK


def _next_of(plan: dict, sid: str) -> str:
    """ステップの通常のルート（`next`、無ければ並びの次）。"""
    ids = [s["id"] for s in plan["steps"]]
    step = plan["steps"][ids.index(sid)]
    return step["next"] if "next" in step else ids[ids.index(sid) + 1]


@pytest.mark.parametrize("local_tests", [True, False])
def test_every_route_toward_a_push_passes_the_lint(local_tests: bool):
    """#5007 の条件 5: 修正の後に push へ向かうルートは、CI テストの設定がある・無いのどちらでも静的解析を通る。"""
    plan = route.render(route.choose("implement"), values("implement"), local_tests=local_tests)
    expected = {
        "review": "lint-reviewed", "mark-unresolved": "lint-reviewed", "fix-push": "lint", "fix-base": "lint", "base-sync": "lint",
        "ci-fix-lint-before-review": "lint", "base-merge": "lint",
        **({"ci-local-before-review": "lint", "ci-local": "lint-fixed"} if local_tests else {"ci-fix-before-review": "lint", "ci-fix": "lint-fixed"}),
    }  # fmt: skip
    assert {sid: _next_of(plan, sid) for sid in expected} == expected


def test_lint_steps_have_no_route_for_a_check_timeout():
    """#5007 の条件 6: 静的解析のステップは check_timeout へのルートを持たず、停止理由の定義のとおり人へ戻る。"""
    plan = plan_of("implement")
    for step in plan["steps"]:
        assert "check_timeout" not in json.dumps(step.get("on_cause", {}))
    visited, state = walk(plan, {"lint": [stopped("check_timeout")]})
    assert visited[-1] == "lint" and (state.status, state.kind) == (STOPPED, "check_timeout")


def test_shared_fix_steps_keep_pushing_for_the_templates_without_lint():
    """#5007: 共有の base-sync・fix-base・fix-push のルートは push のまま。静的解析へ向けるのは impl の上書きだけで、
    静的解析のステップを持たないほかのテンプレート（merge）のルートは変わらない。"""
    for sid in ("base-sync", "fix-base", "fix-push"):
        assert route.parts()[sid]["next"] == "push"
    plan = plan_of("merge")
    assert not {s["id"] for s in plan["steps"] if s["id"].startswith("lint")}
    for sid in ("base-sync", "fix-base", "fix-push"):
        if sid in {s["id"] for s in plan["steps"]}:
            assert _next_of(plan, sid) == "push"


@pytest.mark.parametrize("local_tests", [True, False])
def test_the_plan_without_lint_suites_has_no_lint_steps(local_tests: bool):
    """#5007 の条件 7: 静的解析の suite が無い設定（lint が偽）では、静的解析のステップが無く、Task 1 のプランと一致する。"""
    plan = route.render(route.choose("implement"), values("implement"), local_tests=local_tests, lint=False)
    assert routes_of(plan) == impl_routes(not local_tests)
    assert "lint-fix" not in json.dumps(plan)
