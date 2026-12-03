"""版数の変化の判定（#5119）: 2 つのコミットの間で変わった単位・コミットごとの登録の読み・まとめの PR が版数を変えないことの確かめ。"""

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
    """2 つのコミットの間で版数が変わった単位と新しい版数を返す。変わらなければ空。新しい側にツリーの ID を渡しても同じ結果。"""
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
    # 古い側に定義の無い単位（新しく足したプラグイン）は、新しい側の版数で返る
    added = _plugin_commit(root, {"late": "0.0.1"}, register=("kit", "mcp-x", "late"), message="late を足した")
    assert tagging.versions_changed(repo_git, store, store_mod.PluginStore(root).units(), after, added) == [
        (store_mod.Unit("late", "plugins/late"), "0.0.1")
    ]
    # 公開の読み方（第 1 親との比較）は変わらない
    assert tagging._released_by_files(repo_git, store, found, after) == [(store_mod.Unit("mcp-x", "plugins/mcp/x"), "0.2.0")]


def test_issue_5119_units_at_reads_the_registration_of_the_given_ref_not_the_working_copy(tmp_path: Path) -> None:
    """`plugin` の `units_at` は、指定したコミットかツリーの登録を `git show` で読む。作業場所の登録は読まない。
    `json`・`pubspec`・`tag`・`none` は `units()` と同じ単位で、git を起動しない。"""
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
    """`bundle_drift` は `after`（ツリーも可）の設定と登録から保存先と単位を作る。登録に触れずにそのプラグインの定義の版数を変える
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
    unversioned = section("web-develop")
    unversioned["release"].update(version_store={"kind": "none"}, tag=None, github_release=False)
    write_json(root / ".ndf" / "project.json", {"version": 1, "branch_strategy": unversioned})
    git_sandbox.sh(root, "add", "-A")
    git_sandbox.sh(root, "commit", "-q", "-m", "版数を持たない設定に移した")
    assert tagging.bundle_drift(repo_git, "o/r", base, "HEAD") == []
