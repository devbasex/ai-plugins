"""`ndf records issues cleanup --purge`（#5300 の決定 5「完全な削除」）。

スプリントを完了か中止にした後に、中身を確認済みで承認に合う退避先の文書だけを消し、役目を終えた一覧と退避の記録を片付ける。
消す直前に条件とファイルを確かめ直し、確かめられない文書は退避先に残す。消した事実は手元の記録（`.ndf/var/issues-purged.jsonl`）を
SSOT にし、進捗の記録（階層 `repo` の `issues_purged`。パスを持たない）はそこから作る。止まった後は手元の記録を先に読んで続ける。
`progress.command` は読まない。
"""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import fcntl
import hashlib
import os
import signal
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Any, Optional, TypedDict, Unpack

from ndf.adapters.github import GitHub
from ndf.contracts import causes, result, text_view, worker_paths
from ndf.core import durable_locks, places
from ndf.domains.records import issues_ask, issues_conditions, issues_decide, issues_quarantine
from ndf.domains.records.issues_decide import Answer, QuarantineRow
from ndf.domains.records.issues_migrate import RECORD
from ndf.domains.records.issues_migrate_moves import NOREPLACE_UNSUPPORTED, NoReplaceUnsupported, rename_noreplace
from ndf.domains.records.issues_quarantine import Listed
from ndf.domains.records.issues_scan import TOOL
from ndf.progress import model, store

PURGED_EVENT = "issues_purged"
# 行を残すときの理由
_IN_USE, _CHANGED, _LEASE_BROKEN, _BOTH_NAMES = "lease_unavailable", "changed", "lease_broken", "both_names"
_SHARED = "shared_directory"
_REPLACED = issues_decide.J_REPLACED
# 利用者へ届ける状態（背景の処理はこの状態に決めた行へ「未通知」のフラグを付ける）
# ほかの終わったスプリントの一時的に確かめられなかった行も扱う、`cleanup --purge --machine` の引数（`issues_cmd` が登録する）
WITH_RETRIES = "--with-retries"
_REPORTED = frozenset({issues_decide.HELD, issues_decide.PRESERVED, issues_decide.MISSING})
# 処理の途中で起こりうる失敗（その一覧の残りは次の実行で続ける）
_FAILURES = (OSError, ValueError, durable_locks.StoreStopped, store.Conflict, model.Refused)


class _Replaced(Exception):
    """消した後に記述子のリンクの数が 0 でなかった（消す直前に削除用の名前が差し替わった）。"""


@dataclasses.dataclass
class _Run:
    st: store.Store
    main: Path
    background: bool
    retries_of: Optional[str] = None  # ほかの終わったスプリントの行も扱う実行（`include_retries`）の、指定したスプリント
    items: dict[tuple[str, int], dict[str, Any]] = dataclasses.field(default_factory=dict)
    journal: dict[str, dict[str, Any]] = dataclasses.field(default_factory=dict)
    delivered: set[Any] = dataclasses.field(default_factory=set)  # 報告のファイルに書いた行と名前
    failed: list[tuple[str, Exception]] = dataclasses.field(default_factory=list)  # (止まったスプリント, 失敗)
    # 同じ実行の中で、同じスプリントの状態と回答を照会し直さない
    sprints: dict[str, tuple[bool, Optional[str]]] = dataclasses.field(default_factory=dict)
    answers: dict[str, list[Answer]] = dataclasses.field(default_factory=dict)
    # 退避の記録のディレクトリに見つけた、NDF が作ったと分からない名前（一覧ごと残して知らせる）
    unknown: dict[str, dict[str, Any]] = dataclasses.field(default_factory=dict)
    # チケットの開閉を読めずに行を残した一覧のスプリント（管理先が Redmine のとき）
    unread_tickets: list[str] = dataclasses.field(default_factory=list)

    def note(self, listed: Listed, row: QuarantineRow) -> None:
        self.items[(listed.list_id, row.index)] = issues_quarantine.item(listed, row)

    def put(self, listed: Listed, row: QuarantineRow, state: str, reason: Optional[str] = None, **changes: Any) -> QuarantineRow:
        """行の状態を書き、結果に載せる。背景の処理が残すと決めた行には、同じ書き込みで「未通知」のフラグを付ける。"""
        if self.background and state in _REPORTED:
            changes["unnotified"] = True
        out = issues_quarantine.put_row(self.main, listed, dataclasses.replace(row, state=state, reason=reason, **changes))
        self.note(listed, out)
        return out

    def log(self, listed: Listed, row: QuarantineRow, kind: str) -> None:
        """手元の記録へ 1 行足す。同じ識別子の同じ種類があれば足さない。"""
        key = issues_quarantine.record_id(listed.list_id, row.index)
        if (last := self.journal.get(key)) is not None and last["kind"] == kind:
            return
        entry = issues_quarantine.journal_entry(listed, row, kind)
        issues_quarantine.append_journal(self.main, entry)
        self.journal[key] = entry

    def kinds(self, listed: Listed) -> dict[int, str]:
        """一覧の行の番号 → 手元の記録の最後の種類。"""
        return {int(e["id"].rpartition(":")[2]): e["kind"] for e in self.journal.values() if e["list_id"] == listed.list_id}


# --- 名前とファイル --------------------------------------------------------------------------------------


def _name(row: QuarantineRow) -> str:
    return PurePosixPath(row.path).name


def _ids(run: _Run, listed: Listed, row: QuarantineRow) -> tuple[Optional[issues_decide.FileId], Optional[issues_decide.FileId]]:
    """退避先の名前と削除用の名前が指すファイル。"""
    quarantine = issues_quarantine.quarantine_id(run.main, listed.list_id, row)
    purging = None
    if row.purge_name is not None:
        purging = issues_quarantine.quarantine_id(run.main, listed.list_id, row, row.purge_name)
    return quarantine, purging


def _restore_name(run: _Run, listed: Listed, row: QuarantineRow) -> None:
    """削除用の名前を、元の退避先の名前へ戻す（退避先の名前が空いているときだけ）。"""
    quarantine, purging = _ids(run, listed, row)
    if purging is None or quarantine is not None:
        return
    assert row.purge_name is not None
    with issues_quarantine.open_record_dir(run.main, listed.list_id, row.index) as wd:
        rename_noreplace(wd, row.purge_name, wd, _name(row))


@contextlib.contextmanager
def _write_lease(fd: int) -> Iterator[Optional[Callable[[], bool]]]:
    """開いた記述子の書き込みのリースを取り、解除を求められたかを返す関数を渡す。取れなければ None。

    取れるのは、ほかの記述子がそのファイルを開いていないときだけである。解除の通知は、処理を持つシグナルにする
    （既定の `SIGIO` のままだと、通知でプロセスが終了する）。"""
    if not (hasattr(fcntl, "F_SETLEASE") and hasattr(fcntl, "F_SETSIG") and hasattr(signal, "SIGRTMIN")):
        yield None
        return
    set_lease, set_signal, number = fcntl.F_SETLEASE, fcntl.F_SETSIG, signal.SIGRTMIN + 4
    broken: list[bool] = []
    try:
        signal.signal(number, lambda *_: broken.append(True))
        fcntl.fcntl(fd, set_signal, number)
        fcntl.fcntl(fd, set_lease, fcntl.F_WRLCK)
    except (OSError, ValueError):
        # ほかの記述子が開いている・OS やファイルシステムが対応しない・主のスレッドでない
        yield None
        return
    try:
        yield lambda: bool(broken) or fcntl.fcntl(fd, fcntl.F_GETLEASE) != fcntl.F_WRLCK
    finally:
        fcntl.fcntl(fd, set_lease, fcntl.F_UNLCK)


def _verified_body(fd: int, row: QuarantineRow) -> tuple[bool, Optional[str]]:
    """リンクの数が 1 で、中身を確かめたときと同じファイルで、中身が一覧の SHA-256 と同じか。

    2 つ目は、リンクの数と識別が合ったときに読んだ中身の SHA-256（合わなければ None）。中身だけが変わった行は、この値を記録して
    残す（後で元へ戻すときに、同じファイルかを中身でも確かめられる）。"""
    st = os.fstat(fd)
    if st.st_nlink != 1 or row.file_id != (st.st_dev, st.st_ino):
        return False, None
    digest = hashlib.sha256()
    offset = 0
    while chunk := os.pread(fd, 1 << 20, offset):
        digest.update(chunk)
        offset += len(chunk)
    body = digest.hexdigest()
    return body == row.sha256, body


def _keep(run: _Run, listed: Listed, row: QuarantineRow, state: str, reason: str, **changes: Any) -> None:
    """消さない行を、元の退避先の名前へ戻してから `state` にする。"""
    _restore_name(run, listed, row)
    run.put(listed, row, state, reason, **changes)


def _unlink_checked(run: _Run, listed: Listed, row: QuarantineRow, wd: worker_paths.WorkDir, fd: int, broken: Callable[[], bool]) -> None:
    """リースを持ったまま確かめて消す（確かめ → 「消す予定」の記録 → 通知と名前の確かめ → 削除 → リンクの数の確かめ
    → ディレクトリの同期 → 「消した」の記録）。"""
    assert row.purge_name is not None
    same, body = _verified_body(fd, row)
    if not same:
        _keep(run, listed, row, issues_decide.PRESERVED, _CHANGED, held_sha256=body)
        return
    run.log(listed, row, issues_decide.J_PLANNED)
    if broken():
        _keep(run, listed, row, issues_decide.VERIFIED, _LEASE_BROKEN)
        return
    # 消す直前の名前を、移す前に記録する（移した後に止まっても、再開のときにこの行のファイルを名前で突き合わせられる）
    final = issues_quarantine.new_final_name()
    row = run.put(listed, row, issues_decide.PURGING, final_name=final)
    if not _unshared(wd):
        _keep(run, listed, row, issues_decide.PRESERVED, _SHARED)
        return
    if not _hide_for_unlink(wd, row.purge_name, final, fd):
        _keep(run, listed, row, issues_decide.PRESERVED, _REPLACED)
        return
    if not _unshared(wd):
        try:
            rename_noreplace(wd, final, wd, row.purge_name)
        except OSError:
            # 戻せなければ、記述子と突き合わせ済みの消す直前の名前に文書が残る。その場所を結果と戻す手順に載せる
            run.put(listed, row, issues_decide.PRESERVED, issues_quarantine.FINAL_KEPT)
            return
        _keep(run, listed, row, issues_decide.PRESERVED, _SHARED)
        return
    os.unlink(final, dir_fd=wd.fd)
    if os.fstat(fd).st_nlink != 0:
        run.log(listed, row, issues_decide.J_REPLACED)
        run.put(listed, row, issues_decide.PRESERVED, _REPLACED)
        raise _Replaced(f"一覧 {listed.list_id} の行 {row.index}: 消す直前に削除用の名前が差し替わった。退避の記録を確かめる")
    # 名前の削除をディスクへ残してから「消した」と記録する（電源断で退避先のファイルが再び現れても、削除済みと記録しない）。
    # 同期に失敗したら `OSError` のまま止まり、行は「削除中」と「消す予定」の記録のまま残って、次の実行が現物で決め直す
    issues_quarantine.sync_dir(wd)
    run.log(listed, row, issues_decide.J_DONE)
    run.put(listed, row, issues_decide.PURGED)


def _unshared(wd: worker_paths.WorkDir) -> bool:
    """`wd` の中の名前を、呼んだ利用者と root のほかが作る・差し替えることができないか（`wd` から根までを記述子でたどる）。

    消すのは名前で、記述子では消せない。名前を確かめてから消すまでの間に別のファイルへ差し替えられないことは、この境界で
    支える（退避先は NDF が作った所有者だけのディレクトリで、ほかの利用者は名前を作れない）。確かめられなければ消さない。"""
    try:
        worker_paths.check_unshared(wd)
    except (worker_paths.EntryError, OSError):  # noqa: NDF401 ファイル: 境界を確かめられなければ消さずに保全する
        return False
    return True


def _hide_for_unlink(wd: worker_paths.WorkDir, name: str, final: str, fd: int) -> bool:
    """消すファイルを、記録した消す直前の名前 `final` へ移し、その名前が開いた記述子と同じファイルを指すときだけ真を返す。

    削除用の名前は以前の実行から記録に残っているので、ほかの処理が同じ名前へ別の文書を移しうる。消すのは、この行のために
    乱数で決めたばかりの名前だけにし、移した結果を記述子と突き合わせてから消す。移した名前が別のファイルを指していれば
    （移す前に削除用の名前が差し替わっていた）、元の名前へ戻して偽を返し、呼び出し元は消さずに保全する。
    移せないとき（名前が無い・上書きしない名前の変更を使えない）も偽である。"""
    try:
        rename_noreplace(wd, name, wd, final)
    except (FileNotFoundError, FileExistsError, NoReplaceUnsupported):  # noqa: NDF401 ファイル: 移せなければ消さずに保全する
        return False
    named, opened = issues_quarantine.file_id(wd, final), os.fstat(fd)
    if named is not None and (named.dev, named.ino) == (opened.st_dev, opened.st_ino):
        return True
    # 戻せなければ消す直前の名前のまま残す。名前は記録にあるので、次の実行が `_recover_hidden` で拾う
    with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 戻せなくても消さずに残すことは変わらない
        rename_noreplace(wd, final, wd, name)
    return False


def _rename_for_purge(run: _Run, listed: Listed, row: QuarantineRow, wd: worker_paths.WorkDir) -> bool:
    """退避先の名前を、記録した削除用の名前へ変える。変えられなければ行の状態を決めて偽を返す。"""
    assert row.purge_name is not None
    if issues_quarantine.file_id(wd, row.purge_name) is not None:
        return True
    try:
        rename_noreplace(wd, _name(row), wd, row.purge_name)
    except NoReplaceUnsupported:
        run.put(listed, row, issues_decide.PRESERVED, NOREPLACE_UNSUPPORTED)
        return False
    except FileNotFoundError:
        run.log(listed, row, issues_decide.J_MISSING)
        run.put(listed, row, issues_decide.MISSING)
        return False
    return True


def _unlink_leased(run: _Run, listed: Listed, row: QuarantineRow, wd: worker_paths.WorkDir) -> None:
    """削除用の名前のファイルを開き、書き込みのリースを取れたときだけ、確かめてから消す。"""
    assert row.purge_name is not None
    try:
        fd = os.open(row.purge_name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=wd.fd)
    except OSError as exc:
        if exc.errno not in (errno.ELOOP, errno.EAGAIN):
            raise
        _keep(run, listed, row, issues_decide.PRESERVED, _REPLACED if exc.errno == errno.ELOOP else _IN_USE)
        return
    try:
        with _write_lease(fd) as broken:
            if broken is None:
                _keep(run, listed, row, issues_decide.PRESERVED, _IN_USE)
                return
            _unlink_checked(run, listed, row, wd, fd, broken)
    finally:
        os.close(fd)


def _delete_row(run: _Run, listed: Listed, row: QuarantineRow) -> None:
    """1 行を消す。削除用の名前を記録してから名前を変え、書き込みのリースを取って確かめてから消す。"""
    if row.purge_name is None or row.state != issues_decide.PURGING:
        assert listed.approval is not None
        name = issues_quarantine.new_purge_name()
        row = run.put(listed, row, issues_decide.PURGING, purge_name=name, approval_seq=listed.approval.seq, tried=False)
    with issues_quarantine.open_record_dir(run.main, listed.list_id, row.index) as wd:
        if _rename_for_purge(run, listed, row, wd):
            _unlink_leased(run, listed, row, wd)


def _recover_hidden(run: _Run, listed: Listed, row: QuarantineRow) -> bool:
    """記録した消す直前の名前（`final_name`）のファイルが残っていれば（移した後、消す前に止まった）、削除用の名前へ戻す。

    削除用の名前にも別のファイルがあって戻せなければ、どちらも消さずに保全し、文書が今ある場所（消す直前の名前）を結果に載せて
    真を返す（その行はこれ以上進めない）。"""
    if (
        row.purge_name is None
        or row.final_name is None
        or issues_quarantine.quarantine_id(run.main, listed.list_id, row, row.final_name) is None
    ):
        return False
    with issues_quarantine.open_record_dir(run.main, listed.list_id, row.index) as wd:
        try:
            rename_noreplace(wd, row.final_name, wd, row.purge_name)
        except FileExistsError:
            run.put(listed, row, issues_decide.PRESERVED, issues_quarantine.FINAL_KEPT)
            return True
    return False


def _settle(run: _Run, listed: Listed, row: QuarantineRow) -> None:
    """「削除中」の行のうち、条件を確かめ直さずに決まるものを決める（手元の記録を先に読む）。"""
    if _recover_hidden(run, listed, row):
        return
    step = issues_decide.purge_resume(run.kinds(listed).get(row.index), *_ids(run, listed, row))
    if step == "mark_purged":
        run.put(listed, row, issues_decide.PURGED)
    elif step == "preserve":
        run.put(listed, row, issues_decide.PRESERVED, _BOTH_NAMES)
    elif step in (issues_decide.J_UNCONFIRMED, issues_decide.J_MISSING):
        run.log(listed, row, step)
        run.put(listed, row, issues_decide.MISSING, step)


# --- 一覧の選び方 ----------------------------------------------------------------------------------------


def _ended_sprint(run: _Run, machine_id: str) -> tuple[bool, Optional[str]]:
    """スプリントが完了か中止になったかと、そのリポジトリ。保存先に無ければ偽と None。同じ実行では 1 回だけ照会する。"""
    if machine_id not in run.sprints:
        with store.transaction(run.st) as conn:
            sp = issues_ask.sprint_facts(conn, machine_id)
        run.sprints[machine_id] = (False, None) if sp is None else (issues_ask.ended(sp), sp.repo)
    return run.sprints[machine_id]


def _sprint_answers(run: _Run, machine_id: str) -> list[Answer]:
    """スプリントの回答。同じ実行では 1 回だけ照会する（一覧の保存先のロックの中なので、実行の間に回答は増えない）。"""
    if machine_id not in run.answers:
        run.answers[machine_id] = issues_ask.recorded_answers(run.st, machine_id)
    return run.answers[machine_id]


def _held(run: _Run, listed: Listed) -> set[int]:
    """退避先に文書が残っている行の番号（消す直前の名前・戻す前の名前のまま残ったものを含む）。"""
    out = set()
    for i, row in listed.rows.items():
        extra = [n for n in (row.final_name, row.restore_name) if n is not None]
        named = [issues_quarantine.quarantine_id(run.main, listed.list_id, row, n) for n in extra]
        if any(x is not None for x in [*named, *_ids(run, listed, row)]):
            out.add(i)
    return out


def _ended_records(run: _Run, listed: Listed) -> dict[str, str]:
    """一覧の、削除の記録がそろった行の識別子 → 記録の種類。"""
    return {k: e["kind"] for k, e in run.journal.items() if e["list_id"] == listed.list_id and e["kind"] in issues_decide.J_ENDED}


def _recorded_ids(conn: Any, repo_id: str, list_id: str) -> set[str]:
    mid = model.repo_machine_id(repo_id)
    found = store.read_events_of_kind(conn, [mid], PURGED_EVENT)
    payloads = [e.draft.payload for e in found.get(mid, []) if e.draft.payload is not None]  # noqa: NDF502 利用者の入力: 記録の無いリポジトリは空
    return {i for p in payloads if p["list_id"] == list_id for ids in p["records"].values() for i in ids}


def _unrecorded_ids(run: _Run, listed: Listed, repo_id: str) -> dict[str, str]:
    """手元の記録にあって、進捗の記録にまだ無い行。"""
    ended = _ended_records(run, listed)
    if not ended:
        return {}
    with store.transaction(run.st) as conn:
        known = _recorded_ids(conn, repo_id, listed.list_id)
    return {k: v for k, v in ended.items() if k not in known}


def _disposal(run: _Run, listed: Listed, repo_id: str) -> str:
    rows = list(listed.rows.values())
    recorded = not _unrecorded_ids(run, listed, repo_id)
    return issues_decide.list_disposal(listed.operation, rows, _held(run, listed), run.kinds(listed), recorded=recorded)


def _is_due(run: _Run, listed: Listed, repo_id: str) -> bool:
    """完了か中止のスプリントの一覧に、進められる行か片付けがあるか。手元のファイルと進捗の記録だけで決める。"""
    for row in listed.rows.values():
        waiting = row.state == issues_decide.VERIFIED and not row.tried and listed.approval is not None
        if waiting or row.state == issues_decide.PURGING or row.unnotified:
            return True
        if _needs_resume(run, listed, row):
            return True  # 退避で移した直後か、元へ戻す途中で止まった行。文書の場所と続きのコマンドを届ける
    return bool(_unrecorded_ids(run, listed, repo_id)) or _disposal(run, listed, repo_id) == issues_decide.REMOVE


def _retriable(listed: Listed) -> bool:
    """一時的に確かめられなかった、今の承認を持つ確認済みの行があるか。"""
    return listed.approval is not None and any(r.state == issues_decide.VERIFIED and r.tried for r in listed.rows.values())


def _ended_lists(run: _Run, machine_id: Optional[str]) -> list[tuple[Listed, str]]:
    """完了か中止になったスプリントの一覧と、そのリポジトリ。`machine_id` があればそのスプリントのものだけ。読めない一覧は飛ばす。"""
    out = []
    for list_id in issues_quarantine.list_ids(run.main):
        # 一覧のファイルだけでスプリントを絞り、対象の一覧だけ回答と退避の記録を読む
        try:
            read = issues_quarantine.read_list(run.main, list_id)
            owner = issues_quarantine.list_sprint(read[0])
            if machine_id is not None and owner != machine_id:
                continue
            over, repo_id = _ended_sprint(run, owner)
            if not over or repo_id is None:
                continue
            listed = issues_quarantine.load(run.st, run.main, list_id, read=read, answers=_sprint_answers(run, owner))
        except (issues_ask.AskError, ValueError, KeyError, TypeError):  # noqa: S112 ファイル: 読めない・記録が一覧と合わない一覧は消さずに残し、ほかの一覧を続ける
            continue
        out.append((listed, repo_id))
    return out


def _select_lists(run: _Run, machine_id: Optional[str], include_retries: bool) -> list[tuple[Listed, str]]:
    if machine_id is None:
        return [(listed, repo) for listed, repo in _ended_lists(run, None) if _is_due(run, listed, repo)]
    if not include_retries:
        return _ended_lists(run, machine_id)
    return [(listed, repo) for listed, repo in _ended_lists(run, None) if listed.machine_id == machine_id or _retriable(listed)]


def due_lists(st: store.Store, main_dir: Path) -> list[str]:
    """続きの必要な一覧があるスプリントの識別子。GitHub と Git は読まない。"""
    run = _Run(st, main_dir, background=False, journal=_latest(issues_quarantine.read_journal(main_dir)))
    return sorted({listed.machine_id for listed, _ in _select_lists(run, None, include_retries=False)})


def ended_targets(st: store.Store, main_dir: Path, machine_id: str) -> bool:
    """完了・中止の後の削除（`purge(machine_id, include_retries=True)`）が扱う一覧があるか。手元のファイルと進捗の記録だけで決め、
    GitHub と Git は読まない。背景の削除を足して起動するかを、完了時と同じ選び方で決めるために使う。"""
    run = _Run(st, main_dir, background=False, journal=_latest(issues_quarantine.read_journal(main_dir)))
    return bool(_select_lists(run, machine_id, include_retries=True))


def _latest(entries: Sequence[Mapping[str, Any]]) -> dict[str, dict[str, Any]]:
    return {e["id"]: dict(e) for e in entries}


# --- 報告と片付け ----------------------------------------------------------------------------------------


def _purge_stop(run: _Run) -> Optional[tuple[str, str, str]]:
    """停止理由の種類・説明・スプリント。失敗が無ければ None。"""
    if not run.failed:
        return None
    machine_id, exc = run.failed[0]
    kind = "precondition" if isinstance(exc, _Replaced) else "interrupted"
    return kind, f"完全な削除の途中で止まった。もう一度実行すると続きから行う: {exc}", machine_id


def _report(run: _Run, lists: Sequence[tuple[Listed, str]], stop: Optional[tuple[str, str, Optional[str]]] = None) -> None:
    """「未通知」の行を報告のファイルに書いてから、フラグを外す。

    背景の処理は、この実行で確かめられずに残した行と、停止理由ともう一度実行するコマンドも書く。"""
    unnotified = [(listed, row) for listed, _ in lists for row in listed.rows.values() if row.unnotified]
    items: dict[Any, dict[str, Any]] = {(listed.list_id, row.index): issues_quarantine.item(listed, row) for listed, row in unnotified}
    if run.background:
        unread = {k: v for k, v in run.items.items() if v.get("reason") == issues_conditions.UNREADABLE}
        unread.update(_unfinished_items(run, lists))
        unread.update(run.unknown)
        items.update({k: v for k, v in unread.items() if k not in run.delivered})
    else:
        stop = None
    if not items and stop is None:
        return
    report: dict[str, Any] = {"items": list(items.values()), "status": result.OK}
    if stop is not None:
        kind, detail, machine_id = stop
        retry = text_view.command_line(_retry(run.main, machine_id, run.retries_of))
        report.update(status=result.STOPPED, cause=causes.cause(kind, detail), machine_id=machine_id, retry=retry)
    issues_quarantine.write_purge_report(run.main, report)
    run.delivered |= set(items)
    for listed, row in unnotified:
        issues_quarantine.put_row(run.main, listed, dataclasses.replace(listed.rows[row.index], unnotified=False))


def _record_purged(run: _Run, listed: Listed, repo_id: str) -> None:
    """手元の記録から、その一覧の `issues_purged`（パスを持たない）を作り、進捗の記録に無い分を足す。"""

    def write(conn: Any) -> list[int]:
        known = _recorded_ids(conn, repo_id, listed.list_id)
        fresh = {k: v for k, v in _ended_records(run, listed).items() if k not in known}
        if not fresh:
            return []
        records: dict[str, list[str]] = {}
        for key, kind in sorted(fresh.items()):
            records.setdefault(kind, []).append(key)
        payload = {
            "list_id": listed.list_id,
            "machine_id": listed.machine_id,
            "approval_seq": sorted({run.journal[k]["approval_seq"] for k in fresh}),
            "records": records,
        }
        issues_ask.append_to_repo(conn, repo_id, [model.EventDraft(PURGED_EVENT, store.ACTOR, None, payload=payload)])
        return []

    store.retrying_transaction(run.st, write)


def _remove_record_dir(run: _Run, listed: Listed) -> bool:
    """退避の記録のディレクトリを消す。行の退避先が空でない・NDF が作ったと分からない名前があれば、記録を残して偽を返す。

    消すのは、空の行の退避先（数字の名前）と記録のファイルだけである。ほかの名前は、記録の書き込みが途中で止まって残した
    一時ディレクトリと同じ形でも、NDF が作ったと確かめられないので消さず、結果に載せて知らせる（利用者がそこへ保全した文書を
    削除の承認なしに消さない）。"""
    folder = issues_ask.quarantine_dir(run.main, listed.list_id)
    if not os.path.lexists(folder):
        return True
    with issues_quarantine.open_record_dir(run.main, listed.list_id) as wd:
        with issues_quarantine.readable_dir(wd) as fd:
            names = os.listdir(fd)
        unknown = [n for n in names if not (n.isdigit() or n == RECORD)]
        for name in unknown:
            run.unknown[str(folder / name)] = issues_quarantine.unknown_item(folder / name)
        if unknown:
            return False
        try:
            for name in (n for n in names if n.isdigit()):
                os.rmdir(name, dir_fd=wd.fd)
        except OSError as exc:
            if exc.errno not in (errno.ENOTEMPTY, errno.ENOTDIR):
                raise
            return False
        if RECORD in names:
            os.unlink(RECORD, dir_fd=wd.fd)
    folder.rmdir()
    return True


def _dispose(run: _Run, listed: Listed, repo_id: str) -> None:
    """役目を終えた一覧は、退避の記録、一覧のファイルの順に消す（途中で止まっても一覧のファイルから見つけられる）。"""
    if _disposal(run, listed, repo_id) == issues_decide.REMOVE and _remove_record_dir(run, listed):
        issues_ask.list_path(run.main, listed.list_id).unlink()


# --- 実行 -----------------------------------------------------------------------------------------------


def _candidates(run: _Run, listed: Listed, retry_tried: bool) -> list[QuarantineRow]:
    """条件を確かめ直す行（今の承認がある、確認済みと削除中の行）。`retry_tried` が偽なら、確かめられなかった行を除く。"""
    if listed.approval is None:
        return []
    wanted = (issues_decide.VERIFIED, issues_decide.PURGING)
    # 人が元へ戻すよう指示した行（戻す予定を記録した行）は消さない
    return [r for r in listed.rows.values() if r.state in wanted and r.restore_id is None and (retry_tried or not r.tried)]


def _drop_refused(run: _Run, listed: Listed, rows: Sequence[QuarantineRow], view: issues_ask.Standing) -> list[QuarantineRow]:
    """承認の後に同じ行（リポジトリ・作業場所・操作・パス・SHA-256 の組）を別の一覧で拒否された行を保留にし、残りを返す。

    退避の前（`cleanup --list`）と同じ判定を、消す直前にも行う。拒否と承認の時刻は、回答のロックの中で読み直した `view` を使う
    （スプリントとリポジトリごとに 1 回だけ読み、一覧ごとには読み直さない）。「削除中」の行は元の退避先の名前へ戻してから保留にする。"""
    if not rows or listed.approval is None:
        return list(rows)
    refused = issues_ask.refused_rows(view, listed.data, listed.approval.seq, run.main)
    for row in rows:
        if row.index in refused:
            _keep(run, listed, row, issues_decide.HELD, issues_decide.REFUSED)
    return [r for r in rows if r.index not in refused]


def _apply(run: _Run, listed: Listed, rows: Sequence[QuarantineRow], verdicts: Mapping[Any, issues_conditions.Verdict]) -> None:
    """確かめ直した結果で、消す・保留にする・確認済みのまま残す。"""
    found = {r.index: verdicts[(listed.list_id, r.index)] for r in rows}
    plan = issues_decide.purge_rows(rows, listed.approval, {i: v.result for i, v in found.items()})
    for row in plan.held:
        _keep(run, listed, row, issues_decide.HELD, str(found[row.index].reason))
    for row in plan.unknown:
        verdict = found[row.index]
        _keep(run, listed, row, issues_decide.VERIFIED, str(verdict.reason), tried=True)
        if verdict.detail is not None:
            run.items[(listed.list_id, row.index)]["detail"] = verdict.detail
            run.unread_tickets.append(listed.machine_id)
    for row in plan.delete:
        _delete_row(run, listed, row)


def _each(run: _Run, lists: Sequence[tuple[Listed, str]], step: Callable[[Listed, str], None]) -> list[tuple[Listed, str]]:
    """一覧ごとに `step` を行い、成功した一覧を返す。失敗した一覧は残し、ほかの一覧を続ける。"""
    done = []
    for listed, repo_id in lists:
        try:
            step(listed, repo_id)
        except (*_FAILURES, _Replaced, issues_ask.AskError) as exc:
            run.failed.append((listed.machine_id, exc))
            continue
        done.append((listed, repo_id))
    return done


def _settle_rows(run: _Run, listed: Listed) -> None:
    """「削除中」の行を進める。承認の無い行は、消さずに元の名前へ戻す。

    元へ戻す予定を記録した行（人が元へ戻すよう指示した行）は、文書が戻す前の名前にありうるので触れず、`restore` の再開に任せる。"""

    def purging() -> list[QuarantineRow]:
        return [r for r in listed.rows.values() if r.state == issues_decide.PURGING and r.restore_id is None]

    for row in purging():
        _settle(run, listed, row)
    if listed.approval is None:
        for row in purging():
            _keep(run, listed, row, issues_decide.VERIFIED, issues_decide.REFUSED)


def _process(run: _Run, lists: Sequence[tuple[Listed, str]], hub: Callable[[str], GitHub], retry_tried: bool) -> list[tuple[Listed, str]]:
    """行を進め、成功した一覧を返す。条件の確かめ直しは、扱うすべての一覧の行を集めてリポジトリごとに 1 回だけ照会する。"""
    live = _each(run, lists, lambda listed, _: _settle_rows(run, listed))
    wanted = {listed.list_id: _candidates(run, listed, retry_tried) for listed, _ in live}
    targets = [
        issues_conditions.Target((listed.list_id, r.index), listed.data["repo"], listed.source(r.index))
        for listed, _ in live
        for r in wanted[listed.list_id]
    ]
    verdicts = issues_conditions.check(hub, targets, issues_conditions.states_of(run.main))
    busy = [(listed, repo) for listed, repo in live if wanted[listed.list_id]]
    if not busy:
        return live
    done = _apply_locked(run, busy, wanted, verdicts)
    return [(listed, repo) for listed, repo in live if not wanted[listed.list_id] or listed.list_id in done]


def _apply_locked(
    run: _Run,
    busy: Sequence[tuple[Listed, str]],
    wanted: Mapping[str, list[QuarantineRow]],
    verdicts: Mapping[Any, issues_conditions.Verdict],
) -> set[str]:
    """消す候補の行と同じ組を拒否する回答とだけ直列にして、承認と拒否を読み直してから消す。成功した一覧の識別子を返す。

    ロックは一覧ごとに、その一覧の候補の行の区画だけを、その一覧を消し終えるまで持つ（後の一覧の区画を先に取らない）。
    区画を取ってから、その一覧のスプリントの承認と拒否を読む（取る前に届いた拒否も読める）。2 つ目からの一覧は、前に読んだ
    ものに、その後に足された事象だけを読み足す（全履歴を一覧ごとに読み直さない）。ほかの一覧の行の回答は、この一覧の処理を待たない。"""
    secret = issues_ask.refusal_secret(run.main)
    done: set[str] = set()
    read: list[issues_ask.Standing] = []

    def apply(listed: Listed, _repo: str) -> None:
        keys = list(issues_ask.row_refusal_keys(listed.data, secret))
        with issues_ask.RowLocks(run.main, [keys[r.index] for r in wanted[listed.list_id]]):
            view = issues_ask.read_standing(run.st, [listed.machine_id], read[0] if read else None)
            read[:] = [view]
            listed.approval = issues_decide.latest_approval(view.answers[listed.machine_id], listed.list_id, listed.sha256)
            rows = [listed.rows[r.index] for r in wanted[listed.list_id]]
            _apply(run, listed, _drop_refused(run, listed, rows, view), verdicts)

    for listed, repo in busy:
        if _each(run, [(listed, repo)], apply):
            done.add(listed.list_id)
    return done


def _finish(run: _Run, listed: Listed, repo_id: str) -> None:
    """消した記録を進捗の記録へ足してから、役目を終えた一覧を消す。"""
    _record_purged(run, listed, repo_id)
    _dispose(run, listed, repo_id)


def _needs_resume(run: _Run, listed: Listed, row: QuarantineRow) -> bool:
    """途中で止まった操作の続きを利用者が打つ必要のある行か。

    元へ戻す途中で止まった行（`restoring`。文書は退避先か、既に元のパスにある）と、記録が「退避前」のまま退避先に文書がある行
    （退避で移した直後に止まった行）である。"""
    if issues_decide.restoring(row):
        return True
    return row.state == issues_decide.PENDING and _ids(run, listed, row)[0] is not None


def _unfinished_items(run: _Run, lists: Sequence[tuple[Listed, str]]) -> dict[tuple[str, int], dict[str, Any]]:
    """`_needs_resume` の行の結果。戻す途中の行には続きから戻すコマンドを、退避で移した直後の行には退避先と戻す手順を載せる。"""
    out = {}
    for listed, _ in lists:
        for row in listed.rows.values():
            if _needs_resume(run, listed, row):
                out[(listed.list_id, row.index)] = issues_quarantine.item(listed, row, moved=True)
    return out


def _left_items(run: _Run, lists: Sequence[tuple[Listed, str]]) -> list[dict[str, Any]]:
    """この実行で進めた行と、退避先に残した行・見つからなかった行・途中で止まった操作の行・NDF が作ったと分からず残した名前。"""
    items = {**_unfinished_items(run, lists), **run.items}
    for listed, _ in lists:
        for row in listed.rows.values():
            if row.state in _REPORTED or row.state == issues_decide.VERIFIED:
                items.setdefault((listed.list_id, row.index), issues_quarantine.item(listed, row))
    return [items[k] for k in sorted(items)] + [run.unknown[k] for k in sorted(run.unknown)]


def _retry(main_dir: Path, machine_id: Optional[str], retries_of: Optional[str] = None) -> dict[str, Any]:
    """止まった後にもう一度実行するコマンド。別のディレクトリから打っても同じリポジトリを指すよう、`--cwd` に一覧の保存先のメインディレクトリを入れる。

    `retries_of` は、ほかの終わったスプリントの行も扱った実行（`include_retries`）で指定したスプリント。止まったのがそのスプリントなら
    `--with-retries` を付け、元と同じ対象をもう一度扱う。"""
    target = ("--due",) if machine_id is None else (model.MACHINE_FLAG, machine_id)
    more = (WITH_RETRIES,) if machine_id is not None and machine_id == retries_of else ()
    return result.command(TOOL, "--cwd", str(main_dir), "issues", "cleanup", "--purge", *target, *more)


def _unread_warnings(run: _Run, machine_id: Optional[str]) -> dict[str, Any]:
    """チケットの開閉を読めずに残した行があれば、続けるコマンドの警告を結果に足す項目で返す。

    確かめられなかった行（`tried`）は `--due` では進まないので、スプリントと `--with-retries` を指定する。"""
    if not run.unread_tickets:
        return {}
    sprint = machine_id or run.unread_tickets[0]
    command = text_view.command_line(_retry(run.main, sprint, sprint))
    return {"warnings": [f"チケットの開閉を読めずに残した文書がある。キーを入れた会話で次のコマンドを打つと続きから行う: {command}"]}


def _run_purge(run: _Run, hub: Callable[[str], GitHub], machine_id: Optional[str], include_retries: bool) -> dict[str, Any]:
    if machine_id is not None and not _ended_sprint(run, machine_id)[0]:
        raise issues_ask.AskError("precondition", f"スプリント {machine_id} は完了でも中止でもない。何も消していない")
    run.journal = _latest(issues_quarantine.read_journal(run.main))
    lists = _select_lists(run, machine_id, include_retries)
    _report(run, lists)  # 前の実行が報告を置く前に止まった行を、先に届ける
    live = _process(run, lists, hub, retry_tried=machine_id is not None)
    _report(run, lists, _purge_stop(run))
    before = len(run.failed)
    _each(run, live, lambda listed, repo_id: _finish(run, listed, repo_id))
    if before == 0 and run.failed:
        _report(run, [], _purge_stop(run))
    elif set(run.unknown) - run.delivered:
        _report(run, [])  # 一覧の片付けで見つけた、分からない名前を知らせる
    items = _left_items(run, lists)
    stop = _purge_stop(run)
    unread = _unread_warnings(run, machine_id)
    if stop is None:
        return result.result(TOOL, result.OK, f"完全な削除: 一覧 {len(lists)} 件、残した行を含めて {len(items)} 行", items=items, **unread)
    kind, detail, failed_machine = stop
    extra = {} if kind == "precondition" else {"next": _retry(run.main, failed_machine, run.retries_of)}
    # 止まった一覧のスプリント。完了・中止の後の削除（`issues_entry.purge_ended`）が、前に終わったスプリントの行で止まったときにそこを指す
    return result.stopped(TOOL, kind, detail, items=items, metrics={"machine_id": failed_machine}, **extra, **unread)


def report_stop(main_dir: Path, kind: str, detail: str, machine_id: Optional[str], retries_of: Optional[str] = None) -> None:
    """背景の起動（`--report-file`）が行を扱う前に止まったときに、停止理由ともう一度実行するコマンドを報告のファイルに書く。

    子の標準出力は捨てるので、書かなければ次の `next`・`work` に理由が届かない。報告も書けないときは、結果の JSON だけが理由を持つ。"""
    retry = text_view.command_line(_retry(main_dir, machine_id, retries_of))
    report = {"items": [], "status": result.STOPPED, "cause": causes.cause(kind, detail), "machine_id": machine_id, "retry": retry}
    with contextlib.suppress(OSError, places.PlaceError):  # noqa: NDF402 ファイル: 報告も書けないときは、結果の JSON が停止理由を持つ
        issues_quarantine.write_purge_report(main_dir, report)


class PurgeFlags(TypedDict, total=False):
    """`purge` の省ける指定。"""

    include_retries: bool
    report_file: bool
    lock_fd: Optional[int]


def purge(
    st: store.Store, main_dir: Path, hub: Callable[[str], GitHub], machine_id: Optional[str], **flags: Unpack[PurgeFlags]
) -> dict[str, Any]:
    """完了か中止になったスプリントの一覧の、確認済みで承認に合う文書を完全に削除する。

    `machine_id` があればそのスプリントの一覧だけ（契機に達していなければ `precondition`）、None なら続きの必要な一覧すべて。
    `include_retries` は、ほかの終わったスプリントの一時的に確かめられなかった行も確かめ直す。`report_file` は背景の起動で、
    利用者へ届ける結果をファイルに書く。`lock_fd` は呼び出し元から引き継いだ一覧の保存先のロックである。"""
    retries = flags.get("include_retries") is True
    run = _Run(st, main_dir, background=flags.get("report_file") is True, retries_of=machine_id if retries else None)
    try:
        with issues_quarantine.list_lock(main_dir, flags.get("lock_fd")):
            return _run_purge(run, hub, machine_id, retries)
    except (issues_ask.AskError, places.PlaceError) as exc:
        if run.background:  # 一覧のロックや保存先の前提で止まっても、背景の起動の利用者へ停止理由ともう一度実行するコマンドを届ける
            report_stop(main_dir, exc.kind, exc.detail, machine_id, run.retries_of)
        return result.stopped(TOOL, exc.kind, exc.detail)
    except durable_locks.StoreStopped as exc:
        out = exc.stopped(TOOL)
        if run.background:
            report_stop(main_dir, str(out["cause"]["kind"]), str(out["cause"]["detail"]), machine_id, run.retries_of)
        return out
    except _FAILURES as exc:
        detail = f"完全な削除の途中で止まった: {exc}"
        if run.background:
            with contextlib.suppress(OSError):  # noqa: NDF402 ファイル: 報告も書けないときは、結果の JSON が停止理由を持つ
                _report(run, [], ("interrupted", detail, machine_id))
        return result.stopped(TOOL, "interrupted", detail, next=_retry(main_dir, machine_id, run.retries_of))
