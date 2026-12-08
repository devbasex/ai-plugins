"""`ndf records issues migrate`（#5300 の決定 3。詳細設計の issues_cmd の migrate）。

worktree の `HEAD` にある旧い形のファイルを Issue ごとのディレクトリへ移す。利用者のインデックスを使わずに名前の変更だけの
コミットを作り（`commit_moves`）、ブランチ・利用者のインデックス・worktreeの順に新しい配置へ合わせる（`apply_moves`）。進み具合は作業場所の
追跡しない `.ndf/tmp/issues-migrate/` の記録に書き、もう一度実行すると続きから行う。
"""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import hashlib
import os
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.adapters.git import FULL_SHA, REGULAR_MODES, Git, GitError, main_worktree_of, repo_roots
from ndf.contracts import result
from ndf.core import issue_docs, places
from ndf.domains.records import issues_decide, issues_migrate_moves, issues_migrate_park, issues_refs, issues_untracked
from ndf.domains.records.issues_replace import recover_asides, replace_verified
from ndf.domains.records.issues_migrate_plan import Approvals, Batch, RowRef, Target, migration_batch, resume_hold, row_ref
from ndf.domains.records.issues_decide import MigrateRecord, Move, MovedFile, UntrackedMove
from ndf.domains.records.issues_scan import TOOL, ScanError
from ndf.domains.records.issues_migrate_record import (
    MIGRATE_DIR,
    RECORD,
    MigrateError,
    load_migrate_record as _load_record,
    migrate_lock as _migrate_lock,
    save_migrate_record as _save_record,
)


_MIGRATE_MESSAGE = "Refactor: issues/ の文書を Issue ごとのディレクトリへ移す（名前の変更だけ）"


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


def check_recorded_commits(git: Git, record: MigrateRecord, settings_rel: str) -> None:
    """記録のコミットが、記録の元の `HEAD` を親にした名前の変更だけのコミットと、その上の参照の書き換えだけのコミットか
    （`rewrite_base` があれば、2 つ目はその親の上の参照の書き換えだけのコミットか）。

    書き換えは、1 つ目のコミットのツリーと移動の組から求め直した期待する書き換えと一致を見る（`check_migration_commits`）。
    違えば `MigrateError`（何も変えない）。"""
    renamed = record.renamed
    first_ok = renamed == record.head or _renamed_ok(git, record)
    migration = _migration_of(git, record)
    if record.rewrite_base:  # 1 つ目が送り先に届いた後で作り直した 2 つ目は、その親のツリーから求め直した書き換えと照らす
        migration = dataclasses.replace(migration, renamed=record.rewrite_base)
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


def _renamed_ok(git: Git, record: MigrateRecord) -> bool:
    """1 つ目のコミットが、記録の元の `HEAD` を親にした、記録の組の名前の変更だけのコミットか。"""
    pairs = [(m.source, m.target) for m in record.moves]
    return git.run("rev-parse", f"{record.renamed}^@").split() == [record.head] and _renames_only(
        _diff_entries(git, record.head, record.renamed), pairs
    )


def check_renamed(git: Git, record: MigrateRecord) -> None:
    """1 つ目のコミット（名前の変更）が記録どおりか。違えば `MigrateError`。作り直した書き換えを探すとき、候補ごとでなく 1 回だけ使う。"""
    if record.renamed == record.head or record.legacy or not _renamed_ok(git, record):
        raise MigrateError(
            "precondition", f"移行の記録の名前の変更のコミット {record.renamed} が、記録の組の名前の変更だけのコミットでない"
        )


def check_rewrite_on(git: Git, record: MigrateRecord, parent: str, commit: str, settings_rel: str) -> None:
    """`commit` が、`parent` のツリーから求め直した参照の書き換えだけのコミットか（`check_recorded_commits` の 2 つ目と同じ照らし方）。
    違えば `MigrateError`、`parent` のツリーから書き換えを求められなければ `ScanError`。1 つ目は `check_renamed` で別に確かめる。"""
    migration = dataclasses.replace(_migration_of(git, record), renamed=parent)
    faults = issues_refs.check_migration_commits(migration, commit, settings=record.settings, settings_rel=settings_rel)
    if faults:
        raise MigrateError("precondition", f"{commit} が記録の組の参照の書き換えだけのコミットでない（{'; '.join(faults)}）")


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
        issues_migrate_moves.drop_file(str(lock))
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
    stuck = issues_migrate_moves.move_back(root, record)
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
    unmovable = {**record.unmovable, **{m.source: issues_migrate_moves.NOREPLACE_UNSUPPORTED for m in record.moves}}
    return MigrateRecord(
        record.head, record.commit, issues_decide.DONE, (), unmovable, root=record.root, ref=record.ref, renamed=record.commit
    )


def _rollback_preview(root: Path, record: MigrateRecord) -> dict[str, Any]:
    """`rolling_back` の記録での `--dry-run`。移す予定ではなく、戻す組（`noreplace_unsupported`）と戻せない組（`conflict`）を返す。"""
    stuck = issues_migrate_moves.stuck_sources(root, record)
    rows = [
        {"path": m.source, "target": m.target, "reason": "conflict" if m.source in stuck else issues_migrate_moves.NOREPLACE_UNSUPPORTED}
        for m in record.moves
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
        record = issues_migrate_moves.prepare_moves(root, record, movable) if movable else record
        refused = issues_migrate_moves.move_files(root, record, movable) if movable else []
    except OSError as exc:
        if not isinstance(exc, issues_migrate_moves.NoReplaceUnsupported) and exc.errno != errno.EXDEV:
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
    拒否された組は `awaiting_approval` で残し、前の実行が移し始めていれば両方のバージョンをそろえて元のパスへ戻す（戻せない組は
    記録に残して次の実行で続ける。`settle_denied`）。前の承認で
    両方のバージョンを移し終えた組は、承認が後で取り消されても片方のバージョンだけを戻さず、移し終えた組として扱う。"""
    if not moves:
        return issues_untracked.Outcome([], [], [])
    issues_migrate_park.recover_parked(root)  # 前の実行が一時の名前へ移した後に止まっていれば、元へ戻してから照らし直す
    refs = [m.approval for m in moves if m.approval is not None]
    holding = contextlib.nullcontext(step.confirmed) if step.confirmed is not None else step.approvals.hold(root, refs)
    with holding as ok:
        allowed = [m for m in moves if m.approval is not None and m.approval in ok]
        denied = [m for m in moves if m.approval is None or m.approval not in ok]
        writers = issues_untracked.Writers(
            _publish_index,
            lambda a, b, sha: issues_migrate_park.move_untracked_file(root, a, b, sha),
            lambda a, b, sha, body: issues_migrate_park.move_untracked_back(root, a, b, sha, body),
        )
        settled, stuck = issues_untracked.settle_denied(root, git, denied, writers)
        denied = [m for m in denied if m not in settled]
        got = issues_untracked.move_approved(root, git, allowed, writers, held=denied)
        step.approvals.consume(root, [m.approval for m in got.moved if m.approval is not None])
    rows = [{"path": m.source, "target": m.target, "reason": "awaiting_approval"} for m in denied]
    # 旧いパスへ戻せなかった組は、移行の記録に残して次の実行で戻し直す（両方のバージョンの状態を記録から確かめられるようにする）
    pending = [*got.pending, *(m for m in stuck if m not in got.pending)]
    return issues_untracked.Outcome([*settled, *got.moved], got.left + rows, pending)


def _history_after(git: Git, record: MigrateRecord, moved: Sequence[UntrackedMove]) -> tuple[tuple[str, str, str], ...]:
    """移し終えたファイルの履歴に、この移行で移したもの（移し先の移し終えたときの中身の SHA-256）を足す。"""
    blobs = git.blobs(*(f"{record.commit}:{m.target}" for m in record.moves)) if record.moves else []
    head = [(m.source, m.target, hashlib.sha256(b).hexdigest()) for m, b in zip(record.moves, blobs) if b is not None]
    return issues_decide.merged_history(record.history, [*head, *((u.source, u.target, str(u.digest)) for u in moved)])


def _drop_pairs(record: MigrateRecord, skipped: set[str], stage: str) -> MigrateRecord:
    """`skipped` の組を、移す組・i ノード・付け替えた組のすべてから外した記録（次の実行の `_record_fault` が読めるようにそろえる）。"""
    return dataclasses.replace(
        record,
        stage=stage,
        moves=tuple(m for m in record.moves if m.source not in skipped),
        inodes={k: v for k, v in record.inodes.items() if k not in skipped},
        indexed=tuple(p for p in record.indexed if p not in skipped),
    )


def _finish_rollback(root: Path, git: Git, record: MigrateRecord) -> list[dict[str, str]]:
    done = _roll_back(root, git, record)
    _save_record(root, done)
    return [{"path": m.source, "target": m.target, "reason": issues_migrate_moves.NOREPLACE_UNSUPPORTED} for m in record.moves]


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


def _check_scanned_checkout(git: Git, run: "_Run") -> None:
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
    resumed = _Resumed(None, record, (), [])
    if record is not None and not steps and _untracked_only(record) and ref == record.ref:
        # 先に移した文書の参照を直すコミットを保存する前に止まっていた。移し終えた文書をコミットの段階へ引き渡す
        resumed = _Resumed(None, record, (*record.carried, *record.untracked), [])
    if record is not None and steps and steps[0] != "build":
        resumed = _resume_recorded(root, git, record, steps, dry_run=dry_run, approvals=approvals)
        if resumed.report is not None:
            return resumed.report
    return _migrate_batch(_Run(root, head, ref, in_main, approvals), resumed, dry_run=dry_run, with_settings=with_settings)


@dataclasses.dataclass(frozen=True)
class _Resumed:
    """前の移行を続けた結果。`report` があれば、それを結果として終える。`carried` はコミットの段階へ引き渡す、移し終えた文書。"""

    report: Optional[dict[str, Any]]
    record: Optional[MigrateRecord]
    carried: tuple[UntrackedMove, ...]
    left: list[dict[str, Any]]


def _resume_recorded(root: Path, git: Git, record: MigrateRecord, steps: Sequence[str], *, dry_run: bool, approvals: Approvals) -> _Resumed:
    """記録の段階から前の移行を続ける。追跡していない文書を先に移す段階で止まっていたら、移し終えた文書をコミットの段階へ引き渡す。"""
    check_recorded_commits(git, record, issues_refs.settings_rel_of(root))
    if dry_run:
        if steps == ("rollback",):
            return _Resumed(_rollback_preview(root, record), record, (), [])
        return _Resumed(_migrate_report(root, [*record.moves, *map(_as_move, record.untracked)], [], dry_run=True), record, (), [])
    with resume_hold(root, git, record, approvals) as (skip, confirmed):
        left = apply_moves(root, record, steps, approvals, skip=skip, confirmed=confirmed)
    if not _untracked_only(record):
        return _Resumed(_resume_report(root, record, left), record, (), left)
    # 追跡していない文書を先に移す段階で止まっていた。移し終えた文書を指す参照を直すコミットの段階へ続ける
    after = _load_record(root)
    if after is not None and after.stage != issues_decide.DONE:
        return _Resumed(_migrate_report(root, [], left), after, (), left)  # 移せなかった組に依存する書き換えが残った。次の実行で続ける
    return _Resumed(None, after, (*after.carried, *after.untracked) if after is not None else (), left)


def _migrate_batch(run: _Run, resumed: _Resumed, *, dry_run: bool, with_settings: bool) -> dict[str, Any]:
    """走査して移す組を求め、追跡していない文書を移してから名前の変更と参照の書き換えのコミットを作って当てる。"""
    root, git = run.root, Git(run.root)
    with contextlib.ExitStack() as stack:
        target = Target(root, run.head, run.in_main, with_settings)
        batch, left, found = migration_batch(target, resumed.record, run.approvals, None if dry_run else stack)
        left = [*resumed.left, *left]
        # 引き渡すのは、今も移し終えたままの組だけ（中断の間に移し元を作り直した・移し先を消した・編集した・移し先に別の文書を
        # 作った組のリンクを書き換えない）。走査の結果で確かめ、git を起動し直さない
        present = found.occupied | {f.path for f in found.files}
        carried = tuple(issues_untracked.still_moved(root, resumed.carried, found.staged, present))
        if found.unmerged and (batch.ready or batch.untracked):
            raise MigrateError(
                "precondition", f"インデックスに未解決の競合がある。解消してからもう一度実行する: {', '.join(sorted(found.unmerged))}"
            )
        acting = batch.ready or batch.untracked or batch.extra or carried or batch.settings.commit or batch.settings.write
        if dry_run or not acting:
            return _migrate_report(root, [*map(_as_move, carried), *batch.ready, *map(_as_move, batch.untracked)], left, dry_run=dry_run)
        _check_scanned_checkout(git, run)  # 走査の間にブランチを切り替えていれば、切り替えた先の文書とインデックスを動かさない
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


def _stop_unsupported(run: _Run, batch: Batch, left: list[dict[str, Any]], carried: Sequence[UntrackedMove]) -> list[dict[str, Any]]:
    """上書きしない名前の変更を使えない。何も移さずに記録を `done` で保存し、移す予定の組を残した行として足した `left` を返す。

    先に移した文書（`carried`）は残し、次の実行で参照を直すコミットの段階へ引き渡す。"""
    ready, unsupported = batch.ready, issues_migrate_moves.NOREPLACE_UNSUPPORTED
    unmovable = {**batch.unmovable, **{m.source: unsupported for m in ready}}
    stopped = MigrateRecord(
        run.head,
        run.head,
        issues_decide.DONE,
        (),
        unmovable,
        root=str(run.root),
        ref=run.ref,
        renamed=run.head,
        history=batch.history,
        carried=tuple(carried),
    )
    _save_record(run.root, stopped)
    return [*left, *({"path": m.source, "target": m.target, "reason": unsupported} for m in (*ready, *batch.untracked))]


def _build_and_apply(
    run: _Run, batch: Batch, left: list[dict[str, Any]], carried: Sequence[UntrackedMove]
) -> tuple[list[Move], list[dict[str, Any]]]:
    """追跡していない文書を先に移し、その後に名前の変更と参照の書き換えのコミットを作って記録し、ブランチ・インデックス・worktree へ当てる。
    （移した組, 残した行）を返す。

    追跡していない文書を先に移すのは、実際に移し終えた文書（とその中身の SHA-256）を見てから、それを指す用語集の参照と相対リンクを
    コミットへ載せるためである（移せなかった文書を指す参照をコミットに残さない）。`carried` は前の実行が先に移し終えた文書。
    メインディレクトリではコミットを作らず、追跡していない文書だけを移す。"""
    git, root, head, ready = Git(run.root), run.root, run.head, batch.ready
    if any(m.worktree for m in ready) and not issues_migrate_moves.noreplace_usable(root, ready):
        return [], _stop_unsupported(run, batch, left, carried)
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
            recover_asides(root)  # 前の実行が置き換えのために退避した後に止まっていれば、元へ戻してから照らし直す
            got = _run_migrate(root, in_main=in_main, dry_run=False, with_settings=with_settings, approvals=approvals)
            return _write_source(root, approvals, got)
    except ScanError as exc:
        return result.stopped(TOOL, exc.kind, exc.detail)
    except GitError as exc:
        return result.stopped(TOOL, "precondition", f"git の操作に失敗した: {exc}")
    except OSError as exc:
        return result.stopped(TOOL, "interrupted", f"移行の途中で止まった。もう一度実行すると続きから行う: {exc}")
