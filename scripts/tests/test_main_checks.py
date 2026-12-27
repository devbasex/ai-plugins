"""main の全体の検査を 1 日 3 回の定期と手動にまとめ、Pull Request の古い実行を取り消すワークフローの形（#6819）。"""

from __future__ import annotations

import importlib.util
import json
import os
import shlex
import subprocess
from pathlib import Path

import pytest
from ruamel.yaml import YAML

REPO = Path(__file__).resolve().parents[2]
WORKFLOWS = REPO / ".github" / "workflows"
FULL_CHECKS = {"pytest.yml", "runtime-plugin-smoke.yml", "runtime-plugin-validate.yml", "script-structure.yml", "lint.yml"}
READ_LEVELS = {"none": 0, "read": 1, "write": 2}


def load(name: str) -> dict:
    return YAML(typ="safe").load((WORKFLOWS / name).read_text(encoding="utf-8"))


MAIN = load("main-checks.yml")


def pushed() -> set[str]:
    return {p.name for p in WORKFLOWS.glob("*.yml") if "push" in load(p.name)["on"]}


def test_only_delivery_and_documents_run_on_push_to_main():
    assert pushed() == {"release-cd.yml", "docs-branch.yml", "docs-pages.yml"}


def test_full_checks_run_three_times_a_day_and_by_hand():
    assert set(MAIN["on"]) == {"schedule", "workflow_dispatch"}
    [entry] = MAIN["on"]["schedule"]
    minute, hours, *days = entry["cron"].split()
    assert minute != "0" and len(hours.split(",")) == 3 and days == ["*", "*", "*"]
    called = {job["uses"].rsplit("/", 1)[1] for job in MAIN["jobs"].values() if "uses" in job}
    assert called == FULL_CHECKS
    assert all("workflow_call" in load(name)["on"] for name in FULL_CHECKS)


def test_caller_grants_every_permission_the_called_jobs_ask_for():
    """足りない権限を呼ばれる側のジョブが求めると、GitHub はワークフロー全体を起動の失敗にする。"""
    granted = MAIN["permissions"]
    for name in FULL_CHECKS:
        wf = load(name)
        for asked in [wf.get("permissions") or {}, *(job.get("permissions") or {} for job in wf["jobs"].values())]:
            for scope, level in asked.items():
                assert READ_LEVELS[granted.get(scope, "none")] >= READ_LEVELS[level], (name, scope)


def test_pull_request_checks_cancel_the_run_of_the_older_push():
    groups = []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        wf = load(path.name)
        if "pull_request" not in wf["on"] or path.name == "deps-weekly.yml":  # deps-weekly.yml は PR のジョブの側に持つ
            continue
        got = wf["concurrency"]
        prefix, _, key = got["group"].partition("-${{ ")
        assert key == "github.event_name == 'pull_request' && github.event.pull_request.number || github.run_id }}", path.name
        assert got["cancel-in-progress"] == "${{ github.event_name == 'pull_request' }}", path.name
        groups.append(prefix)
    # 1 つの実行から呼ばれたワークフローどうしが同じ組に入ると、互いを取り消す
    assert len(groups) == len(set(groups)) == 6 and not any("${{" in g for g in groups)


def test_every_check_job_has_a_time_limit_of_at_most_15_minutes():
    """上限を書かないジョブは GitHub の既定の 360 分まで止まり、CI の時間の見張りも効かない（#7417）。"""
    # 必須のチェックは merge queue でも走るので、merge_group を持つワークフローがすべてを含む
    names = {p.name for p in WORKFLOWS.glob("*.yml") if "merge_group" in load(p.name)["on"]} | {"main-checks.yml"}
    assert names >= FULL_CHECKS | {"glossary.yml"}
    limits = {(name, key): job.get("timeout-minutes") for name in names for key, job in load(name)["jobs"].items() if "steps" in job}
    assert {at: got for at, got in limits.items() if not (isinstance(got, int) and 0 < got <= 15)} == {}


@pytest.mark.parametrize(("answer", "skip"), [("echo 1", True), ("echo 0", False), ("echo 'HTTP 502' >&2; exit 1", False)])
def test_scheduled_run_is_skipped_only_when_the_commit_already_passed(tmp_path: Path, answer: str, skip: bool):
    [step] = MAIN["jobs"]["decide"]["steps"]
    assert step["if"] == "github.event_name == 'schedule'"  # 手動の回は省かない
    gh = tmp_path / "gh"
    gh.write_text(f'#!/bin/sh\necho "$@" > "{tmp_path}/args"\n{answer}\n', encoding="utf-8")
    gh.chmod(0o755)
    out = tmp_path / "out"
    out.touch()
    env = {
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "GITHUB_OUTPUT": str(out),
        "GITHUB_REPOSITORY": "o/r",
        "GITHUB_SHA": "abc",
        "GITHUB_REF_NAME": "main",
    }
    subprocess.run(["bash", "-e", "-c", step["run"]], env=env, check=True, capture_output=True)
    assert (out.read_text() == "skip=true\n") is skip
    assert "main-checks.yml/runs?head_sha=abc&branch=main&status=success" in (tmp_path / "args").read_text()


def test_only_a_failed_scheduled_run_is_reported():
    job = MAIN["jobs"]["report"]
    checks = {key for key, spec in MAIN["jobs"].items() if "uses" in spec}
    assert set(job["needs"]) == checks
    assert "github.event_name == 'schedule'" in job["if"] and "'failure'" in job["if"]
    assert job["permissions"]["issues"] == "write"


def reporter(monkeypatch, listed: list[dict]):
    """`runtime-smoke-latest.py` と、`gh` の偽物が受けた呼び出し（引数・標準入力）。開いている課題は `listed`。"""
    spec = importlib.util.spec_from_file_location("runtime_smoke_latest_checks", REPO / "scripts" / "runtime-smoke-latest.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    calls: list[tuple[list[str], str]] = []

    def gh(args, stdin=None):
        calls.append((args, stdin))
        return json.dumps(listed)

    monkeypatch.setattr(mod, "run_gh", gh)
    return mod, calls


@pytest.mark.parametrize("listed", [[], [{"number": 5}]], ids=["create", "comment"])
def test_failed_run_opens_one_issue_shared_with_ndf_supervisor(monkeypatch, listed):
    """ワークフローの渡す題で打つ。題は `ndf supervisor` が同じ失敗で起票するものと同じで、開いた Issue があればコメントにする。"""
    run = MAIN["jobs"]["report"]["steps"][-1]["run"]
    title = run.split('--title "')[1].split('"')[0]
    base_guard = (REPO / "plugins/ndf/src/ndf/domains/queue/base_guard.py").read_text(encoding="utf-8")
    assert title.replace("main", "{red['branch']}") in base_guard

    mod, calls = reporter(monkeypatch, [{**i, "title": title} for i in listed])
    results = {"python-tests": {"result": "failure"}, "lint": {"result": "success"}, "script-structure": {"result": "cancelled"}}
    argv = ["report-checks", "--title", title, "--run-url", "https://example.invalid/1", "--sha", "abc", "--results", json.dumps(results)]
    assert mod.main([*argv, "--repo", "o/r"]) == 0
    [(args, body)] = calls[1:]
    assert args[:2] == (["issue", "comment"] if listed else ["issue", "create"])
    assert "- python-tests" in body and "- script-structure" in body and "- lint" not in body and "https://example.invalid/1" in body


def test_test_durations_are_measured_in_the_scheduled_run():
    condition = load("pytest.yml")["jobs"]["pytest-duration"]["if"]
    assert "'schedule'" in condition and "refs/heads/main" in condition and "'push'" not in condition


def test_shard_skew_reaches_the_report_job_and_opens_an_issue(monkeypatch):
    """`trend` の出力 `skew` が、ジョブ・呼ばれたワークフローの出力を通って起票のジョブへ届く（#6859）。"""
    called = load("pytest.yml")
    duration = called["jobs"]["pytest-duration"]
    assert duration["outputs"]["skew"] == "${{ steps.trend.outputs.skew }}"
    assert "ci_test_durations.py trend" in next(s for s in duration["steps"] if s.get("id") == "trend")["run"]
    assert called["on"]["workflow_call"]["outputs"]["skew"]["value"] == "${{ jobs.pytest-duration.outputs.skew }}"
    job = MAIN["jobs"]["report"]
    [step] = [s for s in job["steps"] if "report-skew" in s.get("run", "")]
    assert step["if"] == "needs.python-tests.outputs.skew != ''" and step["if"] in job["if"]
    assert "'failure'" in job["steps"][-1]["if"]  # 偏りだけの回に、検査が落ちた Issue を作らない
    assert step["env"]["SKEW"] == "${{ needs.python-tests.outputs.skew }}"

    mod, calls = reporter(monkeypatch, [])
    argv = shlex.split(step["run"].replace("${{ github.run_id }}", "42").replace("$SKEW", "シャード 5 が重い"))
    assert mod.main([*argv[2:], "--repo", "o/r"]) == 0
    [(args, body)] = calls[1:]
    assert args[:2] == ["issue", "create"] and "シャード 5 が重い" in body and "gh run download 42 " in body
