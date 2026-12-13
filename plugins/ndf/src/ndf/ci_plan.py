"""`ndf ci merge` のマージの送り方と、提示に結び付いたマージ（#4795）の照らし合わせ（`ci_cli` から分けた）。

- `add_bound_arguments`: `ndf ci merge` の提示に結び付いたマージと merge queue の引数
- `bound_check`: `--approved-config`・`--presentation`・`--approval` を今のマージ先の設定と有効な最新の承認に照らす
- `expire_entry`: 承認か設定が失効した投入済みの PR の項目を、結び付けを確かめて外す（失効を見つける 3 つの経路が共有する。#5099）
- `method_check`: 本番のブランチ宛ての PR で、マージ先の設定の `merge.method` を GitHub の規則と照らし、送り方（`Plan`）を決める
- `plain_merge`: 承認に結び付いた通常のマージ（`direct` と保護のある `strict`。#4990）。送信の記録を書いてから保護を確かめて送り、
  マージの後の突き合わせと記録（`ci_plain_settle`）へ渡す
- `strict_fast_forward`: 規則の無い `strict` の早送り
- `attach_no_checks`: `ndf ci watch` と `ndf ci merge --required` の待ちに、チェックの一覧が空の PR の見張り（`NoChecks`）を差し込む
  （上限は `--no-checks`（`add_no_checks_argument`）、作業場所の設定、上限の設定の順に決める。#5230）。見張りが止めたときの結果は
  `no_checks_watch_result`（読み直した PR を待つ対象と照らす）と `no_checks_merge_result`（確かめた HEAD とマージ先から動いていれば
  承認した対象との突き合わせを先に返す）が組む
- `known_cause`: `ndf ci watch` の待ちで、読み直さずに停止理由を決めてよいか（一覧が空でも、マージの段階から引き継いだ落ちを先に返す）
- `pr_stopped`: PR で止まる `ndf ci` の結果（`ci_cli` と共有する）
"""

from __future__ import annotations

import argparse
import json
from collections.abc import Callable, Collection, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional, Protocol

from ndf import ci_plain_settle, ci_queue, ci_queue_expiry, ci_queue_merged
from ndf.adapters import github as github_mod
from ndf.adapters import github_guard, github_merge, github_queue, github_rules
from ndf.adapters.ci import MOVED, NO_CHECKS, NO_CHECKS_KEY, Classifier, NoChecks, Reading, Watch, no_checks_limit, stop_when_unlisted
from ndf.adapters.github import GitHub, MergeOutcome, Pull
from ndf.adapters.github_rules import MethodFacts, method_facts_of
from ndf.adapters.publish import Publisher
from ndf.contracts import result
from ndf.core import branch_strategy, merge_approval, merge_method, release_config
from ndf.core.production_merge import Verdict
from ndf.domains.release import land, merge_rejudge, route_decide
from ndf.testing import declared, means


class Rejudging(Protocol):
    """マージの直前に読み直した設定で照らし直す関数（`merge_rejudge.Rejudge`）。`held.bound` は提示に結び付いたマージの照らす値。"""

    held: Any

    def __call__(
        self, now: github_merge.FileAt, extra: Sequence[Optional[str]] = (), unread: Collection[int] = ()
    ) -> Optional[MergeOutcome]: ...

    def before_verify(self, room: Optional[int] = None) -> tuple[str, ...]: ...


def add_bound_arguments(m: argparse.ArgumentParser) -> None:
    """サブコマンド `merge` の、提示に結び付いたマージ（#4795）と merge queue の引数。"""
    m.add_argument(
        "--approved-config",
        help="提示が固定したマージ先の設定のバージョン（blob の oid）。今の設定と違えば、承認が要るかによらず approval_stale で止まる（#4795）",
    )
    m.add_argument("--presentation", type=int, help="提示のコメントの ID（--approval と組で渡す。release-steps present・answer が返す）")
    m.add_argument(
        "--approval",
        type=int,
        help="承認した回答の SSOT のコメントの ID。今の有効な最新の承認でなければ approval_stale で止まる（--approved-config も渡す）",
    )
    m.add_argument(
        "--requeue",
        action="store_true",
        help="キューの待ちの期限の後に入れ直す（再投入の回数の上限と稼働状況の回復は、付けなくても同じく確かめる）",
    )
    m.add_argument(
        ci_queue.QUEUED_AT,
        help="失効した PR を外せなかった結果の next が渡す、外そうとしたキューの項目の追加時刻。今の項目の追加時刻が違えば外さずに状態を返す",
    )


# `metrics.gate` の値（`ndf ci merge` の承認待ち・先送りと `ndf ci ask` が共有する）
GATE_NAME = "production-merge"


def stale(
    target: merge_approval.MergeTarget, detail: str, verdict: Optional[Verdict] = None, kind: str = merge_approval.STALE_KIND
) -> dict:
    """承認の取り直しで止まる結果（`kind` を渡すと、外せなかったときの `transient` など別の種類）。再試行のコマンドは工程の実行側が組む
    （状態機械の ID と工程を知らないため）。"""
    metrics: dict[str, Any] = {"gate": GATE_NAME}
    if verdict is not None:
        metrics["verdict"] = verdict.value
    return result.stopped(ci_queue.TOOL, kind, detail, instance=target.head, items=ci_queue.pr_items(target.number), metrics=metrics)


Expiry = ci_queue.Expiry


def expire_entry(
    hub: GitHub,
    pull: Pull,
    approval: int,
    why: str,
    held: ci_queue.Held = ci_queue.Held(),
    seen: Optional[Sequence[github_mod.Authored]] = None,
) -> Expiry:
    """承認が失効した PR の項目を、結び付けを確かめて外し、外した結果を返す（失効を見つける 3 つの経路が共有する）。

    PR がキューに無ければ外さず `not_queued`。今の項目が今の有効な別の承認に結び付いていれば（新しい承認で投入された項目）外さず
    `superseded`。結び付けの記録が無い項目は、投入元を確かめられないので外さず `origin_unknown`（`held.unbound_ok` なら外す）。`held.entry_at`（監視を始めた項目の追加時刻）があれば、今の項目の追加時刻が同じときだけ外し、違えば `entry_changed`。
    `held.oid` は今のマージ先の設定のバージョン。`stale` は、承認の取り直しへ進んでよい結果（外せた・キューに無い・別の承認の項目）の
    ときだけ真。`seen` は呼び手が読み済みのコメントの一覧（あれば読み直さない。無く、読み直せなければ外さずに `failed`）。
    今の項目の追加時刻が分からなければ、どの経路でも外す要求を送らずに `failed`（`ci_queue.dequeue_matched`）。"""
    return ci_queue.expiry_of(ci_queue.release_hold(hub, pull, approval, held, why, seen), held.entry_at)


def _swapped(args: argparse.Namespace, state: release_config.PullState, want: Optional[str] = None) -> Optional[Expiry]:
    """打ち直し（`--queued-at` に前の実行が外そうとした項目の追加時刻）で、今の項目がその時刻と違えば、外さずに返す `entry_changed`。
    差し替わった項目は、前の実行が失効を確かめた項目でないので、読み取りだけで状態を返す。キューにあるのに今の項目の追加時刻を読めなければ、
    差し替わったと確かめられないので、外さずに `failed`（`--queued-at` を保った打ち直しを案内する）。違わない・受けていなければ None。
    `want` を渡せば `--queued-at` の代わりにその追加時刻と比べる（停止を決めた照会で読んだ項目。#5099）。"""
    want = want if want is not None else getattr(args, "queued_at", None)
    if want is None or state.enqueued_at == want:
        return None
    if state.enqueued_at is None:
        return ci_queue.expiry_of(github_merge.DEQUEUE_FAILED, want)
    return ci_queue.expiry_of(github_merge.ENTRY_CHANGED, want)


def expire_queued(
    args: argparse.Namespace, hub: GitHub, pull: Pull, why: str, pair: Optional[release_config.ConfigPair] = None
) -> Optional[Expiry]:
    """読んだ PR がマージキューに入っていれば、結び付けを確かめて外す（止まると返した後に、GitHub のキューがマージしないようにする）。

    最初に読んだ PR `pull` も、呼び手が読み済みの設定の組 `pair` の PR の状態も、キューに無ければ None（`pull` の後に入った PR も外す）。
    読み直した状態でマージ済みなら `merged`、キューを出ていれば `not_queued` を返す。今の項目の追加時刻と設定のバージョンを読めれば渡す。承認に結び付かない旧来の経路（`--approval` が無い）は、
    結び付けを書かずにキューへ入れるので、結び付けの無い項目も外す（承認の無い PR を本番へマージさせない）。どちらの経路も、今の項目を
    読み直せなければ項目を特定できないので外さない（`failed`。`--queued-at` があれば引き継いで打ち直しを案内し、無ければ案内しない）。`--queued-at` の項目から差し替わっていれば外さない。"""
    if not (pull.queued or (pair is not None and pair.pull.in_queue)):
        return None
    return expire_now(args, hub, pull, why)


def releaser(args: argparse.Namespace, hub: GitHub, pull: Pull, route: str, kept: list[Expiry]) -> Optional[Callable[[Optional[str]], Any]]:
    """送る直前の確かめで止まったときに PR がキューにあれば呼ぶ関数（`MergeExpect.release`）。NDF だけで照らす経路だけが返す。

    関数は停止を決めた照会で読んだ項目の追加時刻を受け、その項目だけを、承認と追加時刻を確かめて外す（`expire_now`。PR の ID だけで外さない。
    別の実行が別の有効な承認で入れた項目や、読み直すまでに入れ直された項目を外さない）。追加時刻が分からなければ外さずに `failed`。
    外した結果を `kept` の末尾へ足す（呼び手が止め方を決める）。キューの検査の経路は None（これまでどおり PR の ID で外す）。"""
    if route != merge_method.SELF:
        return None

    def release(entry_at: Optional[str]) -> Expiry:
        found = (
            expire_now(args, hub, pull, "キューへ入れる直前に承認か設定が有効でなくなった", entry_at)
            if entry_at is not None
            else ci_queue.expiry_of(github_merge.DEQUEUE_FAILED)
        )
        kept.append(found)
        return found

    return release


def expire_now(args: argparse.Namespace, hub: GitHub, pull: Pull, why: str, entry_at: Optional[str] = None) -> Expiry:
    """PR の今の状態を読み直し、キューにあれば項目を結び付けで確かめて外す（`expire_queued` の読み直し以降。送る直前の確かめで止まった
    NDF だけで照らす経路も使う。#5099）。`entry_at` を渡せば、今の項目がその追加時刻と違うとき外さずに `entry_changed`。"""
    legacy = args.approval is None
    want = entry_at if entry_at is not None else getattr(args, "queued_at", None)
    try:
        now = release_config.read_pair_of(hub, pull)
    except (release_config.PairMoved, github_mod.GitHubError):  # 読めなければ項目を特定できないので外す要求を送らない
        return ci_queue.expiry_of(github_merge.DEQUEUE_FAILED, want)
    # 最初に読んだ後にマージされた・キューを出たなら、今の状態で返す（追加時刻を読めなかった `failed` と分ける）
    settled = ci_queue.settled_result(now.pull)
    if settled == github_merge.DEQUEUE_MERGED:  # 読んだマージの時刻とコミットを突き合わせへ渡す（読み直さない）
        return ci_queue.expiry_of(settled, want)._replace(merged_at=now.pull.merged_at, merge_sha=now.pull.merge_sha)
    if settled is not None:
        return ci_queue.expiry_of(settled, want)
    swapped = _swapped(args, now.pull, entry_at)
    if swapped is not None:
        return swapped
    held = ci_queue.Held(now.pull.enqueued_at, now.base.oid, legacy)
    return expire_entry(hub, pull, args.approval if args.approval is not None else 0, why, held)


def queued_retry(
    args: argparse.Namespace, hub: GitHub, pull: Pull, target: merge_approval.MergeTarget, pair: release_config.ConfigPair
) -> Optional[dict]:
    """`--queued-at` 付きの呼び出し（外せなかった失効の打ち直し）で、今回は失効を見つけなかったときの結果。`--queued-at` が無ければ None。

    打ち直しは、前の実行が外そうとした項目の状態を確かめ、必要なら外すだけで終える（キューへの新しい投入やマージへ進まない）。
    同じ項目がキューに残っていれば外し、外せたかで止め方を分ける（1 回目で外せたときと同じ `approval_stale`。外せなければ同じ打ち直し）。
    マージ済み・キューの外・差し替わった項目は、外さずにその状態で返す。"""
    want = getattr(args, "queued_at", None)
    if want is None:
        return None
    settled = ci_queue.settled_result(pair.pull)
    found = ci_queue.expiry_of(settled, want) if settled is not None else _swapped(args, pair.pull)
    if found is None:
        held = ci_queue.Held(want, pair.base.oid, args.approval is None)
        found = expire_entry(hub, pull, args.approval if args.approval is not None else 0, "失効した項目を外す操作の打ち直し", held)
    detail = (
        f"#{pull.number} は、前の実行が失効を見つけて外そうとしたキューの項目（追加時刻 {want}）を外す操作の打ち直しなので、"
        f"キューへ入れず、マージもしない（{ci_queue.REMAKE}）"
    )
    return stopped_by_expiry(args, stale(target, detail), found)


def unconfirmed_expiry(
    args: argparse.Namespace, target: merge_approval.MergeTarget, detail: str, found: Optional[Expiry]
) -> Optional[dict]:
    """失効で外そうとした PR を外せたと確かめられなければ（`found.stale` が偽）、`--production-gate` によらず `transient` で止まる結果
    （PR がキューに残り得ることと打ち直しの手順）。外せた・キューに無い・外す必要が無ければ None（呼び手の止め方のまま）。"""
    if found is None or found.stale:
        return None
    return stopped_by_expiry(args, stale(target, detail), found)


def _retry_of(args: argparse.Namespace, found: Expiry) -> dict:
    """外せていない結果（打ち直すと外す操作をやり直す）の `next`: 同じ `ndf ci merge` の引数に、外そうとした項目の追加時刻（`--queued-at`）を
    引き継ぐ。外せた・外す前にマージされた（マージ結果の確認が先）・項目が入れ替わった・引数が無ければ空。"""
    argv = getattr(args, "argv", None)
    return {} if not found.retry or not argv else {"next": result.command(ci_queue.TOOL, *ci_queue.retry_argv(argv, found.entry_at))}


def stopped_by_expiry(args: argparse.Namespace, stopped: dict, found: Optional[Expiry]) -> dict:
    """承認の取り直しで止まる結果 `stopped` を、外した結果 `found` で止め方を分けた結果にする（外せたときだけ `approval_stale`）。"""
    if found is None or stopped["cause"]["kind"] != merge_approval.STALE_KIND:
        return stopped
    kind, detail = ci_queue.expiry_stop(stopped["cause"]["detail"], found)
    again = result.stopped(
        ci_queue.TOOL,
        kind,
        detail,
        instance=stopped["cause"]["instance"],
        items=stopped["items"],
        metrics=stopped["metrics"],
        **_retry_of(args, found),
    )
    return {**again, "outputs": {"dequeue": found.dequeue}}


def bound_of(args: argparse.Namespace, pull: Pull, pair: release_config.ConfigPair) -> Optional[merge_approval.BoundNow]:
    """`--presentation`・`--approval` を受けたら、照らす今の値。受けなければ None。"""
    if args.approval is None:
        return None
    merger = route_decide.Merger.NDF_CI_MERGE.value
    return merge_approval.BoundNow(args.presentation, args.approval, pull.head_sha, pull.base_ref, pair.base.oid, merger)


# 回答が今も有効かの照らし合わせ（送信の直前の判定し直しと共有する規則なので、ドメインの `merge_rejudge` が持つ）
bound_void_detail = merge_rejudge.bound_void_detail


def bound_check(
    args: argparse.Namespace,
    hub: GitHub,
    pull: Pull,
    target: merge_approval.MergeTarget,
    pair: release_config.ConfigPair,
    seen: Optional[list[github_mod.Authored]],
) -> Optional[dict]:
    """提示に結び付いたマージ（#4795）の照らし合わせ。`--approved-config` が今のマージ先の設定のバージョンと違うか、`--approval` が今の有効な最新の
    承認でなければ、承認が要るかによらず `approval_stale` で止まる結果。止まる前に、PR がマージキューにあれば外す
    （止まると返した後に、失効した承認でキューがマージしない）。通れば None。"""
    detail: Optional[str] = None
    if args.approved_config is not None and pair.base.oid != args.approved_config:
        detail = f"#{pull.number} のマージ先の設定のバージョン {ci_queue.config_version(pair.base.oid)} が、承認したバージョン {args.approved_config[:12]} と違う（{ci_queue.REMAKE}）"
    bound = bound_of(args, pull, pair)
    if detail is None and bound is not None:
        detail = bound_void_detail(hub, pull, bound, seen if seen is not None else [])
    if detail is None:
        return None
    if not (pull.queued or pair.pull.in_queue):
        return stale(target, detail)
    mine = args.approval if args.approval is not None else 0
    # 照らした時点でマージ済み・キューの外・打ち直しの項目から差し替わっていれば、外す要求を送らずにその状態で止まる
    settled = ci_queue.settled_result(pair.pull)
    held = ci_queue.expiry_of(settled) if settled is not None else _swapped(args, pair.pull)
    if held is None:
        held = expire_entry(hub, pull, mine, "古いマージのコマンド", ci_queue.Held(pair.pull.enqueued_at, pair.base.oid), seen)
    kind, text = ci_queue.expiry_stop(detail, held)
    return {**stale(target, text, kind=kind), **_retry_of(args, held), "outputs": {"dequeue": held.dequeue}}


class Plan(NamedTuple):
    """`method_check` が決めたマージの送り方。`tip` があれば規則の無い `strict` の早送りで、`branch` をそこから進める。"""

    tip: Optional[str] = None
    branch: str = ""
    commit: str = ""
    # 真なら提示に結び付いたマージを merge queue で入れ、キューを出るまで待つ（`ci_queue.merge_bound`。#4795）
    queue: bool = False
    # キューの承認と設定を照らす経路（`merge_method.CHECKED`・`SELF`。#5099）
    route: str = merge_method.CHECKED
    # 真なら承認に結び付いた通常のマージ（`plain_merge`。#4990）。`commit` は送る方式、`method` は設定の `merge.method`、
    # `base_tip` は `strict` で最新を含むと確かめたマージ先の先頭
    bound: bool = False
    method: str = ""
    base_tip: str = ""


def _strategy_of(text: Optional[str]) -> Optional[branch_strategy.Strategy]:
    """マージ先の設定の本文から読んだブランチ戦略。読めない・検査を通らなければ None。"""
    try:
        return branch_strategy.of_project(json.loads(text)) if text is not None else None
    except (ValueError, TypeError, branch_strategy.StrategyError):  # noqa: NDF401 ファイル: 読めない設定は呼び手が扱う
        return None


def method_check(args: argparse.Namespace, hub: GitHub, pull: Pull, pair: release_config.ConfigPair) -> tuple[Plan, Optional[dict]]:
    """本番のブランチ宛ての PR で、マージ先の設定の `merge.method` を GitHub の規則と照らす（#4795 の条件 5）。

    食い違えば、マージの要求を送らずに `refused` で止まる結果。承認の値（`--presentation`・`--approval`・`--approved-config`）が
    そろった `direct` と規則のある `strict` は、承認に結び付いた通常のマージ（`Plan.bound`。#4990）にする。`--approved-config` だけの
    それらは、承認に結び付けられないので止める。設定を読めないときは、`--approved-config` を受けたら止め、受けなければ確かめずに
    これまでどおり進む。本番宛てでなければ確かめない。"""
    strategy = _strategy_of(pair.base.text)
    bound = args.approved_config is not None
    if strategy is None:
        if bound:
            return Plan(), _refused(pull, f"マージ先 {pull.base_ref} の設定を読めず、merge.method を確かめられない")
        return Plan(), None
    if pull.base_ref != strategy.production:
        return Plan(), None
    method, commit = strategy.merge_method, strategy.merge_commit
    if bound and method in (merge_method.QUEUE, merge_method.DIRECT) and _lacks_approval(args):
        return Plan(), _refused(pull, _NEEDS_APPROVAL)  # 規則の内容によらず断るので、規則を読む前に止める
    if bound and method == merge_method.QUEUE:
        return _queue_plan(args, hub, pull, pair, commit)
    facts = hub.method_rules(pull.base_ref, pair.strict_protected, pair.protected)
    if facts is None:
        return Plan(), _refused(pull, _rules_unreadable(pull))
    contains, tip = hub.compare_tip(pull.base_ref, pull.head_sha) if method == merge_method.STRICT else (None, "")
    why = merge_method.rule_refusal(method, commit, facts, contains)
    if why is not None:
        return Plan(), _refused(pull, why)
    if method == merge_method.STRICT and not facts.present:
        return _fast_forward_plan(args, pull, commit, tip)
    if bound and method in (merge_method.DIRECT, merge_method.STRICT):
        return _plain_plan(args, pull, Plan(branch=pull.base_ref, commit=commit, bound=True, method=method, base_tip=tip), facts)
    return Plan(), None


# 承認に結び付けられない呼び出し（`--approved-config` だけ）の停止理由
_NEEDS_APPROVAL = "承認に結び付けるには --presentation と --approval も必要（--approved-config だけではマージしない）"


def _rules_unreadable(pull: Pull) -> str:
    """マージ先の規則を読めないときの停止理由。"""
    return f"マージ先 {pull.base_ref} の規則を読めない（merge.method を確かめずにマージしない）"


def _lacks_approval(args: argparse.Namespace) -> bool:
    """承認に結び付けるための `--presentation` か `--approval` が無い。"""
    return args.presentation is None or args.approval is None


def _plain_plan(args: argparse.Namespace, pull: Pull, plan: Plan, facts: MethodFacts) -> tuple[Plan, Optional[dict]]:
    """承認に結び付いた通常のマージの送り方 `plan`。承認の値が足りない・`direct` なのに規則が最新化を求める・`--require-method` の
    方式が設定の `merge.commit` と違うなら、記録を書く前に `refused`。"""
    if _lacks_approval(args):
        return Plan(), _refused(pull, _NEEDS_APPROVAL)
    if plan.method == merge_method.DIRECT and facts.up_to_date:
        return Plan(), _refused(pull, f"merge.method が direct で、{github_guard.STRICT_GUIDE}")
    if args.require_method and args.method != plan.commit:
        return Plan(), _refused(pull, f"指定した方式 {args.method} ではマージしない。設定の方式は {plan.commit}")
    return plan, None


def _fast_forward_plan(args: argparse.Namespace, pull: Pull, commit: str, tip: str) -> tuple[Plan, Optional[dict]]:
    """規則の無い `strict` の早送り。`--require-method` の `--method` が設定の `merge.commit` と違えば `refused`（#5133）。
    `--require-method` の無い `--method`（`ndf route` が許された方式の先頭から補った値など）は、設定の `merge.commit` で進める。"""
    if args.require_method and args.method != commit:
        return Plan(), _refused(pull, f"指定した方式 {args.method} では早送りできない。設定の方式は {commit}")
    return Plan(tip, pull.base_ref, commit), None


def _queue_plan(
    args: argparse.Namespace, hub: GitHub, pull: Pull, pair: release_config.ConfigPair, commit: str
) -> tuple[Plan, Optional[dict]]:
    """`--approved-config` を受けた `merge-queue` のマージ: 規則の一覧を 1 回読み、進め方を確かめて、承認と設定を照らす経路を選ぶ。

    キューの検査が照らせる構成（`merge_method.CHECKED`）でなければ、キューへ入れずに止めず、NDF だけで照らす経路（`SELF`）で入れる（#5099）。

    `--presentation` か `--approval` が無い呼び出しは、呼び出し元の `method_check` が規則を読む前に止める（#5099）。"""
    try:
        rules = hub.branch_rules(pull.base_ref)
    except github_mod.GitHubError:  # 読めない規則ではキューへ入れずに止める
        return Plan(), _refused(pull, _rules_unreadable(pull))
    facts = method_facts_of(rules, pair.strict_protected, pair.protected)
    flow = merge_method.queue_workflow(rules)
    text = github_queue.rule_workflow_text(hub, flow.repository_id, flow.path, flow.sha) if flow is not None else None
    why = merge_method.rule_refusal(merge_method.QUEUE, commit, facts, None) or _queue_method_mismatch(args, pull, facts)
    if why is not None:
        return Plan(), _refused(pull, why)
    return Plan(queue=True, route=merge_method.queue_route(rules, github_queue.actions_app_id(hub), text)), None


def _queue_method_mismatch(args: argparse.Namespace, pull: Pull, facts: MethodFacts) -> Optional[str]:
    """`--require-method` の方式が、規則から読んだ merge queue の方式と違う（読めないときも）ときの停止理由（`github_merge.queue_method_mismatch`）。

    キューへの追加の前（`GitHub.merge` の `require_method`）だけでなく、PR が既にキューにあって追加を送らない再開でも止めるため、
    送り方を決める時点でも照らす。止めるときは、既存の項目と承認の結び付けに手を加えない。"""
    if not args.require_method:
        return None
    return github_merge.queue_method_mismatch(pull, args.method, facts.queue_method)


def plain_merge(args: argparse.Namespace, hub: GitHub, got: Any, rejudge: merge_rejudge.Rejudge, expect_head: str, plan: Plan) -> dict:
    """承認に結び付いた通常のマージ（#4990）: 送信の記録 → 送る直前の保護と承認の確かめ → マージの要求 → 突き合わせと記録。

    `got` は `ndf ci merge` が読んだ PR・承認の対象・設定の組と、承認の検査が読んだコメントの一覧（`ci_cli._Reading`）。記録を
    書き手で照らせないと、もう一度実行したときに読めないので、実行アカウントを読めなければ送らない。方式は設定の `merge.commit` に固定する。"""
    pull = got.pull
    bound = rejudge.held.bound
    assert bound is not None  # `method_check` が `Plan.bound` を返すのは承認の値がそろったときだけ
    try:
        viewer = hub.viewer()
    except github_mod.GitHubError as exc:
        return pr_stopped(pull, "unknown", f"実行アカウントを読めないので送らない（{exc}）", {})
    if viewer.account_id <= 0:
        return pr_stopped(pull, "unknown", "実行アカウントの ID を読めないので送らない（記録の書き手を照らせない）", {})
    binding = ci_queue_merged.PlainBinding(
        args.approval, args.presentation, args.approved_config, plan.commit, pull.base_ref, pull.head_sha
    )
    sent: list[int] = []
    publisher = Publisher(hub)  # 送信の記録と突き合わせの記録で、書き先の公開範囲の照会を共有する
    record = ci_plain_settle.send_record(publisher, pull.number, viewer, binding, got.seen if got.seen is not None else [], sent)
    strict = plan.method == merge_method.STRICT
    guard = github_guard.Guard(plan.commit, strict, plan.base_tip)
    expect = got.expect(rejudge, always=True)._replace(guard=guard, record_send=record)
    outcome = hub.merge(pull.number, expect_head=expect_head, method=plan.commit, require_method=True, expect=expect)
    if not outcome.merged:
        return got.merged(args, outcome, rejudge)
    run = ci_plain_settle.Run(hub, pull, bound, viewer, binding, strict, publisher, outcome.merge_sha)
    if outcome.already:
        return ci_plain_settle.found_merged(run, outcome.already)
    found = ci_plain_settle.after_send(run, sent[-1] if sent else None)
    by = {"approved_by": rejudge.approved_by} if rejudge.approved_by is not None else {}
    return {**found, "metrics": {**found["metrics"], "verdict": rejudge.verdict.value, **by}}


def _never_sent(_before: Any) -> MergeOutcome:
    raise AssertionError("マージ済みの PR の突き合わせは、キューへの追加を送らない")


def _never_finished(_outcome: MergeOutcome) -> dict:
    raise AssertionError("マージ済みの PR の突き合わせは、マージの結果を組み直さない")


def reconcile_merged(args: argparse.Namespace, hub: GitHub, pull: Pull) -> Optional[dict]:
    """マージ済みの PR（中断の後に `ndf ci merge --pr` を打ち直した）を、投入時の追加の記録か通常のマージの記録で突き合わせた結果。

    `--presentation`・`--approval`・`--approved-config` を受け、同じ書き手の追加の記録のうち経路が `self` のものがあるときは、キューの経路で
    返す。無ければ通常のマージの記録を探し（`_plain_reconciled`。#4990）、どちらでもなければ None（呼び手がこれまでの `ok` を返す。キューの
    検査が照らせる構成で入れた・NDF が入れていない PR は突き合わせない）。キューの経路の突き合わせは、
    現在の設定でなく記録した方式と承認時の設定を使うので、マージの後に `merge.method` が変わってもチェックが導入されても結果は同じになる。
    経路を決めたコメントの一覧とマージのコミット（`pull.merge_sha`）を突き合わせへ渡し、読み直さない。マージの時刻を読めなくても設定は
    照らし、時刻が要る承認の判定だけ `unknown` になり得る。記録を読めなければ、突き合わせできなかったことを載せた `ok` を返す。"""
    if args.presentation is None or args.approval is None or args.approved_config is None:
        return None
    merger = route_decide.Merger.NDF_CI_MERGE.value
    bound = merge_approval.BoundNow(args.presentation, args.approval, pull.head_sha, pull.base_ref, args.approved_config, merger)
    try:
        viewer = hub.viewer()
        if viewer.account_id <= 0:  # 書き手を照らせないと記録を 1 件も数えず、記録が無い場合と区別できない
            return _unreconciled(pull)
        w = ci_queue.Waiting(hub, pull, bound, viewer, 0.0, _never_sent, _never_finished, route=merge_method.SELF, expire=expire_entry)
        seen, records = ci_queue.queue_records(w)
    except github_mod.GitHubError:  # 実行アカウントか記録を読めなければ経路を決められない。突き合わせできなかったことを載せて返す
        return _unreconciled(pull)
    if ci_queue.recorded_method(records, bound.approval) is None:
        return _plain_reconciled(args, w, seen)
    try:
        merged_at = release_config.read_pair_of(hub, pull).pull.merged_at
    except (release_config.PairMoved, github_mod.GitHubError):  # 時刻を読めなくても、設定はマージのコミットから照らす
        merged_at = None
    detail = f"#{pull.number} は既にマージ済み。マージ時の設定と承認を突き合わせた"
    return ci_queue.merged_result(w, merged_at, detail, "already", ci_queue_merged.Known(pull.merge_sha, seen))


def _plain_reconciled(args: argparse.Namespace, w: ci_queue.Waiting, seen: Sequence[github_mod.Authored]) -> Optional[dict]:
    """キューの追加の記録が無いマージ済みの PR を、通常のマージの記録で突き合わせる（`ci_plain_settle.plain_reconcile`。#4990）。

    承認側の値は引数と記録から取る。PR の今の値を使うと、承認していないブランチへ入った PR の違いが出ない。`--approved-head` は初回と
    同じく短い SHA も受け、`--approved-head`・`--approved-base` を省いた初回（記録には PR の値を保存した）をもう一度実行したときも、記録に
    保存した完全な値で照らす（記録を選んだ後に補う。`ci_plain_settle.plain_reconcile`）。記録の編集の情報を読めなければ、経路を決められないので `_unreconciled`。"""
    try:
        records = ci_plain_settle.records_in(w.hub, seen, w.viewer)
    except github_mod.GitHubError:
        return _unreconciled(w.pull)
    base = args.approved_base if args.approved_base is not None else ""
    head = args.approved_head if args.approved_head is not None else ""
    binding = ci_queue_merged.PlainBinding(args.approval, args.presentation, args.approved_config, "", base, head)

    def approved() -> Optional[branch_strategy.Strategy]:
        try:
            return _strategy_of(github_rules.blob_text_by_oid(w.hub, args.approved_config))
        except github_mod.GitHubError:  # noqa: NDF401 ネットワーク: 読めなければ呼び手が監査を未確定にする
            return None

    held = w._replace(bound=w.bound._replace(head=binding.head, base=binding.base))
    return ci_plain_settle.plain_reconcile(held, records, binding, seen, w.pull.merge_sha, approved)


def _unreconciled(pull: Pull) -> dict:
    """マージ済みの PR の、実行アカウントか投入の記録を読めず突き合わせできなかった `ok`（設定と承認のどちらも `unknown`）。"""
    warn = {"config_drift": ci_queue_merged.UNKNOWN, "approval_revoked": ci_queue_merged.UNKNOWN}
    detail = f"#{pull.number} は既にマージ済み（投入の記録を読めず、マージ時の設定と承認を突き合わせられなかった）"
    items = ci_queue.pr_items(pull.number, pull.merge_sha)
    return result.result(ci_queue.TOOL, result.OK, detail, items=items, metrics={"merge": "already"}, outputs=warn)


def _refused(pull: Pull, detail: str) -> dict:
    return result.stopped(
        ci_queue.TOOL, "refused", f"#{pull.number}: {detail}", instance=pull.head_sha, items=ci_queue.pr_items(pull.number)
    )


def strict_fast_forward(
    hub: GitHub,
    pull: Pull,
    pair: release_config.ConfigPair,
    plan: Plan,
    rejudge: Rejudging,
    expect_head: Optional[str],
) -> MergeOutcome:
    """規則の無い `strict` の早送り。`GitHub.merge` を通らないので、先に同じ `github_merge.preflight` で、マージ済み・作業場所か
    承認の HEAD `expect_head` と PR の HEAD の食い違い・決めていない残リスクの行を断る。直前に設定と PR を読み直し（`read_pair`。
    PR が動いていれば `TARGET_MOVED`）、設定が変わったか提示に結び付いたマージなら `rejudge` で照らしてから、照らし合わせた HEAD
    `plan.tip` から本番のブランチが動いていないときだけ進める（`merge_method.fast_forward`）。"""
    tip = plan.tip
    assert tip is not None  # 呼び手は早送りの送り方（`tip` がある `Plan`）だけを渡す
    early = github_merge.preflight(pull, pull.number, expect_head)
    if early is not None:
        return early
    # 承認を省く送信は、確かめの前に読む履歴の差分の本文を同じ照会に並べる（#5133）。並べるのは同じ要求に収まる件数まで
    extra = rejudge.before_verify(release_config.pair_room()) if rejudge.held.outside else ()
    try:
        # 最終確認なので、今の設定の取得の誤り（`NOT_FOUND` を含む）を見落とさない
        again = release_config.read_pair_of(hub, pull, extra, every_error=True)
    except release_config.PairMoved as exc:
        return MergeOutcome(False, github_merge.TARGET_MOVED, str(exc), pull.head_sha)
    if again.base.oid != pair.base.oid or rejudge.held.always_rejudge:
        stop = rejudge(again.base, again.versions)
        if stop is not None:
            return stop
    return merge_method.fast_forward(hub, plan.branch, tip, pull, plan.commit, land.fast_forward_message(pull, tip))


def queue_merge(args: argparse.Namespace, hub: GitHub, got: Any, rejudge: merge_rejudge.Rejudge, expect_head: str, route: str) -> dict:
    """提示に結び付いたマージを merge queue で入れ、キューを出るまで待つ（`ci_queue.merge_bound`。#4795）。`got` は `ndf ci merge` が
    読んだ PR・承認の対象・設定の組（`ci_cli._Reading`）で、送る直前の確かめの期待値（`expect`）と成功の結果（`merged`）を組む。"""
    pull, pair = got.pull, got.pair
    assert rejudge.held.bound is not None  # 呼び手は提示に結び付いたマージだけを渡す

    kept: list[Expiry] = []  # 送る直前の停止で外した結果（外せない・外す前にマージ済みなら、止め方を変える）
    unread: list[str] = []  # 送る直前の確かめの照会の失敗（承認と設定の有効性を確かめられなかった。失効は見つけていない）
    release = releaser(args, hub, pull, route, kept)

    def send(before: Any) -> MergeOutcome:
        expect = got.expect(rejudge, True, before, queue_only=True, release=release)
        before_count = len(kept)
        try:
            return hub.merge(pull.number, expect_head=expect_head, method=args.method, require_method=args.require_method, expect=expect)
        except github_mod.GitHubError as exc:
            if len(kept) == before_count:  # 確かめの照会の失敗で項目を扱っていない
                raise
            # 照会の失敗の後に項目を承認と追加時刻で扱った。外せなかった・外す前にマージされたなら、`finish` が止め方を決める
            if not kept[-1].stale:
                unread.append(str(exc))
                return MergeOutcome(False, "refused", str(exc), pull.head_sha)
            exc.args = (f"{exc}（キューの項目は {kept[-1].dequeue}）", *exc.args[1:])
            raise

    def finish(outcome: MergeOutcome) -> dict:
        if kept and not kept[-1].stale:
            if unread and kept[-1].dequeue != github_merge.DEQUEUE_MERGED:  # 失効は見つけていないので、承認の取り直しを案内しない
                return _unverified_stop(pull, unread[-1], kept[-1])
            # 外せなかった・外す前にマージされた: 打ち直しの案内か、マージ後の突き合わせ
            return ci_queue.released_stop(waiting, outcome.detail, kept[-1])
        return got.merged(args, outcome, rejudge)

    bound, seconds, argv = rejudge.held.bound, ci_queue.wait_seconds(args), [ci_queue.TOOL, *args.argv]
    waiting = ci_queue.Waiting(hub, pull, bound, hub.viewer(), seconds, send, finish, argv, route=route, expire=expire_entry)
    return ci_queue.merge_bound(waiting, pair)


def _unverified_stop(pull: Pull, error: str, found: Expiry) -> dict:
    """送る直前の確かめの照会が失敗し、キューの項目を外せなかったときの `transient`。承認と設定の有効性を確かめられなかったことと、
    項目の状態と操作を伝える（失効を見つけた停止 `ci_queue.released_stop` と違い、承認の取り直しは案内しない）。"""
    if found.dequeue == github_merge.ENTRY_CHANGED:
        # 外す前に差し替えを見つけた場合と、外した応答が別の項目だった場合（`ci_queue_expiry.confirmed_removal`）のどちらにも当たる案内
        state = (
            "キューの項目が、外そうとした項目から別の追加に入れ替わっていた（別の項目を外した可能性がある）。入れ替わった項目はこれ以上外さない。"
            "キューの画面で PR の状態を確かめる"
        )
    elif found.dequeue == github_merge.ORIGIN_UNKNOWN:
        state = ci_queue_expiry.ORIGIN_NOTE
    else:
        state = (
            "キューの項目は外せていない（PR はキューに残っている可能性がある）。キューの画面で PR の状態を確かめ、"
            "照会が通るようになったら同じコマンドを打ち直す（打ち直すと承認と設定を確かめ直す）"
        )
    detail = f"#{pull.number} の送信の直前の確かめの照会に失敗し、承認と設定がまだ有効かを確かめられなかった（{error}）。{state}"
    return result.stopped(
        ci_queue.TOOL, "transient", detail, instance=pull.head_sha, items=ci_queue.pr_items(pull.number), outputs={"dequeue": found.dequeue}
    )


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
        file = merge_rejudge.PROJECT_FILE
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
    return result.stopped(ci_queue.TOOL, kind, detail, instance=pull.head_sha, items=ci_queue.pr_items(pull.number), **extra)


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
    （`ci_cli._moved`。承認した対象を持つ呼び手は承認を取り直す）の結果。マージされずに閉じた PR は `refused`。"""
    now = stall.pull
    if now.head_sha != pull.head_sha or now.base_ref != pull.base_ref:
        detail = f"#{pull.number} の HEAD かマージ先が、チェックを待つ間に {pull.head_sha[:12]}（{pull.base_ref}）から動いた"
        return {**moved(detail, now.head_sha), "metrics": metrics}
    closed = _closed_unmerged(now)
    if closed is not None:
        return pr_stopped(now, "refused", closed, metrics)
    assert stall.kind is not None
    return pr_stopped(now, stall.kind, stall.detail(elapsed), metrics)
