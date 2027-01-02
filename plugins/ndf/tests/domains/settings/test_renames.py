"""設定のキーの改名表と、旧いキーの一覧・変換・停止理由（#3613・#4882）。"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from strategy_fixture import section
from ndf import contracts
from ndf.core import branch_strategy
from ndf.domains.settings import renames


def _schema(file: str) -> dict[str, Any]:
    return json.loads((contracts.DEFAULT_DIR / contracts.schema_path(f"ndf-settings/{file}")).read_text(encoding="utf-8"))


def _has(schema: dict[str, Any], pointer: str) -> bool:
    """スキーマの properties を位置の階層ごとにたどる（`*` は items。$ref は $defs を引く）。"""
    node = schema
    for t in renames.tokens(pointer):
        while "$ref" in node:
            node = schema["$defs"][node["$ref"].rsplit("/", 1)[-1]]
        node = node.get("items", {}) if t == renames.EVERY else node.get("properties", {}).get(t)
        if node is None:
            return False
    return True


def test_rename_table_matches_the_schemas():
    rows = renames.load()
    assert [r.id for r in rows] == [
        "release-changelog",
        "project-changelog-heading",
        "project-branch-strategy-reviews",
        "project-sprint-doc-prs",
        "project-sprint-integrate",
        "project-material-libraries",
        "review-limits",
        "review-limits-rounds",
        "instructions-released-changelog",
        "worktree-guard",
        "queue-discover-min-seconds",
        "queue-history-days",
        "queue-judge-interval-seconds",
        "queue-merge-full",
        "queue-theme-mix-count",
        "queue-theme-mix-days",
        "queue-theme-mix-head",
        "queue-theme-mix-left",
        "run-conflicts",
        "run-repairs",
        "instructions-released-source",
        "release-debt-block-lines",
        "release-debt-max-attempts",
        "release-debt-max-duplicate-lines",
        "release-debt-max-net-lines",
        "release-debt-max-new-complex",
        "release-debt-max-new-duplicates",
        "release-debt-max-place-lines",
        "release-debt-max-places",
        "release-debt-max-touches",
        "release-debt-max-unused",
        "release-queue-changed-lines",
        "release-queue-elapsed-hours",
        "release-queue-merged-pulls",
        "release-queue-same-failures",
        "release-queue-ci-time-ratio",
        "backlog-dependents-steps",
        "backlog-harm-guide",
        "backlog-large-min-size",
        "backlog-large-slot-ratio",
        "backlog-margin-steps",
        "backlog-scale",
        "backlog-size-exponent",
        "estimate-allocation-minutes",
        "estimate-records-dir",
        "estimate-scale",
        "glossary-format",
        "glossary-max-lines",
        "review-fixer-sessions",
        "resources-lint-slots",
        "resources-test-slots-scoped",
    ]
    for r in rows:
        if r.new is None:
            # 条件つきで消す行は、キー自体は新しいスキーマに残る（消すのは条件の値を持つ中身だけ）
            assert _has(_schema(r.file), r.old) is bool(r.when), r.old
            continue
        assert r.old != r.new
        assert renames.tokens(r.old)[:-1] == renames.tokens(r.new)[:-1]
        assert _has(_schema(r.file), r.new), r.new
        assert not _has(_schema(r.file), r.old), r.old


def test_tokens_unescape_reference_tokens():
    assert renames.tokens("/a~1b/c~0d") == ["a/b", "c~d"]
    assert renames.tokens("") == []


# --- 消す行（#4882。受け入れ条件 13・14）-----------------------------------------------

CHANGELOG_RELEASED = {"source": "changelog", "path": "CHANGELOG.md", "pattern": "^## (?P<version>.+)$"}
TAGS_RELEASED = {"pattern": "^v(?P<version>.+)$"}


def _removed_settings() -> dict[str, tuple[dict[str, Any], str]]:
    """無くした項目を持つ設定（ID → (中身, 項目の位置)）。ほかの中身は新しいスキーマに通る。"""
    project = {"version": 1, "branch_strategy": section("plugin")}
    project["branch_strategy"]["release"]["changelog_heading"] = "## [{version}] - {date}"
    return {
        "release": ({"version": 1, "changelog": "CHANGELOG.md"}, "/changelog"),
        "project": (project, "/branch_strategy/release/changelog_heading"),
        "instructions": ({"version": 1, "files": ["AGENTS.md"], "released": dict(CHANGELOG_RELEASED)}, "/released"),
    }


def _errors(file: str, data: dict[str, Any]) -> list[str]:
    return contracts.schema_errors(data, contracts.schema_path(f"ndf-settings/{file}"))


@pytest.mark.parametrize("file", ["release", "project", "instructions"])
def test_issue_4882_removed_settings_fail_the_schema_and_migrate_removes_them(file: str):
    data, pointer = _removed_settings()[file]
    assert _errors(file, data)
    before = copy.deepcopy(data)
    got, patch = renames.migrate(file, data)
    assert data == before
    assert [(op["op"], op["path"]) for op in patch] == [("test", pointer), ("remove", pointer)]
    assert _errors(file, got) == []
    assert renames.old_keys(file, got) == []
    assert (pointer, None) in [(k.old, k.new) for k in renames.old_keys(file, data)]


@pytest.mark.parametrize("file", ["release", "project", "instructions"])
def test_issue_4882_old_keys_detail_says_the_key_is_removed(file: str, tmp_path: Path):
    data, pointer = _removed_settings()[file]
    text = renames.old_keys_detail(file, data, tmp_path)
    assert text is not None
    assert f"{pointer} は消す" in text and "None" not in text
    assert f".ndf/{file}.json" in text and f"ndf settings migrate --root {tmp_path}" in text


def test_タグの読み方を書いた設定からは_値が_1_つだけの_source_だけを消す():
    """`released` ごと消すのは CHANGELOG の読み方だけ（#4882・#7759）。"""
    got, _patch = renames.migrate("instructions", {"version": 1, "released": {"source": "tags", **TAGS_RELEASED}})
    assert got == {"version": 1, "released": TAGS_RELEASED}
    assert _errors("instructions", got) == [] and renames.old_keys("instructions", got) == []


def test_issue_3881_reviews_fail_the_schema_and_migrate_removes_them(tmp_path: Path):
    """読み手の無い `branch_strategy.reviews` は書けば止まり、ndf settings migrate が消す。"""
    pointer = "/branch_strategy/reviews"
    data = {"version": 1, "branch_strategy": section("plugin")}
    data["branch_strategy"]["reviews"] = {"impl": {"checks": [], "diff": "none"}}
    assert _errors("project", data)
    got, patch = renames.migrate("project", data)
    assert [(op["op"], op["path"]) for op in patch] == [("test", pointer), ("remove", pointer)]
    assert got == {"version": 1, "branch_strategy": section("plugin")}
    assert _errors("project", got) == []
    text = renames.old_keys_detail("project", data, tmp_path)
    assert text is not None and f"{pointer} は消す" in text


def test_依存の置き換え候補の設定は新しい設定に書けず_migrate_がそれだけを消す():
    """ほかの材料の設定は、値も並びも変えない（#7963）。"""
    pointer = "/materials/seeds/libraries"
    kept = {
        "needs": {"market": [{"name": "相手", "url": "https://example.com"}]},
        "seeds": {"environment": [{"name": "法令"}]},
        "deferred_milestones": ["後回し"],
    }
    data = {"version": 1, "materials": copy.deepcopy(kept)}
    data["materials"]["seeds"]["libraries"] = [{"name": "pytest", "ecosystem": "pypi", "alternatives": ["ward"]}]
    assert _errors("project", data)
    got, patch = renames.migrate("project", data)
    assert [(op["op"], op["path"]) for op in patch] == [("test", pointer), ("remove", pointer)]
    assert got == {"version": 1, "materials": kept} and _errors("project", got) == []
    with pytest.raises(branch_strategy.StrategyError, match=f"{pointer} は消す.*ndf settings migrate"):
        branch_strategy.of_project({**data, "branch_strategy": section("plugin")})


@pytest.mark.parametrize("key,value", [("doc_prs", "sprint"), ("integrate", "check")])
def test_読む所の無い_sprint_のキーは新しい設定に書けず_migrate_が消す(key: str, value: str):
    pointer = f"/branch_strategy/sprint/{key}"
    data = {"version": 1, "branch_strategy": section("plugin")}
    data["branch_strategy"]["sprint"][key] = value
    assert _errors("project", data)
    got, patch = renames.migrate("project", data)
    assert [(op["op"], op["path"]) for op in patch] == [("test", pointer), ("remove", pointer)]
    assert got == {"version": 1, "branch_strategy": section("plugin")} and _errors("project", got) == []
