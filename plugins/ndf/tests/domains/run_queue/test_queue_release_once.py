"""承認が必要なリポジトリの MINOR・MAJOR は、起動の前に問わず、版上げの承認の 1 回だけを人に問う（#7138）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.contracts import result
from ndf.domains.queue import answers, observe, plan, release_end, settle, shape, status
from result_json import last_result

from .test_queue_plan import MAIN, Fake, _close, _quick_rest, _turn_with_wish, answer  # noqa: F401 自動で使う fixture も持ち込む
from .test_queue_release_material import TOLD
from .test_queue_release_run import OPEN, PULL, SPLIT, Releasing

HEAD, MOVED = "a" * 40, "b" * 40
INCLUDED = ["https://github.com/o/r/pull/5"]
BY_PULL = {"version": "12.3.0", "what": "本番へのリリース", "pr": PULL, "head": HEAD, "pulls": INCLUDED}
# 版上げの PR を作らない形は、タグを作るコミットを承認の対象にする
BY_COMMIT = {**BY_PULL, "pr": "", "commit": f"https://github.com/o/r/commit/{HEAD}"}
KNOWN = {
    "user_impact": {"state": "known", **TOLD["user_impact"]},  # type: ignore[dict-item]
    "level_reason": {"state": "known", "text": TOLD["level_reason"]},
    "rollback": {"state": "known", **TOLD["rollback"]},  # type: ignore[dict-item]
}


def _waiting(approval: dict[str, Any]) -> dict[str, Any]:
    return {"state": "waiting", "approval": approval}


def _settle(entry: dict[str, Any], *wishes: str, rules: dict[str, Any] = SPLIT, **over: Any) -> list[str]:
    return settle.settle_answer(Fake([]), MAIN, entry, {"answer": answer(**over), "rules": rules}, [{"text": w} for w in wishes])


def _told(approval: dict[str, Any]) -> dict[str, Any]:
    return {k: approval[k] for k in KNOWN}


@pytest.mark.parametrize("level", ["minor", "major"])
@pytest.mark.parametrize("approval", [BY_PULL, BY_COMMIT])
def test_人への質問は版上げの承認の_1_回だけで_材料を持ち_先頭が変われば取り直す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], approval: dict[str, Any], level: str
) -> None:
    given = answer(release=level, release_material=TOLD)
    yes = answer(release=level, release_answered=True)
    world = Releasing([given, answer(), yes, answer()], [_waiting(approval), _waiting({**approval, "head": MOVED})])
    assert plan.turn(tmp_path, world, [MAIN])["repos"][MAIN]["release_ask"] is None
    assert world.released() == [("release", level)]
    _turn_with_wish(tmp_path, world, "#1 を先に")  # 起動した版上げの結果を読む
    asked = [text for kind, text in world.notices if kind == "approval"]
    assert len(asked) == 1 and "12.3.0" in asked[0] and f"--approve release --head {HEAD}" in asked[0]

    monkeypatch.setattr(status, "stopping_runs", lambda main, entry: 0)
    capsys.readouterr()
    result.emit(status.state_result("queue", tmp_path, None))  # 出力は fixture `_checked_emit` がコントラクトのスキーマと照らす
    (item,) = [i for i in last_result(capsys.readouterr().out)["items"] if i["kind"] == "release"]
    assert (item["name"], item["result"], item["approval"]["pulls"]) == (level, "asking", INCLUDED)
    assert _told(item["approval"]) == KNOWN

    _turn_with_wish(tmp_path, world, "12.3.0 を承認する")
    assert world.released() == [("release", level), ("release", level, "approve")]
    run = _turn_with_wish(tmp_path, world, "#1 を先に")["repos"][MAIN]["release_run"]  # 承認の後にコミットが変わった
    assert (run["state"], run["approval"]["head"], _told(run["approval"])) == ("waiting", MOVED, KNOWN)
    assert len([text for kind, text in world.notices if kind == "approval"]) == 2


@pytest.mark.parametrize("by_command", [True, False])
def test_承認にまだ出さないと回答すれば止まり_出すと回答するまで同じ質問を出さない(by_command: bool) -> None:
    entry = shape.new_entry()
    entry["release_run"] = shape.release_row("minor", shape.WAITING, approval=BY_PULL)
    if by_command:
        message = {"target": answers.RELEASE, "head": HEAD, "approved": False, "reason": "アナウンスの後"}
        assert answers.record_answer(entry, message) is None
    else:
        assert _settle(entry, "12.3.0 はまだ出さない", release_answered=True) == []
    for level in ("patch", "minor", "major"):
        assert _settle(entry, release=level) == []
        assert (entry["release"], entry["release_ask"], entry["release_run"]) == (None, None, None)
    assert entry["release_stop"] is not None
    assert _settle(entry, "12.3.0 で出す", release="minor", release_answered=True) == []
    assert (entry["release"], entry["release_ask"], entry["release_stop"]) == ("minor", None, None)


def test_要望が承認を求めた_MINOR_も_起動の前に重ねて問わない() -> None:
    entry = shape.new_entry()
    assert _settle(entry, "出すときは承認をオーナーに求める", rules=OPEN, release="minor", release_approval=True) == []
    assert (entry["release"], entry["release_ask"]) == ("minor", None)


@pytest.mark.parametrize("state", [shape.RUNNING, shape.BUSY])
def test_版上げが進んでいる間の判断では_次の_MINOR_を重ねて起動しない(state: str) -> None:
    entry = {**shape.new_entry(), "release_run": shape.release_row("minor", state)}
    _settle(entry, release="minor")
    assert (entry["release"], entry["release_ask"]) == (None, None)


@pytest.mark.parametrize(("level", "shared"), [("minor", [MAIN]), ("patch", [])])
def test_MINOR_の承認を待つ間も_ほかのマシンの自動の_PATCH_を待たせる(level: str, shared: list[str]) -> None:
    entry = {**shape.new_entry(), "release_run": shape.release_row(level, shape.WAITING, approval=BY_PULL)}
    world, told = Fake([]), []
    world.share_release_ask = told.append  # type: ignore[method-assign]
    observe.read_release_hold(world, MAIN, entry)
    assert told == shared


@pytest.mark.parametrize("told", [None, {"level": "major", "release_material": TOLD}])
def test_この版上げの材料が無ければ_取れなかったと書く(told: Optional[dict[str, Any]]) -> None:
    world = Releasing([], [_waiting(BY_PULL)])
    entry = {**shape.new_entry(), "release_run": shape.release_row("minor", shape.RUNNING), "release_told": told}
    release_end.observe_release(world, MAIN, entry)
    assert {v["state"] for v in _told(entry["release_run"]["approval"]).values()} == {"unavailable"}
