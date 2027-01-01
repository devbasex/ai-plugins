"""設定・決定の記録・リポジトリの事実を読んで調べへ渡し、見つけたことをキーごとに返す（#7911）。"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from git_sandbox import isolate_git
from ndf.core import settings
from ndf.domains.project.measure_ci import GhUnavailable
from ndf.domains.settings import decide, decisions, findings, survey
from phase_world import World

PHASE, SUBS, PATHS = "project.phase", "queue.sub_patrols", "run.review_paths"


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    isolate_git(tmp_path, monkeypatch)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(settings, "CONTAINER_MARKERS", ())
    return World(tmp_path)


def found(world: World, of_repo: bool = True) -> dict[str, list[survey.Finding]]:
    return findings.found_by_key(decisions.Survey(world.top), of_repo, time.monotonic() + 60, world.hub, "o/r")


def kinds(world: World, key: str) -> list[str]:
    return [one.kind for one in found(world).get(key, [])]


def test_github_release_is_evidence_against_the_initial_phase(world: World) -> None:
    world.commit(".ndf/project.json", text=json.dumps({"version": 1, "phase": "initial"}))
    assert survey.MISMATCH not in kinds(world, PHASE)
    world.hub.answers["repos/o/r/releases"] = [{"published_at": "2026-12-20T00:00:00Z"}]
    (one,) = [one for one in found(world)[PHASE] if one.kind == survey.MISMATCH]
    assert one.evidence == (survey.Evidence("リリース", 1, "GitHub の Releases"),)


@pytest.mark.parametrize(
    ("said", "invalid"), [("gh: Not Found (HTTP 404)", True), ("gh: API rate limit exceeded (HTTP 403)", False)], ids=["404", "403"]
)
def test_only_a_repository_github_does_not_find_is_invalid(world: World, said: str, invalid: bool) -> None:
    world.commit(".ndf/settings.json", text=json.dumps({"version": 1, "queue": {"sub_patrols": {"o/gone": {}}}}))
    world.hub.answers["repos/o/gone"] = GhUnavailable("gh が失敗した", said)
    assert (survey.INVALID in kinds(world, SUBS)) == invalid


def test_path_is_matched_against_files_not_committed_yet(world: World) -> None:
    world.commit(".ndf/settings.json", text=json.dumps({"version": 1, "run": {"review_paths": ["src/auth/*.py"]}}))
    assert survey.INVALID in kinds(world, PATHS)
    world.put("src/auth/login.py")
    assert survey.INVALID not in kinds(world, PATHS)


def test_gone_key_is_found_once_in_the_file_of_the_pc(world: World) -> None:
    gone = next(row.definition for row in settings.gone_keys().values() if settings.PC in row.definition.rules.scopes)
    data: dict[str, object] = {}
    at = data
    *parents, last = gone.key.split(".")
    for name in parents:
        at[name] = at = {}
    at[last] = 1
    path = settings.scope_dir({"XDG_CONFIG_HOME": str(world.base / "config")}) / "pc.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"version": 1, **data}), encoding="utf-8")
    world.commit("a.py")
    names = {key: [one.kind for one in seen] for key, seen in found(world, of_repo=False).items() if key not in settings.definitions()}
    assert names == {gone.key: [survey.GONE_KEY]}
    assert world.hub.asked == []


def test_repository_without_a_commit_has_only_the_facts_of_github(world: World) -> None:
    world.put("test_a.py")
    world.put(".ndf/project.json", text=json.dumps({"version": 1, "phase": "initial"}))
    world.hub.answers["repos/o/r/tags"] = GhUnavailable("gh が無い")
    world.hub.answers["repos/o/r/deployments"] = [{"created_at": "2026-12-20T00:00:00Z"}]
    assert survey.MISMATCH in kinds(world, PHASE) and survey.MISMATCH not in kinds(world, "project.test")


def test_open_upgrade_item_is_found_from_the_files_of_the_repository(world: World) -> None:
    world.commit("uv.lock")
    unfinished = [one for one in found(world)["worktree.deps.run"] if one.kind == survey.UNFINISHED]
    assert [one.evidence[0].value for one in unfinished] == ["worktree-deps"]


# --- 食い違いを知ったうえで決めた決定（#7965） ---

TEST, DEPS = "project.test", "worktree.deps.run"


@pytest.fixture
def known(world: World, monkeypatch: pytest.MonkeyPatch) -> World:
    """段階が初期で、リリースとテストと依存の lock があるリポジトリ。"""
    monkeypatch.delenv("CLAUDECODE", raising=False)
    world.hub.answers["repos/o/r/releases"] = [{"published_at": "2026-12-20T00:00:00Z"}]
    world.commit("test_a.py", "uv.lock")
    world.commit(".ndf/project.json", text=json.dumps({"version": 1, "phase": "initial"}))
    return world


def decided(world: World, order: decide.Order) -> dict[str, Any]:
    def read(seen: decisions.Survey) -> None:
        findings.read_repo_facts(seen, time.monotonic() + 60, world.hub, "o/r")

    return decide.decide_keys(world.top, order, "決めた人", None, read)


def decide_with(world: World, key: str, facts: Any) -> dict[str, Any]:
    return decided(world, decide.Order(key, "知ったうえで今の値にする", facts=json.dumps(facts)))


def listed(world: World) -> dict[str, dict[str, Any]]:
    """`ndf settings decisions` の、キー → 行。"""

    def look(seen: decisions.Survey, of_repo: bool) -> dict[str, list[survey.Finding]]:
        return findings.found_by_key(seen, of_repo, time.monotonic() + 60, world.hub, "o/r")

    return {row["key"]: row for row in decisions.decision_list(world.top, settings.REPO, None, look)["items"]}


def mismatch_facts(row: dict[str, Any]) -> list[dict[str, Any]]:
    return [one["facts"] for one in row.get("findings", []) if one["kind"] == survey.MISMATCH]


def test_decision_keeps_the_facts_of_the_mismatch_and_hides_it_until_they_change(known: World) -> None:
    before = listed(known)
    for key, facts in ((PHASE, {"release": "some"}), (TEST, {"tests": ["python"]})):
        assert mismatch_facts(before[key]) == [facts]
        assert decide_with(known, key, facts)["status"] == "ok"
        assert decisions.Survey(known.top).record.decisions[key]["premises"] == facts
    after = listed(known)
    assert [(after[key]["state"], mismatch_facts(after[key])) for key in (PHASE, TEST)] == [("decided", [])] * 2
    assert mismatch_facts(after[DEPS])  # 決めていないキーの食い違いは残る

    known.commit("a_test.go")
    changed = listed(known)
    assert (changed[TEST]["state"], changed[TEST]["review"]) == ("undecided", ["premise:tests"])
    assert mismatch_facts(changed[TEST]) == [{"tests": ["go", "python"]}]
    assert (changed[PHASE]["state"], mismatch_facts(changed[PHASE])) == ("decided", [])


def test_new_kind_of_trace_is_shown_with_all_facts_to_keep(known: World) -> None:
    decide_with(known, PHASE, {"release": "some"})
    known.hub.answers["repos/o/r/deployments"] = [{"created_at": "2026-12-20T00:00:00Z"}]
    (facts,) = mismatch_facts(listed(known)[PHASE])
    assert facts == {"release": "some", "deploy": "some"}
    decide_with(known, PHASE, facts)
    assert mismatch_facts(listed(known)[PHASE]) == []


@pytest.mark.parametrize(
    ("facts", "kind"),
    [({"weather": "some"}, "invalid"), ({"packages": "none"}, "invalid"), ({"release": "none"}, "refused"), (["release"], "invalid")],
    ids=["unknown", "unread", "different", "not-object"],
)
def test_fact_not_read_or_different_is_refused_and_nothing_is_written(known: World, facts: Any, kind: str) -> None:
    known.hub.answers["users/o/packages"] = GhUnavailable("gh が失敗した")
    got = decide_with(known, PHASE, facts)
    assert (got["status"], got["cause"]["kind"]) == ("stopped", kind)
    assert not (known.top / ".ndf/upgrades.json").exists()


def test_file_takes_facts_together_with_a_setting_premise(known: World) -> None:
    path = known.base / "asked.json"
    row = {"key": TEST, "reason": "手で流す", "premises": [f"setting:{PHASE}"], "facts": {"tests": ["python"]}}
    path.write_text(json.dumps({"decisions": [row]}), encoding="utf-8")
    assert decided(known, decide.Order(file=str(path)))["status"] == "ok"
    assert decisions.Survey(known.top).record.decisions[TEST]["premises"] == {f"setting:{PHASE}": "initial", "tests": ["python"]}
    refused = decided(known, decide.Order(file=str(path), facts="{}"))
    assert refused["cause"]["kind"] == "invalid"
