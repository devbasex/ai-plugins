"""再開のエントリポイントで見る Issue の文書の移行と、スプリントの完了・中止の後の完全な削除（#5300 の決定 3・5。詳細設計の「次の工程を決める処理」）。

- `migration_move`: 工程を動かす手の前に作業場所の移行の計画を見て、すぐ移せるものがあれば `migrate` のコマンドを、スプリントの
  文書が承認待ちか移せなければ人への質問を返す。ほかの Issue のものは警告に足して次の工程へ進む。GitHub を読まず、何も書かない
- `purge_ended`: 完了・中止の事象を書いた後に、そのスプリントを契機にした一覧の完全な削除を同期で打つ。止まっても完了と中止は
  取り消さず、もう一度実行するコマンドを返す
- `drive_entry`: `next`・`work` のエントリポイント。前に背景で起動した削除の報告を警告に載せ、続きの必要な一覧があれば、一覧の保存先のロックを
  待たずに取れたときだけ削除を背景で 1 つ起動する。報告のファイルは、結果を出し終えた後に `run_main` が消す（`collecting`）

`progress.command` と `progress.run` は読まない（どちらもここを読む）。
"""

from __future__ import annotations

import contextlib
import fcntl
import subprocess
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf import cli
from ndf.adapters.github import GitHub
from ndf.child_command import ndf_command
from ndf.contracts import result
from ndf.core import durable_locks, issue_docs, places
from ndf.domains.records import issues_ask, issues_cmd, issues_quarantine
from ndf.domains.records.issues_scan import ScanError
from ndf.progress import store

# 完全な削除が条件を確かめ直す GitHub（`<所有者>/<リポジトリ>` → GitHub）。テストが差し替える
hub_of: Callable[[str], GitHub] = issues_cmd.named_hub


def spawn_purge(argv: list[str], lock_fd: int) -> None:
    """背景の削除を起動して待たない。標準入出力は `/dev/null` へ向け（`next` の出力を読む呼び手が子の終わりを待たない）、
    新しいセッションで起動し、引き継ぐ記述子はロックの 1 つだけにする。テストが差し替える。"""
    subprocess.Popen(  # noqa: S603 引数は固定の語と記述子の番号だけ
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
        pass_fds=(lock_fd,),
    )


def _main_of(cwd: Path) -> Optional[Path]:
    try:
        return places.main_dir(cwd)
    except places.PlaceError:  # noqa: NDF401 外部コマンド: git の外には一覧の保存先が無い
        return None


def _cleanup_command(main: Path, *target: str) -> dict[str, Any]:
    return result.command(issues_cmd.TOOL, "--cwd", str(main), "issues", "cleanup", "--purge", *target)


# --- 完了・中止の後の完全な削除 ---------------------------------------------------------------------


def purge_ended(st: store.Store, cwd: Path, machine_id: str) -> tuple[list[str], Optional[dict[str, Any]]]:
    """完了か中止の事象を書いた後に、そのスプリントの一覧と、ほかの終わったスプリントの一時的に確かめられなかった行の完全な削除を打つ。

    （結果の `warnings` に足す文, 止まったときにもう一度実行するコマンド）を返す。退避先に残した行は警告に載せる。一覧が 1 つも無ければ、
    保存先を作らずに一覧のディレクトリを 1 回読むだけで終わる。"""
    main = _main_of(cwd)
    if main is None or not issues_ask.has_lists(main):
        return [], None
    out = issues_cmd.purge(st, main, hub_of, machine_id, include_retries=True)
    warnings = issues_quarantine.report_warnings({"items": out["items"] if "items" in out else []})
    if out["status"] != result.STOPPED:
        return warnings, None
    retry = _cleanup_command(main, cli.MACHINE, machine_id)
    cause = out["cause"]
    warnings.append(
        f"スプリント {machine_id} の完全な削除が止まった（{cause['kind']}: {cause['detail']}）。完了・中止はそのまま。"
        f"続きは次のコマンドで行う: {' '.join(retry['argv'])}"
    )
    return warnings, retry


def with_purge(out: dict[str, Any], st: store.Store, cwd: Path, machine_id: str, warnings: list[str]) -> dict[str, Any]:
    """完了・中止の結果 `out` に、`purge_ended` の警告を `warnings` へ、もう一度実行するコマンドを `next` へ足して返す。"""
    found, retry = purge_ended(st, cwd, machine_id)
    warnings.extend(found)
    if retry is not None:
        out["next"] = retry
    return out


# --- next・work のエントリポイント ---------------------------------------------------------------------------------

_TAKEN: Optional[list[Path]] = None  # `collecting` の中で、結果に載せた報告のファイル


@contextlib.contextmanager
def collecting() -> Iterator[list[Path]]:
    """この中で `drive_entry` が結果に載せた報告のファイルを集める。呼び手は結果を出し終えたことを確かめてから消す。"""
    global _TAKEN  # noqa: PLW0603 1 回のコマンドの間だけ、結果に載せた報告を覚える
    outer, _TAKEN = _TAKEN, []
    try:
        yield _TAKEN
    finally:
        _TAKEN = outer


def drive_entry(st: store.Store, cwd: Path, warnings: list[str]) -> None:
    """`next`・`work` のエントリポイント。前の背景の削除の報告を `warnings` に載せ、続きの必要な一覧があれば背景の削除を 1 つだけ起動する。

    一覧の選び分けは手元のファイルと工程の記録だけで行い、GitHub を読まない。起動したことともう一度実行するコマンドは `warnings` にだけ
    載せ、今のスプリントの `next` は変えない。"""
    main = _main_of(cwd)
    if main is None:
        return
    for path, report in issues_quarantine.stored_purge_reports(main):
        warnings.extend(issues_quarantine.report_warnings(report))
        if _TAKEN is not None:
            _TAKEN.append(path)
    if not issues_ask.has_lists(main):
        return
    try:
        due = issues_cmd.due_lists(st, main)
    except (issues_ask.AskError, OSError, ValueError) as exc:
        warnings.append(f"片付けの一覧を読めず、完全な削除を起動しなかった。次の next か work で読み直す: {exc}")
        return
    if due:
        _launch_purge(main, due, warnings)


def _launch_purge(main: Path, due: Sequence[str], warnings: list[str]) -> None:
    """一覧の保存先のロックを待たずに取り、取れたときだけ記述子を引き継いで背景の削除を起動する。親の記述子は起動の後に閉じる。

    取れなければ、前の削除が動いているか、別のエントリポイントが起動の途中なので起動しない。起動に失敗したら記述子を閉じてロックを放す。"""
    try:
        handle = durable_locks.open_lock_file(issues_ask.lists_dir(main) / issues_ask.LOCK)
    except durable_locks.StoreConfigBroken as exc:
        warnings.append(f"一覧の保存先のロックを開けず、完全な削除を起動しなかった。次の next か work で試し直す: {exc}")
        return
    with handle:  # 閉じればロックを放す（起動した子は引き継いだ記述子でロックを持ち続ける）
        if not durable_locks.try_flock(handle, fcntl.LOCK_EX):
            return
        fd = handle.fileno()
        retry = _cleanup_command(main, "--due")
        argv = ndf_command(*retry["argv"][1:], issues_cmd.REPORT_FILE, issues_cmd.LOCK_FD, str(fd))
        try:
            spawn_purge(argv, fd)
        except OSError as exc:
            warnings.append(f"完全な削除を背景で起動できなかった（{exc}）。手で続けるなら: {' '.join(retry['argv'])}")
            return
        warnings.append(
            f"終わったスプリント（{', '.join(due)}）の片付けの続きを背景で起動した。結果は次の next か work の warnings に載る。"
            f"手で続けるなら: {' '.join(retry['argv'])}"
        )


# --- 再開のエントリポイントの移行 ------------------------------------------------------------------------------------


def _workplace(context: Mapping[str, Any], cwd: Path) -> Optional[Path]:
    """調べる作業場所。スプリントの文脈に worktree があればそれ、無ければ `cwd` のメインディレクトリ。"""
    held = context["worktree"] if "worktree" in context else None
    return Path(str(held)) if held else _main_of(cwd)


def _sprint_doc(path: str, numbers: frozenset[int]) -> bool:
    """スプリントの工程が読む文書か（スプリントの Issue の番号を名前に持ち、移した後の名前が文書の種類の表にある）。"""
    parts = issue_docs.legacy_parts(path)
    if parts is None or not parts[0] & numbers:
        return False
    target = issue_docs.migrated_path(path)
    return parts[1] in issue_docs.KINDS.values() or (target is not None and issue_docs.is_design_or_detail(target))


def _workplace_plan(root: Path, cache: dict[Path, Any]) -> Any:
    """作業場所の計画（`None` は何も無い、`(RESUME, 記録)` は前の移行の続き、`(SCAN, 分類)` は走査した計画、文字列は読めなかった理由）。
    1 回の駆動で 1 回だけ読む。"""
    if root in cache:
        return cache[root]
    try:
        need, record = issues_cmd.needs_scan(root)
        if need == issues_cmd.RESUME:
            got: Any = (issues_cmd.RESUME, record)
        elif need == issues_cmd.SCAN:
            dry = issues_cmd.migrate(root, dry_run=True)
            got = (issues_cmd.SCAN, issues_cmd.migration_rows(dry)) if dry["status"] == result.OK else str(dry["cause"]["detail"])
        else:
            got = None
    except (ScanError, OSError) as exc:
        got = str(exc)
    cache[root] = got
    return got


def _row_text(rows: Sequence[Mapping[str, Any]]) -> str:
    return "、".join(f"{r['path']}（{r['reason'] if 'reason' in r else '移せない'}）" for r in rows)


def migration_move(
    tool: str, context: Mapping[str, Any], cwd: Path, action: str, cache: dict[Path, Any], warnings: list[str]
) -> Optional[dict[str, Any]]:
    """工程を動かす手（開始・続き）の前に、作業場所の移行の計画を見る。返す物が無ければ警告を足して None。

    `action` は次の手の種類（`folding.Action` の値）、`context` はスプリントの文脈、`cache` は 1 回の駆動の中で作業場所ごとの計画を持つ。結果を返したら駆動を抜けるので、移行の後の
    作業場所は次の起動で読み直す。"""
    if action not in ("start", "resume"):  # 工程を動かす手（開始と続き）のときだけ調べる
        return None
    root = _workplace(context, cwd)
    if root is None:
        return None
    got = _workplace_plan(root, cache)
    if got is None:
        return None
    if isinstance(got, str):
        warnings.append(f"作業場所 {root} の Issue の文書の移行を調べられなかった。次の next で調べ直す: {got}")
        return None
    if got[0] == issues_cmd.RESUME:
        record = got[1]
        command = issues_cmd.migrate_command(root, with_settings=bool(record.settings))
        return result.result(tool, result.OK, f"作業場所 {root} の Issue の文書の移行が途中で止まっている。続きを打つ", next=command)
    return _from_plan(tool, root, got[1], frozenset(int(n) for n in context["issues"]) if "issues" in context else frozenset(), warnings)


def _from_plan(
    tool: str, root: Path, plan: issues_cmd.MigrationRows, numbers: frozenset[int], warnings: list[str]
) -> Optional[dict[str, Any]]:
    own_awaiting = [r for r in plan.awaiting if _sprint_doc(r["path"], numbers)]
    own_blocked = [r for r in plan.blocked if _sprint_doc(r["path"], numbers)]
    if own_awaiting or own_blocked:
        return _needs_human(tool, root, own_awaiting, own_blocked)
    others = [r for r in plan.awaiting if r not in own_awaiting]
    if others:
        command = issues_cmd.propose_command(root, [r["path"] for r in others])
        warnings.append(
            f"作業場所 {root} の Issue の文書の移行が人の承認を待っている: {_row_text(others)}。"
            f"移してよいか人に聞くなら、一覧を保存してから質問する: {' '.join(command['argv'])}"
        )
    if plan.blocked:
        warnings.append(f"作業場所 {root} の Issue の文書のうち移せないもの: {_row_text(plan.blocked)}")
    if plan.ready:
        command = issues_cmd.migrate_command(root, with_settings=plan.with_settings)
        summary = f"作業場所 {root} に新しい配置へ移せる Issue の文書が {len(plan.ready)} 件ある。移してから next をもう一度実行する"
        return result.result(tool, result.OK, summary, next=command)
    return None


def _needs_human(tool: str, root: Path, awaiting: Sequence[Mapping[str, Any]], blocked: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """スプリントの工程が読む文書が、承認待ちか移せない。人の判断が必要な止まりにする。"""
    items = issues_cmd.left_items([*awaiting, *blocked])
    if awaiting:
        command = issues_cmd.propose_command(root, [r["path"] for r in awaiting])
        detail = (
            f"スプリントの工程が読む文書の移行に人の承認が必要: {_row_text(awaiting)}。一覧を保存して人に聞き、"
            "回答を ndf records issues answer で記録してから next をもう一度実行する"
        )
        return result.stopped(tool, "needs_human", detail, items=items, next=command)
    detail = f"スプリントの工程が読む文書を新しい配置へ移せない: {_row_text(blocked)}。理由を解いてから next をもう一度実行する"
    return result.stopped(tool, "needs_human", detail, items=items)


__all__ = ["collecting", "drive_entry", "migration_move", "purge_ended", "spawn_purge"]
