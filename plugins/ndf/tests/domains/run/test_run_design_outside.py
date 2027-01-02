"""設計だけを作る回が承認の前の工程で止まっている間に、同じブランチの設計の PR が外でマージされた Issue の続き（#7871）。

本物の Git のリモートへマージし、PR の状態と Issue の本文だけを偽物で返す。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.adapters.github import Pull
from ndf.domains.run import advance, approved_design, design_outside, flow, leftover, start_conditions, steps

from .conftest import git
from .test_run_design_ahead import DESIGN, FIRST, PR, Run, World, _with
from .test_run_design_ahead import _design_first_off as _design_first_off  # noqa: PLC0414 autouse の fixture
from .test_run_design_ahead import main as main  # noqa: PLC0414 fixture
from .test_run_requirement_approval import _keep_labels as _keep_labels  # noqa: PLC0414 autouse の fixture
from .test_run_requirement_approval import _review

APPROVED = f"- [x] {DESIGN}（承認する: オーナー・2026-12-31T13:01:00+00:00）"
CHANGED = f"- [x] {DESIGN}（変更要求: オーナー・2026-12-31T13:02:00+00:00）"
MOCK = "issues/7/mock/list--pc.png"
NOTE = leftover.pull_note({"unmet": [DESIGN, "100 件まで出るは未実装"], "unmet_code": True, "conditions": "0" * 16})


class Outer(Run):
    """作業ブランチの設計の PR 70 を、人が外でマージできる `ndf run` の外の口。次に出す PR は 71。"""

    ended: Optional[Pull] = None

    def merged_pull(self, branch: str) -> Optional[Pull]:
        return self.ended

    def append_to_issue(self, number: int, section: str) -> None:
        self.github.body = f"{self.github.body}\n{section}"


def _go(main: Path, outside: Outer, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    def choose(job: flow.Job, step: Any) -> str:
        job.save(mode_reason="決めた理由")
        return "prototype"

    monkeypatch.setattr(steps, "choose_mode", choose)
    monkeypatch.setattr(advance.git.Git, "remote_repo", lambda self: "o/r")
    monkeypatch.setattr(advance, "Outside", lambda *args, **kwargs: outside)
    return advance.run_all([7], 1, main)[0].data


def _go_until_check(main: Path, outside: Outer, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """「検査を流す」で GitHub の上限に当たって止まるまで流す。"""

    def limited(*args: object) -> list[str]:
        raise RuntimeError("GitHub の上限")

    kept = steps.check_suites.suite_failures
    monkeypatch.setattr(steps.check_suites, "suite_failures", limited)
    data = _go(main, outside, monkeypatch)
    monkeypatch.setattr(steps.check_suites, "suite_failures", kept)
    assert (data["status"], data["step"], "pr" in data) == ("stopped", "check", False), data["reason"]
    return data


def _stopped(main: Path, monkeypatch: pytest.MonkeyPatch, rows: str = "") -> tuple[World, Outer, Path]:
    """設計を書いた後の「検査を流す」で止まった Issue。`rows` は、始めから本文にある章。"""
    world = World(_with(FIRST) + rows)
    outside = Outer(main, world, "other", *(_review(to_decide=[]) for _ in range(3)))
    outside.next_pr = 71
    data = _go_until_check(main, outside, monkeypatch)
    outside.prompts.clear()
    return world, outside, Path(data["worktree"])


def _merge_outside(
    main: Path, outside: Outer, tree: Path, text: Optional[str] = None, squash: bool = False, note: str = NOTE, number: int = 70
) -> None:
    """作業場所の設計を（`text` があればその中身に直して）実行の外で PR `number` に出し、マージする。`note` は PR の本文。"""
    other = main.parent / "other"
    git(main.parent, "clone", "-q", str(main.parent / "origin.git"), str(other))
    git(other, "switch", "-qc", "run/7")
    for name in outside.drawn:
        (other / name).parent.mkdir(parents=True, exist_ok=True)
        (other / name).write_text((tree / name).read_text() if text is None else text)
    git(other, "add", "-A")
    git(other, "commit", "-qm", "直した設計")
    head = git(other, "rev-parse", "HEAD").strip()
    git(other, "switch", "-q", "main")
    git(other, "merge", "-q", *(["--squash"] if squash else ["--no-ff", "-m", "PR 70"]), "run/7")
    if squash:
        git(other, "commit", "-qm", "PR 70")
    git(other, "push", "-q", "origin", "main", "run/7")
    outside.ended = Pull(number, "closed", True, head, "run/7", "main", note, "", "octocat", "OWNER")


def _answer(world: World, row: str) -> None:
    record = approved_design.design_lines(approved_design.ApprovedDesign(PR, "a" * 40, ("docs/list.md",)))
    world.issues.bodies[123] += f"\n## 着手の条件\n\n{row}\n\n{approved_design.HEADING}\n\n{record}\n"


def _on_main(main: Path, name: str) -> str:
    return git(main.parent / "origin.git", "show", f"main:{name}")


def _kept(main: Path) -> list[str]:
    return git(main, "for-each-ref", "--format=%(refname:short)", "refs/heads/kept").split()


@pytest.mark.parametrize("squash", [False, True])
def test_止まった設計の回の間に_設計の_PR_が外でマージされ承認されたら_2_つ目の設計の_PR_を出さず実装から始める(
    main: Path, monkeypatch: pytest.MonkeyPatch, squash: bool
) -> None:
    world, outside, tree = _stopped(main, monkeypatch)
    _merge_outside(main, outside, tree, squash=squash)
    _answer(world, APPROVED)
    data = _go(main, outside, monkeypatch)
    assert data["status"] == "done", data["reason"]
    assert outside.coded and data["pr"] == 71 and outside.calls.count("pr") == 1
    assert any("PR #70 がマージ済みで" in p for p in outside.prompts)
    # 作業場所に残っていたのはマージした設計と同じ中身なので、残すものは無い
    assert _kept(main) == [] and design_outside.HEADING not in world.body


def test_変更要求に沿って設計を直す回が止まった間に_直した設計が外でマージされ承認されたら_実装から始める(
    main: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """設計の PR 70 への変更要求を直す回が止まり、もう 1 台が直した設計を PR 71 でマージして承認された形（#7718）。"""
    world, outside, tree = _stopped(main, monkeypatch, f"\n## 着手の条件\n\n{CHANGED}\n")
    note = leftover.pull_note({"unmet": [start_conditions.design_gate.THIS_PR], "unmet_code": True, "conditions": "0" * 16})
    _merge_outside(main, outside, tree, "外で直した設計\n", note=note, number=71)
    approved = f"{APPROVED.replace('/70', '/71').replace('13:01', '13:03')}"
    world.issues.bodies[123] = world.body.replace(CHANGED, f"{CHANGED}\n{approved}")
    outside.next_pr = 72
    data = _go(main, outside, monkeypatch)
    assert data["status"] == "done", data["reason"]
    assert outside.coded and data["pr"] == 72 and outside.calls.count("pr") == 1
    assert _on_main(main, "docs/list.md") == "外で直した設計\n"


def test_作業場所にマージ済みの設計に無い変更が残っていれば_実装に混ぜず_ブランチに残して場所を知らせる(
    main: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    world, outside, tree = _stopped(main, monkeypatch)
    draft = (tree / "docs/list.md").read_text()
    (tree / MOCK).write_text("外で直した設計\n")  # この 1 枚は、マージした設計と同じ中身
    _merge_outside(main, outside, tree, "外で直した設計\n")
    _answer(world, APPROVED)
    data = _go(main, outside, monkeypatch)
    assert data["status"] == "done" and outside.coded, data["reason"]
    assert _on_main(main, "docs/list.md") == "外で直した設計\n"
    (branch,) = _kept(main)
    assert git(main, "show", f"{branch}:docs/list.md") == draft
    noted = start_conditions.section_text(world.body, design_outside.HEADING)
    assert noted is not None and branch in noted and "`docs/list.md`" in noted and MOCK not in noted
    assert branch in capsys.readouterr().err


def test_残した場所を_Issue_に書けなければ_作業場所の変更を残したまま止まる(main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world, outside, tree = _stopped(main, monkeypatch)
    draft = (tree / "docs/list.md").read_text()
    _merge_outside(main, outside, tree, "外で直した設計\n")
    _answer(world, APPROVED)

    def broken(number: int, section: str) -> None:
        raise RuntimeError("書けない")

    monkeypatch.setattr(outside, "append_to_issue", broken)
    data = _go(main, outside, monkeypatch)
    assert data["status"] == "stopped" and "書けない" in data["reason"]
    assert (tree / "docs/list.md").read_text() == draft and not outside.coded


def test_外でマージされた設計の承認の後に変更要求が届いていれば_その要求を_AI_へ渡して設計だけを直す(
    main: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    world, outside, tree = _stopped(main, monkeypatch)
    _merge_outside(main, outside, tree, "外で直した設計\n")
    _answer(world, CHANGED)
    data = _go(main, outside, monkeypatch)
    assert data["status"] == "done" and not outside.coded, data["reason"]
    assert outside.calls.count("ask") == 2  # 止まる前の下書きを出さず、変更要求を読んで設計を直す
    assert any("## 設計への変更要求（ndf run）" in p for p in outside.prompts)
    assert start_conditions.unchecked_texts(world.body, ("decide",)) == [DESIGN.replace("/70", "/71")]


def test_変更要求に沿って設計を直している途中で止まった回は_始めからに戻さずに続ける(main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    world, outside, tree = _stopped(main, monkeypatch)
    _merge_outside(main, outside, tree, "外で直した設計\n", note="人が書いた、残りの一覧の無い本文")
    _answer(world, CHANGED)
    _go_until_check(main, outside, monkeypatch)
    asked, kept = outside.calls.count("ask"), _kept(main)
    data = _go(main, outside, monkeypatch)
    assert data["status"] == "done" and data["pr"] == 71, data["reason"]
    assert outside.calls.count("ask") == asked and _kept(main) == kept


def test_作業ブランチからマージされたのが設計の_PR_でなければ_止まった工程から続ける(main: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, outside, tree = _stopped(main, monkeypatch)
    _merge_outside(main, outside, tree, "外で直した中身\n", note="ほかの直し")
    draft = (tree / "docs/list.md").read_text()
    _go_until_check(main, outside, monkeypatch)
    assert (tree / "docs/list.md").read_text() == draft and outside.prompts == []


@pytest.mark.parametrize("answered", ["着手の条件", "進行"])
def test_前の設計の承認が残っていても_設計だけの_PR_をマージしたら_その_PR_の承認の行が着手の条件に入る(
    main: Path, monkeypatch: pytest.MonkeyPatch, answered: str
) -> None:
    """設計の PR 70 の承認の後に、設計だけの PR 71 をマージする（#7869 の形）。"""
    world, outside, _ = _stopped(main, monkeypatch)
    said = f"- 承認する: {DESIGN}（オーナー・2026-12-31T13:01:00+00:00）"
    world.issues.bodies[123] += f"\n## {answered}\n\n{APPROVED if answered == '着手の条件' else said}\n"
    data = _go(main, outside, monkeypatch)
    assert data["status"] == "done" and data["pr"] == 71 and not outside.coded, data["reason"]
    assert start_conditions.unchecked_texts(world.body, ("decide",)) == [DESIGN.replace("/70", "/71")]
