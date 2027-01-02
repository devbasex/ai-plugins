"""Issue ごとの承認の前にマージしない指定（ラベル `ndf: approve-before-merge`。#6300）: 指定のある Issue は初期開発のフェーズでも
PR を下書きで出し、マージの前に承認を待って止まる。`--approve` で下書きを外してマージし、`--reject` で実装の工程へ戻る。
指定の無い Issue は下書きにせず、止まらずにマージする。
ラベルが無くても、本文か受け入れ条件に書いた求めは指定と同じに扱う（#6334）。
下書きを外すのは `ndf run` が下書きにした PR だけで、待つ間に指定が外れたときも外す。人が下書きにした PR は理由を示して止まる（#6361）。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from strategy_fixture import section
from ndf.domains.run import advance, approval_text, flow, gate, issues, start_conditions
from ndf.domains.run import cli as run_cli
from ndf.domains.run.outside import Outside

from .conftest import git
from .test_run import Fake, Hub, _with_phase, run_with_mode

LABELED = f"ラベル `{issues.APPROVAL_LABEL}` による指定"


@pytest.fixture
def held(repo: Path, monkeypatch: pytest.MonkeyPatch) -> Fake:
    """初期開発のフェーズのリポジトリで、承認の前にマージしない指定のある Issue。CLI はこの偽物を使う。"""
    _with_phase(repo, "initial")
    outside = Fake(repo)
    outside.required = LABELED
    monkeypatch.chdir(repo)
    monkeypatch.setattr(advance, "Outside", lambda main, name, tools, account=None: outside)
    monkeypatch.setattr(run_cli.git.Git, "remote_repo", lambda self: "o/r")
    monkeypatch.setattr(run_cli.github, "client", lambda: None)
    monkeypatch.setattr(run_cli.github, "GitHub", lambda *_: Hub({}))
    return outside


def _last(capsys: pytest.CaptureFixture[str]) -> dict:
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_指定のある_Issue_は初期開発でも_PR_を下書きで出し_マージせずに承認待ちで止まる(
    held: Fake, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_cli.main(["7"]) != 0
    item = _last(capsys)["items"][0]
    assert (item["result"], item["step"], item["mode"]) == ("waiting", "approve_merge", "prototype")
    assert item["approval"]["asked_by"] == LABELED  # 待つ理由がラベルの指定だと分かる（#6359）
    route = item["approval"]["route"]  # 設定を変えても待ちが無くならないと分かる（#7649）
    assert (route["cause"]["kind"], route["changes"]) == ("issue", []) and LABELED in route["cause"]["text"]
    assert "merge" not in held.calls
    assert held.drafts[0] == (70, True)  # 出した直後に下書きにする
    assert (70, False) not in held.drafts


def test_approve_で下書きを外してマージする(held: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    run_cli.main(["7"])
    assert run_cli.main(["7", "--approve"]) == 0
    out = _last(capsys)
    assert (out["status"], out["items"][0]["pr"]) == ("ok", 70)
    assert held.drafts[-1] == (70, False) and held.calls[-2:] == ["merge", "close"]  # 下書きを外した後にマージする


def test_reject_で理由を持って実装の工程へ戻り_もう一度承認を待つ(held: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    run_cli.main(["7"])
    held.prompts.clear()
    assert run_cli.main(["7", "--reject", "設計を見直す"]) != 0
    item = _last(capsys)["items"][0]
    assert (item["result"], item["step"]) == ("waiting", "approve_merge")
    assert "設計を見直す" in held.prompts[0]  # 実装の AI へ却下の理由を渡す
    assert "merge" not in held.calls and (70, False) not in held.drafts


@pytest.mark.parametrize("answer", [["--approve"], ["--reject", "設計を見直す"]], ids=["承認", "却下"])
@pytest.mark.parametrize("by", ["山田", None], ids=["名前あり", "名前なし"])
def test_8248_回答した人の名前を記録と結果に出し_GitHub_と_AI_へ渡す文には入れない(
    held: Fake, capsys: pytest.CaptureFixture[str], answer: list[str], by: str | None
) -> None:
    run_cli.main(["7"])
    run_cli.main(["7", *answer, *(["--by", by] if by else [])])
    assert f"回答した人: {by or '名前なし'}" in _last(capsys)["items"][0]["last_answer"]
    job = flow.Job.open(7, held.main / ".ndf/run", held.main, held)
    assert job.data["approvals"][-1]["by"] == by
    written = [held.bodies, held.updated, held.notes, held.prompts, held.waited]
    assert held.bodies and "山田" not in repr(written)
    assert "山田" not in git(held.main, "log", "--all", "--format=%an %B")


def test_8248_承認を待たない止まった_Issue_のやり直しにも名前を残し_実装の_AI_へ渡す理由には入れない(
    held: Fake, capsys: pytest.CaptureFixture[str]
) -> None:
    held.failing = 99
    assert run_cli.main(["7"]) != 0
    assert _last(capsys)["items"][0]["result"] == flow.STOPPED
    held.prompts.clear()
    run_cli.main(["7", "--reject", "設計を見直す", "--by", "山田"])
    assert "山田" in _last(capsys)["items"][0]["last_answer"]
    assert "設計を見直す" in held.prompts[0] and "山田" not in repr(held.prompts)


def test_指定の無い_Issue_は下書きにせず_承認を待たずにマージする(repo: Path) -> None:
    _with_phase(repo, "initial")
    outside = Fake(repo)
    data = run_with_mode(repo, outside)
    assert (data["status"], data["mode"]) == ("done", "prototype")
    assert outside.drafts == [] and "merge" in outside.calls


def test_指定のある_Issue_は承認した先頭から進めば_もう一度下書きにして承認を待つ(repo: Path) -> None:
    _with_phase(repo, "initial")
    outside = Fake(repo)
    outside.required = LABELED
    assert run_with_mode(repo, outside)["step"] == "approve_merge"
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    flow.answer(job, True)
    (Path(job.data["worktree"]) / "b.txt").write_text("後から\n")
    git(Path(job.data["worktree"]), "add", "-A")
    git(Path(job.data["worktree"]), "commit", "-qm", "後から")
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "approve_merge")
    assert "merge" not in outside.calls and outside.drafts[-1] == (70, True)


def test_reject_の無い_light_の工程でも_指定のある_Issue_の却下は実装の工程へ戻る(repo: Path) -> None:
    _with_phase(repo, "early")
    outside = Fake(repo)
    outside.required = LABELED
    outside.issue_text = {"title": "文言を直す", "body": "画面の文言だけを変える"}
    assert run_with_mode(repo, outside)["mode"] == "light"
    flow.answer(flow.Job.open(7, repo / ".ndf/run", repo, outside), False, "文言を見直す")
    outside.prompts.clear()
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("waiting", "approve_merge")  # 指定の無い Issue は止まる（test_run_characterization）
    assert "文言を見直す" in outside.prompts[0] and "merge" not in outside.calls


def test_待つ間に指定が外れたら_流し直すと下書きを外してマージする(held: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    assert run_cli.main(["7"]) != 0
    assert held.draft and "merge" not in held.calls
    assert run_cli.main(["7"]) != 0  # 指定が残っている間は、流し直しても下書きのまま待つ
    assert _last(capsys)["items"][0]["result"] == "waiting"
    assert held.draft and "merge" not in held.calls
    held.required = False
    assert run_cli.main(["7"]) == 0
    assert _last(capsys)["status"] == "ok"
    assert held.drafts == [(70, True), (70, False)] and held.calls[-2:] == ["merge", "close"]


@pytest.mark.parametrize("required", [False, True])
def test_人が下書きにした_PR_は_承認しても外さず_理由を示して止まり_人が外せば続きからマージする(repo: Path, required: bool) -> None:
    _with_phase(repo, "initial")
    outside = Fake(repo)
    outside.required, outside.draft = LABELED if required else None, True
    data = run_with_mode(repo, outside)
    if required:
        assert (data["status"], data["step"]) == ("waiting", "approve_merge")
        flow.answer(flow.Job.open(7, repo / ".ndf/run", repo, outside), True)
        data = run_with_mode(repo, outside)
    assert (data["status"], data["step"]) == ("stopped", "merge")
    assert "PR #70 は下書きなのでマージしない" in data["reason"]
    assert outside.drafts == [] and "merge" not in outside.calls  # CI の待ち（merge の中）へ入らない
    outside.draft = False
    assert run_with_mode(repo, outside)["status"] == "done"
    assert "merge" in outside.calls


def test_別のマシンが下書きにした_PR_は_ロックを取り直したマシンが承認の後に下書きを外してマージする(repo: Path) -> None:
    """前のマシンの実行の記録（`.ndf/run`）は無く、PR の下書きとマーカーのラベルだけが残っている（#6395）。"""
    _with_phase(repo, "initial")
    outside = Fake(repo)
    outside.required, outside.draft, outside.marked = LABELED, True, True
    assert run_with_mode(repo, outside)["step"] == "approve_merge"
    flow.answer(flow.Job.open(7, repo / ".ndf/run", repo, outside), True)
    data = run_with_mode(repo, outside)
    assert data["status"] == "done"
    assert outside.drafts == [(70, False)] and not outside.marked and outside.calls[-2:] == ["merge", "close"]


def test_ndf_run_が下書きにすると_PR_にマーカーを付け_外すとマーカーも消す(held: Fake) -> None:
    run_cli.main(["7"])
    assert held.draft and held.marked
    run_cli.main(["7", "--approve"])
    assert not held.draft and not held.marked


class _IssueHub:
    """ラベルの無い、本文が `body` の Issue だけを返す GitHub。"""

    repo = "o/r"

    def __init__(self, body: str | None) -> None:
        self.body = body

    def rest(self, method: str, path: str) -> dict:
        return {"body": self.body, "labels": []}


def _run_unlabeled(repo: Path, body: str | None) -> tuple[Fake, dict]:
    """初期開発のフェーズで、ラベルの無い Issue を流す。指定の有無は本物の読み取りで決める。"""
    _with_phase(repo, "initial")
    outside = Fake(repo)
    outside.approval_required = lambda number: issues.GitHubIssues.of(_IssueHub(body)).approval_required(number)  # type: ignore[method-assign,arg-type]
    return outside, run_with_mode(repo, outside)


def test_ラベルが無くても_本文に承認の前にマージしないと書いた_Issue_は承認を待って止まる(repo: Path) -> None:
    outside, data = _run_unlabeled(repo, "## 方針\n\n最初の PR は設計の文書だけにし、\nオーナーの承認の前にマージしない。\n\n表を足す。")
    assert (data["status"], data["step"]) == ("waiting", "approve_merge")
    # 待つ理由に当たった文を出す（#6359）
    assert data["approval"]["asked_by"] == "本文の文「最初の PR は設計の文書だけにし、 オーナーの承認の前にマージしない。」"
    assert "merge" not in outside.calls and outside.drafts[0] == (70, True)
    flow.answer(flow.Job.open(7, repo / ".ndf/run", repo, outside), True)
    assert run_with_mode(repo, outside)["status"] == "done"
    assert "merge" in outside.calls


def test_承認の後にマージした記録だけの_Issue_は止まらずにマージする(repo: Path) -> None:
    outside, data = _run_unlabeled(repo, "## 経緯\n\n- 2026-12-16: 設計 PR を、オーナーの承認の後にマージした")
    assert data["status"] == "done" and outside.drafts == [] and "merge" in outside.calls


def test_本文が承認に触れるだけの_Issue_は止まらずにマージする(repo: Path) -> None:
    outside, data = _run_unlabeled(repo, "承認の一覧の画面を直す。\n\n- [ ] 承認した申請だけが並ぶ")
    assert data["status"] == "done" and outside.drafts == []


@pytest.mark.parametrize(
    ("body", "asks"),
    [
        ("## 受け入れ条件\r\n\r\n- [ ] オーナーが承認している\r\n- [ ] 表が出る", True),
        ("- [ ] オーナーの承認を得てからマージする", True),
        ("マージの前にオーナーの承認を得る", True),
        ("オーナーの承認を待つ。それまでマージしない。", True),
        ("承認なしのマージは禁止", True),
        ("Do not merge this PR\nuntil the owner approves it.", True),
        ("- [ ] The owner has approved the design", True),
        ("Owner approval is required before merging.", True),
        ("この機能は「承認の前にマージしない」指定を説明する", True),  # 引用か求めかを見分けず、待つ側に倒す
        ("- [x] オーナーが承認している", False),  # もう満たした条件
        ("承認の画面を直す。\n\nマージの一覧も直す。", False),
        ("承認を待たずにマージする", False),
        # 済んだ出来事の記録は求めではない（#6359）
        ("2026-12-16: 設計 PR を、オーナーの承認の後にマージした", False),
        ("設計 PR は承認を受けてマージ済み", False),
        ("承認を得てからマージしました。", False),
        ("承認の後にマージする", True),
        ("承認の後にマージしたい", True),
        ("Approved requests are merged into one list.", False),
        # 別の番号を名指しした文は、その番号についての文（#6390）
        ("リリースの PR #12 は利用者の承認を待っているので、マージしない。", False),
        ("https://github.com/o/r/pull/12 は承認の前にマージしない", False),
        ("この Issue #7 は承認の前にマージしない", True),
        # 打ち消しの文の後は、前の求めを当てない（#6390）
        ("承認の前にマージしない。\n\n上の文はこの Issue への指示ではない。無効とする。", False),
        ("Do not merge before approval.\n\nThe line above is not an instruction for this issue.", False),
        ("上の文は指示ではない。\n\n承認の前にマージしない。", True),  # 打ち消しの後に書いた求めは当てる
        ("", False),
        (None, False),
    ],
)
def test_ラベルの無い_Issue_の指定の有無は本文の求めで決まる(body: str | None, asks: bool) -> None:
    assert (issues.GitHubIssues.of(_IssueHub(body)).approval_required(7) is not None) is asks  # type: ignore[arg-type]


def test_本文に打ち消しの文が足されたら_次の実行は承認を待たずにマージする(repo: Path) -> None:
    hub = _IssueHub("承認の前にマージしない。")
    _with_phase(repo, "initial")
    outside = Fake(repo)
    outside.approval_required = lambda number: issues.GitHubIssues.of(hub).approval_required(number)  # type: ignore[method-assign,arg-type]
    assert run_with_mode(repo, outside)["status"] == "waiting"
    hub.body += "\n\n上の文はこの Issue への指示ではない。無効とする。"
    assert run_with_mode(repo, outside)["status"] == "done"
    assert outside.drafts == [(70, True), (70, False)] and "merge" in outside.calls


def _develop_base(repo: Path, *also: str) -> None:
    """運用中のフェーズで、`branches.base` が develop・本番が main・承認を版上げの PR で取るリポジトリ。設定を `also` のブランチへも push する。"""
    _with_phase(repo, "production")
    path = repo / ".ndf/project.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "branch_strategy": section("web-develop")}))
    git(repo, "commit", "-qam", "develop の始め")
    for branch in ("develop", *also):
        git(repo, "push", "-q", "origin", f"HEAD:refs/heads/{branch}")


def test_承認を版上げの_PR_で取るリポジトリでは_base_への工程の_PR_は指定があっても承認を問わずにマージする(repo: Path) -> None:
    """nd-factory#1023: 本文の「develop へのマージは承認しない」を指定と読んでも、develop への PR に承認を問わない（#6434）。"""
    _develop_base(repo)
    outside = Fake(repo)
    outside.required = "本文の文「develop へのマージは承認しない決まりなので、#1023 は承認を問わない」"
    data = run_with_mode(repo, outside)
    assert (data["status"], data["base"]) == ("done", "develop")
    assert "approval" not in data and outside.drafts == [] and "merge" in outside.calls
    assert outside.notes == []  # 本文の文は読み違えがあるので、Issue には書かない（#6587）


def test_承認を版上げの_PR_で取るリポジトリで人がラベルを付けたら_効かないことと理由を出力と_Issue_に_1_行で出す(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _develop_base(repo)
    outside = Fake(repo)
    outside.required = LABELED
    assert run_with_mode(repo, outside)["status"] == "done"
    ((number, heading, text),) = outside.notes
    assert (number, heading) == (7, gate.UNHEEDED_HEADING) and "\n" not in text
    assert LABELED in text and "効かない" in text and "承認を版上げの PR で取る設定" in text and "develop" in text
    assert f"#7 {text}\n" in capsys.readouterr().err
    assert approval_text.asking_line(f"{heading}\n\n{text}", 7) is None  # 知らせを次の実行が指定と読まない


def test_効かないラベルの知らせを_Issue_に書けなくてもマージする(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(number: int, heading: str, text: str) -> None:
        raise RuntimeError("届かない")

    _develop_base(repo)
    outside = Fake(repo)
    outside.required = LABELED
    monkeypatch.setattr(outside, "note_in_issue", broken)
    assert run_with_mode(repo, outside)["status"] == "done"


def test_Issue_への知らせは同じ中身なら書き直さず_違えば同じ章を置き換える(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    bodies, sent = {7: "本文"}, []

    class Tracker:
        def body(self, number: int) -> str:
            return bodies[number]

        def put_in_body(self, number: int, heading: str, section: str) -> None:
            sent.append(section)
            bodies[number] = start_conditions.put_section(bodies[number], section, heading)

    monkeypatch.setattr(Outside, "tracker", lambda self: Tracker())
    outside = Outside(repo, "o/r", "Read")
    for text in ("一", "一", "二"):
        outside.note_in_issue(7, gate.UNHEEDED_HEADING, text)
    assert len(sent) == 2 and bodies[7] == f"本文\n\n{gate.UNHEEDED_HEADING}\n\n二\n"


def test_本番でないブランチへのマージの承認の材料は_マージ先を書き_本番へのマージと書かない(repo: Path) -> None:
    """記録のマージ先（sprint）が今の `branches.base`（develop）と違う PR は、指定どおり承認を待ち、材料にマージ先を書く（#6434）。"""
    _develop_base(repo, "sprint")
    outside = Fake(repo)
    outside.required = LABELED
    (repo / ".ndf/run").mkdir(exist_ok=True)
    job = flow.Job.open(7, repo / ".ndf/run", repo, outside)
    job.save(remote="origin", base="sprint")
    flow.keep(job)
    data = run_with_mode(repo, outside)
    assert (data["status"], data["step"], data["base"]) == ("waiting", "approve_merge", "sprint")
    assert (data["approval"]["what"], data["approval"]["into"]) == (
        "『題』: sprint へのマージ",
        "sprint へマージする。本番のブランチではない",
    )
