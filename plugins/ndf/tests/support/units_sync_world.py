"""承認した文書の反映（`ndf.progress.units_sync`）のテストが共有する、送り先・作業場所・承認の記録の組み立てと補助。

送り先の URL は `git@github.com:o/r.git` で、`GIT_SSH_COMMAND` の偽の ssh が手元の bare リポジトリで受ける
（`insteadOf` で手元へ向けると、送り先の確かめが拒否するため）。PR の読み取りは偽の hub、承認の記録の読み取りは差し替える。
"""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import git_sandbox
import strategy_fixture

from ndf.domains.records import issues_entry
from ndf.progress import command, definition, design_record, stages, store, units_sync

URL, REPO = "git@github.com:o/r.git", "o/r"
SPRINT, ISSUE, PR = "sprint/s1", 3, 7
DOCS = {
    "issues/issue-3-plan.units.json": '{"issues": [3]}\n',
    "issues/issue-3-plan.md": "# 実装計画\n",
    "issues/issue-3-requirements.md": "# 要求\n",
    "issues/issue-3-design.md": "# 設計\n",
    "issues/issue-3-design-detail.md": "# 詳細設計\n",
}
PLAN = "issues/issue-3-plan.md"
# 旧い形で承認した文書は、新しい形のパスへ反映される（#5300 の決定 3）
DEST = {name: f"issues/3/{name.removeprefix('issues/issue-3-')}" for name in DOCS}
NEW_PLAN = DEST[PLAN]
PROJECT = {"branch_strategy": strategy_fixture.section("plugin")}


def sh(cwd: Path, *args: str) -> str:
    return git_sandbox.sh(cwd, *args, strip=True, identity=True)


def write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")


def commit(root: Path, files: dict[str, str], message: str) -> str:
    write(root, files)
    sh(root, "add", "--", *files)
    sh(root, "commit", "-q", "-m", message)
    return sh(root, "rev-parse", "HEAD")


def build_template(tmp_path_factory) -> Path:
    """送り先の bare リポジトリと作業場所。設計 PR の head は `design` ブランチで、送り先ではスプリントへマージ済みの扱い。"""
    base = tmp_path_factory.mktemp("sync-template")
    work, bare = base / "work", base / "bare.git"
    sh(base, "init", "-q", "--bare", "-b", "main", str(bare))
    sh(base, "init", "-q", "-b", "main", str(work))
    for key, value in (("user.name", "t"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
        sh(work, "config", key, value)
    commit(work, {".ndf/project.json": json.dumps(PROJECT), ".gitignore": "ignored\n", "README.md": "x\n"}, "init")
    sh(work, "push", "-q", str(bare), "HEAD:refs/heads/main", f"HEAD:refs/heads/{SPRINT}")
    sh(work, "switch", "-q", "-c", "design")
    head = commit(work, DOCS, "設計")
    sh(work, "push", "-q", str(bare), "HEAD:refs/heads/design")
    sh(work, "switch", "-q", "-c", SPRINT, "main")
    sh(work, "remote", "add", "origin", URL)
    (base / "head").write_text(head, encoding="utf-8")
    return base


def build_world(template, tmp_path, monkeypatch) -> Iterator[SimpleNamespace]:
    """作業場所・送り先・偽の ssh・承認の記録・ステートマシン・偽の hub。一番上のエントリポイント（`ndf.__main__`）と同じく、
    移行の部品も差し込む。"""
    monkeypatch.setattr(command, "issue_docs", issues_entry)
    shutil.copytree(template / "work", tmp_path / "work")
    shutil.copytree(template / "bare.git", tmp_path / "bare.git")
    work, bare = tmp_path / "work", tmp_path / "bare.git"
    ssh = tmp_path / "ssh"
    ssh.write_text(f'#!/bin/sh\nfor last; do :; done\nexec "${{last%% *}}" "{bare}"\n', encoding="utf-8")
    ssh.chmod(0o755)
    git_sandbox.isolate_git(tmp_path, monkeypatch)
    monkeypatch.setenv("GIT_SSH_COMMAND", str(ssh))
    monkeypatch.setenv("GIT_SSH_VARIANT", "simple")
    monkeypatch.delenv("NDF_MACHINE_ID", raising=False)
    monkeypatch.chdir(work)
    head = (template / "head").read_text(encoding="utf-8")
    record = {
        "review": {"repo": REPO, "pr": PR, "head": head, "base": SPRINT},
        "sprint_branch": SPRINT,
        "targets": {"issues": [ISSUE]},
        "units": [{"file": "issues/issue-3-plan.units.json"}],
    }
    monkeypatch.setattr(design_record, "approved_of", lambda v: w.record)
    pull = SimpleNamespace(merged=True, head_sha=head, base_ref=SPRINT, head_ref="design")
    read: list[int] = []

    def hub(repo: str):
        return SimpleNamespace(pull=lambda n: read.append(n) or w.pull)

    root = tmp_path / "store"
    root.mkdir()
    w = SimpleNamespace(work=work, bare=bare, head=head, record=record, pull=pull, read=read, hub=hub)
    with store.open_store(f"sqlite:///{root / 'progress.sqlite'}", root) as st:
        w.st = st
        w.context = {"issues": [ISSUE], "mode": "standard", "branch": SPRINT, "worktree": str(work)}
        w.machine = machine_of(st, "s1", w.context)
        yield w


def machine_of(st, name: str, context: dict, repo: str = URL) -> str:
    doc = {**stages.snapshot_dict(definition.load_definition("standard")), "context": context, "enablement": {}}
    with store.transaction(st) as conn:
        return store.create_machine(conn, ("sprint", repo, name), None, doc, [])


def sync(w, machine: str | None = None) -> dict:
    return units_sync.sync_approved(w.st, machine or w.machine, w.work, w.hub)


def remote(w, ref: str = SPRINT) -> str:
    return sh(w.bare, "rev-parse", f"refs/heads/{ref}")


def kind(out: dict) -> str:
    return out["cause"]["kind"]


def untouched(w, out: dict, expected: str) -> None:
    """止まり（停止理由の種類は `expected`）、コミットも push も起きていない。"""
    before_head, before_remote = w.before
    assert out["status"] == "stopped" and kind(out) == expected, out
    assert (sh(w.work, "rev-parse", "HEAD"), remote(w)) == (before_head, before_remote)


def snapshot(w) -> None:
    w.before = (sh(w.work, "rev-parse", "HEAD"), remote(w))


def delivered(w) -> None:
    assert remote(w) == sh(w.work, "rev-parse", "HEAD")
    for name, text in DOCS.items():
        assert sh(w.bare, "show", f"refs/heads/{SPRINT}:{DEST[name]}") == text.strip()


def approve_more(w, tmp_path, files: dict[str, str]) -> None:
    """承認した HEAD を、設計のブランチに `files` を足したコミットへ進める。"""
    other = tmp_path / "other"
    sh(tmp_path, "clone", "-q", "-b", "design", str(w.bare), str(other))
    head = commit(other, files, "資料を足す")
    sh(other, "push", "-q", "origin", "HEAD:refs/heads/design")
    w.record["review"]["head"] = w.pull.head_sha = head
