"""文書の巡回の 1 回（`ndf supervisor --doc-patrol`。#7224）: 目次と文書の食い違いは AI を呼ばずに見つけ、前の巡回から後の PR は AI に読ませ、
直す所を 1 件の Issue にまとめる。本物の git と、偽の GitHub と AI を使う。"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, Optional

import git_sandbox
import pytest
from ndf import contracts
from ndf.adapters.github_pulls import Authored
from ndf.domains.queue import cli, debt_run, doc_catalog, doc_patrol_issue, doc_patrol_run
from ndf.domains.run import need_reason
from ndf.domains.run.ai import Failed
from ndf.domains.run.spend import Spend

HOME, AI = "devbasex/nd-factory", "devbasex/ai-plugins"
CATALOG, USE, NEW = "docs/help.json", "docs/manual/use.md", "docs/manual/new.md"
USE_ROW = {"title": "使い方", "summary": "計画の見方", "repository": AI, "path": USE, "covers": ["src/**"]}


class Hub:
    """巡回が使う分だけの GitHub。`shared` はリポジトリをまたいで、Issue・PR の本文・ほかのリポジトリのファイルを持つ。"""

    def __init__(self, repo: str, shared: dict[str, Any]) -> None:
        self.repo, self.shared = repo, shared

    def of_repo(self, repo: str) -> Hub:
        return Hub(repo, self.shared)

    @property
    def issues(self) -> list[dict[str, Any]]:
        return list(self.shared["issues"].setdefault(self.repo, []))

    def _issue(self, number: int) -> dict[str, Any]:
        return next(i for i in self.issues if i["number"] == number)

    def rest(self, method: str, path: str, payload: Any = None, **_: Any) -> dict[str, Any]:
        if path.endswith("/commits/HEAD"):
            return {"sha": "f" * 40}
        if method == "POST" and path.endswith("/issues"):
            number = 100 + len(self.issues)
            row = {
                "labels": [],
                **payload,
                "number": number,
                "state": "open",
                "html_url": f"https://github.com/{self.repo}/issues/{number}",
            }
            self.shared["issues"][self.repo].append(row)
            return row
        found = re.fullmatch(rf"/repos/{self.repo}/issues/(\d+)(/assignees|/labels)?", path)
        assert found is not None, path
        row = self._issue(int(found[1]))
        if found[2] == "/assignees":
            return {"assignees": [{"login": name} for name in payload["assignees"]]}
        if found[2] == "/labels":
            row["labels"] = [*row["labels"], *({"name": name} for name in payload["labels"])]
        elif method == "PATCH":
            row.update(payload)
        return row

    def viewer(self) -> Any:
        return type("Viewer", (), {"login": "runner"})()

    def pages(self, path: str, query: Any = None) -> list[dict[str, Any]]:
        assert path == f"/repos/{self.repo}/issues", path
        return [i for i in self.issues if i["state"] == "open"]

    def issue_body(self, number: int) -> Authored:
        return Authored("runner", "OWNER", self._issue(number)["body"])

    def files_at(self, commits: list[str], path: str) -> tuple[list[Optional[str]], set[str]]:
        return [self.shared["files"].get((self.repo, path))], set()

    def nodes(self, numbers: list[int], node: str, fields: str) -> dict[int, dict[str, Any]]:
        return {n: {"title": f"変更 {n}", "body": self.shared["pulls"].get(n, f"PR {n} の説明")} for n in numbers}


class Place:
    """巡回するリポジトリ（`origin` と clone）と、その GitHub と AI。`answer` は AI の回答で、`prompts` は渡した指示。"""

    def __init__(self, tmp_path: Path, repo: str) -> None:
        origin, self.work = tmp_path / "origin.git", tmp_path / "work"
        git_sandbox.sh(tmp_path, "init", "-q", "--bare", "-b", "main", str(origin))
        git_sandbox.sh(tmp_path, "clone", "-q", str(origin), str(self.work))
        git_sandbox.sh(self.work, "checkout", "-q", "-b", "main")
        self.hub = Hub(repo, {"issues": {}, "files": {}, "pulls": {}})
        self.prompts: list[str] = []
        self.answer: Callable[[], dict[str, Any]] = lambda: {"read": [], "changes": []}

    def commit(self, message: str, files: dict[str, Optional[str]]) -> None:
        for name, text in files.items():
            path = self.work / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.unlink() if text is None else path.write_text(text, encoding="utf-8")
        git_sandbox.sh(self.work, "add", *files)
        git_sandbox.sh(self.work, "commit", "-qm", message, identity=True)
        git_sandbox.sh(self.work, "push", "-q", "origin", "main")
        git_sandbox.sh(self.work, "remote", "set-head", "origin", "main")

    def ask(self, prompt: str, *_: Any) -> tuple[dict[str, Any], Spend, None]:
        self.prompts.append(prompt)
        got = self.answer()
        contracts.require_schema(got, doc_patrol_run.ANSWER, AssertionError, "偽の AI の回答")
        return got, Spend(usd=0.5), None

    def patrol(self, trigger: str = "コードの変更 4000 行") -> dict[str, Any]:
        got = doc_patrol_run.patrol_docs(self.work, trigger)["metrics"]["doc_patrol"]
        assert got["error"] is None, got["error"]
        return dict(got)

    def record(self) -> Optional[dict[str, Any]]:
        return doc_patrol_run.read_patrolled(debt_run.patrol_folder(self.work))

    def issue(self, repo: str = "") -> dict[str, Any]:
        (found,) = self.hub.of_repo(repo or self.hub.repo).issues
        return found


def _catalog(*documents: dict[str, Any], repository: str = AI) -> str:
    include = [{"repository": repository, "paths": ["docs/manual/**/*.md"], "exclude": ["docs/manual/draft/**"]}]
    return json.dumps({"version": 1, "include": include, "documents": list(documents)}, ensure_ascii=False)


def _change(**given: Any) -> dict[str, Any]:
    base = {"visibility": "shown", "action": "revise", "title": "計画の状態", "path": USE, "what": "新しい状態を書く", "captures": [],
            "row": None, "ground": "「状態」の見出しに一時停止が無い", "pulls": [5]}  # fmt: skip
    return {**base, **given}


def _place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **setting: Any) -> Place:
    made = Place(tmp_path, AI)
    monkeypatch.setattr(doc_patrol_run.git.Git, "remote_repo", lambda *_: made.hub.repo)
    monkeypatch.setattr(doc_patrol_run.github, "client", lambda: None)
    monkeypatch.setattr(doc_patrol_run.github, "GitHub", lambda *_: made.hub)
    monkeypatch.setattr(doc_patrol_run, "call_ai", made.ask)
    monkeypatch.setattr(doc_patrol_run.trackers.GitHubIssues, "is_mine", lambda *_: True)
    project = {"version": 1, "workflow": {"doc_patrol": {"catalog": CATALOG, **setting}}}
    made.commit("最初", {".ndf/project.json": json.dumps(project), USE: "# 使い方\n", "src/app.py": "a = 1\n"})
    return made


@pytest.fixture(name="place")
def _own_catalog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Place:
    """目次も文書も持つリポジトリ。1 回巡回して、起点の記録がある。"""
    made = _place(tmp_path, monkeypatch)
    made.commit("目次", {CATALOG: _catalog(USE_ROW)})
    assert made.patrol(trigger="まだ巡回していない")["filed"] == [] and made.prompts == []
    return made


# --- スクリプトで分かるもの ---------------------------------------------------------


def test_目次にあるのに無い文書_切れたリンク_目次に無い文書を_AI_を呼ばずに見つけ_1_件の_Issue_にまとめる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    place = _place(tmp_path, monkeypatch)
    text = "# 使い方\n\n[無い](gone.md#a) [有る](../../src/app.py) [場所](../manual/) [外](https://e.invalid/x) [中](#b) [画面](/plans)\n\n`[例](no.md)`\n\n![図](img/a.png)\n"
    rows = (USE_ROW, {**USE_ROW, "title": "消えた", "path": "docs/manual/lost.md"})
    place.commit("目次", {CATALOG: _catalog(*rows), USE: text, NEW: "# 新\n", "docs/manual/draft/x.md": "# 下書き\n"})
    got = place.patrol()
    body = place.issue()["body"]
    assert (place.prompts, got["found"], got["read"], got["usd"]) == ([], 4, 0, 0)
    for wanted in ("`docs/manual/lost.md` が無い", "リンク `gone.md#a`", "リンク `img/a.png`", f"`{NEW}` が目次に載っている"):
        assert len([line for line in body.splitlines() if line.startswith("- [ ] ") and wanted in line]) == 1, wanted
    assert "draft" not in body and "no.md" not in body and "/plans" not in body


def test_組み立てる文書と用語集の文書はあるとみなし_断片の無い名前は手元にファイルがあっても切れていると報告する(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    place = _place(tmp_path, monkeypatch)
    good = "[設計](../app/detail/run.md#a) [場所](../app/detail/) [用語集](../words.md) [領域](../words/c.md)"
    bad = "[断片が無い](../app/detail/none.md) [領域が無い](../words/none.md) [断片の保存先の直下](../app/README.md)"
    built_row = {**USE_ROW, "title": "設計", "path": "docs/app/detail/run.md"}
    lost_row = {**USE_ROW, "title": "無い設計", "path": "docs/app/detail/none.md"}
    glossary = {"version": 1, "source": "words.json", "document": "docs/words.md"}
    place.commit(
        "断片",
        {
            CATALOG: _catalog(USE_ROW, built_row, lost_row),
            USE: f"{good}\n{bad}\n",
            "docs/app/fragments/README.md": "断片の説明\n",
            "docs/app/fragments/detail/run/00100.md": "# a\n",
            ".ndf/glossary.json": json.dumps(glossary),
            "words.json": json.dumps({"contexts": [{"id": "c", "name": "c"}], "terms": []}),
        },
    )
    # コミットに無い手元のファイル（組み立てた文書と、その断片）は、結果を変えない
    for name in ("docs/app/detail/none.md", "docs/app/fragments/detail/none/00100.md", "docs/words/none.md"):
        (place.work / name).parent.mkdir(parents=True, exist_ok=True)
        (place.work / name).write_text("# 手元\n", encoding="utf-8")
    assert place.patrol()["found"] == 4
    lines = [line for line in place.issue()["body"].splitlines() if line.startswith("- [ ] ")]
    for wanted in ("`docs/app/detail/none.md` が無い", "`../app/detail/none.md`", "`../words/none.md`", "`../app/README.md`"):
        assert len([line for line in lines if wanted in line]) == 1, wanted


def test_文書の保存先の無い用語集の設定でも巡回する(place: Place) -> None:
    place.commit("用語集の設定", {".ndf/glossary.json": json.dumps({"version": 1})})
    assert place.patrol()["filed"] == []


def test_外部の資料の行は対象にならない(place: Place) -> None:
    external = {"title": "公式", "summary": "外の資料", "external": True, "url": "https://e.invalid/doc"}
    place.commit("外部の資料", {CATALOG: _catalog(USE_ROW, external), "src/app.py": "a = 2\n"})
    place.commit("変更 (#5)", {"src/app.py": "a = 3\n"})
    assert place.patrol()["filed"] == []
    assert "公式" not in place.prompts[0] and "e.invalid" not in place.prompts[0]


@pytest.mark.parametrize(
    "row",
    [
        {"title": "外", "summary": "マーカーが無い", "url": "https://e.invalid"},
        {"title": "外", "summary": "場所も URL も書いた", "path": "a.md", "external": True, "url": "https://e.invalid"},
        {"title": "中", "summary": "根から始まる", "path": "/a.md"},
    ],
)
def test_目次の形はスキーマで決まり_違えば理由を返して記録を進めない(place: Place, row: dict[str, Any]) -> None:
    before = place.record()
    place.commit("壊れた目次", {CATALOG: _catalog(row)})
    got = doc_patrol_run.patrol_docs(place.work, "x")
    assert got["status"] != "ok" and CATALOG in got["metrics"]["doc_patrol"]["error"]
    assert place.record() == before


# --- AI が読むもの ------------------------------------------------------------------


def test_説明の無い機能を見つけると_新しいページと目次の行を作る条件が_Issue_に載る(place: Place) -> None:
    place.hub.shared["pulls"][5] = "## 利用者向けの変化\n\n- 一時停止を足した\n\n## 検証\n\n内部の話\n"
    place.commit("一時停止 (#5)", {"src/pause.py": "p = 1\n"})
    row = {"action": "add", "title": "一時停止", "summary": "計画を止める"}
    place.answer = lambda: {
        "read": [USE],
        "changes": [_change(action="new_page", title="一時停止", path=NEW, what="止め方と再開を書く", row=row)],
    }
    got = place.patrol()
    assert "- 一時停止を足した" in place.prompts[0] and "src/pause.py" in place.prompts[0] and "内部の話" not in place.prompts[0]
    issue = place.issue()
    assert issue["title"] == doc_patrol_issue.TITLE
    assert f"- [ ] `{NEW}` が新しくあり、「一時停止」を説明している: 止め方と再開を書く" in issue["body"]
    assert f"- [ ] 目次に `{NEW}` の行がある（題「一時停止」・説明「計画を止める」）" in issue["body"]
    assert "（#5）" in issue["body"]
    assert (got["read"], got["found"], got["usd"], got["filed"]) == (1, 2, 0.5, [{"repo": AI, "number": 100}])


def test_合わなくなったページは_文と手順とキャプチャと目次の行を直す条件が_Issue_に載る(place: Place) -> None:
    place.commit("画面を変えた (#5)", {"src/app.py": "a = 2\n"})
    row = {"action": "revise", "title": "使い方", "summary": "計画と一時停止"}
    place.answer = lambda: {"read": [USE], "changes": [_change(captures=["計画の一覧"], row=row)]}
    place.patrol()
    body = place.issue()["body"]
    assert f"- [ ] `{USE}` の「計画の状態」の説明と手順が今の動きに合っている: 新しい状態を書く" in body
    assert f"- [ ] `{USE}` の画面のキャプチャが今の画面である: 計画の一覧" in body
    assert f"- [ ] 目次の `{USE}` の行が今の中身に合っている（題「使い方」・説明「計画と一時停止」）" in body
    assert "「状態」の見出しに一時停止が無い" in body


def test_隠している機能と中だけの変更は載せず_隠している機能は見えるようになった後の巡回で載せる(place: Place) -> None:
    place.commit("隠した機能 (#5)", {"src/app.py": "a = 2\n"})
    hidden = _change(visibility="hidden", action="new_page", title="新画面", path=NEW, what="新画面の説明")
    place.answer = lambda: {"read": [], "changes": [hidden, _change(visibility="internal", title="内部")]}
    got = place.patrol()
    assert (got["filed"], got["hidden"], place.hub.issues) == ([], 1, [])
    place.commit("別の変更 (#6)", {"src/app.py": "a = 3\n"})
    place.answer = lambda: {"read": [], "changes": []}  # 回答に無くても落とさない
    assert place.patrol()["hidden"] == 1
    place.commit("また別の変更 (#7)", {"src/app.py": "a = 4\n"})
    place.answer = lambda: {"read": [], "changes": [{**hidden, "visibility": "shown"}]}
    assert place.patrol()["hidden"] == 0
    assert "新画面（pulls: [5]）" in place.prompts[-1] and f"`{NEW}` が新しくあり" in place.issue()["body"]


def test_1_回に渡す数を超える_PR_は分けて渡し_まだ見えない機能は始めの回にだけ渡す(place: Place, monkeypatch: pytest.MonkeyPatch) -> None:
    """現状固定（#7257）: `_read_changes` の 2 回目からの呼び出し。"""
    place.commit("隠した機能 (#5)", {"src/app.py": "a = 2\n"})
    hidden = _change(visibility="hidden", action="new_page", title="新画面", path=NEW, what="新画面の説明")
    place.answer = lambda: {"read": [], "changes": [hidden]}
    place.patrol()
    place.commit("変更 (#6)", {"src/app.py": "a = 3\n"})
    place.commit("変更 (#7)", {"src/app.py": "a = 4\n"})
    real = doc_patrol_run.limits.value
    monkeypatch.setattr(
        doc_patrol_run.limits, "value", lambda name, key: 1 if (name, key) == (doc_patrol_run.POLICY, "count") else real(name, key)
    )
    place.prompts.clear()
    place.answer = lambda: {"read": [USE], "changes": []}
    got = place.patrol()
    assert [[n for n in (5, 6, 7) if f"### PR #{n}" in p] for p in place.prompts] == [[6], [7]]
    assert ["新画面（pulls: [5]）" in p for p in place.prompts] == [True, False]
    assert (got["hidden"], got["read"], got["usd"]) == (1, 1, 1.0)


def test_利用者向けの変化が無しと書いた_PR_は_AI_に渡さず_ほかに無ければ呼ばない(place: Place) -> None:
    place.hub.shared["pulls"][5] = "## 利用者向けの変化\n\n- なし\n"
    place.commit("内部の変更 (#5)", {"src/app.py": "a = 2\n"})
    place.patrol()
    assert place.prompts == []


def test_コードが変わっていなければ_文書と目次が変わっても_AI_を呼ばない(place: Place) -> None:
    place.commit("文書だけ (#5)", {USE: "# 使い方\n\n足した\n", CATALOG: _catalog({**USE_ROW, "summary": "新しい説明"})})
    place.patrol()
    assert place.prompts == []


def test_文書より後に説明するコードが大きく変わった文書を_AI_に知らせる(place: Place) -> None:
    place.commit("大きな変更 (#5)", {"src/app.py": "a = 2\n" * 600})
    place.patrol()
    assert f"`{USE}`: 使い方 — 計画の見方（この文書の説明するコードが、文書より後に 601 行変わった" in place.prompts[0]


@pytest.mark.parametrize(
    "wrong",
    [
        {"pulls": [99]},
        {"path": "src/app.py"},
        {"action": "new_page", "path": USE},
        {"action": "new_page", "path": "../x.md"},
    ],
)
def test_根拠の_PR_か文書の場所が合わない変化は_理由を残して載せない(place: Place, wrong: dict[str, Any]) -> None:
    place.commit("変更 (#5)", {"src/app.py": "a = 2\n"})
    place.answer = lambda: {"read": [], "changes": [_change(**wrong)]}
    got = place.patrol()
    assert place.hub.issues == [] and got["dropped"][0]["title"] == "計画の状態"


def test_AI_が失敗したら記録を進めず_使った量を返し_次の巡回で同じ_PR_を読み直す(place: Place) -> None:
    before = place.record()
    place.commit("変更 (#5)", {"src/app.py": "a = 2\n"})

    def fail() -> dict[str, Any]:
        raise Failed("止まった", spent=Spend(usd=0.3))

    place.answer = fail
    got = doc_patrol_run.patrol_docs(place.work, "x")["metrics"]["doc_patrol"]
    assert "止まった" in got["error"] and got["usd"] == 0.3 and place.record() == before
    place.answer = lambda: {"read": [], "changes": []}
    place.patrol()
    assert "PR #5" in place.prompts[-1]


# --- 起票 ---------------------------------------------------------------------------


def _patrol_with(place: Place, number: int, **change: Any) -> dict[str, Any]:
    place.commit(f"変更 (#{number})", {"src/app.py": f"a = {number}\n"})
    place.answer = lambda: {"read": [], "changes": [_change(pulls=[number], **change)]}
    return place.patrol()


def test_同じ_Issue_が開いていれば作らずに本文へ足し_同じ行は重ねない(place: Place) -> None:
    _patrol_with(place, 5)
    _patrol_with(place, 6, title="別の画面")
    _patrol_with(place, 7)
    body = place.issue()["body"]
    lines = [line for line in body.splitlines() if line.startswith("- [ ] ")]
    assert [("計画の状態" in line, "別の画面" in line) for line in lines] == [(True, False), (False, True)]
    assert body.count("## 受け入れ条件") == body.count("## 見つけたもの") == 1


@pytest.mark.parametrize("state", ["closed", "running"])
def test_閉じた_Issue_と流している最中の_Issue_には足さずに新しく作る(place: Place, state: str) -> None:
    _patrol_with(place, 5)
    place.issue().update({"state": "closed"} if state == "closed" else {"labels": [{"name": "ndf: running (pc)"}]})
    assert _patrol_with(place, 6)["filed"] == [{"repo": AI, "number": 101}]


def test_目次がほかのリポジトリにあれば_文書は文書のある所_目次の行は目次のある所の_Issue_にし_新しいページを待たせる(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    place = _place(tmp_path, monkeypatch, repository=HOME)
    elsewhere = {"title": "工場", "summary": "nd-factory の文書", "path": "docs/factory.md"}
    place.hub.shared["files"][(HOME, CATALOG)] = _catalog(USE_ROW, elsewhere)
    assert place.patrol()["filed"] == []  # nd-factory の行は、ai-plugins の巡回では見ない
    row = {"action": "add", "title": "一時停止", "summary": "計画を止める"}
    got = _patrol_with(place, 5, action="new_page", title="一時停止", path=NEW, row=row)
    assert [f["repo"] for f in got["filed"]] == [AI, HOME] and "工場" not in place.prompts[0]
    page, catalog = place.issue(AI)["body"], place.issue(HOME)["body"]
    assert f"`{NEW}` が新しくあり" in page and "- [ ] 目次" not in page
    assert f"- [ ] 目次に `{NEW}` の行がある" in catalog and f"after: {AI}#100" in catalog
    assert need_reason.reason_of(page) is not None  # サブリポジトリの流してよい範囲に入る


def test_計画が起動するコマンドは入力の契機で巡回し_計画が読める結果を出す(
    place: Place, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    place.commit("変更 (#5)", {"src/app.py": "a = 2\n"})
    folder = debt_run.patrol_folder(place.work)
    doc_patrol_run.write_doc_trigger(folder, "リリース v2")
    monkeypatch.chdir(place.work)
    assert cli.main([doc_patrol_run.OPTION]) == 0
    (folder / doc_patrol_run.OUT).write_text(capsys.readouterr().out, encoding="utf-8")
    got = doc_patrol_run.patrol_result(folder)
    assert (got["trigger"], got["error"], got["usd"]) == ("リリース v2", None, 0.5) and "リリース v2" in got["summary"]


def test_結果を出さずに落ちた巡回は_標準エラーの理由を返す(tmp_path: Path) -> None:
    (tmp_path / doc_patrol_run.ERR).write_text("落ちた\n", encoding="utf-8")
    assert "落ちた" in doc_patrol_run.patrol_result(tmp_path)["error"]


def test_リポジトリの外へ出るリンクは調べず_空白を符号にした名前は戻して比べる() -> None:
    text = "[Issue](../../issues/1) [空白](a%20b.md) [問](c.md?x=1)"
    assert doc_catalog.broken_links(text, "docs/x.md", {"docs/a b.md", "docs/c.md"}) == []
