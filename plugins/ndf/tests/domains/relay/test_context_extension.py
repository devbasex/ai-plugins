"""文脈の上限の延長（#7141）。切り替えの前の待ち・回答・時間切れと、hook・起動の環境への効き方。

時計は差し替え、本物の 3 分を待たない。会話の文脈の量は `patrol` の `tokens` に置く。
"""

from __future__ import annotations

import dataclasses
import json
from datetime import datetime, timezone

import pytest
from ndf import identity
from ndf.checks import spec_model
from ndf.contracts import limits
from ndf.domains.relay import cli, cli_context, context_extension, context_records, hub, signals, wrapper
from ndf.domains.relay.context_thresholds import thresholds
from relay_children import rows_of

NOW = 1_795_000_000.0
CLAIM = {"NDF_RELAY_EXTENSION": "1"}
BLOCK = "/goal 続き"


def offer_of(environ):
    return context_extension.offer(environ, thresholds(environ, limits.value), limits.value)


@pytest.fixture
def conv(patrol, tmp_path, monkeypatch):
    """延長を出す中継の、作業の途中の会話（壁時計は `p.wall` を進める）。"""
    ident = dataclasses.replace(identity.load(), state_dir=tmp_path / "state")
    monkeypatch.setattr(cli_context, "_ai_caller", lambda environ: False)
    p = patrol(extension=offer_of(CLAIM), context_limit=450_000, children=4)
    p.wall = NOW
    p.w.wall = wrapper.WallClock(now=lambda: p.wall)
    p.sec.input_at = NOW - 60
    p.busy(0)
    monkeypatch.setattr(cli_context.time, "time", lambda: p.wall)
    monkeypatch.setattr(cli_context.identity, "load", lambda: ident)
    monkeypatch.setattr(cli_context.identity, "lock_held", lambda path: True)
    return p


def status(p) -> str:
    return context_extension.read_extension(p.w.dir)["status"]


def says(p, text: str, at: float) -> None:
    """会話が応答を終えた記録を足す。"""
    stamp = datetime.fromtimestamp(at, timezone.utc).isoformat()
    message = {"role": "assistant", "stop_reason": "end_turn", "content": [{"type": "text", "text": text}]}
    with p.w._transcript(p.sec).open("a", encoding="utf-8") as f:
        f.write(json.dumps({"type": "assistant", "timestamp": stamp, "message": message}, ensure_ascii=False) + "\n")


def cuts(p, at: float = NOW - 1) -> None:
    """会話が次のセグメントのブロックを書いて応答を終えた。"""
    says(p, f"区切る\n```ndf-next\n{BLOCK}\n```", at)
    assert signals.write_next(p.w.dir, p.sec.session_id, BLOCK, False, 0.1, p.sec.launch)


def run(capsys, *argv: str) -> dict:
    cli.main(["context", "extension", "t1", *argv])
    got = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert list(spec_model.result_validator("relay").iter_errors(got)) == []
    return got


def later(p, seconds: float):
    p.wall += seconds
    return p.later(seconds)


# --- 待ちの始まり ---


@pytest.mark.parametrize(("tokens", "block"), [(450_000, False), (400_000, True)])
def test_entering_a_switch_opens_a_three_minute_wait(conv, capsys, tokens, block):
    conv.tokens = tokens
    if block:
        cuts(conv)
    assert later(conv, 10).kind == "active"
    item = run(capsys)["items"][0]
    since, until = (datetime.fromisoformat(item[k]).timestamp() for k in ("since", "until"))
    assert (item["state"], item["context"], until - since) == ("waiting", tokens, 180)
    assert later(conv, 179).kind == "active" and len(conv.spawn.calls) == 1  # 期限までは子を替えない


@pytest.mark.parametrize(("tokens", "block"), [(449_999, False), (399_999, True)])
def test_below_the_values_there_is_no_wait(conv, tokens, block):
    conv.tokens = tokens
    if block:
        cuts(conv)
    step = later(conv, 10)
    assert step.kind == ("switch" if block else "active") and status(conv) == "ready"


# --- 延長する ---


def test_extending_raises_both_values_only_for_this_conversation(conv, capsys):
    conv.tokens = 460_000
    later(conv, 1)
    item = run(capsys, "--answer", "extend")["items"][0]
    assert (item["state"], item["decide_from"], item["limit"]) == ("extended", 500_000, 550_000)
    conv.tokens = 549_999
    assert later(conv, 600).kind == "active"
    conv.tokens = 550_000  # 延ばした後の上限では聞かずに引継ぎを頼む
    assert later(conv, 10).kind == "handover" and status(conv) == "extended"
    conv.busy(0)
    cuts(conv, conv.wall)
    assert later(conv, 10).kind == "switch"
    item = run(capsys)["items"][0]  # 切り替えた後の会話は元の値
    assert (item["state"], item["decide_from"], item["limit"], item["session_id"]) == ("ready", 400_000, 450_000, conv.sec.session_id)


def test_extending_at_a_cut_point_drops_the_block_and_tells_the_conversation_once(conv, capsys):
    conv.tokens = 410_000
    cuts(conv)
    later(conv, 1)
    run(capsys, "--answer", "extend")
    assert later(conv, 10).kind == "active"
    assert signals.read_next(conv.w.dir) is None and len(conv.sec.child.written) == 1
    assert b"550000" in conv.sec.child.written[0]
    cuts(conv, conv.wall + 1)  # 伝えた後にもう一度ブロックを書けば、今と同じく切り替える
    assert later(conv, 10).kind == "switch"


# --- 延長しない・時間切れ ---


@pytest.mark.parametrize("declined", [True, False])
@pytest.mark.parametrize("block", [True, False])
def test_declining_or_running_out_of_time_starts_the_usual_switch(conv, capsys, declined, block):
    conv.tokens = 460_000
    if block:
        cuts(conv)
    later(conv, 1)
    if declined:
        run(capsys, "--answer", "decline")
    step = later(conv, 5 if declined else 180)
    assert step.kind == ("switch" if block else "handover")
    assert step.prompt == BLOCK if block else "引継ぎ文書" in step.prompt


def test_a_conversation_that_moved_on_while_waiting_writes_the_handoff_again(conv):
    conv.tokens = 410_000
    cuts(conv)
    later(conv, 1)
    says(conv, "続きの作業をした", conv.wall + 60)
    assert later(conv, 180).kind == "handover" and signals.read_next(conv.w.dir) is None


def test_the_wait_ends_early_near_the_auto_compaction(conv):
    conv.tokens = 460_000
    later(conv, 1)
    conv.tokens = 550_000
    assert later(conv, 5).kind == "handover" and status(conv) == "expired"


# --- 断る ---


def test_a_second_extension_is_refused_with_the_reason(conv, capsys):
    conv.tokens = 460_000
    later(conv, 1)
    run(capsys, "--answer", "extend")
    later(conv, 1)
    got = run(capsys, "--answer", "extend")
    assert got["status"] == "stopped" and "1 回だけ" in got["summary"]


def test_an_answer_after_the_deadline_is_refused(conv, capsys):
    conv.tokens = 460_000
    later(conv, 1)
    conv.wall += 180
    assert run(capsys, "--answer", "extend")["status"] == "stopped" and status(conv) == "waiting"


def test_an_extension_over_the_auto_compaction_is_refused_and_never_waits(patrol, tmp_path):
    environ = {**CLAIM, "NDF_CONTEXT_LIMIT": "467001"}
    assert offer_of({**CLAIM, "NDF_CONTEXT_LIMIT": "467000"}).refused is None
    p = patrol(extension=offer_of(environ), context_limit=467_001)
    p.busy(0)
    p.tokens = 467_001
    assert p.later(10).kind == "handover"
    why = context_extension.take_reply(p.w.dir, True, lambda: NOW, 0)
    assert why is not None and "567001" in why


def test_an_ai_conversation_cannot_answer(conv, capsys, monkeypatch):
    conv.tokens = 460_000
    later(conv, 1)
    monkeypatch.undo()
    monkeypatch.setenv("CLAUDECODE", "1")
    assert run(capsys, "--answer", "extend")["status"] == "stopped" and status(conv) == "waiting"


def test_dropping_the_environment_does_not_hide_an_ai_caller(monkeypatch):
    monkeypatch.setattr(cli_context.procinfo, "first_claude", lambda pid: (10, 1))
    assert cli_context._ai_caller({})
    monkeypatch.setattr(cli_context.procinfo, "first_claude", lambda pid: None)
    assert not cli_context._ai_caller({})
    assert cli_context._ai_caller({"CODEX_THREAD_ID": "t"})  # Codex は親をたどらず、環境変数で見分ける


# --- 対象でない中継 ---


@pytest.mark.parametrize(
    "environ", [{}, {"NDF_RELAY_EXTENSION": ""}, *({**CLAIM, "NDF_RELAY_ROLE": r} for r in ("butler", "worker", "referee"))]
)
def test_unclaimed_wrappers_and_other_roles_switch_as_before(patrol, environ):
    p = patrol(extension=offer_of(environ), context_limit=450_000)
    p.busy(0)
    p.tokens = 450_000
    assert context_extension.read_extension(p.w.dir) == {} and p.later(10).kind == "handover"


@pytest.mark.parametrize("role", ["", "organizer", "secretary"])
def test_conversations_with_people_get_the_offer(role):
    assert offer_of({**CLAIM, "NDF_RELAY_ROLE": role}) == (400_000, 450_000, 100_000, 180.0, None)


def test_the_claim_reaches_the_spawned_wrapper_but_not_its_conversation(tmp_path, conv):
    env = {**conv.w.s.environ, **CLAIM}
    assert hub.spawn_env(env, tmp_path, "t1", {})["NDF_RELAY_EXTENSION"] == "1"
    assert hub.spawn_env(conv.w.s.environ, tmp_path, "t1", {})["NDF_RELAY_EXTENSION"] == ""
    assert "NDF_RELAY_EXTENSION" not in hub.session_env.child_env(env, tmp_path, None, decided=True)


# --- 記録 ---


@pytest.mark.parametrize(("answer", "event"), [("extend", "上限の延長"), ("decline", "延長を断った"), (None, "延長の時間切れ")])
def test_the_outcome_is_recorded_once_with_the_context(conv, capsys, answer, event):
    conv.tokens = 460_000
    later(conv, 1)
    if answer is not None:
        run(capsys, "--answer", answer)
    conv.tokens = 470_000
    later(conv, 1 if answer else 180)
    later(conv, 1)
    rows, broken = context_records.read(None, conv.w.s.environ)
    assert [(r["event"], r["context"], r["relay"]) for r in rows] == [(event, 470_000, True)] and broken == 0
    assert [r["status"] for r in rows_of(conv.w, "extension")][0] == "waiting"


def test_the_extension_survives_a_restart_and_a_new_session_id_of_the_same_conversation(conv):
    session = conv.sec.session_id
    assert context_extension.change(conv.w.dir, "ready", 0, status="extended")
    context_extension.begin_extension(conv.w.dir, session, conv.w.s.extension)
    assert status(conv) == "extended"
    moved = "11111111-2222-4333-8444-555555555555"
    conv.w._follow_session(conv.sec, moved)
    assert context_extension.read_extension(conv.w.dir)["session_id"] == moved and status(conv) == "extended"
