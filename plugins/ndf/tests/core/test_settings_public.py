"""`.ndf/settings.json` のスキーマに残る公開のキーは、公開に置く理由の種類と、選ぶ手がかりになる困りごとを持つ（#7758）。

区分は `issues/7719/design-detail.md` の付表のとおり（付表に無い `queue.dependencies` は選択）。"""

from __future__ import annotations

from ndf.core import settings

FACT = [
    "kids.kanji",
    "notify.slack_channel",
    "notify.slack_mention",
    "organizer.commands",
    "queue.sub_patrols",
    "run.review_paths",
    "verify.arrival",
    "verify.environments",
]
ENVIRONMENT = ["queue.concurrency", "relay.max_named"]
CHOICE = [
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
    "run.split_files",
    "run.talk",
    "verify.enabled",
    "verify.settled_at",
]
KINDS = {**dict.fromkeys(FACT, "fact"), **dict.fromkeys(ENVIRONMENT, "environment"), **dict.fromkeys(CHOICE, "choice")}
# 工程ごとの設定（`run.steps.<工程>.<項目>`）の区分
STEPS = "run.steps."
STEP_FIELDS = {"seconds": "environment", "model": "choice", "effort": "choice"}


def _shared() -> dict[str, settings.Definition]:
    return {key: found for key, found in settings.definitions().items() if found.file == settings.SHARED_FILE}


def test_残るキーのすべてに_付表と同じ区分がある() -> None:
    kinds = {key: found.rules.public for key, found in _shared().items()}
    steps = {key: kind for key, kind in kinds.items() if key.startswith(STEPS)}
    assert steps == {key: STEP_FIELDS[key.rpartition(".")[2]] for key in steps}
    assert {key: kind for key, kind in kinds.items() if key not in steps} == KINDS


def test_数のキーには_効く困りごとがある() -> None:
    """選択と環境のものと、既定の無い事実のもの。"""
    numbers = [d for d in _shared().values() if d.schema.get("type") in ("integer", "number")]
    asked = [d for d in numbers if d.rules.public != "fact" or settings.default_of(d) is None]
    assert len(asked) > 24  # 工程の秒のほかも見ている
    assert [d.key for d in asked if not (d.rules.trouble or "").strip()] == []
