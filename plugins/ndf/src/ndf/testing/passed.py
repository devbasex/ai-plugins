"""手元で通った検査の記録（#8081）。同じ中身で通った suite を `ndf run` の検査の工程が流し直さないために、通ったことだけを残す。

- 中身は、作業場所のファイル（コミットしていない変更と、無視していない新しいファイルを含む）と suite の設定のすべてで見分ける。git が無視するファイルは見ない
- 対象 `paths` を書いた suite は、対象に当たるファイルと設定のファイルだけを見る（#8172）。設定のファイルも見るのは、対象の判定（`check_suites`）が、
  設定のファイルを変えたら対象では飛ばさないのと合わせるためである
- 記録は作業場所（リンクした worktree）の git ディレクトリに置き、作業場所を消すと一緒に消える。主 worktree の実行は残さない
- 流し始めに前の記録を消し、通ったときだけ置く。落ちた・時間切れ・途中で止まった実行は、通ったことにならない
- 流している間に中身が変わったら、どの中身で通ったかが分からないので残さない
"""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters.git import Git, GitError, nul_paths, repo_roots
from ndf.adapters.git_isolated import INDEX_FILE, git_with_env
from ndf.core import places
from ndf.testing import declared, means, scoped

log = logging.getLogger(__name__)

Suite = Mapping[str, Any]
# 記録を置く、作業場所の git ディレクトリの下のディレクトリ。通った中身ごとに空のファイルを 1 つ置く
FOLDER = "ndf-passed"


class Started(NamedTuple):
    """流し始めた suite と、そのときの中身の記録のパス。"""

    suite: Suite
    mark: Path


def has_passed(cwd: Path, suite: Suite) -> bool:
    """`suite` が、作業場所 `cwd` の今の中身で通っているか。中身を読めなければ偽。"""
    mark = _mark_path(cwd, suite)
    return mark is not None and mark.is_file()


def begin_pass(cwd: Path, suites: Sequence[Suite]) -> list[Started]:
    """`suites` を流し始める。今の中身の前の記録は消す。中身を読めなければ空。"""
    started = [Started(s, mark) for s in suites if (mark := _mark_path(cwd, s)) is not None]
    for one in started:
        one.mark.unlink(missing_ok=True)
    return started


def keep_pass(cwd: Path, started: Sequence[Started]) -> None:
    """通った `started` を記録する。中身が流し始めから変わっていれば残さない。"""
    for suite, mark in started:
        if _mark_path(cwd, suite) == mark:
            try:
                mark.parent.mkdir(exist_ok=True)
                mark.touch()
            except OSError as exc:  # 残せなければ、次に流し直すだけで済む
                log.warning("通った検査の記録を残せない", extra={"error": str(exc), "path": str(mark)})


def suites_of(command: str, cwd: Path) -> list[Suite]:
    """`command` が設定のコマンドのままの suite。手元で流さない suite（CI に任せるテスト）は含まない。"""
    try:
        found = declared.read_ndf_settings(cwd)
    except declared.NdfSettingsError:  # 設定を読めなければ、記録を残さずに流す
        return []
    project = found[1] if found is not None else None
    if not isinstance(project, Mapping):
        return []
    return [s for s in means.local_checks(project) if str(s["command"]).strip() == command.strip()]


def _mark_path(cwd: Path, suite: Suite) -> Optional[Path]:
    """今の中身の記録のパス。作業場所の根でないか、中身を読めなければ None。"""
    try:
        roots = repo_roots(cwd)
        if roots.top != cwd.resolve() or roots.git_dir == roots.common:
            return None
        files = _files_seen(roots.top, roots.git_dir / "index", suite)
    except (GitError, OSError):  # noqa: NDF401 外部コマンド: 中身を読めなければ、記録を使わずに流す
        return None
    content = json.dumps([files, suite], ensure_ascii=False, sort_keys=True)
    return roots.git_dir / FOLDER / hashlib.sha256(content.encode("utf-8")).hexdigest()


def _files_seen(top: Path, index: Path, suite: Suite) -> list[str]:
    """`suite` の結果を決めるファイルの、モード・中身の id・パスの行。一時のインデックスで読み、作業場所のインデックスを変えない。

    サブモジュールの中のコミットしていない変更は行に表れないので、あれば `GitError`。"""
    with tempfile.TemporaryDirectory() as folder:
        scratch = Path(folder) / "index"
        if index.is_file():
            shutil.copy2(index, scratch)
        git = git_with_env(Git(top), {INDEX_FILE: str(scratch)})
        git.run_bytes("add", "-A")  # 環境変数を渡せるのは `run_bytes` だけ
        git.run_bytes("diff", "--quiet", "--ignore-submodules=none")
        rows = nul_paths(git.run_bytes("ls-files", "-s", "-z").decode("utf-8", "backslashreplace"))
    settings = places.file_relpath("project")
    return [row for row in rows if (path := row.partition("\t")[2]) == settings or scoped.covers_any(suite, [path])]
