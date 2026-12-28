"""リファクタリングの Issue（#6102）: 起票の基準と本文・工程の指示・PR の本文の指標の表。"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from ndf import identity
from ndf.adapters.git import Git
from ndf.domains.release import ndf_settings
from ndf.domains.run import codemetrics as cm
from ndf.domains.run import debt, flow, refactoring, steps
from ndf.domains.run.spend import Spend

from .conftest import git
from .test_run import Fake, TestsFirst

SETTINGS = ndf_settings.DEBT_DEFAULTS
TITLE = debt.TITLE.format(unit="app", version="1.2.4")


def _measured(before: cm.Snapshot, after: cm.Snapshot) -> debt.Measured:
    return debt.Measured(5, 2, [("src/a.ts", 2)], before, after)


def test_複雑な関数が増えたら_関数を名指しし_優先する種類と観点と重複の場所を載せる() -> None:
    old = cm.Function("src/a.ts", "old", 3, 20, 30)
    new = cm.Function("src/b.php", "B::grown", 8, 16, 25)
    same = cm.Clone(9, (("src/a.ts", 10, 18), ("src/b.php", 40, 48)))
    after = cm.Snapshot({"src/a.ts": 900, "src/b.php": 50}, (old, new), block_places=(same,))
    measured = _measured(cm.Snapshot({"src/a.ts": 900}, (old,)), after)
    reasons = debt.exceeded(measured, SETTINGS)
    assert reasons == ["複雑度 15 超の関数が +1 個（上限 0 個）"]
    text = debt.body(measured, reasons, "v1 から v2", SETTINGS, [(9, 7)])
    assert "- `src/b.php:8` の `B::grown`: 複雑度 16・25 行（このバージョンで超えた）" in text
    assert "- `src/a.ts:3` の `old`: 複雑度 20・30 行\n" in text
    assert "- 9 行: `src/a.ts:10-18`・`src/b.php:40-48`" in text
    order = [text.index(kind) for kind in ("使われないコードの削除", "重複の統合", "複雑度 15 超の関数を簡単に")]
    assert order == sorted(order)
    assert refactoring.viewpoints()[:3] == ["重複", "責務の混在", "分岐の表し方"] and len(refactoring.viewpoints()) == 8
    assert "・".join(refactoring.viewpoints()) in text and "デッドコード・重複・設定の散在" in text
    assert "`src/a.ts`: 900 行" in text and "`src/b.php`: 50 行" not in text  # 分けてよい大きなファイル
    assert "#9 が直した不具合（原因は #7）" in text


def test_複雑な関数は_このバージョンで超えたものを先に_起票をやめた所を除いて上限の件数まで並べる() -> None:
    # 現状固定（#7499）: 構造を直す前の出力をそのまま期待値にした
    old = tuple(cm.Function("src/a.ts", f"old{i}", i, 40 - i, 9) for i in range(1, 11))
    new = [cm.Function("src/b.ts", name, 1, complexity, 9) for name, complexity in (("low", 16), ("high", 17), ("stopped", 50))]
    measured = _measured(cm.Snapshot(functions=old), cm.Snapshot(functions=(*old, *new)))
    text = debt.body(measured, [], "v1 から v2", SETTINGS, stopped=("function:src/b.ts#stopped",))
    rows = [row for row in text.splitlines() if ": 複雑度 " in row]
    assert rows == [
        "- `src/b.ts:1` の `high`: 複雑度 17・9 行（このバージョンで超えた）",
        "- `src/b.ts:1` の `low`: 複雑度 16・9 行（このバージョンで超えた）",
        *(f"- `src/a.ts:{i}` の `old{i}`: 複雑度 {40 - i}・9 行" for i in range(1, 9)),
    ]


def _reducing(after: cm.Snapshot, stopped: tuple[str, ...] = ()) -> str:
    """起票の本文の、減らす指標を書いた受け入れ条件。本文が無ければ空。"""
    text = debt.body(_measured(cm.Snapshot(), after), ["行数"], "v1 から v2", SETTINGS, stopped=stopped)
    return next((row for row in text.splitlines() if row.startswith("- [ ]") and "が減り" in row), "")


UNUSED = cm.Named(("src/a.ts",), "`src/a.ts` の `gone`")
CLONE = cm.Clone(9, (("src/a.ts", 10, 18), ("src/b.ts", 40, 48)))


@pytest.mark.parametrize(
    "after",
    [
        cm.Snapshot(functions=(cm.Function("src/a.ts", "f", 1, 16, 9),), unused=(UNUSED,)),
        cm.Snapshot(blocks=(frozenset({"src/a.ts"}),), unused=(UNUSED,)),
    ],
)
def test_複雑な関数か重複の塊があれば_受け入れ条件はその_2_つを減らす文のまま(after: cm.Snapshot) -> None:
    assert _reducing(after) == "- [ ] 複雑度 15 超の関数か重複の塊が減り、ほかの指標を悪くしていない（1 つの指標だけで判断しない）"


@pytest.mark.parametrize(
    "after, expected",
    [
        (cm.Snapshot(unused=(UNUSED,)), "使われない関数・import の件数"),
        (cm.Snapshot(clones=(CLONE,), unused=(UNUSED,)), "jscpd の重複の箇所の数か、使われない関数・import の件数"),
        (cm.Snapshot(copies=(UNUSED,)), "copy-dup の件数"),
        (cm.Snapshot({"src/a.ts": SETTINGS["max_file_lines"] + 1}), "最大のファイルの行数"),
    ],
)
def test_複雑な関数も重複の塊も無ければ_受け入れ条件は減らせる指標だけを挙げる(after: cm.Snapshot, expected: str) -> None:
    assert _reducing(after).startswith(f"- [ ] {expected}が減り、")


def test_減らせる指標が無いか_起票をやめた所だけなら_本文を作らない() -> None:
    assert debt.body(_measured(cm.Snapshot(), cm.Snapshot({"src/a.ts": 9})), ["行数"], "v1 から v2", SETTINGS) == ""
    assert _reducing(cm.Snapshot(unused=(UNUSED,)), stopped=("unused:src/a.ts",)) == ""


def test_書き直した表は_測れた指標だけ起票からの差を出し_上限を変えた指標は比べない() -> None:
    def shot(*complexities: int, gaps: tuple[cm.Gap, ...] = ()) -> cm.Snapshot:
        return cm.Snapshot({"a.py": 9}, tuple(cm.Function("a.py", f"f{i}", 1, c, 9) for i, c in enumerate(complexities)), gaps=gaps)

    gap = cm.Gap("complexity", "python", cm.TOOL_TIMEOUT)
    filed = refactoring.growth_table(shot(), shot(20), SETTINGS)
    grown = refactoring.growth_table(shot(20, 20), shot(20, 20, 30), SETTINGS)
    assert "| 複雑度 15 超の関数の数 | 1 | 3 | +2 | +1 |" in refactoring.carry_filed(filed, grown)
    unmeasured = refactoring.growth_table(shot(20), shot(gaps=(gap,)), SETTINGS)
    assert "| 複雑度 15 超の関数の数 | 1 | — | — | — |" in refactoring.carry_filed(filed, unmeasured)
    stricter = refactoring.growth_table(shot(20), shot(20), {**SETTINGS, "max_complexity": 10})
    assert "| 複雑度 10 超の関数の数 | — | 1 | — | +0 |" in refactoring.carry_filed(filed, stricter)


def test_片方のバージョンだけ測れなかった複雑度は比べず_増えたことにしない() -> None:
    gap = cm.Gap("complexity", "php", cm.TOOL_TIMEOUT)
    found = _measured(cm.Snapshot({"b.php": 9}, gaps=(gap,)), cm.Snapshot({"b.php": 9}, (cm.Function("b.php", "f", 1, 30, 9),)))
    assert debt.exceeded(found, SETTINGS) == []


def test_リファクタリングの_PR_を原因に書いた不具合だけを振り返る() -> None:
    bodies = {3: "Caused-by: #1\nCaused-by: #2", 4: "", 1: f"{refactoring.PR_HEAD}\n", 2: "機能の追加"}
    hub = SimpleNamespace(nodes=lambda numbers, node, fields: {n: {"body": bodies[n]} for n in numbers})
    assert debt.refactoring_bugs(hub, (3, 4)) == [(3, 1)]


def test_テストと生成物とlockのファイルは_行数と重複の数に入らない(tmp_path: Path) -> None:
    """既定の exclude で、テストのディレクトリ（test/・e2e/）・テストのファイル・生成物（generated/）・lock を外す（#6682）。"""
    code = "".join(f"value_{i} = {i}\n" for i in range(8))
    git(tmp_path, "init", "-q")
    (tmp_path / "src").mkdir()
    (tmp_path / "src/a.py").write_text("a = 1\n", encoding="utf-8")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "前")
    for rel in ("test/helper.py", "e2e/flow.py", "src/view.test.ts", "packages/contracts/generated/api.py"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(code * 2, encoding="utf-8")
    for rel in ("yarn.lock", "package-lock.json", "pnpm-lock.yaml", "go.sum"):
        (tmp_path / rel).write_text("lock\n" * 30, encoding="utf-8")
    (tmp_path / "src/a.py").write_text("a = 1\nb = 2\n", encoding="utf-8")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "後")
    repo_git, settings = Git(tmp_path), {**SETTINGS, "block_lines": 3}
    assert debt.changed_lines(repo_git, "HEAD~1", "HEAD", settings) == (1, 0)
    after = debt.snapshot(repo_git, "HEAD", settings)
    assert (list(after.files), after.blocks) == (["src/a.py"], ())


class Refactorer(TestsFirst):
    """リファクタリングの Issue の AI。テストの工程ではテストだけを書き、実装では項目をコミットする。"""

    def __init__(self, main: Path):
        super().__init__(main)
        self.issue_text = {"title": TITLE, "body": "- `src/a.ts`: 4 本の PR"}

    def ask(self, prompt: str, worktree: Path, step: object, env: dict | None = None):  # noqa: ANN201
        self.prompts.append(prompt)
        if "現状固定テストだけ" in prompt:
            made = worktree / "tests/a.test.ts"
            made.parent.mkdir()
            made.write_text("test\n")
        elif "項目ごとにコミットする" in prompt:
            (worktree / "src/a.ts").write_text("function a() {}\n")
            git(worktree, "commit", "-qam", "Refactor: inline — src/a.ts#a\n\nItem-Id: I-001")
        return steps.Answer("要約", "題", Spend(0.5), ())


def _drive(repo: Path, outside: Fake, mode: str) -> dict:
    (repo / "src").mkdir()
    (repo / "src/a.ts").write_text("function a() {}\nfunction b() {}\n")
    project = repo / ".ndf/project.json"
    project.write_text(json.dumps({**json.loads(project.read_text()), "phase": "initial"}))  # 承認を待たずに進む
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "コード")
    git(repo, "push", "-q")
    folder = repo / ".ndf/run"
    folder.mkdir()
    job = flow.Job.open(7, folder, repo, outside)
    flow.drive(job, flow.load(mode), steps.ACTIONS)
    return job.data


def test_リファクタリングの_Issue_は_今のコードで通るテストを先に書き_項目ごとにコミットし_PR_に指標の前後を載せる(repo: Path) -> None:
    outside = Refactorer(repo)
    data = _drive(repo, outside, "standard")
    assert data["status"] == "done", data.get("reason")
    first, build = outside.prompts[:2]
    assert "今のコードで通ることを" in first and "既存のテストの期待値は変えない" in first
    assert "落ちることを" not in first
    assert "既存のテストの期待値は変えない" in build and "テストの前提が誤っているときだけ直し" not in build
    # 文は写さず、あるファイルを指す。言語ごとの注意は作業場所にある言語のものだけ
    root = identity.load().root
    for rel in (f"{refactoring.REFERENCES}/{n}.md" for n in ("vocabulary", "code-smells", "test-changes", "characterization-tests")):
        assert str(root / rel) in build and (root / rel).is_file()
    for rel in (f"{refactoring.PROMPTS}/propose.md", f"{refactoring.PROMPTS}/implement.md"):
        assert str(root / rel) in build and (root / rel).is_file()
    assert "lang-typescript.md" in first and "lang-typescript.md" in build and "lang-python.md" not in build
    assert data["test_commit"]["files"] == ["tests/a.test.ts"]
    (body,) = outside.bodies
    assert refactoring.PR_HEAD in body
    assert "| 指標 | 触った範囲の前 | 触った範囲の後 | 全体の前 | 全体の後 |" in body
    assert "| 最大のファイルの行数 | 2 | 1 | 2 | 1 |" in body
    assert "| 複雑度 15 超の関数の数 | — | — | — | — |" in body and "複雑度 15 超の関数の数（typescript）: tool_missing" in body
    assert "差し引きの行数（テストを除く）: -1（+0 / −1）" in body
    assert "変更が集中していたもの: `src/a.ts`（4 本）" in body and "`tests/a.test.ts`" in body


def test_初期開発の工程でも_現状固定テストを先に足す決まりを渡す(repo: Path) -> None:
    outside = Refactorer(repo)
    data = _drive(repo, outside, "prototype")
    assert data["status"] == "done", data.get("reason")
    assert "今のコードで通ることを確かめてコミットする" in outside.prompts[0] and "テストは後からでもよい" not in outside.prompts[0]


def test_ほかの_Issue_の工程の指示と_PR_の本文は変わらない(repo: Path) -> None:
    outside = TestsFirst(repo)
    data = _drive(repo, outside, "standard")
    assert data["status"] == "done", data.get("reason")
    assert "足したテストが落ちることを" in outside.prompts[0] and steps.NO_COMMITS in outside.prompts[1]
    assert refactoring.PR_HEAD not in outside.bodies[0] and refactoring.PROMPTS not in json.dumps(outside.prompts)


@pytest.mark.parametrize("title, expected", [(TITLE, True), ("リファクタリング：全角", True), ("リファクタリングの測り方", False)])
def test_題の頭で見分ける(title: str, expected: bool) -> None:
    assert refactoring.is_refactoring(title) is expected


def test_触った範囲で増えたら悪くしたと数え_上限の中で伸びた行数と測れない指標は数えない() -> None:
    old = cm.Snapshot({"a.py": 700, "b.py": 10}, (cm.Function("a.py", "f", 1, 14, 40),))
    grown = cm.Snapshot({"a.py": 790, "b.py": 10}, (cm.Function("a.py", "f", 1, 15, 100),))
    assert refactoring.worsened(old, grown, SETTINGS, {"a.py"}) == []
    over = cm.Snapshot({"a.py": 801, "b.py": 10}, (cm.Function("a.py", "f", 1, 16, 40),), copies=(cm.Named(("a.py", "b.py"), "f"),))
    assert refactoring.worsened(old, over, SETTINGS, {"a.py"}) == [
        "複雑度 15 超の関数の数 0 → 1",
        "最大の複雑度 14 → 16",
        "copy-dup の件数 0 → 1",
        "最大のファイルの行数 700 → 801",
    ]
    gap = cm.Snapshot({"a.py": 700}, gaps=(cm.Gap("complexity", "python", cm.TOOL_FAILED), cm.Gap("copies", "python", cm.TOOL_FAILED)))
    assert refactoring.worsened(gap, over, SETTINGS, {"a.py"}) == ["最大のファイルの行数 700 → 801"]


class Worsening(Refactorer):
    """実装で重複の塊を増やし、直しの工程でも戻さない AI。"""

    def ask(self, prompt: str, worktree: Path, step: object, env: dict | None = None):  # noqa: ANN201
        if "項目ごとにコミットする" in prompt:
            (worktree / "src/a.ts").write_text("".join(f"const v{i} = {i}\n" for i in range(8)) * 2)
        return super().ask(prompt, worktree, step, env) if "項目ごとにコミットする" not in prompt else self._said(prompt)

    def _said(self, prompt: str) -> steps.Answer:
        self.prompts.append(prompt)
        return steps.Answer("要約", "題", Spend(0.5), ())


def test_触った範囲の指標を悪くしたら_1_回だけ直す工程へ渡し_残れば_PR_の本文に載せて進む(repo: Path) -> None:
    outside = Worsening(repo)
    data = _drive(repo, outside, "standard")
    assert data["status"] == "done", data.get("reason")
    asked = [p for p in outside.prompts if "触った範囲で悪くした指標（" in p]
    assert len(asked) == 1 and "重複の塊の数 0 → " in asked[0]
    assert "- 触った範囲で悪くした指標: 重複の塊の数 0 → " in outside.bodies[0]
