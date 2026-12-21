"""`ndf supervisor` の判断の会話の記録（#6564・#6565）: 判断の AI の会話の記録を計画のリポジトリごとの `talk_calls` に残し、
`--status` の `talks` に出し、次の判断に前の会話の記録を渡す。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.checks import spec_model
from ndf.domains.queue import cli as queue_cli
from ndf.domains.queue import plan, status, trigger
from ndf.domains.run import spend

from ._judge_answer import answer
from .test_queue_plan import MAIN, Fake

KEY = "supervisor:o/r:judge"


class Talking(Fake):
    """判断の AI の代わりに、会話の記録 `talk` を添えて回答する。"""

    def __init__(self, answers: list[dict[str, Any]], talk: Optional[dict[str, Any]]):
        super().__init__(answers)
        self.talk = talk
        self.priors: list[Any] = []

    def judge(self, main: str, materials: Any, prior: Any = None) -> tuple[dict[str, Any], spend.Spend, Optional[dict[str, Any]]]:
        self.priors.append(prior)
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
    monkeypatch.setattr(status, "running_facts", lambda *_args: {"reason": {}, "merge_phase": {}})
    talk = {"key": KEY, "form": form, "session": session, "fallback": None}
    state = plan.turn(tmp_path, Talking([answer()], talk), [MAIN])
    assert [c["session"] for c in state["repos"][MAIN]["talk_calls"]] == [session] * shown  # 今の形の呼び出しは残さない
    got = status.state_result(queue_cli.TOOL, tmp_path, None)
    spec_model.result_validator("supervisor").validate(got)
    assert len(got["metrics"]["talks"]) == shown
    if shown:
        (row,) = got["metrics"]["talks"]
        assert (row["key"], row["form"], row["session"], [c["step"] for c in row["calls"]]) == (KEY, form, session, ["judge"])


def test_会話のキーの無い判断は会話の記録を持たない(tmp_path: Path) -> None:
    state = plan.turn(tmp_path, Talking([answer()], None), [MAIN])
    assert state["repos"][MAIN]["talk_calls"] == []


def test_次の判断には同じリポジトリの前の判断の会話の記録を渡す(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    talk = {"key": KEY, "form": "resume", "session": "s-1", "fallback": None}
    world = Talking([answer(), answer()], talk)
    plan.turn(tmp_path, world, [MAIN])
    monkeypatch.setattr(world, "measure", lambda main, last: trigger.Measured("c2", 1200, 0))  # 次の周も起点を超える
    plan.turn(tmp_path, world)
    assert world.priors[0] is None
    assert {k: world.priors[1][k] for k in ("key", "form", "session", "step")} == {
        "key": KEY,
        "form": "resume",
        "session": "s-1",
        "step": "judge",
    }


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
    assert talk is not None and {k: talk[k] for k in ("key", "form", "session", "fallback")} == {
        "key": KEY, "form": "fresh", "session": None, "fallback": None,
    }  # fmt: skip
