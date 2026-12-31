"""`ndf supervisor` が起動する負債の巡回の測り（`ndf supervisor --debt`。#6685）: 版上げの測りと同じ物差しで 1 回測る。AI を呼ばない。
測りの契機の設定（`patrol_timing`）もここが持つ（計画の外の口 `World` からも読む）。

1. ベースブランチとタグを取得し、前に測ったコミット（測りの記録 `debt.RECORD`）から今の先頭までを測る。記録が無ければ、版上げの測りと
   同じ探し方（`gather.measured_prev`）の最後のバージョンを起点にする。それも無ければ測らずに、今の先頭を起点として記録するだけにする（#6682）
2. 上限（`.ndf/release.json` の `debt`。先頭のコミットから読む）を超えたら、開いている負債のリファクタリングの Issue（版上げの題でも巡回の題でも）の
   番号の最も大きい 1 件を今回の測りで書き直し、範囲と超えた量をコメントに足す。無ければ巡回の題（`debt.PATROL_TITLE`）で起票する
3. 測れたら今の先頭を記録に残す。git・GitHub を読めずに落ちたら記録を書かず、次の契機で同じ範囲を測り直す

入力（契機の文）は `ndf supervisor` が `ndf run` の記録の保存先の `IN` に書き、結果 JSON は標準出力の最後の 1 行に出す
（`ndf supervisor` が `OUT` へ向けて読む）。入力の `AUDIT` が真なら、増えの測りの代わりにリポジトリの全体を測る（`debt_audit`。#6153）。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from ndf import cli
from ndf.adapters import git, github
from ndf.contracts import limits, result
from ndf.core import branch_strategy, places, settings
from ndf.domains.queue import base_span, release_run
from ndf.domains.release import gather, names_decide, ndf_settings, version_store
from ndf.domains.run import debt, debt_audit, destination, release, trackers

# 結果 JSON の tool と、計画がこの子プロセスを起動するオプション（`ndf supervisor --debt`）
TOOL = cli.tool_of(f"{__package__}.cli")
OPTION = "--debt"
# 結果の metrics のキー
KEY = "debt"
# `ndf supervisor` が書く入力・起動したプロセスの記録・標準出力・標準エラーのファイル（`ndf run` の記録の保存先の中）
IN, STARTED, OUT, ERR = "debt-run.in.json", "debt-run.json", "debt-run.out", "debt-run.err"
# 入力の、契機の文と、全体を測るかのキー
TRIGGER, AUDIT = "trigger", "audit"
# 契機の設定のキーと、書いていないときのフェーズごとの既定を持つ上限の設定。フェーズが無ければ運用中の値
MERGED, DAYS, AUDIT_DAYS = "queue.debt_merged_pulls", "queue.debt_days", "queue.debt_audit_days"
PHASES = "queue.debt-patrol"
FALLBACK = "production"


@dataclass(frozen=True)
class Timing:
    """巡回が負債を測る契機の設定。0 はその契機で測らない。"""

    merged_pulls: int
    days: float
    audit_days: float = 0  # 全体の測りの間隔


def patrol_timing(main: str, environ: Mapping[str, str]) -> Timing:
    """リポジトリ `main` から見た契機の設定。書いていなければメインディレクトリの `.ndf/project.json` の `phase` ごとの既定。"""
    got = settings.Settings(Path(main), Path(main), environ)
    phases = limits.policy(PHASES).phases
    if phases is None:
        raise limits.LimitsError(f"{PHASES} にフェーズごとの既定（phases）が無い")
    row = phases[branch_strategy.project_phase(destination.config_in(Path(main))) or FALLBACK]

    def read(key: str, field: str) -> float:
        found = got.resolve(key)
        return float(row[field]) if found.scope == settings.DEFAULT else float(found.value)

    return Timing(int(read(MERGED, "count")), read(DAYS, "days"), read(AUDIT_DAYS, "audit_days"))


def patrol_folder(main: Path) -> Path:
    """入力と出力と測りの記録を置く、`ndf run` の記録の保存先。"""
    return places.resolve("ndf-run", main)


def patrol_base(main: Path) -> base_span.Base:
    """取得し直したベースブランチ（ブランチ戦略の `branches.base`。設定が無ければリモートの既定ブランチ）。PR をマージする所を測る。"""
    repo_git = git.Git(main)
    return base_span.refresh_base(repo_git, destination.main_base(main, repo_git, repo_git.remote()))


def write_trigger(folder: Path, trigger: str, audit: bool = False) -> None:
    """起動する測りの入力（契機の文と、全体を測るか）を書く。"""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / IN).write_text(json.dumps({TRIGGER: trigger, AUDIT: audit}, ensure_ascii=False), encoding="utf-8")


def patrol(main: Path, trigger: str) -> dict[str, Any]:
    """負債を 1 回測り、上限を超えたら起票か追記する。結果 JSON を返す。"""
    folder = patrol_folder(main)
    try:
        base = patrol_base(main)
        repo_git, remote = base.git, base.git.remote()
        gather.fetch_tags(repo_git, remote)
        strategy, formats = strategy_and_formats(main, base)
        hub = github.GitHub(repo_git.remote_repo(remote), github.client())
        record = debt.read_measured(folder)
        since = str(record["commit"]) if record is not None else _last_version(main, base, strategy, formats, hub.repo)
        if since is None:
            debt.write_measured(folder, base.head, debt.PATROLLED, "")
            said = f"前に測ったコミットも前のバージョンも無いので測らず、{base.branch} の先頭（{base.head[:12]}）を次の起点に記録した"
            return result.result(TOOL, result.OK, said, metrics={KEY: _metrics(None, base.head, [], "")})
        bounds = ndf_settings.load_at(repo_git, base.head).debt
        measured = debt.measure_span(repo_git, since, base.head, bounds, base.branch if strategy is None else strategy.production, formats)
        reasons = debt.exceeded(measured, bounds)
        issue = ""
        if reasons:
            commits = repo_git.run("rev-list", "--count", f"{since}..{base.head}").strip()
            span = (
                f"前に測ったコミット（{since[:12]}）から {base.branch} の先頭（{base.head[:12]}）までの "
                f"{commits} コミット・{len(measured.pulls)} 本の PR（契機: {trigger}）"
            )
            text = debt.body(measured, reasons, span, bounds, debt.refactoring_bugs(hub, measured.pulls), debt_audit.stopped_places(folder))
            if text:
                filed = trackers.open_tracker(main, lambda: hub, hub.repo)
                issue = _file_or_append(filed, base, text, reasons, span)
    except Exception as exc:  # noqa: BLE001 外部コマンド: git・GitHub のどの失敗でも、記録を書かずに理由を返し、次の契機で測り直す
        said = f"負債を測れない: {type(exc).__name__}: {exc}"
        return result.stopped(TOOL, "precondition", said, metrics={KEY: {**_metrics(None, None, [], ""), "error": said}})
    debt.write_measured(folder, base.head, debt.PATROLLED, issue)
    shown = "上限を超えなかった"
    if reasons:
        shown = f"上限を超えた{f'ので {issue} に載せた' if issue else f'が、{debt.NOTHING_TO_REDUCE}'}（{'・'.join(reasons)}）"
    said = f"{base.branch} の {since[:12]} から {base.head[:12]} までの負債を測り、{shown}"
    return result.result(TOOL, result.OK, said, metrics={KEY: _metrics(since, base.head, reasons, issue)})


def patrol_whole(main: Path) -> dict[str, Any]:
    """リポジトリの全体を 1 回測り、上限を超えた所を 1 回に直す量だけ起票する（#6153）。結果 JSON を返す。"""
    try:
        base = patrol_base(main)
        repo_git = base.git
        hub = github.GitHub(repo_git.remote_repo(repo_git.remote()), github.client())
        bounds = ndf_settings.load_at(repo_git, base.head).debt
        scope = debt_audit.Scope(repo_git, base.head, base.branch, bounds, patrol_folder(main))
        got = debt_audit.audit(trackers.open_tracker(main, lambda: hub, hub.repo), scope)
    except Exception as exc:  # noqa: BLE001 外部コマンド: git・GitHub のどの失敗でも、記録を書かずに理由を返し、次の間隔で測り直す
        said = f"負債の全体を測れない: {type(exc).__name__}: {exc}"
        return result.stopped(TOOL, "precondition", said, metrics={KEY: {**_metrics(None, None, [], ""), "error": said}})
    metrics = {**_metrics(None, base.head, list(got.exceeded), got.filed), "stopped": list(got.stopped)}
    return result.result(TOOL, result.OK, f"{base.branch} の先頭（{base.head[:12]}）の全体: {got.said}", metrics={KEY: metrics})


def _metrics(since: Optional[str], head: Optional[str], reasons: list[str], issue: str) -> dict[str, Any]:
    return {"since": since, "head": head, "exceeded": reasons, "filed": [issue] if issue else [], "error": None}


def strategy_and_formats(main: Path, base: base_span.Base) -> tuple[Optional[branch_strategy.Strategy], names_decide.NameFormats]:
    """先頭のコミットのブランチ戦略（`_strategy_if_declared`）と、範囲の PR を読むのに使うブランチとタグの名前の形。"""
    strategy = _strategy_if_declared(main, base)
    return strategy, names_decide.NameFormats(None) if strategy is None else names_decide.formats_of(strategy.section["release"])


def _strategy_if_declared(main: Path, base: base_span.Base) -> Optional[branch_strategy.Strategy]:
    """先頭のコミットのブランチ戦略。設定を書いていない（バージョンを出さない）リポジトリなら None。書いてあって壊れていれば `StrategyError`。"""
    if branch_strategy.SECTION not in destination.project_at(main, base.head):
        return None
    return branch_strategy.load_at_commit(base.git, base.head)


def _last_version(
    main: Path, base: base_span.Base, strategy: Optional[branch_strategy.Strategy], formats: names_decide.NameFormats, repo: str
) -> Optional[str]:
    """記録の無い初めての測りの起点: 版上げの測りと同じ探し方の最後のバージョン。無ければ None（最初のコミットには落ちない。#6682）。"""
    if strategy is None:
        return None
    store = version_store.load(main, strategy, repo)
    unit = release.release_unit(store, strategy, base.git, base.head)
    return gather.measured_prev(base.git, store, formats, unit, base.head, gather.RemoteTags(base.git, base.git.remote()))


def _file_or_append(filed: trackers.Tracker, base: base_span.Base, text: str, reasons: list[str], span: str) -> str:
    """開いている負債の Issue があれば番号の最も大きい 1 件を書き直して範囲と超えた量をコメントに足し、無ければ巡回の題で起票する。URL を返す。"""
    title = debt.PATROL_TITLE.format(branch=base.branch, head=base.head[:12])
    row = debt.latest_open(row for row in filed.open_rows() if filed.is_mine(row))
    if row is None:
        return filed.file(title, text, base.git.run("show", "-s", "--format=%cI", base.head).strip())
    detail = "\n".join([f"- 範囲: {span}", *(f"- 超えた量: {r}" for r in reasons)])
    return debt.rewrite_open(filed, row, debt.Rewrite(title, text, detail), debt.running_by_lock(base.git, base.git.remote()))


def patrol_ended(folder: Path) -> dict[str, Any]:
    """`ndf supervisor` が読む、終わった測りの結果（metrics の `debt` と `summary`）。止まっていれば `error` に理由。"""
    try:
        got = json.loads(release_run.written_last(folder / OUT))
        body = dict(got["metrics"][KEY])
    except (ValueError, KeyError, TypeError):  # noqa: NDF401 落ちた測りは結果 JSON を出さない
        reason = f"負債の測りが結果を出さずに終わった: {release_run.written_last(folder / ERR) or '標準エラーも空'}"
        return {**_metrics(None, None, [], ""), "summary": reason, "error": reason}
    return {**body, "summary": got["summary"], "error": None if got["status"] == result.OK else got["summary"]}


def main(main_dir: Path) -> dict[str, Any]:
    """`ndf supervisor --debt` の本体。"""
    inputs = json.loads((patrol_folder(main_dir) / IN).read_text(encoding="utf-8"))
    return patrol_whole(main_dir) if inputs[AUDIT] else patrol(main_dir, str(inputs[TRIGGER]))
