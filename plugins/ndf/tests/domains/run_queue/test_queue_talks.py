"""`ndf supervisor` の判断の会話の記録（#6564）: 判断の AI の会話の記録を計画の `judgments` に残し、`--status` の `talks` に出す。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.checks import spec_model
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import plan, status
from ndf.domains.run import spend

from ._judge_answer import answer
from .test_queue_plan import MAIN, Fake

KEY = "supervisor:o/r:judge"


class Talking(Fake):
    """判断の AI の代わりに、会話の記録 `talk` を添えて回答する。"""

    def __init__(self, answers: list[dict[str, Any]], talk: Optional[dict[str, Any]]):
        super().__init__(answers)
        self.talk = talk

    def judge(self, main: str, materials: Any) -> tuple[dict[str, Any], spend.Spend, Optional[dict[str, Any]]]:
        got, spent, _ = super().judge(main, materials)
        return got, spent, self.talk


@pytest.mark.parametrize(
    ("form", "session", "shown"),
    [("resume", "s-1", 1), ("fresh", None, 0)],  # 今の形は会話の記録を残さないので talks に出さない
)
def test_判断の会話の記録を計画に残し_status_の_talks_に会話を残す形だけを出す(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, form: str, session: Optional[str], shown: int
) -> None:
    monkeypatch.setattr(status, "stopping_runs", lambda *_args: 0)
    monkeypatch.setattr(status, "running_reasons", lambda *_args: {})
    talk = {"key": KEY, "form": form, "session": session, "fallback": None}
    state = plan.turn(tmp_path, Talking([answer()], talk), [MAIN])
    assert state["judgments"][-1]["talk"] == talk
    got = status.state_result(queue_cli.TOOL, tmp_path, None)
    spec_model.result_validator("supervisor").validate(got)
    assert len(got["metrics"]["talks"]) == shown
    if shown:
        (row,) = got["metrics"]["talks"]
        assert (row["key"], row["form"], row["session"], [c["step"] for c in row["calls"]]) == (KEY, form, session, ["judge"])


def test_会話のキーの無い判断は_judgments_に会話の記録を持たない(tmp_path: Path) -> None:
    state = plan.turn(tmp_path, Talking([answer()], None), [MAIN])
    assert "talk" not in state["judgments"][-1]


def test_判断の_AI_にはリポジトリごとの会話のキーを渡し_会話の記録を返す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from ndf.domains.queue import world as world_mod
    from ndf.domains.run.ai import Called, Talked

    steps: list[dict[str, Any]] = []

    class Seen:
        def __init__(self, *args: Any) -> None:
            pass

        def decide_talk(self, prompt: str, cwd: Path, step: dict[str, Any], schema: str) -> Called:
            steps.append(step)
            return Called({}, spend.Spend(0.1), None, Talked(step["talk"], "fresh", None))

    world = world_mod.World(1)
    monkeypatch.setattr(world_mod, "Outside", Seen)
    monkeypatch.setattr(world, "_git", lambda main: SimpleNamespace(remote_repo=lambda: "o/r"))
    _, _, talk = world.judge(str(tmp_path), {"repo": "o/r"})
    assert steps[0]["talk"] == KEY
    assert talk == {"key": KEY, "form": "fresh", "session": None, "fallback": None}
