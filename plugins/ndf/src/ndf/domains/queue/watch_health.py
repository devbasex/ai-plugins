"""`ndf supervisor` の健全さの見張り（#7198）: 決まった間隔で測り、しきい値を超えて自分で直せないものを Issue にする。

測りは子プロセス（`ndf supervisor --health`。`health`）が行うので、`git gc` のように長くかかっても計画の周は止まらない。スロットは使わない。
終わった測りの値は、計画のリポジトリの項目 `health` に見るものごとに並べて残し（`log`）、次のように扱う。

| 見るものの状態 | すること |
| --- | --- |
| しきい値を超え、同じ問題の Issue が開いていない | 根拠を添えて 1 件だけ起票し、流してよい範囲へ入れて判断へ渡す。担当者は起票の口が付ける |
| 同じ問題の Issue が開いている（ほかのマシンが作ったものも含む） | 起票せず、測った値を前の値と並べてコメントで足す |
| 見張りが起票した Issue が、上限の件数だけ開いている | 起票せず、次の間隔で見直す |
| 起票した Issue が閉じた | 次の間隔（定義に `settle_days` があれば、その日数の後）で測り直し、良くなったかを、閉じた Issue にコメントで残す |
| 比べる値がまだ無い（値が None） | 理由と内訳だけを残し、起票も測り直しもしない |
| 閉じても良くならなかった | 値がさらに悪くなるまで起票し直さない（人が行わないと決めて閉じた Issue を、繰り返し起票しない）。時間がたつだけで値が増える行（`Part.ages`）は、しきい値の中に戻るまで起票し直さない |

測るのに AI は呼ばない。定義の `advice` が真の見るもの（`token-use`（#7275）・`infra-cost`（#7288））だけは、起票すると決めた後に、減らし方を AI に 1 回聞く子プロセス
（`health_advice`）を起動し、終わった次の周で回答を載せて起票する。1 回の測りで聞くのは、しきい値に対して値のいちばん大きい 1 件だけである。聞けなければ起票せず、
次の間隔の測りで聞き直す。

定義の `status_only` が真の見るもの（`handoff-history`。#7346）は、自分で直してもしきい値を超えたままなら、起票せずに量を `--status` に出すだけにする。
その直しは AI を呼ぶので、使用量を計画の履歴へ残す。

定義の `cost` が真の見るものは、起票とコメントの文から額・アカウント・資源の識別子・計画にあるほかのリポジトリの名前を伏せ（`cost_text`）、起票した Issue を本筋の開発の Issue より
後の順に並べる（`behind_issues`）。

メインリポジトリの設定（`sub_patrols`）で決まるサブリポジトリでは、健全さの見張りを選んだものだけを、その設定の間隔で測る。前に測った時刻はほかの計画と
共有し、始めるときに共有の記録を書けた計画だけが測る（`_claim_due`。#7271）。

Issue の題には値を入れず、開いている同じ問題の Issue を題で見分ける。見るものを増やす手順は `health` にある。
"""

from __future__ import annotations

import sys
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple, Optional

from ndf import contracts
from ndf.contracts import limits
from ndf.core import tracker
from ndf.domains.queue import cost_text, elapsed, health, history, periodic_file
from ndf.domains.queue.health import KEY, LOOKED, POLICY, TABLES, Item
from ndf.domains.queue.patrol_rules import finish_shared, patrol_rule
from ndf.domains.queue.sub_patrols import HEALTH, INTERVAL
from ndf.domains.run import operation, record

if TYPE_CHECKING:
    from ndf.domains.queue.sub_patrols import Patrol
    from ndf.domains.queue.world import World

# 見張りが起票する Issue の題の先頭（開いている件数と、同じ問題の Issue を見分ける）
TITLE_HEAD = "健全さの見張り: "
BODY = "workflow/queue/health_issue.md"
# 見るものごとに計画へ残す、測った値の数（1 日 1 回の測りで、約 30 日前の値と比べる見るもの `test-growth` が使える長さ）
KEPT = 40
# 目標を設定していない見るものの状態
NO_TARGET = "目標の設定が無い"
# 計画のリポジトリの項目の初めの形: 流している測り（減らし方を AI に聞いていれば、聞いている行 `ask`）の起動の時刻・最後に測った時刻・結果の文・
# 測りの失敗の理由・行ごとの記録・見るものごとの最後に測った時刻・見るものごとの `--status` に出す表
EMPTY: Mapping[str, Any] = {"run": None, "at": None, "said": None, "error": None, "items": {}, LOOKED: {}, TABLES: {}}
ASK = "ask"
# 流している測りの、ほかの計画と共有する記録の名前の並びのキー
SHARED = "shared_records"
# 見るもの 1 つの記録: 測った値の並び・起票した Issue と、そのときの値と、値が増え方なら比べた元の量・閉じたのを見つけた時刻・閉じても良くならなかったときの値
FRESH: Mapping[str, Any] = {"log": [], "issue": None, "before": None, "base": None, "closed": None, "unhelped": None}


def _with_unit(value: Optional[float], unit: str) -> str:
    return "—" if value is None else f"{value:,.1f} {unit}".rstrip()


def _split_value(row: Mapping[str, Any], name: str) -> Any:
    """行によって持つ値（分けて測った行の値・`note`）。持たない行と、前のバージョンが計画に残した行では None。"""
    return row[name] if name in row else None


def _unit(item: Item, row: Mapping[str, Any]) -> str:
    """行の値に添える表記。行が持たなければ、見るもののもの。"""
    own = _split_value(row, "unit")
    return item.unit if own is None else str(own)


def _excess(row: Mapping[str, Any]) -> float:
    """値がしきい値の何倍か（表記の違う行の大きさを比べる）。しきい値が 0 か無ければ、値のまま。"""
    return float(row["value"]) / (row["bounds"][1] or 1)


def _number_line(item: Item, row: Mapping[str, Any], last: Optional[float]) -> str:
    """測った値を、前の値・目標・しきい値と並べた 1 文。"""
    now, before, target, threshold = (_with_unit(value, _unit(item, row)) for value in (row["value"], last, *row["bounds"]))
    return f"{now}（前の値 {before}・目標 {target}・しきい値 {threshold}）"


def _status_lines(item: Item, row: Mapping[str, Any], last: Optional[float]) -> list[str]:
    """測った値と、自分で直した結果と、値に添える文。"""
    fixed, note = row["fixed"], _split_value(row, "note")
    return [_number_line(item, row, last), *([] if fixed is None else [fixed["said"]]), *([] if note is None else [note])]


def _part_lines(parts: Mapping[str, float], last: Optional[Mapping[str, Any]]) -> list[str]:
    """値の内訳を、前の内訳と並べた根拠の行。前の内訳に無い名前（新しい内訳か、内訳を残していない記録）の前の値は出さない。"""
    before = last["parts"] if last is not None and "parts" in last else {}
    return [
        f"{name}: {_with_unit(now, '')}（前の値 {_with_unit(before[name] if name in before else None, '')}）" for name, now in parts.items()
    ]


def _evidence(item: Item, row: Mapping[str, Any]) -> str:
    fixed = row["fixed"]
    tried = [] if fixed is None else [f"自分で直した結果（直す前の値は {_with_unit(fixed['before'], _unit(item, row))}）: {fixed['said']}"]
    return "\n".join(f"- {line}" for line in [*row["evidence"], *tried])


def _issue_title(item: Item, row: Mapping[str, Any]) -> str:
    """起票する Issue の題。分けて測る見るものは、行の名前を添えて見分ける。"""
    return f"{TITLE_HEAD}{item.title}" + ("" if row["label"] is None else f"（{row['label']}）")


def _health_issue(item: Item, row: Mapping[str, Any], last: Optional[float], advice: Sequence[str]) -> str:
    """起票する Issue の本文。`advice` は AI が回答した減らし方の行。"""
    now, before, target, threshold = (_with_unit(value, _unit(item, row)) for value in (row["value"], last, *row["bounds"]))
    return contracts.load_text(BODY).format(
        id=item.id,
        what=item.what,
        now=now,
        last=before,
        target=target,
        threshold=threshold,
        evidence=_evidence(item, row),
        guide="\n".join([*advice, *item.guide]),
    )


def _after_fix(item: Item, row: Mapping[str, Any], before: float) -> tuple[bool, str]:
    """直しが入った後の値 `row` が、起票したときの値 `before` から良くなったかと、その文。"""
    target, unit = row["bounds"][0], _unit(item, row)
    reduced = not _split_value(row, "until_within") and row["value"] < before * (1 - limits.value(POLICY, "ratio"))
    better = (not row["over"] and target is not None) or reduced
    if target is None:
        state = NO_TARGET
    else:
        state = "まだしきい値を超えている" if row["over"] else "しきい値の中に戻った" if row["value"] > target else "目標に届いた"
    moved = "良くなった" if better else "良くなっていない"
    return (
        better,
        f"直しが入った後の測り直し: {moved}。{state}。起票したときは {_with_unit(before, unit)}、今は {_with_unit(row['value'], unit)}",
    )


class _Settling:
    """1 回の測りの結果を、見るものごとに Issue へ反映する。`opened` は見張りが起票した開いている Issue の番号 → 題、
    `asks` は、起票の前に減らし方を AI に聞く行。`advice` は AI が回答した行（聞く前は None）、`others` は計画にあるほかのリポジトリの名前。"""

    def __init__(self, world: World, main: str, most: int, others: Sequence[str], advice: Optional[Sequence[str]] = None) -> None:
        self.world, self.main, self.most, self.others = world, main, most, others
        self.name = partial(tracker.shown_ref, main)  # Issue の番号を、人が読む文に書く形
        self.opened: dict[int, str] = world.titled_all(main, TITLE_HEAD)
        self.asks: list[dict[str, Any]] = []
        self.advice = advice

    def settle(
        self, item: Item, row: Mapping[str, Any], kept: dict[str, Any], last: Optional[Mapping[str, Any]]
    ) -> tuple[str, Optional[int]]:
        """結果の文と、起票した Issue の番号（起票しなければ None）を返す。`kept` は見るものの記録で、起票・測り直しのたびに書き換える。"""
        if row["value"] is None:
            return "。".join(row["evidence"]), None
        value = None if last is None else last["value"]
        row = {**row, "evidence": [*row["evidence"], *_part_lines(row["parts"], last)]}
        said = _status_lines(item, row, value)
        if item.status_only:
            return "。".join(said), None
        if kept["issue"] is not None and self.world.issue_closed(self.main, kept["issue"]):
            said.append(self._remeasured(item, row, kept))
            if kept["closed"] is not None:
                return "。".join(said), None
        number = kept["issue"] or next((n for n, title in self.opened.items() if title == self._title(item, row)), None)
        if number is not None:
            said.append(self._add_numbers(item, row, kept, last, number))
            return "。".join(said), None
        if not row["over"]:
            kept["unhelped"] = None
            return "。".join(said), None
        why = self._reason_not_filed(row, kept)
        if why is not None:
            return "。".join([*said, why]), None
        if item.advice and self.advice is None:
            self.asks.append({"row": row, "last": last, "most": self.most})
            return "。".join([*said, "減らし方を AI に聞いてから起票する"]), None
        number = self._file(item, row, kept, value)
        return "。".join([*said, f"Issue {self.name(number)} を作った"]), number

    def _remeasured(self, item: Item, row: Mapping[str, Any], kept: dict[str, Any]) -> str:
        """起票した Issue が閉じた後: 初めは閉じたことだけを残し、次の間隔の値で、良くなったかを Issue に残す。
        直近の期間を数える見るものは、閉じる前の分が期間から出る日数（`settle_days`）だけ待つ。"""
        number = kept["issue"]
        if kept["closed"] is None:
            kept["closed"] = record.now()
            return f"Issue {self.name(number)} が閉じたので、{f'{item.settle_days:g} 日後' if item.settle_days else '次の間隔'}に測り直す"
        if elapsed.looked_lately({"at": kept["closed"]}, timedelta(days=item.settle_days).total_seconds()):
            return f"Issue {self.name(number)} が閉じてから {item.settle_days:g} 日たつまで、測り直しを待つ"
        better, said = _after_fix(item, row, kept["before"])
        self._comment(item, row, number, f"{said}\n\n{_evidence(item, row)}")
        unhelped = None if better else max(kept["before"], row["value"])  # 測り直しの時だけ低い値を、悪くなったかの元にしない
        kept.update(issue=None, before=None, base=None, closed=None, unhelped=unhelped)
        return f"{self.name(number)} の{said}"

    def _add_numbers(self, item: Item, row: Mapping[str, Any], kept: dict[str, Any], last: Optional[Mapping[str, Any]], number: int) -> str:
        """開いている Issue に値を足す。しきい値の中の値は、中に戻ったときに 1 回だけ足す。"""
        if kept["issue"] is None:  # ほかのマシンが作ったか、起票の直後に落ちた
            if _split_value(row, "base") is not None and not row["over"]:  # 増えた後の量と比べた値では、直ったかを言えない
                return f"Issue {self.name(number)} が開いている"
            kept.update(issue=number, before=row["value"], base=_split_value(row, "base"))
        kept["closed"] = None  # 開き直した Issue は、もう一度閉じてから測り直す
        if row["over"] or (last is not None and last["over"]):
            state = "しきい値を超えている" if row["over"] else NO_TARGET if row["bounds"][0] is None else "しきい値の中に戻った"
            self._comment(
                item,
                row,
                number,
                f"健全さの見張りの値: {_number_line(item, row, last and last['value'])}。{state}\n\n{_evidence(item, row)}",
            )
        return f"Issue {self.name(number)} が開いている"

    def _reason_not_filed(self, row: Mapping[str, Any], kept: Mapping[str, Any]) -> Optional[str]:
        """しきい値を超えていても起票しない理由。起票するなら None。"""
        unhelped = kept["unhelped"]
        if unhelped is not None and _split_value(row, "ages"):
            return "前の Issue で良くならなかったので、しきい値の中に戻るまで起票しない"
        if unhelped is not None and row["value"] <= unhelped * (1 + limits.value(POLICY, "ratio")):
            return "前の Issue で良くならなかったので、さらに悪くなるまで起票しない"
        if len(self.opened) >= self.most:
            return f"見張りの Issue が {len(self.opened)} 件開いていて上限（{self.most} 件）なので、起票しない"
        return None

    def _file(self, item: Item, row: Mapping[str, Any], kept: dict[str, Any], last: Optional[float]) -> int:
        body = self._shown(item, row, _health_issue(item, row, last, () if self.advice is None else self.advice))
        title = self._title(item, row)
        labels = [operation.LABEL] if item.operation and operation.HANDS_OVER else []
        number = self.world.file_new(self.main, title, body, labels)
        self.opened[number] = title
        kept.update(issue=number, before=row["value"], base=_split_value(row, "base"), unhelped=None)
        return number

    def _title(self, item: Item, row: Mapping[str, Any]) -> str:
        return self._shown(item, row, _issue_title(item, row))

    def _comment(self, item: Item, row: Mapping[str, Any], number: int, text: str) -> None:
        self.world.comment(self.main, number, self._shown(item, row, text))

    def _shown(self, item: Item, row: Mapping[str, Any], text: str) -> str:
        """Issue に書く文。費用を減らす見るものなら、額・アカウント・資源の識別子・ほかのリポジトリの名前を伏せる。"""
        resources = row["names"] if "names" in row else ()
        return cost_text.without_identifiers(text, self.world.private_names(), resources, self.others) if item.cost else text


def _shown_repo(world: World, main: str, entry: Mapping[str, Any]) -> str:
    """計画のリポジトリの `owner/repo`。リモートを読めなければディレクトリの名前。"""
    if entry["name"] is not None:
        return str(entry["name"])
    try:
        return world.repo_name(main)
    except Exception:  # noqa: BLE001 外部コマンド: リモートを読めなくても、分かる名前を伏せて起票を続ける
        return Path(main).name


def _other_repos(world: World, state: Mapping[str, Any], main: str, entry: Mapping[str, Any]) -> list[str]:
    """計画にある、起票先でないリポジトリの `owner/repo` と名前。起票先と同じ名前は含めない。"""
    own = _shown_repo(world, main, entry)
    found = {_shown_repo(world, key, one) for key, one in state["repos"].items() if key != main}
    kept = {own.lower(), own.rpartition("/")[2].lower()}
    return sorted(name for full in found for name in {full, full.rpartition("/")[2]} if name.lower() not in kept)


def _settle_rows(
    world: World, main: str, got: Mapping[str, Any], kept_items: dict[str, Any], others: Sequence[str]
) -> tuple[list[str], list[int], list[Any]]:
    """測りの結果の行を順に反映し、結果の文と、起票した Issue の番号と、減らし方を AI に聞く行を返す。`kept_items` は行ごとの記録で、書き換える。"""
    settling, items = _Settling(world, main, got["max_open"], others), health.health_items()
    said, filed = [f"設定の workflow.health.items に知らない見るものがある: {name}" for name in got["unknown"]], list[int]()
    for row in got["rows"]:
        name = row["id"]
        if row["error"] is not None:
            said.append(f"{name}: 測れない: {row['error']}")
            continue
        kept = {**FRESH, **(kept_items[name] if name in kept_items else {})}
        last = kept["log"][-1] if kept["log"] else None
        try:
            text, number = settling.settle(items[row["item"]], row, kept, last)
        except Exception as exc:  # noqa: BLE001 外部コマンド: Issue を読み書きできなくても、値を残して次の間隔で見直す
            text, number = f"Issue に反映できない: {type(exc).__name__}: {exc}", None
        kept["log"] = [*kept["log"], {"at": record.now(), "value": row["value"], "over": row["over"], "parts": row["parts"]}][-KEPT:]
        kept_items[name] = kept
        if row["label"] is None or row["over"] or kept["issue"] is not None:  # 分けて測った行は、超えたか Issue のあるものだけを文に出す
            said.append(f"{name}: {text}")
        filed += [] if number is None else [number]
    return said, filed, settling.asks


def _reflect_ended(world: World, main: str, entry: dict[str, Any], kept: Mapping[str, Any], others: Sequence[str]) -> list[str]:
    """終わった測りの結果を計画と Issue へ反映し、判断へ渡す出来事を返す。減らし方を AI に聞くものがあれば、しきい値に対して値のいちばん大きい 1 件を聞き始める。"""
    got, items, filed, asks = world.health_result(main), dict(kept["items"]), list[int](), list[Any]()
    said, error, run = "", got["error"], None
    for kind in kept["run"][SHARED] if SHARED in kept["run"] else ():
        finish_shared(world, main, kind)
    if error is None:
        try:
            texts, filed, asks = _settle_rows(world, main, got, items, others)
            said = " / ".join(texts) or "しきい値を超えたものは無い"
        except Exception as exc:  # noqa: BLE001 外部コマンド: 開いている Issue を読めなくても、計画は止めずに測り直す
            error = f"見張りの Issue を読めない: {type(exc).__name__}: {exc}"
    for row in got["rows"]:
        usage = row["fixed"].get("usage") if row["error"] is None and row["fixed"] is not None else None
        if usage is not None:
            history.keep_ended(entry, history.Row(history.HEALTH, history.END, None, None, f"自分で直した: {row['id']}", None, usage))
    if asks:
        ask = max(asks, key=lambda one: _excess(one["row"]))
        try:
            world.health_advise(main, ask["row"])
            run = {"at": record.now(), ASK: ask}
        except Exception as exc:  # noqa: BLE001 外部コマンド: 子を起動できなくても、値を残して次の間隔で聞き直す
            said = f"{said} / 減らし方を AI に聞き始められない: {type(exc).__name__}: {exc}"
    if error is not None:
        print(f"{main} の健全さの見張り: {error}", file=sys.stderr, flush=True)
    now = record.now()
    looked = {**kept[LOOKED], **(dict.fromkeys(got[LOOKED], now) if error is None else {})}
    entry[KEY] = {
        "run": run, "at": now, "said": said or error, "error": error, "items": items, LOOKED: looked, TABLES: {**kept[TABLES], **got[TABLES]},
    }  # fmt: skip
    return _plan_filed(main, entry, filed)


def _reflect_advice(world: World, main: str, entry: dict[str, Any], kept: Mapping[str, Any], others: Sequence[str]) -> list[str]:
    """AI に減らし方を聞き終えた行を起票し、判断へ渡す出来事を返す。聞けなければ起票せず、次の間隔の測りを待つ。"""
    ask, got, items = kept["run"][ASK], world.health_advised(main), dict(kept["items"])
    row, number, error = ask["row"], None, got["error"]
    seconds = (datetime.now(timezone.utc) - datetime.fromisoformat(kept["run"]["at"])).total_seconds()
    if error is None:
        one = dict(items[row["id"]])
        try:
            settling = _Settling(world, main, ask["most"], others, got["lines"])
            said, number = settling.settle(health.health_items()[row["item"]], row, one, ask["last"])
            items[row["id"]] = one
        except Exception as exc:  # noqa: BLE001 外部コマンド: 起票できなくても計画は止めず、次の間隔の測りから見直す
            error = f"Issue に反映できない: {type(exc).__name__}: {exc}"
    history.keep_ended(
        entry,
        history.Row(history.HEALTH, history.END, None, seconds, f"減らし方: {row['label'] or row['id']}", error, history.child_usage(got)),
    )
    entry[KEY] = {**kept, "run": None, "said": f"{row['id']}: {said if error is None else error}", "items": items}
    return _plan_filed(main, entry, [] if number is None else [number])


def _plan_filed(main: str, entry: dict[str, Any], filed: Sequence[int]) -> list[str]:
    """起票した Issue を計画へ入れ、判断へ渡す出来事を返す。"""
    periodic_file.plan_filed(entry, filed, patrol=HEALTH)
    return [f"健全さの見張りが Issue {tracker.shown_ref(main, n)} を作った（ほかの Issue と同じく、待機へ入れるかを決める）" for n in filed]


def behind_issues(entry: Mapping[str, Any]) -> set[int]:
    """本筋の開発の Issue より後の順に並べる、費用を減らす Issue。見張りが閉じたことを確かめて測り直すまで入る。"""
    found = entry.get(KEY)  # 前のバージョンの計画は項目を持たない
    issues = {} if found is None else {name: kept["issue"] for name, kept in found["items"].items() if kept["issue"] is not None}
    if not issues:
        return set()
    items = health.health_items()
    owners = {name: items.get(name.partition("/")[0]) for name in issues}
    return {issues[name] for name, item in owners.items() if item is not None and item.cost}


class RecordGroup(NamedTuple):
    """ほかの計画と共有する 1 つの記録 `kind` で前回の時期を数える見るもの `names` と、測る間隔の秒。"""

    kind: str
    names: list[str]
    seconds: float


def record_groups(looking: Iterable[str], frequency: Mapping[str, float]) -> list[RecordGroup]:
    """見ることにしたもの `looking` を、共有する記録ごとに分ける。自分の間隔を持つもの（`frequency` に ID がある）は 1 つずつ、ほかはまとめる。"""
    groups: dict[str, list[str]] = {}
    for name in looking:
        groups.setdefault(f"{HEALTH}-{name}" if name in frequency else HEALTH, []).append(name)
    return [RecordGroup(kind, names, frequency[INTERVAL if kind == HEALTH else names[0]]) for kind, names in groups.items()]


def _claim_due(world: World, main: str, kept: dict[str, Any], rule: Patrol) -> tuple[list[str], list[str]]:
    """メインリポジトリの設定の間隔 `rule` がたち、ほかの計画と共有する記録に始めると書けた、記録の名前と見るもの。

    記録の分け方は `record_groups` が持つ。ほかの計画が先に測っていれば、その時刻を `kept` に写して次の間隔を待つ。"""
    claimed, due = list[str](), list[str]()
    for kind, names, seconds in record_groups(world.health_intervals(main), rule.frequency):
        if not health.due_items(kept, dict.fromkeys(names, seconds)):
            continue
        seen = world.patrol_record(main, kind)
        if seen is not None and elapsed.looked_lately({"at": seen.at}, seconds):
            kept[LOOKED] = {**kept[LOOKED], **dict.fromkeys(names, seen.at)}
        elif world.begin_patrol(main, kind, seen):
            claimed.append(kind)
            due += names
    return claimed, due


def _start_if_due(world: World, main: str, entry: dict[str, Any], kept: dict[str, Any], rule: Optional[Patrol]) -> None:
    """間隔のたった見るものがあれば測りを起動する。`rule` はメインリポジトリの設定で決まる決まりで、その設定で決めなければ None。"""
    if rule is None:
        if not world.is_sub_repository(main) and health.due_items(kept, world.health_intervals(main)):
            world.health_measure(main)
            entry[KEY] = {**kept, "run": {"at": record.now()}}
        return
    if not rule.runs:
        return
    claimed, due = _claim_due(world, main, kept, rule)
    if claimed:
        world.health_measure(main, due)
        entry[KEY] = {**kept, "run": {"at": record.now(), SHARED: claimed}}
    elif kept[LOOKED]:
        entry[KEY] = kept


def observe_health(world: World, state: Mapping[str, Any], main: str, entry: dict[str, Any], paused: bool = False) -> list[str]:
    """終わった測りがあれば結果を反映し、流していなければ、間隔のたった見るものがあれば測りを起動する。判断へ渡す出来事を返す。

    中断の間（`paused`）・計画から外す途中・サブリポジトリ（自動で起票しない。#7103）では起動しない。
    ただしメインリポジトリの設定で決まるサブリポジトリは、その設定に従う（#7271）。"""
    found = entry.get(KEY)  # 前のバージョンの計画は項目を持たない
    kept = dict(EMPTY) if found is None else {**EMPTY, **found}
    if kept["run"] is not None:
        if world.health_running(main):
            return []
        others = _other_repos(world, state, main, entry)
        return (_reflect_advice if ASK in kept["run"] else _reflect_ended)(world, main, entry, kept, others)
    if entry["leaving"] or paused or (kept["error"] is not None and elapsed.looked_lately(kept, limits.seconds(POLICY))):
        return []
    try:
        _start_if_due(world, main, entry, kept, patrol_rule(world, state, main, entry, HEALTH))
    except Exception as exc:  # noqa: BLE001 外部コマンド: 設定の読み取りか起動に失敗しても、計画は止めずに測り直す
        error = f"健全さの測りを始められない: {type(exc).__name__}: {exc}"
        print(f"{main} の{error}", file=sys.stderr, flush=True)
        entry[KEY] = {**kept, "at": record.now(), "said": error, "error": error}
    return []
