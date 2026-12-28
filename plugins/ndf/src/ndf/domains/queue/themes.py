"""`ndf supervisor` の計画の Issue のテーマ: 1 つのテーマを分けた Issue を、スクリプトが組にする（#7231）。

組は次の順に決める。Issue・AI・時計に触れない関数で、読んだ行（`theme_row`）と計画の値だけから決まる。

1. 題の「<名前> n/m」。同じ名前で始まる題（`<名前> 12: …`）も同じ組にする
2. 本文の「#番号 から分けた」と親子の Issue。改修のまとめのような親は、いくつものテーマの子を持つ。そこで、名前の違う組どうしはつながず、
   つながる組が 1 つのときだけその組へ入れ、残りは残りどうしで組にする。子を持つ子は、それ自身のテーマの親とみなして上の親につながない
3. 判断の AI が前に決めたもの（計画の `theme_links`）。1 と 2 で組に入らない Issue だけに使う
4. 待つ相手（`after:` と blocked by）。別のテーマを待つこともあるので、つながる組が 1 つのときだけその組へ入れ、つながる組が無ければ
   待ち合う Issue だけで組にする。2 つ以上の組につながる Issue は決まらない

どれでも決まらない Issue だけを判断の AI に問う（材料の `theme_unknown`）。回答を計画に残す。同じ Issue は 2 度問わない。
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Optional, Union

from ndf.core import tracker
from ndf.domains.backlog import issues_gh
from ndf.domains.queue import instructions, judge_materials, theme_files
from ndf.domains.queue.shape import FACTS, INSTRUCTED, THEME_LINKS, THEMES, verify_filed
from ndf.domains.run import start_conditions

# 判断の材料の、AI にテーマを問う Issue の番号の項目
UNKNOWN = "theme_unknown"
# つながりを知った所（計画の `theme_links` の `by`）: blocked by の相手・判断の AI
BLOCKER, JUDGE = "blocker", "judge"
# 人の指示が最後に入った時刻と、そのもとの文の項目（`instructions`。#7241）
INSTRUCTED_AT, INSTRUCTION = "instructed_at", "instruction"
# 判断の材料に載せる、人の指示のもとの文の文字数の上限。並びはスクリプトが決めるので、長い要望の全文は渡さない（計画には全文を残す）
SHOWN_LENGTH = 100
# `ndf run` が分けた Issue の本文に書く形（`run.split`）。ほかの Issue の説明に出る「#番号 から分けた #番号」は拾わない
_SPLIT = re.compile(rf"(?:^|。)[ \t]*(?:{tracker.TICKET_MARK_FORMS}|#)(\d+) から分けた(?=[（(。]|\s*$)", re.MULTILINE)
# 題の「<名前> n/m」。名前の後ろの番号と括弧（`<名前> 12（3/3）`）は名前に含めない
_SERIES = re.compile(r"^([^#/]*?[^#/\d\s（(])[\s\d（(]*(?<!\d)(\d+)/(\d+)(?=\s*(?:[:：（()）]|の|$))")

# 組の要素: Issue の番号か、題の名前
Node = Union[int, str]


def _series(title: str) -> Optional[str]:
    """題の「<名前> n/m」の名前。その形でなければ None。"""
    found = _SERIES.match(title)
    return found[1] if found is not None and 1 <= int(found[2]) <= int(found[3]) and int(found[3]) > 1 else None


def theme_row(issue: Mapping[str, Any], repo: str) -> dict[str, Any]:
    """Issue の一覧の 1 件（REST の行）から、テーマを決めるのに使う値だけの行。`repo` は一覧を読んだリポジトリ。"""
    body, parent = issue["body"], issue.get("parent_issue_url")  # 親を返さない管理先・GitHub では、親が無いとみなす
    own = parent and f"/repos/{repo}/".lower() in parent.lower()
    waits = [number for owner, number in start_conditions.after_refs(body, repo) if owner == repo.lower()]
    return {
        "number": issue["number"],
        "title": issue["title"],
        "series": _series(issue["title"]),
        "created_at": issue["created_at"],
        "open": issue["state"] != "closed",
        # 閉じた時刻を返さない管理先（Redmine）では、最後に変わった時刻で代える
        issues_gh.CLOSED_AT: (issue.get(issues_gh.CLOSED_AT) or issue["updated_at"]) if issue["state"] == "closed" else None,
        "split_from": [int(n) for n in _SPLIT.findall(body)] if body else [],
        "parent": int(parent.rsplit("/", 1)[-1]) if own else None,
        "waits": sorted(waits),
        "said": instructions.said_in(issue),
        "files": theme_files.named_files(body),
    }


class _Groups:
    """つながる要素を 1 つにまとめる組。"""

    def __init__(self) -> None:
        self._of: dict[Node, set[Node]] = {}

    def of(self, node: Node) -> Optional[set[Node]]:
        """要素の入る組。どことも つながっていなければ None。"""
        return self._of.get(node)

    def join(self, one: Node, other: Node) -> None:
        merged = {one, other} | (self.of(one) or set()) | (self.of(other) or set())
        for node in merged:
            self._of[node] = merged

    def all(self) -> list[set[Node]]:
        return list({id(group): group for group in self._of.values()}.values())


def _near(pairs: Iterable[tuple[int, int]]) -> dict[int, set[int]]:
    """つながりの組 `pairs` から、Issue ごとのつながる相手。"""
    near: dict[int, set[int]] = defaultdict(set)
    for one, other in pairs:
        near[one].add(other)
        near[other].add(one)
    return near


def _groups_near(groups: _Groups, near: Mapping[int, set[int]]) -> dict[int, list[set[Node]]]:
    """まだ組に入っていない Issue → つながる相手の入る組（同じ組も相手の数だけ並ぶ）。"""
    return {n: [g for m in sorted(near[n]) if (g := groups.of(m)) is not None] for n in near if groups.of(n) is None}


def _fill_groups(groups: _Groups, near: Mapping[int, set[int]], unsure: bool) -> None:
    """つながり `near` で、まだ組に入っていない Issue を組へ入れる。つながる組が 1 つのときだけ入れ、組どうしはつながない。
    残りは残りどうしで組にする。`unsure` が偽なら、2 つ以上の組につながる Issue は残りからも外す（決まらない）。"""
    while True:
        found = _groups_near(groups, near)
        single = {n: next(iter(gs[0])) for n, gs in found.items() if gs and all(g is gs[0] for g in gs)}
        if not single:
            break
        for number, member in single.items():
            groups.join(number, member)
    alone = {n for n, gs in found.items() if unsure or not gs}
    for n in alone:
        for m in near[n] & alone:
            groups.join(n, m)


def _name_groups(rows: Sequence[Mapping[str, Any]]) -> _Groups:
    """題の「<名前> n/m」の組。1 つしか見えていなくても、名前とつないで組にする。"""
    groups = _Groups()
    names = {row["series"] for row in rows if row["series"]}
    for row in rows:
        same = [name for name in names if re.match(rf"{re.escape(name)}(?:\s*\d|\s*[:：])", row["title"])]
        name = row["series"] or max(same, key=len, default=None)
        if name:
            groups.join(row["number"], name)
    return groups


def _origin_pairs(rows: Sequence[Mapping[str, Any]]) -> list[tuple[int, int]]:
    """Issue と、その分けた元か親の組。自分も親である Issue は、親とは組にしない。"""
    parents = {row["parent"] for row in rows}
    pairs = [(row["number"], origin) for row in rows for origin in row["split_from"]]
    return pairs + [(row["number"], row["parent"]) for row in rows if row["parent"] and row["number"] not in parents]


def _wait_pairs(rows: Sequence[Mapping[str, Any]], links: Sequence[Mapping[str, Any]]) -> list[tuple[int, int]]:
    """待つ Issue と相手の組のうち、両方が `rows` にあるもの。"""
    known = {row["number"] for row in rows}
    waits = [(row["number"], other) for row in rows for other in row["waits"]]
    waits += [(link["issue"], link["with"]) for link in links if link["by"] == BLOCKER]
    return [pair for pair in waits if known.issuperset(pair)]


def _theme_groups(rows: Sequence[Mapping[str, Any]], links: Sequence[Mapping[str, Any]]) -> list[set[Node]]:
    """Issue の行 `rows` と計画に残したつながり `links` から決めた組。"""
    groups = _name_groups(rows)
    _fill_groups(groups, _near(_origin_pairs(rows)), unsure=True)
    sure = {node for group in groups.all() for node in group}
    for link in links:
        if link["by"] == JUDGE and link["with"] is not None and link["issue"] not in sure:
            groups.join(link["issue"], link["with"])
    _fill_groups(groups, _near(_wait_pairs(rows, links)), unsure=False)
    return groups.all()


def _theme_name(members: Sequence[Mapping[str, Any]]) -> str:
    """テーマの名前: 題の「<名前> n/m」のうち最も多い名前。無ければ、最も多くの Issue の親か分けた元の題。それも無ければ最も古い Issue の題。"""
    titles = {row["number"]: row["title"] for row in members}
    names = [row["series"] for row in members if row["series"]] or [
        titles[n] for row in members for n in (*row["split_from"], row["parent"]) if n in titles
    ]
    return str(max(names, key=names.count) if names else members[0]["title"])


def _theme(members: Sequence[Mapping[str, Any]], said: Mapping[int, Mapping[str, Any]]) -> dict[str, Any]:
    """1 つのテーマの行。`members` は番号の順の Issue の行、`said` は Issue ごとの最後の人の指示。"""
    first = members[0]["number"]
    done = [row[issues_gh.CLOSED_AT] for row in members if row[issues_gh.CLOSED_AT]]
    last = max((said[row["number"]] for row in members if row["number"] in said), key=lambda row: row["at"], default=None)
    return {
        "issue": first,
        "name": _theme_name(members),
        "done": len(done),
        "left": [row["number"] for row in members if not row[issues_gh.CLOSED_AT]],
        "started_at": min(row["created_at"] for row in members),
        "advanced_at": max(done, default=None),
        INSTRUCTED_AT: last["at"] if last else None,
        INSTRUCTION: last["text"] if last else None,
    }


def _with_blockers(entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """計画に残したつながりに、今の blocked by の相手を足したもの。相手が閉じると読めなくなるので、読めた間に残す。"""
    seen = [{"issue": n, "with": other, "by": BLOCKER} for n, other in judge_materials.blocker_pairs(entry[FACTS], entry["name"])]
    return [*entry[THEME_LINKS], *(link for link in seen if link not in entry[THEME_LINKS])]


def _live_groups(by_number: Mapping[int, Mapping[str, Any]], links: Sequence[Mapping[str, Any]]) -> list[list[int]]:
    """開いている Issue の残る組。組は番号の順の Issue。"""
    groups = [sorted(n for n in group if n in by_number) for group in _theme_groups([*by_number.values()], links)]
    return sorted(group for group in groups if any(not by_number[n][issues_gh.CLOSED_AT] for n in group))


def put_themes(entry: dict[str, Any], rows: Iterable[Mapping[str, Any]]) -> None:
    """Issue の行（`theme_row`。閉じたものも含む）から、残りのあるテーマを作り直して計画へ書く。キューの順は `theme_order` が変える。"""
    checks = verify_filed(entry)  # 確かめの Issue は、いくつものテーマの行を集めるので組に入れない
    by_number = {row["number"]: row for row in rows if row["number"] not in checks}
    for key in (THEMES, THEME_LINKS):
        entry.setdefault(key, [])  # 前の形の計画の途中の周には項目が無い
    links = _with_blockers(entry)
    live = _live_groups(by_number, links)
    instructions.take_bodies(entry, by_number.values())
    said = {row["issue"]: row for row in entry.setdefault(INSTRUCTED, [])}
    entry[THEMES] = [_theme([by_number[n] for n in group], said) for group in live]
    kept = {n for group in live for n in group} | {n for n, row in by_number.items() if not row[issues_gh.CLOSED_AT]}
    entry[THEME_LINKS] = [link for link in links if link["issue"] in kept]
    entry[INSTRUCTED] = [row for row in entry[INSTRUCTED] if row["issue"] in {*kept, *entry["queue"]}]


def theme_material(entry: Mapping[str, Any], issues: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """判断の材料のテーマの行と、AI にテーマを問う Issue。`issues` は材料に載せた Issue の行。"""
    settled = {n for theme in entry[THEMES] for n in theme["left"]} | {link["issue"] for link in entry[THEME_LINKS] if link["by"] == JUDGE}
    settled |= verify_filed(entry)
    rows = [{**t, INSTRUCTION: t[INSTRUCTION] and t[INSTRUCTION][:SHOWN_LENGTH]} for t in entry[THEMES]]
    return {THEMES: rows, UNKNOWN: [row["number"] for row in issues if row["number"] not in settled]}


def keep_told(entry: dict[str, Any], asked: Sequence[int], told: Sequence[Mapping[str, Any]]) -> None:
    """AI に問うた Issue `asked` への回答 `told` を計画に残す。回答に無い Issue は、どのテーマでもないと決まったものとして残す。"""
    chosen = {row["issue"]: row["with"] for row in told}
    entry[THEME_LINKS] = [*entry[THEME_LINKS], *({"issue": n, "with": chosen.get(n), "by": JUDGE} for n in asked)]
