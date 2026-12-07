"""要求仕様書の移送（`ndf progress move-requirements`）のテストの共通部品。

`test_requirements_stage.py` と、旧い形のパスで記録した移送を扱う `test_requirements_stage_legacy.py` が使う。
"""

from __future__ import annotations

import ctypes
import errno
import json
import subprocess
from pathlib import Path

from ndf.core import issue_docs
from ndf.progress import command, requirements_stage, store
from ndf.progress.gate import entry

ISSUE = 3369
BODY = "# 要求仕様書\n\n元の Issue: https://github.com/o/r/issues/3369\n".encode()
MOVED = issue_docs.requirements_path(ISSUE)
OLD = "# 要求仕様書（コミット済みの旧版）\n".encode()


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", *args], check=True, capture_output=True)


def write(root: Path, body: bytes) -> None:
    (root / MOVED).parent.mkdir(parents=True, exist_ok=True)
    (root / MOVED).write_bytes(body)


def machine(repo: Path, tmp_path: Path, capsys, last_result, *, tracked: bool = False) -> tuple[str, Path]:
    """要求仕様書 `BODY` を記録したステートマシンと、別のブランチの worktree。`tracked` なら旧版をコミットしておく。"""
    if tracked:
        write(repo, OLD)
        git(repo, "add", MOVED)
    git(repo, "commit", "-q", "--allow-empty", "-m", "init")
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "sprint/x", str(wt))
    write(repo, BODY)
    out = tmp_path / "req.json"
    out.write_text(json.dumps({"steps": [], "summary": "要求を書いた", "outputs": {"requirements_docs": [MOVED]}}))
    code = command.main(["new", "s1", "--mode", "standard", "--issues", str(ISSUE), "--requirements", str(out)])
    made = last_result(capsys.readouterr().out)
    assert code == 0, made
    return made["metrics"]["machine_id"], wt


def move(capsys, last_result, tid: str, wt: Path) -> tuple[int, dict]:
    code = entry.progress_main(["move-requirements", tid, "--to", str(wt)])
    return code, last_result(capsys.readouterr().out)


def steps(tid: str) -> list[str]:
    root = command.store_root_of(Path.cwd())
    with store.open_store(store.default_url(root), root) as st, store.transaction(st) as conn:
        events = store.read_events(conn, tid)
    return [e.draft.payload["step"] for e in events if e.draft.kind == requirements_stage.MOVE_EVENT]


def stash(repo: Path, tid: str) -> Path:
    return repo / Path(MOVED).parent / f"{requirements_stage.STASH_PREFIX}{requirements_stage.run_mark(tid)}-{Path(MOVED).name}"


def no_atomic_rename(monkeypatch) -> None:
    """libc は関数を持つが、ファイルシステムが上書きしない名前の変更に未対応を返す環境にする（PR 5371 の r9-1）。"""

    def call(*args):
        ctypes.set_errno(errno.EINVAL)
        return -1

    monkeypatch.setattr(requirements_stage, "_rename_call", lambda: call)
