"""ランチャー（plugins/ndf/cli/src/ndf_cli）の Codex の導入の判定: 管理要件・設定の層・信頼（#5214）。exec・子プロセス・uv は起動しない。"""

from __future__ import annotations

import base64
import json
import plistlib
from pathlib import Path

import pytest
from launcher_support import (
    GIT_SOURCE,
    KEY,
    MP,
    cands,
    claude_world,
    codex_config,
    codex_world,
    linked_worktree,
    make_root,
    no_codex_policy,
    record,
    with_managed,
)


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


def test_server_managed_cache_is_read_as_the_top_managed_source(ndf_cli, world):
    """サーバー管理設定のキャッシュは最も上の管理の源として読む。NDF の項目が無ければユーザーの設定で決める（#5757）。"""
    tmp, config, project, nowhere, env = world
    root = claude_world(ndf_cli, tmp, config)
    cache = {  # 実物のキャッシュの形
        "enabledPlugins": {"security-guidance@claude-plugins-official": True},
        "extraKnownMarketplaces": {
            "claude-plugins-official": {"autoUpdate": True, "source": {"source": "github", "repo": "anthropics/claude-plugins-official"}}
        },
        "remoteControlAtStartup": True,
    }
    (config / "remote-settings.json").write_text(json.dumps(cache))
    assert cands(ndf_cli, env, project, nowhere) == [root]
    cache["enabledPlugins"][KEY] = False
    (config / "remote-settings.json").write_text(json.dumps(cache))
    assert cands(ndf_cli, env, project, nowhere) == []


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
    got = ndf_cli.launch.candidates(env, project, managed=nowhere / "m", mdm=[], codex=codex)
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
    real = ndf_cli.codex._versions
    monkeypatch.setattr(ndf_cli.codex, "_versions", lambda d: listed.append(d.parent.name) or real(d))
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
    # 管理要件が固定していても、真偽値でない plugins は Codex が設定ごと拒むので候補にしない
    codex_config(home, '[features]\nplugins = "yes"\n' + body)
    assert cands(ndf_cli, env, project, nowhere, codex=no_codex_policy(ndf_cli, nowhere, requirements=tmp / "req.toml")) == []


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
    monkeypatch.setattr(ndf_cli.codex, "default_codex", lambda: no_codex_policy(ndf_cli, nowhere))
    monkeypatch.chdir(project)
    assert ndf_cli.launch.main(["x"], env) == 3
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
    assert ndf_cli.codex_trust.trust_of(alias, {str(alias): "untrusted", str(real): "trusted"}) is True


def test_null_items_are_not_policy(ndf_cli):
    assert not ndf_cli.claude._has_policy({"policyHelper": None, "managedSourcesBehavior": "merge"})
    assert ndf_cli.claude._policy_top([{"permissions": None}, {"enabledPlugins": {}}]) == 1


def test_compose_keeps_values_only_for_items_the_decision_reads(ndf_cli):
    composed = ndf_cli.claude._compose(
        [
            {"permissions": {"allow": ["a"]}, "env": {"A": "1"}, "enabledPlugins": {KEY: True}},
            {"env": None, "enabledPlugins": {"x@y": False}},
        ]
    )
    assert composed == {"permissions": True, "env": None, "enabledPlugins": {KEY: True, "x@y": False}}
    assert ndf_cli.claude._policy_top([composed]) == 0


def test_git_records_are_read_only_when_trust_reaches_the_repository(ndf_cli, world, monkeypatch):
    tmp, _, project, nowhere, env = world
    root = codex_world(tmp, project)
    calls = []
    real = ndf_cli.codex_trust.git_trust_root
    monkeypatch.setattr(ndf_cli.codex_trust, "git_trust_root", lambda first: calls.append(first) or real(first))
    (project / "sub").mkdir()
    assert cands(ndf_cli, env, project / "sub", nowhere) == [root]
    assert calls == []  # プロジェクトのルートの信頼で決まるので、Git の記録を読まない
    codex_config(tmp / "codex", f'[plugins."{KEY}"]\nenabled = true\n')
    (project / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    assert cands(ndf_cli, env, project / "sub", nowhere) == [root]
    assert len(calls) == 1  # 信頼の無いディレクトリが続いても、1 回だけ求めて使い回す
