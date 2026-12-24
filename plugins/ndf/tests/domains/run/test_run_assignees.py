"""番号を挙げて流す Issue の担当者（#7115）: 担当者に関わらず流し、担当者がいなければ本人を付け、ほかの人の担当なら流す前に知らせる。"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from ndf.adapters.github import Viewer
from ndf.domains.run import advance, claims, detach, flow, lock
from ndf.domains.run import cli as run_cli
from ndf.domains.run.issues import GitHubIssues
from ndf.domains.run.outside import Outside
from ndf.domains.run.trackers import Tracker
from ndf.domains.settings import write
from tickets_world import joined

from .test_run import Fake
from .test_run_redmine_marks import _hub

ME, OTHER = 7, 77
_TAKE_CHARGE = Outside.take_charge  # conftest が差し替える前の本物


class Hub:
    """Issue 7 の担当者（利用者の ID）を持つ GitHub。`refuse` なら担当者を足す要求を断る。"""

    repo = "o/r"

    def __init__(self, *held: int, refuse: bool = False) -> None:
        self.held, self.refuse = list(held), refuse

    def viewer(self) -> Viewer:
        return Viewer("me", ME)

    def rest(self, method: str, path: str, body: Any = None) -> dict[str, Any]:
        if method == "POST":
            assert path == "/repos/o/r/issues/7/assignees"
            if self.refuse:
                raise RuntimeError("権限が無い")
            self.held += [{"me": ME}[name] for name in body["assignees"]]
        return {"assignees": [{"id": n, "login": {ME: "me"}.get(n, "alice")} for n in self.held]}


World = tuple[Tracker, Callable[[], list[int]]]


def _github(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, held: list[int]) -> World:
    hub = Hub(*held)
    return GitHubIssues.of(hub), lambda: hub.held  # type: ignore[arg-type]


def _redmine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, held: list[int]) -> World:
    from ndf.domains.run import trackers

    w = joined(tmp_path / "redmine", monkeypatch)
    w.fake.add(7, assigned_to_id=held[0] if held else None, assigned_to_name="alice")

    def now() -> list[int]:
        found = w.fake.issues[7]["assigned_to_id"]
        return [] if found is None else [int(found)]

    return trackers.open_tracker(w.main, _hub, "o/r"), now


class Charged(Fake):
    """担当者だけを本物の処理で、管理先 `issues` へ読み書きする外の口。"""

    take_charge = _TAKE_CHARGE

    def __init__(self, main: Path, issues: Tracker):
        super().__init__(main)
        self.issues = issues

    def tracker(self) -> Tracker:
        return self.issues


def _run(repo: Path, monkeypatch: pytest.MonkeyPatch, outside: Charged, seen: Callable[[], Any]) -> list[Any]:
    """`ndf run 7` を流し、工程が始まったときの `seen()` を返す。"""
    started: list[Any] = []
    monkeypatch.setattr(advance, "make_outside", lambda main, account=None: outside)
    monkeypatch.setattr(flow, "run", lambda job, *_args: started.append(seen()))
    advance.run_all([7], 1, repo)
    return started


@pytest.mark.parametrize("tracker_of", [_github, _redmine], ids=["GitHub", "Redmine"])
@pytest.mark.parametrize(
    ("held", "after", "told"),
    [([], [ME], False), ([OTHER], [OTHER], True), ([ME], [ME], False)],
    ids=["担当者なし", "ほかの人", "本人"],
)
def test_番号で頼んだ_Issue_は絞る設定でも流れ_担当者がいなければ本人が付き_ほかの人の担当は流す前に知らせる(
    repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tracker_of: Any,
    held: list[int],
    after: list[int],
    told: bool,
) -> None:
    write.set_value(repo, "queue.assignee", "me", "local", None, None)
    issues, now = tracker_of(tmp_path, monkeypatch, held)
    started = _run(repo, monkeypatch, Charged(repo, issues), lambda: (now(), capsys.readouterr().err))
    ((assigned, err),) = started  # 1 回だけ流れた
    assert assigned == after
    assert ("alice が担当している" in err) is told


def test_本人を付けられなくても_理由を知らせて流す(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    outside = Charged(repo, GitHubIssues.of(Hub(refuse=True)))  # type: ignore[arg-type]
    (err,) = _run(repo, monkeypatch, outside, lambda: capsys.readouterr().err)
    assert "権限が無い" in err


def test_ほかのマシンが流している_Issue_の担当者は変えない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hub = Hub()
    assert lock.take_lock(claims.git.Git(repo), "origin", 7, "別のマシン").lock is not None
    outside = Charged(repo, GitHubIssues.of(hub))  # type: ignore[arg-type]
    _run(repo, monkeypatch, outside, lambda: None)
    assert hub.held == []


def test_即時修正の_PR_の担当者は変えない(repo: Path) -> None:
    hub = Hub()
    assert Charged(repo, GitHubIssues.of(hub)).pulls_as_issues().take_charge(7) is None  # type: ignore[arg-type]
    assert hub.held == []


@pytest.mark.ndf_bad_result  # items の session の行を結果のスキーマがまだ持たない（`test_run_outcome` と同じ）
def test_detach_は起動する前にほかの人の担当を結果で知らせ_担当者を変えない(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    hub = Hub(OTHER)
    monkeypatch.chdir(repo)
    monkeypatch.setattr(run_cli, "_issues_at", lambda main: GitHubIssues.of(hub))  # type: ignore[arg-type]
    monkeypatch.setattr(detach, "tmux_missing", lambda environ: None)
    monkeypatch.setattr(detach, "start_detached", lambda *_args: detach.Launched("始めた", detach.Session("s", [7])))
    assert run_cli.main(["7", "--detach"]) == 0
    (note,) = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["warnings"]
    assert note.startswith("#7 は alice が担当している") and hub.held == [OTHER]
