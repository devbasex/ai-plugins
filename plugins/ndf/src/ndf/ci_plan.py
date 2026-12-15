"""`ndf ci merge` のマージの送り方と、`ndf ci watch`・`ndf ci merge --required` の待ちの部品（`ci_cli` から分けた）。

- `method_check`: 本番のブランチ宛ての PR で、マージ先の設定の `merge.method` を GitHub の規則と照らし、送り方（`Plan`）を決める
- `strict_fast_forward`: 規則の無い `strict` の早送り
- `attach_no_checks`: `ndf ci watch` と `ndf ci merge --required` の待ちに、チェックの一覧が空の PR の見張り（`NoChecks`）を差し込む
  （上限は `--no-checks`（`add_no_checks_argument`）、作業場所の設定、上限の設定の順に決める。#5230）。見張りが止めたときの結果は
  `no_checks_watch_result`（読み直した PR を待つ対象と照らす）と `no_checks_merge_result`（確かめた HEAD とマージ先から動いていれば
  その違いを先に返す）が組む
- `known_cause`: `ndf ci watch` の待ちで、読み直さずに停止理由を決めてよいか（一覧が空でも、マージの段階から引き継いだ落ちを先に返す）
- `pr_stopped`: PR で止まる `ndf ci` の結果（`ci_cli` と共有する）
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple, Optional, Protocol

from ndf import cli
from ndf.adapters import github_merge
from ndf.adapters.ci import MOVED, NO_CHECKS, NO_CHECKS_KEY, Classifier, NoChecks, Reading, Watch, no_checks_limit, stop_when_unlisted
from ndf.adapters.github import GitHub, MergeOutcome, Pull
from ndf.contracts import result
from ndf.core import branch_strategy, merge_method, release_config
from ndf.core.branch_strategy import TRAILER_HEAD, TRAILER_PR, TRAILER_TIP
from ndf.core.production_merge import PROJECT_FILE
from ndf.domains.release import included_decide
from ndf.testing import declared, means

# 結果 JSON の tool の名前（`ndf ci`）
TOOL = cli.tool_of("ndf.ci_cli")


def pr_items(number: int, merge_sha: str = "") -> list[dict]:
    """PR の項目。マージした・マージ済みだった PR は、GitHub が返したマージコミットを持つ（単位を流す処理が、スプリントの作業場所を最後の単位のマージ結果まで進めるのに使う。#4369）。"""
    return [{"kind": "pr", "number": number, **({"merge_sha": merge_sha} if merge_sha else {})}]


class Plan(NamedTuple):
    """`method_check` が決めたマージの送り方。`tip` があれば規則の無い `strict` の早送りで、`branch` をそこから進める。"""

    tip: Optional[str] = None
    branch: str = ""
    commit: str = ""


def _strategy_of(text: Optional[str]) -> Optional[branch_strategy.Strategy]:
    """マージ先の設定の本文から読んだブランチ戦略。読めない・検査を通らなければ None。"""
    try:
        return branch_strategy.of_project(json.loads(text)) if text is not None else None
    except (ValueError, TypeError, branch_strategy.StrategyError):  # noqa: NDF401 ファイル: 読めない設定は呼び手が扱う
        return None


def method_check(args: argparse.Namespace, hub: GitHub, pull: Pull, pair: release_config.ConfigPair) -> tuple[Plan, Optional[dict]]:
    """本番のブランチ宛ての PR で、マージ先の設定の `merge.method` を GitHub の規則と照らす（#4795 の条件 5）。

    食い違えば、マージの要求を送らずに `refused` で止まる結果。規則の無い `strict` は早送りの送り方を返す。設定を読めないときと、
    本番宛てでないときは確かめずに進む。"""
    strategy = _strategy_of(pair.base.text)
    if strategy is None or pull.base_ref != strategy.production:
        return Plan(), None
    method, commit = strategy.merge_method, strategy.merge_commit
    facts = hub.method_rules(pull.base_ref, pair.strict_protected, pair.protected)
    if facts is None:
        return Plan(), _refused(pull, f"マージ先 {pull.base_ref} の規則を読めない（merge.method を確かめずにマージしない）")
    contains, tip = hub.compare_tip(pull.base_ref, pull.head_sha) if method == merge_method.STRICT else (None, "")
    why = merge_method.rule_refusal(method, commit, facts, contains)
    if why is not None:
        return Plan(), _refused(pull, why)
    if method == merge_method.STRICT and not facts.present:
        return _fast_forward_plan(args, pull, commit, tip)
    return Plan(), None


def _fast_forward_plan(args: argparse.Namespace, pull: Pull, commit: str, tip: str) -> tuple[Plan, Optional[dict]]:
    """規則の無い `strict` の早送り。`--require-method` の `--method` が設定の `merge.commit` と違えば `refused`（#5133）。
    `--require-method` の無い `--method`は、設定の `merge.commit` で進める。"""
    if args.require_method and args.method != commit:
        return Plan(), _refused(pull, f"指定した方式 {args.method} では早送りできない。設定の方式は {commit}")
    return Plan(tip, pull.base_ref, commit), None


def _refused(pull: Pull, detail: str) -> dict:
    return result.stopped(TOOL, "refused", f"#{pull.number}: {detail}", instance=pull.head_sha, items=pr_items(pull.number))


def fast_forward_message(pull: Pull, tip: str) -> str:
    """早送りで作るマージのコミットのメッセージ（題と trailer。PR・PR の HEAD・確かめた本番の HEAD）。"""
    subject = included_decide.LAND_SUBJECT.format(number=pull.number, branch=pull.head_ref)
    return f"{subject}\n\n{TRAILER_PR}: {pull.number}\n{TRAILER_HEAD}: {pull.head_sha}\n{TRAILER_TIP}: {tip}\n"


def strict_fast_forward(hub: GitHub, pull: Pull, plan: Plan, expect_head: Optional[str]) -> MergeOutcome:
    """規則の無い `strict` の早送り。`GitHub.merge` を通らないので、先に同じ `github_merge.preflight` で、マージ済み・作業場所の
    HEAD `expect_head` と PR の HEAD の食い違い・決めていない残リスクの行を断る。直前に PR を読み直し（`read_pair`。PR が動いて
    いれば `TARGET_MOVED`）、照らし合わせた HEAD `plan.tip` から本番のブランチが動いていないときだけ進める（`merge_method.fast_forward`）。"""
    tip = plan.tip
    assert tip is not None  # 呼び手は早送りの送り方（`tip` がある `Plan`）だけを渡す
    early = github_merge.preflight(pull, pull.number, expect_head)
    if early is not None:
        return early
    try:
        # 最終確認なので、取得の誤り（`NOT_FOUND` を含む）を見落とさない
        release_config.read_pair_of(hub, pull, every_error=True)
    except release_config.PairMoved as exc:
        return MergeOutcome(False, github_merge.TARGET_MOVED, str(exc), pull.head_sha)
    return merge_method.fast_forward(hub, plan.branch, tip, pull, plan.commit, fast_forward_message(pull, tip))


# --- チェックの一覧が空の PR の見張り（#5230） ---------------------------------------------------------------


def add_no_checks_argument(p: argparse.ArgumentParser) -> None:
    """`watch` と `merge` が受ける、チェックの一覧が空のまま待つ上限の秒。"""
    p.add_argument(
        "--no-checks",
        type=float,
        help="PR の HEAD のチェックの一覧が空のまま待つ上限の秒。過ぎたら PR を読み直し、衝突していれば衝突の停止理由で止まり、"
        f"していなければ CI が始まらない停止理由で止まる。省けば作業場所のプロジェクトの設定の ci.{NO_CHECKS_KEY}、"
        f"無ければ上限の設定 {NO_CHECKS}",
    )


# `watch` の `--required` の説明。省けば設定の必須のチェックを待つ（#4011）
REQUIRED_HELP = "待つ必須のチェック（1 つの --required に 1 つの名前。カンマでつながない）。省けば作業場所の設定の ci.required_checks"


def resolve_required(tool: str, args: argparse.Namespace) -> Optional[dict]:
    """`watch` が待つ必須のチェックを決めて `args.required` に入れる。決められなければ `invalid` で止まる結果（#4011）。

    必須のチェックの SSOT は設定なので、省けば作業場所の設定の `ci.required_checks` を使う。カンマでつないだ名前は
    存在しないチェックとして上限まで待ち続けるので、分けた渡し方を添えて断る。
    """
    joined = [name for name in args.required if "," in name]
    if joined:
        split = " ".join(f"--required {n.strip()}" for name in joined for n in name.split(",") if n.strip())
        return result.stopped(tool, "invalid", f"--required はカンマでつながず 1 つずつ渡す（例: {split}）")
    if args.required:
        return None
    section, key = means.REQUIRED_CHECKS_KEYS
    try:
        found = declared.read_ndf_settings(Path.cwd())
    except declared.NdfSettingsError as exc:
        return result.stopped(tool, "invalid", f"--required を省いたが設定を読めない（{exc}）。--required で必須のチェックを渡す")
    project = found[1] if found is not None else None
    required = means.decide(project).required if isinstance(project, dict) else ()
    if not required:
        file = PROJECT_FILE
        return result.stopped(tool, "invalid", f"--required を省いたが {file} に {section}.{key} が無い。--required で渡す")
    args.required = list(required)
    return None


def attach_no_checks(
    watch: Watch, hub: GitHub, pull: Pull, args: argparse.Namespace, decided: Optional[Callable[[Reading], bool]] = None
) -> NoChecks:
    """`watch` に、待ちの始めに読んだ PR `pull` から始める見張りを差し込んで返す（`decided` があれば見張りより先に見る）。"""
    seconds = float(args.no_checks) if args.no_checks is not None else no_checks_limit(Path.cwd())
    stall = NoChecks(hub, pull, seconds, watch.clock)
    stop_when_unlisted(watch, stall, decided)
    return stall


def known_cause(classifier: Classifier, reading: Reading) -> bool:
    """読み直さずに停止理由を決めてよいか（`ndf ci watch` の `Watch.decided`）。テストのチェックの落ちを引き継いだか、マージの
    段階から引き継いだ落ち（lint を含む）があってチェックの一覧が空なら、読み直しても理由は変わらないので真。"""
    if classifier.cause(reading) == "test_failed":
        return True
    return classifier.from_merge() is not None and not reading.listed and not reading.running


def pr_stopped(pull: Pull, kind: str, detail: str, metrics: Optional[dict[str, Any]] = None) -> dict:
    """PR で止まる `ndf ci` の結果。`instance` に PR の HEAD、`items` に PR を載せる（`ci_cli` と共有する）。"""
    extra = {"metrics": metrics} if metrics is not None else {}
    return result.stopped(TOOL, kind, detail, instance=pull.head_sha, items=pr_items(pull.number), **extra)


def _closed_unmerged(pull: Pull) -> Optional[str]:
    """マージされないまま閉じた PR なら、その文。"""
    return f"#{pull.number} はマージされないまま閉じている" if pull.state != "open" and not pull.merged else None


def no_checks_watch_result(stall: NoChecks, elapsed: float, metrics: dict[str, Any], changed: Callable[[Pull], Optional[dict]]) -> dict:
    """`ndf ci watch` の結果。読み直した PR を `changed`（`ci_cli._target_changed`）で照らす。待つ間に HEAD かマージ先が
    変わった PR を、固定した古い HEAD の一覧と組み合わせて衝突と返さない。マージされずに閉じた PR は `precondition`。"""
    pull = stall.pull
    held = changed(pull)
    if held is not None:
        return {**held, "metrics": metrics}
    closed = _closed_unmerged(pull)
    if closed is not None:
        return pr_stopped(pull, "precondition", closed, metrics)
    assert stall.kind not in (None, MOVED), "follow_reader の retarget は照らして止まる PR でだけ止める"
    return pr_stopped(pull, stall.kind, stall.detail(elapsed), metrics)


class _Holder(Protocol):
    pull: Pull


def follow_reader(stall: NoChecks, reader: _Holder, changed: Callable[[Pull], Optional[dict]], pinned: bool) -> None:
    """`ndf ci watch` の見張り `stall` を、チェックを読む側 `reader`（`ci_cli.HeadReader`）に結び付ける。

    - `follow`: 読む側が PR を読み直して新しい HEAD に追いついたら、見張りの対象もその PR にする
    - `retarget`: 見張りが読み直した PR が `changed`（`ci_cli._target_changed`）に当たるか、マージされずに閉じていれば止める
      （`no_checks_watch_result` が照らして結果を組む）。当たらなければ、HEAD を固定しない起動（`pinned` が偽）は読む側も
      その PR へ移し、待ちを続ける"""

    def retarget(pull: Pull) -> bool:
        if changed(pull) is not None or _closed_unmerged(pull) is not None:
            return True
        if not pinned:
            reader.pull = pull
        return False

    stall.follow = lambda: reader.pull
    stall.retarget = retarget


def no_checks_merge_result(stall: NoChecks, elapsed: float, metrics: dict[str, Any], pull: Pull, moved: Callable[[str, str], dict]) -> dict:
    """`ndf ci merge --required` の結果。読み直した PR の HEAD かマージ先が、確かめた PR `pull` から動いていれば `moved`
    （`ci_cli._moved`）の結果。マージされずに閉じた PR は `refused`。"""
    now = stall.pull
    if now.head_sha != pull.head_sha or now.base_ref != pull.base_ref:
        detail = f"#{pull.number} の HEAD かマージ先が、チェックを待つ間に {pull.head_sha[:12]}（{pull.base_ref}）から動いた"
        return {**moved(detail, now.head_sha), "metrics": metrics}
    closed = _closed_unmerged(now)
    if closed is not None:
        return pr_stopped(now, "refused", closed, metrics)
    assert stall.kind is not None
    return pr_stopped(now, stall.kind, stall.detail(elapsed), metrics)
