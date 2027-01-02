"""`ndf supervisor` の外の口: git・GitHub・AI・`ndf run` の起動（#5880）。

- Issue（チケット）の読み書きは Issue の管理先のアダプター（`trackers.open_tracker`。GitHub Issues か Redmine。#6347）へ渡し、PR・CI は GitHub で読む
- Issue・PR の状態は写しを持たず、そのつど管理先と GitHub から読む。ただし開いている Issue の一覧は、周の中で 1 回だけ読んで使い回し、2 周目からは
  差分だけを読む（`open_list`。SSOT は GitHub のまま、読みの写しだけを持つ。#6155）。`ndf run` の状態は各リポジトリの `ndf run` の記録（`.ndf/run`）から読む
- AI は読むだけの Tool でメインディレクトリへ閉じ込めて呼ぶ（`Outside.decide`）。指示は `workflow/queue/judge.md`。材料の Issue は流せる候補だけにし、
  流せないものは番号と件数だけを載せる。すべての Issue は `queue.stocktake` の秒ごとの棚卸しの周に渡す（#6155）
- 閉じる・追記するときは、根拠の値を本文の末尾へ足してから行う
- `ndf run` は Issue ごとに新しいセッションの子プロセスで起動し、終わるのを待たない（このプロセスが落ちても `ndf run` は続く）
- 承認を待つ `ndf run` の材料は記録の `approval` から読み、人の回答は `ndf run <番号> --approve`（却下なら `--reject <理由>`）で渡す（#5918）
- 中断の間は、流している Issue に `ndf run --stop` と同じ止める求め（`halt`）を書き、時間の上限を過ぎたら工程の境目を待たずに止める（緊急停止。#6425）
- 受け持ち（`domains.run.owners`）とマシン間のロック（`domains.run.lock`）は `git fetch` の 1 回で読み、このマシンの動いている `ndf run` のロックを延ばし、閉じた Issue のロックを外す（`own_locks`。#5926）
- 意味の順序は GitHub の Issue の依存（REST の `/issues/{番号}/dependencies/blocked_by`）へ足し、判断が外すと決めたものを外す。開いた blocked by の数は
  Issue の一覧の `issue_dependencies_summary.blocked_by` で読む
- 流してよい範囲の中の Issue も、開いている Issue の一覧のマイルストーン・ラベルと担当者から読む（#5958。`authors`）
- 止まりとみなした `ndf run` を止めるのは `ndf run --stop` と同じ口（`stop.stop_issues`）で行う（#5892）。最初に求めてから `queue.stop-now` の秒を
  過ぎても工程の境目に来なければ、`ndf run --stop --now` と同じ口（`stop.stop_now`）で緊急停止する（バージョンの入れ替えで止める前のバージョンのものも同じ。#6425）
- 本文の `## 着手の条件` が揃うのを待つ Issue はラベル `ndf: waiting` で絞った一覧で読み、名指しした Issue の状態と検索の件数は 1 回の
  GraphQL で読む。揃ったらラベルを外す（`start_waits`。#6154）
- 周の始めに、メインディレクトリがベースブランチにいて早送りできるときだけ早送りし、マージの後の設定を読む（`ndf worktree merged` と同じ
  `merged.sync_main`。未コミットの変更が塞げば見送り、stash も checkout もしない。#6619）
- 人へ知らせるときは、人との窓口のアダプター（`ask.window`）の知らせる口で、`ndf notify` と同じ Slack の口へ 1 回送る。設定は
  環境変数とメインディレクトリから上の `.env` から読み、宛て先とメンションはどちらにも無ければ設定のキー `notify.*` から読む。無ければ送らない（#5896・#6247）

デフォルトブランチの範囲の読み方は `base_span`、認証とアカウントの使用率は `account_state`、`ndf run` の状態は `run_progress`、
Issue の一覧とリポジトリの決まりは `judge_materials` に分け、ここは外の操作とつなぐだけにする。
"""

from __future__ import annotations

import functools
import json
import os
import subprocess
import sys
import time
from collections import defaultdict
from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import IO, Any, Optional, Union

from ndf import child_command, contracts, identity, process_group
from ndf.adapters import git, github, github_actions, publish
from ndf.adapters.github_pulls import pull_url
from ndf.contracts import limits
from ndf.core import places, sub_repository, tracker
from ndf.core import settings as core_settings
from ndf.domains.hooks import out_of_scope
from ndf.domains.ask import other_target, play, verify, window
from ndf.domains.queue import (
    person_holds,
    admission_rows, admission_world, approval_world,
    account_state, arrival_world, ask_overlap, asked_issue, authors, base_rerun, base_span, ci_jobs, closed_themes, connection_world, debt_run, debt_world, decisions, dependency_world, design_world, discover_run, doc_patrol_run, doc_patrol_world, doc_split_world, health, holds,
    judge_compare, judge_materials, judge_needs, ndf_bug, open_list, open_pulls, operation_world, pair_world, pairs, pause, proposal_ledger, proposal_world, queue_order, rebuilt_world, release_ask_world, release_run, release_world, run_progress, setting_patrol_world, shared_rows, slot_world, start_holds, sub_patrol_world, start_waits, stocktake_asks, stocktake_run, theme_files, ticket_target, tidy_world, transfer_settle, trigger,
    verifications, verify_plan, verify_results, verify_run, verify_usage, watch_health_world,
)  # fmt: skip
from ndf.domains.queue.own_locks import LockOps, move_issue_first
from ndf.domains.queue.owner_world import OwnerOps
from ndf.domains.queue.priority import RANK, rank_of
from ndf.domains.queue.scope import JUDGE_KEYS, assignee_of, is_issue, scope_of, tells_out_of_scope
from ndf.domains.queue.shape import (
    APPROVE_OPTION, REJECT_OPTION, ANSWERS, APPROVALS, CUT_OFF, ESCALATED, FACTS, FINISHED, HOLDS, NEWER_VERSION, NOT_ADMITTED, ORDER, OWNED, DEBTS, STOPPING_BUGS, RELEASE_ANSWER, RELEASE_ASK, RELEASE_HELD,
    RELEASE_RUN, RELEASE_STOP, REPEATED, STOCKTAKE_AT, STOCKTAKE_PENDING, UNBLOCK, VERIFYING, VERSIONED, WAITS, by_option, without_names,
)  # fmt: skip
from ndf.domains.release import ndf_settings
from ndf.domains.worktree import mainlock, merged
from ndf.domains.run import (
    children, debt, destination, flow, halt, leftover, lock, need_reason, on_github, order, outcome, queue_slot,
    report, skill_files, start_conditions, stop, stops, strays, talk_form_decide, tmp_sweep, trackers, upgrade,
)  # fmt: skip
from ndf.domains.run.issue_history import Histories
from ndf.domains.run.issues import GitHubIssues
from ndf.domains.run.outside import Failed, Outside
from ndf.domains.run.spend import Spend

PROMPT = "workflow/queue/judge.md"
SCHEMA = judge_materials.SCHEMA
LIMIT = judge_compare.LIMIT
# 進まない `ndf run` に止める求めを書いてから、緊急停止へ切り替えるまでの秒の方針（#6425）
STOP_NOW = "queue.stop-now"
# 判断の AI へ開いている Issue のすべてを渡す棚卸しの間隔の秒の方針（#6155）
STOCKTAKE = "queue.stocktake"
# 定期実行の起動のイベント。このイベントで動いたチェックの失敗では、デフォルトブランチのマージを止めない（#6094）
# 棚卸し（`ndf supervisor --stocktake`）を起動したときの、このプロセスの起動の表のキー（#6439）
STOCKTAKE_KEY = -1
# 棚卸しの子プロセスを起動するサブコマンドと引数
STOCKTAKE_ARGS = (stocktake_run.TOOL, stocktake_run.OPTION)
# 課題発見（`ndf discover --plan`）を起動したときの、このプロセスの起動の表のキーと、起動するサブコマンドと引数（#6576）
DISCOVER_KEY = -2
DISCOVER_ARGS = (discover_run.TOOL, discover_run.PLAN)
# `ndf verify <確かめの Issue>` を起動したときの、このプロセスの起動の表のキーの起点（キーは起点から Issue の番号を引いた値。#6386）
VERIFY_KEY = -1_000_000
# 確かめのサイクルの仕分けの AI の指示と回答の形
SORT_PROMPT, SORT_SCHEMA = "workflow/verify/sort.md", "workflow/verify/sort.schema.json"
# 利用の記録で拾う（`ndf verify --usage`）の突き合わせの AI の指示と回答の形（#6675）
USAGE_PROMPT, USAGE_SCHEMA = "workflow/verify/usage.md", "workflow/verify/usage.schema.json"
# 判断の材料に載せる、リポジトリの計画の項目。確かめ待ち（`verifying`）は材料が作り直した 1 つだけを渡す。計画の側は判断の後に
# 直るので、マージの直後には古い（#6557）
PLAN_KEYS = (
    RANK,
    *JUDGE_KEYS,
    "queue",
    ORDER,
    "running",
    "stuck",
    "asks",
    "release",
    RELEASE_HELD,
    RELEASE_ANSWER,
    RELEASE_ASK,
    RELEASE_RUN,
    RELEASE_STOP,
    REPEATED,
    APPROVALS,
    ANSWERS,
    "locked",
    OWNED,
    "blocked",
    UNBLOCK,
    WAITS,
    HOLDS,
    ESCALATED,
    STOCKTAKE_PENDING,
    FACTS,
    DEBTS,
    STOPPING_BUGS,
)


def _read_or_error(read: Callable[[], Any]) -> Any:
    """判断の材料 1 つ。読めなければ理由（`error`）を載せる。"""
    try:
        return read()
    except Exception as exc:  # noqa: BLE001 外部コマンド: git・GitHub のどの失敗でも、ほかの材料で判断を続ける
        return {"error": f"{type(exc).__name__}: {exc}"}


def _stocktake_due(entry: Mapping[str, Any]) -> bool:
    """棚卸しの周か: まだ棚卸しをしていないか、前の棚卸しから `queue.stocktake` の秒が過ぎた（#6155）。"""
    at = entry.get(STOCKTAKE_AT)
    if at is None:
        return True
    return (datetime.now(timezone.utc) - datetime.fromisoformat(at)).total_seconds() >= limits.seconds(STOCKTAKE)


def _started_name(key: int) -> str:
    """起動の表のキー `key` のプロセスを、計画のプロセスを起動し直した後も見分ける記録の名前（`release_run`）。"""
    children = {
        STOCKTAKE_KEY: stocktake_run, DISCOVER_KEY: discover_run, debt_world.DEBT_KEY: debt_run, watch_health_world.HEALTH_KEY: health,
        doc_patrol_world.DOC_KEY: doc_patrol_run,
    }  # fmt: skip
    if key in children:
        return str(children[key].STARTED)
    named = {**dependency_world.STARTED_NAMES, **setting_patrol_world.STARTED_NAMES}
    if key in named:
        return named[key]
    if key <= VERIFY_KEY:
        return f"verify-{VERIFY_KEY - key}.json"
    return release_run.STARTED if key == release_world.RELEASE else release_run.run_mark(key)


class World(
    approval_world.ApprovalOps,
    admission_world.AdmissionOps,
    debt_world.DebtPatrolOps,
    arrival_world.ArrivalOps,
    connection_world.ConnectionOps,
    dependency_world.DependencyOps,
    design_world.DesignOps,
    doc_patrol_world.DocPatrolOps,
    doc_split_world.DocSplitOps,
    LockOps,
    OwnerOps,
    rebuilt_world.RebuiltOps,
    release_ask_world.ReleaseAskOps,
    shared_rows.AnswerOps,
    release_world.ReleaseOps,
    setting_patrol_world.SettingPatrolOps,
    open_pulls.OpenPullsOps,
    pair_world.PairOps,
    operation_world.OperationOps,
    proposal_world.ProposalOps,
    slot_world.SlotOps,
    sub_patrol_world.SubPatrolOps,
    ticket_target.TargetOps,
    watch_health_world.HealthOps,
):
    """外の操作。`main` はリポジトリのメインディレクトリのパス（文字列）。テストは同じ名前の操作を持つ偽物に差し替える。

    `concurrency` は、上限を設定に書いていないとき（`concurrency.saved_limit` が無い）に同時に流す `ndf run` の数、`account` は AI を起動するアカウントの明示の名前。"""

    def __init__(self, concurrency: int, account: Optional[str] = None):
        self.concurrency, self.account = concurrency, account
        self._procs: dict[tuple[str, int], subprocess.Popen[bytes]] = {}
        self._lists: dict[str, open_list.OpenList] = {}
        self._books = {}
        self._closed: defaultdict[str, closed_themes.ClosedThemes] = defaultdict(closed_themes.ClosedThemes)
        # リポジトリごとの、メインディレクトリを早送りしなかった前の周の理由（`sync_main`。#6619）
        self._sync_said: dict[str, Optional[str]] = {}
        self._unused_said: set[tuple[str, tuple[str, ...]]] = set()
        # リポジトリごとの、負債の測りの契機に数えたマージの数（起点の時刻とベースブランチの先頭が同じ間は読み直さない。#6685）
        self._merged: dict[str, tuple[str, str, int]] = {}
        # リポジトリごとの、変更が届いたかを決めるために GitHub から読んだ値（`arrivals`。#7245）
        self._arrived: defaultdict[str, arrival_world.Kept] = defaultdict(arrival_world.Kept)
        # リポジトリごとの、作りが済んだかを決めるために GitHub から読んだ値（`built_issues`。`arrivals` とは読み直す時刻が違う。#7246）
        self._built: defaultdict[str, arrival_world.Kept] = defaultdict(arrival_world.Kept)
        # Issue ごとの、題と本文を照らした結果（`admission_world`。#7597）
        self._contents: dict[tuple[str, int], admission_world.Look] = {}
        self._histories: Histories = {}  # 読んだ編集の履歴の覚え（#7856）
        self._tidy = tidy_world.Tidier()  # 作業場所とコンテナの片付けの間隔（#6751）

    def _git(self, main: str) -> git.Git:
        return git.Git(Path(main))

    def _hub(self, main: str) -> github.GitHub:
        return github.GitHub(self._git(main).remote_repo(), github.client())

    def _issues(self, main: str) -> trackers.Tracker:
        """リポジトリの Issue の管理先のアダプター（GitHub Issues か Redmine。#6347）。"""
        return trackers.open_tracker(Path(main), lambda: self._hub(main), histories=self._histories)

    def repo_name(self, main: str) -> str:
        """リポジトリの名前（`owner/repo`）。"""
        return str(self._git(main).remote_repo())

    def fresh_issues(self) -> None:
        """次に読む開いている Issue の一覧を、GitHub と合わせてから使う（周の始めと、流す前の読み直しで呼ぶ）。"""
        for found in self._lists.values():
            found.stale()

    def _open_rows(self, main: str, issues: trackers.Tracker) -> list[dict[str, Any]]:
        """開いている Issue と PR の一覧（`open_list.OpenList`）。周の中では同じ写しを使い回す。"""
        return self._lists.setdefault(main, open_list.OpenList()).rows(issues)

    def sync_main(self, main: str, before: Optional[dict[str, Any]] = None) -> Optional[dict[str, Any]]:
        """メインディレクトリがベースブランチにいて早送りできるときだけ早送りする（#6619）。見送り・失敗は計画を止めず、
        理由が前の周と変わったときだけ標準エラーに出す（同じ理由を周ごとに繰り返さない）。

        見送ったままベースブランチが進んでいれば、理由・遅れているコミットの数・塞いでいるファイルを返す（進んでいなければ None）。
        git や設定を読めない周は、直ったかが分からないので前の周の値 `before` を返す（#7394）。"""
        repo_git = self._git(main)
        rec, behind = merged.Record(), before
        try:
            base = merged.strategy_of(Path(main), None).base
            with mainlock.held(repo_git):
                merged.sync_main(repo_git, base, remote := repo_git.remote(), rec)
            late = repo_git.commits_behind(f"{remote}/{base}")
            behind = {"reason": merged.held_reason(rec), "behind": late, "files": rec.blocking} if late else None
        except Exception as exc:  # noqa: BLE001 外部コマンド: git・ブランチ戦略の設定が読めなくても周は続け、次の周でやり直す
            rec.stopped = f"{type(exc).__name__}: {exc}"
        reason = merged.held_reason(rec)
        if reason is not None and self._sync_said.get(main) != reason:
            print(f"{main} のメインディレクトリを早送りしない: {reason}", file=sys.stderr, flush=True)
        self._sync_said[main] = reason
        return behind

    def limits(self, main: str) -> Mapping[str, Any]:
        """判断を回す起点の値（`queue`）。使わない設定が残っていれば、名前を標準エラーで 1 度だけ知らせて続ける（#7752）。"""
        found = ndf_settings.load(Path(main))
        if found.unused and (main, found.unused) not in self._unused_said:
            print(f"{main} の {ndf_settings.unused_text(found.unused)}", file=sys.stderr, flush=True)
            self._unused_said.add((main, found.unused))
        return found.queue

    def auth(self, main: str) -> dict[str, str]:
        return account_state.auth_problems(lambda: self._hub(main), Path(main), self.account)

    usage = staticmethod(account_state.account_usages)
    disk_low = staticmethod(tidy_world.disk_low)  # 空きが下限を下回ったときの理由（#6751）
    checks_busy = staticmethod(start_holds.checks_busy)  # 検査の待ちが長く続くときの理由（#8212）

    def tidy(self, main: str) -> Optional[list[dict[str, Any]]]:
        return self._tidy(main, lambda: self._hub(main), lambda: self._issues(main))

    def _base(self, main: str) -> base_span.Base:
        return base_span.refresh_base(self._git(main))

    def _since(self, main: str) -> tuple[git.Git, str, str, str, str]:
        """`_base` の値に、前のバージョンとその時刻を添える。"""
        base = self._base(main)
        return (*base, *base_span.previous_version(base))

    def measure(self, main: str, last: Optional[Mapping[str, Any]]) -> trigger.Measured:
        found = self._base(main)
        repo_git, base, head = found
        version = base_span.latest_version(found)
        if last is None:
            return trigger.Measured(head, 0, 0, version)
        lines = self._lines(main, repo_git, last["commit"], head)
        return trigger.Measured(head, lines, len(base_span.pulls_merged_after(self._hub(main), base, last["at"])), version)

    def _lines(self, main: str, repo_git: git.Git, since: str, until: str) -> int:
        """変更の量（追加した行数と削除した行数の和）。"""
        return sum(debt.changed_lines(repo_git, since, until, ndf_settings.load(Path(main)).debt))

    def base_ci(self, main: str) -> Optional[dict[str, Any]]:
        """デフォルトブランチの最新のコミットの CI が落ちていれば、ブランチ・コミット・マージを止める落ちたチェック（`failed`）と、
        止めない落ちたチェック（`loose`。必須のチェックでないか、定期実行 `schedule` で動いたもの。#6094）の名前。落ちていなければ None。"""
        _git, branch, head = self._base(main)
        return base_rerun.read_base_ci(self._hub(main), branch, head)

    def rerun_setup(self, main: str, commit: str, names: Sequence[str]) -> Optional[bool]:
        """デフォルトブランチのコミット `commit` の落ちたチェック `names` が準備のステップだけで落ちていれば流し直す（#6660）。"""
        return base_rerun.rerun_setup_failures(self._hub(main), commit, names)

    def base_settled(self, main: str) -> bool:
        """デフォルトブランチの最新のコミットのチェックがすべて終わったか（#6660）。"""
        return base_rerun.checks_done(self._hub(main), self._base(main).head)

    def recent_ci_jobs(self, main: str, seen: Optional[int]) -> Optional[dict[str, Any]]:
        """デフォルトブランチの最新の終わった実行が `seen` から変わっていれば、その ID（`run`）・ブランチ・ワークフローごとに直近の実行の
        ジョブの行（新しい順。`ci_jobs.job_rows`）。上限は最新の実行のコミットのワークフローから読む。変わっていなければ None（#6484）。"""
        _git, branch, _head = self._base(main)
        hub = self._hub(main)
        runs = github_actions.branch_runs(hub, branch)
        if not runs or runs[0]["id"] == seen:
            return None
        return {"run": runs[0]["id"], "branch": branch, "jobs": ci_jobs.read_job_rows(hub, runs)}

    def issue_closed(self, main: str, number: int) -> bool:
        """Issue が閉じているか（「まだ出さない」に添えた条件が満ちたか。#6110）。"""
        return self._issues(main).is_closed(number)

    def reopen(self, main: str, number: int) -> bool:
        """Issue が閉じていれば開き直す。開き直したか（#6094）。"""
        return self._issues(main).reopen(number)

    def hold_merges(self, main: str, fix: Optional[int], reason: str) -> None:
        order.hold_merges(self._run_folder(main), fix, reason)

    def lift_merges(self, main: str) -> None:
        order.lift_merges(self._run_folder(main))

    def release_scope(self, main: str) -> dict[str, Any]:
        """前のバージョンからの変更の量と、入る PR。"""
        repo_git, base, head, since, at = self._since(main)
        pulls = [{"number": p["number"], "title": p["title"]} for p in base_span.pulls_merged_after(self._hub(main), base, at)]
        return {"since": since, "lines": self._lines(main, repo_git, since, head), "pulls": pulls}

    def downstream(self, main: str) -> list[dict[str, Any]]:
        *_base, since, at = self._since(main)
        return base_span.downstream(self._hub(main), since, at)

    def release_hold(self, main: str) -> Optional[str]:
        """自動の PATCH を待たせる理由。前のバージョンから `patch_interval_hours` が過ぎたか、利用先が待っている直しがあれば None（#6076）。"""
        found = self._base(main)
        version = base_span.latest_version(found)  # 別のプロセスが出したバージョンも見るよう、タグを取得してから測る
        _since, at = base_span.previous_version(found)
        until = datetime.fromisoformat(at) + timedelta(hours=self.limits(main)["patch_interval_hours"])
        if datetime.now(timezone.utc) >= until or base_span.consumers_waiting(self._hub(main), version, at):
            return None
        return f"前のバージョン {version} から間が無いので、{until.isoformat(timespec='minutes')} まで直しをまとめて待つ"

    def rules(self, main: str) -> dict[str, Any]:
        """リポジトリの決まり（`judge_materials.repo_rules`）。宛て先のブランチは `ndf run` と同じく、メインディレクトリの設定の `branches.base`（無ければ既定ブランチ）。"""
        repo_git = self._git(main)
        remote = repo_git.remote()
        error = None
        try:
            base = destination.main_base(Path(main), repo_git, remote)
        except Failed as exc:  # 壊れた設定でも判断は止めず、既定ブランチで読んで理由を添える
            error, base = str(exc), self._base(main).branch
        repo_git.fetch_branch_or_raise(remote, base)
        try:
            project = destination.project_at(Path(main), f"{remote}/{base}")
        except Failed as exc:  # 有るのに読めない設定は既定に倒さず、問う側に倒して理由を添える
            error, project = str(exc), {}
        rules = judge_materials.repo_rules(project, base)
        if error is None:
            return rules
        # 宛て先が分からなければ問う側に倒す（#6065）
        return {**rules, "error": error, "approval": {**rules["approval"], "production": True}}

    def _run_folder(self, main: str) -> Path:
        return places.resolve("ndf-run", Path(main))

    def _alive(self, main: str, key: int) -> bool:
        """計画が起動した `ndf run` が動いているか。計画のプロセスを起動し直した後は、起動の直後に書いた記録で見分ける（#6295）。"""
        proc = self._procs.get((main, key))
        if proc is not None:
            return proc.poll() is None
        return release_run.started_alive(self._run_folder(main), _started_name(key))

    def _watch(self, main: str) -> dict[str, Callable[[int], Any]]:
        """`run_progress.read_states` へ渡す、`ndf run` が動いているか（`alive`）と起動した時刻（`started`。記録から読む。#6756）の読み手。"""
        folder = self._run_folder(main)
        return {"alive": lambda n: self._alive(main, n), "started": lambda n: release_run.started_at(folder, _started_name(n))}

    def _rows(self, main: str, numbers: Sequence[int]) -> list[dict[str, Any]]:
        """`numbers` の `ndf run` の進み具合の行。`numbers` が空なら、すべての記録を読まずに空。"""
        return report.progress_rows(self._run_folder(main), numbers) if numbers else []

    def run_states(self, main: str, numbers: Sequence[int]) -> dict[int, run_progress.State]:
        if not numbers:
            return {}
        notes = stops.read(self._run_folder(main), numbers)
        unseen = {n for n, note in notes.items() if note["kind"] == stops.CHECK_MISSING}
        noted = {n: str(note["kind"]) for n, note in notes.items() if note["kind"] in (CUT_OFF, NOT_ADMITTED)}
        # ほかのマシンの子の記録で始めなかった Issue は、落ちた（lost）でなく止まりと読む（#6184）
        rows = [report.with_stop(r, notes[n]) if (n := int(r["name"][1:])) in notes else r for r in self._rows(main, numbers)]
        return run_progress.read_states(rows, numbers, unseen=unseen, noted=noted, **self._watch(main))

    def code_left(self, main: str, numbers: Sequence[int]) -> dict[int, int]:
        """`partial` で終わり、残りにコードの作業があり流し直せる（`leftover.waits` が偽）Issue → 残りの受け入れ条件の件数（#6557・#6608）。"""
        issues = self._issues(main)
        found = {int(r["name"][1:]): r for r in self._rows(main, numbers) if r["result"] == flow.PARTIAL}
        return {n: len(row["unmet"]) for n, row in found.items() if not leftover.waits(row, issues.body(n))}

    def found_outside(self, main: str, numbers: Sequence[int]) -> dict[int, list[dict[str, Any]]]:
        """`numbers` の `ndf run` の AI が見つけた範囲外の Issue（Issue の番号 → 回答の行。無いものは入れない。#7568）。"""
        rows = report.issue_records(self._run_folder(main), numbers) if numbers else []
        return {row["issue"]: list(found) for row in rows if (found := out_of_scope.found_in(row))}

    def sweep_scratch(self, main: str) -> None:
        """落ちた `ndf run` が残した一時領域とプロセス、終わった `ndf run` のプロセスの残りを片付ける（#5970・#7213）。
        消せなければ次の周で消し直す。コンテナの中なら、`/tmp` に残った
        終わった会話の作業用フォルダと直に作られたものも片付ける（#6754）。"""
        children.sweep_scratch(folder := self._run_folder(main))
        strays.stop_forgotten(folder, Path(main))
        tmp_sweep.sweep_due(folder)

    def newer_version(self, main: str, numbers: Sequence[int]) -> Optional[dict[str, Any]]:
        """このプロセスと同じバージョンの `ndf run` が NDF の新しいバージョンのために止まっていれば、そのバージョンと `bin/ndf`
        （記録の `relaunch`）。前のバージョンの止まりは、もう起動し直しているので数えない。"""
        rows = self._rows(main, numbers)
        return next((r[NEWER_VERSION] for r in rows if NEWER_VERSION in r and r[NEWER_VERSION]["from"] == upgrade.OWN_VERSION), None)

    def blocked(self, main: str, recheck: Sequence[int] = ()) -> list[int]:
        """開いた blocked by を待つ、開いている Issue（`judge_materials.blocked_issues`）。`recheck` は写しの集計を読み直す Issue（#6792）。"""
        self._lists.setdefault(main, open_list.OpenList()).recheck(issues := self._issues(main), recheck)
        return judge_materials.blocked_issues(issues, self._open_rows(main, issues), lambda numbers: self._rows(main, numbers))

    def parents(self, main: str) -> list[int]:
        """子の Issue を持つ、開いている Issue。"""
        return [row["number"] for row in self._open_rows(main, self._issues(main)) if judge_materials.sub_issues(row)["total"]]

    def theme_rows(self, main: str) -> list[dict[str, Any]]:
        """テーマを決めるための、開いている Issue と閉じた Issue の行（`themes.theme_row`。#7231）。"""
        return self._closed[main].rows(issues := self._issues(main), self._open_rows(main, issues))

    def run_files(self, main: str, numbers: Sequence[int]) -> dict[int, list[str]]:
        """始めた Issue の作業場所で変わっているファイル（`theme_files.run_files`。#7242）。"""
        return theme_files.run_files(report.issue_records(self._run_folder(main), numbers)) if numbers else {}

    def hold_states(self, main: str, refs: Sequence[holds.Ref]) -> dict[holds.Ref, dict[str, bool]]:
        """人の要望で待たせている Issue の待つ相手（別のリポジトリも可）が、閉じているか・始まっているか（管理先の `hold_states`。#6628）。"""
        return self._issues(main).hold_states(refs)

    def waiting_rows(self, main: str) -> list[dict[str, Any]]:
        """ラベル `ndf: waiting` の付いた開いている Issue の番号・本文の更新時刻・本文（#6154）と、ラベル `ndf: running (<マシン>)` があるか（#6804）。"""
        rows = self._issues(main).waiting_rows()
        return [start_waits.waits_row(r) for r in rows if is_issue(r)]

    def queued_rows(self, main: str, numbers: Sequence[int]) -> list[dict[str, Any]]:
        """これから始める Issue の番号と本文（`waiting_rows` と同じ形。更新時刻は持たない。#7093）。"""
        return [{"number": n, "updated_at": None, "body": row["body"]} for n, row in self._issues(main).rows_of(numbers).items()]

    def condition_states(
        self, main: str, refs: Sequence[start_waits.Ref], queries: Sequence[str]
    ) -> tuple[dict[start_waits.Ref, bool], dict[str, int]]:
        """名指しした Issue が閉じたかと、検索の件数（GitHub は 1 回の GraphQL で読む）。"""
        return self._issues(main).condition_states(refs, queries)

    def apply_verification(self, main: str, question: Mapping[str, Any]) -> dict[str, Any]:
        """人が回答した検証リクエストで対象の Issue を変え、変えた結果を返す（#6389）。"""
        found = verify.other_issue(question["request"])
        if found is None:
            return verifications.change_issue(question, self._issues(main))
        repo, number = found
        hub = github.GitHub(repo, github.client())
        contents = other_target.contents(other_target.own_repo(Path(main)), repo)
        guard = publish.Publisher(hub, accounts=frozenset()).guarded
        target = verifications.Target(GitHubIssues.of(hub), number, contents, lambda text: guard(text)[0][0])
        return verifications.change_issue(question, self._issues(main), target)

    def apply_decision(self, main: str, question: Mapping[str, Any]) -> dict[str, Any]:
        """人が回答した決めることの質問で対象の Issue を変え、変えた結果を返す（#6437）。"""
        self.keep_approved_design(main, question)
        return decisions.apply_answer(question, self._issues(main))

    def ask_decision(self, main: str, number: int, condition: str, reason: Optional[str] = None) -> None:
        """Issue `number` の決めること `condition` を `ndf ask` の質問にして残す（#6437）。`reason` はレフェリーが上げた理由。
        質問の文には Issue の題・本文と、設計の承認なら設計の PR の本文と変えたファイルを使う（#6563）。"""
        issues = self._issues(main)
        link = issues.link(number)
        pull = decisions.design_url(condition, link)
        design = (None, "") if pull is None else self._design_to_approve(pull)
        found = asked_issue.read_asked(issues, number)
        facts = decisions.Facts(found.title, found.body, reason, *design, found.updated, found.unread)
        decisions.keep_decision(main, decisions.decision_question(main, number, link, condition, facts), found.body)

    def settled_reason(self, main: str, question: Mapping[str, Any]) -> Optional[str]:
        """決めることの質問 `question` がもう必要でない理由。必要なら None（#7658）。"""
        issues, number = self._issues(main), question[decisions.DECIDE]["issue"]
        return ask_overlap.settled_reason(question, issues.is_closed(number), issues.body(number))

    def referee_decide(self, main: str, number: int, condition: str, choice: str, reason: str) -> None:
        """レフェリーが決めた `decide:` の行 `condition` を、決めたことと理由と一緒に Issue `number` に残す（#6488）。"""
        if not decisions.decide_in_issue(self._issues(main), number, condition, choice, reason):
            raise ValueError(f"{tracker.shown_ref(main, number)} の本文の着手の条件に「{condition}」の行が無い")

    def note_progress(self, main: str, number: int, line: str) -> None:
        """Issue `number` の本文の `## 進行` に `line` を 1 行足す。同じ行があれば足さない（#6518）。"""
        start_conditions.add_line(self._issues(main), number, leftover.PROGRESS_SECTION, line)

    def referee_check(self, main: str, number: int, condition: str, environment: str) -> None:
        """Issue `number` の `human:` の行 `condition` を `check: <environment>:` の行に書き換える（#6488）。"""
        issues = self._issues(main)
        changed = start_conditions.human_to_check(issues.body(number), condition, environment)
        if changed is None:
            raise ValueError(f"{tracker.shown_ref(main, number)} の本文の着手の条件に、チェックの付いていない「{condition}」の行が無い")
        heading = start_conditions.HEADING
        issues.put_in_body(number, heading, f"{heading}\n\n{start_conditions.section_text(changed, heading)}\n")

    def tick_human(self, main: str, number: int, texts: Sequence[str]) -> None:
        """本文の `## 進行` で済んだ `human:` の行 `texts` に、行頭のチェックを付ける（#7093）。"""
        issues = self._issues(main)
        section = start_conditions.tick_human(issues.body(number), texts, start_waits.TICKED)
        if section is not None:
            issues.put_in_body(number, start_conditions.HEADING, section)

    def unlabel_waiting(self, main: str, number: int) -> None:
        """条件が揃った Issue から、ラベル `ndf: waiting` を外す。"""
        self._issues(main).unlabel_waiting(number)

    def issue_facts(self, main: str, numbers: Sequence[int]) -> list[dict[str, Any]]:
        """Issue ごとの題と、開いた blocked by の相手（リポジトリと番号）。読めない番号は入らない。"""
        return self._issues(main).issue_facts(numbers)

    def rank(self, main: str) -> Optional[int]:
        """リポジトリの優先（その clone の個人設定の `queue.priority`）。決めていなければ None。"""
        return rank_of(main, os.environ)

    def scope(self, main: str) -> Optional[dict[str, str]]:
        """リポジトリの流してよい範囲（その clone の個人設定の `queue.scope`）。決めていなければ None。"""
        return scope_of(main, os.environ)

    def assignee(self, main: str) -> str:
        """リポジトリの計画の対象を担当者で絞るか（その clone の個人設定の `queue.assignee`。#7113）。"""
        return assignee_of(main, os.environ)

    def is_sub_repository(self, main: str) -> bool:
        """リポジトリをサブリポジトリとして扱うか（計画が残した決まりがあるか。`core/sub_repository`）。"""
        return sub_repository.is_sub_repository(Path(main), os.environ)

    def put_in_scope(self, main: str, number: int, scope: Mapping[str, str]) -> None:
        """Issue を流してよい範囲へ入れる（マイルストーンを付けるか、ラベルを足す）。"""
        trackers.put_in_scope(self._issues(main), number, scope["kind"], scope["name"])

    def give_reason(self, main: str, number: int, origins: Sequence[int]) -> None:
        """サブリポジトリの Issue の本文に、元の Issue から写した必要な理由を書く（`need_reason.give`。#7104）。"""
        need_reason.give(self._issues(main), number, origins)

    def block(self, main: str, issue: int, by: int) -> None:
        """`issue` の blocked by に `by` を足す。"""
        issues = self._issues(main)
        issues.add_blocker(issue, issues.issue_id(by))

    def unblock(self, main: str, issue: int, by: int, repo: Optional[str]) -> str:
        """`issue` の blocked by から `repo`（owner/name。計画のリポジトリなら None）の `by` を外し、相手の owner/name を返す（#6769）。"""
        issues = self._issues(main)
        issues.remove_blocker(issue, issues.issue_id(by, repo))
        return repo or issues.repo

    def require_approval(self, main: str, number: int) -> None:
        """Issue に承認の前にマージしない指定（ラベル `ndf: approve-before-merge`）を付ける（#6300）。"""
        self._issues(main).require_approval(number)

    def wait_for_people(self, main: str, number: int, work: str) -> Optional[str]:
        """人の作業 `work` を本文の `## 着手の条件` の末尾に足し、条件待ちのラベルを付け、書く前の本文の `## 進行` を返す（#6330）。
        計画が条件を読む前に人が結果を書いても、揃ったと分かるよう、比べる元にする。
        章にある行（開いた質問が指す `decide:`・済んだ `after:` など）は残す。消すと、質問への回答がチェックを付ける行を見つけられない（#6617）。
        ラベルを先に付ける（`wait_on` と同じ理由）。"""
        issues = self._issues(main)
        before = leftover.progress_of(issues.body(number))
        issues.add_label(number, start_conditions.LABEL)
        start_conditions.add_line(issues, number, start_conditions.HEADING, start_conditions.rendered(work))
        return before

    def wait_added(self, main: str, number: int) -> dict[str, Any]:
        """流している間（#6617）かキューにある間（#7093）に着手の条件が足された Issue `number` に、本文を変えずに条件待ちのラベルを付け、
        条件待ちの一覧の行（番号・本文の更新時刻・本文）を返す。更新時刻は持たせず、次の周が本文を読み直す。"""
        issues = self._issues(main)
        issues.add_label(number, start_conditions.LABEL)
        return {"number": number, "updated_at": None, "body": issues.body(number)}

    def move_first(self, main: str, number: int) -> Optional[str]:
        """Issue `number` をマージの列の先頭へ移す。移せなければ理由（#6790）。"""
        return move_issue_first(self._git(main), self._run_folder(main), Path(main), number)

    def hold(self, main: str, numbers: Sequence[int], overdue: bool) -> None:
        pause.hold_runs(self._run_folder(main), numbers, overdue)

    def hold_back(self, main: str, numbers: Sequence[int]) -> None:
        """人が保留した Issue の `ndf run` を工程の境目で止める（#6986）。"""
        person_holds.ask_stop(self._run_folder(main), numbers)

    def settle_transfers(self, folder: Path, main: str, entry: Mapping[str, Any]) -> list[str]:
        """別のセッションへ渡した Issue を渡し終え、進められなかった理由を返す（#7593）。"""
        place = transfer_settle.Place(folder, main, self._run_folder(main), entry, self._issues(main), self._git(main))
        return transfer_settle.settle_all(place)

    def stop(self, main: str, numbers: Sequence[int]) -> list[int]:
        """`ndf run --stop` と同じ口で止め、止まりを確かめられなかった Issue を返す。その Issue にも工程の境目で止まる求めは残る。

        最初に求めてから `queue.stop-now` の秒を過ぎた Issue は、工程の境目を待たずに止める（緊急停止。#6425）。
        止めた後も計画が起動した `ndf run` が残っていれば、記録を書かずに固まっている（記録が前のプロセスのままで `--stop` が
        動いていないと読んだものを含む）ので、猶予の後に組ごと終わらせる（#6424）。"""
        folder = self._run_folder(main)
        late = [
            n for n in numbers if (since := halt.requested_since(folder, n)) is not None and time.time() - since >= limits.seconds(STOP_NOW)
        ]
        items, notes = stop.stop_now(folder, late, os.environ, halt.STALL_NOW_REASON) if late else ([], [])
        asked = stop.stop_issues(folder, [n for n in numbers if n not in late], os.environ)
        for note in notes + asked[1]:
            print(note, file=sys.stderr, flush=True)
        left = {int(item["name"][1:]): item["result"] for item in items + asked[0] if item["result"] in (halt.REQUESTED, halt.NOT_RUNNING)}
        ended = {n for n in left if self._end_own(main, n)}
        return [n for n, got in left.items() if got == halt.REQUESTED and n not in ended]

    def _end_own(self, main: str, number: int) -> bool:
        """計画が起動した Issue `number` の `ndf run` を、猶予の間に終わらなければ組ごと終わらせる。終わったか（起動したものが無ければ偽）。"""
        proc = self._procs.get((main, number))
        if proc is None or proc.poll() is not None:
            return proc is not None
        try:
            proc.wait(timeout=limits.seconds(process_group.STOP_TREE))
        except subprocess.TimeoutExpired:
            print(f"#{number} の ndf run が工程の境目に来ないので、プロセス {proc.pid} を終わらせる", file=sys.stderr, flush=True)
            process_group.stop_group(proc)
        return True

    def materials(self, main: str, entry: Mapping[str, Any], looked: Mapping[str, Any], wishes: Sequence[Any]) -> dict[str, Any]:
        """判断の材料。Issue ごとに最後の `ndf run` の結果（`partial` なら満たしていない受け入れ条件）と本文の `## 進行` を添え、
        `partial` で終わった開いている Issue を `verifying`（確かめ待ち。`## 進行` があれば確かめが済んだ）に並べる（#5906）。

        棚卸しの周（`stocktake`）でなければ、`issues` には流せる候補だけを載せ、流せない Issue は `held` に理由ごとの番号と件数だけを
        載せる。本文の先頭は、前の判断（`last`）の後に変わった Issue だけに付ける（#6155）。
        検証困難から切り出した Issue（`ndf: watch`）は `ndf run` で流さないので、棚卸しの周でも、実行の記録と一緒に材料から除く（#6890）。"""
        hub, issues = self._hub(main), self._issues(main)
        folder = self._run_folder(main)
        listed, rows = verify_results.without_watch(self._open_rows(main, issues), report.progress_rows(folder))
        faults = run_progress.confirmed_faults(rows, stops.read(folder))
        stocktake = _stocktake_due(entry)
        opened, held, verifying, foreign = judge_materials.sorted_issues(entry, listed, rows, stocktake)
        last = entry["last"]
        merged = [] if last is None else base_span.merged_material(hub, self._base(main).branch, last["at"])
        materials = {
            "repo": hub.repo,
            "rules": self.rules(main),
            "reasons": looked["reasons"],
            "metrics": looked["metrics"],
            "wishes": [w["text"] for w in wishes],
            "plan": {**without_names({k: entry.get(k) for k in PLAN_KEYS}), **open_pulls.planned_material(entry)},
            "stocktake": stocktake,
            "issues": opened,
            "held": held,
            judge_materials.MERGED_PULLS: merged,
            "runs": [r for r in rows if r["result"] not in FINISHED],
            "ndf_faults": [dict(note) for note in faults.values()],
            VERIFYING: verifying,
            "downstream": pairs.with_releases(_read_or_error(lambda: self.downstream(main)), entry),
            judge_needs.UNRELEASED: _read_or_error(lambda: self.release_scope(main)),
            "foreign": foreign,
            "queue_mix": queue_order.mix_material(entry),
            # 残る `check:` の行を確かめる予定: 入っている確かめの Issue か、次に集め直す時刻（#7188）
            "check_waits": verify_plan.check_waits(entry),
            # `human:` の行を `check:` に直す先の環境（#6488）
            "verify_environments": _read_or_error(lambda: self.verify_settings(main)[1]),
        }
        # 確かめか承認を待つ Issue は、番号・題・作成した人・待っていることだけを渡す（#7597）
        told = admission_rows.told_issues(materials) & {r["number"] for r in listed}
        looked = self.issue_contents(main, told - set(open_pulls.planned(entry)))
        return admission_rows.hide_waiting(materials, entry, {n: row for n, row in looked.items() if row is not None})

    def run_rows(self, main: str) -> list[dict[str, Any]]:
        """`ndf run` の記録の集計の行（`ndf run --report` と同じ行）。A/B テストの途中でやめる群（#6567）と群ごとの数（#7865）を数える。"""
        return outcome.recorded_rows(self._run_folder(main))

    def judge_counts(self, main: str, kept: Optional[Mapping[str, Any]]) -> dict[str, Any]:
        """判断の比べ方で比べた数。前に数えた値 `kept` に、記録の増えた分だけを足す（#7865）。"""
        return judge_compare.count_more(main, kept)

    def judge(
        self, main: str, materials: Mapping[str, Any], prior: Optional[Mapping[str, Any]] = None
    ) -> tuple[dict[str, Any], Spend, Optional[dict[str, Any]]]:
        """判断の AI に材料を渡して回答・使用量・会話の記録（会話のキー・形・会話の ID・替えた理由。#6564）を受ける。
        `prior` は同じリポジトリの前の判断の会話の記録で、続ける会話ならその会話を続ける（#6565）。
        メインディレクトリにプロジェクトの指針があれば、その本文も指示に入れる（#6489）。
        MVV とレフェリーの Skill の文書は、パスを指示に書いて読ませる（#6488）。
        管理先が Redmine なら `call_talk` がチケットを `#R番号` と書く決まりを末尾に足すので、その前に `condition` の例外を書く（#7152）。
        設定 `queue.judge_talk` が `compare` なら、同じ指示をほかの形にも並べて解かせて記録する。返すのは `fresh` の回答だけである（`judge_compare`。#7567）。"""

        def say(line: str) -> None:
            print(line, file=sys.stderr, flush=True)

        policy = skill_files.policy_section(Path(main), say)
        shown = json.dumps(materials, ensure_ascii=False, separators=(",", ":"))  # 字下げの空白も読ませる量になる（#7197）
        # 材料の無い判断の指示は渡さない（#7473）
        prompt = judge_needs.needed_only(skill_files.load_prompt(PROMPT, say, Path(main)), materials).format(materials=shown, policy=policy)
        prompt += pair_world.prompt_of(materials, say)
        if tells_out_of_scope(main, os.environ):  # 範囲外の Issue の決まり（既定は入れない。#7568）
            prompt += out_of_scope.referee_section()
        if tracker.writing_rule(Path(main)):  # 決めた行は、回答の文と材料の行を比べて選ぶ（`referee._lines_hit`）
            prompt += "\n\n次の番号の書き方の決まりは `condition` に当てない。`condition` は材料の行の文のまま返す。\n"
        repo = self._git(main).remote_repo()
        step = {"seconds": limits.seconds(LIMIT), **talk_form_decide.judge_step(repo, prior)}
        outside = Outside(Path(main), repo, "", self.account)
        called = judge_compare.ask_beside(
            Path(main), prompt, self.account, self.usage, lambda: outside.decide_talk(prompt, Path(main), step, SCHEMA)
        )
        return called.answer, called.spent, None if called.talk is None else called.talk._asdict()

    def close(self, main: str, number: int, why: str, evidence: str) -> None:
        issues = self._issues(main)
        issues.append(number, f"## ndf supervisor が閉じた理由（{why}）\n\n{evidence}")
        issues.close(number, f"ndf supervisor が閉じた（{why}）")

    def umbrella(self, main: str, title: str, body: str) -> int:
        after = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="seconds")
        issues = self._issues(main)
        url = issues.file(title, body, after)  # 同じ題を 2 度起票しない
        return int(url.rsplit("/", 1)[1])

    def notice(self, main: str, title: str, body: str) -> int:
        """`title` の開いた Issue（ワークフローが作成したものも含む。#6819）があればその番号、無ければ `umbrella` で起票する。"""
        issues = self._issues(main)
        found = authors.open_notice(issues, self._open_rows(main, issues), title)
        return self.umbrella(main, title, body) if found is None else found

    def append(self, main: str, number: int, text: str, step: Optional[str] = None) -> None:
        """補足 `text` を本文へ追記する。止まった工程 `step` があれば、同じ工程への前の追記を置き換える（本文に積まない。#6245）。"""
        if step is None:
            self._issues(main).append(number, f"## ndf supervisor の追記\n\n{text}")
            return
        heading = f"## ndf supervisor の追記（工程 {step} の止まり）"
        self._issues(main).put_in_body(number, heading, f"{heading}\n\n{text}\n")

    def rewrite(self, main: str, number: int, heading: str, section: str) -> None:
        """本文の見出し `heading` の章を `section` に置き換える（無ければ足す。#6484）。"""
        self._issues(main).put_in_body(number, heading, section)

    def _ndf_hub(self) -> github.GitHub:
        return github.GitHub(ndf_bug.NDF_REPO, github.client())

    def ndf_fault(self, main: str, number: int) -> Optional[Mapping[str, Any]]:
        """Issue の止まりの原因が NDF のコードにあると記録から確かめられれば、その止まりの記録。確かめられなければ None（#6075）。"""
        notes = stops.read(self._run_folder(main), [number])
        return run_progress.confirmed_faults(self._rows(main, [number]), notes).get(number)

    def report_ndf(self, main: str, source: int, fault: Mapping[str, Any], title: str, text: str) -> int:
        """止まりの記録 `fault` で確かめた NDF の不具合を NDF のリポジトリへ起票し、番号を返す（`ndf_bug.report_bug`）。"""
        return ndf_bug.report_bug(self._issues(main), self._ndf_hub(), main, source, ndf_bug.Bug(fault, title, text))

    def _start(self, main: str, key: int, *args: str, out: Union[int, IO[bytes]] = subprocess.DEVNULL,
               err: Union[int, IO[bytes]] = subprocess.DEVNULL, command: Sequence[str] = ("run",)) -> None:  # fmt: skip
        """`ndf run`（`command` が棚卸しなら `ndf supervisor --stocktake`）を起動し、すぐにプロセスの番号を記録する。
        起動の耐久ステップを流し直したとき、動いている 1 本目があれば 2 本目を起動しない（#6295）。"""
        if self._alive(main, key):
            return
        # AI のアカウントは ndf run が起動するたびに登録簿から選ぶ（#5857）
        proc = self._procs[(main, key)] = subprocess.Popen(
            child_command.ndf_command(*command, *args), cwd=main, start_new_session=True,
            stdin=subprocess.DEVNULL, stdout=out, stderr=err, env={**os.environ, queue_slot.ENV: "1"},
        )  # fmt: skip
        release_run.note_started(self._run_folder(main), proc.pid, _started_name(key))

    def _start_issue(self, main: str, number: int, *args: str) -> None:
        """Issue の `ndf run` を、スロットを使っているとして起動する（#6641）。"""
        if not self._alive(main, number):
            self.give_slot(main, number)
        with release_run.run_errors(self._run_folder(main), number) as err:  # 終わった理由を読めるように残す（#6983）
            self._start(main, number, str(number), *args, err=err)

    launch = _start_issue  # 計画が Issue の `ndf run` を始めるとき・流し直すときの口

    def approval(self, main: str, number: int) -> dict[str, Any]:
        """承認を待つ `ndf run` の、何を承認するかと読む材料（記録の `approval`）。記録が無ければ空。"""
        return next((dict(row["approval"]) for row in self._rows(main, [number]) if "approval" in row), {})

    def settled_on_github(self, main: str, note: Mapping[str, Any]) -> bool:
        """`ndf run` が待つ、GitHub の上の承認かマージ（承認の材料の `on_github`）が済んだか（#6011）。"""
        return on_github.settled(self._hub(main), dict(note))

    def play_waiting(self, main: str, ident: str) -> bool:
        """`ndf run` が待つ、遊んで確かめる質問 `ident` の回答がまだか（#6702）。"""
        return play.is_unanswered(Path(main), ident)

    def pull_ended(self, main: str, url: str) -> Optional[on_github.Ended]:
        """承認の材料の PR（URL）が外でマージされたか閉じられたかを返す。開いている・このリポジトリの PR でなければ None（#6390）。"""
        hub = self._hub(main)
        number = url.rpartition("/")[2]
        if not number.isdigit() or url != pull_url(hub.repo, int(number)):
            return None
        pull = hub.pull(int(number))
        if pull.merged:
            return on_github.Ended(True, f"PR {url} が外でマージされた")
        return None if pull.state == "open" else on_github.Ended(False, f"PR {url} がマージされずに閉じられた")

    def answer(self, main: str, number: int, approved: bool, reason: Optional[str], by: Optional[str] = None) -> None:
        """人の回答を添えて `ndf run` の続きを起動する。却下には理由（`plan` が必ず添える）を渡す。`by` は回答した人の名前。"""
        self._start_issue(main, number, *([APPROVE_OPTION] if approved else [REJECT_OPTION, str(reason)]), *by_option(by))

    def pull_merged(self, main: str, number: int) -> bool:
        """PR がマージ済みか（失敗した版上げの理由の PR。#6384）。"""
        return bool(self._hub(main).pull(number).merged)

    def stocktake_busy(self, main: str) -> bool:
        """棚卸しのロックを、ほかのマシンか同じマシンの別のプロセスが持っているか（`lock.stocktake_busy`。#6648）。"""
        return lock.stocktake_busy(Path(main))

    def notify(self, main: str, kind: str, text: str) -> bool:
        """人へ 1 件、人との窓口の知らせる口で知らせる。知らせの口（Slack）が設定されていなければ送らずに偽。送れなければ `PostError`。"""
        return window.of(os.environ, Path(main)).notify(kind, text)

    def stocktaking(self, main: str) -> bool:
        """このマシンで棚卸しが動いているか（#6439）。"""
        return self._alive(main, STOCKTAKE_KEY)

    def stocktake(self, main: str, since_ref: str, ranks: Sequence[int] = ()) -> None:
        """差分の起点 `since_ref` で棚卸しを起動する。人が `ndf ask` で承認した反映とレフェリーが反映すると決めた反映の番号と、
        AI を起動するアカウントの明示の名前と、課題発見が起票して順位を付けさせる番号 `ranks`（#6576）を添える。動いていれば 2 本目を起動しない。"""
        if self.stocktaking(main):
            return
        folder = self._run_folder(main)
        approved = sorted({*stocktake_asks.take_approved(main), *stocktake_run.take_referee_approved(folder)})
        stocktake_run.write_inputs(folder, since_ref, approved, self.account, ranks)
        with (folder / stocktake_run.OUT).open("wb") as out, (folder / stocktake_run.ERR).open("wb") as err:
            self._start(main, STOCKTAKE_KEY, out=out, err=err, command=STOCKTAKE_ARGS)

    def stocktake_result(self, main: str) -> dict[str, Any]:
        """終わった棚卸しの結果（`stocktake_run.ended`）。"""
        return stocktake_run.ended(self._run_folder(main))

    def discovering(self, main: str) -> bool:
        """このマシンで課題発見が動いているか（#6576）。"""
        return self._alive(main, DISCOVER_KEY)

    def discover(self, main: str, *more: str) -> None:
        """課題発見（`ndf discover --plan`）を起動する。動いていれば 2 本目を起動しない。`more` は足す引数。"""
        if self.discovering(main):
            return
        folder = self._run_folder(main)
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / discover_run.OUT).open("wb") as out, (folder / discover_run.ERR).open("wb") as err:
            self._start(main, DISCOVER_KEY, *DISCOVER_ARGS[1:], *more, out=out, err=err, command=DISCOVER_ARGS[:1])

    def discover_result(self, main: str) -> dict[str, Any]:
        """終わった課題発見の結果（`discover_run.discover_ended`）。"""
        return discover_run.discover_ended(self._run_folder(main))

    def discover_record(self, main: str) -> dict[str, Any]:
        """課題発見の回の記録（前回の時刻・起票の無かった回の続いた数。`discover_run.read_discover_record`）。"""
        return discover_run.read_discover_record(self._run_folder(main))

    def discover_timing(self, main: str) -> discover_run.Timing:
        """課題発見を呼ぶ時期の設定。読めなければ `SettingsError`。"""
        return discover_run.timing_of(main, os.environ)

    def referee_stocktake(self, main: str, number: int, line: str, approved: bool) -> None:
        """レフェリーが棚卸しの判断待ちに決めたことと理由の 1 行 `line` を Issue `number` の `## 進行` に残す。反映すると決めたら
        （`approved`）、番号を次の棚卸しへ渡す（#6505）。"""
        start_conditions.add_line(self._issues(main), number, leftover.PROGRESS_SECTION, line)
        if approved:
            stocktake_run.add_referee_approved(self._run_folder(main), number)

    def ask_stocktake(self, main: str, row: Mapping[str, Any]) -> None:
        """棚卸しの人の判断待ち 1 件を `ndf ask` の質問にする（同じ質問は 2 度出さない）。"""
        issues, number = self._issues(main), int(row["issue"])
        stocktake_asks.keep_stocktake_question(main, row, issues.link(number), asked_issue.read_asked(issues, number))

    def head(self, main: str) -> str:
        """デフォルトブランチの今の先頭のコミット（取得してから読む）。"""
        return self._base(main).head

    def versioned(self, main: str) -> bool:
        """リポジトリがバージョンを持つか。リリースの形が無いか、`versioned` が偽なら持たない（#6439）。"""
        form = self.rules(main).get("release")
        return form is not None and form[VERSIONED] is not False

    # --- マージ後の確かめ（`verify_cycle`。#6386） ---

    def verify_settings(self, main: str) -> tuple[bool, dict[str, Any]]:
        """確かめを流すかと環境（`verify.enabled`・`verify.environments`）。読めなければ `SettingsError`。"""
        return verify_plan.configured(core_settings.Settings(Path(main), Path(main), os.environ))

    def sort_rows(self, main: str, rows: Sequence[Mapping[str, Any]], environments: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
        """`check:` の行を AI に 1 回で仕分けさせ、行のキー（`verify_plan.line_key`）→ 仕分けの回答を返す。"""
        shown = "\n".join(f"- key={verify_plan.line_key(r)} {tracker.shown_ref(main, r['issue'])}: {r['text']}" for r in rows)
        prompt = contracts.load_text(SORT_PROMPT).format(environments=json.dumps(dict(environments), ensure_ascii=False), rows=shown)
        outside = Outside(Path(main), self._git(main).remote_repo(), "", self.account)
        answer, _spent, _account = outside.decide(prompt, Path(main), {"seconds": verify_run.ai_seconds()}, SORT_SCHEMA)
        return {str(a["key"]): dict(a) for a in answer["rows"]}

    def _verify_context(self, main: str) -> dict[str, Any]:
        at = datetime.now(timezone.utc)
        since = (at - timedelta(days=7)).isoformat(timespec="seconds")
        note = functools.partial(proposal_ledger.note_effect, Path(main))
        return {"at": at.isoformat(timespec="minutes"), "version": upgrade.OWN_VERSION or "不明", "since": since, "note_effect": note}

    def apply_sort(self, main: str, row: Mapping[str, Any], sorted_: Mapping[str, Any]) -> dict[str, Any]:
        """AI が確かめられない行の仕分けを元の Issue へ書く（`verify_results.apply_sort`）。"""
        return verify_results.apply_sort(self._issues(main), row, sorted_, self._verify_context(main))

    def usage_records(self, main: str, positions: Optional[Mapping[str, int]]) -> tuple[list[verify_usage.Record], dict[str, int]]:
        """このマシンの利用の記録のうち、読んだ位置 `positions` から後の抜き書きと、次の読んだ位置（`verify_usage.read_usage`。#6675）。"""
        return verify_usage.read_usage_records(identity.load().state_dir, main, positions, verify_usage.count_limit())

    def match_usage(
        self, main: str, rows: Sequence[Mapping[str, Any]], records: Sequence[verify_usage.Record]
    ) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
        """確認の行と利用の記録の抜き書きを AI に 1 回で突き合わせさせ、行の番号（`R1` から）→ 回答と、使用量（`Spend.fields` の項目）を返す。"""
        shown_rows = "\n".join(
            f"- {rid}: {tracker.shown_ref(main, r['issue'])}: {r['text']}" for rid, r in verify_usage.row_ids(rows).items()
        )
        shown_records = "\n".join(f"- {eid}: {text}" for eid, text in verify_usage.evidence_ids(records).items())
        prompt = contracts.load_text(USAGE_PROMPT).format(rows=shown_rows, records=shown_records)
        outside = Outside(Path(main), self._git(main).remote_repo(), "", self.account)
        answer, spent, _account = outside.decide(prompt, Path(main), {"seconds": verify_run.ai_seconds()}, USAGE_SCHEMA)
        return {str(a["row"]): dict(a) for a in answer["rows"]}, spent.fields()

    def apply_usage(self, main: str, row: Mapping[str, Any], settled: Mapping[str, Any]) -> dict[str, Any]:
        """利用の記録で確かめた行を元の Issue へ書く（`ndf verify` と同じ `verify_results.apply_result`）。"""
        context = verify_usage.usage_context(self._verify_context(main), str(settled["by"]))
        return verify_results.apply_result(self._issues(main), row, settled, context)

    def copy_verified(self, main: str, run: Mapping[str, Any], row: Mapping[str, Any], moved: Mapping[str, Any]) -> dict[str, Any]:
        """確かめの Issue `run` が移る前の行に書いた結果 `moved` を、移った先の行 `row` へ写す（`verify_results.copy_result`。#6961）。"""
        return verify_results.copy_result(self._issues(main), run, row, moved, self._verify_context(main))

    def file_verify(self, main: str, environment: str, rows: Sequence[Mapping[str, Any]], busy: Collection[int] = ()) -> int:
        """環境 `environment` の確かめの Issue を起票し、番号を返す（`verify_results.file_verify`。#6643・#6923）。"""
        return verify_results.file_verify(self._issues(main), environment, rows, self._verify_context(main)["since"], busy)

    def verify_rows(self, main: str, number: int) -> list[dict[str, Any]]:
        """確かめの Issue `number` の本文にある確かめる行（`issue`・`text`）。"""
        return verify_plan.verify_issue_rows(self._issues(main).body(number))[1]

    def extend_verify(self, main: str, number: int, environment: str, rows: Sequence[Mapping[str, Any]]) -> None:
        """流していない確かめの Issue の確かめる行を `rows` に書き換える。"""
        text = verify_plan.verify_issue_text(environment, rows)
        section = text[text.index(verify_plan.ROWS_HEADING) :]
        self._issues(main).put_in_body(number, verify_plan.ROWS_HEADING, section)

    def verify(self, main: str, number: int) -> None:
        """確かめの Issue `number` を `ndf verify` で流す。動いていれば 2 本目を起動しない。"""
        if self.verifying(main, number):
            return
        folder = self._run_folder(main)
        folder.mkdir(parents=True, exist_ok=True)
        with (folder / f"verify-{number}.out").open("wb") as out, (folder / f"verify-{number}.err").open("wb") as err:
            self._start(main, VERIFY_KEY - number, str(number), out=out, err=err, command=(verify_run.TOOL,))

    def verifying(self, main: str, number: int) -> bool:
        """このマシンで確かめの Issue `number` の `ndf verify` が動いているか。"""
        return self._alive(main, VERIFY_KEY - number)

    def verify_result(self, main: str, number: int) -> Optional[dict[str, Any]]:
        """終わった `ndf verify` の結果（結果 JSON の metrics の `verify`）。結果を出さずに落ちていれば None。"""
        try:
            got = json.loads(release_run.written_last(self._run_folder(main) / f"verify-{number}.out"))
            return dict(got["metrics"][verify_run.KEY])
        except (ValueError, KeyError, TypeError):  # noqa: NDF401 ファイル: 落ちた ndf verify は結果 JSON を出さない
            return None

    def watch_rows(self, main: str) -> list[dict[str, Any]]:
        """検証困難から切り出した、開いている Issue（ラベル `ndf: watch`）の番号と本文。"""
        issues = self._issues(main)
        rows = self._open_rows(main, issues)
        marked = [r for r in rows if is_issue(r) and verify_results.is_watch(r)]
        return [{"number": r["number"], "body": "" if r["body"] is None else r["body"]} for r in marked]

    def prune_lacking(self, main: str) -> None:
        """開いている「確かめの手段が足りない」の Issue のうち、同じ環境のものを 1 件にまとめ（`verify_results.merge_lacking`。#6831）、
        待つ行から済んだ行を外す（`verify_results.prune_lacking`。#6572）。"""
        issues = self._issues(main)
        groups = verify_results.lacking_groups([row for row in self._open_rows(main, issues) if is_issue(row) and issues.is_mine(row)])
        for numbers in groups.values():
            verify_results.prune_lacking(issues, verify_results.merge_lacking(issues, numbers))

    def watch_counts(self, main: str, queries: Sequence[str]) -> dict[str, int]:
        """検知の検索の件数（条件待ちの `count:` と同じ 1 回の読み取り）。"""
        return self._issues(main).condition_states([], queries)[1]

    def settle_watch(self, main: str, number: int, verdict: str) -> Optional[str]:
        """切り出した Issue の検知の結果を書く。正しく終わったら閉じ、期待と違ったら不具合を起票して指す（同じ題は 2 度起票しない）。
        起票した不具合の URL を返す（閉じたら None）。"""
        issues = self._issues(main)
        if verdict == verify_results.PASSED:
            self.close(main, number, "起きたことで確かめた", "`## 着手の条件` の検知の行が全部成り立った")
            return None
        title = f"起きたことで確かめて、期待と違った（{issues.ref(number)}）"
        url = issues.file(
            title,
            f"切り出した Issue {issues.link(number)} の `{verify_results.WATCH_FAILED}` が成り立った。\n",
            self._verify_context(main)["since"],
        )
        verify_results.add_result_line(issues, number, f"- 期待と違った: → {url}")
        return url
