"""cross-refactoring の配分の表を、履歴の実行の行から集計する。純粋な関数だけを置く（#3643。今の plugins/ndf の
refactor_lib/allocation.build_table と同等）。

- 配分の表は、履歴の実行の行の実測（その種類を含む直近 10 行の Σ秒 ÷ Σ件数）で `allocation_decide.decide` の値を
  置き換えたもので、保存しない。標本の無い手法は `structure/*` をまとめた値へ落とす
- 1 回の実行の状態から履歴の実行の行を作る（`run_row`）
- 履歴にはほかに、戻した項目の `rejected` の行と、実行の出口の `outcome` の行を足す。配分の表は `run` の行だけを読む
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf.domains.crossrefactor.allocation_decide import is_number

RUN_KIND = "run"  # 履歴の実行の行（`kind` を持たない旧い行も実行の行として読む）
REJECTED_KIND, OUTCOME_KIND = "rejected", "outcome"  # 戻した項目の行と、実行の出口の行
UNKNOWN = "不明"  # 読めなかった NDF のバージョンの集計名
STRUCTURE_PREFIX = "structure/"  # 改善項目の種類（`structure/<手法>`）
WINDOW = 10  # 種類ごとに遡る、その種類を含む行の数
DEFAULTS_SOURCE, HISTORY_SOURCE = "defaults", "history"  # 表の材料（`plan.table_source`）
SECTION_COUNT = {"verify": "items", "fix": "launches"}  # 実行の行の工程の区分と件数のキー（`drive` の `verify_stats`・`fix_stats` と同じ）
SECONDS = "seconds"  # 秒のキー


def _num(value: Any) -> float:
    """数として読めない値は 0 とみなす（手で直された行でも集計を止めない）。"""
    if not is_number(value):
        return 0.0
    return float(value)


def _mapping(holder: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    """`holder[key]` が object ならそれ、無い・形が違えば空。"""
    got = holder[key] if key in holder else None
    return got if isinstance(got, Mapping) else {}


def _per_unit(samples: Sequence[tuple[float, float]]) -> Optional[float]:
    """`(件数, 秒)` のうち件数が正の直近 `WINDOW` 個から、1 件あたりの分（Σ秒 ÷ Σ件数 ÷ 60）。無ければ None。"""
    recent = [s for s in samples if s[0] > 0][-WINDOW:]
    count = sum(c for c, _ in recent)
    return sum(s for _, s in recent) / count / 60 if count > 0 else None


def _field(holder: Mapping[str, Any], key: str) -> float:
    """`holder[key]` を数として読む（無い・読めなければ 0）。"""
    return _num(holder[key] if key in holder else None)


def _sample(entry: Mapping[str, Any], count_key: str) -> tuple[float, float]:
    return (_field(entry, count_key), _field(entry, SECONDS))


def _kind_samples(rows: Sequence[Mapping[str, Any]], kind: str) -> list[tuple[float, float]]:
    return [_sample(e, "count") for r in rows if (e := _mapping(_mapping(r, "kinds"), kind))]


def _structure_samples(rows: Sequence[Mapping[str, Any]]) -> list[tuple[float, float]]:
    """行ごとに `structure/*` を合算した標本（手法の標本が無いときの代わり）。"""
    out = []
    for r in rows:
        kinds = _mapping(r, "kinds")
        parts = [_sample(_mapping(kinds, n), "count") for n in kinds if str(n).startswith(STRUCTURE_PREFIX)]
        out.append((sum(c for c, _ in parts), sum(s for _, s in parts)))
    return out


def _section_samples(rows: Sequence[Mapping[str, Any]], section: str, count_key: str) -> list[tuple[float, float]]:
    return [_sample(e, count_key) for r in rows if (e := _mapping(r, section))]


def is_kind(row: Mapping[str, Any], kind: str) -> bool:
    """行の種類が `kind` か。`kind` を持たない旧い行は実行の行とみなす。"""
    return (row["kind"] if "kind" in row else RUN_KIND) == kind


def build_table(rows: Sequence[Mapping[str, Any]], values: Mapping[str, float]) -> dict[str, Any]:
    """履歴の実行の行から配分の表（分）を集計する。値が出ない種類は `values`（`allocation_decide.decide` の結果）で埋める。

    `source` は実行の行が 1 行でもあれば `history`、無ければ `defaults`（設定で上書きした値も `defaults` に含む）。
    """
    runs = [r for r in rows if is_kind(r, RUN_KIND)]
    names = sorted({str(n) for r in runs for n in _mapping(r, "kinds") if str(n).startswith(STRUCTURE_PREFIX)})
    kinds = {n: v for n in names if (v := _per_unit(_kind_samples(runs, n))) is not None}

    def pick(value: Optional[float], name: str) -> float:
        return float(values[name]) if value is None else value

    return {
        "source": HISTORY_SOURCE if runs else DEFAULTS_SOURCE,
        "test": pick(_per_unit(_kind_samples(runs, "test")), "test"),
        "verify": pick(_per_unit(_section_samples(runs, "verify", SECTION_COUNT["verify"])), "verify"),
        "fix": pick(_per_unit(_section_samples(runs, "fix", SECTION_COUNT["fix"])), "fix"),
        "structure": pick(_per_unit(_structure_samples(runs)), "structure"),
        "kinds": kinds,
    }


def item_estimate(table: Mapping[str, Any], technique: Any, tests: bool) -> dict[str, float]:
    """項目 1 件の見積り（分）。テストを足さない項目はテストの分を 0 にし、標本の無い手法は `structure` へ落とす。"""
    kinds = _mapping(table, "kinds")
    kind = f"{STRUCTURE_PREFIX}{technique}" if isinstance(technique, str) and technique else ""
    return {"test": float(table["test"]) if tests else 0.0, "implement": float(kinds[kind] if kind in kinds else table["structure"])}


def _technique(item: Mapping[str, Any]) -> str:
    got = item["technique"] if "technique" in item else None
    return got if isinstance(got, str) and got else "unknown"


def run_row(state: Mapping[str, Any], at: str) -> dict[str, Any]:
    """1 回の実行の状態から履歴の実行の行を作る。数えるのは採った項目の、コードを書いた工程の秒だけ。"""
    kinds: dict[str, dict[str, float]] = {}

    def add(kind: str, seconds: Any) -> None:
        bucket = kinds.setdefault(kind, {"count": 0, SECONDS: 0.0})
        bucket["count"] += 1
        bucket[SECONDS] = round(bucket[SECONDS] + _num(seconds), 1)

    raw = state["items"] if "items" in state else None
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, Mapping) or (item["status"] if "status" in item else None) != "adopted":
            continue
        spent = _mapping(item, "seconds")
        if "test" in spent:
            add("test", spent["test"])
        if "implement" in spent:
            add(f"{STRUCTURE_PREFIX}{_technique(item)}", spent["implement"])
    fix, verify = _mapping(state, "fix_stats"), _mapping(state, "verify_stats")
    return {
        "schema": 2,
        "kind": RUN_KIND,
        "at": at,
        "pr": state["pr"] if "pr" in state else None,
        "kinds": kinds,
        "verify": _section_row(verify, SECTION_COUNT["verify"]),
        "fix": _section_row(fix, SECTION_COUNT["fix"]),
    }


def add_stat(held: Mapping[str, Any], count_key: str, seconds: float) -> dict[str, Any]:
    """工程の集計（`verify_stats`・`fix_stats`）へ 1 件と秒を足した新しい集計。キーが無ければ 0 から数える。"""
    count = held[count_key] if count_key in held else 0
    spent = held[SECONDS] if SECONDS in held else 0.0
    return {count_key: count + 1, SECONDS: round(spent + seconds, 1)}


def _section_row(stats: Mapping[str, Any], count_key: str) -> dict[str, float]:
    """工程の集計（`verify_stats`・`fix_stats`）から履歴の行の区分（件数と秒）を作る。"""
    return {count_key: _field(stats, count_key), SECONDS: _field(stats, SECONDS)}


def rejected_row(item: Mapping[str, Any], reason: str, pr: int, at: str) -> dict[str, Any]:
    """原因と特定できて戻した項目の行。次の実行が同じ対象と手法の提案を見送る材料になる。"""
    return {
        "schema": 2,
        "kind": REJECTED_KIND,
        "at": at,
        "pr": pr,
        "path": item["path"] if "path" in item else None,
        "symbol": item["symbol"] if "symbol" in item else None,
        "technique": _technique(item),
        "reason": reason,
    }


def _adopted_items(state: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    raw = state["items"] if "items" in state else None
    return (
        [i for i in raw if isinstance(i, Mapping) and (i["status"] if "status" in i else None) == "adopted"]
        if isinstance(raw, list)
        else []
    )


def _measured(item: Mapping[str, Any]) -> Optional[tuple[Mapping[str, Any], Mapping[str, Any]]]:
    """項目の効き目の前後。どちらかが測れていなければ None。"""
    effect = _mapping(item, "effect")
    before, after = _mapping(effect, "before"), _mapping(effect, "after")
    return (before, after) if before and after else None


def _add_numbers(total: dict[str, float], values: Mapping[str, Any]) -> None:
    for key, value in values.items():
        if is_number(value):
            total[str(key)] = (total[str(key)] if str(key) in total else 0.0) + float(value)


def _effect_total(items: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """採った項目のうち前後が測れたものの、測定値ごとの前後の合計と、測れた項目の数。"""
    before: dict[str, float] = {}
    after: dict[str, float] = {}
    measured = 0
    for item in items:
        pair = _measured(item)
        if pair is not None:
            measured += 1
            _add_numbers(before, pair[0])
            _add_numbers(after, pair[1])
    return {"measured": measured, "before": before, "after": after}


def outcome_row(state: Mapping[str, Any], version: Optional[str], result: str, at: str) -> dict[str, Any]:
    """実行の出口（完了・責了・見送り・停止）の行。`result` は終わり方か停止の種類。"""
    merges = state["merges"] if "merges" in state else None
    items = _adopted_items(state)
    return {
        "schema": 2,
        "kind": OUTCOME_KIND,
        "at": at,
        "pr": state["pr"] if "pr" in state else None,
        "version": version,
        "result": result,
        "base_merged": any(isinstance(m, Mapping) and (m["source"] if "source" in m else None) == "base" for m in merges)
        if isinstance(merges, list)
        else False,
        "items": len(items),
        "effect": _effect_total(items),
    }


def _merge_effect(into: dict[str, Any], effect: Mapping[str, Any]) -> None:
    into["measured"] += int(_field(effect, "measured"))
    for side in ("before", "after"):
        _add_numbers(into[side], _mapping(effect, side))


def summarize(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """`outcome` の行を NDF のバージョンごとに集計する（最初に現れた順）。バージョンが読めない行は「不明」にまとめる。"""
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not is_kind(row, OUTCOME_KIND):
            continue
        got = row["version"] if "version" in row else None
        name = got if isinstance(got, str) and got else UNKNOWN
        entry = out.setdefault(
            name,
            {"version": name, "runs": 0, "results": {}, "base_merged": 0, "items": 0, "effect": {"measured": 0, "before": {}, "after": {}}},
        )
        result = str(row["result"]) if "result" in row else UNKNOWN
        entry["runs"] += 1
        entry["results"][result] = (entry["results"][result] if result in entry["results"] else 0) + 1
        entry["base_merged"] += 1 if (row["base_merged"] if "base_merged" in row else False) is True else 0
        entry["items"] += int(_field(row, "items"))
        _merge_effect(entry["effect"], _mapping(row, "effect"))
    return list(out.values())
