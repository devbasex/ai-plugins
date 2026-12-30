"""実装の後に整えた設計書の章と画面モック（#7279）: 整うまで PR を出さず、本番へ入れる前の 1 回の承認の材料に Issue ごとに並べる。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional

import git_sandbox
import pytest
from ndf import contracts
from ndf.domains.queue.world import World
from ndf.domains.run import approved_design, design_ahead, design_docs, design_judge, design_rows, flow, report
from ndf.domains.run import cli as run_cli
from ndf.domains.run import release as run_release
from ndf.domains.run.ai import Failed
from ndf.domains.run.approved_design import ApprovedDesign
from ndf.domains.run.outside import ANSWER_SCHEMA, Answer

from . import test_run_release
from .conftest import git
from .test_run import Fake, _with_phase, approved_at, drive, run_with_mode
from .test_run_docs_after_review import DOC, docs_repo  # noqa: F401

made = test_run_release.made  # 1.2.3 を出した後に #5 が入ったリポジトリと偽の GitHub
SHOT = "docs/app/mock/issue-7-list.png"
DESIGN, DRAFT_MOCK = "docs/app/design.md", "issues/7/mock/list--pc.png"
CHAPTER = {"path": DOC, "chapter": "one", "change": "一覧を絞り込めるようにした"}
TIDY = {"chapters": [CHAPTER], "no_chapters": None, "screen_changed": True, "mocks": [{"path": SHOT, "screen": "一覧（初期）"}]}
LOST = "docs/app/lost"  # AI が書いたと返すだけで、書かないファイルのパスの先頭
MANUAL_SHOT, MOCK_BYTES = "docs/app/manual/list.png", b"1\n"  # マニュアルの画像と、`Tidies` が 1 回目に書く画面モックの中身
UNTIDY = {**TIDY, "mocks": []}


@pytest.fixture(autouse=True)
def _design_first_off() -> None:
    """conftest の同じ名前の fixture を上書きし、設計書か画面モックを先に作るかの判定を止めない。"""


def _toggle(main: Path, on: bool = True) -> None:
    features = {design_judge.FEATURE: on}
    (main / ".ndf/settings.json").write_text(json.dumps({"version": 1, "features": features}), encoding="utf-8")


class Tidies(Fake):
    """文書の AI が `answers` を順に返す（尽きたら最後のもの）。返す前に、回答が挙げたファイルと `edits` を書く。"""

    def __init__(self, main: Path, *answers: Optional[dict[str, Any]]) -> None:
        super().__init__(main)
        self.answers = list(answers)
        self.edits: dict[str, bytes] = {}
        self.removes: tuple[str, ...] = ()  # 2 回目より後の文書の AI（直す工程）が消すファイル
        self.docs_asked: list[str] = []

    def ask(self, prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Answer:
        answer = super().ask(prompt, worktree, step, env)
        if step["prompt"] != "docs.md":
            return answer
        self.docs_asked.append(prompt)
        told = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        rows = [] if told is None else [*told["chapters"], *told["mocks"]]
        made_files = {row["path"]: f"{len(self.docs_asked)}\n".encode() for row in rows if not row["path"].startswith(LOST)}
        for path, content in (made_files | self.edits).items():
            (worktree / path).parent.mkdir(parents=True, exist_ok=True)
            (worktree / path).write_bytes(content)
        for path in self.removes if len(self.docs_asked) > 1 else ():
            (worktree / path).unlink(missing_ok=True)
        return answer._replace(design_docs=told)


def _status(main: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> dict[str, Any]:
    """`--status` の承認の材料。出力は conftest がコントラクトのスキーマと照らす。"""
    monkeypatch.chdir(main)
    capsys.readouterr()
    assert run_cli.main(["--status"]) == 0
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])["items"][0]["approval"]


def _approved_body(main: Path) -> str:
    """設計書と画面モックを main へ入れ、そのコミットを承認した設計とする Issue の本文。"""
    for path, content in {DESIGN: "決めたこと: 一覧に出す\n変わらない所\n".encode(), DRAFT_MOCK: b"\x89PNG\x00old"}.items():
        (main / path).parent.mkdir(parents=True, exist_ok=True)
        (main / path).write_bytes(content)
    git(main, "add", "-A")
    git(main, "commit", "-qm", "設計")
    git(main, "push", "-q")
    design = ApprovedDesign("https://github.com/o/r/pull/8", git(main, "rev-parse", "HEAD").strip(), (DESIGN, DRAFT_MOCK))
    return f"本文\n\n{approved_design.HEADING}\n\n{approved_design.design_lines(design)}\n"


def test_整った設計書の章と画面モックを返せば_1_回で_PR_を出す(docs_repo: Path) -> None:  # noqa: F811
    _toggle(docs_repo)
    outside = Tidies(docs_repo, TIDY)
    data = drive(docs_repo, outside)
    assert data["status"] == "done", data["reason"]
    assert len(outside.docs_asked) == 1 and data[design_docs.KEY]["told"] == TIDY
    answered = {"summary": "", "pr_title": "", "blocked": None, "unmet": [], "unmet_code": False, "approval_material": None}
    assert contracts.schema_errors({**answered, "design_docs": TIDY}, ANSWER_SCHEMA) == []


@pytest.mark.parametrize(
    "untidy",
    [None, UNTIDY, {**TIDY, "chapters": []}, {**TIDY, "chapters": [{**CHAPTER, "path": f"{LOST}.md"}]}],
    ids=["結果が無い", "画面が変わるのにモックが無い", "章も理由も無い", "書いたと返したファイルが無い"],
)
def test_整っていなければ_文書を直す工程へ渡し_整ってから_PR_を出す(docs_repo: Path, untidy: Optional[dict]) -> None:  # noqa: F811
    _toggle(docs_repo)
    outside = Tidies(docs_repo, untidy, TIDY)
    data = drive(docs_repo, outside)
    assert data["status"] == "done", data["reason"]
    assert len(outside.docs_asked) == 2 and outside.calls.count("pr") == 1


def test_後の直しが整えた結果を返さなければ_前に整えた結果が記録に残る(docs_repo: Path) -> None:  # noqa: F811
    """現状固定（#7304）。根拠は今の実装の出力。"""
    _toggle(docs_repo)
    outside = Tidies(docs_repo, TIDY, None)
    outside.merge_errors = [Failed("CI が落ちた", "## docs: failure\n用語の誤り")]
    data = drive(docs_repo, outside)
    assert (data["status"], len(outside.docs_asked), data[design_docs.KEY]["told"]) == ("done", 2, TIDY), data["reason"]


def _mock_removed_in_ci_repair(main: Path, *others: tuple[str, bytes]) -> tuple[Tidies, dict[str, Any]]:
    """PR を出した後の CI の失敗を、画面モックを消して直した実行。`others` は、この変更に入っているほかの画像。"""
    _toggle(main)
    outside = Tidies(main, TIDY, None)
    outside.edits, outside.removes = dict(others), (SHOT,)
    outside.merge_errors = [Failed("CI が落ちた", "## docs: failure\n同じ中身の画像が 2 か所にある")]
    return outside, drive(main, outside)


def test_CI_の直しで画面モックを消しても_同じ中身の画像がこの変更にあれば_そのパスを画面モックとして通る(docs_repo: Path) -> None:  # noqa: F811
    outside, data = _mock_removed_in_ci_repair(docs_repo, ("docs/app/manual/other.png", b"other"), (MANUAL_SHOT, MOCK_BYTES))
    assert (data["status"], len(outside.docs_asked)) == ("done", 2), data["reason"]
    assert data[design_docs.KEY]["told"] == {**TIDY, "mocks": [{**TIDY["mocks"][0], "path": MANUAL_SHOT}]}


def test_CI_の直しで画面モックを消し_同じ中身の画像がこの変更に無ければ_足りないパスを理由に出して止まる(docs_repo: Path) -> None:  # noqa: F811
    (docs_repo / "docs/app/before.png").write_bytes(MOCK_BYTES)  # 同じ中身でも、この変更が足したものではない
    git(docs_repo, "add", "-A")
    git(docs_repo, "commit", "-qm", "前からある画像")
    git(docs_repo, "push", "-q")
    _, data = _mock_removed_in_ci_repair(docs_repo, (MANUAL_SHOT, b"other"))
    assert (data["status"], data["step"]) == ("stopped", "check_docs")
    assert SHOT in data["reason"]


def test_停止理由と_status_に_足りないパスを_3_件まで出す(
    docs_repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _toggle(docs_repo)
    lost = [f"{LOST}-{n}.png" for n in range(4)]
    outside = Tidies(docs_repo, {**TIDY, "mocks": [{"path": path, "screen": "一覧"} for path in lost]})
    data = drive(docs_repo, outside)
    monkeypatch.chdir(docs_repo)
    capsys.readouterr()
    assert run_cli.main(["--status"]) == 0
    shown = json.loads(capsys.readouterr().out.strip().splitlines()[-1])["items"][0]["reason"]
    for reason in (data["reason"], shown):
        assert [path in reason for path in lost] == [True, True, True, False]


def test_整わないままなら_PR_もマージもせずに止まる(docs_repo: Path) -> None:  # noqa: F811
    _toggle(docs_repo)
    outside = Tidies(docs_repo, UNTIDY)
    assert drive(docs_repo, outside)["status"] == "stopped"
    assert not {"pr", "merge"} & set(outside.calls)


def test_文書の一式が無いリポジトリでも整えさせ_理由があれば設計書を直さなくてよい(repo: Path) -> None:
    _toggle(repo)
    outside = Tidies(repo, {"chapters": [], "no_chapters": "設計の文書が無い", "screen_changed": False, "mocks": []})
    data = drive(repo, outside)
    assert (data["status"], len(outside.docs_asked)) == ("done", 1), data["reason"]


def test_マージの承認の材料に設計書の章と画面モックが並び_承認は_1_回で済む(
    docs_repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _with_phase(docs_repo, "early")
    _toggle(docs_repo)
    outside = Tidies(docs_repo, TIDY)
    assert run_with_mode(docs_repo, outside)["step"] == "approve_merge"
    got = _status(docs_repo, monkeypatch, capsys)
    [row] = got["designs"]
    at = f"https://github.com/o/r/blob/{got['head']}"
    assert (row["state"], row["issue"], row["pr"], row["title"]) == ("known", 7, 70, "直す")
    assert row["chapters"] == [{**CHAPTER, "url": f"{at}/{DOC}"}]
    assert row["mocks"] == [{**TIDY["mocks"][0], "url": f"{at}/{SHOT}"}]
    assert approved_at(docs_repo, outside, "approve_merge")["status"] == "done"


def test_承認した設計から変わった所だけを示し_ほかの_Issue_が変えた所は数えない(
    docs_repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _with_phase(docs_repo, "early")
    _toggle(docs_repo)
    body = _approved_body(docs_repo)
    other = "決めたこと: 一覧に出す\n変わらない所\n\n\n\nほかの Issue が足した所\n"
    (docs_repo / DESIGN).write_text(other)
    git(docs_repo, "commit", "-qam", "ほかの Issue")
    git(docs_repo, "push", "-q")
    outside = Tidies(docs_repo, UNTIDY)  # 承認した Issue では、変わった所だけを見る
    outside.issue_text = {"title": "直す", "body": body}
    outside.edits = {DESIGN: other.replace("一覧に出す", "一覧と詳細に出す").encode(), DRAFT_MOCK: b"\x89PNG\x00new"}
    assert run_with_mode(docs_repo, outside)["step"] == "approve_merge"
    [row] = _status(docs_repo, monkeypatch, capsys)["designs"]
    assert row["approved"]["pull"] == "https://github.com/o/r/pull/8" and not {"chapters", "mocks"} & set(row)
    text, mock = row["changes"]
    assert (text["path"], mock["path"], mock["removed"]) == (DESIGN, DRAFT_MOCK, False)
    assert "+決めたこと: 一覧と詳細に出す" in text["diff"] and "+ほかの Issue" not in text["diff"]


def test_承認した設計から変わっていなければ_無いと示す(
    docs_repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _with_phase(docs_repo, "early")
    _toggle(docs_repo)
    outside = Tidies(docs_repo, UNTIDY)
    outside.issue_text = {"title": "直す", "body": _approved_body(docs_repo)}
    run_with_mode(docs_repo, outside)
    [row] = _status(docs_repo, monkeypatch, capsys)["designs"]
    assert (row["state"], "changes" in row) == ("none", False)


def test_トグルが_Off_なら_整えさせず_マージの承認の材料も変わらない(
    docs_repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _with_phase(docs_repo, "early")
    _toggle(docs_repo, on=False)
    outside = Tidies(docs_repo, UNTIDY)
    data = run_with_mode(docs_repo, outside)
    assert (data["step"], design_docs.KEY in data) == ("approve_merge", False)
    assert "designs" not in _status(docs_repo, monkeypatch, capsys)
    assert "design_docs に次を書く" not in outside.docs_asked[0]


def test_light_では整えさせず_承認の材料に_工程を持たないと示す(
    docs_repo: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _with_phase(docs_repo, "early")
    _toggle(docs_repo)
    outside = Tidies(docs_repo, UNTIDY)
    outside.issue_text = {"title": "文言を直す", "body": "文言だけ"}
    assert run_with_mode(docs_repo, outside)["step"] == "approve_merge"
    assert [r["state"] for r in _status(docs_repo, monkeypatch, capsys)["designs"]] == ["none"]


def _asked_release(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch, on: bool) -> dict[str, Any]:
    """#5・#6・#8 が入る版上げを、承認で止めたときの材料。#5 は設計の承認を取っていない Issue、#6 は取った Issue、#8 は記録が無い。"""
    World(1).require_release_approval(str(made.work))
    git_sandbox.sh(made.work, "commit", "-q", "--allow-empty", "-m", "Merge pull request #6 from o/faster")
    git_sandbox.sh(made.work, "commit", "-q", "--allow-empty", "-m", "Merge pull request #8 from o/hand")
    git_sandbox.sh(made.work, "push", "-q", "origin", "main")
    _toggle(made.work, on)
    changes = [{"path": DESIGN, "removed": True, "diff": "-一覧に出す"}]
    approved = {"approved": {"pull": "https://github.com/o/r/pull/3", "commit": "a" * 40}, "changes": changes}
    records = [
        {**flow.first_record(issue), "pr": pr, "mode": "prototype", design_docs.KEY: {"title": f"題 {issue}", **note}}
        for issue, pr, note in ((50, 5, {"told": TIDY}), (60, 6, {"told": None, **approved}))
    ]
    monkeypatch.setattr(report, "issue_records", lambda folder, numbers=(): records)
    with pytest.raises(run_release.ApprovalWaiting) as held:
        run_release.release("patch", made.work)
    return held.value.approval


def test_リリースの承認の材料に_Issue_ごとの設計書と画面モックが並び_承認は_1_回で済む(
    made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    got = _asked_release(made, monkeypatch, on=True)
    rows = {row["pr"]: row for row in got["designs"]}
    assert contracts.schema_errors({"designs": got["designs"]}, "schemas/approval-material.schema.json") == []
    assert (rows[5]["issue"], rows[5]["title"], rows[5]["mocks"][0]["url"]) == (
        50,
        "題 50",
        f"https://github.com/o/r/blob/{got['head']}/{SHOT}",
    )
    assert [c["url"] for c in rows[6]["changes"]] == [f"https://github.com/o/r/blob/{'a' * 40}/{DESIGN}"] and "mocks" not in rows[6]
    assert rows[8]["state"] == "unavailable"
    assert run_release.release("patch", made.work, approve=True)["version"] == "1.2.4"


def test_トグルが_Off_なら_リリースの承認の材料は変わらない(made: SimpleNamespace, monkeypatch: pytest.MonkeyPatch) -> None:
    assert "designs" not in _asked_release(made, monkeypatch, on=False)


def test_設計だけの_PR_は_整えた記録が無くても_取れなかったと示さない() -> None:
    record = {"issue": 7, "pr": 70, "mode": "standard", design_ahead.DRAWING: True}
    (row,) = design_rows.release_rows("o/r", "a" * 40, [70], [record])[design_rows.DESIGNS]
    assert (row["state"], "設計の承認で確かめる" in row["detail"]) == ("none", True)


@pytest.mark.parametrize(
    ("note", "want"),
    [
        (
            {"approved": {"commit": "c" * 40}, "failed": "差分を読めない"},
            {"approved": {"commit": "c" * 40}, "state": "unavailable", "reason": "差分を読めない"},
        ),
        ({"told": None}, {"state": "unavailable", "reason": "AI の回答に無い"}),
        (
            {"told": {"chapters": [], "mocks": [], "no_chapters": "画面も設計も変わらない"}},
            {"state": "none", "detail": "画面も設計も変わらない"},
        ),
    ],
    ids=["approved-unread", "not-told", "nothing-to-fix"],
)
def test_示す章の無い_Issue_は_無いか取れなかったかを理由とともに示す(note: dict[str, Any], want: dict[str, Any]) -> None:
    """現状固定（#7395）。"""
    record = {"issue": 7, "pr": 70, "mode": "standard", design_docs.KEY: {"title": "題", **note}}
    (row,) = design_rows.release_rows("o/r", "a" * 40, [70], [record])[design_rows.DESIGNS]
    assert row == {"issue": 7, "pr": 70, "title": "題", **want}
