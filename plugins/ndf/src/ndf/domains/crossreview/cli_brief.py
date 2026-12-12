"""修正の入力の引数の読み取りと、サブコマンド `brief`（`cli.py` から分けた。#5304 の決定 2・3・11）。"""

from __future__ import annotations

import argparse
import os
import secrets
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf import safe_read
from ndf.adapters import git, git_remote
from ndf.contracts import worker_paths
from ndf.core.converge import worktree
from ndf.domains.crossreview import fix_brief, reviewed_pr, settings, threads

# `brief` が書くファイルの先頭の行。この行で始まる既存のファイルだけを作り直す
MARK = "<!-- ndf-cross-review-brief -->"
# 範囲のファイルまでにたどるリンクの数の上限（循環で止まらない）
_LINKS = 40


class Host(NamedTuple):
    """`cli` から受け取る口。`main` は実行者のメインディレクトリ（`run` と同じ確かめ）、`readers` は作業場所から PR を読む口を作る。"""

    stopping: Callable[[Callable[[], Any]], Any]  # `cli._or_stop`
    ok: Callable[..., int]
    stop: Callable[..., int]
    every_section: Callable[[str], bool]
    main: Callable[[Path], Path]
    readers: Callable[[Path], Callable[[int], threads.Reader]]


def _outside_path(path: Path, tree: Path) -> Path:
    """`path` のリンクを解いた実体のパス。実体か、途中でたどるリンクが `tree`（PR の worktree の実体）の中にあれば `ValueError`。

    実体だけを確かめると、worktree の中のリンクから実行者の非公開のファイルを読ませられるので、リンクを 1 つずつ確かめる。"""
    here, todo, links = Path("/"), list(reversed(path.absolute().parts[1:])), 0
    while todo:
        part = todo.pop()
        if part == "..":
            here = here.parent
            continue
        if not (here / part).is_symlink():
            here = here / part
            continue
        links += 1
        if links > _LINKS or settings._inside(here, tree):
            raise ValueError("PR の worktree の中のリンクを通るか、リンクが循環している")
        target = Path(os.readlink(here / part))
        if target.is_absolute():
            here = Path("/")
        todo += reversed([p for p in target.parts if p != "/"])
    if settings._inside(here, tree):
        raise ValueError("PR が書き換えられる worktree の中にある。worktree の外へ置く")
    return here


def _read_scope_file(given: str, wt: Path) -> str:
    """`--scope-file` の中身。実行者だけが書き換えられる、worktree の外の通常のファイルだけを読む。読めなければ `ValueError`。"""
    try:
        real = _outside_path(Path(given), Path(os.path.realpath(wt)))
        # 確かめた後に途中をリンクへ差し替えられても別の場所を開かないよう、根からリンクをたどらずに開く
        with worker_paths.open_workdir(real.parent) as wd:
            worker_paths.check_unshared(wd, real.name)
            data = worker_paths.read_bytes(wd, real.name, trusted=True)
        if data is None:
            raise ValueError("ファイルが無い")
        return data.decode("utf-8")
    except (OSError, ValueError) as exc:  # `EntryError` と `UnicodeDecodeError` は `ValueError`
        raise ValueError(f"--scope-file {given} を読めない: {exc}") from exc


def brief_args(args: argparse.Namespace, wt: Path, threat: str, design_pr: bool) -> fix_brief.BriefArgs:
    """引数と信頼する設定から、同期の前に決まる入力を作る（作業場所 `wt` の中は読まない）。`--scope-file` を読めなければ
    `ValueError`（範囲なしでレビューを始めない）。"""
    scope = _read_scope_file(args.scope_file, wt) if args.scope_file else ""
    issues = () if args.issue is None else tuple(args.issue)
    docs = () if args.design_doc is None else tuple(args.design_doc)
    return fix_brief.BriefArgs(issues, docs, scope, threat, design_pr)


def _pinned_commits(args: argparse.Namespace) -> Optional[tuple[str, str]]:
    """`--base-commit` と `--head-commit` の組（渡されなければ None）。片方だけか、完全な SHA でなければ `ValueError`。"""
    pair = (args.base_commit, args.head_commit)
    if pair == (None, None):
        return None
    if None in pair:
        raise ValueError("--base-commit と --head-commit は一緒に渡す")
    base, head = pair
    if not (git.FULL_SHA.match(base) and git.FULL_SHA.match(head)):
        raise ValueError(f"コミットの完全な SHA でない（run の結果の outputs.brief_commits を渡す）: {base}・{head}")
    return pair


def _approval_base(g: git.Git, wt: Path, args: argparse.Namespace, host: Host) -> str:
    """承認済みかを比べるマージ先の先頭のコミット。`run` と同じく、取得元が PR のベースリポジトリと一致すると確かめてから
    取得する（フォークの同名のブランチや、古い追跡参照で判定しない）。`--base` の読み方も `run` と同じで、コミットなら PR の
    マージ先を使う。決まらなければ `ValueError`。"""
    try:
        remote, read = g.remote(), host.readers(wt)

        def target() -> str:
            return read(args.pr).current_base()

        def fetch(branch: str) -> str:
            reviewed_pr.check_source(read, args.pr, g, remote, branch, "承認済みの文書を判定するマージ先")
            return git_remote.fetch_ref(g, remote, f"refs/heads/{branch}")

        if args.base is None or args.follow_base:
            return fetch(target())
        return worktree.fetch_base(g, args.base, remote, fetch, target)[0]
    except Exception as exc:  # ネットワーク: 認証・通信・応答のどの失敗でも、既定のブランチや手元の参照で代えない
        raise ValueError(f"PR #{args.pr} のマージ先を決められない: {exc}") from exc


def _file_state(st: os.stat_result) -> tuple[int, ...]:
    """確かめたファイルと同じもので、中身も書き換えられていないかを比べるキー。"""
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


def _held(wd: worker_paths.WorkDir, name: str, inputs: list[Path]) -> Optional[os.stat_result]:
    """書き先に既にある、`brief` が書いたファイルの状態（無ければ None）。リンク・入力と同じ実体・NDF のマーカーの無い
    ファイルなら `ValueError`（利用者のファイルを上書きしない）。"""
    try:
        fd, st = safe_read.open_regular_stat(name, dir_fd=wd.fd)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無い書き先は新しく作る
        return None
    except OSError as exc:
        raise ValueError(f"--out {wd.path / name} はリンクか、読める通常のファイルでない: {exc.strerror}") from exc
    with os.fdopen(fd, "rb") as f:
        head = (MARK + "\n").encode()
        ours = f.read(len(head)) == head
    if any(p.exists() and os.path.samestat(p.stat(), st) for p in inputs):
        raise ValueError(f"--out {wd.path / name} は入力のファイルと同じ")
    if not ours:
        raise ValueError(f"--out {wd.path / name} は brief が書いたファイルでないので上書きしない")
    return st


def _link_free(wd: worker_paths.WorkDir, src: str, name: str) -> None:
    """`src` を、空いている `name` でも見えるようにする。名前が埋まっていれば上書きせずに `FileExistsError`。"""
    os.link(src, name, src_dir_fd=wd.fd, dst_dir_fd=wd.fd, follow_symlinks=False)


def _swap(wd: worker_paths.WorkDir, new: str, name: str, held: Optional[os.stat_result]) -> None:
    """書き終えた `new` を `name` として公開する。確かめた後に現れたか差し替えられたファイルは、上書きせずに `ValueError`。

    名前の変更は上書き先を確かめられないので、確かめた既存のファイル `held` を先に別の名前へ退け、退けたものが `held` だと
    確かめてから、空いた名前へリンクで公開する。"""
    changed = f"--out {wd.path / name} が確かめた後に変わったので上書きしない"
    if held is None:
        try:
            return _link_free(wd, new, name)
        except FileExistsError as exc:
            raise ValueError(changed) from exc
    aside = f"{new}.old"
    os.rename(name, aside, src_dir_fd=wd.fd, dst_dir_fd=wd.fd)
    same = _file_state(os.stat(aside, dir_fd=wd.fd, follow_symlinks=False)) == _file_state(held)
    try:
        _link_free(wd, new if same else aside, name)
    except FileExistsError as exc:
        if not same:  # 退けたものも名前に現れたものも利用者のファイルなので、どちらも残す
            raise ValueError(f"{changed}。退けたファイルは {wd.path / aside} に残した") from exc
        os.unlink(aside, dir_fd=wd.fd)
        raise ValueError(changed) from exc
    except OSError:
        os.rename(aside, name, src_dir_fd=wd.fd, dst_dir_fd=wd.fd)
        raise
    os.unlink(aside, dir_fd=wd.fd)
    if not same:
        raise ValueError(changed)


def _publish(out: Path, text: str, inputs: list[Path]) -> None:
    """`text` を所有者だけが読み書きできる（0600）ファイル `out` にする。ほかの利用者が差し替えられる場所か、上書きしてはいけない
    ファイルなら `ValueError`、書けなければ `OSError`。"""
    try:
        with worker_paths.open_or_create(out.parent) as wd:
            held = _held(wd, out.name, inputs)
            new = f".ndf-brief-{secrets.token_hex(8)}"
            if not worker_paths.create_file(wd, new, text.encode("utf-8"), owner_only=True):
                raise FileExistsError(f"一時ファイル {new} が既にある")
            try:
                # 一時ファイルは公開するファイルと同じ親と所有者を持つので、公開する前に差し替えられるかが分かる
                worker_paths.check_unshared(wd, new)
                _swap(wd, new, out.name, held)
            finally:
                os.unlink(new, dir_fd=wd.fd)
    except worker_paths.EntryError as exc:
        raise ValueError(f"--out {out} の親のディレクトリは、ほかの利用者が中身を差し替えられるか、安全に開けない: {exc}") from exc


def _write(args: argparse.Namespace, wt: Path, host: Host) -> tuple[Path, list[str]] | int:
    """修正の入力を `--out` へ書き、パスと注意を返す。書き先へ書けなければ、止まった結果を出した終了コードを返す。"""
    main = host.main(wt)
    read = settings.read_settings(main, wt, defaults=False)
    given = brief_args(args, wt, read.threat_scope, host.every_section(args.purpose))
    g = git.Git(wt)
    warnings = [settings.THREAT_IGNORED] if read.threat_ignored else []
    try:
        pair = _pinned_commits(args)
        if pair is not None:
            docs = fix_brief.brief_docs_at(g, *pair, given, warnings)
        else:
            # 承認済みかを確かめる文書が無ければ（設計の PR・番号もパスも無い起動）、GitHub とリモートへ問い合わせない
            judged = not given.design_pr and (given.issues or given.design_docs)
            docs = fix_brief.brief_docs(g, wt, _approval_base(g, wt, args, host) if judged else "HEAD", given, warnings)
    except git.GitError as exc:
        raise ValueError(f"マージ先との比較に失敗した（マージ先の指定を確かめる）: {exc}") from exc
    out = Path(args.out).absolute()
    scope = [Path(args.scope_file)] if args.scope_file else []
    paths = [*docs.requirements, *docs.designs, *docs.skipped, *given.design_docs]
    inp = fix_brief.BriefInput(docs, given.scope, given.threat, given.design_pr)
    lines = [MARK, f"# PR #{args.pr} の修正の入力", *fix_brief.fixer_lines(inp)]
    try:
        _publish(out, "\n".join(lines) + "\n", [*scope, *(wt / p for p in paths)])
    except OSError as exc:
        return host.stop("precondition", f"修正の入力を {out} へ書けない: {exc}")
    return out, warnings


def emit_brief(args: argparse.Namespace, wt: Path, host: Host) -> int:
    """修正の入力をファイルへ書き、パスを `outputs.brief` で返す。"""
    got = host.stopping(lambda: _write(args, wt, host))
    if isinstance(got, int):
        return got
    out, warnings = got
    return host.ok(f"修正の入力を {out} へ書いた", outputs={"brief": str(out)}, warnings=warnings)
