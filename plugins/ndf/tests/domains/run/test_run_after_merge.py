"""マージの直後に GitHub への接続が切れても、クリーンアップの書き込みを失わない（`after_merge`。#7801）。"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf.adapters.github import GitHubError
from ndf.checks import spec_model
from ndf.domains.queue import connections, events, shape
from ndf.domains.queue.connection_world import ConnectionOps
from ndf.domains.run import claims, design_only, flow, issues, lock, outage, outcome, report, steps
from ndf.domains.run.outside import Answer, Outside

from .test_run import Fake
from .test_run_lock_outage import LIFE, Network, _held
from .test_run_outage import OFFLINE
from .test_run_outage import net as net  # noqa: PLC0414 fixture
from .test_run_pulse import _drive

BODY = "表を出す\n\n## 受け入れ条件\n\n- [ ] 設計書に列を書く\n- [ ] 一覧に出る\n"
DESIGN = "decide: 設計の承認: https://github.com/o/r/pull/70"
UNMET = ("decide: 設計の承認: <この設計の PR の URL>", "一覧の作りが未実装")
RUNNING = lock.running_label("a")
DENIED = GitHubError("Resource not accessible by integration", status=403)
Failing = Callable[[int], Optional[Exception]]


def _never(_number: int) -> None:
    return None


class Hub:
    """Issue 7 の本文・ラベル・状態を持つ GitHub。`before(n)` は n 番目の要求が届く前の失敗、`after(n)` は届いた後の失敗。"""

    repo = "o/r"

    def __init__(self, before: Failing = _never, after: Failing = _never) -> None:
        self.text, self.labels, self.closed = BODY, [RUNNING], False
        self.before, self.after, self.count = before, after, 0
        self.written: list[str] = []

    def _send(self, act: Callable[[], Any]) -> Any:
        self.count += 1
        number = self.count
        if (lost := self.before(number)) is not None:
            raise lost
        got = act()
        if (lost := self.after(number)) is not None:
            raise lost
        return got

    def issue_body(self, number: int) -> Any:
        return self._send(lambda: SimpleNamespace(body=self.text))

    def close_issue(self, number: int) -> None:
        self._send(lambda: self._write("close", {}))

    def rest(self, method: str, path: str, payload: Optional[Mapping[str, Any]] = None) -> None:
        self._send(lambda: self._write(method, payload or {}))

    def _write(self, method: str, payload: Mapping[str, Any]) -> None:
        self.written.append(method)
        if method == "close":
            self.closed = True
        elif method == "PATCH":
            self.text = payload["body"]
        elif method == "POST":
            self.labels += [name for name in payload["labels"] if name not in self.labels]
        elif RUNNING in self.labels:
            self.labels.remove(RUNNING)
        else:
            raise GitHubError("Label does not exist", status=404)


class Merged(Fake):
    """マージの後の Issue への書き込みを、本物のアダプターで `Hub` へ送る。"""

    def __init__(self, main: Path, hub: Hub, unmet: Sequence[str]) -> None:
        super().__init__(main)
        self.hub, self.unmet = hub, tuple(unmet)
        self.issue_text = {"title": "直す", "body": BODY}

    def tracker(self) -> Any:
        return issues.GitHubIssues(lambda: self.hub, "o/r")  # type: ignore[arg-type,return-value]

    def ask(self, prompt: str, worktree: Path, step: object, env: Optional[dict] = None) -> Answer:
        return super().ask(prompt, worktree, step, env)._replace(unmet_code=bool(self.unmet))

    def issue(self, number: int) -> dict:
        return {"title": "直す", "body": self.tracker().body(number)} if "merge" in self.calls else self.issue_text

    def wait_on(self, number: int, unmet: Sequence[str]) -> None:
        self.tracker().wait_on(number, unmet)

    def note_in_issue(self, number: int, heading: str, text: str) -> None:
        if heading == design_only.HEADING:
            Outside.note_in_issue(self, number, heading, text)

    def close_issue(self, number: int, note: str = "") -> None:
        self.tracker().close(number, note)

    def mark_running(self, number: int, who: str, on: bool) -> None:
        self.tracker().mark_running(number, who, on)


def _cut_at(net: Network, first: int, look: Callable[[], None] = lambda: None) -> Failing:
    """`first` 番目の要求で接続を切る。戻るまでの要求も失敗する。`look` は切れた時に呼ぶ。"""

    def lost(number: int) -> Optional[Exception]:
        if number == first:
            net.fail(LIFE / 10)
            look()
        return OFFLINE if net.clock.elapsed < net.until else None

    return lost


def _run(repo: Path, hub: Hub, unmet: Sequence[str]) -> tuple[dict[str, Any], Merged]:
    """最後まで流し、終わったらロックを外す（`ndf run` と同じ順）。"""
    outside, held = Merged(repo, hub, unmet), _held(repo)
    data = _drive(repo, outside, held)
    claims.unlock_finished([flow.Job(7, repo / ".ndf/run", repo, outside, data, held)], outside)
    return data, outside


@pytest.mark.parametrize("answered", [False, True], ids=["届く前に切れる", "届いた後に応答だけが切れる"])
@pytest.mark.parametrize("first", range(1, 8))
def test_設計の_PR_のマージの後のどこで切れても_戻ると残りだけを書き_二重にならない(
    repo: Path, net: Network, first: int, answered: bool
) -> None:
    cut = _cut_at(net, first)
    hub = Hub(after=cut) if answered else Hub(before=cut)
    data, outside = _run(repo, hub, UNMET)
    assert hub.count > first  # クリーンアップの途中で切れている
    assert (data["status"], outside.calls.count("merge"), outside.calls.count("pr")) == (flow.DONE, 1, 1)
    assert hub.labels == ["ndf: waiting"]
    assert hub.text.count(DESIGN) == hub.text.count(design_only.HEADING) == hub.text.count("## 着手の条件") == 1
    assert "unwritten" not in data


@pytest.mark.parametrize("answered", [False, True], ids=["届く前に切れる", "届いた後に応答だけが切れる"])
@pytest.mark.parametrize("first", [1, 2], ids=["閉じる", "ラベルを外す"])
def test_条件をすべて満たした_PR_のマージの直後に切れても_戻ると閉じてラベルを外す(
    repo: Path, net: Network, first: int, answered: bool
) -> None:
    seen: list[str] = []
    cut = _cut_at(net, first, lambda: seen.append(report.progress_rows(repo / ".ndf/run", [7])[0]["result"]))
    hub = Hub(after=cut) if answered else Hub(before=cut)
    data, outside = _run(repo, hub, ())
    assert seen == [flow.RUNNING]  # 届いていない間は終わったにならない
    assert (data["status"], hub.closed, hub.labels, outside.calls.count("merge")) == (flow.DONE, True, [], 1)


def test_届いた書き込みは_戻った後にもう一度送らない(repo: Path, net: Network) -> None:
    hub = Hub(before=_cut_at(net, 2))  # 閉じる操作は届き、ラベルを外す所で切れる
    _run(repo, hub, ())
    assert hub.written == ["close", "DELETE"]


def test_接続が戻った知らせに_クリーンアップが残っていた_Issue_が載る(repo: Path, net: Network, monkeypatch: pytest.MonkeyPatch) -> None:
    """クリーンアップの途中で待つマーカーを、計画の見張りが読んで覚え、知らせに挙げる。"""
    since, back = "2026-12-31T00:00:00+00:00", "2026-12-31T00:10:00+00:00"
    main = str(repo)
    place = {"place": outage.TRACKER, "repo": main, "since": since, "streak": 0, "back_at": back}
    entry = {**shape.new_entry(), "running": [7]}
    state = {**shape.initial(), "repos": {main: entry}, shape.OUTAGE: {"places": [place], "checked": since, "settling": True}}
    world: Any = SimpleNamespace(_run_folder=lambda _main: repo / ".ndf/run")
    world.outage_waits = lambda main: ConnectionOps.outage_waits(world, main)

    def connected(*_: Any) -> bool:
        connections.note_waiting(world, state, main, entry)
        return net.clock.elapsed >= net.until

    monkeypatch.setattr(outage, "is_connected", connected)
    data, _ = _run(repo, Hub(before=_cut_at(net, 1)), UNMET)
    assert data["status"] == flow.DONE
    connections.tell_restored(world, state)
    (told,) = state["events"]
    assert told["kind"] == events.CONNECTION_BACK and "続きから動かした Issue: #7" in told["reason"]


def test_権限が無くて書けなければ_書き直しを続けず_書けなかった項目を結果に残す(repo: Path, net: Network) -> None:
    hub = Hub(before=lambda _: DENIED)
    data, outside = _run(repo, hub, UNMET)
    assert (data["status"], hub.written) == (flow.DONE, [])
    assert hub.count == 4  # 残りの章と本文の読み取り・着手の条件・ラベルを 1 回ずつ試しただけ
    item = outcome.job_item(flow.Job(7, repo / ".ndf/run", repo, outside, data))
    assert [row["reason"] for row in item["unwritten"]] == [str(DENIED)] * 3  # 承認の後の残り・着手の条件・ラベル
    assert report.status_row(data)["unwritten"] == item["unwritten"]
    found = spec_model.result_validator("run").iter_errors({"items": [item]})
    assert [e.message for e in found if "items" in e.absolute_path] == []


def test_権限が無くて閉じられなければ止まり_直して流すと閉じて_書けなかった項目が消える(repo: Path, net: Network) -> None:
    hub = Hub(before=lambda _: DENIED)
    data, outside = _run(repo, hub, ())
    assert data["status"] == flow.STOPPED
    assert [row["what"] for row in outcome.job_item(flow.Job(7, repo, repo, outside, data))["unwritten"]] == ["Issue を閉じる"]
    hub.before = _never
    again = Merged(repo, hub, ())
    job = flow.Job.open(7, repo / ".ndf/run", repo, again)
    flow.run(job, steps.choose_mode, steps.ACTIONS)
    data = job.data
    assert (data["status"], data["unwritten"], hub.closed, again.calls) == (flow.DONE, [], True, [])
