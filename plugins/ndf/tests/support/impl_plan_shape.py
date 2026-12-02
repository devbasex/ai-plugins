"""静的解析の suite を持たない設定で組む実装のプランの期待の形（#5007）。単発のエントリポイント（`tests/route`）と工程からのエントリポイント
（`tests/progress`）のテストが共有する。
"""

from __future__ import annotations

import json
from typing import Any

# 実装のプランのステップ（並びの順）とルートのキー。静的解析の suite（`kind: lint`）を持たない設定で組んだ形
_IMPL_ROUTES = (
    ("done-check", {"on_cause": {"not_applicable": "end"}}),
    ("guard", {}),
    ("work", {}),
    ("acceptance", {}),
    ("test", {"on_cause": {"test_failed": "test-repeat"}}),
    ("base-merge", {"next": "push", "on_cause": {"base_conflict": "fix-base"}}),
    ("push", {"on_fail": "fix-push", "on_cause": {"push_rejected": "retry"}}),
    ("pr", {}),
    ("conflict-check", {"on_cause": {"base_conflict": "base-sync"}}),
    (
        "ci-before-review",
        {
            "on_cause": {
                "test_failed": "repeat-check-before-review",
                "check_failed": "repeat-check-lint-before-review",
                "base_conflict": "base-sync",
            }
        },
    ),
    ("base-fetch", {}),
    ("review", {"on_cause": {"incomplete": "mark-unresolved"}}),
    ("push-reviewed", {"on_fail": "fix-push", "on_cause": {"push_rejected": "retry"}}),
    ("review-head", {"on_cause": {"unreviewed": "review"}}),
    ("ci", {"next": "head-reviewed", "on_cause": {"test_failed": "repeat-check", "base_conflict": "base-sync"}}),
    ("head-reviewed", {"on_cause": {"unreviewed": "review"}}),
    ("resolved", {"next": "end"}),
    ("fix", {"next": "test"}),
    ("test-repeat", {"next": "fix"}),
    ("repeat-check-before-review", {"next": "ci-fix-before-review"}),
    ("ci-fix-before-review", {"next": "ci-local-before-review"}),
    ("ci-local-before-review", {"next": "push", "on_cause": {"test_failed": "repeat-check-before-review"}}),
    ("repeat-check-lint-before-review", {"next": "ci-fix-lint-before-review"}),
    ("ci-fix-lint-before-review", {"next": "push"}),
    ("repeat-check", {"next": "ci-fix"}),
    ("ci-fix", {"next": "ci-local"}),
    ("ci-local", {"next": "push-fixed", "on_cause": {"test_failed": "repeat-check"}}),
    ("push-fixed", {"next": "ci", "on_fail": "fix-push", "on_cause": {"push_rejected": "retry"}}),
    ("fix-push", {"next": "push"}),
    ("base-sync", {"next": "push", "on_cause": {"base_conflict": "fix-base"}}),
    ("fix-base", {"next": "push"}),
    ("mark-unresolved", {"next": "push-reviewed"}),
)
# CI テストの設定（`test.ci.only`）があるときに無いステップと、そのためルートが変わるステップ
_CI_ONLY_REMOVED = ("test", "ci-local-before-review", "ci-local")
_CI_ONLY_ROUTES = {"fix": {"next": "base-merge"}, "ci-fix-before-review": {"next": "push"}, "ci-fix": {"next": "push-fixed"}}


def impl_routes(ci_only: bool) -> list[tuple[str, dict[str, Any]]]:
    """静的解析の suite を持たない設定の実装のプランの、期待するステップとルート。"""
    if not ci_only:
        return list(_IMPL_ROUTES)
    return [(i, _CI_ONLY_ROUTES.get(i, r)) for i, r in _IMPL_ROUTES if i not in _CI_ONLY_REMOVED]


def routes_of(plan: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    keys = ("next", "on_fail", "on_cause", "on_answer")
    return [(s["id"], {k: s[k] for k in keys if k in s}) for s in plan["steps"]]


def no_lint_ndf_settings(ci_only: bool) -> dict[str, Any]:
    """テストの suite だけを持つ（静的解析の suite を持たない）`.ndf/project.json` の `test` のセクション。"""
    suites = {"suites": [{"name": "pytest", "command": "pytest -q"}]}
    return {**suites, "ci": {"only": True}} if ci_only else suites


def assert_no_local_tests(plan: dict[str, Any]) -> None:
    """プランに手元でテストを打つステップが無い。"""
    assert not {"test", "test-all", "ci-local", "ci-local-before-review"} & {s["id"] for s in plan["steps"]}
    assert not [s["id"] for s in plan["steps"] if s["run"][:3] == ["ndf", "route", "test"]]
    assert "pytest -q" not in json.dumps(plan, ensure_ascii=False)
