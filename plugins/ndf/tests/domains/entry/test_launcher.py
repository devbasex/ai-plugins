"""ランチャー（plugins/ndf/cli/src/ndf_cli）の探し方と起動の確かめ（#5214）。exec・子プロセス・uv は起動しない。"""

from __future__ import annotations

import importlib.util
import json
import plistlib
import stat
from pathlib import Path

import pytest

LAUNCHER = Path(__file__).resolve().parents[3] / "cli" / "src" / "ndf_cli" / "__init__.py"
MP = "ai-plugins"
KEY = f"ndf@{MP}"


@pytest.fixture(scope="module")
def ndf_cli():
    spec = importlib.util.spec_from_file_location("ndf_cli_under_test", LAUNCHER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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


def cands(ndf_cli, env, cwd, nowhere, **kw):
    return ndf_cli.candidates(
        env, cwd, managed=nowhere / "m", mdm=kw.pop("mdm", []), codex_managed=nowhere / "cm.toml", codex_system=nowhere / "cs.toml", **kw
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
    got = ndf_cli.candidates(env, project, managed=managed, mdm=[], codex_managed=nowhere / "x", codex_system=nowhere / "y")
    assert got == [root]


def test_managed_false_beats_file_true_and_hidden_files_are_ignored(ndf_cli, world):
    tmp, config, project, nowhere, env = world
    root = make_root(tmp / "r1", "11.2.2")
    record(config, [{"scope": "user", "installPath": str(root)}])
    settings(config / "settings.json", True)
    managed = tmp / "managed"
    settings(managed / "managed-settings.json", True)
    settings(managed / "managed-settings.d" / "10-a.json", False)
    got = ndf_cli.candidates(env, project, managed=managed, mdm=[], codex_managed=nowhere / "x", codex_system=nowhere / "y")
    assert got == []  # 追加のディレクトリの false が管理のファイルの true より先に効く
    (managed / "managed-settings.d" / "10-a.json").unlink()
    settings(managed / "managed-settings.json", False)
    settings(managed / "managed-settings.d" / ".override.json", True)  # 隠しファイルは読まない
    got = ndf_cli.candidates(env, project, managed=managed, mdm=[], codex_managed=nowhere / "x", codex_system=nowhere / "y")
    assert got == []
    settings(managed / "managed-settings.json", True)
    got = ndf_cli.candidates(env, project, managed=managed, mdm=[], codex_managed=nowhere / "x", codex_system=nowhere / "y")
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
    # 上の源（キャッシュ）に項目が無く、下の源（管理のファイル）だけが true、ユーザーが false なら入らない
    settings(config / "remote-settings.json", None)
    (config / "remote-settings.json").write_text(json.dumps({"permissions": {}}))
    managed = tmp / "managed"
    settings(managed / "managed-settings.json", True)
    settings(config / "settings.json", False)
    got = ndf_cli.candidates(env, project, managed=managed, mdm=[], codex_managed=nowhere / "x", codex_system=nowhere / "y")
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
    got = ndf_cli.candidates(env, project, managed=managed, mdm=mdm, codex_managed=nowhere / "x", codex_system=nowhere / "y")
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
    got = ndf_cli.candidates(env, project, managed=nowhere, mdm=[], codex_managed=tmp / "bad.toml", codex_system=nowhere / "s")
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
        (TOP_MERGE, True),
        ({"managedSourcesBehavior": "unknown-value", "permissions": {}}, False),  # 知らない値
        ({"permissions": {}}, False),  # 無い（既定の first-wins）
        ({"managedSourcesBehavior": "first-wins", "permissions": {}}, False),
    ],
)
def test_merge_only_by_managed_sources_behavior(ndf_cli, top, expected):
    """merge で、方針の項目を持つ最も上の源に項目が無く、下の源だけが true のときだけ真。enabled_claude はどれも偽。"""
    sources = [top, {}, LOWER_TRUE]
    assert ndf_cli.enabled_claude(KEY, [{}], sources) is False
    assert ndf_cli.merge_only(KEY, [{}], sources) is expected


def test_merge_only_other_conditions(ndf_cli):
    assert ndf_cli.merge_only(KEY, [{}], None) is False  # 管理の源のどれかが読めない
    assert ndf_cli.merge_only(KEY, [{"enabledPlugins": {KEY: False}}], [TOP_MERGE, {}, LOWER_TRUE]) is False  # 利用者の false
    lower_false = {"enabledPlugins": {KEY: False}, "permissions": {}}
    assert ndf_cli.merge_only(KEY, [{}], [TOP_MERGE, lower_false, LOWER_TRUE]) is False  # 管理の源の false
    top_has_key = {**TOP_MERGE, "enabledPlugins": {KEY: True}}
    assert ndf_cli.merge_only(KEY, [{}], [top_has_key, {}, {}]) is False  # 上の源に項目がある（ふつうの有効）
    assert ndf_cli.merge_only(KEY, [{}], [TOP_MERGE, {}, {"permissions": {}}]) is False  # 下の源にも true が無い
    assert ndf_cli.merge_only(KEY, [{}], [{"managedSourcesBehavior": "merge"}, {}, {}]) is False  # 方針の項目を持つ源が無い
    # managedSourcesBehavior だけを持つ源から merge を読み、方針の項目を持つ源はその下（MDM）として選ぶ
    sources = [{"managedSourcesBehavior": "merge"}, {"permissions": {}}, LOWER_TRUE]
    assert ndf_cli.merge_only(KEY, [{}], sources) is True
    # 方針の項目を持つ最も上の源が managedSourcesBehavior を持たなければ、下の源の merge は読まない
    sources = [{"permissions": {}}, {"managedSourcesBehavior": "merge", "permissions": {}}, LOWER_TRUE]
    assert ndf_cli.merge_only(KEY, [{}], sources) is False


def test_managed_sources_keep_behavior_and_policy_items(ndf_cli, tmp_path):
    """MDM と管理のファイルの源も、enabledPlugins 以外の項目（managedSourcesBehavior・方針の項目）を残す。"""
    managed = tmp_path / "managed-settings.json"
    managed.write_text(json.dumps({"managedSourcesBehavior": "merge", "enabledPlugins": {KEY: True}}))
    plist = tmp_path / "mdm.plist"
    plist.write_bytes(plistlib.dumps({"permissions": {"allow": []}}))
    _, mdm, file = ndf_cli.managed_sources(tmp_path / "none.json", [plist], [managed])
    assert mdm == {"permissions": {"allow": []}}
    assert file == {"managedSourcesBehavior": "merge", "enabledPlugins": {KEY: True}}
    # managedSourcesBehavior だけを持つ源は方針の項目を持たないので、有効の根拠にする源に選ばない
    managed.write_text(json.dumps({"managedSourcesBehavior": "merge"}))
    sources = ndf_cli.managed_sources(tmp_path / "none.json", [], [managed])
    assert ndf_cli.enabled_claude(KEY, [{"enabledPlugins": {KEY: True}}], sources) is True


def merge_world(ndf_cli, tmp: Path, config: Path, keys: dict[str, Path], monkeypatch) -> None:
    """管理者が merge にし、優先の低い管理設定（管理のファイル）だけが keys を true にした状態。"""
    (config / "plugins").mkdir(parents=True, exist_ok=True)
    plugins = {key: [{"scope": "user", "installPath": str(root)}] for key, root in keys.items()}
    (config / "plugins" / "installed_plugins.json").write_text(json.dumps({"version": 2, "plugins": plugins}))
    (config / "remote-settings.json").write_text(json.dumps(TOP_MERGE))
    managed = tmp / "managed"
    managed.mkdir()
    (managed / "managed-settings.json").write_text(json.dumps({"enabledPlugins": dict.fromkeys(keys, True)}))
    monkeypatch.setattr(ndf_cli, "_default_managed", lambda: managed)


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


def test_main_skips_merge_only_key_without_runnable_bin(ndf_cli, world, monkeypatch, capsys):
    """共有の記録にほかのコンテナのパスしか無いキー（bin/ndf がここに無い）には、設定を変えれば起動できると案内しない。"""
    tmp, config, project, _, env = world
    merge_world(ndf_cli, tmp, config, {KEY: tmp / "elsewhere"}, monkeypatch)
    monkeypatch.chdir(project)
    assert ndf_cli.main(["x"], env) == 3
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and "見つからない" in err and "managedSourcesBehavior" not in err


def test_main_does_not_call_merge_only_when_a_candidate_exists(ndf_cli, world, monkeypatch):
    tmp, config, project, _, env = world
    root = make_root(tmp / "r1", "11.2.2")
    merge_world(ndf_cli, tmp, config, {KEY: root}, monkeypatch)
    settings(config / "settings.json", True)

    def never(*_):
        raise AssertionError("候補があるときは merge_only を呼ばない")

    monkeypatch.setattr(ndf_cli, "merge_only", never)
    calls = []
    monkeypatch.setattr(ndf_cli.os, "execve", lambda *a: calls.append(a))
    monkeypatch.chdir(project)
    ndf_cli.main(["x"], env)
    assert calls[0][0] == str(root / "bin" / "ndf")
