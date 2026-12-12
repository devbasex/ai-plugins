"""修正の入力の引数の読み取りと、サブコマンド `brief`（`cli.py` から分けた。#5304 の決定 2・3・11）。"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import secrets
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

from ndf import safe_read
from ndf.adapters import git
from ndf.contracts import noreplace, worker_paths
from ndf.core.converge import worktree
from ndf.domains.crossreview import fix_brief, repo, reviewed_pr, settings, store, threads

# `brief` が書くファイルの先頭の行
MARK = "<!-- ndf-cross-review-brief -->"
# 2 行目（見出しと、書き先と中身のハッシュ。`_with_digest`）
_SEAL = re.compile(r"(.*) <!-- sha256:[0-9a-f]{64} -->")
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


def _trust_state(path: Path, tree: Path) -> None:
    """状態のファイル `path` が、PR の worktree の実体 `tree` の外にあり、ほかの利用者が書いたり差し替えたりできないことを
    確かめる。違えば `ValueError`。無いファイルは、後からほかの利用者が作れないことだけを確かめる。"""
    try:
        with worker_paths.open_resolved(path.parent) as wd:
            if settings._inside(wd.path, tree):
                raise ValueError(f"状態の保存先 {wd.path} が、PR が書き換えられる worktree の中にある")
            worker_paths.check_unshared(wd)
            worker_paths.check_owned(wd, [path.name])
    except FileNotFoundError:  # noqa: NDF401 ファイル: 保存先が無ければ読むものも無い
        return
    except (OSError, worker_paths.EntryError) as exc:
        raise ValueError(f"状態 {path} は、ほかの利用者が書き換えられるか、安全に開けないので使わない: {exc}") from exc


def _run_docs(
    args: argparse.Namespace, main: Path, wt: Path, host: Host, given: fix_brief.BriefArgs, warnings: list[str]
) -> fix_brief.Docs:
    """最後に担当を起動した `run` が選んだ設計文書を、その状態から読む。対象のリポジトリか PR が違うか、状態を信頼できなければ
    `ValueError`（承認の権限の無い人が選んだ文書を、承認済みとして渡さない）。"""
    target, tree = repo.resolve_target_repo(args.repo, None, wt), Path(os.path.realpath(wt))
    layout = host.layout(main, wt, target)
    for path in (layout.state_path(args.pr), layout.alias_path(args.pr)):
        _trust_state(path, tree)
    ref = store.resolve(layout, args.pr)
    _trust_state(ref.path, tree)
    data = store.read_state(ref)
    held = store.repo_of(data)
    if held is None or held.casefold() != target.slug.casefold():
        raise ValueError(f"PR #{args.pr} の状態の対象のリポジトリ {held or '（不明）'} が {target.slug} と違う")
    if args.pr not in (data.get(store.ORIGIN_KEY), data.get(store.CURRENT_KEY)):
        raise ValueError(f"状態 {ref.path} は PR #{args.pr} のものでない")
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
            tip = g.remote_head(remote, branch)
            if tip is None:
                raise git.GitError(f"{remote} に {branch} が無い")
            if git.Git.offline(wt).objects(tip) == [None]:
                # 手元に無いときだけ取得する。利用者が直前に取得した記録（`FETCH_HEAD`）も追跡参照も変えない
                got = g.fetch_commits(remote, [tip], probe=True)
                if got.returncode != 0:
                    raise git.GitError(f"{remote} の {branch} の取得に失敗した: {git.mask_urls(got.stderr.strip())}")
            return tip

        if args.base is None or args.follow_base:
            return fetch(target())
        return worktree.fetch_base(g, args.base, remote, fetch, target)[0]
    except Exception as exc:  # ネットワーク: 認証・通信・応答のどの失敗でも、既定のブランチや手元の参照で代えない
        raise ValueError(f"PR #{args.pr} のマージ先を決められない: {exc}") from exc


def _with_digest(path: Path, body: str) -> str:
    """`path` へ書く中身。1 行目はマーカー、2 行目は `body` の 1 行目（見出し）に書き先と `body` のハッシュを添えた行。

    ハッシュで、書いたままのファイルかを、隣に記録を置かずに見分ける。書き先も入れるので、別の名前へ移したかコピーした
    ファイルは一致しない。ハッシュは、書いた中身から戻せる形（見出しの後ろに必ず改行がある）で求める。改行の無い `body` も一致する。"""
    head, _, rest = body.partition("\n")
    digest = hashlib.sha256(f"{path}\0{head}\n{rest}".encode()).hexdigest()
    return f"{MARK}\n{head} <!-- sha256:{digest} -->\n{rest}"


def _as_written(wd: worker_paths.WorkDir, name: str, path: Path) -> bool:
    """`name` が、`brief` が `path` へ書いたままの中身の通常のファイルか。書き足しや別のファイルなら偽。"""
    got = safe_read.read_regular(name, dir_fd=wd.fd)
    parts = got[0].decode("utf-8", "replace").split("\n", 2) if got is not None else []
    found = _SEAL.fullmatch(parts[1]) if len(parts) == 3 else None
    return found is not None and got is not None and got[0] == _with_digest(path, f"{found[1]}\n{parts[2]}").encode()


def _has_own_brief(wd: worker_paths.WorkDir, name: str, path: Path, inputs: list[Path]) -> bool:
    """書き先に、前の `brief` が書いたままのファイルがあるか（何も無ければ偽）。ほかのものがあれば `ValueError`（利用者の
    ファイルと、利用者の書き足しを消さない）。"""
    try:
        st = os.stat(name, dir_fd=wd.fd, follow_symlinks=False)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無い書き先は新しく作る
        return False
    if any(p.exists() and os.path.samestat(p.stat(), st) for p in inputs):
        raise ValueError(f"--out {path} は入力のファイルと同じ")
    if not _as_written(wd, name, path):
        raise ValueError(f"--out {path} は brief が書いたままのファイルでないので上書きしない。別のパスを渡す")
    return True


def _replace_own(wd: worker_paths.WorkDir, new: str, name: str, path: Path) -> None:
    """書き終えた `new` と前の出力 `name` を入れ替える。名前が空かないので、共有の場所でもほかの利用者が名前を取れない。
    確かめた後に書き足されたか差し替えられていれば、入れ替えを戻して `ValueError`。"""
    noreplace.swap_names(wd, new, name)
    if not _as_written(wd, new, path):
        noreplace.swap_names(wd, new, name)
        raise ValueError(f"--out {path} が確かめた後に変わったので上書きしない。別のパスを渡す")


def _put(wd: worker_paths.WorkDir, name: str, body: str, inputs: list[Path]) -> None:
    """`wd` の直下の `name` へ、書き終えた一時ファイルを公開する（`_publish` の本体）。"""
    path = wd.path / name
    rewrites = _has_own_brief(wd, name, path, inputs)
    new = f".ndf-brief-{secrets.token_hex(8)}"
    if not worker_paths.create_file(wd, new, _with_digest(path, body).encode("utf-8"), owner_only=True):
        raise OSError(f"一時ファイル {new} が既にある")
    try:
        # 一時ファイルは公開するファイルと同じ親と所有者を持つので、公開する前に差し替えられるかが分かる
        worker_paths.check_unshared(wd, new)
        if rewrites:
            return _replace_own(wd, new, name, path)
        os.link(new, name, src_dir_fd=wd.fd, dst_dir_fd=wd.fd, follow_symlinks=False)
    except FileExistsError as exc:
        raise ValueError(f"--out {path} に確かめた後でファイルが現れたので上書きしない") from exc
    finally:
        # 入れ替えを戻す間に利用者のファイルが来ていれば消さない
        if _as_written(wd, new, path):
            os.unlink(new, dir_fd=wd.fd)


def _publish(out: Path, body: str, inputs: list[Path]) -> None:
    """`body` を所有者だけが読み書きできる（0600）ファイル `out` にする。書き終えてから公開するので、失敗しても前の出力が残る。
    ほかの利用者が差し替えられる場所か、上書きしてはいけないファイルなら `ValueError`、書けなければ `OSError`。"""
    try:
        with worker_paths.open_or_create(out.parent) as wd:
            _put(wd, out.name, body, inputs)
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
    lines = [f"# PR #{args.pr} の修正の入力", *fix_brief.fixer_lines(inp)]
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
