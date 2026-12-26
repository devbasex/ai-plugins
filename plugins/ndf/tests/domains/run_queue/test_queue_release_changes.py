"""リリースの承認で一部の Issue だけに変更要求が付いたとき（#7280）: 直しの Issue を先頭で流し、閉じるまでそのリリースを出さず、
閉じたら直しを含むリリースの承認をもう一度求める。ほかの Issue は止めない。"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest
from ndf.domains.queue import answers, plan, referee, release_fixes, shape, status
from ndf.domains.run import release_change

from .test_queue_plan import MAIN, _close, _quick_rest, _turn_with_wish, answer  # noqa: F401 自動で使う fixture も持ち込む
from .test_queue_release_run import APPROVAL, PULL, Releasing

HEAD, NEXT_HEAD = "a" * 40, "b" * 40
FIRST = {"state": "waiting", "approval": {**APPROVAL, "head": HEAD}}
SECOND = {"state": "waiting", "approval": {**APPROVAL, "pr": "https://github.com/o/r/pull/20", "head": NEXT_HEAD}}


class Filing(Releasing):
    """起票した Issue の題と本文を番号ごとに残し、取り下げた版上げの PR を覚える偽の外の口。"""

    def __init__(self, *given: Any) -> None:
        super().__init__(*given)
        self.filed: dict[int, tuple[str, str]] = {}
        self.withdrawn: list[str] = []
        self.broken = False  # 起票に失敗するか
        self.ends_on_filing: set[int] = set()  # 起票と同じ周に終わる Issue（空いたスロットで次が始まり、周が終わる）

    def umbrella(self, main: str, title: str, body: str) -> int:
        if self.broken:
            raise RuntimeError("HTTP 502")
        number = 900 + len(self.filed)
        self.filed[number] = (title, body)
        self.finish(*self.ends_on_filing)
        return number

    def withdraw_release(self, main: str, pull: str) -> None:
        self.withdrawn.append(pull)

    def finish(self, *numbers: int) -> None:
        self.states.update({n: ("done", None, None) for n in numbers})

    def launched(self) -> list[int]:
        return [c[1] for c in self.calls if c[0] == "launch"]


def _turn_with_answer(folder: Path, world: Filing, approved: bool, head: str, reason: str | None = None) -> dict[str, Any]:
    """休んでいる周へリリースの承認の回答を送り、周が終わった後の計画のリポジトリを返す。"""
    done: list[dict[str, Any]] = []
    resting = threading.Thread(target=lambda: done.append(plan.turn(folder, world)))
    resting.start()
    message = {"kind": answers.ANSWER, "repo": MAIN, "target": answers.RELEASE, "head": head, "approved": approved, "reason": reason}
    assert plan.send_message(folder, {**message, "at": "2026-12-26T12:00:00+00:00"}) is not None
    resting.join(60)
    return dict(done[0]["repos"][MAIN])


def _asked(folder: Path) -> Filing:
    """スロット 1 つで #1 を流し、#2・#3 が待つ間に、リリースの承認を問うている計画。#1 は、直しを起票した周に終わる。"""
    world = Filing([answer(queue=[1, 2, 3], release="patch"), *(answer(release="patch") for _ in range(9))], [FIRST, SECOND])
    world.concurrency, world.ends_on_filing = 1, {1}
    plan.turn(folder, world, [MAIN])
    return world


def test_7280_一部の_Issue_の変更要求は_直しを先頭で流し_閉じるまで出さず_ほかの_Issue_を止めない(tmp_path: Path) -> None:
    world = _asked(tmp_path)
    entry = _turn_with_answer(tmp_path, world, False, HEAD, "#12: ボタンの色を直す")
    assert world.withdrawn == [PULL]  # 直しを含まない版上げは、後で承認されないよう取り下げる
    assert (entry["running"], entry["queue"]) == ([900], [2, 3])  # 待っていた Issue より先に直しを流す
    world.concurrency = 2
    entry = dict(plan.turn(tmp_path, world)["repos"][MAIN])
    assert entry["running"] == [900, 2]  # 直しが流れている間も、ほかの Issue に着手する
    world.finish(2)  # ほかの Issue がマージされ、判断が出すと決めても、直しが閉じるまで出さない
    entry = dict(plan.turn(tmp_path, world)["repos"][MAIN])
    assert world.launched() == [1, 900, 2, 3]
    assert world.released() == [("release", "patch")] and entry["release"] is None
    shown = status.release_outlook(shape.initial() | {"repos": {MAIN: entry}}, MAIN)
    assert shown["state"] == "stopped" and "#12" in shown["reason"] and "#900" in shown["reason"]


def test_7280_直しが閉じると_もう一度承認を求め_前の回答では出さず_新しい承認で出す(tmp_path: Path) -> None:
    world = _asked(tmp_path)
    _turn_with_answer(tmp_path, world, False, HEAD, "#12: ボタンの色を直す")
    world.closed = {900}
    world.finish(900)
    plan.turn(tmp_path, world)  # 直しがマージされて閉じ、版上げを作り直す
    assert world.released() == [("release", "patch"), ("release", "patch")]  # 承認を付けずに起動する
    world.finish(2)
    entry = dict(plan.turn(tmp_path, world)["repos"][MAIN])
    assert (entry["release_run"]["state"], entry["release_run"]["approval"]["head"]) == (shape.WAITING, NEXT_HEAD)
    old = {"target": answers.RELEASE, "head": HEAD, "approved": True, "reason": None}
    assert "今の先頭" in str(answers.record_answer(entry, old)) and entry["release_run"]["state"] == shape.WAITING
    assert len(world.released()) == 2
    _turn_with_answer(tmp_path, world, True, NEXT_HEAD)
    assert world.released()[2:] == [("release", "patch", "approve")]


def test_7280_直しの_Issue_の本文に_変更要求の番号と直す所が載り_付いていない_Issue_の分は起票しない(tmp_path: Path) -> None:
    world = _asked(tmp_path)
    _turn_with_answer(tmp_path, world, False, HEAD, "#12: ボタンの色を直す\n#1 は問題ない\n#14：件名を\n短くする")
    assert sorted(world.filed) == [900, 901]
    (title, body), (_, other) = world.filed[900], world.filed[901]
    assert "#12" in title and "#12" in body and "> ボタンの色を直す" in body and "件名" not in body
    assert "#14" in other and "> 件名を\n> 短くする" in other and "#12" not in other


def test_7280_要望で届いた変更要求も_人が番号を挙げた_Issue_だけ直しを起票する(tmp_path: Path) -> None:
    changes = [{"issue": 12, "text": "ボタンの色を直す"}, {"issue": 13, "text": "人が挙げていない"}]
    world = Filing([answer(release="patch"), answer(release_answered=True, release_changes=changes), answer()], [FIRST])
    plan.turn(tmp_path, world, [MAIN])
    state = _turn_with_wish(tmp_path, world, "12.2.1 は #12 のボタンの色を直してから出す")
    assert "#13" in state["judgments"][-1]["errors"][-1]
    plan.turn(tmp_path, world)
    assert [("#12" in body, "#13" in body) for _, body in world.filed.values()] == [(True, False)]
    assert world.released() == [("release", "patch")]


def _held() -> dict[str, Any]:
    """#12 と #14 の変更要求の直しを待つ計画。"""
    entry = {**shape.new_entry(), "release_run": shape.release_row("minor", shape.WAITING, approval=FIRST["approval"])}
    release_fixes.hold_for_fixes(entry, release_change.parse_changes("#12: 色 #14: 件名"), "値")
    return entry


def test_7280_起票に失敗した周は止めたままで_次の周が続きから行い_すべて閉じるまで外さない() -> None:
    world, entry = Filing([], []), _held()
    world.broken = True
    with pytest.raises(RuntimeError):
        release_fixes.observe_fixes(world, MAIN, entry)
    world.broken = False
    for closed in (set(), {900}):
        world.closed = closed
        release_fixes.observe_fixes(world, MAIN, entry)
        assert (entry["release_stop"] is not None, entry["release"], world.withdrawn, len(world.filed)) == (True, None, [PULL], 2)
    world.closed = {900, 901}
    release_fixes.observe_fixes(world, MAIN, entry)
    assert (entry["release_stop"], entry["release"]) == (None, "minor")


def test_7280_止まった直しの_Issue_を分けたら_分けた_Issue_が閉じるまで待つ() -> None:
    world, entry = Filing([], []), _held()
    release_fixes.observe_fixes(world, MAIN, entry)
    entry["stuck"] = [{"issue": 900, "state": "stopped", "step": "build", "reason": "大きい"}]
    parts = [{"title": "前半", "body": "前半"}, {"title": "後半", "body": "後半"}]
    split = {"issue": 900, "action": "split", "reason": "大きい", "note": None, "issues": parts, "why": None}
    errors: list[str] = []
    referee.settle_stuck(world, MAIN, entry, answer(stuck=[split]), [], errors)
    assert errors == [] and shape.release_fixes(entry) == {901, 902, 903}


@pytest.mark.parametrize("reason", ["まだ早い", "#12 が閉じるまで待つ", "#12:"])
def test_7280_直す所を挙げない却下は_今までどおりまだ出さないの止めにする(reason: str) -> None:
    assert release_change.parse_changes(reason) == []
