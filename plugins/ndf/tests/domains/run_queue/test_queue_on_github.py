"""`ndf supervisor` は、GitHub の上の承認かマージを待つ `ndf run` を、済んだら人の回答なしで続きから流す（#6011）。"""

from __future__ import annotations

from typing import Any

from ndf.domains.queue import observe, settle, shape
from ndf.domains.run import on_github

from .test_queue_plan import MAIN, MATERIAL, Fake, answer

NOTE = on_github.wait_note(on_github.MERGE, "o/r", 9, "a" * 40)


class OnGitHub(Fake):
    done = False

    def approval(self, main: str, number: int) -> dict[str, Any]:
        return {**MATERIAL, on_github.KEY: NOTE}

    def settled_on_github(self, main: str, note: Any) -> bool:
        assert note == NOTE
        return self.done


def test_GitHub_の上のマージを待つ_Issue_は_済んだら回答なしで続きを流す() -> None:
    world, entry = OnGitHub([]), {**shape.new_entry(), "running": [1]}
    world.states[1] = ("waiting", "merge", NOTE["how"])
    assert observe.observe_repo(world, MAIN, entry, None) == []  # type: ignore[arg-type]
    (row,) = entry["approvals"]
    assert "マージするのを待っている" in row["question"] and "--ask" not in row["question"]
    assert (entry["running"], entry["again"], entry["stuck"]) == ([], [], [])
    errors: list[str] = []
    said = answer(approvals=[{"issue": 1, "approved": True, "reason": None}])
    settle._settle_approvals(entry, said, [{"text": "#1 を承認する"}], errors)
    assert entry["answers"] == [] and errors  # 会話の回答では進めない
    world.done = True
    observe.observe_repo(world, MAIN, entry, None)  # type: ignore[arg-type]
    assert (entry["approvals"], entry["running"], entry["again"]) == ([], [1], [1])
