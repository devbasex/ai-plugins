"""中継で同じ会話を開き直したときの続きの 1 文と、窓口の移り先（#6203 の受け入れ条件 1・2）。

偽の子と偽の時計は `tests/support/relay_children.py` にある。窓口の記録と前のラッパーの記録は、状態の保存先へ直接置く。値はすべて偽の値。
"""

from __future__ import annotations

import json

from ndf.domains.relay import queue_window, registry, signals, wrapper, wrapper_again
from relay_children import FakeChild, Spawner, clock_ticks, make_settings

W = "77777777-7777-4777-8777-777777777777"  # 前の中継の、窓口だった会話
X = "88888888-8888-4888-8888-888888888888"  # 前の中継が引き継いだ会話（実行し直した中継で開き直す）
OTHER = "99999999-9999-4999-8999-999999999999"  # 関係の無い中継の会話


def _run(tmp_path, children, prompt, markers=None, **changes):
    s = make_settings(tmp_path, **changes)
    spawn = Spawner(children, markers)
    w = wrapper.Wrapper(s, spawn=spawn, clock=clock_ticks())
    try:
        w.run(prompt)
    finally:
        for c in spawn.made + spawn.children:
            c.close()
    return spawn, s


def _window(state_dir, session, after=5):
    folder = queue_window.folder_of(state_dir)
    folder.mkdir(parents=True, exist_ok=True)
    signals.replace_json(folder / queue_window.WINDOW, {"session": session, "cwd": "/work/fake", "after": after, "at": 1.0})
    return folder


def _old_wrapper(state_dir, name, *sessions):
    d = registry.wrapper_dir(state_dir, name)
    d.mkdir(parents=True)
    for number, session in enumerate(sessions, 1):
        registry.append_log(d, {"kind": "section", "section": number, "session_id": session})


def _resumed(tmp_path, window_session):
    """前の中継（old）が W → X と引き継いだ後、X を `resume:` で開き直す。窓口の記録を返す。"""
    state = tmp_path / "state"
    folder = _window(state, window_session)
    _old_wrapper(state, "old", W, X)
    _old_wrapper(state, "other", OTHER)
    _, _ = _run(tmp_path, [FakeChild([], 0)], wrapper_again.CONTINUE_PROMPT, first_session=X, first_resume=True, again="resume")
    return queue_window.read_window(folder)


def test_resume_sends_the_continue_sentence_as_the_first_input(tmp_path):
    # 受け入れ条件 1: 開き直した会話の起動の引数の最後に続きの 1 文が載る（人が入力しなくても応答が始まる）
    spawn, _ = _run(tmp_path, [FakeChild([], 0)], wrapper_again.CONTINUE_PROMPT, first_session=X, first_resume=True, again="resume")
    ((argv, _),) = spawn.calls
    assert argv[1:3] == ["--resume", X] and argv[-1] == wrapper_again.CONTINUE_PROMPT


def test_reopening_the_conversation_that_took_over_the_window_moves_the_window(tmp_path):
    # 受け入れ条件 2: 窓口が同じ中継の前の会話（W）なら、開き直した会話（X）へ移り、打った所と待つ番号は残る
    got = _resumed(tmp_path, W)
    assert (got["session"], got["cwd"], got["after"]) == (X, "/work/fake", 5)


def test_a_window_of_an_unrelated_relay_is_left_alone(tmp_path):
    # 関係の無い中継の会話が窓口なら移さない
    assert _resumed(tmp_path, OTHER)["session"] == OTHER


def test_the_next_conversation_of_the_same_wrapper_takes_over_the_window(tmp_path):
    # 受け入れ条件 2: 同じラッパーで次の会話へ切り替えたときも、前の会話が窓口なら次の会話へ移る
    state = tmp_path / "state"
    folder = _window(state, W)
    spawn, _ = _run(tmp_path, [FakeChild([b"working\r\n"], None), FakeChild([], 0)], "最初", {0: "/goal 次"}, first_session=W)
    (first, _), (second, _) = spawn.calls
    assert first[2] == W and queue_window.read_window(folder)["session"] == second[2] != W


def test_without_a_window_nothing_is_written(tmp_path):
    _run(tmp_path, [FakeChild([], 0)], "最初", first_session=X, first_resume=True)
    assert not (queue_window.folder_of(tmp_path / "state") / queue_window.WINDOW).exists()


def test_broken_lines_in_an_old_log_do_not_stop_the_lookup(tmp_path):
    state = tmp_path / "state"
    _old_wrapper(state, "old", W, X)
    with (registry.wrapper_dir(state, "old") / registry.LOG_FILE).open("a", encoding="utf-8") as f:
        f.write("{broken\n" + json.dumps([1]) + "\n")
    assert registry.sessions_before(state, X) == {W}
