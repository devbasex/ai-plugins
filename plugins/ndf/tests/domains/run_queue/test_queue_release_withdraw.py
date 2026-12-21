"""新しいバージョンが出たら MINOR・MAJOR の質問を取り下げ、質問の間は同じ範囲を自動の PATCH で出さない（#6874）。"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.queue import observe, plan, release_answer, settle, settle_release, shape, starts, status, trigger, wish_runs
from ndf.domains.run import lock
from ndf.domains.queue.world import World

from .test_queue_plan import MAIN, Fake, _close, _quick_rest, _turn_with_wish, answer  # noqa: F401 自動で使う fixture も持ち込む
from .test_queue_release_answer import Versioned, _releases

OLD, NEW = "ndf--v12.2.10", "ndf--v12.2.11"
ANSWERED = {"release": "minor", "release_answered": True}


def _settle(world: Fake, entry: dict[str, Any], *wishes: dict[str, Any], **over: Any) -> list[str]:
    return settle.settle_answer(world, MAIN, entry, {"answer": answer(**over)}, list(wishes))


def _asked(world: Optional[Fake] = None) -> dict[str, Any]:
    entry = {**shape.new_entry(), "version": OLD}
    assert _settle(world or Versioned([]), entry, release="minor") == []
    assert entry["release_ask"]["since"] == OLD
    return entry


def _look(entry: dict[str, Any], version: Optional[str]) -> dict[str, Any]:
    """`version` を測ったサイクルの後の計画（None なら測れない回）。"""
    state = {**shape.initial(), "repos": {MAIN: entry}}
    metrics = None if version is None else trigger.Measured("c", 0, 0, version)._asdict()
    release_answer.withdraw_asks(state, {"repos": {MAIN: {"metrics": metrics}}})
    return entry


def test_質問の間に新しいバージョンが出たら_判断を待たずに質問と承認待ちの行が消える(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(status, "stopping_runs", lambda main, entry: 0)
    monkeypatch.setattr(trigger, "judge_due", lambda last, at, gap: last is None)  # 次の判断はまだ間隔の内
    world = Versioned([answer(release="minor")])

    def asking() -> list[str]:
        return [i["reason"] for i in status.state_result("queue", tmp_path, None)["items"] if i["result"] == "asking"]

    plan.turn(tmp_path, world, [MAIN])
    assert len(asking()) == 1 and "12.3.0" in asking()[0]
    world.version = NEW
    published: list[Any] = []
    real = plan._publish

    def publish(state: Any) -> None:
        real(state)
        published.append(state["repos"][MAIN]["release_ask"])
        if published[-1] is None:
            raise KeyboardInterrupt  # 取り下げた計画を公開した所で周を止める

    monkeypatch.setattr(plan, "_publish", publish)
    with pytest.raises(BaseException):
        plan.turn(tmp_path, world)
    assert published[-1] is None
    assert [c[0] for c in world.calls].count("judge") == 1
    assert asking() == []


@pytest.mark.parametrize("version", [OLD, None])
def test_同じバージョンか測れない回では質問を残す(version: Optional[str]) -> None:
    entry = _asked()
    ask = entry["release_ask"]
    assert _look(entry, version)["release_ask"] == ask
    assert entry["unjudged"] == [] and entry["release_withdrawn"] is None


def test_前のバージョンを読めなかった質問は_計画のバージョンと比べて取り下げる() -> None:
    entry = _asked()
    entry["release_ask"]["since"] = None
    assert _look(entry, OLD)["release_ask"] is not None
    assert _look(entry, NEW)["release_ask"] is None


@pytest.mark.parametrize(("later", "asked"), [("minor", True), ("patch", False), (None, False)])
def test_取り下げの後_残った変更に_MINOR_が必要なときだけ新しい材料でもう一度質問して知らせる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, later: Optional[str], asked: bool
) -> None:
    monkeypatch.setattr(trigger, "judge_due", lambda last, at, gap: True)
    world = Versioned([answer(release="minor"), answer(release=later)])
    plan.turn(tmp_path, world, [MAIN])
    world.version = NEW
    ask = plan.turn(tmp_path, world)["repos"][MAIN]["release_ask"]  # 取り下げの出来事だけで、次の判断が回る
    assert [c for c in world.calls if c[0] == "judge"][-1][1] and "取り下げた" in [c for c in world.calls if c[0] == "judge"][-1][1][0]
    assert (ask is not None) == asked
    assert not asked or (ask["since"] == NEW and NEW in ask["question"])
    assert len([text for kind, text in world.notices if kind == "approval"]) == (2 if asked else 1)


@pytest.mark.parametrize("level", ["minor", "patch"])
def test_取り下げた質問のバージョンを挙げた回答では版上げを始めず_要望を断って理由を返す(level: str) -> None:
    world, entry = Versioned([]), _asked()
    _look(entry, NEW)
    wish = {"text": "12.3.0 で出す", "at": "2026-12-21T18:09:00+00:00"}
    errors = _settle(world, entry, wish, **{**ANSWERED, "release": level})
    assert entry["release_answer"] is None and starts._release_start(entry) is None
    assert "12.3.0 の版上げの質問は取り下げた" in errors[0] and NEW in errors[0]
    (row,) = wish_runs.outcomes(entry, [wish], errors)
    assert (row["result"], row["reasons"]) == (wish_runs.REFUSED, errors)


def test_もう一度の質問には_その後に送った同じバージョンの回答だけを受け取る(monkeypatch: pytest.MonkeyPatch) -> None:
    world, entry = Versioned([]), _asked()
    _look(entry, NEW)
    monkeypatch.setattr(settle_release.record, "now", lambda: "2026-12-21T18:30:00+00:00")
    _settle(world, entry, release="minor")
    before = {"text": "12.3.0 で出す", "at": "2026-12-21T18:29:59+00:00"}
    assert "取り下げた" in _settle(world, entry, before, **ANSWERED)[0]
    assert entry["release"] is None and entry["release_ask"] is not None
    after = {"text": "12.3.0 で出す", "at": "2026-12-21T18:31:00+00:00"}
    assert _settle(world, entry, after, **ANSWERED) == []
    assert (entry["release"], entry["release_ask"], entry["release_withdrawn"]) == ("minor", None, None)


def test_質問の間は_判断が_PATCH_と決めても出さずに質問を残し_人が_PATCH_で出すと回答すれば出す(tmp_path: Path) -> None:
    world = Versioned([answer(release="minor"), answer(release="patch"), answer(release="patch", release_answered=True)])
    ask = plan.turn(tmp_path, world, [MAIN])["repos"][MAIN]["release_ask"]
    entry = _turn_with_wish(tmp_path, world, "#3 を先に")["repos"][MAIN]
    assert (entry["release_ask"], entry["release"], _releases(world)) == (ask, None, [])
    _turn_with_wish(tmp_path, world, "12.2.1 で出す")
    assert _releases(world) == ["patch"]


def test_バージョンを読めなかった質問は_PATCH_と決めた判断でも材料をそのままに作り直す(monkeypatch: pytest.MonkeyPatch) -> None:
    world = Versioned([])
    entry = shape.new_entry()
    monkeypatch.setattr(world, "next_versions", lambda main: 1 / 0)
    _settle(world, entry, release="minor", evidence="機能を足した")
    monkeypatch.undo()
    assert _settle(world, entry, release="patch", evidence="直し") == []
    ask = entry["release_ask"]
    assert (entry["release"], ask["level"], ask["evidence"]) == (None, "minor", "機能を足した")
    assert "12.3.0" in ask["question"]


def test_質問の前から待っていた自動の版上げは_質問の間は起動せず_取り下げたら捨てる() -> None:
    entry = {**_asked(), "release": "patch"}  # ロックが外れるのを待っていたか、一時的な失敗で流し直す PATCH
    assert starts._release_start(entry) is None
    entry["release_run"] = shape.release_row("patch", shape.BUSY)
    _look(entry, NEW)
    assert (entry["release"], entry["release_run"], starts._release_start(entry)) == (None, None, None)


def test_問うていることを周ごとにほかのマシンへ知らせる() -> None:
    world = Versioned([])
    entry, shared = _asked(world), []
    world.share_release_ask = shared.append
    observe.read_release_hold(world, MAIN, entry)
    assert shared == [MAIN]


def test_別のマシンが問うている間は自動の_PATCH_を待たせ_質問が終わると出す(tmp_path: Path) -> None:
    world = Versioned([answer(release="patch")])
    world.release_asked_by = lambda main: "b"
    state = plan.turn(tmp_path, world, [MAIN])
    assert _releases(world) == []
    (held,) = status.release_outlook(state, MAIN)["held"]
    assert "他のマシン b" in held
    world.release_asked_by = lambda main: None
    plan.turn(tmp_path, world)
    assert _releases(world) == ["patch"]


@pytest.mark.parametrize("over", [{"release_answer": "patch"}, {"release_run": shape.release_row("patch", shape.APPROVED)}])
def test_人が出すと決めた_PATCH_は_別のマシンが問うていても待たせない(over: dict[str, Any]) -> None:
    world, entry = Versioned([]), {**shape.new_entry(), "release": "patch", **over}
    world.release_asked_by = lambda main: "b"
    observe.read_release_hold(world, MAIN, entry)
    assert entry["release_held"] is None


def test_問うていることはロックで伝わり_自分の質問では待たず_期限で外れる(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    origin, a, b = (tmp_path / n for n in ("origin.git", "a", "b"))
    who = ("-c", "user.name=t", "-c", "user.email=t@example.com")
    for args in (
        ("init", "-q", "--bare", "-b", "main", str(origin)),
        ("clone", "-q", str(origin), str(a)),
        ("-C", str(a), *who, "commit", "-q", "--allow-empty", "-m", "始め"),
        ("-C", str(a), "push", "-q", "origin", "HEAD:main"),
        ("clone", "-q", str(origin), str(b)),
    ):
        subprocess.run(["git", *args], check=True, capture_output=True)

    def asked_by(name: str, repo: Path) -> Optional[str]:
        monkeypatch.setenv(lock.MACHINE_ENV, name)
        return World(1).release_asked_by(str(repo))

    assert asked_by("b", b) is None
    monkeypatch.setenv(lock.MACHINE_ENV, "a")
    World(1).share_release_ask(str(a))
    World(1).share_release_ask(str(a))  # 次の周で延ばす
    assert (asked_by("a", a), asked_by("b", b)) == (None, "a")
    assert not lock.release_busy(b)  # 版上げのロックとは混ざらない
    real = lock._utc_now
    monkeypatch.setattr(lock, "_utc_now", lambda: real() + lock.timedelta(days=1))
    assert asked_by("b", b) is None
