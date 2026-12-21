"""引継ぎ文書を書かせ、終わりを待つ口（`ndf relay handoff`。#6609・切り替えて人の入力まで待たせる `--switch --hold` は #6850）。

ラッパーの側（区切りで同じ会話へ入力する）は見回りの `patrol` で、待つ側（頼む・進み・結果）は `ndf relay handoff` を打って確かめる。
待つ側の時計と眠りは偽物に替え、眠るたびに「ラッパーと会話」の代わりの手を進める（本物の時間を待たない）。
"""

from __future__ import annotations

import io
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

import pytest
from ndf import identity
from ndf.adapters import cli_floor
from ndf.checks import spec_model
from ndf.domains.hooks import main as hook_main
from ndf.domains.hooks import queue_watch, rewake
from ndf.domains.relay import cli, cli_handoff, handoff_ask, hub, queue_window, registry, signals, wrapper, wrapper_launch

NOW = 1_795_000_000.0
WAIT = 120.0
ITEM_KEYS = {"name", "role", "state", "done", "handoff", "updated_at", "reason"}


def _stamp(at: float) -> str:
    return datetime.fromtimestamp(at, timezone.utc).isoformat().replace("+00:00", "Z")


def _append(path: Path, *rows: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def _reply(at: float, stop: Optional[str] = "end_turn", content: Optional[list] = None) -> dict:
    """会話の記録の応答 1 行（`stop` が None なら道具の途中）。"""
    body = content if content is not None else [{"type": "text", "text": "済んだ"}]
    return {"type": "assistant", "timestamp": _stamp(at), "message": {"role": "assistant", "stop_reason": stop, "content": body}}


def _user(at: float, text: str) -> dict:
    return {"type": "user", "timestamp": _stamp(at), "message": {"role": "user", "content": text}}


def _repo(root: Path) -> Path:
    """メインディレクトリ（`.git` と引継ぎ文書の保存先を持つ）を作り、引継ぎ文書の保存先を返す。"""
    (root / ".git").mkdir(parents=True, exist_ok=True)
    folder = root / identity.FIXED_WORDS["ndf_settings_dir"] / "handoff"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _write_doc(transcript: Path, doc: Path, at: float, tool: str = "Write") -> None:
    """会話が頼む 1 行を受け、`tool` で引継ぎ文書を書いた記録と、文書の実際の更新（時刻 `at`）を残す。"""
    _append(
        transcript,
        _user(at, handoff_ask.PROMPT),
        _reply(at, "tool_use", [{"type": "tool_use", "id": "t1", "name": tool, "input": {"file_path": str(doc)}}]),
    )
    doc.write_text("---\npurpose: x\n---\n", encoding="utf-8")
    os.utime(doc, (at, at))


# --- ラッパー: 区切りで同じ会話へ入力する ---


@pytest.fixture
def ready(patrol, tmp_path):
    """応答を終えて入力を待つ子のラッパー（壁時計は NOW）。"""
    p = patrol()
    p.w.wall = wrapper.WallClock(now=lambda: NOW)
    p.sec.input_at = NOW - 60
    _append(p.w._transcript(p.sec), _reply(NOW - 30))
    return p


def _typed(p) -> bool:
    return wrapper.Wrapper.typed(handoff_ask.PROMPT) in p.sec.child.written


def test_a_conversation_waiting_for_input_gets_the_request_in_the_same_conversation(ready):
    p = ready
    session, spawned = p.sec.session_id, len(p.spawn.calls)
    handoff_ask.ask_conversation(p.w.dir, "a1", NOW, NOW + WAIT)
    p.look()
    assert p.sec.child.written[-1] == wrapper.Wrapper.typed(handoff_ask.PROMPT)  # 貼り付けの括りと改行で送る
    assert handoff_ask.asked_at(p.w.dir, "a1") == NOW
    # 子を起動し直さず、同じ会話が続く
    assert len(p.spawn.calls) == spawned and p.sec.session_id == session and p.sec.child.alive
    p.look()
    assert p.sec.child.written.count(wrapper.Wrapper.typed(handoff_ask.PROMPT)) == 1  # 同じ試行は 1 回だけ入力する


def test_a_conversation_in_the_middle_of_a_reply_is_asked_only_at_the_break(ready):
    p = ready
    transcript = p.w._transcript(p.sec)
    _append(transcript, _user(NOW - 20, "続けて"), _reply(NOW - 10, "tool_use", [{"type": "tool_use", "id": "x", "name": "Bash"}]))
    p.sec.input_at = NOW - 20
    handoff_ask.ask_conversation(p.w.dir, "a1", NOW, NOW + WAIT)
    p.look()
    assert not _typed(p) and handoff_ask.asked_at(p.w.dir, "a1") is None  # 応答の途中には入力しない
    _append(transcript, _reply(NOW - 5))  # 応答が終わった（区切り）
    p.look()
    assert _typed(p)


def test_an_open_question_or_a_past_deadline_is_not_a_break(ready):
    p = ready
    from relay_children import open_question

    open_question(p)
    handoff_ask.ask_conversation(p.w.dir, "a1", NOW, NOW + WAIT)
    p.w._handoff_step()
    assert not _typed(p)
    (p.w.dir / "question.json").unlink()
    handoff_ask.ask_conversation(p.w.dir, "a2", NOW - WAIT, NOW - 1)  # 待つ側が諦めた後の頼みは入力しない
    p.w._handoff_step()
    assert not _typed(p)


# --- ラッパー: 引継ぎの後に会話を切り替え、人の入力まで待つ（#6850） ---


@pytest.fixture
def holding(tmp_path, monkeypatch, patrol):
    """計画の窓口の会話が `--switch --hold` の頼みを受けて引継ぎ文書を書き、応答を終えた所（まだ切り替えていない）。"""
    monkeypatch.setattr(cli_floor, "resolve", lambda argv0, env=None, cwd=None: "/opt/claude/2.1.346/claude")
    monkeypatch.setattr(wrapper_launch, "recorded_version", lambda exe, env, cwd: "2.1.346")  # 計画の見張りの登録を渡す
    p = patrol(record=False)
    p.w.wall = wrapper.WallClock(now=lambda: NOW)
    p.sec.input_at = NOW - 60
    p.folder = queue_window.folder_of(p.w.s.state_dir)
    p.folder.mkdir(parents=True)
    queue_window.claim(p.folder, p.sec.session_id, tmp_path, 5)
    monkeypatch.setattr(queue_watch, "queue_folder", lambda: p.folder)
    p.busy(0)
    transcript = p.w._transcript(p.sec)
    _append(transcript, _reply(NOW - 30))
    handoff_ask.ask_conversation(p.w.dir, "a1", NOW, NOW + WAIT, hold=True)
    p.look()
    assert _typed(p)
    p.doc = _repo(tmp_path) / "org.md"
    _write_doc(transcript, p.doc, NOW + 1)
    p.end_reply = lambda: _append(transcript, _reply(NOW + 2))
    return p


def _wait_of_plan(monkeypatch) -> list[list[str]]:
    """計画の出来事がもう起きている `ndf supervisor --wait` の代わり。張られた引数を残す。"""
    argvs: list[list[str]] = []

    class Wait:
        def communicate(self, timeout=None):
            return json.dumps({"summary": "人に問う: #1", "metrics": {"last_seq": 7}}), None

        def poll(self):
            return 0

    monkeypatch.setattr(queue_watch, "_open_wait", lambda argv, cwd: argvs.append(argv) or Wait())
    return argvs


def _stop_hook(p, env: dict, session: str) -> int:
    """会話 `session` の Stop の起床の hook（2 なら会話を起床させる）。"""
    payload = {"session_id": session, "transcript_path": str(p.w._transcript(p.sec)), "background_tasks": []}
    return rewake.run([], io.StringIO(json.dumps(payload)), io.StringIO(), env)


def _prompt_hook(p, monkeypatch, tmp_path, text: str) -> str:
    """人の文 `text` が届いたときの UserPromptSubmit の hook が、会話へ足す文（無ければ空）。"""
    for key, value in p.spawn.calls[-1][1].items():
        monkeypatch.setenv(key, value)
    sid = p.sec.session_id
    payload = {"session_id": sid, "cwd": str(tmp_path), "hook_event_name": "UserPromptSubmit", "prompt": text}
    out = io.StringIO()
    assert hook_main.run_entry(["entry.py", "claude", "UserPromptSubmit"], io.StringIO(json.dumps(payload)), out) == 0
    got = json.loads(out.getvalue()) if out.getvalue().strip() else {}
    assert got.get("decision") != "block"  # 人の文は止めずにそのまま会話へ入る
    return got.get("hookSpecificOutput", {}).get("additionalContext", "")


def test_hold_switches_after_the_document_and_the_new_conversation_stays_silent(holding, monkeypatch):
    p = holding
    old, old_env, spawned = p.sec.session_id, p.spawn.calls[-1][1], len(p.spawn.calls)
    p.look()
    assert p.sec.session_id == old  # 文書を書いても、応答の途中では切り替えない
    p.end_reply()
    p.busy(1)
    p.look()
    assert p.sec.session_id == old  # バックグラウンドの作業が残る間は切り替えない
    p.busy(0)
    p.look()
    argv = p.spawn.calls[-1][0]
    new = p.sec.session_id
    assert len(p.spawn.calls) == spawned + 1 and new != old
    assert argv[1:3] == ["--session-id", new] and argv[-2:] == ["--model", "x"]  # 最初の入力を渡さない
    assert signals.held_doc(p.w.dir) == str(p.doc.resolve())
    # 待つ間に計画の出来事が起きても、前の会話の見張りは起床させず、新しい会話は入力を受けない
    waits = _wait_of_plan(monkeypatch)
    assert _stop_hook(p, old_env, old) == 0 and waits == []
    p.tokens = 900_000  # ふつうなら引継ぎを頼む文脈の量・起動し直す止まりの秒でも、待つ会話へは何もしない
    for _ in range(3):
        assert p.later(2000.0).kind == "hold"
    assert len(p.spawn.calls) == spawned + 1 and p.sec.child.written == [] and p.state()[0] == "waiting"


def test_a_held_child_that_crashed_is_started_again_without_input(holding):
    p = holding
    p.end_reply()
    p.look()
    held = p.sec.session_id
    p.sec.child.alive, p.sec.child.exitstatus = False, 1
    p.look()
    argv = p.spawn.calls[-1][0]
    assert argv[1:3] == ["--session-id", held] and argv[-2:] == ["--model", "x"]
    assert p.look().kind == "hold"


def test_the_first_human_text_continues_from_the_document_and_the_watch_returns(holding, monkeypatch, tmp_path):
    p = holding
    p.end_reply()
    p.look()
    waits = _wait_of_plan(monkeypatch)
    # 人の文は端末からそのまま子へ渡り、hook が続ける引継ぎ文書を添える
    read_fd, write_fd = os.pipe()
    p.w.stdin_fd = read_fd
    os.write(write_fd, "続きを頼む\r".encode())
    p.look()
    p.w.stdin_fd = None
    os.close(read_fd)
    os.close(write_fd)
    assert p.sec.child.written == ["続きを頼む\r".encode()]
    assert str(p.doc.resolve()) in _prompt_hook(p, monkeypatch, tmp_path, "続きを頼む")
    assert str(p.doc.resolve()) not in _prompt_hook(p, monkeypatch, tmp_path, "次")  # 渡すのは最初の 1 回だけ
    assert p.look().kind == "active" and p.state()[0] == "running"
    # 待つ側が頼みを消さずに落ちていても、応答を終えた会話をもう一度切り替えない
    spawned = len(p.spawn.calls)
    p.busy(0)
    _append(p.w._transcript(p.sec), _reply(NOW + 60))
    assert p.look().kind == "active" and len(p.spawn.calls) == spawned
    # 応答して止まると、窓口を引き継いだ会話に、前の会話の続きの番号から見張りが付く
    assert _stop_hook(p, p.spawn.calls[-1][1], p.sec.session_id) == 2
    assert waits[0][1:] == ["supervisor", "--wait", "--after", "5"]


def test_a_request_given_up_by_the_waiter_does_not_switch(holding):
    p = holding
    handoff_ask.drop_request(p.w.dir, "a1")
    p.end_reply()
    spawned = len(p.spawn.calls)
    p.look()
    assert len(p.spawn.calls) == spawned and signals.held_doc(p.w.dir) is None


# --- 済んだかの判定: 返事の文でなく文書の更新で決める ---


def test_done_is_decided_by_the_updated_document_not_by_the_reply(tmp_path):
    folder = _repo(tmp_path / "repo")
    transcript, doc = tmp_path / "t.jsonl", folder / "organizer.md"
    # 「書いた」と返事をしただけでは済まない
    _append(transcript, _user(NOW, handoff_ask.PROMPT), _reply(NOW + 1, content=[{"type": "text", "text": "引継ぎ文書を書きました"}]))
    assert handoff_ask.written_doc(str(transcript), str(tmp_path / "repo"), NOW, 65536) is None
    # Write の記録があっても、ファイルが頼んだ時刻より前のままなら済まない
    _write_doc(transcript, doc, NOW - 100)
    assert handoff_ask.written_doc(str(transcript), str(tmp_path / "repo"), NOW, 65536) is None
    # 引継ぎ文書の保存先の外のファイルを書いても済まない
    other = tmp_path / "repo" / "notes.md"
    _write_doc(transcript, other, NOW + 5)
    assert handoff_ask.written_doc(str(transcript), str(tmp_path / "repo"), NOW, 65536) is None
    _write_doc(transcript, doc, NOW + 5, tool="Edit")
    assert handoff_ask.written_doc(str(transcript), str(tmp_path / "repo"), NOW, 65536) == (str(doc.resolve()), NOW + 5)


# --- 待つ側: ndf relay handoff ---


class World:
    """名前つきのラッパーと会話の代わり。待つ側が眠るたびに、各会話の `act` を 1 回進める。"""

    def __init__(self, tmp_path: Path, monkeypatch, hold_lock):
        self.now = NOW
        self.state_dir = identity.load().state_dir
        self.repo = tmp_path / "repo"
        self.folder = _repo(self.repo)
        self.tmp = tmp_path
        self.acts: dict[str, Callable[[Path, Path], None]] = {}
        self.fds: list[int] = []
        self.hold_lock = hold_lock
        clock = self

        class FakeTime:
            @staticmethod
            def time() -> float:
                return clock.now

            @staticmethod
            def sleep(seconds: float) -> None:
                clock.now += seconds
                for name, act in clock.acts.items():
                    act(registry.wrapper_dir(clock.state_dir, name), clock.tmp / f"{name}.jsonl")

        monkeypatch.setattr(cli_handoff, "time", FakeTime)

    def wrapper(
        self,
        name: str,
        act: Callable[[Path, Path], None],
        role: Optional[str] = None,
        running: bool = True,
        state: Optional[dict] = None,
    ) -> None:
        directory = registry.wrapper_dir(self.state_dir, name)
        directory.mkdir(parents=True, exist_ok=True)
        if running:
            self.fds.append(self.hold_lock(directory / registry.LOCK_FILE))
        transcript = self.tmp / f"{name}.jsonl"
        _append(transcript, _reply(NOW - 30))
        # 既定は引継ぎの頼みを受けるラッパー（`state` で状態を替えると古いラッパーになる）
        base = {"name": name, "state": "running", "cwd": str(self.repo), "transcript": str(transcript), "handoff_features": ["ask", "hold"]}
        registry.write_state(directory, base if state is None else {**base, **state})
        hub_dir = hub.hub_dir(self.state_dir)
        entries = registry.read_registry(hub_dir)
        if role is not None:
            entries[name] = {"role": role}
            hub_dir.mkdir(parents=True, exist_ok=True)
            registry.save_registry(hub_dir, entries)
        self.acts[name] = act

    def writes(self, doc_name: str) -> Callable[[Path, Path], None]:
        """区切りで頼みを受け、引継ぎ文書 `doc_name` を書く会話（無ければ新しく作る）。"""

        def act(directory: Path, transcript: Path) -> None:
            got = handoff_ask.read_request(directory)
            if got is None or handoff_ask.asked_at(directory, got["attempt"]) is not None:
                return
            handoff_ask.write_asked(directory, got["attempt"], self.now)
            _write_doc(transcript, self.folder / doc_name, self.now + 1)

        return act

    def close(self) -> None:
        for fd in self.fds:
            os.close(fd)


@pytest.fixture
def world(tmp_path, monkeypatch, hold_lock):
    w = World(tmp_path, monkeypatch, hold_lock)
    yield w
    w.close()


def silent(directory: Path, transcript: Path) -> None:
    """応答の途中のまま区切りの来ない会話（頼みを入力しない）。"""


def test_a_new_document_is_created_and_the_result_carries_its_place_and_time(world, capsys, last_result):
    world.wrapper("org", world.writes("org.md"), role="organizer")
    assert not (world.folder / "org.md").exists()
    assert cli.main(["handoff", "org", "--wait", str(WAIT)]) == 0
    got = last_result(capsys.readouterr().out)
    row = got["items"][0]
    assert (row["name"], row["role"], row["done"], row["state"]) == ("org", "organizer", True, handoff_ask.DONE)
    assert row["handoff"] == str((world.folder / "org.md").resolve()) and row["updated_at"] is not None
    assert not (registry.wrapper_dir(world.state_dir, "org") / handoff_ask.REQUEST_FILE).exists()  # 待ちを終えたら頼みを消す


def test_one_silent_conversation_does_not_lose_the_others(world, capsys, last_result):
    world.wrapper("butler", world.writes("butler.md"), role="butler")
    world.wrapper("org", world.writes("org.md"), role="organizer")
    world.wrapper("stuck", silent)
    world.wrapper("gone", silent, running=False)  # 錠を持たない（動いていない）ラッパーは --all に入らない
    assert cli.main(["handoff", "--all", "--wait", str(WAIT)]) != 0
    got = last_result(capsys.readouterr().out)
    rows = {r["name"]: r for r in got["items"]}
    assert set(rows) == {"butler", "org", "stuck"}
    assert rows["butler"]["done"] and rows["org"]["done"]
    assert rows["stuck"]["state"] == handoff_ask.NOT_DONE and not rows["stuck"]["done"]
    assert rows["stuck"]["reason"] == handoff_ask.NO_BREAK.format(wait=WAIT)  # 上限までに区切りが来なかった
    assert got["cause"]["kind"] == "incomplete" and [g["name"] for g in got["gaps"]] == ["stuck"]
    assert world.now <= NOW + WAIT + 1  # 上限を過ぎて待たない


def test_asked_but_not_written_by_the_deadline_is_not_done(world, capsys, last_result):
    def asked_only(directory: Path, transcript: Path) -> None:
        got = handoff_ask.read_request(directory)
        if got is not None:
            handoff_ask.write_asked(directory, got["attempt"], world.now)

    world.wrapper("org", asked_only)
    assert cli.main(["handoff", "org", "--wait", "5"]) != 0
    row = last_result(capsys.readouterr().out)["items"][0]
    assert (row["done"], row["handoff"], row["reason"]) == (False, None, handoff_ask.NOT_WRITTEN.format(wait=5.0))


def test_a_named_wrapper_that_is_not_running_is_not_done_without_waiting(world, capsys, last_result):
    world.wrapper("gone", silent, running=False)
    assert cli.main(["handoff", "gone", "--wait", str(WAIT)]) != 0
    row = last_result(capsys.readouterr().out)["items"][0]
    assert row["reason"] == handoff_ask.NOT_RUNNING and world.now == NOW


def test_an_old_wrapper_without_the_mark_is_not_asked_and_others_still_wait(world, capsys, last_result):
    world.wrapper("org", world.writes("org.md"), role="organizer")
    world.wrapper("stuck", silent)
    world.wrapper("old", world.writes("old.md"), state={"version": "12.4.20", "handoff_features": None})
    world.wrapper("bare", world.writes("bare.md"), state={"handoff_features": ["other"]})
    assert cli.main(["handoff", "--all", "--wait", str(WAIT)]) != 0
    got = last_result(capsys.readouterr().out)
    rows = {r["name"]: r for r in got["items"]}
    # 対応の項目の無いラッパーには頼みを書かず、バージョンの古さを理由に済まなかったものとして返す
    assert (rows["old"]["state"], rows["old"]["reason"]) == (handoff_ask.NOT_DONE, handoff_ask.OLD_WRAPPER.format(version="12.4.20"))
    assert rows["bare"]["reason"] == handoff_ask.OLD_WRAPPER.format(version="バージョンは不明")
    for name in ("old", "bare"):
        assert not (world.folder / f"{name}.md").exists()
        assert not (registry.wrapper_dir(world.state_dir, name) / handoff_ask.ASKED_FILE).exists()
    # ほかのラッパーの待ちは変わらない
    assert rows["org"]["done"] and rows["stuck"]["reason"] == handoff_ask.NO_BREAK.format(wait=WAIT)
    assert [g["name"] for g in got["gaps"]] == ["bare", "old", "stuck"]


def test_a_named_old_wrapper_returns_without_waiting(world, capsys, last_result):
    world.wrapper("old", world.writes("old.md"), state={"version": "12.4.20", "handoff_features": None})
    assert cli.main(["handoff", "old", "--wait", str(WAIT)]) != 0
    row = last_result(capsys.readouterr().out)["items"][0]
    assert row["reason"] == handoff_ask.OLD_WRAPPER.format(version="12.4.20") and world.now == NOW  # 待たない
    assert not (registry.wrapper_dir(world.state_dir, "old") / handoff_ask.REQUEST_FILE).exists()


def test_the_wrapper_state_names_the_handoff_features(ready):
    assert handoff_ask.accepts(registry.read_state(ready.w.dir))


HOLD_ARGS = ["--switch", "--hold", "--wait"]


def test_hold_is_done_only_when_the_new_conversation_waits(world, capsys, last_result):
    write = world.writes("org.md")

    def act(directory: Path, transcript: Path) -> None:
        got = handoff_ask.read_request(directory)
        if (world.folder / "org.md").exists():  # 文書の後にラッパーが切り替えて待たせる
            signals.replace_json(directory / signals.HOLD_FILE, {"doc": str(world.folder / "org.md")})
        elif got is not None and got["hold"]:
            write(directory, transcript)

    world.wrapper("org", act)
    for _ in range(2):  # 待っている会話へもう一度実行しても、同じ結果をすぐに返す
        assert cli.main(["handoff", "org", *HOLD_ARGS, str(WAIT)]) == 0
        got = last_result(capsys.readouterr().out)
        row, at = got["items"][0], world.now
        assert (row["done"], row["handoff"], row["reason"]) == (True, str(world.folder / "org.md"), None)
        assert list(spec_model.result_validator("relay").iter_errors(got)) == []
    assert at == world.now < NOW + WAIT


def test_hold_returns_at_the_deadline_and_tells_how_it_ended(world, capsys, last_result):
    world.wrapper("stuck", silent)
    world.wrapper("written", world.writes("written.md"))
    world.wrapper("old", silent, state={"version": "12.4.48", "handoff_features": ["ask"]})
    rows = {}
    for name in ("stuck", "written", "old"):
        before = world.now
        assert cli.main(["handoff", name, *HOLD_ARGS, "5"]) != 0
        got = last_result(capsys.readouterr().out)
        assert got["cause"]["kind"] == "incomplete" and world.now <= before + 6
        assert not (registry.wrapper_dir(world.state_dir, name) / handoff_ask.REQUEST_FILE).exists()
        rows[name] = got["items"][0]
    assert not any(r["done"] for r in rows.values())
    assert (rows["stuck"]["reason"], rows["stuck"]["handoff"]) == (handoff_ask.NO_BREAK.format(wait=5.0), None)
    assert rows["written"]["reason"] == handoff_ask.NOT_SWITCHED.format(wait=5.0)
    assert rows["written"]["handoff"] == str((world.folder / "written.md").resolve())  # 直した文書は残る
    assert rows["old"]["reason"] == handoff_ask.OLD_WRAPPER.format(version="12.4.48")


@pytest.mark.parametrize("args", [["org", "--switch"], ["org", "--hold"], ["--all", "--switch", "--hold"]])
def test_switch_and_hold_go_together_with_a_name(world, capsys, last_result, args):
    assert cli.main(["handoff", *args, "--wait", "5"]) != 0
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "invalid"


def test_progress_and_results_match_the_schema(world, capsys, last_result):
    validator = spec_model.result_validator("relay")
    world.wrapper("org", world.writes("org.md"), role="organizer")
    world.wrapper("stuck", silent)
    seen: list[dict] = []

    def read_status(directory: Path, transcript: Path) -> None:
        if not seen:  # 待っている間に、別の打ち手が進みを読む
            assert cli.main(["handoff", "--progress"]) == 0
            seen.append(last_result(capsys.readouterr().out))

    world.acts["zz-status"] = read_status
    assert cli.main(["handoff", "--all", "--wait", "3"]) != 0
    final = last_result(capsys.readouterr().out)
    for got in (seen[0], final):
        assert list(validator.iter_errors(got)) == []
        assert all(set(row) == ITEM_KEYS for row in got["items"])
    assert {r["name"]: r["state"] for r in seen[0]["items"]} == {"org": handoff_ask.DONE, "stuck": handoff_ask.WAITING}


def test_wait_must_be_positive_unless_status(world, capsys, last_result):
    assert cli.main(["handoff", "--all"]) != 0
    assert last_result(capsys.readouterr().out)["cause"]["kind"] == "invalid"
