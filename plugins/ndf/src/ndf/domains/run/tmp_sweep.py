"""専用の開発用コンテナの `/tmp` に残った、終わった会話の作業用フォルダと直に作られたファイルを消す（#6754）。

`scratch` が消すのは、`ndf run` が工程の子へ `TMPDIR` で渡した専用の一時領域だけである。その外に残るものを、`ndf supervisor` の
定期の片付けがここで拾う。対象は 2 つで、どちらもオーナーがこのプロセスと同じ UID のものだけにする。

- Claude Code の作業用フォルダ: `/tmp/claude-<uid>/` の 2 段目（`s/<番号>`・`<プロジェクト>/<会話の ID>` など）
- `/tmp` の直下に直に作られたもの（`ndf-benchmark-*`・`uv-*.lock`・AI や手順が `/tmp/<名前>` に書いたもの）

消すのは、次のすべてに当たるものだけである。

- 中のどれも `run.tmp-sweep` の秒より長く変わっていない。再開を待つ会話は、前の呼び出しから `run.talk-resume` の秒の内にしか
  続けないので、それより長いこの秒の間は残る
- 開いているプロセスが無い（作業ディレクトリ・開いたファイル・実行中のプログラムが中に無い）
- マウントの境目・ソケット・名前付きパイプを含まない
- 作業用フォルダなら、動いている Claude Code のプロセスのどれよりも前に作られた。作業用フォルダは会話のプロセスが起動した直後に作り、
  開いたままにしないので、後に作られたものは動いている会話（オーガナイザー・バトラーを含む）のものかもしれない
- Git の作業場所を含むなら、未コミットの変更も未 push のコミットも無い。あれば消さずに知らせる

`ndf run` の工程の一時領域（`scratch` の名前の形）は、その記録から `children.sweep_scratch` が消すので触れない。
利用者の PC で直に動く NDF は、ほかのアプリの一時ファイルに触れないよう、コンテナの外では何もしない。
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import sys
import time
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

import psutil

from ndf.adapters import git
from ndf.adapters.write_gate import SHARED_TMP
from ndf.contracts import limits
from ndf.core import settings as core_settings
from ndf.core.json_files import read_json, write_json
from ndf.domains.run import scratch

# 消すまでの変わらない秒と、片付けを打つ最短の間隔の秒
POLICY = "run.tmp-sweep"
# 消した件数と量の記録（記録の保存先の直下）
RECORD = "tmp-sweep.json"
# `ndf run` の工程の一時領域の名前（`scratch.create_scratch`）
_SCRATCH_NAME = re.compile(rf"^{re.escape(scratch.PREFIX)}\d+-[0-9a-f]{{8}}$")
# 知らせる Git の作業場所の数の上限（記録とログを大きくしない）
_SHOWN = 10


class Swept(NamedTuple):
    """1 回の片付けの結果。`removed` は消したパス、`size` はその量（バイト）、`unsaved` は未保存の変更があって残した Git の作業場所。"""

    removed: list[Path]
    size: int
    unsaved: list[Path]


class _Tree(NamedTuple):
    """候補 1 つを見た結果。`blocked` は消してはいけない形（マウント・ソケット・読めない所）を含むか。"""

    newest: float
    size: int
    blocked: bool
    repos: list[Path]


def sweep_due(folder: Path, root: Path = SHARED_TMP, now: Optional[float] = None) -> Optional[Swept]:
    """コンテナの中で、前の片付けから `run.tmp-sweep` の間隔が過ぎていれば片付け、記録の保存先 `folder` に件数と量を足す。
    コンテナの外か、間隔の内なら何もせず None。"""
    if not core_settings.in_container(os.environ):
        return None
    at = time.time() if now is None else now
    before = read_json(folder / RECORD)
    if before is not None and at - float(before["at"]) < limits.policy(POLICY).interval:  # type: ignore[operator]  # 方針が持つ値
        return None
    done = sweep_tmp(root, at)
    write_json(folder / RECORD, _with_totals(before, done, at))
    if done.removed or done.unsaved:
        print(_swept_line(done, root), file=sys.stderr, flush=True)
    return done


def sweep_tmp(root: Path, now: float, processes: Optional[Sequence[psutil.Process]] = None) -> Swept:
    """`root`（`/tmp`）の下の、終わった会話の作業用フォルダと直に作られたもので、消してよいものを消す。"""
    listed = list(psutil.process_iter()) if processes is None else list(processes)
    used = _used_paths(listed)
    oldest_claude = min((_claude_start(p) for p in listed if _is_claude(p)), default=None)
    limit = now - limits.seconds(POLICY)
    removed: list[Path] = []
    size = 0
    unsaved: list[Path] = []
    for path, work_folder in _sweep_targets(root):
        tree = _stale_tree(path, work_folder and oldest_claude is not None and _created(path) >= oldest_claude, limit, used)
        if tree is None:
            continue
        dirty = [r for r in tree.repos if not _repo_saved(r)]
        if dirty:
            unsaved += dirty
            continue
        if _drop_path(path):
            removed.append(path)
            size += tree.size
    return Swept(removed, size, unsaved)


def _stale_tree(path: Path, live_work: bool, limit: float, used: set[str]) -> Optional[_Tree]:
    """候補 `path` を見た結果。動いている会話の作業用フォルダ（`live_work`）・`limit` より新しいもの・消せない形・プロセスが使うものなら None。"""
    if live_work:
        return None
    tree = _scan_tree(path)
    if tree is None or tree.blocked or tree.newest > limit or _held_by_process(path, used):
        return None
    return tree


def _sweep_targets(root: Path) -> Iterable[tuple[Path, bool]]:
    """消す候補と、それが Claude Code の作業用フォルダか。オーナーが違うもの・工程の一時領域・このプロセスの一時領域は含めない。"""
    uid = os.getuid()
    own = os.environ.get("TMPDIR")
    work = root / f"claude-{uid}"
    for entry in _tmp_entries(root):
        if entry == work:
            for group in _tmp_entries(work):
                yield from ((p, True) for p in _tmp_entries(group) if _owned(p, uid))
            continue
        if _owned(entry, uid) and not _SCRATCH_NAME.match(entry.name) and (own is None or Path(own) != entry):
            yield entry, False


def _tmp_entries(folder: Path) -> list[Path]:
    """`folder` の直下（ディレクトリでなければ空）。"""
    try:
        return sorted(folder.iterdir()) if folder.is_dir() and not folder.is_symlink() else []
    except OSError:  # 読めない所は片付けない
        return []


def _owned(path: Path, uid: int) -> bool:
    try:
        return path.lstat().st_uid == uid
    except OSError:  # noqa: NDF401 ファイル: 消えかけのものは片付けない
        return False


def _created(path: Path) -> float:
    """作られた時刻の目安（状態の変わった時刻）。作られた時刻より前にはならないので、動いている会話のものを消す向きには外れない。"""
    try:
        return path.lstat().st_ctime
    except OSError:  # 消えかけのものは、動いている会話のものとして残す
        return float("inf")


def _scan_tree(path: Path) -> Optional[_Tree]:
    """`path` の中で最も新しく変わった時刻・量・消してはいけない形を含むか・Git の作業場所。消えていれば None。"""
    top = _status_or_none(path)
    if top is None:
        return None
    if not stat.S_ISDIR(top.st_mode):
        return _Tree(top.st_mtime, top.st_size, not _plain_kind(top) or os.path.ismount(path), [])
    newest, size, repos = top.st_mtime, 0, []
    blocked = os.path.ismount(path)
    for here, dirs, files in os.walk(path, onerror=lambda _e: None):
        if ".git" in dirs or ".git" in files:
            repos.append(Path(here))
        for info in filter(None, (_status_or_none(Path(here, name)) for name in [*dirs, *files])):
            newest, size = max(newest, info.st_mtime), size + info.st_size
            blocked = blocked or not _plain_kind(info) or info.st_dev != top.st_dev
    return _Tree(newest, size, blocked, repos)


def _status_or_none(path: Path) -> Optional[os.stat_result]:
    """`path` の状態。消えかけて読めなければ None（数えない）。"""
    try:
        return path.lstat()
    except OSError:  # noqa: NDF401 ファイル: 消えかけのものは数えない
        return None


def _plain_kind(info: os.stat_result) -> bool:
    """普通のファイル・ディレクトリ・シンボリックリンクか（ソケット・名前付きパイプ・デバイスは消さない）。"""
    return stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode)


def _used_paths(processes: Iterable[psutil.Process]) -> set[str]:
    """プロセスの作業ディレクトリ・開いたファイル・実行中のプログラムのパス。見られないプロセスは数えない（同じ UID のものは見られる）。"""
    return {f for p in processes for f in _process_paths(p) if f}


def _process_paths(p: psutil.Process) -> list[str]:
    """プロセス `p` の作業ディレクトリ・開いたファイル・実行中のプログラム。終わった・別の UID のプロセスは空。"""
    try:
        return [p.cwd(), p.exe(), *(f.path for f in p.open_files())]
    except psutil.Error:  # 終わった・別の UID のプロセスは見ない
        return []


def _held_by_process(path: Path, used: set[str]) -> bool:
    top = str(path)
    return any(u == top or u.startswith(top + os.sep) for u in used)


def _is_claude(p: psutil.Process) -> bool:
    """Claude Code の会話のプロセスか（起動の先頭の 2 つのどちらかが `claude` か、`claude-code` の中のプログラム）。"""
    try:
        head = p.cmdline()[:2]
    except psutil.Error:  # noqa: NDF401 外部コマンド: 終わった・見られないプロセスは数えない
        return False
    return any(os.path.basename(a) == "claude" or "claude-code" in a for a in head)


def _claude_start(p: psutil.Process) -> float:
    try:
        return float(p.create_time())
    except psutil.Error:  # 終わったプロセスは、動いている会話から外す
        return float("inf")


def _repo_saved(repo: Path) -> bool:
    """Git の作業場所 `repo` に、未コミットの変更も未 push のコミットも無いか。確かめられなければ偽（消さない）。

    `git status --porcelain -b` の 1 回で読む。先頭の行が追跡するブランチを持たないか、先へ進んでいれば未 push とみなす。"""
    try:
        done = git.run_git(["status", "--porcelain=v1", "-b"], repo)
    except git.GitError:  # noqa: NDF401 外部コマンド: 確かめられない作業場所は消さない
        return False
    lines = done.stdout.splitlines()
    if done.returncode != 0 or len(lines) != 1:
        return False
    return "..." in lines[0] and "[ahead" not in lines[0]


def _drop_path(path: Path) -> bool:
    """`path` を消し、消えたら真。"""
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, ignore_errors=True)
    else:
        path.unlink(missing_ok=True)
    return not os.path.lexists(path)


def _with_totals(before: Optional[dict[str, Any]], done: Swept, at: float) -> dict[str, Any]:
    """前の記録 `before`（初めてなら None）に、今回の件数と量を足した記録。"""
    removed, size = (0, 0) if before is None else (int(before["total_removed"]), int(before["total_bytes"]))
    return {
        "at": at,
        "removed": len(done.removed),
        "bytes": done.size,
        "unsaved": [str(p) for p in done.unsaved[:_SHOWN]],
        "total_removed": removed + len(done.removed),
        "total_bytes": size + done.size,
    }


def _swept_line(done: Swept, root: Path) -> str:
    line = f"{root} の片付け: {len(done.removed)} 件・{done.size / 1024**2:.1f} MB を消した"
    if done.unsaved:
        shown = "、".join(str(p) for p in done.unsaved[:_SHOWN])
        line += f"。未コミットか未 push の変更がある Git の作業場所 {len(done.unsaved)} 件は消さずに残した: {shown}"
    return line
