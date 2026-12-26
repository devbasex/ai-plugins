"""流している間に Issue の本文へ足された書き換えと着手の条件を、PR を出す前とマージの前に読み直す（#6544）。"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import pytest
from ndf.adapters.github_create import Assignees
from ndf.domains.run import advance, claims, flow, leftover
from ndf.domains.run.outside import Answer
from ndf.domains.run.spend import Spend

from .test_run import Fake, _with_phase

BODY = "表を出す\n\n## 受け入れ条件\n\n- [ ] 一覧に出る\n"
EDITED = BODY.replace("一覧に出る", "一覧に出ない")
WAIT = f"{BODY}\n## 着手の条件\n\n- [ ] human: オーナーが進め方を選ぶ\n"


class Editing(Fake):
    """`after` の工程（実装の AI の回答 `ask`・PR を出す `pr`）を 1 回目に終えた時に、Issue の本文を `body` へ書き換える。
    `body` が None なら、次の 1 回（PR を出す前の読み直し）だけ本文を読めなくする。"""

    def __init__(self, main: Path, after: str, body: Optional[str]):
        super().__init__(main)
        self.issue_text = {"title": "直す", "body": BODY}
        self.after, self.later, self.unreadable = after, body, False

    def _edit(self, step: str) -> None:
        if step != self.after or self.calls.count(step) != 1:
            return
        if self.later is None:
            self.unreadable = True
        else:
            self.issue_text = {"title": "直す", "body": self.later}

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        answer = super().ask(prompt, worktree, step, env)
        self._edit("ask")
        return answer

    def create_pr(self, branch: str, base: str, title: str, body: str, assignees: Assignees) -> int:
        number = super().create_pr(branch, base, title, body, assignees)
        self._edit("pr")
        return number

    def issue(self, number: int) -> dict:
        if self.unreadable:
            self.unreadable = False
            raise RuntimeError("GitHub に届かない")
        return self.issue_text


@pytest.fixture
def run(repo: Path, monkeypatch: pytest.MonkeyPatch):
    """偽の GitHub を渡すと、初期開発のフェーズのリポジトリで Issue 7 を流して記録を返す。"""
    _with_phase(repo, "initial")
    monkeypatch.setattr(advance.git.Git, "remote_repo", lambda self: "o/r")

    def go(outside: Fake) -> dict:
        monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: outside)
        return advance.run_all([7], 1, repo, None)[0].data

    return go


def test_実装の後_PR_を出す前に本文の人が書いた所が変わると_PR_を出さずに実装の工程へ戻る(run, repo: Path) -> None:
    outside = Editing(repo, "ask", EDITED)
    data = run(outside)
    assert data["status"] == "done"
    assert outside.calls == ["ask", "check", "ask", "check", "pr", "merge", "close"]
    assert "Issue の本文が人の手で書き換えられた" in outside.prompts[1]
    assert data[leftover.AUTHORED] == leftover.authored_hash(EDITED)


def test_PR_を出した後_マージの前に本文が変わると_マージせずに実装の工程へ戻る(run, repo: Path) -> None:
    outside = Editing(repo, "pr", EDITED)
    data = run(outside)
    assert data["status"] == "done"
    assert outside.calls == ["ask", "check", "pr", "ask", "check", "merge", "close"]
    assert outside.updated  # 出した PR は、作り直した実装で書き直す
    assert "Issue の本文が人の手で書き換えられた" in outside.prompts[1]


@pytest.mark.parametrize(("after", "stopped_at"), [("ask", "pr"), ("pr", "merge")])
def test_流し始めた後に着手の条件へ満たされていない行が足されると_PR_とマージに進まず条件待ちで止まる(
    run, repo: Path, after: str, stopped_at: str
) -> None:
    outside = Editing(repo, after, WAIT)
    data = run(outside)
    assert (data["status"], data["step"]) == ("stopped", stopped_at)
    assert "オーナーが進め方を選ぶ" in data["reason"]
    assert outside.calls.count("pr") == (0 if after == "ask" else 1)
    assert "merge" not in outside.calls


def test_足された_decide_の行でも止まり_チェックの付いた行では止まらない(run, repo: Path) -> None:
    line = "- [ ] decide: 案 A か案 B か"
    added = Editing(repo, "ask", f"{BODY}\n## 着手の条件\n\n{line}\n")
    assert (run(added)["status"], "pr" in added.calls) == ("stopped", False)
    checked = Editing(repo, "ask", f"{BODY}\n## 着手の条件\n\n{line.replace('[ ]', '[x]')}\n")
    assert run(_fresh(repo, checked))["status"] == "done"


def _fresh(repo: Path, outside: Fake) -> Fake:
    """前の回の記録を始めからに戻した偽の GitHub。"""
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    flow.reset_record(job)
    flow.keep(job)
    return outside


def test_流す前からあった満たされていない条件では止まらない(run, repo: Path) -> None:
    outside = Editing(repo, "ask", WAIT)
    outside.issue_text = {"title": "直す", "body": WAIT}
    assert run(outside)["status"] == "done"


def test_NDF_の追記だけが増えたときと本文が変わらないときは今までどおり進む(run, repo: Path) -> None:
    added = f"{BODY}\n## 進行\n\n- 確かめた\n\n## ndf supervisor の追記（工程 check の止まり）\n\n検査の出力を読む\n"
    outside = Editing(repo, "ask", added)
    assert run(outside)["status"] == "done"
    assert outside.calls == ["ask", "check", "pr", "merge", "close"]
    same = Editing(repo, "ask", BODY)
    assert run(_fresh(repo, same))["status"] == "done"
    assert same.calls == ["ask", "check", "pr", "merge", "close"]


class UnreadableAfterTriage(Editing):
    """本文を読む見分けの工程（`need_review`。#6873）の後の 1 回（PR を出す前の読み直し）だけ、本文を読めなくする。"""

    def decide(self, prompt: str, cwd: Path, step: object, schema: str) -> tuple[dict, Spend, Optional[str]]:
        answer = super().decide(prompt, cwd, step, schema)
        self.unreadable = schema.endswith("need_review.schema.json")
        return answer


def test_本文を読めないときは知らせて今までどおり進む(run, repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    outside = UnreadableAfterTriage(repo, "ask", BODY)
    assert run(outside)["status"] == "done"
    assert outside.calls == ["ask", "check", "pr", "merge", "close"]
    said = capsys.readouterr()
    assert "Issue の本文を読み直せないので、今までどおり進む" in said.out + said.err


def test_承認の済んだ実行は本文が変わっても実装へ戻さず_書き換えを知らせて進む(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    outside = Fake(repo)
    outside.issue_text = {"title": "直す", "body": EDITED}
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    job.data[leftover.AUTHORED] = leftover.authored_hash(BODY)
    job.data[claims.START_WAITS] = []
    job.data["approvals"] = [{"step": "approve_merge", "approved": True, "reason": None, "at": "2026-12-19T13:00:00+00:00"}]
    claims.recheck_body(job, outside)  # 実装へ戻す `flow.Edited` を上げない
    said = capsys.readouterr()
    assert "承認の後に Issue の本文が人の手で書き換えられた" in said.out + said.err
    job.data["approvals"] = []
    with pytest.raises(flow.Edited):
        claims.recheck_body(job, outside)


def test_足された_check_の行でも止まり_止まりの理由は_supervisor_が条件待ちと見分ける頭で始まる(run, repo: Path) -> None:
    outside = Editing(repo, "ask", f"{BODY}\n## 着手の条件\n\n- [ ] check: staging: 画面に一覧が出る\n")
    data = run(outside)
    assert (data["status"], data["step"]) == ("stopped", "pr")
    assert claims.waits_added(data["reason"]) and "check: staging: 画面に一覧が出る" in data["reason"]


def test_足された行が満たされたら_止まった工程の続きから流す(run, repo: Path) -> None:
    line = "- [ ] decide: 案 A か案 B か"
    outside = Editing(repo, "ask", f"{BODY}\n## 着手の条件\n\n{line}\n")
    assert run(outside)["step"] == "pr"
    outside.issue_text = {"title": "直す", "body": f"{BODY}\n## 着手の条件\n\n{line.replace('[ ]', '[x]')}\n"}
    outside.calls.clear()
    assert run(outside)["status"] == "done"
    assert outside.calls == ["pr", "merge", "close"]  # 実装からやり直さない
