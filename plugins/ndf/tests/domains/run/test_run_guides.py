"""文書の工程が書くテスト手順書とマニュアル（#7193）: 書くかどうか・既にあるものを直すこと・事情を知らない AI に読ませて直す回数・PR に残す行。"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import pytest
from ndf.domains.run import flow, guide_parts, guide_review, guides, human_guide
from ndf.domains.run.outside import Answer, Failed
from ndf.domains.run.spend import Spend

from .conftest import git
from .test_run import Fake, drive
from .test_run_docs_after_review import docs_repo  # noqa: F401

PROCEDURE, MANUAL = "docs/app/test-procedure/search.md", "docs/app/manual/search.md"
GAP = {"path": MANUAL, "headings": [guide_parts.TOP], "body": "どのボタンを押すか分からない"}


def _guide(kind: str, path: str) -> dict[str, Any]:
    return {"kind": kind, "path": path, "purpose": "秘めた意図", "steps": ["絞り込みを押す"], "good": "件数が減る"}


class Guides(Fake):
    """画面か操作を変えたかを `changed` で返し、文書の工程で `writes`（種類 → パス）を書く AI。`gaps` は比べるたびの伝わらなかった所。"""

    def __init__(self, main: Path, changed: Optional[bool], writes: dict[str, str]) -> None:
        super().__init__(main)
        self.changed, self.writes = changed, writes
        self.reason: Optional[str] = None
        self.no_capture: Optional[str] = None
        self.gaps: list[list[dict[str, Any]]] = []
        self.reads: list[tuple[str, list[str]]] = []  # 読む AI へ渡した指示と、その場所にあったファイル
        self.compared: list[str] = []
        self.docs_asked: list[str] = []
        self.text = "新しい操作\n\n![一覧の画面](images/list.png)\n"  # 書く文書の中身
        self.fixed: list[str] = []
        self.pushed: dict[str, str] = {}  # PR を出したときの作業ブランチの、2 つの文書の保存先のファイルと中身

    def ask(self, prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Answer:
        if step["prompt"] == "fix_guides.md":
            self.fixed.append(prompt)
            (worktree / MANUAL).write_text(f"直した {len(self.fixed)}\n")
            return Answer("直した", "題", Spend())
        answer = super().ask(prompt, worktree, step, env)
        if step["prompt"] != "docs.md":
            return answer._replace(operation_changed=self.changed)
        self.docs_asked.append(prompt)
        for path in self.writes.values():
            (worktree / path).parent.mkdir(parents=True, exist_ok=True)
            (worktree / path).write_text(self.text)
            (worktree / path).parent.joinpath("images").mkdir(exist_ok=True)
            (worktree / path).parent.joinpath("images/list.png").write_bytes(b"\x89PNG\x00\xff")
        written = [_guide(kind, path) for kind, path in self.writes.items()]
        return answer._replace(guides={"written": written, "reason": self.reason, "no_capture": self.no_capture})

    def create_pr(self, branch: str, *args: Any) -> int:
        names = git(self.main, "ls-tree", "-r", "--name-only", f"origin/{branch}", "docs/app/manual/", "docs/app/test-procedure/")
        self.pushed = {n: git(self.main, "show", f"origin/{branch}:{n}") if n.endswith(".md") else "" for n in names.splitlines()}
        return super().create_pr(branch, *args)

    def decide(self, prompt: str, cwd: Path, step: object, schema: str) -> tuple:
        if schema.endswith("read_guides.schema.json"):
            self.reads.append((prompt, sorted(p.relative_to(cwd).as_posix() for p in cwd.rglob("*") if p.is_file())))
            return {"purpose": "読んだ回答", "steps": [], "good": "分からない", "unclear": []}, Spend(), None
        if schema.endswith("compare_guides.schema.json"):
            self.compared.append(prompt)
            return {"gaps": self.gaps.pop(0) if self.gaps else []}, Spend(), None
        return super().decide(prompt, cwd, step, schema)


BOTH = {"テスト手順書": PROCEDURE, "マニュアル": MANUAL}


@pytest.mark.parametrize("kind", ["テスト手順書", "マニュアル"])
def test_画面か操作に変更があれば_文書の一式が無くても文書の工程が書き_同じ_PR_に入る(repo: Path, kind: str) -> None:
    outside = Guides(repo, True, {kind: BOTH[kind]})
    outside.reason, outside.no_capture = "もう一方に当たる変更が無い", "ブラウザーが無い"
    data = drive(repo, outside)
    assert data["status"] == "done", data["reason"]
    assert len(outside.docs_asked) == 1
    assert BOTH[kind] in outside.pushed
    body = outside.bodies[0]
    assert f"- {kind}: `{BOTH[kind]}`" in body
    assert "書かなかったものの理由: もう一方に当たる変更が無い" in body and "画面のキャプチャは取れなかった: ブラウザーが無い" in body
    assert "事情を知らない AI に読ませた: 1 回。伝わらない所は無い" in body


def test_一式の無いリポジトリで画面も操作も変えていなければ_文書の_AI_も読む_AI_も呼ばず_理由を_PR_に_1_行で残す(repo: Path) -> None:
    outside = Guides(repo, False, {})
    data = drive(repo, outside)
    assert (data["status"], outside.docs_asked, outside.reads, outside.compared) == ("done", [], [], [])
    assert (
        "テスト手順書とマニュアル: 書いていない（コードを書いた AI が、画面と人の操作する手順を変えたと返していない）\n"
        in outside.bodies[0]
    )


def test_文書の_AI_がどちらの変更も無いと決めたら_読む_AI_を呼ばず_理由を_PR_に_1_行で残す(docs_repo: Path) -> None:  # noqa: F811
    outside = Guides(docs_repo, False, {})
    outside.reason = "中の作りだけの\n変更"
    data = drive(docs_repo, outside)
    assert (data["status"], len(outside.docs_asked), outside.reads, outside.compared) == ("done", 1, [], [])
    assert "テスト手順書とマニュアル: 書いていない（中の作りだけの 変更）\n" in outside.bodies[0]


def test_既にあるマニュアルは_文書の_AI_に示してそれを直させ_古い説明を残さない(docs_repo: Path) -> None:  # noqa: F811
    (docs_repo / MANUAL).parent.mkdir(parents=True)
    (docs_repo / MANUAL).write_text("古い操作\n")
    git(docs_repo, "add", "-A")
    git(docs_repo, "commit", "-m", "マニュアル")
    git(docs_repo, "push")
    outside = Guides(docs_repo, True, {"マニュアル": MANUAL})
    assert drive(docs_repo, outside)["status"] == "done"
    assert f"## 既にあるもの\n\n- {MANUAL}\n" in outside.docs_asked[0]
    assert sorted(outside.pushed) == ["docs/app/manual/images/list.png", MANUAL] and "古い操作" not in outside.pushed[MANUAL]


def test_読む_AI_には文書_1_本と画像だけを渡し_意図は比べる_AI_にだけ渡す(docs_repo: Path) -> None:  # noqa: F811
    outside = Guides(docs_repo, True, BOTH)
    outside.issue_text = {"title": "Issue の題", "body": "Issue の経緯"}
    assert drive(docs_repo, outside)["status"] == "done"
    assert len(outside.reads) == 2
    for prompt, files in outside.reads:
        assert "新しい操作" in prompt and files == ["images/list.png"]
        assert not any(word in prompt for word in ("Issue の題", "Issue の経緯", "秘めた意図", "diff --git", PROCEDURE, MANUAL))
    assert len(outside.compared) == 1 and "秘めた意図" in outside.compared[0] and "読んだ回答" in outside.compared[0]


def test_文の決まりは書く_AI_と読む_AI_の両方へ渡し_手順の見出しは人の確認の行と同じにする(docs_repo: Path) -> None:  # noqa: F811
    outside = Guides(docs_repo, True, {"マニュアル": MANUAL})
    drive(docs_repo, outside)
    rules = flow.contracts.load_text(flow.definition_file("guide_rules.md")).strip()
    assert rules in outside.docs_asked[0] and rules in outside.reads[0][0]
    assert all(h in human_guide.FORM and h in outside.docs_asked[0] for h in human_guide.HEADINGS)


def test_人の確認の行は_同じ文の見出しがあるテスト手順書の場所を添えて残す(docs_repo: Path) -> None:  # noqa: F811
    guide = human_guide.Guide("https://example.com/list", "押す", "減る", "スマートフォン")
    rows = [human_guide.with_guide(f"human: {what}", guide) for what in ("新しい操作", "別の操作")]
    outside = Guides(docs_repo, True, BOTH)
    outside.unmet = tuple(rows)
    outside.text = "# 手順書\n\n## 新しい操作\n"
    data = drive(docs_repo, outside)
    pointed = human_guide.with_guide("human: 新しい操作", guide._replace(procedure=f"{PROCEDURE}#新しい操作"))
    assert data["unmet"] == [pointed, rows[1]] and outside.waited == [(7, [pointed, rows[1]])]
    assert pointed in outside.bodies[0]


def test_伝わらない所は直して読ませ直し_伝わったら終わる(docs_repo: Path) -> None:  # noqa: F811
    outside = Guides(docs_repo, True, {"マニュアル": MANUAL})
    outside.gaps = [[GAP]]
    data = drive(docs_repo, outside)
    assert (data["status"], len(outside.reads), len(outside.fixed)) == ("done", 2, 1)
    assert GAP["body"] in outside.fixed[0] and "直した 1" in outside.reads[1][0]
    assert outside.pushed[MANUAL] == "直した 1\n"
    assert f"`{MANUAL}`: {GAP['body']} → 直した" in outside.bodies[0]


def test_読ませて直すのは上限の回数までで_残った指摘は止まらずに_PR_に残る(docs_repo: Path) -> None:  # noqa: F811
    outside = Guides(docs_repo, True, {"マニュアル": MANUAL})
    outside.gaps = [[GAP]] * 9
    data = drive(docs_repo, outside)
    most = next(s for s in flow.load("prototype")["steps"] if s["id"] == "read_guides")["rounds"]
    assert (data["status"], len(outside.reads), len(outside.fixed)) == ("done", most, most - 1)
    assert f"事情を知らない AI に読ませた: {most} 回" in outside.bodies[0]
    assert f"{GAP['body']} → 直さずに残した" in outside.bodies[0]


class Changing(Guides):
    """実装と直しのたびにコードを変え、文書の工程のたびに違う中身の文書を書く AI。"""

    def ask(self, prompt: str, worktree: Path, step: Any, env: Optional[dict] = None) -> Answer:
        if step["prompt"] in ("build.md", "fix.md"):
            (worktree / "a.txt").write_text(prompt)
        self.text = f"{len(self.docs_asked)} 回目の操作\n"
        return super().ask(prompt, worktree, step, env)


def test_CI_の失敗を直して文書が書き直されても_読ませた文書は読ませ直さず_前の指摘を_PR_に残す(docs_repo: Path) -> None:  # noqa: F811
    outside = Changing(docs_repo, True, {"マニュアル": MANUAL})
    outside.gaps = [[GAP]]
    outside.merge_errors = [Failed("CI が落ちた", "ログ")]
    data = drive(docs_repo, outside)
    assert (data["status"], data["repairs"], len(outside.docs_asked)) == ("done", 1, 2)
    assert (len(outside.reads), len(outside.compared)) == (2, 2)  # 直す前の、読む → 直す → 読み直すの分だけ
    assert [(g["body"], g["fixed"]) for g in data["guides"]["read"]["gaps"]] == [(GAP["body"], True)]


def test_CI_の失敗を直した後に増えた文書は_その_1_本だけを読ませる(docs_repo: Path) -> None:  # noqa: F811
    outside = Changing(docs_repo, True, {"マニュアル": MANUAL})
    outside.merge_errors = [Failed("CI が落ちた", "ログ")]
    create_pr = outside.create_pr

    def add_procedure(*args: Any) -> int:
        outside.writes = BOTH
        return create_pr(*args)

    outside.create_pr = add_procedure  # type: ignore[method-assign]
    data = drive(docs_repo, outside)
    assert (data["status"], len(outside.docs_asked), len(outside.reads)) == ("done", 2, 2)
    assert PROCEDURE in outside.compared[1] and MANUAL not in outside.compared[1]
    assert sorted(data["guides"]["read"]["seen"]) == sorted([MANUAL, PROCEDURE])


def test_実装からやり直したら_読ませた文書も読ませ直す(docs_repo: Path) -> None:  # noqa: F811
    outside = Changing(docs_repo, True, {"マニュアル": MANUAL})
    finding = {"severity": "critical", "aspect": "code", "path": MANUAL, "line": 1, "body": "全件を消す"}
    outside.doc_answer = {"findings": [finding], "back": "build", "back_reason": "作り方が違う"}
    data = drive(docs_repo, outside)
    assert (data["status"], len(outside.docs_asked), len(outside.reads)) == ("done", 2, 2)


def test_書いたと返されたファイルが無ければ_書いたものに数えず_PR_に残す(docs_repo: Path) -> None:  # noqa: F811
    outside = Guides(docs_repo, True, {"マニュアル": MANUAL})
    (docs_repo / ".gitignore").write_text("/docs/app/manual/\n")
    git(docs_repo, "add", "-A")
    git(docs_repo, "commit", "-m", "除外")
    git(docs_repo, "push")
    data = drive(docs_repo, outside)
    assert (data["status"], outside.reads) == ("done", [])
    assert f"書いていない（{MANUAL} は、書いたと返されたが Git の管理の中に無い）" in outside.bodies[0]


OTHER_GAP = {"path": PROCEDURE, "headings": [guide_parts.TOP], "body": "どの画面を開くか分からない"}
IMAGE = "docs/app/manual/images/list.png"


def _row(gap: dict[str, Any], fixed: bool) -> dict[str, Any]:
    """指摘 `gap` が記録に残る形。"""
    return {"path": gap["path"], "body": gap["body"], "fixed": fixed}


class Rerun:
    """`read_guides` の工程だけを、前の記録を引き継いで何度も流す手。`written` の順は手順書・マニュアル。"""

    def __init__(self, repo: Path) -> None:
        self.repo, self.outside = repo, Guides(repo, True, BOTH)
        for path, text in ((PROCEDURE, "手順書の中身\n"), (MANUAL, "マニュアルの中身\n\n![一覧](images/list.png)\n")):
            (repo / path).parent.mkdir(parents=True)
            (repo / path).write_text(text)
        (repo / IMAGE).parent.mkdir()
        (repo / IMAGE).write_bytes(b"old")
        self.job = flow.Job(7, repo / ".ndf/run", repo, self.outside, flow.first_record(7))
        written = [_guide(kind, path) for kind, path in BOTH.items()]
        self.job.data.update(worktree=str(repo), remote="origin", base=git(repo, "branch", "--show-current").strip())
        self.job.data[guides.KEY] = {"written": written, "reason": "", "no_capture": None, "read": None}
        self.step = next(s for s in flow.load("prototype")["steps"] if s["id"] == "read_guides")

    def run(self) -> list[str]:
        """工程を 1 回流し、その間に読ませた文書のパス。"""
        self.outside.reads.clear()
        self.job.data["times"] = [{}]
        guide_review.read_guides(self.job, self.step, None)
        return [PROCEDURE if "手順書の中身" in prompt else MANUAL for prompt, _ in self.outside.reads]

    @property
    def found(self) -> dict[str, Any]:
        return self.job.data[guides.KEY]

    @property
    def skipped(self) -> bool:
        return "skipped" in self.job.data["times"][-1]


@pytest.fixture
def rerun(repo: Path) -> Rerun:
    return Rerun(repo)


def test_2_回目は直した文書だけを読ませ_直していない文書は_1_回目の結果を残す(rerun: Rerun) -> None:
    rerun.outside.gaps = [[GAP, OTHER_GAP]]  # 直す AI はマニュアルだけを変える
    assert rerun.run() == [PROCEDURE, MANUAL, MANUAL]
    assert PROCEDURE not in rerun.outside.compared[1]
    assert rerun.found["read"]["gaps"] == [_row(GAP, True), _row(OTHER_GAP, False)]


def test_実行し直しても_何も変わっていなければ_AI_を呼ばずに省く(rerun: Rerun) -> None:
    rerun.run()
    before = rerun.found
    assert (rerun.run(), rerun.skipped, len(rerun.outside.compared)) == ([], True, 1)
    assert rerun.found == before


def test_実行し直すと_中身の変わった文書だけを読み_読み直さない文書の直していない指摘は残る(rerun: Rerun) -> None:
    rerun.outside.gaps = [[OTHER_GAP]]
    rerun.step = {**rerun.step, "rounds": 1}
    rerun.run()
    (rerun.repo / MANUAL).write_text("書き直した\n")
    assert rerun.run() == [MANUAL]
    assert rerun.found["read"]["gaps"] == [_row(OTHER_GAP, False)]
    assert OTHER_GAP["body"] in guide_review.guides_note(rerun.job.data)


@pytest.mark.parametrize("changed", [{"purpose": "別の狙い"}, {"steps": ["別の手順"]}, {"good": "別のよい状態"}])
def test_意図だけが変わった文書も読み直す(rerun: Rerun, changed: dict[str, Any]) -> None:
    rerun.run()
    rerun.found["written"][1].update(changed)
    assert rerun.run() == [MANUAL]


def test_貼った画像だけが変わった文書も読み直す(rerun: Rerun) -> None:
    rerun.run()
    (rerun.repo / IMAGE).write_bytes(b"new")
    assert rerun.run() == [MANUAL]


@pytest.mark.parametrize("kind", ["repairs", "conflicts", "docs_repairs"])
def test_直して戻ったときは変わった文書も読み直さず_その後に直さず変わった文書は読み直す(rerun: Rerun, kind: str) -> None:
    rerun.outside.gaps = [[OTHER_GAP]]
    rerun.step = {**rerun.step, "rounds": 1}
    rerun.run()
    rerun.job.data[kind] += 1
    (rerun.repo / MANUAL).write_text("直しで変わった\n")
    assert (rerun.run(), rerun.skipped) == ([], True)
    assert rerun.found["read"]["gaps"] == [_row(OTHER_GAP, False)]
    (rerun.repo / MANUAL).write_text("直しの後に変わった\n")
    assert rerun.run() == [MANUAL]


def test_全体で_1_つのハッシュ値の旧い記録は_1_回だけ全部を読む(rerun: Rerun) -> None:
    rerun.found["read"] = {"seen": "0" * 64, "rounds": 2, "gaps": [_row(GAP, False)]}
    assert rerun.run() == [PROCEDURE, MANUAL]
    assert rerun.found["read"]["gaps"] == []
    assert rerun.run() == []


def test_読ませた回数は_少ない回数で読み直しても_前の多いほうを残す(rerun: Rerun) -> None:
    rerun.outside.gaps = [[GAP]]
    rerun.run()
    assert rerun.found["read"]["rounds"] == 2
    rerun.job.data["repairs"] += 1
    assert (rerun.run(), rerun.found["read"]["rounds"], rerun.found["read"]["repaired"]) == ([], 2, 1)
    (rerun.repo / MANUAL).write_text("直しの後に変わった\n")
    assert rerun.run() == [MANUAL]
    assert (rerun.found["read"]["rounds"], rerun.found["read"]["repaired"]) == (2, 1)
    assert rerun.found["read"]["gaps"] == []


def test_直した後に止まっても_読み終えた文書は読み直さない(rerun: Rerun, monkeypatch: pytest.MonkeyPatch) -> None:
    rerun.outside.gaps = [[GAP]]
    real, calls = rerun.outside.decide, []

    def stops(*args: Any) -> tuple:
        calls.append(args)
        if len(calls) == 4:  # 2 回目の読み
            raise RuntimeError("止まった")
        return real(*args)

    monkeypatch.setattr(rerun.outside, "decide", stops)
    with pytest.raises(RuntimeError):
        rerun.run()
    assert rerun.run() == [MANUAL]


def _manual(save: str) -> str:
    """`開く所` の見出しが 2 つの手順に並ぶマニュアル。"""
    return (
        "# マニュアル\n\n始めに\n\n## 探す\n\n### 開く所\n\n一覧を開く\n\n![一覧](images/list.png)\n\n"
        f"## 保存する\n\n### 開く所\n\n{save}\n\n```sh\n# 見出しでない\n```\n"
    )


def test_直した後は_伝わらなかった見出しの所だけを読ませ_残った所を_PR_に載せる(rerun: Rerun, monkeypatch: pytest.MonkeyPatch) -> None:
    outside, real = rerun.outside, rerun.outside.ask

    def fixes(*args: Any) -> Answer:
        answer = real(*args)
        (rerun.repo / MANUAL).write_text(_manual("保存の画面"))
        return answer

    monkeypatch.setattr(outside, "ask", fixes)
    (rerun.repo / MANUAL).write_text(_manual("どこか"))
    gap = {**GAP, "headings": ["マニュアル > 保存する > 開く所"]}
    left = {**gap, "body": "保存の画面の名前が分からない"}
    outside.gaps = [[gap], [left]]
    rerun.run()
    (first, _), (prompt, files) = outside.reads[1:]
    assert prompt.split("# 資料\n\n")[1].strip() == "### 開く所\n\n保存の画面\n\n```sh\n# 見出しでない\n```"
    assert files == []  # 読ませない所の画像も渡さない
    assert "全体から抜き出した一部" in prompt and "全体から抜き出した一部" not in first
    assert gap["body"] in outside.compared[1] and PROCEDURE not in outside.compared[1]
    note = guide_review.guides_note(rerun.job.data)
    assert f"{gap['body']} → 直した" in note and f"{left['body']} → 直さずに残した" in note


def test_指摘の無い文書まで直されても_読ませ直さず_指摘は直さずに残したと載せる(rerun: Rerun) -> None:
    rerun.outside.gaps = [[OTHER_GAP]]  # 手順書への指摘なのに、直す AI はマニュアルだけを変える
    assert rerun.run() == [PROCEDURE, MANUAL]
    assert rerun.found["read"]["gaps"] == [_row(OTHER_GAP, False)]
    assert rerun.run() == []


@pytest.mark.parametrize(
    ("headings", "after", "expected"),
    [
        (["A > B"], "# A\n\n## B\n\n直した\n\n## C\n\n変えた\n", ["A > B"]),
        (["A > B"], "# A\n\n## B2\n\n直した\n\n## C\n\n同じ\n", ["A > B2"]),  # 見出しの名前が変わった
        (["無い見出し"], "# A\n\n## B\n\n直した\n\n## C\n\n同じ\n", ["A > B"]),  # 回答の見出しが文書に無い
    ],
)
def test_読ませ直す所の選び方(headings: list[str], after: str, expected: list[str]) -> None:
    before = "# A\n\n## B\n\n前\n\n## C\n\n同じ\n"
    assert [p.heading for p in guide_parts.to_reread(before, after, headings)] == expected
