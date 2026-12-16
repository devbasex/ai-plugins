"""流してよい範囲のうち、Issue の作成者で決まる分（#6000）。

公開リポジトリではだれでも Issue を作成できるので、設定 `queue.authors` が既定（`auto`）なら、書き込み権限のある人が作成した Issue だけを
範囲に入れる。ほかの人の Issue は、書き込み権限のある人が 流してよいラベル（`queue.go_label`）を付け、その後に本文と題が
変わっていなければ入る。

- `ndf supervisor` 自身（GitHub の token の利用者。GitHub App でもよい）が作成した Issue は、範囲に入る
- 設定 `queue.trusted_authors` の一覧にある作成者の Issue は、ラベル無しで範囲に入る。外の人の文が入りうることは、一覧に入れるかを
  リポジトリごとに決めて扱う（#6134）
- ほかの bot が作成した Issue は、外の人の Issue と同じく、流してよいラベルが無ければ入らない。bot の本文には外の人の文が入りうるため
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.adapters import publish
from ndf.adapters.github import WRITE_PERMISSIONS, Authored, GitHub
from ndf.domains.queue.scope import ALL, is_issue, scope_covers

# 設定の `queue.authors` の値（だれが作成した Issue を流してよいか）。AUTO は公開リポジトリなら WRITE、ほかは `scope.ALL`
AUTO, WRITE = "auto", "write"
# 流してよいラベルの付いた Issue の、本文を最後に変えた時刻・ラベルを付けた出来事・最後に題を変えた出来事
_LABEL_FIELDS = (
    "edited: lastEditedAt labeled: timelineItems(last: 100, itemTypes: [LABELED_EVENT]) {"
    " nodes { ... on LabeledEvent { at: createdAt label { name } actor { login } } } }"
    " renamed: timelineItems(last: 1, itemTypes: [RENAMED_TITLE_EVENT]) { nodes { ... on RenamedTitleEvent { at: createdAt } } }"
)


class Inside(NamedTuple):
    """流してよい範囲の読み取り。`authors` は効いている値（WRITE か ALL）、`numbers` は範囲の中の開いている Issue、
    `outside` は範囲の外の開いている Issue の件数。範囲も作成者も絞っていなければ一覧を読まず、空と 0。"""

    authors: str
    numbers: list[int]
    outside: int


def authors_rule(hub: GitHub, limits: Mapping[str, Any]) -> str:
    """設定 `limits`（`.ndf/release.json` の `queue`）とリポジトリの公開範囲から、効いている値。公開範囲を読めなければ公開とみなす。"""
    wanted = str(limits["authors"])
    if wanted != AUTO:
        return wanted
    return WRITE if publish.Publisher(hub, accounts=frozenset()).exposed() else ALL


def written_by_trusted(hub: GitHub, row: Mapping[str, Any], limits: Mapping[str, Any]) -> bool:
    """REST の Issue を、信頼する作成者（設定 `limits` の一覧）か、書き込み権限のある人か、この token の利用者（`ndf supervisor` 自身）が作成したか。"""
    authored = Authored.from_rest(dict(row))
    return authored.author in limits["trusted_authors"] or hub.trusts(authored) or 0 < authored.author_id == hub.viewer().account_id


def label_holds(node: Mapping[str, Any], label: str, can_write: Callable[[str], bool]) -> bool:
    """`_LABEL_FIELDS` で読んだ Issue の流してよいラベルが効くか: 最後に `label` を付けたのが書き込み権限のある人で、その後に本文も題も変わっていない。
    時刻は秒までなので、同じ秒の変更は後とみなす。"""
    marks = [e for e in node["labeled"]["nodes"] if e["label"]["name"] == label] if node else []
    if not marks or marks[-1]["actor"] is None or not can_write(marks[-1]["actor"]["login"]):
        return False
    changed = [e["at"] for e in node["renamed"]["nodes"]] + ([node["edited"]] if node["edited"] else [])
    return all(at < marks[-1]["at"] for at in changed)


def _numbers_allowed(hub: GitHub, rows: Sequence[Mapping[str, Any]], limits: Mapping[str, Any]) -> set[int]:
    """`rows` のうち、信頼する作成者・書き込み権限のある人・`ndf supervisor` 自身が作成したか（`written_by_trusted`）、流してよいラベルが効く Issue。"""
    label = limits["go_label"]
    writers = {r["number"] for r in rows if written_by_trusted(hub, r, limits)}
    marked = [r["number"] for r in rows if r["number"] not in writers and label in [m["name"] for m in r["labels"]]]
    nodes = hub.nodes(marked, "issue", _LABEL_FIELDS) if marked else {}
    return writers | {n for n in marked if label_holds(nodes[n], label, lambda who: hub.permission(who) in WRITE_PERMISSIONS)}


def effective_rule(hub: Optional[GitHub], limits: Mapping[str, Any]) -> str:
    """効いている値。作成者を確かめる GitHub `hub` が無い管理先（Redmine。#6347）では作成者で絞らない（`ALL`）。"""
    return ALL if hub is None else authors_rule(hub, limits)


def reusable(hub: Optional[GitHub], limits: Mapping[str, Any]) -> Callable[[dict[str, Any]], bool]:
    """同じ題の Issue を起票の代わりに使ってよいか。作成者で絞るリポジトリでは、外の人が作成した Issue を使わない（#6000）。"""
    rule = effective_rule(hub, limits)
    return lambda row: rule != WRITE or (hub is not None and written_by_trusted(hub, row, limits))


def read_inside(
    hub: Optional[GitHub],
    open_rows: Callable[[], Sequence[Mapping[str, Any]]],
    scope: Optional[Mapping[str, str]],
    limits: Mapping[str, Any],
) -> Inside:
    """開いている Issue の一覧（REST の行の形。`open_rows`）から、人が決めた範囲 `scope` と作成者の両方で、流してよい範囲の中の Issue を選ぶ。
    `hub` は作成者を確かめる GitHub（管理先の `trust_source`）。"""
    rule = effective_rule(hub, limits)
    if scope is None and rule == ALL:
        return Inside(rule, [], 0)
    opened = [r for r in open_rows() if is_issue(r)]
    rows = [r for r in opened if scope is None or scope_covers(scope, r)]
    if rule == WRITE and hub is not None:
        allowed = _numbers_allowed(hub, rows, limits)
        rows = [r for r in rows if r["number"] in allowed]
    return Inside(rule, sorted(r["number"] for r in rows), len(opened) - len(rows))
