"""#5119: main に入っていないスプリントの PR を入れて版上げの PR を組む（本物の git と、偽の GitHub。範囲の種類が trunk）。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import git_sandbox
import pytest

from ndf.adapters import git as git_mod
from ndf.contracts import result
from ndf.core.branch_strategy import Strategy
from ndf.domains.release import assemble, cli_args
from ndf.domains.release import cli as release_cli

from ._fakes import FakeHub, clone, commit_files, init_repo, section
from ._fakes import pull as _fakes_pull

TRUNK_PLUGIN = section("plugin")


def _trunk_target(*pins: assemble.PullPin) -> assemble.Target:
    return assemble.Target("production", "patch", "main", "main", "origin", prs=tuple(pins))


def _trunk_origin(tmp_path: Path, sprints: dict[int, dict[str, str]]) -> tuple[Path, dict[int, str]]:
    """本番（main）に単位 a・b（前のタグ付き）がある origin と、main へ入れていないスプリントの PR（番号 → 変えるファイル）の HEAD。

    各 PR の HEAD は origin の `refs/pull/<番号>/head` へ置く（PR の HEAD の取得先）。clone は `tmp_path/work`。"""
    seed = init_repo(tmp_path / "seed")
    git_sandbox.sh(seed, "branch", "-m", "main")
    manifest = {"plugins": [{"name": "a", "source": "./pa"}, {"name": "b", "source": "./pb"}]}
    commit_files(
        seed,
        {
            ".claude-plugin/marketplace.json": json.dumps(manifest),
            "pa/.claude-plugin/plugin.json": json.dumps({"name": "a", "version": "1.0.0"}),
            "pb/.claude-plugin/plugin.json": json.dumps({"name": "b", "version": "2.0.0"}),
            ".ndf/project.json": json.dumps({"version": 1, "branch_strategy": TRUNK_PLUGIN}) + "\n",
        },
        "init",
    )
    git_sandbox.sh(seed, "tag", "a--v1.0.0")
    git_sandbox.sh(seed, "tag", "b--v2.0.0")
    heads: dict[int, str] = {}
    for number, files in sprints.items():
        git_sandbox.sh(seed, "switch", "-q", "-c", f"feat/{number}", "main")
        heads[number] = commit_files(seed, files, f"change {number}")
        git_sandbox.sh(seed, "switch", "-q", "main")
    origin = tmp_path / "origin.git"
    git_sandbox.sh(tmp_path, "clone", "-q", "--bare", str(seed), str(origin))
    for number, head in heads.items():
        git_sandbox.sh(origin, "update-ref", f"refs/pull/{number}/head", head)
    return clone(tmp_path, origin, "work", "main"), heads


def _trunk_hub(tmp_path: Path, heads: dict[int, str]) -> FakeHub:
    hub = FakeHub(node_data={n: {"number": n, "title": f"PR {n}", "commits": {"nodes": []}} for n in heads}, origin=tmp_path / "origin.git")
    for number, head in heads.items():
        hub.pulls[number] = _fakes_pull(number, head=head, base="main", ref=f"feat/{number}")
    hub.responses[("POST", "/repos/o/r/pulls")] = {"number": 90, "html_url": "https://example.invalid/pull/90"}
    hub.responses[("PATCH", "/repos/o/r/issues/90")] = {"html_url": "https://example.invalid/pull/90"}
    return hub


def _pins(heads: dict[int, str]) -> tuple[assemble.PullPin, ...]:
    return tuple(assemble.PullPin(n, h) for n, h in heads.items())


def test_issue_5119_unmerged_sprint_pull_makes_nothing_to_release_without_prs(tmp_path: Path) -> None:
    """#5119 の再現: スプリントの PR が main に入っていなければ、`--prs` を渡さない組み立ては上げる変化を見つけずに止まる
    （並列開発の組み立てが release_stuck を開いた理由）。"""
    work, heads = _trunk_origin(tmp_path, {12: {"pa/x.py": "x\n"}})
    hub = _trunk_hub(tmp_path, heads)
    with pytest.raises(assemble.NothingToRelease):
        assemble.assemble(work, hub, _trunk_target(), Strategy(TRUNK_PLUGIN))
    assert [r for r in hub.requests if r[0] == "POST"] == []


def test_issue_5119_assemble_puts_unmerged_sprint_pulls_in_the_release_pull(tmp_path: Path) -> None:
    """受け入れ条件 1・2・6: main に入っていないスプリントの PR を渡すと、版上げの PR を作り、承認資料に PR がすべて載り、
    上げる単位は PR の変化から決まり、PR の HEAD はすべて版上げの PR の HEAD の祖先になる。"""
    work, heads = _trunk_origin(tmp_path, {12: {"pa/x.py": "x\n"}, 13: {"pb/y.py": "y\n"}})
    hub = _trunk_hub(tmp_path, heads)
    built = assemble.assemble(work, hub, _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    assert (built.branch, built.version, built.pr) == ("release/v1.0.1", "1.0.1", 90)
    assert built.bumped and built.bundled == (12, 13)
    assert sorted(p.plugin for p in built.facts.planned) == ["a", "b"]
    assert [p.number for p in built.facts.pulls] == [12, 13]
    body = next(p for m, path, p in hub.requests if m == "PATCH")["body"]
    assert "#12" in body and "#13" in body
    remote_head = git_sandbox.sh(work, "rev-parse", "origin/release/v1.0.1").strip()
    assert remote_head == built.facts.head
    for head in heads.values():
        git_sandbox.sh(work, "merge-base", "--is-ancestor", head, remote_head)
    subjects = git_sandbox.sh(work, "log", "--first-parent", "--format=%s", "origin/main..origin/release/v1.0.1").split("\n")
    assert "Merge pull request #12 from o/feat/12" in subjects and "Merge pull request #13 from o/feat/13" in subjects
    assert json.loads(git_sandbox.sh(work, "show", "origin/release/v1.0.1:pa/.claude-plugin/plugin.json"))["version"] == "1.0.1"
    assert json.loads(git_sandbox.sh(work, "show", "origin/release/v1.0.1:pb/.claude-plugin/plugin.json"))["version"] == "2.0.1"


def test_issue_5119_only_the_changed_unit_is_bumped(tmp_path: Path) -> None:
    """上げる単位はスプリントの PR の変化から決まり、変えていない単位は上げない。"""
    work, heads = _trunk_origin(tmp_path, {12: {"pa/x.py": "x\n"}})
    built = assemble.assemble(work, _trunk_hub(tmp_path, heads), _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    assert [p.plugin for p in built.facts.planned] == ["a"]
    assert json.loads(git_sandbox.sh(work, "show", "origin/release/v1.0.1:pb/.claude-plugin/plugin.json"))["version"] == "2.0.0"


def test_issue_5119_head_moved_stops_with_moved_before_anything_is_made(tmp_path: Path) -> None:
    """I2: 渡した HEAD と PR の HEAD が違えば、PR を作らずに `HeadsMoved`（`moved` に番号と両方の SHA）。すべての PR を照らしてから投げる。"""
    work, heads = _trunk_origin(tmp_path, {12: {"pa/x.py": "x\n"}, 13: {"pb/y.py": "y\n"}})
    hub = _trunk_hub(tmp_path, heads)
    old = "c" * 40
    pins = (assemble.PullPin(12, old), assemble.PullPin(13, "d" * 40))
    with pytest.raises(assemble.HeadsMoved) as caught:
        assemble.assemble(work, hub, _trunk_target(*pins), Strategy(TRUNK_PLUGIN))
    assert caught.value.moved == [
        {"pr": 12, "expected": old, "actual": heads[12]},
        {"pr": 13, "expected": "d" * 40, "actual": heads[13]},
    ]
    assert [r for r in hub.requests if r[0] == "POST"] == []
    assert git_sandbox.sh(work, "ls-remote", "--heads", "origin", "release/*").strip() == ""


def test_issue_5119_fetched_head_differs_from_the_query_is_moved(tmp_path: Path) -> None:
    """I2: 照会した HEAD と取得した HEAD が違う（照会の後に PR の HEAD が進んだ）ときも `HeadsMoved`。"""
    work, heads = _trunk_origin(tmp_path, {12: {"pa/x.py": "x\n"}})
    hub = _trunk_hub(tmp_path, heads)
    later = commit_files(work, {"pa/z.py": "z\n"}, "積まれたコミット")
    git_sandbox.sh(work, "push", "-q", "-f", "origin", f"{later}:refs/pull/12/head")
    with pytest.raises(assemble.HeadsMoved) as caught:
        assemble.assemble(work, hub, _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    assert caught.value.moved == [{"pr": 12, "expected": heads[12], "actual": later}]


@pytest.mark.parametrize(
    ("override", "match"),
    [
        ({"state": "closed"}, "マージされずに閉じた"),
        ({"base_ref": "develop"}, "宛てでない"),
        ({"cross_repository": True}, "フォーク"),
        ({"merged": True, "merge_sha": "e" * 40}, "から辿れない"),
    ],
)
def test_issue_5119_unusable_pull_stops_before_anything_is_made(tmp_path: Path, override: dict, match: str) -> None:
    """閉じた PR・マージ先が本番ブランチでない PR（I5）・フォークの PR・本番ブランチへ入っていないマージ済みの PR は、PR を作らずに止まる。"""
    work, heads = _trunk_origin(tmp_path, {12: {"pa/x.py": "x\n"}})
    hub = _trunk_hub(tmp_path, heads)
    hub.pulls[12] = hub.pulls[12]._replace(**override)
    with pytest.raises(assemble.AssembleError, match=match):
        assemble.assemble(work, hub, _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    assert [r for r in hub.requests if r[0] == "POST"] == []


def test_issue_5119_pull_merged_into_main_before_the_start_is_dropped(tmp_path: Path) -> None:
    """渡した PR が先に main へマージ済み（マージのコミットが本番ブランチから辿れる）なら、並びから外し、残りの PR で組む。"""
    work, heads = _trunk_origin(tmp_path, {12: {"pa/x.py": "x\n"}, 13: {"pb/y.py": "y\n"}})
    git_sandbox.sh(work, "merge", "--no-ff", "-q", heads[12], "-m", "Merge pull request #12 from o/feat/12")
    merged = git_sandbox.sh(work, "rev-parse", "HEAD").strip()
    git_sandbox.sh(work, "push", "-q", "origin", "main")
    hub = _trunk_hub(tmp_path, heads)
    hub.pulls[12] = hub.pulls[12]._replace(state="closed", merged=True, merge_sha=merged)
    built = assemble.assemble(work, hub, _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    assert built.bundled == (13,)
    assert sorted(p.plugin for p in built.facts.planned) == ["a", "b"]


def test_issue_5119_prs_need_a_trunk_setting(tmp_path: Path) -> None:
    """未マージの PR を入れて組むのは trunk だけ。ほかの範囲の種類へ `--prs` を渡せば、何も作らずに止まる。"""
    work, heads = _trunk_origin(tmp_path, {12: {"pa/x.py": "x\n"}})
    hub = _trunk_hub(tmp_path, heads)
    on_develop = section("web-develop")
    on_develop["release"] = section("plugin")["release"]
    target = assemble.Target("production", "patch", "develop", "main", "origin", prs=_pins(heads))
    with pytest.raises(assemble.AssembleError, match="trunk"):
        assemble.assemble(work, hub, target, Strategy(on_develop))
    assert hub.requests == []


def test_issue_5119_require_contains_refuses_a_head_that_lacks_a_pinned_head(tmp_path: Path) -> None:
    """I1: 組んだ HEAD が固定した HEAD を祖先に持たなければ止まる。すべて持てば何もしない。"""
    work, heads = _trunk_origin(tmp_path, {12: {"pa/x.py": "x\n"}})
    repo_git = git_mod.Git(work)
    git_sandbox.sh(work, "fetch", "-q", "origin", "refs/pull/12/head")
    pins = assemble.units.Pins("p", (("#12", heads[12], None),))
    assemble._require_contains(repo_git, heads[12], pins)
    with pytest.raises(assemble.AssembleError, match="#12"):
        assemble._require_contains(repo_git, git_sandbox.sh(work, "rev-parse", "origin/main").strip(), pins)


def test_issue_5119_cli_parses_prs_and_reports_moved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`--prs <番号>@<SHA>` を読み、HEAD が動いたときは `stopped`（precondition）で `outputs.moved` を載せる。
    上げたときは `outputs` に `bumped`・`bundled` を載せ、結果はコントラクトの形に合う。"""
    sha = "a" * 40
    assert cli_args.pin_arg(f"12@{sha}") == assemble.PullPin(12, sha)
    for bad in ("0@" + sha, "12@" + "a" * 39, "12@" + "A" * 40, "12", "x@" + sha):
        with pytest.raises(argparse.ArgumentTypeError):
            cli_args.pin_arg(bad)
    parser = argparse.ArgumentParser()
    cli_args.target_args(parser)
    common = ["--base", "develop", "--production", "main", "--channel", "production"]
    assert parser.parse_args([*common, "--prs", f"12@{sha}", f"13@{sha}"]).prs == [
        assemble.PullPin(12, sha),
        assemble.PullPin(13, sha),
    ]
    assert parser.parse_args(common).prs == []
    moved = [{"pr": 12, "expected": sha, "actual": "b" * 40}]

    def stop(*_a: object, **_k: object) -> assemble.Built:
        raise assemble.HeadsMoved(moved)

    monkeypatch.setattr(release_cli, "_committed_strategy", lambda args: Strategy(TRUNK_PLUGIN))
    monkeypatch.setattr(release_cli, "_committed_remote", lambda args: "origin")
    monkeypatch.setattr(release_cli, "_hub", lambda args, remote=None: FakeHub())
    monkeypatch.setattr(release_cli.assemble, "assemble", stop)
    args = argparse.Namespace(
        channel="production",
        level="patch",
        plugin=None,
        units=[],
        target_pr=None,
        prs=[],
        root=str(tmp_path),
        base="develop",
        production="main",
    )
    got = release_cli.cmd_assemble(args)
    assert got["status"] == "stopped" and got["cause"]["kind"] == "precondition" and got["outputs"]["moved"] == moved
    assert result.errors(got) == []


def test_issue_5119_assembled_reports_bumped_and_bundled(tmp_path: Path) -> None:
    work, heads = _trunk_origin(tmp_path, {12: {"pa/x.py": "x\n"}})
    built = assemble.assemble(work, _trunk_hub(tmp_path, heads), _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    got = release_cli.assembled(built)
    assert got["outputs"] == {"pr": 90, "branch": "release/v1.0.1", "product_version": "1.0.1", "bumped": True, "bundled": [12]}
    assert result.errors(got) == []
