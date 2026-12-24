"""リリースのブランチの組み立て（本物の git と、偽の GitHub）。"""

from __future__ import annotations

import argparse
import dataclasses
import json
import shutil
from collections.abc import Callable
from pathlib import Path

import git_sandbox
import pytest

from ndf.adapters import git as git_mod
from ndf.core.branch_strategy import Strategy
from ndf.domains.release import (
    assemble,
    changes_decide,
    checks_decide,
    forms_decide,
    gather,
    materials_decide,
    notes_decide,
    version_decide,
    workspace,
)
from ndf.domains.release import cli as release_cli
from ndf.domains.release import ndf_settings as decl_mod
from ndf.domains.release import version_store as store_mod

from ._fakes import FakeHub, clone, commit_files, init_repo, section, write_json
from ._fakes import pull as _fakes_pull


def _plugin_on_develop() -> dict:
    """ベースブランチ（develop）を本番（main）へ出すリリース方式で、プラグインの形・保存先 plugin の設定（今の組み立ての形）。"""
    got = section("web-develop")
    got["release"] = section("plugin")["release"]
    return got


STRATEGY = Strategy(_plugin_on_develop())


def _target(channel: str = "production", level: str = "patch") -> assemble.Target:
    return assemble.Target(channel, level, "develop", "main", "origin")


def _node(number: int, title: str, conclusion: str, body: str = "") -> dict:
    run = {"__typename": "CheckRun", "name": "pytest", "status": "COMPLETED", "conclusion": conclusion}
    skipped = {"__typename": "CheckRun", "name": "smoke", "status": "COMPLETED", "conclusion": "SKIPPED"}
    status = {"__typename": "StatusContext", "context": "lint", "state": "SUCCESS"}
    rollup = {"contexts": {"nodes": [run, skipped, status]}}
    return {"number": number, "title": title, "body": body, "commits": {"nodes": [{"commit": {"statusCheckRollup": rollup}}]}}


def _origin_with_change(tmp_path: Path, test_only: bool, extra: tuple[str, ...] = (), changelog: bool = True) -> Path:
    """本番（main）の後に、ベースブランチ（develop）へ PR #5 をマージした origin と、その clone。`extra` は同じ PR で足すファイル。
    `changelog` が偽なら `CHANGELOG.md` を置かない。"""
    seed = init_repo(tmp_path / "seed")
    write_json(
        seed / ".claude-plugin" / "marketplace.json", {"plugins": [{"name": "kit", "source": "./tools/kit", "description": "Kit (v1.2.3)"}]}
    )
    write_json(seed / "tools" / "kit" / ".claude-plugin" / "plugin.json", {"name": "kit", "version": "1.2.3"})
    write_json(seed / ".ndf" / "project.json", {"version": 1, "branch_strategy": _plugin_on_develop()})
    if changelog:
        (seed / "CHANGELOG.md").write_text("# 変更履歴\n\n## [kit 1.2.3] - 2026-01-01\n\n- 前\n", encoding="utf-8")
    git_sandbox.sh(seed, "add", "-A")
    git_sandbox.sh(seed, "commit", "-q", "-m", "init")
    git_sandbox.sh(seed, "branch", "main")
    git_sandbox.sh(seed, "switch", "-q", "-c", "feat/x")
    changed = seed / "tools" / "kit" / ("tests/test_a.py" if test_only else "a.py")
    changed.parent.mkdir(parents=True, exist_ok=True)
    changed.write_text("x = 1\n", encoding="utf-8")
    for rel in extra:
        (seed / rel).parent.mkdir(parents=True, exist_ok=True)
        (seed / rel).write_text("{}\n", encoding="utf-8")
    git_sandbox.sh(seed, "add", "-A")
    git_sandbox.sh(seed, "commit", "-q", "-m", "change")
    git_sandbox.sh(seed, "switch", "-q", "develop")
    git_sandbox.sh(seed, "merge", "-q", "--no-ff", "feat/x", "-m", "Merge pull request #5 from o/feat/x")
    origin = tmp_path / "origin.git"
    git_sandbox.sh(tmp_path, "clone", "-q", "--bare", str(seed), str(origin))
    return clone(tmp_path, origin, "work")


def _hub(tmp_path: Path, body: str = "") -> FakeHub:
    """`tmp_path/origin.git` を GitHub の代わりに読む偽物（資料のマージ先の設定を照会で読む。#4795）。"""
    hub = FakeHub(node_data={5: _node(5, "直した", "SUCCESS", body)}, origin=tmp_path / "origin.git")
    hub.responses[("POST", "/repos/o/r/pulls")] = {"number": 9, "html_url": "https://example.invalid/pull/9"}
    hub.responses[("PATCH", "/repos/o/r/issues/9")] = {"html_url": "https://example.invalid/pull/9"}
    return hub


def test_assemble_builds_branch_and_pull_with_materials(tmp_path: Path) -> None:
    work = _origin_with_change(tmp_path, test_only=False)
    hub = _hub(tmp_path)
    built = assemble.assemble(work, hub, _target("production", "patch"), STRATEGY)
    assert (built.branch, built.version, built.pr) == ("release/v1.2.4", "1.2.4", 9)
    shown = git_sandbox.sh(work, "show", "origin/release/v1.2.4:tools/kit/.claude-plugin/plugin.json")
    assert json.loads(shown)["version"] == "1.2.4"
    create = next(p for m, path, p in hub.requests if (m, path) == ("POST", "/repos/o/r/pulls"))
    assert (create["head"], create["base"]) == ("release/v1.2.4", "main")
    assert ("POST", "/repos/o/r/issues/9/assignees", {"assignees": [hub.viewer().login]}) in hub.requests  # 担当者は本人（#7114）
    body = next(p for m, path, p in hub.requests if m == "PATCH")["body"]
    assert "- #5 直した（CI 2/2（スキップ 1））" in body and f"`{built.facts.head}`" in body
    (block,) = notes_decide.blocks(body)
    assert "- 直した（#5）" in block.text  # 利用者向けの変化が無い PR は題名と番号の 1 行（受け入れ条件 4）
    assert "#### 移行の手順" not in block.text  # 移行の手順が 0 件の単位には見出しが無い（受け入れ条件 3）
    assert built.facts.head == git_sandbox.sh(work, "rev-parse", "origin/release/v1.2.4").strip()


def test_issue_3615_materials_show_instructions_written_by_the_release_commit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """手順の writes で組み立てのコミットが変えた指示書も、承認資料の「指示書と設定の変化」に載る（最終差分に合わせる）。"""
    work = _origin_with_change(tmp_path, test_only=False)
    step = decl_mod.Step("agents", "production", ("unused",), ("AGENTS.md",))
    monkeypatch.setattr(assemble.decl_mod, "load", lambda _root: decl_mod.NdfSettings(steps=(step,)))
    monkeypatch.setattr(
        assemble.decl_mod, "run_step", lambda root, _step, _version: (root / "AGENTS.md").write_text("x\n", encoding="utf-8")
    )
    built = assemble.assemble(work, _hub(tmp_path), _target("production", "patch"), STRATEGY)
    assert built.facts.instructions == ("AGENTS.md",)


def test_assemble_refuses_files_outside_the_declared_paths(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """保存先のパス・手順の writes の外が変わっていれば、コミットも送信も PR もせずに止まる。"""
    work = _origin_with_change(tmp_path, test_only=False)
    step = decl_mod.Step("stray", "production", ("unused",), ())
    monkeypatch.setattr(assemble.decl_mod, "load", lambda _root: decl_mod.NdfSettings(steps=(step,)))
    monkeypatch.setattr(
        assemble.decl_mod, "run_step", lambda root, _step, _version: (root / "stray.txt").write_text("申告していない\n", encoding="utf-8")
    )
    hub = _hub(tmp_path)
    with pytest.raises(assemble.AssembleError, match="stray.txt"):
        assemble.assemble(work, hub, _target("production", "patch"), STRATEGY)
    assert not [r for r in hub.requests if r[0] == "POST"]
    assert git_sandbox.sh(work, "ls-remote", "--heads", "origin", "release/v1.2.4").strip() == ""


def test_issue_2217_tests_only_change_is_not_released(tmp_path: Path) -> None:
    """#2217: テストだけの変化は、設定が無ければバージョンを上げず、ブランチも PR も作らない。"""
    work = _origin_with_change(tmp_path, test_only=True)
    hub = _hub(tmp_path)
    with pytest.raises(assemble.NothingToRelease):
        assemble.assemble(work, hub, _target("production", "patch"), STRATEGY)
    assert hub.requests == []


def test_collect_current_behavior(tmp_path: Path) -> None:
    """現状固定（collect）: 範囲の変化から版上げの計画と承認資料の材料を返し、ブランチも PR も作らない。"""
    work = _origin_with_change(tmp_path, test_only=False)
    hub = _hub(tmp_path)
    facts = assemble.collect(work, hub, _target("production", "patch"), STRATEGY)
    since = git_sandbox.sh(work, "rev-parse", "origin/main").strip()
    expected = [version_decide.Planned("kit", "1.2.3", "1.2.4", since)]
    assert list(facts.planned) == expected
    notes = notes_decide.build([notes_decide.UnitInput("kit", "1.2.4", (notes_decide.PullBody(5, "直した", ""),))]).notes
    assert facts == materials_decide.Facts(
        "production",
        tuple(expected),
        (materials_decide.PullFact(5, "直した", checks_decide.Tally(2, 1, (), ())),),
        (changes_decide.Change("kit", ("tools/kit/a.py",), ()),),
        (),
        git_sandbox.sh(work, "rev-parse", "origin/develop").strip(),
        forms_decide.facts_of(STRATEGY.section, "main"),
        True,
        "main",
        git_sandbox.sh(work, "rev-parse", "origin/main:.ndf/project.json").strip(),
        notes=notes,
        representative="kit",
    )
    assert hub.requests == [] and hub.file_reads == ["main"]
    assert git_sandbox.sh(work, "branch", "--list").strip() == "* develop"
    assert git_sandbox.sh(work, "status", "--porcelain") == ""


def test_pr_4854_reach_comes_from_the_release_head_setting(tmp_path: Path) -> None:
    """PR 4854 の r2-1: 資料の届き方と届け先は、メインディレクトリの設定でなく範囲の終点（リリースの PR の HEAD）の設定から組む。

    承認の質問は PR の HEAD の設定から組むので、届け先を変える PR でも資料と質問が同じ届け先を示す。"""
    work = _origin_with_change(tmp_path, test_only=False)
    changed = _plugin_on_develop()
    changed["release"]["deliveries"] = [
        {
            "target": "新しい届け先",
            "kind": "auto",
            "trigger": "main へのマージ",
            "branch": "main",
            "channel": "production",
            "versioned": False,
        }
    ]
    write_json(work / ".ndf" / "project.json", {"version": 1, "branch_strategy": changed})
    git_sandbox.sh(work, "commit", "-q", "-am", "届け先を変えた")
    git_sandbox.sh(work, "push", "-q", "origin", "develop")
    facts = assemble.collect(work, _hub(tmp_path), _target("production", "patch"), STRATEGY)
    assert facts.approval == forms_decide.facts_of(changed, "main") != forms_decide.facts_of(STRATEGY.section, "main")
    assert [d.target for d in facts.deliveries] == ["新しい届け先"]


def test_pr_4854_body_reach_comes_from_the_release_commit_setting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PR 4854 の r3-1: 手順の writes が届け先を変えたとき、PR 本文の届き方と届け先は組み立て後のコミットの設定から組む。

    承認の質問はその PR の HEAD の設定から組むので、本文にも変更後の届け先が載る。手順は子のプロセスを起動せずに差し替える。"""
    work = _origin_with_change(tmp_path, test_only=False)
    changed = _plugin_on_develop()
    changed["release"]["deliveries"] = [
        {"target": "新しい届け先", "kind": "manual", "trigger": "手で反映する", "channel": "production", "versioned": False}
    ]
    step = decl_mod.Step("deliveries", "production", ("unused",), (".ndf/project.json",))
    monkeypatch.setattr(assemble.decl_mod, "load", lambda _root: decl_mod.NdfSettings(steps=(step,)))
    monkeypatch.setattr(
        assemble.decl_mod,
        "run_step",
        lambda root, _step, _version: write_json(root / ".ndf" / "project.json", {"version": 1, "branch_strategy": changed}),
    )
    hub = _hub(tmp_path)
    built = assemble.assemble(work, hub, _target("production", "patch"), STRATEGY)
    assert built.facts.approval == forms_decide.facts_of(changed, "main")
    assert [d.target for d in built.facts.deliveries] == ["新しい届け先"]
    body = next(p for m, path, p in hub.requests if m == "PATCH")["body"]
    assert "新しい届け先" in body


def _new_delivery() -> dict:
    changed = _plugin_on_develop()
    changed["release"]["deliveries"] = [
        {"target": "新しい届け先", "kind": "manual", "trigger": "手で反映する", "channel": "production", "versioned": False}
    ]
    return changed


def test_pr_4854_collect_ignores_uncommitted_setting(tmp_path: Path) -> None:
    """PR 4854 の r1-1: 作業場所の未コミットの設定でなく、資料に記すコミットの設定から届け先を組む。"""
    work = _origin_with_change(tmp_path, test_only=False)
    write_json(work / ".ndf" / "project.json", {"version": 1, "branch_strategy": _new_delivery()})
    facts = assemble.collect(work, _hub(tmp_path), _target("production", "patch"), STRATEGY)
    assert "新しい届け先" not in [d.target for d in facts.deliveries]


def test_pr_4854_cli_reads_the_committed_strategy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PR 4854 の r5-5: `materials`・`assemble` の CLI は、メインディレクトリの未コミットの設定でなく HEAD のコミットの設定を読む。"""
    work = _origin_with_change(tmp_path, test_only=False)
    editing = _plugin_on_develop()
    editing["release"] = {**editing["release"], "form": "desktop"}  # 扱わない形。読めば止まる
    write_json(work / ".ndf" / "project.json", {"version": 1, "branch_strategy": editing})
    read = release_cli._committed_strategy(argparse.Namespace(root=str(work)))
    assert read.section == STRATEGY.section
    monkeypatch.setattr(release_cli, "_hub", lambda args, remote=None: _hub(tmp_path))
    out = tmp_path / "materials.md"
    argv = ["materials", "--root", str(work), "--base", "develop", "--production", "main", "--channel", "production", "--out", str(out)]
    assert release_cli.main(argv) == 0 and "1.2.4" in out.read_text(encoding="utf-8")


def test_pr_4854_relative_remote_url_reaches_the_same_remote(tmp_path: Path) -> None:
    """PR 4854 の r5-6: 相対パスのリモートでも、照会と送信を打った作業場所から行い、一時の作業場所から解決し損ねない。"""
    work = _origin_with_change(tmp_path, test_only=False)
    git_sandbox.sh(work, "remote", "set-url", "origin", "../origin.git")
    built = assemble.assemble(work, _hub(tmp_path), _target("production", "patch"), STRATEGY)
    assert git_sandbox.sh(work, "rev-parse", "origin/release/v1.2.4").strip() == built.facts.head
    assert git_sandbox.sh(tmp_path / "origin.git", "rev-parse", "release/v1.2.4").strip() == built.facts.head


def test_pr_4854_initialized_submodule_is_checked_out_for_steps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PR 4854 の r5-7: 打った作業場所で初期化済みのサブモジュールは、一時の作業場所にも固定したコミットで現れ、手順が使える。"""
    # ローカルのパスのサブモジュールは既定（protocol.file.allow=user）で取り出せない。親の手元の設定はサブモジュールの子の clone
    # が読まないので、テストの準備と本体の取り出しの両方の子プロセスに届く環境変数の設定で許す
    for key, value in {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "protocol.file.allow", "GIT_CONFIG_VALUE_0": "always"}.items():
        monkeypatch.setenv(key, value)
    tool = init_repo(tmp_path / "tool")
    (tool / "bump.sh").write_text("echo bump\n", encoding="utf-8")
    git_sandbox.sh(tool, "add", "-A")
    git_sandbox.sh(tool, "commit", "-q", "-m", "tool")
    _origin_with_change(tmp_path, test_only=False)
    seed = clone(tmp_path, tmp_path / "origin.git", "seed-sub")
    git_sandbox.sh(seed, "submodule", "add", "-q", str(tool), "vendor/tool")
    git_sandbox.sh(seed, "commit", "-q", "-m", "submodule")
    git_sandbox.sh(seed, "push", "-q", "origin", "develop")
    sub_work = clone(tmp_path, tmp_path / "origin.git", "work-sub")
    git_sandbox.sh(sub_work, "submodule", "update", "--init", "-q")
    step = decl_mod.Step("tool", "production", ("unused",), ("AGENTS.md",))
    monkeypatch.setattr(assemble.decl_mod, "load", lambda _root: decl_mod.NdfSettings(steps=(step,)))
    monkeypatch.setattr(
        assemble.decl_mod,
        "run_step",
        lambda root, _step, _version: (root / "AGENTS.md").write_text(
            (root / "vendor" / "tool" / "bump.sh").read_text(encoding="utf-8"), encoding="utf-8"
        ),
    )
    built = assemble.assemble(sub_work, _hub(tmp_path), _target("production", "patch"), STRATEGY)
    assert git_sandbox.sh(sub_work, "show", f"{built.facts.head}:AGENTS.md") == "echo bump\n"


def test_pr_4854_broken_setting_from_a_step_leaves_nothing_and_reruns_in_place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PR 4854 の r1-3・r2-3・r2-4・r3-2・r3-3・r4-2・r4-5: 手順が書いた設定が検査に落ちれば、送らず PR も作らず、手元の
    リリースブランチも一時の作業場所（手順が書いた無視するファイルを含む）も残さない。打った作業場所はブランチもファイルも
    変わらず、組み立ての間に利用者が作った未追跡のファイルも消えない。手順を直せば同じ場所で打ち直せる。"""
    work = _origin_with_change(tmp_path, test_only=False)
    before = git_sandbox.sh(work, "rev-parse", "HEAD").strip()
    (work / ".git" / "info" / "exclude").write_text("cache/\n", encoding="utf-8")
    step = decl_mod.Step("deliveries", "production", ("unused",), (".ndf/project.json",))
    monkeypatch.setattr(assemble.decl_mod, "load", lambda _root: decl_mod.NdfSettings(steps=(step,)))

    def broken(root: Path, _step: decl_mod.Step, _version: str) -> None:
        (work / "memo.txt").write_text("利用者のメモ\n", encoding="utf-8")  # 組み立ての間に利用者が作ったファイル
        (root / "cache").mkdir()
        (root / "cache" / "built").write_text("生成物\n", encoding="utf-8")
        write_json(root / ".ndf" / "project.json", None)

    monkeypatch.setattr(assemble.decl_mod, "run_step", broken)
    hub = _hub(tmp_path)
    with pytest.raises(assemble.branch_strategy.StrategyError):
        assemble.assemble(work, hub, _target("production", "patch"), STRATEGY)
    assert not [r for r in hub.requests if r[0] == "POST"]
    assert git_sandbox.sh(work, "ls-remote", "--heads", "origin", "release/v1.2.4").strip() == ""
    assert git_sandbox.sh(work, "branch", "--list", "release/v1.2.4").strip() == ""
    assert git_sandbox.sh(work, "branch", "--show-current").strip() == "develop"
    assert git_sandbox.sh(work, "rev-parse", "HEAD").strip() == before
    assert git_sandbox.sh(work, "status", "--porcelain", "--untracked-files=all").strip() == "?? memo.txt"
    assert git_sandbox.sh(work, "worktree", "list", "--porcelain").count("worktree ") == 1
    fixed = _new_delivery()
    monkeypatch.setattr(
        assemble.decl_mod,
        "run_step",
        lambda root, _step, _version: write_json(root / ".ndf" / "project.json", {"version": 1, "branch_strategy": fixed}),
    )
    read = release_cli._strategy(argparse.Namespace(root=str(work)))
    built = assemble.assemble(work, _hub(tmp_path), _target("production", "patch"), read)
    assert built.branch == "release/v1.2.4"
    assert git_sandbox.sh(work, "rev-parse", "origin/release/v1.2.4").strip() == built.facts.head


def test_pr_4854_steps_run_on_the_release_branch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PR 4854 の r3-1: 版上げの手順はリリースブランチの上で動き、今のブランチ名を読める。"""
    work = _origin_with_change(tmp_path, test_only=False)
    step = decl_mod.Step("branch", "production", ("unused",), ("AGENTS.md",))
    monkeypatch.setattr(assemble.decl_mod, "load", lambda _root: decl_mod.NdfSettings(steps=(step,)))
    monkeypatch.setattr(
        assemble.decl_mod,
        "run_step",
        lambda root, _step, _version: (root / "AGENTS.md").write_text(git_sandbox.sh(root, "branch", "--show-current"), encoding="utf-8"),
    )
    assemble.assemble(work, _hub(tmp_path), _target("production", "patch"), STRATEGY)
    assert git_sandbox.sh(work, "show", "origin/release/v1.2.4:AGENTS.md").strip() == "release/v1.2.4"


def test_pr_4854_local_leftover_branch_stops_before_steps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PR 4854 の r3-4: 手元に同名のリリースブランチが残っていれば、手順を流さずに止まり、残りのブランチは消さない。"""
    work = _origin_with_change(tmp_path, test_only=False)
    git_sandbox.sh(work, "branch", "release/v1.2.4")
    left = git_sandbox.sh(work, "rev-parse", "release/v1.2.4").strip()
    ran: list[str] = []
    step = decl_mod.Step("never", "production", ("unused",), ())
    monkeypatch.setattr(assemble.decl_mod, "load", lambda _root: decl_mod.NdfSettings(steps=(step,)))
    monkeypatch.setattr(assemble.decl_mod, "run_step", lambda _root, s, _version: ran.append(s.name))
    with pytest.raises(assemble.AssembleError, match="release/v1.2.4"):
        assemble.assemble(work, _hub(tmp_path), _target("production", "patch"), STRATEGY)
    assert ran == []
    assert git_sandbox.sh(work, "rev-parse", "release/v1.2.4").strip() == left


def test_pr_4854_branch_made_before_a_failed_hook_is_removed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PR 4854 の r4-4: 切り替えの後に post-checkout の hook が落ちて `switch` が失敗しても、今回作ったリリースブランチを消し、
    hook を直せば打ち直せる。hook は子のプロセスを起動せず、`switch` の終了コードだけを差し替えて模す。"""
    work = _origin_with_change(tmp_path, test_only=False)
    held = git_mod.Git.attempt

    def hook_fails(self: git_mod.Git, *args: str) -> git_mod.Completed:
        done = held(self, *args)
        if args[:3] == ("switch", "--quiet", "--create"):
            return done._replace(returncode=1, stderr="post-checkout が落ちた")
        return done

    monkeypatch.setattr(git_mod.Git, "attempt", hook_fails)
    with pytest.raises(assemble.AssembleError, match="post-checkout が落ちた"):
        assemble.assemble(work, _hub(tmp_path), _target("production", "patch"), STRATEGY)
    assert git_sandbox.sh(work, "branch", "--list", "release/v1.2.4").strip() == ""
    monkeypatch.setattr(git_mod.Git, "attempt", held)
    assert assemble.assemble(work, _hub(tmp_path), _target("production", "patch"), STRATEGY).branch == "release/v1.2.4"


def test_pr_4854_renamed_setting_stops_before_push(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PR 4854 の r2-1: 手順が設定のファイルを別名へ移せば、移動元の消失を見つけ、送らず PR も作らずに止まる。"""
    work = _origin_with_change(tmp_path, test_only=False)
    step = decl_mod.Step("rename", "production", ("unused",), (".ndf/",))
    monkeypatch.setattr(assemble.decl_mod, "load", lambda _root: decl_mod.NdfSettings(steps=(step,)))
    monkeypatch.setattr(
        assemble.decl_mod,
        "run_step",
        lambda root, _step, _version: (root / ".ndf" / "project.json").rename(root / ".ndf" / "project.old.json"),
    )
    hub = _hub(tmp_path)
    with pytest.raises(assemble.branch_strategy.StrategyError):
        assemble.assemble(work, hub, _target("production", "patch"), STRATEGY)
    assert not [r for r in hub.requests if r[0] == "POST"]
    assert git_sandbox.sh(work, "ls-remote", "--heads", "origin", "release/v1.2.4").strip() == ""


def test_pr_4854_head_is_the_commit_the_setting_was_read_from(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PR 4854 の r2-2: 設定を読んだ後にリモート追跡の参照が進んでも、資料の HEAD は設定を読んだコミットのまま。"""
    work = _origin_with_change(tmp_path, test_only=False)
    read_from = git_sandbox.sh(work, "rev-parse", "origin/develop").strip()
    moved = git_sandbox.sh(work, "commit-tree", "-p", read_from, "-m", "ほかの取得で進んだ", f"{read_from}^{{tree}}").strip()
    held = assemble.branch_strategy.load_at_commit

    def read_then_move(g: git_mod.Git, commit: str) -> Strategy:
        got = held(g, commit)
        git_sandbox.sh(work, "update-ref", "refs/remotes/origin/develop", moved)
        return got

    monkeypatch.setattr(assemble.branch_strategy, "load_at_commit", read_then_move)
    facts = assemble.collect(work, _hub(tmp_path), _target("production", "patch"), STRATEGY)
    assert facts.head == read_from != moved


def test_pr_4854_unchanged_setting_is_read_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PR 4854 の r1-7: 版上げのコミットが設定を変えなければ、設定を読み直さない。"""
    work = _origin_with_change(tmp_path, test_only=False)
    calls: list[str] = []
    held = assemble.branch_strategy.load_at_commit
    monkeypatch.setattr(assemble.branch_strategy, "load_at_commit", lambda g, c: calls.append(c) or held(g, c))
    assemble.assemble(work, _hub(tmp_path), _target("production", "patch"), STRATEGY)
    assert len(calls) == 1


def test_collect_dev_channel_plans_dev_version(tmp_path: Path) -> None:
    """現状固定（collect）: 開発版のチャネルは接尾辞の付いた次のバージョンを計画する。"""
    work = _origin_with_change(tmp_path, test_only=False)
    facts = assemble.collect(work, _hub(tmp_path), _target("dev", "minor"), STRATEGY)
    assert [p[:3] for p in facts.planned] == [("kit", "1.2.3", "1.3.0-dev.1")]
    assert facts.channel == "dev" and facts.changes == (changes_decide.Change("kit", ("tools/kit/a.py",), ()),)


def test_issue_7099_datetime_plan_is_the_commit_time_in_japan(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`version_form` が datetime なら、材料も組み立ても、幅でなく版上げの起点のコミットの時刻（日本時間）を次のバージョンにする。"""
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-10-06T00:03:00+00:00")
    work = _develop_at(tmp_path, "2026.10.05-1230")
    monkeypatch.delenv("GIT_COMMITTER_DATE")
    got = _plugin_on_develop()
    got["release"]["version_form"] = "datetime"
    facts = assemble.collect(work, _hub(tmp_path), _target("production", "patch"), Strategy(got))
    assert [p[:3] for p in facts.planned] == [("kit", "2026.10.05-1230", "2026.10.06-0903")]
    built = assemble.assemble(work, _hub(tmp_path), _target("production", "major"), Strategy(got))
    assert (built.branch, built.version) == ("release/v2026.10.06-0903", "2026.10.06-0903")
    shown = git_sandbox.sh(work, "show", "origin/release/v2026.10.06-0903:tools/kit/.claude-plugin/plugin.json")
    assert json.loads(shown)["version"] == "2026.10.06-0903"


def test_issue_3615_dev_channel_needs_the_dev_row_of_the_setting(tmp_path: Path) -> None:
    """設定の channels に dev の行が無ければ、開発版のチャネルの材料も PR も組まずに止まる（本番ブランチ宛てに開発版を作らない）。"""
    got = _plugin_on_develop()
    got["channels"] = [row for row in got["channels"] if row["name"] != "dev"]
    hub = _hub(tmp_path)
    for run in (assemble.collect, assemble.assemble):
        with pytest.raises(assemble.AssembleError, match="dev"):
            run(tmp_path, hub, _target("dev", "patch"), Strategy(got))
    assert hub.requests == []


def test_collect_without_bump_raises_with_span(tmp_path: Path) -> None:
    """現状固定（collect）: 上げるものが無ければ範囲を書いた `NothingToRelease`。"""
    work = _origin_with_change(tmp_path, test_only=True)
    with pytest.raises(assemble.NothingToRelease, match="^origin/main..origin/develop にバージョンを上げる変化が無い$"):
        assemble.collect(work, _hub(tmp_path), _target("production", "patch"), STRATEGY)


def test_collect_mixed_range_splits_changes_and_instructions(tmp_path: Path) -> None:
    """現状固定（collect）: 同じ範囲のリリース対象・テスト・指示書と `.ndf/` の変化を、Facts.changes と Facts.instructions に分ける。"""
    extra = ("tools/kit/tests/test_b.py", "AGENTS.md", ".ndf/worktree.json")
    work = _origin_with_change(tmp_path, test_only=False, extra=extra)
    facts = assemble.collect(work, _hub(tmp_path), _target("production", "patch"), STRATEGY)
    assert facts.changes == (changes_decide.Change("kit", ("tools/kit/a.py",), ("tools/kit/tests/test_b.py",)),)
    assert facts.instructions == (".ndf/worktree.json", "AGENTS.md")


@pytest.mark.parametrize(
    ("test_only", "expected"),
    [
        (False, [changes_decide.Change("kit", ("tools/kit/a.py",), ())]),
        (True, [changes_decide.Change("kit", (), ("tools/kit/tests/test_a.py",))]),
    ],
)
def test_gather_changes_current_behavior(tmp_path: Path, test_only: bool, expected: list[changes_decide.Change]) -> None:
    """現状固定（gather.changes）: 範囲の変わったファイルをプラグインごとに配る・配らないへ分ける。空の範囲は空。"""
    work = _origin_with_change(tmp_path, test_only=test_only)
    repo_git = git_mod.Git(work)
    found, decl = store_mod.PluginStore(work).units(), decl_mod.load(work)
    for since, want in (("origin/main", expected), ("origin/develop", [])):
        read = {since: repo_git.changed_files(since, "origin/develop")}
        assert gather.changes(read, {"kit": since}, found, decl) == want


def _develop_ahead(tmp_path: Path) -> Path:
    """develop のバージョンを 1.3.0 へ上げた origin の、main を取り出した clone。"""
    work = _origin_with_change(tmp_path, test_only=False)
    write_json(work / "tools" / "kit" / ".claude-plugin" / "plugin.json", {"name": "kit", "version": "1.3.0"})
    git_sandbox.sh(work, "commit", "-q", "-am", "bump")
    git_sandbox.sh(work, "push", "-q", "origin", "develop")
    return clone(tmp_path, tmp_path / "origin.git", "on-main", branch="main")


def test_assemble_plans_from_base_tip_even_when_started_on_production(tmp_path: Path) -> None:
    """既定ブランチ（main）で起動しても、バージョンは範囲の HEAD（develop）から読んで計画する（バージョンが逆行しない）。"""
    work = _develop_ahead(tmp_path)
    built = assemble.assemble(work, _hub(tmp_path), _target("production", "patch"), STRATEGY)
    assert built.version == "1.3.1"


def test_collect_refuses_when_head_is_not_base_tip(tmp_path: Path) -> None:
    """collect はworktreeが範囲の HEAD でなければ止まる（ほかのブランチのバージョンから計画しない）。"""
    work = _develop_ahead(tmp_path)
    with pytest.raises(assemble.AssembleError, match="origin/develop の HEAD でない"):
        assemble.collect(work, _hub(tmp_path), _target("production", "patch"), STRATEGY)


def _develop_at(tmp_path: Path, develop: str, main: str | None = None, tags: tuple[str, ...] = ()) -> Path:
    """develop のバージョンを `develop` にした origin の clone。`main` を渡せば本番ブランチのバージョンもそれにし、`tags` のタグを origin に置く。"""
    work = _origin_with_change(tmp_path, test_only=False)
    manifest = work / "tools" / "kit" / ".claude-plugin" / "plugin.json"
    write_json(manifest, {"name": "kit", "version": develop})
    git_sandbox.sh(work, "commit", "-q", "-am", "dev bump")
    git_sandbox.sh(work, "push", "-q", "origin", "develop")
    if main is not None:
        git_sandbox.sh(work, "switch", "-q", "main")
        write_json(manifest, {"name": "kit", "version": main})
        git_sandbox.sh(work, "commit", "-q", "-am", "released")
        git_sandbox.sh(work, "push", "-q", "origin", "main")
        git_sandbox.sh(work, "switch", "-q", "develop")
    for tag in tags:
        git_sandbox.sh(work, "tag", tag, "origin/main")
        git_sandbox.sh(work, "push", "-q", "origin", tag)
    return work


def test_issue_2554_production_skips_tagged_version(tmp_path: Path) -> None:
    """#2554: develop のバージョンの基底（1.2.4）が既にタグにあれば、その版数で組まず次に空いているバージョンへ繰り上げる。"""
    work = _develop_at(tmp_path, "1.2.4-dev.2", tags=("kit--v1.2.4",))
    facts = assemble.collect(work, _hub(tmp_path), _target("production", "patch"), STRATEGY)
    assert [p[:3] for p in facts.planned] == [("kit", "1.2.4-dev.2", "1.2.5")]


def test_issue_2554_reversed_reservation_stays_above_production(tmp_path: Path) -> None:
    """#2554: 低いバージョンを予約したレーンが後に出しても（本番 1.2.5、develop 1.2.4-dev.1）、本番のバージョンより大きいバージョンで組む。"""
    work = _develop_at(tmp_path, "1.2.4-dev.1", main="1.2.5")
    facts = assemble.collect(work, _hub(tmp_path), _target("production", "patch"), STRATEGY)
    assert [p.next for p in facts.planned] == ["1.2.6"]


def test_issue_2554_dev_channel_skips_shipped_base(tmp_path: Path) -> None:
    """#2554: 開発版のチャネルも、出し済みの基底の接尾辞のバージョンを組まない。"""
    work = _develop_at(tmp_path, "1.2.4-dev.2", tags=("kit--v1.2.4",))
    facts = assemble.collect(work, _hub(tmp_path), _target("dev", "patch"), STRATEGY)
    assert [p.next for p in facts.planned] == ["1.2.5-dev.1"]


def _open_pulls(hub: FakeHub, *heads: tuple[int, str]) -> FakeHub:
    hub.responses[("GET", "/repos/o/r/pulls")] = [{"number": n, "head": {"ref": ref}} for n, ref in heads]
    return hub


@pytest.mark.parametrize("head", ["release/v9.9.9", "develop"])
def test_issue_2441_production_waits_while_another_release_is_open(tmp_path: Path, head: str) -> None:
    """#2441: 本番ブランチ宛ての別のリリースの PR が開いている間は、ブランチも PR も作らずに止まる。"""
    work = _origin_with_change(tmp_path, test_only=False)
    hub = _open_pulls(_hub(tmp_path), (41, head))
    with pytest.raises(assemble.ReleaseOpen, match="#41"):
        assemble.assemble(work, hub, _target("production", "patch"), STRATEGY)
    assert not [r for r in hub.requests if r[0] == "POST"]
    assert git_sandbox.sh(work, "ls-remote", "--heads", "origin", "release/v1.2.4") == ""


def test_issue_2441_builds_once_the_other_release_is_closed(tmp_path: Path) -> None:
    """#2441: 本番ブランチ宛ての PR がリリースでなければ（閉じた後の観測）組む。開発版のチャネルは待たない。"""
    work = _origin_with_change(tmp_path, test_only=False)
    built = assemble.assemble(work, _open_pulls(_hub(tmp_path), (42, "feat/y")), _target("production", "patch"), STRATEGY)
    assert built.branch == "release/v1.2.4"
    other = _origin_with_change(tmp_path / "dev", test_only=False)
    dev = assemble.assemble(other, _open_pulls(_hub(tmp_path / "dev"), (41, "release/v9.9.9")), _target("dev", "patch"), STRATEGY)
    assert dev.version == "1.2.4-dev.1"


def test_issue_2441_cli_reports_refused() -> None:
    """#2441: 待ちは停止理由の種類 refused で返す（呼び手は閉じた後に打ち直す）。"""
    exc = assemble.ReleaseOpen("main 宛てのリリースの PR #41 が開いている")
    assert release_cli._stopped_of(exc)["cause"]["kind"] == "refused"


@pytest.mark.parametrize("synced", [False, True])
def test_issue_3172_no_empty_release_after_release_when_only_a_closed_pull_remains(tmp_path: Path, synced: bool) -> None:
    """#3172: 出した後にマージされずに閉じた PR しか無ければ（ベースブランチに新しい変化が無い）、何度打っても空のリリースを組まない。

    組み立てはリクエストの PR ではなく範囲（本番ブランチ...ベースブランチ）から読むため、閉じた PR は入らない。戻す PR を
    マージする前（`synced` が偽）と後のどちらでも同じ。
    """
    work = _origin_with_change(tmp_path, test_only=False)
    git_sandbox.sh(work, "switch", "-q", "-c", "release/v1.2.4")
    write_json(work / "tools" / "kit" / ".claude-plugin" / "plugin.json", {"name": "kit", "version": "1.2.4"})
    git_sandbox.sh(work, "commit", "-q", "-am", "Release: kit v1.2.4")
    git_sandbox.sh(work, "switch", "-q", "main")
    git_sandbox.sh(work, "merge", "-q", "--no-ff", "release/v1.2.4", "-m", "Merge pull request #9 from o/release/v1.2.4")
    git_sandbox.sh(work, "push", "-q", "origin", "main")
    git_sandbox.sh(work, "tag", "kit--v1.2.4")
    git_sandbox.sh(work, "push", "-q", "origin", "kit--v1.2.4")
    git_sandbox.sh(work, "switch", "-q", "develop")
    if synced:
        git_sandbox.sh(work, "merge", "-q", "--no-ff", "main", "-m", "Merge pull request #10 from o/main")
        git_sandbox.sh(work, "push", "-q", "origin", "develop")
    for _ in range(2):
        hub = _hub(tmp_path)
        with pytest.raises(assemble.NothingToRelease):
            assemble.assemble(work, hub, _target("production", "patch"), STRATEGY)
        assert hub.requests == []


def test_pr_4854_symlinked_setting_in_the_commit_is_not_followed(tmp_path: Path) -> None:
    """PR 4854 の t4731490688: 資料に記すコミットの `.ndf/project.json` がシンボリックリンクなら、リンク先の別の設定を読まずに止まる。"""
    repo = init_repo(tmp_path / "linked")
    write_json(repo / "other" / "project.json", {"version": 1, "branch_strategy": _plugin_on_develop()})
    (repo / ".ndf").mkdir()
    (repo / ".ndf" / "project.json").symlink_to(Path("..") / "other" / "project.json")
    git_sandbox.sh(repo, "add", "-A")
    git_sandbox.sh(repo, "commit", "-q", "-m", "linked")
    with pytest.raises(assemble.branch_strategy.StrategyError):
        assemble._head_section(git_mod.Git(repo), "HEAD")


def _interfering(monkeypatch: pytest.MonkeyPatch, after_remove: Callable[[], None]) -> None:
    """一時の作業場所を外した直後に `after_remove` を流す（別の作業場所が同じ参照に触れた状態を、子のプロセスを増やさずに作る）。"""
    held = git_mod.Git.attempt

    def attempt(self: git_mod.Git, *args: str) -> git_mod.Completed:
        done = held(self, *args)
        if args[:2] == ("worktree", "remove") and done.returncode == 0:
            after_remove()
        return done

    monkeypatch.setattr(git_mod.Git, "attempt", attempt)


def test_pr_4854_moved_release_ref_is_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """PR 4854 の t4731591599: 一時の作業場所を外した後に参照が別の値へ動いたら、今回の値と比べて消さずに残し、理由を出す。"""
    work = _origin_with_change(tmp_path, test_only=False)
    other = git_sandbox.sh(work, "rev-parse", "origin/main").strip()
    _interfering(monkeypatch, lambda: git_sandbox.sh(work, "update-ref", "refs/heads/release/v1.2.4", other))
    assemble.assemble(work, _hub(tmp_path), _target("production", "patch"), STRATEGY)
    assert git_sandbox.sh(work, "rev-parse", "refs/heads/release/v1.2.4").strip() == other
    assert "release/v1.2.4" in capsys.readouterr().err


def test_pr_4854_release_ref_used_by_another_worktree_is_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """PR 4854 の t4731591300・t4731591599: 外した後に別の作業場所がリリースブランチを取り出していれば、参照を消さずに残す。"""
    work = _origin_with_change(tmp_path, test_only=False)
    taken = tmp_path / "taken"
    _interfering(monkeypatch, lambda: git_sandbox.sh(work, "worktree", "add", "-q", str(taken), "release/v1.2.4"))
    assemble.assemble(work, _hub(tmp_path), _target("production", "patch"), STRATEGY)
    assert git_sandbox.sh(taken, "branch", "--show-current").strip() == "release/v1.2.4"
    assert git_sandbox.sh(work, "branch", "--list", "release/v1.2.4").strip() != ""
    assert "release/v1.2.4" in capsys.readouterr().err


def test_pr_4854_failed_worktree_removal_leaves_the_path_and_prunes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """PR 4854 の t4731591592: 一時の作業場所を外せなければ、ほかの作業場所の登録を消す `worktree prune` を打たず、パスと理由を残す。
    その作業場所が取り出したリリースブランチも消さない。"""
    work = _origin_with_change(tmp_path, test_only=False)
    stale = tmp_path / "stale"
    git_sandbox.sh(work, "worktree", "add", "-q", "--detach", str(stale))
    shutil.rmtree(stale)  # 利用者の作業場所で、ディレクトリだけが一時に見えない（prune なら登録が消える）
    held = git_mod.Git.attempt
    calls: list[tuple[str, ...]] = []

    def attempt(self: git_mod.Git, *args: str) -> git_mod.Completed:
        calls.append(args)
        if args[:2] == ("worktree", "remove"):
            return git_mod.Completed(1, "", "fatal: 外せない")
        return held(self, *args)

    monkeypatch.setattr(git_mod.Git, "attempt", attempt)
    assemble.assemble(work, _hub(tmp_path), _target("production", "patch"), STRATEGY)
    monkeypatch.setattr(git_mod.Git, "attempt", held)
    assert not [c for c in calls if c[:2] == ("worktree", "prune")]
    assert f"worktree {stale}" in git_sandbox.sh(work, "worktree", "list", "--porcelain")
    err = capsys.readouterr().err
    left = next(
        Path(line.split()[1])
        for line in git_sandbox.sh(work, "worktree", "list", "--porcelain").splitlines()
        if line.startswith("worktree ") and workspace.WORK_PREFIX in line
    )
    assert left.name == "work" and left.parent.name in err and "外せない" in err
    assert git_sandbox.sh(work, "branch", "--list", "release/v1.2.4").strip() != ""
    git_sandbox.sh(work, "worktree", "remove", "--force", str(left))
    shutil.rmtree(left.parent, ignore_errors=True)


def test_pr_4854_failed_worktree_add_masks_urls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PR 4854 の t4731591601: 一時の作業場所を作れないときの Git の診断は、URL の認証情報とクエリを伏せてから結果に載せる。"""
    work = _origin_with_change(tmp_path, test_only=False)
    held = git_mod.Git.attempt

    def attempt(self: git_mod.Git, *args: str) -> git_mod.Completed:
        if args[:2] == ("worktree", "add"):
            return git_mod.Completed(128, "", "fatal: https://user:secret@example.invalid/r.git?token=leak")
        return held(self, *args)

    monkeypatch.setattr(git_mod.Git, "attempt", attempt)
    with pytest.raises(assemble.AssembleError) as caught:
        assemble.assemble(work, _hub(tmp_path), _target("production", "patch"), STRATEGY)
    assert "secret" not in str(caught.value) and "leak" not in str(caught.value)


def test_pr_4854_push_to_another_repository_stops_before_steps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PR 4854 の t4731591604: push の送り先が PR を作るリポジトリでなければ、手順を流さず、送らず、PR も作らずに止まる。"""
    work = _origin_with_change(tmp_path, test_only=False)
    git_sandbox.sh(work, "remote", "set-url", "--push", "origin", "https://github.com/someone/else.git")
    ran: list[str] = []
    step = decl_mod.Step("never", "production", ("unused",), ())
    monkeypatch.setattr(assemble.decl_mod, "load", lambda _root: decl_mod.NdfSettings(steps=(step,)))
    monkeypatch.setattr(assemble.decl_mod, "run_step", lambda _root, s, _version: ran.append(s.name))
    hub = _hub(tmp_path)
    target = dataclasses.replace(_target("production", "patch"), push_repo="o/r")
    with pytest.raises(assemble.AssembleError, match="someone/else"):
        assemble.assemble(work, hub, target, STRATEGY)
    assert ran == [] and not [r for r in hub.requests if r[0] == "POST"]
    assert git_sandbox.sh(work, "branch", "--list", "release/v1.2.4").strip() == ""


def test_pr_4854_push_to_the_same_repository_passes(tmp_path: Path) -> None:
    """PR 4854 の t4731591604: push の送り先がすべて PR を作るリポジトリなら（大文字と小文字は区別しない）通る。"""
    work = _origin_with_change(tmp_path, test_only=False)
    git_sandbox.sh(work, "remote", "set-url", "--push", "origin", "https://github.com/O/R.git")
    target = dataclasses.replace(_target("production", "patch"), push_repo="o/r")
    assemble._require_push_to(git_mod.Git(work), target)


def test_pr_4854_cli_reads_the_committed_remote(tmp_path: Path) -> None:
    """PR 4854 の t4731591604: `assemble`・`materials` の送り先のリモート名は、メインディレクトリの作業中の `.ndf/worktree.json`
    でなく HEAD のコミットの設定から読む。"""
    work = _origin_with_change(tmp_path, test_only=False)
    commit_files(work, {".ndf/worktree.json": json.dumps({"version": 1, "remote": "origin"}) + "\n"}, "remote")
    write_json(work / ".ndf" / "worktree.json", {"version": 1, "remote": "elsewhere"})
    assert release_cli._committed_remote(argparse.Namespace(root=str(work))) == "origin"


# --- #4795 の Task 3: 資料の届き方は PR の HEAD の設定から、「マージ先:」「設定のバージョン:」はマージ先の設定から ---------------------


def _base_oid(work: Path) -> str:
    """origin の本番ブランチ（マージ先）の `.ndf/project.json` の blob の oid。"""
    git_sandbox.sh(work, "fetch", "-q", "origin")
    return git_sandbox.sh(work, "rev-parse", "origin/main:.ndf/project.json").strip()


def _commit_head_setting(work: Path, setting: dict) -> None:
    """範囲の終点（`develop`）へ設定 `setting` をコミットして origin へ送る。"""
    write_json(work / ".ndf" / "project.json", {"version": 1, "branch_strategy": setting})
    git_sandbox.sh(work, "commit", "-q", "-am", "HEAD の届け先を変えた")
    git_sandbox.sh(work, "push", "-q", "origin", "develop")


def test_4795_i2_reach_from_the_head_and_the_version_from_the_merge_target(tmp_path: Path) -> None:
    """I2（設定の取得元）: 手元・マージ先・HEAD の設定を別の届け先にすると、届き方は HEAD、oid はマージ先の値になり、手元は使わない。

    HEAD がリリースの設定を変えるので、変更前（マージ先の設定での操作）と変更後の行が資料に載る。"""
    work = _origin_with_change(tmp_path, test_only=False)
    head_setting = _new_delivery()
    _commit_head_setting(work, head_setting)
    local = _plugin_on_develop()
    local["release"]["deliveries"] = [
        {"target": "手元の届け先", "kind": "manual", "trigger": "手", "channel": "production", "versioned": False}
    ]
    write_json(work / ".ndf" / "project.json", {"version": 1, "branch_strategy": local})
    hub = _hub(tmp_path)
    facts = assemble.collect(work, hub, _target("production", "patch"), STRATEGY)
    assert facts.approval == forms_decide.facts_of(head_setting, "main")
    assert (facts.base, facts.config_oid) == ("main", _base_oid(work)) and hub.file_reads == ["main"]
    assert facts.before == forms_decide.operation(forms_decide.facts_of(STRATEGY.section, "main"))
    text = materials_decide.render(facts)
    assert "新しい届け先" in text and "手元の届け先" not in text
    assert f"変更前: {facts.before}。変更後: {forms_decide.operation(facts.approval)}" in text


def test_4795_head_behind_the_merge_target_with_a_changed_release_stops(tmp_path: Path) -> None:
    """PR 自身がリリースの設定を変える: HEAD がマージ先の HEAD を含まなければ資料を組まずに止まる。設定が同じなら含まなくても組む。"""
    work = _origin_with_change(tmp_path, test_only=False)
    git_sandbox.sh(work, "switch", "-q", "-c", "main", "origin/main")
    commit_files(work, {"other.txt": "x\n"}, "main だけが進んだ")
    git_sandbox.sh(work, "push", "-q", "origin", "main")
    git_sandbox.sh(work, "switch", "-q", "develop")
    facts = assemble.collect(work, _hub(tmp_path), _target("production", "patch"), STRATEGY)
    assert facts.before is None and facts.config_oid == _base_oid(work)
    _commit_head_setting(work, _new_delivery())
    with pytest.raises(assemble.PullUnsettled, match="HEAD を含まない"):
        assemble.collect(work, _hub(tmp_path), _target("production", "patch"), STRATEGY)
    assert release_cli._stopped_of(assemble.PullUnsettled("x"))["cause"]["kind"] == "refused"


def test_4795_assemble_body_fixes_the_lines_read_from_the_created_pull(tmp_path: Path) -> None:
    """版上げ PR の資料（`assemble`）: 本文は「マージ先:」「設定のバージョン:」の行を持ち、PR を作った後の照会の値で組む。"""
    work = _origin_with_change(tmp_path, test_only=False)
    hub = _hub(tmp_path)
    built = assemble.assemble(work, hub, _target("production", "patch"), STRATEGY)
    body = next(p for m, path, p in hub.requests if m == "PATCH")["body"]
    assert "\n".join(materials_decide.material_lines(built.facts.head, "main", _base_oid(work))) in body
    assert hub.file_reads == ["main", "main"]  # push の前の read_base と、PR を作った後の read_pair


def test_4795_assemble_stops_before_push_when_the_release_commit_is_behind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """手順の writes がリリースの設定を変え、版上げのコミットがマージ先の HEAD を含まなければ、送らず PR も作らない。"""
    work = _origin_with_change(tmp_path, test_only=False)
    git_sandbox.sh(work, "switch", "-q", "-c", "main", "origin/main")
    commit_files(work, {"other.txt": "x\n"}, "main だけが進んだ")
    git_sandbox.sh(work, "push", "-q", "origin", "main")
    git_sandbox.sh(work, "switch", "-q", "develop")
    step = decl_mod.Step("deliveries", "production", ("unused",), (".ndf/project.json",))
    monkeypatch.setattr(assemble.decl_mod, "load", lambda _root: decl_mod.NdfSettings(steps=(step,)))
    monkeypatch.setattr(
        assemble.decl_mod,
        "run_step",
        lambda root, _step, _version: write_json(root / ".ndf" / "project.json", {"version": 1, "branch_strategy": _new_delivery()}),
    )
    hub = _hub(tmp_path)
    with pytest.raises(assemble.PullUnsettled, match="HEAD を含まない"):
        assemble.assemble(work, hub, _target("production", "patch"), STRATEGY)
    assert not [r for r in hub.requests if r[0] == "POST"]
    assert git_sandbox.sh(work, "ls-remote", "--heads", "origin", "release/v1.2.4").strip() == ""


def test_4795_assemble_leaves_the_body_unwritten_when_the_pull_moved(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PR を作った後の照会で HEAD が push した SHA と違えば、本文を書かずに止まり、PR 番号と作り直しのコマンドを返す。"""
    work = _origin_with_change(tmp_path, test_only=False)
    hub = _hub(tmp_path)
    hub.pull_override = {"headRefOid": "f" * 40}
    with pytest.raises(assemble.BodyUnwritten, match="materials --pr 9") as got:
        assemble.assemble(work, hub, _target("production", "patch"), STRATEGY)
    assert (got.value.pr, got.value.refused) == (9, True)
    assert not [r for r in hub.requests if r[0] == "PATCH"]
    monkeypatch.setattr(release_cli, "_committed_remote", lambda args: "origin")
    monkeypatch.setattr(release_cli, "_hub", lambda args, remote=None: hub)
    monkeypatch.setattr(release_cli, "_committed_strategy", lambda args: STRATEGY)
    monkeypatch.setattr(release_cli.assemble, "assemble", lambda *a, **k: (_ for _ in ()).throw(got.value))
    args = argparse.Namespace(
        root=str(work),
        channel="production",
        level="patch",
        base="develop",
        production="main",
        plugin=None,
        units=(),
        target_pr=None,
        prs=(),
    )
    out = release_cli.cmd_assemble(args)
    assert out["status"] == "stopped" and out["cause"]["kind"] == "refused" and out["outputs"] == {"pr": 9}


def _rebuilt(tmp_path: Path, work: Path, hub: FakeHub, head: str) -> materials_decide.Facts:
    """版上げ PR #9 の HEAD を `head` にして（origin の `refs/pull/9/head` と照会の PR の状態）、`--pr 9` で資料を作り直す。"""
    git_sandbox.sh(work, "push", "-q", "-f", "origin", f"{head}:refs/pull/9/head")
    hub.pulls[9] = _fakes_pull(9, head=head, base="main", ref="release/v1.2.4")
    return assemble.collect(work, hub, dataclasses.replace(_target("production", "patch"), pr=9), STRATEGY)


def test_4795_materials_with_pr_rebuild_the_existing_release_pull(tmp_path: Path) -> None:
    """既にある版上げ PR の資料を作り直す（`--pr`）: 照会で確かめた PR の HEAD までを集計し、上げ済みのバージョンをもう 1 度上げない。

    PR の HEAD が更新されれば、更新後の HEAD で組む。照会と取得の HEAD が違えば作らずに止まる。"""
    work = _origin_with_change(tmp_path, test_only=False)
    hub = _hub(tmp_path)
    built = assemble.assemble(work, hub, _target("production", "patch"), STRATEGY)
    facts = _rebuilt(tmp_path, work, hub, built.facts.head)
    assert [p[:3] for p in facts.planned] == [("kit", "1.2.3", "1.2.4")]
    assert (facts.head, facts.base, facts.config_oid) == (built.facts.head, "main", _base_oid(work))
    assert [p.number for p in facts.pulls] == [5] and facts.approval == built.facts.approval
    # PR の HEAD に直しのコミットを積むと、資料はその HEAD で組む（打った作業場所は範囲の終点でなくてよい）
    git_sandbox.sh(work, "fetch", "-q", "origin", "release/v1.2.4")
    git_sandbox.sh(work, "switch", "-q", "-c", "fix", "origin/release/v1.2.4")
    fixed = commit_files(work, {"tools/kit/b.py": "y = 2\n"}, "直した")
    git_sandbox.sh(work, "switch", "-q", "develop")
    assert _rebuilt(tmp_path, work, hub, fixed).head == fixed
    # 照会の PR の状態は前の HEAD のまま、origin の PR の HEAD だけが進むと、資料を作らずに止まる
    git_sandbox.sh(work, "push", "-q", "-f", "origin", f"{built.facts.head}:refs/pull/9/head")
    hub.pulls[9] = _fakes_pull(9, head=fixed, base="main", ref="release/v1.2.4")
    with pytest.raises(assemble.PullUnsettled, match="照会と取得の間に PR の HEAD が進んだ"):
        assemble.collect(work, hub, dataclasses.replace(_target("production", "patch"), pr=9), STRATEGY)


def test_pr_5177_materials_with_pr_keep_the_users_tracking_ref(tmp_path: Path) -> None:
    """r2-2: `--pr` の資料の PR の取得は参照を作らず、利用者のリモート追跡の参照 `origin/pull/<番号>` を書き換えない。"""
    work = _origin_with_change(tmp_path, test_only=False)
    hub = _hub(tmp_path)
    built = assemble.assemble(work, hub, _target("production", "patch"), STRATEGY)
    mine = git_sandbox.sh(work, "rev-parse", "origin/main").strip()
    git_sandbox.sh(work, "update-ref", "refs/remotes/origin/pull/9", mine)
    before = set(git_sandbox.sh(work, "for-each-ref", "--format=%(refname)").split())
    assert _rebuilt(tmp_path, work, hub, built.facts.head).head == built.facts.head
    assert git_sandbox.sh(work, "rev-parse", "refs/remotes/origin/pull/9").strip() == mine
    after = set(git_sandbox.sh(work, "for-each-ref", "--format=%(refname)").split())
    assert [r for r in after - before if "pull" in r] == []


def test_4795_merge_target_without_a_setting_stops(tmp_path: Path) -> None:
    """マージ先に設定のファイルが無ければ、マージを許す規則と設定のバージョンが決まらないので資料を組まずに止まる。"""
    work = _origin_with_change(tmp_path, test_only=False)
    git_sandbox.sh(work, "switch", "-q", "-c", "main", "origin/main")
    git_sandbox.sh(work, "rm", "-q", ".ndf/project.json")
    git_sandbox.sh(work, "commit", "-q", "-m", "設定を消した")
    git_sandbox.sh(work, "push", "-q", "origin", "main")
    git_sandbox.sh(work, "switch", "-q", "develop")
    with pytest.raises(assemble.branch_strategy.StrategyError, match="マージ先 main に設定のファイル"):
        assemble.collect(work, _hub(tmp_path), _target("production", "patch"), STRATEGY)
