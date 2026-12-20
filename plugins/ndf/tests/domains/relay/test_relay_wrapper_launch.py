"""ラッパーの候補を試す起動・指定の読み直し・書き戻し・知らせ（U8。#3604 #3864）。

設計書の「テスト設計」の 3604:1・3604:3・3604:7・3604:8・3604:9・3864:8・3864:11 の行と、詳細設計書の「ラッパー」の
「単体テストの観点」の `_start`・`_launch_target`・`_initial`・`_on_switch`・`account` の行・`_settle`・
`_tell_at_start` と、「共有の替え先」の `build`・`verify`・`target_env` の従量の接続の行を縛る。
値はすべて偽の値で、実のアカウントを使わない。
"""

from __future__ import annotations

import io
import json
import os
import time

import pytest
from ndf.contracts import causes
from ndf.domains.hooks import outbox
from ndf.domains.relay import (
    account_choice,
    account_dir,
    account_effective,
    accounts,
    again,
    cli,
    launch_inputs,
    launch_target,
    session_env,
    wrapper,
    wrapper_again,
)
from ndf.domains.relay import account_registry as reg
from ndf.domains.relay.account_decide import Usage
from relay_children import FakeChild, Spawner, clock_ticks, make_settings, put_usage, put_usages, register, rows_of


def _run(tmp_path, children, prepare=None, markers=None, spawner=Spawner, **changes):
    s = make_settings(tmp_path, **changes)
    spawn = spawner(children, markers)
    out = io.BytesIO()
    w = wrapper.Wrapper(s, spawn=spawn, clock=clock_ticks(), out=out)
    if prepare:
        prepare(s.state_dir)
    try:
        ended = w.run("最初の 1 行")
    finally:
        for c in spawn.made + spawn.children:
            c.close()
    return ended, spawn, w, out.getvalue().decode()


def _envs(spawn) -> list:
    return [env.get("NDF_CLAUDE_ACCOUNT") for _, env in spawn.calls]


def _two(markers=True):
    return [FakeChild([b"working\r\n"], None), FakeChild([], 0)], ({0: "/goal 次"} if markers else None)


def test_3604_1_pinned_account_runs_in_its_config_dir_through_the_gate(tmp_path):
    # 受け入れ条件 #3604 の 1: 指定 work2 の子は CLAUDE_CONFIG_DIR が <保存先>/work2 の絶対パス・NDF_CLAUDE_ACCOUNT が work2・
    # NDF_SHARED_CONFIG_DIR が親の CLAUDE_CONFIG_DIR。登録の世代も渡す。関所で起動し、届けは終わりに消える
    store = register(tmp_path, "work1", "work2")
    ended, spawn, w, _ = _run(tmp_path, [FakeChild([], 0)], lambda state: accounts.use(state, "work2"))
    (argv, env) = spawn.calls[0]
    assert env["CLAUDE_CONFIG_DIR"] == str((store / "work2").absolute()) and os.path.isabs(env["CLAUDE_CONFIG_DIR"])
    assert env["NDF_CLAUDE_ACCOUNT"] == "work2" and env["NDF_SHARED_CONFIG_DIR"] == str(tmp_path / "claude")
    assert env["NDF_ACCOUNT_GENERATION"] == "g1"
    assert argv[:2] == [wrapper.CLAUDE, "--session-id"] and spawn.gated == [0]
    assert not list(reg.lease_dir(store, "work2").glob("*.json"))
    row = rows_of(w, "account")[0]
    assert (row["from"], row["account"], row["reason"], row["skipped"]) == (None, "work2", "first", [])
    assert ended.cause == ""


def test_3604_3_default_login_child_env_is_the_plain_child_env(tmp_path):
    # 受け入れ条件 #3604 の 3: 登録済みアカウントの無い既定のログインの子の環境は今の child_env と同じ（関所を通さない）
    register(tmp_path)
    ended, spawn, w, _ = _run(tmp_path, [FakeChild([], 0)])
    (_, env) = spawn.calls[0]
    s = make_settings(tmp_path)
    plain = session_env.child_env(s.environ, s.state_dir)
    assert {k: v for k, v in env.items() if not k.startswith("NDF_RELAY_")} == plain
    assert spawn.gated == [] and rows_of(w, "account")[0]["account"] is None


def test_3604_3_a_child_that_fell_back_to_the_default_login_has_no_account_name(tmp_path, monkeypatch):
    # 受け入れ条件 #3604 の 3: 環境変数の work1 の用意に落ちて既定のログインへ移った子は NDF_CLAUDE_ACCOUNT が無い
    store = register(tmp_path, "work1")
    _break_after_initial(monkeypatch, store, "no_credentials")
    environ = {**make_settings(tmp_path).environ, "NDF_CLAUDE_ACCOUNT": "work1"}
    ended, spawn, w, _ = _run(tmp_path, [FakeChild([], 0)], environ=environ)
    (_, env) = spawn.calls[0]
    assert "NDF_CLAUDE_ACCOUNT" not in env and env["CLAUDE_CONFIG_DIR"] == str(tmp_path / "claude")
    assert rows_of(w, "account")[0]["account"] is None and rows_of(w, "account")[0]["skipped"] == ["work1"]
    assert rows_of(w, "section")[0]["account"] is None


def _break(store, how):
    acc = store / "work1"
    if how == "no_credentials":
        (acc / reg.CRED_FILE).unlink()
    elif how == "identity_mismatch":
        (acc / reg.CONFIG_FILE).write_text(json.dumps({"oauthAccount": {"emailAddress": "other@example.com"}}))
    elif how == "old_config":
        (acc / account_dir.LEGACY_CONFIG_FILE).write_text("{}")
    else:  # not_account_local: 認証ファイルがアカウントの外を指す
        outside = store.parent / "outside.json"
        os.replace(acc / reg.CRED_FILE, outside)
        (acc / reg.CRED_FILE).symlink_to(outside)


def _break_after_initial(monkeypatch, store, how):
    """最初の起動先を決めた後（候補を確かめた後）に work1 を壊す（用意の前に壊れた名前を飛ばす配線を確かめる）。"""
    real = wrapper.Wrapper._initial

    def initial(self, now):
        choice = real(self, now)
        _break(store, how)
        return choice

    monkeypatch.setattr(wrapper.Wrapper, "_initial", initial)


@pytest.mark.parametrize("how", ["no_credentials", "identity_mismatch", "old_config", account_dir.NOT_LOCAL])
def test_3604_8_each_reason_skips_the_name_with_one_line_and_starts_the_next(tmp_path, monkeypatch, how):
    # 受け入れ条件 #3604 の 8: 理由ごとに子を起動せず、画面に 1 行と log.jsonl に 1 行が出て、次の候補（指定の work2）で起動する。
    # 外した名前へは prepare を打たない
    store = register(tmp_path, "work1", "work2")
    _break_after_initial(monkeypatch, store, how)
    prepared = []
    real = account_dir.prepare
    monkeypatch.setattr(account_dir, "prepare", lambda st, n, *a: (prepared.append(n), real(st, n, *a))[1])
    environ = {**make_settings(tmp_path).environ, "NDF_CLAUDE_ACCOUNT": "work1"}
    ended, spawn, w, shown = _run(tmp_path, [FakeChild([], 0)], lambda state: accounts.use(state, "work2"), environ=environ)
    # 旧い形の設定ファイルは起動の前の確かめ（ready）が見ないので、用意（prepare）が落として飛ばす
    assert _envs(spawn) == ["work2"] and prepared == (["work1", "work2"] if how == "old_config" else ["work2"])
    line = launch_target.SKIP_LINE.format(name="work1", why=account_dir.REASONS[how].format(name="work1"))
    assert shown.count(line) == 1
    assert [r["reason"] for r in rows_of(w, "account_dir") if r["account"] == "work1"] == [how]
    assert rows_of(w, "account")[0]["skipped"] == ["work1"]


def test_3604_9_each_account_that_needs_relogin_is_told_once_at_start(tmp_path):
    # 受け入れ条件 #3604 の 9: ラッパーの起動で、再登録が要るアカウント 1 つにつき 1 行（トークン・メールアドレス・パスは出さない）
    store = register(tmp_path, "work1", "work2", "work3")
    for n in ("work1", "work3"):
        path = store / n / reg.ACCOUNT_FILE
        path.write_text(json.dumps({**json.loads(path.read_text()), "needs_relogin": True}))
    ended, spawn, w, shown = _run(tmp_path, [FakeChild([], 0)])
    assert [shown.count(launch_target.RELOGIN_LINE.format(name=n)) for n in ("work1", "work2", "work3")] == [1, 0, 1]
    assert "@example.com" not in shown and str(store) not in shown


def test_6586_the_wrapper_tells_the_login_expiry_once_for_wrappers_of_one_registry(tmp_path, monkeypatch):
    # #6586: 起動で予告を 1 行出し、通知の送り先にも同じ文を渡す。同じ登録簿の次のラッパーは重ねて出さない。トークンは出さない
    store = register(tmp_path, "work1", "work2")
    cred = store / "work1" / reg.CRED_FILE
    body = json.loads(cred.read_text())
    body["claudeAiOauth"]["refreshTokenExpiresAt"] = int((time.time() + 86400) * 1000)
    cred.write_text(json.dumps(body))
    sent = []
    monkeypatch.setattr(outbox, "notify", lambda state, kind, payload, env: sent.append((kind, payload["text"])))
    *_, first = _run(tmp_path, [FakeChild([], 0)])
    *_, second = _run(tmp_path, [FakeChild([], 0)])
    command = "ndf relay account add work1 "
    assert [first.count(command), second.count(command), first.count("account add work2")] == [1, 0, 0]
    assert len(sent) == 1 and sent[0][0] == "login-expiry" and sent[0][1] in first
    assert "fake-access" not in first and "fake-refresh" not in first


def test_3604_9_a_broken_metered_setting_is_told_once_at_start(tmp_path):
    store = register(tmp_path)
    store.mkdir(parents=True)
    reg.metered_path(store).write_text("{")
    ended, spawn, w, shown = _run(tmp_path, [FakeChild([], 0)])
    assert shown.count(launch_target.METERED_BROKEN_LINE) == 1


@pytest.mark.parametrize(
    "decl, line",
    [
        ("ANTHROPIC_API_KEY=sk-fake-x ANTHROPIC_CUSTOM_HEADERS=X-Secret:v1", launch_target.METERED_HEADERS_LINE),
        ("CLAUDE_CODE_USE_BEDROCK=1 ANTHROPIC_API_KEY=sk-fake-x", launch_target.METERED_UNCLASSIFIED_LINE),
        ("ANTHROPIC_API_KEY='unclosed", launch_target.METERED_UNCLASSIFIED_LINE),
    ],
    ids=["headers", "mixed", "unparsable"],
)
def test_d12_an_unusable_metered_declaration_is_told_at_start_on_a_registered_account(tmp_path, decl, line):
    # 登録済みアカウントで起動しても、従量の接続の環境変数が退避先に使えないことを起動の知らせで伝える。値は出さない（r3-4）
    register(tmp_path, "work1")
    environ = {**make_settings(tmp_path).environ, "NDF_CLAUDE_ACCOUNT": "work1", "NDF_SUPERVISE_CLAUDE_FALLBACK": decl}
    ended, spawn, w, shown = _run(tmp_path, [FakeChild([], 0)], environ=environ)
    assert _envs(spawn) == ["work1"] and shown.count(line) == 1
    assert "sk-fake-x" not in shown and "X-Secret" not in shown and "v1" not in shown


def test_d12_a_usable_metered_declaration_is_not_told_at_start(tmp_path):
    register(tmp_path, "work1")
    environ = {
        **make_settings(tmp_path).environ,
        "NDF_CLAUDE_ACCOUNT": "work1",
        "NDF_SUPERVISE_CLAUDE_FALLBACK": "ANTHROPIC_API_KEY=sk-fake-x",
    }
    ended, spawn, w, shown = _run(tmp_path, [FakeChild([], 0)], environ=environ)
    assert launch_target.METERED_HEADERS_LINE not in shown and launch_target.METERED_UNCLASSIFIED_LINE not in shown


def test_3604_7_settle_runs_at_each_section_end_and_at_the_wrapper_end(tmp_path, monkeypatch):
    # 受け入れ条件 #3604 の 7: 書き戻しはセグメントの終わりとラッパーの終わりで 1 回ずつ呼ばれる。既定のログインでは打たない
    store = register(tmp_path, "work1")
    settled = []
    real = account_dir.settle
    monkeypatch.setattr(account_dir, "settle", lambda st, n, env, g, lease: (settled.append((n, g)), real(st, n, env, g, lease))[1])
    children, markers = _two()
    ended, spawn, w, _ = _run(tmp_path, children, lambda state: accounts.use(state, "work1"), markers)
    assert _envs(spawn) == ["work1", "work1"] and settled == [("work1", "g1"), ("work1", "g1")]
    assert not list(reg.lease_dir(store, "work1").glob("*.json"))


def test_3864_11_without_a_registered_account_the_default_login_stays_and_prepare_is_never_called(tmp_path, monkeypatch):
    # 受け入れ条件 #3864 の 11: 登録済みアカウントが無ければ、最初も区切りの後も既定のログインで、prepare を打たない
    register(tmp_path)
    monkeypatch.setattr(account_dir, "prepare", lambda *a: pytest.fail("prepare を打った"))
    children, markers = _two()
    ended, spawn, w, _ = _run(tmp_path, children, markers=markers)
    assert _envs(spawn) == [None, None] and spawn.gated == [] and ended.cause == ""


def test_4527_the_first_launch_skips_a_limited_account(tmp_path):
    # #4527: 最初の起動は使用率の並びの先頭。取得の記録で上限の work1 を飛ばし（名前の順で先でも）、work2 で起動する
    register(tmp_path, "work1", "work2")
    put_usage(tmp_path, "work1", 100.0)
    put_usage(tmp_path, "work2", 50.0)
    ended, spawn, w, _ = _run(tmp_path, [FakeChild([], 0)])
    assert _envs(spawn) == ["work2"]
    assert [r["account"] for r in rows_of(w, "account_choice") if r.get("scene") == "start"] == ["work2"]


def _limited_then(tmp_path, monkeypatch, failing: set):
    """team の子が上限に当たり、main へ替える。最初の起動より後の `failing` の名前の prepare を競合（lock_timeout）で落とす。"""
    store = register(tmp_path, "team", "main")
    calls = []
    real = account_dir.prepare

    def prepare(store, name, environ, launch):
        calls.append(name)
        if len(calls) > 1 and name in failing:
            return account_dir.Prepared(False, "lock_timeout", store / name)
        return real(store, name, environ, launch)

    monkeypatch.setattr(account_dir, "prepare", prepare)

    def setup(state):
        put_usages(
            store,
            [Usage("team", 50.0, 50.0, None, None, False), Usage("main", 5.0, 5.0, None, None, False)],
            fetched_at=time.time() - 3600,
        )
        accounts.use(state, "team")

    limited = FakeChild([b"  \xe2\x8e\xbf  You've hit your individual spend limit \xc2\xb7 resets 10:40pm\r\n"], None)
    return _run(tmp_path, [limited, FakeChild([], 0)], setup), calls


def test_3604_8_a_limit_target_that_fails_to_prepare_falls_back_to_the_current_account(tmp_path, monkeypatch):
    # 止めた後に替え先の prepare が競合で落ちたとき、上限では既定のログインへ落ちず今のアカウントで起動する
    (ended, spawn, w, shown), calls = _limited_then(tmp_path, monkeypatch, {"main"})
    assert calls == ["team", "main", "team"] and _envs(spawn) == ["team", "team"]
    assert rows_of(w, "account")[-1]["skipped"] == ["main"]


def test_account_unavailable_when_the_limit_target_and_the_current_account_both_fail(tmp_path, monkeypatch, capsys):
    # 「用意が落ちたときの account_unavailable」: 替え先も今のアカウントも用意できなければ、子を起動せずに止まり、既定のログインを起動しない
    (ended, spawn, w, shown), calls = _limited_then(tmp_path, monkeypatch, {"main", "team"})
    assert ended.cause == "account_unavailable" and len(spawn.calls) == 1
    assert "team" in ended.reason and rows_of(w, "end")[-1]["cause"] == "account_unavailable"
    assert cli._ended(ended) == causes.exit_code("account_unavailable")


def test_the_spin_cause_without_a_child_exit_code_has_an_exit_code(capsys):
    # U8 で閉じるもの 2: 子を起動せずに返す Ended("spin") は終了コードを持たないので、停止理由の表の spin の行で終わる
    assert cli._ended(wrapper.Ended("spin", "再起動ループ")) == causes.exit_code("spin")


@pytest.mark.parametrize("spawned", [None, "1"], ids=["terminal", "named"])
def test_the_spin_line_names_a_command_that_exists(tmp_path, spawned):
    # #5250: 子が動いている間は止まる場合の再開先を名指さない。端末は /exit の後の終わり方ごとの続け方（何も出さずに終わる
    # 場合だけ今の会話を開く値）、名前つきは打ち切らずに終わりを待つことと名前つきの文で、ndf relay restart を名指さない
    environ = {**make_settings(tmp_path).environ, **({"NDF_RELAY_SPAWNED": spawned} if spawned else {})}
    w = wrapper.Wrapper(make_settings(tmp_path, environ=environ), spawn=Spawner([]), clock=clock_ticks())
    sid = "22222222-3333-4444-8555-666666666666"
    child = FakeChild([], None)
    w.section = wrapper.Section(2, sid, None, child, "launch")
    try:
        line = w._spin_line()
    finally:
        child.close()
    value = again.format("resume", sid)
    for text in (
        wrapper_again.MAJOR_AGAIN_RUN.format(again=value),
        wrapper_again.MAJOR_AGAIN_RUN.format(again=again.format("new")),
        "ndf relay run",
    ):
        assert text not in line
    assert "ndf relay restart" not in line and "claude --resume" not in line
    if spawned:
        assert (wrapper_again.AGAIN_SPIN_NAMED + wrapper_again.MAJOR_AGAIN_NAMED).format(name="t1") in line and again.NAME not in line
    else:
        assert wrapper_again.AGAIN_RUN.format(again=value) in line


def test_launch_inputs_do_not_probe_again_until_a_source_changes(tmp_path, monkeypatch):
    # 「_inputs」: スタンプが変わらなければ ready を打ち直さず、使用率も読み直さない。登録のファイルが変わった名前にだけ ready を打つ
    store = register(tmp_path, "work1", "work2")
    probes, reads = [], []
    real_ready, real_usages = account_dir.ready, accounts.usage_rows
    monkeypatch.setattr(account_dir, "ready", lambda st, n, *a: (probes.append(n), real_ready(st, n, *a))[1])
    monkeypatch.setattr(accounts, "usage_rows", lambda *a, **k: (reads.append(1), real_usages(*a, **k))[1])
    s = make_settings(tmp_path)
    r = launch_inputs.Reader(store, s.state_dir, s.environ, tmp_path, [wrapper.CLAUDE])
    now = time.time()
    for _ in range(5):
        got = r.read(now, True)
    assert sorted(probes) == ["work1", "work2"] and len(reads) == 1 and got.candidates() == ["work1", "work2"]
    (store / "work2" / reg.CRED_FILE).unlink()
    put_usage(tmp_path, "work1", 10.0)
    got = r.read(now, True)
    assert sorted(probes) == ["work1", "work2", "work2"] and len(reads) == 2 and got.candidates() == ["work1"]


def test_launch_inputs_keep_a_missing_metered_setting_until_the_saved_one_changes(tmp_path, monkeypatch):
    # 従量の接続の設定が無いときも結果を残し、保存した設定のスタンプが変わったときだけ読み直す
    store = register(tmp_path, "work1")
    reads = []
    real = account_choice.metered_decl
    monkeypatch.setattr(account_choice, "metered_decl", lambda *a: (reads.append(1), real(*a))[1])
    s = make_settings(tmp_path)
    r = launch_inputs.Reader(store, s.state_dir, s.environ, tmp_path, [wrapper.CLAUDE])
    now = time.time()
    for _ in range(5):
        got = r.read(now, True)
    assert len(reads) == 1 and got.excluded(reg.METERED) == "metered_unavailable"
    reg.save_metered(store, "bedrock", {"CLAUDE_CODE_USE_BEDROCK": "1", "AWS_PROFILE": "prod"}, {"region": "r"}, time.time())
    got = r.read(now, True)
    assert len(reads) == 2 and reg.METERED in got.fallback


def test_the_judgement_memo_changes_with_the_metered_result_and_tried():
    # 判断のメモキーに従量の接続の判定と `tried` が入る（設定の変化や認証の失敗の後に前の判断を返さない）
    from ndf.domains.relay import wrapper_guard

    base = launch_inputs.Inputs()
    fallback = launch_inputs.Inputs(fallback={reg.METERED: launch_inputs.LaunchCache({}, None)})
    tried = launch_inputs.Inputs(fallback=dict(fallback.fallback), tried=frozenset({reg.METERED}))
    stamps = {wrapper_guard._stamp(base), wrapper_guard._stamp(fallback), wrapper_guard._stamp(tried)}
    assert len(stamps) == 3


def _metered(tmp_path, settings_env=None):
    store = register(tmp_path)
    reg.save_metered(store, "bedrock", {"CLAUDE_CODE_USE_BEDROCK": "1", "AWS_PROFILE": "prod"}, {"region": "r"}, time.time())
    if settings_env is not None:
        (tmp_path / "claude" / "settings.json").write_text(json.dumps({"env": settings_env}))
    s = make_settings(tmp_path)
    env = session_env.child_env(s.environ, s.state_dir, reg.METERED, decided=True)
    return account_choice.target_env(env, reg.METERED, store, s.state_dir, account_choice.LaunchArgs(tmp_path, [wrapper.CLAUDE]))


def test_target_env_builds_the_metered_child_on_the_shared_config_dir(tmp_path):
    got = _metered(tmp_path)
    assert isinstance(got, account_choice.Built), got
    assert got.env["NDF_CLAUDE_ACCOUNT"] == reg.METERED and got.env["CLAUDE_CONFIG_DIR"] == str(tmp_path / "claude")
    assert got.env["AWS_PROFILE"] == "prod" and got.resolved is not None and got.prepared is None


def test_target_env_refuses_metered_when_a_settings_file_changes_the_profile(tmp_path):
    assert _metered(tmp_path, {"AWS_PROFILE": "other"}) == "metered_overridden"


def test_target_env_without_a_metered_setting_is_unavailable(tmp_path):
    store = register(tmp_path)
    s = make_settings(tmp_path)
    env = session_env.child_env(s.environ, s.state_dir, reg.METERED, decided=True)
    assert account_choice.target_env(env, reg.METERED, store, s.state_dir, account_choice.LaunchArgs(tmp_path, [])) == "metered_unavailable"


def test_target_env_refuses_a_declared_key_with_custom_headers_before_building_the_child(tmp_path):
    # キーとヘッダーを併記した設定は `metered_kind` が None で、キーの子の判定をすり抜ける。子の環境を組み立てずに拒む（r2-1）
    store = register(tmp_path)
    s = make_settings(tmp_path)
    environ = {**s.environ, "NDF_SUPERVISE_CLAUDE_FALLBACK": "ANTHROPIC_API_KEY=sk-x ANTHROPIC_CUSTOM_HEADERS=X-A:1"}
    env = session_env.child_env(environ, s.state_dir, reg.METERED, decided=True)
    assert not account_choice.key_child(env, reg.METERED, store)
    assert (
        account_choice.target_env(env, reg.METERED, store, s.state_dir, account_choice.LaunchArgs(tmp_path, [])) == "metered_unclassified"
    )


def test_candidates_are_the_registered_accounts_that_pass_ready_and_are_not_held(tmp_path):
    store = register(tmp_path, "work1", "work2", "work3")
    (store / "work3" / reg.CRED_FILE).unlink()
    s = make_settings(tmp_path)
    now = time.time()
    accounts.hold(s.state_dir, "work2", "g1", now + 3600, now)
    assert account_choice.candidates(s.environ, store, s.state_dir, now, tmp_path, [wrapper.CLAUDE]) == ["work1"]


def test_launch_inputs_stat_the_saved_metered_setting_once_per_cached_read(tmp_path, monkeypatch):
    # 保存した従量の設定と候補の依存先が同じ `metered.json` を持っても、キャッシュの効く見回りでは 1 回だけ stat する
    store = register(tmp_path, "work1")
    reg.save_metered(store, "bedrock", {"CLAUDE_CODE_USE_BEDROCK": "1", "AWS_PROFILE": "prod"}, {"region": "r"}, time.time())
    s = make_settings(tmp_path)
    r = launch_inputs.Reader(store, s.state_dir, s.environ, tmp_path, [wrapper.CLAUDE])
    now = time.time()
    assert reg.METERED in r.read(now, True).fallback
    seen = []
    real = os.stat
    target = str(reg.metered_path(store))
    monkeypatch.setattr(os, "stat", lambda p, *a, **k: (seen.append(1) if str(p) == target else None, real(p, *a, **k))[1])
    assert reg.METERED in r.read(now, True).fallback
    assert len(seen) == 1


def test_launch_inputs_reread_a_metered_setting_updated_right_after_it_was_read(tmp_path, monkeypatch):
    # 保存した従量の設定を読んだ直後に別のプロセスが更新しても、表には読む前のスタンプが残り、次の見回りで新しい設定で判定し直す
    store = register(tmp_path)
    reg.save_metered(store, "bedrock", {"CLAUDE_CODE_USE_BEDROCK": "1", "AWS_PROFILE": "prod"}, {"region": "r"}, time.time())
    (tmp_path / "claude" / "settings.json").write_text(json.dumps({"env": {"AWS_PROFILE": "other"}}))  # 旧設定を外す
    s = make_settings(tmp_path)
    r = launch_inputs.Reader(store, s.state_dir, s.environ, tmp_path, [wrapper.CLAUDE])
    target = str(reg.metered_path(store))
    real_decl, real_stamp = account_choice.metered_decl, account_effective.stat_stamp
    stats: list = []
    monkeypatch.setattr(
        account_effective, "stat_stamp", lambda q, *a: (stats.append(1) if str(q) == target else None, real_stamp(q, *a))[1]
    )

    def decl_then_update(*a):
        got = real_decl(*a)  # 旧設定を読んだ直後に、別のプロセスが設定ファイルと合う設定へ保存し直す
        reg.save_metered(store, "bedrock", {"CLAUDE_CODE_USE_BEDROCK": "1", "AWS_PROFILE": "other"}, {"region": "r"}, time.time())
        monkeypatch.setattr(account_choice, "metered_decl", real_decl)
        return got

    monkeypatch.setattr(account_choice, "metered_decl", decl_then_update)
    now = time.time()
    assert r.read(now, True).excluded(reg.METERED) == "metered_overridden"
    assert len(stats) == 1  # 読み直した見回りでも `metered.json` のスタンプの stat は 1 回（表と候補の判定で使い回す）
    assert r.read(now, True).excluded(reg.METERED) is None


def test_launch_inputs_bring_back_the_key_child_after_the_settings_file_is_made_readable(tmp_path, monkeypatch):
    # 元の `--settings` のファイルを読めずに外した API キーの子は、同じラッパーのまま chmod で直せば候補へ戻る
    monkeypatch.setattr(account_choice, "claude_version", lambda env, cwd, exe_of=None: "2.1.330")
    store = register(tmp_path, "work1")
    s = make_settings(tmp_path)
    environ = {**s.environ, "NDF_SUPERVISE_CLAUDE_FALLBACK": "ANTHROPIC_API_KEY=sk-ant-api03-fake-test-key-not-real"}
    own = tmp_path / "own.json"
    own.write_text("{}", encoding="utf-8")
    os.chmod(own, 0o000)
    r = launch_inputs.Reader(store, s.state_dir, environ, tmp_path, [wrapper.CLAUDE, "--settings", "own.json"])
    now = time.time()
    try:
        assert r.read(now, True).excluded(reg.METERED) == "key_unresolved"
    finally:
        os.chmod(own, 0o600)
    assert r.read(now, True).excluded(reg.METERED) is None
