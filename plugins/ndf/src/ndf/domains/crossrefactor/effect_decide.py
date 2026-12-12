"""項目の効き目（対象の関数の複雑度と行数がどれだけ減るか）の基準と集計。純粋な関数だけを置く（#4879）。

- 効き目の小さい項目に実装の費用を使わないよう、予算で選ぶ前に `screen` を当てる。基準の既定値は上限の方針が持ち、
  プロジェクトは `.ndf/project.json` の `refactor.effect_floor` で変えられる
- 計画の担当は減らすものの種類（`effect_kinds`）を申告する。担当が結果を返さず提案をそのまま項目にするときは申告が
  無いので、前の取り消しと測定値だけを見る（`require_kind` が偽）
- 測れない項目（対応しない言語・関数でない対象）は、値が無いことを理由に見送らない
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf.contracts import limits
from ndf.domains.crossrefactor.items_decide import TECHNIQUE, Status

FLOOR_POLICY = "cross-refactoring.effect-floor"
# 関数ごとに測る値。上限の方針のキーと効き目の種類も同じ名前を使う
MEASURES = ("complexity", "length")
DUPLICATION = "duplication"
KINDS = (*MEASURES, DUPLICATION)
FILES_LINES = "files_lines"
MEASURED = "measured"
NO_KIND = "複雑度・行数・重複のどれを減らすかの申告が無い"
NO_DUPLICATE = "重複を消す相手の場所が無いか、実在を確かめられない"


def effect_floor(project: Mapping[str, Any]) -> dict[str, int]:
    """基準 `{complexity, length}`。プロジェクトの設定に書いたキーだけが既定値に代わる（値の形は設定のスキーマが確かめる）。"""
    refactor = project["refactor"] if "refactor" in project else {}
    declared = refactor["effect_floor"] if "effect_floor" in refactor else {}
    return {key: declared[key] if key in declared else int(limits.value(FLOOR_POLICY, key)) for key in MEASURES}


def declared_kinds(item: Mapping[str, Any]) -> list[str]:
    """申告した効き目の種類のうち、知っている値。配列でない申告は、申告なしとして扱う。"""
    declared = item.get("effect_kinds")
    return [kind for kind in KINDS if kind in declared] if isinstance(declared, list) else []


def _rejection(item: Mapping[str, Any], rejected: Sequence[Mapping[str, Any]]) -> Optional[str]:
    """同じ対象と手法の前の取り消しがあり、対処の申告が無いときの見送る理由。"""
    answer = item.get("answers_rejection")
    if isinstance(answer, str) and answer.strip():
        return None
    same = [r for r in rejected if all(r.get(key) == item.get(key) for key in ("path", "symbol", TECHNIQUE))]
    return f"前に取り消した項目と同じで、その理由への対処が無い: {same[-1].get('reason')}" if same else None


def screen(
    item: Mapping[str, Any],
    before: Optional[Mapping[str, int]],
    duplicate_ok: bool,
    rejected: Sequence[Mapping[str, Any]],
    require_kind: bool,
    floor: Mapping[str, int],
) -> Optional[str]:
    """項目を見送る理由。残すなら None。`before` は対象の関数の値（測れなければ None）、`duplicate_ok` は重複の相手が実在するか。"""
    again = _rejection(item, rejected)
    if again is not None:
        return again
    if require_kind:
        kinds = declared_kinds(item)
        if not kinds:
            return NO_KIND
        if DUPLICATION in kinds and duplicate_ok:
            return None
        if kinds == [DUPLICATION]:
            return NO_DUPLICATE
    if before is None or any(before[key] >= floor[key] for key in MEASURES):
        return None
    return (
        f"対象の関数が効き目の基準より小さい（複雑度 {before['complexity']}・行数 {before['length']}。"
        f"基準は複雑度 {floor['complexity']} 以上か行数 {floor['length']} 以上）"
    )


def after_of(target: Optional[Mapping[str, int]], added: Sequence[Mapping[str, int]]) -> Optional[dict[str, int]]:
    """対象と足した関数の、複雑度と行数それぞれの最大。対象が消えていれば足した関数だけで決め、どれも無ければ None。"""
    found = [*([target] if target is not None else []), *added]
    return {key: max(values[key] for values in found) for key in MEASURES} if found else None


def effect_totals(items: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """採った項目の前後の合計と、前後とも測れた項目の数（`measured`）。

    複雑度と行数は、片方だけを測れた項目を足すと前後を比べられなくなるため、前後とも測れた項目だけを足す。
    """
    effects = [i["effect"] for i in items if i["status"] == Status.ADOPTED.value and "effect" in i]
    measured = [e for e in effects if e.get("before") is not None and e.get("after") is not None]
    lines = [e[FILES_LINES] for e in effects if FILES_LINES in e]

    def total(side: str) -> dict[str, int]:
        return {**{key: sum(e[side][key] for e in measured) for key in MEASURES}, FILES_LINES: sum(row[side] for row in lines)}

    return {MEASURED: len(measured), "before": total("before"), "after": total("after")}
