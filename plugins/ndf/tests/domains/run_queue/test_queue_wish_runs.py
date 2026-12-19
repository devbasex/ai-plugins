"""`ndf supervisor --ask` で `#番号` を挙げて流すと頼んだ Issue: 判断がキューへ入れなくても入り、要望ごとの反映・断りが
`--wait` の事象と `--status` に出て、閉じた・無い番号は送る前に断る（#6486）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.checks import spec_model
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import plan, status, wait, wish_runs
from ndf.domains.run import record, trackers

from .test_queue_authors import Hub, Public, row
from .test_queue_cli import _last, repo  # noqa: F401 フィクスチャ
from .test_queue_plan import MAIN, Fake, _turn_with_wish, answer


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


@pytest.mark.parametrize(
    ("text", "numbers"),
    [
        ("#1320 を早めに流す", [1320]),
        ("#3 を先に", []),  # 並べ替えの頼みは流すと頼んだことにしない
        ("#1 と #2 を流して、#5 はやらない", [1, 2]),
        ("#45 はやらない", []),
        ("#7 は流さない", []),
        ("#8 を閉じる", []),
    ],
)
def test_流すと頼んだ句の番号だけを流すと頼んだ_Issue_として読む(text: str, numbers: list[int]) -> None:
    assert wish_runs.run_numbers(text) == numbers


def test_流すと頼んだ範囲の外の開いた_Issue_は_判断がキューへ入れなくても次の判断でキューに入り流れる(tmp_path: Path) -> None:
    hub = Hub([row(1, "writer", "MEMBER"), row(4, "outsider", "NONE")])
    world = Public([answer(queue=[1]), answer(queue=[]), answer(queue=[])], hub)  # 判断の AI は #4 を入れない
    plan.turn(tmp_path, world, [MAIN])
    world.concurrency = 1  # スロットが埋まっている
    state = _turn_with_wish(tmp_path, world, "#4 を早めに流す")
    entry = state["repos"][MAIN]
    assert (entry["queue"], entry["named"]) == ([4], [4])
    assert [(w["result"], w["reasons"]) for w in state["judgments"][-1]["wishes"]] == [("reflected", [])]
    world.states[1] = ("done", None, None)  # 要望の無い次の周で、空いたスロットに流れる
    plan.turn(tmp_path, world)
    assert world.launched() == [1, 4]


def test_流せない_Issue_を頼んだ要望は断りと理由が_wait_の事象と_status_に出て待ちを終える(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(status, "stopping_runs", lambda *_args: 0)  # 偽のリポジトリには ndf run の記録が無い
    monkeypatch.setattr(status, "running_reasons", lambda *_args: {})
    world = Fake([answer(), answer(), answer()], concurrency=0)  # 判断の AI はどちらもキューへ入れない
    world.with_children = {4}  # 子の Issue を持つ Issue は ndf run では終えられない
    plan.turn(tmp_path, world, [MAIN])
    after = wait.newest_seq(tmp_path)
    _turn_with_wish(tmp_path, world, "#4 を流す")
    _turn_with_wish(tmp_path, world, "#2 を先に")
    seen = wait.wait_events(tmp_path, after, lambda: False)
    got = wait.wait_result("supervisor", seen)
    spec_model.result_validator("supervisor").validate(got)
    wishes = [(i["name"], i["result"], i["reason"]) for i in got["items"] if i["kind"] == "wish"]
    assert [(name, result) for name, result, _reason in wishes] == [("#4 を流す", "refused"), ("#2 を先に", "reflected")]
    assert "子の Issue" in str(wishes[0][2])
    assert "断った要望" in got["summary"]
    assert any(e["kind"] in wait.events.WAKE for e in seen.found)
    shown = status.state_result("supervisor", tmp_path, None)
    rows = [w for j in shown["metrics"]["judgments"] for w in j.get("wishes", [])]
    assert [(w["text"], w["result"]) for w in rows] == [("#4 を流す", "refused"), ("#2 を先に", "reflected")]


class _Tracker:
    """Issue の管理先の偽物。`closed` は閉じている Issue、`known` は在る Issue。"""

    def __init__(self, known: set[int], closed: set[int]):
        self.known, self.closed = known, closed

    def issue_facts(self, numbers: list[int]) -> list[dict[str, Any]]:
        return [{"issue": n, "title": "t", "closed": n in self.closed, "blocked_by": []} for n in numbers if n in self.known]


def _sent(monkeypatch: pytest.MonkeyPatch, known: set[int], closed: set[int]) -> list[dict[str, Any]]:
    """送った要望を貯める。"""
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(trackers, "open_tracker", lambda *_args, **_kw: _Tracker(known, closed))
    monkeypatch.setattr(queue_cli.runner, "send_or_wait", lambda _folder, message: sent.append(message) or "queue-cycle-1")
    return sent


def test_閉じた_Issue_と無い番号を流すと頼む要望は送らずに理由を返す(
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sent = _sent(monkeypatch, known={3, 5}, closed={3})
    assert queue_cli.main(["--ask", "#3 と #9 と #5 を流す"]) != 0
    got = _last(capsys)
    assert got["status"] == "stopped"
    assert "#3 は閉じている" in got["summary"] and "#9 は Issue に無い番号" in got["summary"]
    assert sent == []


def test_開いた_Issue_を流すと頼む要望と_流すと頼まない要望は送る(
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sent = _sent(monkeypatch, known={5}, closed=set())
    assert queue_cli.main(["--ask", "#5 を流す"]) == 0
    assert queue_cli.main(["--ask", "#9 はやらない"]) == 0  # 流すと頼まない要望は番号を確かめない
    assert _last(capsys)["status"] == "ok"
    assert [m["text"] for m in sent] == ["#5 を流す", "#9 はやらない"]
