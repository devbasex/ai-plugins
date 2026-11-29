"""収束ループの駆動（サブコマンド `ndf cross-review run`）。1 回の起動でラウンドを上限まで回す。

始める前に担当すべてを起動できるか（学習の設定のバックアップ）を確かめ、修正担当か名指し 1 者が断られれば `precondition` で止め、ほかの断られた相手役の席は claude で埋める（#3907・#3955）。席の起動と埋めは `seats` が持つ。

1 ラウンドは次の順に進む:

1. 範囲を決める（`scope_decide`。実装の PR の 2 ラウンド目以降は前に全員が読んだ head からの差分で、全差分に戻すのは
   一度も読まれていない内容が残る場合だけ（`round_scope.read_since`。#3780）。設計の PR は、詳細レビューを通らないセクションが
   残る間と、比較基点・重点・MVV などが変わったときは全差分。#3181）。変わった
   Markdown が `cross-review.design-doc-lines` の行数を超えれば注意に載せる（止めない。#3941）。承認済みの MVV があれば、PR 全体で
   足した MVV の根拠の記述を機械で確かめ、誤りを NDF の指摘としてジャーナルへ入れる（`changes.citations`。解決も次の確かめだけが決める。#4076）
2. 相手役（`ndf.core.converge.participants`）を並べて起動し、最後の 1 行の `{"findings": [...]}` を読む。相手役へは
   指摘の基準と重要度（`criteria_decide`）と、PR に既にあるコメント（1 回の起動で 1 回だけ読み、`prior_decide.others`・`relevant` で絞る。#3941）を渡す。サンドボックスが
   コマンドを打てなかった相手役（標準エラーの `bwrap:`）は読めなかったとして回答を指摘に入れない。読めなかった相手役は
   同じラウンドで 1 度だけ起動し直す。誰も読めなければ `precondition` で止める（#3893）。一部が読めなければ、その
   ラウンドを収束に数えず `incomplete_reviewers` で終える（#3941）。起動し直しても結果の無い席が claude 以外だけなら、その席を
   claude の読むだけの起動で埋め、2 者の指摘で判定する。埋めた席は以後のラウンドも座り続ける（`participants.fill_targets`。#3955）
3. 指摘をキー（`oscillation.finding_key`）で重ねずジャーナルへ入れる。見送り済みの指摘は出し直されても扱わない。このラウンドで
   新しく出たか戻った critical・major があれば、読むだけの claude（判定役。`verify`）を 1 回起動して起きるかを確かめ、
   成り立たないと分かった指摘を minor へ下げる（下げない指摘は `verify_decide`。#4363）。実装の PR の 2 ラウンド目以降は、
   前のラウンドから変えていない行の major などを直さずに残す（線引き。`leftover_decide.proceeds`。比較先の変化で PR の変更に
   ファイルが足されたラウンドと、変えた行を読めないラウンドはしない。#3780）
4. 収束の妨げになる重さ（`criteria_decide.blocking`）の未解決の指摘と、まだ決めていない足すべき内容（`--findings`。#2444）が
   無ければ収束。必ず人の承認が要る操作に当たる指摘（`mvv` が `P`・`C` の番号）は、修正担当へ渡さず、収束も止めず、
   人の承認を待つ指摘として残す（#4076）。前々ラウンドの指摘が戻っていれば振動で止める
5. 修正担当（claude）を起動し、修正の結果ファイル（`store.fix_result_path`）の指摘ごとの「直した」「見送った（理由）」を
   ジャーナルへ読み込む。修正のコミットを `push.push_fix` で送る（拒まれたら 1 回だけマージする。#2440）
   ラウンドの始め（相手役の起動の前）に、PR の HEAD の CI の必須のチェックを 1 回だけ読み（待たない）、分かっている失敗を
   修正担当へ渡す。指摘が無くても CI が落ちていれば修正担当を起動する（`round_ci`。#4850 の決定 7）
6. 修正の後（修正が要らなければ 4 の後）に、差分に関連するテストを `round_tests` で選んで手元で実行する（`test.ci.only` によらない）。
   落ちれば修正担当に直させて送り、`cross-review.test-fix-attempts` の回数を使い切っても落ちれば `test_failed` で終える。テストが
   通るまで次のラウンドの相手役を起動しない。テストの修正が入ったラウンドは収束にしない。テストを実行できなければ（空き待ち・
   メモリ・起動できない）その停止理由で止まり、同じ HEAD と条件で打ち直すとそのラウンドテストから続ける（#4850 の決定 5・6）

相手役へ渡す資料と指示の組み立て、起動し直しと席の埋めは `reviewing` が持つ。判定役を起動するラウンドは、起動の直前に相手役の
結果を判定待ちのラウンド（`pending_review`）として保存する。ラウンドの記録を作る前に中断した打ち直しは、同じ対象と足すべき内容なら
保存した結果を使い、結果の無い席だけを起動して 3 から続ける（#4363）。

状態ファイルへ rounds・reviewed_sections・ジャーナル（findings）をラウンドごとに書き、終わったら、最後のコミットの根拠の記述を
確かめてから `summary.json`（`finish_decide` が読む形）を書き、MVV に反するとした指摘を MVV の記録に残す（#4076）。始めに worktree の管理情報を確かめ（#3109）、origin の先頭へ合わせ（#2440）、
前の起動が残した修正の結果ファイルを読み込む（#2770）。別の保存先で始めた起動は、前の実行が PR に開いたまま残した
自分の指摘のスレッドと、最新の記録のコメントに残ったスレッドの無い未解決の指摘を引き継ぐ（`carry`。#3941）。最後のラウンドが収束で、そのラウンドテストが同じ head・設定で通っていて、その head と比較基点（`--base` と HEAD の
merge-base の SHA）と MVV とレビューの単位の指示が今と同じで、今回の相手役が全員そのラウンドを読んでいれば、相手役を起動せずに前回の結果を返す（#3941）。修正の結果は状態ファイルへ書いてから結果ファイルを
ラウンドの名前へ移し、送る（push が例外で止まっても、次の起動が記録から再開できる）。前の起動が送れなかった修正の
コミットが残っていれば、始めに送ってから進む。
"""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.adapters import agents, git, run_log
from ndf.adapters.github import GitHubError
from ndf.contracts import limits
from ndf.core import issue_docs
from ndf.core.converge import oscillation, worktree
from ndf.domains.crossreview import (
    carry,
    changes,
    criteria_decide,
    drive_mvv,
    experiment,
    fixer,
    fixgate_decide,
    leftover_decide,
    prior_decide,
    report_decide,
    reviewed_pr,
    resume_decide,
    reviewing,
    round_ci,
    round_scope,
    round_tests,
    scope_decide,
    seats,
    settings,
    store,
    threads,
    verify,
    verify_decide,
)
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview.fixer import Launcher
from ndf.domains.crossreview.journal import Checked, FindingJournal
from ndf.domains.crossreview.scope_decide import Filled
from ndf.domains.crossreview.settings import DriveStopped, RunConfig
from ndf.domains.records import mvv
from ndf.domains.records import mvv_decide as md

# 終わったときの要約（`finish_decide` が読む）
SUMMARY_NAME = "summary.json"
# ラウンドの判定（指摘が無くなったラウンドは finish_decide.CONVERGED）
CHANGES_REQUIRED = fixgate_decide.CHANGES_REQUIRED
# 相手役へ渡す資料を置く、実行ごとのディレクトリの名前の頭（後ろは mkdtemp のランダムな文字列。#3955）
INPUT_PREFIX = "review-input-"
# 状態が無いのに PR に前の実行の記録のコメントがあるときの注意（#4850 の決定 12）
NO_STATE_WITH_RECORD = (
    "状態の記録が無いが、PR に cross-review の記録のコメントがある。ラウンドの進みを読めないので 1 ラウンド目（全差分）から始め、"
    "未解決の指摘は PR のスレッドと記録のコメントから引き継ぐ"
)
# 設計文書の行数の上限
DOC_LINES = "cross-review.design-doc-lines"
# ラウンドの記録のテストの修正の並びのキー（#4850 の決定 6）
TEST_FIXES = "test_fixes"
# ラウンドの記録の CI の読み取りのキー（#4850 の決定 7）
CI_KEY = "ci"
# CI の結果を読めないときの注意（待たずに進む。#4850 の決定 7）
CI_UNREAD = "CI の結果を読めない（待たずに進み、次のラウンドで読み直す）: {error}"
SUITES_DIFFER = f"PR が `{round_tests.PROJECT_FILE}` の `test.suites` を変えているが、関連するテストはマージ先の設定で実行した（PR の設定はマージの後から使う）"


class Outcome(NamedTuple):
    """駆動の結果。`review` は `finish_decide.finish` へ渡す形、`process` は起動ごとの過程、`reviewed_head` は
    今回の起動で相手役の全員が読めた最後のラウンドの HEAD（最後のラウンドの修正のコミットは含まない。#3879。そのような
    ラウンドが無ければ None。一部の相手役が読めなかったラウンドの HEAD は出さない。PR 3944 の r2-3）。`reused` は
    相手役を起動せずに前回の収束を返したか（記録のコメントを書き直さない。PR 3944 の r2-10）。`mvv` は結果 JSON の `outputs.mvv`
    （承認済みのプロジェクト MVV が無ければ None。#4076）。`mvv_record_failed` は承認ゲートの判定に要る記録の行を書けなかったとき
    の、書けなかった行（`key`・`outcome`）と固定の注意（`finish_decide.finish` の `record_failed`。#3959）。`reviewed_pr` は
    `reviewed_head` を head に持つと確かめた、実際に読んだ PR（`<所有者>/<リポジトリ>#<番号>`。確かめられなければ None。#4369）。
    `reviewed_base` は `reviewed_head` を読んだラウンドの比較元のブランチ（`reviewed_head` が None なら None。`--follow-base` の
    起動の結果の `outputs.reviewed` に載せる。#3702）。"""

    review: fin.Review
    summary_path: Path
    warnings: tuple[str, ...]
    process: tuple[dict[str, str], ...]
    reviewed_head: Optional[str] = None
    reused: bool = False
    mvv: Optional[dict[str, Any]] = None
    mvv_record_failed: Optional[dict[str, Any]] = None
    reviewed_pr: Optional[str] = None
    reviewed_base: Optional[str] = None


@dataclass
class _Run:
    """1 回の起動の間に重ねる値（状態ファイルの中身・ジャーナル・注意・過程）。"""

    cfg: RunConfig
    g: git.Git
    ref: store.StateRef
    data: dict[str, Any]
    journal: FindingJournal
    warnings: list[str]
    process: list[dict[str, str]]
    history: list[frozenset[str]]
    # PR の既存のコメント（PR コメントは起動の始めに 1 回だけ読む。読めなければ空）
    remarks: Sequence[prior_decide.Remark] = ()
    # インラインのレビューコメントとレビュー本文をまだ読んでいなければ、読んで返す関数（相手役を初めて起動する直前に 1 回だけ呼ぶ）
    unread_reviews: Optional[Callable[[], Sequence[prior_decide.Remark]]] = None
    # 起動の始めにベースブランチ（`--base` がコミットなら PR のマージ先）から読んだプロジェクト MVV（#4076）
    snapshot: Optional[mvv.Snapshot] = None
    # MVV を見分ける値と、MVV を読んだブランチ（ラウンドの記録に残す。#4076）。後者は差分の比較元のブランチでもある
    # （`follow_base` なら PR の今のマージ先。#3702）
    mvv: Optional[str] = None
    mvv_branch: Optional[str] = None
    # PR に届いたと分かっている最後のコミット（始めの同期で取得した先頭か、この起動で送ったコミット）
    sent: str = ""
    # 始めに読めて、head ブランチとその先頭がレビューするブランチの取得した先頭と一致した PR
    read_pr: Optional[threads.ReadPr] = None
    # 取得と送信に使うリモート名・始めの同期で取得した先頭・この起動で送った（送り直した分を含む）コミット
    remote: str = ""
    synced_head: str = ""
    pushed: set[str] = field(default_factory=set)
    # PR が足した根拠の記述の確かめ（`changes.CitationRun`）
    checked_head: Optional[str] = None
    last_target: Optional[changes.Target] = None
    citations: dict[tuple[str, str, str], list[dict[str, Any]]] = field(default_factory=dict)
    # 結果と MVV の記録に残す自由記述を伏せる処理（PR に書く記録のコメントと同じもの）
    clean: report_decide.Cleaner = run_log.redact
    # HEAD の SHA から `--base` との merge-base の SHA（同じ head で求め直さない。PR 3944 の r3-5）
    merge_bases: dict[str, str] = field(default_factory=dict)
    # この起動で最後に起動した修正担当の記録と、1 ラウンドの文脈の増分の最大（状態ファイルへは書かない。#4013）
    fixer_last: Optional[resume_decide.Previous] = None
    fixer_growth: int = 0
    # レビューする PR の GitHub の `<所有者>/<リポジトリ>`（読む口を作れなければ None。MVV の記録のキー）
    target_repo: Optional[str] = None
    documents: bool = False  # PR の全差分に Markdown のファイルがあるか（文書の基準を指示に入れる。#4285）
    distinction: bool = False  # 設計書か要求仕様のコピーを変えるか（偽なら書き分けの小見出しを外す。#4543）
    requirements_copy: bool = False  # 要求仕様のコピーを変えるか（修正担当への指示に扱いを足す。#4543）
    # 今の席・この実行で座っている埋めた席・この実行の資料のディレクトリ（#3955）
    seats: list[str] = field(default_factory=list)
    filled: list[Filled] = field(default_factory=list)
    input_dir: Optional[Path] = None
    repo_key: Optional[str] = None  # シートの値を選ぶためのリポジトリのキー（最初に要った時に 1 回だけ解決する。#2944）
    # ラウンドテストの設定（マージ先から最初に要った時に 1 回だけ読む）と、PR のコードを手元で実行してよいか（#4850 の決定 5）
    suites: Any = None
    env_allow: Sequence[str] = ()
    test_digest: Optional[str] = None
    local_ok: bool = False
    # ラウンドテストを実行できずに止まったときの停止理由と詳細（#4850 の決定 6）
    stop: Optional[tuple[str, str]] = None
    # CI を読む口を作る（無ければ読まない）と、この起動で読んだ確定した CI の結果（HEAD ごと。#4850 の決定 7）
    ci_for: Optional[Callable[[], Optional[round_ci.CiPort]]] = None
    ci_seen: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def mvv_items(self) -> tuple[str, ...]:
        """承認済みのプロジェクト MVV の項目（MVV を読んでいないか、承認済みでなければ空）。"""
        return self.snapshot.items if self.snapshot is not None else ()

    def round_stem(self, round_no: int, suffix: str) -> Path:
        """状態の保存先のラウンドごとのファイルの名前（`round<n><suffix>`）。"""
        return self.cfg.state_dir / f"round{round_no}{suffix}"

    def input_path(self, round_no: int, suffix: str) -> Path:
        """相手役へ渡す資料のパス。資料のディレクトリは実行ごとに新しく作り、既存のものを使わない（#3955 の決定 2）。"""
        if self.input_dir is None:
            self.input_dir = Path(tempfile.mkdtemp(prefix=INPUT_PREFIX, dir=self.cfg.state_dir))
        return self.input_dir / f"round{round_no}{suffix}"

    def note(self, round_no: int, who: str, result: str, warning: Optional[str] = None) -> None:
        """過程へ 1 行足す。`warning` があれば先に注意へも足す。"""
        if warning is not None:
            self.warnings.append(warning)
        self.process.append({"run": f"round {round_no} {who}", "result": result})

    def save(self) -> None:
        """状態ファイルへ書く（`drive_mvv` が呼ぶ。`_save`）。"""
        _save(self)

    def ingest_citations(self, errors: Optional[list[dict[str, Any]]], round_no: int, recorded: bool = True) -> bool:
        """根拠の記述の確かめの結果をジャーナルへ入れる（`drive_mvv` が呼ぶ。`_ingest_citations`）。"""
        return _ingest_citations(self, errors, round_no, recorded)


# --- 始め ------------------------------------------------------------------------------


def _ingest_pending(run: _Run) -> None:
    """前の起動が残した修正の結果ファイルを、修正の記録の無い最後のラウンドへマージする（#2770）。"""
    rounds = store.list_of(run.data, store.ROUNDS)
    last = store.last_round(run.data)
    pending = store.pending_fix_result(run.cfg.state_dir, run.ref)
    gate = fixgate_decide.require_fix_for_changes(len(rounds), last.get("verdict"), last.get("fix"), str(pending) if pending else None)
    if gate.kind == fixgate_decide.STOP:
        raise DriveStopped("work_stopped", str(gate.reason))
    if gate.kind == fixgate_decide.INGEST and pending is not None:
        try:
            last["fix"] = fixer.take_fix(run, pending, len(rounds))
        except store.FixResultMismatch as exc:
            raise DriveStopped("invalid", f"前の起動が残した修正の結果を読み込めない: {exc}") from exc
        _save(run)
        fixer.consume(pending, len(rounds))


def _resend(run: _Run, synced: worktree.SyncResult) -> None:
    """前の起動が送れなかった修正のコミット（載せ直した自分のコミット）があれば送る。送れなければ記録して止める。"""
    fix = store.last_round(run.data).get("fix")
    if synced.replayed == 0 or not isinstance(fix, dict) or "pushed" in fix:
        return
    round_no = len(store.list_of(run.data, store.ROUNDS))
    remote = run.g.rev_parse(f"refs/remotes/{run.g.remote()}/{run.cfg.branch}")
    # 載せ直しでコミットの SHA が変わるので、報告されたコミットとの検証はしない
    sent = fixer.send_fix(run, round_no, remote, fix, check_commit=False)
    if "pushed" in fix:
        run.pushed.add(run.sent)
    if sent:
        # 前の起動が送れずに未解決へ戻した指摘は、PR へ届いたので直したへ戻す（修正担当へ渡し直さない）
        run.journal.restore_fixed(store.list_of(fix, "fixed"))
    _save(run)
    if not sent:
        raise DriveStopped("work_stopped", f"前の起動の round {round_no} の修正を送れない: {run.warnings[-1]}")


def _snapshot(cfg: RunConfig, based: reviewed_pr.Based) -> mvv.Snapshot:
    """同期で取得したコミットの MVV を読む。読めなければ、MVV を確かめないレビューにならないよう担当の起動前に止める（#4076）。"""
    try:
        return mvv.of_base(cfg.worktree, based.branch, based.synced.base, cfg.worktree)
    except mvv.MvvError as exc:
        raise DriveStopped("precondition", str(exc)) from exc


def _start(cfg: RunConfig, reader_for: Optional[carry.ReaderFor], clean: report_decide.Cleaner) -> _Run:
    worktree.registration(cfg.worktree)
    g = git.Git(cfg.worktree)
    based = reviewed_pr.synced_base(cfg, g, reader_for)
    synced = based.synced
    if synced.conflicts:
        raise DriveStopped("precondition", worktree.conflict_detail(synced))
    snap = _snapshot(cfg, based)
    # 差分の比較元をコミットで持つ。起動の途中で別のセッションがベースを取得しても、比べる相手は変わらない（#4090）
    cfg = replace(cfg, base_commit=based.commit)
    warnings: list[str] = []
    # 重点は呼び手が同期の前に実行者のメインディレクトリから読んだもの。PR の head の設定は相手役と修正担当への指示に
    # しない（PR の作成者が承認を経ずに指摘の採否や直し方を誘導できる。PR 3944 の r3-1）。違えば注意に載せる
    if settings.proposed_differs(g, synced.remote, cfg.settings.raw):
        rel = settings.settings_path(Path(), "review").as_posix()
        warnings.append(settings.FOCUS_DIFFERS.format(pr_path=rel, trusted=settings.settings_path(cfg.main or cfg.worktree, "review")))
    if cfg.settings.limits_ignored:
        warnings.append(settings.LIMITS_IGNORED)
    ref = store.state_pr(cfg.state_dir, cfg.pr)
    data = store.read_state(ref)
    rebound = report_decide.bind_pr(data, ref.current_pr, ref.origin_pr)
    journal = FindingJournal(store.list_of(data, store.FINDINGS))
    run = _Run(
        cfg,
        g,
        ref,
        data,
        journal,
        warnings,
        [],
        [],
        snapshot=snap,
        mvv=snap.identity,
        mvv_branch=based.branch,
        sent=synced.remote,
        remote=based.remote,
        synced_head=synced.remote,
        clean=clean,
        seats=list(cfg.reviewers),
        filled=list(cfg.prefilled),
    )
    if rebound:
        _save(run)
    _ingest_pending(run)
    _resend(run, synced)
    return run


# --- 記録 -------------------------------------------------------------------------------


def _save(run: _Run) -> None:
    run.data[store.FINDINGS] = list(run.journal.rows.values())
    store.write_object(run.ref.path, run.data)


def _ingest_citations(run: _Run, errors: Optional[list[dict[str, Any]]], round_no: int, recorded: bool = True) -> bool:
    """根拠の記述の確かめの結果をジャーナルへ入れる。ジャーナルが変わったら真。"""
    wrote = run.journal.ingest_citations(errors, run.mvv, round_no, recorded=recorded)
    carry.detach_revived(run)
    return wrote


def _summary(run: _Run, final: str, rounds: int, reused: bool = False) -> Outcome:
    """要約を書いて結果を返す。`rounds` は今回の起動で終えたラウンドの数（前回の結果を返すときは状態ファイルのラウンドの数）。
    前回の結果は、根拠の記述を確かめ終えた head のものだけを返すので、確かめ直さない（`scope_decide.read_by_all_head`）。"""
    check = drive_mvv._FinalCheck(True) if reused else drive_mvv._check_final_head(run, final, rounds)
    if not reused:  # 前回の結果を返すだけの打ち直しは、別の費用を負う先に指標を書かない
        experiment.record(run.data, list(run.journal.rows.values()), run.seats, final)
    path = run.cfg.state_dir / SUMMARY_NAME
    tests = store.last_round(run.data).get(fin.TESTS)
    review = fin.Review(
        final, rounds, run.journal.findings(), check.checked, check.unsent, run.stop, tests if isinstance(tests, dict) else None
    )
    store.write_object(path, fin.summary_of(review, run.ref.origin_pr))
    results, failed = drive_mvv._mvv_results(run)
    read = reviewed_pr.read_by_all_this_run(run.data, rounds)
    # 注意を足すことがあるので、`run.warnings` を写す前に確かめる
    pr = reviewed_pr.confirmed(run, read)
    # PR の今のマージ先を比較元にした起動は、レビューした HEAD がそのマージ先を読んだ PR の head と確かめられたときだけ比較元を
    # 出す（別の PR のマージ先を HEAD と組にして承認へ渡さない。PR 4638 の r1-7）
    base = run.mvv_branch if read is not None and (pr is not None or not run.cfg.follow_base) else None
    return Outcome(review, path, tuple(run.warnings), tuple(run.process), read, reused, results, failed, pr, base)


def _oversized_docs(run: _Run, docs: dict[str, str]) -> None:
    """変わった Markdown のうち `cross-review.design-doc-lines` の行数を超えるものを注意に載せる（止めない。1 つの文書は 1 回）。"""
    lengths = {path: len(text.splitlines()) for path, text in docs.items()}
    limit = int(limits.value(DOC_LINES, "count"))
    for path, n in scope_decide.oversized(lengths, limit):
        if not any(w.startswith(f"設計文書 {path} が ") for w in run.warnings):
            run.warnings.append(f"設計文書 {path} が {n} 行ある（{limit} 行を超える）。読み手とレビューが追えるよう分けることを考える")


class _Ranges(NamedTuple):
    """ラウンドの差分の起点。`prev` は起点の head（無ければ全差分）、`since` は実装の PR の起点（設計の PR は None）、`lines` は
    線引きの起点の head（線引きをしないラウンドは None）、`listed` はこのラウンドで読んだ差分の一覧。"""

    prev: Optional[str]
    since: Optional[round_scope.Since] = None
    lines: Optional[str] = None
    listed: Optional[changes.Listings] = None


def _round_ranges(run: _Run, current: changes.Range) -> _Ranges:
    """目的ごとの差分の起点。設計の PR は収束の使い回しと同じ条件、実装の PR は相手役・読んだ PR・比較先のブランチ・履歴だけで決める（#3780・#3702）。"""
    basis = _basis(run, current.head)
    if run.cfg.every_section:
        return _Ranges(round_scope.previous_head(run.g, run.data, basis, current.head))
    since = round_scope.read_since(run.g, run.data, basis, current)
    if since is not None and not since.comparable:
        run.warnings.append(round_scope.UNCOMPARABLE)
        return _Ranges(None)
    listed: changes.Listings = {} if since is None else since.listed
    lines = _line_start(run, since, current, listed)
    return _Ranges(None if since is None else since.previous.head, since, lines, listed)


def _line_start(run: _Run, since: Optional[round_scope.Since], current: changes.Range, listed: changes.Listings) -> Optional[str]:
    """線引きの起点の head。前に全員が結果を返したラウンドが無いか、比較基点の変化で PR の変更にファイルが足されたか、足されたかを
    調べられなければ None（線引きをしない。全差分を読むラウンドでも起点があれば線引きする。#3780）。"""
    # 差分の起点と同じ head なら、祖先の確かめを繰り返さない
    origin = round_scope.line_origin(run.g, run.data, current.head, None if since is None else since.previous.head)
    if origin is None:
        return None
    if origin.base != current.base:
        # 差分の起点と同じラウンドなら、`read_since` が探した結果を使う
        same = since is not None and since.previous == origin
        added = since.added if same else changes.new_in_pr(run.g, origin, current, listed)
        if added is None or added:
            return None
    return origin.head


def _round_diffs(run: _Run, round_no: int, scope: scope_decide.Scope, ranges: _Ranges, current: changes.Range) -> tuple[Path, Path]:
    """相手役へ渡すラウンドの差分と、前の head からの差分のファイル（前の head が無ければ、後ろはラウンドの差分）。"""
    if scope.base is not None and ranges.since is not None:
        diff = reviewing.write_since_diff(run, round_no, ranges.since, current)
        return diff, diff
    diff = reviewing.write_diff(run, round_no, ".diff", scope.base or current.base, current.head)
    if ranges.prev is None or scope.base is not None:
        return diff, diff
    # 全差分を渡すラウンドでも、前の head からの差分はここで 1 回だけ作り、相手役の全員に渡す（相手役ごとに作らせない。#4285）
    return diff, reviewing.write_diff(run, round_no, "-since.diff", ranges.prev, current.head)


def _prepare_round(run: _Run, round_no: int) -> reviewing.Prepared:
    """範囲を決めて差分のファイルを書き、PR 全体で足した根拠の記述を確かめる。head が PR に届いていなければ（前の起動の修正担当が
    コミットだけを残して終わった）、結果を指摘にせず手元の状態ファイルだけに残す。"""
    cfg = run.cfg
    changed = changes.changed(run.g, cfg.base_commit, cfg.worktree)
    _oversized_docs(run, changed.docs)
    run.documents = any(p.endswith(".md") for p in changed.files)
    run.distinction = any(issue_docs.design_issues(p) or issue_docs.requirements_issues(p) for p in changed.files)
    run.requirements_copy = any(issue_docs.requirements_issues(p) for p in changed.files)
    sections = changes.sections(changed.docs)
    head = run.g.rev_parse("HEAD")
    merge_base = _merge_base(run, head)
    current = changes.Range(merge_base, head)
    reviewed = round_scope.reviewed(run.g, run.data, _basis(run, head), cfg.every_section)
    ranges = _round_ranges(run, current)
    scope = scope_decide.review_scope(cfg.every_section, round_no, ranges.prev, sections, reviewed)
    diff, since = _round_diffs(run, round_no, scope, ranges, current)
    previous = None if ranges.prev is None else criteria_decide.Previous(ranges.prev, since)
    full_diff = diff if scope.kind == scope_decide.FULL and scope.base is None else None
    if full_diff is None and _reads_full_diff(run, merge_base, head):
        # 根拠の確かめが全差分を読むので、ここで 1 回だけファイルへ書き、席を埋めるときにも使う（Git を 2 回起動しない。PR 4461 の r1-2）
        try:
            full_diff = reviewing.write_diff(run, round_no, reviewing.FULL_DIFF_SUFFIX, merge_base, head)
        except (git.GitError, OSError):  # 書けなければ確かめが git から読み直し、失敗を注意に載せる
            full_diff = None
    run.last_target = changes.Target(merge_base, head, changed.docs, full_diff)
    if head == run.sent or criteria_decide.approved(run.snapshot) is None:
        _ingest_citations(run, changes.citations(run, run.last_target), round_no)
    else:
        drive_mvv._check_unsent(run, head)
    since_origin = None if scope.base is None else ranges.since
    return reviewing.Prepared(
        scope, sections, reviewed, head, diff, changed.files, merge_base, previous, since_origin, ranges.lines, ranges.listed
    )


def _reads_full_diff(run: _Run, merge_base: str, head: str) -> bool:
    """このラウンドの根拠の確かめが `merge_base...head` の全差分を Git から読むか（承認済みの MVV があり、同じ対象をまだ確かめていない）。"""
    snap = criteria_decide.approved(run.snapshot)
    return snap is not None and snap.version is not None and (merge_base, head, snap.identity) not in run.citations


def _merge_base(run: _Run, head: str) -> str:
    """起動の始めに決めたベースのコミットと `head` の merge-base の SHA。`head` が同じなら 1 回の起動で 1 回だけ求める。"""
    if head not in run.merge_bases:
        run.merge_bases[head] = run.g.merge_base(run.cfg.base_commit, head)
    return run.merge_bases[head]


def _basis(run: _Run, head: str, stand_in: bool = False) -> scope_decide.Basis:
    """前のラウンドを差分の起点や収束の再利用に使える条件（今回の値。席は今の席。比較元のブランチも照らす。PR 4638 の r1-1）。"""
    unit = scope_decide.unit_id(run.cfg.unit)
    # 確認できた識別子はいつも照らす。確認を求める起動は、読んだ PR が無ければラウンドの前に止まっている
    pr = None if run.read_pr is None else run.read_pr.ident
    base, focus = _merge_base(run, head), run.cfg.settings.focus
    number, rewound = run.ref.current_pr, run.ref.current_pr != run.ref.origin_pr
    return scope_decide.Basis(
        base,
        tuple(run.seats),
        focus,
        run.mvv,
        stand_in,
        unit,
        pr,
        number,
        pr_optional=not run.cfg.check_pr,
        rewound=rewound,
        base_branch=run.mvv_branch,
    )


def _confirm_heavy(
    run: _Run,
    round_no: int,
    diff: Path,
    launch: Launcher,
    use_tracks: bool = False,
    filled: Optional[reviewing.FilledRead] = None,
) -> Checked:
    """直前の `enter` で新しく出たか戻った critical・major を判定役に確かめ、回答をジャーナルへ当てる（#4363）。渡す指摘が
    無ければ起動しない。`use_tracks` は、回答の指摘の種類を使う処理があるラウンドで真にする。

    判定役の起動は 1 回で、指摘ごとに、それを出した席が読んだ差分を渡す。席を埋めたラウンド（`filled`）の埋めた席の指摘は
    全差分、ほかはラウンドの差分 `diff` である（一方の差分に載る変更が、他方に載るとは限らない）。"""
    heavy = [row for row in map(run.journal.rows.__getitem__, run.journal.fresh) if _heavy(row.get("severity"))]
    asked = verify_decide.select(heavy, use_tracks)
    if not asked:
        return Checked()
    diffs = {str(row["id"]): (diff,) if filled is None else filled.diffs(row.get("key"), diff) for row in asked}
    answers = verify.ask(run, round_no, asked, diffs, launch)
    run.warnings += [f"round {round_no}: {warning}" for warning in answers.warnings]
    return run.journal.apply_checks(list(diffs), answers.verdicts)._replace(record=answers.record)


def _heavy(severity: object) -> bool:
    """尺度にある収束の妨げになる重さ（critical・major）か。重要度の無い引き継いだ行は偽。"""
    known = criteria_decide.severity_of(severity)
    return known is not None and criteria_decide.blocking(known)


def _full_diff_file(run: _Run, prep: reviewing.Prepared, got: reviewing.Reviewed) -> Optional[Path]:
    """このラウンドで書いた PR の全差分のファイル（相手役へ渡した差分・根拠の確かめ・席の穴埋めの順。無ければ None）。"""
    if prep.scope.base is None:
        return prep.diff
    if run.last_target is not None and run.last_target.full_diff is not None:
        return run.last_target.full_diff
    return None if got.filled is None else got.filled.diff


def _touched(run: _Run, round_no: int, prep: reviewing.Prepared, got: reviewing.Reviewed) -> Optional[leftover_decide.Touched]:
    """線引きに使う変えた行。線引きをしないラウンド、線引きにも投稿の位置の確かめにも使う指摘（critical・major）が無いラウンド、
    読めないとき（すべての指摘を修正へ進める）は None。取得済みの差分は渡して読み直さない（ファイルは改行を変換せずに読む）。"""
    if prep.lines is None or not run.journal.sortable():
        return None
    # 比較基点が差分の起点と同じなら、`since_diff` の返りは `since..head` の行の差分そのものである
    handed = prep.since is not None and prep.since.previous == changes.Range(prep.base, prep.lines)
    full = _full_diff_file(run, prep, got)
    try:
        since_lines = prep.diff.read_bytes().decode("utf-8") if handed else None
        pr_lines = None if full is None else full.read_bytes().decode("utf-8")
        listed = {} if prep.listed is None else prep.listed
        return changes.touched_since(run.g, prep.lines, changes.Range(prep.base, prep.head), listed, since_lines, pr_lines)
    except (git.GitError, OSError, UnicodeDecodeError) as exc:
        run.warnings.append(f"round {round_no}: 線引きに使う変えた行を読めないので、指摘をすべて修正へ進める（{type(exc).__name__}）")
        return None


def _wants_tracks(run: _Run, touched: Optional[leftover_decide.Touched]) -> bool:
    """判定役の回答の指摘の種類で、残すか進むかが変わる指摘があるか。新しい重い指摘のうち、MVV の項目を持ち（下げないので、
    ほかに渡す指摘が無ければ判定役を起動しない）、今のままでは直さずに残すものである。残すかは `journal.sort` と同じく、
    出し直しのすべての位置で決める（#3780）。"""
    if touched is None:
        return False
    rows = run.journal.rows
    return any(
        rows[fid].get(md.REVIEW_ITEM) and _heavy(rows[fid].get("severity")) and not run.journal.passed(fid, touched)
        for fid in run.journal.fresh
    )


def _commentable(run: _Run, prep: reviewing.Prepared, got: reviewing.Reviewed) -> leftover_decide.Touched:
    """線引きをしないラウンドで投稿の位置を確かめる行。取得済みの全差分から読み、git は起動しない。全差分が無いか読めなければ
    空（行を確かめられない指摘は、ファイルに付けるコメントになる）。"""
    full = _full_diff_file(run, prep, got)
    if full is None:
        return leftover_decide.Touched()
    try:
        text = full.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return leftover_decide.Touched()
    return leftover_decide.Touched(commentable=changes.commentable_lines(text))


def _sort_leftovers(
    run: _Run, touched: Optional[leftover_decide.Touched], checked: Checked, prep: reviewing.Prepared, got: reviewing.Reviewed
) -> frozenset[str]:
    """線引きをするラウンドなら指摘を分け、直さずに残した指摘のキーを返す。しないラウンドは、出し直された指摘の `parked` を
    外し、置き換えた位置を確かめる。"""
    if touched is None:
        run.journal.unpark(_commentable(run, prep, got))
        return frozenset()
    return run.journal.sort(touched, checked.unconfirmed)


def _verdict(run: _Run, open_: Sequence[dict[str, Any]], handed: Sequence[fin.Handed]) -> str:
    """ラウンドの判定（収束・振動・修正が要る）。"""
    if not open_ and not handed:
        return fin.CONVERGED
    if oscillation.returned(run.history):
        return fin.OSCILLATING
    return CHANGES_REQUIRED


def _round_record(run: _Run, round_no: int, prep: reviewing.Prepared) -> dict[str, Any]:
    """状態ファイルに残すラウンドの記録。判定と修正の結果は、決まってから呼び手が足す。"""
    record = {
        "round": round_no,
        "head": prep.head,
        scope_decide.PR_NUMBER: run.ref.current_pr,
        scope_decide.BASE: prep.base,
        scope_decide.REVIEWERS: list(run.seats),
        scope_decide.FOCUS: list(run.cfg.settings.focus),
        scope_decide.MVV: {scope_decide.MVV_ID: run.mvv, scope_decide.MVV_BRANCH: run.mvv_branch},
        fin.MVV_CHECKED: drive_mvv._mvv_checked(run, prep.head),
        "scope": prep.scope.kind,
    }
    if run.cfg.unit:
        record[scope_decide.UNIT] = scope_decide.unit_id(run.cfg.unit)
    if run.read_pr is not None:
        record[scope_decide.PR] = run.read_pr.ident
    if run.filled:
        # 埋めた後のすべてのラウンドに書く（#3955）
        record[scope_decide.FILLED] = [f.record() for f in run.filled]
    return record


def _round_results(run: _Run, round_no: int, prep: reviewing.Prepared, launch: Launcher) -> reviewing.Reviewed:
    """相手役の結果。判定待ちで残った同じ対象のラウンドがあれば使い、結果の無い席か、残っていなければ全部の席を起動して
    受け取る（#4363）。"""
    held = reviewing.kept(run, round_no, prep, _basis(run, prep.head, run.cfg.may_fill))
    if held is not None and not held.unread:
        return held
    if run.unread_reviews is not None:
        run.remarks = [*run.remarks, *run.unread_reviews()]
        run.unread_reviews = None
    remarks = reviewing.remarks_file(run, round_no, reviewing.remarks(run, prep))
    got = reviewing.review_round(run, round_no, prep, remarks, launch, held)
    if got.silent:
        # 誰も差分を読めないまま収束と判定しない（#3893）。状態ファイルはこのラウンドを持たないので、直して打ち直せば続く。
        # precondition の詳細は手元にだけ返るので、標準エラーのログを絶対パスで示す（PR 4461 の r3-1）
        local = [u.local for u in got.unread.values()]
        raise DriveStopped("precondition", f"round {round_no} で相手役が誰も差分を読めなかった:\n" + "\n".join(local))
    return got


def _keeping(run: _Run, round_no: int, prep: reviewing.Prepared, got: reviewing.Reviewed, launch: Launcher) -> Launcher:
    """判定役の起動の直前に、判定待ちのラウンドを保存する起動（判定役の待ちで中断しても、打ち直しがレビューからやり直さない。
    起動しないラウンドは、状態を読みも書きも複製もしない。#4363）。足す先は状態ファイルの中身である。ラウンドの途中では
    状態ファイルを書かないので、このラウンドの指摘をジャーナルへ入れる前の状態が残り、打ち直しが同じ指摘を入れ直して同じように
    判定役へ渡す。"""

    def judging(spec: agents.Launch) -> agents.AgentStatus:
        data = store.read_state(run.ref)
        data[store.PENDING_REVIEW] = reviewing.pending(run, _round_record(run, round_no, prep), prep, got)
        store.write_object(run.ref.path, data)
        return launch(spec)

    return judging


def _enter_raised(run: _Run, round_no: int, prep: reviewing.Prepared, got: reviewing.Reviewed, launch: Launcher) -> Checked:
    """相手役の指摘をジャーナルへ入れ、判定役の確認と線引きを済ませて、振動の判定のキーを足す。返すのは確認の結果。"""
    keys = run.journal.enter(round_no, got.raised, run.mvv_items, run.mvv)
    # 設計と実装の効果指標は修正の前の指摘とその時の重要度で数える（後のラウンドで行の round と重要度が変わる。#2944）
    experiment.keep_first(run.data, round_no, run.journal.entered_serious, not got.unread)
    run.warnings += run.journal.warnings
    carry.detach_revived(run)
    touched = _touched(run, round_no, prep, got)
    keeping = _keeping(run, round_no, prep, got, launch)
    checked = _confirm_heavy(run, round_no, prep.diff, keeping, _wants_tracks(run, touched), got.filled)
    parked = _sort_leftovers(run, touched, checked, prep, got)
    # 確認で下げた指摘と直さずに残した指摘は、修正担当へ渡らないので振動の判定のキーに数えない
    run.history.append(keys - checked.lowered - parked)
    return checked


def _round(run: _Run, round_no: int, launch: Launcher) -> Optional[str]:
    """1 ラウンドを回す。終わり方（`finish_decide` の FINALS）か、次へ進むなら None。"""
    rounds = run.data.setdefault(store.ROUNDS, [])
    prep = _prepare_round(run, round_no)
    ci_record = _read_ci(run, round_no, prep.head)
    got = _round_results(run, round_no, prep, launch)
    unread = {s: u.hint for s, u in got.unread.items()}
    checked = _enter_raised(run, round_no, prep, got, launch)
    record = _round_record(run, round_no, prep)
    if ci_record is not None:
        record[CI_KEY] = ci_record
    if checked.record:  # 中断した起動の出力も保存先に残るので、このラウンドの起動の保存できた出力を名指す（回答の有無は表さない）
        record[verify_decide.ROUND_KEY] = checked.record
    rounds.append(record)
    run.data.pop(store.PENDING_REVIEW, None)
    if unread:
        # 読めなかった相手役の分を収束に数えない（#3941）。読めた相手役の指摘はジャーナルに残し、次の起動で続ける
        record["verdict"] = fin.INCOMPLETE_REVIEWERS
        names = "・".join(unread)
        run.warnings.append(
            f"round {round_no} は相手役 {names} が起動し直しても（claude の席は起動し直さない）差分を読めなかったので、収束に数えずに止める:\n"
            + "\n".join(unread.values())
        )
        return fin.INCOMPLETE_REVIEWERS
    if prep.scope.kind == scope_decide.FULL:
        run.data[store.REVIEWED] = sorted(prep.reviewed | set(prep.sections))
        run.data.update({store.REVIEWED_MVV: run.mvv, store.REVIEWED_BASE_BRANCH: run.mvv_branch, store.REVIEWED_BASE_COMMIT: prep.base})
    pending = run.journal.pending(run.cfg.handed)
    record["verdict"] = _verdict(run, *pending)
    if record["verdict"] == fin.CONVERGED and round_ci.ci_input(ci_record).failed:
        # 指摘が無くても、分かっている CI の失敗は修正担当に直させる（収束にしない。#4850 の受け入れ条件 16）
        record["verdict"] = CHANGES_REQUIRED
    if record["verdict"] == CHANGES_REQUIRED:
        ended = _fix_required(run, round_no, prep.head, record, pending, launch)
        if ended is not None:
            return ended
    elif record["verdict"] != fin.CONVERGED:
        return record["verdict"]
    # 修正の後（修正が要らなければレビューの後）に関連するテストを通す。通るまで次のラウンドの相手役を起動しない（#4850 の条件 12）
    return _after_tests(run, round_no, record, prep.scope.base or prep.base, launch)


def _read_ci(run: _Run, round_no: int, head: str) -> Optional[dict[str, Any]]:
    """ラウンドの始めに PR の HEAD の CI を 1 回だけ読む（待たない）。口が無い・必須のチェックが無ければ None。読めなければ
    注意に 1 行残して None（次のラウンドで読み直す）。"""
    port = run.ci_for() if run.ci_for is not None else None
    if port is None:
        return None
    previous = store.last_round(run.data).get(CI_KEY)
    try:
        names = round_ci.ci_names(run.cfg.worktree)
        return round_ci.read_round_ci(port, head, names, run.ci_seen, previous if isinstance(previous, dict) else None)
    except GitHubError as exc:
        run.warnings.append(f"round {round_no}: " + CI_UNREAD.format(error=exc))
        return None


def _after_tests(run: _Run, round_no: int, record: dict[str, Any], start: str, launch: Launcher) -> Optional[str]:
    """ラウンドテストを回し、終わり方か、次へ進むなら None を返す。テストが落ちたままなら `test_failed`、テストの修正を送れなければ
    `errored`。レビューの判定が収束でも、テストの修正が入ったラウンドは収束にせず、次のラウンドの相手役にその差分を読ませる
    （不変条件 I3）。"""
    reviewed = record["verdict"]
    status = _round_tests(run, round_no, record, start, launch)
    if status == fin.ERROR or status == fin.TEST_FAILURE:
        record["verdict"] = fin.ERROR if status == fin.ERROR else fin.TEST_FAILED
        return record["verdict"]
    if reviewed == fin.CONVERGED and record.get(TEST_FIXES):
        record["verdict"] = CHANGES_REQUIRED
    return fin.CONVERGED if record["verdict"] == fin.CONVERGED else None


def _test_settings(run: _Run) -> str:
    """ラウンドテストの設定をマージ先のコミットから 1 回だけ読み、設定のハッシュを返す。PR が `test.suites` を変えていれば注意に載せる。"""
    if run.test_digest is None:
        run.suites, differs = round_tests.approved_suites(run.g, run.cfg.base_commit)
        run.env_allow = round_tests.approved_env_allow(run.g, run.cfg.base_commit)
        run.test_digest = round_tests.settings_hash(run.suites, run.env_allow)
        if differs:
            run.warnings.append(SUITES_DIFFER)
    return run.test_digest


def _round_test_records(run: _Run) -> list[dict[str, Any]]:
    """状態ファイルのラウンドテストの記録の並び（古い順）。"""
    rows = (r.get(fin.TESTS) for r in store.list_of(run.data, store.ROUNDS) if isinstance(r, dict))
    return [t for t in rows if isinstance(t, dict)]


def _round_tests(run: _Run, round_no: int, record: dict[str, Any], start: str, launch: Launcher) -> str:
    """`start..HEAD` に関連するテストを `round_tests.run_round_tests` で通し、記録を `record["tests"]` に置いて `status` を返す。
    落ちたテストは修正担当に直させて送る（送れなければ `errored` を返す）。テストを実行できなければ記録を残して `DriveStopped` の
    代わりに `run.stop` を置き、`errored` を返す。前のラウンドで成功していないテストは引き継ぐ。"""
    digest = _test_settings(run)
    earlier = _round_test_records(run)
    previous = [t for t in earlier if t is not record.get(fin.TESTS)]
    carried = round_tests.carried_of(previous[-1] if previous else None, digest)
    # CI で落ちたテストのファイルも関連するテストに足す（#4850 の決定 7）
    carried = list(dict.fromkeys([*carried, *round_ci.ci_input(record.get(CI_KEY)).files]))
    unsent: list[bool] = []

    def fix(failed: Sequence[round_tests.Executed]) -> bool:
        sent = _fix_tests(run, round_no, record, failed, launch)
        if sent is None:
            unsent.append(True)
        return bool(sent)

    noted = len(run.warnings)
    try:
        record[fin.TESTS] = round_tests.run_round_tests(run, start, carried, fix, earlier)
    except round_tests.NotRun as exc:
        record[fin.TESTS] = exc.record
        run.stop = (exc.cause, f"{exc.command}: {exc.detail}")
        run.note(
            round_no, "tests", f"実行できない（{exc.cause}）", f"round {round_no} の関連するテストを実行できない（{exc.cause}）: {exc}"
        )
        return fin.ERROR
    finally:
        # ラウンドテストの注意はどのラウンドのものかを頭に付ける（ラウンドごとに同じ形の文が並ぶ）
        run.warnings[noted:] = [w if w.startswith("round ") else f"round {round_no}: {w}" for w in run.warnings[noted:]]
    status = str(record[fin.TESTS]["status"])
    if status != fin.TEST_NONE:  # 関連するテストの無いラウンドは過程に書かない
        run.note(round_no, "tests", status)
    return fin.ERROR if unsent else status


def _fix_tests(
    run: _Run, round_no: int, record: dict[str, Any], failed: Sequence[round_tests.Executed], launch: Launcher
) -> Optional[bool]:
    """落ちたテストを修正担当に直させて送る。直した結果を書かなければ偽、送れなければ None（呼び手は `errored` で終える）。
    修正の記録は `record["test_fixes"]` に足し、指摘の修正の無いラウンドでは `record["fix"]` にも置く（次の起動が修正の記録の
    欠けで止まらず、送れなかったコミットを送り直せる）。"""
    before = run.g.rev_parse("HEAD")
    _save(run)
    extra = fixer.FixInput(tuple((e.command, e.output) for e in failed), tests_only=True)
    fix = fixer.run_fixer(run, round_no, (), (), launch, extra)
    if fix is None:
        return False
    record.setdefault(TEST_FIXES, []).append(fix)
    record.setdefault("fix", fix)
    _save(run)
    fixer.consume(store.fix_result_path(run.cfg.state_dir, run.ref), round_no, f"tests{len(record[TEST_FIXES])}-round")
    if not fixer.send_fix(run, round_no, before, fix):
        return None
    if "pushed" in fix:
        run.pushed.add(run.sent)
    return True


def _tests_resume(run: _Run) -> bool:
    """最後のラウンドがテストを実行できずに止まり（`not_run`）、今の HEAD がそのテストの HEAD で、レビューの条件も同じか
    （真なら、相手役を起動せずにそのラウンドテストから続ける。#4850 の決定 6 の「`not_run` の再開」）。"""
    record = store.last_round(run.data)
    tests = record.get(fin.TESTS)
    if record.get("verdict") != fin.ERROR or not isinstance(tests, dict) or tests.get("status") != fin.TEST_NOT_RUN:
        return False
    head = run.g.rev_parse("HEAD")
    return tests.get("head") == head and scope_decide.same_review(record, _basis(run, head, run.cfg.may_fill))


def _resume_tests(run: _Run, launch: Launcher) -> Optional[str]:
    """止まったラウンドテストから続ける。レビューの判定は、指摘の修正の記録があれば修正が要った、無ければ収束だった。"""
    record = store.last_round(run.data)
    record["verdict"] = CHANGES_REQUIRED if "fix" in record else fin.CONVERGED
    round_no = int(record.get("round") or len(store.list_of(run.data, store.ROUNDS)))
    return _after_tests(run, round_no, record, str(record[fin.TESTS].get("from") or record.get(scope_decide.BASE)), launch)


def _fix_required(
    run: _Run,
    round_no: int,
    head: str,
    record: dict[str, Any],
    pending: tuple[Sequence[dict[str, Any]], Sequence[fin.Handed]],
    launch: Launcher,
) -> Optional[str]:
    """修正必須のラウンドで修正担当を起動し、結果を送る。`pending` は修正担当へ渡す未解決の指摘とまだ決めていない足すべき内容
    （`FindingJournal.pending`）。ラウンドの始めに読んだ CI の失敗（`record["ci"]`）も渡す。終わり方か、次へ進むなら None。"""
    open_, handed = pending
    ci_failed = round_ci.ci_input(record.get(CI_KEY))
    extra = fixer.FixInput(ci_failed=ci_failed.failed, ci_tests=ci_failed.tests)
    _save(run)
    fix = fixer.run_fixer(run, round_no, open_, handed, launch, extra)
    if fix is None:
        # 修正必須のまま残すと、次の起動が修正の記録の欠けで止まり続ける。errored で残し、次の起動で修正担当をもう一度起動する
        record["verdict"] = fin.ERROR
        return fin.ERROR
    record["fix"] = fix
    _save(run)
    fixer.consume(store.fix_result_path(run.cfg.state_dir, run.ref), round_no)
    if not fixer.send_fix(run, round_no, head, fix):
        return fin.ERROR
    if "pushed" in fix:
        run.pushed.add(run.sent)
    return None


def _reusable(run: _Run) -> bool:
    """前回の結果をそのまま返せるか（最後のラウンドが収束で、その head が今の HEAD、比較基点が今の `--base` と HEAD の
    merge-base の SHA と同じで、今回の相手役が全員そのラウンドを読んでいて、未解決の指摘も決めていない足すべき内容も無い）。
    比較基点が違えば PR の全差分が変わっている（PR 3944 の r2-1）。読んでいない相手役がいれば全差分から読ませる（r2-2）。
    そのラウンドと今の重点が違えば、足した重点でまだ読んでいないので回し直す（r4-3）。単位の指示の中身が違えば、今の範囲で
    まだ読んでいないので回し直す（#4369）。PR を巻き直した後（#3780）と、そのラウンドが読んだ PR が違うとき（#4369。識別子の記録が無い
    ラウンドは、読んだ PR の確認を求める起動だけが違うとみなす）は回し直す。MVV が違えば、今の MVV に反しないかをまだ
    確かめていないので回し直す（#4076）。"""
    last = store.last_round(run.data)
    if last.get("verdict") != fin.CONVERGED:
        return False
    head = run.g.rev_parse("HEAD")
    # 前回埋めた席を欠けた相手役の代わりにも数える（名指しが 1 者なら数えない。#3955）。テストの記録も同じ head・設定で要る（#4850）
    if not scope_decide.reusable_record(last, _basis(run, head, run.cfg.may_fill), head, _test_settings(run)):
        return False
    open_, handed = run.journal.pending(run.cfg.handed)
    return not open_ and not handed


def drive(
    cfg: RunConfig,
    launch: Launcher = agents.run_agent,
    reader_for: Optional[carry.ReaderFor] = None,
    clean: report_decide.Cleaner = run_log.redact,
    ci_for: Optional[Callable[[], Optional[round_ci.CiPort]]] = None,
) -> Outcome:
    """ラウンドを上限まで回し、要約を書いて返す。始められなければ `DriveStopped`・`worktree.WorktreeUnregistered`。
    `reader_for` は PR のコメントを読む口を作る（省けば読まない）。引き継ぎの確かめに要るもの（スレッドと PR コメント）は
    いつも読み、PR のマージ先は `--base` がコミットのときだけスレッドと同じ応答から読み、相手役へ渡す参考資料の残り（レビューコメントとレビュー本文）は相手役を初めて起動する直前に 1 回だけ読む（前回の結果を返すときと、判定待ちの結果だけで終わるときは読まない。PR 3944 の r2-10・#4363）。
    `clean` は、結果と MVV の記録に残す自由記述を伏せる処理（省けば秘密だけを伏せる）。`ci_for` は CI を読む口を作る（省けば
    CI を読まない。#4850 の決定 7）。"""
    cfg = settings.outside_checkout(cfg)
    try:
        cfg.state_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        # 既存の通常ファイル・書き込めない場所を渡されても、トレースバックでなく前提の欠けとして返す（PR 3944 の r13-1）
        raise DriveStopped("precondition", f"状態の保存先 {cfg.state_dir} を作れない: {exc}") from exc
    run = _start(cfg, reader_for, clean)
    run.ci_for = ci_for
    try:
        return _drive_rounds(run, launch, reader_for)
    finally:
        # 止まったときも資料を消す。消せなくても結果は変えない（次の実行は新しいディレクトリを作る。#3955）
        if run.input_dir is not None:
            shutil.rmtree(run.input_dir, ignore_errors=True)


def _note_lost_progress(run: _Run, prior: carry.Prior) -> None:
    """状態が無いのに前の実行の記録がある。進みを読めないので 1 ラウンド目から始め、理由を残す（#4850 の決定 12）。"""
    if not store.list_of(run.data, store.ROUNDS) and prior_decide.has_own_record(prior.comments):
        run.warnings.append(NO_STATE_WITH_RECORD)


def _drive_rounds(run: _Run, launch: Launcher, reader_for: Optional[carry.ReaderFor]) -> Outcome:
    cfg = run.cfg
    prs = carry.reader(cfg, reader_for, run.warnings)
    run.target_repo = prs.repo() if prs is not None else None
    prior = carry.read_prior(prs, run.warnings)
    _note_lost_progress(run, prior)
    run.read_pr = reviewed_pr.seen(run, prior.pr)
    run.local_ok = _local_ok(prs, run.warnings)
    # 保存済みのラウンドがどのリポジトリの PR のものか確かめられないので、後で読んだ PR へ結び直さない（#3780）
    if store.repo_of(run.data) is None and store.list_of(run.data, store.ROUNDS):
        raise DriveStopped("precondition", store.target_unknown(cfg.state_dir))
    reason = reviewed_pr.why_unread(run, prior.pr)
    if reason is not None:
        # 読めなかった原因は注意にある。結果へ載る文なので秘密を伏せる
        detail = [f"レビューを始める前に止めた。読んだ PR を確かめられない: {reason}。直したら同じコマンドを打ち直す", *run.warnings]
        raise DriveStopped("precondition", "\n".join(str(line) for line in run_log.redact(detail)))
    if store.repo_of(run.data) is None and run.read_pr is not None:
        # 公開と起票先の確認に使う。head を確かめて読んだ PR のリポジトリだけを書く（#3780）
        run.data[store.REPO_KEY] = run.read_pr.ident.partition("#")[0]
        _save(run)
    if carry.carry(run, prior):
        _save(run)
    if carry.restate(run):
        _save(run)
    if _reusable(run):
        # 変わっていない PR を回し直さない（相手役の起動の分の費用をかけない。#3941）
        n = len(store.list_of(run.data, store.ROUNDS))
        run.process.append({"run": f"round {n}", "result": "head が変わっていないので前回の結果（converged）を返した"})
        seats.reused_warnings(run)
        return _summary(run, fin.CONVERGED, n, reused=True)
    run.remarks = prior.comments
    run.unread_reviews = lambda: carry.read_reviews(prs, run.warnings)
    run.warnings += [seats.filled_warning(f, "起動の前") for f in cfg.prefilled]
    seats.fill_refused(run)
    if experiment.start_run(run.data):
        _save(run)  # 実行の ID は、席の起動で止まっても打ち直しで同じ値にする
    return _rounds_from(run, launch)


def _rounds_from(run: _Run, launch: Launcher) -> Outcome:
    """止まったラウンドテストを続けてから（`_tests_resume`）、ラウンドを上限まで回して要約を返す。"""
    final, done, resumed = fin.MAX_ROUNDS, 0, 0
    if _tests_resume(run):
        ended, resumed = _resume_tests(run, launch), 1
        _save(run)
        if ended is not None:
            return _summary(run, ended, resumed)
    cfg = run.cfg
    first = len(store.list_of(run.data, store.ROUNDS)) + 1
    for round_no in range(first, first + cfg.max_rounds):
        ended = _round(run, round_no, launch)
        done = len(store.list_of(run.data, store.ROUNDS)) - first + 1 + resumed
        _save(run)
        if ended is not None:
            final = ended
            break
    return _summary(run, final, done)


def _local_ok(prs: Optional[threads.Reader], warnings: list[str]) -> bool:
    """PR のコードを手元で実行してよいか（フォークでなく、作者が書き込みの権限を持つ）。PR を読めなければ実行しない側へ倒す。"""
    if prs is None:
        return False
    try:
        cross, permission = prs.author_access()
    except Exception as exc:  # noqa: BLE001 ネットワーク: 読めなければ手元で実行しない（テストは CI に任せる）
        warnings.append(f"PR の作者の権限を読めない（関連するテストを手元で実行しない）: {exc}")
        return False
    return round_tests.may_run_locally(cross, permission)
