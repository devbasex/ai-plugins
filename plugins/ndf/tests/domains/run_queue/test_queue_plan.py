"""`ndf supervisor` の本体（`plan`）: 起点に当たったときだけ判断し、判断を実行してキューの先頭から `ndf run` を流し、
落ちても済んだ判断と起動を繰り返さずに続く（#5880）。外の口（`World`）は偽物に差し替える。"""

from __future__ import annotations

import json
import os
import signal
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.queue import account_usage, authors, debt_patrol, events, observe, plan, priority, settle, shape, starts, trigger
from ndf.domains.queue.doc_split_world import SplitLook
from ndf.domains.queue import scope as scope_mod
from ndf.domains.queue.pause import PAUSE
from ndf.domains.run import halt, lock, record, spend, upgrade

from ._judge_answer import answer

MAIN = "/repo/a"
MATERIAL = {"what": "本番へのマージ", "pulls": ["https://github.com/o/r/pull/9"], "head": "abc", "risks": ["無し"]}
WAITING = ("waiting", "approve_merge", "本番へのマージの承認を待っている")
FAULT = {"kind": "ndf_fault", "error": "KeyError", "where": "ndf.domains.run.steps.check"}
LIMITS = {"changed_lines": 1000, "merged_pulls": 10, "elapsed_hours": 24, "same_failures": 2}


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


@pytest.fixture(autouse=True)
def _quick_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    real = plan.limits.value
    monkeypatch.setattr(plan.limits, "value", lambda name, key: 0.05 if name == plan.LIMIT else real(name, key))


class Fake:
    """偽の外の口。`answers` を順に AI の回答として返し、起動した `ndf run` の状態は `states` が持つ。"""

    health_measure = doc_setting = sub_patrol = finish_patrol = note_debt_rule = lambda *_: None  # `test_queue_sub_patrol_runs`（#7270）
    health_running, upgrades_left = (lambda *_: True), (lambda *_: [])  # `test_queue_health`（#7198）・`test_queue_upgrades`（#6855）

    def __init__(self, answers: list[dict[str, Any]], concurrency: int = 2, lines: int = 0):
        self.answers, self.concurrency, self.lines = list(answers), concurrency, lines
        self.calls: list[tuple[Any, ...]] = []
        self.notices: list[tuple[str, str]] = []  # 人へ知らせた（種類・本文）。`configured` が偽なら知らせの口が無い
        self.configured = True
        self.states: dict[int, tuple[Optional[str], Optional[str], Optional[str]]] = {}
        self.slots: dict[int, str] = {}  # 流している Issue のスロットの状態（`queue_slot`。無ければ使っている。#6641）
        self.rooms: dict[int, bool] = {}  # スロットを求めている Issue に知らせた、空きスロットがあるか（#7000）
        self.expired: dict[str, str] = {}  # 切れている認証の種類と理由
        self.red: Optional[dict[str, Any]] = None  # デフォルトブランチの CI が落ちていればその値
        self.setup: Optional[bool] = False  # デフォルトブランチの落ちたジョブを準備のステップだけの失敗として流し直すか（#6660）
        self.settled = True  # デフォルトブランチのチェックがすべて終わったか
        self.low_disk: Optional[str] = None  # ディスクの空きの不足の理由（#6751）
        self.open_prs: dict[str, Any] = {"limit": 6, "pulls": [], "skipped": []}  # ndf run が作った開いている PR と上限（#6979）
        self.kept_trees: Optional[list[dict[str, Any]]] = None  # 片付けで消せなかった作業場所（#6751）
        self.closed: set[int] = set()  # 閉じている Issue
        self.waiting_for: dict[int, list[dict[str, Any]]] = {}  # 開いた blocked by の相手
        self.freed: set[int] = set()  # 人が GitHub で blocked by を外したが、写しの集計がまだ古い Issue（#6792）
        self.fixed, self.with_children = True, set[int]()  # 依存を外せば GitHub から消えるか・子の Issue を持つ Issue
        self.faults: set[int] = set()  # 止まりの原因が NDF のコードにあると記録から確かめられる Issue
        self.hold_reason: Optional[str] = None  # 前のバージョンから間が無ければ、自動の PATCH を待たせる理由
        self.share_release_ask = self.release_asked_by = lambda main: None  # MINOR・MAJOR を人に問うている、ほかのマシンの名前（#6874）
        self.accounts: list[dict[str, Any]] = []  # アカウントごとの使用率の行（空なら絞らない）
        self.waiting: dict[int, dict[str, Any]] = {}  # 条件待ちのラベルの付いた Issue の本文の更新時刻と本文（#6154）
        self.queued_rows = lambda main, numbers: []  # 始める直前の本文に条件が無い（`test_queue_unready_starts` が確かめる。#7093）
        self.tick_human = lambda main, number, texts: self.calls.append(("tick_human", number, tuple(texts)))
        self.closed_refs: set[tuple[Optional[str], int]] = set()  # 着手の条件で名指しした Issue のうち閉じたもの
        self.counts: dict[str, int] = {}  # 着手の条件の検索の件数
        self.ranks: dict[str, int] = {}  # リポジトリの優先（clone の個人設定の queue.priority）
        self.scopes: dict[str, dict[str, str]] = {}  # リポジトリの流してよい範囲（clone の個人設定の queue.scope）
        # 担当者で絞るか（`test_queue_assignee`。#7113）と、サブリポジトリとして扱うか（`test_queue_sub_repository`。#7103）
        self.assignee, self.is_sub_repository, self.operations = lambda main: scope_mod.ALL, lambda main: False, lambda main: []
        self.unstoppable: set[int] = set()  # 止める求めを書いても止まりを確かめられない Issue
        self.frozen: set[int] = set()  # 止めると工程の境目に来ずにプロセスごと終わる（記録が lost と読める）Issue（#6424）
        self.ab_stops, self.filter_fault = (lambda main: []), (lambda main: None)  # A/B テスト（#6567）と抽出条件（#7178）
        self.moved: Optional[str] = None  # 承認の材料より進んだ PR の先頭（#6590）
        self.unready: Optional[str] = None  # 承認をまだ問わない理由（PR の先頭・CI・衝突。#6399）。None なら問う
        self.ci: Optional[dict[str, Any]] = None  # 新しい実行のジョブの行（None なら変わっていない。#6484）
        self.verify_settings = lambda main: (False, {})  # 確かめを流すかと環境。偽なら確かめのサイクル（#6386）は何もしない
        # partial で終わり、残りにコードの作業がある Issue と件数（#6557・#6608）と、テーマの行と作業場所の差分（`test_queue_themes`・`test_queue_theme_files`。#7231・#7242）
        self.code_left, self.theme_rows, self.run_files = (lambda main, numbers: {}), (lambda main: []), (lambda main, numbers: {})

    def limits(self, main: str) -> dict[str, Any]:
        return LIMITS

    def fresh_issues(self) -> None:
        """開いている Issue の一覧を読まない偽物では、合わせるものが無い。"""

    def sync_main(self, main: str) -> None:
        """メインディレクトリを持たない偽物では、早送りするものが無い。"""

    def debt_record(self, main: str) -> Optional[dict[str, Any]]:
        """負債の測りの記録は無い（巡回の測りのテストは `test_queue_debt_patrol` が差し替える。#6685）。"""
        return None

    def debt_timing(self, main: str) -> debt_patrol.Timing:
        """巡回で負債を測らない。"""
        return debt_patrol.Timing(0, 0.0)

    def split_look(self, main: str) -> SplitLook:
        return SplitLook("main", True, [], [], None, False)  # 文書を断片へ切り替えない（`test_queue_doc_split` が確かめる。#6837）

    def open_pulls(self, main: str) -> dict[str, Any]:
        return self.open_prs

    def disk_low(self, main: str) -> Optional[str]:
        return self.low_disk  # 空きが下限を下回っていれば理由（#6751）

    def tidy(self, main: str) -> Optional[list[dict[str, Any]]]:
        return self.kept_trees  # 片付けで消せなかった閉じた Issue の作業場所（None なら間隔の中。#6751）

    def auth(self, main: str) -> dict[str, str]:
        return dict(self.expired)

    def usage(self) -> list[dict[str, Any]]:
        return [dict(a) for a in self.accounts]

    def measure(self, main: str, last: Any) -> trigger.Measured:
        return trigger.Measured("c1", self.lines, 0)

    def run_states(self, main: str, numbers: Any) -> dict[int, Any]:
        return {n: self.states.get(n, ("running", None, None)) for n in numbers}

    def run_slots(self, main: str, numbers: Any) -> dict[int, Any]:
        return {n: self.slots.get(n) for n in numbers}

    def give_slot(self, main: str, number: int) -> None:
        self.calls.append(("give_slot", number))
        self.slots[number] = "held"

    def note_slot_room(self, main: str, number: int, room: bool) -> None:
        self.rooms[number] = room

    def sweep_scratch(self, main: str) -> None:
        self.swept = main

    def newer_version(self, main: str, numbers: Any) -> Optional[dict[str, Any]]:
        return None

    def locks(self, main: str, handed: Any = ()) -> dict[int, lock.Lock]:
        return {}

    def parents(self, main: str) -> list[int]:
        return sorted(self.with_children)

    def blocked(self, main: str, recheck: Any = ()) -> list[int]:
        for number in (n for n in recheck if n in self.freed):  # 読み直すと blocked by が残らず、写しからも外れる（#6792）
            self.waiting_for.pop(number, None)
        return sorted(self.waiting_for)

    def waiting_rows(self, main: str) -> list[dict[str, Any]]:
        return [{"number": n, **row} for n, row in self.waiting.items()]

    def condition_states(self, main: str, refs: Any, queries: Any) -> tuple[dict[Any, bool], dict[str, int]]:
        self.calls.append(("condition_states", tuple(refs), tuple(queries)))
        return {r: r in self.closed_refs for r in refs}, {q: self.counts.get(q, 0) for q in queries}

    def unlabel_waiting(self, main: str, number: int) -> None:
        self.calls.append(("unlabel", number))
        self.waiting.pop(number)

    def issue_facts(self, main: str, numbers: Any) -> list[dict[str, Any]]:
        return [{"issue": n, "title": f"題 {n}", "closed": n in self.closed, "blocked_by": self.waiting_for.get(n, [])} for n in numbers]

    def rank(self, main: str) -> Optional[int]:
        """`ranks` に無ければ、本物と同じく clone の個人設定から読む（無い clone は決めていない）。"""
        return self.ranks[main] if main in self.ranks else priority.rank_of(main, os.environ)

    def scope(self, main: str) -> Optional[dict[str, str]]:
        """`scopes` に無ければ、本物と同じく clone の個人設定から読む。"""
        return self.scopes[main] if main in self.scopes else scope_mod.scope_of(main, os.environ)

    def in_scope(self, main: str, scope: Any) -> authors.Inside:
        return authors.Inside("all", [], {})

    def block(self, main: str, issue: int, by: int) -> None:
        self.calls.append(("block", issue, by))

    def require_approval(self, main: str, number: int) -> None:
        self.calls.append(("require_approval", number))

    def require_release_approval(self, main: str) -> None:
        self.calls.append(("require_release_approval",))

    def unblock(self, main: str, issue: int, by: int, repo: Optional[str]) -> str:
        """`fixed` が偽なら、外しても依存が残る（#6769）。"""
        target = repo or "o/r"
        self.calls.append(("unblock", issue, target, by))
        left = [b for b in self.waiting_for.pop(issue, []) if not self.fixed or (b["repo"], b["number"]) != (target, by)]
        self.waiting_for.update({issue: left} if left else {})
        return target

    def hold(self, main: str, numbers: Any, overdue: bool) -> None:
        self.calls.append(("hold", tuple(numbers), overdue))

    def stop(self, main: str, numbers: Any) -> list[int]:
        self.calls.append(("stop", tuple(numbers)))
        for n in set(numbers) & self.frozen:
            self.states[n] = ("lost", self.states[n][1], "進めていたプロセスが無い")
        return [n for n in numbers if n in self.unstoppable]

    def materials(self, main: str, entry: Any, looked: Any, wishes: Any) -> dict[str, Any]:
        return {"reasons": looked["reasons"], "requests": [w["text"] for w in wishes]}

    def judge(self, main: str, materials: Any, prior: Any = None) -> tuple[dict[str, Any], spend.Spend, Optional[dict[str, Any]]]:
        self.calls.append(("judge", tuple(materials["reasons"])))
        return self.answers.pop(0), spend.Spend(0.5), None

    def close(self, main: str, number: int, why: str, evidence: str) -> None:
        self.calls.append(("close", number, why, evidence))

    def ndf_fault(self, main: str, number: int) -> Optional[dict[str, Any]]:
        return FAULT if number in self.faults else None

    def umbrella(self, main: str, title: str, body: str) -> int:
        self.calls.append(("umbrella", title))
        return 900

    def notice(self, main: str, title: str, body: str) -> int:
        return self.umbrella(main, title, body)

    def append(self, main: str, number: int, text: str, step: Optional[str] = None) -> None:
        self.calls.append(("append", number))

    def launch(self, main: str, number: int) -> None:
        self.calls.append(("launch", number))

    def approval(self, main: str, number: int) -> dict[str, Any]:
        return dict(MATERIAL)

    def approval_unready(self, main: str, material: Any) -> Optional[str]:
        return self.unready

    def moved_head(self, main: str, material: Any) -> Optional[str]:
        return self.moved

    def answer(self, main: str, number: int, approved: bool, reason: Optional[str]) -> None:
        self.calls.append(("answer", number, approved, reason))

    def release(self, main: str, level: str, approve: bool = False) -> None:
        self.calls.append(("release", level, "approve") if approve else ("release", level))

    def release_result(self, main: str) -> dict[str, Any]:
        return {"state": "done"}

    def next_versions(self, main: str) -> dict[str, str]:
        return {"patch": "12.2.1", "minor": "12.3.0", "major": "13.0.0"}

    def releasing(self, main: str) -> bool:
        return False

    def waiting_release(self, main: str) -> Optional[dict[str, Any]]:
        return None

    def release_hold(self, main: str) -> Optional[str]:
        return self.hold_reason

    def release_scope(self, main: str) -> dict[str, Any]:
        return {"since": "v12.2.0", "lines": 1500, "pulls": [{"number": 70, "title": "直した"}]}

    def notify(self, main: str, kind: str, text: str) -> bool:
        if not self.configured:
            return False
        self.notices.append((kind, text))
        return True

    def base_ci(self, main: str) -> Optional[dict[str, Any]]:
        return self.red

    def rerun_setup(self, main: str, commit: str, names: Any) -> Optional[bool]:
        """準備のステップだけで落ちたときの流し直し（`setup` が真なら頼んだ扱い。#6660）。"""
        if self.setup:
            self.calls.append(("rerun_setup", commit))
        return self.setup

    def base_settled(self, main: str) -> bool:
        return self.settled

    def recent_ci_jobs(self, main: str, seen: Optional[int]) -> Optional[dict[str, Any]]:
        return None if self.ci is None or self.ci["run"] == seen else self.ci

    def rewrite(self, main: str, number: int, heading: str, section: str) -> None:
        self.calls.append(("rewrite", number, section))

    def hold_merges(self, main: str, fix: Optional[int], reason: str) -> None:
        self.calls.append(("hold_merges", fix))

    def lift_merges(self, main: str) -> None:
        self.calls.append(("lift_merges",))

    def issue_closed(self, main: str, number: int) -> bool:
        return number in self.closed

    def stocktaking(self, main: str) -> bool:
        """棚卸しが動いている扱いにし、ほかのテストの周に棚卸しの起動を混ぜない（棚卸しは `test_queue_stocktake` が確かめる）。"""
        return True

    discovering = stocktaking  # 課題発見も動いている扱いにして周に混ぜない（`test_queue_discover` が確かめる）

    def reopen(self, main: str, number: int) -> bool:
        if number not in self.closed:
            return False
        self.calls.append(("reopen", number))
        self.closed.discard(number)
        return True


def test_済んだ_Issue_を根拠つきで閉じ_まとめて_キューの先頭からスロットの数だけ流し_スロットが空くと次を流す(tmp_path: Path) -> None:
    world = Fake([answer(close=[{"issue": 5, "why": "done", "evidence": "PR 70 が Closes #5"}], queue=[1, 2, 3, 4], merge=[
        {"issues": [3, 4], "title": "まとめ", "body": "同じ原因", "evidence": "a.py が重なる"}
    ])])  # fmt: skip
    state = plan.turn(tmp_path, world, [MAIN])
    entry = state["repos"][MAIN]
    assert world.calls == [
        ("judge", ("初めての判断",)),
        ("close", 5, "done", "PR 70 が Closes #5"),
        ("umbrella", "まとめ"),
        ("launch", 1),
        ("launch", 2),
    ]
    assert (entry["running"], entry["queue"]) == ([1, 2], [900])  # まとめた 3・4 はまとめ用の Issue に置き換わる
    assert state["judgments"][-1]["answer"]["close"][0]["evidence"] == "PR 70 が Closes #5"  # 判断と根拠の値が記録に残る
    world.calls.clear()
    world.states[1] = ("done", None, None)  # 1 が終わってスロットが空いた
    state = plan.turn(tmp_path, world)
    assert world.swept == MAIN  # 周ごとに、落ちた ndf run の一時領域を消す（#5970）
    assert world.calls == [("launch", 900)]  # 起点に当たらないので判断せず、空いたスロットに次を流す
    assert state["repos"][MAIN]["running"] == [2, 900]
    assert plan.last_cycle(tmp_path).data["repos"][MAIN]["running"] == [2, 900]  # 状態は DBOS の記録から読める


def test_起点に当たったときだけ判断が回る(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = Fake([answer(), answer()])
    plan.turn(tmp_path, world, [MAIN])
    world.calls.clear()
    rounds = iter([0, 0, 0, 1200])  # 3 回は起点の下で休み、4 回目に変更の量が 1,000 行を超える
    monkeypatch.setattr(world, "measure", lambda main, last: trigger.Measured("c2", next(rounds), 0))
    state = plan.turn(tmp_path, world)
    assert world.calls == [("judge", ("変更の量 1200 行（起点 1000 行）",))]
    assert state["repos"][MAIN]["last"]["commit"] == "c2"


def test_起点の値_変更の量_マージの数_経過の時間_出来事のどれかを超えたら回す() -> None:
    at = datetime(2026, 12, 13, tzinfo=timezone.utc)
    last = {"commit": "c0", "at": at.isoformat()}
    quiet = trigger.Measured("c1", 999, 9)
    assert trigger.judge_reasons(quiet, last, at + timedelta(hours=23), LIMITS) == []
    assert trigger.judge_reasons(quiet, None, at, LIMITS) == ["初めての判断"]
    assert trigger.judge_reasons(trigger.Measured("c1", 1000, 0), last, at, LIMITS) == ["変更の量 1000 行（起点 1000 行）"]
    assert trigger.judge_reasons(trigger.Measured("c1", 0, 10), last, at, LIMITS) == ["マージした PR 10 本（起点 10 本）"]
    assert trigger.judge_reasons(quiet, last, at + timedelta(hours=24), LIMITS) == ["経過 24.0 時間（起点 24 時間）"]
    assert trigger.judge_reasons(quiet, last, at, LIMITS, ["#3 が止まった"]) == ["出来事: #3 が止まった"]


def test_止まった_Issue_と人の要望は値を待たずに次の判断で反映され_流している_Issue_は止めない(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2, 3]), answer(queue=[3, 2, 1], append=[{"issue": 2, "text": "直した"}])], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])
    world.calls.clear()
    world.states[1] = ("stopped", "check", "検査が落ちた")
    state = plan.turn(tmp_path, world)
    assert world.calls[0] == ("judge", ("出来事: #1 が止まった（stopped: 検査が落ちた）",))
    assert state["repos"][MAIN]["stuck"] == []  # 実行し直すと決めた 1 はキューへ戻る
    assert state["repos"][MAIN]["queue"] == [2, 1]
    assert state["repos"][MAIN]["running"] == [3]


def test_工程が決まった時間進まない_ndf_run_は止めてから止まりとして判断へ渡し_空いたスロットに次を流す(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2, 3]), answer(queue=[2, 3])], concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.calls.clear()
    world.states[1] = (shape.STALLED, "build", "工程 build が 130 分進んでいない")
    state = plan.turn(tmp_path, world)
    assert world.calls[:2] == [("stop", (1,)), ("judge", ("出来事: #1 が止まった（no_progress: 工程 build が 130 分進んでいない）",))]
    assert world.calls[2:] == [("launch", 3)]  # 止めた 1 の代わりに空いたスロットへキューの先頭を流す
    entry = state["repos"][MAIN]
    assert (entry["running"], entry["queue"]) == ([2, 3], [])


def test_止まりを確かめられない_ndf_run_はスロットを空けず_次の周で止まりを確かめてから判断へ渡す(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2, 3]), answer(queue=[2, 3])], concurrency=2)
    state = plan.turn(tmp_path, world, [MAIN])
    world.calls.clear()
    world.states[1] = (shape.STALLED, "build", "工程 build が 130 分進んでいない")
    world.unstoppable = {1}  # 止める求めは書いたが、プロセスはまだ動いている
    entry = state["repos"][MAIN]
    assert observe.observe_repo(world, MAIN, entry, None) == []  # 止まりとして判断へ渡さない
    assert world.calls == [("stop", (1,))]
    assert (entry["running"], entry["queue"], entry["stuck"]) == ([1, 2], [3], [])  # 1 のスロットを空けず、3 は待つ
    assert shape.slots_used(state) == 2
    world.unstoppable = set()  # 次の周で止まりを確かめた
    state = plan.turn(tmp_path, world)
    assert world.calls[1:] == [
        ("stop", (1,)),
        ("judge", ("出来事: #1 が止まった（no_progress: 工程 build が 130 分進んでいない）",)),
        ("launch", 3),
    ]
    assert state["repos"][MAIN]["running"] == [2, 3]


def test_起動し直した後に工程を記録せず固まった_ndf_run_は止めて判断を待たずに流し直し_続けば固まった時刻を理由に止まりとする() -> None:
    world, entry = Fake([]), _entry(running=[1023], queue=[1129])
    world.frozen = {1023}
    why = "固まっている: 工程 merge が 77 分進んでいない（上限 20 分。最後に工程を記録した時刻 2026-12-17T19:32:00+00:00）"
    for _ in range(LIMITS["same_failures"]):  # 流し直すたびに、また固まる
        world.states[1023] = (shape.STALLED, "merge", why)
        assert observe.observe_repo(world, MAIN, entry, None) == []  # 判断を待たない
        assert (entry["running"], entry["again"], entry["stuck"]) == ([1023], [1023], [])
        entry["again"], entry[shape.PATROL] = [], []  # 続きを起動した
    world.states[1023] = (shape.STALLED, "merge", why)
    assert observe.observe_repo(world, MAIN, entry, None) == [f"#1023 が止まった（frozen: {why}）"]
    assert entry["running"] == [] and entry["stuck"] == [{"issue": 1023, "state": "frozen", "step": "merge", "reason": why}]
    assert [c for c in world.calls if c[0] == "stop"] == [("stop", (1023,))] * 3


def _observe_stall(world: Fake, state: dict[str, Any], number: int) -> list[str]:
    """`number` を流し直した周 1 つ分の読み取り。判断へ渡す出来事を返し、事象は `state` に残る。"""
    entry = state["repos"][MAIN]
    entry["running"] = [number]
    happened = observe.observe_repo(world, MAIN, entry, None)
    events.note_ended(state, MAIN, [number])
    return happened


def _stuck_events(state: dict[str, Any]) -> list[str]:
    return [e["reason"] for e in state["events"] if e["kind"] == events.STUCK]


def test_同じ_Issue_同じ工程の進まない止まりは_10_周続いても事象は_1_件で_判断の出来事も_1_回() -> None:
    world, state = Fake([]), {**shape.initial(), "repos": {MAIN: shape.new_entry()}}
    happened = []
    for minutes in range(130, 140):  # 流し直しても記録が変わらず、経過の分だけが増える
        world.states[1] = (shape.STALLED, "merge", f"工程 merge が {minutes} 分進んでいない")
        happened.append(_observe_stall(world, state, 1))
    assert len(_stuck_events(state)) == 1
    assert [h for h in happened if h] == [["#1 が止まった（no_progress: 工程 merge が 130 分進んでいない）"]]


def test_工程か種類が変わった止まりと_動き出した後の止まりは新しい事象として出る() -> None:
    world, state = Fake([]), {**shape.initial(), "repos": {MAIN: shape.new_entry()}}
    changes = [
        (shape.STALLED, "merge", "工程 merge が 130 分進んでいない"),
        (shape.STALLED, "check", "工程 check が 130 分進んでいない"),  # 別の工程
        ("stopped", "check", "検査が落ちた"),  # 別の種類
        ("running", None, None),  # 動き出した
        (shape.STALLED, "check", "工程 check が 130 分進んでいない"),
    ]
    for got in changes:
        world.states[1] = got
        _observe_stall(world, state, 1)
    assert _stuck_events(state) == [r for s, _step, r in changes if s != "running"]


def test_判断が流し直した_Issue_が同じ工程でまた進まなければ判断を起動せず_空いたスロットに次を流す(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2]), answer(queue=[1, 2])], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])
    world.states[1] = (shape.STALLED, "merge", "工程 merge が 130 分進んでいない")
    plan.turn(tmp_path, world)  # 止めて判断へ渡し、判断が 1 を流し直す
    world.calls.clear()
    world.states[1] = (shape.STALLED, "merge", "工程 merge が 131 分進んでいない")
    state = plan.turn(tmp_path, world)
    assert world.calls == [("stop", (1,)), ("launch", 2)]
    assert state["repos"][MAIN]["stuck"][0]["issue"] == 1  # 扱いは次の判断が決める


def test_中断の間は判断も起動もせず_流している_ndf_run_に止まる求めを伝え_再開で中断で止まった_Issue_の続きを起動する(
    tmp_path: Path,
) -> None:
    world = Fake([answer(queue=[1, 2, 3])], concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.calls.clear()
    (tmp_path / PAUSE).write_text(json.dumps({"at": 0, "until": None}))
    world.states[1] = ("stopped_by_user", "run", halt.PAUSE_REASON)
    world.states[2] = ("done", None, None)
    rounds = iter(range(100))
    real = world.run_states

    def states(main: str, numbers: Any) -> Any:
        if next(rounds) == 3:
            (tmp_path / PAUSE).unlink()  # 再開の指示
        return real(main, numbers)

    world.run_states = states  # type: ignore[method-assign]
    state = plan.turn(tmp_path, world)
    assert ("hold", (1,), False) in world.calls  # 中断の間は工程の境目で止まる求めを書く
    assert not any(c[0] == "judge" for c in world.calls)
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 1), ("launch", 3)]  # 再開で 1 の続きを起動し、空いたスロットに 3
    assert state["repos"][MAIN]["running"] == [1, 3]


@pytest.mark.parametrize("paused", [halt.PAUSE_REASON, halt.PAUSE_NOW_REASON], ids=["工程の境目", "緊急停止"])
def test_中断で止まった_ndf_run_は再開の後に読んでも続きを起動し_人が個別に止めたものは判断へ渡す(tmp_path: Path, paused: str) -> None:
    world = Fake([answer(queue=[1, 2]), answer()], concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.calls.clear()
    world.states[1] = ("stopped_by_user", "run", paused)
    world.states[2] = ("stopped_by_user", "run", halt.REASON)
    state = plan.turn(tmp_path, world)  # 計画が中断の間に止まりを読まないまま再開した
    assert world.calls == [("judge", (f"出来事: #2 が止まった（stopped_by_user: {halt.REASON}）",)), ("launch", 1)]
    entry = state["repos"][MAIN]
    assert (entry["running"], [s["issue"] for s in entry["stuck"]]) == ([1], [2])


def test_流している_Issue_が_5_件あっても判断が_patch_を出すと決めた周で版上げを起動する(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2, 3, 4, 5, 6, 7]), answer(queue=[6, 7], release="patch")], concurrency=5)
    plan.turn(tmp_path, world, [MAIN])
    world.states[1] = ("stopped", "check", "検査が落ちた")
    world.calls.clear()
    state = plan.turn(tmp_path, world)  # 2〜5 と、空いたスロットへ 6 を流す
    assert [c for c in world.calls if c[0] in ("launch", "release")] == [("release", "patch"), ("launch", 6)]
    entry = state["repos"][MAIN]
    assert (len(entry["running"]), entry["release"], entry["release_ask"]) == (5, None, None)  # patch は問わない


@pytest.mark.parametrize("level", ["minor", "major"])
def test_判断が_minor_major_なら版上げを起動せず質問にし_ほかの_Issue_は流し続ける(tmp_path: Path, level: str) -> None:
    world = Fake([answer(queue=[1, 2], release=level), answer()], concurrency=1)
    state = plan.turn(tmp_path, world, [MAIN])
    ask = state["repos"][MAIN]["release_ask"]
    assert (ask["level"], ask["since"], ask["lines"], ask["pulls"]) == (level, "v12.2.0", 1500, [{"number": 70, "title": "直した"}])
    assert "#70" in ask["question"]  # 質問にバージョン種別・前のバージョンからの量・入る PR を添える
    world.states[1] = ("done", None, None)
    plan.turn(tmp_path, world)
    world.states[2] = ("done", None, None)
    state = plan.turn(tmp_path, world)
    assert [c for c in world.calls if c[0] in ("launch", "release")] == [("launch", 1), ("launch", 2)]
    assert state["repos"][MAIN]["release_ask"]["level"] == level  # 回答するまで質問は残る


class Phased(Fake):
    """材料にフェーズの決まりを載せる。"""

    phase: Any = "production"

    def materials(self, main: str, entry: Any, looked: Any, wishes: Any) -> dict[str, Any]:
        rules = {"phase": self.phase, "approval": {"production": self.phase == "production"}}
        return {**super().materials(main, entry, looked, wishes), "rules": rules}


def _turn_with_wish(folder: Path, world: Fake, text: str) -> dict[str, Any]:
    """休んでいる周へ人の要望を送り、判断が済んだ後の計画を返す。"""
    done: list[dict[str, Any]] = []
    resting = threading.Thread(target=lambda: done.append(plan.turn(folder, world)))
    resting.start()
    assert plan.send_message(folder, {"kind": "request", "repo": MAIN, "text": text}) is not None
    resting.join(60)
    return done[0]


CLOSE_5 = [{"issue": 5, "why": "done", "evidence": "PR 70 が直した"}]


def test_運用中のフェーズでは_Issue_を閉じる前に人に質問し_要望が番号を挙げた判断でだけ閉じる(tmp_path: Path) -> None:
    ask = [{"issue": 5, "question": "AI の質問", "why": "information"}]
    world = Phased([answer(close=CLOSE_5, queue=[5, 1], ask=ask), answer(close=CLOSE_5), answer(close=CLOSE_5)])
    state = plan.turn(tmp_path, world, [MAIN])
    entry = state["repos"][MAIN]
    assert not any(c[0] == "close" for c in world.calls)
    assert (entry["running"], entry["queue"]) == ([1], [])  # 問う Issue は流さず、ほかの Issue は流す
    assert [a["issue"] for a in entry["asks"]] == [5]
    assert "理由: done" in entry["asks"][0]["question"] and "PR 70 が直した" in entry["asks"][0]["question"]
    state = _turn_with_wish(tmp_path, world, "#50 を先に")  # 別の番号の要望では閉じず、質問が残る
    assert [a["issue"] for a in state["repos"][MAIN]["asks"]] == [5]
    assert not any(c[0] == "close" for c in world.calls)
    assert len([n for n in world.notices if "#5:" in n[1]]) == 1
    state = _turn_with_wish(tmp_path, world, "#5 を閉じる")
    assert ("close", 5, "done", "PR 70 が直した") in world.calls
    assert state["repos"][MAIN]["asks"] == []


@pytest.mark.parametrize(("phase", "asked"), [("initial", []), ("early", [5]), (None, [5])])
def test_初期開発だけ_Issue_を問わずに閉じ_フェーズの無いリポジトリは運用中として問う(
    tmp_path: Path, phase: Optional[str], asked: list[int]
) -> None:
    world = Phased([answer(close=CLOSE_5)])
    world.phase = phase
    state = plan.turn(tmp_path, world, [MAIN])
    assert (("close", 5, "done", "PR 70 が直した") in world.calls) == (not asked)
    assert [a["issue"] for a in state["repos"][MAIN]["asks"]] == asked


@pytest.mark.parametrize("level", ["patch", "minor", "major"])
def test_版数を持たないリポジトリは_幅を選ばず_問わずに版上げを起動する(tmp_path: Path, level: str) -> None:
    """版数を持たない設定は、開発のブランチと本番ブランチが別で、版上げの PR が本番の前の承認を待つ。"""

    class Unversioned(Fake):
        def materials(self, main: str, entry: Any, looked: Any, wishes: Any) -> dict[str, Any]:
            rules = {
                "phase": "production",
                "base": "develop",
                "production": "main",
                "approval": {"production": True, "target": "release_pr", "via": "gate"},
                "release": {"form": "web", "strategy": "merge_base_branch", "versioned": False, "release_pr": True},
            }
            return {**super().materials(main, entry, looked, wishes), "rules": rules}

    world = Unversioned([answer(release=level)])
    state = plan.turn(tmp_path, world, [MAIN])
    assert state["repos"][MAIN]["release_ask"] is None
    assert ("release", "patch") in world.calls


def test_決まりの無い材料でも判断が止まらず_patch_は問わずに出す(tmp_path: Path) -> None:
    world = Fake([answer(release="patch")])  # 材料に rules が無い（設定の無いリポジトリと同じ扱い）
    state = plan.turn(tmp_path, world, [MAIN])
    assert "error" not in state["judgments"][-1]
    assert state["repos"][MAIN]["release_ask"] is None
    assert ("release", "patch") in world.calls


def _crash_in_launch(folder: Path) -> None:
    class Killed(Fake):
        def launch(self, main: str, number: int) -> None:
            super().launch(main, number)
            if number == 2:
                os.kill(os.getpid(), signal.SIGKILL)  # 2 件目の起動の途中でプロセスが落ちる

    plan.turn(folder, Killed([answer(close=[{"issue": 9, "why": "wont_do", "evidence": "要望"}], queue=[1, 2])]), [MAIN])


def test_プロセスが落ちても_同じコマンドで済んだ判断と起動を繰り返さずに続く(tmp_path: Path) -> None:
    import multiprocessing

    child = multiprocessing.get_context("fork").Process(target=_crash_in_launch, args=(tmp_path,))
    child.start()
    child.join(60)
    assert child.exitcode == -signal.SIGKILL
    again = Fake([])
    state = plan.turn(tmp_path, again)
    assert again.calls == [("launch", 2)]  # 判断・閉じる・1 件目の起動は繰り返さない
    assert state["repos"][MAIN]["running"] == [1, 2]
    assert plan.last_cycle(tmp_path).workflow_id == f"{plan.PREFIX}1"  # 落ちた周を同じ ID で流し直した


def test_同じ工程_同じ理由の止まりが回数に達すると_その種類の_Issue_を流さず_Issue_は起票しない(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2, 3, 4])] + [answer(queue=[1, 2, 3, 4, 5])] * 4, concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.states[1] = ("stopped", "check", "pytest が見つからない")
    world.states[2] = ("stopped", "check", "pytest が見つからない")  # 同じ工程・同じ理由が 2 回（回数は 2）
    state = plan.turn(tmp_path, world)
    entry = state["repos"][MAIN]
    assert entry["repeated"] == [
        {
            "kind": "check: pytest が見つからない",
            "step": "check",
            "reason": "pytest が見つからない",
            "issues": [1, 2],
            "version": upgrade.OWN_VERSION,
        }
    ]
    assert 1 not in entry["queue"] + entry["running"] and 2 not in entry["queue"] + entry["running"]  # AI が戻しても流さない
    world.states[3] = ("stopped", "check", "pytest が見つからない")  # 同じ種類の 3 回目も加える
    state = plan.turn(tmp_path, world)
    assert not [c for c in world.calls if c[0] in ("umbrella", "report_ndf")]
    assert state["repos"][MAIN]["repeated"][0]["issues"] == [1, 2, 3]
    assert 3 not in state["repos"][MAIN]["queue"]


def test_人が止めた_Issue_は何件でも同じ失敗として数えず_止まりとして判断に渡す(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2, 3]), answer()], concurrency=3)
    plan.turn(tmp_path, world, [MAIN])
    world.calls.clear()
    world.states = {n: ("stopped_by_user", "build", halt.REASON) for n in (1, 2, 3)}  # 回数（2）を超える
    entry = plan.turn(tmp_path, world)["repos"][MAIN]
    assert world.calls == [("judge", tuple(f"出来事: #{n} が止まった（stopped_by_user: {halt.REASON}）" for n in (1, 2, 3)))]
    assert (entry["failures"], entry["repeated"]) == ({}, [])
    assert [s["issue"] for s in entry["stuck"]] == [1, 2, 3]


def test_計画に残る人の停止の数と流すのをやめた種類を外し_キューへは判断が入れたときに流す() -> None:
    kind, other = f"build: {halt.REASON}", "check: pytest が見つからない"
    stuck = [{"issue": n, "state": "stopped_by_user", "step": "build", "reason": halt.REASON} for n in (1, 2)]
    kept = {"kind": other, "step": "check", "reason": "pytest が見つからない", "issues": [3, 4], "version": upgrade.OWN_VERSION}
    entry = {
        **shape.new_entry(),
        "stuck": stuck,
        "failures": {f"review: {halt.REASON}": [5], "review: 落ちた": [6]},
        "repeated": [{"kind": kind, "step": "build", "reason": halt.REASON, "issues": [1, 2], "cause": 900}, kept],
    }
    world = Fake([])
    assert observe.observe_repo(world, MAIN, entry, None) == []
    assert (entry["failures"], entry["repeated"]) == ({"review: 落ちた": [6]}, [kept])
    assert (entry["queue"], entry["stuck"]) == ([], stuck)  # 外しただけでは流さない
    settle.settle_answer(world, MAIN, entry, {"answer": answer(queue=[1, 3])}, [])
    assert (entry["queue"], [s["issue"] for s in entry["stuck"]]) == ([1], [2])  # 人の停止でない 3 は流さないまま


def test_partial_で終わった_Issue_は実装があっても閉じず流し直さず確かめ待ちに置き_進行が書かれると外れる(tmp_path: Path) -> None:
    close = [{"issue": 1, "why": "done", "evidence": "detach.py に実装がある"}]
    world = Fake([answer(queue=[1]), answer(close=close, queue=[1]), answer(close=close)], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])
    world.states[1] = ("partial", "merge", "実機で確かめる")
    world.calls.clear()
    state = plan.turn(tmp_path, world)  # 1 が partial で終わり、キューが空いたので判断する
    entry = state["repos"][MAIN]
    assert [c[0] for c in world.calls] == ["judge"]  # 判断が閉じる・流すと回答しても行わない
    assert (entry["running"], entry["queue"], entry["verifying"]) == ([], [], [{"issue": 1, "reason": "実機で確かめる"}])
    whys = ("閉じない", "、残りの条件が満たされるまで流さない")
    assert state["judgments"][-1]["errors"] == [f"#1 は partial で確かめ待ちなので{why}" for why in whys]
    world.materials = lambda main, entry, looked, wishes: {  # type: ignore[method-assign]
        "reasons": looked["reasons"], "verifying": [{"issue": 1, "reason": "実機で確かめる", "progress": "実機で確かめた"}]
    }  # fmt: skip
    world.lines = 1200  # 変更の量が起点を超えて、次の判断が回る
    state = plan.turn(tmp_path, world)  # 1 の本文の ## 進行 に確かめの結果が書かれた後の判断
    assert ("close", 1, "done", "detach.py に実装がある") in world.calls
    assert state["repos"][MAIN]["verifying"] == []


def test_人に問うものができると1回だけ知らせ_回答が来るまで繰り返さず_また問えばまた知らせる(tmp_path: Path) -> None:
    ask = [{"issue": 7, "question": "どちらの形にするか"}]
    world = Fake([answer(ask=ask), answer(ask=ask), answer(), answer(ask=ask)], lines=1200)  # 毎回の周で判断が回る
    plan.turn(tmp_path, world, [MAIN])
    assert world.notices == [("question", "#7: どちらの形にするか（ndf supervisor --ask で回答する）")]
    plan.turn(tmp_path, world)  # 回答が来ないまま同じ質問が残る
    assert len(world.notices) == 1
    plan.turn(tmp_path, world)  # 回答が来て質問が消えた
    state = plan.turn(tmp_path, world)  # 新しく問う
    assert len(world.notices) == 2
    assert state["notified"] == [f"{MAIN}|ask|7"]


def test_同じ失敗の繰り返しと中断の完了を知らせる(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2, 3])] + [answer(queue=[1, 2, 3])] * 2, concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.states[1] = ("stopped", "check", "pytest が見つからない")
    world.states[2] = ("stopped", "check", "pytest が見つからない")
    plan.turn(tmp_path, world)
    assert [k for k, _t in world.notices] == ["failure"]
    (tmp_path / PAUSE).write_text(json.dumps({"at": 0, "until": None}))
    world.states[3] = ("stopped_by_user", "run", halt.PAUSE_REASON)  # 流していた 3 が工程の境目で止まり、中断が済む
    rounds = iter(range(100))
    real = world.run_states

    def states(main: str, numbers: Any) -> Any:
        if next(rounds) == 3:
            (tmp_path / PAUSE).unlink()
        return real(main, numbers)

    world.run_states = states  # type: ignore[method-assign]
    plan.turn(tmp_path, world)
    assert [k for k, _t in world.notices] == ["failure", "done"]  # 中断が済んだことを 1 回だけ知らせる


def test_知らせの口が設定されていなければ状態に出すだけで計画は止まらない(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1], ask=[{"issue": 7, "question": "どちらの形にするか"}])])
    world.configured = False
    state = plan.turn(tmp_path, world, [MAIN])
    assert world.notices == []
    assert state["repos"][MAIN]["asks"] == [{"issue": 7, "question": "どちらの形にするか"}]  # 状態には出る
    assert ("launch", 1) in world.calls  # 計画は止まらず流し続ける


def test_知らせを送れなくても計画は止まらない(tmp_path: Path) -> None:
    class Broken(Fake):
        def notify(self, main: str, kind: str, text: str) -> bool:
            raise RuntimeError("Slack が落ちている")

    world = Broken([answer(queue=[1], ask=[{"issue": 7, "question": "どちらの形にするか"}])])
    state = plan.turn(tmp_path, world, [MAIN])
    assert ("launch", 1) in world.calls
    assert state["notified"] == [f"{MAIN}|ask|7"]  # 送れない知らせを周ごとに送り直さない


def test_gh_の認証が切れると判断も新しい_ndf_run_も始めず_直すと止めた所から続く(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2])], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])
    world.calls.clear()
    world.expired = {"gh": "GitHub の認証が切れている"}
    world.states[1] = ("done", None, None)  # スロットが空いたが、認証が切れているので 2 を流さない
    done: list[dict[str, Any]] = []
    resting = threading.Thread(target=lambda: done.append(plan.turn(tmp_path, world)))
    resting.start()
    end = time.monotonic() + 30
    while (got := plan.last_cycle(tmp_path)) is None or not got.data or not got.data["repos"][MAIN]["auth"]:
        assert time.monotonic() < end, "待ちの上限を超えた"
        time.sleep(0.05)
    assert got.data["repos"][MAIN]["auth"] == {"gh": "GitHub の認証が切れている"}
    assert world.calls == []
    world.expired = {}  # 認証を直す
    resting.join(60)
    assert world.calls == [("launch", 2)]
    entry = done[0]["repos"][MAIN]
    assert (entry["auth"], entry["running"], entry["queue"]) == ({}, [2], [])


OTHER = "/repo/b"


def test_2_つのリポジトリで流す_ndf_run_の合計は_concurrency_を超えない(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2]), answer(queue=[11, 12, 13])], concurrency=3)
    state = plan.turn(tmp_path, world, [MAIN, OTHER])
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 1), ("launch", 2), ("launch", 11)]
    assert sum(len(e["running"]) for e in state["repos"].values()) == 3
    world.calls.clear()
    world.states[11] = ("done", None, None)  # b の 1 件が終わって、マシンのスロットが 1 つ空いた
    state = plan.turn(tmp_path, world)
    assert world.calls == [("launch", 12)]
    assert sum(len(e["running"]) for e in state["repos"].values()) == 3
    assert state["repos"][OTHER]["queue"] == [13]


def test_再起動の後に続きを起動しても_2_つのリポジトリの合計は_concurrency_を超えない(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1]), answer(queue=[11, 12, 13, 14, 15, 16]), answer(queue=[15, 16])], concurrency=5)
    plan.turn(tmp_path, world, [MAIN, OTHER])  # a の 1 件と b の 4 件で埋まる
    record.stop_dbos()  # 計画のプロセスを再起動する
    world.calls.clear()
    world.states[1] = ("lost", "build", None)  # 続きを起動する
    world.states[11] = ("stopped_by_user", "build", halt.REASON)  # 人が個別に止めた 1 件は止まりになる
    state = plan.turn(tmp_path, world)
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 1), ("launch", 15)]  # 続きもスロットを使う
    assert sum(len(e["running"]) for e in state["repos"].values()) == 5
    assert state["repos"][OTHER]["queue"] == [16]


def _entry(**over: Any) -> dict[str, Any]:
    return {**shape.new_entry(), **over}


def test_スロットを待つ続きは再開の後も残り_動き出したか終わると続きから外れる() -> None:
    world, entry = Fake([]), _entry(running=[1, 2, 3], again=[1, 2, 3], queue=[4])
    world.states = {1: ("stopped_by_user", "build", halt.PAUSE_REASON), 2: ("running", None, None), 3: ("done", None, None)}
    assert observe.observe_repo(world, MAIN, entry, None) == []
    assert (entry["running"], entry["again"], entry["stuck"]) == ([1, 2], [1], [])
    assert shape.slots_used({"repos": {MAIN: entry}}) == 1


def test_回っている周へ足したリポジトリは判断して流し_外すと流し終えてから計画から消える(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1]), answer(queue=[11, 12]), answer(), answer()], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])
    done: list[dict[str, Any]] = []
    resting = threading.Thread(target=lambda: done.append(plan.turn(tmp_path, world)))
    resting.start()  # 1 を流していてスロットが無いので休む
    assert plan.send_message(tmp_path, {"kind": plan.JOIN, "repo": OTHER}) is not None
    resting.join(60)
    assert done[0]["repos"][OTHER]["queue"] == [11, 12]  # 足したリポジトリも初めての判断が回る
    world.states[1] = ("done", None, None)
    state = plan.turn(tmp_path, world)
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 1), ("launch", 11)]  # 合計はマシンの 1 本
    assert state["repos"][OTHER]["running"] == [11]
    done.clear()
    resting = threading.Thread(target=lambda: done.append(plan.turn(tmp_path, world)))
    resting.start()
    assert plan.send_message(tmp_path, {"kind": plan.LEAVE, "repo": OTHER}) is not None
    end = time.monotonic() + 30
    while plan.last_cycle(tmp_path).data["repos"][OTHER]["leaving"] is not True:
        assert time.monotonic() < end
        time.sleep(0.05)
    assert plan.last_cycle(tmp_path).data["repos"][OTHER]["queue"] == []  # 外すとキューを捨て、流している 11 は残す
    world.states[11] = ("done", None, None)
    while OTHER in plan.last_cycle(tmp_path).data["repos"]:
        assert time.monotonic() < end
        time.sleep(0.05)
    assert plan.send_message(tmp_path, {"kind": "request", "repo": MAIN, "text": "起きる", "at": "t"}) is not None
    resting.join(60)
    assert list(done[0]["repos"]) == [MAIN]
    assert ("launch", 12) not in world.calls


def _account(name: str, limited: bool = False, near: bool = False, reset_at: Optional[float] = None) -> dict[str, Any]:
    return {"name": name, "limited": limited, "near": near, account_usage.RESETS: reset_at}


def test_すべてのアカウントが上限の間は新しい_ndf_run_を始めず_いちばん早いリセットを出して休み_リセットの後に続きから流す(
    tmp_path: Path,
) -> None:
    world = Fake([answer(queue=[1, 2, 3])], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])  # 1 を流している
    world.calls.clear()
    early, late = time.time() + 3600, time.time() + 7200
    world.accounts = [_account("a", limited=True, reset_at=late), _account("b", limited=True, reset_at=early)]
    world.states[1] = ("done", None, None)  # スロットが空いたが、すべてのアカウントが上限なので 2 を流さない
    done: list[dict[str, Any]] = []
    resting = threading.Thread(target=lambda: done.append(plan.turn(tmp_path, world)))
    resting.start()
    end = time.monotonic() + 30
    while (got := plan.last_cycle(tmp_path)) is None or not got.data or not got.data.get("usage"):
        assert time.monotonic() < end, "待ちの上限を超えた"
        time.sleep(0.05)
    expected = datetime.fromtimestamp(early).astimezone().isoformat(timespec="minutes")
    assert got.data["usage"] == {"state": account_usage.LIMITED, "slots": 0, account_usage.RESETS: expected}
    time.sleep(0.3)  # 休みの読み直しを何度か回しても起動しない
    assert world.calls == []
    world.accounts = [_account("a"), _account("b", limited=True, reset_at=early)]  # a の窓がリセットされた
    resting.join(60)
    assert world.calls == [("launch", 2)]
    assert done[0]["usage"] is None
    assert (done[0]["repos"][MAIN]["running"], done[0]["repos"][MAIN]["queue"]) == ([2], [3])


def test_すべてのアカウントが見込みの量を残りに入れられなければ同時に流す数を減らす(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2, 3])], concurrency=3)
    world.accounts = [_account("a", near=True), _account("b", limited=True)]
    state = plan.turn(tmp_path, world, [MAIN])
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 1)]
    assert state["usage"] == {"state": account_usage.NEAR, "slots": account_usage.NEAR_SLOTS, account_usage.RESETS: None}


def test_使用率で絞るのはすべてのアカウントが見込みの量を残りに入れられないか上限のときだけ() -> None:
    assert account_usage.throttle([], 3) is None  # 登録簿にアカウントが無い
    assert account_usage.throttle([_account("a", near=True), _account("b")], 3) is None  # 1 つでも余裕があれば絞らない
    assert account_usage.throttle([_account("a", limited=True)], 3) == {
        "state": account_usage.LIMITED,
        "slots": 0,
        account_usage.RESETS: None,
    }  # 時刻が分からない


FAC, NDF = "/repo/fac", "/repo/ai"
NAMES = {FAC: "o/fac", NDF: "devbasex/ai-plugins"}


class Marked(Fake):
    """リポジトリごとに回答・起票元のラベル・blocked by を持つ偽の外の口。NDF の不具合の起票は blocked by を足して 950 を返す（#5897）。"""

    def __init__(self, answers: dict[str, list[dict[str, Any]]], concurrency: int = 1):
        super().__init__([], concurrency)
        self.by_main = {main: list(got) for main, got in answers.items()}
        self.foreign: dict[str, list[dict[str, Any]]] = {}
        self.blockers: dict[str, list[int]] = {}  # GitHub の開いた blocked by が残る Issue

    def blocked(self, main: str, recheck: Any = ()) -> list[int]:
        return list(self.blockers.get(main, []))

    def materials(self, main: str, entry: Any, looked: Any, wishes: Any) -> dict[str, Any]:
        got = super().materials(main, entry, looked, wishes)
        return {**got, "repo": NAMES[main], "foreign": self.foreign.get(main, [])}

    def judge(self, main: str, materials: Any, prior: Any = None) -> tuple[dict[str, Any], spend.Spend, Optional[dict[str, Any]]]:
        self.calls.append(("judge", main))
        return self.by_main[main].pop(0), spend.Spend(0.5), None

    def report_ndf(self, main: str, source: int, fault: Any, title: str, text: str) -> int:
        assert fault == FAULT
        self.calls.append(("report_ndf", main, source, title, text))
        self.blockers.setdefault(main, []).append(source)  # 止まった Issue の blocked by に入る
        return 950


def _bug(issue: int) -> dict[str, Any]:
    return {
        "issue": issue,
        "title": "ndf run: 検査が工程の外のファイルで落ちる",
        "body": "検査の範囲が誤る",
        "evidence": "工程 check の理由",
    }


def test_NDF_の不具合と判断した止まりは起票し_止まった_Issue_を_blocked_by_が外れるまで流さない(tmp_path: Path) -> None:
    world = Marked({FAC: [answer(queue=[3, 4]), answer(queue=[3, 4], ndf_bugs=[_bug(3)]), answer(queue=[3])]})
    plan.turn(tmp_path, world, [FAC])
    world.calls.clear()
    world.faults = {3}
    world.states[3] = ("stopped", "check", "検査が落ちた")
    state = plan.turn(tmp_path, world)
    report = [c for c in world.calls if c[0] == "report_ndf"]
    assert len(report) == 1 and report[0][1:4] == (FAC, 3, "ndf run: 検査が工程の外のファイルで落ちる")
    assert "工程 check の理由" in report[0][4]  # 判断の根拠も本文に載る
    entry = state["repos"][FAC]
    assert (entry["queue"], entry["running"], entry["stuck"]) == ([], [4], [])  # 判断が 3 を戻しても流さない
    assert entry["blocked"] == [3]  # GitHub の blocked by を読み直す前から流さない
    world.calls.clear()
    world.states[4] = ("done", None, None)
    state = plan.turn(tmp_path, world)  # キューが空いて判断し直す。blocked by が残る 3 は流さない
    assert [c for c in world.calls if c[0] == "launch"] == []
    assert (state["repos"][FAC]["queue"], state["repos"][FAC]["blocked"]) == ([], [3])


def test_起票元を計画に持つマシンは起票した_NDF_の_Issue_を先に流す(tmp_path: Path) -> None:
    world = Marked({FAC: [answer()], NDF: [answer(queue=[20, 950])]})
    world.foreign[NDF] = [{"issue": 950, "from": "o/fac", "at": datetime.now(timezone.utc).isoformat()}]
    state = plan.turn(tmp_path, world, [FAC, NDF])
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 950)]
    assert state["repos"][NDF]["queue"] == [20]


def test_ほかのリポジトリが起票した_Issue_は後ろに置き_流す_Issue_が尽きてスロットが空いたときだけ流す(tmp_path: Path) -> None:
    world = Marked({NDF: [answer(queue=[950, 20])]})
    world.foreign[NDF] = [{"issue": 950, "from": "o/fac", "at": datetime.now(timezone.utc).isoformat()}]
    plan.turn(tmp_path, world, [NDF])
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 20)]
    world.calls.clear()
    world.states[20] = ("done", None, None)
    state = plan.turn(tmp_path, world)
    assert world.calls == [("launch", 950)]
    assert state["repos"][NDF]["running"] == [950]


def test_ほかのリポジトリが起票した_Issue_でも起票から長く開いていればほかと同じ順で流す(tmp_path: Path) -> None:
    world = Marked({NDF: [answer(queue=[950, 20])]})
    old = datetime.now(timezone.utc) - timedelta(seconds=plan.limits.seconds(starts.FOREIGN) + 60)
    world.foreign[NDF] = [{"issue": 950, "from": "o/fac", "at": old.isoformat()}]
    plan.turn(tmp_path, world, [NDF])
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 950)]
