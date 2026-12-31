"""対象のチケットの抽出条件（`issues.redmine.filter`）を、Redmine を走査して決める（`ndf tickets scan`。#7179）。

手がかり（`clues`）を集め、見本と一覧を上限まで読み、候補を選び（`scan_rules`）、今の条件との違いと一緒に報告する。
Redmine は読むだけで、チケットを変えない。条件に当たるかの判定は `read.fits_filter` だけが持つ。

- 読むページ数は、方針 `tickets.scan` の `pages` を合計の上限にする（`_Reader`）
- 設定へ書くのは求められたときだけで、人が書いた条件（走査が書いたハッシュと合わない条件）は、人の求め（`replace`）が無ければ変えない
- 候補が割れて決められなければ、`ndf ask` の質問を 1 回だけ出す。例（題）は報告と質問だけに出し、設定には書かない
"""

from __future__ import annotations

import json
import os
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, NamedTuple, Optional

from ndf.contracts import limits
from ndf.core import places, tracker
from ndf.core.tracker import FILTER_KEY, ConfigError, Ticket
from ndf.domains.tickets import clues, read, scan_rules, ticket_filter
from ndf.domains.tickets.context import TicketsContext
from ndf.domains.tickets.scan_rules import Candidate, Doc, Picked, Pool

SOURCE = "ndf-ask:ticket-filter"
COMMAND = "ndf tickets scan"
# 質問で、どの候補も選ばない選択肢の名前
LATER = "今は決めない"
# 報告と質問に出す例の件数と、質問に出す候補の数
EXAMPLES, CHOICES = 3, 3
# 一覧ごとに読むページ数。合計の上限は `_Reader` が守る
_LIST_PAGES, _CURRENT_PAGES = 3, 2
# 設定のプロジェクトの外の見本を対象に入れるプロジェクトの数
_EXTRA_PROJECTS = 3

Json = dict[str, Any]


class Want(NamedTuple):
    """打った人の求め。`pick` は候補の名前（質問への回答）、`replace` は人が書いた条件も書き換えるか。"""

    write: bool = False
    replace: bool = False
    pick: Optional[str] = None


@dataclass
class _Reader:
    """チケットの一覧を、合わせて `left` ページまで読む。`complete` は、読んだ一覧をどれも読み切ったか。"""

    ctx: TicketsContext
    left: int
    tickets: int = 0
    pages: int = 0
    complete: bool = True

    def _take(self, rule: Optional[ticket_filter.TicketFilter], params: Mapping[str, str], pages: int) -> read.Capped:
        got = read.capped_tickets(self.ctx, rule, params, min(pages, self.left))
        self.left -= got.pages
        self.pages += got.pages
        self.tickets += len(got.tickets)
        return got

    def named(self, rule: Optional[ticket_filter.TicketFilter], query: Mapping[str, str]) -> list[Ticket]:
        """番号で照会する 1 ページ。"""
        return self._take(rule, query, 1).tickets

    def recent(self, rule: ticket_filter.TicketFilter, status: str, pages: int) -> list[Ticket]:
        """状態が `status` のチケットを、新しく変わった順に `pages` ページまで。"""
        got = self._take(rule, read.recent_query(status), pages)
        self.complete = self.complete and got.complete
        return got.tickets


@dataclass(frozen=True)
class Found:
    """走査の結果。`current` は今の条件に当たる開いたチケットで、`listed` は番号ごとの読んだチケット。"""

    picked: Picked
    pool: Pool
    current: frozenset[int]
    listed: Mapping[int, Ticket]
    metrics: Json
    warnings: list[str] = field(default_factory=list)


# --- 読む ---


def _project_row(number: int, name: Optional[str], include: bool) -> Json:
    return {"id": number, **({} if name is None else {"name": name}), "include_subprojects": include}


def _project_filter(ctx: TicketsContext, samples: Sequence[Ticket], inside: set[int]) -> Doc:
    """プロジェクトの条件。設定のプロジェクトは起票先なので必ず入れ、見本の多くが外にあれば、見本の多いプロジェクトを足す。"""
    mine = read.project_id(ctx)
    names = {int(t.project_id): t.raw["project_name"] for t in samples if t.project_id is not None}
    projects = [_project_row(mine, names.get(mine), ctx.cfg.include_subprojects)]
    outside = Counter(int(t.project_id) for t in samples if int(t.number) not in inside and t.project_id is not None)
    covered = len(inside)
    for number, count in outside.most_common(_EXTRA_PROJECTS):
        if covered >= scan_rules.HIT * len(samples):
            break
        projects.append(_project_row(number, names[number], False))
        covered += count
    return {ticket_filter.PROJECTS: projects}


def _without_leaks(pool: Pool) -> Pool:
    """プロジェクトの名前が設定に書けないものなら外す。"""
    rows = [{k: v for k, v in p.items() if k != "name" or not pool.leaks(str(v))} for p in pool.base[ticket_filter.PROJECTS]]
    return pool._replace(base={ticket_filter.PROJECTS: rows})


def _read_samples(reader: _Reader, numbers: Sequence[int]) -> tuple[list[Ticket], set[int]]:
    """見本のチケット（新しいものから 1 ページ分）と、そのうち設定のプロジェクトの中のものの番号。"""
    query = next(read.number_queries(numbers), None)
    if query is None:
        return [], set()
    samples = reader.named(None, query)
    return samples, {int(t.number) for t in reader.named(read.WHOLE, query)} if samples else set()


def _read_pool(ctx: TicketsContext, reader: _Reader, numbers: Sequence[int]) -> Pool:
    samples, inside = _read_samples(reader, numbers)
    base = _project_filter(ctx, samples, inside)
    rule = scan_rules.rule_of(base)
    opened = reader.recent(rule, "open", _LIST_PAGES)
    closed = reader.recent(rule, "closed", _LIST_PAGES)
    known = set(numbers)
    added = {p["id"] for p in base[ticket_filter.PROJECTS][1:]}
    own = {int(t.number): t for t in samples if int(t.number) in inside or t.project_id in added}
    own.update({int(t.number): t for t in (*opened, *closed) if int(t.number) in known})
    others = tuple(t for t in closed if int(t.number) not in known)
    return _without_leaks(Pool(base, tuple(own.values()), others, tuple(opened), len(own.keys() | {int(t.number) for t in samples})))


def _current_open(ctx: TicketsContext, reader: _Reader, pool: Pool) -> list[Ticket]:
    """今の条件に当たる開いたチケット。プロジェクトの条件が同じなら、読んだ一覧を使う。"""
    now = ctx.filter or read.WHOLE
    projects = now.projects or (ticket_filter.Project(read.project_id(ctx), ctx.cfg.include_subprojects),)
    same = projects == scan_rules.rule_of(pool.base).projects
    listed = pool.opened if same else reader.recent(now, "open", _CURRENT_PAGES)
    return [t for t in listed if read.fits_filter(now, t)]


def look(ctx: TicketsContext) -> Found:
    """手がかりを集め、一覧を上限まで読み、条件を選ぶ。読めるチケットが 1 件も無ければ `ConfigError`。"""
    hints = clues.collect_clues(ctx.main, ctx.cfg)
    reader = _Reader(ctx, int(limits.value(clues.LIMIT, "pages")))
    pool = _read_pool(ctx, reader, hints.numbers)
    if not pool.everyone():
        raise ConfigError(f"issues.redmine.project の {ctx.cfg.project} に読めるチケットが 1 件も無いので、抽出条件を決められない")
    now = _current_open(ctx, reader, pool)
    names = {t.raw["project_name"] for t in pool.everyone() if t.project_id == read.project_id(ctx)} - {None}
    picked = scan_rules.choose_filter(pool, hints, {ctx.cfg.project, *names})
    warnings = list(hints.unread)
    if len(pool.base[ticket_filter.PROJECTS]) > 1:
        warnings.append("見本の多くが設定の project の外にある。起票先の project が正しいかを確かめる")
    if not reader.complete:
        warnings.append("読む上限に達したので、新しいチケットだけで比べた。件数と違いは読めた範囲のもの")
    metrics = {"samples": pool.total, "tickets": reader.tickets, "pages": reader.pages, "complete": reader.complete, "weak": picked.weak}
    listed = {int(t.number): t for t in (*now, *pool.everyone())}
    return Found(picked, pool, frozenset(int(t.number) for t in now), listed, metrics, warnings)


# --- 報告 ---


def _ticket_example(t: Ticket) -> Json:
    return {"number": int(t.number), "subject": t.subject}


def _ticket_examples(found: Found, numbers: Sequence[int]) -> list[Json]:
    return [_ticket_example(found.listed[n]) for n in numbers[:EXAMPLES]]


def candidate_row(found: Found, c: Candidate) -> Json:
    """候補 1 つの、当たる割合・件数・例。"""
    read_all = {int(t.number) for t in found.pool.everyone()}
    return {
        "name": c.label,
        "filter": c.doc,
        "samples_matched": c.own,
        "sample_rate": round(c.rate, 3),
        "others_matched": c.others,
        "open_matched": len(c.opened),
        "matching": _ticket_examples(found, sorted(c.opened or c.hits, reverse=True)),
        "missing": _ticket_examples(found, sorted(read_all - c.hits, reverse=True)),
    }


def choice_reason(found: Found, c: Candidate) -> str:
    """選んだ理由。設定に残るので、チケットの題・本文・人の名前を入れない。"""
    if not c.total:
        return f"{c.label}で決めた。見本のチケットが無く、リポジトリの名前と README だけで選んだので、根拠が弱い"
    few = "。見本が少ないので、根拠が弱い" if found.picked.weak else ""
    return (
        f"{c.label}で決めた。過去の PR・コミット・ブランチが指すチケット {c.total} 件のうち {c.own} 件が当たり、"
        f"見本でない閉じたチケット {len(found.pool.others)} 件のうち {c.others} 件が当たる{few}"
    )


def difference(found: Found, c: Candidate) -> Json:
    """今の条件（無ければ設定のプロジェクトの全部）から変えると、増える・減る開いたチケット。"""
    more, less = sorted(c.opened - found.current, reverse=True), sorted(found.current - c.opened, reverse=True)
    return {
        "added": len(more),
        "removed": len(less),
        "added_examples": _ticket_examples(found, more),
        "removed_examples": _ticket_examples(found, less),
    }


# --- 決める・書く ---


def _filter_now(ctx: TicketsContext) -> Optional[Mapping[str, Any]]:
    return next(iter(tracker.written_filter(ctx.main)), None)


def by_hand(ctx: TicketsContext) -> bool:
    """今の条件を人が書いたか。"""
    now = _filter_now(ctx)
    return now is not None and not ticket_filter.by_scan(now)


def options_of(found: Found) -> tuple[Candidate, ...]:
    """人に聞く候補（点の高い順に `CHOICES` 個まで）。"""
    return found.picked.options[:CHOICES]


def write_filter(ctx: TicketsContext, found: Found, c: Candidate) -> bool:
    """選んだ条件を `.ndf/project.json` に書く。今の条件と同じなら書かずに偽。"""
    from ndf.core import branch_strategy as bs
    from ndf.domains.project import strategy_write
    from ndf.domains.project.items import obj

    now = _filter_now(ctx)
    digest = ticket_filter.conditions_digest(c.doc)
    if now is not None and ticket_filter.conditions_digest(now) == digest:
        return False
    decided = {"on": date.today().isoformat(), "reason": choice_reason(found, c), "matched": len(c.opened), ticket_filter.SCAN: digest}
    doc = {**c.doc, ticket_filter.DECIDED: decided}
    scan_rules.rule_of(doc)

    def plan() -> strategy_write.WritePlan:
        project = obj(strategy_write.read_decl_file(ctx.main / places.file_relpath("project")))
        issues = dict(project["issues"])
        issues["redmine"] = {**issues["redmine"], "filter": doc}
        return strategy_write.plan_files(ctx.main, {bs.PROJECT_FILE: {**project, "issues": issues}}, plan)

    try:
        strategy_write.commit_plan(ctx.main, plan(), None)
    except strategy_write.WriteError as exc:
        raise ConfigError(f"抽出条件（{FILTER_KEY}）を書き込めない: {exc}") from None
    return True


# --- 質問 ---


def _filter_question(ctx: TicketsContext, found: Found, evidence: str) -> Json:
    rows = [candidate_row(found, c) for c in options_of(found)]
    now = "今の抽出条件のまま動く" if ctx.filter else "設定のプロジェクトの全部のチケットを対象にして動く"
    findings = [
        f"{r['name']}: 見本 {found.pool.total} 件のうち {r['samples_matched']} 件、ほかの閉じたチケットの {r['others_matched']} 件、"
        f"開いたチケットの {r['open_matched']} 件が当たる。当たる例: {_said(r['matching'])}。外れる例: {_said(r['missing'])}"
        for r in rows
    ]
    why = "見本に最もよく当たり、ほかのチケットに当たりにくい" if found.pool.total else "リポジトリの名前か README の語に合う"
    options = [
        {"label": r["name"], "changes": f"開いたチケット {r['open_matched']} 件だけを、このリポジトリの計画と棚卸しの対象にする"}
        for r in rows
    ]
    return dict(
        source=SOURCE,
        question="Redmine のどのチケットを、このリポジトリの対象にするか",
        premise="このリポジトリの Issue は Redmine のチケットで管理している。どのチケットをこのリポジトリの仕事として扱うかを決める条件の話",
        problem=f"決まるまで、{now}",
        to_decide="どの条件に当たるチケットを、このリポジトリの対象にするか。決まると、当たるチケットだけを計画と棚卸しで扱える",
        findings=findings,
        evidence=[dict(kind="output", ref=evidence, command=COMMAND, note="候補ごとの割合・件数・例")],
        options=[*options, {"label": LATER, "changes": f"設定を変えない。{now}"}],
        recommendation=dict(option=rows[0]["name"], reason=f"{why}候補である"),
        reversible=f"いつでも変えられる。`{COMMAND} --write --pick <候補の名前>` で選び直す",
        asks_for="choice",
        target=dict(kind="inline", place=places.file_relpath("project"), title=f"対象のチケットの抽出条件（{FILTER_KEY}）"),
        happens_next=f"選んだ候補の条件を設定に書き、当たるチケットだけを計画と棚卸しの対象にする。「{LATER}」なら設定を変えない",
    )


def _said(rows: Sequence[Json]) -> str:
    return "、".join(f"{tracker.ticket_ref(r['number'])}「{r['subject']}」" for r in rows) or "無し"


def _asked_before(ctx: TicketsContext, labels: set[str]) -> Optional[Json]:
    """同じ選択肢で前に出した質問（取り下げたものを除く）。"""
    from ndf.domains.ask import files, store

    folder = places.resolve("ndf-ask", ctx.main)
    asked = store.questions(folder, True) if folder.is_dir() else []
    same = [q for q in asked if q["source"] == SOURCE and q["repo"] == str(ctx.main) and {o["label"] for o in q["options"]} == labels]
    return next((q for q in reversed(same) if q["state"] != files.RETRACTED), None)


class Asked(NamedTuple):
    """質問の結果。`answer` は前に出した同じ質問への回答の選択肢、`next` は回答を待つコマンド。"""

    summary: str
    answer: Optional[str] = None
    metrics: Json = {}
    next: Optional[Json] = None


def ask_once(ctx: TicketsContext, found: Found) -> Asked:
    """候補を選ぶ質問を出す。同じ選択肢の質問を前に出していれば、出し直さずにその状態を返す。"""
    from ndf.domains.ask import shape, window

    before = _asked_before(ctx, {LATER, *(c.label for c in options_of(found))})
    if before is not None:
        answer = before["answer"]["option"] if before.get("answer") else None
        return Asked(f"質問 {before['id']} を前に出している", answer, {"question": before["id"]})
    path = read.owner_only_dir(ctx, "scan") / "report.json"
    rows = [candidate_row(found, c) for c in options_of(found)]
    read.write_owner_only(path, json.dumps(rows, ensure_ascii=False, indent=2) + "\n")
    question, bad = shape.with_excerpts(_filter_question(ctx, found, str(path)), ctx.main)
    if bad:
        raise ConfigError(f"{FILTER_KEY} の候補の質問を作れない: {bad[0]['reason']}")
    asked = window.of(os.environ, ctx.main).ask(question)
    metrics = {k: v for k, v in asked.metrics.items() if k == "ask_user_question"}
    if asked.next is not None and asked.item is not None:
        metrics["question"] = asked.item["id"]
    return Asked(asked.summary, None, metrics, asked.next)
