"""要求仕様書の移送（`ndf progress move-requirements`）のテストの共通部品。

`test_requirements_stage.py` と、旧い形のパスで記録した移送を扱う `test_requirements_stage_legacy.py` が使う。
"""

from __future__ import annotations

import ctypes
import errno
import functools
import hashlib
import json
import subprocess
from pathlib import Path, PurePosixPath
from typing import Optional

from ndf.contracts import worker_paths
from ndf.core import issue_docs
from ndf.progress import command, requirements_stage, requirements_stash, store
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

    monkeypatch.setattr(requirements_stash, "_rename_call", lambda: call)


# --- Git を起動せずに移送処理を直接呼ぶ（PR 5371 の r10-5） -------------------------------------------------

DIRECT = "m-direct"  # 直接呼ぶ移送のステートマシンの ID（退避先の名前を導くのに使う）
SHA = hashlib.sha256(BODY).hexdigest()


def direct_target(tmp_path: Path, *, original: Optional[bytes] = BODY, committed: Optional[bytes] = None) -> requirements_stage.MoveTarget:
    """作成済みの移送元（`original` を置いたメインディレクトリ）と移送先の、Git を読まない `MoveTarget`。

    コミット済みの内容（`committed`）と、移送先の HEAD をチェックアウトしたバイト列（`OLD`）は、Git を打つ代わりに先に入れておく。"""
    main, wt = tmp_path / "main", tmp_path / "wt"
    (main / MOVED).parent.mkdir(parents=True)
    wt.mkdir()
    if original is not None:
        (main / MOVED).write_bytes(original)
    target = requirements_stage.MoveTarget(main, tmp_path / "common", wt, f"{wt}#direct", (MOVED,))
    target.__dict__.update(committed={MOVED: committed}, checked_out=lambda path: OLD)
    return target


def direct_stash(target: requirements_stage.MoveTarget) -> Path:
    return target.main_dir / Path(MOVED).parent / requirements_stage._stash_name(DIRECT, MOVED)


def recorded_steps(monkeypatch) -> list:
    """進捗の追記を DB に書かずに並べる差し替え。並べた `MoveStep` の一覧を返す。"""
    steps: list = []
    monkeypatch.setattr(requirements_stage, "_record_move", lambda place, step: steps.append(step))
    return steps


def move_directly(
    target: requirements_stage.MoveTarget, last: Optional[requirements_stage.MoveStep] = None, moved_to: Optional[str] = None
) -> Optional[Path]:
    """`move_one` のうちロックと進捗の読み出しを除いた移送処理（`_move_from`）を直接呼ぶ。移送先に残した旧いファイルの場所を返す。"""
    where = PurePosixPath(MOVED)
    with worker_paths.open_workdir(target.main_dir / where.parent) as main:
        place_at = functools.partial(requirements_stage._Place, None, DIRECT, MOVED, SHA, target, main)
        return requirements_stage._move_from(main, requirements_stage._stash_name(DIRECT, MOVED), place_at, last, moved_to)
