"""`ndf supervisor` の計画を、対象のチケットの抽出条件（`issues.redmine.filter`。#7178）で絞る所。

`TargetOps` は外の口（`world.World` が継ぐ）、ほかは計画の側（`observe` が呼ぶ）。条件の判定はここに置かず、管理先のアダプターが返した一覧をそのまま使う。
条件は Redmine のリポジトリだけが持つので、GitHub の Issue と、条件の無いリポジトリの計画は変えない。
"""

from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.core import tracker
from ndf.domains.queue import authors, start_waits
from ndf.domains.queue.scope import ASSIGNEE_UNREAD, AUTHORS, FILTERED, INSIDE, NEEDS_REASON, OUTSIDE_WHY, is_issue
from ndf.domains.queue.shape import FILTER_FAULT, UNBLOCK, drop_rows, named_in_plan, outside_scope
from ndf.domains.run import start_conditions, trackers


class TargetOps:
    """対象のチケットの一覧と、抽出条件を使えるかの読み取り。"""

    def in_scope(self: Any, main: str, scope: Optional[Mapping[str, str]]) -> authors.Inside:
        """人が決めた範囲 `scope`・作成者（#6000）・担当者（#7113）・サブリポジトリの必要な理由（#7104）で、流してよい範囲の中の開いている Issue。抽出条件があれば、当たるものだけ。"""
        issues = self._issues(main)
        found = authors.read_inside(
            issues.trust_source(), lambda: self._open_rows(main, issues), scope, self.limits(main), self.assignee(main), issues.my_id
        )
        if self.is_sub_repository(main):
            found = authors.require_reason(found, self._open_rows(main, issues))
        if issues.target_filter is None:
            return found
        left = {n for numbers in found.outside.values() for n in numbers}
        inside = sorted({r["number"] for r in self._open_rows(main, issues) if is_issue(r)} - left)
        return found._replace(numbers=inside, filtered=True)

    def filter_fault(self: Any, main: str) -> Optional[str]:
        """抽出条件が書かれているのに使えない理由（形の誤り・管理先を読めない・当たるチケットが無い）。条件が無いか使えていれば None。"""
        if not tracker.has_filter(Path(main)):
            return None
        try:
            self._open_rows(main, self._issues(main))
        except trackers.FAILURES as exc:
            return f"対象のチケットの抽出条件を使えないので、判断と新しい Issue を止める: {exc}"
        return None

    def waiting_among(self: Any, main: str, numbers: Sequence[int]) -> list[dict[str, Any]]:
        """Issue `numbers` のうち、条件待ちの開いているもの（`World.waiting_rows` と同じ形）。抽出条件の外の Issue も番号で読む。"""
        rows = self._issues(main).rows_of(numbers).values()
        waiting = [r for r in rows if r["state"] == "open" and start_conditions.LABEL in [m["name"] for m in r["labels"]]]
        return [start_waits.waits_row(r) for r in waiting]


def scan_hint(main: str) -> Optional[str]:
    """Redmine のリポジトリに抽出条件が無ければ、走査を案内する文（#7179）。条件があるか、ほかの管理先なら None。"""
    if tracker.kind_of(Path(main)) != tracker.REDMINE or tracker.has_filter(Path(main)):
        return None
    return (
        "Redmine のどのチケットがこのリポジトリの対象かの抽出条件が無いので、設定のプロジェクトの全部を対象にしている。"
        "ほかのリポジトリのチケットが混ざるなら、AI の会話で ndf tickets scan --write を打って条件を決める"
    )


def waiting_with_named(world: Any, main: str, entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """条件待ちの Issue。抽出条件があれば、人が名指しした条件の外の Issue も足す。"""
    found = world.waiting_rows(main)
    missing = named_in_plan(entry) - {r["number"] for r in found} if entry.get(FILTERED) else set()
    return [*found, *world.waiting_among(main, sorted(missing))] if missing else found


def copy_scope(entry: dict[str, Any], found: authors.Inside) -> None:
    """流してよい範囲の読み取り `found` を計画へ写す。名指しした Issue は流すので、外にあるものに数えない。

    抽出条件から外れた Issue は、キュー・止まり・人への質問・blocked by の待ちから外す。流している `ndf run` は止めない。"""
    entry[AUTHORS], entry[INSIDE], entry[ASSIGNEE_UNREAD], entry[FILTERED] = found.authors, found.numbers, found.unread, found.filtered
    entry[NEEDS_REASON] = found.needs_reason
    named = named_in_plan(entry)
    entry[OUTSIDE_WHY] = {why: left for why, numbers in found.outside.items() if (left := [n for n in numbers if n not in named])}
    if not found.filtered:
        return
    entry.setdefault(UNBLOCK, [])  # 前の形の計画の途中の周には項目が無い
    held = [*entry["queue"], *entry[UNBLOCK], *(row["issue"] for key in ("stuck", "asks") for row in entry[key])]
    # 条件に当たるが、人の決めた範囲・作成者・担当者で外にあるものは、今までどおり残す
    gone = outside_scope(entry, held) - {n for numbers in found.outside.values() for n in numbers}
    for key in ("queue", UNBLOCK):
        entry[key] = [n for n in entry[key] if n not in gone]
    for key in ("stuck", "asks"):
        drop_rows(entry, key, gone)


def fault_reason(world: Any, main: str, entry: Mapping[str, Any]) -> Optional[str]:
    """抽出条件を使えない理由（使えていれば None）。確かめる間の思わぬ失敗も、使えないとみなす（全部へ広げない）。
    理由が変わったら標準エラーで知らせる。"""
    try:
        fault = world.filter_fault(main)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 条件を確かめられない間は、対象の外のチケットを流さないよう止める
        fault = f"対象のチケットの抽出条件を確かめられない: {type(exc).__name__}: {exc}"
    if fault and fault != entry.get(FILTER_FAULT):
        print(f"{main}: {fault}", file=sys.stderr, flush=True)
    return fault
