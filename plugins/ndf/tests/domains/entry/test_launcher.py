"""ランチャー（plugins/ndf/cli/src/ndf_cli）の探し方と起動の確かめ（#5214）。exec・子プロセス・uv は起動しない。Codex の管理要件と信頼の判定は test_launcher_codex.py にある。"""

from __future__ import annotations

import hashlib
import json
import plistlib
import runpy
import stat
import sys
from pathlib import Path

import pytest
from launcher_support import (
    LAUNCHER,
    LOWER_TRUE,
    GIT_SOURCE,
    KEY,
    MP,
    TOP_MERGE,
    cands,
    claude_world,
    codex_config,
    make_root,
    merge_world,
    no_codex_policy,
    record,
    settings,
    with_managed,
)


def test_user_scope_enabled_by_user_settings(ndf_cli, world):
    tmp, config, project, nowhere, env = world
    root = make_root(tmp / "r1", "11.2.2")
    record(config, [{"scope": "user", "installPath": str(root)}])
    assert cands(ndf_cli, env, project, nowhere) == []  # どの設定にも項目が無ければ無効
    settings(config / "settings.json", True)
    assert cands(ndf_cli, env, project, nowhere) == [root]
    settings(project / ".claude" / "settings.local.json", False)  # 近い設定が先に効く
    assert cands(ndf_cli, env, project, nowhere) == []


def test_project_scope_only_for_ancestor(ndf_cli, world):
    tmp, config, project, nowhere, env = world
    inside = make_root(tmp / "r1", "11.2.2")
    outside = make_root(tmp / "r2", "11.3.0")
    record(
        config,
        [
            {"scope": "project", "projectPath": str(project), "installPath": str(inside)},
            {"scope": "project", "projectPath": str(tmp / "other"), "installPath": str(outside)},
        ],
    )
    settings(config / "settings.json", True)
    sub = project / "a" / "b"
    sub.mkdir(parents=True)
    assert cands(ndf_cli, env, sub, nowhere) == [inside]


def test_managed_scope_applies_to_every_project(ndf_cli, world):
    """組織が配った導入（scope: managed）は projectPath を持たず、有効なら今の作業場所によらず候補になる。"""
    tmp, config, project, nowhere, env = world
    root = make_root(tmp / "r1", "11.2.2")
    record(config, [{"scope": "managed", "installPath": str(root)}])
    assert cands(ndf_cli, env, project, nowhere) == []  # 有効と確かめられなければ入らない
    managed = tmp / "managed"
    settings(managed / "managed-settings.json", True)
    got = ndf_cli.launch.candidates(env, project, managed=managed, mdm=[], codex=no_codex_policy(ndf_cli, nowhere))
    assert got == [root]


def test_managed_false_beats_file_true_and_hidden_files_are_ignored(ndf_cli, world):
    tmp, config, project, nowhere, env = world
    root = make_root(tmp / "r1", "11.2.2")
    record(config, [{"scope": "user", "installPath": str(root)}])
    settings(config / "settings.json", True)
    managed = tmp / "managed"
    settings(managed / "managed-settings.json", True)
    settings(managed / "managed-settings.d" / "10-a.json", False)
    got = ndf_cli.launch.candidates(env, project, managed=managed, mdm=[], codex=no_codex_policy(ndf_cli, nowhere))
    assert got == []  # 追加のディレクトリの false が管理のファイルの true より先に効く
    (managed / "managed-settings.d" / "10-a.json").unlink()
    settings(managed / "managed-settings.json", False)
    settings(managed / "managed-settings.d" / ".override.json", True)  # 隠しファイルは読まない
    got = ndf_cli.launch.candidates(env, project, managed=managed, mdm=[], codex=no_codex_policy(ndf_cli, nowhere))
    assert got == []
    settings(managed / "managed-settings.json", True)
    got = ndf_cli.launch.candidates(env, project, managed=managed, mdm=[], codex=no_codex_policy(ndf_cli, nowhere))
    assert got == [root]


def test_mdm_and_remote_false_win_and_unselected_true_is_not_used(ndf_cli, world):
    tmp, config, project, nowhere, env = world
    root = make_root(tmp / "r1", "11.2.2")
    record(config, [{"scope": "user", "installPath": str(root)}])
    settings(config / "settings.json", True)
    plist = tmp / "mdm.plist"
    plist.write_bytes(plistlib.dumps({"enabledPlugins": {KEY: False}}))
    assert cands(ndf_cli, env, project, nowhere, mdm=[plist]) == []
    plist.unlink()
    settings(config / "remote-settings.json", False)
    assert cands(ndf_cli, env, project, nowhere) == []
    (config / "remote-settings.json").unlink()
    # 上の源（MDM）に項目が無く、下の源（管理のファイル）だけが true、ユーザーが false なら入らない
    plist.write_bytes(plistlib.dumps({"permissions": {}}))
    managed = tmp / "managed"
    settings(managed / "managed-settings.json", True)
    settings(config / "settings.json", False)
    got = ndf_cli.launch.candidates(env, project, managed=managed, mdm=[plist], codex=no_codex_policy(ndf_cli, nowhere))
    assert got == []


@pytest.mark.parametrize("broken", ["remote", "mdm", "managed"])
def test_broken_managed_source_disables_every_claude_candidate(ndf_cli, world, broken):
    tmp, config, project, nowhere, env = world
    root = make_root(tmp / "r1", "11.2.2")
    record(config, [{"scope": "user", "installPath": str(root)}])
    settings(config / "settings.json", True)
    managed = tmp / "managed"
    mdm: list[Path] = []
    if broken == "remote":
        (config / "remote-settings.json").write_text("{broken")
    elif broken == "mdm":
        (tmp / "mdm.plist").write_text("not a plist")
        mdm = [tmp / "mdm.plist"]
    else:
        managed.mkdir()
        (managed / "managed-settings.json").write_text("[1]")
    got = ndf_cli.launch.candidates(env, project, managed=managed, mdm=mdm, codex=no_codex_policy(ndf_cli, nowhere))
    assert got == []


def test_broken_record_and_user_settings(ndf_cli, world):
    tmp, config, project, nowhere, env = world
    (config / "plugins").mkdir(parents=True)
    (config / "plugins" / "installed_plugins.json").write_text("{broken")
    assert cands(ndf_cli, env, project, nowhere) == []
    root = make_root(tmp / "r1", "11.2.2")
    record(config, [{"scope": "user", "installPath": str(root)}])
    (config / "settings.json").write_text("{broken")
    settings(project / ".claude" / "settings.json", True)  # 読めない設定は無いものとして、ほかで決める
    assert cands(ndf_cli, env, project, nowhere) == [root]


def test_codex_enabled_table_and_trusted_project(ndf_cli, world):
    tmp, _, project, nowhere, env = world
    home = tmp / "codex"
    root = make_root(home / "plugins" / "cache" / MP / "ndf" / "11.2.2", "11.2.2")
    assert cands(ndf_cli, env, project, nowhere) == []  # 表が無い
    codex_config(home, f'[plugins."{KEY}"]\nenabled = true\n')
    assert cands(ndf_cli, env, project, nowhere) == [root]
    (project / ".codex").mkdir()
    (project / ".codex" / "config.toml").write_text(f'[plugins."{KEY}"]\nenabled = false\n')
    assert cands(ndf_cli, env, project, nowhere) == [root]  # 信頼していないプロジェクトの設定は読まない
    codex_config(home, f'[plugins."{KEY}"]\nenabled = true\n[projects."{project}"]\ntrust_level = "trusted"\n')
    assert cands(ndf_cli, env, project, nowhere) == []
    sub = project / "sub"
    (sub / ".codex").mkdir(parents=True)
    (sub / ".codex" / "config.toml").write_text(f'[plugins."{KEY}"]\nenabled = true\n')
    (project / ".codex" / "config.toml").write_text(f'[plugins."{KEY}"]\nenabled = true\n')
    (sub / ".codex" / "config.toml").write_text(f'[plugins."{KEY}"]\nenabled = false\n')
    assert cands(ndf_cli, env, sub, nowhere) == []  # cwd に近い設定が先に効く


def test_codex_disabled_and_broken_managed(ndf_cli, world):
    tmp, _, project, nowhere, env = world
    home = tmp / "codex"
    make_root(home / "plugins" / "cache" / MP / "ndf" / "11.2.2", "11.2.2")
    codex_config(home, f'[plugins."{KEY}"]\nenabled = false\n')
    assert cands(ndf_cli, env, project, nowhere) == []
    codex_config(home, f'[plugins."{KEY}"]\nenabled = true\n')
    (tmp / "bad.toml").write_text("= broken")
    got = cands(ndf_cli, env, project, nowhere, codex=no_codex_policy(ndf_cli, nowhere, managed=tmp / "bad.toml"))
    assert got == []


def test_codex_table_without_enabled_keeps_lower_layer(ndf_cli, world):
    """Codex は項目ごとに重ねる。上の層の表が enabled を持たなければ、下の層の enabled で決める。"""
    tmp, _, project, nowhere, env = world
    home = tmp / "codex"
    root = make_root(home / "plugins" / "cache" / MP / "ndf" / "11.2.2", "11.2.2")
    codex_config(home, f'[plugins."{KEY}"]\nenabled = true\n[projects."{project}"]\ntrust_level = "trusted"\n')
    (project / ".codex").mkdir()
    (project / ".codex" / "config.toml").write_text(f'[plugins."{KEY}".mcp_servers.x]\ncommand = "y"\n')
    assert cands(ndf_cli, env, project, nowhere) == [root]


def test_project_root_markers_from_user_config(ndf_cli, world):
    tmp, _, _, nowhere, env = world
    home = tmp / "codex"
    root = make_root(home / "plugins" / "cache" / MP / "ndf" / "11.2.2", "11.2.2")
    work = tmp / "w"
    (work / "sub").mkdir(parents=True)
    (work / "MARK").write_text("")
    (work / ".codex").mkdir()
    (work / ".codex" / "config.toml").write_text(f'[plugins."{KEY}"]\nenabled = false\n')
    codex_config(
        home, f'project_root_markers = ["MARK"]\n[plugins."{KEY}"]\nenabled = true\n[projects."{work}"]\ntrust_level = "trusted"\n'
    )
    assert cands(ndf_cli, env, work / "sub", nowhere) == []
    assert root.exists()


def test_project_of(ndf_cli, tmp_path):
    (tmp_path / "a" / ".git").mkdir(parents=True)
    (tmp_path / "a" / "b" / "c").mkdir(parents=True)
    assert ndf_cli.codex_trust.project_of(tmp_path / "a" / "b" / "c") == tmp_path / "a"
    (tmp_path / "w" / "x").mkdir(parents=True)
    (tmp_path / "w" / ".git").write_text("gitdir: elsewhere")  # worktree はファイル
    assert ndf_cli.codex_trust.project_of(tmp_path / "w" / "x") == tmp_path / "w"
    assert ndf_cli.codex_trust.project_of(tmp_path / "w" / "x", ("NOPE",)) == tmp_path / "w" / "x"
    assert ndf_cli.codex_trust.project_of(tmp_path / "w" / "x", ("x",)) == tmp_path / "w"


def test_pick_and_version_key(ndf_cli, tmp_path):
    assert ndf_cli.launch.version_key("11.10.0") > ndf_cli.launch.version_key("11.9.9")
    assert ndf_cli.launch.version_key("11.2.2-beta.1") == (11, 2, 2)
    assert ndf_cli.launch.version_key("x.y") is None
    old = make_root(tmp_path / "old", "11.9.9")
    new = make_root(tmp_path / "new", "11.10.0")
    noexec = make_root(tmp_path / "noexec", "99.0.0", executable=False)
    nobin = tmp_path / "nobin"
    (nobin / ".claude-plugin").mkdir(parents=True)
    (nobin / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": "99.0.0"}))
    badver = make_root(tmp_path / "badver", "oops")
    assert ndf_cli.launch.pick([old, new, noexec, nobin, badver]) == new
    assert ndf_cli.launch.pick([noexec, nobin, badver]) is None
    assert ndf_cli.launch.pick([]) is None
    trial = make_root(tmp_path / "trial", "11.10.0")  # 版上げ前の試用は同じ版番号を持ちうる
    assert ndf_cli.launch.pick([new, trial]) == new
    assert ndf_cli.launch.pick([new, trial], prefer=lambda: trial) == trial  # 入れ元を同じバージョンの中で選ぶ
    assert ndf_cli.launch.pick([old, trial], prefer=lambda: old) == trial  # バージョンが小さければ選ばない
    assert ndf_cli.launch.pick([new, trial], prefer=lambda: None) == new  # 入れ元が分からなければ先のもの

    def never():
        raise AssertionError("同じバージョンが並ばないときは入れ元を求めない")

    assert ndf_cli.launch.pick([old, new], prefer=never) == new


def test_origin_of_direct_and_installed_launcher(ndf_cli, tmp_path):
    root = tmp_path / "plugin"
    direct = root / "cli" / "src" / "ndf_cli" / "__init__.py"
    assert ndf_cli.launch.origin(direct) == root
    site = tmp_path / "tool" / "lib" / "python3.12" / "site-packages"
    installed = site / "ndf_cli" / "__init__.py"
    assert ndf_cli.launch.origin(installed) is None  # 入れ元の記録が無い
    (site / "ndf_cli-1.0.0.dist-info").mkdir(parents=True)
    (site / "ndf_cli-1.0.0.dist-info" / "direct_url.json").write_text(json.dumps({"url": (root / "cli").as_uri(), "dir_info": {}}))
    assert ndf_cli.launch.origin(installed) == root


def test_same_version_goes_to_the_install_source_from_both_entries(ndf_cli, world, monkeypatch):
    """正式版（Claude Code）と同じ版番号の試用版（Codex）が並ぶ。試用版から直に打っても、そこから入れたランチャーでも試用版へ渡す。"""
    tmp, config, project, _, env = world
    release = make_root(tmp / "release", "11.3.0")
    record(config, [{"scope": "user", "installPath": str(release)}])
    settings(config / "settings.json", True)
    home = tmp / "codex"
    trial = make_root(home / "plugins" / "cache" / MP / "ndf" / "11.3.0", "11.3.0")
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.toml").write_text(f'[plugins."{KEY}"]\nenabled = true\n')
    direct = trial / "cli" / "src" / "ndf_cli" / "__init__.py"
    site = tmp / "tool" / "lib" / "python3.12" / "site-packages"
    installed = site / "ndf_cli" / "__init__.py"
    (site / "ndf_cli-1.0.0.dist-info").mkdir(parents=True)
    (site / "ndf_cli-1.0.0.dist-info" / "direct_url.json").write_text(json.dumps({"url": (trial / "cli").as_uri()}))
    for module in (direct, installed):
        module.parent.mkdir(parents=True, exist_ok=True)
        module.write_text("")
    # uv のリンク方式（UV_LINK_MODE=symlink）: site-packages のファイルは wheel のキャッシュへのリンクで、記録は site-packages に残る
    wheel = tmp / "uv-cache" / "wheels" / "ndf_cli" / "__init__.py"
    wheel.parent.mkdir(parents=True)
    wheel.write_text("")
    linked_site = tmp / "linked" / "lib" / "python3.12" / "site-packages"
    linked = linked_site / "ndf_cli" / "__init__.py"
    linked.parent.mkdir(parents=True)
    linked.symlink_to(wheel)
    (linked_site / "ndf_cli-1.0.0.dist-info").mkdir()
    (linked_site / "ndf_cli-1.0.0.dist-info" / "direct_url.json").write_text(json.dumps({"url": (trial / "cli").as_uri()}))
    calls = []
    monkeypatch.setattr(ndf_cli.launch.os, "execve", lambda *a: calls.append(a))
    monkeypatch.chdir(project)
    for module in (direct, installed, linked):
        monkeypatch.setattr(ndf_cli.launch, "__file__", str(module))
        ndf_cli.launch.main(["--version"], env)
    assert [c[0] for c in calls] == [str(trial / "bin" / "ndf")] * 3


def test_package_digest_reads_every_module_in_path_order(ndf_cli, tmp_path):
    """ダイジェストは、パッケージの .py を相対パスの順に「相対パス・NUL・中身」で SHA-256 へ通した値。"""
    package = tmp_path / "ndf_cli"
    package.mkdir()
    (package / "b.py").write_bytes(b"B")
    (package / "__init__.py").write_bytes(b"I")
    (package / "notes.txt").write_bytes(b"not code")  # .py でないファイルは数えない
    expected = hashlib.sha256(b"__init__.py\0I" + b"b.py\0B").hexdigest()
    assert ndf_cli.digest.package_digest(package) == expected


def test_package_digest_changes_with_any_module(ndf_cli, tmp_path):
    """どのモジュールの中身を変えても、モジュールを足しても、名前を変えても値が変わる。"""
    package = tmp_path / "ndf_cli"
    package.mkdir()
    (package / "__init__.py").write_bytes(b"I")
    (package / "launch.py").write_bytes(b"L")
    seen = {ndf_cli.digest.package_digest(package)}
    (package / "launch.py").write_bytes(b"L2")  # 兄弟のモジュールだけを変える
    seen.add(ndf_cli.digest.package_digest(package))
    (package / "claude.py").write_bytes(b"C")
    seen.add(ndf_cli.digest.package_digest(package))
    (package / "claude.py").rename(package / "codex.py")
    seen.add(ndf_cli.digest.package_digest(package))
    assert len(seen) == 4


def test_main_execs_picked_bin_with_args_and_digest(ndf_cli, world, monkeypatch):
    tmp, config, project, _, env = world
    root = make_root(tmp / "r1", "11.2.2")
    record(config, [{"scope": "user", "installPath": str(root)}])
    settings(config / "settings.json", True)
    calls = []
    monkeypatch.setattr(ndf_cli.launch.os, "execve", lambda *a: calls.append(a))
    monkeypatch.chdir(project)
    ndf_cli.launch.main(["relay", "account", "list"], {**env, "KEEP": "1"})
    [(path, argv, child_env)] = calls
    assert path == str(root / "bin" / "ndf")
    assert argv == [path, "relay", "account", "list"]
    assert child_env["KEEP"] == "1"
    assert child_env["NDF_LAUNCHER_DIGEST"] == ndf_cli.digest.package_digest(LAUNCHER.parent)
    calls.clear()
    ndf_cli.launch.main([], env)
    assert calls[0][1] == [path]


def test_main_without_candidates_and_exec_failure(ndf_cli, world, monkeypatch, capsys):
    tmp, config, project, _, env = world
    monkeypatch.chdir(project)
    assert ndf_cli.launch.main(["x"], env) == 3
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "見つからない" in err and "/ndf:install-wrapper" in err
    root = make_root(tmp / "r1", "11.2.2")
    record(config, [{"scope": "user", "installPath": str(root)}])
    settings(config / "settings.json", True)

    def boom(*_):
        raise PermissionError("denied")

    monkeypatch.setattr(ndf_cli.launch.os, "execve", boom)
    assert ndf_cli.launch.main(["x"], env) == 3
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "起動できない" in err and "denied" in err


def test_disabled_install_module_still_execs_the_enabled_one(ndf_cli, world, monkeypatch):
    """無効にした導入のモジュールから呼んでも、exec に渡るのは pick が選んだ有効な導入の bin/ndf（再現手順）。"""
    tmp, config, project, _, env = world
    enabled = make_root(tmp / "A", "11.2.2")
    disabled = make_root(tmp / "B", "11.3.0")
    record(config, [{"scope": "user", "installPath": str(enabled)}])
    settings(config / "settings.json", True)
    calls = []
    monkeypatch.setattr(ndf_cli.launch.os, "execve", lambda *a: calls.append(a))
    monkeypatch.chdir(project)
    ndf_cli.launch.main(["self", "install"], env)
    assert calls[0][0] == str(enabled / "bin" / "ndf") and calls[0][0] != str(disabled / "bin" / "ndf")


def test_shared_config_and_two_plugin_roots_reproduction(ndf_cli, world, monkeypatch):
    """受け入れ条件 8・9: 共有の設定ディレクトリに 2 つのプラグインルート。B のルートが A から見えなくても A の ndf が動く。"""
    tmp, config, project, _, env = world
    a_root = make_root(tmp / "A" / "ndf", "11.2.2")
    b_root = make_root(tmp / "B" / "ndf", "11.2.2")
    record(
        config,
        [{"scope": "user", "installPath": str(b_root)}, {"scope": "user", "installPath": str(a_root)}],
    )
    settings(config / "settings.json", True)
    before = {p: p.read_bytes() for p in config.rglob("*") if p.is_file()}
    calls = []
    monkeypatch.setattr(ndf_cli.launch.os, "execve", lambda *a: calls.append(a))
    monkeypatch.chdir(project)
    for hidden, expect in ((b_root, a_root), (a_root, b_root)):
        (hidden / "bin" / "ndf").chmod(0o644)  # その環境から見えない
        calls.clear()
        assert ndf_cli.launch.main(["--help"], env) == 0
        assert calls[0][0] == str(expect / "bin" / "ndf")
        (hidden / "bin" / "ndf").chmod(stat.S_IMODE(0o755))
    # ランチャーは共有の設定ディレクトリに何も書かない（コンテナごとのパスを書かない）
    assert before == {p: p.read_bytes() for p in config.rglob("*") if p.is_file()}


@pytest.mark.parametrize(
    ("top", "expected"),
    [
        (TOP_MERGE, "merge"),
        ({"managedSourcesBehavior": "unknown-value", "permissions": {}}, "disabled"),  # 知らない値
        ({"permissions": {}}, "disabled"),  # 無い（既定の first-wins）
        ({"managedSourcesBehavior": "first-wins", "permissions": {}}, "disabled"),
    ],
)
def test_merge_decision_by_managed_sources_behavior(ndf_cli, top, expected):
    """merge で、方針の項目を持つ最も上の源に項目が無く、下の源だけが true のときだけ merge。どれも起動はしない。"""
    assert ndf_cli.claude.claude_decision(KEY, [{}], [top, {}, LOWER_TRUE]) == expected


def test_merge_decision_other_conditions(ndf_cli):
    decide = ndf_cli.claude.claude_decision
    # 利用者の false: 管理者へ頼む案内（利用者の設定を変えさせない）。利用者の true: 起動する
    assert decide(KEY, [{"enabledPlugins": {KEY: False}}], [TOP_MERGE, {}, LOWER_TRUE]) == "merge-admin"
    assert decide(KEY, [{"enabledPlugins": {KEY: True}}], [TOP_MERGE, {}, LOWER_TRUE]) == "enabled"
    lower_false = {"enabledPlugins": {KEY: False}, "permissions": {}}
    assert decide(KEY, [{}], [TOP_MERGE, lower_false, LOWER_TRUE]) == "disabled"  # 管理の源の false
    top_has_key = {**TOP_MERGE, "enabledPlugins": {KEY: True}}
    assert decide(KEY, [{}], [top_has_key, {}, {}]) == "enabled"  # 上の源に項目がある（ふつうの有効）
    assert decide(KEY, [{}], [TOP_MERGE, {}, {"permissions": {}}]) == "disabled"  # 下の源にも true が無い
    assert decide(KEY, [{}], [{"managedSourcesBehavior": "merge"}, {}, {}]) == "disabled"  # 方針の項目を持つ源が無い
    # managedSourcesBehavior だけを持つ源から merge を読み、方針の項目を持つ源はその下（MDM）として選ぶ
    assert decide(KEY, [{}], [{"managedSourcesBehavior": "merge"}, {"permissions": {}}, LOWER_TRUE]) == "merge"
    # 方針の項目を持つ最も上の源が managedSourcesBehavior を持たなければ、下の源の merge は読まない
    assert decide(KEY, [{}], [{"permissions": {}}, {"managedSourcesBehavior": "merge", "permissions": {}}, LOWER_TRUE]) == "disabled"


def test_managed_sources_keep_behavior_and_policy_items(ndf_cli, tmp_path):
    """MDM と管理のファイルの源も、enabledPlugins 以外の項目（managedSourcesBehavior・方針の項目）を残す。"""
    managed = tmp_path / "managed-settings.json"
    managed.write_text(json.dumps({"managedSourcesBehavior": "merge", "enabledPlugins": {KEY: True}}))
    plist = tmp_path / "mdm.plist"
    plist.write_bytes(plistlib.dumps({"permissions": {"allow": []}}))
    _, mdm, file = ndf_cli.claude.managed_sources(tmp_path / "none.json", [plist], [managed]).sources
    assert mdm == {"permissions": {"allow": []}}
    assert file == {"managedSourcesBehavior": "merge", "enabledPlugins": {KEY: True}}
    # managedSourcesBehavior だけを持つ源は方針の項目を持たないので、有効の根拠にする源に選ばない
    managed.write_text(json.dumps({"managedSourcesBehavior": "merge"}))
    sources = ndf_cli.claude.managed_sources(tmp_path / "none.json", [], [managed]).sources
    assert ndf_cli.claude.claude_decision(KEY, [{"enabledPlugins": {KEY: True}}], sources) == "enabled"
    managed.write_text(json.dumps({"enabledPlugins": [KEY]}))  # 読めない形の enabledPlugins は、管理の源を読めないのと同じ
    assert ndf_cli.claude.managed_sources(tmp_path / "none.json", [], [managed]) is None


def test_main_explains_merge_only_per_key(ndf_cli, world, monkeypatch, capsys):
    tmp, config, project, _, env = world
    keys = {"ndf@a": make_root(tmp / "a", "11.2.2"), "ndf@b": make_root(tmp / "b", "11.2.2")}
    merge_world(ndf_cli, tmp, config, keys, monkeypatch)
    monkeypatch.chdir(project)
    assert ndf_cli.launch.main(["x"], env) == 3
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 2 and all("managedSourcesBehavior" in line and "merge" in line for line in lines)
    assert '"ndf@a": true' in lines[0] and '"ndf@b": true' in lines[1]
    assert str(config / "settings.json") in lines[0]
    assert not any("見つからない" in line for line in lines)  # 未導入の 1 行は出さない
    # 利用者の false があれば、利用者の設定を変える案内を出さない
    (config / "settings.json").write_text(json.dumps({"enabledPlugins": {"ndf@a": False}}))
    assert ndf_cli.launch.main(["x"], env) == 3
    lines = capsys.readouterr().err.splitlines()
    assert "管理者" in lines[0] and '"ndf@a": true' not in lines[0] and '"ndf@b": true' in lines[1]


def test_main_skips_merge_only_key_without_runnable_bin(ndf_cli, world, monkeypatch, capsys):
    """共有の記録にほかのコンテナのパスしか無いキー（bin/ndf がここに無い）には、設定を変えれば起動できると案内しない。"""
    tmp, config, project, _, env = world
    merge_world(ndf_cli, tmp, config, {KEY: tmp / "elsewhere"}, monkeypatch)
    monkeypatch.chdir(project)
    assert ndf_cli.launch.main(["x"], env) == 3
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "見つからない" in err and "managedSourcesBehavior" not in err


def test_main_reads_settings_once_for_choice_and_notes(ndf_cli, world, monkeypatch, capsys):
    """起動先の選択と案内は同じ 1 回の読み取りから作る（案内のために設定を読み直さない）。"""
    tmp, config, project, _, env = world
    merge_world(ndf_cli, tmp, config, {KEY: make_root(tmp / "r1", "11.2.2")}, monkeypatch)
    reads = []
    real = ndf_cli.sources.json_dict
    monkeypatch.setattr(ndf_cli.sources, "json_dict", lambda path: reads.append(path) or real(path))
    monkeypatch.chdir(project)
    assert ndf_cli.launch.main(["x"], env) == 3
    assert "merge" in capsys.readouterr().err
    assert len(reads) == len(set(reads))


@pytest.mark.parametrize("item", [{"policyHelper": {"path": "/usr/local/bin/helper"}}, {"forceRemoteSettingsRefresh": True}])
def test_unverifiable_claude_policy_stops_and_explains(ndf_cli, world, monkeypatch, capsys, item):
    """管理者のヘルパーや、取得し直しを求める方針は端末の ndf から確かめられないので、起動せず管理者への確認を案内する。"""
    tmp, config, project, nowhere, env = world
    claude_world(ndf_cli, tmp, config)
    managed = with_managed(tmp, {**item, "enabledPlugins": {KEY: True}})
    assert cands(ndf_cli, env, project, nowhere, managed=managed) == []
    monkeypatch.setattr(ndf_cli.places, "default_managed", lambda: managed)
    monkeypatch.setattr(ndf_cli.codex, "default_codex", lambda: no_codex_policy(ndf_cli, nowhere))
    monkeypatch.chdir(project)
    assert ndf_cli.launch.main(["x"], env) == 3
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and next(iter(item)) in err and "管理者" in err and "settings.json" not in err


@pytest.mark.parametrize(
    ("policy", "allowed"),
    [
        ({"strictKnownMarketplaces": [GIT_SOURCE]}, True),
        ({"allowedMarketplaces": [{"source": "hostPattern", "hostPattern": "^github\\.com$"}]}, True),
        ({"strictKnownMarketplaces": [{"source": "github", "repo": "devbasex/ai-plugins"}]}, False),  # 許可は完全一致だけ
        ({"strictKnownMarketplaces": []}, False),
        ({"blockedMarketplaces": [{"source": "github", "repo": "devbasex/*"}]}, False),  # 禁止は広く当てる
        ({"blockedMarketplaces": [{"source": "url", "url": "https://github.com/devbasex/ai-plugins"}]}, False),
        ({"blockedMarketplaces": [{"source": "github", "repo": "other/repo"}]}, True),
        ({"blockedMarketplaces": [{"source": "npm", "package": "x"}]}, False),  # 判定できない項目は止める側
        ({"extraKnownMarketplaces": {MP: {"source": {"source": "github", "repo": "corp/ndf"}}}}, False),  # 管理者の取得元と違う
    ],
)
def test_marketplace_policy(ndf_cli, world, policy, allowed):
    tmp, config, project, nowhere, env = world
    root = claude_world(ndf_cli, tmp, config)
    managed = with_managed(tmp, policy)
    assert cands(ndf_cli, env, project, nowhere, managed=managed) == ([root] if allowed else [])


def test_marketplace_policy_without_source_record(ndf_cli, world):
    tmp, config, project, nowhere, env = world
    claude_world(ndf_cli, tmp, config)
    (config / "plugins" / "known_marketplaces.json").unlink()
    managed = with_managed(tmp, {"blockedMarketplaces": [{"source": "github", "repo": "other/repo"}]})
    assert cands(ndf_cli, env, project, nowhere, managed=managed) == []


def test_declared_marketplace_uses_only_managed_installs(ndf_cli, world):
    """管理者が取得元を指定したマーケットプレイスは、管理者が配った導入（scope: managed）だけを候補にする。"""
    tmp, config, project, nowhere, env = world
    stale = make_root(tmp / "stale", "11.3.0")
    root = make_root(tmp / "r1", "11.2.2")
    record(config, [{"scope": "user", "installPath": str(stale)}, {"scope": "managed", "installPath": str(root)}])
    (config / "plugins" / "known_marketplaces.json").write_text(json.dumps({MP: {"source": GIT_SOURCE}}))
    managed = with_managed(tmp, {"extraKnownMarketplaces": {MP: {"source": GIT_SOURCE}}, "enabledPlugins": {KEY: True}})
    assert cands(ndf_cli, env, project, nowhere, managed=managed) == [root]


def test_unlistable_managed_directory_is_not_treated_as_empty(ndf_cli, world, monkeypatch):
    tmp, config, project, nowhere, env = world
    root = claude_world(ndf_cli, tmp, config)
    managed = with_managed(tmp, {})
    (managed / "managed-settings.d").mkdir()
    assert cands(ndf_cli, env, project, nowhere, managed=managed) == [root]
    real = ndf_cli.claude.os.listdir

    def denied(path):
        if Path(path).name == "managed-settings.d":
            raise PermissionError(path)
        return real(path)

    monkeypatch.setattr(ndf_cli.claude.os, "listdir", denied)
    assert cands(ndf_cli, env, project, nowhere, managed=managed) == []


def test_claude_project_settings_come_from_working_directory(ndf_cli, world):
    """Claude Code は作業ディレクトリの .claude を読む。サブディレクトリで無効にした導入は、そこでは候補にしない。"""
    tmp, config, project, nowhere, env = world
    root = claude_world(ndf_cli, tmp, config)
    sub = project / "sub"
    settings(sub / ".claude" / "settings.json", False)
    assert cands(ndf_cli, env, sub, nowhere) == []
    assert cands(ndf_cli, env, project, nowhere) == [root]


def test_mdm_profile_uses_os_account(ndf_cli, monkeypatch):
    monkeypatch.setattr(ndf_cli.places.sys, "platform", "darwin")
    monkeypatch.setattr(ndf_cli.places, "account", lambda: "alice")
    paths = ndf_cli.places.managed_preferences("com.anthropic.claudecode.plist")
    assert paths[-1] == Path("/Library/Managed Preferences/alice/com.anthropic.claudecode.plist")
    monkeypatch.setattr(ndf_cli.places.sys, "platform", "linux")
    assert ndf_cli.places.managed_preferences("x.plist") == []


def test_direct_run_with_isolated_path_loads_sibling_modules(monkeypatch, tmp_path, capsys):
    """`python3 -I <ルート>/cli/src/ndf_cli/__init__.py` と同じく、台本のディレクトリを sys.path に入れずに台本として動かす。

    `__init__.py` は自分の親（cli/src）を sys.path に足し、パッケージ `ndf_cli` として兄弟のモジュールを読んで main を呼ぶ。
    導入の記録が無い場所で打つので、exec せずに案内の 1 行と 3 で終わる。
    """
    src = str(LAUNCHER.parent.parent)
    monkeypatch.setattr(sys, "path", [p for p in sys.path if p not in ("", src)])
    for name in [n for n in sys.modules if n == "ndf_cli" or n.startswith("ndf_cli.")]:
        monkeypatch.delitem(sys.modules, name)
    monkeypatch.setattr(sys, "argv", [str(LAUNCHER), "--help"])
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.chdir(tmp_path)
    try:
        with pytest.raises(SystemExit) as stopped:
            runpy.run_path(str(LAUNCHER), run_name="__main__")
        assert stopped.value.code == 3
        assert "見つからない" in capsys.readouterr().err
        assert Path(sys.modules["ndf_cli.launch"].__file__).parent == LAUNCHER.parent
    finally:
        for name in [n for n in sys.modules if n == "ndf_cli" or n.startswith("ndf_cli.")]:
            sys.modules.pop(name)


@pytest.mark.parametrize("pwd, shown", [("/work/gone", "/work/gone"), ("gone", "（不明）"), (None, "（不明）")])
def test_5331_9_a_missing_cwd_stops_with_one_line_before_searching(ndf_cli, world, monkeypatch, capsys, pwd, shown):
    # #5331 の受け入れ条件 9: 作業ディレクトリが消えていれば、導入を探さずに 1 行を出して 3 で止まる（トレースバックを出さない）
    env = {k: v for k, v in world[4].items() if k != "PWD"}
    if pwd is not None:
        env["PWD"] = pwd

    def gone():
        raise FileNotFoundError(2, "No such file or directory")

    def no_survey(*args, **kwargs):
        raise AssertionError("作業ディレクトリが無いのに導入を探した")

    monkeypatch.setattr(ndf_cli.launch.Path, "cwd", staticmethod(gone))
    monkeypatch.setattr(ndf_cli.launch, "survey", no_survey)
    assert ndf_cli.launch.main(["relay", "run"], env) == 3
    err = capsys.readouterr().err.splitlines()
    assert err == [f"ndf: 作業ディレクトリ {shown} が無い。在るディレクトリへ移ってから実行し直す"]
