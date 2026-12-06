"""起動の前の確かめと symlink（`account_dir.py` の U2 の範囲。#3604 #3864）。

設計書の「テスト設計」の行（3604:4・5・8・9・10・12 と I1・I2・I3・I5）と、詳細設計書の「起動の前の用意」の
「単体テストの観点」のうち確かめ・認証の上書き・symlink の部分を縛る。値はすべて偽の値で、実のアカウントを使わない。
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

import pytest

from ndf.adapters import keychain
from ndf.domains.relay import account_dir as ad
from ndf.domains.relay import account_files as af
from ndf.domains.relay import account_registry as reg
from relay_children import _json

ACCESS = "fake-access-value-3604"
REFRESH = "fake-refresh-value-3604"
KEY = "fake-key-value-3604"
HEADER = "Authorization: Bearer fake-header-value-3604"
SECRETS = (ACCESS, REFRESH, KEY, "fake-header-value-3604")


@pytest.fixture
def iso(tmp_path, monkeypatch):
    """管理の設定の保存先と HOME を一時ディレクトリへ替える（手元と CI の /etc・~ を読まない）。"""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    etc = tmp_path / "etc" / "claude-code"
    etc.mkdir(parents=True)
    monkeypatch.setattr(ad, "MANAGED_FILES", (etc / "managed-settings.json",))
    monkeypatch.setattr(ad, "MANAGED_DIR", etc / "managed-settings.d")
    return etc


def _stamp(path: Path) -> tuple[int, bytes]:
    return path.stat().st_mtime_ns, path.read_bytes()


def _world(tmp_path: Path, name: str = "work1", *, org: str = "o1") -> dict:
    """共有の設定ディレクトリ・登録の保存先・使える登録済みアカウントを 1 つ作る。"""
    shared = tmp_path / "shared"
    shared.mkdir(exist_ok=True)
    _json(shared / ".claude.json", {"projects": {}})
    _json(shared / ".credentials.json", {"claudeAiOauth": {"accessToken": "shared-access", "refreshToken": "shared-refresh"}})
    store = shared / "ndf" / "accounts"
    acc = store / name
    acc.mkdir(parents=True)
    row = {"name": name, "email": f"{name}@example.com", "needs_relogin": False}
    if org:
        row["org_id"] = org
    _json(acc / reg.ACCOUNT_FILE, row)
    _json(acc / reg.CRED_FILE, {"claudeAiOauth": {"accessToken": ACCESS, "refreshToken": REFRESH}})
    _json(acc / reg.CONFIG_FILE, {"oauthAccount": {"emailAddress": f"{name}@example.com", "organizationUuid": "o1"}, "userID": "u"})
    cwd = tmp_path / "work"
    cwd.mkdir(exist_ok=True)
    return {"shared": shared, "store": store, "acc": acc, "cwd": cwd, "shared_file": shared / ".claude.json"}


def _check(w: dict, name: str = "work1", env=None, argv=("claude",)):
    registered = reg.load(w["store"], name)
    launch = ad.Launch(env or {}, w["cwd"], list(argv))
    return ad.check_account(w["store"], w["store"] / name, registered, w["shared"], w["shared_file"], launch)


def _overrides(w: dict, env=None, argv=("claude",), cwd=None):
    return ad.auth_overrides(env or {}, w["acc"], cwd or w["cwd"], list(argv), w["shared"] / "settings.json")


# ---------------------------------------------------------------- symlink（3604:4・5・10、I1・I2・I3）


@pytest.mark.parametrize(
    "item, local",
    [
        (".credentials.json", True),
        (".claude.json.tmp.1", True),
        (".oauth_refresh.lock", True),
        ("account.json", True),
        (".ndf-shared-base.next.json", True),
        (".ndf-oauth-pending.json", True),
        ("remote-settings.json", True),
        ("projects", False),
        ("settings.json", False),
        ("skills", False),
    ],
)
def test_is_local_names_the_account_items(item, local):
    assert ad.is_local(item) is local


def test_3604_4_i1_link_shared_links_every_shared_item_but_the_account_ones(tmp_path):
    w = _world(tmp_path)
    (w["shared"] / "skills").mkdir()
    (w["shared"] / "plugins").mkdir()
    links = ad.link_shared(w["shared"], w["acc"])
    # 共有側に projects・settings.json が無ければ作る
    assert (w["shared"] / "projects").is_dir() and json.loads((w["shared"] / "settings.json").read_text()) == {}
    for item in ("projects", "settings.json", "skills", "plugins", "ndf"):
        p = w["acc"] / item
        assert p.is_symlink() and Path(os.readlink(p)) == w["shared"] / item
    # 認証ファイルは symlink にしない（I1）。アカウント側の実体のまま
    assert not (w["acc"] / reg.CRED_FILE).is_symlink() and not (w["acc"] / reg.CONFIG_FILE).is_symlink()
    assert json.loads((w["acc"] / reg.CRED_FILE).read_text())["claudeAiOauth"]["accessToken"] == ACCESS
    # 参照先はどれも共有の設定ディレクトリの直下
    for p in w["acc"].iterdir():
        if p.is_symlink():
            assert Path(os.readlink(p)).parent == w["shared"]
    assert links.added == 5 and links.projects_shared
    # 固定の一覧で張らない: 後から共有側に増えた項目にも張る
    (w["shared"] / "agents").mkdir()
    again = ad.link_shared(w["shared"], w["acc"])
    assert (w["acc"] / "agents").is_symlink() and again.added == 1


def test_link_shared_retargets_a_symlink_to_elsewhere(tmp_path):
    w = _world(tmp_path)
    (w["shared"] / "skills").mkdir()
    other = tmp_path / "elsewhere"
    other.mkdir()
    (w["acc"] / "skills").symlink_to(other)
    links = ad.link_shared(w["shared"], w["acc"])
    assert Path(os.readlink(w["acc"] / "skills")) == w["shared"] / "skills"
    assert links.added >= 1 and not list(w["acc"].glob("*.link"))


def test_3604_10_i2_link_shared_keeps_the_account_entities(tmp_path):
    w = _world(tmp_path)
    (w["shared"] / "skills").mkdir()
    (w["acc"] / "skills").mkdir()
    (w["acc"] / "skills" / "mine.md").write_text("mine")
    (w["acc"] / "notes").mkdir()
    (w["acc"] / "notes" / "n.txt").write_text("n")
    links = ad.link_shared(w["shared"], w["acc"])
    # 同じ名前の実体は上書きせず飛ばし、アカウント側にだけある実体は名前だけを返して残す
    assert links.skipped == ["skills"] and links.local_only == ["notes"]
    assert (w["acc"] / "skills" / "mine.md").read_text() == "mine" and not (w["acc"] / "skills").is_symlink()
    assert (w["acc"] / "notes" / "n.txt").read_text() == "n"


def test_3604_5_i3_two_accounts_reach_the_same_conversation_file(tmp_path):
    w = _world(tmp_path)
    other = _world(tmp_path, "work2")["acc"]
    ad.link_shared(w["shared"], w["acc"])
    ad.link_shared(w["shared"], other)
    written = w["acc"] / "projects" / "-work" / "s1.jsonl"
    written.parent.mkdir(parents=True)
    written.write_text("{}\n")
    seen = other / "projects" / "-work" / "s1.jsonl"
    assert seen.resolve() == written.resolve() == (w["shared"] / "projects" / "-work" / "s1.jsonl").resolve()


def test_i3_an_account_projects_entity_is_not_shared(tmp_path):
    w = _world(tmp_path)
    (w["acc"] / "projects").mkdir()
    links = ad.link_shared(w["shared"], w["acc"])
    assert not links.projects_shared and "projects" in links.skipped
    assert ad.planned_links(w["shared"], w["acc"])["projects"] == w["acc"] / "projects"


def test_planned_links_point_to_the_shared_items_for_a_first_account(tmp_path):
    w = _world(tmp_path)
    before = sorted(p.name for p in w["acc"].iterdir())
    plan = ad.planned_links(w["shared"], w["acc"])
    assert plan == {"projects": w["shared"] / "projects", "settings.json": w["shared"] / "settings.json"}
    # 書かない
    assert sorted(p.name for p in w["acc"].iterdir()) == before and not (w["shared"] / "projects").exists()


# ---------------------------------------------------------------- 設定ファイルの解決


def test_config_file_prefers_the_legacy_name(tmp_path, iso):
    d = tmp_path / "conf"
    d.mkdir()
    assert ad.config_file(d, True) == d / ".claude.json"
    assert ad.config_file(d, False) == Path.home() / ".claude.json"
    (d / ".config.json").write_text("{}")
    assert ad.config_file(d, True) == d / ".config.json" and ad.config_file(d, False) == d / ".config.json"


def test_shared_config_file_follows_the_parent_environment(tmp_path, iso):
    assert ad.shared_config_file({"CLAUDE_CONFIG_DIR": str(tmp_path)}) == tmp_path / ".claude.json"
    assert ad.shared_config_file({"NDF_SHARED_CONFIG_DIR": str(tmp_path), "CLAUDE_CONFIG_DIR": "acc"}) == tmp_path / ".claude.json"
    # 親に CLAUDE_CONFIG_DIR が無かった（空文字）ときは既定の ~/.claude.json
    assert ad.shared_config_file({"NDF_SHARED_CONFIG_DIR": "", "CLAUDE_CONFIG_DIR": "acc"}) == Path.home() / ".claude.json"
    assert ad.shared_config_file({}) == Path.home() / ".claude.json"
    (Path.home() / ".claude").mkdir()
    (Path.home() / ".claude" / ".config.json").write_text("{}")
    assert ad.shared_config_file({}) == Path.home() / ".claude" / ".config.json"


# ---------------------------------------------------------------- 起動の前の確かめ（3604:8）


def test_check_account_returns_the_checked_local_and_resolved(tmp_path, iso):
    w = _world(tmp_path)
    got = _check(w)
    assert isinstance(got, ad.Checked)
    local = ad.check_local(w["store"], w["acc"], w["shared_file"])
    assert got.local == local and local.account == w["acc"].resolve() and local.config == (w["acc"] / ".claude.json").resolve()
    assert got.resolved == ad.effective_env({}, w["acc"], w["cwd"], ["claude"], w["shared"] / "settings.json")


def test_check_account_compares_only_the_email_without_an_org(tmp_path, iso):
    w = _world(tmp_path, org="")
    _json(w["acc"] / reg.CONFIG_FILE, {"oauthAccount": {"emailAddress": "work1@example.com", "organizationUuid": "other"}})
    assert isinstance(_check(w), ad.Checked)


def _no_cred(acc):
    (acc / reg.CRED_FILE).unlink()


def _cred_broken(acc):
    (acc / reg.CRED_FILE).write_text("{broken")


def _no_access(acc):
    _json(acc / reg.CRED_FILE, {"claudeAiOauth": {"accessToken": "", "refreshToken": REFRESH}})


def _no_refresh(acc):
    _json(acc / reg.CRED_FILE, {"claudeAiOauth": {"accessToken": ACCESS, "refreshToken": ""}})


def _config_broken(acc):
    (acc / reg.CONFIG_FILE).write_text("[1]")


def _other_person(acc):
    _json(acc / reg.CONFIG_FILE, {"oauthAccount": {"emailAddress": "else@example.com", "organizationUuid": "o1"}})


def _legacy(acc):
    _json(acc / ".config.json", {"oauthAccount": {"emailAddress": "work1@example.com", "organizationUuid": "o1"}})


@pytest.mark.parametrize(
    "breaks, reason",
    [
        (_no_cred, "no_credentials"),
        (_cred_broken, "no_credentials"),
        (_no_access, "no_credentials"),
        (_no_refresh, "no_refresh"),
        (_config_broken, "account_unreadable"),
        (_other_person, "identity_mismatch"),
        (_legacy, "legacy_config"),
    ],
)
def test_3604_8_check_account_names_each_reason(tmp_path, iso, breaks, reason):
    w = _world(tmp_path)
    _json(w["acc"] / reg.BASE_FILE, {"version": 1})
    breaks(w["acc"])
    base = _stamp(w["acc"] / reg.BASE_FILE)
    assert _check(w) == reason
    # 読むだけで、同期のバックアップを消さない
    assert _stamp(w["acc"] / reg.BASE_FILE) == base


def test_3604_9_relogin_reasons_are_the_three():
    assert set(ad.RELOGIN_REASONS) == {"no_refresh", "identity_mismatch", "legacy_config"}
    for reason in ("no_credentials", "account_unreadable", "not_account_local", "auth_overridden", "auth_unresolved"):
        assert reason not in ad.RELOGIN_REASONS and reason in ad.REASONS


def _cred_to_shared(w):
    (w["acc"] / reg.CRED_FILE).unlink()
    (w["acc"] / reg.CRED_FILE).symlink_to(w["shared"] / reg.CRED_FILE)
    return w["shared"] / reg.CRED_FILE


def _cred_hardlink_other(w):
    other = _world(w["shared"].parent, "work2")["acc"] / reg.CRED_FILE
    (w["acc"] / reg.CRED_FILE).unlink()
    os.link(other, w["acc"] / reg.CRED_FILE)
    return other


def _cred_hardlink_shared(w):
    (w["acc"] / reg.CRED_FILE).unlink()
    os.link(w["shared"] / reg.CRED_FILE, w["acc"] / reg.CRED_FILE)
    return w["shared"] / reg.CRED_FILE


def _config_to_shared(w):
    (w["acc"] / reg.CONFIG_FILE).unlink()
    (w["acc"] / reg.CONFIG_FILE).symlink_to(w["shared"] / ".claude.json")
    return w["shared"] / ".claude.json"


def _config_to_other(w):
    other = _world(w["shared"].parent, "work2")["acc"] / reg.CONFIG_FILE
    (w["acc"] / reg.CONFIG_FILE).unlink()
    (w["acc"] / reg.CONFIG_FILE).symlink_to(other)
    return other


def _base_to_shared(w):
    target = _json(w["shared"] / "base-copy.json", {"version": 1})
    (w["acc"] / reg.BASE_FILE).symlink_to(target)
    return target


def _dir_to_other(w):
    other = w["shared"].parent / "elsewhere"
    os.replace(w["acc"], other)
    w["acc"].symlink_to(other)
    return other / reg.CRED_FILE


def _shared_is_account(w):
    w["shared_file"].unlink()
    os.link(w["acc"] / reg.CONFIG_FILE, w["shared_file"])
    return w["acc"] / reg.CONFIG_FILE


@pytest.mark.parametrize(
    "breaks",
    [
        _cred_to_shared,
        _cred_hardlink_other,
        _cred_hardlink_shared,
        _config_to_shared,
        _config_to_other,
        _base_to_shared,
        _dir_to_other,
        _shared_is_account,
    ],
)
def test_3604_8_i1_check_account_skips_entities_outside_the_account(tmp_path, iso, breaks):
    w = _world(tmp_path)
    target = breaks(w)
    before = _stamp(target)
    assert _check(w) == "not_account_local"
    # 参照先を開かず書かない
    assert _stamp(target) == before


def test_check_local_refuses_a_shared_file_under_the_store(tmp_path, iso):
    w = _world(tmp_path)
    inner = _json(w["store"] / "work2" / ".claude.json", {})
    w["shared_file"].unlink()
    w["shared_file"].symlink_to(inner)
    assert ad.check_local(w["store"], w["acc"], w["shared_file"]) == "not_account_local"


def test_check_local_allows_a_dotfiles_symlink_for_the_shared_file(tmp_path, iso):
    w = _world(tmp_path)
    dotfiles = _json(tmp_path / "dotfiles" / "claude.json", {})
    w["shared_file"].unlink()
    w["shared_file"].symlink_to(dotfiles)
    local = ad.check_local(w["store"], w["acc"], w["shared_file"])
    assert isinstance(local, ad.Local) and local.shared == dotfiles.resolve()


def test_check_account_skips_an_overriding_shared_settings(tmp_path, iso):
    # 共有の settings.json に apiKeyHelper（planned_links の先で読む）
    w = _world(tmp_path)
    _json(w["shared"] / "settings.json", {"apiKeyHelper": "echo x"})
    assert _check(w) == "auth_overridden"
    # アカウント側の settings.json が実体なら、その中を読む
    _json(w["shared"] / "settings.json", {})
    _json(w["acc"] / "settings.json", {"apiKeyHelper": "echo x"})
    assert _check(w) == "auth_overridden"


def test_check_account_skips_custom_headers_from_the_parent(tmp_path, iso):
    w = _world(tmp_path)
    assert _check(w, env={"ANTHROPIC_CUSTOM_HEADERS": HEADER}) == "auth_overridden"
    assert _check(w, env={"CLAUDE_CODE_USE_VERTEX": "maybe"}) == "auth_unresolved"


# ---------------------------------------------------------------- 認証の上書き


def test_auth_overrides_are_empty_without_overrides(tmp_path, iso):
    w = _world(tmp_path)
    assert _overrides(w) == []
    assert _overrides(w, env={"ANTHROPIC_BASE_URL": "https://api.anthropic.com/"}) == []


@pytest.mark.parametrize(
    "where, data, item",
    [
        ("user", {"apiKeyHelper": "echo x"}, "apiKeyHelper（利用者の設定）"),
        ("user", {"env": {"ANTHROPIC_API_KEY": KEY}}, "ANTHROPIC_API_KEY（利用者の設定）"),
        ("project", {"apiKeyHelper": "echo x"}, "apiKeyHelper（プロジェクトの設定）"),
        ("project", {"env": {"CLAUDE_CODE_USE_ANTHROPIC_AWS": "1"}}, "CLAUDE_CODE_USE_ANTHROPIC_AWS（プロジェクトの設定）"),
        ("local", {"env": {"ANTHROPIC_PROFILE": "p"}}, "ANTHROPIC_PROFILE（プロジェクトのローカルの設定）"),
        ("managed", {"env": {"ANTHROPIC_API_KEY": KEY}}, "ANTHROPIC_API_KEY（管理の設定（managed-settings.json））"),
        ("managed_d", {"apiKeyHelper": "echo x"}, "apiKeyHelper（管理の設定（managed-settings.d/20-x.json））"),
        ("remote", {"env": {"ANTHROPIC_AUTH_TOKEN": KEY}}, "ANTHROPIC_AUTH_TOKEN（管理の設定（remote-settings.json））"),
        ("user", {"env": {"ANTHROPIC_BASE_URL": "https://proxy.example.com"}}, "ANTHROPIC_BASE_URL（利用者の設定）"),
        ("user", {"env": {"ANTHROPIC_CUSTOM_HEADERS": HEADER}}, "ANTHROPIC_CUSTOM_HEADERS（利用者の設定）"),
    ],
)
def test_auth_overrides_name_each_source(tmp_path, iso, where, data, item):
    w = _world(tmp_path)
    path = {
        "user": w["shared"] / "settings.json",
        "project": w["cwd"] / ".claude" / "settings.json",
        "local": w["cwd"] / ".claude" / "settings.local.json",
        "managed": iso / "managed-settings.json",
        "managed_d": iso / "managed-settings.d" / "20-x.json",
        "remote": w["acc"] / "remote-settings.json",
    }[where]
    _json(path, data)
    got = _overrides(w)
    assert got == [item]
    assert not any(s in json.dumps(got, ensure_ascii=False) for s in SECRETS)


def test_auth_overrides_from_the_child_env_and_settings_flag(tmp_path, iso):
    w = _world(tmp_path)
    assert _overrides(w, env={"ANTHROPIC_BASE_URL": "https://proxy.example.com"}) == ["ANTHROPIC_BASE_URL（子の環境）"]
    assert _overrides(w, env={"ANTHROPIC_CUSTOM_HEADERS": HEADER}) == ["ANTHROPIC_CUSTOM_HEADERS（子の環境）"]
    inline = json.dumps({"apiKeyHelper": "echo x"})
    assert _overrides(w, argv=("claude", "--settings", inline)) == ["apiKeyHelper（--settings）"]


def test_settings_file_is_resolved_from_the_given_cwd(tmp_path, iso, monkeypatch):
    w = _world(tmp_path)
    _json(w["cwd"] / "extra.json", {"env": {"ANTHROPIC_API_KEY": KEY}})
    elsewhere = tmp_path / "elsewhere"
    _json(elsewhere / "extra.json", {})
    monkeypatch.chdir(elsewhere)
    assert _overrides(w, argv=("claude", "--settings", "extra.json")) == ["ANTHROPIC_API_KEY（--settings）"]
    # 呼び出し元の作業ディレクトリにある同じ名前のファイルは読まない
    _json(w["cwd"] / "extra.json", {})
    _json(elsewhere / "extra.json", {"env": {"ANTHROPIC_API_KEY": KEY}})
    assert _overrides(w, argv=("claude", "--settings", "extra.json")) == []


def test_setting_sources_empty_reads_only_managed_and_settings_flag(tmp_path, iso):
    w = _world(tmp_path)
    _json(w["shared"] / "settings.json", {"apiKeyHelper": "echo x"})
    _json(w["cwd"] / ".claude" / "settings.json", {"apiKeyHelper": "echo x"})
    assert _overrides(w, argv=("claude", "--setting-sources", "")) == []
    inline = json.dumps({"apiKeyHelper": "echo x"})
    assert _overrides(w, argv=("claude", "--setting-sources", "", "--settings", inline)) == ["apiKeyHelper（--settings）"]
    _json(iso / "managed-settings.json", {"apiKeyHelper": "echo x"})
    assert _overrides(w, argv=("claude", "--setting-sources", "")) == ["apiKeyHelper（管理の設定（managed-settings.json））"]


def test_examples_of_cancelling_and_choosing(tmp_path, iso):
    w = _world(tmp_path)
    user = w["shared"] / "settings.json"
    # 利用者の 1 を管理の "" が打ち消す
    _json(user, {"env": {"CLAUDE_CODE_USE_BEDROCK": "1"}})
    _json(iso / "managed-settings.json", {"env": {"CLAUDE_CODE_USE_BEDROCK": ""}})
    assert _overrides(w) == []
    # --settings の 1 が利用者の 0 の上に来る
    (iso / "managed-settings.json").unlink()
    _json(user, {"env": {"CLAUDE_CODE_USE_BEDROCK": "0"}})
    inline = json.dumps({"env": {"CLAUDE_CODE_USE_BEDROCK": "1"}})
    assert _overrides(w, argv=("claude", "--settings", inline)) == ["CLAUDE_CODE_USE_BEDROCK（--settings）"]
    # サーバーから取った写しがポリシーの項目を持てば、managed-settings.d の apiKeyHelper は採らない
    _json(user, {})
    _json(w["acc"] / "remote-settings.json", {"env": {"FOO": "1"}})
    _json(iso / "managed-settings.d" / "20-x.json", {"apiKeyHelper": "echo x"})
    assert _overrides(w) == []
    # 写しに無い env の変数はファイルから埋める
    _json(iso / "managed-settings.json", {"env": {"ANTHROPIC_API_KEY": KEY}})
    assert _overrides(w) == ["ANTHROPIC_API_KEY（管理の設定（managed-settings.json））"]


def test_project_env_does_not_carry_the_ignored_variables(tmp_path, iso):
    w = _world(tmp_path)
    _json(w["cwd"] / ".claude" / "settings.json", {"env": {"CLAUDE_CODE_OAUTH_TOKEN": KEY}})
    assert _overrides(w) == []
    _json(w["shared"] / "settings.json", {"env": {"CLAUDE_CODE_OAUTH_TOKEN": KEY}})
    assert _overrides(w) == ["CLAUDE_CODE_OAUTH_TOKEN（利用者の設定）"]


def test_managed_d_files_override_in_name_order(tmp_path, iso):
    w = _world(tmp_path)
    _json(iso / "managed-settings.json", {"env": {"ANTHROPIC_BASE_URL": "https://proxy.example.com"}})
    _json(iso / "managed-settings.d" / "10-a.json", {"env": {"ANTHROPIC_BASE_URL": "https://gw.example.com"}})
    _json(iso / "managed-settings.d" / "20-b.json", {"env": {"ANTHROPIC_BASE_URL": "https://api.anthropic.com"}})
    assert _overrides(w) == []


def test_oidc_federation_profile_overrides(tmp_path, iso):
    w = _world(tmp_path)
    conf = Path.home() / ".config" / "anthropic"
    _json(conf / "configs" / "default.json", {"authentication": {"type": "user_oauth"}})
    assert _overrides(w) == []
    _json(conf / "configs" / "fed.json", {"authentication": {"type": "oidc_federation"}})
    (conf / "active_config").write_text("fed\n")
    assert _overrides(w) == ["oidc_federation（Anthropic のプロファイル）"]
    both = _overrides(w, env={"ANTHROPIC_FEDERATION_RULE_ID": "r", "ANTHROPIC_ORGANIZATION_ID": "o"})
    assert set(both) == {
        "oidc_federation（Anthropic のプロファイル）",
        "ANTHROPIC_FEDERATION_RULE_ID・ANTHROPIC_ORGANIZATION_ID（子の環境）",
    }


@pytest.mark.parametrize(
    "setup, argv, item",
    [
        ("managed_broken", ("claude",), "管理の設定（managed-settings.json）"),
        ("none", ("claude", "--settings"), "--settings"),
        ("none", ("claude", "--setting-sources"), "--setting-sources"),
        ("settings_missing", ("claude", "--settings", "nothing.json"), "--settings"),
    ],
)
def test_unreadable_sources_are_unresolved(tmp_path, iso, setup, argv, item):
    w = _world(tmp_path)
    if setup == "managed_broken":
        (iso / "managed-settings.json").write_text("{broken")
    resolved = ad.effective_env({}, w["acc"], w["cwd"], list(argv), w["shared"] / "settings.json")
    assert resolved.unresolved == [item]
    assert _check(w, argv=argv) == "auth_unresolved"


def test_effective_env_stamps_missing_sources(tmp_path, iso):
    w = _world(tmp_path)
    resolved = ad.effective_env({}, w["acc"], w["cwd"], ["claude"], w["shared"] / "settings.json")
    # 探して無かったファイルも None で持ち、managed-settings.d が無ければ親の stat を持つ
    assert resolved.stamps[str(w["cwd"] / ".claude" / "settings.local.json")] is None
    assert resolved.stamps[str(iso / "managed-settings.json")] is None
    assert resolved.stamps[str(iso)] is not None and str(iso / "managed-settings.d") not in resolved.stamps
    assert resolved.helper is None and resolved.helper_origin is None


def test_effective_env_keeps_the_helper_value_apart(tmp_path, iso):
    w = _world(tmp_path)
    _json(w["shared"] / "settings.json", {"apiKeyHelper": f"echo {KEY}"})
    resolved = ad.effective_env({}, w["acc"], w["cwd"], ["claude"], w["shared"] / "settings.json")
    assert resolved.helper == f"echo {KEY}" and resolved.helper_origin == "利用者の設定"
    assert KEY not in json.dumps(ad.auth_overrides({}, w["acc"], w["cwd"], ["claude"], w["shared"] / "settings.json"), ensure_ascii=False)


# ---------------------------------------------------------------- 値を出さない（3604:12・I5）


@pytest.mark.parametrize("breaks", [_no_cred, _cred_broken, _no_access, _no_refresh, _config_broken, _other_person, _legacy])
def test_3604_12_i5_reasons_carry_no_secret_and_leave_the_shared_credentials(tmp_path, iso, breaks):
    w = _world(tmp_path)
    shared_cred = _stamp(w["shared"] / reg.CRED_FILE)
    breaks(w["acc"])
    got = _check(w, env={"ANTHROPIC_API_KEY": KEY})
    assert isinstance(got, str) and got in ad.REASONS
    text = got + ad.REASONS[got] + json.dumps(_overrides(w, env={"ANTHROPIC_API_KEY": KEY}), ensure_ascii=False)
    assert not any(s in text for s in SECRETS)
    assert _stamp(w["shared"] / reg.CRED_FILE) == shared_cred


def test_i5_reason_texts_carry_no_values():
    for code, text in ad.REASONS.items():
        assert code and text and not any(s in text for s in SECRETS)


# ---------------------------------------------------------------- レビューの指摘（PR 4027）のうち設計の範囲の直し


def test_r1_4_hidden_managed_files_are_not_read(tmp_path, iso):
    w = _world(tmp_path)
    _json(w["shared"] / "settings.json", {"env": {"ANTHROPIC_BASE_URL": "https://gw.example.com"}})
    _json(iso / "managed-settings.d" / ".draft.json", {"env": {"ANTHROPIC_BASE_URL": "https://api.anthropic.com"}})
    assert _overrides(w) == ["ANTHROPIC_BASE_URL（利用者の設定）"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root は権限で列挙を止められない")
def test_r1_5_an_unlistable_managed_dir_is_unresolved(tmp_path, iso):
    w = _world(tmp_path)
    d = iso / "managed-settings.d"
    d.mkdir()
    d.chmod(0o300)
    try:
        assert _check(w) == "auth_unresolved"
    finally:
        d.chmod(0o700)


def test_r1_7_a_relative_anthropic_config_dir_follows_the_child_cwd(tmp_path, iso, monkeypatch):
    w = _world(tmp_path)
    _json(w["cwd"] / "anth" / "configs" / "default.json", {"authentication": {"type": "oidc_federation"}})
    monkeypatch.chdir(tmp_path)
    assert "oidc_federation（Anthropic のプロファイル）" in _overrides(w, env={"ANTHROPIC_CONFIG_DIR": "anth"})


def test_r1_9_resolved_repr_hides_the_env_and_helper(tmp_path, iso):
    w = _world(tmp_path)
    _json(w["shared"] / "settings.json", {"apiKeyHelper": f"echo {KEY}"})
    r = ad.effective_env({"OTHER_SECRET": ACCESS}, w["acc"], w["cwd"], ["claude"], w["shared"] / "settings.json")
    text = repr(r) + repr(ad.Checked(None, r))
    assert KEY not in text and ACCESS not in text


def test_r1_11_a_refusal_carries_the_items_and_stamps(tmp_path, iso):
    w = _world(tmp_path)
    _json(w["shared"] / "settings.json", {"apiKeyHelper": "echo x"})
    got = _check(w)
    assert isinstance(got, ad.Refused) and got == "auth_overridden"
    assert got.items == ["apiKeyHelper（利用者の設定）"] and str(w["shared"] / "settings.json") in got.stamps
    _no_cred(w["acc"])
    early = _check(w)
    assert early == "no_credentials" and str(w["acc"] / reg.CRED_FILE) in early.stamps


def test_r1_12_a_lost_creation_race_reuses_the_shared_items(tmp_path, monkeypatch):
    w = _world(tmp_path)
    real_lexists = os.path.lexists
    monkeypatch.setattr(ad.os.path, "lexists", lambda p: False if Path(p).parent == w["shared"] else real_lexists(p))
    (w["shared"] / "projects").mkdir()
    _json(w["shared"] / "settings.json", {"model": "x"})
    ad._ensure_shared(w["shared"])
    assert json.loads((w["shared"] / "settings.json").read_text()) == {"model": "x"}


def test_r2_9_each_source_is_stat_once(tmp_path, iso, monkeypatch):
    w = _world(tmp_path)
    path = _json(w["cwd"] / ".claude" / "settings.json", {})
    calls = []
    real = os.stat
    monkeypatch.setattr(ad.os, "stat", lambda p, *a, **k: (calls.append(str(p)), real(p, *a, **k))[1])
    ad._layer(path, "x", {}, [])
    assert calls == [str(path)]


# ---------------------------------------------------------------- 2 回目の cross-review（PR 4027）の直し


def test_relink_removes_the_temporary_names_an_interrupted_relink_left(tmp_path):
    w = _world(tmp_path)
    p = w["acc"] / "settings.json"
    p.symlink_to(tmp_path / "elsewhere.json")
    # 前の付け替えが置き換えの前に止まり、別の pid の一時の名前が残った
    left = w["acc"] / "settings.json.99999999.link"
    left.symlink_to(w["shared"] / "settings.json")
    ad.link_shared(w["shared"], w["acc"])
    assert Path(os.readlink(p)) == w["shared"] / "settings.json"
    assert not list(w["acc"].glob("*.link"))


def test_relink_removes_its_temporary_name_on_failure(tmp_path, monkeypatch):
    w = _world(tmp_path)
    (w["acc"] / "settings.json").symlink_to(tmp_path / "elsewhere.json")

    def boom(*a, **k):
        raise OSError("replace failed")

    monkeypatch.setattr(ad.os, "replace", boom)
    with pytest.raises(OSError):
        ad.link_shared(w["shared"], w["acc"])
    assert not list(w["acc"].glob("*.link"))


@pytest.mark.parametrize(
    "argv",
    [
        ("claude", "--settings", "extra.json", "--", "--settings={}"),
        ("claude", "--settings", "extra.json", "--append-system-prompt", "--settings={}"),
    ],
)
def test_cr2_r1_3_words_that_are_not_options_do_not_cancel_the_settings_flag(tmp_path, iso, argv):
    w = _world(tmp_path)
    _json(w["cwd"] / "extra.json", {"env": {"ANTHROPIC_API_KEY": KEY}})
    assert _overrides(w, argv=argv) == ["ANTHROPIC_API_KEY（--settings）"]


@pytest.mark.parametrize("content", [b"\xff\xfe", b"../x", b"a\x00b"])
def test_cr2_r1_10_an_undecodable_or_unsafe_profile_name_is_unresolved(tmp_path, iso, content):
    w = _world(tmp_path)
    conf = Path.home() / ".config" / "anthropic"
    conf.mkdir(parents=True, exist_ok=True)
    (conf / "active_config").write_bytes(content)
    resolved = ad.effective_env({}, w["acc"], w["cwd"], ["claude"], w["shared"] / "settings.json")
    assert resolved.unresolved == [ad.PROFILE_LABEL] and resolved.profile is None
    assert _check(w) == "auth_unresolved"


def test_cr2_r2_2_a_nul_in_the_anthropic_config_dir_is_unresolved(tmp_path, iso):
    w = _world(tmp_path)
    _json(w["shared"] / "settings.json", {"env": {"ANTHROPIC_CONFIG_DIR": "a\u0000b"}})
    got = _check(w)
    assert got == "auth_unresolved" and "Anthropic のプロファイル" in got.items
    inline = _check(w, argv=("claude", "--settings", json.dumps({"env": {"ANTHROPIC_CONFIG_DIR": "x\u0000y"}})))
    assert inline == "auth_unresolved" and not any("\0" in i for i in inline.items)


# ---------------------------------------------------------------- 指定のキーを定義する層（#4000 の決定 11）


def test_4000_11_the_strongest_layer_of_a_named_key_is_the_user_settings(tmp_path, iso):
    w = _world(tmp_path)
    _json(w["shared"] / "settings.json", {"awsCredentialExport": "echo x"})
    extra = ad.Extra(keys=("awsCredentialExport", "gcpAuthRefresh"))
    resolved = ad.effective_env({}, w["acc"], w["cwd"], ["claude"], w["shared"] / "settings.json", extra)
    assert resolved.key_origin == {"awsCredentialExport": "利用者の設定"}


def test_4000_11_without_the_keys_the_origin_table_is_empty(tmp_path, iso):
    w = _world(tmp_path)
    _json(w["shared"] / "settings.json", {"awsCredentialExport": "echo x"})
    resolved = ad.effective_env({}, w["acc"], w["cwd"], ["claude"], w["shared"] / "settings.json")
    assert resolved.key_origin == {}


def test_4000_11_the_copy_of_the_managed_settings_wins_over_the_managed_directory(tmp_path, iso):
    w = _world(tmp_path)
    (iso / "managed-settings.d").mkdir()
    _json(iso / "managed-settings.d" / "a.json", {"awsAuthRefresh": "echo a"})
    _json(w["acc"] / ad.REMOTE_SETTINGS, {"awsAuthRefresh": "echo b"})
    extra = ad.Extra(keys=("awsAuthRefresh",))
    resolved = ad.effective_env({}, w["acc"], w["cwd"], ["claude"], w["shared"] / "settings.json", extra)
    assert resolved.key_origin == {"awsAuthRefresh": f"管理の設定（{ad.REMOTE_SETTINGS}）"}


# ---------------------------------------------------------------- 資格情報の保存先（#5138 の Task 7。5138:12・5138:16、I1・I5・I19）


class _FakeKeychain:
    """`security` の代わりに、項目を (アカウント名, サービス名) の主キーで持つ。`exists` はサービス名だけで引く。"""

    def __init__(self) -> None:
        self.items: dict[tuple[str, str], str] = {}
        self.fail: Optional[str] = None
        self.calls: list[str] = []

    def _key(self, config_dir, environ) -> tuple[str, str]:
        return keychain.account_name(environ), keychain.service_name(config_dir)

    def read(self, config_dir, environ, seconds):
        self.calls.append("read")
        if self.fail:
            return keychain.Result(self.fail)
        got = self.items.get(self._key(config_dir, environ))
        return keychain.Result("ok", value=got) if got is not None else keychain.Result("not_found", code=44)

    def write(self, config_dir, environ, payload, seconds):
        self.calls.append("write")
        if self.fail:
            return keychain.Result(self.fail)
        self.items[self._key(config_dir, environ)] = payload
        return keychain.Result("ok")

    def delete(self, config_dir, environ, seconds):
        self.calls.append("delete")
        if self.fail:
            return keychain.Result(self.fail)
        self.items.pop(self._key(config_dir, environ), None)
        return keychain.Result("ok")

    def exists(self, config_dir, environ, seconds):
        self.calls.append("exists")
        if self.fail:
            return keychain.Result(self.fail)
        service = keychain.service_name(config_dir)
        return keychain.Result("ok") if any(s == service for _, s in self.items) else keychain.Result("not_found", code=44)


@pytest.fixture
def mac(monkeypatch):
    """macOS の保存先（Keychain）へ切り替え、`security` を偽の Keychain に差し替える。"""
    fake = _FakeKeychain()
    monkeypatch.setattr(af, "keeps_in_keychain", lambda: True)
    for fn in ("read", "write", "delete", "exists"):
        monkeypatch.setattr(af.keychain, fn, getattr(fake, fn))
    return fake


def _env(w: dict, **extra: str) -> dict[str, str]:
    return {"CLAUDE_CONFIG_DIR": str(w["shared"]), "USER": "alice", **extra}


def _target(w: dict, name: str = "work1", pending: bool = False, **extra: str) -> af.Target:
    return af.Target(w["store"], name, _env(w, **extra), pending)


def _local_of(w: dict) -> ad.Local:
    got = ad.check_local(w["store"], w["acc"], w["shared_file"])
    assert not isinstance(got, str), got
    return got


def _pending_config(w: dict, name: str = "work2") -> Path:
    d = reg.child_config_dir(w["store"], name, pending=True)
    d.mkdir(parents=True)
    return d


def test_5138_child_config_dir_is_the_same_string_for_a_relative_store(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    store = Path("rel") / "accounts"
    assert reg.child_config_dir(store, "work1") == tmp_path / "rel" / "accounts" / "work1"
    assert reg.child_config_dir(store, "work1", pending=True) == tmp_path / "rel" / "accounts" / ".pending-work1" / "config"
    assert reg.pending_dir(store, "work1") == store / ".pending-work1"
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    assert reg.child_config_dir(Path("link"), "work1") == tmp_path / "link" / "work1"  # symlink を解かない


def test_5138_keeps_in_keychain_only_on_macos(monkeypatch):
    monkeypatch.setattr(af.sys, "platform", "darwin")
    assert af.keeps_in_keychain()
    monkeypatch.setattr(af.sys, "platform", "linux")
    assert not af.keeps_in_keychain()


def test_5138_check_target_passes_registered_and_pending_account_dirs(tmp_path):
    w = _world(tmp_path)
    _pending_config(w)
    assert af.check_target(_target(w)) is None
    assert af.check_target(_target(w, "work2", pending=True)) is None


def test_5138_check_target_passes_the_same_account_from_inside_its_child(tmp_path):
    w = _world(tmp_path)
    inside = {"CLAUDE_CONFIG_DIR": str(reg.child_config_dir(w["store"], "work1")), "NDF_SHARED_CONFIG_DIR": str(w["shared"])}
    assert af.check_target(af.Target(w["store"], "work1", {**inside, "USER": "alice"})) is None


@pytest.mark.parametrize("how", ["symlink", "outside", "pending_symlink", "pending_config_symlink"])
def test_5138_check_target_refuses_a_dir_that_is_not_the_accounts_own(tmp_path, how):
    w = _world(tmp_path)
    other = tmp_path / "elsewhere"
    other.mkdir()
    if how == "symlink":
        (w["store"] / "work2").symlink_to(other)
        target = _target(w, "work2")
    elif how == "outside":
        target = af.Target(w["store"] / "nested" / "..", "work1", _env(w))
        (w["store"] / "nested").symlink_to(other)  # `nested/..` の実パスは保存先の外
    elif how == "pending_symlink":
        (other / "config").mkdir()
        reg.pending_dir(w["store"], "work2").symlink_to(other)
        target = _target(w, "work2", pending=True)
    else:
        reg.pending_dir(w["store"], "work2").mkdir()
        (reg.pending_dir(w["store"], "work2") / "config").symlink_to(other)
        target = _target(w, "work2", pending=True)
    assert af.check_target(target) == "not_account_local"


@pytest.mark.parametrize("spelling", ["plain", "slash", "dot", "symlink"])
def test_5138_check_target_refuses_the_shared_config_dir_in_any_spelling(tmp_path, spelling):
    w = _world(tmp_path)
    acc = str(reg.child_config_dir(w["store"], "work1"))
    shared = {"plain": acc, "slash": acc + "/", "dot": str(w["store"]) + "/./work1", "symlink": str(tmp_path / "alias")}[spelling]
    if spelling == "symlink":
        (tmp_path / "alias").symlink_to(w["acc"])  # 名前は違うが実パスが同じ
    assert af.check_target(af.Target(w["store"], "work1", {"CLAUDE_CONFIG_DIR": shared, "USER": "alice"})) == "not_account_local"
    inside = {"CLAUDE_CONFIG_DIR": acc, "NDF_SHARED_CONFIG_DIR": shared}
    assert af.check_target(af.Target(w["store"], "work1", inside)) == "not_account_local"


@pytest.mark.parametrize("source", ["parent", "ndf_shared", "metered"])
def test_5138_check_target_refuses_a_shared_securestorage_dir_naming_the_account(tmp_path, source, monkeypatch):
    w = _world(tmp_path)
    acc = str(reg.child_config_dir(w["store"], "work1"))
    environ = _env(w)
    if source == "parent":
        environ["CLAUDE_SECURESTORAGE_CONFIG_DIR"] = acc
    elif source == "ndf_shared":
        environ.update({"NDF_SHARED_SECURESTORAGE_CONFIG_DIR": acc, "CLAUDE_SECURESTORAGE_CONFIG_DIR": "/other"})
    else:
        decl = reg.MeteredDecl("p", {"CLAUDE_SECURESTORAGE_CONFIG_DIR": acc}, {}, "")
        monkeypatch.setattr(af.reg, "load_metered", lambda store: (decl, None))
    assert af.check_target(af.Target(w["store"], "work1", environ)) == "not_account_local"


def test_5138_check_target_still_checks_other_names_when_the_metered_settings_are_unreadable(tmp_path, monkeypatch):
    w = _world(tmp_path)
    acc = str(reg.child_config_dir(w["store"], "work1"))
    monkeypatch.setattr(af.reg, "load_metered", lambda store: (None, "壊れている"))
    assert af.check_target(_target(w)) is None
    assert af.check_target(_target(w, CLAUDE_SECURESTORAGE_CONFIG_DIR=acc)) == "not_account_local"


def test_5138_read_auth_on_macos_reads_only_the_item_and_sees_the_pair(tmp_path, mac):
    w = _world(tmp_path)
    t = _target(w)
    assert af.item_write(t, {"claudeAiOauth": {"accessToken": "k-a", "refreshToken": "k-r"}, "x": 1}).kind == "ok"
    body, seen = af.read_auth(_local_of(w), t)
    assert body["claudeAiOauth"]["accessToken"] == "k-a"  # 設定ディレクトリの認証ファイル（ACCESS）は読まない
    assert seen == af.pair_hash("k-a", "k-r")


@pytest.mark.parametrize("payload", [None, "{broken", "[1]"])
def test_5138_read_auth_on_macos_without_a_usable_item_is_no_credentials(tmp_path, mac, payload):
    w = _world(tmp_path)
    t = _target(w)
    if payload is not None:
        mac.items[(keychain.account_name(t.environ), keychain.service_name(t.config_dir))] = payload
    assert af.read_auth(_local_of(w), t) == "no_credentials"


@pytest.mark.parametrize("kind", ["locked", "denied", "timeout", "unavailable", "failed"])
def test_5138_read_auth_on_macos_that_cannot_read_the_item_is_keychain_unavailable(tmp_path, mac, kind):
    w = _world(tmp_path)
    mac.fail = kind
    assert af.read_auth(_local_of(w), _target(w)) == "keychain_unavailable"


def test_5138_read_auth_on_macos_refuses_a_shared_target_without_running_security(tmp_path, mac):
    w = _world(tmp_path)
    t = af.Target(w["store"], "work1", {"CLAUDE_CONFIG_DIR": str(w["acc"]), "USER": "alice"})
    assert af.read_auth(_local_of(w), t) == "not_account_local"
    assert not af.replace_auth(_local_of(w), t, "x", {}, {})
    assert mac.calls == []


def test_5138_replace_auth_on_macos_swaps_only_the_oauth_when_the_pair_is_unchanged(tmp_path, mac):
    w = _world(tmp_path)
    t, local = _target(w), _local_of(w)
    af.item_write(t, {"claudeAiOauth": {"accessToken": "k-a", "refreshToken": "k-r"}, "x": 1})
    body, seen = af.read_auth(local, t)
    af.item_write(t, {"claudeAiOauth": {"accessToken": "k-a", "refreshToken": "k-r"}, "x": 2, "y": 3})  # ほかの欄は後から書かれた
    assert af.replace_auth(local, t, seen, {"accessToken": "n-a", "refreshToken": "n-r"}, body)
    got, _ = af.read_auth(local, t)
    assert got == {"claudeAiOauth": {"accessToken": "n-a", "refreshToken": "n-r"}, "x": 2, "y": 3}
    assert json.loads((w["acc"] / reg.CRED_FILE).read_text())["claudeAiOauth"]["accessToken"] == ACCESS  # ファイルは触らない


def test_5138_replace_auth_on_macos_keeps_a_pair_written_after_the_read(tmp_path, mac):
    w = _world(tmp_path)
    t, local = _target(w), _local_of(w)
    af.item_write(t, {"claudeAiOauth": {"accessToken": "k-a", "refreshToken": "k-r"}})
    body, seen = af.read_auth(local, t)
    af.item_write(t, {"claudeAiOauth": {"accessToken": "u-a", "refreshToken": "u-r"}})  # 読んだ後に claude が更新した
    assert not af.replace_auth(local, t, seen, {"accessToken": "n-a", "refreshToken": "n-r"}, body)
    assert af.read_auth(local, t)[0]["claudeAiOauth"]["accessToken"] == "u-a"
    mac.fail = "locked"
    assert not af.replace_auth(local, t, seen, {"accessToken": "n-a", "refreshToken": "n-r"}, body)


def test_5138_apply_pending_on_macos_writes_the_pending_refresh_to_the_item(tmp_path, mac):
    w = _world(tmp_path)
    t = _target(w)
    af.item_write(t, {"claudeAiOauth": {"accessToken": "k-a", "refreshToken": "k-r"}})
    ad.write_pending(_local_of(w), "g1", ("k-a", "k-r"), {"accessToken": "n-a", "refreshToken": "n-r"})
    assert af.apply_pending("g1", _local_of(w), t) == "written"
    assert af.read_auth(_local_of(w), t)[0]["claudeAiOauth"]["accessToken"] == "n-a"
    assert not (w["acc"] / reg.PENDING_FILE).exists()


def test_5138_12_a_second_account_does_not_overwrite_the_first_accounts_item(tmp_path, mac):
    w = _world(tmp_path)
    _world(tmp_path, "work2")
    first, second = _target(w), _target(w, "work2")
    af.item_write(first, {"claudeAiOauth": {"accessToken": "one-a", "refreshToken": "one-r"}})
    assert af.item_absent(second).kind == "ok"
    af.item_write(second, {"claudeAiOauth": {"accessToken": "two-a", "refreshToken": "two-r"}})
    assert json.loads(af.item_read(first).value)["claudeAiOauth"]["accessToken"] == "one-a"
    body, _ = af.read_auth(_local_of(w), first)
    assert body["claudeAiOauth"]["accessToken"] == "one-a"


def test_5138_item_delete_removes_only_the_items_own_account_name(tmp_path, mac):
    w = _world(tmp_path)
    t = _target(w)
    other = af.Target(w["store"], "work1", {**t.environ, "USER": "bob"})
    af.item_write(t, {"a": 1})
    af.item_write(other, {"b": 2})
    assert af.item_delete(t).kind == "ok"
    assert af.item_read(t).kind == "not_found" and af.item_read(other).kind == "ok"
    assert af.item_delete(t).kind == "ok"  # 項目が無い削除も ok


def test_5138_19_item_absent_refuses_an_item_of_the_same_service_under_another_user(tmp_path, mac):
    w = _world(tmp_path)
    _pending_config(w)
    t = _target(w, "work2", pending=True)
    assert af.item_absent(t).kind == "ok"
    af.item_write(af.Target(w["store"], "work2", {**t.environ, "USER": "bob"}, True), {"a": 1})
    assert af.item_absent(t) == "refused"
    mac.fail = "locked"
    assert af.item_absent(t).kind == "locked"


def test_5138_item_functions_refuse_a_shared_target_without_touching_the_item(tmp_path, mac):
    w = _world(tmp_path)
    t = af.Target(w["store"], "work1", {"CLAUDE_CONFIG_DIR": str(w["acc"]), "USER": "alice"})
    assert af.item_write(t, {"a": 1}) == "not_account_local"
    assert af.item_delete(t) == "not_account_local"
    assert af.item_read(t) == "not_account_local"
    assert af.item_absent(t) == "not_account_local"
    assert mac.calls == []


def test_5138_16_read_auth_on_linux_reads_the_file_and_never_runs_security(tmp_path, monkeypatch):
    w = _world(tmp_path)
    monkeypatch.setattr(af, "keeps_in_keychain", lambda: False)
    monkeypatch.setattr(af.keychain, "_run", lambda *a: pytest.fail("Linux で security を打った"))
    body, seen = af.read_auth(_local_of(w), _target(w))
    assert body["claudeAiOauth"]["accessToken"] == ACCESS and isinstance(seen, os.stat_result)
