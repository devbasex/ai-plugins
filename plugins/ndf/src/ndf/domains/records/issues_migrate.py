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
import hashlib
import os
import posixpath
import secrets
import stat
import tempfile
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any, Optional


from ndf.adapters.git import FULL_SHA, REGULAR_MODES, Git, GitError, main_worktree_of, repo_roots
from ndf.contracts import result, worker_paths
from ndf.core import issue_docs, places
from ndf.domains.records import issues_decide, issues_refs, issues_untracked
from ndf.domains.records.issues_files import replace_verified
from ndf.domains.records.issues_migrate_plan import Approvals, Batch, RowRef, Target, migration_batch, resume_hold, row_ref
from ndf.domains.records.issues_decide import MigrateRecord, Move, MovedFile, UntrackedMove
from ndf.domains.records.issues_scan import TOOL, ScanError
from ndf.domains.records.issues_migrate_record import (
    MIGRATE_DIR,
    RECORD,
    STAGING_PREFIX as _STAGING_PREFIX,
    MigrateError,
    load_migrate_record as _load_record,
    make_dir as _make_dir,
    migrate_lock as _migrate_lock,
    BODY_SUFFIX,
    Parked,
    drop_park_dir,
    load_parked,
    open_park_dir,
    save_parked,
    save_migrate_record as _save_record,
)


_MIGRATE_MESSAGE = "Refactor: issues/ の文書を Issue ごとのディレクトリへ移す（名前の変更だけ）"
NOREPLACE_UNSUPPORTED = "noreplace_unsupported"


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
    return {
        (status, path, " ".join(before if status == "D" else after)) for status, path, before, after in issues_refs.raw_diff(git, old, new)
    }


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
        scratch = issues_refs.scratch_index(git, Path(td) / "index")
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


def _check_commit(git: Git, record: MigrateRecord, settings_rel: str) -> None:
    """記録のコミットが、記録の元の `HEAD` を親にした名前の変更だけのコミットと、その上の参照の書き換えだけのコミットか。

    書き換えは、1 つ目のコミットのツリーと移動の組から求め直した期待する書き換えと一致を見る（`check_migration_commits`）。
    違えば `MigrateError`（何も変えない）。"""
    pairs = [(m.source, m.target) for m in record.moves]
    renamed = record.renamed
    first_ok = renamed == record.head or (
        git.run("rev-parse", f"{renamed}^@").split() == [record.head] and _renames_only(_diff_entries(git, record.head, renamed), pairs)
    )
    migration = _migration_of(git, record)
    faults = (
        issues_refs.check_migration_commits(migration, record.commit, settings=record.settings, settings_rel=settings_rel)
        if first_ok and not record.legacy
        else []
    )
    if record.legacy and record.commit != renamed:
        faults = ["前のバージョンの NDF の記録のコミットが名前の変更だけのコミットでない"]
    if not first_ok or faults:
        raise MigrateError(
            "precondition",
            f"移行の記録のコミット {record.commit} が、記録の組の名前の変更と参照の書き換えだけのコミットでない"
            f"（{'; '.join(faults) or '名前の変更のコミットが違う'}）。記録を確かめて消してからもう一度実行する",
        )


def _migration_of(git: Git, record: MigrateRecord) -> issues_refs.Migration:
    """記録から、2 つ目のコミットの書き換えを求め直す元を組む（作った直後ともう一度の実行で同じ値）。"""
    return issues_refs.Migration(
        git,
        record.head,
        record.renamed,
        tuple((m.source, m.target) for m in record.moves),
        extra=tuple(MovedFile(*e) for e in record.extra),
        linked=tuple(record.linked),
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
    エントリは 1 回だけ読んだインデックスの写しで照らし、同じ写しへ書いて読んだときのままのときだけ置く（照らした後のステージを上書きしない）。
    """
    if not pairs:
        return set(), set()
    with issues_refs.index_snapshot(git) as snap:
        entries, unmerged = _index_entries(snap.git)
        if unmerged & {p for pair in pairs for p in pair}:
            raise MigrateError(
                "precondition", f"インデックスに未解決の競合がある。解消してからもう一度実行する: {', '.join(sorted(unmerged))}"
            )
        done, both, todo = _index_state(entries, pairs)
        if todo:
            zero = "0" * len(entries[todo[0][0]][1])
            info = b"".join(f"0 {zero}\t{a}\0".encode() for a, _ in todo)
            info += b"".join(f"{entries[a][0]} {entries[a][1]}\t{b}\0".encode() for a, b in todo)
            snap.apply(info, _publish_index)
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
    元が無い組（移し済み・利用者が消した）は前の記録の値を残す。前の実行が作る途中で止まった一時のディレクトリは先に片付ける
    （`_settle_staging`）。移す元の i ノードと、これから作る一時の名前は 1 回の保存で書く。"""
    inodes = dict(record.inodes)
    with _issues_dir(root) as issues:
        record = _settle_staging(issues, record)
        for m in moves:
            st = _stat_entry(issues, posixpath.basename(m.source))
            if st is not None and stat.S_ISREG(st.st_mode):
                inodes[m.source] = (st.st_dev, st.st_ino)
        names = [n for n in _by_folder(moves) if _stat_entry(issues, n) is None]
        staging = {n: f"{_STAGING_PREFIX}{secrets.token_hex(8)}" for n in names}
        record = dataclasses.replace(record, inodes=inodes, staging=staging)
        _save_record(root, record)
        return _make_issue_dirs(root, issues, record)


def _make_issue_dirs(root: Path, issues: worker_paths.WorkDir, record: MigrateRecord) -> MigrateRecord:
    """記録の `staging`（本来の名前 → 一時の名前。作る前に記録に書いてある）の Issue のディレクトリを作り、作れたものを
    （デバイス, i ノード）と一緒に `created` に書いた記録を返す。返す記録の `staging` は空で、呼ぶ側の次の保存で消える。

    名前で作ってから名前で調べると、間に利用者が置いたディレクトリを作ったものと取り違える。そこで、一時の名前で作り（グループと
    ほかの利用者に書き込みを許さない 0o755）、その（デバイス, i ノード）を記録に書いてから、上書きしない名前の変更で本来の名前へ移す。
    本来の名前が間に現れていれば、一時のディレクトリを消して記録から外す（利用者のものを作ったものとしない）。どこで止まっても、
    次の実行（続き・戻し）は `_settle_staging` で一時のディレクトリと記録をそろえる。"""
    if not record.staging:
        return record
    made: dict[str, tuple[int, int]] = {}
    for name, temp in record.staging.items():
        os.mkdir(temp, 0o755, dir_fd=issues.fd)
        key = _file_key(_stat_entry(issues, temp))
        if key is not None:
            made[name] = key
    record = dataclasses.replace(record, created={**record.created, **made})
    _save_record(root, record)
    for name, temp in record.staging.items():
        try:
            rename_noreplace(issues, temp, issues, name)
        except FileExistsError:
            # 間に現れた本来の名前は利用者のもの。作ったものとして記録せず、作った一時のディレクトリを消す
            _remove_created_dir(issues, temp, made.pop(name, None))
    return dataclasses.replace(record, created={**{k: v for k, v in record.created.items() if k not in record.staging}, **made}, staging={})


def _settle_staging(issues: worker_paths.WorkDir, record: MigrateRecord) -> MigrateRecord:
    """前の実行が Issue のディレクトリを作る途中で止まったときの、一時のディレクトリと記録をそろえた記録を返す（保存は呼ぶ側）。

    一時の名前に残ったディレクトリは、記録した（デバイス, i ノード）と同じときだけ消す（作ったと確かめられないものは残す）。
    `created` の項目は、本来の名前が今もその（デバイス, i ノード）のときだけ残す。一時のディレクトリを消した後や、本来の名前へ移す前に
    止まっていても、消えた i ノードの番号が利用者の新しいディレクトリに再び付いたときに、作ったものと取り違えないためである。"""
    if not record.staging:
        return record
    created = dict(record.created)
    for name, temp in record.staging.items():
        _remove_created_dir(issues, temp, created.get(name))
        if _file_key(_stat_entry(issues, name)) != created.get(name):
            created.pop(name, None)
    return dataclasses.replace(record, created=created, staging={})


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
    head, ref = head_and_ref(git)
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
    issues_refs.reflect_index(git, issues_refs.reverted(_rewrites(record)), _publish_index)
    _, both = _swap_index(git, [(m.target, m.source) for m in record.moves if m.source in record.indexed])
    if both:
        raise MigrateError(
            "precondition",
            "戻せない。インデックスで旧いパスと新しいパスの両方にエントリがある。片方を片付けてからもう一度実行する: "
            + ", ".join(sorted(b for _, b in both)),
        )
    _move_checked_out_branch(git, record, record.head, record.commit, "issues の移行を戻す")
    unmovable = {**record.unmovable, **{m.source: NOREPLACE_UNSUPPORTED for m in record.moves}}
    return MigrateRecord(
        record.head, record.commit, issues_decide.DONE, (), unmovable, root=record.root, ref=record.ref, renamed=record.commit
    )


def _moved_back_state(issues: worker_paths.WorkDir, folder: Optional[worker_paths.WorkDir], m: Move, mine: tuple[int, int]) -> str:
    """戻すときの 1 組の状態。`move`（戻す）・`stuck`（両方にある）・`skip`（移していない・利用者の別のファイル・戻し済み）。"""
    dst = _stat_entry(folder, posixpath.basename(m.target)) if folder is not None else None
    if _file_key(dst) != mine:
        return "skip"
    return "stuck" if _stat_entry(issues, posixpath.basename(m.source)) is not None else "move"


def _move_back(root: Path, record: MigrateRecord) -> list[str]:
    """移した組のファイルを旧いパスへ戻し、この移行が作った空のディレクトリを消して、戻せない組の旧いパスを返す。

    作る途中で止まって残った一時のディレクトリ（`staging`）も、作ったと確かめられれば消す。worktreeで移す前に戻す（i ノードも作ったディレクトリも
    一時の名前も記録に無い）なら、`issues/` を開かない（無くても戻せる）。"""
    if not record.inodes and not record.created and not record.staging:
        return []
    with _issues_dir(root) as issues:
        stuck: list[str] = []
        for name, group in _by_folder([m for m in record.moves if m.source in record.inodes]).items():
            with contextlib.ExitStack() as stack:  # 戻し終えたディレクトリから閉じる
                folder = _open_issue_dir(issues, stack, name, create=False)
                stuck += [m.source for m in group if not _move_back_one(issues, folder, m, record.inodes[m.source])]
        for name, made in _settle_staging(issues, record).created.items():
            _remove_created_dir(issues, name, made)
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
        {"path": m.source, "target": m.target, "reason": "conflict" if m.source in stuck else NOREPLACE_UNSUPPORTED} for m in record.moves
    ]
    return _migrate_report(root, [], rows, dry_run=True)


def apply_moves(
    root: Path,
    record: MigrateRecord,
    steps: Sequence[str],
    approvals: Optional["Approvals"] = None,
    *,
    skip: frozenset[str] = frozenset(),
    confirmed: Optional[frozenset[RowRef]] = None,
) -> list[dict[str, str]]:
    """記録の段階から、ブランチを進める・利用者のインデックスを付け替える・worktreeのファイルを移すを順に行い、段階ごとに記録を書く。

    ブランチは、記録の ref を今もチェックアウトしているときだけ、`HEAD` を通して進める（`_move_checked_out_branch`）。worktreeで移すのは、インデックスを実際に新しいパスへ付け替えた組だけである（利用者が旧いパスを
    追跡から外した組は、追跡していないファイルとして `awaiting_approval` で残す）。移し先が塞がって移せなかった組は、インデックスを
    旧いパスへ戻して `left` にする。移せなかったファイルを `{"path", "reason"}` で返す。上書きしない名前の変更を使えなくなったとき
    （別のファイルシステムを含む）は、段階 `rolling_back` を記録してから戻す。`skip` は今の承認を確かめられず手元へ反映しない
    書き換えのパス（設定）。追跡していない文書は、書く直前に `approvals.hold` で今の承認を確かめる（`confirmed` は呼び手が既に
    確かめて排他している行）。
    """
    git = Git(root)
    approvals = approvals if approvals is not None else Approvals()
    if "rollback" in steps:
        return _finish_rollback(root, git, record)
    if "branch" in steps:
        if not _move_checked_out_branch(git, record, record.commit, record.head, "issues の文書を Issue ごとのディレクトリへ移す"):
            raise MigrateError("precondition", f"ブランチ {record.ref} が元の HEAD {record.head} を指していない。何も変えずに止める")
        record = _mark_stage(root, git, record, issues_decide.BRANCHED)
    pairs = [(m.source, m.target) for m in record.moves if m.index]
    relink = issues_refs.relinker(_migration_of(git, record)) if record.rewritten else None
    kept: list[dict[str, str]] = [{"path": p, "reason": issues_refs.SETTINGS_UNAPPROVED} for p in sorted(skip & set(record.rewritten))]
    if "index" in steps:
        swapped, both = _swap_index(git, pairs)
        record = dataclasses.replace(record, indexed=tuple(sorted(a for a, _ in swapped)))
        kept += issues_refs.reflect_index(git, _rewrites(record, skip), _publish_index, relink)
        record = _mark_stage(root, git, record, issues_decide.INDEXED)
    else:
        entries, _ = _index_entries(git)
        swapped, both, _ = _index_state(entries, [p for p in pairs if p[0] in record.indexed])
    step = _Step(approvals, skip, confirmed, relink)
    left = _worktree_step(root, git, record, (swapped, both), step)
    shown = {row["path"] for row in left}
    return left + [row for row in kept if row["path"] not in shown]


def _rewrites(record: MigrateRecord, skip: frozenset[str] = frozenset()) -> dict[str, issues_refs.Rewrite]:
    return {p: issues_refs.Rewrite(*v) for p, v in record.rewritten.items() if p not in skip}


@dataclasses.dataclass(frozen=True)
class _Step:
    """worktree の段階に渡すもの。`skip` は手元へ反映しない書き換え、`confirmed` は呼び手が確かめて排他している承認の行。"""

    approvals: "Approvals"
    skip: frozenset[str]
    confirmed: Optional[frozenset[RowRef]]
    relink: Optional[issues_refs.Relink]


def _worktree_step(root: Path, git: Git, record: MigrateRecord, index: tuple[set[Pair], set[Pair]], step: _Step) -> list[dict[str, str]]:
    swapped, both = index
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
    kept = issues_refs.reflect_worktree(root, git, (record.renamed, record.commit), _rewrites(record, step.skip), step.relink)
    got = _move_untracked(root, git, record.untracked, step)
    moved, stayed = got.moved, got.left
    done = _drop_pairs(record, {m.source for m, _ in left}, issues_decide.DONE)
    if got.pending:
        # 移せなかった組に依存する書き換えを戻せずに止めた。段階を `branched` のまま残し、次の実行で同じ組を続ける
        done = dataclasses.replace(done, stage=issues_decide.BRANCHED, untracked=(*moved, *got.pending))
    else:
        done = dataclasses.replace(done, untracked=tuple(moved))
    done = dataclasses.replace(done, history=_history_after(git, done, moved))
    _save_record(root, done)
    return [{"path": m.source, "target": m.target, "reason": reason} for m, reason in left] + kept + stayed


def _move_untracked(root: Path, git: Git, moves: Sequence[UntrackedMove], step: _Step) -> issues_untracked.Outcome:
    """追跡していない文書を、書く直前に今の承認を確かめてから移し、移し終えた行を記録する。

    承認は、行の拒否の記録と排他した中で読み直す（`approvals.hold`。呼び手が既に排他していれば `confirmed`）。承認が取り消された・
    拒否された組は動かさずに `awaiting_approval` で残し、前の実行がインデックスだけを付け替えていれば元のパスへ戻す。前の承認で
    両方の版を移し終えた組は、承認が後で取り消されても片方の版だけを戻さず、移し終えた組として扱う。"""
    if not moves:
        return issues_untracked.Outcome([], [], [])
    recover_parked(root)  # 前の実行が一時の名前へ移した後に止まっていれば、元へ戻してから照らし直す
    refs = [m.approval for m in moves if m.approval is not None]
    holding = contextlib.nullcontext(step.confirmed) if step.confirmed is not None else step.approvals.hold(root, refs)
    with holding as ok:
        allowed = [m for m in moves if m.approval is not None and m.approval in ok]
        denied = [m for m in moves if m.approval is None or m.approval not in ok]
        settled = issues_untracked.settle_denied(root, git, denied, _publish_index)
        denied = [m for m in denied if m not in settled]
        got = issues_untracked.move_approved(
            root,
            git,
            allowed,
            publish=_publish_index,
            move_file=lambda a, b, sha: _move_untracked_file(root, a, b, sha),
            move_back=lambda a, b, sha, body: _move_untracked_back(root, a, b, sha, body),
            held=denied,
        )
        step.approvals.consume(root, [m.approval for m in got.moved if m.approval is not None])
    rows = [{"path": m.source, "target": m.target, "reason": "awaiting_approval"} for m in denied]
    return issues_untracked.Outcome([*settled, *got.moved], got.left + rows, got.pending)


def _history_after(git: Git, record: MigrateRecord, moved: Sequence[UntrackedMove]) -> tuple[tuple[str, str, str], ...]:
    """移し終えたファイルの履歴に、この移行で移したもの（移し先の移し終えたときの中身の SHA-256）を足す。"""
    blobs = git.blobs(*(f"{record.commit}:{m.target}" for m in record.moves)) if record.moves else []
    head = [(m.source, m.target, hashlib.sha256(b).hexdigest()) for m, b in zip(record.moves, blobs) if b is not None]
    return issues_decide.merged_history(record.history, [*head, *((u.source, u.target, str(u.digest)) for u in moved)])


def _approved_leaf(wd: worker_paths.WorkDir, name: str, expected: Optional[str]) -> Optional[tuple[int, int]]:
    """ディレクトリの記述子の中の `name` が、リンクでない通常のファイルで中身の SHA-256 が `expected` のときの（デバイス, i ノード）。
    無い・違う・リンクなら None。"""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=wd.fd)
    except OSError:  # noqa: NDF401 ファイル: 無い・リンクの名前は承認した版でないとして呼び手が残す
        return None
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or hashlib.sha256(f.read()).hexdigest() != expected:
            return None
        return st.st_dev, st.st_ino


def _move_verified(
    root: Path,
    issues: worker_paths.WorkDir,
    src: _Dir,
    name: str,
    dst: _Dir,
    new: str,
    expected: Optional[str],
    body: Optional[bytes] = None,
) -> Optional[str]:
    """`src` の `name` が承認した版（SHA-256 が `expected`）のときだけ、`dst` の `new` へ上書きしない名前の変更で移す。移せば None。
    `body` があれば、`name` のファイルの代わりに `body` を本文とするファイル（モードは `name` のまま）を `new` に置き、`name` のファイルは消す。

    動かす前に、記述子から開いた `name` が承認した版かを照らし、違えば動かさずに `rewrite_changed` を返す。名前で照らしてから名前で
    移すと、間に差し替えられたファイルを移しうる。そこで、移行だけが使う退避先（`open_park_dir`）のこの呼び出しだけが使う名前へ
    移してから、そのファイルが照らしたファイル（同じ（デバイス, i ノード）と中身）かを照らし、合えば `new` へ移す。照らして違えば
    `rewrite_changed`、`new` が塞がっていれば `conflict` で、どちらも退避先から `name` へ戻す（`body` があるときも、退避したファイルを
    そのまま戻すので、`name` の本文は変わらない）。戻す先が塞がって戻せなければ、実際に残したパスを添えた `MigrateError` で止まる。

    退避先へ移す前に、退避先の名前・元のパス・置き換え先（`body` があるときの `new` と `body` の SHA-256）を退避の記録に書く。
    退避先には移行のほかに誰も名前を作れないので、退避先の名前にあるファイルは、元の名前から移したファイルである。途中で止まった
    ときは、次の実行が、置き換え先に `body` が置かれていれば退避したファイルを消し、そうでなければ元へ戻す（`recover_parked`）。
    記録はこの呼び出しの始めに 1 回だけ読み、移行のロックの中で書くのはこの呼び出しだけなので、外すときは読み直さずに書く。"""
    mine = _approved_leaf(src.wd, name, expected)
    if mine is None:
        return issues_untracked.REWRITE_CHANGED
    temp = f".ndf-migrate-park-{secrets.token_hex(8)}"
    swap = (dst.name, new, hashlib.sha256(body).hexdigest()) if body is not None else ("", "", "")
    try:
        with open_park_dir(issues, create=True) as park:
            assert park is not None
            rows = load_parked(root)
            save_parked(root, [*rows, (temp, src.name, name, *swap)])
            try:
                rename_noreplace(src.wd, name, park, temp)
            except OSError as exc:
                save_parked(root, rows)
                if isinstance(exc, FileExistsError):
                    raise MigrateError("precondition", f"一時の名前 {park.path / temp} が既にある。もう一度実行する") from None
                if isinstance(exc, FileNotFoundError):
                    return issues_untracked.REWRITE_CHANGED  # 照らした後に元が消えた組は、承認した版でないとして残す
                raise
            reason = None if _approved_leaf(park, temp, expected) == mine else issues_untracked.REWRITE_CHANGED
            if reason is None:
                try:
                    if body is None:
                        rename_noreplace(park, temp, dst.wd, new)
                    else:
                        _put_body(park, temp, body, dst.wd, new)
                except FileExistsError:  # noqa: NDF401 ファイル: 照らした後に移し先が現れたら、移さずに元へ戻して衝突として返す
                    reason = "conflict"
                except OSError:
                    _unpark(park, temp, src.wd, name)  # 移し先へ移せない（別のファイルシステムなど）ときも、元へ戻してから返す
                    save_parked(root, rows)
                    raise
            if reason is not None:
                _unpark(park, temp, src.wd, name)
            elif body is not None:
                _drop_file(temp, dir_fd=park.fd)  # 置き換え先に置き終えたので、退避した元の版は要らない
        save_parked(root, rows)
    finally:
        drop_park_dir(issues)
    return reason


def _put_body(park: worker_paths.WorkDir, temp: str, body: bytes, dst: worker_paths.WorkDir, new: str) -> None:
    """退避先の `temp` と同じモードで `body` を本文とするファイルを退避先に作り、`dst` の `new` へ上書きしない名前の変更で移す。
    移し先が塞がっていれば `FileExistsError`（作ったファイルは消す）。"""
    side = temp + BODY_SUFFIX
    _drop_file(side, dir_fd=park.fd)  # 前の実行が途中で残した同じ名前のファイルは、退避先にしか無いこの移行のファイル
    mode = stat.S_IMODE(os.stat(temp, dir_fd=park.fd, follow_symlinks=False).st_mode)
    fd = os.open(side, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=park.fd)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(body)
            out.flush()
            os.fchmod(out.fileno(), mode)
            os.fsync(out.fileno())
        rename_noreplace(park, side, dst, new)
    finally:
        _drop_file(side, dir_fd=park.fd)


@dataclasses.dataclass(frozen=True)
class _Dir:
    """開いたディレクトリと、退避の記録に書く名前（`issues/` なら空、Issue のディレクトリならその名前）。"""

    wd: worker_paths.WorkDir
    name: str


def _unpark(dst: worker_paths.WorkDir, temp: str, src: worker_paths.WorkDir, name: str) -> None:
    """一時の名前 `temp` のファイルを元の `name` へ戻す。元のパスが塞がって戻せなければ、残したパスを添えて `MigrateError` で止まる
    （退避の記録は残し、片付けた後の次の実行がもう一度戻す）。"""
    try:
        rename_noreplace(dst, temp, src, name)
    except FileExistsError:
        raise MigrateError(
            "precondition",
            f"{name} を照らすために一時の名前 {dst.path / temp} へ移した後、元のパス {src.path / name} に別のファイルが現れて戻せない。"
            "どちらを残すかを確かめ、元のパスを空けてからもう一度実行する",
        ) from None


def recover_parked(root: Path) -> None:
    """前の実行が退避先へ移した後に止まったファイルを、元の名前へ戻す（`_move_verified` の途中から続ける）。

    退避先（`open_park_dir`）には移行のほかに誰も名前を作れないので、記録の退避先の名前にあるファイルは、元の名前から移したファイル
    である。置き換え先のある記録で、置き換え先に置き換える本文（記録の SHA-256 の通常のファイル）が既にあれば、置き換えは済んで
    いるので、退避したファイルを消す。そうでなければ元の名前へ戻す（置き換え先へ本文を移す前に止まった文書は、元のパスの版のまま
    残る）。退避先の名前が無い記録は、名前を変える前に止まったか、移し終えた・戻し終えたものとして外す。戻す先のディレクトリが
    無い・元の名前が塞がっている間は、ファイルにも記録にも触れず、退避先と戻す先を添えた `MigrateError` で止まる。記録の名前は、
    読むときに移行の対象と同じパスの規則に限る（`load_parked`）。戻した後は、移す処理が今の状態を照らし直して続ける。"""
    rows = load_parked(root)
    if not rows:
        return
    with _issues_dir(root) as issues:
        try:
            with open_park_dir(issues, create=False) as park:
                for at, row in enumerate(rows):
                    if park is not None:
                        _recover_one(issues, park, row)
                    save_parked(root, rows[at + 1 :])
        finally:
            drop_park_dir(issues)


def _recover_one(issues: worker_paths.WorkDir, park: worker_paths.WorkDir, row: Parked) -> None:
    """退避の記録の 1 行を片付ける（`recover_parked`）。"""
    temp, origin_dir, name, swap_dir, swap_name, swap_sha = row
    _drop_file(temp + BODY_SUFFIX, dir_fd=park.fd)  # 置き換え先へ移す前に止まった本文は、退避先にしか無いこの移行のファイル
    if _stat_entry(park, temp) is None:
        return
    with contextlib.ExitStack() as stack:
        if swap_name:
            there = issues if not swap_dir else _open_issue_dir(issues, stack, swap_dir, create=False)
            if there is not None and _approved_leaf(there, swap_name, swap_sha) is not None:
                _drop_file(temp, dir_fd=park.fd)
                return
        back = issues if not origin_dir else _open_issue_dir(issues, stack, origin_dir, create=False)
        if back is None:
            raise MigrateError(
                "precondition",
                f"一時の名前 {park.path / temp} の文書を {issues.path / origin_dir / name} へ戻せない（戻す先のディレクトリが無い）。"
                "ディレクトリを作ってからもう一度実行する",
            )
        _unpark(park, temp, back, name)


def _move_untracked_file(root: Path, source: str, target: str, expected: Optional[str]) -> Optional[str]:
    """追跡していない文書 1 つを、承認した版（SHA-256 が `expected`）のときだけ、worktreeで上書きしない名前の変更で Issue の
    ディレクトリへ移す（`_move_verified`）。移せなかった理由か None。"""
    name, new = posixpath.basename(source), posixpath.basename(target)
    try:
        with _issues_dir(root) as issues, contextlib.ExitStack() as stack:
            folder = _open_issue_dir(issues, stack, _folder(target), create=True)
            assert folder is not None
            if _stat_entry(folder, new) is not None:
                return "conflict"
            return _move_verified(root, issues, _Dir(issues, ""), name, _Dir(folder, _folder(target)), new, expected)
    except NoReplaceUnsupported:
        return NOREPLACE_UNSUPPORTED
    except OSError as exc:
        if exc.errno == errno.EXDEV:
            return NOREPLACE_UNSUPPORTED
        raise


def _move_untracked_back(root: Path, source: str, target: str, expected: Optional[str], body: Optional[bytes]) -> bool:
    """移した追跡していない文書を、移し先が `expected`（SHA-256）の版のときだけ、上書きしない名前の変更で旧いパスへ戻す
    （`_move_verified`）。戻せば真。`body` があれば、移し先の版の代わりに `body`（リンクを直す前の本文）を旧いパスに置く。

    移し先で利用者が差し替えた・編集したファイルは戻さない。旧いパスが塞がっていれば偽で、移し先の版はそのまま残す（リンクを
    直し終えた版は、新しいパスを基準にした本文のまま残る）。"""
    try:
        with _issues_dir(root) as issues, contextlib.ExitStack() as stack:
            folder = _open_issue_dir(issues, stack, _folder(target), create=False)
            if folder is None or _stat_entry(issues, posixpath.basename(source)) is not None:
                return False
            back = _move_verified(
                root,
                issues,
                _Dir(folder, _folder(target)),
                posixpath.basename(target),
                _Dir(issues, ""),
                posixpath.basename(source),
                expected,
                body,
            )
            return back is None
    except NoReplaceUnsupported:  # noqa: NDF401 ファイル: 戻せない組は移した先に残し、呼び手が続ける組にする
        return False
    except OSError as exc:
        if exc.errno == errno.EXDEV:  # 戻せない組は、移した先に残して続ける組にする
            return False
        raise


def _drop_pairs(record: MigrateRecord, skipped: set[str], stage: str) -> MigrateRecord:
    """`skipped` の組を、移す組・i ノード・付け替えた組のすべてから外した記録（次の実行の `_record_fault` が読めるようにそろえる）。"""
    return dataclasses.replace(
        record,
        stage=stage,
        moves=tuple(m for m in record.moves if m.source not in skipped),
        inodes={k: v for k, v in record.inodes.items() if k not in skipped},
        indexed=tuple(p for p in record.indexed if p not in skipped),
    )


def _remove_created_dir(issues: worker_paths.WorkDir, name: str, made: Optional[tuple[int, int]]) -> None:
    """この移行が作った `issues/` の直下の空のディレクトリ `name` を消す。今の（デバイス, i ノード）が記録の `made` と違う
    （作った後に利用者が置き換えた・作ったと確かめられない）か、空でなければ残す。

    消すのは `rmdir` だけで、名前を変えて退避しない。`rmdir` は空のディレクトリしか消さないので、利用者がファイルを足した
    ディレクトリは中身ごと残り、移されもしない。上書きしない名前の変更を使えなくなった戻しでも、作った空のディレクトリを片付けられる。"""
    if made is None or _file_key(_stat_entry(issues, name)) != made:
        return
    try:
        os.rmdir(name, dir_fd=issues.fd)
    except OSError as exc:
        if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST, errno.ENOENT, errno.ENOTDIR):
            raise


def _finish_rollback(root: Path, git: Git, record: MigrateRecord) -> list[dict[str, str]]:
    done = _roll_back(root, git, record)
    _save_record(root, done)
    return [{"path": m.source, "target": m.target, "reason": NOREPLACE_UNSUPPORTED} for m in record.moves]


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


def _as_move(u: UntrackedMove) -> Move:
    return Move(u.source, u.target, index=u.index_before is not None, worktree=u.before is not None)


def _resume_report(root: Path, record: MigrateRecord, left: Sequence[dict[str, str]]) -> dict[str, Any]:
    skipped = {row["path"] for row in left}
    moved = [m for m in (*record.moves, *map(_as_move, record.untracked)) if m.source not in skipped]
    return _migrate_report(root, moved, left)


def head_and_ref(git: Git) -> tuple[str, str]:
    """今の `HEAD` のコミットと、チェックアウトしている ref（detached HEAD なら `HEAD`）を git の 1 回の起動で読む。"""
    lines = git.run("rev-parse", "HEAD", "--symbolic-full-name", "HEAD").split()
    if len(lines) != 2 or not FULL_SHA.match(lines[0]):
        raise MigrateError("precondition", f"HEAD のコミットと ref を読めない: {lines!r}")
    return lines[0], lines[1]


def _untracked_only(record: MigrateRecord) -> bool:
    """追跡していない文書だけを先に移す段階の記録か（コミットを作らない。続けてコミットの段階へ進む）。

    段階が `done` でも、移した文書（`untracked`）が残っていれば、それを指す参照を直すコミットをまだ作り終えていない。コミットを
    作り終えた記録と、作る書き換えが無かった記録は `untracked` を空にして保存する（`_finish_carry`）。"""
    return not record.moves and record.commit == record.head and bool(record.untracked or record.carried)


def _finish_carry(root: Path, record: Optional[MigrateRecord]) -> None:
    """先に移した文書を参照を直す段階へ引き渡し終えた記録を保存する（`untracked` と `carried` を空にし、次の実行で引き渡し直さない）。"""
    if record is not None and _untracked_only(record):
        _save_record(root, dataclasses.replace(record, stage=issues_decide.DONE, untracked=(), carried=()))


def _check_checkout(git: Git, run: "_Run") -> None:
    """走査した `HEAD` とブランチを今もチェックアウトしているか。違えば最初の書き込みの前に `MigrateError` で止まる。"""
    head, ref = head_and_ref(git)
    if (head, ref) != (run.head, run.ref):
        raise MigrateError(
            "precondition",
            f"走査の後にチェックアウトが変わった（走査したブランチ {run.ref}・{run.head}、今のブランチ {ref}・{head}）。"
            "何も変えずに止める。移すブランチをチェックアウトしてからもう一度実行する",
        )


@dataclasses.dataclass(frozen=True)
class _Run:
    """1 回の移行の作業場所と、その `HEAD`・チェックアウトしている ref・メインディレクトリか・人の承認。"""

    root: Path
    head: str
    ref: str
    in_main: bool
    approvals: Approvals


def _stop_on_moved_branch(root: Path, record: MigrateRecord, head: str, ref: str) -> MigrateError:
    return MigrateError(
        "precondition",
        f"ブランチが移行の記録のどのコミットも指していないか、記録と別のブランチをチェックアウトしている（記録のブランチ {record.ref}・"
        f"元の HEAD {record.head}・作ったコミット {record.commit}、今のブランチ {ref}・{head}）。"
        f"ブランチを戻すか、記録（{root / places.relpath('ndf-tmp') / MIGRATE_DIR / RECORD}）を確かめて消してからもう一度実行する",
    )


def _run_migrate(
    root: Path, *, in_main: bool, dry_run: bool, with_settings: bool = False, approvals: Approvals = Approvals()
) -> dict[str, Any]:
    git = Git(root)
    head, ref = head_and_ref(git)
    record = _load_record(root)
    steps = issues_decide.migrate_resume(head, ref, record)
    if steps == ("moved_branch",):
        assert record is not None
        raise _stop_on_moved_branch(root, record, head, ref)
    carried: tuple[UntrackedMove, ...] = ()
    resumed_left: list[dict[str, Any]] = []
    if record is not None and not steps and _untracked_only(record) and ref == record.ref:
        # 先に移した文書の参照を直すコミットを保存する前に止まっていた。移し終えた文書をコミットの段階へ引き渡す
        carried = (*record.carried, *record.untracked)
    if record is not None and steps and steps[0] != "build":
        _check_commit(git, record, issues_refs.settings_rel_of(root))
        if dry_run:
            if steps == ("rollback",):
                return _rollback_preview(root, record)
            return _migrate_report(root, [*record.moves, *map(_as_move, record.untracked)], [], dry_run=True)
        with resume_hold(root, git, record, approvals) as (skip, confirmed):
            resumed_left = apply_moves(root, record, steps, approvals, skip=skip, confirmed=confirmed)
        if not _untracked_only(record):
            return _resume_report(root, record, resumed_left)
        # 追跡していない文書を先に移す段階で止まっていた。移し終えた文書を指す参照を直すコミットの段階へ続ける
        record = _load_record(root)
        if record is not None and record.stage != issues_decide.DONE:
            return _migrate_report(root, [], resumed_left)  # 移せなかった組に依存する書き換えが残った。次の実行で続ける
        carried = (*record.carried, *record.untracked) if record is not None else ()
    run = _Run(root, head, ref, in_main, approvals)
    with contextlib.ExitStack() as stack:
        target = Target(root, head, in_main, with_settings)
        batch, left, found = migration_batch(target, record, approvals, None if dry_run else stack)
        left = [*resumed_left, *left]
        # 引き渡すのは、今も移し終えたままの組だけ（中断の間に移し元を作り直した・移し先を消した・編集した・移し先に別の文書を
        # 作った組のリンクを書き換えない）。走査の結果で確かめ、git を起動し直さない
        present = found.occupied | {f.path for f in found.files}
        carried = tuple(issues_untracked.still_moved(root, carried, found.staged, present))
        if found.unmerged and (batch.ready or batch.untracked):
            raise MigrateError(
                "precondition", f"インデックスに未解決の競合がある。解消してからもう一度実行する: {', '.join(sorted(found.unmerged))}"
            )
        acting = batch.ready or batch.untracked or batch.extra or carried or batch.settings.commit or batch.settings.write
        if dry_run or not acting:
            return _migrate_report(root, [*map(_as_move, carried), *batch.ready, *map(_as_move, batch.untracked)], left, dry_run=dry_run)
        _check_checkout(git, run)  # 走査の間にブランチを切り替えていれば、切り替えた先の文書とインデックスを動かさない
        if batch.settings.write is not None:
            left += issues_refs.write_settings(root, git, batch.settings, _publish_index)
        moved, left = _build_and_apply(run, batch, left, carried)
        return _migrate_report(root, moved, left)


def _move_untracked_first(
    run: _Run, batch: Batch, left: list[dict[str, Any]], carried: Sequence[UntrackedMove]
) -> Optional[tuple[list[UntrackedMove], tuple[tuple[str, str, str], ...]]]:
    """承認済みの追跡していない文書を、コミットを作る前に移す（記録の段階は `branched`、コミットは元の `HEAD` のまま）。
    （移し終えた組, 移し終えた後の履歴）を返し、移せなかった行を `left` へ足す。承認は呼び手が排他して確かめ済みである。
    移せなかった組に依存する書き換えが残り、次の実行で続けるときは None（参照を直すコミットを作らない）。

    前の実行が先に移した文書（`carried`）は、新しい組を移し始める前の記録の `carried` に書く（新しい組の途中で止まっても、次の
    実行が引き渡せるように）。移す処理と承認の確かめには渡さない（前の承認で移し直さない）。"""
    first = MigrateRecord(
        run.head,
        run.head,
        issues_decide.BRANCHED,
        (),
        batch.unmovable,
        root=str(run.root),
        ref=run.ref,
        renamed=run.head,
        untracked=batch.untracked,
        history=batch.history,
        carried=tuple(carried),
    )
    _save_record(run.root, first)
    confirmed = frozenset(u.approval for u in batch.untracked if u.approval is not None)
    left += apply_moves(run.root, first, ("worktree",), run.approvals, confirmed=confirmed)
    done = _load_record(run.root)
    if done is None:
        return list(carried), batch.history
    if done.stage != issues_decide.DONE:
        return None
    return [*done.carried, *done.untracked], done.history


def _build_and_apply(
    run: _Run, batch: Batch, left: list[dict[str, Any]], carried: Sequence[UntrackedMove]
) -> tuple[list[Move], list[dict[str, Any]]]:
    """追跡していない文書を先に移し、その後に名前の変更と参照の書き換えのコミットを作って記録し、ブランチ・インデックス・worktree へ当てる。
    （移した組, 残した行）を返す。

    追跡していない文書を先に移すのは、実際に移し終えた文書（とその中身の SHA-256）を見てから、それを指す用語集の参照と相対リンクを
    コミットへ載せるためである（移せなかった文書を指す参照をコミットに残さない）。`carried` は前の実行が先に移し終えた文書。
    メインディレクトリではコミットを作らず、追跡していない文書だけを移す。"""
    git, root, head, ready = Git(run.root), run.root, run.head, batch.ready
    if any(m.worktree for m in ready) and not _noreplace_usable(root, ready):
        unmovable = {**batch.unmovable, **{m.source: NOREPLACE_UNSUPPORTED for m in ready}}
        # 先に移した文書（`carried`）は残し、次の実行で参照を直すコミットの段階へ引き渡す
        stopped = MigrateRecord(
            head,
            head,
            issues_decide.DONE,
            (),
            unmovable,
            root=str(root),
            ref=run.ref,
            renamed=head,
            history=batch.history,
            carried=tuple(carried),
        )
        _save_record(root, stopped)
        return [], [*left, *({"path": m.source, "target": m.target, "reason": NOREPLACE_UNSUPPORTED} for m in (*ready, *batch.untracked))]
    first = _move_untracked_first(run, batch, left, carried) if batch.untracked else (list(carried), batch.history)
    if first is None:
        return [], left
    moved, history = first  # 前の実行が先に移した文書を含む
    extra = batch.extra + tuple(MovedFile(u.source, u.target, str(u.digest)) for u in moved)
    linked = tuple((u.source, u.target) for u in moved)
    pairs = [(m.source, m.target) for m in ready]
    renamed, commit, rewrites = head, head, {}
    if not run.in_main:
        renamed = commit_moves(git, head, pairs) if pairs else head
        migration = issues_refs.Migration(git, head, renamed, tuple(pairs), extra=extra, linked=linked)
        commit, rewrites = issues_refs.commit_rewrites(
            migration, settings=batch.settings.commit, settings_rel=issues_refs.settings_rel_of(root)
        )
    if commit == head:
        _finish_carry(root, _load_record(root))  # 直す参照が無かった。移した文書を次の実行で引き渡し直さない
        return list(map(_as_move, moved)), left
    built = MigrateRecord(
        head,
        commit,
        issues_decide.BUILT,
        tuple(ready),
        batch.unmovable,
        root=str(root),
        ref=run.ref,
        renamed=renamed,
        rewritten={p: (rw.mode, rw.old, rw.new) for p, rw in rewrites.items()},
        settings=batch.settings.commit,
        extra=tuple((e.source, e.target, e.sha256) for e in extra),
        linked=linked,
        history=history,
    )
    _save_record(root, built)
    left += apply_moves(root, built, ("branch", "index", "worktree"), run.approvals)
    skipped = {row["path"] for row in left}
    return [*map(_as_move, moved), *(m for m in ready if m.source not in skipped)], left


def _write_source(root: Path, approvals: Approvals, got: dict[str, Any]) -> dict[str, Any]:
    """移し終えた後に、承認のある追跡していない用語集の SSOT を直し、その残した行を結果から除く。

    移行の記録の履歴（実際に移し終えた組）から求めるので、移せなかった文書を指す参照は書き換えず、途中で止まってももう一度実行すれば続く。
    書く直前に、その行の拒否の記録と排他して今の承認を確かめ直し（`approvals.hold`）、確かめた中身のファイルのままのときだけ置き換える。"""
    record = _load_record(root)
    rows = approvals.rows
    if rows is None or record is None or record.stage != issues_decide.DONE or got["status"] != "ok":
        return got
    git = Git(root)
    found = issues_untracked.approved_source(root, git, head_and_ref(git)[0], record.history, lambda: rows(root))
    ref = row_ref(found[3]) if found is not None else None
    if found is None or ref is None:
        return got
    path, before, after, _ = found
    with approvals.hold(root, [ref]) as ok:
        if ref not in ok or not replace_verified(root, path, before, after):
            return got
        approvals.consume(root, [ref])
    items = [i for i in got["items"] if not (i["category"] == "left" and i["path"] == path)]
    count = sum(i["category"] == "moved" for i in items)
    return result.result(TOOL, "ok", f"移した: {count} 件、残した: {len(items) - count} 件、直した用語集: {path}", items=items)


def migrate(root: Path, *, dry_run: bool = False, with_settings: bool = False, approvals: Approvals = Approvals()) -> dict[str, Any]:
    """作業場所の旧い形のファイルを Issue ごとのディレクトリへ移し、移した文書を指す参照を直す。`dry_run` は何も書かない。

    `HEAD` にあるファイルは名前の変更だけのコミットで、承認済みの一覧にある追跡していないファイルとステージした追加は、バージョンごとに
    承認の値と照らしてから名前の変更で移す。参照（用語集の `pending_source`・相対リンク）は 2 つ目のコミットで直し、利用者の
    インデックスと worktree にも反映する。`with_settings` は設定の対象パスの書き換えを試みる指示で、書いてよいかは `approvals` で
    書く直前に決める（`issues_refs.settings_plan`）。前の移行の後に参照の書き換えだけが残っていれば、移行の記録の組と SHA-256 で同じ
    文書と確かめた参照だけを直す。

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
            return _run_migrate(root, in_main=in_main, dry_run=True, with_settings=with_settings, approvals=approvals)
        with _migrate_lock(root):
            got = _run_migrate(root, in_main=in_main, dry_run=False, with_settings=with_settings, approvals=approvals)
            return _write_source(root, approvals, got)
    except ScanError as exc:
        return result.stopped(TOOL, exc.kind, exc.detail)
    except GitError as exc:
        return result.stopped(TOOL, "precondition", f"git の操作に失敗した: {exc}")
    except OSError as exc:
        return result.stopped(TOOL, "interrupted", f"移行の途中で止まった。もう一度実行すると続きから行う: {exc}")
