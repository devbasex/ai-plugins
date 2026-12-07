"""確定仕様化の口: 設計を確定仕様へ溶かした後の用語集の付け替え・文書の作り直し・設計の削除（N8a・#1715）。

SSOT を決められない語があれば、何も書かずに `spec_decide.SourceError` で止まる（書く前に判定する）。
コミットに入れるパスは、渡した確定仕様のすべて・用語集の SSOT と書き直した文書・消した設計である。
"""

from __future__ import annotations

import contextlib
import errno
import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path

from ndf.adapters.git import Git
from ndf.contracts import worker_paths
from ndf.contracts.worker_paths_open import others_write
from ndf.core import issue_docs
from ndf.domains.records import files, glossary
from ndf.domains.records import glossary_decide as gd
from ndf.domains.records import spec_decide as sd


class SpecError(ValueError):
    """渡した確定仕様か設計が読めない。"""


def _texts(root: Path, specs: Sequence[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for p in specs:
        try:
            out[p] = (root / p).read_text(encoding="utf-8")
        except OSError as exc:
            raise SpecError(f"確定仕様 {p} を読めない: {exc}") from exc
    return out


def _rel(root: Path, p: str) -> str:
    """渡したパスをリポジトリの根からの相対パス（`/` 区切り）にそろえる。根の外なら `SpecError`。

    `./issues/d.md` と `issues/d.md` を同じ設計として用語集の `pending_source` と検証するためにそろえる。
    """
    base = os.path.normpath(os.path.abspath(root))
    target = os.path.normpath(os.path.join(base, os.path.expanduser(p)))
    rel = os.path.relpath(target, base)
    if rel == os.curdir or rel == os.pardir or rel.startswith(os.pardir + os.sep):
        raise SpecError(f"リポジトリの中のファイルでない: {p}")
    return Path(rel).as_posix()


def finalize(root: Path, specs: Sequence[str], removed: Sequence[str], overrides: Mapping[str, str]) -> list[str]:
    """用語集の SSOT を付け替え、文書を作り直し、設計を消して、コミットに入れるパスを返す。

    渡したパス（確定仕様・消す設計・`overrides` のファイル）は、リポジトリの根からの相対パスにそろえてから使う。
    消す設計が通るディレクトリは、用語集を書く前に記述子で開いて確かめ（`_open_dirs`）、消し終えるまで開いたままにする。
    """
    if not specs:
        raise SpecError("確定仕様（--spec）が 1 つも無い")
    specs = list(dict.fromkeys(_rel(root, p) for p in specs))
    removed = list(dict.fromkeys(_rel(root, p) for p in removed))
    overrides = {term: _rel(root, p) for term, p in overrides.items()}
    texts = _texts(root, specs)
    missing = [p for p in removed if not (root / p).is_file()]
    if missing:
        raise SpecError("消す設計が無い: " + "、".join(missing))
    with contextlib.ExitStack() as stack:
        dirs = _open_dirs(stack, root, removed)
        # 用語集の設定が無いプロジェクトは、用語集の処理だけを省く（plan-to-spec と同じ）
        touched = _glossary(root, set(removed), texts, overrides) if files.path(root, "glossary").is_file() else []
        for p in removed:
            parts = Path(p).parts
            # 確かめた親の記述子に対する相対で消す（確かめた後にパスを解き直さない）
            os.unlink(parts[-1], dir_fd=dirs[parts[:-1]].fd)
        _remove_empty_dirs(dirs, removed)
    return sd.commit_paths(specs, touched, removed)


def _open_dirs(stack: contextlib.ExitStack, root: Path, removed: Sequence[str]) -> dict[tuple[str, ...], worker_paths.WorkDir]:
    """消す設計が通るディレクトリを根から 1 つずつ記述子で開いて確かめ、根からの要素の組ごとに返す。違えば `SpecError`。

    どのディレクトリもリンクでなく、呼んだ利用者（か root）の持ち物で、ほかの利用者が書き込めないことを、開いた記述子で
    確かめる（`issues/` そのものも含む）。確かめたディレクトリの中の名前はほかの利用者に差し替えられないので、消す設計も
    同じ確かめ（`check_owned`）を通してから、閉じるまでこの記述子に対する相対で消す。
    """
    try:
        dirs = {(): stack.enter_context(worker_paths.open_resolved(root))}
        for p in removed:
            parts = Path(p).parts
            for i in range(1, len(parts)):
                _open_once(stack, dirs, parts[:i])
            worker_paths.check_owned(dirs[parts[:-1]], [parts[-1]])
    except (worker_paths.EntryError, OSError) as exc:
        raise SpecError(f"消す設計の境界を確かめられない: {exc}") from exc
    return dirs


def _open_once(stack: contextlib.ExitStack, dirs: dict[tuple[str, ...], worker_paths.WorkDir], parts: tuple[str, ...]) -> None:
    """根からの要素の組 `parts` のディレクトリをまだ開いていなければ、開いた親から開いて確かめ、`dirs` に足す。"""
    if parts not in dirs:
        dirs[parts] = _open_owned(stack, dirs[parts[:-1]], parts[-1])


def _open_owned(stack: contextlib.ExitStack, parent: worker_paths.WorkDir, name: str) -> worker_paths.WorkDir:
    """`parent` の直下のディレクトリ `name` をリンクをたどらずに開き、開いた記述子のオーナーと書き込みの権限を確かめる。"""
    wd = stack.enter_context(worker_paths.open_existing_subdir(parent, name))
    st = os.fstat(wd.fd)
    if st.st_uid not in (0, os.geteuid()) or others_write(st):
        raise worker_paths.EntryUnsafe(str(wd.path), "foreign")
    return wd


def _remove_empty_dirs(dirs: Mapping[tuple[str, ...], worker_paths.WorkDir], removed: Sequence[str]) -> list[str]:
    """消した設計の親が Issue のディレクトリなら、確かめた記述子に対する `rmdir` で消し、消したディレクトリを返す。

    空かどうかは `rmdir` に判定させ、空でなければ（`ENOTEMPTY`・`EEXIST`）残す。追跡していないファイルが残るディレクトリは
    次の `check` が知らせる。`issues/` は消さない。
    """
    gone: list[str] = []
    for parent in sorted({Path(p).parts[:-1] for p in removed if issue_docs.dir_numbers(p)}):
        try:
            os.rmdir(parent[-1], dir_fd=dirs[parent[:-1]].fd)
        except OSError as exc:
            if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                raise
            continue
        gone.append("/".join(parent))
    return gone


def _glossary(root: Path, removed: set[str], texts: Mapping[str, str], overrides: Mapping[str, str]) -> list[str]:
    """用語集の SSOT を付け替えて文書を作り直し、書いたパス（SSOT と文書）を返す。"""
    lay = glossary.layout(root)
    g = glossary.load(root, lay)
    plan = sd.plan_glossary(g, removed, texts, overrides)
    applied = sd.apply_plan(g, plan) if plan is not None else g
    # 上限を超えるコンテキストがあれば、SSOT を書く前に止まる
    gd.render_files(applied, lay)
    if plan is not None:
        (root / lay.source).write_text(json.dumps(applied, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    written = [row["path"] for row in glossary.render(root, check=False)]
    return [lay.source, *written]


def commit(root: Path, paths: Sequence[str], message: str) -> str:
    """渡したパスだけをコミットし、コミットの sha を返す。git が失敗すれば `GitError`。"""
    git = Git(root)
    git.run("add", "-A", "--", *paths)
    # パスを渡して、ほかにステージ済みの変更があってもコミットへ入れない
    git.run("commit", "-q", "-m", message, "--", *paths)
    return git.rev_parse("HEAD")
