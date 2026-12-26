"""`ndf supervisor` の健全さの見張り（#7198）: 決まった間隔で測り、しきい値を超えて自分で直せないものを Issue にする。AI は呼ばない。

測りは子プロセス（`ndf supervisor --health`。`health`）が行うので、`git gc` のように長くかかっても計画の周は止まらない。スロットは使わない。
終わった測りの値は、計画のリポジトリの項目 `health` に見るものごとに並べて残し（`log`）、次のように扱う。

| 見るものの状態 | すること |
| --- | --- |
| しきい値を超え、同じ問題の Issue が開いていない | 根拠を添えて 1 件だけ起票し、流してよい範囲へ入れて判断へ渡す。担当者は起票の口が付ける |
| 同じ問題の Issue が開いている（ほかのマシンが作ったものも含む） | 起票せず、測った値を前の値と並べてコメントで足す |
| 見張りが起票した Issue が、上限の件数だけ開いている | 起票せず、次の間隔で見直す |
| 起票した Issue が閉じた | 次の間隔（定義に `settle_days` があれば、その日数の後）で測り直し、良くなったかを、閉じた Issue にコメントで残す |
| 比べる値がまだ無い（値が None） | 理由と内訳だけを残し、起票も測り直しもしない |
| 閉じても良くならなかった | 値がさらに悪くなるまで起票し直さない（人が行わないと決めて閉じた Issue を、繰り返し起票しない） |

Issue の題には値を入れず、開いている同じ問題の Issue を題で見分ける。見るものを増やす手順は `health` にある。
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from datetime import timedelta
from functools import partial
from typing import TYPE_CHECKING, Any, Optional

from ndf import contracts
from ndf.contracts import limits
from ndf.core import tracker
from ndf.domains.queue import health, periodic_file
from ndf.domains.queue.health import KEY, POLICY, Item
from ndf.domains.run import operation, record

if TYPE_CHECKING:
    from ndf.domains.queue.world import World

# 見張りが起票する Issue の題の先頭（開いている件数と、同じ問題の Issue を見分ける）
TITLE_HEAD = "健全さの見張り: "
BODY = "workflow/queue/health_issue.md"
# 見るものごとに計画へ残す、測った値の数（1 日 1 回の測りで、約 30 日前の値と比べる見るもの `test-growth` が使える長さ）
KEPT = 40
# 目標を設定していない見るものの状態
NO_TARGET = "目標の設定が無い"
# 計画のリポジトリの項目の初めの形: 流している測りの起動の時刻・最後に測った時刻・結果の文・測りの失敗の理由・見るものごとの記録
EMPTY: Mapping[str, Any] = {"run": None, "at": None, "said": None, "error": None, "items": {}}
# 見るもの 1 つの記録: 測った値の並び・起票した Issue と、そのときの値・閉じたのを見つけた時刻・閉じても良くならなかったときの値
FRESH: Mapping[str, Any] = {"log": [], "issue": None, "before": None, "closed": None, "unhelped": None}


def _with_unit(value: Optional[float], unit: str) -> str:
    return "—" if value is None else f"{value:,.1f} {unit}".rstrip()


def _number_line(item: Item, row: Mapping[str, Any], last: Optional[float]) -> str:
    """測った値を、前の値・目標・しきい値と並べた 1 文。"""
    now, before, target, threshold = (_with_unit(value, item.unit) for value in (row["value"], last, *row["bounds"]))
    return f"{now}（前の値 {before}・目標 {target}・しきい値 {threshold}）"


def _part_lines(parts: Mapping[str, float], last: Optional[Mapping[str, Any]]) -> list[str]:
    """値の内訳を、前の内訳と並べた根拠の行。前の内訳に無い名前（新しい内訳か、内訳を残していない記録）の前の値は出さない。"""
    before = last["parts"] if last is not None and "parts" in last else {}
    return [
        f"{name}: {_with_unit(now, '')}（前の値 {_with_unit(before[name] if name in before else None, '')}）" for name, now in parts.items()
    ]


def _evidence(item: Item, row: Mapping[str, Any]) -> str:
    fixed = row["fixed"]
    tried = [] if fixed is None else [f"自分で直した結果（直す前の値は {_with_unit(fixed['before'], item.unit)}）: {fixed['said']}"]
    return "\n".join(f"- {line}" for line in [*row["evidence"], *tried])


def _health_issue(item: Item, row: Mapping[str, Any], last: Optional[float]) -> tuple[str, str]:
    """起票する Issue の題と本文。"""
    now, before, target, threshold = (_with_unit(value, item.unit) for value in (row["value"], last, *row["bounds"]))
    body = contracts.load_text(BODY).format(
        id=item.id,
        what=item.what,
        now=now,
        last=before,
        target=target,
        threshold=threshold,
        evidence=_evidence(item, row),
        guide="\n".join(item.guide),
    )
    return f"{TITLE_HEAD}{item.title}", body


def _after_fix(item: Item, row: Mapping[str, Any], before: float) -> tuple[bool, str]:
    """直しが入った後の値 `row` が、起票したときの値 `before` から良くなったかと、その文。"""
    target = row["bounds"][0]
    better = (not row["over"] and target is not None) or row["value"] < before * (1 - limits.value(POLICY, "ratio"))
    if target is None:
        state = NO_TARGET
    else:
        state = "まだしきい値を超えている" if row["over"] else "しきい値の中に戻った" if row["value"] > target else "目標に届いた"
    moved = "良くなった" if better else "良くなっていない"
    return (
        better,
        f"直しが入った後の測り直し: {moved}。{state}。起票したときは {_with_unit(before, item.unit)}、今は {_with_unit(row['value'], item.unit)}",
    )


class _Settling:
    """1 回の測りの結果を、見るものごとに Issue へ反映する。`opened` は見張りが起票した開いている Issue の番号 → 題。"""

    def __init__(self, world: World, main: str, most: int) -> None:
        self.world, self.main, self.most = world, main, most
        self.name = partial(tracker.shown_ref, main)  # Issue の番号を、人が読む文に書く形
        self.opened: dict[int, str] = world.titled_all(main, TITLE_HEAD)

    def settle(
        self, item: Item, row: Mapping[str, Any], kept: dict[str, Any], last: Optional[Mapping[str, Any]]
    ) -> tuple[str, Optional[int]]:
        """結果の文と、起票した Issue の番号（起票しなければ None）を返す。`kept` は見るものの記録で、起票・測り直しのたびに書き換える。"""
        if row["value"] is None:
            return "。".join(row["evidence"]), None
        value = None if last is None else last["value"]
        row = {**row, "evidence": [*row["evidence"], *_part_lines(row["parts"], last)]}
        said = [_number_line(item, row, value)]
        if row["fixed"] is not None:
            said.append(row["fixed"]["said"])
        if kept["issue"] is not None and self.world.issue_closed(self.main, kept["issue"]):
            said.append(self._remeasured(item, row, kept))
            if kept["closed"] is not None:
                return "。".join(said), None
        number = kept["issue"] or next((n for n, title in self.opened.items() if title == f"{TITLE_HEAD}{item.title}"), None)
        if number is not None:
            said.append(self._add_numbers(item, row, kept, last, number))
            return "。".join(said), None
        if not row["over"]:
            kept["unhelped"] = None
            return "。".join(said), None
        why = self._reason_not_filed(row, kept)
        if why is not None:
            return "。".join([*said, why]), None
        number = self._file(item, row, kept, value)
        return "。".join([*said, f"Issue {self.name(number)} を作った"]), number

    def _remeasured(self, item: Item, row: Mapping[str, Any], kept: dict[str, Any]) -> str:
        """起票した Issue が閉じた後: 初めは閉じたことだけを残し、次の間隔の値で、良くなったかを Issue に残す。
        直近の期間を数える見るものは、閉じる前の分が期間から出る日数（`settle_days`）だけ待つ。"""
        number = kept["issue"]
        if kept["closed"] is None:
            kept["closed"] = record.now()
            return f"Issue {self.name(number)} が閉じたので、{f'{item.settle_days:g} 日後' if item.settle_days else '次の間隔'}に測り直す"
        if periodic_file.looked_lately({"at": kept["closed"]}, timedelta(days=item.settle_days).total_seconds()):
            return f"Issue {self.name(number)} が閉じてから {item.settle_days:g} 日たつまで、測り直しを待つ"
        better, said = _after_fix(item, row, kept["before"])
        self.world.comment(self.main, number, f"{said}\n\n{_evidence(item, row)}")
        kept.update(issue=None, before=None, closed=None, unhelped=None if better else row["value"])
        return f"{self.name(number)} の{said}"

    def _add_numbers(self, item: Item, row: Mapping[str, Any], kept: dict[str, Any], last: Optional[Mapping[str, Any]], number: int) -> str:
        """開いている Issue に値を足す。しきい値の中の値は、中に戻ったときに 1 回だけ足す。"""
        if kept["issue"] is None:  # ほかのマシンが作ったか、起票の直後に落ちた
            kept.update(issue=number, before=row["value"])
        kept["closed"] = None  # 開き直した Issue は、もう一度閉じてから測り直す
        if row["over"] or (last is not None and last["over"]):
            state = "しきい値を超えている" if row["over"] else NO_TARGET if row["bounds"][0] is None else "しきい値の中に戻った"
            self.world.comment(
                self.main,
                number,
                f"健全さの見張りの値: {_number_line(item, row, last and last['value'])}。{state}\n\n{_evidence(item, row)}",
            )
        return f"Issue {self.name(number)} が開いている"

    def _reason_not_filed(self, row: Mapping[str, Any], kept: Mapping[str, Any]) -> Optional[str]:
        """しきい値を超えていても起票しない理由。起票するなら None。"""
        unhelped = kept["unhelped"]
        if unhelped is not None and row["value"] <= unhelped * (1 + limits.value(POLICY, "ratio")):
            return "前の Issue で良くならなかったので、さらに悪くなるまで起票しない"
        if len(self.opened) >= self.most:
            return f"見張りの Issue が {len(self.opened)} 件開いていて上限（{self.most} 件）なので、起票しない"
        return None

    def _file(self, item: Item, row: Mapping[str, Any], kept: dict[str, Any], last: Optional[float]) -> int:
        title, body = _health_issue(item, row, last)
        labels = [operation.LABEL] if item.operation and operation.HANDS_OVER else []
        number = self.world.file_new(self.main, title, body, labels)
        self.opened[number] = title
        kept.update(issue=number, before=row["value"], unhelped=None)
        return number


def _settle_rows(world: World, main: str, got: Mapping[str, Any], kept_items: dict[str, Any]) -> tuple[list[str], list[int]]:
    """測りの結果の行を順に反映し、結果の文と、起票した Issue の番号を返す。`kept_items` は見るものごとの記録で、書き換える。"""
    settling, items = _Settling(world, main, got["max_open"]), health.health_items()
    said, filed = [f"設定の workflow.health.items に知らない見るものがある: {name}" for name in got["unknown"]], list[int]()
    for row in got["rows"]:
        name = row["id"]
        if row["error"] is not None:
            said.append(f"{name}: 測れない: {row['error']}")
            continue
        kept = {**FRESH, **(kept_items[name] if name in kept_items else {})}
        last = kept["log"][-1] if kept["log"] else None
        try:
            text, number = settling.settle(items[name], row, kept, last)
        except Exception as exc:  # noqa: BLE001 外部コマンド: Issue を読み書きできなくても、値を残して次の間隔で見直す
            text, number = f"Issue に反映できない: {type(exc).__name__}: {exc}", None
        kept["log"] = [*kept["log"], {"at": record.now(), "value": row["value"], "over": row["over"], "parts": row["parts"]}][-KEPT:]
        kept_items[name] = kept
        said.append(f"{name}: {text}")
        filed += [] if number is None else [number]
    return said, filed


def _reflect_ended(world: World, main: str, entry: dict[str, Any], kept: Mapping[str, Any]) -> list[str]:
    """終わった測りの結果を計画と Issue へ反映し、判断へ渡す出来事を返す。"""
    got, items, filed = world.health_result(main), dict(kept["items"]), list[int]()
    said, error = "", got["error"]
    if error is None:
        try:
            texts, filed = _settle_rows(world, main, got, items)
            said = " / ".join(texts) or "見るものが無い"
        except Exception as exc:  # noqa: BLE001 外部コマンド: 開いている Issue を読めなくても、計画は止めずに測り直す
            error = f"見張りの Issue を読めない: {type(exc).__name__}: {exc}"
    if error is not None:
        print(f"{main} の健全さの見張り: {error}", file=sys.stderr, flush=True)
    entry[KEY] = {"run": None, "at": record.now(), "said": said or error, "error": error, "items": items}
    periodic_file.plan_filed(entry, filed)
    return [f"健全さの見張りが Issue {tracker.shown_ref(main, n)} を作った（ほかの Issue と同じく、待機へ入れるかを決める）" for n in filed]


def observe_health(world: World, main: str, entry: dict[str, Any], paused: bool = False) -> list[str]:
    """終わった測りがあれば結果を反映し、流していなければ、間隔がたっていれば測りを起動する。判断へ渡す出来事を返す。

    中断の間（`paused`）・計画から外す途中・サブリポジトリ（自動で起票しない。#7103）では起動しない。"""
    found = entry.get(KEY)  # 前のバージョンの計画は項目を持たない
    kept = dict(EMPTY) if found is None else {**EMPTY, **found}
    if kept["run"] is not None:
        return [] if world.health_running(main) else _reflect_ended(world, main, entry, kept)
    every = health.health_interval() if kept["error"] is None else limits.seconds(POLICY)
    if entry["leaving"] or paused or periodic_file.looked_lately(kept, every):
        return []
    try:
        if not world.is_sub_repository(main):
            world.health_measure(main)
            entry[KEY] = {**kept, "run": {"at": record.now()}}
    except Exception as exc:  # noqa: BLE001 外部コマンド: 設定の読み取りか起動に失敗しても、計画は止めずに測り直す
        error = f"健全さの測りを始められない: {type(exc).__name__}: {exc}"
        print(f"{main} の{error}", file=sys.stderr, flush=True)
        entry[KEY] = {**kept, "at": record.now(), "said": error, "error": error}
    return []
