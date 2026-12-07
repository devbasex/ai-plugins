"""`ndf records issues cleanup` のテストの前提（#5300 の決定 5）。仮の作業場所・スプリント・GitHub と、一覧の承認まで。"""

from __future__ import annotations

import fcntl
import json
import os
import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import git_sandbox
import pytest

from ndf.adapters.github import GitHubError
from ndf.adapters.github_pulls import Unread
from ndf.checks import spec_model
from ndf.contracts import result
from ndf.core import places
from ndf.domains.records import issues_ask
from ndf.progress import issues_entry, model, store
from ndf.progress.gate import finishing

COMMIT, BLOB, OTHER_BLOB = "1" * 40, "b" * 40, "c" * 40
SPEC = "docs/specifications/x.md"
SPEC_VERSION = f"commit:{COMMIT},blob:{BLOB}"


class Hub:
    """中身を移した先のバージョン（`aliased`）と、片付けの条件（`aliased_partial`）の照会を返す GitHub。

    `states` は Issue の開閉（無い番号は閉じている）、`failing` なら 1 つも読めない。`calls` は照会の回数。"""

    def __init__(self) -> None:
        self.states: dict[int, str] = {}
        self.tip: dict[str, str] = {SPEC: BLOB}
        self.history = {COMMIT}
        self.bodies: dict[int, str] = {}
        self.calls = 0
        self.asked: list[str] = []
        self.failing = False

    def aliased(self, selections: dict[str, str]) -> dict[str, Any]:
        if self.failing:
            raise GitHubError("down")
        return {k: self._one(v) for k, v in selections.items()}

    def aliased_partial(self, selections: dict[str, str]) -> tuple[dict[str, Any], list[Unread]]:
        self.calls += 1
        self.asked += selections.values()
        if self.failing:
            return dict.fromkeys(selections), [Unread(tuple(selections), GitHubError("down"))]
        return {k: self._one(v) for k, v in selections.items()}, []

    def _one(self, sel: str) -> Any:
        if sel.startswith("defaultBranchRef"):
            path = re.search(r'file\(path: "(.*?)"\)', sel)
            head = re.search(r'compare\(headRef: "([0-9a-f]+)"\)', sel)
            assert path is not None and head is not None, sel
            tip = self.tip.get(path.group(1))
            return {
                "target": {"file": {"oid": tip} if tip else None},
                "compare": {"status": "BEHIND" if head.group(1) in self.history else "DIVERGED"},
                "at": {"object": {"oid": BLOB}},
            }
        if m := re.fullmatch(r"issue\(number: (\d+)\) \{ state \}", sel):
            return {"state": self.states.get(int(m.group(1)), "CLOSED")}
        m = re.search(r"issueOrPullRequest\(number: (\d+)\)", sel)
        assert m is not None, sel
        body = self.bodies.get(int(m.group(1)))
        return {"kind": "Issue", "body": body} if body is not None else None


class Sandbox:
    """仮の作業場所（メインディレクトリ）と、そのスプリントの保存先。"""

    def __init__(self, root: Path, st: store.Store, sprint: str, capsys: pytest.CaptureFixture[str], last_result: Any) -> None:
        self.root, self.st, self.sprint = root, st, sprint
        self.hub = Hub()
        self._capsys, self._last = capsys, last_result

    def hub_of(self, _repo: str) -> Any:
        return self.hub

    def new_sprint(self, name: str) -> str:
        assert finishing.main(["new", name, "--mode", "light", "--issues", "5300"]) == 0
        return self._last(self._capsys.readouterr().out)["metrics"]["machine_id"]

    def end(self, sprint: str | None = None, *, purge: bool = False) -> dict[str, Any]:
        """スプリントを中止にする。中止が打つ完全な削除（`issues_entry.purge_ended`）は、`purge` が偽なら外し（削除そのものを確かめる
        テストは `issues_purge.purge` を直に打つ）、真なら仮の GitHub で打つ。中止の結果を返す。"""
        with pytest.MonkeyPatch.context() as mp:
            if purge:
                mp.setattr(issues_entry, "hub_of", self.hub_of)
            else:
                mp.setattr(issues_entry, "purge_ended", lambda *_a: ([], None))
            code = finishing.main(["cancel", sprint or self.sprint, "--reason", "終えた"])
        out = self._last(self._capsys.readouterr().out)
        assert code == 0, out
        return out

    def memo(self, rel: str = "issues/7/memo.md", text: str = "memo\n") -> str:
        (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
        (self.root / rel).write_text(text, encoding="utf-8")
        return rel

    def propose(
        self, *paths: str, dest: str = SPEC, version: str = SPEC_VERSION, sprint: str | None = None, operation: str = "cleanup"
    ) -> dict[str, Any]:
        req = issues_ask.Proposal(
            operation, list(paths), dict.fromkeys(paths, dest), dict.fromkeys(paths, version), sprint or self.sprint, None
        )
        got = issues_ask.propose_list(self.st, self.root, req, hub=self.hub_of)
        assert got["status"] == "ok", got
        return got

    def answer(self, got: dict[str, Any], value: str = "approved", answer_id: str | None = None) -> dict[str, Any]:
        via = "chat" if answer_id is None else "lane"
        reply = issues_ask.Reply(got["metrics"]["list"], got["metrics"]["sha256"], value, "u", via, answer_id)
        out = issues_ask.answer(self.st, reply, machine_env=None, main_dir=self.root)
        assert out["status"] == "ok", out
        return out

    def approved(self, *paths: str, **kw: Any) -> str:
        """`paths` の一覧を保存して承認し、一覧の識別子を返す。"""
        got = self.propose(*paths, **kw)
        self.answer(got)
        return got["metrics"]["list"]

    def list_file(self, list_id: str) -> Path:
        return self.root / ".ndf" / "var" / "issues-lists" / f"{list_id}.json"

    def record_dir(self, list_id: str) -> Path:
        return self.root / ".ndf" / "var" / "issues-cleanup" / list_id

    def quarantined(self, list_id: str, index: int = 0, name: str = "memo.md") -> Path:
        return self.record_dir(list_id) / str(index) / name

    def record(self, list_id: str) -> list[dict[str, Any]]:
        return json.loads((self.record_dir(list_id) / "record.json").read_text(encoding="utf-8"))["rows"]

    def journal(self) -> list[dict[str, Any]]:
        path = self.root / ".ndf" / "var" / "issues-purged.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []

    def answer_locked(self) -> bool:
        """行ごとの回答のロック（`issues_ask.RowLocks` の `answer-<nn>.lock`）のどれかを、ほかの記述子が持っているか（待たずに確かめる）。"""
        return self.answer_locks_held() > 0

    def answer_locks_held(self) -> int:
        """行ごとの回答のロックのうち、ほかの記述子が持っている区画の数（待たずに確かめる）。"""
        held = 0
        for path in (self.root / ".ndf" / "var" / "issues-lists").glob("answer-*.lock"):
            fd = os.open(path, os.O_RDWR)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                held += 1
            finally:
                os.close(fd)
        return held

    def restore_orders(self) -> list[dict[str, Any]]:
        """リポジトリの記録にある、元のパスへ戻す人の指示（`issues_restore_ordered`）。"""
        mid = model.repo_machine_id("https://github.com/o/r.git")
        with store.transaction(self.st) as conn:
            found = store.read_events_of_kind(conn, [mid], issues_ask.RESTORE_EVENT)
        return [e.draft.payload for e in (found[mid] if mid in found else []) if e.draft.payload is not None]

    def reports(self) -> list[dict[str, Any]]:
        folder = self.root / ".ndf" / "var" / "issues-purge-reports"
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))] if folder.is_dir() else []


def valid(got: dict[str, Any]) -> dict[str, Any]:
    """結果が records の結果のスキーマを通ることを確かめて返す。"""
    assert result.errors(got, result.code_for(got)) == [], got
    validator = spec_model.result_validator("records")
    assert validator is not None
    assert [e.message for e in validator.iter_errors(got)] == [], got
    return got


@pytest.fixture
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], last_result: Any) -> Iterator[Sandbox]:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    root = tmp_path / "r"
    root.mkdir()
    git_sandbox.sh(root, "init", "-q", "-b", "main")
    git_sandbox.sh(root, "remote", "add", "origin", "https://github.com/o/r.git")
    (root / "README.md").write_text("x\n", encoding="utf-8")
    git_sandbox.sh(root, "add", "-A")
    git_sandbox.sh(root, "commit", "-qm", "root", identity=True)
    monkeypatch.chdir(root)
    monkeypatch.delenv("NDF_MACHINE_ID", raising=False)
    places.forget()
    assert finishing.main(["new", "s1", "--mode", "light", "--issues", "5300"]) == 0
    sprint = last_result(capsys.readouterr().out)["metrics"]["machine_id"]
    state = places.prepare(places.STATE, root)
    with store.open_existing(store.default_url(state), state) as st:
        yield Sandbox(root, st, sprint, capsys, last_result)
    places.forget()
