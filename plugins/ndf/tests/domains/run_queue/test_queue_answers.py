"""`ndf supervisor` の承認の回答: 対象と先頭のコミットを持つ決まった形で受け、判断の AI を通さずに記録してすぐに `ndf run` へ渡す。
承認を問うのは、PR の今の先頭が材料の先頭と同じで、必須のチェックが通り、衝突が無いときだけ（#6399）。"""

from __future__ import annotations

import json
from collections.abc import Iterator
import subprocess
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from ndf.core import places
from ndf.domains.queue import answers, observe, plan, settle, shape, starts, wish_runs
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import world as world_mod
from ndf.domains.queue.notices import notify_people
from ndf.domains.run import record
from ndf.domains.run.answered import ANSWERED_BY

from .test_queue_plan import MAIN, MATERIAL, WAITING, Fake, answer

HEAD = "0123456789abcdef0123456789abcdef01234567"
PULL = "https://github.com/o/r/pull/9"


class Ready(Fake):
    """承認の材料に 40 文字の先頭を持つ偽の外の口。"""

    def approval(self, main: str, number: int) -> dict[str, Any]:
        return {**MATERIAL, "head": HEAD}


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    main = tmp_path / "main"
    main.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=main, check=True)
    monkeypatch.chdir(main)
    stop = record.stop_dbos
    monkeypatch.setattr(queue_cli.record, "stop_dbos", lambda: None)  # 同じプロセスで回している計画の DB を閉じない
    yield main
    stop()


def _last(capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def _resting_on_approval(repo: Path, world: Fake, capsys: pytest.CaptureFixture[str]) -> tuple[threading.Thread, list[dict[str, Any]]]:
    """#1 を流し、承認を待つ所で休む周を背景で回す。"""
    folder = places.prepare("ndf-queue", repo)
    done: list[dict[str, Any]] = []
    with capsys.disabled():  # DBOS のログの出力先が、テストの後に閉じる capsys のストリームを掴まない
        plan.turn(folder, world, [str(repo)])
        world.states[1] = WAITING
        world.calls.clear()
        resting = threading.Thread(target=lambda: done.append(plan.turn(folder, world)), daemon=True)
        resting.start()
        end = time.monotonic() + 30
        while not ((found := plan.last_cycle(folder)) and found.data and found.data["repos"][str(repo)]["approvals"]):
            assert time.monotonic() < end
            time.sleep(0.05)
    return resting, done


@pytest.mark.parametrize(
    ("argv", "launched", "by"),
    [
        (["--approve", "#1", "--head", HEAD[:7]], ("answer", 1, True, None), None),
        (["--approve", "#1", "--head", HEAD[:7], "--by", "山田"], ("answer", 1, True, None), "山田"),
        (["--reject", "1", "--head", HEAD, "--reason", "文言を直す"], ("answer", 1, False, "文言を直す"), None),
        (["--reject", "1", "--head", HEAD, "--reason", "文言を直す", "--by", "山田"], ("answer", 1, False, "文言を直す"), "山田"),
    ],
)
def test_先頭の違う回答は承認にせず理由を返し_合う回答は判断を通さずにすぐ_ndf_run_へ渡す(
    repo: Path, capsys: pytest.CaptureFixture[str], argv: list[str], launched: tuple[Any, ...], by: Optional[str]
) -> None:
    world = Ready([answer(queue=[1])], concurrency=1)
    resting, done = _resting_on_approval(repo, world, capsys)
    wrong = [*argv[:3], "fedcba9876", *argv[4:]]
    assert queue_cli.main(wrong) != 0
    refused = _last(capsys)
    assert refused["status"] != "ok"
    assert f"回答した先頭 fedcba9876 は今の先頭 {HEAD[:12]} と違う" in refused["cause"]["detail"]
    assert world.calls == []  # 送らないので、承認にも判断にもならない
    assert queue_cli.main(argv) == 0
    sent = _last(capsys)
    shown = f"回答した人: {by or '名前なし'}"
    assert sent["status"] == "ok" and shown in sent["summary"]
    resting.join(60)
    assert world.calls == [launched]  # 判断の AI を呼ばずに、休みを終えてすぐに起動する
    assert world.answerers == [by]  # 名前を ndf run へ渡す（#8248）
    (told,) = [e["reason"] for e in done[0]["events"] if "reply" in e and e["reply"]["refused"] is None]
    assert shown in told  # 窓口の会話への報告
    entry = done[0]["repos"][str(repo)]
    assert (entry["approvals"], entry["answers"], entry["running"]) == ([], [], [1])


def test_承認を待っていない対象と_GitHub_の上で待つ対象への回答は受けない() -> None:
    entry = {**shape.new_entry(), "approvals": [{"issue": 1, "step": "approve_merge", "question": "q", "approval": {"head": HEAD}}]}
    assert answers.answer_refusal(entry, 2, HEAD) == "#2 は承認を待っていない"
    assert answers.answer_refusal(entry, answers.RELEASE, HEAD) == "版上げの PR は承認を待っていない"
    assert answers.answer_refusal(entry, 1, HEAD[:6]) is not None  # 短すぎる先頭は同じとみなさない
    assert answers.answer_refusal(entry, 1, HEAD[:7]) is None
    entry["approvals"][0]["approval"]["on_github"] = {"how": "GitHub の上のマージを待つ"}
    assert "GitHub の上の承認かマージを待つ" in str(answers.answer_refusal(entry, 1, HEAD))


def _notified(world: Fake, entry: dict[str, Any]) -> list[tuple[str, str]]:
    world.notices.clear()
    notify_people(world, {**shape.initial(), "repos": {MAIN: entry}}, None)  # type: ignore[arg-type]
    return list(world.notices)


def test_PR_の先頭_CI_衝突が揃うまで承認を問わず知らせず_揃った周に回答のコマンドを添えて問う() -> None:
    world, entry = Ready([]), {**shape.new_entry(), "running": [1]}
    world.states[1] = WAITING
    world.unready = "PR の必須のチェックが通っていない（pending）"
    observe.observe_repo(world, MAIN, entry, None)  # type: ignore[arg-type]
    (row,) = entry["approvals"]
    assert row[answers.HELD] == world.unready and "--approve" not in row["question"]
    assert _notified(world, entry) == []
    assert "まだ承認を問うていない" in str(answers.answer_refusal(entry, 1, HEAD))
    world.unready = None
    observe.observe_repo(world, MAIN, entry, None)  # type: ignore[arg-type]
    (row,) = entry["approvals"]
    assert row[answers.HELD] is None and f"--approve 1 --head {HEAD}" in row["question"]
    assert [kind for kind, _text in _notified(world, entry)] == ["approval"]
    assert answers.answer_refusal(entry, 1, HEAD) is None


MOVED = f"PR の今の先頭 {'f' * 12} は材料の先頭 {HEAD[:12]} と違う"


def _starts(entry: dict[str, Any], limit: int) -> list[tuple[str, int, str]]:
    return starts.plan_starts({**shape.initial(), "repos": {MAIN: entry}, "concurrency": limit}, Fake([]), False)


def _look(world: Fake, entry: dict[str, Any]) -> None:
    observe.observe_repo(world, MAIN, entry, None)  # type: ignore[arg-type]


def test_先頭の違いで保留の_Issue_は回答なしで流し直し_スロットが空くまで残り_同じ先頭では繰り返さない() -> None:
    world, entry = Ready([]), {**shape.new_entry(), "running": [1]}
    world.states[1] = WAITING
    world.unready, world.moved = MOVED, "f" * 40
    _look(world, entry)
    assert (entry["approvals"], entry["answers"], entry["running"], entry["again"]) == ([], [], [1], [1])
    assert _starts(entry, 0) == []
    _look(world, entry)  # スロットが空かないまま次の周になっても、流し直しは消えない
    assert _starts(entry, 1) == [(MAIN, 1, starts.AGAIN)]  # 承認（APPROVE）ではない
    starts.settle_start({"repos": {MAIN: entry}}, MAIN, 1, starts.AGAIN, None)
    _look(world, entry)  # 流し直しても材料が合わなければ、理由を出したまま保留に戻す
    assert ([a[answers.HELD] for a in entry["approvals"]], entry["running"], entry["again"]) == ([MOVED], [], [])
    _look(world, entry)
    assert entry["again"] == []
    world.moved = "e" * 40  # PR がさらに進めば、もう一度流し直す
    _look(world, entry)
    assert entry["again"] == [1]
    starts.settle_start({"repos": {MAIN: entry}}, MAIN, 1, starts.AGAIN, None)
    world.unready = world.moved = None  # 新しい先頭の材料ができた
    _look(world, entry)
    assert "--approve 1" in entry["approvals"][0]["question"] and entry["answers"] == []


@pytest.mark.parametrize("held", [None, "PR の必須のチェックが通っていない（pending）"])
def test_先頭が同じままの承認待ちは流し直さず_流すと頼まれても承認待ちが理由と分かる文で断る(held: Optional[str]) -> None:
    world, entry = Ready([]), {**shape.new_entry(), "running": [1]}
    world.states[1], world.unready = WAITING, held
    _look(world, entry)
    wishes = [{"text": "#1 を続けて流す", "at": "t"}]
    errors = settle.settle_answer(world, MAIN, entry, {"answer": answer(queue=[1])}, wishes)  # type: ignore[arg-type]
    assert (entry["queue"], entry["running"], entry["again"]) == ([], [], [])
    (row,) = wish_runs.outcomes(entry, wishes, errors, queued=[1])
    assert row["result"] == wish_runs.REFUSED
    assert "承認を待っている" in row["reasons"][0] and (held or "--approve 1") in row["reasons"][0]


def test_PR_の先頭を読めない周は_保留のまま残す() -> None:
    class Broken(Ready):
        def moved_head(self, main: str, material: Any) -> Optional[str]:
            raise RuntimeError("HTTP 502")

    world, entry = Broken([]), {**shape.new_entry(), "running": [1]}
    world.states[1], world.unready = WAITING, "PR の先頭・CI・衝突を読めない"
    _look(world, entry)
    assert ([a["issue"] for a in entry["approvals"]], entry["again"]) == ([1], [])


def _release_waiting(held: Optional[str] = None) -> dict[str, Any]:
    approval = {"pr": PULL, "head": HEAD, "version": "12.3.0"}
    run = shape.release_row("minor", shape.WAITING, "q", approval=approval, **{answers.HELD: held})
    return {**shape.new_entry(), shape.RELEASE_RUN: run}


def test_版上げの_PR_の承認は同じ幅の続きを起動させ_却下はまだ出さないの止めにし_違う先頭では変えない() -> None:
    entry = _release_waiting()
    message = {"kind": answers.ANSWER, "repo": MAIN, "target": answers.RELEASE, "head": "fedcba9", "approved": True, "reason": None}
    assert answers.record_answer(entry, message) is not None
    assert entry == _release_waiting()
    assert answers.record_answer(entry, {**message, "head": HEAD}) is None
    assert starts.plan_starts({**shape.initial(), "repos": {MAIN: entry}, "concurrency": 1}, Fake([]), False) == [
        (MAIN, 0, starts.APPROVE_RELEASE)
    ]
    entry = _release_waiting()
    assert answers.record_answer(entry, {**message, "head": HEAD, "approved": False, "reason": "まだ早い"}) is None
    assert (entry[shape.RELEASE_RUN], entry[shape.RELEASE_STOP]) == (None, {"until": None, "evidence": "まだ早い", ANSWERED_BY: None})
    held = _release_waiting("PR がマージ先と衝突している")
    assert "まだ承認を問うていない" in str(answers.record_answer(held, {**message, "head": HEAD}))


class PullHub:
    """PR 1 本と、その先頭のチェックの実行を持つ偽の GitHub。"""

    state = "open"

    def __init__(self, head: str, mergeable: Optional[bool], conclusion: Optional[str]) -> None:
        self.head, self.mergeable, self.conclusion = head, mergeable, conclusion

    def pull(self, number: int) -> Any:
        assert number == 9
        return SimpleNamespace(head_sha=self.head, state=self.state, mergeable=self.mergeable, base_ref="main")

    def branch_rules(self, branch: str) -> list[dict[str, Any]]:
        return [{"type": "required_status_checks", "parameters": {"required_status_checks": [{"context": "test"}]}}]

    def check_runs(self, sha: str) -> list[dict[str, Any]]:
        done = self.conclusion is not None
        status, at = ("completed", "2026-12-18T00:00:00Z") if done else ("in_progress", "")
        row = {"name": "test", "status": status, "conclusion": self.conclusion or "", "completed_at": at}
        return [{**row, "started_at": "2026-12-18T00:00:00Z", "id": 1}]


@pytest.mark.parametrize(
    ("hub", "expected"),
    [
        (PullHub(HEAD, True, "success"), None),
        (PullHub("f" * 40, True, "success"), f"PR の今の先頭 {'f' * 12} は材料の先頭 {HEAD[:12]} と違う"),
        (PullHub(HEAD, False, "success"), "PR がマージ先と衝突している"),
        (PullHub(HEAD, True, None), "PR の必須のチェックが通っていない（pending）"),
        (PullHub(HEAD, True, "failure"), "PR の必須のチェックが通っていない（check_failed）"),
    ],
)
def test_承認を問えるのは_PR_の今の先頭が材料と同じで必須のチェックが通り衝突が無いときだけ(
    monkeypatch: pytest.MonkeyPatch, hub: PullHub, expected: Optional[str]
) -> None:
    world = world_mod.World(1)
    monkeypatch.setattr(world, "_hub", lambda main: hub)
    assert world.approval_unready(MAIN, {"pulls": [PULL], "head": HEAD}) == expected
    assert world.approval_unready(MAIN, {"pr": PULL, "head": HEAD}) == expected  # 版上げの PR の材料


def test_進んだ先頭を返すのは_開いた_PR_の先頭が材料と違うときだけ(monkeypatch: pytest.MonkeyPatch) -> None:
    world, material = world_mod.World(1), {"pulls": [PULL], "head": HEAD}
    hub = PullHub("f" * 40, False, None)
    monkeypatch.setattr(world, "_hub", lambda main: hub)
    assert world.moved_head(MAIN, material) == "f" * 40
    assert world.moved_head(MAIN, {}) is None
    hub.state = "closed"
    assert world.moved_head(MAIN, material) is None
    hub.state, hub.head = "open", HEAD
    assert world.moved_head(MAIN, material) is None


@pytest.mark.parametrize("approved", [True, False])
def test_8248_版上げへの回答も名前を計画に残し_判断の_AI_の材料には名前を入れない(approved: bool) -> None:
    entry = {**shape.new_entry(), "release_run": shape.release_row("minor", shape.WAITING, approval={"head": HEAD})}
    message = {"target": answers.RELEASE, "head": HEAD, "approved": approved, "reason": None if approved else "まだ出さない", "by": "山田"}
    assert answers.record_answer(entry, message) is None
    row = entry["release_run" if approved else "release_stop"]
    assert row[ANSWERED_BY] == "山田"
    if approved:  # 一時的な失敗で流し直しても、承認と一緒に名前を引き継ぐ
        answers.release_again(entry, {**row, "state": shape.RUNNING})
        assert starts.answered_by(entry, 0, starts.APPROVE_RELEASE) == "山田"
    entry["answers"] = [{"issue": 1, "approved": True, "reason": None, ANSWERED_BY: "山田"}]
    assert "山田" not in json.dumps(shape.without_names(entry), ensure_ascii=False)
    assert "山田" in json.dumps(entry, ensure_ascii=False)  # 計画の側は変えない


def test_8248_by_だけを渡した_ndf_supervisor_は断る(repo: Path) -> None:
    with pytest.raises(SystemExit):
        queue_cli.main(["--by", "山田"])
