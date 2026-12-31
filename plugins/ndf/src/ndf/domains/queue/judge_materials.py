"""`ndf supervisor` の判断の材料のうち、Issue の一覧・本文・リポジトリの決まりの読み方。

材料にはリポジトリの決まり（フェーズ・本番と宛て先のブランチ・検証ブランチ・承認・リリースの形）を、`ndf run` と同じ読み方
（宛て先のブランチの `.ndf/project.json`。`destination`・`branch_strategy`）で載せる。設定が無ければ無いとわかる値で載せる（#5920）。
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Mapping, Sequence
from datetime import datetime
from typing import Any, Optional

from ndf.adapters.github import Authored
from ndf.core import approval_route, branch_strategy
from ndf.domains.queue.ndf_bug import filed_from
from ndf.domains.queue.scope import INSIDE, is_issue, narrowed
from ndf.domains.queue.shape import (
    OWNED,
    RELEASE_PR,
    VERSIONED,
    handed_issues,
    owned_issues,
    person_held,
    unapproved_issues,
    waiting_checks,
)
from ndf.domains.run import criteria_marks, flow, leftover, start_conditions
from ndf.domains.run.trackers import Tracker, milestone_title

# 判断の AI の回答の形
SCHEMA = "workflow/queue/judge.schema.json"
# 材料の、前の判断から変わっていない行の番号を並べる項目（`judge_diff`）
UNCHANGED = "unchanged"
# 材料の、確かめる環境の項目
ENVIRONMENTS = "verify_environments"
# 材料の、前の判断の後にマージした PR の項目
MERGED_PULLS = "merged_pulls"
# Issue の材料の `run` の、「変更要求」の回答があり直す設計の PR の項目（#7489）
REDESIGN = "redesign"
# 材料に載せる本文の文字数（1 件ごと）。全文は AI が読める
BODY = 300


def head(body: Optional[str]) -> Optional[str]:
    """本文の先頭（材料に載せる分）。本文が無ければ None。"""
    return body[:BODY] if body else None


def open_blockers(issue: Mapping[str, Any]) -> int:
    """Issue の一覧の 1 件の、開いた blocked by の数。"""
    summary = issue.get("issue_dependencies_summary")  # 依存の集計を返さない GitHub（Enterprise Server など）は依存が無いとみなす
    return int(summary["blocked_by"]) if summary else 0


def free_of_blockers(facts: Sequence[Mapping[str, Any]]) -> list[int]:
    """Issue ごとの事実（`Tracker.issue_facts`）のうち、開いていて開いた blocked by が残らない Issue の番号。"""
    return [f["issue"] for f in facts if not f["closed"] and not f["blocked_by"]]


def blocker_pairs(facts: Sequence[Mapping[str, Any]], repo: Optional[str]) -> list[tuple[int, int]]:
    """Issue ごとの事実（`Tracker.issue_facts`）から、同じリポジトリ `repo` の中の、待つ Issue と開いた blocked by の相手の組。"""
    return [(f["issue"], by["number"]) for f in facts for by in f["blocked_by"] if by["repo"] == repo]


def without_blockers(issue: Mapping[str, Any]) -> dict[str, Any]:
    """Issue の一覧の 1 件の、開いた blocked by の数を 0 にした行（読み直して blocked by が残らないと分かった Issue。#6792）。"""
    summary = issue.get("issue_dependencies_summary")
    return {**issue, "issue_dependencies_summary": {**summary, "blocked_by": 0}} if summary else dict(issue)


def sub_issues(issue: Mapping[str, Any]) -> dict[str, int]:
    """Issue の一覧の 1 件の、子の Issue の数（`total`）と、そのうち閉じた数（`completed`）。"""
    summary = issue.get("sub_issues_summary")  # 集計を返さない GitHub では、子の Issue が無いとみなす
    return {k: int(summary[k]) if summary else 0 for k in ("total", "completed")}


def blocking_count(issue: Mapping[str, Any]) -> int:
    """Issue の一覧の 1 件を blocked by に持つ、開いた Issue の数。"""
    summary = issue.get("issue_dependencies_summary")
    return int(summary["blocking"]) if summary else 0


def unmet_text(row: Mapping[str, Any]) -> str:
    """`partial` の記録に残った、満たしていない受け入れ条件を 1 つの文にする。"""
    return " / ".join(row["unmet"])


def repo_rules(project: Mapping[str, Any], base: str) -> dict[str, Any]:
    """宛て先のブランチ `base` の `.ndf/project.json` の中身 `project` から、判断に使うリポジトリの決まり（#5920）。

    `approval.production` は本番ブランチへ入れる前に人の承認が必要か（`ndf run` と同じ判定。明示の設定を先に見て、無いときだけフェーズで決める。`approval_route.production_guarded`）。
    ブランチ戦略の設定が無ければ、宛て先のブランチがそのまま本番へ届き、承認の形とリリースの形は None（設定が無い）。
    設定が壊れていれば、その理由を `error` に書き、承認が必要とし、ほかは設定が無いときと同じ値にする（判断を止めない）。"""
    phase = branch_strategy.project_phase(project)
    rules: dict[str, Any] = {
        "phase": phase,
        "base": base,
        "production": base,
        "verify": [],
        "approval": {"production": True, "target": None, "via": None},
        "release": None,
        # 説明責任のある所の設定（パス・統制の名前・オーナーの部門）。課題発見の起票を部門の判断で止めるのに使う（#6304・#6602）
        "accountability": list(project["accountability"]) if "accountability" in project else [],
    }
    try:
        rules["approval"]["production"] = approval_route.production_guarded(dict(project))
        if branch_strategy.SECTION not in project:
            return rules
        strategy = branch_strategy.of_project(project)
    except branch_strategy.StrategyError as exc:
        return {**rules, "error": f"{branch_strategy.SECTION} の設定が壊れている: {exc.reason}"}
    route = branch_strategy.route_of(strategy)
    section = strategy.section
    rules.update(
        production=strategy.production,
        verify=[t["branch"] for t in strategy.verify_branches],
        approval={**rules["approval"], "target": section["approval"]["target"], "via": strategy.approval_via},
        release={
            "form": section["release"]["form"],
            "strategy": strategy.release_strategy,
            VERSIONED: route.bump,
            RELEASE_PR: route.release_pr,
        },
    )
    return rules


def release_disabled(judged: Mapping[str, Any]) -> bool:
    """判断の材料のリポジトリの決まりで、版上げの PR を作らない（リリースの形が無い・`release_pr` が偽）か。決まりが無ければ偽（#6010）。"""
    if "rules" not in judged:
        return False
    form = judged["rules"].get("release")
    return form is None or not form[RELEASE_PR]


def held_issues(entry: Mapping[str, Any], numbers: Sequence[int]) -> dict[str, list[int]]:
    """開いている Issue `numbers` のうち流せないものを、理由ごと（範囲の外・ほかのマシンのロック・blocked by・オーガナイザーへ渡している運用の Issue・人が保留した Issue・ほかの計画が受け持つ Issue）に分ける（#6155・#7175・#6986）。

    1 つの Issue は最初に当たった理由にだけ入る。範囲でも担当者でも絞っていなければ（`scope.narrowed`）、範囲の外は無い。"""
    limited = narrowed(entry)
    inside, locked, blocked = set(entry[INSIDE]), {lk["issue"] for lk in entry["locked"]}, set(entry["blocked"])
    gated = waiting_checks(entry)
    tests = {
        "outside": lambda n: (limited and n not in inside) or n in gated,
        "locked": locked.__contains__,
        "blocked": blocked.__contains__,
    }
    tests["handed"] = set(handed_issues(entry)).__contains__
    tests["person_held"] = person_held(entry).__contains__
    if others := owned_issues(entry):  # ほかの計画が受け持つ間は流せない（#7877）
        tests[OWNED] = others.__contains__
    if unapproved := unapproved_issues(entry):  # 承認の後に計画が続きから流すので、判断へ渡さない（#7680）
        tests["unapproved"] = unapproved.__contains__
    held: dict[str, list[int]] = {reason: [] for reason in tests}
    for n in numbers:
        reason = next((r for r, test in tests.items() if test(n)), None)
        if reason is not None:
            held[reason].append(n)
    return held


def changed_after(row: Mapping[str, Any], since: Optional[str]) -> bool:
    """Issue の一覧の 1 件が時刻 `since`（ISO 8601）以後に変わったか。`since` か `updated_at` が無ければ変わったとみなす。
    どちらも秒までなので、`since` と同じ秒に変わったものも含める（判断を始めた秒に作られた Issue を落とさない。#6231）。"""
    if since is None or not row.get("updated_at"):
        return True
    return datetime.fromisoformat(str(row["updated_at"])) >= datetime.fromisoformat(since)


def _verifying_row(issue: Mapping[str, Any], row: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """`ndf run` の進み具合の行 `row` から、Issue の確かめ待ちの行。確かめ待ちでなければ None。`progress` は確かめが済んだときの `## 進行`。

    本文の `## 着手の条件` が揃った Issue（ラベル `ndf: waiting` が外れた）は、確かめを行う `ndf run` で流すので確かめ待ちにしない（#6154）。
    設計に「変更要求」の回答がある Issue も、設計を直すので確かめ待ちにしない。`## 進行` に写った回答は確かめの結果でない（#7489）。"""
    if row["result"] != flow.PARTIAL or start_conditions.conditions_settled(issue["body"], (label["name"] for label in issue["labels"])):
        return None
    if criteria_marks.redesign_of(issue["body"]) is not None:
        return None
    progress = leftover.progress_of(issue["body"])
    waits = leftover.waits(row, issue["body"])
    if not waits and (not progress or row.get(leftover.CODE)):
        return None
    return {"issue": issue["number"], "reason": unmet_text(row), "progress": None if waits else progress}


def has_check_result(row: Mapping[str, Any]) -> bool:
    """確かめ待ちの行（`_verifying_row`）に、確かめの結果が書かれているか。"""
    return bool(row["progress"])


def _checks_left(issue: Mapping[str, Any], row: Mapping[str, Any]) -> bool:
    """`ndf run` の進み具合の行 `row` から、Issue がマージ済みで `check:`・`human:` などの確かめだけを残すか（#6117）。

    確かめ待ち（`_verifying_row`）でも、回答の無い `decide:`（設計の承認を含む）か、コードの作業（承認の後に作る行）が残れば偽。
    承認の前の設計を前提に、後の Issue の作りを流さないためである（#6779）。"""
    if _verifying_row(issue, row) is None:
        return False
    return not leftover.code_left(row) and not leftover.decision_waits(row["unmet"], issue["body"])


def _with_checks_left(near: Sequence[Mapping[str, Any]], read_progress: Callable[[list[int]], Sequence[Mapping[str, Any]]]) -> set[int]:
    """Issue `near` のうち、マージ済みで確かめだけが残るもの（`_checks_left`）の番号。進み具合の行が無いものは含めない。"""
    by_number = {i["number"]: i for i in near}
    rows = {int(r["name"][1:]): r for r in read_progress(sorted(by_number))}
    return {n for n, issue in by_number.items() if n in rows and _checks_left(issue, rows[n])}


def blocked_issues(
    issues: Tracker, opened: Sequence[Mapping[str, Any]], read_progress: Callable[[list[int]], Sequence[Mapping[str, Any]]]
) -> list[int]:
    """開いている Issue `opened` のうち、開いた blocked by を待つもの。`issues` は Issue の管理先のアダプター。

    相手がすべて、マージ済みで確かめだけが残る同じリポジトリの Issue（`_checks_left`）なら待たない。確かめに後の Issue が必要なことがあり、
    待ち合うためである（#6117）。`read_progress` は番号を渡して `ndf run` の進み具合の行を読む。読めない相手があれば待つ。"""
    counts = {i["number"]: open_blockers(i) for i in opened if open_blockers(i) > 0}
    if not counts:
        return []
    blockers = {int(n): [] for n in counts} | {f["issue"]: f["blocked_by"] for f in issues.issue_facts(list(counts))}
    named = {b["number"] for by in blockers.values() for b in by if b["repo"] == issues.repo}
    merged = _with_checks_left([i for i in opened if i["number"] in named], read_progress)

    def waits(number: int) -> bool:
        passed = [b for b in blockers[number] if b["repo"] == issues.repo and b["number"] in merged]
        return len(passed) < counts[number]

    return [n for n in counts if waits(n)]


def sorted_issues(
    entry: Mapping[str, Any], listed: Sequence[Mapping[str, Any]], progress: Sequence[Mapping[str, Any]], stocktake: bool
) -> tuple[list[dict[str, Any]], dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """開いている Issue の一覧 `listed` を、Issue の材料・流せない Issue（理由ごとの番号と件数）・確かめ待ち・ほかのリポジトリが起票した Issue に分ける。
    棚卸しの周（`stocktake`）は流せない Issue も材料に入れ、本文の先頭をどの Issue にも付ける（`open_issues`）。"""
    held = {} if stocktake else held_issues(entry, [r["number"] for r in listed if is_issue(r)])
    since = None if stocktake or entry["last"] is None else entry["last"]["at"]
    kept = {n for numbers in held.values() for n in numbers}
    opened, verifying, foreign = open_issues(listed, progress, kept, since)
    return opened, {**held, "count": len(kept)}, verifying, foreign


def _run_material(issue: Mapping[str, Any], row: Mapping[str, Any]) -> dict[str, Any]:
    """`ndf run` の進み具合の行 `row` から、Issue の材料に入れる結果・PR・残り。設計に「変更要求」の回答があれば、その設計も入れる。"""
    run = {"result": row["result"], "pr": row["pr"], **{k: row[k] for k in ("unmet", leftover.CODE) if k in row}}
    if row["result"] == flow.PARTIAL and (design := criteria_marks.redesign_of(issue["body"])) is not None:
        run[REDESIGN] = design
    return run


def open_issues(
    opened: Sequence[Mapping[str, Any]],
    progress: Sequence[Mapping[str, Any]],
    held: Collection[int] = (),
    since: Optional[str] = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """開いている Issue の一覧 `opened` から、Issue の材料・確かめ待ち（`verifying`）・ほかのリポジトリが起票した Issue（`foreign`）。

    材料には流せない Issue `held` を入れず、本文の先頭は時刻 `since`（前の判断）の後に変わった Issue だけに付ける（#6155）。
    `progress` はリポジトリの `ndf run` の進み具合の行（`report.progress_rows`）。残りにコードの作業がある `partial` と、マージの後に
    受け入れ条件が書き換えられた `partial` は、流し直せるので確かめ待ちに入れない（`leftover.waits`。#6059）。流し直せる `partial` は、
    前の判断の後に終わっていれば、本文が変わっていなくても本文の先頭を付ける（判断が残りを流すかを決める材料。#6557）。"""
    rows = {int(r["name"][1:]): r for r in progress}
    issues: list[dict[str, Any]] = []
    verifying: list[dict[str, Any]] = []
    foreign: list[dict[str, Any]] = []
    for i in opened:
        if not is_issue(i):
            continue
        labels = [label["name"] for label in i["labels"]]
        authored = Authored.from_rest(i)
        item = {
            "number": i["number"],
            "title": i["title"],
            "author": authored.author,
            "author_association": authored.association,
            "labels": labels,
            "milestone": milestone_title(i),
            "body": head(i["body"]) if changed_after(i, since) else None,
            "progress": leftover.progress_of(i["body"]),
            "blocked_by": open_blockers(i),
            "sub_issues": sub_issues(i),
        }
        if (filer := filed_from(labels)) is not None:  # ほかのリポジトリが NDF の不具合として起票した Issue（#5897）
            foreign.append({"issue": i["number"], "from": filer, "at": i["created_at"]})
        row = rows.get(i["number"])
        if row is not None:
            item["run"] = _run_material(i, row)
            if (found := _verifying_row(i, row)) is not None:
                verifying.append(found)
            elif row["result"] == flow.PARTIAL and changed_after(row, since):
                item["body"] = head(i["body"])
        if i["number"] not in held:
            issues.append(item)
    return issues, verifying, foreign
