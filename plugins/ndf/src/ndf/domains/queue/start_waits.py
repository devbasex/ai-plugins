"""`ndf supervisor` の条件待ち: 本文に `## 着手の条件`（`run.start_conditions`）を持ち、ラベル `ndf: waiting` の付いた Issue を、
条件が揃うまで流さない（#6154）。止まり・同じ失敗にも数えない。

条件の SSOT は本文で、計画（DBOS）には読み取った条件・前回の評価の結果と時刻・本文の更新時刻を残す。読む量を抑えるため:

- 本文はラベルで絞った開いている Issue の一覧（REST 1 回）で読み、更新時刻（`updated_at`）が前の周と同じ Issue は読み直さない
- `after` の名指しした Issue の状態と `count` の検索の件数は、1 回の GraphQL にまとめて読む。`count` は条件ごとに `queue.count` の秒に 1 回まで
- `human` は本文だけで決まる。行頭のチェックか、条件を初めて読んだ後に書かれた `## 進行` で揃う

揃ったらラベルを外し、判断を待たずにキューの先頭へ入れる（blocked by が閉じたときと同じ。#6068）。判断の AI は使わない。
ただし人の要望で人の作業を待たせた Issue（`people`）は、揃っても流さずに判断し直す（#6330）。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any, Optional

from ndf.domains.queue.shape import PEOPLE, UNJUDGED, VERIFYING, WAITS, held_here, repeated_issues, waiting_issues
from ndf.domains.run import leftover
from ndf.domains.run.start_conditions import AFTER, COUNT, HEADING, HUMAN, LABEL, reached, read_conditions, with_repo

# `count` の検索を読み直す最短の秒の設定
COUNT_EVERY = "queue.count"
# 名指しした Issue（リポジトリ。同じリポジトリなら None・番号）
Ref = tuple[Optional[str], int]
# 本文に条件が 1 つも無い、ラベルだけの Issue に置く人の作業
NO_CONDITIONS = f"本文に `{HEADING}` を書くか、ラベル `{LABEL}` を外す"
# 人の作業が済んだことの書き方（`--status` と知らせに添える）
HUMAN_DONE = "済んだら、その行の先頭を `- [x]` にするか、本文の `## 進行` に結果を書く"


def refreshed_waits(rows: Sequence[Mapping[str, Any]], cached: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """ラベルの付いた開いている Issue の一覧 `rows`（番号・`updated_at`・本文）と計画の前の値 `cached` から、条件待ちの行。

    本文の更新時刻が前と同じ Issue は前の値をそのまま使い、変わった Issue だけ条件を読み直す。前と同じ条件の評価の結果と時刻は引き継ぐ。"""
    before = {w["issue"]: w for w in cached}
    out: list[dict[str, Any]] = []
    for row in rows:
        old = before.get(row["number"])
        out.append(dict(old) if old is not None and old["updated_at"] == row["updated_at"] else _wait_row(row, old))
    return out


def _wait_row(row: Mapping[str, Any], old: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """本文から条件待ちの行を作る。`progress` は条件を初めて読んだときの `## 進行`（人の作業が済んだかを比べる元）。"""
    progress = leftover.progress_of(row["body"])
    first = progress if old is None else old["progress"]
    kept = {} if old is None else {(c["kind"], c["text"]): c for c in old["awaiting"]}
    found = read_conditions(row["body"]) or [{"kind": HUMAN, "text": NO_CONDITIONS, "checked": False}]
    for c in found:
        c["met"] = c["kind"] == HUMAN and (c["checked"] or (bool(progress) and progress != first))
        prev = kept.get((c["kind"], c["text"]))
        if c["kind"] != HUMAN and prev is not None:  # 前に読んだ同じ条件の評価を引き継ぐ
            c.update({k: prev[k] for k in ("met", "found", "checked_at") if k in prev})
    return {"issue": row["number"], "updated_at": row["updated_at"], "progress": first, "awaiting": found}


def _open_of_kind(waits: Iterable[Mapping[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [c for w in waits for c in w["awaiting"] if c["kind"] == kind and not c["met"]]


def due_reads(waits: Sequence[Mapping[str, Any]], now: datetime, every: float) -> tuple[list[Ref], list[str]]:
    """これから読む、名指しした Issue と検索。`count` は前に読んでから `every` 秒を過ぎたものだけ。"""
    refs = list(dict.fromkeys((c["repo"], c["number"]) for c in _open_of_kind(waits, AFTER)))
    late = [
        c
        for c in _open_of_kind(waits, COUNT)
        if c.get("checked_at") is None or (now - datetime.fromisoformat(c["checked_at"])).total_seconds() >= every
    ]
    return refs, list(dict.fromkeys(c["query"] for c in late))


def condition_query(refs: Sequence[Ref], queries: Sequence[str], repo: str) -> tuple[str, dict[str, Any]]:
    """名指しした Issue の状態と検索の件数を 1 回で読む GraphQL と変数。`repo` はこのリポジトリ（owner/name）。"""
    parts, params, values = [], [], {}
    for i, (owner_name, number) in enumerate(refs):
        owner, name = (owner_name or repo).split("/", 1)
        params += [f"$o{i}: String!", f"$n{i}: String!", f"$i{i}: Int!"]
        values.update({f"o{i}": owner, f"n{i}": name, f"i{i}": number})
        parts.append(f"c{i}: repository(owner: $o{i}, name: $n{i}) {{ issue(number: $i{i}) {{ state }} }}")
    for i, query in enumerate(queries):
        params.append(f"$q{i}: String!")
        values[f"q{i}"] = with_repo(query, repo)
        parts.append(f"s{i}: search(query: $q{i}, type: ISSUE, first: 1) {{ issueCount }}")
    return f"query({', '.join(params)}) {{ {' '.join(parts)} }}", values


def condition_answer(data: Mapping[str, Any], refs: Sequence[Ref], queries: Sequence[str]) -> tuple[dict[Ref, bool], dict[str, int]]:
    """`condition_query` の応答から、名指しした Issue → 閉じたか、検索 → 件数。読めなかったもの（権限が無い・無い番号）は入らない。"""
    closed = {}
    for i, ref in enumerate(refs):
        found = data.get(f"c{i}")
        if found is not None and found.get("issue") is not None:
            closed[ref] = found["issue"]["state"] == "CLOSED"
    counts = {q: int(data[f"s{i}"]["issueCount"]) for i, q in enumerate(queries) if data.get(f"s{i}") is not None}
    return closed, counts


def mark_reads(waits: Sequence[Mapping[str, Any]], closed: Mapping[Ref, bool], counts: Mapping[str, int], at: str) -> None:
    """読んだ結果を条件へ写す。`at` は読んだ時刻。"""
    for c in _open_of_kind(waits, AFTER):
        if (ref := (c["repo"], c["number"])) in closed:
            c.update(met=closed[ref], checked_at=at)
    for c in _open_of_kind(waits, COUNT):
        if c["query"] in counts:
            c.update(met=reached(c, counts[c["query"]]), found=counts[c["query"]], checked_at=at)


def unmet_of(row: Mapping[str, Any]) -> list[dict[str, Any]]:
    """まだ揃っていない条件。"""
    return [c for c in row["awaiting"] if not c["met"]]


def human_work_of(row: Mapping[str, Any]) -> list[dict[str, Any]]:
    """まだ済んでいない人の作業。"""
    return [c for c in unmet_of(row) if c["kind"] == HUMAN]


def wait_text(row: Mapping[str, Any]) -> str:
    """まだ揃っていない条件を 1 つの文にする。検索は前に読んだ件数を添える。"""
    return " / ".join(f"{c['text']}（今 {c['found']} 件）" if "found" in c else c["text"] for c in unmet_of(row))


def human_work_text(row: Mapping[str, Any]) -> str:
    """人がすることと、済んだことの書き方。"""
    return f"{' / '.join(c['text'] for c in human_work_of(row))}。{HUMAN_DONE}"


def people_row(number: int, work: str, progress: Optional[str]) -> dict[str, Any]:
    """人の要望で人の作業 `work` を待たせた Issue の、条件待ちの行。`progress` は待たせる前の `## 進行` で、次に本文を読んだときに
    比べる元になる（計画が条件を読む前に人が結果を書いても揃う。#6330）。更新時刻を持たないので、次の周が本文を読み直す。"""
    return {
        "issue": number,
        "updated_at": None,
        "progress": progress,
        "awaiting": [{"kind": HUMAN, "text": work, "checked": False, "met": False}],
    }


def rejudge_people(entry: dict[str, Any], freed: Sequence[int]) -> list[int]:
    """条件が揃った Issue `freed` のうち、人の要望で人の作業を待たせた Issue（`people`）を流さずに条件待ちから外し、判断へ渡す出来事にする。
    残りの番号を返す。人の結果を読んで閉じるか流すかを決めるのは判断で、流し直しても AI が変えるものが無いことがあるためである（#6330）。"""
    people = set(entry[PEOPLE])
    back = [n for n in freed if n in people]
    entry[WAITS] = [w for w in entry[WAITS] if w["issue"] not in back]
    entry[PEOPLE] = [n for n in entry[PEOPLE] if n not in back]
    entry[UNJUDGED] = [*entry[UNJUDGED], *(f"#{n} の人の作業の結果が本文に書かれた" for n in back)]
    return [n for n in freed if n not in people]


def keep_people(entry: dict[str, Any]) -> None:
    """人の作業を待たせた Issue のうち、条件待ちから外れたもの（人がラベルを外した・閉じた）を `people` から外す。"""
    waiting = waiting_issues(entry)
    entry[PEOPLE] = [n for n in entry[PEOPLE] if n in waiting]


def free_waits(entry: dict[str, Any], freed: Sequence[int]) -> None:
    """条件が揃った Issue `freed` を条件待ちと確かめ待ちから外してキューの先頭へ入れ、待っている Issue をキューから外す。
    流している・止まった・人に問うている・同じ失敗でやめた Issue は入れない。"""
    gone = set(freed)
    entry[WAITS] = [w for w in entry[WAITS] if w["issue"] not in gone]
    entry[VERIFYING] = [v for v in entry[VERIFYING] if v["issue"] not in gone]
    waiting = waiting_issues(entry)
    entry["queue"] = [n for n in entry["queue"] if n not in waiting]
    held = {*held_here(entry), *repeated_issues(entry)}
    entry["queue"] = [*(n for n in freed if n not in held), *entry["queue"]]
