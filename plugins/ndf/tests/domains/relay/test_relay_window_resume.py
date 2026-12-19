"""計画の窓口の会話を入力待ちのまま止めて開き直したとき、人が打たなくても計画の見張りが付く（#6528 の受け入れ条件 1・3・4）。

偽の子と偽の時計は `tests/support/relay_children.py` にある。窓口の記録は状態の保存先へ直接置く。値はすべて偽の値。
"""

from __future__ import annotations

import pytest

from ndf.adapters import cli_floor
from ndf.contracts import limits
from ndf.domains.relay import queue_window, signals, wrapper, wrapper_launch
from relay_children import FakeChild, Spawner, clock_ticks, make_settings

W = "77777777-7777-4777-8777-777777777777"  # 窓口の会話
OTHER = "99999999-9999-4999-8999-999999999999"  # 窓口でない会話


@pytest.fixture
def registered(monkeypatch):
    """子の claude のバージョンを一覧に無いバージョンにし、計画の見張りの登録を渡す起動にする（#6506）。"""
    real = limits.texts
    monkeypatch.setattr(limits, "texts", lambda name, key: () if name == "cache.rewake" else real(name, key))
    monkeypatch.setattr(cli_floor, "resolve", lambda argv0, env=None, cwd=None: "/opt/claude/2.1.346/claude")
    monkeypatch.setattr(wrapper_launch, "recorded_version", lambda exe, env, cwd: "2.1.346")


def _window(state_dir, session):
    folder = queue_window.folder_of(state_dir)
    folder.mkdir(parents=True, exist_ok=True)
    signals.replace_json(folder / queue_window.WINDOW, {"session": session, "cwd": "/work/fake", "after": 5, "at": 1.0})
    return folder


def _resume(tmp_path, session, prompt=""):
    """`session` の会話を最初の入力なしで開き直す。（起動の引数, 子の環境, 窓口の記録）を返す。"""
    folder = _window(tmp_path / "state", W)
    spawn = Spawner([FakeChild([], 0)])
    w = wrapper.Wrapper(make_settings(tmp_path, first_session=session, first_resume=True), spawn=spawn, clock=clock_ticks())
    try:
        w.run(prompt)
    finally:
        for c in spawn.made + spawn.children:
            c.close()
    ((argv, env),) = spawn.calls
    return argv, env, queue_window.read_window(folder)


def test_resuming_the_window_without_input_sends_the_resume_sentence_and_records_the_watch(tmp_path, registered):
    # 受け入れ条件 1・4: 窓口の会話は最初の入力に 1 文が載って応答する（Stop の起床の hook が見張りを張る）。watched は登録を渡した真
    argv, env, got = _resume(tmp_path, W)
    assert argv[1:3] == ["--resume", W] and argv[-1] == queue_window.RESUME_PROMPT
    assert env["NDF_RELAY_REWAKE"] == signals.WATCH_ONLY
    assert (got["session"], got["after"], got[queue_window.WATCHED]) == (W, 5, True)


def test_resuming_the_window_without_the_registration_records_no_watch(tmp_path):
    # 受け入れ条件 4: 登録を渡せなかった起動では watched は偽（付いたと示さない）
    _, env, got = _resume(tmp_path, W)
    assert "NDF_RELAY_REWAKE" not in env and got[queue_window.WATCHED] is False


def test_resuming_another_conversation_adds_no_input_and_leaves_the_window(tmp_path, registered):
    # 受け入れ条件 3: 窓口でない会話の再開では、余分な入力も窓口の記録の書き換えも足さない
    argv, _, got = _resume(tmp_path, OTHER)
    assert queue_window.RESUME_PROMPT not in argv and argv[-1] != queue_window.RESUME_PROMPT
    assert got == {"session": W, "cwd": "/work/fake", "after": 5, "at": 1.0}


def test_resuming_the_window_with_an_input_keeps_that_input(tmp_path, registered):
    # 人や中継が入力を渡したときは、その入力だけを送る（2 つ目の入力を足さない）
    argv, _, _ = _resume(tmp_path, W, "続けて")
    assert argv[-1] == "続けて" and queue_window.RESUME_PROMPT not in argv
