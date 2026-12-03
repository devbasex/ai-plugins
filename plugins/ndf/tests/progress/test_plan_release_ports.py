"""まとめたリリースの組み立てが外を呼ぶ口（`release_ports`。#4304）の、外を呼ばない部分: 組み立てのプラン・手引き・
版上げの PR の見分け・止まったプランの打ち直し。"""

from __future__ import annotations

import json
import subprocess

import pytest

from ndf.contracts import worker_kinds
from ndf.progress.plan import release_ports

VALUES = {"pr": 900, "branch": "release/v1.0.1", "assembled_head": "c0"}


def _repo(path):
    """組み立ての根にする git の作業場所（作業場所と設定の位置はメインディレクトリから求める。#4243）。"""
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


def test_4304_a_pr_from_a_fork_is_not_a_bump_pr():
    def row(number, repo):
        head = {"ref": "release/v9.9.9", "sha": f"c{number}", "repo": None if repo is None else {"full_name": repo}}
        return {"number": number, "head": head, "created_at": "2000-01-01T00:00:00Z"}

    class _Pulls:
        repo = "example/app"

        def pages(self, path, query):
            return [row(1, "someone/app"), row(2, None), row(3, "Example/app")]

    real = object.__new__(release_ports._Real)
    real.hub, real.release, real.strategy = _Pulls(), {}, type("S", (), {"production": "main"})()
    assert real.open_bump() == {"pr": 3, "branch": "release/v9.9.9", "head": "c3", "created_at": "2000-01-01T00:00:00Z", "bumped": True}


def test_4304_the_assembly_plan_puts_the_guide_steps_before_the_material_and_passes_the_guide_paths(tmp_path):
    launch = {"generation": 1, "batch": ["request-1"], "level": None, **VALUES}
    plan = release_ports.assembly_plan(launch, ["docs/release-guide.md"], _repo(tmp_path), "origin")
    ids = [s["id"] for s in plan["steps"]]
    assert ids == ["guide-worktree", "guide", "guide-head", "guide-clean", "material", "gate", "reading", "present"]
    assert all("on_answer" not in s for s in plan["steps"])
    assert plan[worker_kinds.PLAN_KEY]["values"]["guides"] == ["docs/release-guide.md"]
    assert plan["steps"][1]["run"][-1] == "release-guide" and plan["steps"][4]["run"][-1] == "release-material"
    # 作業場所は組み立ての時点の HEAD から作り、書き足しの後の HEAD は PR でなく作業場所から読む
    assert plan["steps"][0]["run"][-1] == "c0"
    assert "approval-state" not in plan["steps"][2]["run"] and "rev-parse HEAD" in plan["steps"][2]["run"][2]


def test_4304_without_a_guide_the_assembly_plan_has_no_guide_steps_and_no_guide_worker(tmp_path):
    launch = {"generation": 1, "batch": ["request-1"], "level": None, **VALUES}
    plan = release_ports.assembly_plan(launch, [], _repo(tmp_path), "origin")
    assert [s["id"] for s in plan["steps"]] == ["material", "gate", "reading", "present"]
    assert "release-guide" not in json.dumps(plan, ensure_ascii=False)


def test_4304_reading_and_present_take_the_material_the_gate_wrote(tmp_path):
    launch = {"generation": 1, "batch": ["request-1"], "level": None, **VALUES}
    steps = {s["id"]: s["run"] for s in release_ports.assembly_plan(launch, [], _repo(tmp_path), "origin")["steps"]}

    def given(step, flag):
        return steps[step][steps[step].index(flag) + 1]

    final = given("gate", "--state-dir") + "/material.md"
    assert final == "{state_dir}/gate/material.md"
    assert given("reading", "--material") == given("present", "--material") == final


def test_4304_a_dead_assembly_plan_is_launched_again_up_to_the_limit_then_fails(monkeypatch, tmp_path):
    spawned = []

    class _Proc:
        pid = 4242

    monkeypatch.setattr(release_ports.subprocess, "Popen", lambda argv, **kwargs: spawned.append(argv) or _Proc())
    monkeypatch.setattr(release_ports, "_alive", lambda pid: False)
    real = object.__new__(release_ports._Real)
    real.root, real.base = tmp_path, tmp_path
    where = real.generation_dir(1)
    where.mkdir()
    real._spawn(where, VALUES, 1)
    assert real.plan_result(1) == {"status": None, "values": VALUES}
    assert real.plan_result(1) == {"status": None, "values": VALUES}
    got = real.plan_result(1)
    assert (got["status"], got["step"], got["values"]) == ("failed", "plan", VALUES)
    assert len(spawned) == 3 and len({tuple(argv) for argv in spawned}) == 1


def _release_settings(root, steps):
    target = root / ".ndf" / "release.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"version": 1, "steps": steps}), encoding="utf-8")


def test_4304_guides_are_read_from_the_production_steps_of_the_release_settings(tmp_path):
    assert release_ports.guides_of(_repo(tmp_path)) == []
    step = {"name": "記録", "command": ["true"]}
    _release_settings(
        tmp_path,
        [
            {**step, "stage": "production", "guide": "docs/a.md"},
            {**step, "stage": "dev", "guide": "docs/dev.md"},
            {**step, "stage": "production"},
        ],
    )
    assert release_ports.guides_of(tmp_path) == ["docs/a.md"]


@pytest.mark.parametrize(
    ("release", "ref", "expected"),
    [
        ({}, "release/v1.0.1", True),
        ({}, "sprint/4304-x", False),
        ({}, "release/vnext", False),
        ({"branch": "rel-{version}"}, "rel-2.0.0", True),
        ({"branch": "rel-{version}"}, "release/v2.0.0", False),
    ],
)
def test_4304_a_bump_pr_is_told_by_the_release_branch_name(release, ref, expected):
    assert release_ports.is_bump_branch(release, ref) is expected


def test_the_bump_worktree_is_looked_up_under_the_worktrees_place(tmp_path):
    # 作業場所の親は保存先の表の行 `worktrees` から求める（定数 `route.WORKTREES` は #4244 で消えた）
    real = object.__new__(release_ports._Real)
    real.root, real.base = _repo(tmp_path), tmp_path
    assert real.pushed_head("release/v1.0.1") is None
    real.root.joinpath(".worktrees", "release", "v1.0.1").mkdir(parents=True)
    assert real.discard_local("release/v1.0.1", []) == ""


def test_5119_open_bump_finds_a_bundle_pr_and_tells_it_did_not_bump():
    def row(number, ref):
        head = {"ref": ref, "sha": f"c{number}", "repo": {"full_name": "example/app"}}
        return {"number": number, "head": head, "created_at": "2000-01-01T00:00:00Z"}

    class _Pulls:
        repo = "example/app"

        def pages(self, path, query):
            return [row(9, "release/v1.2.3"), row(4, "release/bundle-3-4"), row(5, "feature/x")]

    real = object.__new__(release_ports._Real)
    real.hub, real.release, real.strategy = _Pulls(), {}, type("S", (), {"production": "main"})()
    assert real.open_bump() == {
        "pr": 4,
        "branch": "release/bundle-3-4",
        "head": "c4",
        "created_at": "2000-01-01T00:00:00Z",
        "bumped": False,
    }


@pytest.mark.parametrize("key", ["on", "'on'", "true"])
def test_5119_workflow_inputs_are_read_even_when_on_is_read_as_a_boolean(key):
    text = f"name: x\n{key}:\n  workflow_dispatch:\n    inputs:\n      step: {{}}\n      prs: {{}}\n  push: {{}}\n"
    assert release_ports.workflow_input_names(text) == {"step", "prs"}


def test_5119_a_workflow_without_inputs_has_none_and_a_broken_one_fails():
    assert release_ports.workflow_input_names("on:\n  push: {}\n") == frozenset()
    with pytest.raises(release_ports.ra.PortError):
        release_ports.workflow_input_names("on: [")


def test_5119_sprint_pulls_are_read_in_one_batch_query():
    from ndf.adapters.github_pulls import Pull

    def pull(number, state, merged, head):
        return Pull(
            number=number, state=state, merged=merged, head_sha=head, head_ref="b", base_ref="main", body="", merge_state="",
            author="", association="",
        )  # fmt: skip

    class _Hub:
        def __init__(self):
            self.asked = []

        def pulls(self, numbers):
            self.asked.append(tuple(numbers))
            return {10: pull(10, "open", False, "h1"), 11: pull(11, "closed", True, "h2"), 12: None}

    real = object.__new__(release_ports._Real)
    real.hub = _Hub()
    got = real.pulls([10, 11, 12])
    assert real.hub.asked == [(10, 11, 12)]
    assert got == {10: {"state": "open", "head": "h1"}, 11: {"state": "merged", "head": "h2"}, 12: None}
