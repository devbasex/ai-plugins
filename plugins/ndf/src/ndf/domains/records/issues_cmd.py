"""`ndf records issues check`・`migrate`（#5300 の決定 3・4。詳細設計の issues_cmd）。

`check` は、作業場所の `issues/`（追跡しているファイルも、追跡していないファイルも）と GitHub の Issue の開閉を読み、`issues_decide` へ
渡して、閉じた Issue の文書と旧い形のファイルを知らせる。何も書き換えない。開閉を読めなかったときは読めなかったことを知らせ、文書が
残っていないとは言わない。

`migrate` は、worktree の `HEAD` にある旧い形のファイルを Issue ごとのディレクトリへ移す。利用者のインデックスを使わずに名前の変更だけの
コミットを作り（`commit_moves`）、ブランチ・利用者のインデックス・worktreeの順に新しい配置へ合わせる（`apply_moves`）。進み具合は作業場所の
追跡しない `.ndf/tmp/issues-migrate/` の記録に書き、もう一度実行すると続きから行う。
"""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import dataclasses
import errno
import hashlib
import json
import os
import posixpath
import secrets
import shutil
import stat
import tempfile
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from pathlib import Path, PurePosixPath
from typing import Any, Optional

from filelock import FileLock, Timeout

from ndf import cli
from ndf.adapters import github
from ndf.adapters.git import FULL_SHA, REGULAR_MODES, Git, GitError, main_worktree_of, repo_roots
from ndf.adapters.github import GitHub, GitHubError
from ndf.contracts import result, worker_paths
from ndf.core import issue_docs, places
from ndf.core.plan.units_files import _SYMLINK_MODE as _LINK_MODE  # noqa: PLC2701  # git のシンボリックリンクのモード
from ndf.domains.records import glossary, issues_decide, jsonfile
from ndf.domains.records.issues_decide import FileSeen, GlossaryRef, MigrateRecord, Move

TOOL = cli.tool_of(f"{__package__}.cli")


class ScanError(Exception):
    """作業場所の `issues/` を安全に読めない。`kind` は結果の停止理由。"""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(detail)
        self.kind = kind
        self.detail = detail


class Scan:
    """1 つの作業場所の走査の結果。

    `occupied` は `HEAD`・インデックス・worktreeのどこかにある `issues/` の下のパス（worktreeのファイルでない名前を含む）で、
    移し先が塞がっているかを決める。`links` はどこかでシンボリックリンクのパス、`unmerged` はインデックスで未解決の競合のパス。
    `irregular` はworktreeで旧い形の名前がファイルでもリンクでもない（利用者がディレクトリへ置き換えたなど）パスである。
    """

    def __init__(
        self,
        files: Sequence[FileSeen],
        refs: Sequence[GlossaryRef],
        globs: Sequence[str],
        *,
        occupied: frozenset[str] = frozenset(),
        links: frozenset[str] = frozenset(),
        unmerged: frozenset[str] = frozenset(),
        irregular: frozenset[str] = frozenset(),
    ) -> None:
        self.files = tuple(files)
        self.refs = tuple(refs)
        self.globs = tuple(globs)
        self.occupied = occupied
        self.links = links
        self.unmerged = unmerged
        self.irregular = irregular


class _Tree:
    """worktreeの `issues/` の走査。`files` は見るファイル、`others` はファイルでもディレクトリでもない名前と
    Issue の番号の名前のファイル（移し先の途中を塞ぐ）、`links` は旧い形の名前とIssue のディレクトリの中のシンボリックリンク、
    `irregular` は旧い形の名前のうちファイルでもリンクでもないもの（ディレクトリなど）。"""

    def __init__(self) -> None:
        self.files: list[str] = []
        self.others: set[str] = set()
        self.links: set[str] = set()
        self.irregular: set[str] = set()


def _walk(folder: Path, top: str, tree: _Tree) -> None:
    """`folder` の下のファイルの `top` からのパスを `tree.files` へ足す。リンクはたどらず `tree.links` と `tree.others` に入れる。"""
    with os.scandir(folder) as entries:
        found = sorted(entries, key=lambda e: e.name)
    for entry in found:
        path = f"{top}/{entry.name}"
        if entry.is_dir(follow_symlinks=False):
            _walk(Path(entry.path), path, tree)
        elif entry.is_file(follow_symlinks=False):
            tree.files.append(path)
        else:
            tree.others.add(path)
            tree.links.update([path] if entry.is_symlink() else [])


def _worktree_paths(root: Path) -> _Tree:
    """worktree の `issues/` で見るファイル。Issue のディレクトリの中のファイルと、直下の旧い形のファイル。

    `issues/` と Issue のディレクトリがリンクなら `ScanError`（リンクの先のファイルを読まない）。"""
    top = issue_docs.folder()
    folder = root / top
    if folder.is_symlink():
        raise ScanError("precondition", f"{top} がシンボリックリンクなので読まない")
    tree = _Tree()
    if not folder.is_dir():
        return tree
    with os.scandir(folder) as entries:
        for entry in sorted(entries, key=lambda e: e.name):
            _entry_paths(entry, top, tree)
    return tree


def _entry_paths(entry: os.DirEntry[str], top: str, tree: _Tree) -> None:
    """`issues/` の直下の 1 つの名前を `tree` へ足す。"""
    path = f"{top}/{entry.name}"
    if issue_docs.issue_dir_numbers(entry.name):
        if entry.is_symlink():
            raise ScanError("precondition", f"{path} がシンボリックリンクなので読まない")
        if entry.is_dir(follow_symlinks=False):
            _walk(Path(entry.path), path, tree)
        else:
            tree.others.add(path)
    elif issue_docs.legacy_parts(path) is not None:
        if entry.is_file(follow_symlinks=False):
            tree.files.append(path)
        elif entry.is_symlink():
            tree.links.add(path)
        else:
            tree.irregular.add(path)


def _git_entries(git: Git, *command: str, tree: Sequence[str] = ()) -> list[tuple[str, str, str]]:
    """`git ls-files -s -z`・`git ls-tree -r -z <tree>` の出力の（モード, ステージ, パス）（`issues/` の下）。`ls-tree` のステージは `0`。"""
    out = git.run_bytes(*command, "-z", *tree, "--", issue_docs.folder())
    rows = []
    for rec in out.split(b"\0"):
        if b"\t" in rec:
            meta, path = rec.split(b"\t", 1)
            fields = meta.decode().split(" ")
            rows.append((fields[0], fields[2] if command[0] == "ls-files" else "0", os.fsdecode(path)))
    return rows


def _inside(root: Path, path: Path, what: str) -> None:
    """`path` の実体（リンク・`..`・絶対パスをたどった先）が作業場所の中になければ `ScanError`（作業場所の外のファイルを読まない）。"""
    if not path.resolve().is_relative_to(root.resolve()):
        raise ScanError("precondition", f"{what} が作業場所の外を指すので読まない")


def _glossary_settings(root: Path) -> tuple[list[GlossaryRef], list[str]]:
    """用語集の `pending_source` に残った参照と、検査の対象パス（`check.paths`）。設定が無ければどちらも空。

    設定と `source` は作業場所の中にあるときだけ読む。設定は 1 回だけ解析し、保存先と対象パスの両方をそこから求める。"""
    settings = glossary.settings_file(root)
    if not settings.is_file():
        return [], []
    _inside(root, settings, "用語集の設定")
    try:
        raw = jsonfile.read_object(settings)
        lay = glossary.layout_from_settings(raw)
        _inside(root, root / lay.source, "用語集の source")
        source = glossary.load(root, lay)
    except (jsonfile.JsonFileError, glossary.GlossaryError) as exc:
        raise ScanError("precondition", f"用語集の設定を読めない: {exc}") from None
    refs = [GlossaryRef(str(t["term"]), t["pending_source"]) for t in source["terms"] if isinstance(t.get("pending_source"), str)]
    check = raw.get("check")
    paths = check.get("paths") if isinstance(check, dict) else None
    return refs, [p for p in paths if isinstance(p, str)] if isinstance(paths, list) else []


def scan(root: Path, *, digests: bool = False, head: Optional[str] = None) -> Scan:
    """作業場所の `issues/` のファイルと、用語集の参照と対象パスを読む。

    追跡の有無はインデックスから決める。`head`（コミット）を渡したときだけ、そのツリーも読む（移行の分類に使う。呼び出し元が
    1 回だけ求めた値を渡す）。`digests` のとき、旧い形のファイルだけの SHA-256 を読む。`issues/` か Issue のディレクトリがリンクなら `ScanError`。
    """
    tree = _worktree_paths(root)
    paths = tree.files
    git = Git(root)
    index_rows = _git_entries(git, "ls-files", "-s")
    head_rows = _git_entries(git, "ls-tree", "-r", tree=(head,)) if head else []
    indexed = frozenset(p for _, _, p in index_rows)
    in_head = frozenset(p for _, _, p in head_rows)
    refs, globs = _glossary_settings(root)
    terms: dict[str, list[str]] = {p: [] for p in paths}
    for ref in refs:
        if ref.path in terms:
            terms[ref.path].append(ref.term)
    seen = [
        FileSeen(
            path=p,
            in_head=p in in_head,
            in_index=p in indexed,
            in_worktree=True,
            sha256=_digest(root / p) if digests and issue_docs.legacy_parts(p) is not None else None,
            glossary_terms=tuple(terms[p]),
        )
        for p in paths
    ]
    # `HEAD` にだけある旧い形のファイル（worktreeから消した・ステージした削除）。移行は `HEAD` のコミットで名前を変える
    gone = sorted(p for p in in_head if p not in terms and issue_docs.legacy_parts(p) is not None)
    seen += [FileSeen(path=p, in_head=True, in_index=p in indexed, in_worktree=False) for p in gone]
    links = frozenset(tree.links) | {p for mode, _, p in (*index_rows, *head_rows) if mode == _LINK_MODE}
    unmerged = frozenset(p for _, stage, p in index_rows if stage != "0")
    return Scan(
        seen,
        refs,
        globs,
        occupied=indexed | in_head | tree.others | tree.links,
        links=links,
        unmerged=unmerged,
        irregular=frozenset(tree.irregular),
    )


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def issue_states(hub: GitHub, numbers: Iterable[int]) -> tuple[dict[int, bool], frozenset[int]]:
    """番号ごとの閉じているかを `aliased_partial` 1 回で読み、読めなかった番号も返す（読めた分は途中の失敗でも失わない）。"""
    wanted = sorted(set(numbers))
    if not wanted:
        return {}, frozenset()
    got, unread = hub.aliased_partial({str(n): f"issue(number: {n}) {{ state }}" for n in wanted})
    missed = {int(name) for u in unread for name in u.names}
    closed: dict[int, bool] = {}
    for n in wanted:
        node = got[str(n)]
        if n in missed or not isinstance(node, dict) or not isinstance(node.get("state"), str):
            missed.add(n)
        else:
            closed[n] = node["state"].upper() == "CLOSED"
    return closed, frozenset(missed)


def repo_hub(root: Path) -> GitHub:
    """`root` のリモートの GitHub。テストが差し替える。"""
    return GitHub(Git(root).remote_repo(), github.client())


def _repo_key(hub: GitHub) -> str:
    """リポジトリを集約するキー。GitHub は所有者とリポジトリの名前の大文字と小文字を区別しないので、小文字にそろえる。"""
    return hub.repo.casefold()


def _hubs(dirs: dict[Path, list[issues_decide.IssueDir]], hub: Callable[[Path], GitHub]) -> dict[Path, GitHub]:
    """Issue のディレクトリがある作業場所だけの GitHub。番号の無い作業場所では認証情報を取らない。

    認証情報を取れない（`GitHubError`）作業場所は含めない（その番号は読めなかったことになる）。リモートを読めなければ `GitError`。"""
    hubs: dict[Path, GitHub] = {}
    for root, found in dirs.items():
        if not found:
            continue
        try:
            hubs[root] = hub(root)
        except GitHubError:  # noqa: S112 ネットワーク: 認証情報を取れない作業場所は含めず、その番号は読めなかったことになる
            continue
    return hubs


def _repo_states(
    dirs: dict[Path, list[issues_decide.IssueDir]], hubs: dict[Path, GitHub]
) -> dict[str, tuple[dict[int, bool], frozenset[int]]]:
    """GitHub のリポジトリごとの、Issue の開閉と読めなかった番号。リポジトリごとに 1 回だけ読み、全体が失敗したら全部の番号を読めなかったことにする。"""
    numbers: dict[str, set[int]] = {}
    for root, h in hubs.items():
        for d in dirs[root]:
            numbers.setdefault(_repo_key(h), set()).update(d.numbers)
    states: dict[str, tuple[dict[int, bool], frozenset[int]]] = {}
    for h in hubs.values():
        repo = _repo_key(h)
        if repo in states:
            continue
        try:
            states[repo] = issue_states(h, numbers[repo])
        except GitHubError:
            states[repo] = ({}, frozenset(numbers[repo]))
    return states


def _report(items: list[dict[str, Any]], unread: frozenset[int]) -> dict[str, Any]:
    """行と読めなかった番号から結果 JSON を組む（状態と停止理由は `issues_decide.verdict` が決める）。"""
    status, cause = issues_decide.verdict(items, unread)
    detail = "、".join(f"{c} {n} 件" for c, n in Counter(i["category"] for i in items).items())
    if cause is None:
        return result.result(TOOL, status, "閉じた Issue の文書も旧い形の文書も残っていない")
    if unread:
        return result.stopped(
            TOOL,
            cause,
            f"Issue {len(unread)} 件の開閉を GitHub から読めなかったので、閉じた Issue の文書が残っていないとは言えない（{detail}）",
            items=items,
        )
    return result.stopped(TOOL, cause, f"閉じた Issue の文書か旧い形の文書が残っている: {detail}", items=items)


def check(roots: Sequence[Path], hub: Callable[[Path], GitHub] = repo_hub) -> dict[str, Any]:
    """作業場所ごとに走査し、GitHub のリポジトリごとに開閉を 1 回だけ読んで、閉じた Issue の文書と旧い形の行を返す。

    Issue の番号はリポジトリの中でしか一意でないので、別のリポジトリの作業場所の番号は 1 つの照会にまとめない。
    GitHub の認証情報を取れない作業場所の番号は、開閉の照会に失敗したときと同じく読めなかった番号にする。
    """
    try:
        scans = {root: scan(root) for root in roots}
        dirs = {root: issues_decide.issue_dirs(scans[root].files) for root in roots}
        hubs = _hubs(dirs, hub)
    except ScanError as exc:
        return result.stopped(TOOL, exc.kind, exc.detail)
    except GitError as exc:
        return result.stopped(TOOL, "precondition", f"作業場所のリモートを読めない: {exc}")
    states = _repo_states(dirs, hubs)
    items: list[dict[str, Any]] = []
    unread: set[int] = set()
    for root in roots:
        closed, missed = states[_repo_key(hubs[root])] if root in hubs else ({}, frozenset())
        items += issues_decide.legacy_items(scans[root].files, scans[root].refs, str(root), scans[root].globs)
        items += issues_decide.stale_items(dirs[root], closed, missed, str(root))
        unread |= {n for d in dirs[root] for n in d.numbers if n in missed or n not in closed}
    return _report(items, frozenset(unread))


class MigrateError(ScanError):
    """移行を続けられない。`kind` は結果の停止理由（何も変えずに止まるときは `precondition`）。"""


_MIGRATE_DIR = "issues-migrate"
_RECORD = "record.json"
_LOCK = "migrate.lock"
_MIGRATE_MESSAGE = "Refactor: issues/ の文書を Issue ごとのディレクトリへ移す（名前の変更だけ）"
_NOREPLACE_UNSUPPORTED = "noreplace_unsupported"
_STAGES = frozenset({issues_decide.BUILT, issues_decide.BRANCHED, issues_decide.INDEXED, issues_decide.ROLLING_BACK, issues_decide.DONE})


class NoReplaceUnsupported(OSError):
    """OS かファイルシステムが、上書きしない名前の変更（`RENAME_NOREPLACE`）を使えない。元は動いていない。"""


def _renameat2(src_fd: int, src: str, dst_fd: int, dst: str) -> int:
    """`renameat2(RENAME_NOREPLACE)` を 1 回打ち、成功なら 0、失敗なら errno を返す。`renameat2` を持たない環境（macOS など）は `ENOSYS`。"""
    fn = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    if fn is None:
        return errno.ENOSYS
    return 0 if fn(src_fd, os.fsencode(src), dst_fd, os.fsencode(dst), 0x1) == 0 else ctypes.get_errno()  # 0x1 は RENAME_NOREPLACE


def rename_noreplace(src: worker_paths.WorkDir, name: str, dst: worker_paths.WorkDir, new: str) -> None:
    """`src` の `name` を `dst` の `new` へ移す。移し先があれば `FileExistsError`、上書きしない名前の変更を使えなければ `NoReplaceUnsupported`。

    使えない環境でも `link` と `unlink` に切り替えない（`link` の後に元のパスへ保存し直された新しいファイルを `unlink` が消すため）。
    別のファイルシステムでも、コピーに切り替えずに `OSError`（`EXDEV`）で返す。どの失敗でも元は動いていない。
    """
    code = _renameat2(src.fd, name, dst.fd, new)
    if code == 0:
        return
    if code == errno.EEXIST:
        raise FileExistsError(code, os.strerror(code), new)
    if code in (errno.ENOSYS, errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP):
        raise NoReplaceUnsupported(code, os.strerror(code), name)
    raise OSError(code, os.strerror(code), name)


def _open_record_dir(stack: contextlib.ExitStack, root: Path, *, create: bool) -> Optional[worker_paths.WorkDir]:
    """作業場所の `.ndf/tmp/issues-migrate` を、根から 1 要素ずつリンクをたどらずに開く（`create` なら無い要素を作る。作らないときに無ければ None）。

    `issues/` と同じく、リンク・呼んだ利用者の持ち物でないディレクトリ・ほかの利用者が差し替えられる場所は `MigrateError`（`precondition`）。
    ほかの利用者が用意した記録とロックを、呼んだ利用者の権限で使わないためである。"""
    names = (*PurePosixPath(places.relpath("ndf-tmp")).parts, _MIGRATE_DIR)
    try:
        wd = stack.enter_context(worker_paths.open_resolved(root))
        for name in names:
            wd = stack.enter_context(worker_paths.open_subdir(wd, name, create=create))
        worker_paths.check_unshared(wd)
    except FileNotFoundError:
        if create:
            raise
        return None
    except worker_paths.EntryError as exc:
        raise MigrateError("precondition", f"移行の記録の保存先 {root / PurePosixPath(*names)} を安全に開けない: {exc}") from None
    return wd


def _record_from(raw: Any) -> MigrateRecord:
    moves = tuple(Move(str(m["source"]), str(m["target"]), bool(m["index"]), bool(m["worktree"])) for m in raw["moves"])
    return MigrateRecord(
        str(raw["head"]),
        str(raw["commit"]),
        str(raw["stage"]),
        moves,
        {str(k): str(v) for k, v in raw["unmovable"].items()},
        root=str(raw["root"]),
        ref=str(raw["ref"]),
        inodes={str(k): (int(v[0]), int(v[1])) for k, v in raw["inodes"].items()},
        created=tuple(str(c) for c in raw["created"]),
        indexed=tuple(str(c) for c in raw["indexed"]),
    )


def _record_fault(record: MigrateRecord, root: Path) -> Optional[str]:
    """記録が、この作業場所の移行の記録として成り立たない理由。成り立てば None。"""
    if record.root != str(root):
        return f"別の作業場所（{record.root}）の記録である"
    if record.stage not in _STAGES or not (FULL_SHA.match(record.head) and FULL_SHA.match(record.commit)):
        return "段階かコミットの値が正しくない"
    sources = {m.source for m in record.moves}
    if any(issue_docs.migrated_path(m.source) != m.target or m.target is None for m in record.moves):
        return "移し先が旧いパスに対応する Issue のディレクトリのパスでない"
    if not (set(record.inodes) <= sources and set(record.indexed) <= sources):
        return "移す組に無いパスがある"
    if any(not issue_docs.issue_dir_numbers(name) for name in record.created):
        return "作ったディレクトリの名前が Issue のディレクトリの名前でない"
    return None


def _load_record(root: Path) -> Optional[MigrateRecord]:
    """記録を読み、この作業場所の記録として確かめる。読めない・成り立たなければ `MigrateError`（`precondition`）。"""
    with contextlib.ExitStack() as stack:
        wd = _open_record_dir(stack, root, create=False)
        if wd is None:
            return None
        where = wd.path / _RECORD
        try:
            data = worker_paths.read_bytes(wd, _RECORD, owned=True)
            if data is None:
                return None
            record = _record_from(json.loads(data))
        except (worker_paths.EntryError, ValueError, KeyError, TypeError, AttributeError, IndexError) as exc:
            raise MigrateError("precondition", f"移行の記録 {where} を読めない。確かめて消してからもう一度実行する: {exc}") from None
    fault = _record_fault(record, root)
    if fault is not None:
        raise MigrateError("precondition", f"移行の記録 {where} を使えない（{fault}）。確かめて消してからもう一度実行する")
    return record


def _save_record(root: Path, record: MigrateRecord) -> None:
    with contextlib.ExitStack() as stack:
        wd = _open_record_dir(stack, root, create=True)
        assert wd is not None
        worker_paths.write_file(wd, _RECORD, json.dumps(dataclasses.asdict(record), ensure_ascii=False), private=True)


@contextlib.contextmanager
def _migrate_lock(root: Path) -> Iterator[None]:
    """作業場所の移行を 1 つずつにする。ほかの migrate が持っていれば `MigrateError`（`store_in_use`）。

    ロックのファイルは、`_open_record_dir` で、ほかの利用者が名前を作る・差し替えることのできない保存先だと確かめた後に、そのパスで開く。"""
    with contextlib.ExitStack() as stack:
        wd = _open_record_dir(stack, root, create=True)
        assert wd is not None
        try:
            stack.enter_context(FileLock(str(wd.path / _LOCK), timeout=0, mode=0o600))
        except Timeout:
            raise MigrateError("store_in_use", "ほかの migrate が同じ作業場所を移している。終わってからもう一度実行する") from None
        yield


@contextlib.contextmanager
def _issues_dir(root: Path) -> Iterator[worker_paths.WorkDir]:
    """作業場所の `issues/` を、リンクをたどらずに開く。リンク・ほかの利用者が書き込める場所は `MigrateError`（`precondition`）。"""
    with contextlib.ExitStack() as stack:
        try:
            top = stack.enter_context(worker_paths.open_resolved(root))
            issues = stack.enter_context(worker_paths.open_existing_subdir(top, issue_docs.folder()))
            worker_paths.check_unshared(issues)
        except (worker_paths.EntryUnsafe, FileNotFoundError) as exc:
            raise MigrateError("precondition", f"{issue_docs.folder()} を安全に開けない: {exc}") from None
        yield issues


def _drop_file(name: str, *, dir_fd: Optional[int] = None) -> None:
    """ファイルを消す。無ければ何もしない（後始末で、消す前に消えていてよい）。"""
    try:
        os.unlink(name, dir_fd=dir_fd)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 消す対象が既に無ければ目的は済んでいる
        return


def _noreplace_usable(root: Path, moves: Sequence[Move]) -> bool:
    """`issues/` の中で、一時のファイルを上書きしない名前の変更で移せるか。移せなければ、ブランチを進める前に分かる。

    既にある移し先の Issue のディレクトリを安全に開けるかも、ここで確かめる（開けなければ `MigrateError`。ブランチを進めない）。"""
    with _issues_dir(root) as issues, contextlib.ExitStack() as stack:
        for name in sorted({_folder(m.target) for m in moves if m.worktree}):
            _open_issue_dir(issues, stack, name, create=False)
        a, b = (f".probe-{secrets.token_hex(4)}-{n}" for n in "ab")
        os.close(os.open(a, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600, dir_fd=issues.fd))
        usable = True
        try:
            rename_noreplace(issues, a, issues, b)
        except NoReplaceUnsupported:
            usable = False
        finally:
            _drop_file(a, dir_fd=issues.fd)
            _drop_file(b, dir_fd=issues.fd)
    return usable


def _diff_entries(git: Git, old: str, new: str) -> set[tuple[str, str, str]]:
    """2 つのコミットの差分（名前の変更を検出しない）の（状態, パス, モードと blob）。"""
    raw = git.diff_between(old, new, "--raw", "-z", "--no-renames", "--no-abbrev").split("\0")
    out = set()
    for meta, path in zip(raw[0::2], raw[1::2]):
        old_mode, new_mode, old_sha, new_sha, status = meta.lstrip(":").split(" ")
        out.add((status, path, f"{old_mode} {old_sha}" if status == "D" else f"{new_mode} {new_sha}"))
    return out


def _renames_only(entries: set[tuple[str, str, str]], pairs: Sequence[tuple[str, str]]) -> bool:
    """差分が、`pairs` の各組の、中身もモードも同じ名前の変更（シンボリックリンクを除く）だけか。"""
    deleted = {path: blob for status, path, blob in entries if status == "D"}
    added = {path: blob for status, path, blob in entries if status == "A"}
    return len(entries) == 2 * len(pairs) and all(
        src in deleted and added.get(dst) == deleted[src] and deleted[src].split(" ")[0] in REGULAR_MODES for src, dst in pairs
    )


def commit_moves(git: Git, head: str, pairs: Sequence[tuple[str, str]]) -> str:
    """利用者のインデックスを使わずに、`head` の各ファイルの名前を変えただけのコミットを作る。ブランチは進めない。

    一時のインデックスに `head` のツリーを読み、移し元のエントリを消して移し先に同じ blob とモードで入れる。移し元が通常のファイル
    （シンボリックリンクでない）でないか、作ったコミットと `head` の差分がすべて中身の同じ名前の変更でなければ `MigrateError`（何も残さない）。
    """
    sources = [src for src, _ in pairs]
    found = {path: (mode, kind, sha) for mode, kind, sha, path in git.tree_entries(head, *sources)}
    for src in sources:
        if src not in found or found[src][:2] not in {(m, "blob") for m in REGULAR_MODES}:
            raise MigrateError("precondition", f"{src} が {head} のツリーに通常のファイルとしてない")
    with tempfile.TemporaryDirectory() as td:
        scratch = dataclasses.replace(git, env={"GIT_INDEX_FILE": str(Path(td) / "index")})
        scratch.run_bytes("read-tree", head)
        zero = "0" * len(head)
        info = b"".join(f"0 {zero}\t{src}\0".encode() for src in sources)
        info += b"".join(f"{found[src][0]} {found[src][2]}\t{dst}\0".encode() for src, dst in pairs)
        scratch.run_bytes("update-index", "-z", "--index-info", stdin=info)
        tree = scratch.run_bytes("write-tree").decode().strip()
    commit = git.run_bytes("commit-tree", tree, "-p", head, "-m", _MIGRATE_MESSAGE).decode().strip()
    if not _renames_only(_diff_entries(git, head, commit), pairs):
        raise MigrateError("precondition", "名前の変更だけのコミットにならなかった。何も変えずに止める")
    return commit


def _check_commit(git: Git, record: MigrateRecord) -> None:
    """記録のコミットが、記録の元の `HEAD` だけを親にし、記録の組の名前の変更だけを載せているか。違えば `MigrateError`（何も変えない）。"""
    parents = git.run("rev-parse", f"{record.commit}^@").split()
    if parents != [record.head] or not _renames_only(
        _diff_entries(git, record.head, record.commit), [(m.source, m.target) for m in record.moves]
    ):
        raise MigrateError(
            "precondition",
            f"移行の記録のコミット {record.commit} が、記録の組の名前の変更だけのコミットでない。記録を確かめて消してからもう一度実行する",
        )


def _index_entries(git: Git) -> tuple[dict[str, tuple[str, str]], frozenset[str]]:
    """利用者のインデックスの `issues/` の下の、ステージ 0 のエントリの パス → （モード, blob）と、未解決の競合（ステージ 1〜3）のパス。"""
    out = git.run_bytes("ls-files", "-s", "-z", "--", issue_docs.folder())
    found: dict[str, tuple[str, str]] = {}
    unmerged: set[str] = set()
    for rec in out.split(b"\0"):
        if b"\t" in rec:
            head, path = rec.split(b"\t", 1)
            mode, sha, stage = head.decode().split(" ")
            if stage == "0":
                found[os.fsdecode(path)] = (mode, sha)
            else:
                unmerged.add(os.fsdecode(path))
    return found, frozenset(unmerged)


def _publish_index(index: Path, before: bytes, new: bytes) -> None:
    """`index.lock` を取り、インデックスが読んだときのままのときだけ `new` を置く。Git の書き手とは `index.lock` で排他する。"""
    lock = index.with_name(index.name + ".lock")
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o666)
    except FileExistsError:
        raise MigrateError("store_in_use", f"{lock} がある。ほかの git の操作が終わってからもう一度実行する") from None
    try:
        with os.fdopen(fd, "wb") as out:
            if index.read_bytes() != before:
                raise MigrateError("store_in_use", "インデックスを読んだ後に変わった。何も書かない。もう一度実行すると読み直して続ける")
            out.write(new)
            out.flush()
            os.fsync(out.fileno())
        os.rename(lock, index)
    except BaseException:
        _drop_file(str(lock))
        raise


Pair = tuple[str, str]


def _index_state(entries: dict[str, tuple[str, str]], pairs: Sequence[Pair]) -> tuple[set[Pair], set[Pair], list[Pair]]:
    """組を（付け替え済み: 元が無く先がある, 両方ある, これから付け替える: 元があり先が無い）に分ける。どちらも無い組はどれにも入れない。"""
    done = {(a, b) for a, b in pairs if a not in entries and b in entries}
    both = {(a, b) for a, b in pairs if a in entries and b in entries}
    return done, both, [(a, b) for a, b in pairs if a in entries and b not in entries]


def _swap_index(git: Git, pairs: Sequence[Pair]) -> tuple[set[Pair], set[Pair]]:
    """利用者のインデックスで、`pairs` の（元, 先）のエントリを付け替え、（付け替わった組, 両方にエントリがあって付け替えなかった組）を返す。

    元が無く先がある組は付け替え済みとして返す集合に入れる。どちらにも無い組（利用者が追跡から外した）はどちらにも入れない。
    ステージした中身（blob とモード）はそのまま先へ移り、ほかのエントリには触れない。組のパスに未解決の競合があれば `MigrateError`（何も書かない）。
    """
    index = Path(git.run("rev-parse", "--path-format=absolute", "--git-path", "index").strip())
    before = index.read_bytes()
    entries, unmerged = _index_entries(git)
    if unmerged & {p for pair in pairs for p in pair}:
        raise MigrateError("precondition", f"インデックスに未解決の競合がある。解消してからもう一度実行する: {', '.join(sorted(unmerged))}")
    done, both, todo = _index_state(entries, pairs)
    if todo:
        zero = "0" * len(entries[todo[0][0]][1])
        info = b"".join(f"0 {zero}\t{a}\0".encode() for a, _ in todo)
        info += b"".join(f"{entries[a][0]} {entries[a][1]}\t{b}\0".encode() for a, b in todo)
        scratch_path = index.with_name(f"{index.name}.ndf-migrate.{os.getpid()}")
        try:
            shutil.copyfile(index, scratch_path)
            dataclasses.replace(git, env={"GIT_INDEX_FILE": str(scratch_path)}).run_bytes("update-index", "-z", "--index-info", stdin=info)
            _publish_index(index, before, scratch_path.read_bytes())
        finally:
            _drop_file(str(scratch_path))
    return done | set(todo), both


def _stat_entry(wd: worker_paths.WorkDir, name: str) -> Optional[os.stat_result]:
    try:
        return os.stat(name, dir_fd=wd.fd, follow_symlinks=False)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無い名前は無いものとして扱う
        return None


def _file_key(st: Optional[os.stat_result]) -> Optional[tuple[int, int]]:
    return (st.st_dev, st.st_ino) if st is not None else None


def _folder(path: str) -> str:
    """`issues/<番号の並び>/<名前>` の Issue のディレクトリの名前。"""
    return posixpath.basename(posixpath.dirname(path))


def _open_issue_dir(
    issues: worker_paths.WorkDir, stack: contextlib.ExitStack, name: str, *, create: bool
) -> Optional[worker_paths.WorkDir]:
    """`issues/` の直下の Issue のディレクトリを開く（`create` なら無ければ作る。作らないときに無ければ None）。安全に開けなければ `MigrateError`。

    呼んだ利用者の持ち物であること（`open_subdir`）に加え、中の名前をほかの利用者が作る・差し替えることができないことも確かめる
    （グループに書き込みを許したディレクトリで、移した・戻すファイルを別の利用者のファイルと取り替えられないため）。"""
    try:
        folder = stack.enter_context(worker_paths.open_subdir(issues, name, create=create))
        worker_paths.check_unshared(folder)
    except FileNotFoundError:
        if create:
            raise
        return None
    except worker_paths.EntryUnsafe as exc:
        raise MigrateError("precondition", f"{issue_docs.folder()}/{name} を安全に開けない: {exc}") from None
    return folder


def _prepare_moves(root: Path, record: MigrateRecord, moves: Sequence[Move]) -> MigrateRecord:
    """worktreeで移す前に、移す元のファイルの i ノードと、この移行が作る Issue のディレクトリを記録に書く。

    元が今あるファイルは今の i ノードで書き直す（前の実行の後に利用者がエディタで保存し直していても、移すファイルを戻せる）。
    元が無い組（移し済み・利用者が消した）は前の記録の値を残す。"""
    inodes = dict(record.inodes)
    created = set(record.created)
    with _issues_dir(root) as issues:
        for m in moves:
            st = _stat_entry(issues, posixpath.basename(m.source))
            if st is not None and stat.S_ISREG(st.st_mode):
                inodes[m.source] = (st.st_dev, st.st_ino)
        created |= {_folder(m.target) for m in moves if _stat_entry(issues, _folder(m.target)) is None}
    record = dataclasses.replace(record, inodes=inodes, created=tuple(sorted(created)))
    _save_record(root, record)
    return record


def _move_files(root: Path, record: MigrateRecord, moves: Sequence[Move]) -> list[tuple[Move, str]]:
    """worktreeで `moves` のファイルを上書きしない名前の変更で移し、移せなかった（組, 理由）を返す。

    元が無く先に記録の i ノードのファイルがある組は移し済み、どちらも無い組は利用者が消したファイルなので飛ばす。先が塞がっている組
    （利用者のファイル）は `conflict`、元がシンボリックリンクなどの通常でないファイルなら `symlink` で残す。上書きしない名前の変更を
    使えなければ `NoReplaceUnsupported`、別のファイルシステムなら `OSError`（`EXDEV`）で返す（それまでに移した分は動いたまま）。
    """
    left: list[tuple[Move, str]] = []
    with _issues_dir(root) as issues, contextlib.ExitStack() as stack:
        for m in moves:
            folder = _open_issue_dir(issues, stack, _folder(m.target), create=True)
            assert folder is not None
            reason = _move_one(issues, folder, m, record.inodes.get(m.source))
            if reason is not None:
                left.append((m, reason))
    return left


def _move_one(issues: worker_paths.WorkDir, folder: worker_paths.WorkDir, m: Move, mine: Optional[tuple[int, int]]) -> Optional[str]:
    """`m` の 1 組を移す。移せなかった理由（`conflict`・`symlink`）か、移した・移すものが無ければ None。"""
    name, new = posixpath.basename(m.source), posixpath.basename(m.target)
    src, dst = _stat_entry(issues, name), _stat_entry(folder, new)
    if src is None:
        return None if dst is None or _file_key(dst) == mine else "conflict"
    if not stat.S_ISREG(src.st_mode):
        return "symlink" if stat.S_ISLNK(src.st_mode) else "conflict"
    if dst is not None:
        return "conflict"
    try:
        rename_noreplace(issues, name, folder, new)
    except FileExistsError:  # noqa: NDF401 ファイル: 確かめた後に移し先が現れたら、移さずに衝突として呼ぶ側へ返す
        return "conflict"
    return None


def _move_checked_out_branch(git: Git, record: MigrateRecord, new: str, old: str, message: str) -> bool:
    """記録の ref を今もチェックアウトしていて、そのコミットが `old` のときだけ、`HEAD` を通して `new` へ動かす。動かせば真。

    `HEAD` を通すので、動くのはこの worktree が今チェックアウトしているブランチで、インデックスと worktree を合わせる先と同じである。
    記録の ref と別の ref をチェックアウトしていれば `MigrateError`（同じコミットを指す別のブランチへ切り替えたときも、元のブランチを動かさない）。
    """
    head, ref = _head_and_ref(git)
    if ref != record.ref:
        raise MigrateError(
            "precondition", f"記録のブランチ {record.ref} と別の {ref} をチェックアウトしている。記録のブランチへ戻してからもう一度実行する"
        )
    if head != old:
        return False
    git.run("update-ref", "-m", message, "HEAD", new, old)
    return True


def _mark_stage(root: Path, git: Git, record: MigrateRecord, stage: str) -> MigrateRecord:
    record = dataclasses.replace(record, stage=stage)
    _save_record(root, record)
    return record


def _roll_back(root: Path, git: Git, record: MigrateRecord) -> MigrateRecord:
    """移し終えたファイル・付け替えたインデックス・ブランチを、記録の元の状態へ戻す。戻した組はもう一度実行して飛ばす。

    worktreeで戻すのは、移し先に記録の i ノードのファイルがある組だけ、消すのはこの移行が作った空のディレクトリだけ、インデックスを
    逆に付け替えるのは移行で付け替えた組だけである。旧いパスと新しいパスの両方にファイルかエントリがあって戻せない組があれば、どちらも
    消さずに `MigrateError` で止まり、段階は `rolling_back` のまま残す。
    """
    stuck = _move_back(root, record)
    if stuck:
        raise MigrateError(
            "precondition", f"戻せない。旧いパスと新しいパスの両方にファイルがある。片方を片付けてからもう一度実行する: {', '.join(stuck)}"
        )
    _, both = _swap_index(git, [(m.target, m.source) for m in record.moves if m.source in record.indexed])
    if both:
        raise MigrateError(
            "precondition",
            "戻せない。インデックスで旧いパスと新しいパスの両方にエントリがある。片方を片付けてからもう一度実行する: "
            + ", ".join(sorted(b for _, b in both)),
        )
    _move_checked_out_branch(git, record, record.head, record.commit, "issues の移行を戻す")
    unmovable = {**record.unmovable, **{m.source: _NOREPLACE_UNSUPPORTED for m in record.moves}}
    return MigrateRecord(record.head, record.commit, issues_decide.DONE, (), unmovable, root=record.root, ref=record.ref)


def _moved_back_state(issues: worker_paths.WorkDir, folder: Optional[worker_paths.WorkDir], m: Move, mine: tuple[int, int]) -> str:
    """戻すときの 1 組の状態。`move`（戻す）・`stuck`（両方にある）・`skip`（移していない・利用者の別のファイル・戻し済み）。"""
    dst = _stat_entry(folder, posixpath.basename(m.target)) if folder is not None else None
    if _file_key(dst) != mine:
        return "skip"
    return "stuck" if _stat_entry(issues, posixpath.basename(m.source)) is not None else "move"


def _move_back(root: Path, record: MigrateRecord) -> list[str]:
    """移した組のファイルを旧いパスへ戻し、この移行が作った空のディレクトリを消して、戻せない組の旧いパスを返す。

    worktreeで移す前に戻す（i ノードも作ったディレクトリも記録に無い）なら、`issues/` を開かない（無くても戻せる）。"""
    if not record.inodes and not record.created:
        return []
    with _issues_dir(root) as issues:
        with contextlib.ExitStack() as stack:
            stuck = [
                m.source
                for m in record.moves
                if m.source in record.inodes and not _move_back_one(issues, stack, m, record.inodes[m.source])
            ]
        for name in record.created:
            _remove_empty_dir(issues, name)
    return stuck


def _move_back_one(issues: worker_paths.WorkDir, stack: contextlib.ExitStack, m: Move, mine: tuple[int, int]) -> bool:
    """移した 1 組を旧いパスへ戻す。戻せない（両方にある）なら False、戻した・戻すものが無ければ True。"""
    folder = _open_issue_dir(issues, stack, _folder(m.target), create=False)
    state = _moved_back_state(issues, folder, m, mine)
    if state != "move" or folder is None:
        return state != "stuck"
    try:
        rename_noreplace(folder, posixpath.basename(m.target), issues, posixpath.basename(m.source))
    except FileExistsError:  # noqa: NDF401 ファイル: 確かめた後に旧いパスへファイルが現れたら、戻せない組として呼ぶ側へ返す
        return False
    return True


def _rollback_preview(root: Path, record: MigrateRecord) -> dict[str, Any]:
    """`rolling_back` の記録での `--dry-run`。移す予定ではなく、戻す組（`noreplace_unsupported`）と戻せない組（`conflict`）を返す。"""
    rows: list[dict[str, Any]] = []
    if not record.inodes:
        rows = [{"path": m.source, "target": m.target, "reason": _NOREPLACE_UNSUPPORTED} for m in record.moves]
        return _migrate_report(root, [], rows, dry_run=True)
    with _issues_dir(root) as issues, contextlib.ExitStack() as stack:
        for m in record.moves:
            mine = record.inodes.get(m.source)
            folder = _open_issue_dir(issues, stack, _folder(m.target), create=False) if mine is not None else None
            stuck = mine is not None and _moved_back_state(issues, folder, m, mine) == "stuck"
            rows.append({"path": m.source, "target": m.target, "reason": "conflict" if stuck else _NOREPLACE_UNSUPPORTED})
    return _migrate_report(root, [], rows, dry_run=True)


def apply_moves(root: Path, record: MigrateRecord, steps: Sequence[str]) -> list[dict[str, str]]:
    """記録の段階から、ブランチを進める・利用者のインデックスを付け替える・worktreeのファイルを移すを順に行い、段階ごとに記録を書く。

    ブランチは、記録の ref を今もチェックアウトしているときだけ、`HEAD` を通して進める（`_move_checked_out_branch`）。worktreeで移すのは、インデックスを実際に新しいパスへ付け替えた組だけである（利用者が旧いパスを
    追跡から外した組は、追跡していないファイルとして `awaiting_approval` で残す）。移し先が塞がって移せなかった組は、インデックスを
    旧いパスへ戻して `left` にする。移せなかったファイルを `{"path", "reason"}` で返す。上書きしない名前の変更を使えなくなったとき
    （別のファイルシステムを含む）は、段階 `rolling_back` を記録してから戻す。
    """
    git = Git(root)
    if "rollback" in steps:
        return _finish_rollback(root, git, record)
    if "branch" in steps:
        if not _move_checked_out_branch(git, record, record.commit, record.head, "issues の文書を Issue ごとのディレクトリへ移す"):
            raise MigrateError("precondition", f"ブランチ {record.ref} が元の HEAD {record.head} を指していない。何も変えずに止める")
        record = _mark_stage(root, git, record, issues_decide.BRANCHED)
    pairs = [(m.source, m.target) for m in record.moves if m.index]
    if "index" in steps:
        swapped, both = _swap_index(git, pairs)
        record = dataclasses.replace(record, indexed=tuple(sorted(a for a, _ in swapped)))
        record = _mark_stage(root, git, record, issues_decide.INDEXED)
    else:
        entries, _ = _index_entries(git)
        swapped, both, _ = _index_state(entries, [p for p in pairs if p[0] in record.indexed])
    return _worktree_step(root, git, record, swapped, both)


def _worktree_step(root: Path, git: Git, record: MigrateRecord, swapped: set[Pair], both: set[Pair]) -> list[dict[str, str]]:
    left: list[tuple[Move, str]] = []
    movable: list[Move] = []
    for m in record.moves:
        pair = (m.source, m.target)
        if pair in both:
            left.append((m, "conflict"))
        elif m.worktree and pair in swapped:
            movable.append(m)
        elif m.worktree:
            left.append((m, "awaiting_approval"))
    if movable:  # worktreeで移す組が無ければ `issues/` を開かない（利用者が `issues/` ごと消していても完了できる）
        record = _prepare_moves(root, record, movable)
    try:
        refused = _move_files(root, record, movable) if movable else []
    except OSError as exc:
        if not isinstance(exc, NoReplaceUnsupported) and exc.errno != errno.EXDEV:
            raise
        record = _mark_stage(root, git, record, issues_decide.ROLLING_BACK)
        return _finish_rollback(root, git, record)
    if refused:
        _swap_index(git, [(m.target, m.source) for m, _ in refused])
    left += refused
    _save_record(root, _without(record, {m.source for m, _ in left}, issues_decide.DONE))
    return [{"path": m.source, "target": m.target, "reason": reason} for m, reason in left]


def _without(record: MigrateRecord, skipped: set[str], stage: str) -> MigrateRecord:
    """`skipped` の組を、移す組・i ノード・付け替えた組のすべてから外した記録（次の実行の `_record_fault` が読めるようにそろえる）。"""
    return dataclasses.replace(
        record,
        stage=stage,
        moves=tuple(m for m in record.moves if m.source not in skipped),
        inodes={k: v for k, v in record.inodes.items() if k not in skipped},
        indexed=tuple(p for p in record.indexed if p not in skipped),
    )


def _remove_empty_dir(issues: worker_paths.WorkDir, name: str) -> None:
    """`issues/` の直下の空のディレクトリを消す。空でなければ残す。"""
    try:
        os.rmdir(name, dir_fd=issues.fd)
    except OSError as exc:
        if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST, errno.ENOENT, errno.ENOTDIR):
            raise


def _finish_rollback(root: Path, git: Git, record: MigrateRecord) -> list[dict[str, str]]:
    done = _roll_back(root, git, record)
    _save_record(root, done)
    return [{"path": m.source, "target": m.target, "reason": _NOREPLACE_UNSUPPORTED} for m in record.moves]


def _legacy_numbers(path: str) -> list[int]:
    parts = issue_docs.legacy_parts(path)
    return sorted(parts[0]) if parts else []


def _migrate_report(root: Path, moved: Sequence[Move], left: Sequence[dict[str, Any]], *, dry_run: bool = False) -> dict[str, Any]:
    items = [
        {"category": "moved", "path": m.source, "target": m.target, "numbers": _legacy_numbers(m.source), "root": str(root)} for m in moved
    ] + [
        {"category": "left", "numbers": _legacy_numbers(row["path"]), "root": str(root), **{k: v for k, v in row.items() if v is not None}}
        for row in left
    ]
    verb = "移す" if dry_run else "移した"
    detail = f"{verb}: {len(moved)} 件、残した: {len(left)} 件"
    return result.result(TOOL, "ok", detail, items=items)


def _resume_report(root: Path, record: MigrateRecord, left: Sequence[dict[str, str]]) -> dict[str, Any]:
    skipped = {row["path"] for row in left}
    moved = [m for m in record.moves if m.source not in skipped]
    return _migrate_report(root, moved, left)


def _head_and_ref(git: Git) -> tuple[str, str]:
    """今の `HEAD` のコミットと、チェックアウトしている ref（detached HEAD なら `HEAD`）を git の 1 回の起動で読む。"""
    lines = git.run("rev-parse", "HEAD", "--symbolic-full-name", "HEAD").split()
    if len(lines) != 2 or not FULL_SHA.match(lines[0]):
        raise MigrateError("precondition", f"HEAD のコミットと ref を読めない: {lines!r}")
    return lines[0], lines[1]


def _run_migrate(root: Path, *, in_main: bool, dry_run: bool) -> dict[str, Any]:
    git = Git(root)
    head, ref = _head_and_ref(git)
    record = _load_record(root)
    steps = issues_decide.migrate_resume(head, ref, record)
    if steps == ("moved_branch",):
        assert record is not None
        raise MigrateError(
            "precondition",
            f"ブランチが移行の記録のどのコミットも指していないか、記録と別のブランチをチェックアウトしている（記録のブランチ {record.ref}・"
            f"元の HEAD {record.head}・作ったコミット {record.commit}、今のブランチ {ref}・{head}）。"
            f"ブランチを戻すか、記録（{root / places.relpath('ndf-tmp') / _MIGRATE_DIR / _RECORD}）を確かめて消してからもう一度実行する",
        )
    if record is not None and steps and steps[0] != "build":
        _check_commit(git, record)
        if dry_run:
            return _rollback_preview(root, record) if steps == ("rollback",) else _migrate_report(root, record.moves, [], dry_run=True)
        left = apply_moves(root, record, steps)
        return _resume_report(root, record, left)
    found = scan(root, head=head)
    plan = issues_decide.migration_plan(
        found.files,
        in_main=in_main,
        unmovable=record.unmovable if record else {},
        occupied=found.occupied,
        links=found.links,
        irregular=found.irregular,
    )
    if found.unmerged and plan.ready:
        raise MigrateError(
            "precondition", f"インデックスに未解決の競合がある。解消してからもう一度実行する: {', '.join(sorted(found.unmerged))}"
        )
    left = [*plan.blocked, *plan.awaiting]
    if dry_run or not plan.ready:
        return _migrate_report(root, plan.ready, left, dry_run=dry_run)
    unmovable = dict(record.unmovable) if record else {}
    if any(m.worktree for m in plan.ready) and not _noreplace_usable(root, plan.ready):
        _save_record(
            root,
            MigrateRecord(
                head,
                head,
                issues_decide.DONE,
                (),
                {**unmovable, **{m.source: _NOREPLACE_UNSUPPORTED for m in plan.ready}},
                root=str(root),
                ref=ref,
            ),
        )
        return _migrate_report(
            root, [], [*left, *({"path": m.source, "target": m.target, "reason": _NOREPLACE_UNSUPPORTED} for m in plan.ready)]
        )
    commit = commit_moves(git, head, [(m.source, m.target) for m in plan.ready])
    built = MigrateRecord(head, commit, issues_decide.BUILT, plan.ready, unmovable, root=str(root), ref=ref)
    _save_record(root, built)
    left += apply_moves(root, built, ("branch", "index", "worktree"))
    skipped = {row["path"] for row in left}
    return _migrate_report(root, [m for m in plan.ready if m.source not in skipped], left)


def migrate(root: Path, *, dry_run: bool = False) -> dict[str, Any]:
    """作業場所の `HEAD` にある旧い形のファイルを Issue ごとのディレクトリへ移す。`dry_run` は何も書かない。

    メインディレクトリでは追跡しているファイルを動かさない（移しても未コミットの変更に留まるため）。作業場所の移行は 1 つずつ（ロックを取れなければ
    `store_in_use`）。途中で止まったら、記録の段階と実際のブランチから続ける。
    """
    root = root.resolve()
    try:
        roots = repo_roots(root)
        if roots.top != root:
            return result.stopped(TOOL, "precondition", f"{root} が作業場所のルートでない")
        in_main = main_worktree_of(root) == roots.top
        if dry_run:
            return _run_migrate(root, in_main=in_main, dry_run=True)
        with _migrate_lock(root):
            return _run_migrate(root, in_main=in_main, dry_run=False)
    except ScanError as exc:
        return result.stopped(TOOL, exc.kind, exc.detail)
    except GitError as exc:
        return result.stopped(TOOL, "precondition", f"git の操作に失敗した: {exc}")
    except OSError as exc:
        return result.stopped(TOOL, "interrupted", f"移行の途中で止まった。もう一度実行すると続きから行う: {exc}")


def _migrate_cmd(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    return migrate((args.root or root).resolve(), dry_run=args.dry_run)


def _check(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    return check([r.resolve() for r in args.root] if args.root else [root], repo_hub)


def add_parsers(sub: Any) -> None:
    """`records issues check` の引数を登録する。"""
    issues = sub.add_parser("issues").add_subparsers(dest="action", required=True)
    c = issues.add_parser("check")
    c.add_argument(
        "--root",
        type=Path,
        action="append",
        default=[],
        help="調べる作業場所（繰り返せる。既定は --cwd のリポジトリのルート）。何も書き換えない",
    )
    c.set_defaults(handler=_check)
    m = issues.add_parser("migrate")
    m.add_argument("--root", type=Path, help="移す作業場所（既定は --cwd のリポジトリのルート）")
    m.add_argument(cli.DRY_RUN, action="store_true", help="何も書かずに、移すファイルと残すファイルだけを返す")
    m.set_defaults(handler=_migrate_cmd)
