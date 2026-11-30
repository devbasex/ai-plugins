"""単位の作業場所で、スプリントブランチとの衝突を解く手順（#2037 の決定 11）。

テンプレート `unit-base-sync`（部品 `base-sync` と `fix-base`）を単位の作業場所で流し、push はしない。NDF が始めたマージは
`<単位の保存先>/sprint-merge.json` に記録し、解けずに止まった場合と途中で中断した場合は、打ち直しで残ったマージの解消から続ける。
記録の形と保存先はこのモジュールだけが持つ。`units_invoke` を読み込まない（`units_invoke` がこのモジュールを読む）。
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from collections.abc import Callable, Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any, Optional, Protocol

from ndf.adapters.git import MERGE_HEAD, SURROGATE, Git
from ndf.contracts import result, worker_paths
from ndf.core import route
from ndf.core.plan import queue_decide
from ndf.core.plan import runner as plan_runner
from ndf.progress import units_flow
from ndf.progress.plan_runs import StageResult, StageRun, UnitsStopped

TEMPLATE = "unit-base-sync"
# 単位の保存先の下の、NDF が始めたマージの記録（`{"head": マージの前の HEAD, "state"?: 解けずに止まった後の作業場所の状態}`）
MARK_FILE = "sprint-merge.json"
# 単位の保存先の下の、解く手順の実行の保存先（回の記録とは別に番号を数える）
ROUNDS_DIR = queue_decide.BASE_SYNC
# 解く手順の保存先の下の、解く前の変更の写し
BEFORE_DIR = "before"
BASE_SYNC_STEP = queue_decide.BASE_SYNC


class Caller(Protocol):
    """プランを流す呼び出し（`units_invoke.Ports` の `call_plan`）。"""

    call_plan: Callable[[StageRun, Path], StageResult]


def _write(unit_dir: Path, held: Mapping[str, Any]) -> None:
    units_flow.write_round_record(unit_dir, MARK_FILE, json.dumps(held) + "\n")


def _record(unit_dir: Path) -> Optional[dict[str, Any]]:
    """マージの記録。呼んだ利用者が持ち、ほかが書き込めないものだけを読む。無いか形が違えば None。"""
    if not (unit_dir / MARK_FILE).is_file():
        return None
    with worker_paths.open_or_create(unit_dir) as wd:
        text = worker_paths.read_file(wd, MARK_FILE, owned=True)
    try:
        held = json.loads(text) if text is not None else None
    except ValueError:  # noqa: NDF401 ファイル: 形の違う記録は NDF のマージの記録とみなさず、今の扱い（作業場所の確かめ）にする
        return None
    return held if isinstance(held, dict) and isinstance(held.get("head"), str) else None


def begin_merge(unit_dir: Path, head: str) -> None:
    """NDF がマージを始める前に、その前の HEAD を記録する。"""
    _write(unit_dir, {"head": head})


def end_merge(unit_dir: Path) -> None:
    """マージが済んだか取り消した後に、記録を消す。"""
    (unit_dir / MARK_FILE).unlink(missing_ok=True)


def _merge_side_files(g: Git, *refs: str) -> set[str]:
    return {p for p in g.run("diff", "--name-only", "--no-renames", "-z", *refs, "--").split("\0") if p}


def _entry_bytes(path: Path) -> bytes:
    if path.is_symlink():
        return b"link:" + os.fsencode(os.readlink(path))
    if not path.is_file():
        return b"absent"
    return b"file:" + path.read_bytes()


def _state(g: Git, worktree: Path) -> str:
    """作業場所の状態の値。索引と、変更しているパスごとの内容の sha256。"""
    digest = hashlib.sha256(g.run("ls-files", "-s", "-z").encode("utf-8", SURROGATE))
    for name in sorted(set(g.status_paths())):
        for part in (os.fsencode(name), _entry_bytes(worktree / name)):
            digest.update(len(part).to_bytes(8, "big") + part)
    return digest.hexdigest()


def interrupted(worktree: Path, unit_dir: Path, remote: str, base: str) -> bool:
    """NDF が始めて残ったマージの続きを解けるか。`base` はスプリントブランチ（呼ぶ前に取得してある）。

    記録があり、HEAD が記録のままで、`MERGE_HEAD` がスプリントブランチの祖先で、変更しているパスがマージの両側のどちらかが
    変えたファイルだけで、解けずに止まった後に作業場所が変わっていなければ真。記録があって `MERGE_HEAD` が無ければ記録を消す。
    """
    held = _record(unit_dir)
    if held is None:
        return False
    g = Git(worktree)
    merging = g.commit_or_none(MERGE_HEAD)
    if merging is None:
        end_merge(unit_dir)
        return False
    if g.rev_parse("HEAD") != held["head"] or not g.is_ancestor(merging, f"refs/remotes/{remote}/{base}"):
        return False
    fork = g.run("merge-base", "HEAD", merging).strip()
    if set(g.status_paths()) - (_merge_side_files(g, fork, "HEAD") | _merge_side_files(g, fork, merging)):
        return False
    return "state" not in held or held["state"] == _state(g, worktree)


def next_dir(unit_dir: Path) -> Path:
    """次の `resolve` の保存先（呼び手はここへ単位の指示のファイルを書く）。

    最後の番号の保存先がまだ使われていなければ（指示のファイルだけ）それを使い、使っていれば次の番号にする。
    """
    root = unit_dir / ROUNDS_DIR
    numbers = sorted(int(p.name) for p in root.iterdir() if p.name.isdigit()) if root.is_dir() else []
    if not numbers:
        return root / "1"
    last = root / str(numbers[-1])
    used = (last / plan_runner.RUN_FILE).is_file() or (last / BEFORE_DIR).is_dir()
    return root / str(numbers[-1] + 1) if used else last


def _keep(g: Git, worktree: Path, target: Path) -> None:
    """変更しているファイルと追跡していないファイルを `target` へ写す（呼んだ利用者だけが読める。リンクはリンクのまま）。"""
    try:
        target.mkdir(mode=0o700, parents=True, exist_ok=True)
        for name in sorted(set(g.status_paths())):
            source, copy = worktree / name, target / name
            if not source.is_symlink() and not source.is_file():
                continue
            copy.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            copy.unlink(missing_ok=True)
            shutil.copyfile(source, copy, follow_symlinks=False)
            if not copy.is_symlink():
                copy.chmod(0o600)
    except OSError as exc:
        raise UnitsStopped("precondition", f"解く前の変更を {target} へ写せないので、衝突を解かない: {exc}") from None
    print(f"ndf progress: 中断した衝突の解消を続ける。解く前の変更を {target} へ写した", file=sys.stderr)


def resolve(
    run: StageRun,
    overrides: Mapping[str, route.Value],
    worktree: Path,
    unit_dir: Path,
    ports: Caller,
    resume: bool = False,
) -> StageResult:
    """テンプレート `unit-base-sync` を単位の作業場所で流す。`resume` が真なら残ったマージの続きから（`base-sync` を外す）。

    結果が `ok` で、`MERGE_HEAD` が無く、HEAD がマージする対象（流す前のスプリントブランチの HEAD か、残っていた
    `MERGE_HEAD`）を含めば成功で、記録を消す。ほかはマージを取り消さずに残し、記録に作業場所の状態を足して、停止の種類と
    `retry_after` を保った結果を返す。
    """
    g = Git(worktree)
    held = _record(unit_dir)
    round_dir = next_dir(unit_dir)
    ref = MERGE_HEAD if resume else f"refs/remotes/{overrides['remote']}/{overrides['base']}"
    target = g.rev_parse(ref)
    if resume and (held is None or "state" not in held):
        _keep(g, worktree, round_dir / BEFORE_DIR)
    head = g.rev_parse("HEAD")
    begin_merge(unit_dir, head)
    template = route.templates()[TEMPLATE]
    if resume:
        template = replace(template, plan=route.without_steps(route.expanded(template), (BASE_SYNC_STEP,)))
    inputs = {**run.plain().inputs, "worktree": str(worktree)}
    got = ports.call_plan(
        replace(run.plain(), name=TEMPLATE, template=template, inputs=inputs, overrides=dict(overrides), start=None), round_dir
    )
    solved = got.status == result.OK and g.commit_or_none(MERGE_HEAD) is None and g.is_ancestor(target, "HEAD")
    if solved:
        end_merge(unit_dir)
        return got
    _write(unit_dir, {"head": head, "state": _state(g, worktree)})
    if got.status != result.OK:
        return got
    detail = f"衝突を解く手順は終わったが、{target} をマージしたコミットになっていない（作業場所 {worktree}）"
    return StageResult(result.stopped(plan_runner.TOOL, "base_conflict", detail), {})
