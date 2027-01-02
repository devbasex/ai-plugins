"""設定・決定の記録・リポジトリの事実を読んで調べへ渡し、見つけたことをキーごとに返す（#7911）。"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from git_sandbox import isolate_git
from ndf.core import settings
from ndf.domains.project import phase_facts as pf
from ndf.domains.project.measure_ci import GhUnavailable
from ndf.domains.settings import decide, decisions, findings, survey
from phase_world import World, pages_of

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
    assert one.evidence == (survey.Evidence("リリース", survey.SOME, "GitHub の Releases"),)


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


# --- GitHub の事実は、有無が決まる所までしか読まない（#8132） ---

TRACE = {
    "created_at": "2026-12-20T00:00:00Z",
    "commit": {"sha": "0" * 40},
    "repository": {"full_name": "o/r"},
    "user": {"login": "someone", "type": "User"},
}
# パッケージと Issue の一覧にあっても跡にならない行: ほかのリポジトリのパッケージと、bot の Issue
OTHER = {**TRACE, "repository": {"full_name": "o/other"}, "user": {"login": "robot", "type": "Bot"}}
LISTS = ("repos/o/r/releases", "repos/o/r/tags", "repos/o/r/deployments", "repos/o/r/environments", "users/o/packages", "repos/o/r/issues")
FAILED = GhUnavailable("gh が失敗した")
NO_TRACE = {"release": "none", "deploy": "none", "packages": "none", "outside_users": "none"}


def listed_pages(world: World) -> list[str]:
    """読んだ一覧とページ（読んだ順）。"""
    return [path.replace("per_page=100&", "") for path in world.hub.asked if "per_page=" in path]


def presence(world: World) -> dict[str, Any]:
    """有無だけを使う事実の、前提と比べる値。"""
    seen = decisions.Survey(world.top)
    findings.read_repo_facts(seen, time.monotonic() + 60, world.hub, "o/r")
    return {name: value for name, value in seen.facts.items() if name in NO_TRACE}


def without(name: str) -> dict[str, str]:
    return {fact: value for fact, value in NO_TRACE.items() if fact != name}


@pytest.fixture
def busy(world: World, monkeypatch: pytest.MonkeyPatch) -> World:
    """どの一覧も 5 ページある、段階が初期のリポジトリ。"""
    monkeypatch.delenv("CLAUDECODE", raising=False)
    world.commit(".ndf/project.json", text=json.dumps({"version": 1, "phase": "initial"}))
    world.hub.answers.update({name: pages_of([TRACE] * 499) for name in LISTS})
    return world


def test_lists_are_read_only_until_a_trace_is_found(busy: World) -> None:
    row = listed(busy)[PHASE]
    until = [
        "repos/o/r/releases?page=1",
        "repos/o/r/deployments?page=1",
        "users/o/packages?package_type=npm&page=1",
        "repos/o/r/collaborators?permission=push&page=1",
        "repos/o/r/issues?state=all&page=1",
    ]
    assert listed_pages(busy) == until
    (one,) = [one for one in row["findings"] if one["kind"] == survey.MISMATCH]
    assert one["facts"] == dict.fromkeys(NO_TRACE, "some")
    assert {trace["value"] for trace in one["evidence"]} == {"some"}  # 読んだ所までの件数を示さない

    busy.hub.asked.clear()
    assert decide_with(busy, PHASE, one["facts"])["status"] == "ok"
    assert listed_pages(busy) == until


def test_github_pages_leaves_the_deploy_lists_unread(busy: World) -> None:
    busy.hub.answers["repos/o/r"]["has_pages"] = True
    assert presence(busy)["deploy"] == "some"
    assert not [path for path in listed_pages(busy) if "deployments" in path or "environments" in path]


@pytest.mark.parametrize(
    ("name", "fact", "last"),
    [
        ("users/o/packages?package_type=maven", "packages", "users/o/packages?package_type=maven&page=2"),
        ("repos/o/r/issues", "outside_users", "repos/o/r/issues?state=all&page=2"),
    ],
    ids=["packages", "issues"],
)
def test_rows_that_are_not_traces_do_not_stop_reading(world: World, name: str, fact: str, last: str) -> None:
    world.hub.answers[name] = pages_of([OTHER] * 150 + [TRACE] * 300)
    assert presence(world) == {**NO_TRACE, fact: "some"}
    family = name.partition("?")[0]
    assert [path for path in listed_pages(world) if path.startswith(family)][-1] == last


@pytest.mark.parametrize(
    ("answers", "expected"),
    [
        ({}, NO_TRACE),
        ({"repos/o/r/tags": FAILED}, without("release")),
        ({"repos/o/r/releases": FAILED, "repos/o/r/tags": [TRACE]}, {**NO_TRACE, "release": "some"}),
        ({"repos/o/r/environments": FAILED}, without("deploy")),
        ({"users/o/packages?package_type=container": FAILED}, without("packages")),
        ({"repos/o/r/collaborators": FAILED}, without("outside_users")),
    ],
    ids=["all-read", "tags", "releases-but-a-tag", "environments", "one-package-type", "collaborators"],
)
def test_absence_needs_every_material_to_be_read(world: World, answers: dict[str, Any], expected: dict[str, str]) -> None:
    world.hub.answers.update(answers)
    assert presence(world) == expected


@pytest.mark.parametrize("names", [(), *((name,) for name in LISTS), LISTS])
def test_presence_is_the_same_as_from_the_full_counts(world: World, names: tuple[str, ...]) -> None:
    world.hub.answers.update({name: pages_of([OTHER] * 50 + [TRACE] * 200) for name in names})
    counted = survey.premise_values(pf.published_facts(world.top, time.monotonic() + 60, world.hub, "o/r"))
    assert presence(world) == counted
