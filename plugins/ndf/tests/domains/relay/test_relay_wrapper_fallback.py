"""ラッパーの従量の接続への退避と戻り（U11a の 2 本目。#3604 #3864 の受け入れ条件 #3864 の 9・決定 8・I9）。

- 上限・認証の失敗の後に登録済みの替え先が無ければ、従量の接続（`metered`）で同じ会話を続ける。子の設定ディレクトリは
  共有の設定ディレクトリで、保存した設定なら親の AWS のキーを渡さない
- 上限でない登録済みアカウントが現れたら、見回りで止めてよい時点に戻る（戻りの 1 行）
- API キーの設定の子は、最初の払い出しを見届けるまで会話を子へ渡さない（別冊の「最初の払い出しまで送らない」）
値はすべて偽の値で、実のキー・アカウント・ネットワークを使わない。
"""

from __future__ import annotations

import io
import json
import shlex
import time

import pytest

from ndf.contracts import limits
from ndf.domains.relay import account_choice, account_decide, key_helper, observe, switch_decide, wrapper
from ndf.domains.relay import account_registry as reg
from relay_children import LIMIT_LINE, FakeChild, Spawner, clock_ticks, make_settings, no_work, put_book, put_usage, register, taken_over

FAKE_KEY = "sk-ant-api03-fake-test-key-not-real"
BEDROCK_DECL = "CLAUDE_CODE_USE_BEDROCK=1 AWS_REGION=us-east-1"


@pytest.fixture(autouse=True)
def cli_version(monkeypatch):
    monkeypatch.setattr(account_choice, "claude_version", lambda env, cwd, exe_of=None: "2.1.330")


def _envs(spawn):
    return [env.get("NDF_CLAUDE_ACCOUNT") for _, env in spawn.calls]


def _run(
    tmp_path, children, environ=None, prepare=None, initial=None, stdin_fd=None, clock=None, wall=None, prompt="最初の 1 行", **changes
):
    s = make_settings(tmp_path, environ={**make_settings(tmp_path).environ, **(environ or {})}, **changes)
    spawn = Spawner(children)
    out = io.BytesIO()
    w = wrapper.Wrapper(s, spawn=spawn, clock=clock or clock_ticks(), out=out, stdin_fd=stdin_fd, wall=wall)
    if prepare:
        prepare(w)
    if initial is not None:
        w._initial = lambda now: initial
    try:
        ended = w.run(prompt)
    finally:
        for c in spawn.made + spawn.children:
            c.close()
    return ended, spawn, w, out.getvalue().decode("utf-8", errors="replace")


def test_3864_9_d8_a_limit_without_a_registered_target_resumes_on_metered(tmp_path):
    # 決定 8 の (2): 上限でない登録済みアカウントが無ければ、従量の接続で同じ会話を続ける。子の設定ディレクトリは共有側
    register(tmp_path, "work1")
    environ = {"NDF_SUPERVISE_CLAUDE_FALLBACK": BEDROCK_DECL}
    ended, spawn, w, _ = _run(tmp_path, [FakeChild([LIMIT_LINE], None), FakeChild([], 0)], environ, initial=wrapper.Choice(("work1",)))
    (one, env1), (two, env2) = spawn.calls
    assert _envs(spawn) == ["work1", reg.METERED]
    assert taken_over(one, two, switch_decide.RESUME_PROMPT)  # 従量の接続へも --resume しない（#6653）
    assert env2["CLAUDE_CONFIG_DIR"] == str(tmp_path / "claude") and env2["CLAUDE_CODE_USE_BEDROCK"] == "1"
    assert "NDF_ACCOUNT_GENERATION" not in env2 and "NDF_SHARED_CONFIG_DIR" not in env2


def test_3864_9_d8_a_saved_metered_setting_does_not_carry_the_parent_aws_keys(tmp_path):
    store = register(tmp_path, "work1")
    reg.save_metered(store, "bedrock", {"CLAUDE_CODE_USE_BEDROCK": "1", "AWS_PROFILE": "prod"}, {"model": "x"}, 0.0)
    environ = {"AWS_ACCESS_KEY_ID": "fake-access-key-id", "AWS_SECRET_ACCESS_KEY": "fake-secret", "AWS_SESSION_TOKEN": "fake-token"}
    ended, spawn, w, _ = _run(tmp_path, [FakeChild([LIMIT_LINE], None), FakeChild([], 0)], environ, initial=wrapper.Choice(("work1",)))
    env2 = spawn.calls[1][1]
    assert env2["NDF_CLAUDE_ACCOUNT"] == reg.METERED and env2["AWS_PROFILE"] == "prod"
    assert not {"AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN"} & env2.keys()


@pytest.mark.parametrize("args", [(), ("--model", "opus"), ("--model=opus",)], ids=["no-model", "model-word", "model-equals"])
def test_4116_a_limit_resumes_on_the_registered_bedrock_and_inference_profile(tmp_path, args):
    # #4116 の約束を従量の接続（`metered`）で確かめる: 登録した Bedrock と推論プロファイルで、替える登録済みアカウントが無い上限のとき
    # 前の会話の記録を読む新しい会話で続け（#6653）、切り替え元の認証の変数（親の AWS のキー・OAuth のトークン）を子へ渡さない
    store = register(tmp_path, "work1")
    bedrock = {
        "CLAUDE_CODE_USE_BEDROCK": "1",
        "AWS_PROFILE": "default",
        "AWS_REGION": "ap-northeast-1",
        "ANTHROPIC_MODEL": "jp.anthropic.claude-opus-5-5",
    }
    reg.save_metered(store, "bedrock", bedrock, {"profile": "default"}, time.time())
    environ = {"AWS_ACCESS_KEY_ID": "fake-access-key-id", "CLAUDE_CODE_OAUTH_TOKEN": "fake-oauth-token"}
    children = [FakeChild([LIMIT_LINE], None), FakeChild([], 0)]
    ended, spawn, w, _ = _run(tmp_path, children, environ, initial=wrapper.Choice(("work1",)), args=args)
    (one, env1), (two, env2) = spawn.calls
    assert _envs(spawn) == ["work1", reg.METERED] and "CLAUDE_CODE_USE_BEDROCK" not in env1
    assert two[1] == "--session-id" and two[2] != one[2]
    assert {key: env2[key] for key in bedrock} == bedrock
    # 起動引数の --model（--model=<値> の形も）は推論プロファイルに差し替わり、1 つだけ残る
    assert [a for a in two if a.startswith("--model")] == ["--model"] and two[two.index("--model") + 1] == bedrock["ANTHROPIC_MODEL"]
    assert not set(environ) & env2.keys()
    assert ended.cause == ""


def test_4116_a_metered_setting_without_a_model_keeps_the_model_argument(tmp_path):
    # 従量の接続の設定に ANTHROPIC_MODEL が無ければ、起動引数の --model を変えない
    register(tmp_path, "work1")
    environ = {"NDF_SUPERVISE_CLAUDE_FALLBACK": BEDROCK_DECL}
    children = [FakeChild([LIMIT_LINE], None), FakeChild([], 0)]
    ended, spawn, w, _ = _run(tmp_path, children, environ, initial=wrapper.Choice(("work1",)), args=("--model", "opus"))
    two = spawn.calls[1][0]
    assert _envs(spawn) == ["work1", reg.METERED]
    assert [a for a in two if a.startswith("--model")] == ["--model"] and two[two.index("--model") + 1] == "opus"


def test_3864_9_d8_an_auth_failure_without_a_registered_target_resumes_on_metered(tmp_path, monkeypatch):
    register(tmp_path, "work1")
    environ = {"NDF_SUPERVISE_CLAUDE_FALLBACK": BEDROCK_DECL}
    monkeypatch.setattr(wrapper.Wrapper, "_auth_seen", lambda self, sec, screen: sec.account == "work1")
    ended, spawn, w, _ = _run(tmp_path, [FakeChild([b"x"], None), FakeChild([], 0)], environ, initial=wrapper.Choice(("work1",)))
    assert _envs(spawn) == ["work1", reg.METERED] and taken_over(spawn.calls[0][0], spawn.calls[1][0], switch_decide.AUTH_RESUME_PROMPT)


def test_6230_an_api_key_in_the_registry_is_never_a_target_of_the_conversation(tmp_path, monkeypatch):
    # 起動・上限・認証の失敗のどれも登録簿の API キーを選ばない（API クレジットは `claude -p` にしか使えず、対話は必ず断られる）
    store = register(tmp_path, "work1")
    put_book(store, use="always")
    monkeypatch.setattr(wrapper.Wrapper, "_auth_seen", lambda self, sec, screen: True)
    ended, spawn, w, out = _run(tmp_path, [FakeChild([b"x"], 0)])  # 起動は登録済みアカウント。認証に失敗しても替え先が無い
    assert _envs(spawn) == ["work1"] and w._fallbacks(time.time()) == [] and "key:key-main" not in out
    assert w._auth_pick(w.section).kind == "stalled"
    assert w.reader.inputs.excluded("key:key-main") is not None


def test_6230_a_start_without_a_usable_account_does_not_pick_the_registry_key(tmp_path):
    put_book(register(tmp_path), use="always")
    _, spawn, _, _ = _run(tmp_path, [FakeChild([], 0)])
    assert _envs(spawn) == [None]  # 既定のログイン


def test_6230_a_limit_waits_for_the_reset_and_resumes_on_the_same_account_despite_a_registry_key(patrol, tmp_path):
    # 登録済みアカウントがすべて上限でも、キーで起動せずに待ち、上限が戻ったアカウントで同じ会話を続ける
    put_book(register(tmp_path, "work1", "work2"), use="always")
    p = patrol(children=2)
    here = p.sec.account
    for name in ("work1", "work2"):
        put_usage(tmp_path, name, 100.0)
    assert p.later(3.0).kind == "wait_reset" and p.later(60.0).kind == "wait_reset"
    assert _envs(p.spawn) == [here]
    put_usage(tmp_path, here, 5.0)
    assert p.later(3.0).kind == "account" and _envs(p.spawn) == [here, here]
    (one, _), (two, _) = p.spawn.calls
    assert two[1:3] == ["--resume", one[2]]


def test_3864_9_d8_a_designated_metered_connection_is_launched(tmp_path):
    # 指定（環境変数 `NDF_CLAUDE_ACCOUNT`）の metered は、種類ごとの除外（`_metered` が None でなく tried に無い）だけで試す
    register(tmp_path)
    environ = {"NDF_SUPERVISE_CLAUDE_FALLBACK": BEDROCK_DECL, "NDF_CLAUDE_ACCOUNT": reg.METERED}
    ended, spawn, w, _ = _run(tmp_path, [FakeChild([], 0)], environ)
    assert _envs(spawn) == [reg.METERED]


def test_3864_9_d8_metered_goes_back_to_a_registered_account_at_the_safe_point(tmp_path):
    # 上限でない登録済みアカウントが現れたら、見回りの guard で止めてよい時点に戻る。戻りの 1 行で続ける
    register(tmp_path, "work1")

    def prepare(w):
        put_usage(tmp_path, "work1", 10.0, 10.0)
        w._safe_point = lambda sec, idle: True

    environ = {"NDF_SUPERVISE_CLAUDE_FALLBACK": BEDROCK_DECL}
    ended, spawn, w, _ = _run(
        tmp_path, [no_work(FakeChild([b"working\r\n"], None)), FakeChild([], 0)], environ, prepare, initial=wrapper.Choice((reg.METERED,))
    )
    (one, _), (two, _) = spawn.calls
    assert _envs(spawn) == [reg.METERED, "work1"]
    assert two[1:3] == ["--resume", one[2]] and two[-1].startswith(switch_decide.GUARD_BACK_PROMPT)


def test_d8_guard_back_prompt_is_chosen_when_the_current_target_is_metered():
    pick = account_decide.Pick("switch", "work1", "戻る")
    base = dict(
        question=False,
        question_forwarded=False,
        question_id=None,
        next_block=None,
        child_alive=True,
        child_exit=None,
        idle_seconds=10.0,
        next_age_seconds=0.0,
        quiet_seconds=2.0,
        stall_seconds=1000.0,
        context_tokens=0,
        context_limit=800_000,
        handover_asked=False,
        guard_pick=pick,
        safe=True,
        background=switch_decide.Background(0, "stop", "2026-11-22T03:19:34+00:00", 0),
    )
    back = switch_decide.decide(switch_decide.SectionState(**base, metered=True)).prompt
    assert back.startswith(switch_decide.GUARD_BACK_PROMPT)
    assert switch_decide.decide(switch_decide.SectionState(**base)).prompt.startswith(switch_decide.GUARD_RESUME_PROMPT)


def test_d8_tried_is_cleared_once_the_switched_child_answers(tmp_path):
    # 替えた子が応答を 1 つ返したら、この続きで認証に失敗した接続先の記録（tried）を空にする
    register(tmp_path, "work1")

    class Answering(FakeChild):
        def started(self, directory, session_id, launch):
            path = observe.transcript_path(make_settings(tmp_path).environ, tmp_path, session_id)
            path.parent.mkdir(parents=True, exist_ok=True)
            at = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() + 60))
            row = {"type": "assistant", "timestamp": at, "message": {"role": "assistant", "content": [], "stop_reason": "end_turn"}}
            path.write_text(json.dumps(row) + "\n", encoding="utf-8")

    def prepare(w):
        w.tried.add(reg.METERED)

    ended, spawn, w, _ = _run(tmp_path, [Answering([b"x", b"y"], 0)], prepare=prepare, initial=wrapper.Choice(("work1",)))
    assert w.tried == set()


# ---------------------------------------------------------------- API キーの設定の子（キーの子）


def _key_env():
    return {"NDF_SUPERVISE_CLAUDE_FALLBACK": f"ANTHROPIC_API_KEY={FAKE_KEY}"}


def _helper_words(argv):
    data = json.loads(argv[argv.index("--settings") + 1])
    return shlex.split(data["apiKeyHelper"])


class Paying(FakeChild):
    """`pay_at` 回目の見回り（isalive の回）で、Claude Code の代わりに helper の払い出しの行を記録へ足す偽のキーの子。"""

    def __init__(self, pay_at=None, outputs=(b"working\r\n",)):
        super().__init__(list(outputs), None)
        self.pay_at, self.polls, self.w = pay_at, 0, None
        self.written_at: list[int] = []

    def isalive(self):
        self.polls += 1
        if self.alive and self.polls == self.pay_at:
            rec = self.w.section.target.helper
            assert key_helper.pay(rec.path, rec.helper_id, FAKE_KEY)
        if self.alive and self.polls == 40:
            self.alive, self.exitstatus = False, 0
        return super().isalive()

    def write(self, data):
        self.written_at.append(self.polls)
        super().write(data)


def test_3864_9_an_api_key_child_carries_the_helper_with_the_pin_and_the_record(tmp_path):
    register(tmp_path)
    child = Paying(pay_at=2)

    def prepare(w):
        child.w = w

    ended, spawn, w, _ = _run(tmp_path, [child], _key_env(), prepare, initial=wrapper.Choice((reg.METERED,), fixed=True))
    ((argv, env),) = spawn.calls
    words = _helper_words(argv)
    rec = w.section.target.helper
    assert words[3:5] == ["api-key-helper", "metered"] and words[-4:] == ["--record", str(rec.path), "--id", rec.helper_id]
    assert words[-6] == "--pin" and "ANTHROPIC_API_KEY" not in env and FAKE_KEY not in json.dumps(argv)


def test_i9_the_prompt_waits_for_the_first_payout_of_the_key_child(tmp_path):
    # 別冊の「最初の払い出しまで送らない」: 起動引数に最初のプロンプトを載せず、out: true の行を見てから子の端末へ送る
    register(tmp_path)
    child = Paying(pay_at=4)

    def prepare(w):
        child.w = w

    ended, spawn, w, _ = _run(tmp_path, [child], _key_env(), prepare, initial=wrapper.Choice((reg.METERED,), fixed=True))
    argv = spawn.calls[0][0]
    assert "最初の 1 行" not in argv
    assert child.written and min(child.written_at) >= 4
    assert "最初の 1 行".encode() in b"".join(child.written)


def test_i9_a_key_child_that_never_pays_out_is_stopped_after_first_as_a_settings_hit(tmp_path):
    # `first` を過ぎても払い出しが現れなければ設定の当たりとして止め、会話を送らない（tried に入れない）
    register(tmp_path)
    child = Paying(pay_at=None)
    now = [0.0]

    def clock():
        now[0] += limits.value(key_helper.POLICY, "first") / 8
        return now[0]

    def prepare(w):
        child.w = w

    ended, spawn, w, shown = _run(tmp_path, [child], _key_env(), prepare, initial=wrapper.Choice((reg.METERED,), fixed=True), clock=clock)
    assert child.written == [] and ended.cause == "account_unavailable"
    assert w.section.end_cause == "drift" and reg.METERED not in w.tried and key_helper.SETTINGS_FILE in shown


def test_i9_a_key_child_without_a_first_prompt_still_holds_input_until_the_first_payout(tmp_path):
    # 初回のプロンプトを省いた起動でも保留を始める。端末の入力は払い出しを見届けるまで子へ送らず、`first` の待ちも働く
    register(tmp_path)
    child = Paying(pay_at=None)
    now = [0.0]

    def clock():
        now[0] += limits.value(key_helper.POLICY, "first") / 8
        return now[0]

    def prepare(w):
        child.w = w

    ended, spawn, w, shown = _run(
        tmp_path, [child], _key_env(), prepare, initial=wrapper.Choice((reg.METERED,), fixed=True), clock=clock, prompt=""
    )
    assert child.written == [] and ended.cause == "account_unavailable"
    assert w.section.end_cause == "drift" and key_helper.SETTINGS_FILE in shown


def test_i9_the_settings_and_pin_files_are_removed_when_the_key_child_ends(tmp_path):
    register(tmp_path)
    child = Paying(pay_at=2)

    def prepare(w):
        child.w = w

    ended, spawn, w, _ = _run(tmp_path, [child], _key_env(), prepare, initial=wrapper.Choice((reg.METERED,), fixed=True))
    words = _helper_words(spawn.calls[0][0])
    pin = words[words.index("--pin") + 1]
    assert not (tmp_path / pin).exists()
