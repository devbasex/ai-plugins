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


def _stopped(ctx, pid=42):
    registry.write_state(
        registry.wrapper_dir(ctx.state_dir, "t1"), {"state": "stopped", "pid": pid, "reason": "メジャーバージョンが変わった"}
    )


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
    _stopped(ctx)
    assert hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": "s9", "after": 42, "redo_next": True}).ok
    assert _claude_args(ctx.tmux.commands[-1]) == [*KEPT, "--resume", "s9", "--", hub.REDO_NEXT_PROMPT]


def test_redo_next_needs_a_conversation(ctx):
    _register(ctx, REGISTERED)
    got = hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": None, "redo_next": True})
    assert (got.ok, got.cause, ctx.tmux.commands) == (False, "invalid", [])
    with pytest.raises(SystemExit):
        cli._parse(["restart", "t1", "--fresh", "--redo-next"])


def test_again_waits_for_the_stopped_wrapper_to_end(ctx, monkeypatch):
    # r8-8: --after の pid のラッパーが終わる途中なら、断らずに終わるのを待ってから起動する
    _register(ctx, REGISTERED)
    _stopped(ctx)
    fd = ctx.tmux.hold(registry.wrapper_dir(ctx.state_dir, "t1") / registry.LOCK_FILE)
    sleep = ctx.sleep

    def release(seconds):
        os.close(fd)
        monkeypatch.setattr(ctx, "sleep", sleep)
        sleep(seconds)

    monkeypatch.setattr(ctx, "sleep", release)
    got = hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": None, "after": 42})
    assert got.ok, got.summary
    assert len(ctx.tmux.commands) == 1


def test_again_on_a_stopped_wrapper_does_not_ask_tmux_first_and_keeps_the_state_on_failure(ctx, monkeypatch):
    # r6-6: 止まった対象の復旧は tmux の有無を先に聞かず、セッションを作れなければ止まった起動の状態を残す
    _register(ctx, REGISTERED)
    _stopped(ctx)
    monkeypatch.setattr(ctx.tmux, "has", lambda name: pytest.fail("tmux has-session を打った"))
    monkeypatch.setattr(ctx.tmux, "start", lambda *a: Done(False, "duplicate session: t1"))
    got = hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": None, "after": 42})
    assert (got.ok, got.cause) == (False, "precondition")
    assert registry.state_pid(registry.wrapper_dir(ctx.state_dir, "t1")) == 42


def test_an_empty_session_id_is_not_taken_as_fresh(ctx):
    # r5-8: 空の会話 ID で、対象に触れずに断る
    _register(ctx, REGISTERED)
    got = hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": ""})
    assert (got.ok, got.cause, ctx.tmux.commands) == (False, "invalid", [])
    with pytest.raises(SystemExit):
        cli._parse(["restart", "t1", "--resume", ""])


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
