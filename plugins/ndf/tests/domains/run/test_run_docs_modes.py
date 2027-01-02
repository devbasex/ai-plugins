"""初期開発以外（standard・strict・light・hotfix）でも、レビューの後に文書を書く（#7033）: 工程の順・戻り先・切り替え・受け入れ条件・前の並びの記録。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.run import flow, steps
from ndf.domains.run.outside import Answer, Failed, Mode
from ndf.domains.run.spend import Spend

from .test_run import _with_phase, approved_at, run_with_mode
from .test_run_docs_after_review import (  # noqa: F401
    CHECKED,
    CODE_CHECK,
    DOC,
    DOCS_CHECK,
    DOCS_CHECKED,
    WHOLE_CHECK,
    Writes,
    _answer,
    _finding,
    docs_repo,
)

CRITERIA = {"title": "機能を足す", "body": "## 受け入れ条件\n\n- [ ] 一覧を 10 件ずつ出す"}
BUILDS = {
    "standard": ["write_tests", "build", *CHECKED, "review"],
    "strict": ["write_tests", "build", *CHECKED, "review"],
    "light": ["build", *CHECKED, "review"],
    "hotfix": ["build", *CHECKED],
}
DOCS = ["docs", *DOCS_CHECKED, "review_docs"]
MODES = list(BUILDS)
EXPLAINED = {
    "behavior": {"before": "全件を出す", "after": "10 件ずつ出す"},
    "impact": None,
    "criteria": None,
    "unverified": None,
    "rollback": None,
}


class Modes(Writes):
    """モードを選んで返し、文書の工程では仕様の変化の説明も返す AI。`mismatches` は文書の AI が返す、受け入れ条件と違う所。"""

    def __init__(self, main: Path, mode: str) -> None:
        super().__init__(main)
        self.mode = mode
        self.issue_text = CRITERIA
        self.mismatches: tuple[str, ...] = ()
        self.writes_docs = True

    def pick_mode(self, *args: Any) -> Mode:
        return Mode(self.mode, ["a.txt"], "選んだ理由", Spend())

    def ask(self, prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Answer:
        if step["prompt"] == "test.md":
            self.calls.append("write_tests")
            (worktree / "test_a.txt").write_text("テスト\n")
            return Answer("足したテスト", "テストを足す", Spend())
        before = (worktree / DOC).read_text()
        answer = super().ask(prompt, worktree, step, env)
        if step["prompt"] != "docs.md":
            return answer
        if not self.writes_docs:
            (worktree / DOC).write_text(before)
        code = (worktree / "a.txt").read_text().strip()
        return Answer(f"設計の要約（{code}）", "文書を直した", Spend(), self.mismatches, material=EXPLAINED)


def _start(repo: Path, mode: str) -> Modes:
    _with_phase(repo, "early")
    return Modes(repo, mode)


def _prompt(outside: Modes, head: str) -> str:
    return next(p for p in outside.prompts if head in p)


WRITING, REVIEWING = "文書の一式を書き直してください", "実装の差分をレビューし"


@pytest.mark.parametrize("mode", MODES)
def test_どのモードも_検査とレビューの後に文書を書き_文書の検査とレビューを通してから_PR_を出す(docs_repo: Path, mode: str) -> None:  # noqa: F811
    outside = _start(docs_repo, mode)
    data = run_with_mode(docs_repo, outside)
    assert (data["status"], data["step"], data["mode"]) == ("waiting", "approve_merge", mode), data["reason"]
    assert outside.calls == [*BUILDS[mode], *DOCS, "pr"]
    order = {
        "standard": ["review_criteria", "split", "prepare", "write_tests", "build", "split_built", "switch_build", "check", "review", "switch_deploy", "write_design"],
        "strict": ["review_criteria", "split", "prepare", "write_tests", "build", "split_built", "switch_build", "check", "review", "write_design"],
        "light": ["prepare", "build", "check", "review", "switch_deploy", "docs"],
        "hotfix": ["prepare", "build", "check", "switch_deploy", "docs"],
    }[mode]  # fmt: skip
    assert [t["step"] for t in data["times"]] == [
        "mode",
        *order,
        "read_guides",
        "check_docs",
        "review_docs",
        "pr",
        "verify",
        "approve_merge",
    ]
    assert approved_at(docs_repo, outside, "approve_merge")["status"] == "done"


@pytest.mark.parametrize("mode", MODES)
def test_文書の検査の失敗と文書への指摘は_文書の工程だけで直す(docs_repo: Path, mode: str) -> None:  # noqa: F811
    outside = _start(docs_repo, mode)
    outside.doc_answer = _answer(_finding("major", "misleading", "引数が逆"))
    ran = outside.command

    def command(name: str, *args: Any, **kwargs: Any) -> Optional[str]:
        if name == DOCS_CHECK and outside.calls[-1] == "docs":
            outside.fails[name] = 1
        return ran(name, *args, **kwargs)

    outside.command = command  # type: ignore[method-assign]
    data = run_with_mode(docs_repo, outside)
    fixed = ["fix_docs", *DOCS_CHECKED]
    assert outside.calls == [*BUILDS[mode], "docs", *DOCS_CHECKED, *fixed, "review_docs", *fixed, "pr"]
    assert (data["repairs"], data["docs_repairs"]) == (0, 2)


@pytest.mark.parametrize(("back", "again"), [("fix", "fix"), ("build", "build")])
@pytest.mark.parametrize("mode", MODES)
def test_コードの_critical_は選んだ戻り先へ戻り_コードのレビューを通ってから文書へ進む(
    docs_repo: Path,  # noqa: F811
    mode: str,
    back: str,
    again: str,
) -> None:
    outside = _start(docs_repo, mode)
    outside.doc_answer = _answer(_finding("critical", "code", "全件を消す"), back=back)
    data = run_with_mode(docs_repo, outside)
    reviewed = [c for c in BUILDS[mode] if c not in ("write_tests", "build")]
    assert outside.calls == [*BUILDS[mode], *DOCS, again, *reviewed, "docs", *DOCS_CHECKED, "pr"]
    assert data["status"] == "waiting" and any("全件を消す" in p for p in outside.prompts)


@pytest.mark.parametrize("mode", MODES)
def test_critical_より軽いコードの問題では戻らず_PR_と承認の材料に残す(docs_repo: Path, mode: str) -> None:  # noqa: F811
    outside = _start(docs_repo, mode)
    outside.doc_answer = _answer(_finding("major", "code", "遅い"))
    data = run_with_mode(docs_repo, outside)
    assert outside.calls == [*BUILDS[mode], *DOCS, "pr"]
    assert "遅い → コードの指摘なので直さずに残した" in outside.bodies[0]
    assert any("残した文書のレビューの指摘" in r and "遅い" in r for r in data["approval"]["risks"])


@pytest.mark.parametrize("mode", MODES)
def test_文書を書く指示とレビューの指示に受け入れ条件が入り_違う所は指摘の材料として渡す(docs_repo: Path, mode: str) -> None:  # noqa: F811
    outside = _start(docs_repo, mode)
    outside.mismatches = ("一覧を 10 件ずつ出す: コードは 20 件ずつ出す",)
    run_with_mode(docs_repo, outside)
    writing, [reading] = _prompt(outside, WRITING), outside.doc_reads
    assert CRITERIA["body"] in writing and CRITERIA["body"] in reading
    assert "コードは 20 件ずつ出す" in reading


def test_文書を直さなくても_受け入れ条件と違う所が返れば_レビューの_AI_に確かめさせる(docs_repo: Path) -> None:  # noqa: F811
    outside = _start(docs_repo, "light")
    outside.writes_docs = False
    outside.mismatches = ("一覧を 10 件ずつ出す: コードは 20 件ずつ出す",)
    run_with_mode(docs_repo, outside)
    assert "コードは 20 件ずつ出す" in outside.doc_reads[0]


@pytest.mark.parametrize(("mode", "read"), [("standard", 1), ("strict", 1), ("light", 0), ("hotfix", 0)])
def test_文書を変えなければ_説明を書いたモードだけ_説明をレビューする(docs_repo: Path, mode: str, read: int) -> None:  # noqa: F811
    outside = _start(docs_repo, mode)
    outside.writes_docs = False
    run_with_mode(docs_repo, outside)
    assert len(outside.doc_reads) == read
    assert all("設計の要約" in p and "10 件ずつ出す" in p for p in outside.doc_reads)


def test_説明への指摘を直すと_承認の材料の設計の要約が直した説明に替わる(docs_repo: Path) -> None:  # noqa: F811
    outside = _start(docs_repo, "standard")
    outside.doc_answer = _answer({**_finding("major", "design", "前提が逆"), "path": "設計と仕様の変化の説明", "line": None})
    ask = outside.ask

    def fixing(prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Answer:
        answer = ask(prompt, worktree, step, env)
        return answer._replace(summary="直した要約") if "reason" in step else answer

    outside.ask = fixing  # type: ignore[method-assign]
    data = run_with_mode(docs_repo, outside)
    assert "前提が逆" in outside.prompts[-1] and "設計の要約（" in outside.prompts[-1]  # 前の説明も渡す
    assert data["approval"]["design"]["summary"] == "直した要約"
    assert "文書を直した中身: 文書を直した" in outside.bodies[0]


@pytest.mark.parametrize("mode", ["standard", "strict"])
def test_設計の観点は文書のレビューの指示に入り_コードのレビューの指示には入らない(docs_repo: Path, mode: str) -> None:  # noqa: F811
    outside = _start(docs_repo, mode)
    run_with_mode(docs_repo, outside)
    rules = next(s for s in flow.load(mode)["steps"] if s["id"] == "review_docs")["rules"]
    assert "捨てた案" in rules and ("戻し方" in rules) == (mode == "strict")
    assert rules in outside.doc_reads[0]
    assert "捨てた案" not in _prompt(outside, REVIEWING) and DOC not in _prompt(outside, REVIEWING)


def test_承認の材料の設計の要約と説明は_レビューの指摘を直した後の実物から書く(docs_repo: Path) -> None:  # noqa: F811
    outside = _start(docs_repo, "strict")
    outside.findings = [[{"severity": "major", "aspect": "public_contract", "path": "a.txt", "line": 1, "body": "形が変わる"}], []]
    data = run_with_mode(docs_repo, outside)
    assert outside.calls == [*BUILDS["strict"], "fix", *CHECKED, "review", *DOCS, "pr"]
    code = (Path(data["worktree"]) / "a.txt").read_text().strip()
    assert data["approval"]["design"]["summary"] == f"設計の要約（{code}）"
    assert data["approval"]["behavior_change"]["after"] == "10 件ずつ出す"


@pytest.mark.parametrize(
    ("mode", "toward", "to", "calls"),
    [
        ("standard", "up", "strict", ["write_tests", "build", *CHECKED, "review", *DOCS, "pr"]),
        ("standard", "down", "light", ["write_tests", "build", *CHECKED, "review", *DOCS, "pr"]),
        ("strict", "down", "standard", ["write_tests", "build", *CHECKED, "review", *DOCS, "pr"]),
        ("light", "up", "strict", ["build", *CHECKED, "review", "review", *DOCS, "pr"]),
        ("hotfix", "up", "strict", ["build", *CHECKED, "review", *DOCS, "pr"]),
    ],
)
def test_モードを切り替えた_Issue_は_先のモードの検査とレビューを通ってから_PR_を出す(
    docs_repo: Path,  # noqa: F811
    mode: str,
    toward: str,
    to: str,
    calls: list[str],
) -> None:
    outside = _start(docs_repo, mode)
    outside.switches = [toward]
    data = run_with_mode(docs_repo, outside)
    assert (data["status"], data["mode"], outside.calls) == ("waiting", to, calls)


def _as_before(repo: Path, outside: Modes, step: str, ran: list[str], **values: Any) -> None:
    """検査で止めた記録を、`ran` の工程だけを通って工程 `step` で止まった、前のバージョンの記録に変える。"""
    outside.fails[CODE_CHECK] = 99
    assert run_with_mode(repo, outside)["step"] == "check"
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    ended = {"start": "2026-12-01T00:00:00+00:00", "end": "2026-12-01T00:00:01+00:00", "ok": True}
    job.save(step=step, times=[{"step": s, **ended} for s in ran], **values)
    flow.keep(job)


@pytest.mark.parametrize(
    ("mode", "step"), [("standard", "write_design"), ("strict", "write_design"), ("light", "docs"), ("hotfix", "docs")]
)
def test_前の並びで文書まで進んだ記録は_検査とレビューを通ってから文書と_PR_へ進む(docs_repo: Path, mode: str, step: str) -> None:  # noqa: F811
    _as_before(docs_repo, _start(docs_repo, mode), step, ["prepare", "build", "switch_build"])
    outside = Modes(docs_repo, mode)
    data = run_with_mode(docs_repo, outside)
    assert data["status"] == "waiting", data["reason"]
    passed = WHOLE_CHECK  # 全体を見る検査は、止まる前に同じ中身で通っている
    assert outside.calls == [*[c for c in BUILDS[mode] if c not in ("write_tests", "build", passed)], *DOCS, "pr"]


def test_前の並びでモードを上げて文書まで進んだ記録は_上げる前の検査を数えず_先のモードの検査とレビューを通る(docs_repo: Path) -> None:  # noqa: F811
    switched = [
        {"from": "light", "mode": "strict", "after": "switch_deploy", "step": "write_design", "toward": "up", "at": "t", "reason": "r"}
    ]
    ran = ["prepare", "build", "docs", "check", "review", "switch_deploy"]
    _as_before(docs_repo, _start(docs_repo, "strict"), "write_design", ran, mode_switches=switched)
    outside = Modes(docs_repo, "strict")
    assert run_with_mode(docs_repo, outside)["status"] == "waiting"
    assert outside.calls == [CODE_CHECK, "review", *DOCS, "pr"]


@pytest.mark.parametrize(("changes", "written"), [(True, 1), (False, 0)])
def test_承認の後の_CI_の直しでコードが変われば文書を見直し_承認は引き継ぐ(docs_repo: Path, changes: bool, written: int) -> None:  # noqa: F811
    outside = _start(docs_repo, "standard")
    run_with_mode(docs_repo, outside)
    after = Modes(docs_repo, "standard")
    after.fix_changes = changes
    after.prompts = ["前の実行の指示"] * 9  # 直しの AI が、実装と違う中身を書く
    after.merge_errors = [Failed("CI が落ちた", "## code: failure\nログ")]
    data = approved_at(docs_repo, after, "approve_merge")
    assert (data["status"], after.calls.count("docs"), after.calls.count("review_docs")) == ("done", written, 0)
    assert len(data["approvals"]) == 1


def test_却下で作り直したら_コードが同じでも文書を書き直して_もう一度レビューする(docs_repo: Path) -> None:  # noqa: F811
    outside = _start(docs_repo, "standard")
    run_with_mode(docs_repo, outside)
    flow.answer(flow.Job.open(7, docs_repo / ".ndf/run", docs_repo, outside), False, "説明が足りない")
    again = Modes(docs_repo, "standard")
    ask = again.ask

    def same_code(prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Answer:
        code = (worktree / "a.txt").read_text()
        answer = ask(prompt, worktree, step, env)
        (worktree / "a.txt").write_text(code)
        return answer

    again.ask = same_code  # type: ignore[method-assign]
    assert run_with_mode(docs_repo, again)["status"] == "waiting"
    assert again.calls == ["build", "review", *DOCS]  # 検査は、却下の前に同じコードで通っている


def test_CI_の文書の失敗が一時的なら_再実行を求めた回答で設計の要約を置き換えない(
    docs_repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outside = _start(docs_repo, "standard")
    design = run_with_mode(docs_repo, outside)["design_note"]
    monkeypatch.setitem(steps.ACTIONS, "rerun_ci", lambda job, step, failure: job.save(ci_rerun=None))
    outside.merge_errors = [Failed("CI が落ちた", "## docs: failure\n504")]
    ask = outside.ask

    def transient(prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Answer:
        if "reason" not in step:
            return ask(prompt, worktree, step, env)
        return Answer("変えない", "題", Spend(), ci_rerun="道具の取得が 504")

    outside.ask = transient  # type: ignore[method-assign]
    data = approved_at(docs_repo, outside, "approve_merge")
    assert (data["status"], data["design_note"]) == ("done", design)
