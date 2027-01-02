"""守りの口を置いた後に記録を始めからに戻しても、`ndf run` が Issue の題と本文の承認を照らし続ける（#8208）。"""

from __future__ import annotations

from typing import Any

import pytest
from ndf.adapters.github import Pull
from ndf.core import places
from ndf.domains.run import approved_design, design_ahead, flow, outside, owners, record

from .test_issue_gate import BODY, ME, World
from .test_issue_gate import world as world  # noqa: PLC0414 fixture
from .test_run_design_ahead import PR
from .test_run_design_outside import APPROVED, NOTE

FROM_START = {record.SINCE: None}


def _stop_before_merge(world: World) -> dict[str, Any]:
    """工程の途中（マージの直前）で止まった記録を残す。"""

    def lost() -> None:
        raise outside.Failed("CI が終わらない")

    world.outside.hooks["ci"] = lost
    data = world.run()
    assert (data["status"], data["step"]) == ("stopped", "merge"), data["reason"]
    world.outside.prompts.clear()
    return data


@pytest.mark.parametrize("was_off", [False, True])
def test_前の記録の残る_Issue_をほかの計画から引き継いでも_題と本文を確かめて最後まで流れる(
    world: World, monkeypatch: pytest.MonkeyPatch, was_off: bool
) -> None:
    world.board.write(ME, BODY)
    with monkeypatch.context() as before:
        if was_off:  # 前の回の記録に守りの効き始めが無い
            before.setenv("NDF_FEATURE_ISSUE_APPROVAL", "0")
        _stop_before_merge(world)
    claim = owners.claim_issue

    def take_over(*args: Any) -> owners.Claim:
        return claim(*args)._replace(took_over=owners.Owner(7, "s", "q", "b", "2026-12-14T00:00:00+00:00"))

    monkeypatch.setattr(owners, "claim_issue", take_over)
    data = world.run()
    assert data["status"] == "done", data["reason"]
    assert data[record.ISSUE_APPROVAL] == FROM_START
    assert BODY in world.outside.prompts[0]  # 止まった工程の続きでなく、始めから流した


def test_設計だけの回の途中で設計が外でマージされて始めからに戻しても_題と本文を確かめて最後まで流れる(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    design = approved_design.design_lines(approved_design.ApprovedDesign(PR, "a" * 40, ("a.txt",)))
    world.board.write(ME, f"{BODY}\n\n## 着手の条件\n\n{APPROVED}\n\n{approved_design.HEADING}\n\n{design}\n")
    job = flow.Job(7, places.prepare("ndf-run", world.repo), world.repo, world.outside, _stop_before_merge(world))
    job.data = {k: v for k, v in job.data.items() if k != "pr"} | {"step": "check", design_ahead.DRAWING: True}
    flow.keep(job)
    merged = Pull(70, "closed", True, "a" * 40, "run/7", "main", NOTE, "", "octocat", "OWNER")
    world.outside.merged_pull = lambda _branch: merged  # type: ignore[method-assign]
    world.outside.next_pr = 71
    world.outside.settled = True  # 設計の承認が済み、条件待ちのラベルが外れている
    data = world.run()
    assert data["status"] == "done", data["reason"]
    assert data[record.ISSUE_APPROVAL] == FROM_START
    assert (data["before"]["pr"], design_ahead.DRAWING in data) == (70, False)
