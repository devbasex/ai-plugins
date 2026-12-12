"""提案からリファクタリング計画の項目を組む（#622）。

- 提案は `{"path", "symbol", "title", "reason"}` の辞書で、提案した担当（`by`）を持つ
- 課題が触る関数（`symbols_decide.Touched`）を指さない提案は採らずに見送る。計画の担当が返した項目も同じ検証を通す
- 同じ関数への同じ趣旨の提案（本文の先頭が同じ）は 1 つにまとめ、提案した担当を並べる
- 項目の番号は `I-001` から振る。項目の状態は `open`（未着手）・`adopted`（採った）・`reverted`（戻した）・`deferred`（見送った）
- 担当の回答の行は `kept_row` を通した形だけを扱う（#5037）。当たらない判定（`exempted`）は、同じ関数を指す提案から項目へ機械で移し、
  今の有効性を `exempt_state` で持つ。この欄は担当の回答から受け取らない
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from enum import StrEnum
from typing import Any

from ndf.core.converge import oscillation
from ndf.domains.crossrefactor import budget_decide, judge_decide, symbols_decide

FIELDS = ("path", "symbol", "title")
# 計画の項目が持つ欄（起動指示で求めた欄と、提案をそのまま項目にするときの担当）。計画の担当が足したほかの欄は持たない
# （`ndf refactor state` が項目を結果の items へそのまま出すため、結果のコントラクトの欄と名前が重なりうる）
CARRIED = ("exempted", "exempted_commit", "shown_path", "shown_symbol")
PLANNED = (*FIELDS, "reason", "by", "tier", "technique", "tests", "from", *CARRIED)
# 担当の回答から受け取る自由記述の欄と、識別子の欄の形
TEXTS = ("title", "reason", "evidence", "item")
_TECHNIQUE = re.compile(r"[a-z][a-z0-9_/-]{0,59}")
_PROPOSAL_ID = re.compile(r"P-[0-9]{3,}")
# 文の並びを伏せる関数（環境の定義の値と、既知の形の秘密）
Cleaner = Callable[[Sequence[str]], Sequence[str]]


class Status(StrEnum):
    OPEN = "open"
    ADOPTED = "adopted"
    REVERTED = "reverted"
    DEFERRED = "deferred"


class ExemptState(StrEnum):
    """項目の当たらない判定の今の有効性。`plan_items` と実行点の確かめだけが置く。"""

    ACCEPTED = "accepted"
    UNMATCHED = "unmatched"
    UNBOUND = "unbound"
    REVOKED = "revoked"


# 見送った項目の固定の理由（受理していない判定と担当の理由を載せない）
EXEMPT_REASONS = {
    ExemptState.UNMATCHED: "当たらない判定が定義に合わないため見送った",
    ExemptState.UNBOUND: "提案との結び付けを確かめられない",
    ExemptState.REVOKED: "当たらない判定が今の定義に合わなくなったため見送った",
}


def exempt_reason(item: Mapping[str, Any]) -> str:
    """見送った項目の固定の理由。定義に合わないものは、形に合う番号（C1〜C4）だけを添える。"""
    state = ExemptState(item["exempt_state"])
    if state != ExemptState.UNMATCHED:
        return EXEMPT_REASONS[state]
    numbers = sorted({str(r["item"]) for r in item["exempted"] if r["item"] and not r["matched"]})
    return EXEMPT_REASONS[state] + (f"（{'・'.join(numbers)}）" if numbers else "")


def accepted(item: Mapping[str, Any]) -> bool:
    """受理した当たらない判定を持つ項目か。"""
    return item.get("exempt_state") == ExemptState.ACCEPTED


def _complete(p: Mapping[str, Any]) -> bool:
    return all(isinstance(p.get(f), str) and p[f] for f in FIELDS)


def _reason(p: Mapping[str, Any]) -> str:
    return p["reason"] if isinstance(p.get("reason"), str) else ""


def _key(p: Mapping[str, Any]) -> tuple[str, str, str]:
    return (str(p["path"]), str(p["symbol"]), oscillation.finding_key(str(p["title"])))


def judgements(row: Mapping[str, Any]) -> list[tuple[str, Mapping[str, Any]]]:
    """項目か提案の当たらない判定（残す形）と、突き合わせた定義のコミットの組。無ければ空。"""
    return [(row["exempted_commit"], r) for r in row["exempted"]] if row.get("exempted") else []


def _placed_names(row: Mapping[str, Any], touched: symbols_decide.Touched, clean: Cleaner) -> dict[str, str]:
    """`path` と `symbol` の保存する値。範囲の検査は伏せる前の値で行い、実行に要る範囲の中の値だけを元のまま残す。

    元のまま残した値には、伏せた表示用の値（`shown_path`・`shown_symbol`）を並べる。ほかは伏せた値だけを残す。
    """
    path, symbol = row.get("path"), row.get("symbol")
    out: dict[str, str] = {}
    if isinstance(path, str):
        inside = path in touched.symbols or path in touched.whole_files
        shown = str(clean([path])[0])
        out.update({"path": path, "shown_path": shown} if inside else {"path": shown})
    if isinstance(symbol, str):
        inside = path in touched.symbols and symbols_decide.in_touched(row, touched)
        shown = str(clean([symbol])[0])
        out.update({"symbol": symbol, "shown_symbol": shown} if inside else {"symbol": shown})
    return out


def _fixed_fields(row: Mapping[str, Any]) -> dict[str, Any]:
    """決まった値だけを取る欄。形の違う値は書き出さずに捨てる（`from` の知らない番号は空の文字列にして、欠けと分ける）。"""
    out: dict[str, Any] = {k: row[k] for k in (judge_decide.FEASIBLE, "tests") if isinstance(row.get(k), bool)}
    tier, technique, source = (row.get(k) for k in ("tier", "technique", "from"))
    if isinstance(tier, str) and tier in budget_decide.TIER_ORDER:
        out["tier"] = tier
    if isinstance(technique, str) and _TECHNIQUE.fullmatch(technique):
        out["technique"] = technique
    if isinstance(source, list):
        out["from"] = [s if isinstance(s, str) and _PROPOSAL_ID.fullmatch(s) else "" for s in source]
    return out


def kept_row(
    row: Mapping[str, Any], touched: symbols_decide.Touched, clean: Cleaner, judge: Callable[[object], list[dict[str, Any]]], commit: str
) -> dict[str, Any]:
    """担当の回答の 1 行から、保存してよい形を作る（#5037）。知らない欄は捨てる。

    当たらない判定は `judge` で突き合わせた残す形にし、突き合わせた定義のコミット `commit` を並べる。
    """
    out: dict[str, Any] = {k: str(clean([row[k]])[0]) for k in TEXTS if isinstance(row.get(k), str)}
    out.update(_placed_names(row, touched, clean))
    out.update(_fixed_fields(row))
    if "technique" in out:
        out["technique"] = str(clean([out["technique"]])[0])
    rows = judge(row["exempted"]) if "exempted" in row else []
    if rows:
        out.update(exempted=rows, exempted_commit=commit)
    return out


def _add_exempted(into: dict[str, Any], source: Mapping[str, Any]) -> None:
    """`source` の当たらない判定を `into` の並びの後ろに足す（同じ行は増やさない）。"""
    if not source.get("exempted"):
        return
    held = list(into["exempted"]) if "exempted" in into else []
    into["exempted"] = held + [r for r in source["exempted"] if r not in held]
    into.setdefault("exempted_commit", source["exempted_commit"])


def merge_proposals(by_runtime: Mapping[str, Iterable[Mapping[str, Any]]]) -> tuple[list[dict[str, Any]], int]:
    """担当ごとの提案を 1 つの並びへまとめ、番号（`P-001` から）を振る。返すのは (まとめた提案, 形の違う提案の数)。"""
    merged: dict[tuple[str, str, str], dict[str, Any]] = {}
    broken = 0
    for runtime, proposals in by_runtime.items():
        for p in proposals:
            if not _complete(p):
                broken += 1
                continue
            shown = {k: p[k] for k in ("shown_path", "shown_symbol") if k in p}
            got = merged.setdefault(_key(p), {**{f: str(p[f]) for f in FIELDS}, "reason": _reason(p), "by": [], **shown})
            got["by"].append(runtime)
            _add_exempted(got, p)
    return [{"id": f"P-{n:03d}", **p} for n, p in enumerate(merged.values(), start=1)], broken


def _cannot_attach(
    item: Mapping[str, Any], same: Sequence[Mapping[str, Any]], proposals: Sequence[Mapping[str, Any]], touched: symbols_decide.Touched
) -> bool:
    """当たらない判定を持つ提案との結び付けを確かめられないか。`same` は項目と同じ関数を指す提案。"""
    by_id = {p["id"]: p for p in proposals}
    source = item["from"] if "from" in item else []
    named = [by_id[s] for s in source if s in by_id]
    if any(p.get("exempted") for p in (*same, *named)):
        if not source or len(named) != len(source) or not same or any(p not in same for p in named):
            return True
    near = [p for p in proposals if p.get("exempted") and p["path"] == item["path"]]
    unresolved = [p for p in (item, *near) if symbols_decide.resolve_symbol(p["path"], p["symbol"], touched) is None]
    return bool(near and unresolved)


def _attach_exempted(item: dict[str, Any], proposals: Sequence[Mapping[str, Any]], touched: symbols_decide.Touched) -> None:
    """提案の当たらない判定を項目へ移し、判定の状態を置く。受理できない項目は固定の理由で見送る。

    移す判定が無ければ結び付けを確かめない（これまでの範囲の検査だけで決める）。
    """
    name = symbols_decide.resolve_symbol(item["path"], item["symbol"], touched)
    same = [
        p
        for p in proposals
        if name is not None and p["path"] == item["path"] and symbols_decide.resolve_symbol(p["path"], p["symbol"], touched) == name
    ]
    for p in same:
        _add_exempted(item, p)
    if _cannot_attach(item, same, proposals, touched):
        state = ExemptState.UNBOUND
    elif not item.get("exempted"):
        return
    else:
        state = ExemptState.ACCEPTED if all(r["matched"] for r in item["exempted"]) else ExemptState.UNMATCHED
    item["exempt_state"] = state.value
    if state != ExemptState.ACCEPTED:
        item.update(status=Status.DEFERRED.value, reason=exempt_reason(item))


def plan_items(
    planned: Iterable[Mapping[str, Any]], touched: symbols_decide.Touched, proposals: Sequence[Mapping[str, Any]] = ()
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """計画の項目を、触る関数を指すもの（番号と状態を振る）と範囲外で見送るものへ分ける。

    `proposals` は `merge_proposals` の提案で、同じ関数を指すものの当たらない判定を項目へ移す（`_attach_exempted`）。
    """
    complete = [{k: p[k] for k in PLANNED if k in p} for p in planned if _complete(p)]
    kept, skipped = symbols_decide.split_by_touched(complete, touched)
    items = [{**p, "id": f"I-{n:03d}", "status": Status.OPEN.value} for n, p in enumerate(kept, start=1)]
    for item in items:
        _attach_exempted(item, proposals, touched)
    return items, [{**p, "reason": why} for p, why in skipped]


def next_open(items: Iterable[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    """未着手の最初の項目。無ければ None。"""
    return next((i for i in items if i["status"] == Status.OPEN.value), None)


def counts(items: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    """状態ごとの項目の数（metrics に出す）。"""
    out = {s.value: 0 for s in Status}
    for i in items:
        out[str(i["status"])] += 1
    return out
