"""ワーカーが見つけた範囲外の Issue（#7568）: 決まりを指示で受け、回答に書いたものが `ndf run` の記録と結果に残る。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from ndf.checks import spec_model
from ndf.contracts import result
from ndf.domains.hooks import out_of_scope
from ndf.domains.run import flow, outcome, skill_files, steps
from ndf.domains.run import outside as outside_mod
from ndf.domains.run.outside import Answer, Failed, Outside, Review
from ndf.domains.run.spend import Spend

from .test_run import Fake

BUILT = {"what": "古い設定の読み方が残る", "where": "a.py:3", "why": "この Issue は画面だけを直す", "action": "起票する"}
READ = {"what": "表記が揺れている", "where": "b.md:10", "why": "差分が触れていない", "action": "何もしない"}


class Finding(Fake):
    """実装とレビューのたびに、範囲外の Issue を 1 件ずつ回答する AI。"""

    __test__ = False

    def ask(self, prompt: str, worktree: Path, step: object, env: Any = None) -> Answer:
        return super().ask(prompt, worktree, step, env)._replace(out_of_scope=(BUILT,))

    def review(self, prompt: str, cwd: Path, step: object, schema: str) -> Review:
        return super().review(prompt, cwd, step, schema)._replace(out_of_scope=(READ,))


@pytest.mark.parametrize("name", ["build.md", "review.md"])
def test_コードを書く工程とレビューの工程の指示に_決まりと_起票せず回答に書くことが入る(name: str) -> None:
    text = skill_files.load_prompt(flow.definition_file(name), print)
    assert text.count(out_of_scope.rule_text()) == 1
    assert "回答の out_of_scope に 1 件ずつ書く" in text and "起票も" in text


def _job(main: Path, outside: Fake) -> flow.Job:
    folder = main / ".ndf/run"
    folder.mkdir(exist_ok=True)
    return flow.Job.open(7, folder, main, outside)


def test_実装とレビューの_AI_が見つけたものが_重ならずに記録と結果に残る(repo: Path) -> None:
    job = _job(repo, Finding(repo))
    flow.drive(job, flow.load("light"), steps.ACTIONS)
    assert job.data[out_of_scope.KEY] == [BUILT, READ]
    item = outcome.job_item(job)
    assert item[out_of_scope.KEY] == [BUILT, READ]
    spec_model.result_validator("run").validate(result.result("run", result.OK, "済んだ", items=[item]))


def test_見つからなければ結果に欄を出さない(repo: Path) -> None:
    job = _job(repo, Fake(repo))
    flow.drive(job, flow.load("light"), steps.ACTIONS)
    assert out_of_scope.KEY not in outcome.job_item(job)


def test_進められずに止まった_AI_が見つけたものも記録に残る(repo: Path) -> None:
    class Blocked(Fake):
        __test__ = False

        def ask(self, *args: Any, **kwargs: Any) -> Answer:
            stopped = Failed("AI が進められないと返した: 情報が足りない")
            stopped.out_of_scope = (BUILT,)
            raise stopped

    job = _job(repo, Blocked(repo))
    flow.drive(job, flow.load("light"), steps.ACTIONS)
    assert (job.data["status"], job.data[out_of_scope.KEY]) == ("stopped", [BUILT])


@pytest.mark.parametrize("blocked", [None, "情報が足りない"])
def test_AI_の回答の欄を_進められたときも止まるときも読む(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, blocked: str | None) -> None:
    said = {"summary": "s", "pr_title": "t", "blocked": blocked, "unmet": [], "unmet_code": False, "approval_material": None}
    monkeypatch.setattr(outside_mod, "call_talk", lambda *_a: ({**said, out_of_scope.KEY: [BUILT]}, Spend(), None, None))
    outside = Outside(tmp_path, "o/r", "Read")
    if blocked is None:
        assert outside.ask("p", tmp_path, {"seconds": 1}).out_of_scope == (BUILT,)
        return
    with pytest.raises(Failed) as failed:
        outside.ask("p", tmp_path, {"seconds": 1})
    assert failed.value.out_of_scope == (BUILT,)
