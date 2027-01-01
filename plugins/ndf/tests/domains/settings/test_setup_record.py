"""「NDF の設定を行うか」の回答を既定のブランチへ入れる（#7944）: 直接の push・保護で断られたときの PR・書きかけの扱い。

リモートは手元の空のリポジトリで代え、GitHub は偽の口に差し替える。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import git_sandbox
import pytest
from git_sandbox import sh

from ndf.domains.settings import decide, setup_record

RECORD = ".ndf/upgrades.json"
PULL = "https://example.com/pull/1"
DENIED = """#!/bin/sh
while read old new ref; do [ $ref = refs/heads/main ] && echo 'GH006: Protected branch update failed' >&2 && exit 1; done
exit 0
"""
OTHERS = {"version": 1, "items": {"phase": {"state": "declined", "reason": "使わない", "ndf_version": None}}}


class FakeHub:
    """作った PR を覚える、GitHub の口。担当者は付けない（付けられなくても PR は返る）。"""

    repo = "o/r"

    def __init__(self) -> None:
        self.pulls: list[dict[str, Any]] = []

    def rest(self, _method: str, _path: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.pulls.append(payload)
        return {"number": 1, "html_url": PULL}


class Clone:
    """空のリモートと、その clone。"""

    def __init__(self, base: Path) -> None:
        self.base, self.top, self.bare, self.hub = base, base / "repo", base / "hub.git", FakeHub()
        sh(base, "init", "-q", "--bare", "-b", "main", "hub.git")
        sh(base, "init", "-q", "-b", "main", "repo")
        sh(self.top, "remote", "add", "origin", str(self.bare))

    def put(self, path: str, text: str) -> None:
        (self.top / path).parent.mkdir(exist_ok=True)
        (self.top / path).write_text(text, encoding="utf-8")

    def setup(self, answer: str = "no", hub_of: Any = None) -> dict[str, Any]:
        hub: Any = self.hub
        return decide.record_setup(self.top, answer, "今は決めない", None, hub_of or (lambda _git, _remote: hub))

    def here(self) -> str:
        return (self.top / RECORD).read_text(encoding="utf-8")

    def there(self, ref: str = "main") -> dict[str, Any]:
        return json.loads(sh(self.bare, "show", f"{ref}:{RECORD}"))

    def protect(self) -> None:
        hook = self.bare / "hooks/pre-receive"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(DENIED, encoding="utf-8")
        hook.chmod(0o755)


@pytest.fixture
def empty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Clone:
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    monkeypatch.setenv("NDF_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    for name in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CODEX_THREAD_ID", "NDF_AI_CHILD", "NDF_FACTORY_RUN"):
        monkeypatch.delenv(name, raising=False)
    return Clone(tmp_path)


@pytest.fixture
def clone(empty: Clone) -> Clone:
    """既定のブランチに、対応の項目の記録がある。"""
    empty.put(RECORD, json.dumps(OTHERS))
    empty.put("README.md", "x\n")
    sh(empty.top, "add", "-A")
    sh(empty.top, "commit", "-q", "-m", "c")
    sh(empty.top, "push", "-q", "origin", "main")
    return empty


def test_回答は既定のブランチに入り_ほかの記録は変わらず_手元にも届く(clone: Clone) -> None:
    got = clone.setup()
    row = clone.there()
    assert (got["status"], row["setup"]["choice"], row["items"]) == ("ok", "no", OTHERS["items"])
    assert json.loads(clone.here()) == row


def test_ほかのブランチで打っても_そのブランチのコミットと書きかけを巻き込まない(clone: Clone) -> None:
    sh(clone.top, "switch", "-q", "-c", "work")
    clone.put("only-here.txt", "x\n")
    sh(clone.top, "add", "-A")
    sh(clone.top, "commit", "-q", "-m", "作業")
    clone.put("README.md", "書きかけ\n")
    clone.put("staged.txt", "x\n")
    clone.put(RECORD, json.dumps({**OTHERS, "items": {}}))
    sh(clone.top, "add", "staged.txt")

    def mine() -> tuple[str, ...]:
        return sh(clone.top, "status", "--porcelain"), sh(clone.top, "rev-parse", "HEAD"), clone.here()

    before = mine()
    assert (clone.setup("yes")["status"], mine()) == ("ok", before)
    assert sh(clone.bare, "diff", "--name-only", "main~1", "main").split() == [RECORD]
    assert (clone.there()["setup"]["choice"], clone.there()["items"]) == ("yes", OTHERS["items"])


def test_既定のブランチの上の書きかけと重なれば_手元を変えずに知らせる(clone: Clone) -> None:
    mine = json.dumps({**OTHERS, "items": {}})
    clone.put(RECORD, mine)
    got = clone.setup()
    assert (clone.there()["setup"]["choice"], clone.here()) == ("no", mine)
    assert "手元のファイルは変えていない" in got["summary"]


def test_ほかの_PC_が先に進めた既定のブランチの上に足す(clone: Clone) -> None:
    sh(clone.base, "clone", "-q", str(clone.bare), "other")
    sh(clone.base / "other", "commit", "-q", "--allow-empty", "-m", "ほかの PC")
    sh(clone.base / "other", "push", "-q", "origin", "main")
    assert clone.setup()["status"] == "ok"
    assert sh(clone.bare, "log", "-1", "--format=%s", "main~1", strip=True) == "ほかの PC"


def test_保護で断られたら_同じ記録の_PR_を作り_結果に_URL_を出す(clone: Clone) -> None:
    clone.protect()
    before = sh(clone.bare, "rev-parse", "main")
    got = clone.setup()
    pull = clone.hub.pulls[0]
    assert got["status"] == "ok" and PULL in got["summary"]
    assert (pull["base"], clone.there(pull["head"])["setup"]["choice"]) == ("main", "no")
    assert sh(clone.bare, "rev-parse", "main") == before


def test_保護で断られ_GitHub_のリモートでもなければ_何も残さずに止まる(clone: Clone) -> None:
    clone.protect()
    before = sh(clone.bare, "for-each-ref")
    assert clone.setup(hub_of=setup_record.github_of)["status"] == "stopped"
    assert (sh(clone.bare, "for-each-ref"), sh(clone.top, "status", "--porcelain")) == (before, "")


def test_空のリモートでは_作業場所のファイルに書く(empty: Clone) -> None:
    assert empty.setup()["status"] == "ok"
    assert json.loads(empty.here())["setup"]["choice"] == "no"
    assert sh(empty.bare, "for-each-ref") == ""
