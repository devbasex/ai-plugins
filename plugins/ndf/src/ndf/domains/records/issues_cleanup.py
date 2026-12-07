"""`ndf records issues cleanup --list`（#5300 の決定 5「追跡していないファイルの退避」）。

人の承認がある一覧の追跡していないファイルを、実行条件を確かめてから、メインディレクトリの退避先へ上書きしない名前の変更で
移し、移した後のファイルの SHA-256 が一覧と一致するかを確かめる。一致しなければ元へ戻す。ここでは何も消さない。行の状態を退避の記録に書き、
止まった後にもう一度実行すると記録から続ける。
"""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import os
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from pathlib import Path, PurePosixPath
from typing import Any, NoReturn, Optional

from ndf.adapters.git import Git, GitError, main_worktree_of, repo_roots
from ndf.adapters.github import GitHub
from ndf.contracts import result, worker_paths
from ndf.core import durable_locks, issue_docs, places
from ndf.domains.records import issues_files, issues_ask, issues_conditions, issues_decide, issues_quarantine
from ndf.domains.records.issues_decide import FileId, QuarantineRow
from ndf.domains.records.issues_migrate_moves import NOREPLACE_UNSUPPORTED, NoReplaceUnsupported, rename_noreplace
from ndf.domains.records.issues_quarantine import Listed
from ndf.domains.records.issues_scan import TOOL, ScanError, glossary_settings
from ndf.progress import model, store

# 退避せずに残す理由
_REFUSED, _TRACKED, _GLOSSARY, _CHANGED, _UNSAFE = "refused", "tracked", "glossary_ref", "changed", "unsafe"
_CROSS_DEVICE = "cross_device"
# 移した後の確認で添える理由
_ORIGIN_REMAINS, _SAME_FILE, _RESTORE_FAILED = "origin_remains", "same_file", "restore_failed"
# 利用者が `restore` で元のパスへ戻した行の理由
_BY_USER = "restored_by_user"


@dataclasses.dataclass(frozen=True)
class _Run:
    main: Path
    listed: Listed

    @property
    def root(self) -> Path:
        return Path(self.listed.data["root"])


@contextlib.contextmanager
def _open_origin(root: Path, rel: str) -> Iterator[Optional[tuple[worker_paths.WorkDir, str]]]:
    """元のパスの親のディレクトリを、根からリンクをたどらずに開く。親が無ければ None、途中がリンクなら `EntryError`。"""
    parts = PurePosixPath(rel).parts
    with contextlib.ExitStack() as stack:
        try:
            wd = stack.enter_context(worker_paths.open_resolved(root))
            for name in parts[:-1]:
                wd = stack.enter_context(worker_paths.open_existing_subdir(wd, name))
        except FileNotFoundError:
            yield None
            return
        yield wd, parts[-1]


def _origin_id(run: _Run, row: QuarantineRow) -> tuple[Optional[FileId], Optional[str]]:
    """元のパスが指すファイルと、安全に扱えない理由（途中がリンク・通常のファイルでない・呼んだ利用者の持ち物でない）。"""
    try:
        with _open_origin(run.root, row.path) as found:
            if found is None:
                return None, None
            wd, name = found
            here = issues_quarantine.file_id(wd, name)
            if here is None:
                return None, None
            digest = issues_quarantine.read_digest(wd, name)
            safe = digest is not None and digest[1].st_uid == os.geteuid()
            return here, None if safe else _UNSAFE
    except worker_paths.EntryError:
        return FileId(0, 0, 0), _UNSAFE


def _digest_of_origin(run: _Run, row: QuarantineRow) -> Optional[str]:
    with _open_origin(run.root, row.path) as found:
        digest = None if found is None else issues_quarantine.read_digest(*found)
        return None if digest is None else digest[0]


def _tracked(root: Path, paths: Sequence[str]) -> set[str]:
    """`paths` のうち Git のインデックスにあるもの。"""
    out = Git(root).run_bytes("--literal-pathspecs", "ls-files", "-z", "--", *paths)
    return {os.fsdecode(p) for p in out.split(b"\0") if p}


def _local_blockers(run: _Run, rows: Sequence[QuarantineRow], unsafe: dict[int, str]) -> dict[int, str]:
    """手元で分かる、退避しない理由（行の番号 → 理由）。Git と用語集は 1 回だけ読む。"""
    if not rows:
        return {}
    tracked = _tracked(run.root, [r.path for r in rows])
    referred = {ref.path for ref in glossary_settings(run.root)[0]}
    out: dict[int, str] = {}
    for row in rows:
        checks = (
            (row.index in unsafe, _UNSAFE),
            (row.path in tracked, _TRACKED),
            (row.path in referred, _GLOSSARY),
            (row.index not in unsafe and _digest_of_origin(run, row) != row.sha256, _CHANGED),
        )
        reason = next((why for hit, why in checks if hit), None)
        if reason is not None:
            out[row.index] = reason
    return out


def _blockers(run: _Run, rows: Sequence[QuarantineRow], unsafe: dict[int, str], hub: Callable[[str], GitHub]) -> dict[int, str]:
    """退避の前に確かめ直す実行条件（拒否のほか）。GitHub は、手元の確かめを通った行だけを 1 回で照会する。"""
    listed = run.listed
    out = _local_blockers(run, rows, unsafe)
    left = [issues_conditions.Target(r.index, listed.data["repo"], listed.source(r.index)) for r in rows if r.index not in out]
    for index, verdict in issues_conditions.check(hub, left).items():
        if verdict.result != issues_decide.CHECK_OK:
            out[int(str(index))] = str(verdict.reason)
    return out


def _put(run: _Run, row: QuarantineRow, state: str, reason: Optional[str] = None, **changes: Any) -> QuarantineRow:
    return issues_quarantine.put_row(run.main, run.listed, dataclasses.replace(row, state=state, reason=reason, **changes))


def _restore(run: _Run, row: QuarantineRow, quarantine: worker_paths.WorkDir, seen: Optional[tuple[str, os.stat_result]]) -> QuarantineRow:
    """中身が一覧と一致しないファイルを元のパスへ戻す。戻せなければ退避先に残して保全し、そのファイルの識別と SHA-256（`seen`。
    通常のファイルでなければ None）を記録する（後で `restore` がこのファイルだと確かめて戻せるように）。"""
    kept = {} if seen is None else {"file_id": (seen[1].st_dev, seen[1].st_ino), "held_sha256": seen[0]}
    try:
        with _open_origin(run.root, row.path) as found:
            if found is None:
                return _put(run, row, issues_decide.PRESERVED, _RESTORE_FAILED, **kept)
            rename_noreplace(quarantine, found[1], found[0], found[1])
    except (OSError, worker_paths.EntryError):
        return _put(run, row, issues_decide.PRESERVED, _RESTORE_FAILED, **kept)
    return _put(run, row, issues_decide.RESTORED, _CHANGED)


def _verify(run: _Run, row: QuarantineRow, reason: Optional[str] = None) -> QuarantineRow:
    """退避先のファイルの SHA-256 を一覧と比べる。一致すればファイルの識別と一緒に「確認済み」にする。"""
    name = PurePosixPath(row.path).name
    with issues_quarantine.open_record_dir(run.main, run.listed.list_id, row.index) as quarantine:
        digest = issues_quarantine.read_digest(quarantine, name)
        if digest is None or digest[0] != row.sha256:
            return _restore(run, row, quarantine, digest)
        return _put(run, row, issues_decide.VERIFIED, reason, file_id=(digest[1].st_dev, digest[1].st_ino))


def _rename_in(run: _Run, row: QuarantineRow, quarantine: worker_paths.WorkDir) -> Optional[tuple[str, Optional[str]]]:
    """元のパスから退避先へ、上書きしない名前の変更で移す。移せなければ、行の状態と理由を返す。"""
    try:
        with _open_origin(run.root, row.path) as found:
            if found is None:
                return issues_decide.MISSING, None
            rename_noreplace(found[0], found[1], quarantine, found[1])
    except NoReplaceUnsupported:
        return issues_decide.PENDING, NOREPLACE_UNSUPPORTED
    except FileNotFoundError:
        return issues_decide.MISSING, None
    except OSError as exc:
        if exc.errno != errno.EXDEV:
            raise
        return issues_decide.PENDING, _CROSS_DEVICE
    return None


def _move_row(run: _Run, row: QuarantineRow) -> QuarantineRow:
    """元のパスから退避先へ移して中身を確かめる。上書きしない名前の変更を使えない・別のファイルシステムなら、元を残す。"""
    row = _put(run, row, issues_decide.PENDING)
    with issues_quarantine.open_record_dir(run.main, run.listed.list_id, row.index) as quarantine:
        left = _rename_in(run, row, quarantine)
    return _verify(run, row) if left is None else _put(run, row, *left)


def _resume_steps(run: _Run, rows: Sequence[QuarantineRow]) -> tuple[dict[int, str], dict[int, str]]:
    """「退避前」の行ごとの続け方と、安全に扱えない元のパスの理由。"""
    steps: dict[int, str] = {}
    unsafe: dict[int, str] = {}
    for row in rows:
        origin, why = _origin_id(run, row)
        steps[row.index] = issues_decide.cleanup_resume(origin, issues_quarantine.quarantine_id(run.main, run.listed.list_id, row))
        if why is not None:
            unsafe[row.index] = why
    return steps, unsafe


def _advance_row(run: _Run, row: QuarantineRow, step: str, blocked: Optional[str]) -> QuarantineRow:
    if step == "move":
        return _move_row(run, row) if blocked is None else _put(run, row, issues_decide.PENDING, blocked)
    if step == "verify":
        return _verify(run, row)
    if step == "verify_keep_origin":
        return _verify(run, row, _ORIGIN_REMAINS)
    if step == "preserve":
        return _put(run, row, issues_decide.PRESERVED, _SAME_FILE)
    return _put(run, row, issues_decide.MISSING)


def _remove_empty(root: Path, rel: str) -> bool:
    """空のディレクトリを消す。親へ進んでよければ真（空でないので残したら偽）。"""
    try:
        with _open_origin(root, rel) as found:
            if found is not None:
                os.rmdir(found[1], dir_fd=found[0].fd)
    except FileNotFoundError:  # noqa: NDF401 ファイル: 既に無いディレクトリは消すものが無い
        return True
    except OSError as exc:
        if exc.errno not in (errno.ENOTEMPTY, errno.EEXIST, errno.ENOTDIR):
            raise
        return False
    return True


def _drop_empty_dirs(run: _Run, row: QuarantineRow) -> None:
    """退避で空になった Issue のディレクトリ（とその中の空のディレクトリ）を消す。空でなければ残す。"""
    parts = PurePosixPath(row.path).parts
    if len(parts) < 3 or parts[0] != issue_docs.folder() or not issue_docs.issue_dir_numbers(parts[1]):
        return
    for depth in range(len(parts) - 1, 1, -1):
        if not _remove_empty(run.root, "/".join(parts[:depth])):
            return


def _rows_of(run: _Run) -> list[QuarantineRow]:
    """一覧の行ごとの退避の記録（まだ記録の無い行は「退避前」）。"""
    out = []
    for index, source in enumerate(run.listed.sources):
        if not issues_files.relative_inside(source.path):
            raise issues_ask.AskError("precondition", f"一覧の行のパス {source.path!r} が作業場所の中の相対パスでない")
        quarantine = issues_ask.quarantine_dir(run.main, run.listed.list_id) / str(index) / PurePosixPath(source.path).name
        fresh = QuarantineRow(index, source.path, str(source.sha256), issues_decide.PENDING, str(quarantine), root=str(run.root))
        out.append(run.listed.rows[index] if index in run.listed.rows else fresh)
    return out


def _run_cleanup(st: store.Store, main: Path, list_id: str, hub: Callable[[str], GitHub]) -> dict[str, Any]:
    listed = issues_quarantine.load(st, main, list_id)
    if listed.operation != issues_ask.CLEANUP:
        raise issues_ask.AskError("precondition", f"一覧 {list_id} は片付けの一覧でない（{listed.operation}）")
    if listed.approval is None:
        raise issues_ask.AskError("precondition", f"一覧 {list_id} に今の承認が無い（回答の後にもう一度実行する）。何も移していない")
    run = _Run(main, listed)
    rows = _rows_of(run)
    # 元へ戻す予定を記録した行は、記録した名前を使う復元の再開（`restore`）に任せ、片付けでは触れない
    pending = [r for r in rows if r.state == issues_decide.PENDING and r.restore_id is None]
    steps, unsafe = _resume_steps(run, pending)
    movable = [r for r in pending if steps[r.index] == "move"]
    blocked = _blockers(run, movable, unsafe, hub)
    # 移す行と同じ組を拒否する回答とだけ、承認と拒否を読み直してから移し終えるまでの間を直列にする（GitHub の照会の間は待たせない）
    keys = list(issues_ask.row_refusal_keys(listed.data, issues_ask.refusal_secret(main))) if movable else []
    with issues_ask.RowLocks(main, [keys[r.index] for r in movable]):
        view = issues_ask.read_standing(st, [listed.machine_id])
        approval = issues_decide.latest_approval(view.answers[listed.machine_id], list_id, listed.sha256)
        if approval is None:
            raise issues_ask.AskError("precondition", f"一覧 {list_id} の承認が取り消された。何も移していない")
        refused = issues_ask.refused_rows(view, listed.data, approval.seq, main) if movable else set()
        blocked.update(dict.fromkeys(refused & {r.index for r in movable}, _REFUSED))
        for row in pending:
            rows[row.index] = _advance_row(run, row, steps[row.index], blocked.get(row.index))
    for row in rows:
        if row.state == issues_decide.VERIFIED:
            _drop_empty_dirs(run, row)
    items = [issues_quarantine.item(listed, r) for r in rows]
    counts = "、".join(f"{c} {n} 件" for c, n in Counter(map(issues_quarantine.category, rows)).items())
    return result.result(TOOL, result.OK, f"一覧 {list_id} の片付け: {counts}", items=items)


@dataclasses.dataclass(frozen=True)
class RestoreOrder:
    """退避した文書を元のパスへ戻す、人の指示。`via`・`answer_id` は回答（`issues answer`）と同じ経路の決まりで確かめる。"""

    by: str
    via: Optional[str]
    answer_id: Optional[str] = None


@contextlib.contextmanager
def _make_origin(root: Path, rel: str, root_id: tuple[int, int]) -> Iterator[tuple[worker_paths.WorkDir, str]]:
    """元のパスの親のディレクトリを、根から 1 つずつリンクをたどらずに開く。片付けで消えた親は開いた親の記述子から作り直す。

    開いた根が `root_id`（確かめた作業場所）でなければ `EntryError`。途中がリンクかディレクトリでなくても `EntryError`
    （名前を根から解き直さないので、途中を差し替えられても別の場所へ移さない）。作ったディレクトリは、作るたびに親を fsync する。"""
    parts = PurePosixPath(rel).parts
    with contextlib.ExitStack() as stack:
        wd = stack.enter_context(worker_paths.open_resolved(root))
        worker_paths.check_dir_id(wd, root_id)
        for name in parts[:-1]:
            try:
                os.mkdir(name, dir_fd=wd.fd)
            except FileExistsError:  # noqa: S110 ファイル: 既にあれば開く側でリンクでないことを確かめる
                pass
            else:
                # 作ったディレクトリの名前を、文書を移す前に親へ残す（電源断で戻した文書ごと見えなくならないように）
                issues_quarantine.sync_dir(wd)
            wd = stack.enter_context(worker_paths.open_existing_subdir(wd, name))
        yield wd, parts[-1]


def _checked_root(run: _Run) -> tuple[int, int]:
    """戻す先の作業場所が、退避の記録のあるメインディレクトリと同じリポジトリの worktree の最上位かを確かめ、その識別を返す。

    worktree を消した後に同じ場所へ作った普通のディレクトリは、親のリポジトリの中にあっても最上位でないので通さない。返す識別は
    Git が最上位として返したディレクトリのもので、開くときにそれと突き合わせる（`_make_origin`）。"""
    try:
        top = repo_roots(run.root).top
        same = top == Path(os.path.realpath(run.root)) and main_worktree_of(run.root) == Path(os.path.realpath(run.main))
    except GitError:
        same = False
    if not same:
        raise issues_ask.AskError(
            "precondition", f"作業場所 {run.root} が、退避したリポジトリの worktree の最上位でない。何も動かしていない"
        )
    st = os.stat(top)
    return st.st_dev, st.st_ino


def _quarantine_names(row: QuarantineRow) -> list[str]:
    """行の文書が退避先にありうる名前（退避した名前・消す直前の名前・削除用の名前・戻す前の名前）。"""
    return [n for n in (PurePosixPath(row.path).name, row.final_name, row.purge_name, row.restore_name) if n]


def _quarantined_id(quarantine: worker_paths.WorkDir, name: str, row: QuarantineRow) -> Optional[tuple[int, int]]:
    """退避先の `name` が、この行で退避した文書と確かめられれば、その識別。

    呼んだ利用者の持ち物の、リンクの数が 1 の通常のファイルに限る。中身は、変わったと確かめて残した行ならそのときの SHA-256、
    ほかの行は一覧の SHA-256 と同じであること。識別を記録した行は、デバイスと i ノードの番号も同じであること（消して作り直した
    ファイルが同じ番号を再び使っても、中身が違えば戻さない）。"""
    digest = issues_quarantine.read_digest(quarantine, name)
    if digest is None or digest[1].st_uid != os.geteuid() or digest[1].st_nlink != 1:
        return None
    here = (digest[1].st_dev, digest[1].st_ino)
    same_body = digest[0] == (row.held_sha256 or row.sha256)
    return here if same_body and row.file_id in (None, here) else None


def _held_document(quarantine: worker_paths.WorkDir, row: QuarantineRow) -> Optional[tuple[str, tuple[int, int]]]:
    """退避先で、この行の文書と確かめた名前とその識別。退避先のどの名前にも何も無ければ None。

    何かあるのに文書と確かめられない・2 つ以上の名前が文書に見える場合は、どれも動かさずに `precondition`。"""
    present = [n for n in _quarantine_names(row) if issues_quarantine.file_id(quarantine, n) is not None]
    found = [(n, ident) for n in present if (ident := _quarantined_id(quarantine, n, row)) is not None]
    if len(found) == 1:
        return found[0]
    if found or present:
        raise issues_ask.AskError(
            "precondition",
            f"行 {row.index} の退避先 {', '.join(present)} に、退避した文書と確かめられるファイルが 1 つに決まらない。何も動かしていない",
        )
    return None


def _confirm_returned(run: _Run, row: QuarantineRow, quarantine: worker_paths.WorkDir) -> QuarantineRow:
    """退避先に文書が無いとき、前の実行が記録した戻す予定のファイルが元のパスにあれば、戻した記録だけを直す。

    予定の記録が無い・元のパスのファイルの識別か中身が予定と違えば、戻したとは数えずに `precondition`（同じ内容のファイルを
    利用者が別に置いても、番号を再び使った別の中身のファイルがあっても、戻したことにしない）。"""
    if row.restore_id is not None:
        with _open_origin(run.root, row.path) as found:
            here = None if found is None else issues_quarantine.read_digest(*found)
        same_body = here is not None and here[0] == (row.held_sha256 or row.sha256)
        if same_body and here is not None and (here[1].st_dev, here[1].st_ino) == row.restore_id:
            # 前の実行が移した後、同期の前に止まったかもしれない。移動元と移動先を同期してから戻した記録を書く
            _sync_moved(run, row, quarantine)
            return _put(run, row, issues_decide.RESTORED, _BY_USER)
    raise issues_ask.AskError("precondition", f"行 {row.index} の文書が退避先に無い（{row.state}）。何も動かしていない")


def _return_quarantined(run: _Run, row: QuarantineRow) -> QuarantineRow:
    """退避先で確かめた文書を、上書きしない名前の変更で元のパスへ戻す。

    移す前に、戻すファイルの識別と、退避先の中で移しておく乱数の名前を「戻す予定」として記録する。確かめた文書をまずその名前へ
    移し、その名前で同じ文書かを確かめ直してから元のパスへ出す（確かめた名前と移す名前の間で差し替えられても、元のパスは
    変えずに止まる）。移した後に止まった場合は、次の実行が記録で元のパスのファイルを確かめてから、戻した記録を書く。"""
    root_id = _checked_root(run)
    with issues_quarantine.open_record_dir(run.main, run.listed.list_id, row.index) as quarantine:
        held = _held_document(quarantine, row)
        if held is None:
            return _confirm_returned(run, row, quarantine)
        name, ident = held
        staged = name if name == row.restore_name else issues_quarantine.new_restore_name()
        row = _put(run, row, row.state, row.reason, restore_id=ident, restore_name=staged)
        if staged != name:
            rename_noreplace(quarantine, name, quarantine, staged)
        if _quarantined_id(quarantine, staged, row) != ident:
            _unstage(quarantine, staged, name, row)
        _publish(run, quarantine, (staged, name), ident, row, root_id)
    return _put(run, row, issues_decide.RESTORED, _BY_USER)


def _publish(
    run: _Run,
    quarantine: worker_paths.WorkDir,
    names: tuple[str, str],
    ident: tuple[int, int],
    row: QuarantineRow,
    root_id: tuple[int, int],
) -> None:
    """戻す前の名前（`names` の 1 つ目）で確かめた文書を元のパスへ出す。出せなければ（元のパスに別のファイルがある・途中が
    リンクなど）、文書を退避先の元の名前（`names` の 2 つ目）へ戻してから、例外をそのまま上げる。"""
    staged, name = names
    moved = False
    try:
        with _make_origin(run.root, row.path, root_id) as origin:
            rename_noreplace(quarantine, staged, origin[0], origin[1])
            moved = True
            _check_moved(staged, origin, ident, row)
            # 戻した記録を書く前に、移動先と移動元のディレクトリを同期する。失敗したら記録は戻す途中のまま残り、
            # 次に実行した `restore` が元のパスのファイルを確かめ、同期し直してから戻した記録を書く（`_confirm_returned`）
            issues_quarantine.sync_dir(origin[0])
            issues_quarantine.sync_dir(quarantine)
    except (OSError, worker_paths.EntryError):
        if staged != name and not moved:
            with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 戻せなければ戻す前の名前のまま残り、次の実行が見つける
                rename_noreplace(quarantine, staged, quarantine, name)
        raise


def _sync_moved(run: _Run, row: QuarantineRow, quarantine: worker_paths.WorkDir) -> None:
    """元のパスへ移した文書の、移動先（元のパスの親）と移動元（退避先）のディレクトリを同期する。失敗は `OSError` のまま上げる。"""
    with _open_origin(run.root, row.path) as found:
        if found is None:
            raise FileNotFoundError(f"元のパス {row.path} の親のディレクトリが無い")
        issues_quarantine.sync_dir(found[0])
    issues_quarantine.sync_dir(quarantine)


def _unstage(quarantine: worker_paths.WorkDir, staged: str, name: str, row: QuarantineRow) -> NoReturn:
    """戻す前の名前へ移したファイルが確かめた文書でなければ、退避先の元の名前へ戻して止める（元のパスは変えていない）。"""
    try:
        rename_noreplace(quarantine, staged, quarantine, name)
    except OSError:
        where = staged
    else:
        where = name
    raise issues_ask.AskError(
        "precondition",
        f"行 {row.index}: 確かめた後に退避先の名前が差し替わった。元のパス {row.path} は変えていない。"
        f"退避先のファイルは {Path(row.quarantine).parent / where} にある",
    )


def _check_moved(name: str, origin: tuple[worker_paths.WorkDir, str], ident: tuple[int, int], row: QuarantineRow) -> None:
    """元のパスへ移した後のファイルが、確かめた文書（`ident`）かを確かめる。違えば、それ以上は動かさずに止める。

    移す直前に乱数の名前で確かめ直しているので、違うのは、移した直後に利用者が元のパスへ保存し直した場合などである。移した
    ファイルと見分けられないので、元へは戻さない。"""
    here = issues_quarantine.file_id(*origin)
    if here is not None and (here.dev, here.ino) == ident:
        return
    raise issues_ask.AskError(
        "precondition",
        f"行 {row.index}: 退避先の {name} を元のパス {row.path} へ移した後に確かめると、元のパスのファイルが確かめた文書と違った。"
        f"移したのはこの 1 回で、その後は何も動かしていない。元のパス {row.path} と退避先 {Path(row.quarantine).parent} を確かめる",
    )


def _run_restore(st: store.Store, main: Path, list_id: str, index: int, order: RestoreOrder) -> dict[str, Any]:
    issues_ask.check_route(order.via, order.answer_id)
    if not order.by:
        raise issues_ask.AskError("precondition", "戻す指示をした人の名前（--by）が無い。何も動かしていない")
    read = issues_quarantine.read_list(main, list_id)
    answers = issues_ask.recorded_answers(st, issues_quarantine.list_sprint(read[0]))
    listed = issues_quarantine.load(st, main, list_id, read=read, answers=answers)
    if listed.operation != issues_ask.CLEANUP or index not in listed.rows:
        raise issues_ask.AskError("precondition", f"一覧 {list_id} の行 {index} を退避した記録が無い")
    if not issues_decide.ever_approved(answers, list_id, listed.sha256):
        raise issues_ask.AskError("precondition", f"一覧 {list_id} のファイルが、人が承認した一覧と違う。何も動かしていない")
    row = listed.rows[index]
    if row.state == issues_decide.PURGED:
        raise issues_ask.AskError("precondition", f"一覧 {list_id} の行 {index} は完全に削除済みで、戻せない")
    if row.state != issues_decide.RESTORED:
        payload = {"list_id": list_id, "row": index, "by": order.by, "via": order.via, "answer_id": order.answer_id}
        issues_ask.record_restore_order(st, str(listed.data["repo_id"]), payload)
        row = _return_quarantined(_Run(main, listed), row)
    item = issues_quarantine.item(listed, row)
    return result.result(TOOL, result.OK, f"一覧 {list_id} の行 {index} は元のパス {row.path} にある", items=[item])


def restore_row(list_id: str, index: int, order: RestoreOrder, *, st: store.Store, main_dir: Path) -> dict[str, Any]:
    """人の指示（`order`）を受けて、退避した 1 行の文書を元のパスへ戻す（結果の `restore` の手順）。

    指示の経路を回答と同じ決まりで確かめ、リポジトリの記録に残してから動かす。退避先で文書と確かめられるファイルが 1 つに
    決まらないとき、元のパスに何かあるときは、何も動かさずに止まる。片付けと完全な削除と同じ一覧の保存先のロックの中で動くので、
    削除の途中の行と取り合わない。何度実行しても同じ結果になる。"""
    try:
        with issues_quarantine.list_lock(main_dir):
            return _run_restore(st, main_dir, list_id, index, order)
    except FileExistsError as exc:
        return result.stopped(TOOL, "precondition", f"元のパスに別のファイルかディレクトリがある。退避先の文書は残した: {exc}")
    except NoReplaceUnsupported:
        return result.stopped(TOOL, "precondition", f"{NOREPLACE_UNSUPPORTED}。退避先の文書は残した")
    except worker_paths.EntryError as exc:
        return result.stopped(
            TOOL, "precondition", f"作業場所が差し替わったか、元のパスの途中がリンクかディレクトリでない。退避先の文書は残した: {exc}"
        )
    except (issues_ask.AskError, ScanError, places.PlaceError) as exc:
        return result.stopped(TOOL, exc.kind, exc.detail)
    except durable_locks.StoreStopped as exc:
        return exc.stopped(TOOL)
    except (OSError, store.Conflict, model.Refused) as exc:
        return result.stopped(TOOL, "interrupted", f"戻す途中で止まった。もう一度実行すると続ける: {exc}")


def cleanup_list(list_id: str, *, st: store.Store, main_dir: Path, hub: Callable[[str], GitHub]) -> dict[str, Any]:
    """承認した一覧の文書を退避して中身を確かめ、行ごとの状態を返す。承認が無ければ何も移さずに `precondition`。"""
    try:
        with issues_quarantine.list_lock(main_dir):
            return _run_cleanup(st, main_dir, list_id, hub)
    except (issues_ask.AskError, ScanError, places.PlaceError) as exc:
        return result.stopped(TOOL, exc.kind, exc.detail)
    except durable_locks.StoreStopped as exc:
        return exc.stopped(TOOL)
    except (OSError, GitError, worker_paths.EntryError) as exc:
        return result.stopped(TOOL, "interrupted", f"片付けの途中で止まった。もう一度実行すると退避の記録から続ける: {exc}")
