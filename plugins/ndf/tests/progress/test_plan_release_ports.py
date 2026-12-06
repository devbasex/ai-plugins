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
    # 引数の最後はこの世代のローカルのブランチなので、組み立ての時点の HEAD はその 1 つ前（PR 5212 の r5-1）
    assert plan["steps"][0]["run"][-2] == "c0"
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


def test_5119_a_generation_launched_before_the_worktree_was_kept_reads_it_from_the_saved_plan(monkeypatch, tmp_path):
    # 起動の値に作業場所を持たない、更新の前に起動した世代も、組んだプランの作業場所から push 済みの HEAD を読む（PR 5212 の r6-3）
    monkeypatch.setattr(release_ports, "_alive", lambda pid: True)
    real = object.__new__(release_ports._Real)
    real.root, real.base = tmp_path, tmp_path
    where = real.generation_dir(1)
    where.mkdir()
    (where / release_ports.LAUNCH_FILE).write_text(json.dumps({**VALUES, "attempt": 1, "pid": 1}), encoding="utf-8")
    (where / release_ports.PLAN_FILE).write_text(json.dumps({"worktree": "/w/.worktrees/release/v1.0.1", "steps": []}), encoding="utf-8")
    assert real.plan_result(1) == {"status": None, "values": {**VALUES, "worktree": "/w/.worktrees/release/v1.0.1"}}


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
    place, _ = release_ports.guide_place(real.root, "release/v1.0.1", "p9", 1)
    assert place.parent == real.root / ".worktrees" / "release"
    assert real.pushed_head(VALUES) is None and real.pushed_head({**VALUES, "worktree": str(place)}) is None
    place.mkdir(parents=True)
    assert real.local_left("release/v1.0.1") == ""
    (place / ".git").write_text("gitdir: x\n", encoding="utf-8")
    assert str(place) in real.local_left("release/v1.0.1")


def _guide_args(plan):
    return {s["id"]: s["run"][3:] for s in plan["steps"] if s["id"] in ("guide-worktree", "guide-clean")}


def test_5119_each_generation_checks_out_and_cleans_its_own_worktree_and_local_branch(tmp_path):
    # 取り下げで残した前の世代の作業場所とブランチを、後の世代のチェックアウトと片付けの対象にしない（PR 5212 の r5-1〜r5-3）
    repo = _repo(tmp_path)
    plans = [
        release_ports.assembly_plan({"generation": g, "batch": ["request-1"], "level": None, **VALUES}, ["docs/g.md"], repo, "origin", "p9")
        for g in (1, 2)
    ]
    args = [_guide_args(p) for p in plans]
    first, second = (a["guide-worktree"] for a in args)
    # 引数は remote・版上げのブランチ・作業場所・組み立ての時点の HEAD・この世代のローカルのブランチ
    assert first[1] == second[1] == "release/v1.0.1" and first[3] == second[3] == "c0"
    assert first[2] != second[2] and first[4] != second[4]
    # 片付けは何も消さず、残したこの世代の作業場所とブランチを知らせるだけ（PR 5212 の r6-1）
    assert all(a["guide-clean"] == [a["guide-worktree"][2], a["guide-worktree"][4]] for a in args)
    assert not any(w in plans[0]["steps"][3]["run"][2] for w in ("worktree remove", "update-ref", "branch -D"))
    # 既存の作業場所は切り替えず、ブランチと HEAD が組み立ての時点と同じときだけ使う（r6-2）
    assert "checkout -B" not in plans[0]["steps"][0]["run"][2]
    # この世代のローカルのブランチは、版上げのブランチの書式にも合わず、別の計画とも重ならない
    assert not release_ports.is_bump_branch({}, first[4])
    other = release_ports.assembly_plan({"generation": 1, "batch": ["r"], "level": None, **VALUES}, ["docs/g.md"], repo, "origin", "p10")
    assert _guide_args(other)["guide-worktree"][4] != first[4]
    assert plans[0][worker_kinds.PLAN_KEY]["values"]["worktree"] == first[2]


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

    def pull(number, state, merged, head, merge_sha=""):
        return Pull(
            number=number, state=state, merged=merged, head_sha=head, head_ref="b", base_ref="main", body="", merge_state="",
            author="", association="", merge_sha=merge_sha,
        )  # fmt: skip

    class _Hub:
        def __init__(self):
            self.asked, self.compared = [], []

        def pulls(self, numbers):
            self.asked.append(tuple(numbers))
            return {
                10: pull(10, "open", False, "h1"),
                11: pull(11, "closed", True, "h2", "m2"),
                12: None,
                13: pull(13, "closed", True, "h3", "m3"),
            }

        def compare_contains(self, base, head):
            # 本番ブランチ（main）の先頭から辿れるのは #11 のマージコミットだけ
            self.compared.append((base, head))
            return base == "m2"

    real = object.__new__(release_ports._Real)
    real.hub = _Hub()
    real.strategy = type("S", (), {"production": "main"})()
    got = real.pulls([10, 11, 12, 13])
    assert real.hub.asked == [(10, 11, 12, 13)] and real.hub.compared == [("m2", "main"), ("m3", "main")]
    assert got == {
        10: {"state": "open", "head": "h1"},
        11: {"state": "merged", "head": "h2", "landed": True, "merge_commit": "m2"},
        12: None,
        13: {"state": "merged", "head": "h3", "landed": False, "merge_commit": "m3"},
    }


def test_5119_reaches_asks_whether_the_commit_contains_the_other():
    class _Hub:
        def __init__(self):
            self.compared = []

        def compare_contains(self, base, head):
            self.compared.append((base, head))
            return True

    real = object.__new__(release_ports._Real)
    real.hub = _Hub()
    # 「`commit` から `of` へ辿れる」は、`of` を起点にした比較で `commit` が先にある（ahead か identical）こと
    assert real.reaches("merge-commit", "saved-head") is True
    assert real.hub.compared == [("saved-head", "merge-commit")]


def test_5119_reaches_is_false_for_a_commit_github_does_not_have_and_fails_on_other_errors():
    from ndf.adapters import github

    class _Hub:
        def __init__(self, status):
            self.status = status

        def compare_contains(self, base, head):
            raise github.GitHubError("読めない", status=self.status)

    real = object.__new__(release_ports._Real)
    # 失われたコミット（404）は辿れない。認証や一時障害は打ち直す失敗のまま（r1-9）
    real.hub = _Hub(404)
    assert real.reaches("merge-commit", "lost-head") is False
    real.hub = _Hub(401)
    with pytest.raises(release_ports.ra.PortError):
        real.reaches("merge-commit", "saved-head")


def test_5119_pull_heads_reads_only_the_heads_with_the_per_query_limit():
    """質問の間に HEAD を照らす観測と記録の前の判定は、本番ブランチとの比較（`landed`）を読まず、上限 `github.pull-heads-per-query` で照会する（r1-6）。"""

    class _Hub:
        def __init__(self):
            self.asked = []

        def nodes(self, numbers, node, fields, batch):
            self.asked.append((tuple(numbers), node, batch))
            return {
                10: {"number": 10, "state": "OPEN", "merged": False, "headRefOid": "h1", "headRefName": "b", "baseRefName": "main"},
                11: {
                    "number": 11, "state": "MERGED", "merged": True, "headRefOid": "h2", "headRefName": "b", "baseRefName": "main",
                    "mergeCommit": {"oid": "m2"},
                },
                12: {},
            }  # fmt: skip

        def compare_contains(self, base, head):
            raise AssertionError("比較の照会は打たない")

    real = object.__new__(release_ports._Real)
    real.hub = _Hub()
    got = real.pull_heads([10, 11, 12])
    assert real.hub.asked == [((10, 11, 12), "pullRequest", "github.pull-heads-per-query")]
    assert got == {10: {"state": "open", "head": "h1"}, 11: {"state": "merged", "head": "h2", "merge_commit": "m2"}, 12: None}


def test_5119_the_version_and_delivery_of_a_landed_bundle_pr_are_read_from_the_landed_outputs(monkeypatch):
    real = object.__new__(release_ports._Real)
    real.root = "/r"

    class _Hub:
        repo = "o/r"

    real.hub = _Hub()
    row = {"target": "本番", "kind": "auto", "trigger": "マージ", "channel": "production", "versioned": True}
    landed = {"version": "1.2.3", "included": [], "holders": [], "bundle": True}
    monkeypatch.setattr(release_ports, "_landed_outputs", lambda root, repo, number: {**landed, "delivery": row})
    assert real.bundle_landed(901) == {"version": "1.2.3", "delivery": row}
    monkeypatch.setattr(release_ports, "_landed_outputs", lambda root, repo, number: landed)
    assert real.bundle_landed(901) == {"version": "1.2.3", "delivery": None}
    # 版上げの PR のリリース記録の読み（`bundle` を持たない）や、入っていない PR からは読まない
    monkeypatch.setattr(release_ports, "_landed_outputs", lambda root, repo, number: {"version": "1.2.3", "included": [5], "holders": [5]})
    with pytest.raises(release_ports.ra.PortError):
        real.bundle_landed(901)
    # 本番へ入っていない（人が閉じた PR など）なら None
    monkeypatch.setattr(release_ports, "_landed_outputs", lambda root, repo, number: None)
    assert real.bundle_landed(901) is None


def test_5119_made_by_reads_the_assembled_notices_of_the_successful_jobs():
    import json as _json

    from ndf.values import ASSEMBLED_NOTICE

    made = {"pr": 90, "branch": "release/bundle-10", "head": "c0"}

    class _Hub:
        def __init__(self):
            self.asked = []

        def run_jobs(self, run_id):
            self.asked.append(("jobs", run_id))
            return [{"id": 1, "conclusion": "success"}, {"id": 2, "conclusion": "skipped"}]

        def check_annotations(self, check_run_id):
            self.asked.append(("notes", check_run_id))
            return [
                f"{ASSEMBLED_NOTICE} {_json.dumps(made)}",
                f"other {_json.dumps({**made, 'pr': 1})}",
                f"{ASSEMBLED_NOTICE} {_json.dumps({**made, 'pr': '90'})}",
            ]

    real = object.__new__(release_ports._Real)
    real.hub = _Hub()
    # 成功したジョブの注記だけを読み、頭と項目の形が合うものだけを作った PR にする
    assert real.made_by(5) == [made]
    assert real.hub.asked == [("jobs", 5), ("notes", 1)]
    with pytest.raises(release_ports.ra.PortError):
        release_ports.made_of(f"{ASSEMBLED_NOTICE} {{broken")


@pytest.mark.parametrize("actions", ["true", None])
def test_5119_the_notice_the_assembly_prints_is_read_back_as_what_it_made(monkeypatch, capsys, actions):
    """CD の組み立てが GitHub Actions の中で出す注記は、耐久ワークフローが同じ PR として読み戻せる。外では出さない。"""
    from types import SimpleNamespace

    from ndf.domains.release import cli as release_cli

    if actions is None:
        monkeypatch.delenv(release_cli.ACTIONS_ENV, raising=False)
    else:
        monkeypatch.setenv(release_cli.ACTIONS_ENV, actions)
    built = SimpleNamespace(pr=90, branch="release/bundle-10%x", facts=SimpleNamespace(head="c0"))
    release_cli.notice_made(built)
    out = capsys.readouterr().out
    if actions is None:
        assert out == ""
        return
    command, _, message = out.strip().partition("::")[2].partition("::")
    assert command == "notice"
    assert release_ports.made_of(message.replace("%25", "%")) == {"pr": 90, "branch": "release/bundle-10%x", "head": "c0"}
