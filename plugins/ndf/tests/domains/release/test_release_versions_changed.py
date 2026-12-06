"""版数の変化の判定（#5119）: 2 つのコミットの間で変わったユニット・コミットごとの登録の読み・まとめの PR が版数を変えないことの確かめ。"""

from __future__ import annotations

from pathlib import Path

import git_sandbox
import pytest

from ndf.adapters import git as git_mod
from ndf.core.branch_strategy import Strategy
from ndf.domains.release import tagging
from ndf.domains.release import version_store as store_mod

from ._fakes import init_repo, section, write_json


def _plugin_commit(root: Path, versions: dict[str, str], *, register: tuple[str, ...] = ("kit", "mcp-x"), message: str = "c") -> str:
    """マーケットプレイスの登録と、プラグインごとのバージョンの定義（Claude Code 側だけ）を書いてコミットし、コミットの SHA を返す。"""
    dirs = {"kit": "tools/kit", "mcp-x": "plugins/mcp/x", "late": "plugins/late"}
    write_json(root / ".claude-plugin" / "marketplace.json", {"plugins": [{"name": n, "source": f"./{dirs[n]}"} for n in register]})
    for name, version in versions.items():
        write_json(root / dirs[name] / ".claude-plugin" / "plugin.json", {"name": name, "version": version})
    git_sandbox.sh(root, "add", "-A")
    git_sandbox.sh(root, "commit", "-q", "--allow-empty", "-m", message)
    return git_sandbox.sh(root, "rev-parse", "HEAD").strip()


def _plugin_store(root: Path) -> store_mod.VersionStore:
    return store_mod.load(root, Strategy(section("plugin")), "o/r")


def test_issue_5119_versions_changed_returns_the_units_whose_version_changed(tmp_path: Path) -> None:
    """2 つのコミットの間で版数が変わったユニットと新しい版数を返す。変わらなければ空。新しい側にツリーの ID を渡しても同じ結果。"""
    root = init_repo(tmp_path / "repo")
    repo_git = git_mod.Git(root)
    before = _plugin_commit(root, {"kit": "1.0.0", "mcp-x": "0.1.0"})
    same = _plugin_commit(root, {"kit": "1.0.0", "mcp-x": "0.1.0"}, message="same")
    after = _plugin_commit(root, {"kit": "1.0.0", "mcp-x": "0.2.0"}, message="x だけ")
    store = _plugin_store(root)
    found = store.units()
    assert tagging.versions_changed(repo_git, store, found, before, same) == []
    assert tagging.versions_changed(repo_git, store, found, before, after) == [(store_mod.Unit("mcp-x", "plugins/mcp/x"), "0.2.0")]
    tree = git_sandbox.sh(root, "rev-parse", f"{after}^{{tree}}").strip()
    assert tagging.versions_changed(repo_git, store, found, before, tree) == tagging.versions_changed(repo_git, store, found, before, after)
    # 古い側に定義の無いユニット（新しく足したプラグイン）は、新しい側の版数で返る
    added = _plugin_commit(root, {"late": "0.0.1"}, register=("kit", "mcp-x", "late"), message="late を足した")
    assert tagging.versions_changed(repo_git, store, store_mod.PluginStore(root).units(), after, added) == [
        (store_mod.Unit("late", "plugins/late"), "0.0.1")
    ]
    # 公開の読み方（第 1 親との比較）は変わらない
    assert tagging._released_by_files(repo_git, store, found, after) == [(store_mod.Unit("mcp-x", "plugins/mcp/x"), "0.2.0")]


def test_issue_5119_units_at_reads_the_registration_of_the_given_ref_not_the_working_copy(tmp_path: Path) -> None:
    """`plugin` の `units_at` は、指定したコミットかツリーの登録を `git show` で読む。作業場所の登録は読まない。
    `json`・`pubspec`・`tag`・`none` は `units()` と同じユニットで、git を起動しない。"""
    root = init_repo(tmp_path / "repo")
    repo_git = git_mod.Git(root)
    old = _plugin_commit(root, {"kit": "1.0.0"}, register=("kit",))
    _plugin_commit(root, {"kit": "1.0.0", "mcp-x": "0.1.0"}, message="登録を足した")
    store = _plugin_store(root)
    assert [u.name for u in store.units()] == ["kit", "mcp-x"]  # 作業場所の登録
    assert [u.name for u in store.units_at(repo_git, old)] == ["kit"]
    assert [u.name for u in store.units_at(repo_git, git_sandbox.sh(root, "rev-parse", "HEAD^{tree}").strip())] == ["kit", "mcp-x"]
    empty_tree = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"  # git の空のツリー
    with pytest.raises(store_mod.StoreError, match="marketplace.json"):
        store.units_at(repo_git, empty_tree)
    never = git_mod.Git.offline(tmp_path / "nowhere")  # git を起動すれば失敗する
    for kind in ("json", "pubspec", "tag", "none"):
        unit_store = store_mod.KINDS[kind].from_setting(
            root, "app", {"kind": kind, "path": "p", "pointer": "/version"}, {"tag": "v{version}"}
        )
        assert unit_store.units_at(never, "HEAD") == unit_store.units()


def test_issue_5119_reads_files_follows_the_store_kind() -> None:
    assert [store_mod.reads_files(k) for k in ("plugin", "json", "pubspec", "tag", "none")] == [True, True, True, False, False]
    with pytest.raises(store_mod.StoreError):
        store_mod.reads_files("mystery")


def test_issue_5119_bundle_drift_compares_through_the_tree_config_and_registration(tmp_path: Path) -> None:
    """`bundle_drift` は `after`（ツリーも可）の設定と登録から保存先とユニットを作る。登録に触れずにそのプラグインの定義の版数を変える
    変更も、登録の無い新しいプラグインの初期の版数も、見落とさない。版数を持たない保存先（`tag`）は空。"""
    root = init_repo(tmp_path / "repo")
    repo_git = git_mod.Git(root)
    (root / ".ndf").mkdir()
    write_json(root / ".ndf" / "project.json", {"version": 1, "branch_strategy": section("plugin")})
    base = _plugin_commit(root, {"kit": "1.0.0", "mcp-x": "0.1.0"}, register=("kit", "mcp-x"))
    quiet = _plugin_commit(root, {}, message="文書だけ")
    assert tagging.bundle_drift(repo_git, "o/r", base, quiet) == []
    drifted = _plugin_commit(root, {"mcp-x": "9.9.9"}, message="版数を変えた")
    tree = git_sandbox.sh(root, "rev-parse", f"{drifted}^{{tree}}").strip()
    for after in (drifted, tree):
        assert tagging.bundle_drift(repo_git, "o/r", base, after) == [(store_mod.Unit("mcp-x", "plugins/mcp/x"), "9.9.9")]
    added = _plugin_commit(root, {"late": "0.0.1"}, register=("kit", "mcp-x", "late"), message="late を足した")
    assert [(u.name, v) for u, v in tagging.bundle_drift(repo_git, "o/r", drifted, added)] == [("late", "0.0.1")]
    # PR 5197 の r1-8: 版数の定義を消したユニットも、版数を変えたと数える（公開の `versions_changed` は数えない）
    git_sandbox.sh(root, "rm", "-q", "plugins/late/.claude-plugin/plugin.json")
    git_sandbox.sh(root, "commit", "-q", "-m", "late の定義を消した")
    assert [(u.name, v) for u, v in tagging.bundle_drift(repo_git, "o/r", added, "HEAD")] == [("late", tagging.NO_VERSION)]
    # 登録だけを別の場所の定義へ切り替えて、利用者に見える版数を変えたものも数える（版数のパスには差分が無い）
    write_json(root / "plugins" / "other" / ".claude-plugin" / "plugin.json", {"name": "kit", "version": "5.0.0"})
    git_sandbox.sh(root, "add", "-A")
    git_sandbox.sh(root, "commit", "-q", "-m", "別の定義を置いた")
    placed = git_sandbox.sh(root, "rev-parse", "HEAD").strip()
    manifest = {"plugins": [{"name": "kit", "source": "./plugins/other"}, {"name": "mcp-x", "source": "./plugins/mcp/x"}]}
    write_json(root / ".claude-plugin" / "marketplace.json", manifest)
    git_sandbox.sh(root, "commit", "-q", "-am", "登録だけを切り替えた")
    assert [(u.name, v) for u, v in tagging.bundle_drift(repo_git, "o/r", placed, "HEAD")] == [("kit", "5.0.0")]
    # 版数をファイルで持たない保存先へ切り替えると、見えていた版数が無くなったと数える
    unversioned = section("web-develop")
    unversioned["release"].update(version_store={"kind": "none"}, tag=None, github_release=False)
    write_json(root / ".ndf" / "project.json", {"version": 1, "branch_strategy": unversioned})
    git_sandbox.sh(root, "add", "-A")
    git_sandbox.sh(root, "commit", "-q", "-m", "版数を持たない設定に移した")
    assert {u.name for u, _ in tagging.bundle_drift(repo_git, "o/r", base, "HEAD")} == {"kit", "mcp-x"}
    assert tagging.bundle_drift(repo_git, "o/r", "HEAD", "HEAD") == []


def test_pr_5197_publish_reads_each_commit_with_its_own_setting_and_registration(tmp_path: Path) -> None:
    """PR 5197 の r1-9: 1 回の push の各コミットは、そのコミットの設定と登録で判定する（push の先頭の登録を前のコミットに当てない。
    キューの検査が各項目のコミットで確かめるのと同じ）。"""
    root = init_repo(tmp_path / "repo")
    repo_git = git_mod.Git(root)
    (root / ".ndf").mkdir()
    write_json(root / ".ndf" / "project.json", {"version": 1, "branch_strategy": section("plugin")})
    first = _plugin_commit(root, {"kit": "1.0.0"}, register=("kit",))
    _plugin_commit(root, {"kit": "1.0.0", "mcp-x": "0.1.0"}, message="後のコミットで登録を足した")
    # 設定のファイルをコミットしていないコミットは、渡された設定と保存先で読む
    git_sandbox.sh(root, "rm", "-q", "-r", ".ndf")
    git_sandbox.sh(root, "commit", "-q", "-m", "設定を外した")
    bare = git_sandbox.sh(root, "rev-parse", "HEAD").strip()
    # 設定のファイルがあって読めないコミットは、渡された設定で読まずに止まる
    (root / ".ndf").mkdir()
    (root / ".ndf" / "project.json").write_text("{", encoding="utf-8")
    git_sandbox.sh(root, "add", "-A")
    git_sandbox.sh(root, "commit", "-q", "-m", "壊れた設定")
    broken = git_sandbox.sh(root, "rev-parse", "HEAD").strip()
    none = store_mod.NoneStore("app")  # push の先頭の設定の保存先（コミットに設定があれば使わない）
    given = (Strategy(section("web-develop")), none)
    settings = tagging._Settings(repo_git, root, "o/r", given, [first, bare, broken])
    at_first = settings.at(first)
    assert at_first.store.kind == "plugin" and [u.name for u in at_first.units] == ["kit"]
    assert at_first.strategy.section["release"]["tag"] == section("plugin")["release"]["tag"]
    assert settings.at(bare)[:2] == given
    with pytest.raises(tagging.PublishStopped, match="設定か登録を読めない"):
        settings.at(broken)


@pytest.mark.parametrize("renames", ["true", "copies", "false"])
def test_pr_5197_bundle_drift_counts_a_moved_version_file_as_removed(tmp_path: Path, renames: str) -> None:
    """PR 5197 の r2-1: 設定が指す版数のファイルを別名へ移したら、`diff.renames` の設定によらず、移動元を消したと数える
    （改名を検出すると差分は移動先だけを返し、版数のパスの変化を見落とす）。"""
    root = init_repo(tmp_path / "repo")
    git_sandbox.sh(root, "config", "diff.renames", renames)
    repo_git = git_mod.Git(root)
    (root / ".ndf").mkdir()
    write_json(root / ".ndf" / "project.json", {"version": 1, "branch_strategy": section("plugin")})
    base = _plugin_commit(root, {"kit": "1.0.0", "mcp-x": "0.1.0"})
    git_sandbox.sh(root, "mv", "plugins/mcp/x/.claude-plugin/plugin.json", "plugins/mcp/x/.claude-plugin/plugin.old.json")
    git_sandbox.sh(root, "commit", "-q", "-m", "版数のファイルを別名へ移した")
    assert [(u.name, v) for u, v in tagging.bundle_drift(repo_git, "o/r", base, "HEAD")] == [("mcp-x", tagging.NO_VERSION)]


def test_pr_5197_bundle_drift_counts_what_publish_would_tag(tmp_path: Path) -> None:
    """PR 5197 の r2-2: 版数を別の定義へ移し、移動先の値を元の版数へ上げたまとめは、両側の版数が同じでも、公開（第 1 親と両側を
    変更後の登録で読む）がタグを作るので、版数を変えたと数える。"""
    root = init_repo(tmp_path / "repo")
    repo_git = git_mod.Git(root)
    (root / ".ndf").mkdir()
    write_json(root / ".ndf" / "project.json", {"version": 1, "branch_strategy": section("plugin")})
    write_json(root / "plugins" / "other" / ".claude-plugin" / "plugin.json", {"name": "kit", "version": "0.9.0"})
    base = _plugin_commit(root, {"kit": "1.0.0", "mcp-x": "0.1.0"})
    write_json(root / "plugins" / "other" / ".claude-plugin" / "plugin.json", {"name": "kit", "version": "1.0.0"})
    manifest = {"plugins": [{"name": "kit", "source": "./plugins/other"}, {"name": "mcp-x", "source": "./plugins/mcp/x"}]}
    write_json(root / ".claude-plugin" / "marketplace.json", manifest)
    git_sandbox.sh(root, "commit", "-q", "-am", "kit の版数を別の定義へ移した")
    store = _plugin_store(root)
    published = tagging._released_by_files(repo_git, store, store.units_at(repo_git, "HEAD"), "HEAD")
    assert [(u.name, v) for u, v in published] == [("kit", "1.0.0")]
    assert [(u.name, v) for u, v in tagging.bundle_drift(repo_git, "o/r", base, "HEAD")] == [("kit", "1.0.0")]


def _moved_kit(root: Path, release: dict, version: str) -> str:
    """kit の版数 `version` を別の定義（`plugins/other`）へ移し、移動先の値を元の版数へそろえたまとめ。設定の `release` を差し替える。
    返すのは移す前のコミット。"""
    sec = section("plugin")
    sec["release"].update(release)
    (root / ".ndf").mkdir()
    write_json(root / ".ndf" / "project.json", {"version": 1, "branch_strategy": sec})
    write_json(root / "plugins" / "other" / ".claude-plugin" / "plugin.json", {"name": "kit", "version": "0.9.0"})
    base = _plugin_commit(root, {"kit": version, "mcp-x": "0.1.0"})
    write_json(root / "plugins" / "other" / ".claude-plugin" / "plugin.json", {"name": "kit", "version": version})
    manifest = {"plugins": [{"name": "kit", "source": "./plugins/other"}, {"name": "mcp-x", "source": "./plugins/mcp/x"}]}
    write_json(root / ".claude-plugin" / "marketplace.json", manifest)
    git_sandbox.sh(root, "commit", "-q", "-am", "kit の版数を別の定義へ移した")
    return base


@pytest.mark.parametrize(("release", "version"), [({"tag": None}, "1.0.0"), ({}, "1.0.0-dev.1")])
def test_pr_5197_bundle_drift_counts_publish_candidates_only_when_publish_tags_them(tmp_path: Path, release: dict, version: str) -> None:
    """PR 5197 の r3-7: 版数を別の定義へ移しただけ（利用者に見える版数は同じ）のまとめは、公開がタグを作らないとき（タグの書式が
    `null`・接尾辞の付いた開発版）には版数の変更として拒まない。"""
    root = init_repo(tmp_path / "repo")
    base = _moved_kit(root, release, version)
    assert tagging.bundle_drift(git_mod.Git(root), "o/r", base, "HEAD") == []


def test_pr_5197_bundle_drift_reads_each_version_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """PR 5197 の r3-9: 設定か登録が変わるまとめでも、同じコミット・同じ定義の版数は 1 回だけ読む（公開の候補と、両側の比較で共有する）。"""
    root = init_repo(tmp_path / "repo")
    base = _moved_kit(root, {}, "1.0.0")
    reads: list[tuple[str, store_mod.Unit]] = []
    real = store_mod.PluginStore.read
    monkeypatch.setattr(store_mod.PluginStore, "read", lambda self, g, ref, unit: reads.append((ref, unit)) or real(self, g, ref, unit))
    drift = tagging.bundle_drift(git_mod.Git(root), "o/r", base, "HEAD")
    assert [(u.name, v) for u, v in drift] == [("kit", "1.0.0")]
    assert reads and len(reads) == len(set(reads))
