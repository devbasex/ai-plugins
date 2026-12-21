"""`ndf supervisor` の待たせている Issue: 人の要望で「ある Issue が始まる（か閉じる）まで、この Issue を流さない」と頼まれた Issue（#6628）。

要望は 1 回の判断で消えるので、判断の回答の `hold`（待たせる Issue・待つ相手・待つ条件）を計画のリポジトリごとの `holds` に残す。

- 待たせている Issue は、条件が揃うまで、判断がキューへ入れると回答してもキューへ入れない
- 1 つの Issue が複数の相手を待つ（「nd-factory の 1824 と 1825 が閉じるまで」）なら相手ごとに 1 行を残し、すべて揃うまで待たせる（#6830）
- 周ごとに待つ相手を読み、条件が揃ったら、判断を待たずにキューの先頭へ戻す（相手は別のリポジトリの Issue でもよい）
- 人が要望で流すと頼み直したら、条件が揃う前でも待たせるのをやめる（`wish_runs.run_requested`）

相手が始まったかは、閉じている・`ndf run` が流している（ラベル `ndf: running (<マシン>)`）・閉じる PR がある、のどれかで決める。
相手がこのリポジトリの Issue なら、計画の流している Issue と他のマシンのロックでも決める。閉じるのを待つだけなら GitHub の
blocked by で足りるが、始まるまでは blocked by で表せない。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Optional

from ndf.domains.queue.shape import HOLDS, held_here, locked_issues, repeated_issues, verifying_issues, waiting_issues

# 待つ条件: 相手が始まる・閉じる
STARTS, CLOSES = "start", "close"
UNTIL_TEXT = {STARTS: "始まる", CLOSES: "閉じる"}
# 相手の読み取り（`hold_query` の結果）の、閉じているか・始まっているかのキー
CLOSED, STARTED = "closed", "started"

Ref = tuple[str, int]


def holds_of(entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """待たせている Issue の行。前の形の計画には項目が無いので空。"""
    return list(entry[HOLDS]) if HOLDS in entry else []


def holding(entry: Mapping[str, Any]) -> set[int]:
    """待たせている Issue の番号。"""
    return {h["issue"] for h in holds_of(entry)}


def hold_row(item: Mapping[str, Any], repo: Optional[str]) -> dict[str, Any]:
    """判断の回答の `hold` の 1 件から、計画に残す行。相手のリポジトリが無ければこのリポジトリ（`repo`）の Issue。"""
    there = item["repo"] if item["repo"] is not None else repo
    return {"issue": int(item["issue"]), "repo": there, "number": int(item["number"]), "until": item["until"]}


def _target_text(row: Mapping[str, Any]) -> str:
    """待つ相手と条件（「o/x#3 が閉じる」）。"""
    where = "このリポジトリの " if row["repo"] is None else row["repo"]
    return f"{where}#{row['number']} が{UNTIL_TEXT[row['until']]}"


def hold_texts(entry: Mapping[str, Any]) -> dict[int, str]:
    """待たせている Issue → 待つ相手と条件の 1 文。相手が複数なら並べて 1 文にする（`--status` の reason）。"""
    rows: dict[int, list[str]] = {}
    for h in holds_of(entry):
        rows.setdefault(h["issue"], []).append(_target_text(h))
    return {n: f"{'・'.join(texts)}まで、人の要望で待たせる" for n, texts in rows.items()}


def settle_holds(
    entry: dict[str, Any], answer: Mapping[str, Any], named: set[int], rerun: Iterable[int], repo: Optional[str], errors: list[str]
) -> set[int]:
    """判断の回答の `hold` を計画へ写し、待たせている Issue を返す。回答とみなすのは、この判断に届いた人の要望が `#番号` で挙げた
    Issue（`named`）だけ（AI が回答を作らない）。人が流すと頼み直した Issue（`rerun`）は、待たせるのをやめる。"""
    again = set(rerun)
    rows = [h for h in holds_of(entry) if h["issue"] not in again]
    new: list[dict[str, Any]] = []
    for item in answer["hold"] if "hold" in answer else []:  # 前のバージョンの判断の回答は持たない
        if item["issue"] not in named:
            errors.append(f"#{item['issue']} を待たせる回答は、人の要望が #{item['issue']} を挙げていないので記録しない")
            continue
        new.append(hold_row(item, repo))
    renewed = {h["issue"] for h in new}  # この判断で待たせ直した Issue は、前の相手を今度の相手（複数可）で置き換える
    kept = [*(h for h in rows if h["issue"] not in renewed), *new]
    entry[HOLDS] = [h for i, h in enumerate(kept) if h not in kept[:i]]
    entry["queue"] = [n for n in entry["queue"] if n not in holding(entry)]
    return holding(entry)


def refs_to_read(entry: Mapping[str, Any]) -> list[Ref]:
    """これから読む、待つ相手（リポジトリ・番号。重なりなし）。"""
    return list(dict.fromkeys((h["repo"], h["number"]) for h in holds_of(entry) if h["repo"]))


def hold_query(refs: Sequence[Ref]) -> tuple[str, dict[str, Any]]:
    """待つ相手の状態・ラベル・閉じる PR の数を 1 回で読む GraphQL と変数。"""
    parts, params, values = [], [], {}
    for i, (owner_name, number) in enumerate(refs):
        owner, name = owner_name.split("/", 1)
        params += [f"$o{i}: String!", f"$n{i}: String!", f"$i{i}: Int!"]
        values.update({f"o{i}": owner, f"n{i}": name, f"i{i}": number})
        issue = "issue(number: $i{0}) {{ state labels(first: 50) {{ nodes {{ name }} }} closedByPullRequestsReferences(first: 1, includeClosedPrs: true) {{ totalCount }} }}"
        parts.append(f"h{i}: repository(owner: $o{i}, name: $n{i}) {{ {issue.format(i)} }}")
    return f"query({', '.join(params)}) {{ {' '.join(parts)} }}", values


def hold_answer(data: Mapping[str, Any], refs: Sequence[Ref], running_label: str) -> dict[Ref, dict[str, bool]]:
    """`hold_query` の応答から、相手 → 閉じているか・始まっているか。読めなかった相手（権限が無い・無い番号）は入らない。"""
    out: dict[Ref, dict[str, bool]] = {}
    for i, ref in enumerate(refs):
        got = data.get(f"h{i}")
        if got is None or got.get("issue") is None:
            continue
        found = got["issue"]
        closed = found["state"] == "CLOSED"
        running = any(label["name"].startswith(running_label) for label in found["labels"]["nodes"])
        pulled = found["closedByPullRequestsReferences"]["totalCount"] > 0
        out[ref] = {CLOSED: closed, STARTED: closed or running or pulled}
    return out


def _condition_met(row: Mapping[str, Any], states: Mapping[Ref, Mapping[str, bool]], here: Optional[str], busy: set[int]) -> bool:
    """待つ条件が揃ったか。このリポジトリの相手は、流している・他のマシンが流している（`busy`）なら始まった。"""
    got = states.get((row["repo"], row["number"]))
    if row["until"] == CLOSES:
        return bool(got and got[CLOSED])
    return bool(got and got[STARTED]) or (row["repo"] in (here, None) and row["number"] in busy)


def free_holds(entry: dict[str, Any], states: Mapping[Ref, Mapping[str, bool]], here: Optional[str]) -> list[int]:
    """条件が揃った相手の行を `holds` から外し、待つ相手がすべて揃った Issue をキューの先頭へ戻して、その番号を返す。
    `here` はこのリポジトリ（owner/name）。流している・止まった・人に問うている・同じ失敗でやめた・確かめ待ち・条件待ちの Issue は
    キューへ入れない。"""
    busy = {*entry["running"], *locked_issues(entry)}
    before = list(dict.fromkeys(h["issue"] for h in holds_of(entry)))
    entry[HOLDS] = [h for h in holds_of(entry) if not _condition_met(h, states, here, busy)]
    freed = [n for n in before if n not in holding(entry)]
    if not freed:
        return []
    kept = {*held_here(entry), *repeated_issues(entry), *verifying_issues(entry), *waiting_issues(entry), *holding(entry)}
    entry["queue"] = [*(n for n in dict.fromkeys(freed) if n not in kept), *entry["queue"]]
    return freed
