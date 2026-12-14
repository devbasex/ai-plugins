"""`ndf queue` の本体（`plan`）: 起点に当たったときだけ判断し、判断を実行して待ち行列の先頭から `ndf run` を流し、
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
from ndf.domains.queue import account_usage, authors, judge_materials, observe, plan, priority, settle, shape, starts, status, trigger
from ndf.domains.queue.pause import PAUSE
from ndf.domains.run import halt, record
from strategy_fixture import section

MAIN = "/repo/a"
MATERIAL = {"what": "本番へのマージ", "pulls": ["https://github.com/o/r/pull/9"], "head": "abc", "risks": ["無し"]}
WAITING = ("waiting", "approve_merge", "本番へのマージの承認を待っている")
LIMITS = {"changed_lines": 1000, "merged_pulls": 10, "elapsed_hours": 24, "same_failures": 2}


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


@pytest.fixture(autouse=True)
def _quick_rest(monkeypatch: pytest.MonkeyPatch) -> None:
    real = plan.limits.value
    monkeypatch.setattr(plan.limits, "value", lambda name, key: 0.05 if name == plan.LIMIT else real(name, key))


def answer(**over: Any) -> dict[str, Any]:
    return {
        "close": [],
        "merge": [],
        "append": [],
        "queue": [],
        "ask": [],
        "approvals": [],
        "blocked_by": [],
        "release": None,
        "release_answered": False,
        "release_material": None,
        "ndf_bugs": [],
        "evidence": "値",
        **over,
    }


class Fake:
    """偽の外の口。`answers` を順に AI の回答として返し、起動した `ndf run` の状態は `states` が持つ。"""

    def __init__(self, answers: list[dict[str, Any]], concurrency: int = 2, lines: int = 0):
        self.answers, self.concurrency, self.lines = list(answers), concurrency, lines
        self.calls: list[tuple[Any, ...]] = []
        self.notices: list[tuple[str, str]] = []  # 人へ知らせた（種類・本文）。`configured` が偽なら知らせの口が無い
        self.configured = True
        self.states: dict[int, tuple[Optional[str], Optional[str], Optional[str]]] = {}
        self.expired: dict[str, str] = {}  # 切れている認証の種類と理由
        self.red: Optional[dict[str, Any]] = None  # デフォルトブランチの CI が落ちていればその値
        self.waiting_for: dict[int, list[dict[str, Any]]] = {}  # 開いた blocked by の相手
        self.accounts: list[dict[str, Any]] = []  # アカウントごとの使用率の行（空なら絞らない）

    def limits(self, main: str) -> dict[str, Any]:
        return LIMITS

    def auth(self, main: str) -> dict[str, str]:
        return dict(self.expired)

    def usage(self) -> list[dict[str, Any]]:
        return [dict(a) for a in self.accounts]

    def measure(self, main: str, last: Any) -> trigger.Measured:
        return trigger.Measured("c1", self.lines, 0)

    def run_states(self, main: str, numbers: Any) -> dict[int, Any]:
        return {n: self.states.get(n, ("running", None, None)) for n in numbers}

    def sweep_scratch(self, main: str) -> None:
        self.swept = main

    def newer_version(self, main: str, numbers: Any) -> Optional[dict[str, Any]]:
        return None

    def locks(self, main: str, mine: Any) -> dict[int, str]:
        return {}

    def blocked(self, main: str) -> list[int]:
        return sorted(self.waiting_for)

    def issue_facts(self, main: str, numbers: Any) -> list[dict[str, Any]]:
        return [{"issue": n, "title": f"題 {n}", "blocked_by": self.waiting_for.get(n, [])} for n in numbers]

    def in_scope(self, main: str, scope: Any) -> authors.Inside:
        """作成者でも範囲でも絞らないリポジトリ。"""
        return authors.Inside("all", [], 0)

    def block(self, main: str, issue: int, by: int) -> None:
        self.calls.append(("block", issue, by))

    def hold(self, main: str, numbers: Any, overdue: bool) -> None:
        self.calls.append(("hold", tuple(numbers), overdue))

    def stop(self, main: str, numbers: Any) -> None:
        self.calls.append(("stop", tuple(numbers)))

    def materials(self, main: str, entry: Any, looked: Any, wishes: Any) -> dict[str, Any]:
        return {"reasons": looked["reasons"], "requests": [w["text"] for w in wishes]}

    def judge(self, main: str, materials: Any) -> tuple[dict[str, Any], float]:
        self.calls.append(("judge", tuple(materials["reasons"])))
        return self.answers.pop(0), 0.5

    def close(self, main: str, number: int, why: str, evidence: str) -> None:
        self.calls.append(("close", number, why, evidence))

    def umbrella(self, main: str, title: str, body: str) -> int:
        self.calls.append(("umbrella", title))
        return 900

    def append(self, main: str, number: int, text: str) -> None:
        self.calls.append(("append", number))

    def launch(self, main: str, number: int) -> None:
        self.calls.append(("launch", number))

    def approval(self, main: str, number: int) -> dict[str, Any]:
        return dict(MATERIAL)

    def answer(self, main: str, number: int, approved: bool, reason: Optional[str]) -> None:
        self.calls.append(("answer", number, approved, reason))

    def release(self, main: str, level: str) -> None:
        self.calls.append(("release", level))

    def releasing(self, main: str) -> bool:
        return False

    def release_scope(self, main: str) -> dict[str, Any]:
        return {"since": "v12.2.0", "lines": 1500, "pulls": [{"number": 70, "title": "直した"}]}

    def notify(self, main: str, kind: str, text: str) -> bool:
        if not self.configured:
            return False
        self.notices.append((kind, text))
        return True

    def base_ci(self, main: str) -> Optional[dict[str, Any]]:
        return self.red

    def hold_merges(self, main: str, fix: Optional[int], reason: str) -> None:
        self.calls.append(("hold_merges", fix))

    def lift_merges(self, main: str) -> None:
        self.calls.append(("lift_merges",))


def test_済んだ_Issue_を根拠つきで閉じ_まとめて_待ち行列の先頭からスロットの数だけ流し_スロットが空くと次を流す(tmp_path: Path) -> None:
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
    assert state["repos"][MAIN]["stuck"] == []  # 実行し直すと決めた 1 は待ち行列へ戻る
    assert state["repos"][MAIN]["queue"] == [2, 1]
    assert state["repos"][MAIN]["running"] == [3]


def test_工程が決まった時間進まない_ndf_run_は止めてから止まりとして判断へ渡し_空いたスロットに次を流す(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2, 3]), answer(queue=[2, 3])], concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.calls.clear()
    world.states[1] = (shape.STALLED, "build", "工程 build が 130 分進んでいない")
    state = plan.turn(tmp_path, world)
    assert world.calls[:2] == [("stop", (1,)), ("judge", ("出来事: #1 が止まった（no_progress: 工程 build が 130 分進んでいない）",))]
    assert world.calls[2:] == [("launch", 3)]  # 止めた 1 の代わりに空いたスロットへ待ち行列の先頭を流す
    entry = state["repos"][MAIN]
    assert (entry["running"], entry["queue"]) == ([2, 3], [])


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


def test_中断で止まった_ndf_run_は再開の後に読んでも続きを起動し_人が個別に止めたものは判断へ渡す(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2]), answer()], concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.calls.clear()
    world.states[1] = ("stopped_by_user", "run", halt.PAUSE_REASON)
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


def test_版上げが動いている間は_2_本目の版上げを起動せず_終わったら起動する(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = Fake([answer(queue=[1, 2], release="patch")], concurrency=2)
    monkeypatch.setattr(world, "releasing", lambda main: True)
    state = plan.turn(tmp_path, world, [MAIN])
    assert not any(c[0] == "release" for c in world.calls)
    assert state["repos"][MAIN]["release"] == "patch"  # 判断は残り、動いている版上げが終わってから起動する
    monkeypatch.setattr(world, "releasing", lambda main: False)
    world.states[1] = ("done", None, None)
    state = plan.turn(tmp_path, world)
    assert ("release", "patch") in world.calls
    assert state["repos"][MAIN]["release"] is None


def test_次のバージョンの見込みは判断の結果と理由を持つ(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world = Fake(
        [answer(queue=[1], evidence="前のバージョンから 3 行"), answer(release="patch", evidence="利用先が #70 を待つ")], concurrency=1
    )
    state = plan.turn(tmp_path, world, [MAIN])
    assert status.release_outlook(shape.initial() | {"repos": {MAIN: shape.new_entry()}}, MAIN)["state"] == "unjudged"
    assert status.release_outlook(state, MAIN) == {"state": "not_yet", "level": None, "reason": "前のバージョンから 3 行",
                                                 "judged_at": state["judgments"][-1]["at"]}  # fmt: skip
    monkeypatch.setattr(world, "releasing", lambda main: True)
    world.states[1] = ("stopped", "check", "検査が落ちた")
    state = plan.turn(tmp_path, world)
    got = status.release_outlook(state, MAIN)
    assert (got["state"], got["level"], got["reason"]) == ("starting", "patch", "利用先が #70 を待つ")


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


@pytest.mark.parametrize(("phase", "level"), [("production", "patch"), ("initial", "patch"), ("initial", "minor")])
def test_承認が必要なリポジトリでは_patch_でも版上げを起動せず本番へ出すことを人に問う(tmp_path: Path, phase: str, level: str) -> None:
    rules = judge_materials.repo_rules({"phase": phase, "branch_strategy": section("web-develop")}, "develop")

    class Gated(Fake):
        def materials(self, main: str, entry: Any, looked: Any, wishes: Any) -> dict[str, Any]:
            return {**super().materials(main, entry, looked, wishes), "rules": rules}

    world = Gated([answer(release=level)])
    entry = plan.turn(tmp_path, world, [MAIN])["repos"][MAIN]
    assert (entry["release"], entry["release_ask"]["level"]) == (None, level) and "承認が必要" in entry["release_ask"]["question"]
    assert not any(c[0] == "release" for c in world.calls)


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


class Unversioned(Fake):
    """版数を持たない Web サービスのリポジトリ（`release.version_store.kind: none`）。`production` は本番へ入れる前に承認が必要か。"""

    def __init__(self, answers: list[dict[str, Any]], production: bool):
        super().__init__(answers)
        self.production = production

    def materials(self, main: str, entry: Any, looked: Any, wishes: Any) -> dict[str, Any]:
        rules = {
            "phase": "production" if self.production else "initial",
            "approval": {"production": self.production, "target": "release_pr", "via": "gate"},
            "release": {"form": "web", "strategy": "merge_base_branch", "versioned": False, "release_pr": True},
        }
        return {**super().materials(main, entry, looked, wishes), "rules": rules}


@pytest.mark.parametrize("level", ["patch", "minor", "major"])
def test_版数を持たないリポジトリは幅を選ばず_承認が必要でない決まりなら本番へ出す(tmp_path: Path, level: str) -> None:
    world = Unversioned([answer(release=level)], production=False)
    state = plan.turn(tmp_path, world, [MAIN])
    assert state["repos"][MAIN]["release_ask"] is None  # minor・major を選んでも幅を問わない
    assert ("release", "patch") in world.calls


@pytest.mark.parametrize("level", ["patch", "minor"])
def test_版数を持たないリポジトリで承認が必要な決まりなら本番へ出すかだけを人に質問し_回答で出す(tmp_path: Path, level: str) -> None:
    world = Unversioned([answer(release=level), answer(release="patch", release_answered=True)], production=True)
    state = plan.turn(tmp_path, world, [MAIN])
    ask = state["repos"][MAIN]["release_ask"]
    assert not any(c[0] == "release" for c in world.calls)
    assert "本番へ出すか" in ask["question"] and "承認が必要" in ask["question"]
    assert level not in ask["question"] and "バージョン" not in ask["question"]  # 幅もバージョンも問わない
    done: list[dict[str, Any]] = []
    resting = threading.Thread(target=lambda: done.append(plan.turn(tmp_path, world)))
    resting.start()  # 流すものが無いので、回答が来るまで休む
    assert plan.send_message(tmp_path, {"kind": "request", "repo": MAIN, "text": "本番へ出す"}) is not None
    resting.join(60)
    assert done[0]["repos"][MAIN]["release_ask"] is None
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


def test_同じ工程_同じ理由の止まりが回数に達すると_その種類の_Issue_を流さず_原因の_Issue_を1件だけ起票する(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2, 3, 4])] + [answer(queue=[1, 2, 3, 4, 5])] * 4, concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.states[1] = ("stopped", "check", "pytest が見つからない")
    world.states[2] = ("stopped", "check", "pytest が見つからない")  # 同じ工程・同じ理由が 2 回（回数は 2）
    state = plan.turn(tmp_path, world)
    entry = state["repos"][MAIN]
    assert [c for c in world.calls if c[0] == "umbrella"] == [("umbrella", "ndf queue: 同じ失敗が続いた（check: pytest が見つからない）")]
    assert entry["repeated"] == [
        {"kind": "check: pytest が見つからない", "step": "check", "reason": "pytest が見つからない", "issues": [1, 2], "cause": 900}
    ]
    assert 1 not in entry["queue"] + entry["running"] and 2 not in entry["queue"] + entry["running"]  # AI が戻しても流さない
    world.states[3] = ("stopped", "check", "pytest が見つからない")  # 同じ種類の 3 回目は起票し直さない
    state = plan.turn(tmp_path, world)
    assert len([c for c in world.calls if c[0] == "umbrella"]) == 1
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


def test_計画に残る人の停止の数と流すのをやめた種類を外し_待ち行列へは判断が入れたときに流す() -> None:
    kind, other = f"build: {halt.REASON}", "check: pytest が見つからない"
    stuck = [{"issue": n, "state": "stopped_by_user", "step": "build", "reason": halt.REASON} for n in (1, 2)]
    kept = {"kind": other, "step": "check", "reason": "pytest が見つからない", "issues": [3, 4], "cause": 901}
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


def test_種類の違う_Issue_は流し続ける(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2, 3])] + [answer(queue=[1, 2, 3])] * 3, concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.states[1] = ("stopped", "check", "pytest が見つからない")
    world.states[2] = ("stopped", "review", "pytest が見つからない")  # 工程が違えば別の種類
    state = plan.turn(tmp_path, world)
    entry = state["repos"][MAIN]
    assert not any(c[0] == "umbrella" for c in world.calls)
    assert entry["repeated"] == []
    assert sorted(entry["running"] + entry["queue"]) == [1, 2, 3]  # 止まった Issue も実行し直す・ほかの Issue も流す


def test_partial_で終わった_Issue_は実装があっても閉じず流し直さず確かめ待ちに置き_進行が書かれると外れる(tmp_path: Path) -> None:
    close = [{"issue": 1, "why": "done", "evidence": "detach.py に実装がある"}]
    world = Fake([answer(queue=[1]), answer(close=close, queue=[1]), answer(close=close)], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])
    world.states[1] = ("partial", "merge", "実機で確かめる")
    world.calls.clear()
    state = plan.turn(tmp_path, world)  # 1 が partial で終わり、待ち行列が空いたので判断する
    entry = state["repos"][MAIN]
    assert [c[0] for c in world.calls] == ["judge"]  # 判断が閉じる・流すと回答しても行わない
    assert (entry["running"], entry["queue"]) == ([], [])
    assert entry["verifying"] == [{"issue": 1, "reason": "実機で確かめる"}]
    assert state["judgments"][-1]["errors"] == ["#1 は partial で確かめ待ちなので閉じない"]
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
    assert world.notices == [("question", "#7: どちらの形にするか（ndf queue --ask で回答する）")]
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


def test_デフォルトブランチの_CI_が落ちている間はマージを止め_直す_Issue_を_1_件だけ先頭に入れ_直ったら止めを外す(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2, 3]), answer(queue=[3, 2])], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])  # 1 を流している
    world.calls.clear()
    world.red = {"branch": "main", "commit": "c9", "failed": ["pytest"]}
    world.states[1] = ("stopped", "check", "検査が落ちた")  # 判断が回り、待ち行列を並べ替える
    state = plan.turn(tmp_path, world)
    entry = state["repos"][MAIN]
    assert [c for c in world.calls if c[0] == "umbrella"] == [("umbrella", "デフォルトブランチ main の CI が落ちている")]
    assert ("hold_merges", 900) in world.calls  # 直す Issue のほかのマージを止める
    assert ("launch", 900) in world.calls  # 判断の並べ替えの後も直す Issue が先頭で、最初に起動する
    assert entry["base_red"]["issue"] == 900 and entry["queue"] == [3, 2]
    world.calls.clear()
    rounds = iter(range(100))
    real = world.run_states

    def states(main: str, numbers: Any) -> Any:
        if next(rounds) == 3:  # 落ちたまま 3 回休んだ後に、直す Issue がマージされて CI が通る
            world.red, world.states[900] = None, ("done", None, None)
        return real(main, numbers)

    world.run_states = states  # type: ignore[method-assign]
    state = plan.turn(tmp_path, world)
    assert [c for c in world.calls if c[0] == "umbrella"] == []  # 落ちたままの間も起票し直さない
    assert world.calls.count(("hold_merges", 900)) == 3  # 休みの間も止め続ける
    assert ("lift_merges",) in world.calls and ("launch", 3) in world.calls  # 直ったら止めを外し、ほかを流す
    assert state["repos"][MAIN]["base_red"] is None


def test_直す_Issue_はスロットが埋まっていても起動する(tmp_path: Path) -> None:
    world = Fake([answer(queue=[1, 2])], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])  # 1 がスロットを埋める
    world.calls.clear()
    world.red = {"branch": "main", "commit": "c9", "failed": ["pytest"]}
    state = plan.turn(tmp_path, world)
    assert [c for c in world.calls if c[0] == "launch"] == [("launch", 900)]  # 流している 1 はマージで待つので、詰まらせない
    assert state["repos"][MAIN]["running"] == [1, 900] and state["repos"][MAIN]["queue"] == [2]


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


def test_続きと承認の回答は空いたスロットの数だけ起動し_直す_Issue_の続きだけは空きを待たない() -> None:
    given = [{"issue": 3, "approved": True, "reason": None}]
    repos = {MAIN: _entry(running=[1, 2], again=[1, 2], answers=given), OTHER: _entry(running=[11], queue=[12])}
    state = {**shape.initial(), "repos": repos}
    assert starts.plan_starts(state, Fake([], concurrency=1), False) == []  # 11 がスロットを埋めている
    assert starts.plan_starts(state, Fake([], concurrency=3), False) == [(MAIN, 1, "again"), (MAIN, 2, "again")]
    assert starts.plan_starts(state, Fake([], concurrency=4), False)[2:] == [(MAIN, 3, "approve")]
    repos[MAIN]["base_red"] = {"branch": "main", "issue": 2}
    assert starts.plan_starts(state, Fake([], concurrency=1), False) == [(MAIN, 2, "again")]


def test_スロットを待つ続きは再開の後も残り_動き出したか終わると続きから外れる() -> None:
    world, entry = Fake([]), _entry(running=[1, 2, 3], again=[1, 2, 3], queue=[4])
    world.states = {1: ("stopped_by_user", "build", halt.PAUSE_REASON), 2: ("running", None, None), 3: ("done", None, None)}
    assert observe.observe_repo(world, MAIN, entry, None) == []
    assert (entry["running"], entry["again"], entry["stuck"]) == ([1, 2], [1], [])
    assert shape.slots_used({"repos": {MAIN: entry}}) == 1


def test_回っている周へ足したリポジトリは判断して流し_外すと流し終えてから計画から消える(tmp_path: Path) -> None:
    import threading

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
    assert plan.last_cycle(tmp_path).data["repos"][OTHER]["queue"] == []  # 外すと待ち行列を捨て、流している 11 は残す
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

    def blocked(self, main: str) -> list[int]:
        return list(self.blockers.get(main, []))

    def materials(self, main: str, entry: Any, looked: Any, wishes: Any) -> dict[str, Any]:
        got = super().materials(main, entry, looked, wishes)
        return {**got, "repo": NAMES[main], "foreign": self.foreign.get(main, [])}

    def judge(self, main: str, materials: Any) -> tuple[dict[str, Any], float]:
        self.calls.append(("judge", main))
        return self.by_main[main].pop(0), 0.5

    def report_ndf(self, main: str, source: int, title: str, text: str) -> int:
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
    state = plan.turn(tmp_path, world)  # 待ち行列が空いて判断し直す。blocked by が残る 3 は流さない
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


def _wait_for(folder: Path, done: Any) -> None:
    end = time.monotonic() + 30
    while not ((found := plan.last_cycle(folder)) and found.data and done(found.data)):
        assert time.monotonic() < end
        time.sleep(0.05)


def test_承認待ちの_Issue_は材料を添えて人に質問し_要望で承認すると_approve_を付けて流し直しマージまで進む(tmp_path: Path) -> None:
    import threading

    approve = [{"issue": 1, "approved": True, "reason": None}]
    world = Fake([answer(queue=[1, 2]), answer(approvals=approve)], concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.calls.clear()
    world.states[1] = WAITING  # 運用中のフェーズで、本番へのマージの前に承認を待つ
    done: list[dict[str, Any]] = []
    resting = threading.Thread(target=lambda: done.append(plan.turn(tmp_path, world)))
    resting.start()
    _wait_for(tmp_path, lambda data: data["repos"][MAIN]["approvals"])
    entry = plan.last_cycle(tmp_path).data["repos"][MAIN]
    assert [(a["issue"], a["approval"]) for a in entry["approvals"]] == [(1, MATERIAL)]  # 承認の材料を添えて質問する
    assert "#1 を承認する" in entry["approvals"][0]["question"]
    assert (entry["running"], entry["failures"]) == ([2], {})  # 失敗として数えない
    assert world.calls == []  # 人の回答が無い間は判断も流し直しもしない
    assert plan.send_message(tmp_path, {"kind": "request", "repo": MAIN, "text": "#1 を承認する", "at": "t"}) is not None
    resting.join(60)
    assert world.calls == [("judge", ("出来事: 人の要望: #1 を承認する",)), ("answer", 1, True, None)]
    entry = done[0]["repos"][MAIN]
    assert (entry["approvals"], entry["answers"], entry["running"]) == ([], [], [2, 1])
    world.states[1] = ("done", "merge", None)  # 承認を受けた ndf run がマージまで進んだ
    state = plan.turn(tmp_path, world)
    assert state["repos"][MAIN]["running"] == [2]


def test_却下の回答は理由を添えて_reject_で流し直す(tmp_path: Path) -> None:
    import threading

    reject = [{"issue": 1, "approved": False, "reason": "文言を直す"}]
    world = Fake([answer(queue=[1]), answer(approvals=reject)], concurrency=1)
    plan.turn(tmp_path, world, [MAIN])
    world.states[1] = WAITING
    resting = threading.Thread(target=lambda: plan.turn(tmp_path, world))
    resting.start()
    _wait_for(tmp_path, lambda data: data["repos"][MAIN]["approvals"])
    assert plan.send_message(tmp_path, {"kind": "request", "repo": MAIN, "text": "#1 は却下。文言を直す", "at": "t"}) is not None
    resting.join(60)
    assert world.calls[-1] == ("answer", 1, False, "文言を直す")


def test_人の回答が無い間は_AI_が承認と回答しても承認を書かず_ほかの_Issue_は流し続ける(tmp_path: Path) -> None:
    made_up = [{"issue": 1, "approved": True, "reason": None}]
    world = Fake([answer(queue=[1, 2, 3]), answer(approvals=made_up, queue=[1, 3])], concurrency=2)
    plan.turn(tmp_path, world, [MAIN])
    world.calls.clear()
    world.states[1] = WAITING
    world.lines = 1200  # 要望は無いが、変更の量が起点を超えて判断が回る
    state = plan.turn(tmp_path, world)
    entry = state["repos"][MAIN]
    assert not any(c[0] == "answer" for c in world.calls)
    assert [a["issue"] for a in entry["approvals"]] == [1] and entry["answers"] == []
    assert "#1 への承認の回答" in state["judgments"][-1]["errors"][0]
    assert ("launch", 3) in world.calls  # 承認待ちの 1 は待ち行列へ戻さず、空いたスロットに 3 を流す
    assert (entry["running"], entry["queue"]) == ([2, 3], [])


class ByRepo(Marked):
    """起動したリポジトリも残す偽の外の口。"""

    def launch(self, main: str, number: int) -> None:
        self.calls.append(("launch", main, number))

    def launched(self) -> list[tuple[str, int]]:
        return [(c[1], c[2]) for c in self.calls if c[0] == "launch"]


def test_優先の高いリポジトリに流せる_Issue_がある間は先に流し_無くなると低いリポジトリでスロットを埋める(tmp_path: Path) -> None:
    world = ByRepo({FAC: [answer(queue=[1, 2, 3]), answer()], NDF: [answer(queue=[20, 21])]}, concurrency=1)
    world.blockers[FAC] = [2]  # 優先が高くても、開いた blocked by が残る Issue は飛ばす
    priority.set_priority(tmp_path, FAC, 1)
    priority.set_priority(tmp_path, NDF, 2)
    plan.turn(tmp_path, world, [NDF, FAC])  # 加えた順は優先の低い方が先
    assert world.launched() == [(FAC, 1)]
    world.states[1] = ("done", None, None)
    plan.turn(tmp_path, world)
    assert world.launched() == [(FAC, 1), (FAC, 3)]
    world.states[3] = ("done", None, None)
    state = plan.turn(tmp_path, world)
    assert world.launched() == [(FAC, 1), (FAC, 3), (NDF, 20)]  # スロットを空けたままにしない
    assert state["repos"][NDF]["queue"] == [21]


def test_優先を変えると流している_Issue_を止めずに次から並びが変わる(tmp_path: Path) -> None:
    world = ByRepo({FAC: [answer(queue=[1, 2])], NDF: [answer(queue=[20, 21])]}, concurrency=2)
    priority.set_priority(tmp_path, FAC, 1)  # 優先を決めていない NDF は後ろ
    plan.turn(tmp_path, world, [NDF, FAC])
    assert world.launched() == [(FAC, 1), (FAC, 2)]
    world.calls.clear()
    priority.set_priority(tmp_path, FAC, 3)
    priority.set_priority(tmp_path, NDF, 2)
    world.by_main[FAC] = [answer(queue=[4])]
    world.lines = 1200  # 変更の量が起点を超えて、両方の判断が回る
    world.by_main[NDF] = [answer(queue=[21, 20])]
    world.states[1] = ("done", None, None)
    state = plan.turn(tmp_path, world)
    assert world.launched() == [(NDF, 21)]
    assert not any(c[0] in ("stop", "hold") for c in world.calls)
    assert (state["repos"][FAC]["running"], state["repos"][FAC]["queue"]) == ([2], [4])


def test_起票元の並べ方は優先の中で保ち_後ろに置く_Issue_はほかの_Issue_が尽きてから流す(tmp_path: Path) -> None:
    world = ByRepo({FAC: [answer(queue=[1])], NDF: [answer(queue=[20, 950, 960])]}, concurrency=4)
    now = datetime.now(timezone.utc).isoformat()
    world.foreign[NDF] = [{"issue": 950, "from": "o/else", "at": now}, {"issue": 960, "from": "o/fac", "at": now}]
    priority.set_priority(tmp_path, NDF, 1)
    priority.set_priority(tmp_path, FAC, 2)
    plan.turn(tmp_path, world, [FAC, NDF])
    assert world.launched() == [(NDF, 960), (NDF, 20), (FAC, 1), (NDF, 950)]
