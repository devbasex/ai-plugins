"""API キーの復帰先と設定の変更の検出（U11b。#3604 #3864 の決定 12）。

- 登録簿の API キー（`key:<名前>`）を、従量の接続の後の復帰先にする（使い方が `off` でないキーだけ）。キーは子の環境へ入れず、
  `--settings` の `apiKeyHelper`（`api-key-helper <名前> --generation <世代>`）で渡す
- helper は登録簿の世代が起動のときと同じで、使い方が `off` でないときだけキーを出す
- 動いているキーの子で、登録簿のキーの削除・登録し直し・`off` は止めてよい時点を待って止め、接続先・資格情報・helper の
  変更は検出した見回りで止める（別冊の「設定の変更でキーの子を止める範囲」）
値はすべて偽の値で、実のキー・アカウント・ネットワークを使わない。
"""

from __future__ import annotations

import errno
import io
import json
import os
import shlex

import pytest

from types import SimpleNamespace

from ndf.domains.relay import (
    account_choice,
    account_decide,
    account_dir,
    cli,
    key_helper,
    launch_inputs,
    launch_target,
    procinfo,
    session_env,
    wrapper,
)
from ndf.domains.relay import cli_account, wrapper_guard, wrapper_stop
from ndf.domains.relay import account_registry as reg
from relay_children import LIMIT_LINE, FakeChild, Spawner, clock_ticks, make_settings, register

KEY_MAIN = "sk-ant-api03-fake-key-main-not-real"
KEY_NEW = "sk-ant-api03-fake-key-new-not-real"
KEY_TWO = "sk-ant-api03-fake-key-two-not-real"
GATEWAY = "https://gateway.example.com"


@pytest.fixture(autouse=True)
def cli_version(monkeypatch):
    """起動する Claude Code のバージョン（`cli_floor` の記録）。偽のバージョンで、実の CLI を打たない。"""
    monkeypatch.setattr(account_choice, "claude_version", lambda env, cwd, exe_of=None: "2.1.330")


def put_book(store, use="near-limit", keys=None):
    """API キーの登録簿を書く。`keys` は名前 → (キーの値, 世代)。"""
    keys = {"key-main": (KEY_MAIN, "gen-1")} if keys is None else keys
    store.mkdir(parents=True, exist_ok=True)
    rows = {n: {"key": k, "account": "work1", "added_at": "2026-11-22T00:00:00Z", "generation": g} for n, (k, g) in keys.items()}
    reg.write(reg.book_path(store), {"version": 1, "use": use, "keys": rows})


def _user_settings(tmp_path, data) -> None:
    path = tmp_path / "claude" / "settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def _settings_of(argv: list[str]) -> dict:
    raw = argv[argv.index("--settings") + 1]
    return json.loads(raw if raw.lstrip().startswith("{") else open(raw, encoding="utf-8").read())


def _child(tmp_path, name="key-main", **extra):
    s = make_settings(tmp_path)
    environ = {**s.environ, **extra}
    return s, environ, session_env.child_env(environ, s.state_dir, f"key:{name}", decided=True)


# ---------------------------------------------------------------- 登録簿（recovery_keys・key_generation・key_value）


def test_d12_recovery_keys_lists_the_keys_by_name_unless_the_use_is_off(tmp_path):
    put_book(tmp_path, keys={"zeta": (KEY_TWO, "g-z"), "alpha": (KEY_MAIN, "g-a")})
    assert reg.recovery_keys(tmp_path) == ["alpha", "zeta"]
    put_book(tmp_path, use="off", keys={"alpha": (KEY_MAIN, "g-a")})
    assert reg.recovery_keys(tmp_path) == []


def test_d12_recovery_keys_is_empty_without_or_with_a_broken_book(tmp_path):
    assert reg.recovery_keys(tmp_path) == []
    reg.book_path(tmp_path).write_text('{"keys": []}', encoding="utf-8")
    assert reg.recovery_keys(tmp_path) == []


def test_d12_key_value_gives_the_key_only_for_the_same_generation(tmp_path):
    put_book(tmp_path)
    assert reg.row_generation(reg.recovery_book(tmp_path)["key-main"]) == "gen-1"
    assert reg.key_value(tmp_path, "key-main", "gen-1") == KEY_MAIN
    put_book(tmp_path, keys={"key-main": (KEY_NEW, "gen-2")})  # 同じ名前を登録し直した
    with pytest.raises(reg.AccountError) as old:
        reg.key_value(tmp_path, "key-main", "gen-1")
    assert KEY_MAIN not in str(old.value) and KEY_NEW not in str(old.value)
    with pytest.raises(reg.AccountError):
        reg.key_value(tmp_path, "nothing", "gen-2")
    put_book(tmp_path, use="off", keys={"key-main": (KEY_NEW, "gen-2")})
    with pytest.raises(reg.AccountError):
        reg.key_value(tmp_path, "key-main", "gen-2")


# ---------------------------------------------------------------- build・verify・fallbacks・target_env


def test_d12_build_gives_the_key_through_the_helper_with_the_generation(tmp_path):
    store = register(tmp_path)
    put_book(store)
    s, _, env = _child(tmp_path)
    got = account_choice.build(env, "key:key-main", store, s.state_dir, tmp_path, ["claude"])
    assert not isinstance(got, str), got
    child, argv = got
    data = _settings_of(argv)
    want = shlex.join([account_choice.NDF_EXE, "relay", "account", "api-key-helper", "key-main", "--generation", "gen-1"])
    assert data["apiKeyHelper"] == want and data["hooks"]["ConfigChange"]
    assert child["NDF_CLAUDE_ACCOUNT"] == "key:key-main" and "ANTHROPIC_API_KEY" not in child
    assert KEY_MAIN not in json.dumps(argv) and KEY_MAIN not in json.dumps(child)


def test_d12_fallbacks_puts_the_api_keys_after_the_metered_connection(tmp_path):
    store = register(tmp_path)
    put_book(store, keys={"k2": (KEY_TWO, "g2"), "k1": (KEY_MAIN, "g1")})
    s, environ, _ = _child(tmp_path, NDF_SUPERVISE_CLAUDE_FALLBACK="CLAUDE_CODE_USE_BEDROCK=1 AWS_REGION=us-east-1")
    metered = account_choice.metered_decl(store, environ)
    probes = account_choice.fallbacks(account_choice.read_before(store), environ, metered, tmp_path, ["claude"], frozenset())
    assert [(p.name, p.reason) for p in probes] == [(reg.METERED, None), ("key:k1", None), ("key:k2", None)]
    assert str(reg.book_path(store)) in probes[1].stamps
    tried = account_choice.fallbacks(account_choice.read_before(store), environ, metered, tmp_path, ["claude"], frozenset({"key:k1"}))
    assert [p.name for p in tried] == [reg.METERED, "key:k2"]


def test_d12_fallbacks_has_no_api_key_while_the_use_is_off(tmp_path):
    store = register(tmp_path)
    put_book(store, use="off")
    _, environ, _ = _child(tmp_path)
    assert account_choice.fallbacks(account_choice.read_before(store), environ, None, tmp_path, ["claude"], frozenset()) == []


@pytest.mark.parametrize(
    "extra, code",
    [
        ({"ANTHROPIC_BASE_URL": GATEWAY}, "key_overridden"),
        ({"ANTHROPIC_BASE_URL": "https://api.anthropic.com/"}, None),
        ({"ANTHROPIC_CUSTOM_HEADERS": "X-Fake: secret-header-value"}, "key_overridden"),
        ({"ANTHROPIC_BASE_URL": "/"}, "key_overridden"),
        ({"ANTHROPIC_BASE_URL": "///"}, "key_overridden"),
    ],
    ids=["gateway", "default-url", "headers", "slash-only", "slashes-only"],
)
def test_d12_a_registry_key_goes_only_to_the_default_endpoint(tmp_path, extra, code):
    store = register(tmp_path)
    put_book(store)
    _, environ, _ = _child(tmp_path, **extra)
    (probe,) = account_choice.fallbacks(account_choice.read_before(store), environ, None, tmp_path, ["claude"], frozenset())
    assert probe.name == "key:key-main" and probe.reason == code
    assert "secret-header-value" not in str(probe.reason)


@pytest.mark.parametrize("settings", [{"env": {"ANTHROPIC_AUTH_TOKEN": "fake-token"}}, {"env": {"CLAUDE_CODE_USE_BEDROCK": "1"}}])
def test_d12_settings_that_bring_other_credentials_refuse_the_registry_key(tmp_path, settings):
    store = register(tmp_path)
    put_book(store)
    _user_settings(tmp_path, settings)
    _, environ, _ = _child(tmp_path)
    (probe,) = account_choice.fallbacks(account_choice.read_before(store), environ, None, tmp_path, ["claude"], frozenset())
    assert probe.reason == "key_overridden"


def test_d12_target_env_refuses_a_missing_or_off_key(tmp_path):
    store = register(tmp_path)
    s, _, env = _child(tmp_path)
    assert (
        account_choice.target_env(env, "key:key-main", store, s.state_dir, account_choice.LaunchArgs(tmp_path, ["claude"])) == "key_missing"
    )
    put_book(store, use="off")
    assert account_choice.target_env(env, "key:key-main", store, s.state_dir, account_choice.LaunchArgs(tmp_path, ["claude"])) == "key_off"


def _launched(tmp_path, monkeypatch):
    store = register(tmp_path)
    put_book(store)
    s, _, env = _child(tmp_path)
    d = tmp_path / "relay"
    d.mkdir(mode=0o700)
    os.chmod(d, 0o700)
    rec = key_helper.create(d)
    got = account_choice.key_target(env, store, s.state_dir, account_choice.LaunchArgs(tmp_path, ["claude"]), (rec.path, rec.helper_id))
    assert isinstance(got, account_choice.Built), got
    assert got.generation == "gen-1" and got.pin_file is not None and got.pin_file.is_file()
    for k, v in got.env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.chdir(tmp_path)
    return store, rec, ["--pin", str(got.pin_file), "--record", str(rec.path), "--id", rec.helper_id]


# ---------------------------------------------------------------- api-key-helper <名前> --generation <世代>


def test_d12_the_registry_helper_gives_only_the_key_of_its_generation(tmp_path, monkeypatch, capsys):
    store, rec, tail = _launched(tmp_path, monkeypatch)
    assert cli.main(["account", "api-key-helper", "key-main", "--generation", "gen-1", *tail]) == 0
    assert capsys.readouterr().out == KEY_MAIN
    put_book(store, keys={"key-main": (KEY_NEW, "gen-2")})  # 動いている間に同じ名前を登録し直した
    assert cli.main(["account", "api-key-helper", "key-main", "--generation", "gen-1", *tail]) == 1
    out = capsys.readouterr()
    assert out.out == "" and KEY_NEW not in out.err and KEY_MAIN not in out.err
    assert json.loads(rec.path.read_text().splitlines()[-1])["out"] is False


def test_d12_the_registry_helper_gives_nothing_after_off(tmp_path, monkeypatch, capsys):
    store, _, tail = _launched(tmp_path, monkeypatch)
    put_book(store, use="off")
    assert cli.main(["account", "api-key-helper", "key-main", "--generation", "gen-1", *tail]) == 1
    assert capsys.readouterr().out == ""


def test_d12_the_registry_helper_needs_the_generation(tmp_path, monkeypatch, capsys):
    _, _, tail = _launched(tmp_path, monkeypatch)
    assert cli.main(["account", "api-key-helper", "key-main", *tail]) == 1
    assert capsys.readouterr().out == ""


def test_r1_1_a_key_removed_while_the_helper_waits_leaves_an_out_false_row(tmp_path, monkeypatch, capsys):
    # 使い方・世代・値は錠の中の 1 回の読み取りで照らす。消されたキーでは例外で抜けず、`out: false` の行を残す
    store, rec, tail = _launched(tmp_path, monkeypatch)
    put_book(store, keys={})
    assert cli.main(["account", "api-key-helper", "key-main", "--generation", "gen-1", *tail]) == 1
    assert capsys.readouterr().out == ""
    assert json.loads(rec.path.read_text().splitlines()[-1])["out"] is False


def test_r1_1_the_helper_reads_the_key_inside_the_record_lock(tmp_path, monkeypatch, capsys):
    _, rec, tail = _launched(tmp_path, monkeypatch)
    real, seen = key_helper.pay, []

    def pay(path, helper_id, key, clock, pinned=None):
        seen.append(callable(key))
        return real(path, helper_id, key, clock, pinned=pinned)

    monkeypatch.setattr(key_helper, "pay", pay)
    assert cli.main(["account", "api-key-helper", "key-main", "--generation", "gen-1", *tail]) == 0
    assert capsys.readouterr().out == KEY_MAIN and seen == [True]


def test_r1_5_off_after_the_choice_is_caught_before_the_old_child_stops(tmp_path):
    store = register(tmp_path)
    put_book(store)
    s, environ, _ = _child(tmp_path)
    reader = launch_inputs.Reader(store, s.state_dir, environ, tmp_path, ["claude"])
    assert "key:key-main" in reader.read(0.0, True).fallbacks()
    assert reader.recheck_fallback("key:key-main") is None
    put_book(store, use="off")
    assert reader.recheck_fallback("key:key-main") == "key_missing"
    assert "key:key-main" not in reader.inputs.fallbacks()


@pytest.mark.parametrize("use", ["sometimes", 1, True, ""])
def test_r2_2_an_unknown_use_gives_no_recovery_key(tmp_path, monkeypatch, capsys, use):
    # 使い方は always・near-limit だけを許す。手編集の誤った値では候補にも払い出しにも出さず、動いている子は止める時点を待つ
    store = register(tmp_path)
    put_book(store, use=use)
    assert reg.recovery_keys(store) == []
    s, environ, child = _child(tmp_path)
    assert account_choice.fallbacks(account_choice.read_before(store), environ, None, tmp_path, ["claude"], frozenset()) == []
    wait, _, _ = account_choice.drift("key:key-main", child, ["claude"], tmp_path, store, account_choice.Started("gen-1", None))
    assert wait == "key_off"
    with pytest.raises(reg.AccountError):
        reg.key_value(store, "key-main", "gen-1")


def test_r2_1_a_claude_link_moved_to_another_file_is_judged_again(tmp_path, monkeypatch):
    # 関所の働くバージョンかは `claude` の指す実行ファイルで決まる。リンクの付け替え（旧ファイルは残る）と未検出からの変化で判定し直す
    from ndf.adapters import cli_floor
    from ndf.adapters.claude import CLAUDE

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    versions = {}
    for name, version in (("claude-old", "2.1.294"), ("claude-new", "2.1.330")):
        exe = bin_dir / name
        exe.write_text("#!/bin/sh\n", encoding="utf-8")
        exe.chmod(0o755)
        versions[str(exe.resolve())] = version
    monkeypatch.setattr(
        account_choice,
        "claude_version",
        lambda env, cwd, exe_of=None: versions.get((exe_of() if exe_of else cli_floor.resolve(CLAUDE, env, cwd)) or ""),
    )
    store = register(tmp_path)
    put_book(store)
    s, environ, _ = _child(tmp_path, PATH=str(bin_dir))
    reader = launch_inputs.Reader(store, s.state_dir, environ, tmp_path, ["claude"])
    assert "key:key-main" not in reader.read(0.0, True).fallbacks()  # 未検出
    link = bin_dir / "claude"
    link.symlink_to(bin_dir / "claude-new")
    assert reader.recheck_fallback("key:key-main") is None
    link.unlink()
    link.symlink_to(bin_dir / "claude-old")
    assert reader.recheck_fallback("key:key-main") == "key_gate"
    link.unlink()
    link.symlink_to(bin_dir / "claude-new")
    assert reader.recheck_fallback("key:key-main") is None


def _versions_by_exe(monkeypatch, tmp_path):
    """`claude-old`（関所が働かない）と `claude-new` を別のディレクトリに置き、実パスでバージョンを返す偽の `claude_version`。"""
    from ndf.adapters import cli_floor
    from ndf.adapters.claude import CLAUDE

    dirs, versions = {}, {}
    for name, version in (("old", "2.1.294"), ("new", "2.1.330")):
        d = tmp_path / f"bin-{name}"
        d.mkdir()
        exe = d / "claude"
        exe.write_text("#!/bin/sh\n", encoding="utf-8")
        exe.chmod(0o755)
        dirs[name], versions[str(exe.resolve())] = d, version
    monkeypatch.setattr(
        account_choice,
        "claude_version",
        lambda env, cwd, exe_of=None: versions.get((exe_of() if exe_of else cli_floor.resolve(CLAUDE, env, cwd)) or ""),
    )
    return dirs


def test_r3_1_claude_is_looked_up_only_when_a_candidate_depends_on_the_gate(tmp_path, monkeypatch):
    # キーの子の候補が無ければ `PATH` を探さない。キーの候補があれば 1 回の判定で 1 回だけ探し、キャッシュが効けば探し直さない
    from ndf.adapters import cli_floor

    calls = []
    real = cli_floor.resolve
    monkeypatch.setattr(cli_floor, "resolve", lambda *a, **k: calls.append(a) or real(*a, **k))
    store = register(tmp_path)
    s, environ, _ = _child(tmp_path)
    reader = launch_inputs.Reader(store, s.state_dir, environ, tmp_path, ["claude"])
    reader.read(0.0, True)
    reader.read(1.0, True)
    assert reader.recheck_fallback("key:key-main") == "key_missing"
    assert calls == []
    put_book(store)
    assert "key:key-main" in reader.read(2.0, True).fallbacks()
    assert len(calls) == 1


def test_r3_2_the_fallback_is_judged_with_the_child_path(tmp_path, monkeypatch):
    # 候補選定と止める直前の確かめは、実際の子と同じく起動先の NDF にそろえた `PATH` で `claude` を解決する
    dirs = _versions_by_exe(monkeypatch, tmp_path)
    store = register(tmp_path)
    put_book(store)
    s, environ, _ = _child(tmp_path, PATH=str(dirs["new"]))
    root = tmp_path / "ndf-root"
    monkeypatch.setattr(
        session_env, "with_launched_ndf", lambda env, keep: {**env, "PATH": str(dirs["old"])} if keep == root else dict(env)
    )
    reader = launch_inputs.Reader(store, s.state_dir, environ, tmp_path, ["claude"])
    assert "key:key-main" in reader.read(0.0, True).fallbacks()
    reader.launched_root = root
    assert reader.recheck_fallback("key:key-main") == "key_gate"
    assert "key:key-main" not in reader.read(1.0, True).fallbacks()


def test_r4_6_a_cache_hit_without_a_key_candidate_does_not_rebuild_the_child_path(tmp_path, monkeypatch):
    # 関所に依る候補が無いキャッシュの当たりでは、`PATH` の各要素のリンクをたどる環境の整形（with_launched_ndf）も打たない
    calls = []
    real = session_env.with_launched_ndf
    monkeypatch.setattr(session_env, "with_launched_ndf", lambda env, keep: calls.append(keep) or real(env, keep))
    store = register(tmp_path)
    s, environ, _ = _child(tmp_path)
    reader = launch_inputs.Reader(store, s.state_dir, environ, tmp_path, ["claude"])
    reader.launched_root = tmp_path / "ndf-root"
    reader.read(0.0, True)
    first = len(calls)
    reader.read(1.0, True)
    assert reader.recheck_fallback("key:key-main") == "key_missing"
    assert len(calls) == first


@pytest.mark.parametrize("value", [None, "", 123], ids=["missing", "empty", "not-a-string"])
def test_r4_5_a_row_without_a_usable_key_is_not_a_candidate(tmp_path, value):
    # 世代が有効でもキーの値が使えない行は、払い出しと同じ検証で候補から外す（旧子を止める前に外れる）
    store = register(tmp_path)
    put_book(store)
    book = reg.read_book(store)
    if value is None:
        del book["keys"]["key-main"]["key"]
    else:
        book["keys"]["key-main"]["key"] = value
    reg.write(reg.book_path(store), book)
    s, environ, child = _child(tmp_path)
    probes = account_choice.fallbacks(account_choice.read_before(store), environ, None, tmp_path, ["claude"], frozenset())
    assert [(p.name, p.reason) for p in probes] == [("key:key-main", "key_missing")]
    assert (
        account_choice.target_env(child, "key:key-main", store, s.state_dir, account_choice.LaunchArgs(tmp_path, ["claude"]))
        == "key_missing"
    )
    reader = launch_inputs.Reader(store, s.state_dir, environ, tmp_path, ["claude"])
    assert "key:key-main" not in reader.read(0.0, True).fallbacks()
    with pytest.raises(reg.AccountError):
        reg.key_value(store, "key-main", "gen-1")


def test_r4_4_a_reregistered_key_stays_in_the_order_behind_another_first(tmp_path):
    # 同じ名前の登録し直しで止めたキーの子は、別の候補が先頭に立っても新しい世代のその名前を起動順に残す（先頭の用意が落ちても続ける）
    g = wrapper_guard.GuardSteps()
    pick = account_decide.Pick("switch", "key:k2", "", ("key:k2",))
    sec = SimpleNamespace(account="key:k1", limit_at=None, target=None, auth_at=None, rekeyed=True)
    assert g._names(sec, pick, "revoked") == ["key:k2", "key:k1"]
    sec.rekeyed = False
    assert g._names(sec, pick, "revoked") == ["key:k2"]


def test_r5_2_a_metered_key_declaration_with_its_own_path_is_judged_with_that_path(tmp_path, monkeypatch):
    # 従量の API キーの設定が `PATH` を重ねれば、候補選定も止める直前の確かめもその `PATH` の `claude` で関所のバージョンを読む
    dirs = _versions_by_exe(monkeypatch, tmp_path)
    decl_dir = tmp_path / "bin-decl"
    decl_dir.mkdir()
    link = decl_dir / "claude"
    link.symlink_to(dirs["old"] / "claude")
    store = register(tmp_path)
    decl = f"ANTHROPIC_API_KEY={KEY_MAIN} PATH={decl_dir}"
    s, environ, _ = _child(tmp_path, PATH=str(dirs["new"]), NDF_SUPERVISE_CLAUDE_FALLBACK=decl)
    reader = launch_inputs.Reader(store, s.state_dir, environ, tmp_path, ["claude"])
    assert reg.METERED not in reader.read(0.0, True).fallbacks()
    assert reader.recheck_fallback(reg.METERED) == "key_gate"
    link.unlink()
    link.symlink_to(dirs["new"] / "claude")
    assert reader.recheck_fallback(reg.METERED) is None
    assert reg.METERED in reader.read(1.0, True).fallbacks()


def test_r5_3_a_key_value_removed_while_the_child_runs_is_a_removed_key(tmp_path):
    # 世代を残したまま値だけが消えた行は、払い出しと同じ検証で消されたキー（止めてよい時点を待つ当たり）として扱う
    store = register(tmp_path)
    put_book(store)
    book = reg.read_book(store)
    del book["keys"]["key-main"]["key"]
    reg.write(reg.book_path(store), book)
    _, _, child = _child(tmp_path)
    wait, _, _ = account_choice.drift("key:key-main", child, ["claude"], tmp_path, store, account_choice.Started("gen-1", None))
    assert wait == "key_removed"


def test_r6_1_a_base_path_changed_to_the_metered_path_judges_the_keys_again(tmp_path, monkeypatch):
    # 子の基本の `PATH` が従量の接続の設定の `PATH` と同じ値に変わっても、登録簿のキーの前の関所の判定を使い回さない
    dirs = _versions_by_exe(monkeypatch, tmp_path)
    store = register(tmp_path)
    put_book(store)
    decl = f"ANTHROPIC_API_KEY={KEY_MAIN} PATH={dirs['new']}"
    s, environ, _ = _child(tmp_path, PATH=str(dirs["old"]), NDF_SUPERVISE_CLAUDE_FALLBACK=decl)
    root = tmp_path / "ndf-root"
    monkeypatch.setattr(
        session_env, "with_launched_ndf", lambda env, keep: {**env, "PATH": str(dirs["new"])} if keep == root else dict(env)
    )
    reader = launch_inputs.Reader(store, s.state_dir, environ, tmp_path, ["claude"])
    assert reader.read(0.0, True).fallbacks() == [reg.METERED]
    reader.launched_root = root
    assert reader.recheck_fallback("key:key-main") is None


def test_r6_3_the_watch_reads_the_version_checked_at_launch(tmp_path, monkeypatch):
    # 動いているキーの子の見回りは起動のときに確かめたバージョンを使い、`claude` の更新や削除だけで関所の当たりにしない
    store = register(tmp_path)
    put_book(store)
    s, _, child = _child(tmp_path)
    built = account_choice.target_env(child, "key:key-main", store, s.state_dir, account_choice.LaunchArgs(tmp_path, ["claude"]))
    monkeypatch.setattr(account_choice, "claude_version", lambda env, cwd, exe_of=None: None)
    started = account_choice.Started("gen-1", built.resolved.helper, "2.1.330")
    assert account_choice.drift("key:key-main", built.env, built.argv, tmp_path, store, started)[:2] == (None, None)
    unknown = started._replace(version=None)
    assert account_choice.drift("key:key-main", built.env, built.argv, tmp_path, store, unknown)[1] == "key_gate"


def test_r6_2_a_metered_target_without_claude_on_its_path_moves_to_the_next(tmp_path):
    # 従量の接続の設定の `PATH` に claude が無くても、復帰全体を打ち切らずに次の候補（登録簿のキー）を試す
    store = register(tmp_path)
    put_book(store)
    environ = {**make_settings(tmp_path).environ, "NDF_SUPERVISE_CLAUDE_FALLBACK": "CLAUDE_CODE_USE_BEDROCK=1 AWS_REGION=us-east-1"}
    s = make_settings(tmp_path, environ=environ)
    missed = []

    class Missing(Spawner):
        def __call__(self, argv, env, cwd, pass_fds=()):
            if env.get("NDF_CLAUDE_ACCOUNT") == reg.METERED:
                missed.append(1)
                raise launch_target.NotFound(errno.ENOENT, "子の PATH に claude が無い")
            return super().__call__(argv, env, cwd, pass_fds)

    spawn = Missing([FakeChild([], 0)])
    w = wrapper.Wrapper(s, spawn=spawn, clock=clock_ticks(), out=io.BytesIO())
    w._initial = lambda now: wrapper.Choice((reg.METERED, "key:key-main"))
    try:
        w.run("最初の 1 行")
    finally:
        for c in spawn.made + spawn.children:
            c.close()
    assert missed == [1] and [e["NDF_CLAUDE_ACCOUNT"] for _, e in spawn.calls] == ["key:key-main"]


def test_r1_7_the_sweep_reads_proc_only_when_a_leftover_can_go(tmp_path, monkeypatch):
    d = tmp_path / "settings"
    d.mkdir()
    reads = []
    monkeypatch.setattr(procinfo, "sweep_cmdlines", lambda: reads.append(1) or procinfo.Sweep([], None))
    account_choice._sweep(d)
    mine = d / f"{os.getpid()}-{reg.proc_start(os.getpid()):.2f}-{'0' * 16}{account_choice.PIN_SUFFIX}"
    mine.write_text("{}", encoding="utf-8")
    account_choice._sweep(d)
    assert reads == [] and mine.exists()
    gone = d / f"999999999-1.00-{'1' * 16}{account_choice.PIN_SUFFIX}"
    gone.write_text("{}", encoding="utf-8")
    account_choice._sweep(d)
    assert reads == [1] and not gone.exists() and mine.exists()


def _sweep_sees(monkeypatch, cmdlines, since=None, shut=True):
    """掃除が見る起動引数の一覧と、外した別の UID のプロセスの最も遅い開始時刻（macOS の `blind_since`）。`shut` は `settings` を別の UID が辿れないか。"""
    monkeypatch.setattr(procinfo, "sweep_cmdlines", lambda: cmdlines if cmdlines is None else procinfo.Sweep(cmdlines, since))
    monkeypatch.setattr(procinfo, "shuts_out_others", lambda fd: shut)


def _leftover(d, start, pin=False, digit="1"):
    """終わった作り手（pid 999999999）が `start` に始まって残したファイル。"""
    path = d / f"999999999-{start:.2f}-{digit * 16}{account_choice.PIN_SUFFIX if pin else '.json'}"
    path.write_text("{}", encoding="utf-8")
    return path


def test_5138_the_sweep_keeps_a_temp_file_a_live_process_names_and_removes_the_rest(tmp_path, monkeypatch):
    # 受け入れ条件 14（#5138）: 終わったプロセスの一時ファイルは消え、動いているプロセスが参照するものは残る
    d = tmp_path / "settings"
    d.mkdir()
    used, ended = _leftover(d, 1.0, digit="1"), _leftover(d, 1.0, digit="2")
    _sweep_sees(monkeypatch, [["claude", "--settings", str(used)]])
    account_choice._sweep(d)
    assert used.exists() and not ended.exists()


@pytest.mark.parametrize("pin", [False, True])
def test_5138_the_sweep_keeps_only_the_candidate_made_before_an_unreadable_process_of_another_uid(tmp_path, monkeypatch, pin):
    # 受け入れ条件 14（#5138）: 外した別の UID のプロセスが A の作り手より後・B の作り手より前に始まったなら、A だけ残り B は消える。
    # 合成の一時ファイルが無く固定用のファイルだけでも同じ。更新時刻を新しくしても変わらない
    d = tmp_path / "settings"
    d.mkdir()
    a, b = _leftover(d, 50.0, pin, "1"), _leftover(d, 100.0, pin, "2")
    os.utime(a, (4_000_000_000, 4_000_000_000))
    _sweep_sees(monkeypatch, [], since=75.0)
    account_choice._sweep(d)
    assert a.exists() and not b.exists()


def test_5138_the_sweep_keeps_a_candidate_whose_maker_started_when_the_unreadable_process_did(tmp_path, monkeypatch):
    d = tmp_path / "settings"
    d.mkdir()
    same = _leftover(d, 75.0)
    _sweep_sees(monkeypatch, [], since=75.0)
    account_choice._sweep(d)
    assert same.exists()


@pytest.mark.parametrize("cmdlines, since, shut", [(None, None, True), ([], 10.0, False)])
def test_5138_the_sweep_removes_nothing_when_it_cannot_rule_out_a_reader(tmp_path, monkeypatch, cmdlines, since, shut):
    # 一覧を作れないとき、別の UID のプロセスを外したのに settings を別の UID が辿れないと確かめられないときは、何も消さない
    d = tmp_path / "settings"
    d.mkdir()
    left = [_leftover(d, 100.0, digit="1"), _leftover(d, 100.0, pin=True, digit="2")]
    _sweep_sees(monkeypatch, cmdlines, since=since, shut=shut)
    account_choice._sweep(d)
    assert all(p.exists() for p in left)


def test_5138_the_sweep_on_linux_does_not_check_who_can_reach_settings(tmp_path, monkeypatch):
    # 受け入れ条件 16（#5138）: 外したプロセスが無ければ（Linux は常に無い）、辿れるかを確かめずに今までどおり消す
    d = tmp_path / "settings"
    d.mkdir()
    gone = _leftover(d, 100.0)
    _sweep_sees(monkeypatch, [], shut=False)
    account_choice._sweep(d)
    assert not gone.exists()


def test_5138_key_target_writes_nothing_where_another_uid_could_read_it(tmp_path, monkeypatch):
    # macOS で settings を別の UID が辿れないと確かめられなければ、一時ファイルも固定用のファイルも書かずに key_record で止める
    store = register(tmp_path)
    put_book(store)
    s, _, env = _child(tmp_path)
    monkeypatch.setattr(procinfo, "shuts_out_others", lambda fd: False)
    got = account_choice.key_target(env, store, s.state_dir, account_choice.LaunchArgs(tmp_path, ["claude"]), None)
    assert got == "key_record"
    assert list(account_choice.settings_path(s.state_dir).iterdir()) == []


def test_5138_the_sweep_cleans_a_linked_settings_directory_like_before(tmp_path, monkeypatch):
    """r7-7: 一時ファイルはリンク先に作られるので、掃除も同じリンク先で行う（Linux の今までの振る舞い）。"""
    target = tmp_path / "linked"
    target.mkdir()
    gone = target / f"999999999-1.00-{'1' * 16}.json"
    gone.write_text("{}", encoding="utf-8")
    other = target / "notes.json"
    other.write_text("{}", encoding="utf-8")
    d = tmp_path / "settings"
    d.symlink_to(target, target_is_directory=True)
    _sweep_sees(monkeypatch, [])
    account_choice._sweep(d)
    assert not gone.exists() and other.exists()


def test_5138_the_sweep_deletes_only_in_the_directory_it_listed(tmp_path, monkeypatch):
    """r7-1: 列挙の後に保存先が別のディレクトリへ差し替わっても、差し替え先の同じ名前のファイルは消さない。"""
    d = tmp_path / "settings"
    d.mkdir()
    name = f"999999999-1.00-{'1' * 16}.json"
    (d / name).write_text("{}", encoding="utf-8")
    moved = tmp_path / "moved"

    def swap():
        d.rename(moved)
        d.mkdir()
        (d / name).write_text("利用者のファイル", encoding="utf-8")
        return procinfo.Sweep([], None)

    monkeypatch.setattr(procinfo, "sweep_cmdlines", swap)
    account_choice._sweep(d)
    assert (d / name).exists() and not (moved / name).exists()


def test_5138_the_sweep_keeps_a_file_a_live_process_names_through_another_path(tmp_path, monkeypatch):
    """r1-2: 同じディレクトリを実パスで参照する子の一時ファイル・固定用のファイルを、リンク経由の settings の掃除で消さない。"""
    target = tmp_path / "linked"
    target.mkdir()
    d = tmp_path / "settings"
    d.symlink_to(target, target_is_directory=True)
    temp, pin = _leftover(target, 1.0, digit="1"), _leftover(target, 1.0, pin=True, digit="2")
    inline = f'{{"apiKeyHelper": "ndf relay api-key-helper --pin {pin}"}}'
    _sweep_sees(monkeypatch, [["claude", "--settings", str(temp)], ["claude", "--settings", inline]])
    account_choice._sweep(d)
    assert temp.exists() and pin.exists()


def test_5138_the_sweep_leaves_a_file_it_cannot_delete_and_goes_on(tmp_path, monkeypatch):
    """r1-4: 削除拒否の ACL などで消せない候補は残し、ほかの候補の掃除を続ける。"""
    d = tmp_path / "settings"
    d.mkdir()
    stuck, gone = _leftover(d, 1.0, digit="1"), _leftover(d, 1.0, digit="2")
    _sweep_sees(monkeypatch, [])
    real = os.unlink

    def refuse(name, *, dir_fd=None):
        if name == stuck.name:
            raise PermissionError(errno.EPERM, "削除拒否の ACL")
        real(name, dir_fd=dir_fd)

    monkeypatch.setattr(os, "unlink", refuse)
    account_choice._sweep(d)
    monkeypatch.undo()
    assert stuck.exists() and not gone.exists()


def _key_src(tmp_path):
    """合成の一時ファイルを書かせる元の `--settings` のファイル。"""
    src = tmp_path / "mine.json"
    src.write_text(json.dumps({"model": "x"}), encoding="utf-8")
    return ["claude", "--settings", str(src)]


def test_5138_key_target_fails_when_the_path_it_hands_no_longer_points_at_what_it_wrote(tmp_path, monkeypatch):
    """r1-1・r2-1: 確かめた後に settings が差し替わったら、差し替え先へ書かず、子へ渡すパスが書いたファイルを指さないので起動しない。"""
    store = register(tmp_path)
    put_book(store)
    s, _, env = _child(tmp_path)
    d, moved = account_choice.settings_path(s.state_dir), tmp_path / "moved"

    def swap(fd):
        d.rename(moved)
        d.mkdir()
        return True

    monkeypatch.setattr(procinfo, "shuts_out_others", swap)
    got = account_choice.key_target(env, store, s.state_dir, account_choice.LaunchArgs(tmp_path, _key_src(tmp_path)), None)
    assert got == "key_record"
    assert list(d.iterdir()) == [] and list(moved.iterdir()) == []


def _linked_key(tmp_path):
    """settings を `linked` へのリンクにして起動の用意をした `Built` と、リンクのパス。"""
    store = register(tmp_path)
    put_book(store)
    s, _, env = _child(tmp_path)
    target = tmp_path / "linked"
    target.mkdir(mode=0o700)
    d = account_choice.settings_path(s.state_dir)
    d.parent.mkdir(parents=True, exist_ok=True)
    d.symlink_to(target, target_is_directory=True)
    got = account_choice.key_target(env, store, s.state_dir, account_choice.LaunchArgs(tmp_path, _key_src(tmp_path)), None)
    assert isinstance(got, account_choice.Built), got
    return got, d, target


def test_5138_key_target_hands_paths_that_do_not_go_through_the_settings_link(tmp_path):
    """r2-2: 子へ渡すパスと後始末のパスはリンク先の実パスで、起動の後に settings のリンクを切り替えても作ったファイルを消す。"""
    got, d, target = _linked_key(tmp_path)
    assert got.settings_file.parent == target and got.pin_file.parent == target
    assert got.argv[got.argv.index("--settings") + 1] == str(got.settings_file)
    other = tmp_path / "other"
    other.mkdir(mode=0o700)
    d.unlink()
    d.symlink_to(other, target_is_directory=True)
    (other / got.pin_file.name).write_text("利用者のファイル", encoding="utf-8")
    (target / got.pin_file.name.replace(".json", ".ok")).write_text(_mark_of(got), encoding="utf-8")
    assert account_choice.in_place(got.settings_file, got.pin_file, got.owned)
    account_choice.drop_made(got.owned)
    assert list(target.iterdir()) == [] and (other / got.pin_file.name).exists()


def _mark_of(got):
    """helper が作る払い出しのマークの本文（固定用ファイルの識別子）。"""
    st = os.stat(got.pin_file, follow_symlinks=False)
    return key_helper.mark_text((st.st_dev, st.st_ino))


def test_5138_cleanup_keeps_a_mark_the_helper_did_not_make(tmp_path):
    """r4-3: 本文が自分の固定用ファイルの識別子でない .pin.ok（利用者が置いた同名のファイル）は後始末で消さない。"""
    got, _, target = _linked_key(tmp_path)
    mark = target / got.pin_file.name.replace(".json", ".ok")
    mark.write_text("利用者のファイル", encoding="utf-8")
    account_choice.drop_made(got.owned)
    assert [p.name for p in target.iterdir()] == [mark.name]


@pytest.mark.parametrize("which", ["settings_file", "pin_file"])
def test_5138_cleanup_keeps_a_file_that_replaced_the_one_it_made(tmp_path, which):
    """r5-4: 作ったファイルを消して同じ名前に置き直したファイルは、同じ inode を使い回していても後始末で消さない。"""
    got, _, target = _linked_key(tmp_path)
    path = getattr(got, which)
    path.unlink()
    path.write_text("利用者のファイル", encoding="utf-8")
    account_choice.drop_made(got.owned)
    assert path.read_text(encoding="utf-8") == "利用者のファイル"
    assert [p.name for p in target.iterdir()] == [path.name]


def test_5138_cleanup_does_not_move_what_it_has_not_confirmed(tmp_path):
    """r5-2・r5-5: 後始末は、作ったと確かめていないもの（同じ名前のディレクトリ）を元のパスから動かさず、退避の名前も残さない。"""
    got, _, target = _linked_key(tmp_path)
    got.pin_file.unlink()
    got.pin_file.mkdir()
    account_choice.drop_made(got.owned)
    assert got.pin_file.is_dir() and [p.name for p in target.iterdir()] == [got.pin_file.name]


def test_5138_the_helper_does_not_overwrite_a_mark_it_did_not_make(tmp_path):
    """r5-1: 払い出しのマークは排他的に作り、本文が同じ固定用ファイルの識別子でない既存のファイルは書き換えずにキーを出さない。"""
    got, _, target = _linked_key(tmp_path)
    mark = target / got.pin_file.name.replace(".json", ".ok")
    mark.write_text("利用者のファイル", encoding="utf-8")
    assert not cli_account._mark_payout(got.pin_file)
    assert mark.read_text(encoding="utf-8") == "利用者のファイル"
    mark.unlink()
    assert cli_account._mark_payout(got.pin_file) and cli_account._mark_payout(got.pin_file)  # 同じ起動の再払い出しは使い回す
    assert mark.read_text(encoding="utf-8") == _mark_of(got)


def test_5138_the_wrapper_does_not_launch_when_the_files_are_no_longer_in_place(tmp_path, monkeypatch):
    """r4-1: ラッパーも起動の直前に一時ファイルと固定用ファイルを照らし、差し替わっていれば key_record で起動しない。"""
    monkeypatch.setattr(account_choice, "in_place", lambda settings_file, pin_file, owned: pin_file is None)
    ended, spawn, _, _ = _run(tmp_path, [FakeChild([], 0)], wrapper.Choice(("key:key-main",), fixed=True))
    assert spawn.calls == [] and ended.cause == "account_unavailable"


def test_5138_cleanup_does_not_touch_a_namesake_after_the_directory_moved(tmp_path):
    """r3-3・r4-4: 起動の用意の後に作ったディレクトリを移し、同じパスに同名のファイルを置くと、起動の直前の確かめは通らない。
    後始末は、移した先の作ったファイルを回収し、同じパスの同名のファイルには触れない。"""
    got, _, target = _linked_key(tmp_path)
    moved = tmp_path / "moved"
    target.rename(moved)
    target.mkdir()
    for p in (got.settings_file, got.pin_file):
        p.write_text("利用者のファイル", encoding="utf-8")
    assert not account_choice.in_place(got.settings_file, got.pin_file, got.owned)
    assert account_choice.reverify(got, tmp_path) == "key_record"
    account_choice.drop_made(got.owned)
    assert got.settings_file.exists() and got.pin_file.exists() and list(moved.iterdir()) == []
    account_choice.drop_made(got.owned)  # 何度呼んでもよい


def test_5138_write_new_removes_what_it_made_when_writing_fails(tmp_path, monkeypatch):
    """r3-5: 作った後に書けなければ、作ったファイル（元の --settings の秘密を写しうるもの）を残さない。

    作ったファイルの記述子は閉じずに `Owned` へ渡すので、`_write_new` の中でクローズが失敗する経路は無い（閉じるのは `drop_made`）。
    """
    dfd = os.open(tmp_path, os.O_RDONLY | os.O_DIRECTORY)

    def failing(fd, data):
        raise OSError(errno.ENOSPC, "書き込みの失敗")

    try:
        monkeypatch.setattr(os, "write", failing)
        with pytest.raises(OSError):
            account_choice._write_new(dfd, "made.json", "{}")
        monkeypatch.undo()
        assert not (tmp_path / "made.json").exists()
    finally:
        monkeypatch.undo()
        os.close(dfd)


def test_5138_key_target_does_not_delete_a_file_it_did_not_create(tmp_path, monkeypatch):
    """r2-3: 同じ名前のファイルが既にあって一時ファイルを作れなければ、起動せず、既にあったファイルを消さない。"""
    store = register(tmp_path)
    put_book(store)
    s, _, env = _child(tmp_path)
    monkeypatch.setattr(account_choice.secrets, "token_hex", lambda n: "0" * (2 * n))
    d = account_choice.settings_path(s.state_dir)
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    there = d / f"{os.getpid()}-{reg.proc_start(os.getpid()):.2f}-{'0' * 16}.json"
    there.write_text("利用者のファイル", encoding="utf-8")
    got = account_choice.key_target(env, store, s.state_dir, account_choice.LaunchArgs(tmp_path, _key_src(tmp_path)), None)
    assert got == "key_record" and there.read_text(encoding="utf-8") == "利用者のファイル"


@pytest.mark.parametrize("tail", [".bak", "+backup", "~"])
def test_5138_the_sweep_does_not_count_a_longer_name_as_a_reference(tmp_path, monkeypatch, tail):
    """r4-5・r5-6: 候補の名前の後ろに続きのある別の名前（`<名前>.bak`・`<名前>+backup`）を起動引数が使っていても、候補への参照としない。"""
    d = tmp_path / "settings"
    d.mkdir()
    temp = _leftover(d, 1.0)
    _sweep_sees(monkeypatch, [["claude", "--settings", f"/backup/{temp.name}{tail}"]])
    account_choice._sweep(d)
    assert not temp.exists()


def test_5138_the_sweep_removes_a_mark_left_without_its_pin(tmp_path, monkeypatch):
    """r3-4: 固定用のファイルが無く払い出しのマーク（.pin.ok）だけが残っていれば、マークを消す。"""
    d = tmp_path / "settings"
    d.mkdir()
    mark = d / f"999999999-1.00-{'1' * 16}{account_choice.PIN_OK_SUFFIX}"
    mark.write_text("", encoding="utf-8")
    _sweep_sees(monkeypatch, [["claude", "--settings", "{}"]])
    account_choice._sweep(d)
    assert not mark.exists()


def test_5138_the_sweep_keeps_a_candidate_whose_name_is_on_a_command_line(tmp_path, monkeypatch):
    """r3-1・r3-2: 名前が起動引数に載っていれば、どのパスの表記でも（リンク・別の名前空間）残す。"""
    d = tmp_path / "settings"
    d.mkdir()
    real = tmp_path / "mine.json"
    real.write_text("{}", encoding="utf-8")
    link = d / f"999999999-1.00-{'1' * 16}.json"
    link.symlink_to(real)
    unused = _leftover(d, 1.0, digit="2")
    _sweep_sees(monkeypatch, [["claude", "--settings", f"/elsewhere/{link.name}"]])
    account_choice._sweep(d)
    assert link.is_symlink() and not unused.exists()


# ---------------------------------------------------------------- ラッパー


class KeyChild(FakeChild):
    """見回りの回（isalive を呼ばれた回数）で `script[回](wrapper)` を打つ偽のキーの子。止めたときの `end_now` を残す。"""

    def __init__(self, script, outputs=(b"working\r\n",)):
        super().__init__(list(outputs), None)
        self.script, self.polls, self.w = dict(script), 0, None
        self.events: list = []
        self.stopped_with: list = []

    def isalive(self):
        if self.alive:
            self.polls += 1
            act = self.script.get(self.polls)
            if act is not None:
                act(self.w)
        return super().isalive()

    def terminate(self, force=False):
        self.events.append("stop")
        self.stopped_with.append(self.w.section.end_now)
        return super().terminate(force)


def _run(tmp_path, children, initial, environ=None, book=True, names=(), args=None):
    store = register(tmp_path, *names)
    if book:
        put_book(store)
    more = {} if args is None else {"args": args}
    s = make_settings(tmp_path, environ={**make_settings(tmp_path).environ, **(environ or {})}, **more)
    spawn = Spawner(children)
    out = io.BytesIO()
    w = wrapper.Wrapper(s, spawn=spawn, clock=clock_ticks(), out=out)
    w._initial = lambda now: initial
    for c in children:
        if isinstance(c, KeyChild):
            c.w = w
    drift = w._drift

    def spy(sec):
        drift(sec)
        first = children[0]
        if sec.must_end and isinstance(first, KeyChild) and "hit" not in first.events:
            first.events.append("hit")

    w._drift = spy
    try:
        ended = w.run("最初の 1 行")
    finally:
        for c in spawn.made + spawn.children:
            c.close()
    return ended, spawn, w, out.getvalue().decode("utf-8", errors="replace")


def _helper_words(argv):
    return shlex.split(_settings_of(argv)["apiKeyHelper"])


def test_d12_a_limit_without_any_other_target_resumes_on_the_api_key(tmp_path):
    # 登録済みアカウントがすべて上限で従量の接続が無く、使い方が near-limit のキーがあれば、そのキーで同じ会話を続ける
    ended, spawn, w, _ = _run(tmp_path, [FakeChild([LIMIT_LINE], None), FakeChild([], 0)], wrapper.Choice(("work1",)), names=("work1",))
    (one, _), (two, env2) = spawn.calls
    assert env2["NDF_CLAUDE_ACCOUNT"] == "key:key-main" and "ANTHROPIC_API_KEY" not in env2
    assert two[two.index("--resume") + 1] == one[2]
    words = _helper_words(two)
    assert words[3:7] == ["api-key-helper", "key-main", "--generation", "gen-1"] and "--record" in words
    assert KEY_MAIN not in json.dumps(two) and KEY_MAIN not in json.dumps(env2)


def test_d12_off_while_the_key_child_runs_waits_for_the_end_point(tmp_path):
    # `off` は止めてよい時点か relay.end-wait まで待つ（end_now を立てない）。替え先が無ければ account_unavailable
    def off(w):
        put_book(w.store, use="off")

    first = KeyChild({3: off})
    ended, spawn, w, out = _run(tmp_path, [first], wrapper.Choice(("key:key-main",), fixed=True))
    assert ended.cause == "account_unavailable" and len(spawn.calls) == 1
    assert first.stopped_with == [False]
    assert w.section.end_cause == "drift" and "key:key-main" not in w.tried
    assert json.loads((w.dir / "wrapper.json").read_text())["state"] != "stalled"


@pytest.mark.parametrize(
    "settings",
    [{"env": {"ANTHROPIC_BASE_URL": GATEWAY}}, {"env": {"CLAUDE_CODE_USE_BEDROCK": "1"}}, {"env": {"ANTHROPIC_AUTH_TOKEN": "fake-token"}}],
    ids=["base-url", "provider", "auth-token"],
)
def test_d12_an_endpoint_or_credential_change_stops_the_key_child_in_the_same_tick(tmp_path, settings):
    def change(w):
        _user_settings(tmp_path, settings)

    first = KeyChild({3: change})
    ended, spawn, w, out = _run(tmp_path, [first], wrapper.Choice(("key:key-main",), fixed=True))
    assert ended.cause == "account_unavailable" and len(spawn.calls) == 1
    assert first.stopped_with == [True]
    after = first.events[first.events.index("hit") + 1 :]
    assert after[:1] == ["stop"]
    assert "key:key-main" not in w.tried and GATEWAY not in out and "fake-token" not in out


def test_d12_a_reregistered_key_stops_and_resumes_on_its_new_generation(tmp_path):
    # 同じ名前の登録し直しは止めてよい時点を待って止め、新しい世代のその名前を替え先の候補に残す
    def rekey(w):
        put_book(w.store, keys={"key-main": (KEY_NEW, "gen-2")})

    first = KeyChild({3: rekey})
    ended, spawn, w, _ = _run(tmp_path, [first, FakeChild([], 0)], wrapper.Choice(("key:key-main",), fixed=True))
    assert first.stopped_with == [False]
    (one, _), (two, env2) = spawn.calls
    assert env2["NDF_CLAUDE_ACCOUNT"] == "key:key-main" and two[two.index("--resume") + 1] == one[one.index("--session-id") + 1]
    assert _helper_words(two)[5:7] == ["--generation", "gen-2"]


@pytest.mark.parametrize("replaced", ["https://gw-b.example.com", ""], ids=["replaced", "emptied"])
def test_d12_a_metered_key_child_stops_when_its_declared_endpoint_is_replaced(tmp_path, replaced):
    decl = f"ANTHROPIC_API_KEY={KEY_MAIN} ANTHROPIC_BASE_URL=https://gw-a.example.com"

    def change(w):
        _user_settings(tmp_path, {"env": {"ANTHROPIC_BASE_URL": replaced}})

    first = KeyChild({3: change})
    ended, spawn, w, out = _run(
        tmp_path, [first], wrapper.Choice((reg.METERED,), fixed=True), environ={"NDF_SUPERVISE_CLAUDE_FALLBACK": decl}, book=False
    )
    assert ended.cause == "account_unavailable" and first.stopped_with == [True]
    assert first.events[first.events.index("hit") + 1 :][:1] == ["stop"]
    assert wrapper_stop.DRIFT_LINE.split("（")[0] in out and "gw-b" not in out


def _managed(data, dropin=False):
    """管理の設定（`managed-settings.json` か `managed-settings.d` の 1 ファイル）を書く（conftest が一時の場所へ向けてある）。"""
    path = account_dir.MANAGED_DIR / "90-fake.json" if dropin else account_dir.MANAGED_FILES[0]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


@pytest.mark.parametrize(
    "data, dropin",
    [
        ({"apiKeyHelper": "/bin/echo fake"}, False),
        ({"env": {"ANTHROPIC_BASE_URL": GATEWAY}}, False),
        ({"apiKeyHelper": "/bin/echo fake"}, True),
    ],
    ids=["managed-helper", "managed-base-url", "dropin-helper"],
)
@pytest.mark.parametrize("target", ["key:key-main", reg.METERED])
def test_d12_a_managed_settings_change_stops_the_key_child_in_the_same_tick(tmp_path, data, dropin, target):
    # 別冊の「設定の変更でキーの子を止める範囲」の 2 行目: 管理の設定が helper より上に別の apiKeyHelper を置く・接続先を足すと、
    # 検出した見回りで止める（config-gate は管理の設定を拒めないので、見回りの検出が受け持つ）
    def change(w):
        _managed(data, dropin)

    first = KeyChild({3: change})
    environ = {"NDF_SUPERVISE_CLAUDE_FALLBACK": f"ANTHROPIC_API_KEY={KEY_MAIN}"} if target == reg.METERED else None
    ended, spawn, w, out = _run(tmp_path, [first], wrapper.Choice((target,), fixed=True), environ=environ)
    assert ended.cause == "account_unavailable" and first.stopped_with == [True]
    assert first.events[first.events.index("hit") + 1 :][:1] == ["stop"]
    assert GATEWAY not in out and "/bin/echo" not in out


def test_r4_3_a_helper_replaced_in_the_settings_file_stops_the_key_child(tmp_path):
    # ファイルで渡した `--settings` の apiKeyHelper だけを置き換えても、起動のときの helper と比べて検出した見回りで止める
    src = tmp_path / "my-settings.json"
    src.write_text(json.dumps({"model": "x"}), encoding="utf-8")

    def swap(w):
        path = w.section.target.settings_file
        data = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**data, "apiKeyHelper": "/bin/echo fake"}), encoding="utf-8")

    first = KeyChild({3: swap})
    ended, spawn, w, out = _run(tmp_path, [first], wrapper.Choice(("key:key-main",), fixed=True), args=("--settings", str(src)))
    ((one, _),) = spawn.calls
    assert one[one.index("--settings") + 1] != str(src)  # 合成の一時ファイルで渡した
    assert ended.cause == "account_unavailable" and first.stopped_with == [True]
    assert first.events[first.events.index("hit") + 1 :][:1] == ["stop"]
    assert "/bin/echo" not in out
