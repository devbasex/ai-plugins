"""cross-refactoring の 1 回の実行の駆動（提案 → 計画 → 項目ごとのテストの追加・実装・検証と修正 → 最終ゲート）。

- 完了の記録が残っていて PR の head と結果を変える引数が同じなら、前回の結果を返す。案内には drive が持つ手段だけを
  書く（`finished_decide`。drive は打ち直しの引数を持たないので、状態ファイルを消す手順を案内する。#2057）
- 記録と今回で `--base` の表記（`<ブランチ>` と `<リモート>/<ブランチ>`）だけが違い、そのブランチを今回取得できたなら、同じ引数とみなす。
  範囲などほかの引数は文字列のまま比べる（#4634。`drive_resume`）
- 作業場所は `workspace` が用意し、再開では作り直さずに登録を確かめる（#3106）
- 承認済みのプロジェクト MVV があれば、提案と計画の担当の指示文に、本文と NDF の共通原則のスナップショットのパスを載せる。
  ベースブランチの MVV を読めなければ、担当を起動せずに止める（#4076）
- 課題が触る関数（#622）を init で決め、提案と計画の項目はその関数を指すものだけを採る
- 担当の結果ファイルの保存先は `launch` が決める（#750）
- 直しの起点のコミットを取る前に `.cross_refactoring/` を作り直し、削除のコミットを直しの範囲に入れない（#4244）
- コードを書く工程は、担当を起動する前に起点を工程の記録へ書く。担当が結果を出さずに終われば、起点まで取り消して
  項目を見送る（#3313。`phase_decide`）
- テストを足した項目は、足したテストが全体の実行に収集されるかと、直す前のコードで通るかを確かめ、どちらかが
  成り立たなければ項目を戻す（#620。`collect`・`verify.tests_failing`）
- 検証は項目が触るモジュールに対応するテストと検査だけを打ち（#3049）、項目の起点から在った失敗をその項目の失敗に
  数えない（#3339。`verify_decide.attribute`）
- 最終ゲートは `final_gate` が回す（衝突は待たずに止める #2680・対象範囲の外の直しはマージしない #3038）
- 計画の項目の見積りは配分の表（初期値・設定 `.ndf/estimate.json` の `allocation_minutes`・履歴の実測）から出し、
  最終ゲートを通った実行の実測を履歴へ足す（`allocation`・#3643）
- 計画の項目は実装の予算で選び、コーディングの工程の起動の秒の累計が安全網に当たれば項目を取り消さずに止める
  （`budget_decide`）
- 修正が停滞か振動した項目は、修正担当と別のランタイムに成立を判定させる（`judge_decide`）
- 実行の始めに未公開環境の定義を GitHub から読み、読めなければ担当を起動せずに止める。担当の回答の検証と伏せ方・項目の実行点の
  確かめ直しは `drive_exempt` が持つ（#5037）
- 打ち直すと通る失敗はフレーキーとして項目の失敗に数えず、実行の中で 1 度だけ直しをリクエストする（`flaky_decide`）
- 結果の出口（完了・止まった）で、PR のリファクタリング計画のコメントを書き、logs へ完了報告を置く（`report_decide`）
- 同じ PR の `run` と `release` は排他ロックを待たずに取り、取れなければ何も変えずに止まる（#4566）
- `--local-test`（手元の経路。#4566）は、テストの定義のファイルを対象範囲から外し、最終ゲートを `local_gate` で回す。
  対象範囲が空なら担当を起動せずに最終ゲートへ進む。再開のたびに保護するファイルを判定し直す（`_resume_protection`）

止まった実行は状態ファイルを残し、同じ引数で実行し直すと終わった工程を流し直さずに続ける。最終ゲートで止まった実行は、
最終ゲートから回し直す（#5335）。
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Optional, cast

from ndf.adapters import agents, git
from ndf.contracts import limits
from ndf.core.converge import participants, worktree
from ndf.domains.crossrefactor import (
    allocation,
    allocation_decide,
    allocation_history_decide,
    budget_decide,
    collect,
    cost_decide,
    final_gate,
    finished_decide,
    flaky_decide,
    items_decide,
    judge_decide,
    launch,
    launch_decide,
    local_gate,
    phase_decide,
    protected_decide,
    prompt_decide,
    scope,
    store,
    symbols_decide,
    tests_decide,
    verify,
    verify_decide,
    workspace,
)
from ndf.domains.crossrefactor.drive_exempt import (
    NEEDS_HUMAN,
    NEEDS_USER_ITEM,
    NEEDS_USER_RUN,
    Resume,
    _added_tests,
    _before_gate_tests,
    _close_item,
    _enter_point,
    _ingest,
    _promise,
    _read_definition,
    _recheck_adopted,
    _reset,
    _unshelved,
    _held_point,
    _revoke_item,
    _scope_block,
    _shelved,
    _undo_item,
)
from ndf.domains.crossrefactor.drive_report import _net, _publish, _remasked, _step_metrics, _summary
from ndf.domains.crossrefactor.drive_resume import (
    _accepted_args,
    _fetch_both,
    _fetch_if_spelling,
    _Fetched,
    _match_of,
    _resume_mismatch,
)
from ndf.domains.crossrefactor.drive_types import DriveStopped, Finish, Ports, RunConfig, _Run
from ndf.domains.records import mvv
from ndf.testing import declared
from ndf.testing import means, scoped, slots

Status = items_decide.Status


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _reused(cfg: RunConfig, state: Mapping[str, Any], path: Path, head: str, args: Sequence[str]) -> Optional[Finish]:
    """完了の記録から前回の結果を返すか決める（#2057）。打ち直すなら None。記録の引数は `args`（`_accepted_args`）と比べる。

    手元の経路でテストを打って完了した実行は、今の PR の先頭の設定の識別値と今の `PATH` が記録と同じときだけ再利用する（#4566）。
    """
    if "done" not in state:
        return None
    done = state["done"]
    recorded = (done["head"] if "head" in done else None, done["args"] if "args" in done else None)
    hint = f"状態ファイル {path} を消してから同じコマンドを打ち直す"
    got = finished_decide.finished(recorded, (head, list(args)), reopen_flag=None, discard_hint=hint)
    if not got.keep or (_tested_locally(cfg, done) and not _same_tests(cfg, done, head)):
        return None
    return Finish.from_json(done["result"], got.notes)


def _tested_locally(cfg: RunConfig, done: Mapping[str, Any]) -> bool:
    """手元の経路でテストを打って完了した記録か。"""
    return cfg.local_test and done.get("tests") == "passed"


def _same_tests(cfg: RunConfig, done: Mapping[str, Any], head: str) -> bool:
    """テストを打って完了した記録の識別値と `PATH` が、今の PR の先頭の設定と今の `PATH` と同じか。"""
    repo = git.Git(cfg.repo)
    digest = means.decide(local_gate.settings_at(repo, head, cfg.repo)).digest
    return done.get("digest") == digest and done.get("path_digest") == local_gate.path_digest()


def _reverify(cfg: RunConfig, state: Mapping[str, Any], head: str, args: Sequence[str]) -> bool:
    """手元の経路で、テストを打って完了した記録の先頭と引数（`args`）が今と同じか（状態を捨てずに送った SHA を確かめ直す）。"""
    done = state["done"]
    return _tested_locally(cfg, done) and done.get("head") == head and done.get("args") == list(args)


def _init(run: _Run) -> None:
    """起点・対象範囲・課題が触る関数を記録する（済んでいれば何もしない）。

    手元の経路では、着手時の PR の先頭から求めた保護するファイルを、対象範囲と触る関数から外す（#4566）。
    """
    if "touched" in run.state:
        return
    cfg = run.cfg
    target = cfg.scope
    protected: Optional[protected_decide.Protected] = None
    if cfg.local_test:
        protected = _protection(run, run.pr_head)
        target = protected_decide.narrow(cfg.scope, worktree.tracked_files(run.work, run.pr_head), protected)
        run.state["onto"] = run.pr_head
    touched = scope.touched_or_explicit(run.ws.work, run.diff_base, "HEAD", target, cfg.symbols) if target else symbols_decide.Touched()
    run.state.update(
        pr=cfg.pr, branch=cfg.branch, base=cfg.base, args=cfg.args(), target_scope=list(target),
        touched=protected_decide.unprotected(touched, protected).as_json(), phases={},
    )  # fmt: skip
    run.save()


def _protection(run: _Run, commit: str) -> protected_decide.Protected:
    """`commit` の設定とツリーから保護するファイルを求める。止まれば `DriveStopped`。"""
    try:
        return local_gate.protection_at(run.work, commit, local_gate.settings_at(run.work, commit, run.cfg.repo), run.cfg.repo)
    except final_gate.GateStopped as exc:
        raise DriveStopped(exc.kind, exc.detail) from None


def _resume_protection(run: _Run) -> None:
    """手元の経路の再開で、担当を起動する前に保護するファイルを判定し直す（#4566）。

    載せ直しの途中で中断していれば載せ直す前へ戻す。作業コミット（`onto` から `HEAD` まで）が保護に当たれば `refused`。
    当たらなければ対象範囲・触る関数・未実装の項目を絞り直し、範囲がすべて保護に当たる項目は見送る。
    """
    state, work = run.state, run.work
    if "rebasing" in state:
        work.attempt("cherry-pick", "--abort")
        work.run("reset", "-q", "--hard", state["rebasing"]["head"])
        state.pop("rebasing")
        run.save()
    protected = _protection(run, run.pr_head)
    onto = state["onto"] if "onto" in state else run.pr_head
    hits = local_gate.protected_changes(work, onto, work.rev_parse("HEAD"), protected)
    if hits:
        raise DriveStopped(
            "refused", f"作業コミットが保護するファイルを変えている: {', '.join(hits)}。" + local_gate.RECOVER.format(pr=run.cfg.pr)
        )
    state["target_scope"] = list(protected_decide.narrow(state["target_scope"], worktree.tracked_files(work, run.pr_head), protected))
    state["touched"] = protected_decide.unprotected(_touched(run), protected).as_json()
    for item in local_gate.listed(state, "items"):
        if item["status"] == Status.OPEN.value and "path" in item and protected.covers(item["path"]):
            item.update(status=Status.DEFERRED.value, reason="保護するファイルになった")
    run.save()


def _touched(run: _Run) -> symbols_decide.Touched:
    return symbols_decide.Touched.from_json(run.state["touched"])


def _record_phase(run: _Run, phase: str) -> str:
    """担当を起動する前に工程の起点を記録して返す（#3313）。"""
    head = run.work.rev_parse("HEAD")
    run.state["phases"] = phase_decide.start_phase(run.state["phases"], phase, head, _now())
    run.save()
    return head


def _launch(run: _Run, req: launch.Request) -> Optional[dict[str, Any]]:
    """担当を 1 回起動し、結果だけを返す（`_launch_status`）。"""
    return _launch_status(run, req)[0]


def _launch_status(
    run: _Run, req: launch.Request, item: Optional[Mapping[str, Any]] = None
) -> tuple[Optional[dict[str, Any]], agents.AgentStatus]:
    """担当を 1 回起動し、工程別の所要と安全網の累計へ秒を、工程別の費用へ起動の費用を足す。コーディングの工程は安全網に当たっていれば起動しない。

    安全網の残りで監視の上限を縮めた起動が上限に達したら、所要を保存してから項目を取り消さずに止める（安全網を
    大きくして打ち直すと、起点の記録からその項目をやり直す）。
    """
    req, capped = _guarded(run, req)
    began = run.ports.clock()
    got, status = launch.run(req, run.dirs(), run.ports.launcher, _ingest(run, item))
    _record_spent(run, req, run.ports.clock() - began)
    run.save()
    if capped and status.state == agents.AgentState.TIMEOUT:
        raise DriveStopped(local_gate.LIMIT_KIND, _net(run).reason())
    return got, status


def _guarded(run: _Run, req: launch.Request) -> tuple[launch.Request, bool]:
    """コーディングの工程なら安全網に当たっていないかを確かめ、監視の上限を安全網の残りまで縮める。

    (起動する Request, 上限を縮めたか) を返す。コーディングでない工程はそのまま返す。
    """
    if req.phase not in launch_decide.coding_phases():
        return req, False
    net = _net(run)
    if net.halted:
        raise DriveStopped(local_gate.LIMIT_KIND, net.reason())
    capped = net.remaining_seconds < launch.phase_limit(req.phase)
    return replace(req, timeout=min(launch.phase_limit(req.phase), net.remaining_seconds)), capped


def _record_spent(run: _Run, req: launch.Request, spent: float) -> None:
    """起動 1 回の秒を工程別の所要へ、費用を工程別の費用へ、コーディングの工程なら安全網の累計へ足す（保存はしない）。"""
    seconds = dict(run.state_get("phase_seconds", {}))
    seconds[req.phase] = round((seconds[req.phase] if req.phase in seconds else 0.0) + spent, 1)
    run.state["phase_seconds"] = seconds
    run.state["phase_cost"] = cost_decide.add(run.state_get("phase_cost", {}), req.phase, launch.cost(req, run.dirs()))
    if req.phase in launch_decide.coding_phases():
        run.state["coding_seconds"] = _net(run).add(req.phase, spent).used_seconds


def _propose(run: _Run) -> list[dict[str, Any]]:
    """提案の担当を順に起動し、提案をまとめる。結果を出さない担当は数えずに続ける。"""
    workspace.refresh_readers(run.ws)
    prompt = prompt_decide.propose(run.cfg.pr, _touched(run), run.cfg.candidates, run.mvv, _scope_block(run))
    by_runtime: dict[str, list[dict[str, Any]]] = {}
    for runtime in run.ws.runtimes:
        got = _launch(run, launch.Request("propose", runtime, prompt, f"pr{run.cfg.pr}", "proposals"))
        if got is not None:
            by_runtime[runtime] = got["proposals"]
    merged, broken = items_decide.merge_proposals(by_runtime)
    run.state["proposal_counts"] = {"runtimes": len(by_runtime), "broken": broken}
    return merged


def _planned(run: _Run, proposals: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    """計画の担当を起動し、(項目の元, 提案で代えたか) を返す。提案が無ければ起動せず、結果が無ければ提案で代える。"""
    if not proposals:
        return [], False
    prompt = prompt_decide.plan(run.cfg.pr, proposals, run.mvv, _scope_block(run))
    got = _launch(run, launch.Request("plan", participants.FIXER, prompt, f"pr{run.cfg.pr}", "items"))
    if got is None:
        return [{**p, "from": [p["id"]]} for p in proposals], True
    return got["items"], False


def _plan(run: _Run) -> None:
    """提案から項目を組む（済んでいれば何もしない）。計画の担当が結果を出さなければ提案をそのまま項目にする。"""
    if "items" in run.state:
        return
    proposals = _propose(run)
    _record_phase(run, "plan")
    planned, fallback = _planned(run, proposals)
    items, skipped = items_decide.plan_items(planned, _touched(run), proposals)
    table = _allocation_table(run)
    # 見送った項目（当たらない判定を受理できない）は予算を使わない
    chosen = [i for i in items if i["status"] == Status.OPEN.value]
    for item in chosen:
        # 見積りは配分の表から出す（手法と、テストを足すか）。担当の申告の分は使わない（#3643）
        item["estimate"] = allocation_history_decide.item_estimate(table, item.get("technique"), wants_tests(item))
    picked = budget_decide.select(chosen, run.cfg.budget)
    run.state.update(
        items=picked.adopted + [i for i in items if i["status"] != Status.OPEN.value],
        skipped=skipped + picked.skipped,
        plan_fallback=fallback,
        budget=picked.budget.as_json(),
        plan={"table_source": table["source"], "table": table},
    )
    run.save()


def _allocation_table(run: _Run) -> dict[str, Any]:
    """配分の表。設定の形が違えば止まる。履歴が無ければ初期値で計画することを 1 行知らせる。"""
    try:
        table = allocation.table(run.work, run.cfg.repo)
    except allocation_decide.AllocationError as exc:
        raise DriveStopped("invalid", f"配分の表を作れない: {exc}") from None
    if table["source"] != allocation_history_decide.HISTORY_SOURCE:
        print("ℹ 配分の履歴が無いか読めないため、初期値（と設定の allocation_minutes）で計画する", file=sys.stderr)
    return table


# 起動 1 回の秒の数え先（`_tally_item`・`_tally_fix`）
Tally = Callable[[float], None]


def _code(run: _Run, item: dict[str, Any], phase: str, prompt: str, tally: Tally) -> Optional[dict[str, Any]]:
    """コードを書く工程を 1 回流す。結果が無いか、担当が承認の必要な操作の前で止まれば、起点まで取り消して項目を見送り、None を
    返す（#3313・#5037）。"""
    _record_phase(run, phase)
    before = _phase_seconds(run, phase)
    try:
        got, status = _launch_status(run, launch.Request(phase, participants.FIXER, prompt, item["id"]), item)
    finally:
        tally(_phase_seconds(run, phase) - before)
        run.save()
    if got is not None and prompt_decide.NEEDS_USER in got:
        _revoke_item(run, item, NEEDS_USER_ITEM)
        return None
    if got is not None:
        return got
    # 振り替える担当は無い（コードを書くのは修正担当だけ）。項目は採らないので、起点の記録の有無に依らず項目の起点まで戻す
    after = phase_decide.on_no_result(run.state["phases"][phase], run.work.rev_parse("HEAD"), spare=False)
    _undo_item(run, item, Status.DEFERRED, f"{phase}: {_not_launched(status) or after.reason}")
    return None


# 担当を起動しなかった監視の結果の状態と、見送りの理由の頭（#3907）
NOT_LAUNCHED = {
    agents.AgentState.REFUSED: "担当を起動しなかった（学習の設定を確かめられていない）",
    agents.AgentState.NO_SLOT: "担当を起動しなかった（重い起動のスロットが空かなかった）",
}


def _not_launched(status: agents.AgentStatus) -> Optional[str]:
    """担当を起動しなかったときの見送りの理由。起動した（結果を出さずに終わった）なら None。"""
    head = NOT_LAUNCHED.get(status.state)  # AgentState は StrEnum で、文字列のまま引ける
    if head is None:
        return None
    tail = f": {status.detail}" if status.detail else ""
    return f"{head}ため、起点まで取り消して項目を見送る{tail}"


def _phase_seconds(run: _Run, phase: str) -> float:
    spent = run.state_get("phase_seconds", {})
    return float(spent[phase]) if phase in spent else 0.0


def _tally_item(item: dict[str, Any], key: str) -> Tally:
    """起動の秒を項目の実測（`seconds` の `test`・`implement`。配分の履歴の材料）へ足す数え先。"""

    def tally(seconds: float) -> None:
        spent = dict(item["seconds"]) if "seconds" in item else {}
        spent[key] = round((spent[key] if key in spent else 0.0) + seconds, 1)
        item["seconds"] = spent

    return tally


def _tally_fix(run: _Run) -> Tally:
    """起動の秒を実行の修正の集計（`fix_stats`。配分の履歴の `fix` の材料）へ足す数え先。"""

    def tally(seconds: float) -> None:
        held = run.state_get("fix_stats", {})
        run.state["fix_stats"] = allocation_history_decide.add_stat(held, allocation_history_decide.SECTION_COUNT["fix"], seconds)

    return tally


def wants_tests(item: Mapping[str, Any]) -> bool:
    """項目がテストを足す工程を持つか（計画の担当が `tests: false` と返した項目だけ持たない）。見積りと実行の両方がこれを読む。"""
    return item.get("tests") is not False


# 足したテストを確かめる実行点の並び（後の点から再開したら、前の点の作業をやり直さない）
ADD_POINTS = ("add-tests", "collect", "run-added", "run-added-start", "run-added-again")
VERIFY_POINTS = ("verify", "verify-start", "verify-again")


def _add_tests(run: _Run, item: dict[str, Any], at: Resume) -> bool:
    """振る舞いを固定するテストを足す。足したテストが全体の実行に収集されなければ項目を戻す（#620）。"""
    carry: Optional[Mapping[str, Any]] = at.carry
    if at.point == ADD_POINTS[0]:
        carry = _launch_add_tests(run, item)
    if carry is None:
        return False
    tests = _added_tests(run, item, carry["tests"]) if carry else []
    if not tests:
        return True
    if at.point in ADD_POINTS[:2] and not _collects(run, item, tests, carry):
        return False
    return _passes_before_change(run, item, tests, Resume(at.point, carry))


def _launch_add_tests(run: _Run, item: dict[str, Any]) -> Optional[dict[str, Any]]:
    """テストを足す担当を起動し、足したテストの一覧を返す（担当が挙げなければ空）。項目を閉じたら None。"""
    if not _enter_point(run, item, ADD_POINTS[0], {}):
        return None
    got = _code(run, item, ADD_POINTS[0], prompt_decide.add_tests(item, _scope_block(run)), _tally_item(item, "test"))
    if got is None:
        return None
    return {"tests": got["tests"]} if "tests" in got else {}


def _collects(run: _Run, item: dict[str, Any], tests: list[str], carry: Mapping[str, Any]) -> bool:
    """足したテストが全体の実行に収集されるか。収集されなければ項目を戻す。"""
    if not _enter_point(run, item, "collect", carry):
        return False
    got = collect.collected(run.ws.work, tests, declared.load_suites(run.ws.work), limits.seconds(collect.COLLECT_POLICY))
    if got.uncollected:
        _undo_item(run, item, Status.REVERTED, f"足したテストが全体の実行に収集されない: {', '.join(got.uncollected)}")
        return False
    return True


def _passes_before_change(run: _Run, item: dict[str, Any], tests: list[str], at: Resume) -> bool:
    """実装の前（直す前のコード）で、足したテストが通るか。通らないテストは今の振る舞いを固定していないので項目を戻す。

    キーはファイル単位なので、起点で元から落ちていたキーと、もう一度打つと通るキーは除く（`_own_failures` と同じ帰属）。
    """
    found = verify.suites(run.ws.work)
    if at.point in ADD_POINTS[:3]:
        at = Resume("run-added", at.carry)
        if not _enter_point(run, item, at.point, at.carry):
            return False
        now = verify.tests_failing(run.ws.work, found, tests)
    else:
        now = _unshelved(run, item, at.carry["failed"])
    attributed = _attribute(run, item, found, now, at)
    if attributed is None:
        return False
    if attributed.own:
        _undo_item(run, item, Status.REVERTED, f"足したテストが直す前のコードで通らない: {', '.join(sorted(attributed.own))}")
        return False
    return True


def _implement(run: _Run, item: dict[str, Any]) -> bool:
    if not _enter_point(run, item, "implement", {}):
        return False
    return _code(run, item, "implement", prompt_decide.implement(item, _scope_block(run)), _tally_item(item, "implement")) is not None


def _own_failures(run: _Run, item: dict[str, Any], found: Sequence[scoped.Suite], at: Resume) -> Optional[verify_decide.Attributed]:
    """項目の起点から今までに増えた失敗（#3339）。もう一度打って通ったキーはフレーキーとして除き、直しのリクエストへ積む。

    確かめで項目を閉じたら None。`verify` の後の実行点から続けるときは、終わった実行の落ちたキーを `at` から引く。
    """
    if at.point != "verify":
        return _attribute(run, item, found, _unshelved(run, item, at.carry["failed"]), at)
    if not _enter_point(run, item, "verify", at.carry):
        return None
    changed = list(run.work.changed_files(item["start"], "HEAD"))
    now = verify.failing(run.ws.work, found, verify.targets(run.ws.work, found, changed))
    return _attribute(run, item, found, now, at)


def _attribute(
    run: _Run, item: dict[str, Any], found: Sequence[scoped.Suite], now: frozenset[str], at: Resume
) -> Optional[verify_decide.Attributed]:
    """落ちたキー `now` から、項目の起点で元から落ちていたキーを除き、もう一度打って通ったキーをフレーキーとして直しのリクエストへ積む。

    起点のコードでの実行と、もう一度打つ実行は、それぞれ 1 つの実行点である。確かめで項目を閉じたら None。
    """
    if not now:
        return verify_decide.attribute((), now)
    stage = at.point.removesuffix("-start").removesuffix("-again")
    if at.point == f"{stage}-again":
        carry = dict(at.carry)
        before = _unshelved(run, item, carry["before"])
    else:
        carry = {**at.carry, "failed": _shelved(run, item, now)}
        if not _enter_point(run, item, f"{stage}-start", carry):
            return None
        before = verify.at_commit(run.ws.reader(participants.FIXER), item["start"], found, now)
        carry["before"] = _shelved(run, item, before)
    got = verify_decide.attribute(before, now)
    if not got.own:
        return got
    if not _enter_point(run, item, f"{stage}-again", carry):
        return None
    again = verify.failing(run.ws.work, found, verify.regroup(got.own))
    stable, flaky = flaky_decide.split_flaky(got.own, again)
    _ask_flaky(run, flaky)
    return verify_decide.Attributed(stable, got.inherited)


def _judges(run: _Run) -> list[str]:
    return [r for r in run.ws.runtimes if r != participants.FIXER]


def _judge(run: _Run, item: dict[str, Any], own: frozenset[str]) -> judge_decide.Move:
    """修正が停滞か振動した項目の成立を、修正担当と別のランタイムに判定させる（1 項目に 1 回）。"""
    judges = _judges(run)
    move = judge_decide.after_stall(item, judges)
    if move.kind != judge_decide.JUDGE:
        return move
    # 判定の担当は読み取り用ディレクトリで読む。検証中の HEAD（足したテスト・実装・修正）へ合わせてから起動する
    workspace.refresh_readers(run.ws)
    got = _launch(run, launch.Request("judge", judges[0], prompt_decide.judge(item, own), item["id"], "items"))
    row = judge_decide.answer_of(got, item["id"])
    item["feasibility"] = [*(item["feasibility"] if "feasibility" in item else []), judge_decide.record(judges[0], row, _now())]
    run.save()
    return judge_decide.on_answer(row)


def _stop_reason(
    run: _Run, item: dict[str, Any], progress: verify_decide.Progress, own: frozenset[str], fixes: int
) -> tuple[Optional[str], bool]:
    """修正をやめる理由（続けるなら None）と、履歴を区切るか。停滞か振動したら成立を判定させる。"""
    if progress.gave_up:
        move = _judge(run, item, own)
        if move.kind != judge_decide.CONTINUE:
            return f"{move.detail}: {progress.detail}", False
        return None, True
    if fixes >= run.cfg.max_fix:
        return f"修正の回数の上限 {run.cfg.max_fix} 回に達した: {progress.detail}", False
    return None, False


@dataclass
class _Rounds:
    """検証の周の記録。`history` は項目の失敗の並び、`shelved` はその保存の形、`fixes` は使った直しの回数。"""

    history: list[frozenset[str]]
    shelved: list[dict[str, Any]]
    fixes: int = 0

    def carry(self) -> dict[str, Any]:
        return {"history": list(self.shelved), "fixes": self.fixes}


def _judge_round(run: _Run, item: dict[str, Any], found: Sequence[scoped.Suite], rounds: _Rounds, at: Resume) -> bool:
    """検証を 1 回打って記録する。直しへ進むなら真。偽なら項目は閉じている（採った・戻した・見送った）。"""
    began = run.ports.clock()
    got = _own_failures(run, item, found, at)
    if got is None:
        return False
    _count_verify(run, run.ports.clock() - began)
    rounds.history.append(got.own)
    rounds.shelved.append(_shelved(run, item, got.own))
    held = item["history"] if "history" in item else []
    item.update(history=[*held, rounds.shelved[-1]], inherited=_shelved(run, item, got.inherited))
    progress = verify_decide.fix_progress(rounds.history)
    if progress.kind == verify_decide.Kind.PASSED:
        _close_item(run, item, Status.ADOPTED, progress.detail)
        return False
    stop, regroup = _stop_reason(run, item, progress, got.own, rounds.fixes)
    if stop is not None:
        _undo_item(run, item, Status.REVERTED, f"検証が通らない: {stop}")
        return False
    if regroup:
        rounds.history, rounds.shelved = rounds.history[-1:], rounds.shelved[-1:]
    return True


def _verify(run: _Run, item: dict[str, Any], at: Resume) -> None:
    """検証と修正を回し、項目を採るか戻す。停滞か振動したら成立を判定させ、成立するならもう一巡だけ続ける。

    検証の履歴と直しの回数は、前の起動が照会できずに止まった所から続けるときに `at` から引き継ぐ。
    """
    found = verify.suites(run.ws.work)
    rounds = _Rounds([], [])
    if at.carry:
        shelved = list(at.carry["history"])
        rounds = _Rounds([_unshelved(run, item, h) for h in shelved], shelved, int(at.carry["fixes"]))
    for _ in range(run.cfg.max_fix + 3):
        at = at if at.carry else Resume(at.point, rounds.carry())
        if at.point in VERIFY_POINTS and not _judge_round(run, item, found, rounds, at):
            return
        if not _enter_point(run, item, "fix", rounds.carry()):
            return
        if _code(run, item, "fix", prompt_decide.fix(item, rounds.history[-1], _scope_block(run)), _tally_fix(run)) is None:
            return
        rounds.fixes += 1
        at = Resume("verify", rounds.carry())
    _undo_item(run, item, Status.REVERTED, f"検証が通らない: {verify_decide.fix_progress(rounds.history).detail}")


def _count_verify(run: _Run, seconds: float) -> None:
    """検証 1 回の秒を実行の検証の集計（配分の履歴の `verify` の材料）へ足す。"""
    held = run.state_get("verify_stats", {})
    run.state["verify_stats"] = allocation_history_decide.add_stat(
        held, allocation_history_decide.SECTION_COUNT["verify"], max(0.0, seconds)
    )
    run.save()


def _ask_flaky(run: _Run, flaky: frozenset[str]) -> None:
    """フレーキーなキーのうち、この実行でまだリクエストしていないものを直しのリクエストへ積む。"""
    asked = run.state_get("flaky_requested", [])
    fresh = flaky_decide.fresh(asked, flaky)
    if not fresh:
        return
    held = run.state_get("flaky_request", None)
    pending = held if held else {"keys": [], "attempts": 0, "sendback": []}
    pending["keys"] = sorted({*pending["keys"], *fresh})
    run.state.update(flaky_requested=sorted({*asked, *fresh}), flaky_request=pending)
    run.save()


def _attempt_flaky_fix(run: _Run, pending: dict[str, Any]) -> tuple[list[flaky_decide.Commit], str]:
    """直しを起動し、違反があれば起点まで取り消して変更を要求する（上限まで）。最後の起動のコミットと結果の種類を返す。"""
    commits: list[flaky_decide.Commit] = []
    kind = flaky_decide.NONE
    max_attempts = int(limits.value("cross-refactoring.flaky-fix", "attempts"))
    for _ in range(max_attempts):
        # 直しの担当がテストを動かす前に、採った項目の当たらない判定を確かめる（#5037）
        _recheck_adopted(run)
        base = _record_phase(run, "flaky-fix")
        try:
            got = _launch(run, launch.Request("flaky-fix", participants.FIXER, prompt_decide.flaky(pending, _promise(run)), "flaky"))
            if got is not None and prompt_decide.NEEDS_USER in got:
                raise DriveStopped(NEEDS_HUMAN, NEEDS_USER_RUN)
        except DriveStopped:
            # 止まった起動の途中のコミットを検査せずに残さない（打ち直すと起点から直しをやり直す）
            _reset(run, base)
            raise
        commits = flaky_decide.parse_log(run.work.run("log", "--reverse", "--name-only", flaky_decide.LOG_FORMAT, f"{base}..HEAD"))
        found = flaky_decide.violations(commits, pending["keys"], tests_decide.is_test_file)
        pending["attempts"] += 1
        kind = flaky_decide.outcome(commits, found, pending["attempts"], max_attempts)
        if kind in (flaky_decide.SENDBACK, flaky_decide.REVERTED):
            _reset(run, base)
        if kind != flaky_decide.SENDBACK:
            break
        pending["sendback"] = found
        run.save()
    return commits, kind


def _flaky_fix(run: _Run) -> None:
    """積んだフレーキーなテストの直しをリクエストしてマージする。違反は起点まで取り消して 1 度だけ変更を要求する。項目には触れない。"""
    if "flaky_request" not in run.state or not run.state["flaky_request"]:
        return
    pending = run.state["flaky_request"]
    # 直しの起点を取る前に作り直し、削除のコミットを直しの範囲（起点より後）に入れない
    workspace.reset_results(run.work, coding=True)
    commits, kind = _attempt_flaky_fix(run, pending)
    done = flaky_decide.results(pending["keys"], commits, kind)
    run.state.update(flaky_request=None, flaky_fixes=[*run.state_get("flaky_fixes", []), *done])
    run.save()


def _items(run: _Run) -> None:
    """未着手の項目を順に流す。止まった実行の途中の項目（起点の記録がある）は、起点まで戻してからやり直す。

    途中の項目は、積まれていたフレーキーの直しをマージする前に起点へ戻す。直しの後に戻すと直しのコミットが消える。
    起点は直しをマージした後の HEAD へ置き直す（項目を取り消しても直しのコミットは残す）。

    照会できずに止まった項目（続きの位置がある）は、戻さずに止まった実行点から続ける（#5037）。積まれた直しは、その項目を
    閉じた後に打つ。先に打つと、項目を起点へ戻したときに直しのコミットが消える。
    """
    resumed = cast(Optional[dict[str, Any]], items_decide.next_open(run.state["items"]))
    at = _held_point(run, resumed) if resumed is not None else None
    if at is None:
        if resumed is not None and "start" in resumed:
            _reset(run, resumed["start"])
        _flaky_fix(run)
    while (found := items_decide.next_open(run.state["items"])) is not None:
        item = cast(dict[str, Any], found)
        if at is None:
            workspace.reset_results(run.work, coding=True)
            item["start"] = run.work.rev_parse("HEAD")
            item.pop("history", None)
            run.save()
        # テストを足さない項目は、見積りに入れていない add-tests の担当を起動しない
        _flow_item(run, item, at if at is not None else Resume("add-tests" if wants_tests(item) else "implement", {}))
        at = None
        _flaky_fix(run)


def _flow_item(run: _Run, item: dict[str, Any], at: Resume) -> None:
    """項目を実行点 `at` から閉じるまで流す。"""
    if at.point in ADD_POINTS:
        if not _add_tests(run, item, at):
            return
        at = Resume("implement", {})
    if at.point == "implement":
        if not _implement(run, item):
            return
        at = Resume("verify", {})
    _verify(run, item, at)


def _final(run: _Run) -> None:
    """最終ゲートを回して記録する（済んでいれば何もしない）。手元の経路は `local_gate` で回す（#4566）。"""
    # 通った記録だけを済んだとみなす。止まった記録と、前のバージョンが残した `status` の無い記録は回し直す（#5335）
    final = run.state_get("final", None)
    if isinstance(final, Mapping) and final.get("status") == "passed":
        return
    if run.cfg.local_test:
        _final_local(run)
        return
    cfg = run.cfg
    gate = final_gate.GateConfig(
        cfg.pr, cfg.branch, cfg.required, cfg.tests, cfg.scope, cfg.max_fix, _fixer_check(run),
        _before_gate_tests(run), _gate_resume(run),
    )  # fmt: skip
    fix = _final_fixer(run, cfg.scope)
    hub = run.ports.github(run.work)
    _record_final(run, lambda: final_gate.run_gate(run.work, hub, gate, fix, run.ports.sleep, run.ports.ci))


def _gate_resume(run: _Run) -> Optional[Mapping[str, Any]]:
    """前の起動がテストの前の確かめを照会できずに止まった位置。コミットが動いていれば None（最初の周から回し直す。#5037）。"""
    held = run.state_get("final", None)
    if not isinstance(held, Mapping) or held.get("status") != final_gate.RECHECK_UNREACHABLE:
        return None
    return held if held["head"] == run.work.rev_parse("HEAD") else None


def _final_fixer(run: _Run, scope: Sequence[str], *, local: bool = False) -> Callable[[Sequence[str], int], bool]:
    """最終ゲートの落ちた周で修正担当を起動する関数を返す（起動できれば真）。"""

    def fix(failed: Sequence[str], round_no: int) -> bool:
        _record_phase(run, "final-fix")
        prompt = prompt_decide.final_fix(run.cfg.pr, scope, failed, local=local, promise=_promise(run))
        got = _launch(run, launch.Request("final-fix", participants.FIXER, prompt, f"r{round_no}"))
        if got is not None and prompt_decide.NEEDS_USER in got:
            raise final_gate.GateStopped(NEEDS_HUMAN, NEEDS_USER_RUN)
        return got is not None

    return fix


def _fixer_check(run: _Run) -> final_gate.FixerCheck:
    """最終ゲートが修正を必要としたときに修正担当を確かめる関数を返す。始めに `_ready` で確かめた実行では確かめ直さない。"""
    return lambda: participants.unready_text((participants.FIXER,) if run.resumed_final else ())


def _record_final(run: _Run, gate: Callable[[], dict[str, Any]]) -> None:
    """最終ゲートを回して記録を保存する。止まれば止まった記録を保存して `DriveStopped` にする。"""
    try:
        run.state["final"] = gate()
    except final_gate.GateStopped as exc:
        run.state["final"] = exc.record
        run.save()
        raise DriveStopped(exc.kind, exc.detail) from None
    run.save()


def _final_local(run: _Run) -> None:
    cfg = run.cfg
    scope = tuple(run.state["target_scope"]) or cfg.scope
    found = declared.read_ndf_settings(cfg.repo)
    work_project = found[1] if found is not None and isinstance(found[1], dict) else {}
    gate = local_gate.LocalGateConfig(
        cfg.pr, cfg.branch, scope, cfg.max_fix, cfg.repo, run.ws.root,
        local_gate.total_seconds(work_project, _net(run).limit_minutes), local_gate.suite_seconds(work_project), _fixer_check(run),
        _before_gate_tests(run), _gate_resume(run),
    )  # fmt: skip
    fix = _final_fixer(run, scope, local=True)
    _record_final(run, lambda: local_gate.run_local_gate(run.work, gate, run.state, run.save, fix, run.ports.tests))


def _read_mvv(run: _Run) -> str:
    """提案と計画の指示文に足す MVV の文。MVV を読めなければ、MVV を渡さない提案にならないよう担当の起動前に止める（#4076）。"""
    try:
        snap = mvv.of_base(run.ws.work, run.base_branch, run.base_tip, run.ws.root)
    except mvv.MvvError as exc:
        raise DriveStopped("precondition", str(exc)) from exc
    return prompt_decide.mvv_text(snap)


# 状態を空にするときも引き継ぐ、片付けのための記録（#4566）
KEEP_ON_RESET = (*sorted(workspace.LOG_ONLY_KEYS), "verify_trees")


def _open_done(
    cfg: RunConfig, repo: git.Git, state: dict[str, Any], path: Path, remote: str
) -> tuple[dict[str, Any], Optional[_Fetched], Optional[Finish]]:
    """完了の記録があるときの処理。返すのは (続ける状態, 取得したブランチ, 前回の結果)。

    `--base` の表記だけが違うならブランチを取得し、記録と比べる引数をそろえる。前回の結果を再利用できればその結果
    （`--pushed-out` を書いた結果を重ねたもの）を返す。確かめ直せない記録なら、片付けの記録（`KEEP_ON_RESET`）だけを残して状態を空にする。
    """
    recorded = state["done"].get("args")
    match = _match_of(cfg, recorded, remote)
    fetched = _fetch_if_spelling(cfg, repo, match, remote)
    head = fetched.head if fetched is not None else worktree.fetch_head(repo, cfg.branch)
    accepted = _accepted_args(cfg, recorded, fetched, match)
    reused = _reused(cfg, state, path, head, accepted)
    if reused is not None:
        return state, fetched, _with_pushed(cfg, reused, str(state["done"]["head"]))
    if not _reverify(cfg, state, head, accepted):
        state = {k: state[k] for k in KEEP_ON_RESET if k in state}
    return state, fetched, None


def _open(cfg: RunConfig, ports: Ports, repo: git.Git, root: Path) -> tuple[Optional[_Run], Optional[Finish]]:
    path = store.path_of(root)
    state = store.load(path)
    for kept in local_gate.sweep_verify_trees(repo, state, lambda: store.save(path, state)):
        print(f"ℹ 検証用の作業場所を残した: {kept}", file=sys.stderr)
    remote = repo.remote()
    # `--base` の表記だけが違うときに限り、ブランチの取得を比べる前へ移す（#4634）。1 回の `_open` で多くとも 1 回
    fetched: Optional[_Fetched] = None
    checked = False
    if "done" in state:
        state, fetched, reused = _open_done(cfg, repo, state, path, remote)
        if reused is not None:
            return None, reused
        checked = True
    unfinished = state.get("args") if state.get("branch") == cfg.branch else None
    match = _match_of(cfg, unfinished, remote)
    if not checked:
        fetched = _fetch_if_spelling(cfg, repo, match, remote)
    mismatch = _resume_mismatch(cfg, state, path, _accepted_args(cfg, unfinished, fetched, match))
    if mismatch is not None:
        return None, mismatch
    if "args" in state:
        # 受け入れて続ける状態の記録を今の表記へそろえ、完了の記録（`_done`）の引数と食い違わせない（#4634）
        state.update(base=cfg.base, args=cfg.args())
    runtimes = (*participants.assign(cfg.participants), participants.FIXER)
    if fetched is None:
        try:
            fetched = _fetch_both(cfg, ports, repo)
        except DriveStopped as exc:
            return None, Finish(exc.kind, exc.detail)
    ws = workspace.prepare(repo, cfg.pr, fetched.head, runtimes)
    return _Run(cfg, ports, ws, state, path, fetched.base_branch, fetched.base_tip, fetched.diff_base, pr_head=fetched.head), None


def _with_pushed(cfg: RunConfig, finish: Finish, head: str) -> Finish:
    """完了の結果に、`--pushed-out` を書いた結果を重ねる（書けなければ止める）。"""
    if cfg.pushed_out is None:
        return finish
    try:
        local_gate.write_pushed(cfg.pushed_out, head)
    except final_gate.GateStopped as exc:
        return Finish(exc.kind, exc.detail)
    return finish


def _ready(run: _Run) -> None:
    """提案と計画を流す前に、担当すべてを起動できるかを確かめる。できない担当があれば `precondition` で止める（#3907）。"""
    blocked = participants.unready_text(run.ws.runtimes)
    if blocked is not None:
        raise DriveStopped("precondition", blocked)


def drive(cfg: RunConfig, ports: Optional[Ports] = None) -> Finish:
    """1 回の実行を進める。止まれば `Finish` の `kind` に停止理由の種類を入れて返す（状態ファイルは残す）。

    始めに PR の排他ロックを取り（取れなければ何も変えずに `precondition`）、期限切れの手元の最終ゲートのログを消す。
    """
    repo = git.Git(cfg.repo)
    root = workspace.root_of(repo, cfg.pr)
    held = workspace.hold_pr(root.parent, cfg.pr)
    if held is None:
        return Finish("precondition", workspace.held_elsewhere(cfg.pr))
    try:
        workspace.sweep(repo, root, time.time())
        return _drive_held(cfg, ports if ports is not None else Ports(), repo, root)
    finally:
        held.release()


def _steps(run: _Run) -> None:
    """提案から最終ゲートまで。手元の経路は保護の判定を先に行い、対象範囲が空なら担当を起動せずに最終ゲートへ進む。"""
    run.resumed_final = "final" in run.state
    if run.cfg.local_test:
        if "done" in run.state:
            # 送った SHA を確かめ直す（完了の記録を再利用できなかった。提案と実装は通らない）
            run.state.pop("final", None)
            _final(run)
            return
        if "touched" in run.state:
            _resume_protection(run)
        _init(run)
        if not run.state["target_scope"]:
            run.state.setdefault("items", [])
            run.state.setdefault("skipped", [])
            run.save()
            _final(run)
            return
    if not run.resumed_final:
        _ready(run)
        run.mvv = _read_mvv(run)
    _init(run)
    _plan(run)
    _items(run)
    _final(run)


def _drive_held(cfg: RunConfig, ports: Ports, repo: git.Git, root: Path) -> Finish:
    run, reused = _open(cfg, ports, repo, root)
    if reused is not None:
        reused = _remasked(reused, repo, ports)
        for note in reused.notes:
            print(note, file=sys.stderr)
        return reused
    assert run is not None
    # 前の実行がプロセスごと止まって残した、担当の生の出力を消す（#5037）
    workspace.clear_raw(run.ws.raw, run.ws.worktrees())
    try:
        _read_definition(run)
        _steps(run)
    except (DriveStopped, slots.Stopped) as exc:
        # テストのスロットの待ちの諦めとメモリの停止は、落ちたテストに数えずに停止理由にする（状態ファイルは残す）
        kind, detail = (exc.kind, exc.detail) if isinstance(exc, DriveStopped) else (exc.cause, exc.summary())
        counts = items_decide.counts(run.state["items"]) if "items" in run.state else {}
        return _publish(run, Finish(kind, detail, metrics={**counts, **_step_metrics(run)}))
    finish = _publish(run, _summary(run))
    # 配分の履歴は最終ゲートを通った実行だけを足す（止まった実行は足さない）
    allocation.record_run(run.work, run.state, _now())
    run.state["done"] = _done(run, finish)
    run.state.pop("pushing", None)
    run.save()
    workspace.release(repo, run.ws)
    return _with_pushed(cfg, finish, str(run.state["done"]["head"]))


def _done(run: _Run, finish: Finish) -> dict[str, Any]:
    """完了の記録。手元の経路は最終ゲートの SHA と、テストを打った完了なら識別値と `PATH` の SHA-256 を持つ（#4566）。"""
    final = run.state["final"]
    if not run.cfg.local_test:
        return {"head": run.work.rev_parse("HEAD"), "args": run.cfg.args(), "result": finish.as_json()}
    done = {"head": final["head"], "args": run.cfg.args(), "result": finish.as_json(), "tests": final["tests"]}
    if final["tests"] == "passed":
        done.update(digest=final["digest"], path_digest=local_gate.path_digest())
    return done
