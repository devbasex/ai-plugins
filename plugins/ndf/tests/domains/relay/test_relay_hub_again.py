"""リレーハブ: メジャーバージョンで止まった名前つきのラッパーを、登録時の権限の指定のまま続ける再起動（#5214 の r4-1・r4-5）。

`restart --resume <ID>`・`restart --fresh` は、登録簿の起動引数のうちすべてのセッションに付ける引数（`--disallowedTools`・
`--settings` など）を保ち、最初の入力と会話の選び方だけを今回の起動で差し替える。登録簿の起動引数は書き換えない。
"""

from __future__ import annotations

import json
import os

import pytest

from ndf.domains.relay import cli, hub, registry
from ndf.domains.relay.tmux import Done
from relay_hub_fakes import hub_context

KEPT = ["--disallowedTools", "Bash", "--settings", "/s.json"]
REGISTERED = [*KEPT, "--resume", "old", "-n", "lane", "最初の入力"]


@pytest.fixture
def ctx(tmp_path, hold_lock):
    c = hub_context(tmp_path, hold_lock)
    yield c
    c.tmux.close()


def _register(ctx, args):
    path = hub.hub_dir(ctx.state_dir) / registry.REGISTRY_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {"cwd": str(ctx.plugin_root), "args": args, "role": None, "plan": None, "seat": None}
    path.write_text(json.dumps({"version": 1, "entries": {"t1": entry}}), encoding="utf-8")


def _claude_args(command):
    return command[command.index("--") + 1 :]


@pytest.mark.parametrize(("resume", "tail"), [("s9", ["--resume", "s9"]), (None, [])])
def test_again_keeps_the_registered_permissions_and_leaves_the_registry_alone(ctx, resume, tail):
    _register(ctx, REGISTERED)
    got = hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": resume})
    assert got.ok, got.summary
    assert _claude_args(ctx.tmux.commands[-1]) == [*KEPT, *tail]
    assert registry.read_registry(hub.hub_dir(ctx.state_dir))["t1"]["args"] == REGISTERED


def _stopped(ctx, pid=42, session=None, cut=False):
    state = {"state": "stopped", "pid": pid, "reason": "メジャーバージョンが変わった", "session_id": session, registry.MAJOR_CUT: cut}
    registry.write_state(registry.wrapper_dir(ctx.state_dir, "t1"), state)


def test_again_leaves_a_running_wrapper_alone(ctx):
    # r5-1: 動いているラッパーを止めない（動いている会話の作業を利用者の承認なしに打ち切らない）
    _register(ctx, REGISTERED)
    assert hub.submit(ctx, {"kind": "restart", "name": "t1"}).ok
    got = hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": None})
    assert (got.ok, got.cause, len(ctx.tmux.commands), ctx.tmux.has("t1")) == (False, "refused", 1, True)
    assert "ndf relay stop t1" in got.summary


@pytest.mark.parametrize("resume", ["s9", None])
def test_sending_the_same_again_twice_keeps_the_first_wrapper(ctx, resume):
    # r5-2・r6-1: 同じ停止（--after）から打ち直しても、新しい会話を作らずに最初の結果を返す。起動したラッパーが終わった後も同じ
    _register(ctx, REGISTERED)
    _stopped(ctx)
    req = {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": resume, "after": 42}
    first = hub.submit(ctx, req)
    again = hub.submit(ctx, req)
    ctx.tmux.kill("t1")
    ended = hub.submit(ctx, req)
    assert (first.ok, again.ok, ended.ok, len(ctx.tmux.commands)) == (True, True, True, 1)
    assert first.items[0]["pid"] == again.items[0]["pid"] == ended.items[0]["pid"] is not None
    assert hub.AGAIN_KEY not in hub.listing(ctx)[0]


def test_a_different_again_from_the_same_stop_is_refused(ctx):
    _register(ctx, REGISTERED)
    _stopped(ctx)
    assert hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": None, "after": 42}).ok
    got = hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": "s9", "after": 42})
    assert (got.ok, got.cause, len(ctx.tmux.commands)) == (False, "refused", 1)


def test_again_after_another_stop_is_refused(ctx):
    # 停止の 1 行の pid が今の止まった起動と違えば、別の停止の案内なので起動しない
    _register(ctx, REGISTERED)
    _stopped(ctx, pid=7)
    got = hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": None, "after": 42})
    assert (got.ok, got.cause, ctx.tmux.commands) == (False, "refused", [])


def test_a_stale_after_on_a_running_wrapper_does_not_ask_to_stop_it(ctx):
    # r7-2: 古い停止の案内（pid の違う --after）では、動いている同じ名前のラッパーを止めるよう案内しない
    _register(ctx, REGISTERED)
    assert hub.submit(ctx, {"kind": "restart", "name": "t1"}).ok
    got = hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": None, "after": 42})
    assert (got.ok, got.cause, len(ctx.tmux.commands)) == (False, "refused", 1)
    assert "ndf relay stop" not in got.summary and "1001" in got.summary


def test_redo_next_resumes_the_conversation_with_a_fixed_instruction(ctx):
    # r8-1: カットポイントの続きは、ブロックを出した会話を続けて決まった指示を送る。ブロックの中身は引数に入らない
    _register(ctx, REGISTERED)
    _stopped(ctx, session="s9", cut=True)
    assert hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": "s9", "after": 42, "redo_next": True}).ok
    assert _claude_args(ctx.tmux.commands[-1]) == [*KEPT, "--resume", "s9", "--", hub.REDO_NEXT_PROMPT]


def test_redo_next_refuses_a_conversation_other_than_the_stopped_one(ctx):
    # r9-3: 止まった起動の会話と違う会話 ID には、ブロックの出し直しを頼まない
    _register(ctx, REGISTERED)
    _stopped(ctx, session="s1", cut=True)
    got = hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": "s9", "after": 42, "redo_next": True})
    assert (got.ok, got.cause, ctx.tmux.commands) == (False, "refused", [])
    # r10-2: 断りの文とリレーハブの記録に、渡した会話 ID と止まった起動の会話 ID を写さない
    log = (hub.hub_dir(ctx.state_dir) / hub.LOG_FILE).read_text(encoding="utf-8")
    assert not any(v in text for v in ("s1", "s9") for text in (got.summary, log))


def test_redo_next_refuses_a_stop_that_was_not_a_cut_point(ctx):
    # r10-1: pid と会話が同じでも、カットポイントでメジャーバージョンが違って止まった記録の無い停止（手で終えたなど）は断る
    _register(ctx, REGISTERED)
    _stopped(ctx, session="s9")
    got = hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": "s9", "after": 42, "redo_next": True})
    assert (got.ok, got.cause, ctx.tmux.commands) == (False, "refused", [])


@pytest.mark.parametrize(("resume", "after"), [(None, 42), ("s9", None)])
def test_redo_next_needs_a_conversation_and_the_stopped_pid(ctx, resume, after):
    # r10-1: --after が無いと、どの停止のブロックを出し直すかを確かめられないので断る
    _register(ctx, REGISTERED)
    _stopped(ctx, session="s9", cut=True)
    got = hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": resume, "after": after, "redo_next": True})
    assert (got.ok, got.cause, ctx.tmux.commands) == (False, "invalid", [])


@pytest.mark.parametrize("argv", [["--fresh", "--redo-next"], ["--resume", "s9", "--redo-next"], ["--after", "42", "--redo-next"]])
def test_redo_next_needs_resume_and_after_on_the_command_line(argv):
    with pytest.raises(SystemExit):
        cli._parse(["restart", "t1", *argv])


def test_the_hub_does_not_wait_for_an_exiting_wrapper_under_its_lock(ctx, hold_lock):
    # r9-5: リレーハブは終わる途中の対象を待たず、断りの項目を付けてすぐ返す（ほかの名前への要求を待たせない）
    _register(ctx, REGISTERED)
    _stopped(ctx)
    fd = hold_lock(registry.wrapper_dir(ctx.state_dir, "t1") / registry.LOCK_FILE)
    try:
        got = hub.handle(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": None, "after": 42})
    finally:
        os.close(fd)
    assert (got.ok, ctx.tmux.commands) == (False, [])
    assert [{k: v for k, v in i.items() if k != "wait"} for i in got.items] == [{"refusal": hub.EXITING, "name": "t1"}]


def test_again_waits_for_the_stopped_wrapper_to_end(ctx, monkeypatch):
    # r8-8・r9-5: --after の pid のラッパーが終わる途中なら、頼んだ側がリレーハブの排他の外で終わるのを待って送り直す。
    # r9-4: 待った後も対象のセッションを止めない
    _register(ctx, REGISTERED)
    _stopped(ctx)
    killed = []
    kill = ctx.tmux.kill
    monkeypatch.setattr(ctx.tmux, "kill", lambda name: (killed.append(name), kill(name))[1])
    fd = ctx.tmux.hold(registry.wrapper_dir(ctx.state_dir, "t1") / registry.LOCK_FILE)
    sleep = ctx.sleep

    def release(seconds):
        os.close(fd)
        monkeypatch.setattr(ctx, "sleep", sleep)
        sleep(seconds)

    monkeypatch.setattr(ctx, "sleep", release)
    got = hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": None, "after": 42})
    assert got.ok, got.summary
    assert (len(ctx.tmux.commands), killed) == (1, [])


def _exiting(ctx, monkeypatch, on_sleep):
    """t1 を終わる途中（錠と tmux のセッションが残る）にし、頼んだ側の眠りのたびに `on_sleep(回数, 錠の fd)` を呼ぶ。"""
    _register(ctx, REGISTERED)
    _stopped(ctx)
    fd = ctx.tmux.hold(registry.wrapper_dir(ctx.state_dir, "t1") / registry.LOCK_FILE)
    ctx.tmux.sessions["t1"] = None  # 錠は on_sleep が閉じる
    sleep, calls = ctx.sleep, []

    def hooked(seconds):
        calls.append(seconds)
        on_sleep(len(calls), fd)
        sleep(seconds)

    monkeypatch.setattr(ctx, "sleep", hooked)


def test_a_stop_while_waiting_cancels_the_again(ctx, monkeypatch):
    # r10-3: 終わるのを待つ間に同じ名前の stop が成功したら、送り直しは起動しない
    stopped = []

    def on_sleep(n, fd):
        if n == 1:
            os.close(fd)
            ctx.tmux.sessions.pop("t1")
            stopped.append(hub.submit(ctx, {"kind": "stop", "name": "t1"}).ok)

    _exiting(ctx, monkeypatch, on_sleep)
    got = hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": None, "after": 42})
    assert (stopped, got.ok, got.cause, ctx.tmux.commands) == ([True], False, "refused", [])


def test_again_waits_for_the_tmux_session_to_go_after_the_lock(ctx, monkeypatch):
    # r10-4: 錠が空いても tmux の同じ名前のセッションが残る間は送り直さない（duplicate session で復旧を落とさない）
    def on_sleep(n, fd):
        if n == 1:
            os.close(fd)
        if n == 3:
            ctx.tmux.sessions.pop("t1")

    _exiting(ctx, monkeypatch, on_sleep)
    start = ctx.tmux.start
    monkeypatch.setattr(
        ctx.tmux, "start", lambda name, *a: Done(False, f"duplicate session: {name}") if ctx.tmux.has(name) else start(name, *a)
    )
    got = hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": None, "after": 42})
    assert got.ok, got.summary


def test_the_resent_again_counts_the_lanes_read_again(ctx, monkeypatch):
    # r10-5: 送り直しの上限の判定は、待つ間に読み直した実行中の行を持つレーンで数える
    _exiting(ctx, monkeypatch, lambda n, fd: (os.close(fd), ctx.tmux.sessions.pop("t1")) if n == 1 else None)
    req = {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": None, "after": 42, "held": ["a", "b"]}
    got = hub.submit(ctx, req, lambda: {"held": [], "held_unknown": False})
    assert got.ok, got.summary


def test_again_on_a_stopped_wrapper_does_not_ask_tmux_first_and_keeps_the_state_on_failure(ctx, monkeypatch):
    # r6-6: 止まった対象の復旧は tmux の有無を先に聞かず、セッションを作れなければ止まった起動の状態を残す
    _register(ctx, REGISTERED)
    _stopped(ctx)
    monkeypatch.setattr(ctx.tmux, "has", lambda name: pytest.fail("tmux has-session を打った"))
    monkeypatch.setattr(ctx.tmux, "start", lambda *a: Done(False, "duplicate session: t1"))
    got = hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": None, "after": 42})
    assert (got.ok, got.cause) == (False, "precondition")
    assert registry.state_pid(registry.wrapper_dir(ctx.state_dir, "t1")) == 42


@pytest.mark.parametrize("blank", ["", "\x85", "\ufeff", "\x1c", " \u3000"])
def test_an_empty_session_id_is_not_taken_as_fresh(ctx, blank):
    # r5-8: 空の会話 ID で、対象に触れずに断る。r10-6: 空白の範囲は Python と ECMAScript の和（規約の正規表現と同じ文字の集合）
    _register(ctx, REGISTERED)
    got = hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": blank})
    assert (got.ok, got.cause, ctx.tmux.commands) == (False, "invalid", [])
    with pytest.raises(SystemExit):
        cli._parse(["restart", "t1", "--resume", blank])


def test_a_plain_restart_still_sends_the_registered_first_input(ctx):
    _register(ctx, REGISTERED)
    assert hub.submit(ctx, {"kind": "restart", "name": "t1"}).ok
    assert _claude_args(ctx.tmux.commands[-1]) == REGISTERED


def test_again_refuses_registered_args_it_cannot_split(ctx):
    _register(ctx, ["-p", "x"])
    got = hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": "s9"})
    assert (got.ok, got.cause, ctx.tmux.commands) == (False, "precondition", [])


def test_an_older_hub_refusing_the_again_kind_gets_the_request_again():
    # 旧版のハブは種別を知らずに断る。登録時の最初の入力を送り直す通常の再起動として処理させない
    refused = {"cause": "invalid", "summary": f"{hub.UNKNOWN_KIND}: {hub.RESTART_AGAIN}"}
    assert hub._unknown_to_older_hub({"kind": hub.RESTART_AGAIN}, refused)


@pytest.mark.parametrize(
    ("argv", "want"),
    [
        (["restart", "t1"], {"kind": "restart", "name": "t1"}),
        (["restart", "t1", "--resume", "s9"], {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": "s9", "after": None}),
        (["restart", "t1", "--fresh", "--after", "42"], {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": None, "after": 42}),
        (
            ["restart", "t1", "--resume", "s9", "--after", "42", "--redo-next"],
            {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": "s9", "after": 42, "redo_next": True},
        ),
    ],
)
def test_restart_options_choose_the_request(argv, want):
    assert cli.restart_request(cli._parse(argv)) == want


def test_restart_takes_after_only_with_resume_or_fresh():
    # --after は止まった起動からの復旧（--resume・--fresh）だけに付く。通常の restart に付ければ引数の誤りにする
    with pytest.raises(SystemExit):
        cli._parse(["restart", "t1", "--after", "42"])


def test_restart_takes_either_resume_or_fresh():
    with pytest.raises(SystemExit):
        cli._parse(["restart", "t1", "--resume", "s9", "--fresh"])
