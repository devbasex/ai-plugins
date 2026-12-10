"""工程「実装」の単位の経路が読む受け入れ条件の数・条件一覧のハッシュ値・確認の記録（#4735 の決定 10）。

要求仕様書を持つモードは要求仕様書から条件を数え、`legacy-refactor` は Issue の本文から数える。`ndf.progress.units_invoke` が
開始前の確かめ・打ち直し・スプリントの PR の前の全件の確認で使う（`units_invoke` の行数の上限のため分けた）。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Optional

from ndf.adapters import github
from ndf.adapters.git import Git
from ndf.core import branch_strategy, issue_body, places, requirements_docs, tracker
from ndf.core.plan import inputs_decide
from ndf.core.plan.cli import CriteriaStopped
from ndf.core.plan.review_units_decide import PlanDoc, Unit, UnitsUnreadable, lineup, with_checked_digests
from ndf.core.requirements_decide import Doc, RequirementsError, needs_requirements
from ndf.progress import tickets_port
from ndf.progress.plan_runs import StageRun, UnitsStopped


def mode_of(run: StageRun) -> str:
    """工程の入力のモード（無ければ空。空は要求仕様書を持つモードとして扱う）。"""
    held = run.inputs["mode"] if "mode" in run.inputs else ""
    return held if isinstance(held, str) else ""


def run_of(run: StageRun) -> str:
    """工程の入力の実行を指す値（文脈の `run`。旧いステートマシンは ID から導いた値が入る）。無ければ止める。"""
    held = run.inputs["run"] if "run" in run.inputs else None
    if not isinstance(held, str) or not held:
        raise UnitsStopped("precondition", "工程の入力に実行を指す値（run）が無く、受け入れ条件の確認の記録を単位とスプリントで結べない")
    return held


def requirements(g: Git, remote: str, issues: Sequence[int], root: Path) -> dict[int, Doc]:
    """Issue ごとの要求仕様書（起点は設定のスプリントの PR のマージ先）。読めなければ要求仕様書の読み出しと同じ停止理由で止める。"""
    try:
        return _found(g, remote, issues, root)
    except RequirementsError as exc:
        raise UnitsStopped(exc.cause, exc.detail) from None


def _found(g: Git, remote: str, issues: Sequence[int], root: Path, ref: Optional[str] = None) -> dict[int, Doc]:
    """`requirements` の読み出し。`ref` を渡せばそのコミットのツリーだけを読む。読めなければ `RequirementsError`。"""
    try:
        base = branch_strategy.load(root).pr_target("sprint")
    except branch_strategy.StrategyError as exc:
        raise RequirementsError("precondition", f"要求仕様書を読む起点を決められない: {exc.reason}") from None
    docs = requirements_docs.find(issues, ref=ref, root=root, git=g, repo=g.remote_repo(remote), base=base, remote=remote)
    return {doc.issue: doc for doc in docs}


def requirement_counts(root: Path, issues: Sequence[int], mode: str, ref: Optional[str]) -> Optional[dict[int, int]]:
    """`ndf plan units` が使う受け入れ条件の数（`ndf.cli.PARTS` が渡す）。工程「実装」と同じ読み出しで要求仕様書から数える。

    要求仕様書を持たないモード（`legacy-refactor`）は None で、呼び手が Issue の本文から数える。管理先が Redmine なら、呼び手は
    チケットを読めないので、ここでチケットの本文から数えて返す（#5418）。
    """
    if not needs_requirements(mode):
        main = tracker.redmine_main(root)
        return None if main is None else _ticket_counts(main, issues)
    g = Git(root)
    try:
        docs = _found(g, g.remote(), issues, root, ref)
    except RequirementsError as exc:
        hint = "。モードが legacy-refactor なら --mode legacy-refactor を渡す" if not mode and exc.cause == "incomplete" else ""
        raise CriteriaStopped(exc.cause, exc.detail + hint, exc.gaps) from None
    return doc_counts(docs)(issues)


def _ticket_counts(main: Path, issues: Sequence[int]) -> dict[int, int]:
    """チケットの本文の受け入れ条件の数。読めない番号があれば `CriteriaStopped`。"""
    try:
        bodies = issue_body.body_store(main, tickets_port.tickets().ticket_io).read_many(issues)
    except tickets_port.FAILURES as exc:
        raise CriteriaStopped(tickets_port.stop_kind(exc), f"チケットの本文を読めない: {exc}") from None
    unread = [n for n in issues if bodies[n] is None]
    if unread:
        raise CriteriaStopped("precondition", f"チケット {', '.join(f'#{n}' for n in unread)} の本文を読めない")
    return {n: _body_count(bodies[n]) for n in issues}


def read_units(g: Git, remote: str, plans: Sequence[PlanDoc], issues: Sequence[int], mode: str, root: Path) -> tuple[Unit, ...]:
    """受け入れ条件の数と条件一覧のハッシュ値を要求仕様書から作り、すべての実装計画の表を読む。

    `legacy-refactor` は要求仕様書を持たないので、今までどおり Issue の本文から数だけを数え、ハッシュ値の行を求めない。"""
    digests: Optional[dict[int, str]] = None
    if needs_requirements(mode):
        docs = requirements(g, remote, issues, root)
        counts = {n: len(docs[n].criteria) for n in issues}
        digests = {n: docs[n].criteria_digest for n in issues}
    else:
        counts = body_counts(g, remote, root)(issues)
    try:
        return lineup(plans, counts, issues, digests)
    except UnitsUnreadable as exc:
        raise UnitsStopped("invalid", "実装計画のレビューの単位を読めない: " + "; ".join(exc.reasons)) from None


def _body_count(body: Optional[str]) -> int:
    """Issue の本文の受け入れ条件の数（`legacy-refactor` の数え方）。本文が無ければ 0。"""
    return len(inputs_decide.criteria(body)) if body is not None else 0


def count_sprint_criteria(g: Git, remote: str, issues: Sequence[int], main: Path) -> dict[int, int]:
    """Issue の本文の受け入れ条件の数（要求仕様書を持たない `legacy-refactor`）。本文は数えるためだけに使い、ほかへ渡さない。

    `main` はメインディレクトリ。管理先が Redmine ならチケットの本文から数え、読めないチケットを 0 件と数えずに止める（#5418）。"""
    if tracker.kind_of(main) == tracker.REDMINE:
        try:
            return _ticket_counts(main, issues)
        except CriteriaStopped as exc:
            raise UnitsStopped(exc.kind, str(exc)) from None
    bodies = issue_body.GitHubBodies(github.GitHub(g.remote_repo(remote), github.client())).read_many(issues)
    return {n: _body_count(bodies[n]) for n in issues}


def body_counts(g: Git, remote: str, root: Path) -> Callable[[Sequence[int]], dict[int, int]]:
    """Issue かチケットの本文の受け入れ条件の数を数える（要求仕様書を持たない `legacy-refactor` の `doc_counts`）。"""
    return lambda issues: count_sprint_criteria(g, remote, issues, places.main_dir(root))


def doc_counts(docs: Mapping[int, Doc]) -> Callable[[Sequence[int]], dict[int, int]]:
    """要求仕様書の受け入れ条件の数を数える（`units_invoke._units_from_files` の `counted`）。"""
    return lambda issues: {n: len(docs[n].criteria) for n in issues}


def checked_digests(plans: Sequence[PlanDoc], units: Sequence[Unit], issues: Sequence[int], docs: Mapping[int, Doc]) -> tuple[Unit, ...]:
    """単位のファイルの並びを、実装計画のハッシュ値の行と「単位の外」の行で確かめ、単位に条件一覧のハッシュ値を持たせる。"""
    counts = {n: len(docs[n].criteria) for n in issues}
    digests = {n: docs[n].criteria_digest for n in issues}
    try:
        return with_checked_digests(plans, units, counts, issues, digests)
    except UnitsUnreadable as exc:
        raise UnitsStopped("invalid", "実装計画のレビューの単位を読めない: " + "; ".join(exc.reasons)) from None


def stale_digests(g: Git, units: Sequence[Unit]) -> bool:
    """`units.json` の単位が持つ条件一覧のハッシュ値が、今の要求仕様書の値と違うか。値を持たない並びは読まない。"""
    held = {issue: digest for unit in units for issue, digest in unit.digests}
    if not held:
        return False
    docs = requirements(g, g.remote(), sorted(held), g.toplevel())
    return any(docs[issue].criteria_digest != digest for issue, digest in held.items())


def _recorded_bodies(sprint: Path, repo: str, issues: Sequence[int]) -> Mapping[int, Optional[str]]:
    """確認の記録を持つ本文。管理先が Redmine なら、キーの無い worker が手元に残した記録を重ねたチケットの本文（#5418）。"""
    main = tracker.redmine_main(sprint)
    if main is not None:
        return tickets_port.tickets().acceptance_bodies(main, issues)
    return issue_body.GitHubBodies(github.GitHub(repo, github.client())).read_many(issues)


def all_recorded(run: StageRun, sprint: Path, remote: str, repo: str) -> None:
    """すべての単位のマージの後に、全 Issue の全条件を、Issue の本文の 1 回の照会で実際の記録と照らす。

    `sprint` はスプリントの作業場所、`repo` は選んだリモートの `<所有者>/<リポジトリ>`。単位の外の条件や、飛ばしたマージ済みの
    単位の条件に記録が無ければ、条件を挙げて `incomplete` で止める。区分 `リリース後` の行は検証の結果が無くても記録ありに数える。
    `legacy-refactor` は要求仕様書も本文も読まない。"""
    if not needs_requirements(mode_of(run)):
        return
    run_mark = run_of(run)
    issues = sorted({int(n) for n in run.inputs["issues"]})
    docs = requirements(Git(sprint), remote, issues, sprint)
    got = _recorded_bodies(sprint, repo, issues)
    left: list[str] = []
    for issue in issues:
        doc, body = docs[issue], got[issue]
        table = inputs_decide.read_tables(body).get((run_mark, doc.path)) if body is not None else None
        counted = inputs_decide.counted(table, [(c.number, c.digest) for c in doc.criteria])
        left += [f"#{issue}:{c.number}" for c in doc.criteria if c.number not in counted]
    if left:
        detail = (
            f"スプリントの PR の前に、実行 {run_mark} の確認の区分の記録が無い受け入れ条件がある: {'・'.join(left)}。"
            "実装が要る条件は新しい名前の単位に割り当て、要らない条件は確かめ直して `ndf loop acceptance record` で書いてから打ち直す"
        )
        raise UnitsStopped("incomplete", detail)
