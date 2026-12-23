"""人が回答したバージョン種別を、そのバージョンが出るまで残し、違う幅で出たら知らせる（#6089）。"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.queue import notices, plan, release_answer, settle, shape, status, trigger
from ndf.domains.release import version_decide
from ndf.domains.run import record

from .test_queue_plan import MAIN, Fake, _turn_with_wish, answer


@pytest.fixture(autouse=True)
def _close(monkeypatch: pytest.MonkeyPatch) -> Any:
    real = plan.limits.value
    monkeypatch.setattr(plan.limits, "value", lambda name, key: 0.05 if name == plan.LIMIT else real(name, key))
    yield
    record.stop_dbos()


RED = {"branch": "main", "commit": "c1", "failed": ["pytest"], "loose": []}
BEFORE = "ndf--v12.2.10"


class Versioned(Fake):
    """今のバージョン `version` を測り、起動した版上げは `results` を順に返して終わる（空なら動き続ける）。"""

    version = BEFORE

    def __init__(self, answers: list[dict[str, Any]], results: Sequence[dict[str, Any]] = ()):
        super().__init__(answers)
        self.results, self.active = list(results), False

    def measure(self, main: str, last: Any) -> trigger.Measured:
        return trigger.Measured("c1", 0, 0, self.version)

    def release_scope(self, main: str) -> dict[str, Any]:
        return {**super().release_scope(main), "since": self.version}

    def release(self, main: str, level: str, approve: bool = False) -> None:
        super().release(main, level, approve)
        self.active = True

    def releasing(self, main: str) -> bool:
        return self.active and not self.results

    def release_result(self, main: str) -> dict[str, Any]:
        self.active = False
        return dict(self.results.pop(0))


def _releases(world: Fake) -> list[Any]:
    return [c[1] for c in world.calls if c[0] == "release"]


@pytest.mark.parametrize("later", [None, "patch", "minor"])
def test_minor_の回答の後に別の要望の判断が入っても_minor_で起動する(tmp_path: Path, later: Optional[str]) -> None:
    world = Versioned([answer(release="minor"), answer(release="minor", release_answered=True), answer(release=later, queue=[3])])
    plan.turn(tmp_path, world, [MAIN])
    world.red = RED  # CI が落ちている間は起動しない（12.2.11 のときと同じ順）
    plan.turn(tmp_path, world)  # 直す Issue を流す
    _turn_with_wish(tmp_path, world, "12.3.0 で出す")
    state = _turn_with_wish(tmp_path, world, "#3 を先に")
    assert _releases(world) == []
    assert state["repos"][MAIN]["release"] == "minor"
    world.red = None
    state = plan.turn(tmp_path, world)
    assert _releases(world) == ["minor"]
    assert state["repos"][MAIN]["release_ask"] is None
    assert status.release_outlook(state, MAIN)["level"] == "minor"  # 起動した後も、出るまでは見込みに残る


def test_起動した版上げが失敗しても回答を残し_判断が出すと決めたら問わずに回答の種別で起動し直す(tmp_path: Path) -> None:
    later = [answer(), answer(release="patch")]
    world = Versioned([answer(release="minor"), answer(release="minor", release_answered=True), *later])
    plan.turn(tmp_path, world, [MAIN])
    _turn_with_wish(tmp_path, world, "12.3.0 で出す")
    world.results = [{"state": "failed", "reason": "CI が通らない"}]
    entry = _turn_with_wish(tmp_path, world, "#3 を先に")["repos"][MAIN]
    assert (_releases(world), entry["release_answer"]) == (["minor"], "minor")  # 判断を待たずに起動し直さない
    entry = _turn_with_wish(tmp_path, world, "#4 を先に")["repos"][MAIN]
    assert (_releases(world), entry["release_ask"]) == (["minor", "minor"], None)


def test_別のマシンの版上げと取り合って失敗しても_PATCH_が出たら判断を待たずに_minor_で起動し直す(tmp_path: Path) -> None:
    world = Versioned([answer(release="minor"), answer(release="minor", release_answered=True)])
    plan.turn(tmp_path, world, [MAIN])
    _turn_with_wish(tmp_path, world, "12.3.0 で出す")
    world.results, world.version = [{"state": "failed", "reason": "版上げのロックを取れない"}], "ndf--v12.2.11"
    plan.turn(tmp_path, world)
    assert _releases(world) == ["minor", "minor"]


def _followed(version: str, run: Optional[str], **entry: Any) -> dict[str, Any]:
    row = None if run is None else shape.release_row("minor", run)
    entry = {**shape.new_entry(), "version": BEFORE, "release_answer": "minor", "release_run": row, **entry}
    state = {**shape.initial(), "repos": {MAIN: entry}}
    release_answer.follow_releases(state, {"repos": {MAIN: {"metrics": trigger.Measured("c", 0, 0, version)._asdict()}}})
    return state


@pytest.mark.parametrize(
    ("version", "run", "expected"),
    [
        (BEFORE, shape.RUNNING, (None, "minor", None)),
        (BEFORE, shape.FAILED, (None, "minor", None)),
        (BEFORE, shape.WAITING, (None, "minor", None)),  # 版上げの PR の承認を待つ間も残す
        (BEFORE, None, (None, None, None)),  # 出すものが無かった
        ("ndf--v12.3.0", None, (None, None, None)),
        ("ndf--v12.2.11", shape.FAILED, ("minor", "minor", "patch の ndf--v12.2.11")),
        ("ndf--v13.0.0", shape.RUNNING, (None, None, "major の ndf--v13.0.0")),
    ],
)
def test_出たバージョンの種別と版上げの状態で回答を終えるか起動し直し_種別が違えば人へ知らせる(
    version: str, run: Optional[str], expected: tuple[Any, ...]
) -> None:
    state = _followed(version, run)
    entry = state["repos"][MAIN]
    assert (entry["release"], entry["release_answer"]) == expected[:2]
    entry["release_run"] = None  # 版上げの状態の知らせは `test_queue_release_run` で確かめる
    world = Fake([])
    notices.notify_people(world, state, None)
    notices.notify_people(world, state, None)  # 同じ知らせは繰り返さない
    assert len(world.notices) == (0 if expected[2] is None else 1)
    assert expected[2] is None or expected[2] in world.notices[0][1]


def test_承認した版上げの続きを起動する前に回答のバージョンが出たら_続きを起動しない() -> None:
    entry = _followed("ndf--v12.3.0", shape.APPROVED, release="minor")["repos"][MAIN]
    assert (entry["release"], entry["release_answer"], entry["release_run"]) == (None, None, None)


def test_起動を待つ間は回答を変えず_まだ出さないの回答で取りやめる() -> None:
    entry = _followed(BEFORE, None, release="minor")["repos"][MAIN]
    assert (entry["release"], entry["release_answer"]) == ("minor", "minor")
    entry["release"] = None  # 起動した後
    settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(release_answered=True)}, [{"text": "まだ出さない"}])
    assert (entry["release"], entry["release_answer"]) == (None, None)


def test_回答の後に_AI_が関係の無い要望を_PATCH_の回答と読み違えても回答を変えず_人が種別を挙げれば変わる() -> None:
    entry = _followed(BEFORE, None, release="minor")["repos"][MAIN]
    judged = {"answer": answer(release="patch", release_answered=True)}
    settle.settle_answer(Fake([]), MAIN, entry, judged, [{"text": "#3 を先に"}])
    assert (entry["release"], entry["release_answer"]) == ("minor", "minor")
    settle.settle_answer(Fake([]), MAIN, entry, judged, [{"text": "patch で出す"}])
    assert (entry["release"], entry["release_answer"]) == ("patch", "patch")


def test_版上げの_PR_にまだ出さないと回答したら_前の回答も終える() -> None:
    entry = _followed(BEFORE, shape.WAITING)["repos"][MAIN]
    entry["release_run"]["approval"] = {"version": "12.3.0", "pr": "https://github.com/o/r/pull/19"}
    settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(release_answered=True)}, [{"text": "#19 はまだ出さない"}])
    assert (entry["release_run"], entry["release_answer"]) == (None, None)


def test_まだ出さないと回答した後は_人が出すと回答するまで起動しない(tmp_path: Path) -> None:
    later = [answer(release_answered=True), answer(queue=[3]), answer(release="patch"), answer(release="patch", release_answered=True)]
    world = Versioned([answer(release="minor"), answer(release="minor", release_answered=True), *later])
    plan.turn(tmp_path, world, [MAIN])
    world.red = RED  # 回答した minor を起動せずに残す
    plan.turn(tmp_path, world)
    assert _turn_with_wish(tmp_path, world, "12.3.0 で出す")["repos"][MAIN]["release"] == "minor"
    _turn_with_wish(tmp_path, world, "まだ出さない")
    world.red = None
    _turn_with_wish(tmp_path, world, "#3 を先に")
    _turn_with_wish(tmp_path, world, "#4 も流す")  # 判断の AI が patch と決めても、人の止めが残る
    assert _releases(world) == []
    _turn_with_wish(tmp_path, world, "patch で出す")
    assert _releases(world) == ["patch"]


@pytest.mark.parametrize(
    ("before", "after", "level"),
    [
        ("v1.2.3", "v1.2.4", "patch"),
        ("ndf--v1.2.3", "ndf--v1.3.0", "minor"),
        ("1.2.3", "2.0.0", "major"),
        ("1.2.3", "1.2.3", None),
        ("0a1b2c", "v1.0.0", None),
        ("v2026.01.05", "v2026.01.06", None),
        ("v2026.12.23-1130", "v2026.12.23-1405", None),
        ("v2026.09.05-0930", "v2026.09.05-1405", None),
        ("v1.2.3", "v2026.12.23-1130", None),
        ("v2026.12.23-1130", "v3000.0.0", None),
    ],
)
def test_2_つのタグから上がった幅を読む(before: str, after: str, level: Optional[str]) -> None:
    assert version_decide.level_between(before, after) == level
