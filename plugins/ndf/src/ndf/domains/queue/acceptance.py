"""受け入れテスト（リリースが確かめる環境に届いた後に残る、人にしかできない確認）の一覧（`ndf supervisor --status` の
`metrics.acceptance_tests`。#7246）。

入れるのは、作りが済んだ Issue と確認の Issue（バージョンの確認のまとめ・`check:` の行を持つ Issue）に残る `human:` の行だけである。
作りが済んだかは、Issue を指すマージ済みの PR があるかで見る。設計か要求の承認の行が残る Issue は、設計の PR がマージされていても、
まだ作っていない。「期待と違う」で起票した不具合が開いている行は外す。

行は待っているものを 1 つだけ持つ。リリース・届くこと（どちらも `arrival` の判定）・AI の確認の順に見て、最初に当たるものにする。
AI の確認は、チェックの無い `check:`・`after:`・`count:` の行で、末尾が元の Issue を指すものはその Issue の行だけを、指さないものは
Issue の全部の行を待たせる。

行の ID を付けた検証リクエストが回答を待っている行も外す（`listed_tests`。#7247）。

周ごとの読み取り（`observe_acceptance`）が、作りが済んだ Issue と届くのを待つ行を計画に残し、`tests_of` は計画だけから一覧を組む。
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any, Optional

from ndf.adapters.github_pulls import issue_link
from ndf.core import places, tracker
from ndf.domains.ask import files
from ndf.domains.queue import acceptance_rows, arrival, start_waits, verifications, verify_cycle, verify_plan
from ndf.domains.queue.shape import ACCEPTANCE, FACTS, WAITS, may_ask
from ndf.domains.run import release_checks
from ndf.domains.run.start_conditions import AFTER, CHECK, COUNT

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 待っているもの: AI の確認（ほかは `arrival.RELEASE`・`arrival.ARRIVAL`）
AI_CHECK = "ai_check"
# 残る間、人の確認を待たせる行の種類
_AI_KINDS = (CHECK, AFTER, COUNT)
_STEPS = ("open_at", "do", "good")


def _read_built(world: World, main: str, entry: dict[str, Any], found: Sequence[Mapping[str, Any]]) -> set[int]:
    """人の行が残る条件待ちの行 `found` のうち、作りが済んだ Issue の番号。計画にリポジトリの名前が無ければ、一緒に読んで残す。"""
    asked = [w["issue"] for w in found if not start_waits.verified(w)]
    built = {w["issue"] for w in found} - set(asked)
    try:
        built |= world.built_issues(main, asked) if asked else set()
        if found and entry["name"] is None:  # 判断の材料をまだ読んでいない計画でも、行の URL と ID を決める
            entry["name"] = world.repo_name(main)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 読めなければ前の値のまま続け、次の周で読み直す
        print(f"{main} の作りが済んだ Issue を読めない: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        kept = entry.get(ACCEPTANCE)
        built |= set() if kept is None else set(kept["built"]) & set(asked)
    return built


def observe_acceptance(world: World, main: str, entry: dict[str, Any]) -> None:
    """人の行が残る Issue のうち作りが済んだものの番号 `built` と、変更が届くのを待つ行 `unarrived` を計画へ写す。
    PR を読めなければ `built` は前の値のまま続ける。"""
    if entry["leaving"]:
        return
    found = [w for w in entry[WAITS] if start_waits.human_work_of(w) and may_ask(entry, w["issue"]) and not start_waits.before_build(w)]
    built = _read_built(world, main, entry, found)
    rows = [{"issue": w["issue"], "text": c["text"]} for w in found if w["issue"] in built for c in start_waits.human_work_of(w)]
    unarrived = verify_cycle.unarrived(world, main, rows) if rows else {}
    entry[ACCEPTANCE] = {"built": sorted(built), "unarrived": unarrived, "read_at": files.now()}


def listed_tests(main: str, entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """一覧に出す受け入れテストの行: `tests_of` から、行の ID を付けた検証リクエストで人へ頼んでいる行を除く。"""
    rows = tests_of(main, entry)
    if not rows:
        return []
    try:
        taken = verifications.taken_tests(main, entry[ACCEPTANCE].get("read_at"))
    except places.PlaceError:  # ファイル: 消えたリポジトリのリクエストは読めない。行をそのまま出す
        return rows
    return [row for row in rows if row["id"] not in taken]


def tests_of(main: str, entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """リポジトリ 1 つの受け入れテストの行。まだ読んでいない計画なら空。"""
    kept = entry.get(ACCEPTANCE)
    if kept is None:
        return []
    titles = {f["issue"]: f["title"] for f in entry[FACTS]}
    return [
        {**_place_of(main, entry, w["issue"]), "title": titles.get(w["issue"]), **row}
        for w in entry[WAITS]
        if w["issue"] in kept["built"]
        for row in _waiting_tests(w, entry["name"] or main, kept["unarrived"])
    ]


def _place_of(main: str, entry: Mapping[str, Any], number: int) -> dict[str, Any]:
    """行のあるリポジトリと Issue の番号・URL（分からなければ None）。"""
    name, ticket = entry["name"], tracker.ticket_link(main, number, os.environ)
    url = ticket.url if ticket is not None else None if name is None else issue_link(name, number)
    return {"repo": main, "repo_name": name, "issue": number, "url": url}


def _waiting_tests(wait: Mapping[str, Any], repository: str, unarrived: Mapping[str, arrival.Wait]) -> list[dict[str, Any]]:
    """条件待ちの Issue 1 件の、済んでいない人の行。開いた不具合のある行と、着手の条件の章が無い Issue に置いた行は入れない。"""
    keys = start_waits.human_keys_of(wait)
    broken = {b["row"] for b in start_waits.bugs_of(wait) if not b["closed"]}
    out = []
    for condition, row in zip(start_waits.human_work_of(wait), start_waits.human_rows_of(wait)):
        text = condition["text"]
        if keys[text] in broken or text == start_waits.NO_CONDITIONS:
            continue
        late = unarrived.get(verify_plan.line_key({"issue": wait["issue"], "text": text}))
        out.append(
            {
                "id": acceptance_rows.row_digest(repository, wait["issue"], keys[text]),
                "origin_issue": row["issue"],
                "text": row["text"],
                "place": row["place"],
                "os": row["os"],
                "detail": row["detail"],
                "steps": None if row["open_at"] is None else {k: row[k] for k in _STEPS},
                "procedure": row["procedure"],
                "wait": late or _ai_wait(start_waits.unmet_of(wait), row["issue"]),
            }
        )
    return out


def _ai_wait(unmet: Sequence[Mapping[str, Any]], origin: int) -> Optional[arrival.Wait]:
    """済んでいない条件 `unmet` のうち、元の Issue `origin` の人の行を待たせる AI の確認。残っていなければ None。"""
    left = [c["text"] for c in unmet if c["kind"] in _AI_KINDS and release_checks.split_origin(c["text"])[1] in (None, origin)]
    return arrival.held_until(AI_CHECK, f"残っている AI の確認: {' / '.join(left)}") if left else None
