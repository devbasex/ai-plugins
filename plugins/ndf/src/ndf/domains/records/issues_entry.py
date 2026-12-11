"""再開のエントリポイントで見る Issue の文書の移行と、スプリントの完了・中止の後の完全な削除（#5300 の決定 3・5。詳細設計の「次の工程を決める処理」）。

- `migration_move`: 工程を動かす手の前に作業場所の移行の計画を見て、すぐ移せるものがあれば `migrate` のコマンドを、スプリントの
  文書が承認待ちか移せなければ人への質問を返す。ほかの Issue のものは警告に足して次の工程へ進む。GitHub を読まず、何も書かない
- `purge_ended`: 完了・中止の事象を書いた後に、そのスプリントを契機にした一覧の完全な削除を同期で打つ。止まっても完了と中止は
  取り消さず、もう一度実行するコマンドを返す
- `drive_entry`: `next`・`work` のエントリポイント。前に背景で起動した削除の報告を警告に載せ、続きの必要な一覧があれば、一覧の保存先のロックを
  待たずに取れたときだけ削除を背景で 1 つ起動する。報告のファイルは、結果を出し終えた後に `run_main` が消す（`collecting`）

- `migration_pairs`・`relink`・`link_targets`・`migration_commits`: 承認した文書の同期（`progress.units_sync`）が、旧い形で承認した文書を移行と同じ変換で
  新しい配置に写し、送る前に移行のコミットを確かめるための部品

管理先が Redmine のリポジトリでは、背景のプロセスがキーを持たずチケットの開閉を読めないので、どちらの削除も背景へ回さず、キーを持つ
前景のプロセスの中で打つ。キーの無いプロセス（背景の `work`）では打たずに、続けるコマンドを結果に載せる（#5418）。

下の層の `progress` は domains を読めないので、一番上のエントリポイント（`ndf.__main__`）がこのモジュールを
`progress.command.set_issue_docs` で差し込む（`progress.issue_docs_port.IssueDocs` を満たす）。
"""

from __future__ import annotations

import contextlib
import dataclasses
import fcntl
import subprocess
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters import markdown, redmine
from ndf.adapters.git import Git
from ndf.adapters.github import GitHub
from ndf.child_command import ndf_command
from ndf.contracts import result, text_view
from ndf.core import durable_locks, issue_docs, places, tracker
from ndf.domains.records import issues_ask, issues_cmd, issues_decide, issues_quarantine, issues_refs
from ndf.domains.records.issues_migrate import check_recorded_commits, check_renamed, check_rewrite_on
from ndf.domains.records.issues_migrate_record import MigrateError, load_migrate_record, save_migrate_record
from ndf.domains.records.issues_scan import ScanError
from ndf.progress import model, store
from ndf.progress.issue_docs_port import MigrationDrive

# 完全な削除が条件を確かめ直す GitHub（`<所有者>/<リポジトリ>` → GitHub）。テストが差し替える
hub_of: Callable[[str], GitHub] = issues_cmd.named_hub


def spawn_purge(argv: list[str], lock_fd: Optional[int]) -> None:
    """背景の削除を起動して待たない。標準入出力は `/dev/null` へ向け（`next` の出力を読む呼び手が子の終わりを待たない）、
    新しいセッションで起動し、引き継ぐ記述子はロックの 1 つだけにする（`lock_fd` が None なら何も引き継がず、子がロックを待って取る）。
    テストが差し替える。"""
    subprocess.Popen(  # noqa: S603 引数は固定の語と記述子の番号だけ
        argv,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
        pass_fds=() if lock_fd is None else (lock_fd,),
    )


def _main_of(cwd: Path) -> Optional[Path]:
    try:
        return places.main_dir(cwd)
    except places.PlaceError:  # noqa: NDF401 外部コマンド: git の外には一覧の保存先が無い
        return None


def _cleanup_command(main: Path, *target: str) -> dict[str, Any]:
    return result.command(issues_cmd.TOOL, "--cwd", str(main), "issues", "cleanup", "--purge", *target)


# --- 完了・中止の後の完全な削除 ---------------------------------------------------------------------


def _purge_warnings(out: Mapping[str, Any]) -> list[str]:
    """完全な削除の結果のうち、残した行と続けるコマンドの警告。"""
    warnings = issues_quarantine.report_warnings({"items": out["items"] if "items" in out else []})
    return [*warnings, *(out["warnings"] if "warnings" in out else ())]


def purge_ended(st: store.Store, cwd: Path, machine_id: str) -> tuple[list[str], Optional[dict[str, Any]]]:
    """完了か中止の事象を書いた後に、そのスプリントの一覧と、ほかの終わったスプリントの一時的に確かめられなかった行の完全な削除を打つ。

    （結果の `warnings` に足す文, 止まったときにもう一度実行するコマンド）を返す。退避先に残した行は警告に載せる。一覧が 1 つも無ければ、
    保存先を作らずに一覧のディレクトリを 1 回読むだけで終わる。前に終わったスプリントの一覧で止まったら、もう一度実行するコマンドは
    そのスプリントを指す（`purge` の結果の `metrics.machine_id`）。"""
    main = _main_of(cwd)
    if main is None or not issues_ask.has_lists(main):
        return [], None
    out = issues_cmd.purge(st, main, hub_of, machine_id, include_retries=True)
    warnings = _purge_warnings(out)
    if out["status"] != result.STOPPED:
        return warnings, None
    metrics = out["metrics"] if isinstance(out.get("metrics"), dict) else {}
    stopped_at = str(metrics["machine_id"]) if isinstance(metrics.get("machine_id"), str) else machine_id
    # 今回のスプリントで止まったなら、ほかの終わったスプリントの行も含めた元と同じ対象をもう一度扱う
    retry = _cleanup_command(main, model.MACHINE_FLAG, stopped_at, *((issues_cmd.WITH_RETRIES,) if stopped_at == machine_id else ()))
    cause = out["cause"]
    warnings.append(
        f"スプリント {stopped_at} の完全な削除が止まった（{cause['kind']}: {cause['detail']}）。完了・中止はそのまま。"
        f"続きは次のコマンドで行う: {text_view.command_line(retry)}"
    )
    return warnings, retry


def with_purge(
    out: dict[str, Any], st: store.Store, cwd: Path, machine_id: str, warnings: list[str], *, launched: bool = False
) -> dict[str, Any]:
    """完了・中止の結果 `out` に、`purge_ended` の警告を `warnings` へ、もう一度実行するコマンドを `next` へ足して返す。

    `launched` は、同じ呼び出しのエントリポイント（`drive_entry`）が背景の削除を起動したか、前に起動した削除がロックを持っていたこと。
    その子は完了・中止の事象を書く前に一覧を選んだかもしれないので、今回のスプリントの一覧を対象に含むとは限らない。そこで、今回のスプリントだけを対象にした削除
    （`cleanup --purge --machine <ID> --with-retries --report-file`。対象は `purge_ended` と同じ）をもう 1 つ背景で起動する。後の子は一覧の保存先のロックを自分で待って取るので、
    前の子が終わってから、完了・中止の事象を書いた後の一覧を扱う。今の呼び出しはどちらの子も待たない。結果は次の `next`・`work` の
    `warnings` に載る。終わったスプリントの一覧の続きも、次の `next`・`work` のエントリポイントが背景で続ける（決定 5）。
    管理先が Redmine でキーを持たないプロセスでは打たず、キーを持つ会話で打つコマンドを `warnings` と `next` に載せる。"""
    main = _main_of(cwd)
    if main is not None and tracker.kind_of(main) == tracker.REDMINE and not redmine.held_key():
        return _left_for_key(out, st, main, machine_id, warnings)
    if launched:
        _launch_after_end(st, cwd, machine_id, warnings)
        return out
    found, retry = purge_ended(st, cwd, machine_id)
    warnings.extend(found)
    if retry is not None:
        out["next"] = retry
    return out


def _left_for_key(out: dict[str, Any], st: store.Store, main: Path, machine_id: str, warnings: list[str]) -> dict[str, Any]:
    """キーを持たないプロセスの完了・中止。削除の対象があれば、キーを持つ会話で打つコマンドを `warnings` と `next` に載せる。"""
    if not issues_ask.has_lists(main):
        return out
    try:
        if not issues_cmd.ended_targets(st, main, machine_id):
            return out
        why = ""
    except (issues_ask.AskError, OSError, ValueError) as exc:
        why = f"（片付けの一覧を読めない: {exc}）"
    command = _cleanup_command(main, model.MACHINE_FLAG, machine_id, issues_cmd.WITH_RETRIES)
    warnings.append(
        f"スプリント {machine_id} の完全な削除は、チケットの開閉を読むキーが無いので打っていない{why}。"
        f"環境変数 {redmine.KEY_ENV} を入れた会話で次のコマンドを打つ{redmine.keyed_start_hint()}: {text_view.command_line(command)}"
    )
    out["next"] = command
    return out


def _launch_after_end(st: store.Store, cwd: Path, machine_id: str, warnings: list[str]) -> None:
    """完了・中止したスプリント `machine_id` の後の削除を、`purge_ended` と同じ対象（今回のスプリントの一覧と、ほかの終わった
    スプリントの一時的に確かめられなかった行）で、一覧の保存先のロックを子が待って取る形で背景に起動する。

    対象が無ければ起動しない（決めるのは手元のファイルと進捗の記録だけで、GitHub は読まない）。"""
    main = _main_of(cwd)
    if main is None or not issues_ask.has_lists(main):
        return
    # 手でもう一度実行するコマンドも、起動する子と同じ対象（--with-retries）を扱う
    retry = _cleanup_command(main, model.MACHINE_FLAG, machine_id, issues_cmd.WITH_RETRIES)
    try:
        if not issues_cmd.ended_targets(st, main, machine_id):
            return
    except (issues_ask.AskError, OSError, ValueError) as exc:
        warnings.append(
            f"スプリント {machine_id} の片付けの一覧を読めず、完全な削除を起動しなかった。続きは: {text_view.command_line(retry)}（{exc}）"
        )
        return
    argv = ndf_command(*retry["argv"][1:], issues_cmd.REPORT_FILE)
    try:
        spawn_purge(argv, None)
    except OSError as exc:
        warnings.append(
            f"スプリント {machine_id} の完全な削除を背景で起動できなかった（{exc}）。完了・中止はそのまま。"
            f"続きは次のコマンドで行う: {text_view.command_line(retry)}"
        )
        return
    warnings.append(
        f"スプリント {machine_id} の完全な削除を、先に背景で起動した片付けの後に続けるよう背景で起動した。"
        f"結果は次の next か work の warnings に載る。手で続けるなら: {text_view.command_line(retry)}"
    )


# --- next・work のエントリポイント ---------------------------------------------------------------------------------

_TAKEN: Optional[list[Path]] = None  # `collecting` の中で、結果に載せた報告のファイル


@contextlib.contextmanager
def collecting() -> Iterator[Callable[[], None]]:
    """この中で `drive_entry` が結果に載せた報告のファイルを集め、それを消す関数を渡す。呼び手は結果を出し終えたことを確かめてから呼ぶ。"""
    global _TAKEN  # noqa: PLW0603 1 回のコマンドの間だけ、結果に載せた報告を覚える
    outer, _TAKEN = _TAKEN, []
    taken = _TAKEN
    try:
        yield lambda: issues_quarantine.drop_purge_reports(taken)
    finally:
        _TAKEN = outer


def drive_entry(st: store.Store, cwd: Path, warnings: list[str]) -> bool:
    """`next`・`work` のエントリポイント。前の背景の削除の報告を `warnings` に載せ、続きの必要な一覧があれば背景の削除を 1 つだけ起動する。

    一覧の選び分けは手元のファイルと工程の記録だけで行い、GitHub を読まない。起動したことともう一度実行するコマンドは `warnings` にだけ
    載せ、今のスプリントの `next` は変えない。背景の削除を起動したか、前に起動した削除がまだロックを持っていれば真（同じ呼び出しの
    完了が、子のロックの解放を同期で待たずに、完了時の削除を背景へ回すため）。管理先が Redmine なら背景へ回さずに `_purge_due` を呼び、偽を返す。"""
    main = _main_of(cwd)
    if main is None:
        return False
    for path, report in issues_quarantine.stored_purge_reports(main):
        warnings.extend(issues_quarantine.report_warnings(report))
        if _TAKEN is not None:
            _TAKEN.append(path)
    tickets = tracker.kind_of(main) == tracker.REDMINE
    if not issues_ask.has_lists(main) or (tickets and not redmine.held_key()):
        return False
    try:
        due = issues_cmd.due_lists(st, main)
    except (issues_ask.AskError, OSError, ValueError) as exc:
        warnings.append(f"片付けの一覧を読めず、完全な削除を起動しなかった。次の next か work で読み直す: {exc}")
        return False
    if tickets and due:
        warnings.extend(_purge_due(st, main))
        return False
    return bool(due) and _launch_purge(main, due, warnings)


def _purge_due(st: store.Store, main: Path) -> list[str]:
    """続きの必要な一覧の削除を、キーを持つ今のプロセスの中で 1 回打ち、警告を返す（`--due` と同じ対象。確かめられなかった行は扱わない）。"""
    out = issues_cmd.purge(st, main, hub_of, None)
    warnings = _purge_warnings(out)
    if out["status"] == result.STOPPED:
        cause, retry = out["cause"], _cleanup_command(main, "--due")
        warnings.append(
            f"終わったスプリントの片付けの続きが止まった（{cause['kind']}: {cause['detail']}）。続きは次のコマンドで行う: {text_view.command_line(retry)}"
        )
    return warnings


def _launch_purge(main: Path, due: Sequence[str], warnings: list[str]) -> bool:
    """一覧の保存先のロックを待たずに取り、取れたときだけ記述子を引き継いで背景の削除を起動する。親の記述子は起動の後に閉じる。

    取れなければ、前の削除が動いているか、別のエントリポイントが起動の途中なので起動しない。このときも真を返す（ロックを持つ処理が
    いるので、同じ呼び出しの完了は削除を同期で打たず、ロックを子が待つ形で背景へ回す）。起動に失敗したら記述子を閉じてロックを放し、偽を返す。"""
    try:
        handle = durable_locks.open_lock_file(issues_ask.lists_dir(main) / issues_ask.LOCK)
    except durable_locks.StoreConfigBroken as exc:
        warnings.append(f"一覧の保存先のロックを開けず、完全な削除を起動しなかった。次の next か work で試し直す: {exc}")
        return False
    with handle:  # 閉じればロックを放す（起動した子は引き継いだ記述子でロックを持ち続ける）
        if not durable_locks.try_flock(handle, fcntl.LOCK_EX):
            return True  # 背景の削除はもう動いている（起動はしない）
        fd = handle.fileno()
        retry = _cleanup_command(main, "--due")
        argv = ndf_command(*retry["argv"][1:], issues_cmd.REPORT_FILE, issues_cmd.LOCK_FD, str(fd))
        try:
            spawn_purge(argv, fd)
        except OSError as exc:
            warnings.append(f"完全な削除を背景で起動できなかった（{exc}）。手で続けるなら: {text_view.command_line(retry)}")
            return False
        warnings.append(
            f"終わったスプリント（{', '.join(due)}）の片付けの続きを背景で起動した。結果は次の next か work の warnings に載る。"
            f"手で続けるなら: {text_view.command_line(retry)}"
        )
        return True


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


def _workplace_plan(root: Path, cache: dict[Path, Any], st: Optional[store.Store], machine_id: Optional[str]) -> Any:
    """作業場所の計画（`None` は何も無い、`(RESUME, 記録)` は前の移行の続き、`(SCAN, 分類)` は走査した計画、文字列は読めなかった理由）。
    1 回の駆動で 1 回だけ読む。計画は、実行の `migrate` と同じ人の承認と設定のゲートを、駆動しているスプリント `machine_id` で読む
    （承認した行を承認待ちに数えない。決定 3）。"""
    if root in cache:
        return cache[root]
    try:
        need, record = issues_cmd.needs_scan(root)
        if need == issues_cmd.RESUME:
            got: Any = (issues_cmd.RESUME, record)
        elif need == issues_cmd.SCAN:
            dry = issues_cmd.migrate(root, dry_run=True, approvals=issues_cmd.approvals(root, machine_id, st))
            got = (issues_cmd.SCAN, issues_cmd.migration_rows(dry)) if dry["status"] == result.OK else str(dry["cause"]["detail"])
        else:
            got = None
    except (ScanError, OSError, places.PlaceError) as exc:
        got = str(exc)
    cache[root] = got
    return got


def _row_text(rows: Sequence[Mapping[str, Any]]) -> str:
    return "、".join(f"{r['path']}（{r['reason'] if 'reason' in r else '移せない'}）" for r in rows)


class _Where(NamedTuple):
    """計画を見る作業場所と、計画とコマンドに渡す駆動しているスプリント。"""

    root: Path
    machine_id: Optional[str]


def migration_move(tool: str, context: Mapping[str, Any], action: str, drive: MigrationDrive) -> Optional[dict[str, Any]]:
    """工程を動かす手（開始・続き）の前に、作業場所の移行の計画を見る。返す物が無ければ警告を `drive.warnings` に足して None。

    `action` は次の手の種類（`folding.Action` の値）、`context` はスプリントの文脈、`drive` は 1 回の駆動（`drive.scans` が作業場所ごとの
    計画を持つ）。結果を返したら駆動を抜けるので、移行の後の作業場所は次の起動で読み直す。`drive.st` と `drive.machine_id` は、
    計画の承認の読み出しと、返すコマンドの `--machine` に使う。"""
    if action not in ("start", "resume"):  # 工程を動かす手（開始と続き）のときだけ調べる
        return None
    root = _workplace(context, drive.cwd)
    if root is None:
        return None
    machine_id, warnings = drive.machine_id, drive.warnings
    got = _workplace_plan(root, drive.scans, drive.st, machine_id)
    if got is None:
        return None
    if isinstance(got, str):
        warnings.append(f"作業場所 {root} の Issue の文書の移行を調べられなかった。次の next で調べ直す: {got}")
        return None
    if got[0] == issues_cmd.RESUME:
        record = got[1]
        command = issues_cmd.migrate_command(root, with_settings=bool(record.settings), machine=machine_id)
        return result.result(tool, result.OK, f"作業場所 {root} の Issue の文書の移行が途中で止まっている。続きを打つ", next=command)
    numbers = frozenset(int(n) for n in context["issues"]) if "issues" in context else frozenset()
    return _from_plan(tool, _Where(root, machine_id), got[1], numbers, warnings)


def _from_plan(
    tool: str, where: _Where, plan: issues_cmd.MigrationRows, numbers: frozenset[int], warnings: list[str]
) -> Optional[dict[str, Any]]:
    root, machine = where
    own_awaiting = [r for r in plan.awaiting if _sprint_doc(r["path"], numbers)]
    own_blocked = [r for r in plan.blocked if _sprint_doc(r["path"], numbers)]
    if own_awaiting or own_blocked:
        return _needs_human(tool, where, own_awaiting, own_blocked)
    others = [r for r in plan.awaiting if r not in own_awaiting]
    if others:
        command = issues_cmd.propose_command(root, [r["path"] for r in others], machine)
        warnings.append(
            f"作業場所 {root} の Issue の文書の移行が人の承認を待っている: {_row_text(others)}。"
            f"移してよいか人に聞くなら、一覧を保存してから質問する: {text_view.command_line(command)}"
        )
    if plan.settings_awaiting:
        command = issues_cmd.propose_command(root, [r["path"] for r in plan.settings_awaiting], machine, issues_ask.SETTINGS)
        warnings.append(
            f"作業場所 {root} の用語集の設定の対象パスの書き換えが人の承認を待っている: {_row_text(plan.settings_awaiting)}。"
            f"書き換えてよいか人に聞くなら、一覧を保存してから質問する: {text_view.command_line(command)}"
        )
    if plan.blocked:
        warnings.append(f"作業場所 {root} の Issue の文書のうち移せないもの: {_row_text(plan.blocked)}")
    if plan.ready or plan.with_settings:  # 設定だけを書ける（文書は移し終えた）ときも、--with-settings の migrate で書く
        command = issues_cmd.migrate_command(root, with_settings=plan.with_settings, machine=machine)
        what = f"新しい配置へ移せる Issue の文書が {len(plan.ready)} 件" if plan.ready else "新しい形へ書き換えられる用語集の設定"
        summary = f"作業場所 {root} に{what}ある。移してから next をもう一度実行する"
        return result.result(tool, result.OK, summary, next=command)
    return None


def _needs_human(tool: str, where: _Where, awaiting: Sequence[Mapping[str, Any]], blocked: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """スプリントの工程が読む文書が、承認待ちか移せない。人の判断が必要な止まりにする。"""
    items = issues_cmd.left_items([*awaiting, *blocked])
    if awaiting:
        command = issues_cmd.propose_command(where.root, [r["path"] for r in awaiting], where.machine_id)
        detail = (
            f"スプリントの工程が読む文書の移行に人の承認が必要: {_row_text(awaiting)}。一覧を保存して人に聞き、"
            "回答を ndf records issues answer で記録してから next をもう一度実行する"
        )
        return result.stopped(tool, "needs_human", detail, items=items, next=command)
    detail = f"スプリントの工程が読む文書を新しい配置へ移せない: {_row_text(blocked)}。理由を解いてから next をもう一度実行する"
    return result.stopped(tool, "needs_human", detail, items=items)


# --- 承認した文書の同期（`progress.units_sync`）の部品 --------------------------------------------------------------


def _done_record(root: Path) -> Optional[issues_decide.MigrateRecord]:
    """作業場所の完了した移行の記録（参照の書き換えより前のバージョンの記録は除く）。無ければ None。"""
    record = load_migrate_record(root)
    return record if record is not None and record.stage == issues_decide.DONE and not record.legacy else None


def migration_pairs(root: Path) -> tuple[tuple[str, str], ...]:
    """作業場所の完了した移行の記録の（旧いパス, 新しいパス）。移した文書・追跡していない文書の移動・前の移行から引き継いだ組を含む。"""
    record = _done_record(root)
    if record is None:
        return ()
    found = [(m.source, m.target) for m in record.moves] + list(record.linked) + [(a, b) for a, b, _ in record.history]
    return tuple(dict(found).items())


def relink(
    docs: Mapping[str, str], pairs: Sequence[tuple[str, str]], existing: Iterable[str], pointed: Optional[dict[str, set[str]]] = None
) -> dict[str, str]:
    """`migrate` と同じ規則で、移した後のパスの Markdown の相対リンクを直す（変わる文書だけ。`issues_decide.link_rewrites`）。
    `pointed` を渡せば、書き換えたリンクの移動後の指し先を文書ごとに入れる。"""
    return issues_decide.link_rewrites(docs, pairs, frozenset(existing), code_lines=markdown.code_lines, pointed=pointed)


# 同期が、ツリーをリンクの指し先に絞って読むために使う（書き換えと同じ行の分け方で拾う）
link_targets = issues_decide.link_targets


def raw_blobs(git: Git, bodies: Sequence[bytes]) -> list[str]:
    """本文を、フィルターを当てずにそのまま blob として書き、ID を並びのとおりに返す（移行と同じ部品。git の起動は 1 回）。"""
    return issues_refs.blob_ids(git, bodies, write=True, filters=False)


# 1 回のプロセスの中で確かめ終えた移行（元の HEAD, 1 つ目のコミット, 2 つ目のコミット）。同じ組は組み立て直さない
_VERIFIED: set[tuple[str, str, str]] = set()


def _verified(git: Git, root: Path, record: issues_decide.MigrateRecord) -> Optional[str]:
    """移行のコミットを `commit_moves` が作るときと同じ関数で照らす。外れていれば理由、合えば None。"""
    key = (record.head, record.renamed, record.commit)
    if key in _VERIFIED:
        return None
    try:
        check_recorded_commits(git, record, issues_refs.settings_rel_of(root))
    except MigrateError as exc:
        return exc.detail
    _VERIFIED.add(key)
    return None


def _record_commits(record: Optional[issues_decide.MigrateRecord]) -> list[str]:
    return [] if record is None else list(dict.fromkeys(c for c in (record.renamed, record.commit) if c and c != record.head))


def unsent_migration(git: Git, root: Path, tip: str) -> bool:
    """完了した移行の記録のコミットのうち、手元の HEAD の履歴にあって送り先の HEAD `tip` に無いものがあるか（同期の早い終わりの前に見る）。

    記録のコミットが手元の HEAD の履歴に無ければ（送り先が進み、rebase で作り直された）、送る側の確かめ（`migration_commits`）と
    同じ照らし方で、送り先に無いコミットが作り直された移行のコミットかを見る。移行の状態を確定できないとき（送り先に無いコミットを
    移行のコミットと確かめられない・記録のコミットが送り先にも手元の HEAD にもそろわない）と、記録を読めないときは真にする（同期済み
    とせず、送る側の確かめが理由を示して止まる）。記録が無ければ git を起動しない。あれば、手元にあるかの確かめを手元と送り先で共用し、
    起動は 3 回（rebase の後は送り先に無いコミットとその親の一覧の 1 回と、照らす分が増える）。"""
    try:
        record = _done_record(root)
    except ScanError:  # noqa: NDF401 ファイル: 記録を読めなければ送る側へ進め、送る前の確かめ（migration_commits）が停止理由を示す
        return True
    commits = _record_commits(record)
    if record is None or not commits:
        return False
    held = git.contained_in(commits, ("HEAD", tip))
    if held["HEAD"] == frozenset(commits):
        return bool(held["HEAD"] - held[tip])
    remade = _remade_by_rebase(git, root, record, (tip, "HEAD"), held)
    return remade is None or bool(remade)


def _remade_by_rebase(
    git: Git, root: Path, record: issues_decide.MigrateRecord, span: tuple[str, str], held: Mapping[str, frozenset[str]]
) -> Optional[list[str]]:
    """rebase で作り直された移行のコミットのうち、送り先 `span[0]` に無いもの（記録の順）。移行の全体が送り先に届いていれば []、
    移行の状態を確定できなければ None。`held` は、記録のコミットのうち手元の HEAD（`span[1]`）の履歴に含まれるものと、調べてあれば
    送り先の履歴に含まれるもの（参照 → コミット）である。送り先の分が無ければ、手元の HEAD にあって範囲に無いものを送り先にあるとする
    （範囲を読む 1 回で足り、手元にあるかの確かめを繰り返さない）。

    送り先に無いコミット（`span` の範囲）とその親は、1 回の `rev-list --parents` で読む。名前の変更のコミットが送り先に届いていれば、
    作り直した参照の書き換えを `_rewrite_after_rename` で探す。届いていなければ、範囲の先頭の 1〜2 個をその実際の親と記録の移動の組で
    照らす。範囲が空でどちらにも当たらなければ、記録のコミットがすべて送り先にあるときだけ届いたとみなす（空の範囲だけでは、参照の
    書き換えが届いたとは言えない）。照らして通れば記録をその値に書き換え（送った後も、手元の HEAD の履歴にある記録のコミットとして
    確かめられる）、そのうち送り先に無いものを返す。"""
    tip, head = span
    commits = _record_commits(record)
    rows = [line.split() for line in git.run("rev-list", "--reverse", "--parents", f"{tip}..{head}", "--").splitlines()]
    outside = [row[0] for row in rows]
    arrived = held[tip] if tip in held else held[head] - set(outside)
    if len(commits) == 2 and record.renamed in arrived:
        moved = _rewrite_after_rename(git, root, record, head, rows)
        if moved is None:
            return None
        save_migrate_record(root, moved)
        return [moved.commit] if moved.commit in outside else []
    if not rows:
        return [] if arrived == frozenset(commits) else None
    if len(rows) < len(commits) or len(rows[0]) != 2:  # 親の無いコミットかマージのコミットは、移行のコミットではない
        return None
    outgoing = outside[: len(commits)]
    parent = rows[0][1]
    renamed = parent if record.renamed == record.head else outgoing[0]  # 設定だけの移行は 1 つ目のコミットを持たない
    moved = dataclasses.replace(record, head=parent, renamed=renamed, commit=outgoing[-1], rewrite_base="")
    if _verified(git, root, moved) is not None:
        return None
    save_migrate_record(root, moved)
    return outgoing


def _rewrite_after_rename(
    git: Git, root: Path, record: issues_decide.MigrateRecord, head: str, rows: Sequence[Sequence[str]]
) -> Optional[issues_decide.MigrateRecord]:
    """名前の変更のコミットが送り先に届いた後で作り直された参照の書き換えを探し、その親の上の書き換えとして照らして通った記録を返す。
    見つからなければ None。名前の変更は探索ごとに 1 回だけ確かめ（`check_renamed`）、候補は `_rewrite_candidates` の順に照らす。
    候補の親から書き換えを求められない（その時点の用語集の設定が壊れていたなど）ときは、その候補の不一致として次へ進む。"""
    try:
        check_renamed(git, record)
    except MigrateError:  # noqa: NDF401 外部コマンド: git で読んだ名前の変更が記録と合わなければ、呼び出し元が確かめられない理由を示して止まる
        return None
    for commit, parent in _rewrite_candidates(git, record, head, rows):
        if _rewrite_fault(git, root, record, commit, parent) is None:
            moved = dataclasses.replace(record, commit=commit, rewrite_base=parent)
            _VERIFIED.add((moved.head, moved.renamed, moved.commit))
            return moved
    return None


def _rewrite_fault(git: Git, root: Path, record: issues_decide.MigrateRecord, commit: str, parent: str) -> Optional[str]:
    """候補 `commit` が `parent` の上の参照の書き換えと一致しない理由。一致すれば None。"""
    try:
        check_rewrite_on(git, record, parent, commit, issues_refs.settings_rel_of(root))
    except ScanError as exc:  # `MigrateError` もここで受ける（その派生）
        return exc.detail
    return None


def _rewrite_candidates(
    git: Git, record: issues_decide.MigrateRecord, head: str, rows: Sequence[Sequence[str]]
) -> Iterator[tuple[str, str]]:
    """作り直した参照の書き換えの候補（コミット, 実際の親）を、照らす順に返す。

    まず送り先に無いコミットの先頭（同期の前に rebase しただけならこれが書き換え。ここまでは git を起動しない）。通らなければ、
    名前の変更より後のコミットとその変えたファイルを 1 回の `git log --raw` で読む（候補は送り先にあるコミットも含むので、送り先に
    無いコミットの一覧からは求められない）。本文を読んで照らす前に、変えた後の blob が記録の書き換えた後の blob と一致するコミット
    （送り先で文書を改名していても一致する）を、次に記録の書き換えたパスに触れたコミット（送り先の編集の上に載せ直したとき）を
    古い順に返す。blob の ID は短縮した形と前方一致で比べる（並びを決めるだけで、採るかは本文を読んで照らした結果で決める）。マージのコミットと、
    どちらにも当たらないコミットは照らさない。"""
    first = rows[0][0] if rows and len(rows[0]) == 2 else None
    if first is not None:
        yield first, rows[0][1]
    if not record.rewritten:
        return
    out = git.run("log", "--no-show-signature", "--reverse", "--raw", "--format=%x00%H %P", f"{record.renamed}..{head}")
    after, paths = {v[2] for v in record.rewritten.values()}, set(record.rewritten)
    by_blob: list[tuple[str, str]] = []
    by_path: list[tuple[str, str]] = []
    for chunk in out.split("\0")[1:]:
        header, _, raw = chunk.partition("\n")
        ids = header.split()
        if len(ids) != 2 or ids[0] == first:
            continue
        changes = [line.split("\t", 1) for line in raw.splitlines() if line.startswith(":") and "\t" in line]
        if any(blob.startswith(meta.split()[3].rstrip(".")) for meta, _ in changes for blob in after if blob):
            by_blob.append((ids[0], ids[1]))
        elif any(path in paths for _, path in changes):
            by_path.append((ids[0], ids[1]))
    yield from by_blob
    yield from by_path


def migration_commits(git: Git, root: Path, tip: str, head: str) -> tuple[list[str], list[str]]:
    """完了した移行の記録のコミット（記録の順）と、送ってはいけない理由。記録が無ければ（[], []）。

    記録のコミットが手元の HEAD の履歴にあれば、移行の全体を確かめる。無ければ（送り先が進み、rebase で作り直された）、送り先に無い
    コミットを、送り先に届いたコミットも含めた移行の全体で照らす（`_remade_by_rebase`）。確かめられなければ送らない理由を返す。
    送り先の包含は、手元の HEAD の包含と送り先に無いコミットの範囲から求め、手元にあるかの確かめを繰り返さない。"""
    try:
        record = _done_record(root)
    except ScanError as exc:
        return [], [f"移行の記録を読めない: {exc.detail}"]
    commits = _record_commits(record)
    if record is None or not commits:
        return [], []
    mine = git.contained(commits, head)
    if mine == frozenset(commits):
        fault = _verified(git, root, record)
        return (commits, []) if fault is None else ([], [f"移行のコミットが記録の移動と合わない: {fault}"])
    outgoing = _remade_by_rebase(git, root, record, (tip, head), {head: mine})
    if outgoing is not None:
        return outgoing, []
    return [], [
        f"移行の記録のコミット（{', '.join(c[:12] for c in commits)}）を手元の履歴で確かめられない。ndf records issues migrate をやり直す"
    ]
