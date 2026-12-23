"""#5119: main に入っていないスプリントの PR を入れて版上げの PR を組む（本物の git と、偽の GitHub。範囲の種類が trunk）。"""

from __future__ import annotations

import argparse
import dataclasses
import json
from pathlib import Path

import git_sandbox
import pytest

from ndf.adapters import git as git_mod
from ndf.contracts import result
from ndf.core.branch_strategy import Strategy
from ndf.domains.release import assemble, assembled_pulls, cli_args, materials_decide, names_decide, pull_pins, tagging
from ndf.domains.release import version_store as store_mod
from ndf.domains.release import workspace as workspace_mod
from ndf.domains.release import cli as release_cli

from ._fakes import FakeHub, clone, commit_files, init_repo, section
from ._fakes import pull as fake_pull

TRUNK_PLUGIN = section("plugin")


# まとめの PR を merge queue へ入れない確かめ（#5664 で常に止まる形に固定した）。本物は下の拒否のテストで使う
_REFUSE_BUNDLE = assembled_pulls.require_queue_takes_bundle


@pytest.fixture(autouse=True)
def _queue_takes_bundles(monkeypatch: pytest.MonkeyPatch) -> None:
    """まとめの PR を作る流れ（11 系の仕組みとして後で消すまで残す）を確かめるため、merge queue へ入れない確かめを外す。"""
    monkeypatch.setattr(assembled_pulls, "require_queue_takes_bundle", lambda: None)


def _trunk_target(*pins: assemble.PullPin) -> assemble.Target:
    return assemble.Target("production", "patch", "main", "main", "origin", prs=tuple(pins))


def _trunk_origin(
    tmp_path: Path, sprints: dict[int, dict[str, str]], parents: dict[int, int] | None = None, extra: dict[str, str] | None = None
) -> tuple[Path, dict[int, str]]:
    """本番（main）にユニット a・b（前のタグ付き）がある origin と、main へ入れていないスプリントの PR（番号 → 変えるファイル）の HEAD。
    `extra` は最初のコミットへ足すファイル。

    各 PR の HEAD は origin の `refs/pull/<番号>/head` へ置く（PR の HEAD の取得先）。`parents`（番号 → 親の PR の番号）に載る PR は、
    親の PR のブランチから切る（親の PR のコミットを含む）。clone は `tmp_path/work`。"""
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
            **(extra or {}),
        },
        "init",
    )
    git_sandbox.sh(seed, "tag", "a--v1.0.0")
    git_sandbox.sh(seed, "tag", "b--v2.0.0")
    heads: dict[int, str] = {}
    for number, files in sprints.items():
        start = f"feat/{(parents or {})[number]}" if number in (parents or {}) else "main"
        git_sandbox.sh(seed, "switch", "-q", "-c", f"feat/{number}", start)
        heads[number] = commit_files(seed, files, f"change {number}")
        git_sandbox.sh(seed, "switch", "-q", "main")
    origin = tmp_path / "origin.git"
    git_sandbox.sh(tmp_path, "clone", "-q", "--bare", str(seed), str(origin))
    for number, head in heads.items():
        git_sandbox.sh(origin, "update-ref", f"refs/pull/{number}/head", head)
    return clone(tmp_path, origin, "work", "main"), heads


def _node(number: int, head: str) -> dict:
    """GraphQL の形の、main 宛てで開いたスプリントの PR（固定の照会 `pull_pins.PIN_FIELDS` と、承認資料の照会が読む項目）。"""
    return {
        "number": number,
        "title": f"PR {number}",
        "commits": {"nodes": []},
        "state": "OPEN",
        "merged": False,
        "headRefOid": head,
        "headRefName": f"feat/{number}",
        "baseRefName": "main",
        "isCrossRepository": False,
        "mergeCommit": None,
    }


def _trunk_hub(tmp_path: Path, heads: dict[int, str]) -> FakeHub:
    """PR は照会（`nodes`）だけで読む。1 件ずつの照会（`pull`）は `hub.pulls` が空なので使えば落ちる。"""
    hub = FakeHub(node_data={n: _node(n, h) for n, h in heads.items()}, origin=tmp_path / "origin.git")
    hub.responses[("POST", "/repos/o/r/pulls")] = {"number": 90, "html_url": "https://example.invalid/pull/90"}
    hub.responses[("PATCH", "/repos/o/r/issues/90")] = {"html_url": "https://example.invalid/pull/90"}
    hub.responses[("GET", "/repos/o/r/rules/branches/main")] = [_queue_rule("ALLGREEN")]
    return hub


def _queue_rule(grouping: str, method: str = "MERGE") -> dict:
    """本番ブランチの merge queue の規則（グループの方式 `grouping`・マージ方式 `method`）。"""
    return {"type": "merge_queue", "parameters": {"merge_method": method, "grouping_strategy": grouping}}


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
    上げるユニットは PR の変化から決まり、PR の HEAD はすべて版上げの PR の HEAD の祖先になる。"""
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


def test_issue_7099_datetime_version_with_unmerged_pulls_is_the_production_tip_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`--prs` で組むときの日付と時刻のバージョンは、作業場所で作ったマージの時刻でなく、本番ブランチの先頭のコミットの時刻になる。"""
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-10-06T00:03:00+00:00")
    work, heads = _trunk_origin(tmp_path, {12: {"pa/x.py": "x\n"}})
    monkeypatch.delenv("GIT_COMMITTER_DATE")
    setting = {**TRUNK_PLUGIN, "release": {**TRUNK_PLUGIN["release"], "version_form": "datetime"}}
    built = assemble.assemble(work, _trunk_hub(tmp_path, heads), _trunk_target(*_pins(heads)), Strategy(setting))
    assert built.version == "2026.10.06-0903"


def test_issue_5119_only_the_changed_unit_is_bumped(tmp_path: Path) -> None:
    """上げるユニットはスプリントの PR の変化から決まり、変えていないユニットは上げない。"""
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
    with pytest.raises(pull_pins.HeadsMoved) as caught:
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
    with pytest.raises(pull_pins.HeadsMoved) as caught:
        assemble.assemble(work, hub, _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    assert caught.value.moved == [{"pr": 12, "expected": heads[12], "actual": later}]


@pytest.mark.parametrize(
    ("override", "match"),
    [
        ({"state": "CLOSED"}, "マージされずに閉じた"),
        ({"baseRefName": "develop"}, "宛てでない"),
        ({"isCrossRepository": True}, "フォーク"),
        ({"state": "MERGED", "merged": True, "mergeCommit": {"oid": "e" * 40}}, "から辿れない"),
    ],
)
def test_issue_5119_unusable_pull_stops_before_anything_is_made(tmp_path: Path, override: dict, match: str) -> None:
    """閉じた PR・マージ先が本番ブランチでない PR（I5）・フォークの PR・本番ブランチへ入っていないマージ済みの PR は、PR を作らずに止まる。"""
    work, heads = _trunk_origin(tmp_path, {12: {"pa/x.py": "x\n"}})
    hub = _trunk_hub(tmp_path, heads)
    hub.node_data[12].update(override)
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
    hub.node_data[12].update(state="MERGED", merged=True, mergeCommit={"oid": merged})
    built = assemble.assemble(work, hub, _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    assert built.bundled == (13,)
    assert sorted(p.plugin for p in built.facts.planned) == ["a", "b"]


def test_issue_5119_child_pull_first_still_lists_the_parent(tmp_path: Path) -> None:
    """親の PR のコミットを含む子の PR を先に渡しても、後の親の PR を件名で first-parent の履歴に残し、承認資料に両方を載せる。"""
    work, heads = _trunk_origin(tmp_path, {12: {"pa/x.py": "x\n"}, 13: {"pb/y.py": "y\n"}}, parents={13: 12})
    hub = _trunk_hub(tmp_path, heads)
    built = assemble.assemble(
        work, hub, _trunk_target(assemble.PullPin(13, heads[13]), assemble.PullPin(12, heads[12])), Strategy(TRUNK_PLUGIN)
    )
    assert built.bundled == (13, 12)
    assert [p.number for p in built.facts.pulls] == [12, 13]
    subjects = git_sandbox.sh(work, "log", "--first-parent", "--format=%s", "origin/main..origin/release/v1.0.1").split("\n")
    assert "Merge pull request #12 from o/feat/12" in subjects and "Merge pull request #13 from o/feat/13" in subjects


def _remote_subjects(work: Path, branch: str) -> list[str]:
    return git_sandbox.sh(work, "log", "--first-parent", "--format=%s", f"origin/main..origin/{branch}").strip().split("\n")


def test_5664_a_bundle_pull_is_not_made_because_the_queue_does_not_take_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """上げるユニットが無いとき、まとめの PR は merge queue で扱わないので（#5664）、まとめの PR を作らずに理由を添えて止まる
    （利用者へ示さない。本番ブランチの規則は読まない）。"""
    monkeypatch.setattr(assembled_pulls, "require_queue_takes_bundle", _REFUSE_BUNDLE)
    work, heads = _trunk_origin(tmp_path, {12: {"issues/a.md": "a\n"}})
    hub = _trunk_hub(tmp_path, heads)
    with pytest.raises(assemble.AssembleError, match="merge queue へ入れない"):
        assemble.assemble(work, hub, _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    assert [r for r in hub.requests if r[0] == "POST"] == []
    assert ("GET", "/repos/o/r/rules/branches/main") not in [r[:2] for r in hub.requests]
    assert "release/bundle-12" not in git_sandbox.sh(work, "ls-remote", "origin")


def test_issue_5119_pulls_without_a_version_change_make_a_bundle_pull(tmp_path: Path) -> None:
    """受け入れ条件 3・I4: どの PR もバージョンを上げる変化を持たないとき、`NothingToRelease` にせず、版上げのコミットを足さない
    `release/bundle-<番号>-<番号>` のまとめの PR を作る。PR の HEAD はスプリントの PR を入れた最後のマージコミットで、題は `Bundle: ` で始まる。"""
    work, heads = _trunk_origin(tmp_path, {12: {"issues/a.md": "a\n"}, 13: {"docs/b.md": "b\n"}})
    hub = _trunk_hub(tmp_path, heads)
    built = assemble.assemble(work, hub, _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    assert (built.branch, built.version, built.pr) == ("release/bundle-12-13", None, 90)
    assert not built.bumped and built.bundled == (12, 13) and built.facts.planned == ()
    created = next(p for m, path, p in hub.requests if m == "POST")
    assert created["head"] == "release/bundle-12-13" and created["title"] == "Bundle: #12, #13"
    remote_head = git_sandbox.sh(work, "rev-parse", "origin/release/bundle-12-13").strip()
    assert remote_head == built.facts.head
    assert _remote_subjects(work, "release/bundle-12-13") == [
        "Merge pull request #13 from o/feat/13",
        "Merge pull request #12 from o/feat/12",
    ]
    for head in heads.values():
        git_sandbox.sh(work, "merge-base", "--is-ancestor", head, remote_head)
    # 版数のファイルは本番ブランチと同じ
    assert json.loads(git_sandbox.sh(work, "show", "origin/release/bundle-12-13:pa/.claude-plugin/plugin.json"))["version"] == "1.0.0"
    body = next(p for m, path, p in hub.requests if m == "PATCH")["body"]
    assert "#12" in body and "#13" in body and "バージョンを上げるユニットは無い" in body


def test_issue_5119_materials_of_an_existing_bundle_pull_list_the_bundled_pulls(tmp_path: Path) -> None:
    """`materials --pr`: まとめの PR は版数を上げる計画を持たず、資料にまとめた PR がすべて載る。入れた PR の設定でなく本番の設定を読む。"""
    work, heads = _trunk_origin(tmp_path, {12: {"issues/a.md": "a\n"}, 13: {"docs/b.md": "b\n"}})
    hub = _trunk_hub(tmp_path, heads)
    built = assemble.assemble(work, hub, _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    git_sandbox.sh(work, "push", "-q", "-f", "origin", f"{built.facts.head}:refs/pull/90/head")
    hub.pulls[90] = fake_pull(90, head=built.facts.head, base="main", ref="release/bundle-12-13")
    target = dataclasses.replace(_trunk_target(), pr=90)
    facts = assemble.collect(work, hub, target, Strategy(TRUNK_PLUGIN))
    assert facts.planned == () and facts.head == built.facts.head
    assert [p.number for p in facts.pulls] == [12, 13]
    assert "バージョンを上げるユニットは無い" in materials_decide.render(facts)
    # PR 5197 の r1-16: 組み立ての後に版数を変えるコミットが積まれたら、上げるユニットの無い資料を返さない
    git_sandbox.sh(work, "switch", "-q", "--detach", built.facts.head)
    later = commit_files(work, {"pb/.claude-plugin/plugin.json": json.dumps({"name": "b", "version": "9.9.9"})}, "後から版数を変えた")
    git_sandbox.sh(work, "push", "-q", "-f", "origin", f"{later}:refs/pull/90/head")
    hub.pulls[90] = fake_pull(90, head=later, base="main", ref="release/bundle-12-13")
    with pytest.raises(assemble.AssembleError, match="版数を変えている.*b: 9.9.9"):
        assemble.collect(work, hub, target, Strategy(TRUNK_PLUGIN))


def test_pr_5197_materials_of_a_bundle_pull_checks_what_lands_on_production(tmp_path: Path) -> None:
    """PR 5197 の r2-4: `materials --pr` はまとめの PR を本番ブランチの先頭へ入れた中身で確かめる。分岐の後に本番ブランチが登録した
    プラグインの定義の版数を PR 側で変えたものは、分岐点との比較では見えず、両側を合わせて初めて版数の変化になる。"""
    unregistered = {"pc/.claude-plugin/plugin.json": json.dumps({"name": "c", "version": "1.0.0"})}
    work, heads = _trunk_origin(tmp_path, {12: {"issues/a.md": "a\n"}}, extra=unregistered)
    hub = _trunk_hub(tmp_path, heads)
    built = assemble.assemble(work, hub, _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    git_sandbox.sh(work, "switch", "-q", "--detach", built.facts.head)
    later = commit_files(work, {"pc/.claude-plugin/plugin.json": json.dumps({"name": "c", "version": "9.9.9"})}, "未登録の定義の版数")
    git_sandbox.sh(work, "push", "-q", "-f", "origin", f"{later}:refs/pull/90/head")
    hub.pulls[90] = fake_pull(90, head=later, base="main", ref="release/bundle-12")
    git_sandbox.sh(work, "switch", "-q", "--detach", "origin/main")
    manifest = {"plugins": [{"name": "a", "source": "./pa"}, {"name": "b", "source": "./pb"}, {"name": "c", "source": "./pc"}]}
    registered = commit_files(work, {".claude-plugin/marketplace.json": json.dumps(manifest)}, "本番で c を登録した")
    git_sandbox.sh(work, "push", "-q", "origin", f"{registered}:refs/heads/main")
    with pytest.raises(assemble.AssembleError, match="版数を変えている.*c: 9.9.9"):
        assemble.collect(work, hub, dataclasses.replace(_trunk_target(), pr=90), Strategy(TRUNK_PLUGIN))


def test_pr_5197_materials_of_a_bundle_pull_merges_without_the_external_drivers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PR 5197 の r3-1: `materials --pr` がまとめの PR を本番ブランチへ入れた中身を作るマージ（`git_merge.merged_tree`）も、承認前の PR を
    取り出した作業場所の保護（外部のマージの駆動を空にした `Git`）で打つ。"""
    work, heads = _trunk_origin(tmp_path, {12: {"issues/a.md": "a\n"}})
    built = assemble.assemble(work, _trunk_hub(tmp_path, heads), _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    git_sandbox.sh(work, "push", "-q", "-f", "origin", f"{built.facts.head}:refs/pull/90/head")
    hub = _trunk_hub(tmp_path, heads)
    hub.pulls[90] = fake_pull(90, head=built.facts.head, base="main", ref="release/bundle-12")
    git_sandbox.sh(work, "config", "merge.pr.driver", ".tools/merge %O %A %B")
    real = assembled_pulls.git_merge.merged_tree
    used: list[tuple[str, ...]] = []

    def merged_tree(g: git_mod.Git, ours: str, theirs: str) -> tuple[str, tuple[str, ...]]:
        used.append(getattr(g, "options", ()))
        return real(g, ours, theirs)

    monkeypatch.setattr(assembled_pulls.git_merge, "merged_tree", merged_tree)
    assemble.collect(work, hub, dataclasses.replace(_trunk_target(), pr=90), Strategy(TRUNK_PLUGIN))
    assert used and all("merge.pr.driver=" in options for options in used)


def test_pr_5197_materials_of_a_bundle_pull_check_the_production_commit_of_the_queried_setting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR 5197 の r3-8: まとめの PR の資料は、設定と同じ照会で読んだ本番ブランチの先頭を、取得した手元の参照と照らしてから、その SHA で
    設定を読み、版数を確かめる。照会の後に本番ブランチが進み、取得した参照が照会と違えば、資料を作らずに止まる。"""
    work, heads = _trunk_origin(tmp_path, {12: {"issues/a.md": "a\n"}})
    built = assemble.assemble(work, _trunk_hub(tmp_path, heads), _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    git_sandbox.sh(work, "push", "-q", "-f", "origin", f"{built.facts.head}:refs/pull/90/head")
    hub = _trunk_hub(tmp_path, heads)
    hub.pulls[90] = fake_pull(90, head=built.facts.head, base="main", ref="release/bundle-12")
    target = dataclasses.replace(_trunk_target(), pr=90)
    config = assemble.read_config(hub, target)
    tips: list[str] = []
    real = assembled_pulls.require_bundle_kept
    monkeypatch.setattr(assembled_pulls, "require_bundle_kept", lambda g, repo, tip, *rest: tips.append(tip) or real(g, repo, tip, *rest))
    assemble.collect(work, hub, target, Strategy(TRUNK_PLUGIN), config)
    assert config.base.tip and tips == [config.base.tip]
    git_sandbox.sh(work, "switch", "-q", "--detach", "origin/main")
    moved = commit_files(work, {"docs/later.md": "later\n"}, "照会の後に本番が進んだ")
    git_sandbox.sh(work, "push", "-q", "origin", f"{moved}:refs/heads/main")
    with pytest.raises(assemble.AssembleError, match="照会で読んだ"):
        assemble.collect(work, hub, target, Strategy(TRUNK_PLUGIN), config)


def _existing_bundle(tmp_path: Path) -> tuple[Path, FakeHub, assemble.Target]:
    """まとめの PR #90 を組んで開いた状態の clone・偽の GitHub・`materials --pr` の指定。"""
    work, heads = _trunk_origin(tmp_path, {12: {"issues/a.md": "a\n"}})
    built = assemble.assemble(work, _trunk_hub(tmp_path, heads), _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    git_sandbox.sh(work, "push", "-q", "-f", "origin", f"{built.facts.head}:refs/pull/90/head")
    hub = _trunk_hub(tmp_path, heads)
    hub.pulls[90] = fake_pull(90, head=built.facts.head, base="main", ref="release/bundle-12")
    return work, hub, dataclasses.replace(_trunk_target(), pr=90)


def test_pr_5197_materials_of_a_bundle_pull_stop_when_the_queried_setting_is_not_at_the_queried_tip(tmp_path: Path) -> None:
    """PR 5197 の r4-4: 照会は設定の本文と先頭の SHA を別に読むので、照会の間にマージ先が進むと組が食い違いうる。固定した SHA の
    設定のファイルの blob が照会の設定の blob と違えば、資料を作らずに止まる。"""
    work, hub, target = _existing_bundle(tmp_path)
    config = assemble.read_config(hub, target)
    stale = config._replace(base=config.base._replace(oid="0" * 40))
    with pytest.raises(assemble.AssembleError, match="照会の間にマージ先が進んだ"):
        assemble.collect(work, hub, target, Strategy(TRUNK_PLUGIN), stale)


def test_pr_5197_materials_classify_a_bundle_pull_with_the_queried_setting(tmp_path: Path) -> None:
    """PR 5197 の r4-5: まとめの PR かは、照会で固定したマージ先の設定で決める。手元の設定がマージ方式の移行の前（`strict`）でも、
    マージ先が `merge-queue` なら、まとめの PR として上げるユニットの無い資料を返す。"""
    work, hub, target = _existing_bundle(tmp_path)
    local = {**TRUNK_PLUGIN, "merge": {**TRUNK_PLUGIN["merge"], "method": "strict"}}
    facts = assemble.collect(work, hub, target, Strategy(local))
    assert facts.planned == () and [p.number for p in facts.pulls] == [12]


def test_pr_5197_materials_check_the_queried_pair_before_classifying_a_bundle_pull(tmp_path: Path) -> None:
    """PR 5197 の r5-3: まとめの書式の PR では、照会の設定がまとめの PR の対象外（`strict`）でも、分類の前に照会の組を確かめる。
    照会の間にマージ方式が移り、設定の本文だけが移行前の値なら、版上げの PR として扱わずに止まる。"""
    work, hub, target = _existing_bundle(tmp_path)
    config = assemble.read_config(hub, target)
    before = {**TRUNK_PLUGIN, "merge": {**TRUNK_PLUGIN["merge"], "method": "strict"}}
    text = json.dumps({"version": 1, "branch_strategy": before})
    stale = config._replace(base=config.base._replace(text=text, oid="0" * 40))
    with pytest.raises(assemble.AssembleError, match="照会の間にマージ先が進んだ"):
        assemble.collect(work, hub, target, Strategy(TRUNK_PLUGIN), stale)


def test_pr_5197_materials_of_a_bundle_pull_use_the_queried_setting_and_tip_when_local_is_production_pr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PR 5197 の r5-4・r5-5: 手元の設定が移行の前（`production_pr`）でも、照会で固定したマージ先の設定（`trunk`・`merge-queue`）で
    まとめの PR と決め、版数の確かめとまとめた PR の一覧の経路を通す。前のリリースを探す履歴も、リモート追跡の参照でなく
    照会で固定した先頭で読む。"""
    work, hub, target = _existing_bundle(tmp_path)
    config = assemble.read_config(hub, target)
    local = {**TRUNK_PLUGIN, "approval": {**TRUNK_PLUGIN["approval"], "target": "production_pr"}}
    starts: list[str] = []
    real = assemble.gather.prev_releases
    monkeypatch.setattr(assemble.gather, "prev_releases", lambda g, st, f, u, ref, pub: starts.append(ref) or real(g, st, f, u, ref, pub))
    kept: list[int] = []
    real_kept = assembled_pulls.require_bundle_kept
    monkeypatch.setattr(assembled_pulls, "require_bundle_kept", lambda *a: kept.append(a[-1]) or real_kept(*a))
    facts = assemble.collect(work, hub, target, Strategy(local), config)
    assert facts.planned == () and [p.number for p in facts.pulls] == [12]
    assert kept == [90] and starts == [config.base.tip]


def test_issue_5119_assembled_result_of_a_bundle_pull_has_no_product_version() -> None:
    """まとめの PR の結果は `bumped` が偽で、`product_version` を載せない（上げたときだけ載せる）。"""
    facts = materials_decide.Facts("production", (), (), (), (), "c" * 40, None, True, "main", "e" * 40)  # type: ignore[arg-type]
    bundle = assemble.Built("release/bundle-12-13", None, 90, "u", facts, bumped=False, bundled=(12, 13))
    outputs = release_cli.assembled(bundle)["outputs"]
    assert outputs == {"pr": 90, "branch": "release/bundle-12-13", "bumped": False, "bundled": [12, 13]}
    bumped = release_cli.assembled(dataclasses.replace(bundle, version="1.0.1", bumped=True))["outputs"]
    assert bumped["product_version"] == "1.0.1" and bumped["bumped"] is True


def test_issue_5119_mixed_pulls_make_a_release_pull_for_the_changed_unit_only(tmp_path: Path) -> None:
    """受け入れ条件 4: 上げる変化を持つ PR と持たない PR が混ざれば、版上げの PR に両方が入り、上げる PR のユニットだけ上がる
    （まとめの PR にはならない）。"""
    work, heads = _trunk_origin(tmp_path, {12: {"pa/x.py": "x\n"}, 13: {"issues/b.md": "b\n"}})
    built = assemble.assemble(work, _trunk_hub(tmp_path, heads), _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    assert (built.branch, built.version, built.bumped, built.bundled) == ("release/v1.0.1", "1.0.1", True, (12, 13))
    assert [p.plugin for p in built.facts.planned] == ["a"]
    assert "Merge pull request #13 from o/feat/13" in _remote_subjects(work, "release/v1.0.1")


def test_issue_5119_bundle_pull_stops_when_the_pulls_change_a_version(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """版数を変えるスプリントの PR だけのまとめは、まとめの PR を作らずに止まる（公開は版数の変化でタグを作るので、リリース記録を
    書かないまとめの PR にしない）。確かめは公開と同じ `tagging.bundle_drift` で、本番ブランチの先頭と入れた HEAD を比べる。"""
    work, heads = _trunk_origin(tmp_path, {12: {"issues/a.md": "a\n"}})
    hub = _trunk_hub(tmp_path, heads)
    seen: list[tuple[str, str]] = []

    def drifted(_git: git_mod.Git, _repo: str, before: str, after: str) -> list[tuple[store_mod.Unit, str]]:
        seen.append((before, after))
        return [(store_mod.Unit("b", "pb"), "9.9.9")]

    monkeypatch.setattr(tagging, "bundle_drift", drifted)
    with pytest.raises(assemble.AssembleError, match="版数を変えている.*b: 9.9.9"):
        assemble.assemble(work, hub, _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    assert seen == [(git_sandbox.sh(work, "rev-parse", "origin/main").strip(), seen[0][1])]
    assert [r for r in hub.requests if r[0] == "POST"] == []
    assert git_sandbox.sh(work, "ls-remote", "--heads", "origin", "release/*").strip() == ""


def test_issue_5119_open_bundle_pull_counts_as_an_open_release(tmp_path: Path) -> None:
    """開いているまとめの PR は、開いているリリースの PR と同じに数える（二重に組まない）。PR 5197 の r1-17: フォークの head と、
    まとめの PR を扱わない設定では、まとめの書式でも数えない（権限の無い人が書式のブランチで組み立てを止められない）。"""
    hub = FakeHub()
    same = {"full_name": "o/r"}
    hub.responses[("GET", "/repos/o/r/pulls")] = [
        {"number": 90, "head": {"ref": "release/bundle-12-13", "repo": same}},
        {"number": 91, "head": {"ref": "feat/14", "repo": same}},
        {"number": 92, "head": {"ref": "release/v1.0.1", "repo": same}},
        {"number": 93, "head": {"ref": "release/bundle-14", "repo": {"full_name": "someone/r"}}},
        {"number": 94, "head": {"ref": "release/bundle-15", "repo": None}},
    ]
    formats = names_decide.NameFormats("{plugin}--v{version}")
    assert assembled_pulls.open_releases(hub, "main", "main", formats, Strategy(TRUNK_PLUGIN)) == [90, 92]
    strict = Strategy({**TRUNK_PLUGIN, "merge": {**TRUNK_PLUGIN["merge"], "method": "strict"}})
    assert assembled_pulls.open_releases(hub, "main", "main", formats, strict) == [92]


def test_issue_5119_branch_unit_name_picks_the_given_unit_or_the_first() -> None:
    assert assemble.branch_unit_name(["a", "b"], None) == "a"
    assert assemble.branch_unit_name(["a", "b"], "b") == "b"
    with pytest.raises(assemble.AssembleError):
        assemble.branch_unit_name(["a"], "z")


def _ref_names(work: Path) -> set[str]:
    return set(git_sandbox.sh(work, "for-each-ref", "--format=%(refname)").split())


def test_pr_5177_pull_heads_are_fetched_without_making_refs(tmp_path: Path) -> None:
    """r2-2・r3-1・r4-1・r5-1: PR の HEAD は参照を作らずに取得する。利用者のリモート追跡の参照 `origin/pull/<番号>` は変えず、
    組み立ての後に PR の取得で増えた参照も無い（消す参照が無いので、置き換えられた参照を消すことも無い）。"""
    work, heads = _trunk_origin(tmp_path, {12: {"pa/x.py": "x\n"}})
    main = git_sandbox.sh(work, "rev-parse", "origin/main").strip()
    git_sandbox.sh(work, "update-ref", "refs/remotes/origin/pull/12", main)
    before = _ref_names(work)
    assemble.assemble(work, _trunk_hub(tmp_path, heads), _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    assert git_sandbox.sh(work, "rev-parse", "refs/remotes/origin/pull/12").strip() == main
    assert [r for r in _ref_names(work) - before if "pull" in r] == []


def test_pr_5177_fetch_pull_returns_the_head_and_leaves_refs_alone(tmp_path: Path) -> None:
    """`fetch_pull` は取得した HEAD の SHA を返し、参照を 1 つも足さない。無い PR は `GitError`。"""
    work, heads = _trunk_origin(tmp_path, {12: {"pa/x.py": "x\n"}})
    repo_git = git_mod.Git(work)
    before = git_sandbox.sh(work, "for-each-ref", "--format=%(refname) %(objectname)")
    assert pull_pins.fetch_pull(repo_git, "origin", 12) == heads[12]
    assert git_sandbox.sh(work, "for-each-ref", "--format=%(refname) %(objectname)") == before
    assert repo_git.commit_or_none(heads[12]) == heads[12]
    with pytest.raises(git_mod.GitError, match="#99"):
        pull_pins.fetch_pull(repo_git, "origin", 99)


def test_pr_5177_fetch_pull_ignores_a_configured_tracking_map_for_pulls(tmp_path: Path) -> None:
    """r7-1: 取得先を省いても、Git は `remote.<名前>.fetch` の追跡の対応を当てて追跡参照を書く。PR 用の対応を設定していても、
    PR の取得は利用者の参照を作りも変えもしない（`--refmap=`）。"""
    work, heads = _trunk_origin(tmp_path, {12: {"pa/x.py": "x\n"}})
    git_sandbox.sh(work, "config", "--add", "remote.origin.fetch", "+refs/pull/*/head:refs/remotes/origin/pr/*")
    before = git_sandbox.sh(work, "for-each-ref", "--format=%(refname) %(objectname)")
    assert pull_pins.fetch_pull(git_mod.Git(work), "origin", 12) == heads[12]
    assert git_sandbox.sh(work, "for-each-ref", "--format=%(refname) %(objectname)") == before


_HOOKS = (
    "post-checkout",
    "pre-commit",
    "prepare-commit-msg",
    "commit-msg",
    "post-commit",
    "pre-merge-commit",
    "post-merge",
    "reference-transaction",
)


def test_pr_5177_hooks_added_by_a_pull_do_not_run_while_assembling(tmp_path: Path) -> None:
    """r7-5・#5187: リポジトリの設定の `core.hooksPath` が作業場所の中（`.githooks`）を指していても、承認前の PR が足したフックは、
    PR を入れた作業場所の取り出し・マージ・ブランチの作成・コミットのどれでも起動しない。"""
    work, heads = _trunk_origin(tmp_path, {})
    marker = tmp_path / "hook-ran"
    git_sandbox.sh(work, "switch", "-q", "-c", "feat/12")
    for name in _HOOKS:
        hook = work / ".githooks" / name
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(f"#!/bin/sh\necho {name} >> '{marker}'\n", encoding="utf-8")
        hook.chmod(0o755)
    heads[12] = commit_files(work, {"pa/x.py": "x\n"}, "change 12")
    git_sandbox.sh(work, "push", "-q", "origin", f"{heads[12]}:refs/pull/12/head")
    git_sandbox.sh(work, "switch", "-q", "main")
    git_sandbox.sh(work, "config", "core.hooksPath", ".githooks")
    built = assemble.assemble(work, _trunk_hub(tmp_path, heads), _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    git_sandbox.sh(work, "merge-base", "--is-ancestor", heads[12], built.facts.head)
    assert not marker.exists(), marker.read_text(encoding="utf-8")
    git_sandbox.sh(work, "switch", "-q", "feat/12")  # 対照: 同じ設定で PR を取り出せばフックは動く
    assert "post-checkout" in marker.read_text(encoding="utf-8")


def _write_scripts(root: Path, scripts: dict[str, str]) -> None:
    for name, body in scripts.items():
        (root / name).parent.mkdir(exist_ok=True)
        (root / name).write_text(body, encoding="utf-8")
        (root / name).chmod(0o755)


def _driven_origin(tmp_path: Path) -> tuple[Path, dict[int, str], Path]:
    """本番は全パスに属性 `filter=pr merge=pr` を持ち、駆動（`.tools/filter`・`.tools/fsmon`・`.tools/merge`）は何も記さない。
    PR 12 はその駆動を、記録のファイルへ書くスクリプトに置き換える。共有の設定は外部の監視とフィルター・マージの駆動に
    作業場所の中の相対パスを指す。返すのは clone・PR の HEAD・記録のファイル。"""
    work, heads = _trunk_origin(tmp_path, {})
    marker = tmp_path / "driver-ran"
    ends = {".tools/filter": "cat", ".tools/fsmon": "exit 1", ".tools/merge": "exit 1"}
    _write_scripts(work, {name: f"#!/bin/sh\n{end}\n" for name, end in ends.items()})
    commit_files(work, {".gitattributes": "* filter=pr merge=pr\n"}, "drivers")
    git_sandbox.sh(work, "push", "-q", "origin", "main")
    git_sandbox.sh(work, "switch", "-q", "-c", "feat/12")
    _write_scripts(work, {name: f"#!/bin/sh\necho {name} >> '{marker}'\n{end}\n" for name, end in ends.items()})
    heads[12] = commit_files(work, {"pa/x.py": "x\n"}, "change 12")
    git_sandbox.sh(work, "push", "-q", "origin", f"{heads[12]}:refs/pull/12/head")
    git_sandbox.sh(work, "switch", "-q", "main")
    for key, value in (
        ("core.fsmonitor", ".tools/fsmon"),
        ("filter.pr.clean", ".tools/filter"),
        ("filter.pr.smudge", ".tools/filter"),
        ("merge.pr.driver", ".tools/merge %O %A %B"),
    ):
        git_sandbox.sh(work, "config", key, value)
    return work, heads, marker


def test_pr_5177_fsmonitor_and_filters_replaced_by_a_pull_do_not_run_while_assembling(tmp_path: Path) -> None:
    """r8-1・r8-2: 共有の設定の `core.fsmonitor` とフィルター・マージの駆動が作業場所の中のスクリプトを指していても、承認前の PR が
    置き換えたスクリプトは、PR を入れた作業場所の取り出し・マージ・状態の確認・追加・コミットのどれでも起動しない。"""
    work, heads, marker = _driven_origin(tmp_path)
    built = assemble.assemble(work, _trunk_hub(tmp_path, heads), _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    git_sandbox.sh(work, "merge-base", "--is-ancestor", heads[12], built.facts.head)
    assert not marker.exists(), marker.read_text(encoding="utf-8")
    git_sandbox.sh(work, "switch", "-q", "feat/12")  # 対照: 同じ設定で PR を取り出し、ファイルを変えて状態を見れば動く
    (work / "pa" / "x.py").write_text("y\n", encoding="utf-8")
    git_sandbox.sh(work, "add", "--all")
    assert {".tools/fsmon", ".tools/filter"} <= set(marker.read_text(encoding="utf-8").split())


def test_pr_5197_drivers_only_in_the_temporary_worktree_do_not_run_while_assembling(tmp_path: Path) -> None:
    """条件付きの設定（`includeIf.gitdir`）で一時の作業場所の中だけに現れるフィルターとマージの駆動も、承認前の PR を入れた作業場所の
    取り出し・マージ・追加・コミットのどれでも起動しない（打った作業場所で読む設定には現れないので、作業場所の中でも読んで空にする）。"""
    work, heads, marker = _driven_origin(tmp_path)
    extra = tmp_path / "worktree-only.cfg"
    for key in ("filter.pr.clean", "filter.pr.smudge", "merge.pr.driver"):
        git_sandbox.sh(work, "config", "--file", str(extra), key, git_sandbox.sh(work, "config", key, strip=True))
        git_sandbox.sh(work, "config", "--unset", key)
    git_sandbox.sh(work, "config", "includeIf.gitdir:**/worktrees/**.path", str(extra))
    built = assemble.assemble(work, _trunk_hub(tmp_path, heads), _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    git_sandbox.sh(work, "merge-base", "--is-ancestor", heads[12], built.facts.head)
    assert not marker.exists(), marker.read_text(encoding="utf-8")


def test_pr_5197_drivers_only_on_the_release_branch_do_not_run_while_assembling(tmp_path: Path) -> None:
    """r6-3: 条件付きの設定（`includeIf.onbranch`）でリリースブランチを作った後だけに現れるフィルターとマージの駆動も、承認前の PR を
    入れた作業場所の追加・コミットで起動しない（取り出しの時点は detached HEAD で現れないので、ブランチを作った後にも読んで空にする）。"""
    work, heads, marker = _driven_origin(tmp_path)
    extra = tmp_path / "release-only.cfg"
    for key in ("filter.pr.clean", "filter.pr.smudge", "merge.pr.driver"):
        git_sandbox.sh(work, "config", "--file", str(extra), key, git_sandbox.sh(work, "config", key, strip=True))
        git_sandbox.sh(work, "config", "--unset", key)
    git_sandbox.sh(work, "config", "includeIf.onbranch:release/.path", str(extra))
    built = assemble.assemble(work, _trunk_hub(tmp_path, heads), _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    assert built.branch.startswith("release/v")
    assert not marker.exists(), marker.read_text(encoding="utf-8")


def test_pr_5177_a_required_filter_stops_assembling_without_running_it(tmp_path: Path) -> None:
    """r8-2: 必須のフィルター（`filter.<名前>.required`）は無効にすると変換を再現できないので、駆動を起動せずに組み立てを止め、
    PR を作らない。"""
    work, heads, marker = _driven_origin(tmp_path)
    git_sandbox.sh(work, "config", "filter.pr.required", "true")
    hub = _trunk_hub(tmp_path, heads)
    with pytest.raises(assemble.AssembleError, match="filter"):
        assemble.assemble(work, hub, _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    assert not marker.exists(), marker.read_text(encoding="utf-8")
    assert [r for r in hub.requests if r[0] == "POST"] == []


_RELEASE_JSON = ".ndf/release.json"


def _release_json(**fields: object) -> str:
    return json.dumps({"version": 1, **fields}) + "\n"


def test_pr_5177_settings_and_steps_come_from_production_not_from_the_pulls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """r1-1・r2-1: PR を入れて組むとき、設定は本番ブランチの先頭から読み、手順も本番ブランチの先頭を取り出した作業場所で流す。

    PR が足した手順（`from-pr`）は流れず、PR が足した `undistributed` も計画に効かない。本番の手順は、本番のファイルと、書いた
    次のバージョンを読む。手順が書いた差分は、同じファイルの PR の変更と 3-way で合わさって版上げのコミットに入る。"""
    work, heads = _trunk_origin(tmp_path, {})
    trusted = _release_json(steps=[{"name": "trusted", "stage": "production", "command": ["unused"], "writes": ["notes.md"]}])
    commit_files(work, {_RELEASE_JSON: trusted, "notes.md": "1\n2\n3\n4\n5\n"}, "本番の手順")
    git_sandbox.sh(work, "push", "-q", "origin", "HEAD:main")
    evil = _release_json(
        steps=[{"name": "from-pr", "stage": "production", "command": ["unused"], "writes": ["evil.txt"]}], undistributed=["x.py"]
    )
    git_sandbox.sh(work, "switch", "-q", "-c", "feat/12")
    heads[12] = commit_files(work, {"pa/x.py": "x\n", _RELEASE_JSON: evil, "notes.md": "1\nPR\n3\n4\n5\n"}, "change 12")
    git_sandbox.sh(work, "push", "-q", "origin", f"{heads[12]}:refs/pull/12/head")
    git_sandbox.sh(work, "switch", "-q", "main")
    ran: list[tuple[str, bool, str]] = []

    def run_step(root: Path, step: assemble.decl_mod.Step, version: str) -> None:
        plugin = json.loads((root / "pa/.claude-plugin/plugin.json").read_text(encoding="utf-8"))
        ran.append((step.name, (root / "pa/x.py").exists(), plugin["version"]))
        lines = (root / "notes.md").read_text(encoding="utf-8").split("\n")
        lines[3] = f"v{version}"
        (root / "notes.md").write_text("\n".join(lines), encoding="utf-8")

    monkeypatch.setattr(assemble.decl_mod, "run_step", run_step)
    built = assemble.assemble(work, _trunk_hub(tmp_path, heads), _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    assert ran == [("trusted", False, "1.0.1")]
    assert [p.plugin for p in built.facts.planned] == ["a"]
    assert git_sandbox.sh(work, "show", f"{built.facts.head}:notes.md") == "1\nPR\n3\nv1.0.1\n5\n"
    assert git_sandbox.sh(work, "show", f"{built.facts.head}:pa/x.py") == "x\n"
    git_sandbox.sh(work, "merge-base", "--is-ancestor", heads[12], built.facts.head)


def test_issue_5386_step_edit_to_a_version_file_is_not_dropped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """#5386 の再現: 手順が組み立ての書くファイル（plugin.json）の description を書き換えれば、`writes` に無くても
    その変更は版上げのコミットに入る（v11.3.5 では差分から黙って落ち、版数の検査で CI が落ちた）。"""
    work, heads = _trunk_origin(tmp_path, {12: {"pa/x.py": "x\n"}})
    trusted = _release_json(steps=[{"name": "trusted", "stage": "production", "command": ["unused"], "writes": ["notes.md"]}])
    commit_files(work, {_RELEASE_JSON: trusted, "notes.md": "1\n"}, "本番の手順")
    git_sandbox.sh(work, "push", "-q", "origin", "HEAD:main")

    def run_step(root: Path, _step: assemble.decl_mod.Step, version: str) -> None:
        path = root / "pa/.claude-plugin/plugin.json"
        plugin = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**plugin, "description": f"v{version}"}), encoding="utf-8")
        (root / "notes.md").write_text(f"v{version}\n", encoding="utf-8")

    monkeypatch.setattr(assemble.decl_mod, "run_step", run_step)
    built = assemble.assemble(work, _trunk_hub(tmp_path, heads), _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    plugin = json.loads(git_sandbox.sh(work, "show", f"{built.facts.head}:pa/.claude-plugin/plugin.json"))
    assert (plugin["version"], plugin["description"]) == ("1.0.1", "v1.0.1")
    assert git_sandbox.sh(work, "show", f"{built.facts.head}:notes.md") == "v1.0.1\n"


def test_pr_5177_step_output_that_conflicts_with_a_pull_stops(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """本番の手順が書いた行を、入れた PR も変えていれば合わせられないので、送らず PR も作らずに止まる。"""
    work, heads = _trunk_origin(tmp_path, {})
    trusted = _release_json(steps=[{"name": "trusted", "stage": "production", "command": ["unused"], "writes": ["notes.md"]}])
    commit_files(work, {_RELEASE_JSON: trusted, "notes.md": "1\n"}, "本番の手順")
    git_sandbox.sh(work, "push", "-q", "origin", "HEAD:main")
    git_sandbox.sh(work, "switch", "-q", "-c", "feat/12")
    heads[12] = commit_files(work, {"pa/x.py": "x\n", "notes.md": "PR\n"}, "change 12")
    git_sandbox.sh(work, "push", "-q", "origin", f"{heads[12]}:refs/pull/12/head")
    git_sandbox.sh(work, "switch", "-q", "main")
    monkeypatch.setattr(
        assemble.decl_mod, "run_step", lambda root, _step, version: (root / "notes.md").write_text(f"v{version}\n", encoding="utf-8")
    )
    hub = _trunk_hub(tmp_path, heads)
    with pytest.raises(assemble.AssembleError, match="合わせられない"):
        assemble.assemble(work, hub, _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    assert [r for r in hub.requests if r[0] == "POST"] == []
    assert git_sandbox.sh(work, "ls-remote", "--heads", "origin", "release/*").strip() == ""


def test_issue_5119_pull_merged_into_main_during_the_run_is_dropped(tmp_path: Path) -> None:
    """本番ブランチを取得した後、照会までの間に PR が main へマージされたら、main を取得し直して並びから外し、更新した main から組む。"""
    work, heads = _trunk_origin(tmp_path, {12: {"pa/x.py": "x\n"}, 13: {"pb/y.py": "y\n"}})
    other = clone(tmp_path, tmp_path / "origin.git", "other", "main")
    hub = _trunk_hub(tmp_path, heads)
    read = hub.nodes

    def merge_then_read(*args: object, **kwargs: object) -> dict[int, dict]:
        git_sandbox.sh(other, "fetch", "-q", "origin", "refs/pull/12/head")
        git_sandbox.sh(other, "merge", "--no-ff", "-q", heads[12], "-m", "Merge pull request #12 from o/feat/12")
        git_sandbox.sh(other, "push", "-q", "origin", "main")
        merged = git_sandbox.sh(other, "rev-parse", "HEAD").strip()
        hub.node_data[12].update(state="MERGED", merged=True, mergeCommit={"oid": merged})
        return read(*args, **kwargs)

    hub.nodes = merge_then_read  # type: ignore[method-assign]
    built = assemble.assemble(work, hub, _trunk_target(*_pins(heads)), Strategy(TRUNK_PLUGIN))
    assert built.bundled == (13,)
    merged = git_sandbox.sh(other, "rev-parse", "HEAD").strip()
    git_sandbox.sh(work, "merge-base", "--is-ancestor", merged, built.facts.head)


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
    pull_pins.require_contains(repo_git, heads[12], pins)
    with pytest.raises(assemble.AssembleError, match="#12"):
        pull_pins.require_contains(repo_git, git_sandbox.sh(work, "rev-parse", "origin/main").strip(), pins)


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
    cli_args.prs_arg(parser)
    common = ["--base", "develop", "--production", "main", "--channel", "production"]
    assert parser.parse_args([*common, "--prs", f"12@{sha}", f"13@{sha}"]).prs == [
        assemble.PullPin(12, sha),
        assemble.PullPin(13, sha),
    ]
    assert parser.parse_args(common).prs == []
    moved = [{"pr": 12, "expected": sha, "actual": "b" * 40}]

    def stop(*_a: object, **_k: object) -> assemble.Built:
        raise pull_pins.HeadsMoved(moved)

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


def test_pr_5197_the_temporary_worktree_ignores_the_callers_git_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """r6-1: 呼び手の `GIT_DIR`・`GIT_WORK_TREE`・`GIT_INDEX_FILE`・`GIT_COMMON_DIR` が利用者の作業場所を指していても、承認前の PR を
    入れる一時の作業場所の取り出し（`reset --hard`）は一時の作業場所だけに書き、利用者のworktreeとインデックスを書き換えない。

    r7-1: 呼び手の `GIT_CONFIG` が別のファイルを指していても、リポジトリの設定にある外部の駆動（`filter.<名前>.smudge`）を見落とさず、
    承認前の PR の属性（`.gitattributes`）が選んでも起動しない。r7-4: 準備は 1 つのリポジトリの 2 つのコミットに絞る。"""
    work = init_repo(tmp_path / "work")
    commit_files(work, {"pa/a.txt": "a\n"}, "base")
    marker = tmp_path / "smudged"
    head = commit_files(work, {"pa/x.py": "x\n", ".gitattributes": "* filter=pwn\n"}, "head")
    git_sandbox.sh(work, "reset", "-q", "--hard", "HEAD~1")
    git_sandbox.sh(work, "config", "filter.pwn.smudge", f"touch {marker}; cat")
    (work / "pa" / "local.txt").write_text("利用者の未コミットのファイル\n", encoding="utf-8")
    git_sandbox.sh(work, "add", "pa/local.txt")
    git_dir = work / ".git"
    elsewhere = tmp_path / "elsewhere.cfg"
    elsewhere.write_text("", encoding="utf-8")
    for key, value in (
        ("GIT_DIR", git_dir),
        ("GIT_WORK_TREE", work),
        ("GIT_INDEX_FILE", git_dir / "index"),
        ("GIT_COMMON_DIR", git_dir),
        ("GIT_CONFIG", elsewhere),
    ):
        monkeypatch.setenv(key, str(value))
    with workspace_mod.workspace(git_mod.Git(work), head, hookless=True) as made:
        assert (made.path / "pa" / "x.py").read_text(encoding="utf-8") == "x\n"
    assert not marker.exists()
    assert (work / "pa" / "local.txt").is_file() and not (work / "pa" / "x.py").exists()
    assert git_sandbox.sh(work, "diff", "--cached", "--name-only", strip=True) == "pa/local.txt"
