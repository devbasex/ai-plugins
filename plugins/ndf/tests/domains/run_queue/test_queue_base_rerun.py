"""`ndf supervisor` のデフォルトブランチの CI の見張り: ジョブの準備だけで落ちたら、AI を起動せずに上限の回数まで落ちたジョブを流し直す（#6660）。
外の口は `test_queue_plan` の偽物と、GitHub の REST を返す偽物を使う。"""

from __future__ import annotations

from typing import Any, Optional

from ndf.contracts import limits
from ndf.domains.queue import base_guard, base_rerun, shape
from ndf.domains.queue.shape import RERUNS
from ndf.domains.run.ci_rerun import LIMIT

from .test_queue_plan import MAIN, Fake

RED = {"branch": "develop", "commit": "c9", "failed": ["check"], "loose": []}
SETUP_FAILED = [{"name": "Set up job", "conclusion": "success"}, {"name": "Initialize containers", "conclusion": "failure"}]
TEST_FAILED = [{"name": "Set up job", "conclusion": "success"}, {"name": "pytest", "conclusion": "failure"}]


class Hub:
    """GitHub の REST の偽物。コミットの落ちたチェック `check`（実行 77）と、そのジョブのステップ `steps` を返す。"""

    repo = "o/r"

    def __init__(self, steps: list[dict[str, Any]], status: str = "completed") -> None:
        self.steps, self.status, self.posted = steps, status, []

    def check_runs(self, sha: str) -> list[dict[str, Any]]:
        ended = {"status": "completed", "conclusion": "failure", "started_at": "t1", "completed_at": "t2"}
        return [{"id": 5, "name": "check", "check_suite": {"id": 77}, **ended}]

    def job(self, job_id: int) -> dict[str, Any]:
        return {"id": job_id, "steps": self.steps}

    def rest(self, method: str, path: str, params: Optional[dict[str, Any]] = None) -> Any:
        if method == "POST":
            self.posted.append(path)
            return {}
        return {"workflow_runs": [{"id": 77, "check_suite_id": 77, "status": self.status}]}


def _entry(**over: Any) -> dict[str, Any]:
    return {**shape.new_entry(), "queue": [3], **over}


def test_ジョブの準備で落ちたジョブだけを流し直す() -> None:
    hub = Hub(SETUP_FAILED)
    assert base_rerun.rerun_setup_failures(hub, "c9", ["check"]) is True  # type: ignore[arg-type]
    assert hub.posted == ["/repos/o/r/actions/runs/77/rerun-failed-jobs"]


def test_テストのステップで落ちたジョブがあれば流し直さない() -> None:
    hub = Hub(TEST_FAILED)
    assert base_rerun.rerun_setup_failures(hub, "c9", ["check"]) is False  # type: ignore[arg-type]
    assert hub.posted == []


def test_実行が動いている間は流し直しを頼まずに待つ() -> None:
    hub = Hub(SETUP_FAILED, status="in_progress")
    assert base_rerun.rerun_setup_failures(hub, "c9", ["check"]) is None  # type: ignore[arg-type]
    assert hub.posted == []


def test_準備だけで落ちたら_AI_を起動せずに流し直し_マージを止めたままにする() -> None:
    world = Fake([])
    world.red, world.setup = dict(RED), True
    entry = _entry()
    base_guard.guard_repo(world, MAIN, entry)
    assert ("rerun_setup", "c9") in world.calls and ("hold_merges", None) in world.calls
    assert not [c for c in world.calls if c[0] == "umbrella"]  # 直す Issue を起票しない
    assert entry["queue"] == [3]  # 直す ndf run を流さない
    assert entry["base_red"][RERUNS] == 1


def test_流し直しが終わるまで止めを保ち_通ったら人の手なしに止めを外す() -> None:
    world = Fake([])
    world.red, world.setup = dict(RED), True
    entry = _entry()
    base_guard.guard_repo(world, MAIN, entry)
    world.red, world.settled = None, False  # 流し直したチェックが動いている
    base_guard.guard_repo(world, MAIN, entry)
    assert ("lift_merges",) not in world.calls and entry["base_red"] is not None
    world.settled = True  # 流し直して通った
    base_guard.guard_repo(world, MAIN, entry)
    assert ("lift_merges",) in world.calls and entry["base_red"] is None


def test_上限の回数まで流し直しても落ちれば_直す_Issue_を流す() -> None:
    world = Fake([])
    world.red, world.setup = dict(RED), True
    entry = _entry()
    most = int(limits.value(LIMIT, "attempts"))
    for _ in range(most + 1):
        base_guard.guard_repo(world, MAIN, entry)
    assert [c for c in world.calls if c[0] == "rerun_setup"] == [("rerun_setup", "c9")] * most
    assert entry["queue"] == [900, 3] and entry["base_red"]["issue"] == 900
    assert ("hold_merges", 900) in world.calls


def test_テストの失敗を含むときは流し直さずに直す_Issue_を流す() -> None:
    world = Fake([])
    world.red, world.setup = dict(RED), False
    entry = _entry()
    base_guard.guard_repo(world, MAIN, entry)
    assert entry["queue"] == [900, 3] and RERUNS not in entry["base_red"]
