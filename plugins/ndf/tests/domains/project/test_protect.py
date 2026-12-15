"""`ndf project protect`（設定から GitHub の ruleset を作り、ずれていれば直す。#6150）のテスト。

設定の形は `tests/fixtures/branch_strategy/` の trunk の plugin と、develop と main を持つ Web アプリを使う。
GitHub は名前 → ruleset・デプロイキー・secret を持つ偽物に差し替え、打った後の GitHub の状態で確かめる。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from ndf.adapters.github_limits import GitHubError
from ndf.core import branch_strategy as bs
from ndf.domains.project import cli, protect, protect_cli

from ._branch_strategy import C, git, make_repo

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "branch_strategy"
AI_PLUGINS_CHECKS = ["guard", "lint", "pytest", "runtime-smoke (claude)"]
DOCS_WORKFLOW = "on:\n  push:\n    branches: [main]\njobs:\n  publish:\n    steps:\n      - run: echo ${{ secrets.DOCS_DEPLOY_KEY }}\n"
PR_WORKFLOW = """on:
  pull_request:
jobs:
  test:
    name: unit-test
    runs-on: ubuntu-latest
  lint:
    runs-on: ubuntu-latest
  e2e:
    strategy:
      matrix:
        browser: [chromium]
"""
PUSH_WORKFLOW = "on:\n  push:\n    branches: [main]\njobs:\n  deploy:\n    runs-on: ubuntu-latest\n"


def _strategy(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _project(name: str, checks: list[str] | None = None) -> dict:
    project = {"version": 1, "branch_strategy": _strategy(name)}
    if checks is not None:
        project["ci"] = {"required_checks": checks}
    return project


def _rules(want: protect.Want) -> dict[str, dict]:
    return {r["type"]: r.get("parameters", {}) for r in want.rules}


# 2026-12-15 に ai-plugins から読んだ ruleset（GET /rulesets/<id>）。必須のチェックだけ短くした
AI_PLUGINS_MAIN = {
    "id": 22332172,
    "name": "protect main",
    "target": "branch",
    "enforcement": "active",
    "conditions": {"ref_name": {"exclude": [], "include": ["refs/heads/main"]}},
    "rules": [
        {"type": "deletion"},
        {"type": "non_fast_forward"},
        {
            "type": "pull_request",
            "parameters": {
                "required_approving_review_count": 0,
                "dismiss_stale_reviews_on_push": False,
                "required_reviewers": [],
                "require_code_owner_review": False,
                "require_last_push_approval": False,
                "required_review_thread_resolution": False,
                "require_extra_approval_for_unattributed_changes": True,
                "allowed_merge_methods": ["merge"],
            },
        },
        {
            "type": "required_status_checks",
            "parameters": {
                "strict_required_status_checks_policy": False,
                "do_not_enforce_on_create": False,
                "required_status_checks": [{"context": c} for c in reversed(AI_PLUGINS_CHECKS)],
            },
        },
        {
            "type": "merge_queue",
            "parameters": {
                "merge_method": "MERGE",
                "max_entries_to_build": 5,
                "min_entries_to_merge": 1,
                "max_entries_to_merge": 5,
                "min_entries_to_merge_wait_minutes": 0,
                "grouping_strategy": "ALLGREEN",
                "check_response_timeout_minutes": 60,
            },
        },
    ],
    "bypass_actors": [{"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "pull_request"}],
}
AI_PLUGINS_TAGS = {
    "id": 27418118,
    "name": "protect release tags",
    "target": "tag",
    "enforcement": "active",
    "conditions": {"ref_name": {"exclude": [], "include": ["refs/tags/ndf--v*"]}},
    "rules": [{"type": "update"}, {"type": "deletion"}],
    "bypass_actors": [],
}


class FakeHub:
    """ruleset・デプロイキー・secret を持つ GitHub の偽物。書き込みは `writes` に残す。"""

    repo = "o/r"

    def __init__(self, rulesets=(), keys=(), secrets=()):
        self.rulesets = {r["id"]: copy.deepcopy(r) for r in rulesets}
        self.keys = [dict(k) for k in keys]
        self.secrets = dict.fromkeys(secrets, "")
        self.writes: list[tuple[str, str]] = []

    def pages(self, path, query=None):
        if path.endswith("/rulesets"):
            return [{"id": i, "name": r["name"]} for i, r in self.rulesets.items()]
        assert path.endswith("/keys")
        return [dict(k) for k in self.keys]

    def rest(self, method, path, payload=None):
        tail = path.rsplit("/", 1)[-1]
        if method == "GET" and "/actions/secrets/" in path:
            if tail not in self.secrets:
                raise GitHubError("Not Found", 404)
            return {"name": tail}
        if method == "GET":
            return copy.deepcopy(self.rulesets[int(tail)])
        self.writes.append((method, path))
        if path.endswith("/rulesets"):
            new_id = max(self.rulesets, default=0) + 1
            self.rulesets[new_id] = {**copy.deepcopy(payload), "id": new_id}
            return self.rulesets[new_id]
        if "/rulesets/" in path:
            self.rulesets[int(tail)] = {**copy.deepcopy(payload), "id": int(tail)}
            return self.rulesets[int(tail)]
        if path.endswith("/keys"):
            key = {"id": 100 + len(self.writes), "title": payload["title"], "read_only": payload["read_only"]}
            self.keys.append(key)
            return key
        self.keys = [k for k in self.keys if k["id"] != int(tail)]
        return None


@pytest.fixture
def fake_secrets(monkeypatch):
    """キーの作成と secret の保存先を差し替える。置いた値を返す。"""
    placed: dict[str, str] = {}

    def put(repo, name, value):
        placed[name] = value

    monkeypatch.setattr(protect_cli, "key_pair", lambda title: ("ssh-ed25519 AAAA public", "PRIVATE-KEY-BODY"))
    monkeypatch.setattr(protect_cli, "put_secret", put)
    return placed


def _repo(tmp_path: Path, project: dict, workflows: dict[str, str]) -> Path:
    root = make_repo(tmp_path, {"project.json": project})
    for name, text in workflows.items():
        path = root / ".github" / "workflows" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    git(root, *C, "add", "-A")
    git(root, *C, "commit", "-q", "--allow-empty", "-m", "workflows")
    git(root, "remote", "add", "origin", "https://github.com/o/r.git")
    return root


def _run(capsys, monkeypatch, root: Path, hub: FakeHub, *args: str) -> tuple[int, dict, str]:
    monkeypatch.setattr(protect_cli, "protect_hub", lambda repo: hub)
    code = cli.main(["protect", "--root", str(root), *args])
    text = capsys.readouterr().out
    out = json.loads(text.strip().splitlines()[-1])
    assert out["tool"] == "project"  # 形が違えば emit が invalid の stopped に替える
    return code, out, text


def _wanted(project: dict, workflows: dict[str, str] | None = None, docs: bool = False) -> list[protect.Want]:
    return protect.wanted(bs.of_project(project), project, workflows or {}, docs)


def _plan(hub: FakeHub, project: dict, workflows: dict[str, str]) -> list[protect.Step]:
    docs = workflows.get(protect.DOCS_WORKFLOW)
    wants = _wanted(project, workflows, docs is not None)
    existing = protect_cli.rulesets_named(hub, {w.name for w in wants})
    state = protect_cli.docs_state(hub, docs) if docs is not None else None
    return protect.protect_steps(wants, existing, state)


# ── 設定の形ごとの中身 ──


def test_trunk_plugin_protects_production_with_merge_queue_and_the_plugin_tags():
    """trunk の plugin: 本番は merge queue（merge）・承認 0・設定の必須のチェック、タグはユニットの名前を入れた形。"""
    wants = _wanted(_project("plugin.json", AI_PLUGINS_CHECKS))
    main, tags = wants
    rules = _rules(main)
    assert (main.name, main.target, main.include) == ("protect main", "branch", ("refs/heads/main",))
    assert {"deletion", "non_fast_forward", "pull_request", "required_status_checks", "merge_queue"} == set(rules)
    assert rules["pull_request"]["required_approving_review_count"] == 0
    assert rules["pull_request"]["allowed_merge_methods"] == ["merge"]
    assert rules["merge_queue"]["merge_method"] == "MERGE"
    assert [c["context"] for c in rules["required_status_checks"]["required_status_checks"]] == AI_PLUGINS_CHECKS
    assert main.bypass == ({"actor_id": 5, "actor_type": "RepositoryRole", "bypass_mode": "pull_request"},)
    assert (tags.target, tags.include) == ("tag", ("refs/tags/example--v*",))
    assert {r["type"] for r in tags.rules} == {"update", "deletion"}


def test_web_develop_protects_main_without_queue_and_takes_checks_from_pull_request_workflows():
    """develop と main を持つ Web アプリ: 直接マージなので merge queue を作らず、必須のチェックは PR で動くジョブから決める。"""
    workflows = {".github/workflows/ci.yml": PR_WORKFLOW, ".github/workflows/deploy.yml": PUSH_WORKFLOW}
    main, tags = _wanted(_project("web-develop.json"), workflows)
    rules = _rules(main)
    assert main.include == ("refs/heads/main",)
    assert "merge_queue" not in rules
    assert rules["required_status_checks"]["strict_required_status_checks_policy"] is False
    assert [c["context"] for c in rules["required_status_checks"]["required_status_checks"]] == ["lint", "unit-test"]
    assert tags.include == ("refs/tags/v*",)


@pytest.mark.parametrize(
    ("change", "key", "value"),
    [
        ({"approval": {"target": "release_pr", "via": "review"}}, "required_approving_review_count", 1),
        ({"merge": {"actor": "ndf", "method": "direct", "commit": "squash", "admin": False}}, "allowed_merge_methods", ["squash"]),
    ],
)
def test_approval_and_merge_commit_follow_the_declaration(change, key, value):
    project = _project("web-develop.json", ["unit-test"])
    project["branch_strategy"].update(change)
    assert _rules(_wanted(project)[0])["pull_request"][key] == value


def test_strict_method_requires_up_to_date_branches_and_no_tag_makes_no_tag_ruleset():
    project = _project("web-develop.json", ["unit-test"])
    project["branch_strategy"]["merge"]["method"] = "strict"
    project["branch_strategy"]["release"]["tag"] = None
    wants = _wanted(project)
    assert [w.name for w in wants] == ["protect main"]
    assert _rules(wants[0])["required_status_checks"]["strict_required_status_checks_policy"] is True


# ── 今の ruleset との差 ──


def test_ai_plugins_current_rulesets_have_no_difference():
    """ai-plugins の今の 2 本は設定と差が無い（必須のチェックの並びが違っても同じ）。"""
    hub = FakeHub([AI_PLUGINS_MAIN, AI_PLUGINS_TAGS])
    project = _project("plugin.json", AI_PLUGINS_CHECKS)
    project["branch_strategy"]["release"]["plugin"] = "ndf"
    assert [s.kind for s in _plan(hub, project, {})] == [protect.Act.NO_CHANGE, protect.Act.NO_CHANGE]


def test_missing_rules_are_added_and_human_rules_and_rulesets_are_kept(tmp_path, capsys, monkeypatch):
    """足りない規則とチェックだけを足し、人が足した規則・チェック・ruleset は残す。"""
    main = copy.deepcopy(AI_PLUGINS_MAIN)
    main["rules"] = [r for r in main["rules"] if r["type"] != "merge_queue"] + [{"type": "required_linear_history"}]
    human = {**copy.deepcopy(AI_PLUGINS_TAGS), "id": 7, "name": "human rules"}
    hub = FakeHub([main, AI_PLUGINS_TAGS, human])
    project = _project("plugin.json", [*AI_PLUGINS_CHECKS, "e2e"])
    project["branch_strategy"]["release"]["plugin"] = "ndf"
    root = _repo(tmp_path, project, {})
    _, shown, _ = _run(capsys, monkeypatch, root, hub)
    code, out, _ = _run(capsys, monkeypatch, root, hub, "--digest", shown["metrics"]["digest"])
    assert code == 0 and out["metrics"]["applied"] is True
    got = {r["type"]: r.get("parameters", {}) for r in hub.rulesets[main["id"]]["rules"]}
    assert {"merge_queue", "required_linear_history"} <= set(got)
    contexts = [c["context"] for c in got["required_status_checks"]["required_status_checks"]]
    assert set(contexts) == {*AI_PLUGINS_CHECKS, "e2e"}
    assert hub.rulesets[7] == human


# ── 打つ・二度打つ ──


def test_new_repo_gets_all_rulesets_with_a_deploy_key_and_second_run_changes_nothing(tmp_path, capsys, monkeypatch, fake_secrets):
    """何も無いリポジトリへ打つと、本番・タグ・docs の ruleset とデプロイキー・secret を作る。二度目は何も変えない。"""
    hub = FakeHub()
    root = _repo(tmp_path, _project("plugin.json", ["pytest"]), {"docs-branch.yml": DOCS_WORKFLOW})
    code, shown, _ = _run(capsys, monkeypatch, root, hub)
    assert code == 0 and hub.writes == [] and shown["metrics"]["applied"] is False
    assert [i["kind"] for i in shown["items"]] == ["create", "create", "deploy_key", "create"]

    code, out, text = _run(capsys, monkeypatch, root, hub, "--digest", shown["metrics"]["digest"])
    assert code == 0 and out["metrics"]["applied"] is True
    assert {r["name"] for r in hub.rulesets.values()} == {"protect main", "protect release tags", "protect docs"}
    docs = next(r for r in hub.rulesets.values() if r["name"] == "protect docs")
    assert docs["bypass_actors"] == [{"actor_id": None, "actor_type": "DeployKey", "bypass_mode": "always"}]
    assert [(k["title"], k["read_only"]) for k in hub.keys] == [(protect.DOCS_KEY_TITLE, False)]
    assert fake_secrets == {protect.DOCS_SECRET: "PRIVATE-KEY-BODY"}
    assert "PRIVATE-KEY-BODY" not in text

    hub.secrets[protect.DOCS_SECRET] = ""
    before = list(hub.writes)
    code, again, _ = _run(capsys, monkeypatch, root, hub, "--digest", shown["metrics"]["digest"])
    assert code == 0 and {i["kind"] for i in again["items"]} == {"no_change"} and hub.writes == before


def test_stale_digest_changes_nothing(tmp_path, capsys, monkeypatch):
    hub = FakeHub()
    root = _repo(tmp_path, _project("web-develop.json", ["unit-test"]), {})
    code, out, _ = _run(capsys, monkeypatch, root, hub, "--digest", "0" * 16)
    assert code != 0 and out["status"] == "stopped" and hub.writes == []


def test_docs_ruleset_is_not_made_when_the_workflow_does_not_push_with_the_key():
    """docs-branch.yml がキーの secret を使わなければ、CI の push を止めないよう docs の ruleset とキーを作らない。"""
    workflows = {protect.DOCS_WORKFLOW: "on: push\njobs: {}\n"}
    steps = _plan(FakeHub(), _project("plugin.json", ["pytest"]), workflows)
    assert [(s.kind, s.name) for s in steps][-1] == (protect.Act.REFUSED, protect.DOCS_RULESET)
    assert "deploy_key" not in {s.kind for s in steps} and protect.steps_digest(steps) == protect.steps_digest(steps[:-1])
