"""リレーハブ: メジャーバージョンで止まった名前つきのラッパーを、登録時の権限の指定のまま続ける再起動（#5214 の r4-1・r4-5）。

`restart --resume <ID>`・`restart --fresh` は、登録簿の起動引数のうちすべてのセッションに付ける引数（`--disallowedTools`・
`--settings` など）を保ち、最初の入力と会話の選び方だけを今回の起動で差し替える。登録簿の起動引数は書き換えない。
"""

from __future__ import annotations

import json

import pytest

from ndf.domains.relay import cli, hub, registry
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


def test_again_leaves_a_running_wrapper_alone(ctx):
    # r5-1: 動いているラッパーを止めない（動いている会話の作業を利用者の承認なしに打ち切らない）
    _register(ctx, REGISTERED)
    assert hub.submit(ctx, {"kind": "restart", "name": "t1"}).ok
    got = hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": None})
    assert (got.ok, got.cause, len(ctx.tmux.commands), ctx.tmux.has("t1")) == (False, "refused", 1, True)
    assert "ndf relay stop t1" in got.summary


@pytest.mark.parametrize("resume", ["s9", None])
def test_sending_the_same_again_twice_keeps_the_first_wrapper(ctx, resume):
    # r5-2: 応答を見失って同じ要求を打ち直しても、新しい会話を作らずに最初の結果を返す
    _register(ctx, REGISTERED)
    first = hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": resume})
    again = hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": resume})
    assert (first.ok, again.ok, len(ctx.tmux.commands)) == (True, True, 1)
    assert hub.AGAIN_KEY not in hub.listing(ctx)[0]


def test_a_different_again_on_the_restored_wrapper_is_refused(ctx):
    _register(ctx, REGISTERED)
    assert hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": None}).ok
    got = hub.submit(ctx, {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": "s9"})
    assert (got.ok, got.cause, len(ctx.tmux.commands)) == (False, "refused", 1)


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
        (["restart", "t1", "--resume", "s9"], {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": "s9"}),
        (["restart", "t1", "--fresh"], {"kind": hub.RESTART_AGAIN, "name": "t1", "resume": None}),
    ],
)
def test_restart_options_choose_the_request(argv, want):
    assert cli.restart_request(cli._parse(argv)) == want


def test_restart_takes_either_resume_or_fresh():
    with pytest.raises(SystemExit):
        cli._parse(["restart", "t1", "--resume", "s9", "--fresh"])
