"""`ndf records issues migrate`（#5300 の決定 3。詳細設計の issues_cmd の migrate）。

worktree の `HEAD` にある旧い形のファイルを Issue ごとのディレクトリへ移す。利用者のインデックスを使わずに名前の変更だけの
コミットを作り（`commit_moves`）、ブランチ・利用者のインデックス・worktreeの順に新しい配置へ合わせる（`apply_moves`）。進み具合は作業場所の
追跡しない `.ndf/tmp/issues-migrate/` の記録に書き、もう一度実行すると続きから行う。
"""

from __future__ import annotations

import contextlib
import ctypes
import dataclasses
import errno
import json
import os
import posixpath
import re
import secrets
import shutil
import stat
import tempfile
from collections.abc import Iterator, Sequence
from pathlib import Path, PurePosixPath
from typing import Any, Optional

from filelock import FileLock, Timeout

from ndf.adapters.git import FULL_SHA, REGULAR_MODES, Git, GitError, main_worktree_of, repo_roots
from ndf.contracts import result, worker_paths
from ndf.core import issue_docs, places
from ndf.domains.records import issues_decide
from ndf.domains.records.issues_decide import MigrateRecord, Move
from ndf.domains.records.issues_scan import TOOL, ScanError, scan


class MigrateError(ScanError):
    """移行を続けられない。`kind` は結果の停止理由（何も変えずに止まるときは `precondition`）。"""


_MIGRATE_DIR = "issues-migrate"
_RECORD = "record.json"
_LOCK = "migrate.lock"
_MIGRATE_MESSAGE = "Refactor: issues/ の文書を Issue ごとのディレクトリへ移す（名前の変更だけ）"
_NOREPLACE_UNSUPPORTED = "noreplace_unsupported"
_STAGING_PREFIX = ".ndf-migrate-dir-"
_STAGING_NAME = re.compile(re.escape(_STAGING_PREFIX) + r"[0-9a-f]{16}")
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


def _make_dir(wd: worker_paths.WorkDir, name: str, mode: int) -> None:
    """`wd` の直下に `name` のディレクトリを `mode` で作る。既にあれば何もしない（開く側が確かめる）。"""
    with contextlib.suppress(FileExistsError):  # noqa: NDF402 ファイル: 既にあれば開く側の確かめを通して使う
        os.mkdir(name, mode, dir_fd=wd.fd)


def _open_record_dir(stack: contextlib.ExitStack, root: Path, *, create: bool) -> Optional[worker_paths.WorkDir]:
    """作業場所の `.ndf/tmp/issues-migrate` を、根から 1 要素ずつリンクをたどらずに開く（`create` なら無い要素を作る。作らないときに無ければ None）。

    `issues/` と同じく、リンク・呼んだ利用者の持ち物でないディレクトリ・ほかの利用者が差し替えられる場所は `MigrateError`（`precondition`）。
    ほかの利用者が用意した記録とロックを、呼んだ利用者の権限で使わないためである。無い要素を作るときは、グループとほかの利用者に
    書き込みを許さないモードで作る（途中は 0o755、記録の保存先は 0o700）。umask 002 の共有グループの環境でも、自分で作った保存先を
    この確かめで拒まないためである。"""
    names = (*PurePosixPath(places.relpath("ndf-tmp")).parts, _MIGRATE_DIR)
    try:
        wd = stack.enter_context(worker_paths.open_resolved(root))
        for i, name in enumerate(names):
            if create:
                _make_dir(wd, name, 0o700 if i == len(names) - 1 else 0o755)
            wd = stack.enter_context(worker_paths.open_subdir(wd, name))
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
        created={str(k): (int(v[0]), int(v[1])) for k, v in raw["created"].items()},
        staging=tuple(str(n) for n in raw["staging"]),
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
    if any(not _STAGING_NAME.fullmatch(name) for name in record.staging):
        return "一時のディレクトリの名前が移行の作る形でない"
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
    with _issues_dir(root) as issues:
        for name in _by_folder([m for m in moves if m.worktree]):
            with contextlib.ExitStack() as stack:  # 確かめたディレクトリから閉じる（記述子を移す件数に比例して持たない）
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


def _by_folder(moves: Sequence[Move]) -> dict[str, list[Move]]:
    """組を移し先の Issue のディレクトリの名前ごとにまとめる（最初に現れた順）。ディレクトリを 1 つずつ開いて閉じるため。"""
    grouped: dict[str, list[Move]] = {}
    for m in moves:
        grouped.setdefault(_folder(m.target), []).append(m)
    return grouped


def _open_issue_dir(
    issues: worker_paths.WorkDir, stack: contextlib.ExitStack, name: str, *, create: bool
) -> Optional[worker_paths.WorkDir]:
    """`issues/` の直下の Issue のディレクトリを開く（`create` なら無ければ作る。作らないときに無ければ None）。安全に開けなければ `MigrateError`。

    呼んだ利用者の持ち物であること（`open_subdir`）に加え、中の名前をほかの利用者が作る・差し替えることができないことも確かめる
    （グループに書き込みを許したディレクトリで、移した・戻すファイルを別の利用者のファイルと取り替えられないため）。作るときは
    グループとほかの利用者に書き込みを許さないモード（0o755）で作る（umask 002 の共有グループの環境でも、自分で作ったディレクトリを
    この確かめで拒まないため）。"""
    try:
        if create:
            _make_dir(issues, name, 0o755)
        folder = stack.enter_context(worker_paths.open_subdir(issues, name))
        worker_paths.check_unshared(folder)
    except FileNotFoundError:
        if create:
            raise
        return None
    except worker_paths.EntryUnsafe as exc:
        raise MigrateError("precondition", f"{issue_docs.folder()}/{name} を安全に開けない: {exc}") from None
    return folder


def _prepare_moves(root: Path, record: MigrateRecord, moves: Sequence[Move]) -> MigrateRecord:
    """worktreeで移す前に、移す元のファイルの i ノードを記録し、無い Issue のディレクトリを作って記録に書く。

    元が今あるファイルは今の i ノードで書き直す（前の実行の後に利用者がエディタで保存し直していても、移すファイルを戻せる）。
    元が無い組（移し済み・利用者が消した）は前の記録の値を残す。ディレクトリは `mkdir` が成功したものだけを、作ったディレクトリの
    （デバイス, i ノード）と一緒に記録する（名前が空いていたことは作った証拠にしない。間に利用者が作ったディレクトリを戻しで消さない）。"""
    inodes = dict(record.inodes)
    with _issues_dir(root) as issues:
        record = _clear_staging(root, issues, record)
        for m in moves:
            st = _stat_entry(issues, posixpath.basename(m.source))
            if st is not None and stat.S_ISREG(st.st_mode):
                inodes[m.source] = (st.st_dev, st.st_ino)
        record = dataclasses.replace(record, inodes=inodes)
        _save_record(root, record)
        return _make_issue_dirs(root, issues, record, [n for n in _by_folder(moves) if _stat_entry(issues, n) is None])


def _make_issue_dirs(root: Path, issues: worker_paths.WorkDir, record: MigrateRecord, names: Sequence[str]) -> MigrateRecord:
    """無い Issue のディレクトリ `names` を作り、作れたものを（デバイス, i ノード）と一緒に記録に書いた記録を返す。

    名前で作ってから名前で調べると、間に利用者が置いたディレクトリを作ったものと取り違える。そこで、(1) 一時の名前を記録に書き、
    (2) 一時の名前で作り（グループとほかの利用者に書き込みを許さない 0o755）、その（デバイス, i ノード）を記録に書き、(3) 上書きしない
    名前の変更で本来の名前へ移す。本来の名前が間に現れていれば、一時のディレクトリを消して記録から外す（利用者のものを作ったものと
    しない）。どこで止まっても、次の実行は (1) の名前だけを片付ける（`_clear_staging`）。記録を書くのは名前の数によらず 3 回である。"""
    if not names:
        return record
    staging = {name: f"{_STAGING_PREFIX}{secrets.token_hex(8)}" for name in names}
    record = dataclasses.replace(record, staging=(*record.staging, *staging.values()))
    _save_record(root, record)
    made: dict[str, tuple[int, int]] = {}
    for name, temp in staging.items():
        os.mkdir(temp, 0o755, dir_fd=issues.fd)
        key = _file_key(_stat_entry(issues, temp))
        if key is not None:
            made[name] = key
    record = dataclasses.replace(record, created={**record.created, **made})
    _save_record(root, record)
    for name, temp in staging.items():
        try:
            rename_noreplace(issues, temp, issues, name)
        except FileExistsError:
            made.pop(name, None)  # 間に現れた本来の名前は利用者のもの。一時のディレクトリは後で消し、作ったものとして記録しない
    record = dataclasses.replace(record, created={**{k: v for k, v in record.created.items() if k not in staging}, **made})
    return _clear_staging(root, issues, record)


def _drop_staging_dirs(issues: worker_paths.WorkDir, names: Sequence[str]) -> set[tuple[int, int]]:
    """一時の名前のディレクトリのうち、空で残っているものを消し、消したものの（デバイス, i ノード）を返す。無い・空でない（中に何かが
    置かれた）ものは残す。"""
    dropped: set[tuple[int, int]] = set()
    for temp in names:
        key = _file_key(_stat_entry(issues, temp))
        try:
            os.rmdir(temp, dir_fd=issues.fd)
        except OSError as exc:
            if exc.errno not in (errno.ENOENT, errno.ENOTDIR, errno.ENOTEMPTY, errno.EEXIST):
                raise
            continue
        dropped |= {key} if key is not None else set()
    return dropped


def _clear_staging(root: Path, issues: worker_paths.WorkDir, record: MigrateRecord) -> MigrateRecord:
    """記録の一時の名前のうち、まだあるもの（前の実行が作って本来の名前へ移す前に止まった・移せずに残った）を消し、記録から外す。

    消した一時のディレクトリを作ったものとして書いた `created` の項目も外す（消した後に i ノードの番号が利用者の新しいディレクトリに
    再び付いても、作ったものと取り違えないため）。"""
    if not record.staging:
        return record
    dropped = _drop_staging_dirs(issues, record.staging)
    record = dataclasses.replace(record, staging=(), created={k: v for k, v in record.created.items() if v not in dropped})
    _save_record(root, record)
    return record


def _move_files(root: Path, record: MigrateRecord, moves: Sequence[Move]) -> list[tuple[Move, str]]:
    """worktreeで `moves` のファイルを上書きしない名前の変更で移し、移せなかった（組, 理由）を返す。

    元が無く先に記録の i ノードのファイルがある組は移し済み、どちらも無い組は利用者が消したファイルなので飛ばす。先が塞がっている組
    （利用者のファイル）は `conflict`、元がシンボリックリンクなどの通常でないファイルなら `symlink` で残す。上書きしない名前の変更を
    使えなければ `NoReplaceUnsupported`、別のファイルシステムなら `OSError`（`EXDEV`）で返す（それまでに移した分は動いたまま）。
    """
    left: list[tuple[Move, str]] = []
    with _issues_dir(root) as issues:
        for name, group in _by_folder(moves).items():
            with contextlib.ExitStack() as stack:  # 移し終えたディレクトリから閉じる
                folder = _open_issue_dir(issues, stack, name, create=True)
                assert folder is not None
                left += [(m, reason) for m in group if (reason := _move_one(issues, folder, m, record.inodes.get(m.source))) is not None]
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
    ref を確かめる処理と動かす処理は、別々に git を起動する。`update-ref --stdin` の 1 つのトランザクションに `symref-verify HEAD` と参照先の `update` を
    入れると、Git は HEAD への二重の更新として拒む（Git 2.53 で確かめた）ため、同じトランザクションにはできない。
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

    作る途中で止まって残った一時のディレクトリ（`staging`）も消す。worktreeで移す前に戻す（i ノードも作ったディレクトリも
    一時の名前も記録に無い）なら、`issues/` を開かない（無くても戻せる）。"""
    if not record.inodes and not record.created and not record.staging:
        return []
    with _issues_dir(root) as issues:
        stuck: list[str] = []
        for name, group in _by_folder([m for m in record.moves if m.source in record.inodes]).items():
            with contextlib.ExitStack() as stack:  # 戻し終えたディレクトリから閉じる
                folder = _open_issue_dir(issues, stack, name, create=False)
                stuck += [m.source for m in group if not _move_back_one(issues, folder, m, record.inodes[m.source])]
        for name, made in record.created.items():
            _remove_created_dir(issues, name, made)
        _drop_staging_dirs(issues, record.staging)
    return stuck


def _move_back_one(issues: worker_paths.WorkDir, folder: Optional[worker_paths.WorkDir], m: Move, mine: tuple[int, int]) -> bool:
    """移した 1 組を旧いパスへ戻す。戻せない（両方にある）なら False、戻した・戻すものが無ければ True。"""
    state = _moved_back_state(issues, folder, m, mine)
    if state != "move" or folder is None:
        return state != "stuck"
    try:
        rename_noreplace(folder, posixpath.basename(m.target), issues, posixpath.basename(m.source))
    except FileExistsError:  # noqa: NDF401 ファイル: 確かめた後に旧いパスへファイルが現れたら、戻せない組として呼ぶ側へ返す
        return False
    return True


def _stuck_sources(root: Path, record: MigrateRecord) -> set[str]:
    """戻すときに旧いパスと新しいパスの両方にファイルがあって戻せない組の旧いパス。何も変えない。

    worktreeで移す前に戻す（i ノードの記録が無い）なら `issues/` を開かない。"""
    if not record.inodes:
        return set()
    stuck: set[str] = set()
    with _issues_dir(root) as issues:
        for name, group in _by_folder([m for m in record.moves if m.source in record.inodes]).items():
            with contextlib.ExitStack() as stack:  # 確かめたディレクトリから閉じる
                folder = _open_issue_dir(issues, stack, name, create=False)
                stuck |= {m.source for m in group if _moved_back_state(issues, folder, m, record.inodes[m.source]) == "stuck"}
    return stuck


def _rollback_preview(root: Path, record: MigrateRecord) -> dict[str, Any]:
    """`rolling_back` の記録での `--dry-run`。移す予定ではなく、戻す組（`noreplace_unsupported`）と戻せない組（`conflict`）を返す。"""
    stuck = _stuck_sources(root, record)
    rows = [
        {"path": m.source, "target": m.target, "reason": "conflict" if m.source in stuck else _NOREPLACE_UNSUPPORTED} for m in record.moves
    ]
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
    try:
        # worktreeで移す組が無ければ `issues/` を開かない（利用者が `issues/` ごと消していても完了できる）
        record = _prepare_moves(root, record, movable) if movable else record
        refused = _move_files(root, record, movable) if movable else []
    except OSError as exc:
        if not isinstance(exc, NoReplaceUnsupported) and exc.errno != errno.EXDEV:
            raise
        # ディレクトリを作る途中で止まったときも、作ったものと一時の名前を書いた記録から戻す
        record = _mark_stage(root, git, _load_record(root) or record, issues_decide.ROLLING_BACK)
        return _finish_rollback(root, git, record)
    if refused:
        _swap_index(git, [(m.target, m.source) for m, _ in refused])
    left += refused
    _save_record(root, _drop_pairs(record, {m.source for m, _ in left}, issues_decide.DONE))
    return [{"path": m.source, "target": m.target, "reason": reason} for m, reason in left]


def _drop_pairs(record: MigrateRecord, skipped: set[str], stage: str) -> MigrateRecord:
    """`skipped` の組を、移す組・i ノード・付け替えた組のすべてから外した記録（次の実行の `_record_fault` が読めるようにそろえる）。"""
    return dataclasses.replace(
        record,
        stage=stage,
        moves=tuple(m for m in record.moves if m.source not in skipped),
        inodes={k: v for k, v in record.inodes.items() if k not in skipped},
        indexed=tuple(p for p in record.indexed if p not in skipped),
    )


def _remove_created_dir(issues: worker_paths.WorkDir, name: str, made: tuple[int, int]) -> None:
    """この移行が作った `issues/` の直下の空のディレクトリを消す。名前が今は別のディレクトリ（作った後に利用者が置き換えた）か、
    空でなければ残す。

    名前で調べてから名前で消すと、間に置き換えられたディレクトリを消しうる。そこで、上書きしない名前の変更で一時の名前へ移し、
    移した先が作ったディレクトリだと確かめてから消す。違えば元の名前へ戻す。上書きしない名前の変更を使えないなど、消す対象を
    確かめられなければ消さずに残す。"""
    if _file_key(_stat_entry(issues, name)) != made:
        return
    hold = f"{_STAGING_PREFIX}{secrets.token_hex(8)}"
    try:
        rename_noreplace(issues, name, issues, hold)
    except OSError:  # noqa: NDF401 ファイル: 移せなければ消す対象を確かめられないので残す
        return
    if _file_key(_stat_entry(issues, hold)) == made:
        try:
            os.rmdir(hold, dir_fd=issues.fd)
            return
        except OSError as exc:
            if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST):
                raise
    try:
        rename_noreplace(issues, hold, issues, name)
    except OSError as exc:
        raise MigrateError(
            "precondition", f"{issue_docs.folder()}/{name} を確かめるために {issue_docs.folder()}/{hold} へ移したが、戻せない: {exc}"
        ) from None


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
