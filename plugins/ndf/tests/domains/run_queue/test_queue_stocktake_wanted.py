"""計画が流す棚卸しが、確かめ待ちの Issue の本文を AI に渡さず、選ばれたものだけを確かめへ回す（#7674）。"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Collection, Mapping
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf import contracts
from ndf.adapters import claude
from ndf.contracts import limits
from ndf.core import places
from ndf.domains.ask import store
from ndf.domains.queue import shape, stocktake_run, stocktake_wanted, take_ready
from ndf.domains.run import ai, issue_members, trackers
from ndf.domains.run.issue_admission import Desk
from ndf.domains.run.issue_check import Checked, Conclusion, Finding, Subject
from ndf.domains.run.issue_history import Authorship, Comment, Version
from ndf.domains.run.issue_members import Members
from ndf.domains.run.spend import Spend

from .test_queue_stocktake import _held, _no_pulls, hand

ME, MATE, GUEST = 1001, 1002, 1009
NAMES = {ME: "octo-owner", MATE: "octo-member", GUEST: "octo-guest"}
MARK = "目印の語"
ANSWER = {"fixed": 0, "closed": 0, "pending": [], "summary": "済んだ", "blocked": None}
MINE, FROM_MATE, FROM_GUEST, REWRITTEN, UNSEEN, OTHERS = 1, 2, 3, 4, 5, 6


class Issues:
    """管理先の代わり。Issue ごとに、本文を書いた人の並び（はじめが作成した人）と担当者を持つ。"""

    repo = "example/app"
    writers = {MINE: [ME], FROM_MATE: [MATE], FROM_GUEST: [GUEST], REWRITTEN: [ME, GUEST], UNSEEN: [GUEST], OTHERS: [GUEST]}

    def __init__(self) -> None:
        self.comments: dict[int, list[Comment]] = {n: [] for n in self.writers}
        self.closed: list[int] = []

    def open_rows(self) -> list[dict[str, Any]]:
        held = {OTHERS: [{"id": GUEST, "login": NAMES[GUEST]}]}
        return [{"number": n, "labels": [], "assignees": held.get(n, []), "html_url": self.link(n)} for n in self.writers]

    def authorship(self, number: int, texts: bool) -> Authorship:
        bodies = tuple(
            Version(by, NAMES[by], f"2026-12-30T09:{i:02d}:00Z", f"本文 {i}" if texts else None)
            for i, by in enumerate(self.writers[number])
        )
        title = f"題 {number}"
        return Authorship(title, f"本文 {len(bodies) - 1}", (bodies[0]._replace(text=title),), bodies, settled=True)

    def written_comments(self, number: int) -> list[Comment]:
        return self.comments[number]

    def comment(self, number: int, text: str) -> None:
        self.comments[number].append(Comment(len(self.comments[number]), ME, NAMES[ME], "2026-12-30T10:00:00Z", text, (), text))

    def turn_away(self, number: int, note: str) -> None:
        self.closed.append(number)

    def is_closed(self, number: int) -> bool:
        return number in self.closed

    def my_id(self) -> int:
        return ME

    def my_login(self) -> str:
        return NAMES[ME]

    def ref(self, number: int) -> str:
        return f"#{number}"

    def link(self, number: int) -> str:
        return f"https://github.com/example/app/issues/{number}"

    def trust_source(self) -> Any:
        return SimpleNamespace(permission=lambda login: "read" if login == NAMES[GUEST] else "write")


class World:
    """棚卸しを 1 回流す場面: AI の回答 `answer` と、渡った指示・起動の選び・確かめたもの・本人に付けた番号。"""

    def __init__(self, main: Path) -> None:
        self.main, self.issues = main, Issues()
        self.answer: dict[str, Any] = {}
        self.prompts: list[str] = []
        self.launches: list[ai.Launch] = []
        self.checked: list[Subject] = []
        self.assigned: list[int] = []

    def call_ai(self, prompt: str, _main: Path, _seconds: float, _schema: str, launch: ai.Launch) -> Any:
        self.prompts.append(prompt)
        self.launches.append(launch)
        return {**ANSWER, **self.answer}, Spend(), None

    def check(self, subject: Subject, _repo: str, _main: Path) -> Checked:
        """メンバーの文は範囲の中、ほかは本人へ回す。"""
        self.checked.append(subject)
        conclusion = Conclusion.WITHIN_SCOPE if subject.is_member else Conclusion.ASK_PERSON
        return Checked(Finding(conclusion, (), (), "絞り込みを足す", "「すること」の章", ()), Spend(0.1), None)

    def take(self, _tracker: Any, _main: Path, _env: Any, skip: Collection[int], held: Callable[[Collection[int]], Any]) -> Any:
        ready = [n for n in self.issues.writers if n not in skip]
        waiting = held(ready)
        self.assigned = [n for n in ready if n not in waiting]
        return take_ready.Assigned(self.assigned)

    def run(self, answer: Optional[dict[str, Any]] = None, entry: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        self.answer = answer or {}
        assert not contracts.schema_errors({**ANSWER, **self.answer}, stocktake_run.SCHEMA)
        return stocktake_run.main(self.main, entry)["metrics"][stocktake_run.KEY]

    def asked(self) -> list[dict[str, Any]]:
        folder = places.resolve("ndf-ask", self.main)
        return store.questions(folder, True) if folder.is_dir() else []


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    main = tmp_path / "main"
    main.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=main, check=True)
    monkeypatch.chdir(main)
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    for name in ("NDF_ASK_SCREEN", "CLAUDECODE", "SLACK_BOT_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    made = World(places.main_dir(main))
    monkeypatch.setattr(issue_members, "read_members", lambda me, *_: Members(me, frozenset({MATE})))
    monkeypatch.setattr(trackers, "open_tracker", lambda *_args: made.issues)
    monkeypatch.setattr(take_ready, "take_ready", made.take)
    monkeypatch.setattr(stocktake_run, "call_ai", made.call_ai)
    hand(monkeypatch, *Issues.writers)
    monkeypatch.setattr(stocktake_run, "not_owned_reason", lambda _main, _number: None)  # ほかの計画は無い（#7902）
    monkeypatch.setattr(stocktake_run.issue_admission, "Desk", partial(Desk, check=made.check))
    monkeypatch.setattr(stocktake_run.lock, "hold_stocktake", _held)
    monkeypatch.setattr(stocktake_run, "due_of", lambda main: lambda name: [])
    monkeypatch.setattr(stocktake_run, "pulls_of", lambda *_args: _no_pulls)
    monkeypatch.setattr(stocktake_run.issue_gate, "is_on", lambda main: True)
    stocktake_run.write_inputs(stocktake_run._inputs_folder(made.main), "v1.0.0", [], None)
    return made


def test_確かめと人の行のうち_確かめ待ちの_Issue_の分は指示に載らない(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [{"issue": n, "text": f"{MARK}{n}", "stopped": True} for n in (MINE, FROM_MATE, FROM_GUEST, REWRITTEN)]
    monkeypatch.setattr(stocktake_run.verify_plan, "check_waits", lambda entry: rows)
    monkeypatch.setattr(stocktake_run.stocktake_unneeded, "open_human_rows", lambda entry: rows)
    world.run(entry=shape.new_entry())
    (prompt,) = world.prompts
    assert prompt.count(f"{MARK}{MINE}") == 2 and prompt.count(MARK) == 2


def test_棚卸しの_AI_は_ndf_issues_のほかのコマンドと_Web_と_MCP_を使えない形で起動される(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.run()
    (launch,) = world.launches
    calls: list[claude.ClaudeCall] = []

    def fresh(call: claude.ClaudeCall, *_args: Any) -> Any:
        calls.append(call)
        raise ai.Failed("ここまで")

    monkeypatch.setitem(ai.CALLERS, "fresh", fresh)  # type: ignore[arg-type]
    with pytest.raises(ai.Failed):
        ai.call_ai("指示", world.main, 1.0, stocktake_run.SCHEMA, launch)
    argv = claude.claude_args(calls[0])
    allowed = argv[argv.index("--allowed-tools") + 1].split(",")
    assert argv[argv.index("--tools") + 1] == "Bash,Read,Grep,Glob,Write"
    assert allowed[:-1] == ["Bash(ndf issues:*)", "Read", "Grep", "Glob"]
    assert allowed[-1] == f"Edit(/{launch.readable[-1]}/**)" and str(launch.readable[-1]) in world.prompts[0]
    assert "--strict-mcp-config" in argv and argv[argv.index("--permission-mode") + 1] == "dontAsk"
    assert "--settings" not in argv  # Bash の前の hook は、テストに見えるコマンドを丸ごと許す


def test_棚卸しの_AI_が一時の場所へ_cd_しても_次のコマンドは始めのリポジトリで動く形で起動される(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.run()
    (launch,) = world.launches
    started: list[tuple[Path, Mapping[str, Any]]] = []

    def call_claude(_argv: Any, _prompt: str, _seconds: float, cwd: Path, options: claude.LaunchOptions) -> Any:
        started.append((cwd, options.env or {}))
        raise ai.Failed("ここまで")

    monkeypatch.setattr(claude, "call_claude", call_claude)
    with pytest.raises(ai.Failed):
        ai.call_ai("指示", world.main, 1.0, stocktake_run.SCHEMA, launch)
    ((cwd, env),) = started
    assert cwd == world.main
    assert env["CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR"] == "1"  # Claude Code が Bash のコマンドごとに `cwd` へ戻す


def test_棚卸しの指示に_一時の場所へ_cd_せず絶対パスで渡す書き方がある(world: World) -> None:
    world.run()
    ((prompt,), (launch,)) = (world.prompts, world.launches)
    assert f"`{launch.readable[-1]}` へ `cd` しない" in prompt and "絶対パスで渡す" in prompt


def test_選んだメンバーの_Issue_は_確かめに通ると本人に付き_ほかの人の_Issue_は本人の承認を待つ(world: World) -> None:
    got = world.run({"wanted": [FROM_MATE, FROM_GUEST]})
    assert got[stocktake_run.CHECK_NOTE] is None
    assert [(r["issue"], r["admitted"]) for r in got[stocktake_run.CHECKED]] == [(FROM_MATE, True), (FROM_GUEST, False)]
    assert world.assigned == [MINE, FROM_MATE]
    assert [s.title for s in world.checked] == [f"題 {FROM_MATE}", f"題 {FROM_GUEST}"]  # 選ばなかった Issue では確かめの AI を起動しない
    assert len(world.asked()) == 1 and got["usd"] == pytest.approx(0.2)


def test_承認を待つ間に選び直しても_確かめ直さず聞き直さない(world: World) -> None:
    for _ in range(2):
        world.run({"wanted": [FROM_GUEST]})
    assert (len(world.checked), len(world.asked())) == (1, 1)


def test_何も選ばなければ_確かめの_AI_を起動しない(world: World) -> None:
    assert world.run()[stocktake_run.CHECKED] == []
    assert (world.checked, world.asked(), world.assigned) == ([], [], [MINE])


def test_確かめ待ちとして見せていない番号は_選んでも確かめへ回らない(world: World) -> None:
    assert world.run({"wanted": [MINE, OTHERS]})[stocktake_run.CHECKED] == []  # 確かめ待ちでない Issue と、ほかの人の担当の Issue
    assert world.checked == []


@pytest.mark.parametrize("action", ["やらない", "前倒し", "そのほか"])
def test_判断待ちに載った確かめ待ちの_Issue_は結果に残らず_ほかは残る(world: World, action: str) -> None:
    rows = [{"issue": n, "action": action, "reason": "理由"} for n in (MINE, FROM_MATE, FROM_GUEST, REWRITTEN)]
    assert [p["issue"] for p in world.run({"pending": rows})["pending"]] == [MINE]


def test_確かめ待ちの_Issue_の行には_不要のマーカーを付けない(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    given: list[Any] = []
    marked = stocktake_run.stocktake_unneeded.Marked([])
    monkeypatch.setattr(stocktake_run, "unneeded_of", lambda *_args: lambda found: given.extend(found) or marked)
    rows = [{"issue": n, "text": "human: 見る", "reason": "無くなった", "evidence": "#9"} for n in (MINE, FROM_GUEST)]
    world.run({"unneeded": rows})
    assert [r["issue"] for r in given] == [MINE]


def test_守りが_Off_なら_選んでも確かめへ回さず_本人に付ける_Issue_も今までどおりである(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stocktake_run.issue_gate, "is_on", lambda main: False)
    got = world.run({"wanted": [FROM_GUEST]})
    assert stocktake_run.CHECKED not in got and world.checked == [] and world.assigned == list(world.issues.writers)


def test_開いた_Issue_の一覧の_1_回分は_AI_の_Bash_の_1_回の出力の上限に収まる() -> None:
    assert limits.value("backlog.read-text", "count") < limits.value("run.bash-output", "count")


def test_確かめの結果を_終わった棚卸しの文に出す() -> None:
    rows = [{"issue": 2, "admitted": True, "why": ""}, {"issue": 3, "admitted": False, "why": "本人の承認を待っている"}]
    assert stocktake_wanted.checked_text(rows, lambda n: f"#{n}") == "確かめへ回した 2 件: #2 流してよい・#3 本人の承認を待っている"
    assert "確かめへ回した 2 件" in stocktake_run.assigned_text({stocktake_run.CHECKED: rows})
