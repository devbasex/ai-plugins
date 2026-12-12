"""修正の入力の引数の読み取りと、サブコマンド `brief`（`cli.py` から分けた。#5304 の決定 2・3・11）。"""

from __future__ import annotations

import argparse
import json
import os
import secrets
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters import git, git_remote
from ndf.contracts import worker_paths
from ndf.core.converge import worktree
from ndf.domains.crossreview import fix_brief, repo, reviewed_pr, settings, store, threads

# `brief` が書くファイルの先頭の行
MARK = "<!-- ndf-cross-review-brief -->"
# 範囲のファイルまでにたどるリンクの数の上限（循環で止まらない）
_LINKS = 40


class Host(NamedTuple):
    """`cli` から受け取る口。`main` は実行者のメインディレクトリ（`run` と同じ確かめ）、`readers` は作業場所から PR を読む口を作る。
    `layout` はメインディレクトリ・作業場所・対象のリポジトリから `run` の状態の保存先を決める。"""

    stopping: Callable[[Callable[[], Any]], Any]  # `cli._or_stop`
    ok: Callable[..., int]
    stop: Callable[..., int]
    every_section: Callable[[str], bool]
    main: Callable[[Path], Path]
    readers: Callable[[Path], Callable[[int], threads.Reader]]
    layout: Callable[[Path, Path, repo.RepoTarget], store.Layout]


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


def _trusted_bytes(path: Path, tree: Path) -> Optional[bytes]:
    """状態のファイル `path` の中身。PR の worktree の実体 `tree` の外にあり、ほかの利用者が書いたり差し替えたりできないと確かめた
    ディレクトリの記述子から読む。違えば `ValueError`。無ければ None（ほかの利用者が後から作れないことも確かめる）。"""
    try:
        with worker_paths.open_resolved(path.parent) as wd:
            if settings._inside(wd.path, tree):
                raise ValueError(f"状態の保存先 {wd.path} が、PR が書き換えられる worktree の中にある")
            worker_paths.check_unshared(wd)
            return worker_paths.read_bytes(wd, path.name, trusted=True)
    except FileNotFoundError:
        # 親が無い。信頼できる祖先の下でまだ作られていないと確かめられなければ、ほかの利用者が作れるので `ValueError` になる
        _trusted_bytes(path.parent, tree)
        return None
    except (OSError, worker_paths.EntryError) as exc:
        raise ValueError(f"状態 {path} は、ほかの利用者が書き換えられるか、安全に開けないので使わない: {exc}") from exc


def _trusted_object(path: Path, tree: Path) -> Optional[dict[str, Any]]:
    """`_trusted_bytes` で読んだ JSON の辞書。無ければ None、辞書として読めなければ `ValueError`。"""
    raw = _trusted_bytes(path, tree)
    if raw is None:
        return None
    try:
        found = json.loads(raw.decode("utf-8"))
    except ValueError as exc:  # `JSONDecodeError` と `UnicodeDecodeError` は `ValueError`
        raise ValueError(f"状態 {path} を読めない: {exc}") from exc
    if not isinstance(found, dict):
        raise ValueError(f"状態 {path} が JSON の辞書でない")
    return found


def _state_by_descriptor(layout: store.Layout, pr: int, tree: Path) -> dict[str, Any]:
    """PR の状態。無ければ番号の対応のファイルから元の番号の状態を読む。設計文書の記録を持たない 11.0.54 までの状態は探さない。"""
    data = _trusted_object(layout.state_path(pr), tree)
    if data is None:
        alias = _trusted_object(layout.alias_path(pr), tree)
        origin = alias.get(store.ORIGIN_KEY) if alias is not None else None
        data = _trusted_object(layout.state_path(origin), tree) if type(origin) is int else None
    if data is None:
        raise ValueError(f"PR #{pr} の run の状態が {layout.pr_dir(pr)} に無い。run を始めてから打つ")
    return data


def _run_docs(
    args: argparse.Namespace, main: Path, wt: Path, host: Host, given: fix_brief.BriefArgs, warnings: list[str]
) -> fix_brief.Docs:
    """最後に担当を起動した `run` が選んだ設計文書を、その状態から読む。対象のリポジトリか PR が違うか、状態を信頼できなければ
    `ValueError`（承認の権限の無い人が選んだ文書を、承認済みとして渡さない）。"""
    target, tree = repo.resolve_target_repo(args.repo, None, wt), Path(os.path.realpath(wt))
    data = _state_by_descriptor(host.layout(main, wt, target), args.pr, tree)
    held = store.repo_of(data)
    if held is None or held.casefold() != target.slug.casefold():
        raise ValueError(f"PR #{args.pr} の状態の対象のリポジトリ {held or '（不明）'} が {target.slug} と違う")
    if args.pr not in (data.get(store.ORIGIN_KEY), data.get(store.CURRENT_KEY)):
        raise ValueError(f"読んだ状態は PR #{args.pr} のものでない")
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
            # 利用者が直前に取得した記録（`FETCH_HEAD`）も追跡参照も変えない。先頭が手元にあれば、git は取得で通信しない
            return git_remote.fetch_ref(g, remote, f"refs/heads/{branch}", probe=True)

        if args.base is None or args.follow_base:
            return fetch(target())
        return worktree.fetch_base(g, args.base, remote, fetch, target)[0]
    except Exception as exc:  # ネットワーク: 認証・通信・応答のどの失敗でも、既定のブランチや手元の参照で代えない
        raise ValueError(f"PR #{args.pr} のマージ先を決められない: {exc}") from exc


def _put(wd: worker_paths.WorkDir, name: str, body: str) -> None:
    """`wd` の直下の `name` へ、書き終えた一時ファイルを公開する（`_publish` の本体）。"""
    new = f".ndf-brief-{secrets.token_hex(8)}"
    if not worker_paths.create_file(wd, new, f"{MARK}\n{body}".encode(), owner_only=True):
        raise OSError(f"一時ファイル {new} が既にある")
    made = os.stat(new, dir_fd=wd.fd, follow_symlinks=False)
    try:
        # 一時ファイルは公開するファイルと同じ親と所有者を持つので、公開する前に差し替えられるかが分かる
        worker_paths.check_unshared(wd, new)
        os.link(new, name, src_dir_fd=wd.fd, dst_dir_fd=wd.fd, follow_symlinks=False)
    except FileExistsError as exc:
        raise ValueError(f"--out {wd.path / name} に既にファイルがあるので書かない。別のパスを渡す") from exc
    finally:
        # 消すのは、この呼び出しが作った一時ファイルだけ
        if os.path.samestat(os.stat(new, dir_fd=wd.fd, follow_symlinks=False), made):
            os.unlink(new, dir_fd=wd.fd)


def _publish(out: Path, body: str) -> None:
    """`body` を所有者だけが読み書きできる（0600）新しいファイル `out` にする。既にあるものは、`brief` が前に書いたファイルでも
    上書きも削除もしない（中身が同じでも、利用者が復元かコピーしたファイルと見分けられない）。ほかの利用者が差し替えられる場所か、
    既にある名前なら `ValueError`、書けなければ `OSError`。"""
    try:
        with worker_paths.open_or_create(out.parent) as wd:
            _put(wd, out.name, body)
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
    inp = fix_brief.BriefInput(docs, given.scope, given.threat, given.design_pr)
    lines = [f"# PR #{args.pr} の修正の入力", *fix_brief.fixer_lines(inp)]
    try:
        _publish(out, "\n".join(lines) + "\n")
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
