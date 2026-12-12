"""修正の入力の引数の読み取りと、サブコマンド `brief`（`cli.py` から分けた。#5304 の決定 2・3・11）。"""

from __future__ import annotations

import argparse
import os
import secrets
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any, BinaryIO, NamedTuple, Optional

from ndf.adapters import git, git_remote
from ndf.contracts import worker_paths
from ndf.core.converge import worktree
from ndf.domains.crossreview import fix_brief, outputs, repo, reviewed_pr, settings, store, threads

# `brief` が書くファイルの先頭の行
MARK = "<!-- ndf-cross-review-brief -->"
# 範囲のファイルまでにたどるリンクの数の上限（循環で止まらない）
_LINKS = 40


class Host(NamedTuple):
    """`cli` から受け取る口。`main` は実行者のメインディレクトリ（`run` と同じ確かめ）、`readers` は作業場所から PR を読む口を作る。
    `layout` はメインディレクトリと作業場所から `run` の状態の保存先を決める。"""

    stopping: Callable[[Callable[[], Any]], Any]  # `cli._or_stop`
    ok: Callable[..., int]
    stop: Callable[..., int]
    every_section: Callable[[str], bool]
    main: Callable[[Path], Path]
    readers: Callable[[Path], Callable[[int], threads.Reader]]
    layout: Callable[[Path, Path], store.Layout]


def _outside_path(path: Path, tree: Path) -> Path:
    """`path` のリンクを解いた実体のパス。実体か、途中でたどるリンクが `tree`（PR の worktree の実体）の
    中にあるか、リンクをほかの利用者が差し替えられれば `ValueError`。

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
        # ほかの利用者が差し替えられるリンクは、実行者だけが読めるファイルへ向けられるのでたどらない
        with worker_paths.open_workdir(here) as wd:
            worker_paths.check_unshared(wd, part)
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


def _run_docs(
    args: argparse.Namespace, main: Path, wt: Path, host: Host, given: fix_brief.BriefArgs, warnings: list[str]
) -> fix_brief.Docs:
    """最後に終えた `run` が選んだ設計文書を、その状態から読む。対象のリポジトリが違うか、状態が PR の worktree の中にあれば
    `ValueError`（PR の作成者が選んだ文書を、承認済みとして渡さない）。"""
    layout = host.layout(main, wt)
    if settings._inside(Path(os.path.realpath(layout.base)), Path(os.path.realpath(wt))):
        raise ValueError(f"状態の保存先 {layout.base} が、PR が書き換えられる worktree の中にある")
    data = store.read_state(store.resolve(layout, args.pr))
    want, held = repo.resolve_target_repo(args.repo, None, wt).slug, store.repo_of(data)
    if held is None or held.casefold() != want.casefold():
        raise ValueError(f"PR #{args.pr} の状態の対象のリポジトリ {held or '（不明）'} が {want} と違う")
    return fix_brief.docs_of_run(data.get(store.BRIEF_DOCS), given, warnings)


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
            # 利用者が直前に取得した記録（`FETCH_HEAD`）も追跡参照も変えない取得
            return git_remote.fetch_ref(g, remote, f"refs/heads/{branch}", probe=True)

        if args.base is None or args.follow_base:
            return fetch(target())
        return worktree.fetch_base(g, args.base, remote, fetch, target)[0]
    except Exception as exc:  # ネットワーク: 認証・通信・応答のどの失敗でも、既定のブランチや手元の参照で代えない
        raise ValueError(f"PR #{args.pr} のマージ先を決められない: {exc}") from exc


def _open_own_brief(wd: worker_paths.WorkDir, name: str, record: Optional[dict[str, Any]], inputs: list[Path]) -> Optional[BinaryIO]:
    """書き先に既にある、前の `brief` が書いたままのファイルを開く（無ければ None）。リンク・入力と同じ実体・前に書いたものと
    ファイルか中身が違うものなら `ValueError`（利用者のファイルと、利用者の書き足しを消さない）。"""
    out = wd.path / name
    try:
        fd = os.open(name, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC, dir_fd=wd.fd)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無い書き先は新しく作る
        return None
    except OSError as exc:
        raise ValueError(f"--out {out} はリンクか、読み書きできる通常のファイルでない: {exc.strerror}") from exc
    f = os.fdopen(fd, "r+b")
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
            raise ValueError(f"--out {out} は、ほかに名前の無い通常のファイルでない")
        if any(p.exists() and os.path.samestat(p.stat(), st) for p in inputs):
            raise ValueError(f"--out {out} は入力のファイルと同じ")
        # 空のファイルは失う中身が無い（書き込みに失敗した起動が残す）
        data = f.read()
        if data and not outputs.is_recorded(record, data, st):
            raise ValueError(f"--out {out} は brief が書いたままのファイルでないので上書きしない。別のパスを渡す")
        worker_paths.check_unshared(wd, name)
    except BaseException:
        f.close()
        raise
    return f


def _rewrite_brief(wd: worker_paths.WorkDir, name: str, record: str, f: BinaryIO, text: str) -> None:
    """確かめて開いたファイルの中身を書き直す。名前を空けないので、共有の場所でもほかの利用者が名前を取れない。"""
    f.seek(0)
    f.truncate()
    try:
        os.fchmod(f.fileno(), 0o600)
        worker_paths.write_file(wd, record, outputs.output_record_text(text, os.fstat(f.fileno())), owner_only=True)
        f.write(text.encode("utf-8"))
        f.flush()
    except OSError:
        os.ftruncate(f.fileno(), 0)
        raise
    if not os.path.samestat(os.stat(name, dir_fd=wd.fd, follow_symlinks=False), os.fstat(f.fileno())):
        raise ValueError(f"--out {wd.path / name} が書いている間に別のファイルに変わった")


def _create_brief(wd: worker_paths.WorkDir, name: str, record: str, text: str) -> None:
    """新しいファイルを書き終えてから、空いている名前で公開する。確かめた後に現れたファイルは上書きせずに `ValueError`。"""
    new = f".ndf-brief-{secrets.token_hex(8)}"
    if not worker_paths.create_file(wd, new, text.encode("utf-8"), owner_only=True):
        raise FileExistsError(f"一時ファイル {new} が既にある")
    try:
        # 一時ファイルは公開するファイルと同じ親と所有者を持つので、公開する前に差し替えられるかが分かる
        worker_paths.check_unshared(wd, new)
        st = os.stat(new, dir_fd=wd.fd, follow_symlinks=False)
        worker_paths.write_file(wd, record, outputs.output_record_text(text, st), owner_only=True)
        try:
            os.link(new, name, src_dir_fd=wd.fd, dst_dir_fd=wd.fd, follow_symlinks=False)
        except OSError as exc:
            os.unlink(record, dir_fd=wd.fd)
            if isinstance(exc, FileExistsError):
                raise ValueError(f"--out {wd.path / name} に確かめた後でファイルが現れたので上書きしない") from exc
            raise
    finally:
        os.unlink(new, dir_fd=wd.fd)


def _publish(out: Path, text: str, inputs: list[Path]) -> None:
    """`text` を所有者だけが読み書きできる（0600）ファイル `out` にし、書いた中身を隣の記録（`outputs.owner_record`）に残す。
    ほかの利用者が差し替えられる場所か、上書きしてはいけないファイルなら `ValueError`、書けなければ `OSError`。"""
    record = outputs.owner_record(Path(out.name)).name if out.name else ""
    try:
        with worker_paths.open_or_create(out.parent) as wd:
            raw = worker_paths.read_bytes(wd, record, owned=True)
            held = outputs.parse_output_record(raw, str(wd.path / record)) if raw else None
            f = _open_own_brief(wd, out.name, held, inputs)
            if f is None:
                return _create_brief(wd, out.name, record, text)
            with f:
                _rewrite_brief(wd, out.name, record, f, text)
    except outputs.Unowned as exc:
        raise ValueError(f"--out {out} の隣の {exc} は NDF の記録でないので上書きしない。別のパスを渡す") from exc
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
        if args.from_run:
            docs = _run_docs(args, main, wt, host, given, warnings)
        else:
            docs = fix_brief.brief_docs(g, wt, lambda: _approval_base(g, wt, args, host), given, warnings)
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
