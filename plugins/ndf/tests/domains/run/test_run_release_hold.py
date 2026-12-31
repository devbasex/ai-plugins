"""版上げの承認の後に、版上げの PR と衝突する PR をマージしない。衝突した版上げの PR は使い回さず、作り直して承認を求め直す（#7754）。"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from ndf.adapters import github_queue
from ndf.adapters.git import Git
from ndf.adapters.github_merge import MergeOutcome
from ndf.core import places
from ndf.core.json_files import read_json
from ndf.domains.run import children, order, release_hold
from ndf.domains.run import release as run_release
from ndf.domains.run.outside import Outside

from .conftest import git
from .test_run import Fake, drive
from .test_run_order import DEAD, _swap_sleep
from .test_run_release import _develop_to_main, made  # noqa: F401 fixture も持ち込む

BUMP = 9


def _bump_branch(main: Path, name: str = "a.txt") -> str:
    """`name` を書き換えた版上げのブランチを origin に作り、その先頭を返す。"""
    git(main, "checkout", "-q", "-b", "release/v2")
    (main / name).write_text("版上げ\n")
    git(main, "add", "-A")
    git(main, "commit", "-qm", "版上げ")
    git(main, "push", "-q", "origin", "release/v2")
    head = git(main, "rev-parse", "HEAD").strip()
    git(main, "checkout", "-q", "main")
    return head


def _feature(main: Path) -> str:
    """`a.txt` を書き換えた、Issue の PR の先頭。"""
    git(main, "checkout", "-q", "-b", "feature")
    (main / "a.txt").write_text("機能\n")
    git(main, "commit", "-qam", "機能")
    head = git(main, "rev-parse", "HEAD").strip()
    git(main, "checkout", "-q", "main")
    return head


# --- ndf run の側: 止めを読む ---------------------------------------------------------------


@pytest.mark.parametrize(("changed", "waits"), [("a.txt", 1), ("b.txt", 0)])
def test_承認した版上げの_PR_と衝突する_PR_だけが_版上げが終わるまでマージを待つ(
    repo: Path, monkeypatch: pytest.MonkeyPatch, changed: str, waits: int
) -> None:
    folder, outside, seen = repo / ".ndf/run", Fake(repo), []
    release_hold.hold_conflicts(folder, BUMP, _bump_branch(repo, changed), "main")

    def sleep(_seconds: float) -> None:  # 待つ間はマージしていない。版上げのマージが終わると止めが消える
        waiting = json.dumps(read_json(folder / release_hold.RECORD))
        seen.append((outside.calls.count("merge"), str(BUMP) in waiting))
        release_hold.lift(folder)

    _swap_sleep(monkeypatch, sleep)
    assert drive(repo, outside)["status"] == "done"
    assert seen == [(0, True)] * waits
    assert outside.calls.count("merge") == 1


def test_マージを送る直前に止められたら_失敗にせず待ってから送り直す(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder, outside, head = repo / ".ndf/run", Fake(repo), _bump_branch(repo)
    outside.merge_errors = [release_hold.Held("承認された")]
    real = outside.merge

    def merge(*args: Any, **kwargs: Any) -> None:
        if "merge" not in outside.calls:  # CI を待つ間に版上げが承認された
            release_hold.hold_conflicts(folder, BUMP, head, "main")
        real(*args, **kwargs)

    outside.merge = merge  # type: ignore[method-assign]
    _swap_sleep(monkeypatch, lambda _seconds: release_hold.lift(folder))
    data = drive(repo, outside)
    assert (data["status"], data["repairs"], outside.calls.count("merge")) == ("done", 0, 2)


def test_止めない_PR_は_別のブランチへ入るもの_CI_を直す_Issue_のもの_書いたプロセスが死んだ止めの後のもの(
    repo: Path, tmp_path: Path
) -> None:
    folder = tmp_path / "run"
    folder.mkdir()
    head, mine, g = _bump_branch(repo), _feature(repo), Git(repo)
    release_hold.hold_conflicts(folder, BUMP, head, "main")
    reason = release_hold.waits_for_release(folder, 7, g, mine, "main")
    assert reason is not None and f"#{BUMP}" in reason and "a.txt" in reason
    assert release_hold.waits_for_release(folder, 7, g, mine, "develop") is None
    order.hold_merges(folder, 7, "落ちている")  # 直らないと、承認した版上げも始まらない
    assert release_hold.waits_for_release(folder, 7, g, mine, "main") is None
    assert release_hold.waits_for_release(folder, 8, g, mine, "main") is not None
    held = json.loads((folder / release_hold.RECORD).read_text())
    (folder / release_hold.RECORD).write_text(json.dumps({**held, "pid": DEAD}))
    assert release_hold.waits_for_release(folder, 8, g, mine, "main") is None


def test_先頭を取れず衝突を試せなければ_止める(repo: Path, tmp_path: Path) -> None:
    release_hold.hold_conflicts(tmp_path, BUMP, "f" * 40, "main")
    assert "試せない" in str(release_hold.waits_for_release(tmp_path, 7, Git(repo), _feature(repo), "main"))


def test_止めを外すのは書いたプロセスだけ(tmp_path: Path) -> None:
    release_hold.hold_conflicts(tmp_path, BUMP, "f" * 40, "main")
    held = json.loads((tmp_path / release_hold.RECORD).read_text())
    (tmp_path / release_hold.RECORD).write_text(json.dumps({**held, "pid": os.getppid()}))  # 版上げのプロセスが引き継いだ
    release_hold.lift(tmp_path)
    assert (tmp_path / release_hold.RECORD).exists()


class _Queue:
    """PR がマージキューにあれば外せる GitHub。`queued` は送る前からキューにあるか。"""

    repo = "o/r"

    def __init__(self, head: str, queued: bool) -> None:
        self.head, self.queued, self.sent = head, queued, 0

    def pull(self, number: int) -> Any:
        return SimpleNamespace(number=number, merged=False, head_sha=self.head, base_ref="main", mergeable=True, state="open")

    def in_merge_queue(self, _number: int) -> bool:
        return self.queued

    merge_queue_place = in_merge_queue

    def repository(self, _query: str, _variables: dict[str, Any]) -> dict[str, Any]:
        return {"pullRequest": {"id": "PR", "isInMergeQueue": self.queued, "merged": False, "reviewDecision": None}}

    def graphql(self, query: str, _variables: dict[str, Any]) -> dict[str, Any]:
        assert "dequeuePullRequest" in query
        self.queued = False
        return {}

    def merge(self, *_args: Any, **_kwargs: Any) -> MergeOutcome:
        self.sent += 1
        return MergeOutcome(True, None, "", self.head)


@pytest.mark.parametrize("queued", [False, True])
def test_本物のマージの口は_送る直前に止め_キューにあればキューから外す(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, queued: bool
) -> None:
    folder = tmp_path / "run"
    folder.mkdir()
    release_hold.hold_conflicts(folder, BUMP, _bump_branch(repo), "main")
    mine = _feature(repo)
    hub, out = _Queue(mine, queued), Outside(repo, "o/r", "Read")
    monkeypatch.setattr(out, "_hub", lambda: hub)
    with children.owned_by_issue(folder, 7), pytest.raises(release_hold.Held):
        out.merge(70, mine, [], 60, 1, "merge")
    assert (hub.sent, hub.queued) == (0, False)


def test_キューに無い_PR_は外したことにしない() -> None:
    assert github_queue.leave_queue(_Queue("h", False), 70) is False  # type: ignore[arg-type]


# --- 版上げの側 ---------------------------------------------------------------------------


def _held_pull(made: SimpleNamespace) -> Any:  # noqa: F811
    held = read_json(places.resolve("ndf-run", made.work) / release_hold.RECORD)
    return None if held is None else held["pr"]


def _watch(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, Any]]:  # noqa: F811
    """CI を読む時・マージを送る時・Release を読む時に、止めている版上げの PR を写す。"""
    seen: list[tuple[str, Any]] = []

    def spy(name: str) -> None:
        real: Callable[..., Any] = getattr(made.hub, name)
        monkeypatch.setattr(made.hub, name, lambda *a, **kw: (seen.append((name, _held_pull(made))), real(*a, **kw))[1])

    for name in ("check_runs", "merge"):
        spy(name)
    return seen


def _ask(made: SimpleNamespace, approve: bool = False) -> dict[str, Any]:  # noqa: F811
    with pytest.raises(run_release.ApprovalWaiting) as waiting:
        run_release.release("patch", made.work, approve=approve)
    return waiting.value.approval


def _conflict(made: SimpleNamespace, number: int) -> None:  # noqa: F811
    made.hub.prs = [p._replace(mergeable=False) if p.number == number else p for p in made.hub.prs]


def test_承認を受けた版上げは_CI_の待ちからマージまで止めを持ち_承認の前とマージの後は持たない(
    made: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _develop_to_main(made, "production")
    seen = _watch(made, monkeypatch)
    _ask(made)
    assert {held for _name, held in seen} == {None}
    seen.clear()
    run_release.release("patch", made.work, approve=True)
    bump = [held for name, held in seen if name == "merge"]
    assert seen[0] == ("check_runs", BUMP) and bump == [BUMP, None]  # 2 つ目は main を develop へ戻す PR
    assert _held_pull(made) is None


def test_承認した版上げが止まったら_止めを外す(made: SimpleNamespace) -> None:  # noqa: F811
    _develop_to_main(made, "production")
    _ask(made)
    made.hub.conclusion = "failure"
    with pytest.raises(run_release.ReleaseError, match="CI が通らない"):
        run_release.release("patch", made.work, approve=True)
    assert _held_pull(made) is None


def test_衝突した_PR_が開いていても使い回さず_作り直して承認を求め直す(made: SimpleNamespace) -> None:  # noqa: F811
    _develop_to_main(made, "production")
    first = _ask(made)
    _conflict(made, BUMP)
    again = _ask(made, approve=True)  # 前の承認は、作り直した PR の承認にしない
    assert (first["version"], again["version"]) == ("1.2.4", "1.2.4")
    assert again["pr"] != first["pr"] and f"#{BUMP} は main と衝突したので、版上げが閉じた" in again["reask"]
    assert "承認済みだった" in again["reask"]
    assert (made.hub.pull(BUMP).state, made.hub.merges) == ("closed", [])
    run_release.release("patch", made.work, approve=True)
    assert made.hub.merges[0] == int(again["pr"].rsplit("/", 1)[1])


def test_承認の後にマージが衝突で断られたら_頼みを待たずに作り直して承認を求め直す(
    made: SimpleNamespace,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _develop_to_main(made, "production")
    first = _ask(made)

    def refused(number: int, expect_head: str, method: str | None = None) -> MergeOutcome:
        _conflict(made, number)
        return MergeOutcome(False, "base_conflict", "Pull request has merge conflicts", expect_head)

    monkeypatch.setattr(made.hub, "merge", refused)
    again = _ask(made, approve=True)
    assert again["pr"] != first["pr"] and made.hub.pull(BUMP).state == "closed"
    assert f"#{BUMP} は main と衝突したので、版上げが閉じた。前に求めた承認は、承認済みだった" in again["reask"]


def test_作り直した_PR_も衝突したら_繰り返さずに止まる(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    def refused(number: int, expect_head: str, method: str | None = None) -> MergeOutcome:
        _conflict(made, number)
        return MergeOutcome(False, "base_conflict", "Pull request has merge conflicts", expect_head)

    monkeypatch.setattr(made.hub, "merge", refused)
    with pytest.raises(run_release.ReleaseError, match="merge conflicts"):
        run_release.release("patch", made.work)
    assert len(made.hub.created) == 2
