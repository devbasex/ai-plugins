"""中継の子の claude に、自動圧縮の窓を `--autocompact` で渡す（#7023）。"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from ndf.adapters import claude
from ndf.contracts import facts, limits
from ndf.domains.relay import account_choice, auto_compact, claude_args, context_thresholds
from ndf.domains.relay.auto_compact import FLAG
from ndf.domains.run import secretary
from relay_children import FakeChild, rows_of, run_wrapper

WINDOW = 600_000
FLOOR = facts.row("cli-floors", "claude")["min_version"]


@pytest.fixture(autouse=True)
def installed_claude() -> None:
    """偽の claude のバージョンを読むので、conftest の差し替えを外す。"""


def _claude(folder: Path, version: str) -> Path:
    """`--version` に `version` を返す偽の claude を置いたディレクトリ。"""
    folder.mkdir()
    exe = folder / "claude"
    exe.write_text(f"#!/bin/sh\necho '{version}'\n", encoding="utf-8")
    exe.chmod(0o755)
    return folder


def _run(tmp_path: Path, version: str = f"{FLOOR} (Claude Code)", sections: int = 1, prepare=None, **changes):
    path = os.pathsep.join([str(_claude(tmp_path / "bin", version)), "/usr/bin", "/bin"])
    environ = {"NDF_STATE_HOME": str(tmp_path / "old"), "CLAUDE_CONFIG_DIR": str(tmp_path / "claude"), "PATH": path}
    children = [*(FakeChild([], 1) for _ in range(sections - 1)), FakeChild([], 0)]
    _, spawn, w = run_wrapper(tmp_path, children, prepare, environ=environ, **changes)
    return [argv for argv, _ in spawn.calls], w


def _windows(argv: list) -> list:
    return [v for o, v in claude_args.options(argv[1:]) if o == FLAG]


def test_the_three_defaults_are_a_set_in_the_limits_table():
    # 運用上限 < 自動圧縮の窓。窓の約 33,000 手前で動いても、運用上限が先に来る
    got = context_thresholds.thresholds({}, limits.value)
    assert (got.decide_from, got.limit, limits.value(context_thresholds.AUTO_COMPACT, "count")) == (400_000, 450_000, WINDOW)


def test_the_first_child_and_the_relaunched_child_get_the_window(tmp_path):
    # 最初の子にも、落ちた後に同じ会話を `--resume` で開き直した子にも渡る
    calls, _ = _run(tmp_path, sections=2)
    assert [argv[1] for argv in calls] == ["--session-id", "--resume"]
    assert [_windows(argv) for argv in calls] == [[str(WINDOW)], [str(WINDOW)]]


@pytest.mark.parametrize("mine", [("--autocompact", "200k"), ("--autocompact=200k",)])
def test_the_users_own_window_stays_alone(tmp_path, mine):
    (argv,), w = _run(tmp_path, args=mine)
    assert _windows(argv) == ["200k"]
    assert rows_of(w, "auto_compact")[0]["reason"] == "利用者の --autocompact"


def test_a_claude_whose_version_is_unreadable_starts_without_the_window(tmp_path):
    # 引数を受けると確かめられない claude には渡さず、起動は続ける
    (argv,), w = _run(tmp_path, version="unknown")
    assert _windows(argv) == []
    assert len(rows_of(w, "auto_compact")) == 1


def test_an_older_claude_of_the_metered_connection_starts_without_the_window(tmp_path):
    # 従量の接続が `PATH` で別の古い claude を指すなら、その claude のバージョンで決める（シェルの claude は新しい）
    env = {"PATH": str(_claude(tmp_path / "new", f"{FLOOR} (Claude Code)"))}
    old = str(_claude(tmp_path / "old-bin", "2.1.100 (Claude Code)"))
    assert auto_compact.unsent_reason((), account_choice.version_env(env, None), tmp_path) is None
    assert auto_compact.unsent_reason((), account_choice.version_env(env, ({"PATH": old}, True)), tmp_path) == auto_compact.UNVERIFIED


def test_the_resident_talk_of_ndf_run_goes_through_the_wrapper_and_gets_the_window(tmp_path):
    # `ndf run`・`ndf supervisor` が常駐させる会話の引数は、ラッパーを挟む起動になり、同じ窓が渡る
    call = claude.ClaudeCall("s", claude.Permission.TOOLS, tools="Read", readable=(tmp_path,))
    parsed = claude_args.parse(secretary.launch_args(call, "11111111-1111-4111-8111-111111111111", tmp_path / "turns", tmp_path), {}, True)
    assert parsed.passthrough is None
    (argv,), _ = _run(tmp_path, args=parsed.carried, first_args=parsed.first)
    assert _windows(argv) == [str(WINDOW)]
    settings = [json.loads(v) for o, v in claude_args.options(argv[1:]) if o == "--settings"]
    assert len(settings) == 1 and "Stop" in settings[0]["hooks"]
