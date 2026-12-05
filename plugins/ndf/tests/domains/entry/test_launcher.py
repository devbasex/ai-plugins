"""ランチャー（plugins/ndf/cli/src/ndf_cli）の探し方と起動の確かめ（#5214）。exec・子プロセス・uv は起動しない。"""

from __future__ import annotations

import base64
import importlib.util
import json
import plistlib
import stat
import sys
from pathlib import Path

import pytest

LAUNCHER = Path(__file__).resolve().parents[3] / "cli" / "src" / "ndf_cli" / "__init__.py"
MP = "ai-plugins"
KEY = f"ndf@{MP}"


@pytest.fixture(scope="module")
def ndf_cli():
    spec = importlib.util.spec_from_file_location("ndf_cli_under_test", LAUNCHER)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclass は定義の時にモジュールを sys.modules から引く
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop(spec.name, None)


def make_root(base: Path, version: str, executable: bool = True) -> Path:
    root = base
    (root / "bin").mkdir(parents=True)
    (root / ".claude-plugin").mkdir()
    (root / ".claude-plugin" / "plugin.json").write_text(json.dumps({"name": "ndf", "version": version}))
    script = root / "bin" / "ndf"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o755 if executable else 0o644)
    return root


def record(config: Path, entries: list[dict]) -> None:
    (config / "plugins").mkdir(parents=True, exist_ok=True)
    (config / "plugins" / "installed_plugins.json").write_text(json.dumps({"version": 2, "plugins": {KEY: entries}}))


def settings(path: Path, enabled: bool | None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({} if enabled is None else {"enabledPlugins": {KEY: enabled}}))


@pytest.fixture
def world(tmp_path):
    config = tmp_path / "claude"
    project = tmp_path / "proj"
    (project / ".git").mkdir(parents=True)
    nowhere = tmp_path / "nowhere"  # 管理の設定などの保存先。無いので無いものとして扱われる
    env = {"CLAUDE_CONFIG_DIR": str(config), "CODEX_HOME": str(tmp_path / "codex")}
    return tmp_path, config, project, nowhere, env


def no_codex_policy(ndf_cli, nowhere: Path, **kw):
    """Codex の管理の設定の保存先をすべて無い場所にする（`kw` で一部だけ差し替える）。"""
    base = {"managed": nowhere / "cm.toml", "system": nowhere / "cs.toml", "requirements": nowhere / "cr.toml", "mdm": ()}
    return ndf_cli.CodexPaths(**{**base, **kw})


def cands(ndf_cli, env, cwd, nowhere, **kw):
    return ndf_cli.candidates(
        env, cwd, managed=kw.pop("managed", nowhere / "m"), mdm=kw.pop("mdm", []), codex=kw.pop("codex", no_codex_policy(ndf_cli, nowhere))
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
    got = ndf_cli.candidates(env, project, managed=managed, mdm=[], codex=no_codex_policy(ndf_cli, nowhere))
    assert got == [root]


def test_managed_false_beats_file_true_and_hidden_files_are_ignored(ndf_cli, world):
    tmp, config, project, nowhere, env = world
    root = make_root(tmp / "r1", "11.2.2")
    record(config, [{"scope": "user", "installPath": str(root)}])
    settings(config / "settings.json", True)
    managed = tmp / "managed"
    settings(managed / "managed-settings.json", True)
    settings(managed / "managed-settings.d" / "10-a.json", False)
    got = ndf_cli.candidates(env, project, managed=managed, mdm=[], codex=no_codex_policy(ndf_cli, nowhere))
    assert got == []  # 追加のディレクトリの false が管理のファイルの true より先に効く
    (managed / "managed-settings.d" / "10-a.json").unlink()
    settings(managed / "managed-settings.json", False)
    settings(managed / "managed-settings.d" / ".override.json", True)  # 隠しファイルは読まない
    got = ndf_cli.candidates(env, project, managed=managed, mdm=[], codex=no_codex_policy(ndf_cli, nowhere))
    assert got == []
    settings(managed / "managed-settings.json", True)
    got = ndf_cli.candidates(env, project, managed=managed, mdm=[], codex=no_codex_policy(ndf_cli, nowhere))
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
    got = ndf_cli.candidates(env, project, managed=managed, mdm=[plist], codex=no_codex_policy(ndf_cli, nowhere))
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
    got = ndf_cli.candidates(env, project, managed=managed, mdm=mdm, codex=no_codex_policy(ndf_cli, nowhere))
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


def codex_config(home: Path, body: str) -> None:
    home.mkdir(parents=True, exist_ok=True)
    (home / "config.toml").write_text(body)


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
    assert ndf_cli.project_of(tmp_path / "a" / "b" / "c") == tmp_path / "a"
    (tmp_path / "w" / "x").mkdir(parents=True)
    (tmp_path / "w" / ".git").write_text("gitdir: elsewhere")  # worktree はファイル
    assert ndf_cli.project_of(tmp_path / "w" / "x") == tmp_path / "w"
    assert ndf_cli.project_of(tmp_path / "w" / "x", ("NOPE",)) == tmp_path / "w" / "x"
    assert ndf_cli.project_of(tmp_path / "w" / "x", ("x",)) == tmp_path / "w"


def test_pick_and_version_key(ndf_cli, tmp_path):
    assert ndf_cli.version_key("11.10.0") > ndf_cli.version_key("11.9.9")
    assert ndf_cli.version_key("11.2.2-beta.1") == (11, 2, 2)
    assert ndf_cli.version_key("x.y") is None
    old = make_root(tmp_path / "old", "11.9.9")
    new = make_root(tmp_path / "new", "11.10.0")
    noexec = make_root(tmp_path / "noexec", "99.0.0", executable=False)
    nobin = tmp_path / "nobin"
    (nobin / ".claude-plugin").mkdir(parents=True)
    (nobin / ".claude-plugin" / "plugin.json").write_text(json.dumps({"version": "99.0.0"}))
    badver = make_root(tmp_path / "badver", "oops")
    assert ndf_cli.pick([old, new, noexec, nobin, badver]) == new
    assert ndf_cli.pick([noexec, nobin, badver]) is None
    assert ndf_cli.pick([]) is None
    trial = make_root(tmp_path / "trial", "11.10.0")  # 版上げ前の試用は同じ版番号を持ちうる
    assert ndf_cli.pick([new, trial]) == new
    assert ndf_cli.pick([new, trial], prefer=lambda: trial) == trial  # 入れ元を同じバージョンの中で選ぶ
    assert ndf_cli.pick([old, trial], prefer=lambda: old) == trial  # バージョンが小さければ選ばない
    assert ndf_cli.pick([new, trial], prefer=lambda: None) == new  # 入れ元が分からなければ先のもの

    def never():
        raise AssertionError("同じバージョンが並ばないときは入れ元を求めない")

    assert ndf_cli.pick([old, new], prefer=never) == new


def test_origin_of_direct_and_installed_launcher(ndf_cli, tmp_path):
    root = tmp_path / "plugin"
    direct = root / "cli" / "src" / "ndf_cli" / "__init__.py"
    assert ndf_cli.origin(direct) == root
    site = tmp_path / "tool" / "lib" / "python3.12" / "site-packages"
    installed = site / "ndf_cli" / "__init__.py"
    assert ndf_cli.origin(installed) is None  # 入れ元の記録が無い
    (site / "ndf_cli-1.0.0.dist-info").mkdir(parents=True)
    (site / "ndf_cli-1.0.0.dist-info" / "direct_url.json").write_text(json.dumps({"url": (root / "cli").as_uri(), "dir_info": {}}))
    assert ndf_cli.origin(installed) == root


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
    monkeypatch.setattr(ndf_cli.os, "execve", lambda *a: calls.append(a))
    monkeypatch.chdir(project)
    for module in (direct, installed, linked):
        monkeypatch.setattr(ndf_cli, "__file__", str(module))
        ndf_cli.main(["--version"], env)
    assert [c[0] for c in calls] == [str(trial / "bin" / "ndf")] * 3


def test_digest(ndf_cli, tmp_path):
    a, b, e = tmp_path / "a", tmp_path / "b", tmp_path / "e"
    a.write_bytes(b"x")
    b.write_bytes(b"x")
    e.write_bytes(b"")
    assert ndf_cli.digest(a) == ndf_cli.digest(b)
    assert ndf_cli.digest(e) == "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"


def test_main_execs_picked_bin_with_args_and_digest(ndf_cli, world, monkeypatch):
    tmp, config, project, _, env = world
    root = make_root(tmp / "r1", "11.2.2")
    record(config, [{"scope": "user", "installPath": str(root)}])
    settings(config / "settings.json", True)
    calls = []
    monkeypatch.setattr(ndf_cli.os, "execve", lambda *a: calls.append(a))
    monkeypatch.chdir(project)
    ndf_cli.main(["relay", "account", "list"], {**env, "KEEP": "1"})
    [(path, argv, child_env)] = calls
    assert path == str(root / "bin" / "ndf")
    assert argv == [path, "relay", "account", "list"]
    assert child_env["KEEP"] == "1"
    assert child_env["NDF_LAUNCHER_DIGEST"] == ndf_cli.digest(LAUNCHER)
    calls.clear()
    ndf_cli.main([], env)
    assert calls[0][1] == [path]


def test_main_without_candidates_and_exec_failure(ndf_cli, world, monkeypatch, capsys):
    tmp, config, project, _, env = world
    monkeypatch.chdir(project)
    assert ndf_cli.main(["x"], env) == 3
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "見つからない" in err and "/ndf:install-wrapper" in err
    root = make_root(tmp / "r1", "11.2.2")
    record(config, [{"scope": "user", "installPath": str(root)}])
    settings(config / "settings.json", True)

    def boom(*_):
        raise PermissionError("denied")

    monkeypatch.setattr(ndf_cli.os, "execve", boom)
    assert ndf_cli.main(["x"], env) == 3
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
    monkeypatch.setattr(ndf_cli.os, "execve", lambda *a: calls.append(a))
    monkeypatch.chdir(project)
    ndf_cli.main(["self", "install"], env)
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
    monkeypatch.setattr(ndf_cli.os, "execve", lambda *a: calls.append(a))
    monkeypatch.chdir(project)
    for hidden, expect in ((b_root, a_root), (a_root, b_root)):
        (hidden / "bin" / "ndf").chmod(0o644)  # その環境から見えない
        calls.clear()
        assert ndf_cli.main(["--help"], env) == 0
        assert calls[0][0] == str(expect / "bin" / "ndf")
        (hidden / "bin" / "ndf").chmod(stat.S_IMODE(0o755))
    # ランチャーは共有の設定ディレクトリに何も書かない（コンテナごとのパスを書かない）
    assert before == {p: p.read_bytes() for p in config.rglob("*") if p.is_file()}


TOP_MERGE = {"managedSourcesBehavior": "merge", "permissions": {}}
LOWER_TRUE = {"enabledPlugins": {KEY: True}}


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
    assert ndf_cli.claude_decision(KEY, [{}], [top, {}, LOWER_TRUE]) == expected


def test_merge_decision_other_conditions(ndf_cli):
    decide = ndf_cli.claude_decision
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
    _, mdm, file = ndf_cli.managed_sources(tmp_path / "none.json", [plist], [managed]).sources
    assert mdm == {"permissions": {"allow": []}}
    assert file == {"managedSourcesBehavior": "merge", "enabledPlugins": {KEY: True}}
    # managedSourcesBehavior だけを持つ源は方針の項目を持たないので、有効の根拠にする源に選ばない
    managed.write_text(json.dumps({"managedSourcesBehavior": "merge"}))
    sources = ndf_cli.managed_sources(tmp_path / "none.json", [], [managed]).sources
    assert ndf_cli.claude_decision(KEY, [{"enabledPlugins": {KEY: True}}], sources) == "enabled"
    managed.write_text(json.dumps({"enabledPlugins": [KEY]}))  # 読めない形の enabledPlugins は、管理の源を読めないのと同じ
    assert ndf_cli.managed_sources(tmp_path / "none.json", [], [managed]) is None


def merge_world(ndf_cli, tmp: Path, config: Path, keys: dict[str, Path], monkeypatch) -> None:
    """管理者が merge にし、優先の低い管理設定（管理のファイル）だけが keys を true にした状態。"""
    (config / "plugins").mkdir(parents=True, exist_ok=True)
    plugins = {key: [{"scope": "user", "installPath": str(root)}] for key, root in keys.items()}
    (config / "plugins" / "installed_plugins.json").write_text(json.dumps({"version": 2, "plugins": plugins}))
    plist = tmp / "mdm.plist"  # 上の源（MDM）が merge にし、方針の項目を持つが NDF の項目を持たない
    plist.write_bytes(plistlib.dumps(TOP_MERGE))
    monkeypatch.setattr(ndf_cli, "_managed_preferences", lambda name: [plist] if "claudecode" in name else [])
    managed = tmp / "managed"
    managed.mkdir()
    (managed / "managed-settings.json").write_text(json.dumps({"enabledPlugins": dict.fromkeys(keys, True)}))
    monkeypatch.setattr(ndf_cli, "_default_managed", lambda: managed)
    monkeypatch.setattr(ndf_cli, "_default_codex", lambda: no_codex_policy(ndf_cli, tmp / "nowhere"))


def test_main_explains_merge_only_per_key(ndf_cli, world, monkeypatch, capsys):
    tmp, config, project, _, env = world
    keys = {"ndf@a": make_root(tmp / "a", "11.2.2"), "ndf@b": make_root(tmp / "b", "11.2.2")}
    merge_world(ndf_cli, tmp, config, keys, monkeypatch)
    monkeypatch.chdir(project)
    assert ndf_cli.main(["x"], env) == 3
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 2 and all("managedSourcesBehavior" in line and "merge" in line for line in lines)
    assert '"ndf@a": true' in lines[0] and '"ndf@b": true' in lines[1]
    assert str(config / "settings.json") in lines[0]
    assert not any("見つからない" in line for line in lines)  # 未導入の 1 行は出さない
    # 利用者の false があれば、利用者の設定を変える案内を出さない
    (config / "settings.json").write_text(json.dumps({"enabledPlugins": {"ndf@a": False}}))
    assert ndf_cli.main(["x"], env) == 3
    lines = capsys.readouterr().err.splitlines()
    assert "管理者" in lines[0] and '"ndf@a": true' not in lines[0] and '"ndf@b": true' in lines[1]


def test_main_skips_merge_only_key_without_runnable_bin(ndf_cli, world, monkeypatch, capsys):
    """共有の記録にほかのコンテナのパスしか無いキー（bin/ndf がここに無い）には、設定を変えれば起動できると案内しない。"""
    tmp, config, project, _, env = world
    merge_world(ndf_cli, tmp, config, {KEY: tmp / "elsewhere"}, monkeypatch)
    monkeypatch.chdir(project)
    assert ndf_cli.main(["x"], env) == 3
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "見つからない" in err and "managedSourcesBehavior" not in err


def test_main_reads_settings_once_for_choice_and_notes(ndf_cli, world, monkeypatch, capsys):
    """起動先の選択と案内は同じ 1 回の読み取りから作る（案内のために設定を読み直さない）。"""
    tmp, config, project, _, env = world
    merge_world(ndf_cli, tmp, config, {KEY: make_root(tmp / "r1", "11.2.2")}, monkeypatch)
    reads = []
    real = ndf_cli._json_dict
    monkeypatch.setattr(ndf_cli, "_json_dict", lambda path: reads.append(path) or real(path))
    monkeypatch.chdir(project)
    assert ndf_cli.main(["x"], env) == 3
    assert "merge" in capsys.readouterr().err
    assert len(reads) == len(set(reads))


GIT_SOURCE = {"source": "git", "url": "https://github.com/devbasex/ai-plugins.git"}


def claude_world(ndf_cli, tmp: Path, config: Path, scope: str = "user") -> Path:
    """有効にした Claude Code の導入 1 件と、その取得元の記録。"""
    root = make_root(tmp / "r1", "11.2.2")
    record(config, [{"scope": scope, "installPath": str(root)}])
    settings(config / "settings.json", True)
    (config / "plugins" / "known_marketplaces.json").write_text(json.dumps({MP: {"source": GIT_SOURCE}}))
    return root


def with_managed(tmp: Path, body: dict) -> Path:
    managed = tmp / "managed"
    managed.mkdir(exist_ok=True)
    (managed / "managed-settings.json").write_text(json.dumps(body))
    return managed


@pytest.mark.parametrize("item", [{"policyHelper": {"path": "/usr/local/bin/helper"}}, {"forceRemoteSettingsRefresh": True}])
def test_unverifiable_claude_policy_stops_and_explains(ndf_cli, world, monkeypatch, capsys, item):
    """管理者のヘルパーや、取得し直しを求める方針は端末の ndf から確かめられないので、起動せず管理者への確認を案内する。"""
    tmp, config, project, nowhere, env = world
    claude_world(ndf_cli, tmp, config)
    managed = with_managed(tmp, {**item, "enabledPlugins": {KEY: True}})
    assert cands(ndf_cli, env, project, nowhere, managed=managed) == []
    monkeypatch.setattr(ndf_cli, "_default_managed", lambda: managed)
    monkeypatch.setattr(ndf_cli, "_default_codex", lambda: no_codex_policy(ndf_cli, nowhere))
    monkeypatch.chdir(project)
    assert ndf_cli.main(["x"], env) == 3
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
    real = ndf_cli.os.listdir

    def denied(path):
        if Path(path).name == "managed-settings.d":
            raise PermissionError(path)
        return real(path)

    monkeypatch.setattr(ndf_cli.os, "listdir", denied)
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
    monkeypatch.setattr(ndf_cli.sys, "platform", "darwin")
    monkeypatch.setattr(ndf_cli, "_account", lambda: "alice")
    paths = ndf_cli._managed_preferences("com.anthropic.claudecode.plist")
    assert paths[-1] == Path("/Library/Managed Preferences/alice/com.anthropic.claudecode.plist")
    monkeypatch.setattr(ndf_cli.sys, "platform", "linux")
    assert ndf_cli._managed_preferences("x.plist") == []


def codex_world(tmp: Path, project: Path) -> Path:
    home = tmp / "codex"
    root = make_root(home / "plugins" / "cache" / MP / "ndf" / "11.2.2", "11.2.2")
    codex_config(home, f'[plugins."{KEY}"]\nenabled = true\n[projects."{project}"]\ntrust_level = "trusted"\n')
    return root


@pytest.mark.parametrize(
    ("body", "allowed"),
    [
        ("[features]\nplugins = false\n", False),
        ('[marketplaces]\nrestrict_to_allowed_sources = true\n[marketplaces.allowed_sources.a]\nsource = "local"\npath = "/x"\n', False),
        ('allowed_sandbox_modes = ["read-only"]\n', True),  # プラグインに関わらない要件は止めない
        ("= broken", False),
        ("[feature_requirements]\nplugins = false\n", False),  # 旧名も同じ表として読む
        ("[feature_requirements]\nplugins = true\n", True),
        ("[features]\nplugins = true\n[feature_requirements]\nplugins = true\n", False),  # 新旧の両方は Codex が受け付けない
        ("features = 1\n", False),
        # runtime_agent_instances だけは Codex が設定の表も受け付ける
        ('[features]\nplugins = true\n[features.runtime_agent_instances]\nenabled = true\nmode = "assertion_only"\n', True),
        ('[features]\nplugins = true\n[features.runtime_agent_instances]\nmode = "other"\n', False),
        ("[features]\nplugins = true\n[features.other]\nenabled = true\n", False),
        ("[marketplaces]\nrestrict_to_allowed_sources = 0\n", False),  # 取得元の制限を解釈できなければ止める
        ("[marketplaces]\nrestrict_to_allowed_sources = false\n", True),
        ("[marketplaces]\nunknown = true\n", False),
        # 取得元ルールの形が Codex の受け付けない形なら、制限が無くても要件を受理しないので止める
        ("[marketplaces.allowed_sources]\na = true\n", False),
        ('[marketplaces.allowed_sources.a]\nsource = "other"\n', False),
        ("[marketplaces.allowed_sources.a]\nurl = 1\n", False),
        ('[marketplaces.allowed_sources.a]\nsource = "git"\nurl = "https://x"\nref = "v1"\n', True),
        # 設定サーバーの利用を必須にする要件は、届く方針を確かめられないので止める
        ('[config_server]\nbase_url = "https://config.example"\n', False),
    ],
)
def test_codex_requirements(ndf_cli, world, body, allowed):
    tmp, _, project, nowhere, env = world
    root = codex_world(tmp, project)
    (tmp / "req.toml").write_text(body)
    codex = no_codex_policy(ndf_cli, nowhere, requirements=tmp / "req.toml")
    assert cands(ndf_cli, env, project, nowhere, codex=codex) == ([root] if allowed else [])


def test_codex_mdm_forced_config_overrides_managed_file(ndf_cli, world):
    tmp, _, project, nowhere, env = world
    root = codex_world(tmp, project)
    plist = tmp / "codex.plist"
    forced = base64.b64encode(f'[plugins."{KEY}"]\nenabled = false\n'.encode()).decode()
    plist.write_bytes(plistlib.dumps({"config_toml_base64": forced}))
    (tmp / "managed.toml").write_text(f'[plugins."{KEY}"]\nenabled = true\n')
    codex = no_codex_policy(ndf_cli, nowhere, mdm=(plist,), managed=tmp / "managed.toml")
    assert cands(ndf_cli, env, project, nowhere, codex=codex) == []
    plist.write_bytes(plistlib.dumps({"config_toml_base64": "not base64!"}))
    (tmp / "managed.toml").unlink()
    assert cands(ndf_cli, env, project, nowhere, codex=codex) == []  # 強制された値を読めなければ候補にしない
    plist.unlink()
    assert cands(ndf_cli, env, project, nowhere, codex=codex) == [root]


def test_codex_trust_is_decided_per_directory(ndf_cli, world):
    """ルートが信頼済みでも、明示的に信頼しないサブディレクトリの設定は読まない。信頼は管理の設定からも決まる。"""
    tmp, _, project, nowhere, env = world
    root = codex_world(tmp, project)
    sub = project / "sub"
    (sub / ".codex").mkdir(parents=True)
    (sub / ".codex" / "config.toml").write_text(f'[plugins."{KEY}"]\nenabled = false\n')
    assert cands(ndf_cli, env, sub, nowhere) == []
    home = tmp / "codex"
    codex_config(
        home,
        f'[plugins."{KEY}"]\nenabled = true\n[projects."{project}"]\ntrust_level = "trusted"\n[projects."{sub}"]\ntrust_level = "untrusted"\n',
    )
    assert cands(ndf_cli, env, sub, nowhere) == [root]
    codex_config(home, f'[plugins."{KEY}"]\nenabled = true\n')
    (tmp / "managed.toml").write_text(f'[projects."{project}"]\ntrust_level = "trusted"\n')
    assert cands(ndf_cli, env, sub, nowhere, codex=no_codex_policy(ndf_cli, nowhere, managed=tmp / "managed.toml")) == []


def test_server_managed_cache_is_not_trusted_until_its_shape_is_known(ndf_cli, world):
    """サーバー管理設定のキャッシュの形は実物で確かめていないので、あれば中身によらず Claude Code の導入を起動しない。"""
    tmp, config, project, nowhere, env = world
    root = claude_world(ndf_cli, tmp, config)
    (config / "remote-settings.json").write_text(json.dumps({}))
    assert cands(ndf_cli, env, project, nowhere) == []
    (config / "remote-settings.json").unlink()
    assert cands(ndf_cli, env, project, nowhere) == [root]


def test_unreadable_managed_file_is_not_treated_as_absent(ndf_cli, world, monkeypatch):
    """権限が無くて開けない管理設定は、無いものとして読み飛ばさない（Path.exists は権限の誤りでも偽を返す）。"""
    tmp, config, project, nowhere, env = world
    root = claude_world(ndf_cli, tmp, config)
    managed = with_managed(tmp, {})
    assert cands(ndf_cli, env, project, nowhere, managed=managed) == [root]
    real = Path.read_bytes

    def denied(path):
        if path.name in ("managed-settings.json", "req.toml"):
            raise PermissionError(path)
        return real(path)

    monkeypatch.setattr(Path, "read_bytes", denied)
    assert cands(ndf_cli, env, project, nowhere, managed=managed) == []
    codex_root = codex_world(tmp, project)
    codex = no_codex_policy(ndf_cli, nowhere, requirements=tmp / "req.toml")
    got = ndf_cli.candidates(env, project, managed=nowhere / "m", mdm=[], codex=codex)
    assert codex_root.resolve() not in got


def test_allowlist_comes_from_the_top_source_and_canonical_name(ndf_cli, world):
    tmp, config, project, nowhere, env = world
    root = claude_world(ndf_cli, tmp, config)
    plist = tmp / "mdm.plist"
    plist.write_bytes(plistlib.dumps({"strictKnownMarketplaces": [GIT_SOURCE]}))
    managed = with_managed(tmp, {"strictKnownMarketplaces": []})  # 下の源に残った古い一覧は使わない
    assert cands(ndf_cli, env, project, nowhere, managed=managed, mdm=[plist]) == [root]
    # 同じファイルに正式名と別名があれば正式名を使う
    plist.unlink()
    managed = with_managed(tmp, {"strictKnownMarketplaces": [GIT_SOURCE], "allowedMarketplaces": []})
    assert cands(ndf_cli, env, project, nowhere, managed=managed) == [root]


def test_allowlist_ignores_recorded_headers(ndf_cli, world):
    tmp, config, project, nowhere, env = world
    root = claude_world(ndf_cli, tmp, config)
    url = {"source": "url", "url": "https://example.com/marketplace.json"}
    known = {MP: {"source": {**url, "headers": {"Authorization": "Bearer x"}}}}
    (config / "plugins" / "known_marketplaces.json").write_text(json.dumps(known))
    managed = with_managed(tmp, {"strictKnownMarketplaces": [url]})
    assert cands(ndf_cli, env, project, nowhere, managed=managed) == [root]


def test_policy_helper_only_counts_in_the_source_claude_code_uses(ndf_cli, world):
    tmp, config, project, nowhere, env = world
    root = claude_world(ndf_cli, tmp, config)
    plist = tmp / "mdm.plist"
    plist.write_bytes(plistlib.dumps({"enabledPlugins": {KEY: True}}))
    managed = with_managed(tmp, {"policyHelper": {"path": "/x"}})  # first-wins では使われない下の源
    assert cands(ndf_cli, env, project, nowhere, managed=managed, mdm=[plist]) == [root]
    managed = with_managed(tmp, {"forceRemoteSettingsRefresh": True})  # どの源からも効く
    assert cands(ndf_cli, env, project, nowhere, managed=managed, mdm=[plist]) == []


def test_codex_plugins_feature_flag_in_config_layers(ndf_cli, world):
    tmp, _, project, nowhere, env = world
    root = codex_world(tmp, project)
    (tmp / "managed.toml").write_text("[features]\nplugins = false\n")
    codex = no_codex_policy(ndf_cli, nowhere, managed=tmp / "managed.toml")
    assert cands(ndf_cli, env, project, nowhere, codex=codex) == []
    (tmp / "managed.toml").write_text("[features]\nplugins = true\n")
    assert cands(ndf_cli, env, project, nowhere, codex=codex) == [root]


def test_codex_trust_of_main_repository_for_linked_worktree_with_own_marker(ndf_cli, world):
    """linked worktree の中に独自のルートのマーカーがあっても、元のリポジトリの信頼を参照する。"""
    tmp, _, _, nowhere, env = world
    home = tmp / "codex"
    root = make_root(home / "plugins" / "cache" / MP / "ndf" / "11.2.2", "11.2.2")
    main, wt = linked_worktree(tmp)
    (wt / "pkg").mkdir(parents=True)
    (wt / "pkg" / "MARK").write_text("")
    (wt / "pkg" / ".codex").mkdir()
    (wt / "pkg" / ".codex" / "config.toml").write_text(f'[plugins."{KEY}"]\nenabled = false\n')
    codex_config(
        home, f'project_root_markers = ["MARK"]\n[plugins."{KEY}"]\nenabled = true\n[projects."{main}"]\ntrust_level = "trusted"\n'
    )
    assert cands(ndf_cli, env, wt / "pkg", nowhere) == []
    # 元のリポジトリに登録の記録（worktrees/wt/gitdir）が無い worktree は、元のリポジトリの信頼を引き継がない
    (main / ".git" / "worktrees" / "wt" / "gitdir").unlink()
    assert cands(ndf_cli, env, wt / "pkg", nowhere) == [root]


def linked_worktree(tmp: Path) -> tuple[Path, Path]:
    """git worktree add と同じ形の記録を持つ、元のリポジトリ main と linked worktree wt。"""
    main, wt = tmp / "main", tmp / "wt"
    record_dir = main / ".git" / "worktrees" / "wt"
    record_dir.mkdir(parents=True)
    (main / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (record_dir / "commondir").write_text("../..\n")
    (record_dir / "gitdir").write_text(f"{wt / '.git'}\n")
    wt.mkdir()
    (wt / ".git").write_text(f"gitdir: {record_dir}\n")
    return main, wt


def test_codex_trust_of_regular_checkout_with_own_marker(ndf_cli, world):
    """ふつうのチェックアウトの中に独自のルートのマーカーがあっても、チェックアウトの信頼を参照する。"""
    tmp, _, project, nowhere, env = world
    home = tmp / "codex"
    make_root(home / "plugins" / "cache" / MP / "ndf" / "11.2.2", "11.2.2")
    (project / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (project / "pkg" / ".codex").mkdir(parents=True)
    (project / "pkg" / "MARK").write_text("")
    (project / "pkg" / ".codex" / "config.toml").write_text(f'[plugins."{KEY}"]\nenabled = false\n')
    codex_config(
        home, f'project_root_markers = ["MARK"]\n[plugins."{KEY}"]\nenabled = true\n[projects."{project}"]\ntrust_level = "trusted"\n'
    )
    assert cands(ndf_cli, env, project / "pkg", nowhere) == []


def test_codex_lists_versions_only_of_enabled_marketplaces(ndf_cli, world, monkeypatch):
    tmp, _, project, nowhere, env = world
    home = tmp / "codex"
    root = codex_world(tmp, project)
    make_root(home / "plugins" / "cache" / "other" / "ndf" / "11.2.2", "11.2.2")
    listed = []
    real = ndf_cli._versions
    monkeypatch.setattr(ndf_cli, "_versions", lambda d: listed.append(d.parent.name) or real(d))
    assert cands(ndf_cli, env, project, nowhere) == [root]
    assert listed == [MP]


def test_managed_files_combine_like_claude_code(ndf_cli, world):
    """同じ源のファイルは、一覧をつなげ、extraKnownMarketplaces は名前ごとに後のファイルで置き換える。"""
    tmp, config, project, nowhere, env = world
    root = claude_world(ndf_cli, tmp, config)
    managed = with_managed(tmp, {"strictKnownMarketplaces": [GIT_SOURCE], "extraKnownMarketplaces": {MP: {"source": GIT_SOURCE}}})
    (managed / "managed-settings.d").mkdir()
    other = {"source": "github", "repo": "team/other"}
    (managed / "managed-settings.d" / "20-team.json").write_text(
        json.dumps({"strictKnownMarketplaces": [other], "extraKnownMarketplaces": {"other": {"source": other}}})
    )
    record(config, [{"scope": "managed", "installPath": str(root)}])
    # 後のファイルの許可先と別のマーケットプレイスの取得元の指定があっても、前のファイルの NDF の許可と取得元の指定は残る
    assert cands(ndf_cli, env, project, nowhere, managed=managed) == [root]
    record(config, [{"scope": "user", "installPath": str(root)}])
    assert cands(ndf_cli, env, project, nowhere, managed=managed) == []  # 取得元の指定が残るので、管理者の配った導入だけ


def test_policy_helper_is_read_only_from_the_selected_source_even_with_merge(ndf_cli, world):
    tmp, config, project, nowhere, env = world
    root = claude_world(ndf_cli, tmp, config)
    plist = tmp / "mdm.plist"
    plist.write_bytes(plistlib.dumps({"managedSourcesBehavior": "merge", "enabledPlugins": {KEY: True}}))
    managed = with_managed(tmp, {"policyHelper": {"path": "/x"}})
    assert cands(ndf_cli, env, project, nowhere, managed=managed, mdm=[plist]) == [root]


def test_codex_requirement_pins_plugins_feature_on(ndf_cli, world):
    tmp, _, project, nowhere, env = world
    root = codex_world(tmp, project)
    home = tmp / "codex"
    body = (home / "config.toml").read_text()
    codex_config(home, "[features]\nplugins = false\n" + body)
    assert cands(ndf_cli, env, project, nowhere) == []
    (tmp / "req.toml").write_text("[features]\nplugins = true\n")  # 管理要件の固定が利用者の false より先に効く
    assert cands(ndf_cli, env, project, nowhere, codex=no_codex_policy(ndf_cli, nowhere, requirements=tmp / "req.toml")) == [root]


@pytest.mark.parametrize(
    ("setting", "allowed"),
    [
        ('[features.runtime_agent_instances]\nmode = "dual_header"\n', False),  # 管理要件と違う方式は Codex が拒む
        ('[features.runtime_agent_instances]\nmode = "assertion_only"\n', True),
        ("[features]\nruntime_agent_instances = true\n", True),  # 方式を明示しなければ管理要件の方式になる
    ],
)
def test_codex_auth_mode_must_match_requirement(ndf_cli, world, setting, allowed):
    tmp, _, project, nowhere, env = world
    root = codex_world(tmp, project)
    home = tmp / "codex"
    codex_config(home, setting + (home / "config.toml").read_text())
    (tmp / "req.toml").write_text('[features.runtime_agent_instances]\nmode = "assertion_only"\n')
    codex = no_codex_policy(ndf_cli, nowhere, requirements=tmp / "req.toml")
    assert cands(ndf_cli, env, project, nowhere, codex=codex) == ([root] if allowed else [])


@pytest.mark.parametrize(
    ("upper", "lower", "allowed"),
    [
        # Codex 0.173.0 は上の層の真偽値を enabled にだけ入れ、下の層の mode を残す
        ("runtime_agent_instances = true", '[features.runtime_agent_instances]\nmode = "dual_header"\n', False),
        ("runtime_agent_instances = true", '[features.runtime_agent_instances]\nmode = "assertion_only"\n', True),
        # 下の層の真偽値は上の層の表の enabled になり、上の層の mode が効く
        ('[features.runtime_agent_instances]\nmode = "dual_header"', "[features]\nruntime_agent_instances = false\n", False),
        # 重ねた結果が Codex の受け付けない形なら、方式の省略とは扱わない
        ("runtime_agent_instances = 1", '[features.runtime_agent_instances]\nmode = "assertion_only"\n', False),
        ('[features.runtime_agent_instances]\nenabled = "yes"', "", False),
    ],
)
def test_codex_auth_mode_merges_layers_like_codex(ndf_cli, world, upper, lower, allowed):
    tmp, _, project, nowhere, env = world
    root = codex_world(tmp, project)
    home = tmp / "codex"
    codex_config(home, lower + (home / "config.toml").read_text())
    (project / ".codex").mkdir()
    head = upper if upper.startswith("[") else "[features]\n" + upper
    (project / ".codex" / "config.toml").write_text(head + "\n")  # 信頼したプロジェクトの設定は利用者の設定より上の層
    (tmp / "req.toml").write_text('[features.runtime_agent_instances]\nmode = "assertion_only"\n')
    codex = no_codex_policy(ndf_cli, nowhere, requirements=tmp / "req.toml")
    assert cands(ndf_cli, env, project, nowhere, codex=codex) == ([root] if allowed else [])


_PIN = '[features.runtime_agent_instances]\nmode = "assertion_only"\n'


@pytest.mark.parametrize(
    ("top", "middle", "lower", "requirement", "allowed"),
    [
        # 重ねた features が Codex の受け付けない形なら、管理要件が認証方式を固定していなくても止める
        ("", "features = 1\n", "", "", False),
        ("", '[features.runtime_agent_instances]\nenabled = "yes"\n', "", "", False),
        # 表でない features の上に表を置けば、その下の層の方式は引き継がない
        (
            "[features]\nruntime_agent_instances = true\n",
            "features = 1\n",
            '[features.runtime_agent_instances]\nmode = "dual_header"\n',
            _PIN,
            True,
        ),
        ("[features]\nruntime_agent_instances = true\n", "", '[features.runtime_agent_instances]\nmode = "dual_header"\n', _PIN, False),
        # プラグインの機能も同じ重ねた結果で決め、表でない features の下の plugins = false は効かない
        ("[features]\nruntime_agent_instances = true\n", "features = 1\n", "[features]\nplugins = false\n", "", True),
        ("[features]\nruntime_agent_instances = true\n", "", "[features]\nplugins = false\n", "", False),
    ],
)
def test_codex_features_merge_layers_like_codex(ndf_cli, world, top, middle, lower, requirement, allowed):
    """管理者の設定（最も上）・信頼したプロジェクトの設定・利用者の設定（最も下）の features を、Codex と同じく重ねて判定する。"""
    tmp, _, project, nowhere, env = world
    root = codex_world(tmp, project)
    home = tmp / "codex"
    codex_config(home, lower + (home / "config.toml").read_text())
    if middle:
        (project / ".codex").mkdir()
        (project / ".codex" / "config.toml").write_text(middle)
    kw = {}
    if top:
        (tmp / "cm.toml").write_text(top)
        kw["managed"] = tmp / "cm.toml"
    if requirement:
        (tmp / "req.toml").write_text(requirement)
        kw["requirements"] = tmp / "req.toml"
    assert cands(ndf_cli, env, project, nowhere, codex=no_codex_policy(ndf_cli, nowhere, **kw)) == ([root] if allowed else [])


def test_codex_user_feature_off_points_to_the_user_setting(ndf_cli, world, monkeypatch, capsys):
    tmp, _, project, nowhere, env = world
    codex_world(tmp, project)
    home = tmp / "codex"
    codex_config(home, "[features]\nplugins = false\n" + (home / "config.toml").read_text())
    monkeypatch.setattr(ndf_cli, "_default_codex", lambda: no_codex_policy(ndf_cli, nowhere))
    monkeypatch.chdir(project)
    assert ndf_cli.main(["x"], env) == 3
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and str(home / "config.toml") in err and "管理者" not in err


def test_codex_top_requirement_wins_over_lower_requirement(ndf_cli, world):
    """MDM の管理要件が true なら、requirements.toml の false より MDM を使う（Codex と同じく最も上の要件で決める）。"""
    tmp, _, project, nowhere, env = world
    root = codex_world(tmp, project)
    plist = tmp / "codex.plist"
    plist.write_bytes(plistlib.dumps({"requirements_toml_base64": base64.b64encode(b"[features]\nplugins = true\n").decode()}))
    (tmp / "req.toml").write_text("[features]\nplugins = false\n")
    codex = no_codex_policy(ndf_cli, nowhere, mdm=(plist,), requirements=tmp / "req.toml")
    assert cands(ndf_cli, env, project, nowhere, codex=codex) == [root]


def test_worktree_records_must_be_regular_small_files(ndf_cli, world):
    """worktree の記録がシンボリックリンクか上限を超えるファイルなら、元のリポジトリの信頼を引かない。"""
    tmp, _, _, nowhere, env = world
    home = tmp / "codex"
    root = make_root(home / "plugins" / "cache" / MP / "ndf" / "11.2.2", "11.2.2")
    main, wt = linked_worktree(tmp)
    (wt / ".codex").mkdir()
    (wt / ".codex" / "config.toml").write_text(f'[plugins."{KEY}"]\nenabled = false\n')
    codex_config(home, f'[plugins."{KEY}"]\nenabled = true\n[projects."{main}"]\ntrust_level = "trusted"\n')
    assert cands(ndf_cli, env, wt, nowhere) == []  # 登録を確かめた元のリポジトリの信頼で worktree の設定を読む
    commondir = main / ".git" / "worktrees" / "wt" / "commondir"
    (tmp / "commondir").write_text(commondir.read_text())
    commondir.unlink()
    commondir.symlink_to(tmp / "commondir")
    assert cands(ndf_cli, env, wt, nowhere) == [root]
    commondir.unlink()
    commondir.write_text("../.." + " " * (64 * 1024) + "\n")
    assert cands(ndf_cli, env, wt, nowhere) == [root]


def test_trust_prefers_the_real_path_over_the_alias(ndf_cli, tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(real)
    assert ndf_cli._trust_of(alias, {str(alias): "untrusted", str(real): "trusted"}) is True


def test_null_items_are_not_policy(ndf_cli):
    assert not ndf_cli._has_policy({"policyHelper": None, "managedSourcesBehavior": "merge"})
    assert ndf_cli._policy_top([{"permissions": None}, {"enabledPlugins": {}}]) == 1


def test_compose_keeps_values_only_for_items_the_decision_reads(ndf_cli):
    composed = ndf_cli._compose(
        [
            {"permissions": {"allow": ["a"]}, "env": {"A": "1"}, "enabledPlugins": {KEY: True}},
            {"env": None, "enabledPlugins": {"x@y": False}},
        ]
    )
    assert composed == {"permissions": True, "env": None, "enabledPlugins": {KEY: True, "x@y": False}}
    assert ndf_cli._policy_top([composed]) == 0


def test_git_records_are_read_only_when_trust_reaches_the_repository(ndf_cli, world, monkeypatch):
    tmp, _, project, nowhere, env = world
    root = codex_world(tmp, project)
    calls = []
    real = ndf_cli._git_trust_root
    monkeypatch.setattr(ndf_cli, "_git_trust_root", lambda first: calls.append(first) or real(first))
    (project / "sub").mkdir()
    assert cands(ndf_cli, env, project / "sub", nowhere) == [root]
    assert calls == []  # プロジェクトのルートの信頼で決まるので、Git の記録を読まない
    codex_config(tmp / "codex", f'[plugins."{KEY}"]\nenabled = true\n')
    (project / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    assert cands(ndf_cli, env, project / "sub", nowhere) == [root]
    assert len(calls) == 1  # 信頼の無いディレクトリが続いても、1 回だけ求めて使い回す
