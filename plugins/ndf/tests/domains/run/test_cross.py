"""cross-review・cross-refactoring（#6129）の主な流れ。

git は本物（bare のリモート）を使い、外との境（GitHub と AI の呼び出し `call_ai`）だけを差し替える。
相手役は `.ndf/runtimes.json` の `allowed` を claude だけにして、Claude Code の読むだけの 2 席（`claude`・`claude-2`）で回す。
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from ndf.domains.run import check_suites
from ndf.domains.run.ai import Failed
from ndf.domains.run.cross import refactor, review, seats, work
from ndf.domains.run.spend import Spend

from .conftest import git

Reply = Callable[[str, Path, str], dict[str, Any]]


def _project(main: Path, check: str) -> None:
    """検査のコマンドを `check` にし、相手役を Claude Code だけにする。"""
    (main / ".ndf/project.json").write_text(json.dumps({"test": {"suites": [{"name": "l", "kind": "lint", "command": check}]}}))
    git(main, "commit", "-qam", "検査")
    git(main, "push", "-q")
    (main / ".ndf/runtimes.json").write_text(json.dumps({"allowed": ["claude"]}))


def _pull(main: Path) -> None:
    """ブランチ feat に変更を置いて push する（PR #5 の head）。"""
    git(main, "switch", "-qc", "feat")
    (main / "b.txt").write_text("1\n")
    git(main, "add", "b.txt")
    git(main, "commit", "-qm", "変更")
    git(main, "push", "-qu", "origin", "feat")
    git(main, "switch", "-q", "main")


@pytest.fixture(autouse=True)
def _no_other_runtimes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Claude Code のほかの相手役（codex・kiro の CLI）を、テストでは起動しない。"""

    def refuse(spec: Any) -> None:
        raise AssertionError(f"テストで {spec.agent} を起動しようとした")

    monkeypatch.setattr(seats.agents, "run_agent", refuse)


class GitHub:
    """GitHub の偽物。PR の読み取り・コメント・PR の作成を記録する。"""

    def __init__(self) -> None:
        self.comments: list[str] = []
        self.created: list[dict[str, str]] = []

    def pull(self, main: Path, number: int) -> work.Pull:
        return work.Pull(number, "feat", "main", "t")

    def comment(self, main: Path, number: int, body: str) -> None:
        self.comments.append(body)

    def create_pr(self, main: Path, branch: str, base: str, title: str, body: str) -> int:
        self.created.append({"head": branch, "base": base, "title": title, "body": body})
        return 9


def _fake(monkeypatch: pytest.MonkeyPatch, reply: Reply) -> tuple[GitHub, list[str]]:
    """GitHub と AI を差し替える。`reply(回答の形, 作業場所, 指示)` が回答を返す。呼ばれた回答の形を順に記録する。"""
    hub, calls = GitHub(), []

    def call_ai(prompt: str, cwd: Path, seconds: float, schema: str, launch: Any) -> tuple[dict[str, Any], Spend, None]:
        calls.append(schema)
        return reply(schema, cwd, prompt), Spend(0.25), None  # サブスクリプションのアカウントの呼び出し（換算の額だけがある）

    for name in ("pull", "comment", "create_pr"):
        monkeypatch.setattr(work, name, getattr(hub, name))
    for module in (seats, work, refactor):
        monkeypatch.setattr(module, "call_ai", call_ai)
    return hub, calls


FINDING = {"severity": "major", "path": "b.txt", "line": 1, "body": "1 では足りない"}


def _origin(main: Path, branch: str) -> str:
    git(main, "fetch", "-q", "origin")
    return git(main, "show", f"origin/{branch}:b.txt")


def test_相手役の指摘を直して_push_し_次のラウンドで指摘が無くなれば終わる(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _project(repo, "true")
    _pull(repo)

    def reply(schema: str, tree: Path, prompt: str) -> dict[str, Any]:
        if schema == review.SCHEMA:  # 1 回目は 2 席とも同じ指摘、2 回目は指摘なし
            return {"findings": [FINDING] if "1 回目" in prompt else []}
        (tree / "b.txt").write_text("2\n")
        assert "[r1-1] [major] b.txt:1（claude・claude-2）" in prompt  # 2 席の同じ指摘は 1 件にまとまる
        return {"results": [{"id": "r1-1", "action": "fixed", "reason": "2 にした"}], "summary": "直した"}

    hub, calls = _fake(monkeypatch, reply)
    got = review.run(repo, 5, [], 3)
    assert got["status"] == "ok" and got["metrics"]["rounds"] == 2, got
    assert [f["action"] for f in got["items"]] == ["fixed"]
    assert calls == [review.SCHEMA, review.SCHEMA, work.FIX_SCHEMA, review.SCHEMA, review.SCHEMA]
    assert _origin(repo, "feat") == "2\n"
    (comment,) = hub.comments
    assert "| 1 | claude・claude-2 | 1 | 直した 1・見送った 0 |" in comment and "| 2 | claude・claude-2 | 0 | — |" in comment
    assert "読めた範囲の使用量: 0 トークン" in comment and "$" not in comment  # サブスクリプションだけならドルを書かない（#6351）


def test_直す_AI_が何も変えなければ_同じ指摘を回さずに終わり_見送りの理由を記録する(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(repo, "true")
    _pull(repo)

    def reply(schema: str, tree: Path, prompt: str) -> dict[str, Any]:
        if schema == review.SCHEMA:
            return {"findings": [FINDING]}
        return {"results": [{"id": "r1-1", "action": "declined", "reason": "仕様どおり"}], "summary": "見送った"}

    hub, _ = _fake(monkeypatch, reply)
    monkeypatch.chdir(repo)
    assert review.main(["run", "--pr", "5"]) == 0
    got = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert got["status"] == "ok" and got["metrics"]["rounds"] == 1
    assert _origin(repo, "feat") == "1\n"
    assert "→ 仕様どおり" in hub.comments[0]


def test_ラウンドの上限に当たれば_fix_limit_で止まる(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _project(repo, "true")
    _pull(repo)
    n = iter(range(10))

    def reply(schema: str, tree: Path, prompt: str) -> dict[str, Any]:
        if schema == review.SCHEMA:
            return {"findings": [FINDING]}
        (tree / "b.txt").write_text(f"{next(n)}0\n")
        return {"results": [{"id": "r1-1", "action": "fixed", "reason": "変えた"}], "summary": "直した"}

    hub, _ = _fake(monkeypatch, reply)
    got = review.run(repo, 5, [], 2)
    assert got["status"] == "stopped" and got["cause"]["kind"] == "fix_limit" and got["metrics"]["rounds"] == 2
    assert len(hub.comments) == 1


def test_結果を返さない相手役は外して続け_どの席も返さなければ_precondition_で止まる(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _project(repo, "true")
    _pull(repo)
    outcomes: list[Any] = [Failed("時間切れ"), {"findings": []}]  # 2 席のうち 1 席だけが返す

    def reply(schema: str, tree: Path, prompt: str) -> dict[str, Any]:
        found = outcomes.pop()
        if isinstance(found, Failed):
            raise found
        return found

    _fake(monkeypatch, reply)
    got = review.run(repo, 5, [], 3)
    assert got["status"] == "ok" and len(got["warnings"]) == 1 and "時間切れ" in got["warnings"][0]

    outcomes[:] = [Failed("止まった"), Failed("止まった")]
    with pytest.raises(work.Stop) as stop:
        review.run(repo, 5, [], 3)
    assert stop.value.kind == "precondition"


def test_手元の検査が直らなければ_push_せずに_test_failed_で止まる(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _project(repo, "test -f never-made")
    _pull(repo)

    def reply(schema: str, tree: Path, prompt: str) -> dict[str, Any]:
        if schema == review.SCHEMA:
            return {"findings": [FINDING]}
        (tree / "b.txt").write_text("2\n")
        return {"results": [], "summary": "直した"}

    _fake(monkeypatch, reply)
    with pytest.raises(work.Stop) as stop:
        review.run(repo, 5, [], 3)
    assert stop.value.kind == "test_failed" and "never-made" in stop.value.detail
    assert _origin(repo, "feat") == "1\n"


def test_直しの後は_直した所に関係する静的解析だけを流し_通ったものは流し直さない(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    log = repo.parent / "ran.log"

    def suite(name: str, *paths: str, check: str = "true", kind: str = "lint") -> dict[str, Any]:
        return {"name": name, "kind": kind, "command": f"echo {name} >> {log} && {check}", "paths": list(paths)}

    suites = [suite("a", "a.txt"), suite("b", "b.txt", check="grep -q 3 b.txt"), suite("docs", "docs"), suite("unit", "b.txt", kind="test")]
    (repo / ".ndf/project.json").write_text(json.dumps({"ci": {"required_checks": ["test"]}, "test": {"suites": suites}}))
    git(repo, "commit", "-qam", "検査")
    git(repo, "push", "-q")
    (repo / ".ndf/runtimes.json").write_text(json.dumps({"allowed": ["claude"]}))
    _pull(repo)

    def reply(schema: str, tree: Path, prompt: str) -> dict[str, Any]:
        if schema == review.SCHEMA:
            return {"findings": [FINDING] if "1 回目" in prompt else []}
        assert check_suites.AT_END_HEAD in prompt
        if "検査の出力" in prompt:
            (tree / "b.txt").write_text("3\n")
        else:
            (tree / "a.txt").write_text("2\n")
            (tree / "b.txt").write_text("2\n")
        return {"results": [{"id": "r1-1", "action": "fixed", "reason": "直した"}], "summary": "直した"}

    _fake(monkeypatch, reply)
    got = review.run(repo, 5, [], 3)
    assert got["status"] == "ok", got
    assert log.read_text().split() == ["a", "b", "b"]


PROPOSAL = {
    "path": "src/a.ts",
    "symbol": "a",
    "smell": "duplication",
    "technique": "extract_function",
    "rationale": "r",
    "plan": "p",
    "test_gap": False,
    "estimated_diff_lines": 4,
}


def test_提案を重なりの多い順にまとめ_適用した変更を新しいブランチで_PR_に出す_TypeScript(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (repo / "src").mkdir()
    (repo / "src/a.ts").write_text("function a() { return 1 }\nfunction b() { return 1 }\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "コード")
    _project(repo, "true")
    lone = {**PROPOSAL, "symbol": "b"}
    answers = [[PROPOSAL], [lone, PROPOSAL]]  # 2 席のどちらが先かは問わない

    def reply(schema: str, tree: Path, prompt: str) -> dict[str, Any]:
        if schema == refactor.PROPOSE_SCHEMA:
            assert "lang-typescript.md" in prompt and "propose.md" in prompt
            return {"items": answers.pop()}
        proposals = json.loads(prompt.split("```json\n")[1].split("\n```")[0])
        assert [(p["id"], p["symbol"], len(p["seats"])) for p in proposals] == [("P-1", "a", 2), ("P-2", "b", 1)]
        (tree / "src/a.ts").write_text("const one = () => 1\nfunction a() { return one() }\n")
        git(tree, "commit", "-qam", "Refactor: extract_function — src/a.ts#a\n\nItem-Id: P-1")
        items = [{"id": "P-1", "status": "done", "reason": "まとめた"}, {"id": "P-2", "status": "skipped", "reason": "P-1 で消えた"}]
        return {"items": items, "title": "a.ts の重複をまとめる", "summary": "重複をまとめた"}

    hub, _ = _fake(monkeypatch, reply)
    got = refactor.run(repo, None, [], [])
    assert got["status"] == "ok" and got["outputs"]["pr"] == 9
    (created,) = hub.created
    body, branch = created["body"], got["outputs"]["branch"]
    assert created["head"] == branch and created["base"] == "main"
    assert "| P-1 | `src/a.ts#a` | duplication | done | まとめた |" in body
    assert refactor.refactoring.PR_HEAD in body and "| 最大のファイルの行数 |" in body
    assert "読めた範囲の使用量: 0 トークン" in body and "$" not in body  # サブスクリプションだけならドルを書かない（#6351）
    git(repo, "fetch", "-q", "origin")
    assert "Item-Id: P-1" in git(repo, "log", "-1", "--format=%B", f"origin/{branch}")


def test_提案が無ければ_PR_を出さずに終わる(repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    _project(repo, "true")

    def reply(schema: str, tree: Path, prompt: str) -> dict[str, Any]:
        assert schema == refactor.PROPOSE_SCHEMA
        return {"items": []}

    hub, calls = _fake(monkeypatch, reply)
    monkeypatch.chdir(repo)
    assert refactor.main(["run"]) == 0
    got = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert got["status"] == "ok" and got["metrics"]["proposals"] == 0 and "outputs" not in got
    assert hub.created == [] and calls == [refactor.PROPOSE_SCHEMA, refactor.PROPOSE_SCHEMA]
