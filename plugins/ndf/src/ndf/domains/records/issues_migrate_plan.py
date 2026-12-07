"""`ndf records issues migrate` の移行の計画と、書く直前に確かめる人の承認（#5300 の決定 3。詳細設計の issues_cmd の migrate。Task 9）。

走査から、すぐ移す追跡しているファイル・承認済みの追跡していない文書・用語集の参照を直す前の移行の文書・設定の書き換えを決める
（`migration_batch`）。承認済みの行（文書と設定）は、書く実行では行の拒否の記録と排他してから確かめ直す（`Approvals.hold`）。ファイルは動かさない。
"""

from __future__ import annotations

import contextlib
import dataclasses
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.adapters.git import Git
from ndf.domains.records import glossary, issues_decide, issues_refs, issues_untracked
from ndf.domains.records.issues_decide import MigrateRecord, Move, MovedFile, UntrackedMove
from ndf.domains.records.issues_scan import scan

# 承認済みの一覧の行（一覧の識別子, 一覧のファイルの SHA-256, 行の番号）
RowRef = tuple[str, str, int]
# 設定の書き換えの承認を探す関数（作業場所, 書き換えるバージョンの設定の SHA-256 → 今の承認がある一覧の行。無ければ None）。
# 書く間は、その行を `hold` で拒否の記録と排他して確かめ直す
SettingsApproval = Callable[[Path, str], Optional[RowRef]]
# 承認済みの一覧の行を返す関数（作業場所 → 操作 `migrate` の今の承認がある一覧ごとの行。承認の古い順）
ApprovedRows = Callable[[Path], Sequence[Sequence[Mapping[str, Any]]]]
# 承認済みの行を書く間、その行の拒否の記録と排他し、今も承認がある行を返す関数（作業場所, 行 → 文脈。抜けるまで排他する）
Hold = Callable[[Path, Sequence[RowRef]], contextlib.AbstractContextManager[frozenset[RowRef]]]
# 移し終えた行を記録する関数（作業場所, 行。次の移行で同じ承認を使い回さない）
Consume = Callable[[Path, Sequence[RowRef]], None]


@contextlib.contextmanager
def _hold_nothing(_root: Path, _refs: Sequence[RowRef]) -> Iterator[frozenset[RowRef]]:
    """承認を確かめる手段が無いときの `hold`。どの行も承認が無いものとする（書かない）。"""
    yield frozenset()


def _consume_nothing(_root: Path, _refs: Sequence[RowRef]) -> None:
    return None


@dataclasses.dataclass(frozen=True)
class Approvals:
    """`migrate` が書く直前に確かめる人の承認。`settings` は設定の書き換え（操作 `settings`）の今の承認がある一覧の行を探す関数（書く間は `hold` でその行を確かめ直す）、`rows` は追跡していない文書と
    ステージした追加（操作 `migrate`）の承認済みの行、`gate` は追跡している設定の差分をスプリントの PR の承認ゲートで人が見ると
    確かめられたか（`issues_cmd.settings_gate`）。`hold` は行を書く間、その行の拒否の記録と排他して今の承認を確かめ直す関数（既定は
    どの行も承認しない）、`consume` は移し終えた行を記録する関数。"""

    settings: Optional[SettingsApproval] = None
    rows: Optional[ApprovedRows] = None
    gate: bool = False
    hold: Hold = _hold_nothing
    consume: Consume = _consume_nothing


def row_ref(row: Mapping[str, Any]) -> Optional[RowRef]:
    """承認の行の（一覧の識別子, 一覧のファイルの SHA-256, 行の番号）。無ければ None。"""
    list_id, sha, index = row.get("list_id"), row.get("list_sha256"), row.get("row")
    if isinstance(list_id, str) and isinstance(sha, str) and isinstance(index, int):
        return (list_id, sha, index)
    return None


@dataclasses.dataclass(frozen=True)
class Batch:
    """1 回の移行で行うこと。`extra` は 2 つ目のコミットで用語集の参照を直す、`ready` のほかの前の移行で移したファイル。"""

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


def _held_approvals(
    root: Path,
    approvals: Approvals,
    stack: Optional[contextlib.ExitStack],
    lists: Sequence[Sequence[Mapping[str, Any]]],
    settings: issues_refs.SettingsPlan,
) -> tuple[Sequence[Sequence[Mapping[str, Any]]], issues_refs.SettingsPlan]:
    """承認済みの一覧の行と設定の計画。書く実行（`stack` がある）では、文書の行と設定の書き換えの根拠の行をまとめて拒否の記録と
    排他してから今の承認を確かめ直し、残る行と、承認が残る設定の計画を返す（設定の承認が取り消されていれば書かない計画にする）。

    排他は `stack` を閉じるまで続く（承認を確かめてから文書を移し終え、設定を書き終えるまでの間に、拒否が確定しない）。1 回の
    `hold` でまとめて取る（同じ区画のロックを同じプロセスの中で 2 回取らない）。"""
    need = settings.approval if settings.commit or settings.write is not None else None
    if stack is None or not (lists or need):
        return lists, settings
    refs = [ref for rows in lists for r in rows if (ref := row_ref(r)) is not None] + ([need] if need is not None else [])
    ok = stack.enter_context(approvals.hold(root, refs))
    if need is not None and need not in ok:
        settings = issues_refs.unapproved_plan(issues_refs.settings_rel_of(root))
    return [[r for r in rows if row_ref(r) in ok] for rows in lists], settings


@dataclasses.dataclass(frozen=True)
class Target:
    """移す作業場所（`root`）と、その `HEAD`・メインディレクトリか・設定も書き換える指示（`with_settings`）。"""

    root: Path
    head: str
    in_main: bool
    with_settings: bool


def migration_batch(
    target: Target, record: Optional[MigrateRecord], approvals: Approvals, stack: Optional[contextlib.ExitStack]
) -> tuple[Batch, list[dict[str, Any]], Any]:
    """走査から、移すもの（`Batch`）と残す行を決める（決定 3 の移行の計画の 3 つの分類）。3 つ目は走査の結果。

    `stack` は書く実行で渡し、承認済みの行の排他をそこへ載せる（`--dry-run` は排他もオブジェクトの書き込みもしない）。"""
    root, head, in_main = target.root, target.head, target.in_main
    git = Git(root)
    found = scan(root, head=head)
    unmovable = dict(record.unmovable) if record else {}
    plan = issues_decide.migration_plan(
        found.files, in_main=in_main, unmovable=unmovable, occupied=found.occupied, links=found.links, irregular=found.irregular
    )
    history = record.history if record else ()
    awaiting = {r["path"]: r["target"] for r in plan.awaiting}
    ready_pairs = [(m.source, m.target) for m in plan.ready]
    settings = issues_refs.settings_plan(
        root, head, in_main=in_main, with_settings=target.with_settings, gate=approvals.gate, approved=approvals.settings
    )
    found_lists = approvals.rows(root) if awaiting and approvals.rows is not None else []
    lists, settings = _held_approvals(root, approvals, stack, found_lists, settings)
    pending = issues_untracked.Awaiting(awaiting, ready_pairs, history)
    untracked, bad = issues_untracked.approved_moves(root, git, lists, pending, write=stack is not None) if lists else ([], [])
    held = {u.source for u in untracked} | {b["path"] for b in bad}
    present_paths = found.occupied | {f.path for f in found.files}
    verified = issues_untracked.verified_moves(root, git, head, history, present_paths)
    rewritable = {**{v.source: v.target for v in verified}, **dict(ready_pairs), **{u.source: u.target for u in untracked}}
    writer, committed = _writer(root, git, head, in_main)
    refs = issues_decide.reference_rows(found.refs, rewritable, present_paths, writer=writer, committed=committed)
    left = [*plan.blocked, *(r for r in plan.awaiting if r["path"] not in held), *bad, *settings.rows, *refs]
    extra = tuple(v for v in verified if any(r.path == v.source for r in found.refs))
    return Batch(plan.ready, tuple(untracked), extra, settings, tuple(history), unmovable), left, found


@contextlib.contextmanager
def resume_hold(root: Path, git: Git, record: MigrateRecord, approvals: Approvals) -> Iterator[tuple[frozenset[str], frozenset[RowRef]]]:
    """もう一度実行するとき、残りを書き終えるまで、記録の文書の承認の行と、記録のコミットに載せた設定の書き換えの根拠の行を
    まとめて拒否の記録と排他する。（手元へ反映しない設定のパス, 今も承認がある文書の行）を渡す。

    設定は、承認ゲートでこの差分を人が見ると今も確かめられるか、移行の前のコミットの設定への個別の承認が今もあるときだけ反映する（C7）。"""
    rel = issues_refs.settings_rel_of(root)
    settled = not record.settings or approvals.gate
    need: Optional[RowRef] = None
    if not settled and approvals.settings is not None:
        sha = issues_refs.settings_sha(git, record.head, rel)
        need = approvals.settings(root, sha) if sha is not None else None
    rows = [u.approval for u in record.untracked if u.approval is not None]
    refs = rows + ([need] if need is not None else [])
    with approvals.hold(root, refs) if refs else contextlib.nullcontext(frozenset()) as ok:
        skip = frozenset() if settled or (need is not None and need in ok) else frozenset({rel})
        yield skip, frozenset(r for r in rows if r in ok)
