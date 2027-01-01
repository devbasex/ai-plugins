"""レフェリーが `decide:` の行・止まった Issue・`human:` の行を捌き、人へ直に流さない（#6488）。"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import decisions, notices, observe, referee, settle, shape
from ndf.domains.queue import scope as scope_mod
from ndf.domains.run import leftover, record, start_conditions

from .test_queue_decisions import World as DecideWorld
from .test_queue_plan import MAIN, Fake, answer

DECIDE = "decide: 通知の文面に英語も足すか"
HUMAN = "human: クラウド検証環境の画面でボタンの色を見る"
BODY = f"本文\n\n## 着手の条件\n\n- {DECIDE}\n- {HUMAN}\n"


@pytest.fixture(autouse=True)
def _close() -> Any:
    yield
    record.stop_dbos()


@pytest.fixture
def main(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = tmp_path / "main"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    monkeypatch.chdir(repo)
    return repo


class World(DecideWorld):
    """条件待ちの Issue 123 と、確かめに使える環境 `staging` を持つ偽の外の口。"""

    def __init__(self, body: str = BODY) -> None:
        super().__init__(body)
        staging = {"about": "クラウド検証環境", "reach": "https://staging.example.test", "parallel": 1}
        self.verify_settings = lambda main: (True, {"staging": staging})

    def referee_decide(self, main: str, number: int, condition: str, choice: str, reason: str) -> None:
        assert decisions.decide_in_issue(self.issues, number, condition, choice, reason)

    def referee_check(self, main: str, number: int, condition: str, environment: str) -> None:
        changed = start_conditions.human_to_check(self.issues.bodies[number], condition, environment)
        assert changed is not None
        self.issues.bodies[number] = changed


def _entry(world: World, main: Path) -> dict[str, Any]:
    entry = {**shape.new_entry(), scope_mod.AUTHORS: scope_mod.ALL}
    observe.read_waits(world, str(main), entry)  # type: ignore[arg-type]
    return entry


def _judge(world: World, main: Path, entry: dict[str, Any], **over: Any) -> list[str]:
    """判断の回答 1 回を写し、続く休みの読み直し（条件待ちを読む・上げた決めることを質問にする）を 1 回行う。"""
    errors = settle.settle_answer(world, str(main), entry, {"answer": answer(**over)}, [])  # type: ignore[arg-type]
    observe.read_waits(world, str(main), entry)  # type: ignore[arg-type]
    observe.ask_decisions(world, str(main), entry)  # type: ignore[arg-type]
    return errors


def test_指針で決まる_decide_はレフェリーが決め_Issue_に決めたことと理由の_1_行が残り_人へ質問が出ない(main: Path) -> None:
    world = World(f"本文\n\n## 着手の条件\n\n- {DECIDE}\n")
    entry = _entry(world, main)
    observe.ask_decisions(world, str(main), entry)  # type: ignore[arg-type] # レフェリーが見る前は問わない
    assert decisions.asked(str(main)) == {}
    decided = {"issue": 123, "condition": DECIDE, "choice": "足さない", "reason": "指針「対応する言語は日本語だけ」"}
    errors = _judge(world, main, entry, decide=[decided])
    body = world.issues.bodies[123]
    assert errors == [] and f"- [x] {DECIDE}（{decisions.DECIDED}: 足さない）" in body
    progress = leftover.progress_of(body) or ""
    assert progress.count(decisions.DECIDED) == 1 and "指針「対応する言語は日本語だけ」" in progress
    assert decisions.asked(str(main)) == {} and entry[shape.ESCALATED] == []
    assert notices._repo_notices(str(main), entry) == []  # 人へ知らせない
    assert entry[shape.WAITS] == [] and entry["queue"] == [123]  # 条件が揃ったので流す


def test_指針で決まらない_decide_はオーガナイザーへ_1_件として上がり_人へは知らせない(main: Path) -> None:
    world = World(f"本文\n\n## 着手の条件\n\n- {DECIDE}\n")
    entry = _entry(world, main)
    undecided = {"issue": 123, "condition": DECIDE, "choice": None, "reason": "指針に言語の決まりが無く、推す案が割れる"}
    _judge(world, main, entry, decide=[undecided])
    _judge(world, main, entry, decide=[undecided])  # 次の判断も決められなくても重ねない
    assert entry[shape.ESCALATED] == [
        {"issue": 123, "kind": referee.DECIDE_KIND, "what": DECIDE, "reason": "指針に言語の決まりが無く、推す案が割れる"}
    ]
    (asked,) = decisions.asked(str(main)).values()  # オーガナイザーが回答する質問は 1 件
    assert asked["decide"] == {"issue": 123, "condition": DECIDE}
    assert notices._repo_notices(str(main), entry) == [] and entry["queue"] == []


def test_手段のある環境で確かめられる_human_の行を_check_に書き換え_設定に無い環境では書き換えない(main: Path) -> None:
    world = World(f"本文\n\n## 着手の条件\n\n- {HUMAN}\n- human: 本番のアカウントで課金する\n")
    entry = _entry(world, main)
    to_check = [
        {"issue": 123, "condition": HUMAN, "environment": "staging"},
        {"issue": 123, "condition": "human: 本番のアカウントで課金する", "environment": "production"},
    ]
    errors = _judge(world, main, entry, to_check=to_check)
    conditions = start_conditions.read_conditions(world.issues.bodies[123])
    assert [(c["kind"], c.get("environment")) for c in conditions] == [("check", "staging"), ("human", None)]
    assert conditions[0]["what"] == "クラウド検証環境の画面でボタンの色を見る"
    assert len(errors) == 1 and "production" in errors[0]


def test_頭の_decide_の無い_condition_も条件待ちの行に当たり_決める_上げるのどちらも行われる(main: Path) -> None:
    other = "decide: 一覧の並びを新しい順にするか"  # 人だけが回答する行（設計の承認）は判断を待たずに上がるので使わない（#6640）
    world = World(f"本文\n\n## 着手の条件\n\n- {DECIDE}\n- {other}\n")
    entry = _entry(world, main)
    decided = {"issue": 123, "condition": "通知の文面に英語も足すか", "choice": "足さない", "reason": "指針"}
    undecided = {
        "issue": 123,
        "condition": "一覧の並びを新しい順にするか",
        "choice": None,
        "reason": "利用者の声が無い",
    }
    errors = _judge(world, main, entry, decide=[decided, undecided])
    assert errors == [] and f"- [x] {DECIDE}（{decisions.DECIDED}: 足さない）" in world.issues.bodies[123]
    assert [(e["what"], e["reason"]) for e in entry[shape.ESCALATED]] == [(other, "利用者の声が無い")]
    (asked,) = decisions.asked(str(main)).values()  # 上げた行の質問が出る
    assert asked["decide"] == {"issue": 123, "condition": other}


def test_頭の_human_の無い_to_check_も同じ読み方で_human_の行に当たる(main: Path) -> None:
    world = World(f"本文\n\n## 着手の条件\n\n- {HUMAN}\n")
    entry = _entry(world, main)
    errors = _judge(
        world, main, entry, to_check=[{"issue": 123, "condition": "クラウド検証環境の画面でボタンの色を見る", "environment": "staging"}]
    )
    conditions = start_conditions.read_conditions(world.issues.bodies[123])
    assert errors == [] and [(c["kind"], c.get("environment")) for c in conditions] == [("check", "staging")]


def test_当たる行が_1_つに決まらない回答は反映せず理由を残す(main: Path) -> None:
    world = World(f"本文\n\n## 着手の条件\n\n- {HUMAN}\n- クラウド検証環境の画面でボタンの色を見る\n")
    entry = _entry(world, main)
    errors = _judge(world, main, entry, to_check=[{"issue": 123, "condition": HUMAN, "environment": "staging"}])
    assert [c["kind"] for c in start_conditions.read_conditions(world.issues.bodies[123])] == ["human", "human"]
    assert len(errors) == 1 and "1 つに決まらない" in errors[0]


def test_反映できなかった_decide_の回答の行はオーガナイザーへ上げて質問にし_同じ失敗で上げ直さない(main: Path) -> None:
    world = World(f"本文\n\n## 着手の条件\n\n- {DECIDE}\n")
    entry = _entry(world, main)
    wrong = {"issue": 123, "condition": "通知の文面", "choice": "足さない", "reason": "指針"}
    errors = _judge(world, main, entry, decide=[wrong])
    assert len(errors) == 1 and "通知の文面" in errors[0]
    assert [(e["issue"], e["kind"], e["what"]) for e in entry[shape.ESCALATED]] == [(123, referee.DECIDE_KIND, DECIDE)]
    (asked,) = decisions.asked(str(main)).values()  # 次の判断を待たずに、オーガナイザーが回答する質問が出る
    assert asked["decide"] == {"issue": 123, "condition": DECIDE}
    before = list(entry[shape.ESCALATED])
    _judge(world, main, entry, decide=[wrong])  # 同じ失敗の回答をもう一度受けても重ねず、理由も変えない
    assert entry[shape.ESCALATED] == before and len(decisions.asked(str(main))) == 1
    assert "[x]" not in world.issues.bodies[123]


class StuckWorld(Fake):
    """止まった Issue を捌く偽の外の口。起票は 900 から順に番号を返す。"""

    def __init__(self) -> None:
        super().__init__([])
        self.made = 900

    def umbrella(self, main: str, title: str, body: str) -> int:
        self.calls.append(("umbrella", title))
        self.made += 1
        return self.made


def _stuck_entry(*numbers: int, reason: str = "CI が落ちた") -> dict[str, Any]:
    stuck = [{"issue": n, "step": "ci", "reason": reason} for n in numbers]
    return {**shape.new_entry(), scope_mod.AUTHORS: scope_mod.ALL, "stuck": stuck}


def _item(number: int, action: str, **over: Any) -> dict[str, Any]:
    return {"issue": number, "action": action, "reason": "止まった工程と理由から選んだ", "note": None, "issues": [], "why": None, **over}


def test_止まりの種類ごとに_流し直す_分ける_起票する_閉じる_で捌き_人に問わない() -> None:
    world = StuckWorld()
    entry = _stuck_entry(1, 2, 3, 4)
    parts = [{"title": "前半", "body": "前半を作る"}, {"title": "後半", "body": "後半を作る"}]
    items = [
        _item(1, referee.RETRY, note="CI のキャッシュを消してから流す"),
        _item(2, referee.SPLIT, issues=parts),
        _item(3, referee.FILE, issues=[{"title": "セッションの ID が衝突する", "body": "直す"}]),
        _item(4, referee.CLOSE, why="done"),
    ]
    ask = [{"issue": 1, "question": "流し直すか", "why": "information"}]
    errors = settle.settle_answer(world, MAIN, entry, {"answer": answer(stuck=items, ask=ask)}, [])  # type: ignore[arg-type]
    assert entry["queue"] == [1] and entry["asks"] == [] and ("append", 1) in world.calls
    assert ("umbrella", "前半") in world.calls and ("umbrella", "後半") in world.calls
    assert ("close", 2, "wont_do", "範囲が大きいので #901 #902 に分けた: 止まった工程と理由から選んだ") in world.calls
    assert ("block", 3, 903) in world.calls and 3 in entry["blocked"] and 3 in entry[shape.UNBLOCK]  # 起票した直しが閉じたら流す
    assert ("close", 4, "done", "止まった工程と理由から選んだ") in world.calls
    assert errors == ["#1 は止まった Issue なので人に問わず、レフェリーが捌く"]


def test_同じ止まりが_2_回直らなければ捌かずにオーガナイザーへ送り_人が番号を挙げて頼めば数え直す() -> None:
    world = StuckWorld()
    entry = _stuck_entry(1)
    for _ in range(referee.TRIES):  # 2 回流し直しても、同じ工程・同じ理由でまた止まる
        settle.settle_answer(world, MAIN, entry, {"answer": answer(stuck=[_item(1, referee.RETRY)])}, [])  # type: ignore[arg-type]
        assert entry["queue"] == [1]
        entry["queue"], entry["stuck"] = [], _stuck_entry(1)["stuck"]
    errors = settle.settle_answer(world, MAIN, entry, {"answer": answer(queue=[1])}, [])  # type: ignore[arg-type]
    (up,) = entry[shape.ESCALATED]
    assert (up["issue"], up["kind"], up["what"]) == (1, referee.STUCK_KIND, "ci: CI が落ちた")
    assert entry["queue"] == [] and entry["stuck"] == [] and "オーガナイザーへ上げた" in errors[-1]
    assert [n for n in notices._repo_notices(MAIN, entry)] == []  # 人へ直に知らせない
    wish = [{"repo": MAIN, "text": "#1 を流し直して"}]
    settle.settle_answer(world, MAIN, entry, {"answer": answer(queue=[1])}, wish)  # type: ignore[arg-type]
    assert entry[shape.ESCALATED] == [] and entry["queue"] == [1]


def test_違う止まりは別に数え_オーガナイザーへ送らない() -> None:
    world = StuckWorld()
    entry = _stuck_entry(1)
    for reason in ("CI が落ちた", "セッションの ID が衝突した", "Issue の範囲が大きすぎる"):
        entry["queue"], entry["stuck"] = [], _stuck_entry(1, reason=reason)["stuck"]
        settle.settle_answer(world, MAIN, entry, {"answer": answer(stuck=[_item(1, referee.RETRY)])}, [])  # type: ignore[arg-type]
    assert entry[shape.ESCALATED] == [] and entry["queue"] == [1]


def test_決めることの行は_decide_の行だけにチェックを付け_同じ回答を_2_回写しても_1_行のまま() -> None:
    from .test_queue_verifications import Issues

    issues = Issues(BODY)
    for _ in range(2):
        assert decisions.decide_in_issue(issues, 123, DECIDE, "足さない", "指針")
    body = issues.bodies[123]
    assert body.count(decisions.DECIDED) == 2  # 行のチェックと `## 進行` の 1 行
    assert not decisions.decide_in_issue(issues, 123, HUMAN, "見た", "指針")  # human: の行は決めない
    assert [c["kind"] for c in start_conditions.read_conditions(body)] == ["decide", "human"]


def test_判断の_AI_の指示はレフェリーの_Skill_の文書と_MVV_を指す(main: Path) -> None:
    from ndf.domains.queue import world
    from ndf.domains.run import skill_files

    mvv = main / skill_files.mvv_file()
    mvv.parent.mkdir(parents=True, exist_ok=True)
    mvv.write_text("# MVV\n", encoding="utf-8")
    prompt = skill_files.load_prompt(world.PROMPT, lambda _line: None, main).format(materials="{}", policy="")
    assert "backlog-refinement/references/referee.md" in prompt and str(mvv) in prompt


DESIGN = "decide: 設計の承認: https://github.com/o/r/pull/12"


def test_設計の承認の_decide_は判断を回さずに条件待ちに現れた周で質問が_1_件出て_次の周で重ねない(main: Path) -> None:
    world = World(f"本文\n\n## 着手の条件\n\n- {DESIGN}\n")
    entry = _entry(world, main)
    observe.ask_decisions(world, str(main), entry)  # type: ignore[arg-type] # 判断の回答はまだ 1 度も写していない
    observe.read_waits(world, str(main), entry)  # type: ignore[arg-type]
    observe.ask_decisions(world, str(main), entry)  # type: ignore[arg-type]
    (asked,) = decisions.asked(str(main)).values()
    assert asked["decide"] == {"issue": 123, "condition": DESIGN}
    assert asked["recommendation"]["reason"] == referee.GATE_REASON
    assert [(e["issue"], e["what"]) for e in entry[shape.ESCALATED]] == [(123, DESIGN)]


def test_判断の回答が設計の承認の_decide_を決めても写さず_行は人の回答を待つ(main: Path) -> None:
    world = World(f"本文\n\n## 着手の条件\n\n- {DESIGN}\n")
    entry = _entry(world, main)
    decided = {"issue": 123, "condition": DESIGN, "choice": decisions.APPROVE, "reason": "MVV の Value 5"}
    errors = _judge(world, main, entry, decide=[decided])
    assert errors == [] and decisions.DECIDED not in world.issues.bodies[123]
    (asked,) = decisions.asked(str(main)).values()
    assert asked["decide"]["condition"] == DESIGN


# NOTE: 現状固定（#6707 のリファクタリングの前に settle_stuck の分岐を固定する）。
def test_現状固定_止まった_Issue_に無い番号の捌きは理由を残して捌かず_捌けない処理は理由を残して数えない() -> None:
    world = StuckWorld()
    entry = _stuck_entry(1)
    items = [_item(5, referee.RETRY), _item(1, referee.SPLIT, issues=None)]
    errors = settle.settle_answer(world, MAIN, entry, {"answer": answer(stuck=items)}, [])  # type: ignore[arg-type]
    assert errors == ["#5 は止まった Issue に無いので、止まりとして捌かない", "#1 の止まりを捌けない（split）: 分けた Issue が回答に無い"]
    assert entry[shape.REFEREE_TRIES] == {} and entry["queue"] == [] and [s["issue"] for s in entry["stuck"]] == [1]
