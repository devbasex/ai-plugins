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
import sys
import tempfile
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from pathlib import Path
from typing import Any, Optional

from filelock import FileLock, Timeout

from ndf import cli
from ndf.adapters import github
from ndf.adapters.git import REGULAR_MODES, Git, GitError, main_worktree_of
from ndf.adapters.github import GitHub, GitHubError
from ndf.contracts import result, worker_paths
from ndf.core import issue_docs, places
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
    """1 つの作業場所の走査の結果。"""

    def __init__(self, files: Sequence[FileSeen], refs: Sequence[GlossaryRef], globs: Sequence[str]) -> None:
        self.files = tuple(files)
        self.refs = tuple(refs)
        self.globs = tuple(globs)


def _walk(folder: Path, top: str) -> Iterator[str]:
    """`folder` の下のファイルの、`top` からのパス。リンクはたどらず、ファイルの実体だけを返す。"""
    with os.scandir(folder) as entries:
        for entry in sorted(entries, key=lambda e: e.name):
            if entry.is_dir(follow_symlinks=False):
                yield from _walk(Path(entry.path), f"{top}/{entry.name}")
            elif entry.is_file(follow_symlinks=False):
                yield f"{top}/{entry.name}"


def _worktree_paths(root: Path) -> list[str]:
    """worktree の `issues/` で見るファイル。Issue のディレクトリの中のファイルと、直下の旧い形のファイル。

    `issues/` と Issue のディレクトリがリンクなら `ScanError`（リンクの先のファイルを読まない）。"""
    top = issue_docs.folder()
    folder = root / top
    if folder.is_symlink():
        raise ScanError("precondition", f"{top} がシンボリックリンクなので読まない")
    if not folder.is_dir():
        return []
    with os.scandir(folder) as entries:
        return [path for entry in sorted(entries, key=lambda e: e.name) for path in _entry_paths(entry, top)]


def _entry_paths(entry: os.DirEntry[str], top: str) -> list[str]:
    """`issues/` の直下の 1 つの名前の、見るファイルのパス。"""
    path = f"{top}/{entry.name}"
    if issue_docs.issue_dir_numbers(entry.name):
        if entry.is_symlink():
            raise ScanError("precondition", f"{path} がシンボリックリンクなので読まない")
        return list(_walk(Path(entry.path), path)) if entry.is_dir(follow_symlinks=False) else []
    return [path] if entry.is_file(follow_symlinks=False) and issue_docs.legacy_parts(path) is not None else []


def _git_paths(git: Git, *command: str, tree: Sequence[str] = ()) -> frozenset[str]:
    """`git ls-files -s -z`・`git ls-tree -r -z <tree>` の出力のパス（`issues/` の下）。"""
    out = git.run_bytes(*command, "-z", *tree, "--", issue_docs.folder())
    return frozenset(os.fsdecode(rec.split(b"\t", 1)[1]) for rec in out.split(b"\0") if b"\t" in rec)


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


def scan(root: Path, *, digests: bool = False, head: bool = False) -> Scan:
    """作業場所の `issues/` のファイルと、用語集の参照と対象パスを読む。

    追跡の有無はインデックスから決める。`head` のときだけ `HEAD` のツリーも読む（移行の分類に使う）。`digests` のとき、旧い形の
    ファイルだけの SHA-256 を読む。`issues/` か Issue のディレクトリがリンクなら `ScanError`。
    """
    paths = _worktree_paths(root)
    git = Git(root)
    indexed = _git_paths(git, "ls-files", "-s")
    in_head = _git_paths(git, "ls-tree", "-r", tree=("HEAD",)) if head and git.commit_or_none("HEAD") else frozenset()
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
    return Scan(seen, refs, globs)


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
_MIGRATE_MESSAGE = "Refactor: issues/ の文書を Issue ごとのディレクトリへ移す（名前の変更だけ）"
_NOREPLACE_UNSUPPORTED = "noreplace_unsupported"


class NoReplaceUnsupported(OSError):
    """OS かファイルシステムが、上書きしない名前の変更（`RENAME_NOREPLACE`）を使えない。元は動いていない。"""


def _renameat2(src_fd: int, src: str, dst_fd: int, dst: str) -> int:
    """移し先があれば失敗する名前の変更を 1 回打ち、成功なら 0、失敗なら errno を返す。`renameat2` を持たない環境は `ENOSYS`。"""
    if sys.platform == "darwin":
        name, flag = "renameatx_np", 0x4  # RENAME_EXCL
    else:
        name, flag = "renameat2", 0x1  # RENAME_NOREPLACE
    fn = getattr(ctypes.CDLL(None, use_errno=True), name, None)
    if fn is None:
        return errno.ENOSYS
    return 0 if fn(src_fd, os.fsencode(src), dst_fd, os.fsencode(dst), flag) == 0 else ctypes.get_errno()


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


def _record_dir(root: Path) -> Path:
    return root / places.relpath("ndf-tmp") / _MIGRATE_DIR


def _load_record(root: Path) -> Optional[MigrateRecord]:
    path = _record_dir(root) / "record.json"
    if not path.is_file():
        return None
    try:
        raw = jsonfile.read_object(path)
        moves = tuple(Move(m["source"], m["target"], bool(m["index"]), bool(m["worktree"])) for m in raw["moves"])
        return MigrateRecord(raw["head"], raw["commit"], raw["stage"], moves, dict(raw["unmovable"]))
    except (jsonfile.JsonFileError, KeyError, TypeError) as exc:
        raise MigrateError("precondition", f"移行の記録 {path} を読めない。確かめて消してからもう一度実行する: {exc}") from None


def _save_record(root: Path, record: MigrateRecord) -> None:
    folder = _record_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f".record.{secrets.token_hex(4)}.tmp"
    tmp.write_text(json.dumps(dataclasses.asdict(record), ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, folder / "record.json")


def _in_main_directory(root: Path) -> bool:
    """作業場所がメインディレクトリ（clone したディレクトリ）か。そうでなければ worktree。"""
    return Path(os.path.realpath(Git(root).toplevel())) == Path(os.path.realpath(main_worktree_of(root)))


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


def _noreplace_usable(root: Path) -> bool:
    """`issues/` の中で、一時のファイルを上書きしない名前の変更で移せるか。移せなければ、ブランチを進める前に分かる。"""
    with _issues_dir(root) as issues:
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


def commit_moves(git: Git, pairs: Sequence[tuple[str, str]]) -> str:
    """利用者のインデックスを使わずに、`HEAD` の各ファイルの名前を変えただけのコミットを作る。ブランチは進めない。

    一時のインデックスに `HEAD` のツリーを読み、移し元のエントリを消して移し先に同じ blob とモードで入れる。作ったコミットと `HEAD` の差分が、
    すべて中身の同じ名前の変更でなければ `MigrateError`（何も残さない）。
    """
    head = git.rev_parse("HEAD")
    sources = [src for src, _ in pairs]
    found = {path: (mode, kind, sha) for mode, kind, sha, path in git.tree_entries(head, *sources)}
    for src in sources:
        if src not in found or found[src][:2] not in {(m, "blob") for m in (*REGULAR_MODES, "120000")}:
            raise MigrateError("precondition", f"{src} が HEAD のツリーに通常のファイルとしてない")
    with tempfile.TemporaryDirectory() as td:
        scratch = dataclasses.replace(git, env={"GIT_INDEX_FILE": str(Path(td) / "index")})
        scratch.run_bytes("read-tree", head)
        zero = "0" * len(head)
        info = b"".join(f"0 {zero}\t{src}\0".encode() for src in sources)
        info += b"".join(f"{found[src][0]} {found[src][2]}\t{dst}\0".encode() for src, dst in pairs)
        scratch.run_bytes("update-index", "-z", "--index-info", stdin=info)
        tree = scratch.run_bytes("write-tree").decode().strip()
    commit = git.run_bytes("commit-tree", tree, "-p", head, "-m", _MIGRATE_MESSAGE).decode().strip()
    expected = {("D", src, f"{found[src][0]} {found[src][2]}") for src in sources}
    expected |= {("A", dst, f"{found[src][0]} {found[src][2]}") for src, dst in pairs}
    if _diff_entries(git, head, commit) != expected:
        raise MigrateError("precondition", "名前の変更だけのコミットにならなかった。何も変えずに止める")
    return commit


def _index_entries(git: Git) -> dict[str, tuple[str, str]]:
    """利用者のインデックスの `issues/` の下のエントリ（ステージ 0）の パス → （モード, blob）。"""
    out = git.run_bytes("ls-files", "-s", "-z", "--", issue_docs.folder())
    found: dict[str, tuple[str, str]] = {}
    for rec in out.split(b"\0"):
        if b"\t" in rec:
            head, path = rec.split(b"\t", 1)
            mode, sha, stage = head.decode().split(" ")
            if stage == "0":
                found[os.fsdecode(path)] = (mode, sha)
    return found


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


def _swap_index(git: Git, pairs: Sequence[tuple[str, str]]) -> None:
    """利用者のインデックスで、`pairs` の（元, 先）のエントリを付け替える。元が無く先がある組は付け替え済みとして飛ばす。

    ステージした中身（blob とモード）はそのまま先へ移り、ほかのエントリには触れない。
    """
    index = Path(git.run("rev-parse", "--path-format=absolute", "--git-path", "index").strip())
    before = index.read_bytes()
    entries = _index_entries(git)
    todo = [(a, b) for a, b in pairs if a in entries and b not in entries]
    if not todo:
        return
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


def _has_entry(wd: worker_paths.WorkDir, name: str) -> bool:
    try:
        os.stat(name, dir_fd=wd.fd, follow_symlinks=False)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 無い名前は無いものとして扱う
        return False
    return True


def _move_files(root: Path, pairs: Sequence[tuple[str, str]]) -> list[tuple[str, str]]:
    """worktreeで `pairs` の（元, 先）のファイルを上書きしない名前の変更で移し、移せなかった（元, 理由）を返す。

    元が無く先がある組は移動済み、どちらも無い組はworktreeから消されたファイルなので飛ばす。両方ある組と別のファイルシステムの組は元を残す。
    上書きしない名前の変更を使えなければ `NoReplaceUnsupported`（それまでに移した分は動いたまま）。
    """
    left: list[tuple[str, str]] = []
    with _issues_dir(root) as issues, contextlib.ExitStack() as stack:
        open_dir = _issue_dirs(issues, stack)
        for src, dst in pairs:
            reason = _move_one(
                issues, posixpath.basename(src), open_dir(posixpath.basename(posixpath.dirname(dst))), posixpath.basename(dst)
            )
            if reason is not None:
                left.append((src, reason))
    return left


def _move_one(issues: worker_paths.WorkDir, name: str, target: worker_paths.WorkDir, new: str) -> Optional[str]:
    """`issues` の `name` を `target` の `new` へ移す。移せなかった理由（`conflict`・`cross_device`）か、移した・移すものが無ければ None。"""
    if not _has_entry(issues, name):
        return None
    reason = "conflict" if _has_entry(target, new) else None
    if reason is None:
        try:
            rename_noreplace(issues, name, target, new)
        except FileExistsError:
            reason = "conflict"
        except OSError as exc:
            if exc.errno != errno.EXDEV:
                raise
            reason = "cross_device"
    return reason


def _issue_dirs(issues: worker_paths.WorkDir, stack: contextlib.ExitStack) -> Callable[[str], worker_paths.WorkDir]:
    """`issues/` の直下の Issue のディレクトリを、無ければ作って開く関数（同じ名前は 1 度だけ開く。`stack` を抜けるときに閉じる）。"""
    opened: dict[str, worker_paths.WorkDir] = {}

    def open_dir(name: str) -> worker_paths.WorkDir:
        if name not in opened:
            try:
                opened[name] = stack.enter_context(worker_paths.open_subdir(issues, name, create=True))
            except worker_paths.EntryUnsafe as exc:
                raise MigrateError("precondition", f"{issue_docs.folder()}/{name} を安全に開けない: {exc}") from None
        return opened[name]

    return open_dir


def _mark_stage(root: Path, git: Git, record: MigrateRecord, stage: str) -> MigrateRecord:
    record = dataclasses.replace(record, stage=stage)
    _save_record(root, record)
    return record


def _roll_back(root: Path, git: Git, record: MigrateRecord) -> MigrateRecord:
    """移し終えたファイル・付け替えたインデックス・ブランチを、記録の元の状態へ戻す。戻した組はもう一度実行して飛ばす。

    旧いパスと新しいパスの両方にファイルがあって戻せない組があれば、どちらも消さずに `MigrateError` で止まり、段階は `rolling_back` のまま残す。
    """
    pairs = [(m.target, m.source) for m in record.moves if m.worktree]
    with _issues_dir(root) as issues, contextlib.ExitStack() as stack:
        open_dir = _issue_dirs(issues, stack)
        stuck = [origin for back, origin in pairs if not _move_back(issues, open_dir, back, origin)]
        for folder in {
            posixpath.basename(posixpath.dirname(back)) for back, _ in pairs
        }:  # 戻した後に空になった、移す前に作ったディレクトリ
            _remove_empty_dir(issues, folder)
    if stuck:
        raise MigrateError(
            "precondition", f"戻せない。旧いパスと新しいパスの両方にファイルがある。片方を片付けてからもう一度実行する: {', '.join(stuck)}"
        )
    _swap_index(git, [(m.target, m.source) for m in record.moves if m.index])
    if git.rev_parse("HEAD") == record.commit:
        git.run("update-ref", "-m", "issues の移行を戻す", "HEAD", record.head, record.commit)
    unmovable = {**record.unmovable, **{m.source: _NOREPLACE_UNSUPPORTED for m in record.moves}}
    return MigrateRecord(record.head, record.commit, issues_decide.DONE, (), unmovable)


def apply_moves(root: Path, record: MigrateRecord, steps: Sequence[str]) -> list[dict[str, str]]:
    """記録の段階から、ブランチを進める・利用者のインデックスを付け替える・worktreeのファイルを移すを順に行い、段階ごとに記録を書く。

    移せなかったファイルを `{"path", "reason"}` で返す。上書きしない名前の変更を使えなくなったときは、段階 `rolling_back` を記録してから戻す。
    """
    git = Git(root)
    left: list[dict[str, str]] = []
    if "rollback" in steps:
        return _finish_rollback(root, git, record)
    if "branch" in steps:
        git.run("update-ref", "-m", "issues の文書を Issue ごとのディレクトリへ移す", "HEAD", record.commit, record.head)
        record = _mark_stage(root, git, record, issues_decide.BRANCHED)
    if "index" in steps:
        _swap_index(git, [(m.source, m.target) for m in record.moves if m.index])
        record = _mark_stage(root, git, record, issues_decide.INDEXED)
    if "worktree" in steps:
        try:
            moved = _move_files(root, [(m.source, m.target) for m in record.moves if m.worktree])
        except NoReplaceUnsupported:
            record = _mark_stage(root, git, record, issues_decide.ROLLING_BACK)
            return _finish_rollback(root, git, record)
        left += [{"path": path, "reason": reason} for path, reason in moved]
        _save_record(root, dataclasses.replace(record, stage=issues_decide.DONE))
    return left


def _move_back(issues: worker_paths.WorkDir, open_dir: Callable[[str], worker_paths.WorkDir], back: str, origin: str) -> bool:
    """移した `back` のファイルを `origin` へ戻す。戻せない（両方にファイルがある）なら False。移していなければ何もせず True。"""
    folder = open_dir(posixpath.basename(posixpath.dirname(back)))
    moved, home = _has_entry(folder, posixpath.basename(back)), _has_entry(issues, posixpath.basename(origin))
    if moved and not home:
        rename_noreplace(folder, posixpath.basename(back), issues, posixpath.basename(origin))
    return not (moved and home)


def _remove_empty_dir(issues: worker_paths.WorkDir, name: str) -> None:
    """`issues/` の直下の空のディレクトリを消す。空でなければ残す。"""
    try:
        os.rmdir(name, dir_fd=issues.fd)
    except OSError as exc:
        if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST, errno.ENOENT):
            raise


def _finish_rollback(root: Path, git: Git, record: MigrateRecord) -> list[dict[str, str]]:
    done = _roll_back(root, git, record)
    _save_record(root, done)
    return [{"path": m.source, "reason": _NOREPLACE_UNSUPPORTED} for m in record.moves]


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


def _run_migrate(root: Path, *, dry_run: bool) -> dict[str, Any]:
    git = Git(root)
    in_main = _in_main_directory(root)
    record = _load_record(root)
    head = git.rev_parse("HEAD")
    steps = issues_decide.migrate_resume(head, record)
    if steps == ("moved_branch",):
        assert record is not None
        raise MigrateError(
            "precondition",
            f"ブランチが移行の記録のどのコミットも指していない（記録の元の HEAD {record.head}、作ったコミット {record.commit}、今 {head}）。"
            f"ブランチを戻すか、記録（{_record_dir(root) / 'record.json'}）を確かめて消してからもう一度実行する",
        )
    if record is not None and steps and steps[0] != "build":
        if dry_run:
            return _migrate_report(root, record.moves, [], dry_run=True)
        left = apply_moves(root, record, steps)
        return _resume_report(root, record, left)
    plan = issues_decide.migration_plan(scan(root, head=True).files, in_main=in_main, unmovable=record.unmovable if record else {})
    left = [*plan.blocked, *plan.awaiting]
    if dry_run or not plan.ready:
        return _migrate_report(root, plan.ready, left, dry_run=dry_run)
    unmovable = dict(record.unmovable) if record else {}
    if any(m.worktree for m in plan.ready) and not _noreplace_usable(root):
        _save_record(
            root, MigrateRecord(head, head, issues_decide.DONE, (), {**unmovable, **{m.source: _NOREPLACE_UNSUPPORTED for m in plan.ready}})
        )
        return _migrate_report(
            root, [], [*left, *({"path": m.source, "target": m.target, "reason": _NOREPLACE_UNSUPPORTED} for m in plan.ready)]
        )
    commit = commit_moves(git, [(m.source, m.target) for m in plan.ready])
    built = MigrateRecord(head, commit, issues_decide.BUILT, plan.ready, unmovable)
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
        if Path(os.path.realpath(Git(root).toplevel())) != root:
            return result.stopped(TOOL, "precondition", f"{root} が作業場所のルートでない")
        if dry_run:
            return _run_migrate(root, dry_run=True)
        _record_dir(root).mkdir(parents=True, exist_ok=True)
        with FileLock(str(_record_dir(root) / "lock"), timeout=0):
            return _run_migrate(root, dry_run=False)
    except Timeout:
        return result.stopped(TOOL, "store_in_use", "ほかの migrate が同じ作業場所を移している。終わってからもう一度実行する")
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
