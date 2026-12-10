"""`ndf records issues check`・`migrate` のエントリポイント（#5300 の決定 3・4。詳細設計の issues_cmd）。

`check` は、作業場所の `issues/` の走査（`issues_scan`）と GitHub の Issue（管理先が Redmine のリポジトリではチケット）の開閉を読み、`issues_decide` へ渡して、閉じた Issue の
文書と旧い形のファイルを知らせる。何も書き換えない。開閉を読めなかったときは読めなかったことを知らせ、文書が残っていないとは言わない。
`migrate` は `issues_migrate` に、人に聞く一覧の `propose` と回答の `answer` は `issues_ask` に、追跡していないファイルの退避は
`issues_cleanup` に、退避した文書の完全な削除は `issues_purge` にある（`cleanup`・`purge`・`due_lists` はここから呼ぶ）。
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import os
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional, TypeVar

from ndf import cli
from ndf.adapters import github
from ndf.adapters.git import Git, GitError
from ndf.adapters.github import GitHub, GitHubError
from ndf.contracts import result
from ndf.contracts import internal
from ndf.core import branch_strategy, durable_locks, issue_docs, places, tracker
from ndf.domains.release import route_decide
from ndf.domains.records import issues_ask, issues_conditions, issues_decide, issues_migrate, issues_refs
from ndf.domains.records.issues_cleanup import cleanup_list as cleanup
from ndf.domains.records.issues_cleanup import RestoreOrder, restore_row
from ndf.domains.records.issues_migrate import migrate
from ndf.domains.records.issues_purge import WITH_RETRIES, due_lists, ended_targets, purge, report_stop
from ndf.domains.records.issues_migrate_record import load_migrate_record
from ndf.domains.records.issues_scan import TOOL, ScanError, glossary_settings, scan
from ndf.domains.tickets.read import ClosedStates
from ndf.progress import model, stages, store


def issue_states(hub: GitHub, numbers: Iterable[int]) -> tuple[dict[int, bool], frozenset[int]]:
    """番号ごとの閉じているかを `aliased_partial` 1 回で読み、読めなかった番号も返す（読めた分は途中の失敗でも失わない）。"""
    wanted = sorted(set(numbers))
    if not wanted:
        return {}, frozenset()
    got, unread = hub.aliased_partial({str(n): issues_conditions.issue_selection(n) for n in wanted})
    missed = {int(name) for u in unread for name in u.names}
    closed: dict[int, bool] = {}
    for n in wanted:
        state = None if n in missed else issues_conditions.closed_of(got[str(n)])
        if state is None:
            missed.add(n)
        else:
            closed[n] = state
    return closed, frozenset(missed)


def repo_hub(root: Path) -> GitHub:
    """`root` のリモートの GitHub。テストが差し替える。"""
    return GitHub(Git(root).remote_repo(), github.client())


def named_hub(repo: str) -> GitHub:
    """`<所有者>/<リポジトリ>` の GitHub。テストが差し替える。"""
    return GitHub(repo, github.client())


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


def _hub_states(h: GitHub, numbers: set[int]) -> ClosedStates:
    try:
        return ClosedStates(*issue_states(h, numbers), None)
    except GitHubError:
        return ClosedStates({}, frozenset(numbers), None)


class _Reader(NamedTuple):
    """作業場所の番号の読み取り先。`key` が同じ作業場所の番号は 1 回で読む。"""

    key: str
    read: Callable[[set[int]], ClosedStates]


def _ticket_readers(roots: Iterable[Path]) -> dict[Path, _Reader]:
    """管理先が Redmine の作業場所の読み取り先（メインディレクトリごとに 1 つ）。管理先は作業場所ごとに、そのメインディレクトリの設定で決める。"""
    found: dict[Path, _Reader] = {}
    for root in roots:
        main = tracker.redmine_main(root)
        states = None if main is None else issues_conditions.states_of(main)
        if states is not None:
            found[root] = _Reader(f"{tracker.REDMINE}:{main}", states)
    return found


def _repo_states(dirs: dict[Path, list[issues_decide.IssueDir]], readers: dict[Path, _Reader]) -> dict[str, ClosedStates]:
    """読み取り先ごとの、Issue の開閉と読めなかった番号。読み取り先ごとに 1 回だけ読み、全体が失敗したら全部の番号を読めなかったことにする。"""
    numbers: dict[str, set[int]] = {}
    for root, reader in readers.items():
        for d in dirs[root]:
            numbers.setdefault(reader.key, set()).update(d.numbers)
    return {key: next(r for r in readers.values() if r.key == key).read(wanted) for key, wanted in numbers.items()}


def _report(items: list[dict[str, Any]], unread: frozenset[int], reasons: Sequence[str] = ()) -> dict[str, Any]:
    """行と読めなかった番号から結果 JSON を組む（状態と停止理由は `issues_decide.verdict` が決める）。

    `reasons` は、チケットを読めなかった理由と直し方（管理先が Redmine の作業場所の番号を読めたか、無ければ空）。"""
    status, cause = issues_decide.verdict(items, unread)
    detail = "、".join(f"{c} {n} 件" for c, n in Counter(i["category"] for i in items).items())
    if cause is None:
        return result.result(TOOL, status, "閉じた Issue の文書も旧い形の文書も残っていない")
    if unread and reasons:
        why = "。".join(dict.fromkeys(reasons))
        return result.stopped(
            TOOL,
            "precondition",
            f"チケット {len(unread)} 件の開閉を Redmine から読めなかったので、閉じたチケットの文書が残っていないとは言えない（{detail}）。{why}",
            items=items,
        )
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
    管理先が Redmine の作業場所の番号はチケットから読み、その作業場所の GitHub は作らない。
    """
    try:
        scans = {root: scan(root) for root in roots}
        dirs = {root: issues_decide.issue_dirs(scans[root].files) for root in roots}
        readers = _ticket_readers(roots)
        hubs = _hubs({root: found for root, found in dirs.items() if root not in readers}, hub)
    except ScanError as exc:
        return result.stopped(TOOL, exc.kind, exc.detail)
    except GitError as exc:
        return result.stopped(TOOL, "precondition", f"作業場所のリモートを読めない: {exc}")
    readers.update({root: _Reader(_repo_key(h), functools.partial(_hub_states, h)) for root, h in hubs.items()})
    states = _repo_states(dirs, readers)
    items: list[dict[str, Any]] = []
    unread: set[int] = set()
    for root in roots:
        key = readers[root].key if root in readers else ""
        closed, missed, _ = states[key] if key in states else ClosedStates({}, frozenset(), None)
        items += issues_decide.legacy_items(scans[root].files, scans[root].refs, str(root), scans[root].globs)
        items += issues_decide.stale_items(dirs[root], closed, missed, str(root))
        unread |= {n for d in dirs[root] for n in d.numbers if n in missed or n not in closed}
    return _report(items, frozenset(unread), [s.reason for s in states.values() if s.reason is not None])


def settings_gate(root: Path, st: Optional[store.Store], machine: Optional[str]) -> bool:
    """移行の 2 つ目のコミットの追跡している設定の差分を、マージの前にスプリントの PR の承認ゲートで人が見ると確かめられるか（決定 3）。

    `machine`（`NDF_MACHINE_ID`）のスプリントが進捗の保存先にあり完了でも中止でもない、文脈の worktree が `root` で今のブランチが
    スプリントのブランチ、PR の記録があるか PR を作る工程がある、承認ゲート `release` を持つ工程がまだ始まっていない（これから通る
    承認ゲートで、この差分を含む PR を人が見る。始まった・終えた工程のゲートは、この後の差分を見たと言えない）、ブランチ運用の
    設定で承認の対象がスプリントの PR 自身（本番の PR を兼ねる）でマージ先が本番ブランチ、のすべてを既存の記録だけで確かめたときだけ真。
    GitHub は読まない。スプリントの外の直接の実行と、どれかを読めないときは偽（設定の差分は操作 `settings` の一覧で人の承認を求める。C7）。"""
    if st is None or not machine:
        return False
    try:
        strategy = branch_strategy.load(root)
        with store.transaction(st) as conn:
            sp = issues_ask.sprint_facts(conn, machine)
            if sp is None:
                return False
            rev, saved = store.read_definition(conn, machine)
            rows = model.fold(store.read_events(conn, machine), rev)
        snap = stages.snapshot_from(internal.read_record(internal.STAGE_SNAPSHOT, saved))
        _, branch = issues_migrate.head_and_ref(Git(root))
    except (branch_strategy.StrategyError, GitError, model.Refused, internal.InternalError, KeyError, ValueError, OSError):  # noqa: NDF401 ファイル: 確かめられないときは個別の承認を求める側へ倒す
        return False
    ctx = sp.context
    same_place = not issues_ask.ended(sp) and ctx.get("worktree") == str(root) and f"refs/heads/{ctx.get('branch')}" == branch
    return issues_decide.settings_gate_holds(
        own_diff=not route_decide.route_of(strategy).release_pr
        and strategy.approval_via != route_decide.Merger.REVIEW,  # 経路は gate か review
        sprint_target=strategy.pr_target("sprint"),
        production=strategy.production,
        gate_ahead=any(_RELEASE_GATE in s.gates and (s.name not in rows or rows[s.name].state == "pending") for s in snap.stages),
        pr_known=isinstance(ctx.get(_PR_KEY), int) or any(_PR_KEY in (*s.outputs, *s.optional_outputs) for s in snap.stages),
        same_place=same_place,
    )


# 本番系へ届く操作の承認ゲートと、スプリントの PR の番号の文脈のキー（`contracts/workflow/progress.json`・`context.schema.json`）
_RELEASE_GATE, _PR_KEY = "release", "pr"


def _read_store(main: Path, read: Callable[[store.Store], Any], default: Any) -> Any:
    """進捗の保存先から読む。保存先がまだ無い・一覧を読めないときは `default`（承認は無いものとする）。"""
    try:
        return _with_store(main, read)
    except (store.StoreNotReady, issues_ask.AskError):
        return default


def approvals(where: Path, machine: Optional[str] = None, opened: Optional[store.Store] = None) -> issues_migrate.Approvals:
    """`migrate` が書く直前に確かめる人の承認を、メインディレクトリの一覧と進捗の記録から読む関数と、設定のゲートの判定。

    `machine` は設定のゲートを確かめるスプリント（省けば `NDF_MACHINE_ID`）。`opened` を渡せば、承認の読み出しにその保存先を使う
    （再開のエントリポイントの計画が、実行の `migrate` と同じ承認を読む。決定 3）。
    `hold` は書く間だけ、行の拒否の記録と排他して今の承認を確かめ直す（片付けと同じ区画のロック）。`consume` は移し終えた行を
    リポジトリの記録へ書く（次の移行で同じ承認を使い回さない）。"""
    main = places.main_dir(where)
    machine = machine or os.environ.get("NDF_MACHINE_ID")

    def read(work: Callable[[store.Store], Any], default: Any) -> Any:
        if opened is None:
            return _read_store(main, work, default)
        try:
            return work(opened)
        except issues_ask.AskError:
            return default

    def settings(root: Path, sha256: str) -> Optional[issues_ask.RowRef]:
        return read(lambda st: issues_ask.settings_approval(st, main, root, sha256), None)

    def rows(root: Path) -> list[list[dict[str, Any]]]:
        return list(read(lambda st: issues_ask.approved_rows(st, main, root, "migrate"), []))

    @contextlib.contextmanager
    def hold(_root: Path, refs: Sequence[issues_ask.RowRef]) -> Iterator[frozenset[issues_ask.RowRef]]:
        with contextlib.ExitStack() as stack:
            try:
                st = stack.enter_context(_opened_store(main))
                ok = stack.enter_context(issues_ask.holding(st, main, refs)) if refs else frozenset()
            except (store.StoreNotReady, issues_ask.AskError, durable_locks.StoreStopped):
                ok = frozenset()  # 承認を確かめられないときは書かない
            yield ok

    def consume(_root: Path, refs: Sequence[issues_ask.RowRef]) -> None:
        if refs:
            _with_store(main, lambda st: issues_ask.record_migrated(st, main, refs))

    gate = bool(read(lambda st: settings_gate(where, st, machine), False))
    return issues_migrate.Approvals(settings=settings, rows=rows, gate=gate, hold=hold, consume=consume)


# 背景の完全な削除に渡す引数（再開のエントリポイント `issues_entry` も同じ名前で起動する）
REPORT_FILE, LOCK_FD = "--report-file", "--lock-fd"
# `needs_scan` の結果: 何も無い・前の移行の続きがある・走査して計画を作る
NOTHING, RESUME, SCAN = "nothing", "resume", "scan"


def needs_scan(root: Path) -> tuple[str, Optional[issues_decide.MigrateRecord]]:
    """再開のエントリポイントで移行の計画を作る必要があるかを、安く読める物だけで決める（`git ls-files` も文書の本文も読まない）。

    読むのは、作業場所の移行の記録・`issues/` の直下の名前・用語集の参照・設定の対象パスだけである。段階が `done` でない移行の
    記録があれば（`resume`, 記録）、旧い形の名前か旧い形を指す参照・対象パスがあれば `scan`、どれも無ければ `nothing`。
    読めなければ `ScanError`（移行の記録が壊れているときは `MigrateError`）。"""
    record = load_migrate_record(root)
    if record is not None and record.stage != issues_decide.DONE:
        return RESUME, record
    top = root / issue_docs.folder()
    names = os.listdir(top) if top.is_dir() else []
    if any(issue_docs.legacy_parts(f"{issue_docs.folder()}/{n}") is not None for n in names):
        return SCAN, record
    refs, _globs = glossary_settings(root)
    if any(issue_docs.legacy_parts(r.path) is not None for r in refs):
        return SCAN, record
    settings = root / issues_refs.settings_rel_of(root)
    if settings.is_file() and issues_refs.renewed(settings.read_bytes()) is not None:
        return SCAN, record
    return NOTHING, record


class MigrationRows(NamedTuple):
    """`migrate --dry-run` の結果の行の分類。`ready` はすぐ移せる、`awaiting` は人の承認待ち、`blocked` は移せない。
    `with_settings` は `--with-settings` を付ければ設定も書ける。`settings_awaiting` は設定の書き換えが操作 `settings` の承認待ちの行。"""

    ready: list[dict[str, Any]]
    awaiting: list[dict[str, Any]]
    blocked: list[dict[str, Any]]
    with_settings: bool
    settings_awaiting: list[dict[str, Any]]


def _left_reason(item: dict[str, Any]) -> Optional[str]:
    return str(item["reason"]) if "reason" in item else None


def migration_rows(got: dict[str, Any]) -> MigrationRows:
    """`migrate --dry-run` の結果を、再開のエントリポイントが次の手を決める分類にする。"""
    rows = MigrationRows([], [], [], False, [])
    with_settings = False
    for item in got["items"] if "items" in got else []:
        if item["category"] == "moved":
            rows.ready.append(item)
            continue
        if item["category"] != "left":
            continue
        reason = _left_reason(item)
        if reason == issues_refs.WITH_SETTINGS:
            with_settings = True
        elif reason == _AWAITING:
            rows.awaiting.append(item)
        elif reason == issues_refs.SETTINGS_UNAPPROVED:
            rows.settings_awaiting.append(item)
        else:
            rows.blocked.append(item)
    return rows._replace(with_settings=with_settings)


def left_items(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """移行の計画の残す行を、結果の `items` の形にする。"""
    return [{"category": "left", **r} for r in rows]


# 移行の計画の残す行の理由のうち、人の承認待ち（`issues_decide.migration_plan`）
_AWAITING = "awaiting_approval"


def _machine_args(machine: Optional[str]) -> tuple[str, ...]:
    return (model.MACHINE_FLAG, machine) if machine else ()


def migrate_command(root: Path, *, with_settings: bool, machine: Optional[str] = None) -> dict[str, Any]:
    """作業場所 `root` を移す `migrate` のコマンド（`next` に入れる値）。`machine` は計画で承認と設定のゲートを読んだスプリント。"""
    flags = ("--with-settings",) if with_settings else ()
    return result.command(TOOL, "issues", "migrate", "--root", str(root), *flags, *_machine_args(machine))


def propose_command(root: Path, paths: Sequence[str], machine: Optional[str] = None, operation: str = "migrate") -> dict[str, Any]:
    """移行か設定の書き換えの承認待ちを人に聞く一覧へ保存する `propose` のコマンド（`next` に入れる値）。

    `propose` はスプリントを `--machine` か `NDF_MACHINE_ID` で受けるので、駆動しているスプリントを `--machine` で渡す。"""
    listed = [arg for p in paths for arg in ("--path", p)]
    return result.command(TOOL, "issues", "propose", "--operation", operation, "--root", str(root), *_machine_args(machine), *listed)


def _migrate_cmd(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    where = (args.root or root).resolve()
    env = os.environ.get("NDF_MACHINE_ID")
    if args.machine and env and args.machine != env:
        return result.stopped(TOOL, "precondition", f"{model.MACHINE_FLAG} {args.machine} と NDF_MACHINE_ID {env} が違うスプリントを指す")
    return migrate(where, dry_run=args.dry_run, with_settings=args.with_settings, approvals=approvals(where, args.machine))


def _check(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    return check([r.resolve() for r in args.root] if args.root else [root], repo_hub)


def _path_pairs(values: Iterable[str], flag: str) -> dict[str, str]:
    """`<元のパス>=<値>` の並びを辞書にする。`=` が無ければ `AskError`（invalid）。"""
    out: dict[str, str] = {}
    for v in values:
        path, sep, value = v.partition("=")
        if not sep or not path or not value:
            raise issues_ask.AskError("invalid", f"{flag} は <元のパス>=<値> の形で渡す: {v!r}")
        out[path] = value
    return out


_T = TypeVar("_T")


def _with_store(root: Path, work: Callable[[store.Store], _T]) -> _T:
    """進捗の保存先（`NDF_PROGRESS_DB`、無ければチェックアウトの SQLite）を開いて `work` を打つ。"""
    with _opened_store(root) as st:
        return work(st)


def _opened_store(root: Path) -> contextlib.AbstractContextManager[store.Store]:
    state = places.prepare(places.STATE, root)
    return store.open_existing(store.default_url(state), state)


def _propose_cmd(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    where = (args.root or root).resolve()
    try:
        dest, ver = _path_pairs(args.destination, "--destination"), _path_pairs(args.destination_version, "--destination-version")
    except issues_ask.AskError as exc:
        return result.stopped(TOOL, exc.kind, exc.detail)
    req = issues_ask.Proposal(args.operation, args.path, dest, ver, args.machine, os.environ.get("NDF_MACHINE_ID"))
    return _with_store(where, lambda st: issues_ask.propose_list(st, where, req, hub=named_hub))


def _answer_cmd(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    main = places.main_dir(root)
    reply = issues_ask.Reply(args.list, args.sha256, args.value, args.by, args.via, args.answer_id)
    env = os.environ.get("NDF_MACHINE_ID")
    return _with_store(main, lambda st: issues_ask.answer(st, reply, machine_env=env, main_dir=main))


def _cleanup_misuse(args: argparse.Namespace) -> Optional[str]:
    """`cleanup` の引数の組の誤り。`--list`（退避）と `--purge`（完全な削除）は、受ける引数が違う。"""
    targets = (args.machine is not None) + args.due
    if args.purge:
        if targets != 1:
            return "--purge には --machine か --due のどちらか 1 つを渡す"
        return "--with-retries は --machine と一緒に渡す" if args.with_retries and args.machine is None else None
    if targets or args.report_file or args.lock_fd is not None or args.with_retries:
        return "--machine・--due・--report-file・--lock-fd・--with-retries は --purge と一緒に渡す"
    return None


def _cleanup_cmd(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    wrong = _cleanup_misuse(args)
    if wrong is not None:
        return result.stopped(TOOL, "invalid", wrong)
    main = places.main_dir(root)
    if not args.purge:
        return _with_store(main, lambda st: cleanup(args.list, st=st, main_dir=main, hub=named_hub))
    try:
        return _with_store(
            main,
            lambda st: purge(
                st, main, named_hub, args.machine, include_retries=args.with_retries, report_file=args.report_file, lock_fd=args.lock_fd
            ),
        )
    except Exception as exc:
        # 背景の起動は標準出力を捨てるので、保存先を開けずに止まったときの停止理由も報告のファイルで次の next・work へ届ける
        if args.report_file:
            detail = exc.detail if isinstance(getattr(exc, "detail", None), str) else type(exc).__name__
            retries_of = args.machine if args.with_retries else None
            report_stop(main, "precondition", f"完全な削除を始められなかった: {detail}", args.machine, retries_of)
        raise


def _restore_cmd(args: argparse.Namespace, root: Path) -> dict[str, Any]:
    main = places.main_dir(root)
    order = RestoreOrder(args.by, args.via, args.answer_id)
    return _with_store(main, lambda st: restore_row(args.list, args.row, order, st=st, main_dir=main))


def _add_cleanup_parser(issues: Any) -> None:
    """`issues cleanup` の引数を登録する（#5300 の決定 5）。

    退避は `cleanup --list <ID>`、完全な削除は `cleanup --purge --machine <ID>` か `cleanup --purge --due` で、`--report-file` と
    `--lock-fd` は完全な削除にだけ足せる。引数のスキーマにも同じ組を表す（`ndf_one_of` の 2 つの組と `ndf_requires`）。"""
    c = issues.add_parser("cleanup")
    what = c.add_mutually_exclusive_group(required=True)
    listed = what.add_argument(
        "--list",
        help="退避するときに渡す、承認した一覧の識別子（cleanup --list <ID>）。追跡していないファイルを退避して中身を確かめる。"
        "--purge・--machine・--due とは一緒に渡さない",
    )
    purge = what.add_argument(
        "--purge",
        action="store_true",
        help="完全に削除するときに渡す（cleanup --purge --machine <ID> か cleanup --purge --due）。完了か中止になったスプリントの、"
        "退避した文書を完全に削除する。--list とは一緒に渡さない",
    )
    target = c.add_mutually_exclusive_group()
    machine = target.add_argument(
        model.MACHINE_FLAG,
        help="--purge と一緒に渡す（--due とどちらか一方）。--with-retries を省くと、指定したスプリントの一覧だけを扱う。"
        "付けると、削除の再試行が必要な一覧を持つほかの完了・中止済みスプリントも削除処理の対象にする",
    )
    due = target.add_argument(
        "--due", action="store_true", help="--purge と一緒に渡す（--machine とどちらか一方）。続きの必要な一覧をすべて扱う"
    )
    report = c.add_argument(
        REPORT_FILE, action="store_true", help="--purge と一緒にだけ渡せる。残した行と停止理由をファイルに書く（背景の起動）"
    )
    lock = c.add_argument(LOCK_FD, type=int, help="--purge と一緒にだけ渡せる。呼び出し元が取って引き継いだ一覧の保存先のロックの記述子")
    retries = c.add_argument(
        WITH_RETRIES,
        action="store_true",
        help="--purge --machine と一緒にだけ渡せる。指定したスプリントに加え、削除の再試行が必要な一覧（一時的に確かめられなかった"
        "行が残る一覧）を持つほかの完了・中止済みスプリントも削除処理の対象にする。削除条件を満たす退避文書は完全に削除する"
        "（完了・中止の後の削除と同じ対象）",
    )
    # 引数のスキーマ: --list か --purge のどちらか 1 つ、かつ --list・--machine・--due のどれか 1 つ（--purge には対象が 1 つ必要）
    purge.ndf_one_of = ("--list", "--purge")
    for action in (listed, machine, due):
        action.ndf_one_of = ("--list", model.MACHINE_FLAG, "--due")
    for action in (machine, due, report, lock):
        action.ndf_requires = ("--purge",)
    retries.ndf_requires = ("--purge", model.MACHINE_FLAG)
    c.set_defaults(handler=_cleanup_cmd)
    r = issues.add_parser("restore")
    r.add_argument("--list", required=True, help="退避した一覧の識別子（片付けの結果の restore に書いたもの）")
    r.add_argument("--row", required=True, type=int, help="元のパスへ戻す一覧の行の番号")
    r.add_argument("--by", required=True, help="元のパスへ戻すと回答した人の名前（記録に残す）")
    r.add_argument(
        "--via",
        required=True,
        choices=issues_decide.VIAS,
        help="戻す指示を受けた経路（chat: 利用者との会話、lane: レーンの質問のリクエスト）。answer の --via と同じ",
    )
    r.add_argument("--answer-id", help="レーンに届いた質問のリクエストの ID。--via lane の場合は必須で、省くと何も動かさない")
    r.set_defaults(handler=_restore_cmd)


def _add_ask_parsers(issues: Any) -> None:
    """`issues propose`・`answer` の引数を登録する（#5300 の決定 5）。"""
    p = issues.add_parser("propose")
    p.add_argument("--operation", required=True, choices=issues_ask.OPERATIONS, help="一覧の操作（移行・設定の書き換え・片付け）")
    p.add_argument("--root", type=Path, help="一覧を作る作業場所（既定は --cwd のリポジトリのルート）")
    p.add_argument(model.MACHINE_FLAG, help="回答を記録し、完全に削除する契機にするスプリント（無ければ環境変数 NDF_MACHINE_ID）")
    p.add_argument("--path", action="append", default=[], help="一覧に載せる元のパス（繰り返せる。片付けでは省けない）")
    p.add_argument(
        "--destination",
        action="append",
        default=[],
        help="<元のパス>=<AI が確かめた中身を移した先>（片付け。確定仕様のパスか Issue・PR の URL）",
    )
    p.add_argument(
        "--destination-version",
        dest="destination_version",
        action="append",
        default=[],
        help="<元のパス>=<確かめたときに読んだ、中身を移した先のバージョン>（片付け。commit:<SHA>,blob:<SHA> か body-sha256:<SHA-256>）",
    )
    p.set_defaults(handler=_propose_cmd)
    a = issues.add_parser("answer")
    a.add_argument("--list", required=True, help="一覧の識別子（propose の metrics.list）")
    a.add_argument("--sha256", required=True, help="質問に添えた一覧のファイルの SHA-256（propose の metrics.sha256）")
    a.add_argument("--value", required=True, choices=(issues_decide.APPROVED, issues_decide.REFUSED), help="人の回答")
    a.add_argument("--by", required=True, help="回答者の名前（記録に残すだけで、人の回答かの判定には使わない）")
    a.add_argument(
        "--via", required=True, choices=issues_decide.VIAS, help="回答を受けた経路（chat: 利用者との会話、lane: レーンの質問のリクエスト）"
    )
    a.add_argument("--answer-id", help="レーンに届いた質問のリクエストの ID。--via lane の場合は必須で、省くと回答を記録しない")
    a.set_defaults(handler=_answer_cmd)


__all__ = ["add_parsers", "check", "cleanup", "due_lists", "ended_targets", "issue_states", "migrate", "purge"]


def add_parsers(sub: Any) -> None:
    """`records issues check`・`migrate`・`propose`・`answer`・`cleanup`・`restore` の引数を登録する。"""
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
    m.add_argument(
        "--with-settings",
        dest="with_settings",
        action="store_true",
        help="用語集の設定の対象パスの旧い形の glob も新しい形にする。追跡している設定は、書き換える前の内容に対する個別の承認"
        "（操作 settings の一覧）があるか、スプリントの PR の承認ゲートで人が差分を見ると確かめられたときに書き換える。"
        "追跡していない設定は、個別の承認があるときだけ書き換える",
    )
    m.add_argument(
        model.MACHINE_FLAG,
        help="設定の差分をスプリントの PR の承認ゲートで人が見るかを確かめるスプリント（無ければ環境変数 NDF_MACHINE_ID。両方あれば同じであること）",
    )
    m.set_defaults(handler=_migrate_cmd)
    _add_ask_parsers(issues)
    _add_cleanup_parser(issues)
