"""`ndf supervisor --ask` で `#番号` を挙げて流すと頼んだ Issue: 判断がキューへ入れなくても入り、要望ごとの反映・断りが
`--wait` の事象と `--status` に出て、閉じた・無い番号は送る前に断る（#6486）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.checks import spec_model
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import plan, status, wait, wish_runs
from ndf.domains.queue.settle_release import named_issues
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
    hub = Hub([row(1, "writer", "MEMBER", ("now",)), row(4, "writer", "MEMBER")])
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
    monkeypatch.setattr(status, "running_facts", lambda *_args: {"reason": {}, "merge_phase": {}})
    world = Fake([answer(), answer(), answer()], concurrency=0)  # 判断の AI はどちらもキューへ入れない
    world.with_children = {4}  # 子の Issue を持つ Issue は ndf run では終えられない
    plan.turn(tmp_path, world, [MAIN])
    after = wait.first_unread(tmp_path)
    _turn_with_wish(tmp_path, world, "#4 を早めに流す")
    _turn_with_wish(tmp_path, world, "#2 を早めに")
    seen = wait.wait_events(tmp_path, after, lambda: False)
    got = wait.wait_result("supervisor", seen)
    spec_model.result_validator("supervisor").validate(got)
    wishes = [(i["name"], i["result"], i["reason"]) for i in got["items"] if i["kind"] == "wish"]
    assert [(name, result) for name, result, _reason in wishes] == [("#4 を早めに流す", "refused"), ("#2 を早めに", "reflected")]
    assert "子の Issue" in str(wishes[0][2])
    assert "断った要望" in got["summary"]
    assert any(e["kind"] in wait.events.WAKE for e in seen.found)
    shown = status.state_result("supervisor", tmp_path, None)
    rows = [w for j in shown["metrics"]["judgments"] for w in j.get("wishes", [])]
    assert [(w["text"], w["result"]) for w in rows] == [("#4 を早めに流す", "refused"), ("#2 を早めに", "reflected")]


class _Tracker:
    """Issue の管理先の偽物。`closed` は閉じている Issue、`known` は在る Issue。"""

    repo = "nd/factory"

    def __init__(self, known: set[int], closed: set[int]):
        self.known, self.closed = known, closed

    def issue_facts(self, numbers: list[int]) -> list[dict[str, Any]]:
        return [{"issue": n, "title": "t", "closed": n in self.closed, "blocked_by": []} for n in numbers if n in self.known]

    def ref(self, number: int) -> str:
        return f"#{number}"

    def my_id(self) -> int:
        return 1

    def outside_target(self, number: int) -> bool:
        return False

    def assignees(self, number: int) -> list[dict[str, Any]]:
        """#5 は本人、#6 はほかの人が担当し、ほかは担当者がいない。"""
        return {5: [{"id": 1, "login": "me"}], 6: [{"id": 2, "login": "alice"}]}.get(number, [])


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
    assert "nd/factory で番号を引く" in got["summary"]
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


def test_流すと頼んだ_Issue_がほかの人の担当なら_そのことを知らせて送る(
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sent = _sent(monkeypatch, known={4, 5, 6}, closed=set())
    assert queue_cli.main(["--ask", "#4 と #5 と #6 を流す"]) == 0
    (note,) = _last(capsys)["warnings"]
    assert "#6" in note and "alice" in note
    assert len(sent) == 1


class _Named(_Tracker):
    """リポジトリの名前を持つ `_Tracker`。"""

    def __init__(self, repo: str, known: set[int], closed: set[int]):  # noqa: F811
        super().__init__(known, closed)
        self.repo = repo


@pytest.fixture
def planned(
    repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[str, str, list[dict[str, Any]]]:
    """打った所の nd/factory と devbasex/ai-plugins の計画。2 つのリポジトリのパスと、送った要望の並びを返す。
    #5 と閉じた #7 は nd/factory に、#6708 と閉じた #9 は devbasex/ai-plugins にだけある。"""
    home, other = str(repo), str(repo.parent / "ai-plugins")
    sent = _sent(monkeypatch, known=set(), closed=set())
    trackers_of = {home: _Named("nd/factory", {5, 7}, {7}), other: _Named("devbasex/ai-plugins", {6708, 9}, {9})}
    monkeypatch.setattr(trackers, "open_tracker", lambda main, *_args, **_kw: trackers_of[str(main)])
    repos = {main: {**plan.new_entry(), "name": tracker.repo} for main, tracker in trackers_of.items()}
    monkeypatch.setattr(queue_cli.plan, "last_cycle", lambda _folder: plan.Cycle("queue-cycle-1", "PENDING", 1, {"repos": repos}))
    return home, other, sent


def test_計画にあるほかのリポジトリの開いた_Issue_はそのリポジトリで引いてその計画へ送る(
    planned: tuple[str, str, list[dict[str, Any]]],
) -> None:
    _home, other, sent = planned
    assert queue_cli.main(["--ask", "作業はdevbasex/ai-plugins#6708 を流し直して"]) == 0
    assert [(m["repo"], m["text"]) for m in sent] == [(other, "作業は#6708 を流し直して")]


def test_2_つのリポジトリの_Issue_を挙げた要望は_それぞれの計画へそのリポジトリから見た番号で送る(
    planned: tuple[str, str, list[dict[str, Any]]],
) -> None:
    home, other, sent = planned
    assert queue_cli.main(["--ask", "#5 と DevBaseX/ai-plugins#6708 を流す"]) == 0
    assert [(m["repo"], wish_runs.run_requested([m])) for m in sent] == [(home, [5]), (other, [6708])]


@pytest.mark.parametrize(
    ("text", "whys"),
    [
        ("someone/else#6708 を流す", ["someone/else#6708 のリポジトリは計画に無い"]),
        ("devbasex/ai-plugins#9 を流す", ["devbasex/ai-plugins で番号を引く", "#9 は閉じている"]),
        ("devbasex/ai-plugins#5 を流す", ["devbasex/ai-plugins で番号を引く", "#5 は Issue に無い番号"]),
        ("#6708 を流す", ["nd/factory で番号を引く", "#6708 は Issue に無い番号"]),  # 付けなければ打った所で引く
        ("#5 と devbasex/ai-plugins#9 を流す", ["#9 は閉じている"]),  # 1 つでも流せなければ、どこへも送らない
    ],
)
def test_流せない_Issue_は引いたリポジトリの名前を添えて断る(
    planned: tuple[str, str, list[dict[str, Any]]], capsys: pytest.CaptureFixture[str], text: str, whys: list[str]
) -> None:
    assert queue_cli.main(["--ask", text]) != 0
    summary = _last(capsys)["summary"]
    assert [why for why in whys if why not in summary] == []
    assert planned[2] == []


def test_ほかのリポジトリの番号は_流すと頼まない要望でも打った所の_Issue_を名指ししたことにしない(
    planned: tuple[str, str, list[dict[str, Any]]],
) -> None:
    home, _other, sent = planned
    assert queue_cli.main(["--ask", "nd/factory#5 を先に。devbasex/ai-plugins#6708 は後回し"]) == 0
    assert [m["repo"] for m in sent] == [home]
    assert named_issues(sent) == {5}


@pytest.mark.parametrize(
    ("text", "asked"),
    [
        ("#1715 を先にマージする", True),
        ("#1715 を先に通す", True),
        ("急ぎの #1715 を、マージの列の先頭へ", True),
        ("#3 を先に", False),  # キューの並べ替え
        ("#3 がマージされたら先に #4 を流す", False),
        ("#3 のマージは急がず後回し", False),
        ("#3 のマージ先を優先のブランチにする", False),
        ("#101 を先にマージして", True),
        ("#101 をマージの列の先頭へ", True),
        # Issue の題や説明の中の「マージ」は、流す順の語と結び付けない（#6830）
        ("6824（PR からマージまでの時間と取り消しの対の指標）は普通の順で流してください", False),
        ("#3「マージの列を短くする」を先に流す", False),
        ("マージ済みの #6820（衝突を解くのを先頭の 1 件だけにする）を早く使いたい", False),
    ],
)
def test_先にマージすると頼んだ句だけをマージの順の頼みとして読む(text: str, asked: bool) -> None:
    assert wish_runs._asks_merge_first(text) is asked


class Lined(Fake):
    """#4 と #5 だけをマージの列の先頭へ移せる外の口。"""

    def move_first(self, main: str, number: int) -> Optional[str]:
        self.calls.append(("move_first", number))
        return None if number in (4, 5) else "このマシンのマージの列にいない"


@pytest.mark.parametrize(
    ("text", "moves", "result", "why"),
    [
        ("#4 と #5 を先にマージする", [4, 5], "reflected", None),
        ("#6 を先に通す", [6], "refused", "このマシンのマージの列にいない"),
        ("#4 を先に通す", [], "refused", "マージの順は変えていない"),  # 判断が本文への追記だけで済ませた
        ("#4 を先に通す", [5], "refused", "マージの順は変えていない"),  # 頼んでいない Issue は移さない
        ("patch で出す。マージ済みの #4（衝突を解くのを先頭の 1 件だけにする）を早く使いたい", [], "reflected", None),  # #6830
    ],
)
def test_マージの順の頼みは_列の順を変えたときだけ反映と返し_ほかは理由を返す(
    tmp_path: Path, text: str, moves: list[int], result: str, why: Optional[str]
) -> None:
    note = [{"issue": 4, "text": "先にマージする"}]
    world = Lined([answer(), answer(merge_first=moves, append=note)], concurrency=0)
    plan.turn(tmp_path, world, [MAIN])
    row = _turn_with_wish(tmp_path, world, text)["judgments"][-1]["wishes"][0]
    assert row["result"] == result
    assert row["reasons"] == [] if why is None else why in row["reasons"][0]
    named = named_issues([{"text": text}])
    assert [c[1] for c in world.calls if c[0] == "move_first"] == [n for n in reversed(moves) if n in named]
