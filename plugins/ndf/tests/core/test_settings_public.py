"""キーを外した設定のファイル（`FILES`）のスキーマに残る公開のキーは、公開に置く理由の種類と、選ぶ手がかりになる困りごとを持つ
（#7758・#7759・#7760）。

区分は `issues/7719/design-detail.md` の付表のとおり（付表に無い `queue.dependencies` は選択）。"""

from __future__ import annotations

from ndf.core import settings

GUARD = ["release.steps"]
FACT = [
    "backlog.capacity",
    "backlog.label_floor",
    "backlog.quality.label",
    "estimate.size_unit_seconds",
    "glossary.check.banned.exclude",
    "glossary.check.banned.migrating",
    "glossary.check.banned.paths",
    "glossary.check.banned.words",
    "glossary.check.paths",
    "glossary.check.source_paths",
    "glossary.check.term_sections",
    "glossary.document",
    "glossary.document_dir",
    "glossary.source",
    "glossary.terms_dir",
    "instructions.budget.bytes",
    "instructions.decisions",
    "instructions.files",
    "instructions.imports",
    "instructions.pending_marker",
    "instructions.released.pattern",
    "kids.kanji",
    "notify.slack_channel",
    "notify.slack_mention",
    "organizer.commands",
    "queue.sub_patrols",
    "release.debt.exclude",
    "release.debt.paths",
    "release.undistributed",
    "review.copy_dup.code",
    "review.copy_dup.readme",
    "review.copy_dup.section",
    "review.criteria",
    "review.focus",
    "review.not_written",
    "review.profile.categories",
    "review.profile.criteria",
    "review.profile.not_written",
    "review.profile.replace_auto_categories",
    "review.profile.reply",
    "review.profile.waive_kinds",
    "review.profiles",
    "run.review_paths",
    "verify.arrival",
    "verify.environments",
]
ENVIRONMENT = ["queue.concurrency", "relay.max_named"]
CHOICE = [
    "backlog.auto_threshold",
    "backlog.depths",
    "backlog.quality.min",
    "backlog.quality.ratio",
    "beginner.stage",
    "features.beginner_mode",
    "features.design_first",
    "features.issue_approval",
    "features.safety_check",
    "kids.stage",
    "queue.assignee",
    "queue.debt_audit_days",
    "queue.debt_days",
    "queue.debt_merged_pulls",
    "queue.dependencies",
    "queue.discover_below",
    "queue.discover_interval_seconds",
    "queue.judge_compare_count",
    "queue.judge_out_of_scope",
    "queue.judge_talk",
    "queue.max_operations",
    "queue.priority",
    "queue.scope",
    "queue.stocktake_interval_seconds",
    "relay.context_decide_from",
    "relay.context_limit",
    "release.bump_undistributed",
    "release.debt.max_complexity",
    "release.debt.max_file_lines",
    "release.debt.max_function_lines",
    "release.queue.open_pulls",
    "release.queue.patch_interval_hours",
    "run.split_files",
    "run.talk",
    "verify.enabled",
    "verify.settled_at",
]
KINDS = {
    **dict.fromkeys(GUARD, "guard"),
    **dict.fromkeys(FACT, "fact"),
    **dict.fromkeys(ENVIRONMENT, "environment"),
    **dict.fromkeys(CHOICE, "choice"),
}
FILES = (settings.SHARED_FILE, "release.json", "instructions.json", "backlog.json", "estimate.json", "glossary.json", "review.json")
# 工程ごとの設定（`run.steps.<工程>.<項目>`）の区分
STEPS = "run.steps."
STEP_FIELDS = {"seconds": "environment", "model": "choice", "effort": "choice"}


def _annotated() -> dict[str, settings.Definition]:
    return {key: found for key, found in settings.definitions().items() if found.file in FILES}


def test_残るキーのすべてに_付表と同じ区分がある() -> None:
    kinds = {key: found.rules.public for key, found in _annotated().items()}
    steps = {key: kind for key, kind in kinds.items() if key.startswith(STEPS)}
    assert steps == {key: STEP_FIELDS[key.rpartition(".")[2]] for key in steps}
    assert {key: kind for key, kind in kinds.items() if key not in steps} == KINDS


def test_数のキーには_効く困りごとがある() -> None:
    """選択と環境のものと、既定の無い事実のもの。"""
    numbers = [d for d in _annotated().values() if d.schema.get("type") in ("integer", "number")]
    asked = [d for d in numbers if d.rules.public != "fact" or settings.default_of(d) is None]
    assert len(asked) > 24  # 工程の秒のほかも見ている
    seen = {"release.queue.open_pulls", "instructions.budget.bytes", "backlog.capacity", "estimate.size_unit_seconds"}
    assert seen <= {d.key for d in asked}
    assert [d.key for d in asked if not (d.rules.trouble or "").strip()] == []
