"""Issue の管理先が Redmine のリポジトリ（`issues.primary: redmine`）の `ndf run`（#6347）: チケットの本文を Redmine から読み、
PR を出してマージし、チケットを終了の状態にして、PR を書いた注記（`## 進行` に当たる記録）を残す。偽の redmine-cli で流す。"""

from __future__ import annotations

import json
from pathlib import Path

import fake_redmine
import pytest
from ndf.adapters import redmine, run_log
from ndf.domains import tickets
from ndf.domains.run import criteria_marks, design_gate
from ndf.domains.run.outside import Outside
from ndf.domains.tickets import context_of, read

from .conftest import git
from .test_run import Fake, drive

URL = "https://redmine.example.test"
REDMINE = {
    "primary": "redmine",
    "redmine": {"url": URL, "project": "sample", "statuses": {"done": 5, "rejected": 6, "reopen": 2}, "branch_prefix": "feature/"},
}
# conftest がテストの偽物の外で送らないようにした口の、本物（Issue の管理先のアダプターへ渡す）
_REAL = {name: getattr(Outside, name) for name in ("issue_closed", "append_to_issue", "mark_running")}


class RedmineFake(Fake):
    """AI・検査・PR は偽物で、チケットの読み書きだけは本物の `Outside`（管理先のアダプター）を通す。"""

    issue = Outside.issue
    close_issue = Outside.close_issue
    wait_on = Outside.wait_on
    start_settled = Outside.start_settled
    approval_required = Outside.approval_required
    issue_closed = _REAL["issue_closed"]
    append_to_issue = _REAL["append_to_issue"]
    mark_running = _REAL["mark_running"]

    def create_pr(self, branch: str, base: str, title: str, body: str) -> int:
        self.calls.append("pr")
        self.bodies.append(body)
        return self.next_pr


@pytest.fixture
def redmine_repo(repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, fake_redmine.FakeRedmine]:
    """`issues.primary: redmine` を設定したリポジトリと、チケット 7 を持つ偽の Redmine。"""
    path = repo / ".ndf/project.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "issues": REDMINE}))
    git(repo, "commit", "-qam", "Redmine を Issue の管理先にする")
    git(repo, "push", "-q")
    fake = fake_redmine.FakeRedmine()
    fake.add(7, subject="一覧に絞り込みを足す", description="受け入れ条件: 絞り込みで件数が減る")
    monkeypatch.setattr(redmine, "available", lambda: True)
    monkeypatch.setattr(run_log, "_extra_secrets", [])
    read.reset_cache()
    env = {"HOME": str(tmp_path / "home")}
    monkeypatch.setattr(tickets, "context_of", lambda main: context_of(main, env=env, state=tmp_path / "state" / "o" / "r", runner=fake))
    return repo, fake


def test_チケットの本文で実装し_PR_をマージして_チケットを終了にし_PR_を注記に残す(
    redmine_repo: tuple[Path, fake_redmine.FakeRedmine],
) -> None:
    repo, fake = redmine_repo
    outside = RedmineFake(repo)
    data = drive(repo, outside)
    assert (data["status"], data["pr"]) == ("done", 70)
    assert outside.calls == ["ask", "check", "pr", "merge"]  # 閉じるのは偽物でなく Redmine
    assert "絞り込みで件数が減る" in outside.prompts[0]  # チケットの本文を AI へ渡す
    body = outside.bodies[0]
    assert body.startswith(f"Issue: {URL}/issues/7\n\n")
    assert "Refs redmine#7" in body and "Closes" not in body  # GitHub の #7 を閉じない
    ticket = fake.issues[7]
    assert ticket["status_id"] == 5  # 設定の done の状態
    assert any("https://github.com/o/r/pull/70" in j["notes"] for j in ticket["journals"])


def test_満たせなかった条件があれば_チケットを閉じず_着手の条件と待ちのマーカーを説明に書く(
    redmine_repo: tuple[Path, fake_redmine.FakeRedmine],
) -> None:
    repo, fake = redmine_repo
    outside = RedmineFake(repo)
    outside.unmet = ("human: 本番の画面で件数を確かめる",)
    data = drive(repo, outside)
    assert data["status"] == "done" and fake.issues[7]["status_id"] == 1
    tracker = outside.tracker()
    body = tracker.body(7)
    assert "## 着手の条件" in body and "- human: 本番の画面で件数を確かめる" in body
    assert body.startswith("受け入れ条件: 絞り込みで件数が減る")  # 人の文は書き換えない
    assert not tracker.start_settled(7)  # 待ちのマーカーが付いている
    tracker.unlabel_waiting(7)
    assert tracker.start_settled(7)


def test_承認の前にマージしないマーカーは_説明のマーカーか本文の求めで読む(redmine_repo: tuple[Path, fake_redmine.FakeRedmine]) -> None:
    repo, _fake = redmine_repo
    tracker = RedmineFake(repo).tracker()
    assert not tracker.approval_required(7)
    tracker.require_approval(7)
    assert tracker.approval_required(7)


def test_受け入れ条件の行は_人の文を書き換えずに_NDF_のまとまりへ足し_条件として読める(
    redmine_repo: tuple[Path, fake_redmine.FakeRedmine],
) -> None:
    repo, _fake = redmine_repo
    tracker = RedmineFake(repo).tracker()
    before = tracker.body(7)
    tracker.add_criterion(7, design_gate.CRITERION)
    assert tracker.body(7).startswith(before.rstrip()) and criteria_marks.has_design(tracker.body(7))
