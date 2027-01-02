"""Vision への提案の計画（#7961）: 時期が来たら提案の回を流し、残った提案を 1 つの質問にし、「作る」だけを Issue にし、起動しない理由を状態に出す。

提案の台帳と巡回の記録は一時の git の本物、質問は本物の保存先を使い、提案の回の AI と Issue の管理先だけを偽物にする。"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import git_sandbox
import pytest
from ndf import contracts
from ndf.contracts import limits
from ndf.core import issue_sections, places
from ndf.domains.ask import files, proposal_ask, store
from ndf.domains.queue import (
    discover,
    history,
    notices,
    patrol_record,
    plan,
    proposal_asks,
    proposal_ledger,
    proposals,
    shape,
    starts,
    status,
    token_use,
)
from ndf.domains.queue import discover_run as dr
from ndf.domains.queue import proposal_materials as pm
from ndf.domains.queue import proposal_run as pr
from ndf.domains.queue.filed import JUST_FILED
from ndf.domains.queue.proposal_ledger import State
from ndf.domains.queue.proposal_world import ProposalOps
from ndf.domains.queue.sub_patrol_world import SubPatrolOps
from ndf.domains.queue.sub_patrols import PROPOSALS, SAME_AS_MAIN
from ndf.domains.run import lock, remeasure, spend

from .test_queue_plan import MAIN, Fake, answer
from .test_queue_proposal_run import ENV, MVV, Outside, idea

TOOL = "example/tool"
NDF_DIR = ".ndf"
MVV_AT = f"{NDF_DIR}/mvv.md"  # 一時のリポジトリに作る MVV。このリポジトリの MVV は読まない
DAY = 24 * 3600
TWO_WEEKS = 14 * DAY
AT_ONCE = 1e-6  # どの回の後でも、間隔が過ぎている
TITLES = ["一覧の画面を速くする", "検索を足す", "通知をまとめる"]


class Board:
    """偽の Issue の管理先。起票した Issue を、ラベルと本文で持つ。"""

    def __init__(self) -> None:
        self.rows: list[dict[str, Any]] = []
        self.failing = False

    def labeled_rows(self, name: str) -> list[dict[str, Any]]:
        return [r for r in self.rows if name in r["labels"]]

    def file(self, title: str, text: str, after: str, reusable: Callable[[dict[str, Any]], bool], labels: Sequence[str]) -> str:
        if self.failing:
            raise OSError("つながらない")
        number = len(self.rows) + 101
        self.rows.append({"number": number, "title": title, "body": text, "labels": [*labels]})
        return f"https://github.com/{TOOL}/issues/{number}"


class Planned(ProposalOps, SubPatrolOps):
    """計画の外の口。提案の回は、偽の AI（`ai`）で本物の `propose` を流し、結果のファイルを残す。`broken` なら結果を残さずに落ちる。"""

    def __init__(self, main: Path, folder: Path) -> None:
        self.main, self.folder, self.ai, self.board = main, folder, Outside(*map(idea, TITLES)), Board()
        self.active, self.started, self.sub, self.public, self.broken = False, 0, False, False, False
        folder.mkdir(parents=True, exist_ok=True)

    def _run_folder(self, main: str) -> Path:
        return self.folder

    def _issues(self, main: str) -> Any:
        return self.board

    def is_public(self, main: str) -> bool:
        return self.public

    def is_sub_repository(self, main: str) -> bool:
        return self.sub

    def discovering(self, main: str) -> bool:
        return self.active

    def discover(self, main: str, *more: str) -> None:
        assert more == ("--aspect", "vision")
        self.active, self.started = True, self.started + 1
        (self.folder / dr.OUT).write_text("", encoding="utf-8")
        (self.folder / dr.ERR).write_text("落ちた\n", encoding="utf-8")
        if not self.broken:
            self.ai.held = proposal_ledger.read_ledger(self.main)
            got = pr.propose(self.ai, "plan", pr.proposal_budget())
            (self.folder / dr.OUT).write_text(json.dumps(got, ensure_ascii=False) + "\n", encoding="utf-8")


class Desk:
    """計画 1 つと、その人の回答。`turn` で 1 周を流し、始まった提案の回は終わるまで続ける。"""

    def __init__(self, main: Path, folder: Path, mains: Sequence[Path] = ()) -> None:
        self.main, self.state = main, shape.initial()
        self.world: Any = Planned(main, folder)
        for path in (*mains, main):
            self.state["repos"][str(path)] = {**shape.new_entry(), "name": TOOL if path == main else f"example/{path.name}"}

    @property
    def entry(self) -> dict[str, Any]:
        found: dict[str, Any] = self.state["repos"][str(self.main)]
        return found

    def observe(self) -> list[str]:
        return proposals.observe_proposals(self.world, self.state, str(self.main), self.entry)

    def turn(self) -> list[str]:
        happened = self.observe()
        if proposals.proposals_startable(str(self.main), self.entry, self.world):
            failed = proposals.launch_proposals(self.world, str(self.main), proposals.record_commit(self.entry))
            proposals.settle_proposals_launch(self.state, str(self.main), failed)
            self.world.active = False
            happened += self.observe()
        return happened

    def said(self) -> str:
        return str(proposals.status_text(self.entry))

    def asks(self) -> list[dict[str, Any]]:
        return proposal_asks.asked_proposals(self.main)

    def settle(self, state: str, value: Mapping[str, Any]) -> None:
        (question,) = self.asks()
        store.settle(places.resolve("ndf-ask", self.main), question["id"], state, value)

    def answer(self, note: str) -> None:
        (question,) = self.asks()
        found = proposal_ask.whole_answer(question, proposal_ask.read_answer(question, None, note))
        self.settle(files.ANSWERED, {"by": None, files.BY_AI: False, **found})

    def rows(self) -> tuple[proposal_ledger.Proposal, ...]:
        return proposal_ledger.read_ledger(self.main).proposals

    def states(self) -> set[str]:
        return {p.state for p in self.rows()}

    def filed(self) -> list[str]:
        return [r["title"] for r in self.world.board.rows]

    def past(self, days: float) -> None:
        """巡回の記録に、`days` 日前に始めて終わった提案の回を書く。"""
        at = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        seen = patrol_record.read_patrol(self.main, PROPOSALS)
        assert patrol_record.note_patrol(self.main, PROPOSALS, seen, at, "c1") is not None


def _settings(root: Path, switch: bool = True, **queue: Any) -> None:
    """トグルの既定は On なので、Off のときだけ設定に書く（#7963）。"""
    (root / NDF_DIR).mkdir(exist_ok=True)
    (root / MVV_AT).write_text(MVV, encoding="utf-8")
    body = {"version": 1, "queue": queue, **({} if switch else {"features": {pr.FEATURE: False}})}
    (root / NDF_DIR / "settings.json").write_text(json.dumps(body), encoding="utf-8")


def _clone(root: Path, name: str) -> Path:
    git_sandbox.sh(root, "clone", "-q", "tool.git", name)
    _settings(root / name)
    return root / name


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """トグルが On で Vision のある、このマシンの clone。"""
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    for name in ("NDF_FEATURE_VISION_PROPOSALS", "NDF_BEGINNER_STAGE"):
        monkeypatch.delenv(name, raising=False)
    git_sandbox.sh(tmp_path, "init", "-q", "--bare", "tool.git")
    return _clone(tmp_path, "here")


@pytest.fixture
def desk(repo: Path, tmp_path: Path) -> Desk:
    return Desk(repo, tmp_path / "runs")


# --- 時期 ---


@pytest.mark.parametrize(("queue", "days", "started"), [({}, 13.9, 0), ({}, 14.1, 1), ({"proposal_interval_seconds": DAY}, 1.1, 1)])
def test_前の回から間隔が過ぎたときだけ起動する(desk: Desk, queue: dict[str, Any], days: float, started: int) -> None:
    _settings(desk.main, **queue)
    desk.past(days)
    desk.turn()
    assert desk.world.started == started
    assert ("次の提案は 20" in desk.said()) is not bool(started)


def test_間隔の既定は_2_週間() -> None:
    assert limits.value(pr.LIMIT, "interval") == TWO_WEEKS


def test_間隔の_0_で止めている間は_AI_を呼ばず質問も出さない(desk: Desk) -> None:
    _settings(desk.main, proposal_interval_seconds=0)
    desk.turn()
    assert (desk.world.started, desk.world.ai.called, desk.asks()) == (0, [], [])
    assert "止めている" in desk.said() and pr.INTERVAL in desk.said()


@pytest.mark.parametrize(("mvv", "why"), [(None, pr.NO_MVV), ("# MVV\n\n## Mission\n\n速く。\n", pr.NO_VISION)])
def test_MVV_か_Vision_の章が無ければ動かず理由を出す(desk: Desk, mvv: Optional[str], why: str) -> None:
    path = desk.main / MVV_AT
    path.unlink()
    if mvv is not None:
        path.write_text(mvv, encoding="utf-8")
    desk.turn()
    assert (desk.world.started, desk.asks()) == (0, [])
    assert why in desk.said()


def test_結果を出さずに終わった回は_2_週間を待たず_6_時間後にやり直す(desk: Desk) -> None:
    desk.world.broken = True
    desk.turn()
    desk.turn()
    assert desk.world.started == 1 and "結果を出さずに終わった" in desk.said()
    desk.entry[proposals.KEY]["last"]["at"] = (datetime.now(timezone.utc) - timedelta(hours=6.1)).isoformat()
    desk.past(0.26)
    desk.turn()
    assert desk.world.started == 2


@pytest.mark.parametrize("broken", [False, True])
def test_提案の回の終わりの行から_提案の回であることと費用が読める(desk: Desk, tmp_path: Path, broken: bool) -> None:
    desk.world.broken, desk.world.ai.usd = broken, 0.25
    desk.turn()
    history.write_ended(tmp_path, str(desk.main), desk.entry)
    (row,) = history.read(tmp_path, datetime.now(timezone.utc) - timedelta(minutes=1))
    assert (row["kind"], row["event"], row["ok"]) == ("proposals", history.END, not broken)
    if broken:  # 結果を残さずに落ちた回は、量を読めなかった 1 回と数える
        assert row["usage"][spend.TOKENS][spend.UNREAD] == 1
    else:
        assert row["usage"][spend.USD] == 0.25 * len(desk.world.ai.called) > 0
    assert token_use.source_name(row["kind"]) == "Vision への提案"  # 健全さの見張りが、使った先の名前に出す


def test_ほかの計画が先に始めていれば起動しない(desk: Desk) -> None:
    desk.observe()
    desk.past(0)
    assert proposals.launch_proposals(desk.world, str(desk.main), proposals.record_commit(desk.entry)) == proposals.TAKEN
    assert desk.world.started == 0


# --- 質問 ---


def test_5_件そろっても_1_つの質問に_3_件までが載り_提案ごとに選べる(desk: Desk) -> None:
    desk.world.ai.ideas = [idea(t) for t in (*TITLES, "4 つ目", "5 つ目")]
    desk.turn()
    (question,) = desk.asks()
    assert [i["title"] for i in question["items"]] == [f"{t}（変える）" for t in TITLES]
    assert all([o["label"][2:] for o in i["options"]] == ["作る", "後で", "作らない"] for i in question["items"])
    assert contracts.schema_errors(question, "schemas/ask.schema.json#/$defs/question") == []
    heads = [line.partition(": ")[0] for line in question["items"][0]["details"]]
    assert heads == ["効く Vision", "根拠", "期待する変化", "作る量", "代わりにやめるもの"]


def test_回答を待つ提案の質問を_人へ_1_回だけ知らせる(desk: Desk) -> None:
    desk.turn()
    sent: list[tuple[str, str]] = []
    desk.world.notify = lambda _main, kind, text: sent.append((kind, text))
    notices.notify_people(desk.world, desk.state, None)
    notices.notify_people(desk.world, desk.state, None)
    ((kind, text),) = sent
    assert kind == "question" and "ndf ask answer" in text


def test_調べられなかった文と足りない材料を_質問に書き添え_設定を求める質問は出さない(desk: Desk) -> None:
    desk.world.ai.gaps[2]["gap"] = "unknown"
    missing = pm.Missing("使われ方", "materials.needs.usage", "設定が無い")
    desk.world.ai.materials = pm.Materials(desk.world.ai.materials.metrics, missing=(missing,))
    desk.turn()
    (question,) = desk.asks()
    added = "\n".join(question["findings"][len(question["items"]) :])
    assert "使われないものは減っていく" in added and "materials.needs.usage: 設定が無い" in added


@pytest.mark.parametrize("public", [True, False])
def test_公開リポジトリのときだけ_理由が公開されると添える(desk: Desk, public: bool) -> None:
    desk.world.public = public
    desk.turn()
    (question,) = desk.asks()
    assert (proposal_asks.PUBLIC_NOTE in question["findings"]) is public


def test_1_件も残らない回は_質問も知らせも出さず_落とした理由ごとの件数を状態に出す(desk: Desk) -> None:
    desk.world.ai.ideas = [idea(TITLES[0], grounds=[]), idea(TITLES[1], replaces=[]), idea(TITLES[2])]
    desk.world.ai.same = {TITLES[2]: ["issue:7"]}
    desk.turn()
    assert desk.asks() == [] and proposals.proposal_notices(str(desk.main), desk.entry) == []
    assert "欠けた 2・重なる 1" in desk.said() and "次の提案は 20" in desk.said()


def test_上限に当たった回は_やめた理由を状態に出す(desk: Desk) -> None:
    desk.world.ai.usd = 5.0
    desk.turn()
    assert desk.asks() == [] and "費用の上限 5 USD" in desk.said()


# --- 回答 ---


def test_作ると選んだものだけが_Issue_になり_計画に入り_断った理由が残る(desk: Desk) -> None:
    desk.turn()
    desk.answer("1 作る、2 後で、3 作らない: 使う人がいる")
    happened = desk.observe()
    assert desk.filed() == [TITLES[0]]
    found = {p.title: (p.state, p.reason, p.issue) for p in desk.rows()}
    assert found == {
        TITLES[0]: (State.FILED, None, 101),
        TITLES[1]: (State.LATER, None, None),
        TITLES[2]: (State.DECLINED, "使う人がいる", None),
    }
    assert desk.entry[JUST_FILED] == [101] and desk.entry[shape.DISCOVER_RANKS] == [101]
    assert "#101" in "".join(happened)


def test_同じ回答を_2_回処理しても_Issue_は_1_件(desk: Desk) -> None:
    desk.turn()
    desk.answer("1 作る、2 後で、3 後で")
    take, desk.world.take_proposal_answer = desk.world.take_proposal_answer, lambda *_: None  # 受け取りの記録の前に落ちた
    desk.observe()
    desk.world.take_proposal_answer = take
    desk.observe()
    assert desk.filed() == [TITLES[0]] and desk.asks() == []
    assert [e["state"] for e in desk.rows()[0].events] == [State.ASKED, State.CHOSEN, State.FILED]


def test_起票の後に提案の台帳へ書けずに落ちても_次の周で同じ_Issue_を使う(desk: Desk) -> None:
    desk.turn()
    desk.answer("1 作る、2 後で、3 後で")
    write, left = desk.world.write_proposals, [True, False]
    desk.world.write_proposals = lambda *args: write(*args) if not left or left.pop(0) else None  # 2 回目だけ、ほかの計画が先に書く
    desk.observe()
    assert "反映できない" in desk.said() and [p.issue for p in desk.rows()] == [None, None, None]
    desk.observe()
    assert desk.filed() == [TITLES[0]] and desk.rows()[0].issue == 101


def test_起票できない間は理由を出し_次の提案を作らない(desk: Desk) -> None:
    desk.turn()
    desk.answer("1 作る、2 後で、3 後で")
    _settings(desk.main, proposal_interval_seconds=AT_ONCE)
    desk.world.board.failing = True
    desk.turn()
    assert desk.world.started == 1 and "反映できない" in desk.said()


def test_作る_Issue_の受け入れ条件に_やめるものと_14_日後に測る行が入る(desk: Desk) -> None:
    by_hand = idea(TITLES[1], measure=ENV, expected_change={"now": "40 回", "to": "0 回"})
    desk.world.ai.ideas = [idea(), by_hand]
    desk.turn()
    desk.answer("1 作る、2 作る")
    desk.observe()
    wanted = [(remeasure.RECORDS, "lead_seconds_median", "7,200", "3600"), ("staging", "画面を開いて数える", "40 回", "0 回")]
    for made, (environment, how, now, to) in zip(desk.world.board.rows, wanted, strict=True):
        section = made["body"].partition(issue_sections.HEADING)[2].partition("\n## ")[0]
        (row,) = [line.removeprefix("- [ ] ") for line in section.splitlines() if "check: " in line]
        assert row.startswith(f"check: {environment}: リリースから 14 日後に、")
        assert how in row and f"（{now}）" in row and f"（{to}）" in row
        assert remeasure.is_remeasure(row) and "古い画面（src/old.py）" in section


def test_回答が済むまで_間隔を過ぎても次の提案を作らず_後でも回答に数える(desk: Desk) -> None:
    desk.turn()
    called = list(desk.world.ai.called)
    _settings(desk.main, proposal_interval_seconds=AT_ONCE)
    desk.turn()
    (question,) = desk.asks()
    assert (desk.world.started, desk.world.ai.called) == (1, called)
    assert "提案 3 件が回答を待っている" in desk.said() and question["id"][:8] in desk.said()
    desk.answer("1 後で、2 後で、3 後で")
    desk.turn()
    assert desk.world.started == 2
    assert len(desk.rows()) == 3 and desk.states() == {State.ASKED}  # 後での提案は、同じ記録の続きで出し直す


def test_取り下げた質問の提案は_後でになる(desk: Desk) -> None:
    desk.turn()
    desk.settle(files.RETRACTED, {"reason": "出し直す"})
    desk.observe()
    assert desk.states() == {State.LATER} and desk.filed() == []


# --- ほかのマシン ---


@pytest.fixture
def other(desk: Desk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Desk:
    """同じリポジトリを持つ、別のマシンの計画。`desk` の計画が提案を出した後に見る。"""
    monkeypatch.setenv(lock.MACHINE_ENV, "one")
    desk.turn()
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state2"))
    return Desk(_clone(tmp_path, "there"), tmp_path / "runs2")


def test_別のマシンに回答待ちがあっても_次の提案を作らない(other: Desk) -> None:
    _settings(other.main, proposal_interval_seconds=AT_ONCE)
    other.turn()
    assert other.world.started == 0 and "回答を待っている（マシン one" in other.said()


def test_人がその場で作らせると_別のマシンの回答待ちを後でに移し_遅れた回答は受けない(
    desk: Desk, other: Desk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proposal_asks.free_elsewhere(other.main)
    assert other.states() == {State.LATER}
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    desk.answer("1 作る、2 作る、3 作らない")
    happened = desk.observe()
    assert desk.filed() == [] and desk.asks() == [] and desk.states() == {State.LATER}
    assert "受けなかった" in "".join(happened)


def test_このマシンに質問のある回答待ちは_人がその場で作らせても移さない(desk: Desk) -> None:
    desk.turn()
    proposal_asks.free_elsewhere(desk.main)
    assert desk.states() == {State.ASKED}


# --- サブリポジトリ ---


@pytest.mark.parametrize(
    ("patrols", "main_on", "interval", "days", "started"),
    [
        ({"discover": {}}, True, TWO_WEEKS, 30, 0),  # 選んでいない
        ({"proposals": {}}, False, TWO_WEEKS, 15, 1),
        ({"proposals": {"interval_seconds": 3 * DAY}}, False, TWO_WEEKS, 4, 1),
        (SAME_AS_MAIN, True, 2 * DAY, 3, 1),
        (SAME_AS_MAIN, False, TWO_WEEKS, 30, 0),  # メインが動かしていない
    ],
)
def test_サブリポジトリは_メインの設定で選んだときだけ_その間隔で動く(
    repo: Path, tmp_path: Path, patrols: Any, main_on: bool, interval: float, days: float, started: int
) -> None:
    main = tmp_path / "main"
    main.mkdir()
    _settings(main, main_on, sub_patrols={TOOL: patrols}, proposal_interval_seconds=interval)
    desk = Desk(repo, tmp_path / "runs", [main])
    desk.past(days)
    desk.turn()
    assert desk.world.started == started
    assert ("メインリポジトリの設定" in desk.said() and "選んでいない" in desk.said()) is not bool(started)


def test_メインの設定で決めないサブリポジトリも動かず_理由を出す(desk: Desk) -> None:
    desk.world.sub = True
    desk.turn()
    assert desk.world.started == 0 and "選んでいない" in desk.said()


# --- トグルと計画の周 ---


def test_トグルが_Off_なら_計画の項目も状態も_入れる前と変わらない(desk: Desk) -> None:
    _settings(desk.main, switch=False)
    before = json.dumps(desk.entry, sort_keys=True)
    assert desk.turn() == []
    assert (desk.world.started, json.dumps(desk.entry, sort_keys=True)) == (0, before)
    assert proposals.status_text(desk.entry) is None


class Both(Fake):
    """課題発見と提案のどちらの時期も来ている計画。起動した順を `calls` に残す。"""

    def __init__(self, switch: bool) -> None:
        super().__init__([answer() for _ in range(4)], 2)
        self.active = False
        found: dict[str, Any] = {
            "proposals_on": switch,
            "proposal_lack": None,
            "proposal_interval": TWO_WEEKS,
            "proposal_ledger": proposal_ledger.Ledger(),
            "proposal_questions": [],
            "patrol_record": None,
            "begin_patrol": True,
            "discover_record": {"at": None, "empty": 0, "turn": 0, "places": {}},
            "discover_timing": discover.Timing(3, 7 * DAY, 0),
        }
        for name, value in found.items():
            setattr(self, name, lambda *_, value=value: value)

    def discovering(self, main: str) -> bool:
        return self.active

    def _begin(self, what: str) -> None:
        self.calls.append(("begin", what))
        self.active = True

    def discover(self, main: str) -> None:
        self._begin(discover.KIND)

    def propose(self, main: str) -> None:
        self._begin(proposals.KIND)


@pytest.mark.parametrize(("switch", "first"), [(True, proposals.KIND), (False, discover.KIND)])
def test_計画の周は_空きで提案の回を流し_課題発見と同時には流さず_Off_なら今と同じ(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, switch: bool, first: str
) -> None:
    monkeypatch.setattr(status, "stopping_runs", lambda main, entry: 0)
    world = Both(switch)
    state = plan.turn(tmp_path, world, [MAIN])
    assert [c[1] for c in world.calls if c[0] == "begin"] == [first]
    assert shape.slots_used(state) == 1
    launched = [r for r in history.read(tmp_path, datetime.now(timezone.utc) - timedelta(minutes=5)) if r["event"] == history.LAUNCH]
    assert [r["kind"] for r in launched] == [first]  # 計画の履歴でも、提案の回と課題発見を分けて残す（#8010）
    got = status.state_result("supervisor", tmp_path, None)
    (row,) = got["metrics"]["repos"]
    assert (proposals.KEY in row, "Vision への提案" in got["summary"]) == (switch, switch)
    assert proposals.KIND in starts.AI_KINDS  # AI につながらない間は始めない
