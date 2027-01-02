"""`ndf project phase`: リポジトリの段階を決める事実・判定・推す値・質問の下書き（#7714）。

GitHub は偽の応答に差し替え、git は使い捨てのリポジトリを使う。
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import git_sandbox
import pytest
from ask_forms import assert_headed
from git_sandbox import sh
from phase_world import NOW, SCOPE_403, Hub, World, pages_of

from ndf.core import approval_route, places
from ndf.domains.ask import brief
from ndf.domains.ask import cli as ask_cli
from ndf.domains.project import cli
from ndf.domains.project import phase_facts as pf
from ndf.domains.project import phase_judge as pj
from ndf.domains.project.measure_ci import GhUnavailable
from ndf.domains.settings import write

RULES = pf.phase_rules()
OLD, RECENT = "2026-08-01T00:00:00Z", "2026-12-20T00:00:00Z"


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    return World(tmp_path)


def _facts(**changed: pf.Fact) -> dict[str, pf.Fact]:
    """新しいリポジトリの事実に、`changed` を重ねたもの。"""
    counts = {name: pf.Fact(0) for name in (pf.COMMITS, pf.AUTHORS, pf.FILES, pf.PROGRAM_FILES, *pf.TRACES, pf.OUTSIDE_USERS)}
    lists = {name: pf.Fact([]) for name in (pf.DEPLOY_FILES, pf.PACKAGE_FILES, pf.ANY_PACKAGE_FILES)}
    setting = {pf.PHASE: pf.Fact(), pf.DECLINED: pf.Fact(False), pf.AUTO_WRITTEN: pf.Fact()}
    repo = {pf.REPOSITORY: pf.Fact("o/r"), pf.FORK: pf.Fact(False), pf.ARCHIVED: pf.Fact(False), pf.CAN_PUSH: pf.Fact(True)}
    return {**setting, **counts, **lists, **repo, **changed}


def _judge(**changed: pf.Fact) -> pj.Judged:
    return pj.judge_phase(_facts(**changed), RULES, NOW)


# --- 新しいかほとんど空 ---


@pytest.mark.parametrize(
    ("name", "top"), [(pf.COMMITS, 10), (pf.PROGRAM_FILES, 5), (pf.FILES, 50)], ids=["commits", "program_files", "files"]
)
def test_almost_empty_holds_up_to_each_limit(name: str, top: int) -> None:
    assert _judge(**{name: pf.Fact(top)}).verdict == pj.NEW
    assert _judge(**{name: pf.Fact(top + 1)}).verdict == pj.EXISTING


@pytest.mark.parametrize("trace", pf.TRACES)
def test_a_single_trace_of_publishing_is_not_new(trace: str) -> None:
    assert _judge(**{trace: pf.Fact(1)}).verdict == pj.EXISTING


def test_a_repository_without_any_ndf_setting_is_new_and_initial_is_recommended(world: World) -> None:
    world.commit("README.md", "a.py")
    world.push()
    judged = world.judged()
    assert (judged.verdict, judged.recommended) == (pj.NEW, "initial")
    assert "コミット 1 個" in judged.reason


@pytest.mark.parametrize("path", [".github/workflows/ci.yml", "infra/main.tf", "fly.toml"])
def test_a_deploy_setting_or_a_workflow_is_not_new(world: World, path: str) -> None:
    world.commit(path)
    world.push()
    assert world.judged().verdict == pj.EXISTING


def test_commits_only_on_this_machine_are_counted(world: World) -> None:
    world.commit("README.md", times=11)
    assert world.judged().verdict == pj.EXISTING


def test_another_remote_branch_is_counted_without_changing_the_local_references(world: World) -> None:
    world.commit("README.md")
    world.push()
    sh(world.top, "checkout", "-q", "-b", "dev")
    world.commit(times=11)
    world.push("dev")
    sh(world.base, "clone", "-q", "--single-branch", str(world.base / "hub.git"), "other")
    world.top = world.base / "other"
    before = sh(world.top, "for-each-ref")
    assert world.judged().verdict == pj.EXISTING
    assert sh(world.top, "for-each-ref") == before


def test_untracked_files_are_counted_and_ignored_ones_are_not(world: World) -> None:
    world.put(".gitignore", text="ignored/\n")
    world.put(*(f"ignored/{i}.py" for i in range(9)), *(f"日本語{i}.py" for i in range(5)))
    assert world.facts()[pf.PROGRAM_FILES].value == 5
    assert world.judged().verdict == pj.NEW
    world.put("one-more.py")
    assert world.judged().verdict == pj.EXISTING


def test_vendored_programs_count_only_in_the_total(world: World) -> None:
    world.commit(*(f"node_modules/m/{i}.js" for i in range(9)), "node_modules/m/package.json")
    facts = world.facts()
    assert (facts[pf.PROGRAM_FILES].value, facts[pf.FILES].value, facts[pf.ANY_PACKAGE_FILES].value) == (0, 10, [])


def test_files_from_the_template_are_not_counted(world: World) -> None:
    names = [f"{i}.py" for i in range(9)] + [".github/workflows/ci.yml"]
    world.commit(*names)
    world.push()
    blob = sh(world.top, "rev-parse", "HEAD:0.py").strip()
    world.hub.answers["repos/o/r"]["template_repository"] = {"full_name": "o/t"}
    world.hub.answers["repos/o/t"] = {"tree": [{"path": n, "type": "blob", "sha": blob} for n in names]}
    assert world.judged().verdict == pj.NEW
    world.put(*names[:6], text="changed\n")  # 書き換えたものは、ひな型から来たものでない
    assert world.facts()[pf.PROGRAM_FILES].value == 6
    world.hub.answers["repos/o/t"] = GhUnavailable("x")
    assert world.judged().verdict == pj.EXISTING


@pytest.mark.parametrize(
    "gone",
    [[".github/workflows/ci.yml"], ["Dockerfile"], [f"{i}.py" for i in range(6)], [f"{i}.txt" for i in range(51)]],
    ids=["workflow", "package", "programs", "files"],
)
def test_template_files_deleted_without_staging_are_not_counted(world: World, gone: list[str]) -> None:
    world.commit(*gone)
    world.push()
    blob = sh(world.top, "rev-parse", f"HEAD:{gone[0]}").strip()
    world.hub.answers["repos/o/r"]["template_repository"] = {"full_name": "o/t"}
    world.hub.answers["repos/o/t"] = {"tree": [{"path": n, "type": "blob", "sha": blob} for n in gone]}
    assert world.judged().verdict == pj.NEW
    _delete(world, *gone)
    facts = world.facts()
    assert (facts[pf.FILES].value, facts[pf.PROGRAM_FILES].value) == (0, 0)
    assert (facts[pf.DEPLOY_FILES].value, facts[pf.PACKAGE_FILES].value) == ([], [])
    assert world.judged().verdict == pj.NEW


def test_staged_files_deleted_before_a_commit_are_not_counted(world: World) -> None:
    world.commit("README.md")
    names = ["a.py", ".github/workflows/ci.yml", "Dockerfile"]
    world.put(*names)
    sh(world.top, "add", "-A")
    _delete(world, *names)
    facts = world.facts()
    assert (facts[pf.FILES].value, facts[pf.PROGRAM_FILES].value) == (1, 0)
    assert [facts[name].value for name in (pf.DEPLOY_FILES, pf.PACKAGE_FILES, pf.ANY_PACKAGE_FILES)] == [[], [], []]


def test_a_deleted_workflow_still_on_a_branch_is_counted(world: World) -> None:
    world.commit(".github/workflows/ci.yml")
    world.push()
    _delete(world, ".github/workflows/ci.yml")
    assert world.judged().verdict == pj.EXISTING


def _delete(world: World, *paths: str) -> None:
    """作業中の木から消す（stage しない）。"""
    for path in paths:
        (world.top / path).unlink()


def test_moved_history_is_counted(world: World) -> None:
    sh(world.base, "init", "-q", "-b", "main", "old")
    for _ in range(11):
        sh(world.base / "old", "commit", "-q", "--allow-empty", "-m", "old")
    sh(world.top, "pull", "-q", str(world.base / "old"), "main")
    world.push()
    assert world.judged().verdict == pj.EXISTING


# --- 調べきれない ---


def test_a_shallow_clone_is_unknown_and_never_zero(world: World) -> None:
    world.commit("README.md", times=3)
    world.push()
    sh(world.base, "clone", "-q", "--depth", "1", f"file://{world.base / 'hub.git'}", "shallow")
    world.top = world.base / "shallow"
    assert (world.judged().verdict, world.facts()[pf.COMMITS].value) == (pj.UNKNOWN, None)


def test_an_unreachable_remote_is_unknown(world: World) -> None:
    world.commit("README.md")
    sh(world.top, "remote", "set-url", "origin", str(world.base / "gone.git"))
    assert world.judged().verdict == pj.UNKNOWN


def test_a_remote_outside_github_is_unknown(world: World) -> None:
    world.commit("README.md")
    world.push()
    facts = pf.collect_facts(world.top, time.monotonic() + 60, world.hub)
    assert pj.judge_phase(facts, RULES, NOW).verdict == pj.UNKNOWN


def test_past_the_deadline_is_unknown(world: World) -> None:
    world.commit("README.md")
    facts = pf.collect_facts(world.top, time.monotonic() - 1, world.hub, "o/r")
    assert pj.judge_phase(facts, RULES, NOW).verdict == pj.UNKNOWN


@pytest.mark.parametrize("part", ["", "/releases", "/tags", "/deployments", "/environments"])
@pytest.mark.parametrize("answer", [GhUnavailable("届かない"), "欠けた応答"], ids=["error", "broken"])
def test_any_unread_part_of_github_is_unknown(world: World, part: str, answer: Any) -> None:
    world.commit("README.md")
    world.push()
    world.hub.answers[f"repos/o/r{part}"] = answer
    judged = world.judged()
    assert (judged.verdict, judged.recommended) == (pj.UNKNOWN, None)


def test_no_remote_means_nothing_was_published(world: World) -> None:
    world.commit("README.md")
    sh(world.top, "remote", "remove", "origin")
    world.hub.answers.clear()  # GitHub を読まない
    assert world.judged().verdict == pj.NEW


# --- パッケージ ---


def _no_scope() -> GhUnavailable:
    return GhUnavailable("gh が失敗した", SCOPE_403)


def test_the_missing_packages_scope_does_not_block_and_is_told(world: World) -> None:
    world.commit("README.md")
    world.push()
    world.hub.answers["users/o/packages"] = _no_scope()
    judged = world.judged()
    assert (judged.verdict, judged.recommended) == (pj.NEW, "initial")
    assert "確かめていない" in judged.reason and "確かめていない" in judged.why
    assert not world.facts()[pf.PACKAGES].read


@pytest.mark.parametrize("where", ["main", "dev", "private"])
def test_the_missing_packages_scope_with_a_definition_on_any_branch_is_unknown(world: World, where: str) -> None:
    world.commit("README.md")
    world.push()
    if where == "dev":
        sh(world.top, "checkout", "-q", "-b", "dev")
    if where == "private":
        world.commit("package.json", text='{"private": true}')
    else:
        world.commit("Dockerfile")
    world.push(sh(world.top, "branch", "--show-current").strip())
    sh(world.top, "checkout", "-q", "main")
    world.hub.answers["users/o/packages"] = _no_scope()
    assert world.judged().verdict == pj.UNKNOWN


def test_initial_is_recommended_with_a_note_when_only_a_definition_leaves_it_unknown() -> None:
    names = pf.Fact(["Dockerfile"])
    unlisted = pf.Fact(why="権限が無い", scope=pf.PACKAGES_SCOPE)
    given = {pf.PACKAGE_FILES: names, pf.ANY_PACKAGE_FILES: names, pf.PACKAGES: unlisted}
    judged = _judge(**given)
    assert (judged.verdict, judged.recommended) == (pj.UNKNOWN, "initial")
    assert "確かめられなかった" in judged.why
    assert _judge(**given, **{pf.COMMITS: pf.Fact(200)}).recommended is None


@pytest.mark.parametrize(
    "said",
    [
        'gh: API rate limit exceeded (HTTP 403)\ngh: This API operation needs the "read:packages" scope.',
        "gh: Resource protected by organization SAML enforcement. (HTTP 403)",
        "gh: Server Error (HTTP 500)",
    ],
    ids=["rate-limit", "sso", "server-error"],
)
def test_other_failures_of_the_package_list_are_unknown(world: World, said: str) -> None:
    world.commit("README.md")
    world.push()
    world.hub.answers["users/o/packages"] = GhUnavailable("gh が失敗した", said)
    assert world.judged().verdict == pj.UNKNOWN


def test_a_package_definition_is_unknown_unless_it_is_private(world: World) -> None:
    world.commit("package.json", text='{"private": true}')
    assert world.judged().verdict == pj.NEW
    world.put("package.json", text="{}")
    judged = world.judged()
    assert (judged.verdict, judged.recommended) == (pj.UNKNOWN, "initial")


def test_only_packages_of_this_repository_are_traces(world: World) -> None:
    world.commit("README.md")
    row = {"created_at": OLD, "updated_at": RECENT}
    world.hub.answers["users/o/packages"] = [{**row, "repository": {"full_name": "o/other"}}, row]
    assert world.judged().verdict == pj.NEW
    world.hub.answers["users/o/packages"] = [{**row, "repository": {"full_name": "o/r"}}]
    assert world.judged().verdict == pj.EXISTING


# --- 対象外 ---


@pytest.mark.parametrize("change", [{"fork": True}, {"archived": True}, {"permissions": {"push": False}}], ids=["fork", "archived", "read"])
def test_a_repository_we_do_not_own_is_skipped(world: World, change: dict[str, Any]) -> None:
    world.commit("README.md")
    world.push()
    world.hub = Hub(**change)
    assert world.judged().verdict == pj.SKIPPED


@pytest.mark.parametrize("phase", ["initial", "early", "production"])
def test_a_declared_phase_is_skipped_even_when_only_the_remote_has_it(world: World, phase: str) -> None:
    world.commit("README.md")
    world.commit(".ndf/project.json", text=json.dumps({"version": 1, "phase": phase}))
    world.push()
    assert world.judged().verdict == pj.SKIPPED
    sh(world.top, "reset", "-q", "--hard", "HEAD~1")
    assert world.judged().verdict == pj.SKIPPED


def test_a_declined_phase_is_skipped(world: World) -> None:
    row = {"state": "declined", "reason": "決めない"}
    world.commit(".ndf/upgrades.json", text=json.dumps({"version": 1, "items": {"phase": row}}))
    assert world.judged().verdict == pj.SKIPPED


def test_a_taken_back_automatic_phase_is_skipped(world: World) -> None:
    world.commit("README.md")
    world.commit(".ndf/project.json", text='{"version": 1, "phase": "initial"}', message=f"段階を決めた\n\n{pf.AUTO_TRAILER}")
    sh(world.top, "revert", "--no-edit", "HEAD")
    world.push()
    judged = world.judged()
    assert judged.verdict == pj.SKIPPED and "取り消" in judged.reason


# --- 推す値 ---


def _used(first: datetime, last: datetime, people: int) -> pj.Judged:
    release = pf.Fact(6, first=first.isoformat(), last=last.isoformat())
    return _judge(**{pf.COMMITS: pf.Fact(200), pf.RELEASES: release, pf.OUTSIDE_USERS: pf.Fact(people)})


def test_production_is_recommended_only_with_long_recent_publishing_and_three_outside_people() -> None:
    line, second = timedelta(days=90), timedelta(seconds=1)
    assert _used(NOW - line, NOW, 3).recommended == "production"
    assert _used(NOW - line, NOW, 2).recommended == "early"
    assert _used(NOW - line + second, NOW, 3).recommended == "early"
    assert _used(NOW - 2 * line, NOW - line, 3).recommended == "production"
    assert _used(NOW - 2 * line, NOW - line - second, 3).recommended == "early"


def test_the_reason_names_the_facts_it_used() -> None:
    judged = _used(NOW - timedelta(days=200), NOW, 4)
    assert "リリース 6 件" in judged.why and "4 人" in judged.why


def test_initial_is_recommended_for_a_large_repository_without_traces() -> None:
    assert _judge(**{pf.COMMITS: pf.Fact(200)}).recommended == "initial"


def test_keeping_is_recommended_when_something_is_unread() -> None:
    judged = _judge(**{pf.COMMITS: pf.Fact(200), pf.DEPLOYMENTS: pf.Fact(why="届かない")})
    assert judged.recommended is None and "届かない" in judged.why


def test_outside_people_are_neither_writers_nor_bots(world: World) -> None:
    def user(login: str, kind: str = "User") -> dict[str, Any]:
        return {"login": login, "type": kind}

    writers, others = [user("o")], [user("a"), user("a"), user("b"), user("ci[bot]", "Bot")]
    world.commit("README.md")
    world.hub.answers["repos/o/r/issues"] = [{"user": u} for u in (*writers, *others)]
    world.hub.answers["repos/o/r/collaborators"] = writers
    assert world.facts()[pf.OUTSIDE_USERS].value == 2


def test_release_dates_come_from_the_records(world: World) -> None:
    world.commit("README.md")
    rows = [{"created_at": RECENT, "published_at": None}, {"created_at": RECENT, "published_at": OLD}]
    world.hub.answers["repos/o/r/releases"] = rows
    fact = world.facts()[pf.RELEASES]
    assert (fact.value, fact.first, fact.last) == (2, OLD, RECENT)


# --- コマンド ---


@pytest.fixture
def local(world: World, monkeypatch: pytest.MonkeyPatch) -> World:
    """リモートの無いリポジトリ（コマンドの全体を、GitHub を読まずに通す）。"""
    sh(world.top, "remote", "remove", "origin")
    monkeypatch.chdir(world.top)
    monkeypatch.setenv("NDF_STATE_HOME", str(world.base / "state"))
    monkeypatch.delenv("NDF_ASK_SCREEN", raising=False)
    return world


def _phase(capsys: pytest.CaptureFixture[str], last_result: Any) -> dict[str, Any]:
    assert cli.main(["phase"]) == 0
    return last_result(capsys.readouterr().out)["items"][0]


@pytest.mark.parametrize(("commits", "verdict"), [(1, "new"), (11, "existing")])
def test_phase_returns_a_question_which_ask_accepts_and_stops_nothing(
    local: World, capsys, last_result, commits: int, verdict: str
) -> None:
    """質問は事実・推す値・選ぶと変わることを持つ。出しても設定・ファイル・承認の道筋は変わらず、ほかの作業は止まらない。"""
    local.commit("README.md", times=commits)
    before = (sh(local.top, "status", "--porcelain"), sh(local.top, "for-each-ref"))
    item = _phase(capsys, last_result)
    question = item["question"]
    assert (item["verdict"], item["recommended"]["value"]) == (verdict, "initial")
    assert_headed(
        brief.headed({**question, "evidence": []}),
        "リポジトリの段階で決める",
        "今の設定のまま進める",
        "このリポジトリの段階を、どれにするか",
    )
    assert {w["value"] for w in question["setting"]["writes"] if "value" in w} == {"initial", "early", "production"}
    assert ".ndf/upgrades.json" in question["happens_next"] and "公開のリポジトリ" in question["happens_next"]
    initial = next(o for o in question["options"] if "initial" in o["label"])
    assert approval_route.said_of({"phase": "initial"}) in initial["changes"]
    assert any(f"コミット {commits} 個" in row for row in question["findings"])
    assert cli.main(["approval"]) == 0
    route = last_result(capsys.readouterr().out)["items"]
    given = local.base / "question.json"
    given.write_text(json.dumps(question), encoding="utf-8")
    assert ask_cli.main(["open", "--language", "ja", "--file", str(given)]) == 0
    capsys.readouterr()
    assert cli.main(["approval"]) == 0
    assert last_result(capsys.readouterr().out)["items"] == route
    assert (sh(local.top, "status", "--porcelain"), sh(local.top, "for-each-ref")) == before


def test_the_front_does_not_change_the_result(local: World, capsys, last_result, monkeypatch: pytest.MonkeyPatch) -> None:
    local.commit("README.md")
    without = _phase(capsys, last_result)
    monkeypatch.setenv("NDF_ASK_SCREEN", "1")
    monkeypatch.setenv("NDF_FACTORY_RUN", "1")
    assert _phase(capsys, last_result) == without


def test_phase_fails_only_on_broken_settings(local: World, capsys, last_result) -> None:
    local.put(".ndf/project.json", text="{")
    assert cli.main(["phase"]) == 2
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "invalid"


def test_the_settings_record_keeps_an_optional_reason(local: World) -> None:
    row = {"action": "set", "scope": "repo", "key": "project.phase", "by": "t", "after": "initial"}
    for more in ({}, {"reason": "コミット 1 個"}):
        write.record_change({**row, **more}, local.top / ".ndf/project.json", {"key": "project.phase"})
    path = places.file_path("settings-changes", local.top)
    kept = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert ["reason" in r for r in kept] == [False, True]


# --- 設定の調べが使う事実（#7909） ---


def _setting_facts(world: World, commit: str = "main") -> dict[str, pf.Fact]:
    return pf.collect_setting_facts(world.top, commit, time.monotonic() + 60, world.hub, "o/r", [[pf.RELEASES]])


def test_setting_facts_show_kinds_with_the_first_file(world: World) -> None:
    world.commit(
        "src/a.py", "tests/test_a.py", "tests/test_b.py", "docs/a.md", "web/package-lock.json", "node_modules/x/yarn.lock", "fly.toml"
    )
    world.commit(".github/workflows/ci.yml", text="run: uv run pytest -q\n")
    world.commit(".github/workflows/lint.yml", text="run: ruff check\n")
    facts = _setting_facts(world)
    assert {name: facts[name].value for name in pf.FOR_SETTINGS} == {
        pf.LANGUAGES: {"python": "src/a.py"},
        pf.LOCK_FILES: {"npm": "web/package-lock.json"},
        pf.CI_FILES: {"github-actions": ".github/workflows/ci.yml"},
        pf.TEST_FILES: {"python": "tests/test_a.py"},
        pf.TEST_WORKFLOWS: {"github-actions": ".github/workflows/ci.yml"},
        pf.DOC_PLACES: {"docs": "docs/a.md"},
        pf.RELEASE_FILES: {"deploy": "fly.toml"},
    }
    assert facts[pf.RELEASES] == pf.Fact(0)


def test_ci_that_does_not_test_or_release_is_only_ci(world: World) -> None:
    world.commit(".github/workflows/lint.yml", text="run: ruff check\n")
    facts = _setting_facts(world)
    assert [facts[name].value for name in (pf.TEST_WORKFLOWS, pf.RELEASE_FILES)] == [{}, {}]


def test_setting_facts_of_an_unreadable_commit_are_unread(world: World) -> None:
    world.commit("a.py")
    facts = _setting_facts(world, "no-such-branch")
    assert not any(facts[name].read for name in pf.FOR_SETTINGS) and facts[pf.RELEASES].read


def test_setting_facts_stay_out_of_the_phase_facts(world: World) -> None:
    world.commit("a.py", "tests/test_a.py", "uv.lock")
    world.push()
    assert set(world.facts()) == {pf.PHASE, pf.DECLINED, pf.AUTO_WRITTEN, *pf.FROM_GIT, *pf.FROM_GITHUB}
    assert world.judged().verdict == pj.NEW


def test_phase_facts_count_every_page(world: World) -> None:
    """設定の調べが有無だけを読んでも（#8132）、段階の材料は数と期間の全部を読む。"""
    world.commit("a.py")
    days = [f"2026-{month:02}-{day:02}T00:00:00Z" for month in range(1, 13) for day in range(1, 21)]
    dated = [{"created_at": day, "published_at": day, "commit": {"sha": "0" * 40}, "repository": {"full_name": "o/r"}} for day in days]
    for name in ("repos/o/r/releases", "repos/o/r/tags", "repos/o/r/deployments", "repos/o/r/environments"):
        world.hub.answers[name] = pages_of(dated)
    world.hub.answers["users/o/packages?package_type=npm"] = pages_of(dated)
    world.hub.answers["repos/o/r/issues"] = pages_of([{"user": {"login": f"u{n}", "type": "User"}} for n in range(240)])
    facts = world.facts()
    counted = {name: facts[name].value for name in (*pf.TRACES, pf.OUTSIDE_USERS) if name != pf.PAGES}
    assert counted == dict.fromkeys(counted, 240)
    dates = (pf.RELEASES, pf.DEPLOYMENTS, pf.ENVIRONMENTS, pf.PACKAGES)
    assert {(facts[name].first, facts[name].last, facts[name].more) for name in dates} == {(days[0], days[-1], False)}
