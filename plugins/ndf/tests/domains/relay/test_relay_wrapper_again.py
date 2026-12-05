"""大きな版上げと再起動ループで止まったラッパーの 1 行の出し分け（#5250 の受け入れ条件 1〜7・9・10）。

設計書の「テスト設計」のうち、名前つきのラッパーの行・端末のラッパーの止まった時点の行・利用者の会話の指定を写さない行・
引数とパスを出さない行・再起動ループの行（子が終わった後の停止理由）を縛る。子は偽物で、起動先を新しいメジャーバージョンにして
止める。期待値は `wrapper.py` の定数と `again.format` から作る。
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from ndf.domains.relay import accounts, again, again_ticket, registry, signals, switch_decide, wrapper
from ndf.domains.relay.account_decide import Usage
from ndf.domains.relay.plugin_update import Target, Updated
from relay_children import LIMIT_LINE, VERSION, FakeChild, Spawner, clock_ticks, log_rows, make_settings, put_usages, register

SETTINGS_PATH = "/home/fake/secret-settings.json"
SECRET = "SECRET-PROMPT-fake-token-123"
USER_RESUME = "/home/fake/.claude/projects/x/old.jsonl"
USER_SESSION = "11111111-2222-4333-8444-555555555555"


@pytest.fixture(autouse=True)
def no_claude_version(monkeypatch):
    monkeypatch.setattr(wrapper.cli_floor, "require", lambda *a, **k: None)  # 手元の claude --version を打たない


def _same_target() -> Target:
    return Target(VERSION, Path("/cache/ndf") / VERSION)


def _same() -> Updated:
    return Updated("up_to_date", VERSION, VERSION, "新しいバージョンは無い", _same_target())


def _major_target(tmp_path) -> Target:
    return Target("12.0.0", tmp_path / "cache" / "12.0.0")


class Hands:
    """更新の手と確認の手の偽物（呼ばれた順に返す）。"""

    def __init__(self, updated=(), targets=()):
        self.updated, self.targets = list(updated), list(targets)

    def update(self):
        return self.updated.pop(0)

    def confirm(self):
        return self.targets.pop(0)


def _scene(tmp_path, at: str):
    """止まる時点ごとの (更新の手, 子, ブロック)。`relaunch2` は 2 つ目の会話の起動し直しで止まる。"""
    major = Updated("updated", VERSION, "12.0.0", "上げた", _major_target(tmp_path))
    working = FakeChild([b"working\r\n"], None)
    return {
        "start": (Hands([major]), [], None),
        "switch": (Hands([_same(), major]), [working], {0: "/goal 次"}),
        "relaunch": (Hands([_same()], [_major_target(tmp_path)]), [FakeChild([], 1)], None),
        "relaunch2": (Hands([_same(), _same()], [_major_target(tmp_path)]), [working, FakeChild([], 1)], {0: "/goal 次"}),
    }[at]


def _stop(tmp_path, hands, children, markers=None, prepare=None, prompt="最初の 1 行", **changes):
    s = make_settings(tmp_path, update=hands.update, confirm=hands.confirm, **changes)
    spawn = Spawner(children, markers)
    out = io.BytesIO()
    w = wrapper.Wrapper(s, spawn=spawn, clock=clock_ticks(), out=out)
    if prepare:
        prepare(s.state_dir)
    try:
        ended = w.run(prompt)
    finally:
        for c in spawn.made + spawn.children:
            c.close()
    return ended, spawn, w, out.getvalue().decode()


def _line(again_: str) -> str:
    return wrapper.MAJOR_CHANGED_LINE.format(own=VERSION, launched="12.0.0", again=again_)


def _run_text(value: str) -> str:
    return wrapper.MAJOR_AGAIN_RUN.format(again=value)


def _kept(w) -> dict:
    """止まったラッパーが預けた本文（ID のディレクトリは 1 つ）。"""
    (path,) = again_ticket.root(w.s.state_dir).glob(f"*/{again_ticket.BLOCK_FILE}")
    return json.loads(path.read_text(encoding="utf-8"))


def _new_text(w) -> str:
    """次の会話を始める文。値は止まったラッパーが預けた預かりの ID（`again.json`）を持つ。"""
    ticket = _kept(w)["ticket"]
    return _run_text(again.format("new", ticket)) + wrapper.MAJOR_AGAIN_PASTE


def _sid(spawn, index: int) -> str:
    return spawn.calls[index][0][2]


@pytest.mark.parametrize("at", ["start", "switch", "relaunch", "relaunch2"])
def test_a_named_wrapper_names_the_plan_resume_and_no_command_at_any_point(tmp_path, at):
    # 受け入れ条件 1・2・7: 名前つきのラッパーは時点によらず名前を含む 1 つの文で、打ち直すコマンドを名指さない
    hands, children, markers = _scene(tmp_path, at)
    environ = {**make_settings(tmp_path).environ, "NDF_RELAY_SPAWNED": "1"}
    ended, spawn, w, out = _stop(tmp_path, hands, children, markers, name="lane-a", environ=environ)
    line = _line(wrapper.MAJOR_AGAIN_NAMED.format(name="lane-a"))
    assert (ended.cause, ended.reason) == ("precondition", line) and out.count(line) == 1 and "lane-a" in line
    for word in ("ndf relay restart", "ndf relay spawn", "ndf relay run", again.NAME):
        assert word not in line
    assert registry.read_state(w.dir)["reason"] == line and log_rows(w)[-1]["reason"] == line


@pytest.mark.parametrize("at", ["start", "switch", "relaunch", "relaunch2"])
def test_a_terminal_wrapper_names_the_again_value_for_the_point(tmp_path, at):
    # 受け入れ条件 3・4・9: 最初の子の前は start、切り替えは new と貼る文、同じ会話は払い出した ID の値
    hands, children, markers = _scene(tmp_path, at)
    ended, spawn, w, out = _stop(tmp_path, hands, children, markers)
    expected = {
        "start": lambda: _run_text(again.format("start")),
        "switch": lambda: _new_text(w),
        "relaunch": lambda: _run_text(again.format("first:", _sid(spawn, 0))),
        "relaunch2": lambda: _run_text(again.format("resume", _sid(spawn, 1))),
    }[at]()
    assert (ended.cause, ended.reason) == ("precondition", _line(expected)) and out.count(_line(expected)) == 1
    assert "ndf relay run" not in ended.reason and "ndf-next" not in ended.reason.replace(wrapper.MAJOR_AGAIN_PASTE, "")
    assert registry.read_state(w.dir)["reason"] == ended.reason and log_rows(w)[-1]["reason"] == ended.reason
    if at == "switch":  # PR 5269 の r1-8: 切り替えのブロックを預け、止まる前の送り先（既定のログインは None）を添える
        # 既定のログインで動いていたので送り先は null（打ち直しは送り先を確かめられず、本文を送らない。r2-1）
        kept = _kept(w)
        assert (kept["block"], kept["target"]) == ("/goal 次", None) and not (w.dir / signals.NEXT_FILE).exists()


@pytest.mark.parametrize(
    ("kind", "session", "handover"),
    [("resume", USER_SESSION, None), ("first", None, "work-a"), ("new", USER_SESSION, None)],
    ids=["resume", "first-handover", "new"],
)
def test_a_retyped_wrapper_that_stops_before_its_first_child_names_the_same_value(tmp_path, kind, session, handover):
    # PR 5269 の r1-1: 打ち直した起動が最初の子の前に再び止まったら、start ではなく受けた値をそのまま出し直す
    value = again.format(kind, session, handover)
    if kind == "new":  # 新しい会話は更新の手で起動先を確かめる
        hands, changes = _scene(tmp_path, "start")[0], {}
    else:  # 同じ会話を開く値は確認の手で確かめる
        hands = Hands([], [_major_target(tmp_path)])
        changes = {"first_session": USER_SESSION, "first_resume": True, "handover": handover}
    ended, _, _, _ = _stop(tmp_path, hands, [], prompt="", again=kind, again_value=value, **changes)
    expected = _run_text(value) + (wrapper.MAJOR_AGAIN_PASTE if kind == "new" else "")
    assert ended.reason == _line(expected)


@pytest.mark.parametrize(("session", "resume"), [(USER_RESUME, True), (USER_SESSION, False)], ids=["resume-path", "session-id"])
def test_the_users_own_conversation_is_named_first_without_its_value(tmp_path, session, resume):
    # 受け入れ条件 9: 利用者が会話の指定に渡した値（記録のパス・UUID）を写さず first を名指す
    targets = [_same_target(), _major_target(tmp_path)] if resume else [_major_target(tmp_path)]
    hands = Hands([] if resume else [_same()], targets)
    # 記録のパスの --resume には最初の入力を付けない（中継のマーカーは会話の ID の形だけを受ける）
    ended, spawn, w, out = _stop(tmp_path, hands, [FakeChild([], 1)], prompt="", first_session=session, first_resume=resume)
    assert ended.reason == _line(_run_text(again.format("first"))) and session not in out


def _handover_once(monkeypatch):
    """子が動いていて引継ぎをまだ頼んでいない見回りで、引継ぎを頼む手を返す（文脈の量が上限を超えた形）。"""
    real = switch_decide.decide

    def decide(state):
        if state.child_alive and not state.handover_asked:
            return switch_decide.Step("handover", "文脈の量が上限を超えた", prompt=switch_decide.HANDOVER_PROMPT)
        return real(state)

    monkeypatch.setattr(wrapper.switch_decide, "decide", decide)


@pytest.mark.parametrize("registered", [True, False], ids=["work-a", "default-login"])
def test_a_stop_while_asking_for_the_handover_adds_the_account_name(tmp_path, monkeypatch, registered):
    # 受け入れ条件 10: 引継ぎを頼む手で止まったら、登録済みのアカウントのときだけ値に +handover:<名前> を付ける
    _handover_once(monkeypatch)
    if registered:
        register(tmp_path, "work-a")
    prepare = (lambda state: accounts.use(state, "work-a")) if registered else None
    hands = Hands([_same()], [_major_target(tmp_path)])
    ended, spawn, w, out = _stop(tmp_path, hands, [FakeChild([b"working\r\n"], None)], prepare=prepare)
    value = again.format("first:", _sid(spawn, 0), "work-a" if registered else None)
    assert ended.reason == _line(_run_text(value))
    assert "/ndf:restart" not in ended.reason and "ndf-next" not in ended.reason


def test_a_crash_after_the_handover_was_asked_does_not_add_the_account_name(tmp_path, monkeypatch):
    # 受け入れ条件 10: 引継ぎを頼んだ後の子の異常終了からの起動し直しは、引継ぎを頼む手ではないので +handover を付けない
    _handover_once(monkeypatch)
    register(tmp_path, "work-a")
    hands = Hands([_same()], [_same_target(), _major_target(tmp_path)])
    children = [FakeChild([b"working\r\n"], None), FakeChild([], 1)]
    ended, spawn, w, out = _stop(tmp_path, hands, children, prepare=lambda state: accounts.use(state, "work-a"))
    assert spawn.calls[1][0][-1] == switch_decide.HANDOVER_PROMPT
    assert ended.reason == _line(_run_text(again.format("first:", _sid(spawn, 0))))


@pytest.mark.parametrize("at", ["start", "switch", "relaunch", "relaunch2", "handover"])
def test_the_line_and_the_stop_reasons_carry_no_argument_values_or_paths(tmp_path, monkeypatch, at):
    # 受け入れ条件 5: 端末の 1 行・停止理由・wrapper.json の reason・log.jsonl の end の reason に引数の値と作業ディレクトリが出ない
    if at == "handover":
        _handover_once(monkeypatch)
        hands, children, markers = Hands([_same()], [_major_target(tmp_path)]), [FakeChild([b"working\r\n"], None)], None
    else:
        hands, children, markers = _scene(tmp_path, at)
    args = ("--settings", SETTINGS_PATH, "--disallowedTools", "Bash(rm:*)")
    ended, spawn, w, out = _stop(tmp_path, hands, children, markers, prompt=SECRET, args=args)
    texts = [out, ended.reason, registry.read_state(w.dir)["reason"], log_rows(w)[-1]["reason"]]
    for text in texts:
        for value in (SETTINGS_PATH, "Bash(rm:*)", SECRET, str(tmp_path)):
            assert value not in text


# ---------------------------------------------------------------- 再起動ループ（受け入れ条件 6）


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        self.now += 1.0
        return self.now


def _spin_run(tmp_path, children, markers=None, prepare=None, **changes):
    s = make_settings(tmp_path, spin=switch_decide.Spin(3, 120.0), **changes)
    spawn = Spawner(children, markers)
    out = io.BytesIO()
    w = wrapper.Wrapper(s, spawn=spawn, clock=Clock(), out=out)
    if prepare:
        prepare(w.dir, s.state_dir)
    try:
        ended = w.run("最初の 1 行")
    finally:
        for c in spawn.made + spawn.children:
            c.close()
    return ended, spawn, w, out.getvalue().decode()


def _assert_spin_reason(ended, code, hint, other):
    assert (ended.cause, ended.code) == ("spin", code)
    assert switch_decide.SPIN_REASON in ended.reason and ended.reason.endswith(hint) and other not in ended.reason
    assert ended.reason.index(switch_decide.SPIN_REASON) < ended.reason.index(hint)
    assert "/exit" not in ended.reason and "ndf-relay:" not in ended.reason


def test_a_switch_held_then_exited_names_only_the_new_conversation(tmp_path):
    # 受け入れ条件 6 (a): ブロックによる切り替えで保持に入り、子が /exit で終わると、停止理由は新しい会話の文だけを添える
    last = FakeChild([b""] * 10, 0)
    children = [FakeChild([], None), FakeChild([], None), last, FakeChild([], 0)]
    ended, spawn, w, shown = _spin_run(tmp_path, children, markers={0: "/goal 2", 1: "/goal 3", 2: "/goal 4"})
    resume = _run_text(again.format("resume", _sid(spawn, 2)))
    _assert_spin_reason(ended, 0, _new_text(w), resume)
    spin_line = wrapper.SPIN_LINE.format(
        seconds=120.0, count=3, again=wrapper.AGAIN_RUN.format(again=again.format("resume", _sid(spawn, 2)))
    )
    assert shown.count(spin_line) == 1 and wrapper.MAJOR_AGAIN_PASTE not in spin_line and resume not in spin_line


def test_an_account_switch_names_the_same_conversation_even_with_a_next_block(tmp_path):
    # 受け入れ条件 6 (b): 利用上限によるアカウントの切り替えで子が終わった後に当たると、next.json が残っていても会話を続ける文
    rows = [Usage("team", 50.0, 50.0, None, None, False), Usage("main", 5.0, 5.0, None, None, False)]
    store = register(tmp_path, "team", "main")

    def prepare(d, state):
        put_usages(store, rows)
        accounts.use(state, "team")

    children = [FakeChild([LIMIT_LINE], None) for _ in range(3)] + [FakeChild([LIMIT_LINE, b"", b""], 1), FakeChild([], 0)]
    for c in children:
        c.started = lambda *_: put_usages(store, rows)
    ended, spawn, w, _ = _spin_run(tmp_path, children, markers={3: "/goal 次"}, prepare=prepare)
    assert (w.dir / signals.NEXT_FILE).exists()
    # アカウントの切り替えは同じ会話を続ける（会話の番号は 1 のまま）ので、払い出した最初の会話の値になる
    _assert_spin_reason(ended, 1, _run_text(again.format("first:", _sid(spawn, 0))), wrapper.MAJOR_AGAIN_PASTE)
    assert not again_ticket.root(w.s.state_dir).exists()


def test_a_named_wrapper_adds_the_plan_resume_to_the_spin_reason(tmp_path):
    # PR 5269 の r1-6: 名前つきのラッパーは子が終わった後の停止理由に、計画の再開か元の起動を頼んだ人への確認の文を添える
    environ = {**make_settings(tmp_path).environ, "NDF_RELAY_SPAWNED": "1"}
    children = [FakeChild([], 1), FakeChild([], 1), FakeChild([], 1), FakeChild([], 0)]
    ended, spawn, w, _ = _spin_run(tmp_path, children, environ=environ)
    named = wrapper.MAJOR_AGAIN_NAMED.format(name=w.s.name)
    assert (ended.cause, ended.code) == ("spin", 1) and ended.reason.endswith(switch_decide.SPIN_REASON + named)
    assert again.NAME not in ended.reason


def _held(tmp_path, alive=True):
    """子が動いているセグメント 2 を持つラッパー（見回りを回さずに `_on_spin` と `_spin` を打つ）。"""
    w = wrapper.Wrapper(make_settings(tmp_path, spin=switch_decide.Spin(3, 120.0)), spawn=Spawner([]), clock=Clock(), out=io.BytesIO())
    child = FakeChild([], None if alive else 1)
    w.section = wrapper.Section(2, "22222222-3333-4444-8555-666666666666", None, child, "launch", started_at=0.0)
    return w, child


def test_the_hold_remembers_its_hand_and_forgets_it_when_lifted(tmp_path):
    # 受け入れ条件 6: 保持の間に子が終われば保持に入った手で選び、保持を下ろした後は後の手で選ぶ
    w, child = _held(tmp_path)
    try:
        sec = w.section
        assert w._on_spin(switch_decide.Step("spin", "r", spun="switch"), sec) is None and w.spin_from == "switch"
        w._on_spin(switch_decide.Step("spin", "r", spun="account"), sec)  # 保持の間の次の手では覚え直さない
        assert w.spin_from == "switch"
        w._spin(sec, 500.0)  # セグメントが閾値の秒に達して保持を下ろす
        assert (w.spin_held, w.spin_from) == (False, None)
        child.alive, child.exitstatus = False, 1
        ended = w._on_spin(switch_decide.Step("spin", "r", spun="account"), sec)
        assert ended.reason == "r" + _run_text(again.format("resume", sec.session_id))
        w.spin_from = "switch"
        ended = w._on_spin(switch_decide.Step("spin", "r"), sec)  # 保持の間に子が終わった（spun の無い spin）
        assert ended.reason == "r" + _new_text(w)
    finally:
        child.close()


def test_spin_reasons_end_up_in_the_state_and_the_log(tmp_path):
    # 受け入れ条件 7: 停止理由は wrapper.json と log.jsonl の end の行に同じ文で残る（形は変わらない）
    children = [FakeChild([], 1), FakeChild([], 1), FakeChild([], 1), FakeChild([], 0)]
    ended, spawn, w, _ = _spin_run(tmp_path, children)
    assert registry.read_state(w.dir)["reason"] == ended.reason == log_rows(w)[-1]["reason"]


def test_a_switch_that_cannot_deposit_keeps_the_next_block(tmp_path, monkeypatch):
    # PR 5269 の r2-4: 預けられなければ next.json を残し、そこから貼る続け方を出す
    def broken(*a, **k):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(wrapper.again_ticket, "deposit", broken)
    hands, children, markers = _scene(tmp_path, "switch")
    ended, spawn, w, out = _stop(tmp_path, hands, children, markers)
    kept = w.dir / signals.NEXT_FILE
    assert kept.exists() and json.loads(kept.read_text(encoding="utf-8"))["block"] == "/goal 次"
    assert str(kept) in ended.reason and wrapper.MAJOR_AGAIN_PASTE not in ended.reason


class _Pty:
    """書けるバイト数を順に返す擬似端末（None は子が止まった EIO）。"""

    def __init__(self, sizes):
        self.sizes, self.got = list(sizes), b""

    def write(self, data):
        n = self.sizes.pop(0)
        if n is None:
            raise OSError(5, "Input/output error")
        self.got += data[:n]
        return n


def test_held_input_is_written_whole_or_reported_unsent():
    # PR 5269 の r4-5: 部分的に書けた残りは書き足し、払い出しの直後に子が止まって書けなければ偽（預かりを消さずに貼り方を出す）
    whole = _Pty([3, 100, 100])
    assert wrapper.Wrapper._type_all(whole, [b"hello", b"!"]) and whole.got == b"hello!"
    cut = _Pty([2, None])
    assert not wrapper.Wrapper._type_all(cut, [b"hello"]) and cut.got == b"he"
    assert not wrapper.Wrapper._type_all(_Pty([0]), [b"x"])
