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
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, Optional


from ndf.adapters.git import FULL_SHA, REGULAR_MODES, Git, GitError, main_worktree_of, repo_roots
from ndf.contracts import result, worker_paths
from ndf.core import issue_docs, places
from ndf.domains.records import glossary, issues_decide, issues_refs, issues_untracked
from ndf.domains.records.issues_decide import MigrateRecord, Move, MovedFile, UntrackedMove
from ndf.domains.records.issues_scan import TOOL, ScanError, scan
from ndf.domains.records.issues_migrate_record import (
    MIGRATE_DIR,
    RECORD,
    STAGING_PREFIX as _STAGING_PREFIX,
    MigrateError,
    load_migrate_record as _load_record,
    make_dir as _make_dir,
    migrate_lock as _migrate_lock,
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
        if first_ok
        else []
    )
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
# 設定の書き換えの承認を確かめる関数（作業場所, `HEAD` のバージョンの設定の SHA-256 → 今の承認があるか）
SettingsApproval = Callable[[Path, str], bool]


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
    index = issues_refs.user_index(git)
    before = index.read_bytes()
    entries, unmerged = _index_entries(git)
    if unmerged & {p for pair in pairs for p in pair}:
        raise MigrateError("precondition", f"インデックスに未解決の競合がある。解消してからもう一度実行する: {', '.join(sorted(unmerged))}")
    done, both, todo = _index_state(entries, pairs)
    if todo:
        zero = "0" * len(entries[todo[0][0]][1])
        info = b"".join(f"0 {zero}\t{a}\0".encode() for a, _ in todo)
        info += b"".join(f"{entries[a][0]} {entries[a][1]}\t{b}\0".encode() for a, b in todo)
        issues_refs.update_user_index(git, info, _publish_index, before)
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
    kept: list[dict[str, str]] = []
    if "index" in steps:
        swapped, both = _swap_index(git, pairs)
        record = dataclasses.replace(record, indexed=tuple(sorted(a for a, _ in swapped)))
        kept = issues_refs.reflect_index(git, _rewrites(record), _publish_index)
        record = _mark_stage(root, git, record, issues_decide.INDEXED)
    else:
        entries, _ = _index_entries(git)
        swapped, both, _ = _index_state(entries, [p for p in pairs if p[0] in record.indexed])
    left = _worktree_step(root, git, record, swapped, both)
    shown = {row["path"] for row in left}
    return left + [row for row in kept if row["path"] not in shown]


def _rewrites(record: MigrateRecord) -> dict[str, issues_refs.Rewrite]:
    return {p: issues_refs.Rewrite(*v) for p, v in record.rewritten.items()}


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
    kept = issues_refs.reflect_worktree(root, git, (record.renamed, record.commit), _rewrites(record))
    moved, stayed = issues_untracked.move_approved(
        root,
        git,
        record.untracked,
        publish=_publish_index,
        move_file=lambda a, b: _move_untracked_file(root, a, b),
        write_over=issues_refs.write_over,
    )
    done = _drop_pairs(record, {m.source for m, _ in left}, issues_decide.DONE)
    done = dataclasses.replace(done, untracked=tuple(moved), history=_history_after(git, done, moved))
    _save_record(root, done)
    return [{"path": m.source, "target": m.target, "reason": reason} for m, reason in left] + kept + stayed


def _history_after(git: Git, record: MigrateRecord, moved: Sequence[UntrackedMove]) -> tuple[tuple[str, str, str], ...]:
    """移し終えたファイルの履歴に、この移行で移したもの（移し先の移し終えたときの中身の SHA-256）を足す。"""
    blobs = git.blobs(*(f"{record.commit}:{m.target}" for m in record.moves)) if record.moves else []
    head = [(m.source, m.target, hashlib.sha256(b).hexdigest()) for m, b in zip(record.moves, blobs) if b is not None]
    return issues_decide.merged_history(record.history, [*head, *((u.source, u.target, str(u.digest)) for u in moved)])


def _move_untracked_file(root: Path, source: str, target: str) -> Optional[str]:
    """追跡していない文書 1 つを、worktreeで上書きしない名前の変更で Issue のディレクトリへ移す。移せなかった理由か None。"""
    m = Move(source, target, index=False, worktree=True)
    try:
        with _issues_dir(root) as issues, contextlib.ExitStack() as stack:
            folder = _open_issue_dir(issues, stack, _folder(target), create=True)
            assert folder is not None
            return _move_one(issues, folder, m, None)
    except NoReplaceUnsupported:
        return NOREPLACE_UNSUPPORTED
    except OSError as exc:
        if exc.errno == errno.EXDEV:
            return NOREPLACE_UNSUPPORTED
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


# 承認済みの一覧の行を返す関数（作業場所 → 操作 `migrate` の今の承認がある一覧ごとの行。承認の順）
ApprovedRows = Callable[[Path], Sequence[Sequence[Mapping[str, Any]]]]


@dataclasses.dataclass(frozen=True)
class Approvals:
    """`migrate` が書く直前に確かめる人の承認。`settings` は設定の書き換え（操作 `settings`）の今の承認、`rows` は追跡していない文書と
    ステージした追加（操作 `migrate`）の承認済みの行、`gate` は追跡している設定の差分をスプリントの PR の承認ゲートで人が見ると
    確かめられたか（`issues_cmd.settings_gate`）。"""

    settings: Optional[SettingsApproval] = None
    rows: Optional[ApprovedRows] = None
    gate: bool = False


@dataclasses.dataclass(frozen=True)
class _Batch:
    """1 回の移行で行うこと。`extra` は 2 つ目のコミットで用語集の参照を直す、`ready` のほかの移したファイル。"""

    ready: tuple[Move, ...]
    untracked: tuple[UntrackedMove, ...]
    extra: tuple[MovedFile, ...]
    settings: issues_refs.SettingsPlan
    history: tuple[tuple[str, str, str], ...]
    unmovable: dict[str, str]


def _writer(root: Path, git: Git, head: str, in_main: bool) -> tuple[str, bool]:
    """用語集の SSOTのパスと、それを 2 つ目のコミットで書けるか（worktree で `HEAD` にある）。設定を読めなければ（パス無し, 偽）。"""
    try:
        source = glossary.layout(root).source
    except (glossary.GlossaryError, OSError, ValueError):
        return "", False
    return source, not in_main and bool(git.tree_entries(head, source))


def _migration_batch(
    root: Path, head: str, *, in_main: bool, with_settings: bool, record: Optional[MigrateRecord], approvals: Approvals
) -> tuple[_Batch, list[dict[str, Any]], Any]:
    """走査から、移すもの（`_Batch`）と残す行を決める（決定 3 の移行の計画の 3 つの分類）。3 つ目は走査の結果。"""
    git = Git(root)
    found = scan(root, head=head)
    unmovable = dict(record.unmovable) if record else {}
    plan = issues_decide.migration_plan(
        found.files, in_main=in_main, unmovable=unmovable, occupied=found.occupied, links=found.links, irregular=found.irregular
    )
    history = record.history if record else ()
    awaiting = {r["path"]: r["target"] for r in plan.awaiting}
    ready_pairs = [(m.source, m.target) for m in plan.ready]
    lists = approvals.rows(root) if approvals.rows is not None and awaiting else []
    untracked, bad = issues_untracked.approved_moves(root, git, lists, awaiting, ready_pairs, history) if lists else ([], [])
    held = {u.source for u in untracked} | {b["path"] for b in bad}
    present_paths = found.occupied | {f.path for f in found.files}
    verified = issues_untracked.verified_moves(root, git, head, history, present_paths)
    settings = issues_refs.settings_plan(
        root, head, in_main=in_main, with_settings=with_settings, gate=approvals.gate, approved=approvals.settings
    )
    rewritable = {**{v.source: v.target for v in verified}, **dict(ready_pairs), **{u.source: u.target for u in untracked}}
    writer, committed = _writer(root, git, head, in_main)
    refs = issues_decide.reference_rows(found.refs, rewritable, present_paths, writer=writer, committed=committed)
    left = [*plan.blocked, *(r for r in plan.awaiting if r["path"] not in held), *bad, *settings.rows, *refs]
    extra = tuple(v for v in verified if any(r.path == v.source for r in found.refs)) + tuple(
        MovedFile(u.source, u.target, str(u.digest)) for u in untracked
    )
    return _Batch(plan.ready, tuple(untracked), extra, settings, tuple(history), unmovable), left, found


def _run_migrate(
    root: Path, *, in_main: bool, dry_run: bool, with_settings: bool = False, approvals: Approvals = Approvals()
) -> dict[str, Any]:
    git = Git(root)
    head, ref = head_and_ref(git)
    record = _load_record(root)
    steps = issues_decide.migrate_resume(head, ref, record)
    if steps == ("moved_branch",):
        assert record is not None
        raise MigrateError(
            "precondition",
            f"ブランチが移行の記録のどのコミットも指していないか、記録と別のブランチをチェックアウトしている（記録のブランチ {record.ref}・"
            f"元の HEAD {record.head}・作ったコミット {record.commit}、今のブランチ {ref}・{head}）。"
            f"ブランチを戻すか、記録（{root / places.relpath('ndf-tmp') / MIGRATE_DIR / RECORD}）を確かめて消してからもう一度実行する",
        )
    if record is not None and steps and steps[0] != "build":
        _check_commit(git, record, issues_refs.settings_rel_of(root))
        if dry_run:
            if steps == ("rollback",):
                return _rollback_preview(root, record)
            return _migrate_report(root, [*record.moves, *map(_as_move, record.untracked)], [], dry_run=True)
        left = apply_moves(root, record, steps)
        return _resume_report(root, record, left)
    batch, left, found = _migration_batch(root, head, in_main=in_main, with_settings=with_settings, record=record, approvals=approvals)
    if found.unmerged and (batch.ready or batch.untracked):
        raise MigrateError(
            "precondition", f"インデックスに未解決の競合がある。解消してからもう一度実行する: {', '.join(sorted(found.unmerged))}"
        )
    acting = batch.ready or batch.untracked or batch.extra or batch.settings.commit or batch.settings.write
    if dry_run or not acting:
        return _migrate_report(root, [*batch.ready, *map(_as_move, batch.untracked)], left, dry_run=dry_run)
    if batch.settings.write is not None:
        left += issues_refs.write_settings(root, git, batch.settings)
    return _build_and_apply(root, (head, ref), batch, left, in_main=in_main)


def _build_and_apply(root: Path, at: tuple[str, str], batch: _Batch, left: list[dict[str, Any]], *, in_main: bool) -> dict[str, Any]:
    """名前の変更と参照の書き換えのコミットを作って記録し、ブランチ・インデックス・worktree へ当て、追跡していない文書を移す。

    `at` は（`HEAD`, ref）。メインディレクトリではコミットを作らず、追跡していない文書だけを移す。"""
    git, (head, ref) = Git(root), at
    ready, unmovable = batch.ready, batch.unmovable
    if any(m.worktree for m in ready) and not _noreplace_usable(root, ready):
        unmovable = {**unmovable, **{m.source: NOREPLACE_UNSUPPORTED for m in ready}}
        stopped = MigrateRecord(head, head, issues_decide.DONE, (), unmovable, root=str(root), ref=ref, renamed=head, history=batch.history)
        _save_record(root, stopped)
        return _migrate_report(root, [], [*left, *({"path": m.source, "target": m.target, "reason": NOREPLACE_UNSUPPORTED} for m in ready)])
    pairs = [(m.source, m.target) for m in ready]
    linked = tuple((u.source, u.target) for u in batch.untracked)
    renamed, commit, rewrites = head, head, {}
    if not in_main:
        renamed = commit_moves(git, head, pairs) if pairs else head
        migration = issues_refs.Migration(git, head, renamed, tuple(pairs), extra=batch.extra, linked=linked)
        commit, rewrites = issues_refs.commit_rewrites(
            migration, settings=batch.settings.commit, settings_rel=issues_refs.settings_rel_of(root)
        )
    if commit == head and not batch.untracked:
        return _migrate_report(root, [], left)
    committed = commit != head
    built = MigrateRecord(
        head,
        commit,
        issues_decide.BUILT if committed else issues_decide.BRANCHED,
        tuple(ready),
        unmovable,
        root=str(root),
        ref=ref,
        renamed=renamed,
        rewritten={p: (rw.mode, rw.old, rw.new) for p, rw in rewrites.items()},
        settings=batch.settings.commit and committed,
        untracked=batch.untracked,
        extra=tuple((e.source, e.target, e.sha256) for e in batch.extra) if committed else (),
        linked=linked if committed else (),
        history=batch.history,
    )
    _save_record(root, built)
    left += apply_moves(root, built, ("branch", "index", "worktree") if committed else ("index", "worktree"))
    skipped = {row["path"] for row in left}
    return _migrate_report(root, [m for m in (*ready, *map(_as_move, batch.untracked)) if m.source not in skipped], left)


def _write_source(root: Path, approvals: Approvals, got: dict[str, Any]) -> dict[str, Any]:
    """移し終えた後に、承認のある追跡していない用語集の SSOT を直し、その残した行を結果から除く。

    移行の記録の履歴（実際に移し終えた組）から求めるので、移せなかった文書を指す参照は書き換えず、途中で止まってももう一度実行すれば続く。"""
    record = _load_record(root)
    rows = approvals.rows
    if rows is None or record is None or record.stage != issues_decide.DONE or got["status"] != "ok":
        return got
    git = Git(root)
    written = issues_untracked.write_approved_source(root, git, head_and_ref(git)[0], record.history, lambda: rows(root))
    if written is None:
        return got
    items = [i for i in got["items"] if not (i["category"] == "left" and i["path"] == written)]
    count = sum(i["category"] == "moved" for i in items)
    return result.result(TOOL, "ok", f"移した: {count} 件、残した: {len(items) - count} 件、直した用語集: {written}", items=items)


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
