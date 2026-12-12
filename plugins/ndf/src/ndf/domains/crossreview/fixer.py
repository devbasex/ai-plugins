"""修正担当の起動と、その結果の読み込みと送り（`drive.py` から分けた。#4076）。

指摘ごとの「直した」「見送った（理由）」を結果ファイルからジャーナルへ読み込み、修正のコミットを PR のブランチへ送る。
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, NamedTuple, Optional, Protocol

from ndf import identity
from ndf.adapters import agents, claude, claude_choice, git, git_remote, markdown
from ndf.contracts import limits, writing
from ndf.core.converge import participants
from ndf.domains.crossreview import (
    criteria_decide,
    experiment,
    fix_brief,
    push,
    report_decide,
    resume_decide,
    reviewed_pr,
    store,
    threads,
)
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview import rounds_decide as rd
from ndf.domains.crossreview.journal import FindingJournal
from ndf.domains.crossreview.settings import RunConfig, settings_path
from ndf.domains.records import mvv as mvv_records
from ndf.domains.records import mvv_decide
from ndf.values import str_of

# 修正担当に許す Tool
FIXER_TOOLS = "Read,Edit,Write,Bash,Grep,Glob"
# 修正担当の出力の名前の後ろ（`round<n>-fix`）
FIX_SUFFIX = "-fix"
# 会話が見つからず新しい会話で起動し直した修正担当の出力の名前の後ろ（`round<n>-fix-new`。#4013）
FRESH_SUFFIX = FIX_SUFFIX + "-new"
# 修正担当の会話を続けない理由のうち、駆動が決めるもの（#4013）
MISSING = "前の会話が見つからない"
UNSAVED = "会話を保存しない設定"
# 前の会話に渡した copy-dup の README の手順と、今の起動で渡す手順が違う（前の手順が会話の履歴に残らないよう続けない。PR 5622 の r1-1）
README_CHANGED = "README の手順が変わった"
# 修正担当の結果ファイルと修正の記録の、責了のラウンドの自己レビューのキー（#4850 の決定 3）
SELF_REVIEW = "self_review"
# 修正の記録の、origin の先頭へ載せ直して送ったかのキー（載せ直したラウンドは責了にしない。#4850）
REBASED = "rebased"
# 修正担当が会話を続けるときの文脈の窓の手前の余白（#4013）
RESUME_MARGIN = "cross-review.fixer.resume-margin"
# 修正担当の監視の上限（修正の工程の上限。cross-refactoring の修正と同じ値。相手役のレビューの上限では直しかけで打ち切られる。#5304 の決定 8）
FIX_LIMIT = "monitor.phase.fix"
# 使用量ログの行の欄のうち、会話でなく起動ごとに決まるもの（`claude.launch_meta` が環境変数から入れる）
_PER_LAUNCH = ("run_id", "step", "attempt")
# README を読ませないときの注意の前置き
_NO_README = "修正担当に copy-dup の直し方の README を渡さない"

# 修正担当の設計の不足の見送りを、そのまま認めなかったときの扱い（`FindingJournal.replaced`。#5304 の決定 6）
ASKED_GAP = "設計の不足の見送りを、保護の対象か必ず人の承認が要る操作に当たるので人に問う見送りにした"
REFUSED_GAP = "設計の PR では設計の不足の見送りを認めず、未解決のまま残した"

# 担当の起動（テストは偽物に差し替える）
Launcher = Callable[[agents.Launch], agents.AgentStatus]


class FixInput(NamedTuple):
    """指摘のほかに修正担当へ渡すもの。`test_failures` は `run` が実行して落ちたテスト（コマンドと出力の末尾の組）、`tests_only` は
    テストの修正だけを頼む起動か（指摘と足すべき内容を渡さない。#4850 の決定 6）、`ci_failed`・`ci_tests` はラウンドを始める
    時点で分かっていた CI の失敗したチェックの名前とテストの id（#4850 の決定 7）、`self_review` は責了のラウンドで直した差分の
    自己レビューを結果ファイルの `self_review` に求めるか（#4850 の決定 3）。"""

    test_failures: tuple[tuple[str, str], ...] = ()
    tests_only: bool = False
    ci_failed: tuple[str, ...] = ()
    ci_tests: tuple[str, ...] = ()
    self_review: bool = False


class FixRun(Protocol):
    """修正担当の起動が読み書きする、1 回の起動の値（`drive._Run`）。"""

    cfg: RunConfig
    g: git.Git
    ref: store.StateRef
    journal: FindingJournal
    warnings: list[str]
    data: dict[str, Any]
    snapshot: Optional[mvv_records.Snapshot]
    mvv: Optional[str]
    sent: str
    fixer_last: Optional[resume_decide.Previous]
    fixer_growth: int
    fixer_first: str
    pool: Optional[str]
    documents: bool
    distinction: bool
    requirements_copy: bool
    brief: fix_brief.BriefInput
    remote: str
    mvv_branch: Optional[str]
    target_repo: Optional[str]
    pr_reader: Optional[threads.Reader]
    readme_checked: bool
    readme_declared: Optional[criteria_decide.CopyDupDecl]
    readme_branch: Optional[str]
    readme_commit: Optional[str]
    readme_decl: Optional[criteria_decide.CopyDupDecl]
    readme_blob: Optional[str]
    readme_offer: Optional[criteria_decide.ReadmeOffer]
    readme_handed: Optional[criteria_decide.ReadmeOffer]

    def round_stem(self, round_no: int, suffix: str) -> Path: ...

    def note(self, round_no: int, who: str, result: str, warning: Optional[str] = None) -> None: ...


def _where(f: dict[str, Any]) -> str:
    """修正担当へ渡す指摘の場所と重要度の括弧（無ければ空）。"""
    place = f"{f['path']}:{f['line']}" if f.get("path") and f.get("line") else f.get("path") or f.get("section")
    parts = [p for p in (criteria_decide.severity_of(f.get("severity")), place) if p]
    return f"（{'・'.join(parts)}）" if parts else ""


def _defer_shape(design_gap: bool) -> str:
    """結果の形の、見送りの区分と設計の不足の根拠の欄。設計の不足は、選べるとき（`fix_brief.offers_design_gap`）だけ載せる。"""
    kinds = [d for d in mvv_decide.DEFERS if design_gap or d != mvv_decide.DEFER_DESIGN_GAP]
    shape = f'"defer": "<deferred のときだけ {"|".join(kinds)}>"'
    if not design_gap:
        return shape
    return (
        f'{shape}, "{report_decide.DESIGN_DECISION}": "<設計の不足のときだけ、当たる設計の決定>"'
        f', "{report_decide.DESIGN_MISSING}": "<設計の不足のときだけ、その決定のどこが足りないか>"'
    )


def _fix_prompt(
    run: FixRun, open_: Sequence[dict[str, Any]], handed: Sequence[fin.Handed], result_path: Path, extra: FixInput = FixInput()
) -> str:
    where = f"PR #{run.ref.current_pr} の worktree {run.cfg.worktree} で、"
    if extra.tests_only:
        lines = [f"{where}下の「失敗したテスト」を直す。直したらコミットする（push しない）。"]
    else:
        lines = [f"{where}次を 1 件ずつ直すか、理由を添えて見送る。直したらコミットする（push しない）。"]
    lines += [f"- {f['id']}: {f['text']}" + _where(f) + criteria_decide.fixer_impact(f) for f in open_]
    lines += [f"- {h.id}: 足すべき内容 {h.text}" for h in handed]
    if handed:
        # 結果の行の本文で、同じ id の前の本文と今の本文のどちらへの決定かを決める（PR 5584 の r7-1）
        lines.append("足すべき内容への結果には、直した場合も見送った場合も、上の「足すべき内容」の後ろの本文をそのまま text に書く。")
    # 責了のラウンドは、コミットの無い修正でも `self_review` が要る（無ければ責了にならない）ので、形にもキーを載せる
    review_key = f', "{SELF_REVIEW}": "<読んで確かめたこと>"' if extra.self_review else ""
    gap = fix_brief.offers_design_gap(run.brief)
    shape = (
        '{"pr": '
        + str(run.ref.origin_pr)
        + ', "commit": "<最後のコミット>", "findings": [{"id": "<上の id>", "outcome": "fixed|deferred", "reason": "<見送った理由>", '
        + _defer_shape(gap)
        + (', "text": "<足すべき内容のときだけ、その本文>"' if handed else "")
        + "}]"
        + review_key
        + "}"
    )
    lines += criteria_decide.fixer_block(run.cfg.settings.focus, run.snapshot, gap)
    lines += criteria_decide.unit_block(criteria_decide.FIXER, run.cfg.unit)
    lines += fix_brief.fixer_lines(run.brief)
    # 要求仕様書を直接直す扱いは、直してよい設計の PR にだけ渡す（実装の PR には書き換えを禁じる範囲の文が入る。#5304 の決定 5）
    if run.requirements_copy and run.brief.design_pr:
        lines.append(criteria_decide.fixer_requirements_copy())
    readme = _readme_commit(run)
    run.readme_offer = None
    if readme is not None and run.readme_decl is not None and run.readme_blob is not None:
        run.readme_offer = criteria_decide.ReadmeOffer(readme, run.readme_decl, run.readme_blob)
        lines.append(criteria_decide.fixer_copy_dup(readme, run.readme_decl))
    block = criteria_decide.document_block(criteria_decide.FIXER, run.documents)
    lines += block if run.distinction else map(writing.without_distinction, block)
    # テストは run が選んで実行する（修正担当は hook の無い起動なので、指示で伝える。#4030・#4850 の決定 5）
    lines.append(criteria_decide.fixer_tests_by_run())
    lines += criteria_decide.fixer_failure_lines(extra.test_failures, extra.ci_failed, extra.ci_tests)
    if extra.self_review:
        lines.append(criteria_decide.fixer_self_review())
    lines.append(f"終えたら {result_path} へ JSON {shape} を書く。すべての id を載せる。")
    return "\n".join(lines)


_UNREADY_REASONS: dict[str, str] = {
    "irregular": "通常のファイルでない",
    "treeless": "ツリーを省く部分クローンで、ディレクトリの情報（ツリー）が手元に無い",
    "unfetched": "本文を取得できない",
    git_remote.UNVERIFIED: "手元に無く、取得元と通信を確かめられないので取得しない",
    "absent": "コミットに無い",
    "missing": "取得しても本文が無い",
}


def _unready(state: str) -> str:
    """設定か README の本文をそろえられない理由（`git_remote.ensure_blob` の結果のうち `present` 以外ごと）。"""
    return _UNREADY_REASONS[state]


def _commit_decl(
    g: git.Git, remote: str, commit: str, *, may_fetch: Optional[Callable[[], bool]] = None
) -> tuple[Optional[criteria_decide.CopyDupDecl], str, bool]:
    """コミット `commit` の `.ndf/review.json` の copy-dup の設定（#5233 の「確かめたコミットの設定」）。

    本文の有無によらず、先に `ensure_blob` でファイルの種類を判定してから本文を読む（シンボリックリンクの本文を設定として読まない）。
    （設定, 読めない理由, 次のラウンドで読み直してよいか）を返す。設定が無い（ファイルも `copy_dup` も無い）ときは（None, "", False）。
    読み直してよいのは本文の取得のコマンドが失敗したとき（`unfetched`）と git を起動できないときだけ。例外は送出しない。
    `may_fetch` は `ensure_blob` へ渡す、本文の取得の前の確かめ（取得元を確かめていないコミットで使う）。"""
    path = settings_path(Path(), "review").as_posix()  # 表 ndf-files の行
    try:
        state = git_remote.ensure_blob(g, remote, commit, path, may_fetch=may_fetch)
        if state == "absent":
            return None, "", False
        if state != "present":
            return None, f"{path} が{_unready(state)}", state == "unfetched"
        [body] = g.pinned().blobs(f"{commit}:{path}")
    except git.GitError:
        return None, f"{path} を git で読めない", True
    try:
        raw = json.loads(body) if body is not None else None
    except ValueError:
        raw = None
    if not isinstance(raw, dict):
        return None, f"{path} を JSON の object として読めない", False
    try:
        return criteria_decide.copy_dup_of(raw, f"{commit[:12]} の {path}"), "", False
    except criteria_decide.ReviewDeclInvalid as exc:
        return None, str(exc), False


def _readme_commit(run: FixRun) -> Optional[str]:
    """修正担当に copy-dup の直し方の README を読ませるコミット（読ませなければ None）。修正担当を起動するラウンドごとに呼ぶ（#5233）。

    きっかけ（MVV のスナップショットのコミットの設定）を最初に読み、ラウンドごとに PR の今のマージ先を読む。きっかけに設定があるか、
    マージ先がスナップショットを読んだブランチと違えば、取得元と通信を確かめて取得したマージ先の先頭の設定と README で決める。
    同じマージ先の結果は使い回し、付け替えられたら捨てる。一時的な失敗は結果を残さず、次のラウンドでやり直す。"""
    # 取得元と通信の確かめは、このラウンドの中でだけ使い回す（次のラウンドの取得は、その時点の設定で確かめ直す。PR 5622 の r3-1）
    seen: list[tuple[bool, str]] = []
    if run.snapshot is None or not _trigger_read(run, run.snapshot.commit, seen):
        return None
    branch = _current_base(run)
    if branch is None:
        return None
    if branch != run.readme_branch:
        run.readme_branch = run.readme_commit = run.readme_decl = run.readme_blob = None
    if run.readme_declared is None and branch == run.mvv_branch:
        return None
    if run.readme_branch == branch:
        return run.readme_commit
    run.readme_branch = branch
    commit, why, retry = reviewed_pr.readme_source_ok(run.g, run.remote, str(run.target_repo), branch, checked=seen[-1] if seen else None)
    if commit is None:
        return _unadopted(run, why, retry)
    return _adopted(run, commit)


def _trigger_read(run: FixRun, snapshot: str, seen: list[tuple[bool, str]]) -> bool:
    """きっかけ（スナップショットのコミットの設定）を読んだか。最初の 1 回だけ読み、読めない理由は注意に残す。本文を取得できなければ
    偽を返し、次のラウンドで読み直す。取得の前に確かめた取得元と通信は `seen` に置く（同じラウンドのマージ先の取得で使う）。"""
    if run.readme_checked:
        return True
    # スナップショットのコミットは取得元を確かめていないので、本文の取得が必要になった時点で取得元と通信を確かめる（r1-2）
    decl, why, retry = _commit_decl(run.g, run.remote, snapshot, may_fetch=lambda: _source_checked(run, seen))
    if why:
        run.warnings.append(f"{_NO_README}: {why}")
    if retry:
        return False
    run.readme_checked, run.readme_declared = True, decl
    return True


def _source_checked(run: FixRun, seen: list[tuple[bool, str]]) -> bool:
    """リモートの取得元が PR のベースリポジトリで、通信の検証が有効か（取得の前の確かめ）。偽の理由は `ensure_blob` の
    `UNVERIFIED` の注意で残すので、ここでは残さない。結果は同じラウンドの `seen` にだけ置き、そのラウンドのマージ先の取得
    （`readme_source_ok`）で照会し直さない（PR 5622 の r2-3）。`run` には残さない（r3-1）。"""
    if not run.target_repo:
        return False
    seen.append(reviewed_pr.readme_source_checked(run.g, run.remote, str(run.target_repo)))
    return seen[-1][0]


def _current_base(run: FixRun) -> Optional[str]:
    """PR の今のマージ先の名前（F1・F2）。読めなければ注意を残し、次のラウンドで読み直すように結果を捨てて None。"""
    if run.pr_reader is None or not run.target_repo:
        return _unadopted(run, "PR のマージ先を読めない（PR を読む口が無い）", True)
    try:
        return run.pr_reader.current_base()
    except Exception as exc:  # noqa: BLE001 ネットワーク: 認証・通信・応答のどの失敗もレビューを止めず、次のラウンドで読み直す
        return _unadopted(run, f"PR のマージ先を読めない（{type(exc).__name__}）", True)


def _adopted(run: FixRun, commit: str) -> Optional[str]:
    """確かめて取得したコミットの設定を読み、README の本文をそろえられたら、そのコミットを読ませるコミットとして残す。"""
    if run.snapshot is not None and commit == run.snapshot.commit:
        decl, why, retry = run.readme_declared, "", False
    else:
        decl, why, retry = _commit_decl(run.g, run.remote, commit)
    if decl is None:
        return _unadopted(run, why, retry) if why else None
    try:
        state, blob = git_remote.ensure_blob_id(run.g, run.remote, commit, decl.readme)
    except git.GitError:  # 本文が手元に無く、git を起動できない: 手順の追加だけを見送り、次のラウンドでやり直す（r1-4）
        state, blob = "unfetched", None
    if state != "present":
        return _unadopted(run, f"README が{_unready(state)}", state == "unfetched")
    run.readme_commit, run.readme_decl, run.readme_blob = commit, decl, blob
    return commit


def _unadopted(run: FixRun, why: str, retry: bool) -> None:
    """README を読ませない理由を注意に 1 行残す。`retry` なら確かめた結果を残さず、次に修正担当を起動するラウンドでやり直す。"""
    if retry:
        run.readme_branch = None
    run.warnings.append(f"{_NO_README}: {why}")


class _Held(NamedTuple):
    """修正担当の 1 つの会話で変えないもの: 最初に選んだ値と、使用量ログの行の書き手（`session_seq` を数える。値を選ばなかった会話は
    行を書かないので None。#2944）と、子の環境の変更（effort の変数を最初の起動の扱いに固定する）。"""

    chosen: claude_choice.ChoiceRun
    log: Optional[claude.LaunchLog]
    env: Mapping[str, Optional[str]]


def _held(run: FixRun, session: Optional[claude.Session]) -> _Held:
    """新しい会話の値を選ぶ。工程が無いので実験せず、起動の引数と環境変数の指定だけが効く。費用は `NDF_CHARGE_TO` の割り付けが負う。"""
    charged = experiment.charge_to()
    picked = claude_choice.pick_values("seat", "fix", cwd=run.cfg.worktree, runtime=run.cfg.fixer, charge_to=charged)
    chosen = claude_choice.ChoiceRun(picked, charge_to=charged)
    if picked is None:
        return _Held(chosen, None, {})
    meta = experiment.meta_of("fix", chosen)
    return _Held(chosen, claude.LaunchLog(meta if session is None else {**meta, "session_id": session.id}), chosen.conversation_env())


def _held_from_state(kept: resume_decide.Kept, session_id: str) -> _Held:
    """状態ファイルから読み戻した会話の値。モデルと effort を選び直さず、引数にも足さない（#5304 の決定 10）。残した欄は使用量ログの行に
    だけ使い、プランの実行の欄は今の起動の値にする。effort の環境変数は、今の環境の値が会話に効かないよう最初の扱いに固定する。"""
    if kept.choice is None:
        return _Held(claude_choice.ChoiceRun(None), None, {})
    meta = {k: v for k, v in kept.choice.items() if k not in _PER_LAUNCH} | claude.launch_meta("fix", kept.choice.get("repo"))
    chosen = claude_choice.ChoiceRun.without_choice(kept.choice)
    log = claude.LaunchLog(meta, seqs={session_id: kept.next_seq})
    return _Held(chosen, log, {identity.env_name("claude-effort-level"): kept.effort})


def _resumed(held: _Held) -> _Held:
    """続ける会話は値を選び直さず、リクエストの中の番号だけを進める。"""
    if held.log is not None:
        held.chosen.next_try(held.log)
    return held


def _fixer_launch(
    run: FixRun, round_no: int, prompt: str, session: Optional[claude.Session], suffix: str = FIX_SUFFIX, held: Optional[_Held] = None
) -> agents.Launch:
    """修正担当の 1 回の起動。`session` は会話の指定（None なら会話を残さない。#4013）、出力の名前は `round<n><suffix>`、値は会話の
    最初に選んだもの（`held`）。"""
    # 結果はファイルで受けるので標準出力を逐次にし、作業中の修正担当を無進捗と誤って止めない（#3945）
    call = claude.ClaudeCall(
        system="cross-review の修正担当", permission=claude.Permission.TOOLS, tools=FIXER_TOOLS, stream=True, session=session
    )
    paths = agents.AgentPaths.at(run.round_stem(round_no, suffix))
    spec = agents.Launch(run.cfg.fixer, (*claude.claude_args(call), prompt), run.cfg.worktree, paths, limits.seconds(FIX_LIMIT))
    if held is None or held.log is None:
        return spec
    return replace(participants.with_choice(spec, held.chosen.choice), env=held.env)


def _run_fixer_child(spec: agents.Launch, held: _Held, launch: Launcher) -> agents.AgentStatus:
    """修正担当を起動し、値を選んだ会話なら使用量ログの行を書く（出力は逐次なので、結果の行を回答として読む）。"""
    status = launch(spec)
    if held.log is not None:
        experiment.claude_row(held.log, json.dumps(claude.result_line(agents.tail(spec.paths.out))), status)
    return status


class FixedAt(NamedTuple):
    """修正担当を起動したときの条件。`mvv` は MVV の識別子（前の起動が残した結果では、どの MVV での結果か決められないので None）、
    `design_pr` は設計の PR か（設計の不足の見送りを認めない。#5304 の決定 6）、`design_docs` は承認済みの設計として渡した文書のパス
    （空なら設計の不足の見送りを認めない）。起動したラウンドの記録（`rd.designs_given`）から読む。"""

    mvv: Optional[str] = None
    design_pr: bool = False
    design_docs: tuple[str, ...] = ()


def _fix_record(
    journal: FindingJournal,
    ref: store.StateRef,
    path: Path,
    handed: Sequence[fin.Handed],
    round_no: int,
    at: FixedAt = FixedAt(),
) -> dict[str, Any]:
    """修正の結果ファイルを読んでジャーナルへ読み込み、ラウンドの修正の記録（commit・reported・fixed と、空でなければ修正担当の
    自己レビュー `self_review`。#4850 の決定 3）を返す。番号が合わなければ `store.FixResultMismatch`。"""
    found = store.read_fix_result(path, ref)
    items = store.list_of(found, store.FINDINGS)
    reported = journal.apply_fix(items, handed, round_no, mvv=at.mvv, design_pr=at.design_pr, design_docs=at.design_docs)
    fixed = [str(f.get("id")) for f in reported if f["outcome"] == fin.FIXED]
    review = found.get(SELF_REVIEW)
    kept = {SELF_REVIEW: review.strip()} if isinstance(review, str) and review.strip() else {}
    return {"commit": found.get("commit"), "reported": len(reported), "fixed": fixed, **kept}


def take_fix(
    run: FixRun, path: Path, round_no: int, mvv: Optional[str] = None, handed: Optional[Sequence[fin.Handed]] = None
) -> dict[str, Any]:
    """修正の結果をジャーナルへ読み込む。結果ファイルは呼び手が状態ファイルへ書いてから `consume` で移す。`handed` はその修正担当へ
    渡した足すべき内容（None なら今回の `--findings`。前の起動が残した結果は `rd.fixer_handed` で選ぶ）。"""
    design_pr = run.brief.design_pr
    designs = rd.designs_given(store.last_round(run.data))
    at = FixedAt(mvv, design_pr, tuple(designs))
    fix = _fix_record(run.journal, run.ref, path, run.cfg.handed if handed is None else handed, round_no, at)
    if replaced := run.journal.replaced:
        # 注意は PR のコメントにも載るので、指摘の番号だけを書く
        how = REFUSED_GAP if design_pr else ASKED_GAP
        run.note(round_no, run.cfg.fixer, how, f"round {round_no} の指摘 {'・'.join(replaced)}: {how}")
    _mark_public_decisions(run, designs)
    return fix


def noting_docs(run: FixRun, launch: Launcher) -> Launcher:
    """設計文書を渡す担当（相手役と修正担当）の起動。プロセスを起動する直前に、渡す設計文書を状態に残す。`brief --from-run` が、
    run の途中でも中断した後でも同じ文書を渡せるようにする（#5304）。設定の不備などで誰も起動しなければ、前の記録を変えない。
    判定役は設計文書を受け取らないので、その起動には使わない。"""
    lock = threading.Lock()  # 相手役は並べて起動する

    def noted(spec: agents.Launch) -> agents.AgentStatus:
        with lock:
            chosen = fix_brief.docs_record(run.brief.docs, replace(run.cfg.brief_args, design_pr=run.cfg.every_section))
            if run.data.get(store.BRIEF_DOCS) != chosen:
                store.note_docs(run.ref, chosen)
                run.data[store.BRIEF_DOCS] = chosen  # 後の保存が前の記録へ戻さない
        return launch(spec)

    return noted


def _note_designs(run: FixRun) -> None:
    """修正担当へ渡す承認済みの設計を、起動の前にラウンドの記録へ書いて保存する。結果を書いた後に中断しても、再開と `merge-fix` が、
    結果を読み込む起動の引数でなく、渡した設計で結果を照らせるようにする（PR 5722 の r2-6）。"""
    last, given = store.last_round(run.data), dict(fix_brief.approved_designs(run.brief))
    if rd.designs_given(last) != given:
        last[rd.DESIGNS_GIVEN] = given
        run.data[store.FINDINGS] = list(run.journal.rows.values())
        store.write_object(run.ref.path, run.data)


def _mark_public_decisions(run: FixRun, blobs: Mapping[str, str]) -> None:
    """設計の不足の行に、PR へ書いてよい設計の決定の参照を残す。修正担当へ渡した文書（`blobs`）の、公開済みの HEAD にある本文の
    見出しだけと照らす（作業場所のファイルの見出しは、まだ公開していないことがある）。照らす行があるときだけ git を 1 回起動する。
    一致しなかった行にも None を残し、後の結果の読み込みで照らし直さない。"""
    new = [r for r in run.journal.rows.values() if report_decide.is_design_gap(r) and report_decide.DESIGN_PUBLIC not in r]
    if not new or not blobs:
        return
    try:
        bodies = run.g.pinned().blobs(*blobs.values())
    except git.GitError:  # noqa: NDF401 外部コマンド: 参照を公開してよいと確かめられないので、参照の無い固定の文だけを書く
        return
    headings = {
        path: [h.title for h in markdown.atx_headings(body.decode("utf-8", "replace"))]
        for path, body in zip(blobs, bodies, strict=True)
        if body is not None
    }
    for row in new:
        decision = str_of(row, report_decide.DESIGN_DECISION)
        row[report_decide.DESIGN_PUBLIC] = report_decide.public_decision(decision, tuple(blobs), headings)


def consume(path: Path, round_no: int, label: str = "round") -> None:
    """マージした（またはマージできなかった）結果ファイルを `<label><ラウンド>` の名前へ移す（次の起動が残りと読み違えない）。
    状態ファイルへ書いた後に呼ぶ。"""
    os.replace(path, path.with_name(f"{path.stem}-{label}{round_no}.json"))


def merge_fix(state_dir: Path, pr: int, path: Path, handed: Sequence[fin.Handed] = ()) -> int:
    """駆動の外で残った修正の結果ファイルを、最後のラウンドへ `run` と同じ形でマージする（`merge-fix`。#2770）。
    ジャーナルへ反映して状態ファイルへ書いてから結果ファイルを移し、マージしたラウンドの番号を返す。`handed` は `run` へ
    渡した足すべき内容（`--findings`）で、その id の決定もジャーナルの行にする。ラウンドに修正担当へ渡した記録（`handed_given`）が
    あれば、`handed` でなくその記録と組にする（`run` の再開と同じ。PR 5584 の r4-1）。
    番号が合わなければ `store.FixResultMismatch`（何も書かない）。"""
    ref = store.state_pr(state_dir, pr)
    data = store.read_state(ref)
    rounds = data.setdefault(store.ROUNDS, [])
    if not rounds:
        rounds.append({"round": 1})
    round_no = rounds[-1].get("round") or len(rounds)
    journal = FindingJournal(store.list_of(data, store.FINDINGS))
    at = FixedAt(design_docs=tuple(rd.designs_given(rounds[-1])))
    rounds[-1]["fix"] = _fix_record(journal, ref, path, rd.fixer_handed(rounds[-1], handed), round_no, at)
    data[store.FINDINGS] = list(journal.rows.values())
    store.write_object(ref.path, data)
    consume(path, round_no)
    return round_no


def run_fixer(
    run: FixRun,
    round_no: int,
    open_: Sequence[dict[str, Any]],
    handed: Sequence[fin.Handed],
    launch: Launcher,
    extra: FixInput = FixInput(),
) -> Optional[dict[str, Any]]:
    """修正担当を起動して結果を読み込む。結果ファイルが無ければ注意に載せて None。`extra` は指摘のほかに渡すもの
    （`tests_only` なら `open_` と `handed` を渡さない）。
    起動の前に残っている結果ファイルは退避する（前の起動の結果を今のラウンドの結果と読み違えない）。修正担当が
    DONE で終わらなくても（タイムアウトなど）結果ファイルを書き終えていればマージする（直した・見送ったを失わない）。"""
    result_path = store.fix_result_path(run.cfg.state_dir, run.ref)
    if result_path.is_file():
        consume(result_path, round_no, "stale-round")
    if extra.tests_only:
        open_, handed = (), ()
    prompt = _fix_prompt(run, open_, handed, result_path, extra)
    _note_designs(run)
    status, how = _launch_fixer(run, round_no, prompt, result_path, noting_docs(run, launch))
    _save_session(run)
    if not result_path.is_file():
        warning = f"round {round_no} の修正担当が結果を書かなかった（{status.state}: {status.shown}）"
        run.note(round_no, run.cfg.fixer, f"結果無し（{status.state}）{how}", warning)
        return None
    try:
        fix = take_fix(run, result_path, round_no, run.mvv)
    except (store.FixResultMismatch, store.StateBroken) as exc:
        # 合わない・書きかけ（DONE でない修正担当）のファイルを残すと、次の起動が同じファイルを読み込もうとして
        # 止まり続けるので、退避する
        consume(result_path, round_no, "mismatch-round")
        run.warnings.append(f"round {round_no} の修正の結果を読み込めない: {exc}")
        return None
    if run.fixer_last is not None:
        run.fixer_last = run.fixer_last._replace(taken=True)
        _save_session(run)
    run.note(round_no, run.cfg.fixer, f"指摘 {fix['reported']} 件を扱った{how}")
    return fix


def _how(reason: Optional[str]) -> str:
    """過程の行の後ろに付ける会話の扱い（続けたか、新しい会話の理由）。"""
    return "（会話を続けた）" if reason is None else f"（新しい会話: {reason}）"


def _launch_fixer(run: FixRun, round_no: int, prompt: str, result_path: Path, launch: Launcher) -> tuple[agents.AgentStatus, str]:
    """会話の指定を決めて修正担当を起動し、続けた会話が見つからなければ 1 度だけ新しい会話で起動し直す（#4013）。
    最後に起動した方の記録を `run.fixer_last`・`run.fixer_growth` に置き、状態と過程の行の後ろを返す。"""
    if not run.cfg.settings.fixer_sessions:
        held = _held(run, None)
        return _run_fixer_child(_fixer_launch(run, round_no, prompt, None, held=held), held, launch), _how(UNSAVED)
    choice = resume_decide.choose(run.fixer_last, run.fixer_growth, int(limits.value(RESUME_MARGIN, "count")), run.fixer_first)
    if choice.resume and not _same_readme(run):
        # 前の会話に渡した README の手順（マージ先の付け替え前のものを含む）を、続けた会話の履歴から使わせない（r1-1）
        choice = resume_decide.Choice(False, README_CHANGED)
    last = run.fixer_last if choice.resume else None
    session = _new_session() if last is None else claude.Session(last.session_id, True)
    held = _held(run, session) if last is None or last.carry is None else _resumed(last.carry)
    spec = _fixer_launch(run, round_no, prompt, session, held=held)
    status, reason = _run_fixer_child(spec, held, launch), choice.reason
    if (
        session.resume
        and not result_path.is_file()
        and claude.conversation_missing(agents.tail(spec.paths.out), agents.tail(spec.paths.err))
    ):
        session, reason = _new_session(), MISSING
        held = _held(run, session)
        spec = _fixer_launch(run, round_no, prompt, session, FRESH_SUFFIX, held)
        status = _run_fixer_child(spec, held, launch)
    carried = last.context if last is not None and session.resume else None
    _keep_fixer(run, session, status, spec.paths.out, carried)
    # 続けた会話は前の手順が無いか今と同じときだけなので、最後の会話が受け取った手順は今の起動の手順になる
    run.readme_handed = run.readme_offer
    run.fixer_last = run.fixer_last._replace(carry=held)
    return status, _how(reason)


def _same_readme(run: FixRun) -> bool:
    """前の会話に渡した README の手順が無いか、今の起動で渡す手順と同じか。コミットだけが違えば（起動をまたぐ間にマージ先が進んだ）、
    確かめ済みの blob の ID を比べ、違うときだけ git と awk を 1 回ずつ起動して、修正担当に打たせるコマンドと同じ規則の出力を比べる
    （README のほかのセクションの変更では会話を捨てない。PR 5710 の r2-3・r2-4・r3-1）。読めないか出力が空なら同じとしない。"""
    handed, offer = run.readme_handed, run.readme_offer
    if handed is None or handed == offer:
        return True
    if offer is None or handed.decl != offer.decl:
        return False
    if handed.blob == offer.blob:
        return True
    try:
        bodies = run.g.pinned().blobs(handed.blob, offer.blob)
    except git.GitError:  # noqa: NDF401 外部コマンド: 同じ手順と確かめられないので、呼び手が新しい会話で始めて理由を過程へ残す
        return False
    read = [body for body in bodies if body is not None]
    if len(read) < len(bodies):
        return False
    steps = markdown.awk_sections(read, offer.decl.section, criteria_decide.copy_dup_extract_each())
    return steps is not None and bool(steps[0]) and all(text == steps[0] for text in steps)


def _session_pool(run: FixRun, pool: Optional[str]) -> str:
    """会話の記録を読み書きする区分。この起動が数える区分 `pool`（判定待ちのラウンドなら記録された区分）で、起動に `--round-pool` が
    渡されていなければ空（読み書きしない。判定待ちの記録があっても、区分の無い起動は別の工程かを決められない。#5304 の決定 10・I4）。"""
    return pool if pool and run.cfg.round_pool else ""


def restore_session(run: FixRun, pool: str) -> None:
    """状態ファイルの `fixer_session` を、会話の区分（`_session_pool`）と今の PR で読み、続けるかの判断に使う値を `run` へ置く。"""
    resumed = resume_decide.previous_of(run.data.get(store.FIXER_SESSION), _session_pool(run, pool), run.ref.current_pr)
    run.fixer_last, run.fixer_growth, run.fixer_first = resumed.previous, resumed.growth, resumed.first
    if resumed.previous is None or resumed.kept is None:
        return
    run.fixer_last = resumed.previous._replace(carry=_held_from_state(resumed.kept, resumed.previous.session_id))
    if resumed.kept.readme is not None:
        commit, code, readme, section, blob = resumed.kept.readme
        run.readme_handed = criteria_decide.ReadmeOffer(commit, criteria_decide.CopyDupDecl(code, readme, section), blob)


def _kept_with_session(run: FixRun, last: resume_decide.Previous) -> resume_decide.Kept:
    """会話 `last` と一緒に状態ファイルへ残す値。"""
    handed = run.readme_handed
    readme = None if handed is None else (handed.commit, *handed.decl, handed.blob)
    held: Optional[_Held] = last.carry
    if held is None or held.log is None:
        return resume_decide.Kept(readme)
    effort = held.env[identity.env_name("claude-effort-level")]
    return resume_decide.Kept(readme, dict(held.log.meta), held.log.next_seq(last.session_id), effort)


def _save_session(run: FixRun) -> None:
    """最後に起動した修正担当の記録を、状態ファイルの `fixer_session` へ写す（保存は呼び手）。会話を保存しない設定と、会話の区分
    （`_session_pool`）が空の起動は書かない（空の区分どうしを同じ区分とみなして別の工程の会話を続けない。#5304 の I4）。"""
    last, pool = run.fixer_last, _session_pool(run, run.pool)
    if last is not None and run.cfg.settings.fixer_sessions and pool:
        kept = _kept_with_session(run, last)
        run.data[store.FIXER_SESSION] = resume_decide.saved_of(last, pool, run.fixer_growth, run.ref.current_pr, kept)


def _new_session() -> claude.Session:
    return claude.Session(str(uuid.uuid4()), False)


def _keep_fixer(run: FixRun, session: claude.Session, status: agents.AgentStatus, out: Path, carried: Optional[int]) -> None:
    """最後に起動した修正担当の記録（結果をマージできたかは呼び手が後で真にする）と、1 ラウンドの増分の最大を置く。"""
    result = claude.result_line(agents.tail(out))
    squeezed = claude.compacted(out)
    context, window = claude.context_tokens(result), claude.context_window(result)
    finished = status.state == agents.AgentState.DONE
    run.fixer_last = resume_decide.Previous(session.id, finished, False, squeezed, context, window)
    run.fixer_growth = max(run.fixer_growth, resume_decide.grown(context, carried, squeezed, window))


def _record_fixes(run: FixRun, before: str, head: str) -> None:
    """送ったコミット `before..head` を、最後のラウンドの記録の `fixes` に足す（新しい指摘の出所を決める。#4850 の決定 10）。
    第一親だけをたどる（修正担当がマージした別のブランチのコミットは、修正のコミットに数えない）。"""
    record = store.last_round(run.data)
    commits = run.g.run("rev-list", "--first-parent", f"{before}..{head}").split()
    record[fin.FIXES] = list(dict.fromkeys([*store.list_of(record, fin.FIXES), *commits]))


def check_advanced(run: FixRun, record: dict[str, Any]) -> None:
    """修正担当の後に HEAD がラウンドの読んだ head から進んだかを確かめ、修正の記録へ残す（`rd.ADVANCED`）。進んでいなければ、報告の
    コミット（過去の SHA のことがある）を修正の根拠にせず、「直した」の報告を未解決に戻す。PR に届いた根拠が無いので、相手役が同じ HEAD
    で解消を確かめ直すまで済んだとしない。修正の記録と同じ保存で書くので、中断して再開しても戻した状態から続く（#5120）。"""
    fix = record.get("fix")
    if not isinstance(fix, dict):
        return
    fix[rd.ADVANCED] = run.g.rev_parse("HEAD") != record.get("head")
    if not fix[rd.ADVANCED]:
        run.journal.reopen(store.list_of(fix, "fixed"))


def send_fix(
    run: FixRun, round_no: int, reviewed_head: str, fix: dict[str, Any], check_commit: bool = True, head: Optional[str] = None
) -> bool:
    """修正のコミットを送る。コミットが無ければ送らない。拒まれて origin の先頭へ載せ直して送ったら、`fix[REBASED]` を真にして
    注意に載せる（下に入った origin のコミットは誰も読んでいない）。送れなければ、このラウンドで直したとした指摘を未解決へ戻し
    （PR に届いていない）、注意に載せて False。`head` は呼び手が修正担当の後に読んだ HEAD（渡せば Git を起動し直さない）。"""
    if (head if head is not None else run.g.rev_parse("HEAD")) == reviewed_head:
        return True
    commit = fix.get("commit") if check_commit and isinstance(fix.get("commit"), str) else None
    sent = push.push_fix(run.g, run.cfg.branch, commit)
    if sent.ok:
        fix["pushed"] = sent.head
        run.sent = str(sent.head)
        # 載せ直したときに下に入った origin のコミットは、このラウンドで作ったものでない
        _record_fixes(run, str(sent.origin_head) if sent.rebased else reviewed_head, run.sent)
        if sent.rebased:
            fix[REBASED] = True
            warning = f"round {round_no} の修正の送信で、レビューしていない origin のコミットが入った"
            run.note(round_no, "push", "origin の先頭へ載せ直して送った", warning)
        return True
    run.journal.reopen(store.list_of(fix, "fixed"))
    tail = f"（衝突: {', '.join(sent.conflicts)}）" if sent.conflicts else ""
    run.note(round_no, "push", f"送れない（{sent.reason}）", f"round {round_no} の修正を送れなかった: {sent.reason}{tail}")
    return False
