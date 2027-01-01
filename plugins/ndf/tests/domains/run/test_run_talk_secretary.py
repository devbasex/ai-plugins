"""セクレタリー（#6566）: 設定 `secretary` で、tmux に常駐する対話の Claude に指示をファイルで 1 つずつ渡し、指示 ID のファイルで回答を受ける。

中継と tmux は起動せず、中継の操作（`secretary.SEAT`）を、送られた 1 行に決めた動き（回答を書く・落ちる）で応える偽物に差し替える。
"""

from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

import pytest
from ndf.adapters import claude
from ndf.core import places, settings
from ndf.domains.records.usage_decide import Usage
from ndf.core.converge.participants import READ_TOOLS
from ndf.domains.run import ai, secretary, talk_form_decide, talks
from ndf.domains.run import outside as outside_mod
from ndf.domains.run.ai import Failed
from ndf.domains.run.outside import ANSWER_SCHEMA, Answer, Outside

from .test_run import Fake, drive

GOOD = {"summary": "s", "pr_title": "t", "blocked": None, "unmet": [], "unmet_code": False, "approval_material": None}
KEY = "run:o/r:7"
NAME = "secretary-run-o-r-7"
USED = {"input_tokens": 10, "output_tokens": 5, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 100}


@pytest.fixture(autouse=True)
def _outside_container(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "CONTAINER_MARKERS", ())
    monkeypatch.delenv(settings.CONTAINER_ENV, raising=False)


def _setting(repo: Path, form: str = "secretary") -> None:
    path = repo / ".ndf/settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, "run": {"talk": form}}), encoding="utf-8")


Act = Callable[["Seat", str], None]


class Seat:
    """中継の偽物。送られた 1 行ごとに `acts` の動きを 1 つ行う。子のプロセスの番号は落ちるたびに替わる。"""

    def __init__(self, folder: Path, acts: Sequence[Act] = ()):
        self.acts, self.folder = list(acts), folder
        self.child, self.section, self.session, self.up = 100, 1, "", False
        self.spawned: list[tuple[str, Path, list[str]]] = []
        self.sent: list[str] = []
        self.stopped: list[str] = []
        self.interrupted: list[str] = []
        self.done = 0  # 指示の作業を行った回数
        self.boots, self.shown = True, ""  # 偽なら、起動した子が確認の画面 `shown` で止まり、SessionStart の hook が動かない
        self.reachable = True  # 偽なら、tmux に打ち込めない

    @property
    def transcript(self) -> Path:
        return self.folder / f"{self.session}.jsonl"

    def spawn(self, name: str, cwd: Path, args: Sequence[str]) -> Optional[str]:
        self.spawned.append((name, cwd, list(args)))
        self.session, self.up = args[list(args).index("--session-id") + 1], True
        self.mark_start()
        return None

    def mark_start(self) -> None:
        """子の起動を SessionStart の hook と同じ形で知らせる。"""
        if self.boots:
            with (secretary.talk_dir(self.folder.parent, self.session) / secretary.STARTS).open("a", encoding="utf-8") as out:
                out.write(json.dumps({"session": self.session}) + "\n")

    def stop(self, name: str) -> None:
        self.stopped.append(name)
        self.up = False

    def state(self, name: str) -> Optional[Mapping[str, Any]]:
        if not self.up:
            return None
        return {"state": "running", "child_pid": self.child, "section": self.section, "session_id": self.session,
                "account": "acc-1", "transcript": str(self.transcript)}  # fmt: skip

    def send(self, name: str, line: str) -> bool:
        if not self.reachable:
            return False
        self.sent.append(line)
        self.acts.pop(0)(self, line)
        return True

    def interrupt(self, name: str) -> None:
        self.interrupted.append(name)

    def screen(self, name: str) -> str:
        return self.shown


def _request(line: str) -> Path:
    found = re.search(r"指示 \S+: (\S+) を読んで従う", line)
    assert found, line
    return Path(found.group(1))


def _turn_end(seat: Seat, line: str) -> None:
    """番の終わりを Stop の hook と同じ形で知らせる。"""
    turns = _request(line).parent.parent / secretary.TURNS
    with turns.open("a", encoding="utf-8") as out:
        out.write(json.dumps({"session": seat.session}) + "\n")


def answers(answer: Mapping[str, Any] = GOOD) -> Act:
    """指示の本文が指す回答のファイルに回答を書き、使用量を会話の記録へ残して番を終える。"""

    def act(seat: Seat, line: str) -> None:
        text = _request(line).read_text(encoding="utf-8")
        found = re.search(r"回答は `(.+?)` に", text)
        assert found, text
        Path(found.group(1)).write_text(json.dumps(answer), encoding="utf-8")
        seat.done += 1
        seat.transcript.parent.mkdir(parents=True, exist_ok=True)
        at = datetime.now(timezone.utc).isoformat()
        with seat.transcript.open("a", encoding="utf-8") as out:
            out.write(json.dumps({"timestamp": at, "message": {"id": f"m{seat.done}", "usage": USED}}) + "\n")
        _turn_end(seat, line)

    return act


def answers_elsewhere(seat: Seat, line: str) -> None:
    """違う指示 ID の回答のファイルに書いて番を終える。"""
    request = _request(line)
    (request.parent.parent / secretary.ANSWERS / "other.json").write_text(json.dumps(GOOD), encoding="utf-8")
    _turn_end(seat, line)


def crashes(seat: Seat, line: str) -> None:
    """指示の途中で落ち、中継が新しい子で同じ会話を立て直して始まりの番を終える（指示の回答は無い）。"""
    seat.child += 1
    seat.section += 1
    seat.mark_start()
    _turn_end(seat, line)


def _wire(monkeypatch: pytest.MonkeyPatch, seat: Seat) -> list[int]:
    """中継の操作を偽物にし、セクレタリーを使える状態にする。止めた子のプロセスグループの番号を返す。"""
    stopped: list[int] = []
    monkeypatch.setattr(secretary, "SEAT", lambda environ: seat)
    monkeypatch.setattr(secretary.process_group, "stop_detached_group", lambda pgid, **_: stopped.append(pgid))

    def ready(key: str, cwd: Path, call: claude.ClaudeCall, wanted: Optional[str], environ: Mapping[str, str]) -> talk_form_decide.Ready:
        crashed = secretary.load_state(places.main_dir(cwd), talk_form_decide.relay_name(key)).crashes
        return talk_form_decide.Ready(True, True, True, crashed)

    monkeypatch.setattr(secretary, "usable_facts", ready)
    return stopped


def _call(repo: Path, tools: str = "Read") -> ai.Called:
    return ai.call_talk("指示の本文", repo, 60, ANSWER_SCHEMA, ai.Launch(None, tools, talk=KEY))


def _call_dir(repo: Path, session: str) -> Path:
    return secretary.talk_dir(repo, session)


# --- 中継の名前と役 ----------------------------------


def test_中継の名前は会話のキーごとに分かれ_オーガナイザーの名前と重ならない() -> None:
    assert talk_form_decide.relay_name(KEY) == NAME
    assert talk_form_decide.relay_name("supervisor:o/r:judge") == "secretary-judge-o-r"
    assert "session" not in (NAME, talk_form_decide.relay_name("supervisor:o/r:judge"))


def test_中継へは役_secretary_とセクレタリーの名前で起動を頼む(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[Mapping[str, Any]] = []
    monkeypatch.setattr(secretary.relay_cli, "hub_context", lambda environ: object())
    monkeypatch.setattr(secretary.hub, "submit", lambda ctx, req: asked.append(req) or secretary.hub.Outcome(True, "起動した"))
    assert secretary.RelaySeat({}).spawn(NAME, Path("/w"), ["--session-id", "s"]) is None
    assert asked == [{"kind": secretary.hub.HELD_SPAWN, "name": NAME, "cwd": "/w", "role": "secretary", "args": ["--session-id", "s"]}]


def test_初めての指示でセクレタリーを起動し_オーガナイザーの名前_引継ぎ文書_窓口の役を渡さない(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setting(repo)
    seat = Seat(repo / "talks", [answers()])
    _wire(monkeypatch, seat)
    _call(repo)
    ((name, cwd, args),) = seat.spawned
    assert (name, cwd) == (NAME, repo)
    joined = " ".join(args)
    assert "-n" not in args and "--name" not in args  # 会話の名前（オーガナイザーの名前）を付けない
    assert "handoff" not in joined and "--resume" not in args  # オーガナイザーの引継ぎ文書も会話も引き継がない
    assert "ndf ask" not in joined


# --- 起動の中身と権限 ----------------------------------


def test_許す_Tool_は今の_claude_p_の起動に_Agent_を足しただけで_bypassPermissions_を使わない(tmp_path: Path) -> None:
    gate = {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "g"}]}]}}
    call = claude.ClaudeCall(
        system="sys", permission=claude.Permission.TOOLS, tools="Read,Edit,Bash", json_schema={"type": "object"}, settings=gate
    )
    now = claude.claude_args(call)
    args = secretary.launch_args(call, "s-1", tmp_path / "turns.jsonl", tmp_path)
    tools = now[now.index("--tools") + 1]
    assert args[args.index("--tools") + 1] == args[args.index("--allowed-tools") + 1] == f"{tools},Agent"
    assert "bypassPermissions" not in " ".join(args)
    assert args[args.index("--permission-mode") + 1] == "dontAsk"  # 許す一覧の外は尋ねずに断る
    assert "-p" not in args and "--json-schema" not in args and "--output-format" not in args
    for kept in ("--setting-sources", "--strict-mcp-config", "--disable-slash-commands", "--system-prompt"):
        assert kept in args
    hooks = json.loads(args[args.index("--settings") + 1])["hooks"]
    assert (
        hooks["PreToolUse"] == gate["hooks"]["PreToolUse"] and len(hooks["Stop"]) == len(hooks["SessionStart"]) == 1
    )  # 今の hook を保ち、番の終わりと起動の hook だけを足す
    assert args[args.index("--session-id") + 1] == "s-1"


def test_読むだけの判断には_回答の保存先にだけ書くことを許す(tmp_path: Path) -> None:
    call = claude.ClaudeCall(system="sys", permission=claude.Permission.TOOLS, tools=READ_TOOLS, readable=(tmp_path,))
    args = secretary.launch_args(call, "s-1", tmp_path / "turns.jsonl", tmp_path)
    assert args[args.index("--tools") + 1] == f"{READ_TOOLS},Agent,Write"
    assert args[args.index("--allowed-tools") + 1] == f"{READ_TOOLS},Agent,Edit(/{tmp_path}/answers/**)"


def test_Stop_の_hook_は番の終わりと会話の_ID_を_1_行足す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import io

    turns = tmp_path / "t" / "turns.jsonl"
    for sid in ("s-1", "s-1"):
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"session_id": sid, "context_window": {"used": 3}})))
        secretary.mark_hook(str(turns))
    rows = [json.loads(line) for line in turns.read_text(encoding="utf-8").splitlines()]
    assert [r["session"] for r in rows] == ["s-1", "s-1"]


# --- 指示と回答のファイル ----------------------------------


def test_指示はファイルで渡し_tmux_には_1_行だけを打ち_回答は指示_ID_のファイルで受ける(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setting(repo)
    seat = Seat(repo / "talks", [answers(), answers()])
    _wire(monkeypatch, seat)
    first, second = _call(repo), _call(repo)
    assert first.answer == second.answer == GOOD
    assert first.talk is not None and first.talk.form == "secretary" and first.talk.fallback is None
    assert all("\n" not in line for line in seat.sent)
    requests = sorted((_call_dir(repo, seat.session) / secretary.REQUESTS).iterdir())
    assert [p.name for p in requests] == ["run_o_r_7_1.md", "run_o_r_7_2.md"]  # 指示 ID ごとに 1 つ
    assert requests[0].read_text(encoding="utf-8").startswith("指示の本文")
    assert f"指示 {KEY}:1:" in seat.sent[0] and f"指示 {KEY}:2:" in seat.sent[1]


def test_違う_ID_の回答を読まず_1_回だけ直させ_それでも無ければ失敗する(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _setting(repo)
    seat = Seat(repo / "talks", [answers_elsewhere, answers_elsewhere])
    _wire(monkeypatch, seat)
    with pytest.raises(Failed, match="回答が無いか"):
        _call(repo)
    assert len(seat.sent) == 2 and f"指示 {KEY}:1:" in seat.sent[1] and secretary.FIX in seat.sent[1]


def test_回答の形に合わない回答は同じ_ID_で直させ_直った回答を使う(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _setting(repo)
    seat = Seat(repo / "talks", [answers({"summary": "形が違う"}), answers()])
    _wire(monkeypatch, seat)
    assert _call(repo).answer == GOOD
    assert [line.split(":")[0:3] for line in seat.sent] == [["指示 run", "o/r", "7"]] * 2


# --- 落ちた・切り替わったとき ----------------------------------


def test_指示の途中で落ちたら_前の子を止めてから同じ指示_ID_で送り直し_作業を二重に行わない(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setting(repo)
    seat = Seat(repo / "talks", [crashes, answers()])
    stopped = _wire(monkeypatch, seat)
    assert _call(repo).answer == GOOD
    assert stopped == [100]  # 落ちた前の子のプロセスグループ
    assert len(seat.sent) == 2 and all(f"指示 {KEY}:1:" in line for line in seat.sent)
    assert secretary.RESUMED in seat.sent[1]
    assert seat.done == 1
    assert len(list((_call_dir(repo, seat.session) / secretary.REQUESTS).iterdir())) == 1


def test_落ちても回答のファイルが既にあれば送り直さない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def answered_then_switched(seat: Seat, line: str) -> None:
        answers()(seat, line)
        seat.child += 1  # 回答を書いた後に切り替わった

    _setting(repo)
    seat = Seat(repo / "talks", [answered_then_switched])
    stopped = _wire(monkeypatch, seat)
    assert _call(repo).answer == GOOD
    assert len(seat.sent) == 1 and stopped == [] and seat.done == 1


def test_同じ会話のキーで_3_回落ちたら_今の形で呼び_理由を記録に残し_残りの呼び出しも今の形にする(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setting(repo)
    seat = Seat(repo / "talks", [crashes, crashes, crashes])
    _wire(monkeypatch, seat)
    fresh: list[str] = []

    def call_fresh(call: claude.ClaudeCall, prompt: str, cwd: Path, seconds: float, launch: ai.Launch) -> ai.Reached:
        fresh.append(prompt)
        return ai.Reached(claude.ClaudeReply(True, GOOD, json.dumps(GOOD), 0.1), ai.Spend(0.1), "acc", None)

    monkeypatch.setattr(ai, "call_fresh", call_fresh)
    monkeypatch.setitem(ai.CALLERS, "fresh", call_fresh)
    got = _call(repo)
    assert got.talk is not None and (got.talk.form, got.talk.fallback) == ("fresh", "crashed")
    again = _call(repo)
    assert again.talk is not None and (again.talk.form, again.talk.fallback) == ("fresh", "crashed")
    assert len(fresh) == 2 and len(seat.sent) == 3


def _talker(repo: Path, seat: Seat, now: list[float]) -> secretary.Secretary:
    """待つ代わりに、時計 `now` を進めるセクレタリー。"""

    def sleep(seconds: float) -> None:
        now[0] += seconds

    return secretary.Secretary(seat, repo, KEY, clock=lambda: now[0], sleep=sleep)


def test_時間の上限までに回答しなければ中断して一時的な失敗にする(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seat = Seat(repo / "talks", [lambda s, line: None])
    stopped = _wire(monkeypatch, seat)
    talker = _talker(repo, seat, [0.0])
    call = claude.ClaudeCall(system="s", permission=claude.Permission.TOOLS, tools="Read")
    with pytest.raises(secretary.Unanswered) as caught:
        talker.ask(call, "q", repo, 5, ANSWER_SCHEMA)
    assert caught.value.transient and seat.interrupted == [NAME] and stopped == [100]
    assert caught.value.received  # 指示を渡せた後の失敗は、比べた結果に数える


# --- 確認の画面で止まる（#7810） ----------------------------------

# Claude Code 2.1.358 が、`--add-dir` で足したフォルダーに出す確認
TRUST_SCREEN = """──────────
 Adding a new directory:
 /plugins/ndf/skills
 This session hasn't worked here before. Is this a directory you created or one you trust?
 ❯ No, start without it
   Yes, add it
"""


def _judge_call(repo: Path, *skills: Path) -> claude.ClaudeCall:
    """判断の呼び出し（`Outside.decide_talk`）と同じ、読むだけで、作業場所と Skill の保存先を読める起動。"""
    return claude.ClaudeCall(system="s", permission=claude.Permission.TOOLS, tools=READ_TOOLS, readable=(repo, *skills))


@pytest.fixture
def skills(tmp_path: Path) -> Path:
    """作業場所の外の Skill の保存先。"""
    path = tmp_path / "plugins/skills"
    (path / "a/references").mkdir(parents=True)
    (path / "a/references/rule.md").write_text("判断の基準", encoding="utf-8")
    return path


def test_issue_7810_判断の引数に_作業場所の外のフォルダーを入れず_閉じ込めは保つ(
    repo: Path, skills: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """判断の口（`Outside.decide_talk`）から、中継へ渡す引数までを通す。"""
    settings_file = repo / ".ndf/settings.json"
    settings_file.parent.mkdir(parents=True, exist_ok=True)
    settings_file.write_text(json.dumps({"version": 1, "queue": {"judge_talk": "secretary"}}), encoding="utf-8")
    monkeypatch.setattr(outside_mod.skill_files, "roots", lambda: {"skills": skills})
    seat = Seat(repo / "talks", [answers()])
    _wire(monkeypatch, seat)
    step = {"seconds": 60, **talk_form_decide.judge_step("o/r", None)}
    got = Outside(repo, "o/r", "").decide_talk(f"{skills}/a/references/rule.md を読む", repo, step, ANSWER_SCHEMA)
    assert got.talk is not None and got.talk.form == "secretary"
    ((_, _, args),) = seat.spawned
    assert [args[i + 1] for i, a in enumerate(args) if a == "--add-dir"] == [str(repo)]
    assert str(skills) not in " ".join(args) and claude.RESTRICTED in args


def test_issue_7810_作業場所の外の_Skill_の文は_中に写したものを読ませる(repo: Path, skills: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seat = Seat(repo / "talks", [answers()])
    _wire(monkeypatch, seat)
    _talker(repo, seat, [0.0]).ask(_judge_call(repo, skills), f"- {skills}/a/references/rule.md: 判断の前", repo, 60, ANSWER_SCHEMA)
    text = _request(seat.sent[0]).read_text(encoding="utf-8")
    found = re.search(r"- (\S+): 判断の前", text)
    assert found and str(skills) not in text
    copy = Path(found.group(1))
    assert copy.is_relative_to(repo) and copy.read_text(encoding="utf-8") == "判断の基準"


def test_issue_7810_確認の画面で止まったら_時間の上限より前に_画面の文字を理由に残し_キーを送らない(
    repo: Path, skills: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "conf"
    _trust(config, repo)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))
    trust = (config / secretary.CLAUDE_STATE).read_bytes()
    seat = Seat(repo / "talks", [answers()])
    seat.boots, seat.shown = False, TRUST_SCREEN
    _wire(monkeypatch, seat)
    now = [0.0]
    talker = _talker(repo, seat, now)
    with pytest.raises(secretary.Unanswered) as caught:
        talker.ask(_judge_call(repo, skills), "q", repo, 300, ANSWER_SCHEMA)
    assert now[0] < 300 and not caught.value.received
    assert "起動の画面で止まり" in caught.value.reason and "Adding a new directory" in caught.value.reason
    assert seat.sent == [] and seat.interrupted == []  # 「Yes, add it」も、ほかのキーも送らない
    assert (config / secretary.CLAUDE_STATE).read_bytes() == trust
    assert seat.stopped == [NAME]
    seat.boots = True  # 次の指示は、止まった会話を使わずに新しく起動する
    assert talker.ask(_judge_call(repo), "q", repo, 300, ANSWER_SCHEMA).answer == GOOD
    assert len(seat.spawned) == 2


def test_issue_7810_指示を打ち込めなければ_待たずに_指示を受けられなかった失敗にする(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _setting(repo)
    seat = Seat(repo / "talks")
    seat.reachable = False
    _wire(monkeypatch, seat)
    with pytest.raises(ai.Unreceived, match="打ち込めない"):
        _call(repo)


def test_issue_7810_指示を渡した後に替わった子が確認の画面で止まっても_受けた後の失敗とする(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def switched_and_stuck(seat: Seat, line: str) -> None:
        seat.boots = False
        crashes(seat, line)

    seat = Seat(repo / "talks", [switched_and_stuck])
    _wire(monkeypatch, seat)
    with pytest.raises(secretary.Unanswered) as caught:
        _talker(repo, seat, [0.0]).ask(_judge_call(repo), "q", repo, 300, ANSWER_SCHEMA)
    assert caught.value.received and len(seat.sent) == 1


def test_issue_7810_起動を確かめた記録の無い会話は_止めて新しく起動する(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """前のバージョンが起動して確認の画面で止まったままの会話を、使い回さない。"""
    _setting(repo)
    seat = Seat(repo / "talks", [answers()])
    _wire(monkeypatch, seat)
    seat.up = True
    path = secretary.state_path(repo, NAME)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"key": KEY, "session": "old", "running": True, "crashes": 0}), encoding="utf-8")
    assert _call(repo).answer == GOOD
    assert seat.stopped == [NAME] and len(seat.spawned) == 1 and secretary.load_state(repo, NAME).crashes == 0


# --- 判断の会話を替える（#8077） ----------------------------------

JUDGE_KEY = talk_form_decide.judge_key("o/r")


def _judge(repo: Path) -> ai.Called:
    """`queue.judge_talk` が `secretary` の計画の判断 1 回。"""
    path = repo / ".ndf/settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"version": 1, "queue": {"judge_talk": "secretary"}}), encoding="utf-8")
    return ai.call_talk("判断の材料", repo, 60, ANSWER_SCHEMA, ai.Launch(None, READ_TOOLS, talk=JUDGE_KEY))


def _shown_resets(*called: ai.Called) -> list[list[Optional[str]]]:
    """計画の記録に残して `ndf supervisor --status` が出す、会話ごとの新しく始めた理由。"""
    calls: list[dict[str, Any]] = []
    for got in called:
        assert got.talk is not None
        calls = talks.judge_added(calls, got.talk._asdict(), "2027-01-01T18:17:00+00:00", 0.1)
    return [[c["reset"] for c in row["calls"]] for row in talks.judge_rows([{talks.CALLS: calls}])]


def _grown(tokens: int) -> Act:
    """回答を書き、会話の文脈の量を `tokens` まで増やす。"""

    def act(seat: Seat, line: str) -> None:
        answers()(seat, line)
        row = {"type": "assistant", "message": {"id": "big", "usage": {**USED, "cache_read_input_tokens": tokens}}}
        with seat.transcript.open("a", encoding="utf-8") as out:
            out.write(json.dumps(row) + "\n")

    return act


def _silent(seat: Seat, line: str) -> None:
    """Tool を断られ、回答も引継ぎ文書も書けずに番を終える。"""
    _turn_end(seat, line)


def test_issue_8077_判断の会話が_2_回続けて回答しなければ止め_次の指示を新しい会話に送り_理由を記録に残す(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seat = Seat(repo / "talks", [_silent, _silent, answers(), answers()])
    _wire(monkeypatch, seat)
    name = talk_form_decide.relay_name(JUDGE_KEY)
    with pytest.raises(Failed, match="回答が無いか"):
        _judge(repo)
    stuck = seat.session
    assert seat.stopped == [name] and not secretary.load_state(repo, name).running
    first, second = _judge(repo), _judge(repo)
    assert first.answer == second.answer == GOOD
    assert len(seat.spawned) == 2 and seat.session != stuck
    assert _shown_resets(first, second) == [["unanswered", None]]  # 替えた後の最初の呼び出しだけに残す


@pytest.mark.parametrize(("tokens", "resets"), [(450_000, [[None], ["context"]]), (300_000, [[None, None]])])
def test_issue_8077_文脈の上限に近づいた判断の会話は_指示を送る前に新しい会話へ替える(
    repo: Path, monkeypatch: pytest.MonkeyPatch, tokens: int, resets: list[list[Optional[str]]]
) -> None:
    seat = Seat(repo / "talks", [_grown(tokens), answers()])
    _wire(monkeypatch, seat)
    first, second = _judge(repo), _judge(repo)
    assert second.answer == GOOD and len(seat.sent) == 2
    assert _shown_resets(first, second) == resets


def test_issue_8077_回答の形を_1_回で直せた判断の会話は_替えずに続けて使う(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seat = Seat(repo / "talks", [answers({"summary": "形が違う"}), answers(), answers()])
    _wire(monkeypatch, seat)
    first, second = _judge(repo), _judge(repo)
    assert first.answer == second.answer == GOOD
    assert len(seat.spawned) == 1 and seat.stopped == []
    assert _shown_resets(first, second) == [[None, None]]


# --- 使えないとき ----------------------------------


@pytest.mark.parametrize(
    ("ready", "fallback"),
    [
        (talk_form_decide.Ready(False, True, True), "unavailable"),  # tmux か中継が無い・CI
        (talk_form_decide.Ready(True, False, True), "untrusted"),
        (talk_form_decide.Ready(True, True, False), "api_key"),
        (talk_form_decide.Ready(True, True, True, 3), "crashed"),
        (talk_form_decide.Ready(True, True, True, 2), None),
        (None, "unavailable"),
    ],
)
def test_セクレタリーを使えなければ今の形に戻し_理由を残す(ready: Optional[talk_form_decide.Ready], fallback: Optional[str]) -> None:
    expected = talk_form_decide.Form("fresh", fallback) if fallback else talk_form_decide.Form("secretary")
    assert talk_form_decide.decide("secretary", KEY, ready) == expected
    assert talk_form_decide.decide("resume", KEY, ready) == talk_form_decide.Form("resume")  # ほかの形は事実を読まない


def _trust(config: Path, folder: Path) -> None:
    config.mkdir(parents=True, exist_ok=True)
    state = {"projects": {str(folder): {"hasTrustDialogAccepted": True}}}
    (config / secretary.CLAUDE_STATE).write_text(json.dumps(state), encoding="utf-8")


def _ready(repo: Path, environ: Mapping[str, str]) -> talk_form_decide.Ready:
    call = claude.ClaudeCall(system="s", permission=claude.Permission.TOOLS, tools="Read")
    return secretary.usable_facts(KEY, repo, call, None, environ)


def test_使えるかは_tmux_と_CI_と信頼とアカウントから読む(repo: Path, tmp_path: Path) -> None:
    config = tmp_path / "conf"
    # 流すマシンの環境変数は写さない（`AWS_CONFIG_FILE` などの資格情報や登録済みのアカウントで subscription が変わる。#7520）
    environ = {"NDF_RELAY_TMUX": sys.executable, "CLAUDE_CONFIG_DIR": str(config)}
    assert _ready(repo, environ).trusted is False  # 信頼を書き込まない
    _trust(config, repo.resolve())
    got = _ready(repo, environ)
    assert (got.relay, got.trusted, got.subscription, got.crashes) == (True, True, True, 0)
    assert _ready(repo, {**environ, "CI": "true"}).relay is False
    assert _ready(repo, {**environ, "NDF_RELAY_TMUX": str(tmp_path / "no-tmux")}).relay is False
    assert _ready(repo, {**environ, "ANTHROPIC_API_KEY": "k"}).subscription is False


def test_CI_では_secretary_を選んでも今の形で呼び_理由を記録に残す(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _setting(repo)
    monkeypatch.setenv("CI", "true")
    seat = Seat(repo / "talks")
    monkeypatch.setattr(secretary, "SEAT", lambda environ: seat)
    monkeypatch.setitem(
        ai.CALLERS, "fresh", lambda *a: ai.Reached(claude.ClaudeReply(True, GOOD, json.dumps(GOOD), 0.1), ai.Spend(0.1), "acc", None)
    )
    got = _call(repo)
    assert got.talk is not None and (got.talk.form, got.talk.fallback) == ("fresh", "unavailable")
    assert seat.spawned == []


# --- 使用量と記録 ----------------------------------


def test_使用量は指示ごとに会話の記録から読み_起動したアカウントと会話の記録を返す(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _setting(repo)
    seat = Seat(repo / "talks", [answers(), answers()])
    _wire(monkeypatch, seat)
    first, second = _call(repo), _call(repo)
    for got in (first, second):
        assert got.spent.tokens == Usage(**USED) and got.spent.unread == 0  # 前の指示の分を重ねない
        assert got.spent.usd > 0 and got.account == "acc-1"
        assert got.talk is not None and (got.talk.session, got.talk.transcript) == (seat.session, str(seat.transcript))


class Asking(Fake):
    """実装の AI を、本物の呼び出しの口（`Outside.ask`）で呼ぶ。"""

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        self.calls.append("ask")
        assert isinstance(step, dict)
        (worktree / "a.txt").write_text("1\n")  # セクレタリーが作業場所を変えた
        return Outside.ask(self, prompt, worktree, {**step, "seconds": 60}, env)


def test_Issue_の記録に指示ごとの使用量と会話を残し_実行が終わったらセクレタリーを止め_引継ぎ文書を片付ける(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setting(repo)
    outside = Asking(repo)
    seat = Seat(repo / "talks", [answers({**GOOD, "summary": outside.summary})])
    _wire(monkeypatch, seat)
    handoff = places.resolve("ndf-handoff", repo) / f"{NAME}.md"
    handoff.parent.mkdir(parents=True, exist_ok=True)
    handoff.write_text("落ちた検査の見立て\n", encoding="utf-8")
    data = drive(repo, outside)
    assert data["status"] == "done"
    (called,) = data["talk_calls"]
    assert (called["form"], called["session"], called["step"]) == ("secretary", seat.session, "build")
    assert data["tokens"]["input_tokens"] == USED["input_tokens"] and data["usd"] > 0
    assert {"step": "build", "account": "acc-1"} in data["accounts"]
    (row,) = talks.rows(data["talk_calls"])
    assert row["relay"] == NAME
    assert seat.stopped == [NAME]
    assert not handoff.exists() and (handoff.parent / "done" / handoff.name).is_file()
    assert secretary.load_state(repo, NAME).running is False


def test_セクレタリーを起動していなければ_実行が終わっても中継に触らない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seat = Seat(repo / "talks")
    monkeypatch.setattr(secretary, "SEAT", lambda environ: seat)
    assert drive(repo, Fake(repo))["status"] == "done"
    assert seat.stopped == []
