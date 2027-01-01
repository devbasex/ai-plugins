"""設定・決定の記録・リポジトリの事実を読んで調べへ渡し、見つけたことをキーごとに返す（#7911）。"""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from git_sandbox import isolate_git
from ndf.core import settings
from ndf.domains.project.measure_ci import GhUnavailable
from ndf.domains.settings import decisions, findings, survey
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
