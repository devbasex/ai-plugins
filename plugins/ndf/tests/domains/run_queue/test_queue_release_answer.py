"""人が回答したバージョン種別を、そのバージョンが出るまで残し、違う幅で出たら知らせる（#6089）。"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.contracts import causes
from ndf.domains.queue import notices, plan, release_answer, settle, shape, status, trigger
from ndf.domains.queue import world as world_mod
from ndf.domains.release import version_decide
from ndf.domains.run import record

from .test_queue_plan import MAIN, Fake, _turn_with_wish, answer


@pytest.fixture(autouse=True)
def _close(monkeypatch: pytest.MonkeyPatch) -> Any:
    real = plan.limits.value
    monkeypatch.setattr(plan.limits, "value", lambda name, key: 0.05 if name == plan.LIMIT else real(name, key))
    yield
    record.stop_dbos()


class Versioned(Fake):
    """今のバージョンと、起動した `ndf run --release` の結果を順に返す（最後の値を繰り返す）。"""

    versions = ["ndf--v12.2.10"]
    outcomes = [release_answer.RUNNING]

    def measure(self, main: str, last: Any) -> trigger.Measured:
        return trigger.Measured("c1", 0, 0, self.versions.pop(0) if len(self.versions) > 1 else self.versions[0])

    def release_outcome(self, main: str) -> str:
        return self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]


def _releases(world: Fake) -> list[Any]:
    return [c[1] for c in world.calls if c[0] == "release"]


@pytest.mark.parametrize("later", [None, "patch", "minor"])
def test_minor_の回答の後に別の要望の判断が入っても_minor_で起動する(tmp_path: Path, later: Optional[str]) -> None:
    red = {"branch": "main", "commit": "c1", "failed": ["pytest"], "loose": []}
    world = Versioned([answer(release="minor"), answer(release="minor", release_answered=True), answer(release=later, queue=[3])])
    plan.turn(tmp_path, world, [MAIN])
    world.red = red  # CI が落ちている間は起動しない（12.2.11 のときと同じ順）
    plan.turn(tmp_path, world)  # 直す Issue を流す
    _turn_with_wish(tmp_path, world, "minor で出す")
    state = _turn_with_wish(tmp_path, world, "#3 を先に")
    assert _releases(world) == []
    assert state["repos"][MAIN]["release"] == "minor"
    world.red = None
    state = plan.turn(tmp_path, world)
    assert _releases(world) == ["minor"]
    assert state["repos"][MAIN]["release_ask"] is None
    assert status.release_outlook(state, MAIN)["level"] == "minor"  # 起動した後も、出るまでは見込みに残る


def test_起動した版上げが失敗したら判断を待たずに回答の幅で起動し直す(tmp_path: Path) -> None:
    world = Versioned([answer(release="minor"), answer(release="minor", release_answered=True)])
    plan.turn(tmp_path, world, [MAIN])
    _turn_with_wish(tmp_path, world, "minor で出す")
    assert _releases(world) == ["minor"]
    world.outcomes = [release_answer.FAILED]
    plan.turn(tmp_path, world)
    assert _releases(world) == ["minor", "minor"]


def _followed(version: str, outcome: str, **entry: Any) -> dict[str, Any]:
    state = {**shape.initial(), "repos": {MAIN: {**shape.new_entry(), "version": "ndf--v12.2.10", "release_answer": "minor", **entry}}}
    metrics = trigger.Measured("c", 0, 0, version)._asdict()
    release_answer.follow_releases(state, {"repos": {MAIN: {"metrics": metrics, release_answer.OUTCOME: outcome}}})
    return state


@pytest.mark.parametrize(
    ("version", "outcome", "expected"),
    [
        ("ndf--v12.2.10", release_answer.RUNNING, (None, "minor", None)),
        ("ndf--v12.2.10", release_answer.FAILED, ("minor", "minor", None)),
        ("ndf--v12.2.10", release_answer.ENDED, (None, None, None)),  # 出すものが無かった
        ("ndf--v12.3.0", release_answer.RUNNING, (None, None, None)),
        ("ndf--v12.2.11", release_answer.FAILED, ("minor", "minor", "patch の ndf--v12.2.11")),
        ("ndf--v13.0.0", release_answer.FAILED, (None, None, "major の ndf--v13.0.0")),
    ],
)
def test_出たバージョンの幅と起動の結果で回答を終えるか起動し直し_幅が違えば人へ知らせる(
    version: str, outcome: str, expected: tuple[Any, ...]
) -> None:
    state = _followed(version, outcome)
    entry = state["repos"][MAIN]
    assert (entry["release"], entry["release_answer"]) == expected[:2]
    world = Fake([])
    notices.notify_people(world, state, None)
    notices.notify_people(world, state, None)  # 同じ知らせは繰り返さない
    assert len(world.notices) == (0 if expected[2] is None else 1)
    assert expected[2] is None or expected[2] in world.notices[0][1]


def test_起動を待つ間は前の版上げの結果で回答を変えず_まだ出さないの回答で取りやめる() -> None:
    entry = _followed("ndf--v12.2.10", release_answer.ENDED, release="minor")["repos"][MAIN]
    assert (entry["release"], entry["release_answer"]) == ("minor", "minor")
    entry["release"] = None  # 起動した後
    settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(release_answered=True)}, [{"text": "まだ出さない"}])
    assert (entry["release"], entry["release_answer"]) == (None, None)


def test_まだ出さないと回答した後は_判断が出すと決めるまで起動しない(tmp_path: Path) -> None:
    later = [answer(release_answered=True), answer(queue=[3]), answer(release="patch")]
    world = Versioned([answer(release="minor"), answer(release="minor", release_answered=True), *later])
    plan.turn(tmp_path, world, [MAIN])
    world.red = {"branch": "main", "commit": "c1", "failed": ["pytest"], "loose": []}  # 回答した minor を起動せずに残す
    plan.turn(tmp_path, world)
    assert _turn_with_wish(tmp_path, world, "minor で出す")["repos"][MAIN]["release"] == "minor"
    _turn_with_wish(tmp_path, world, "まだ出さない")
    world.red = None
    _turn_with_wish(tmp_path, world, "#3 を先に")
    assert _releases(world) == []
    _turn_with_wish(tmp_path, world, "#4 も流す")  # 判断が出すと決めた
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
    ],
)
def test_2_つのタグから上がった幅を読む(before: str, after: str, level: Optional[str]) -> None:
    assert version_decide.level_between(before, after) == level


@pytest.mark.parametrize(
    ("code", "expected"),
    [(0, release_answer.ENDED), (1, release_answer.FAILED), (causes.exit_code("incomplete"), release_answer.ENDED)],
)
def test_起動した版上げの結果を終了コードから読み_承認待ちは失敗としない(code: int, expected: str) -> None:
    world = world_mod.World(1)
    assert world.release_outcome(MAIN) == release_answer.ENDED  # 起動していない
    proc = subprocess.Popen([sys.executable, "-c", f"raise SystemExit({code})"])
    proc.wait()
    world._procs[(MAIN, world_mod.RELEASE)] = proc
    assert world.release_outcome(MAIN) == expected
