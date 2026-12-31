"""依存の更新の外部サービスが出した PR のうち、CI で落ちたものを選ぶ（#7705 の決定 10）。1 回の確認の結果の形（`Look`）も持つ。"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.adapters.github import GitHub
from ndf.adapters.github_pulls import text_of
from ndf.domains.queue import authors
from ndf.domains.queue.dependency_kinds import branch_kind
from ndf.domains.queue.dependency_owner import EXCLUDED, OWNER, SERVICE, is_named
from ndf.domains.queue.dependency_services import DEPENDABOT, service_of
from ndf.domains.release import gather


# 外部サービスの PR の本文のうち、上げる依存を並べた行（表の行と、Dependabot の文の頭）。変更の説明の中の、ほかの依存の名前は読まない
_LISTED = re.compile(r"^(?:\||Bumps |Updates ).*$", re.MULTILINE)


class Look(NamedTuple):
    """1 回の確認の結果。`owners` は種類 → 担当の行、`tell` はこの計画が知らせる、人が外した種類、`failed` は CI で落ちた PR の行
    （`planned_pulls` の形）、`error` は記録を書けない理由。"""

    owners: dict[str, dict[str, Any]]
    tell: list[str]
    failed: list[dict[str, Any]]
    error: Optional[str] = None


def _served(row: Mapping[str, Any], repo: str, owners: Mapping[str, Mapping[str, Any]]) -> Optional[str]:
    """PR `row` が、担当の外部サービスの出した更新なら、そのサービスの名前。人が外した種類でも、サービスが出した PR（一部だけ残した依存や
    脆弱性の直し）は、そのサービスの担当とする。"""
    service = service_of(row, repo)
    if service is None:
        return None
    named = branch_kind(str(row["head"]["ref"]), owners) if service.name == DEPENDABOT else None
    kinds = set(owners) if named is None else {named}  # Renovate と、種類を読めないブランチは、どれかの種類の担当なら認める
    held = any(owners[k]["service"] == service.name and owners[k][OWNER] in (SERVICE, EXCLUDED) for k in kinds if k in owners)
    return service.name if held else None


def raises_module(pull: Mapping[str, Any], name: str) -> bool:
    """外部サービスの PR `pull`（REST）が、依存 `name` を上げるものか。"""
    return is_named(name, "\n".join([text_of(pull["title"]), *_LISTED.findall(text_of(pull["body"]))]))


def service_pulls(pulls: Sequence[Mapping[str, Any]], repo: str) -> list[Mapping[str, Any]]:
    """開いている PR のうち、外部サービスの bot がこのリポジトリのブランチから出したもの。"""
    return [p for p in pulls if service_of(p, repo) is not None]


def failed_updates(
    hub: GitHub, pulls: Sequence[Mapping[str, Any]], owners: Mapping[str, Mapping[str, Any]], me: Optional[int]
) -> list[dict[str, Any]]:
    """開いている PR `pulls`（REST）のうち、担当の外部サービスが出し、CI が失敗で終わったもの（`planned_pulls` の行の形）。ほかの人だけが
    担当している PR は、棚卸しと同じく選ばない。`me` は本人の ID で、読めなければ担当者のいない PR だけを選ぶ。"""
    ours = [p for p in pulls if not p["draft"] and authors.is_free(p, me)]
    names = {int(p["number"]): name for p in ours if (name := _served(p, hub.repo, owners)) is not None}
    return [
        {"pr": fact.number, "why": f"{names[fact.number]} の更新の PR が CI で落ちた"}
        for fact in gather.pull_facts(hub, sorted(names))
        if fact.tally.failed and not fact.tally.pending
    ]
