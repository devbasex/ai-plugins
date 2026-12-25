"""運用の Issue（#7174）: ラベルとマーカーでの見分け、本文の手順の読み書き、`ndf run` がコードを書かずに止まること、同時に渡す数の設定。"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Any

import pytest
from ndf.adapters import git as git_adapter
from ndf.domains.run import criteria_marks, flow, issues, lock, operation, report, trackers
from ndf.domains.run.operation import AI, HUMAN, Step
from ndf.domains.run.outside import Outside
from ndf.domains.settings import write
from tickets_world import World, joined

from .test_run_lock import _run_all

BODY = """背景

## 手順

- [x] AI: 下書きを作る
  - 結果: 作った
- [ ] 人: 登録の画面で送信する 【開く所】 登録の画面
  - 理由: 本人の認証が必要
  - 補足: 送信は 1 回だけ
- 画面を見る

## 受け入れ条件

- [ ] 登録が済む
"""


class _Hub:
    """Issue 1 件を持つ GitHub。"""

    repo = "o/r"

    def __init__(self, body: str = BODY) -> None:
        self.body, self.labels = body, ["bug"]

    def rest(self, method: str, path: str, data: Any = None) -> dict:
        if method == "POST":
            self.labels += data["labels"]
        if method == "PATCH":
            self.body = data["body"]
        return {"body": self.body, "labels": [{"name": n} for n in self.labels]}

    def issue_body(self, number: int) -> Any:
        return self


def _github() -> trackers.Tracker:
    return issues.GitHubIssues.of(_Hub())  # type: ignore[arg-type]


@pytest.fixture
def redmine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    subprocess.run(["git", "init", "-q", str(tmp_path / "main")], check=True)  # 本文の書き換えのロックはリポジトリの保存先に置く
    world = joined(tmp_path, monkeypatch)
    world.fake.add(7, description=BODY)
    return world


def _redmine(world: World) -> trackers.Tracker:
    return trackers.open_tracker(world.main, lambda: pytest.fail("GitHub を読んだ"), "o/r")


@pytest.fixture(params=["github", "redmine"])
def tracker(request: pytest.FixtureRequest) -> trackers.Tracker:
    return _github() if request.param == "github" else _redmine(request.getfixturevalue("redmine"))


def test_運用の_Issue_のマーカーは_付けると読める(tracker: trackers.Tracker) -> None:
    assert not tracker.is_operation(7)
    tracker.add_label(7, operation.LABEL)
    assert tracker.is_operation(7)


def test_Redmine_でも_起票と同時に運用の_Issue_のマーカーを付けられる(redmine: World) -> None:
    tracker = _redmine(redmine)
    url = tracker.file("ストアへ登録する", "本文", "2026-01-01T00:00:00Z", labels=[operation.LABEL])
    assert tracker.is_operation(int(url.rsplit("/", 1)[-1]))


def test_手順の行う人と理由と済みと結果を読み_次の手順は済んでいない最初のもの() -> None:
    steps = operation.steps_of(BODY)
    submit = Step(HUMAN, "登録の画面で送信する 【開く所】 登録の画面", why="本人の認証が必要")
    assert steps == [Step(AI, "下書きを作る", True, "作った"), submit, Step(HUMAN, "画面を見る")]  # 行う人の無い行は人の手順
    assert operation.next_step(steps) == submit
    assert operation.next_step(s._replace(done=True) for s in steps) is None
    assert operation.steps_of("背景だけ") == operation.steps_of(None) == []


def test_書いた手順の章は同じ手順に読める() -> None:
    steps = [Step(AI, "下書きを作る", True, "作った"), Step(HUMAN, "送信する", why="公開の決定になる")]
    assert operation.steps_of(operation.steps_section(steps)) == steps


def test_済みにするとチェックと結果が_1_行で本文に残り_続きの手順から読める(tracker: trackers.Tracker) -> None:
    for _ in range(2):  # 同じ記録を 2 回しても 1 回と同じ
        tracker.put_steps(7, operation.finished_section(tracker.body(7), 1, "送信した\n番号が出た"))
    body = tracker.body(7)
    steps = operation.steps_of(body)
    assert (steps[1].done, steps[1].result, steps[1].why) == (True, "送信した 番号が出た", "本人の認証が必要")
    assert operation.next_step(steps) == Step(HUMAN, "画面を見る")
    assert "補足: 送信は 1 回だけ" in body.rpartition(operation.HEADING)[2]  # 手順でない行も残す
    assert criteria_marks.unchecked_criteria(body) == ["登録が済む"]


def test_手順の無い_Issue_に手順を書ける(redmine: World) -> None:
    redmine.fake.add(8, description="背景だけ")
    empty = issues.GitHubIssues.of(_Hub("背景だけ"))  # type: ignore[arg-type]
    for tracker in (_redmine(redmine), empty):
        tracker.put_steps(8, operation.steps_section([Step(AI, "調べる")]))
        assert operation.steps_of(tracker.body(8)) == [Step(AI, "調べる")]


def test_Redmine_の人の文は_手順を書いても変わらない(redmine: World) -> None:
    tracker = _redmine(redmine)
    tracker.add_label(7, operation.LABEL)
    tracker.put_steps(7, operation.finished_section(tracker.body(7), 1, "送信した"))
    assert redmine.fake.issues[7]["description"].startswith(BODY)
    assert tracker.is_operation(7)


def test_残っている受け入れ条件は_同じ文の行のどこかにチェックがあれば除く() -> None:
    body = "## 受け入れ条件\n\n- [ ] 登録が済む\n- [ ] 公開される\n\n## ほか\n\n## 受け入れ条件\n\n- [x] 登録が済む\n"
    assert criteria_marks.unchecked_criteria(body) == ["公開される"]


def test_ndf_run_は運用の_Issue_を流さず_オーガナイザーが進めると伝えて止まる(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(Outside, "is_operation", lambda self, number: number == 7)
    ran: list[int] = []

    def finish(job: flow.Job) -> None:
        ran.append(job.number)
        job.data["status"] = flow.DONE

    _run_all(repo, monkeypatch, [7, 8], finish)
    assert ran == [8]
    row = report.progress_rows(repo / ".ndf/run", [7])[0]
    assert row["result"] == flow.STOPPED and "運用の Issue" in row["reason"] and "オーガナイザー" in row["reason"]
    assert lock.read_locks(git_adapter.Git(repo), "origin") == {}  # ロックを残さない
    monkeypatch.setattr(Outside, "is_operation", lambda self, number: False)
    _run_all(repo, monkeypatch, [7], finish)
    assert ran == [8, 7]  # ラベルを外せば、ふつうの Issue として流れる


def test_同時に人へ渡す数は_書かなければ_1_で_設定で変えられる() -> None:
    assert operation.hand_limit(os.environ) == 1
    write.remember(os.environ, operation.LIMIT_KEY, 3)
    assert operation.hand_limit(os.environ) == 3
