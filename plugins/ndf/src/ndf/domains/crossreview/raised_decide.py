"""相手役の報告の読み取りと、指摘の保護の種類・判定役の確認で下げた扱いの規則（`journal.py` から分けた。純粋な関数で、
渡された指摘の行を書き換える）。重さは `severity_decide` の表が決め、相手役が書いた `severity` は読まない（#5271）。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf.core.converge import oscillation
from ndf.domains.crossreview import criteria_decide, finish_decide, severity_decide, store

# 指摘に一度でも示された保護の種類の欄（`criteria_decide.protect_kinds`。足した値は外さない。#4363）
PROTECT = criteria_decide.PROTECT
# 判定役の確認の結果の欄（有効な回答のあった指摘だけが持つ。直した指摘が戻れば外す。#4363）
CHECK = criteria_decide.CHECK


def body_key(text: object) -> Optional[str]:
    """指摘の本文から、前後の空白を除いてキーを作る。文字列でないか空白だけなら None。"""
    body = criteria_decide.nonblank_text(text)
    return None if body is None else oscillation.finding_key(body.strip())


def located(item: Mapping[str, Any]) -> dict[str, Any]:
    """相手役が返した重要度と位置（`severity`・`path`・`line`。#3941）のうち、形の合うものだけ。"""
    out: dict[str, Any] = {}
    severity = criteria_decide.severity_of(item.get("severity"))
    if severity is not None:
        out["severity"] = severity
    path = criteria_decide.nonblank_text(item.get("path"))
    if path is not None:
        out["path"] = criteria_decide.plain_path(path)
        line = item.get("line")
        if type(line) is int and line > 0:
            out["line"] = line
    return out


def raised_of(item: Mapping[str, Any], ctx: severity_decide.Context) -> dict[str, Any]:
    """相手役の 1 件から、行に足す位置・3 つの軸・対象の種類・表の行・表で決めた重さ（`decided_severity`・`severity`）・起きること
    の 1 文（`impact`）・保護の種類（`protect`）・被害の原因と道筋・再現・設計書の誤りの種類・指摘の種類（`tracks`）・論点
    （`topic`）。ある欄だけを持ち、行 2 なら `closed: true` を持つ。相手役が書いた `severity` は読まない（I1。#5271）"""
    axes = severity_decide.axes_of(ctx, item)
    decided = severity_decide.decide(ctx.table, axes)
    out: dict[str, Any] = place_of(item) | {"target": axes.target, "rule": decided.rule}
    out |= {k: v for k, v in (("effect", axes.effect), ("where", axes.where), ("defenses", axes.defenses)) if v is not None}
    out |= {
        criteria_decide.DECIDED: decided.severity,
        "severity": decided.severity,
        "topic": severity_decide.topic_of(ctx.table, item.get("topic")),
    }
    out |= {
        k: v
        for k, v in (("attacker", axes.attacker), ("route", axes.route), ("repro", axes.repro), ("design_fault", axes.design_fault))
        if v
    }
    impact = criteria_decide.nonblank_text(item.get("impact"))
    if impact is not None:
        out["impact"] = impact.strip()
    if axes.protect:
        out[PROTECT] = list(axes.protect)
    if tracks := criteria_decide.tracks_of(item.get("tracks")):
        out["tracks"] = list(tracks)
    if axes.filled:
        out["filled"] = list(axes.filled)
    if decided.closed:
        out["closed"] = True
    return out


def place_of(item: Mapping[str, Any]) -> dict[str, Any]:
    """相手役の 1 件の位置（`path`・`line`）。"""
    return {k: v for k, v in located(item).items() if k != "severity"}


def named_any(item: dict[str, Any]) -> bool:
    """相手役が `mvv` に何か書いたか（キーが無い・null・空白だけなら偽）。"""
    value = item.get("mvv")
    return value is not None and bool(str(value).strip())


def add_protect(row: dict[str, Any], kinds: object) -> None:
    """指摘に保護の種類を足す（足すものが無ければ何もしない。足した値は外さない）。"""
    added = criteria_decide.protect_of(kinds)
    if added:
        row[PROTECT] = list(criteria_decide.protect_of([*store.list_of(row, PROTECT), *added]))


def inherit_protect(row: dict[str, Any], kinds: object) -> bool:
    """前の実行が残した保護の種類を指摘に足し、変わったら真。表を引き直さず、重さと表の行を変えない（#5271）。"""
    before = dict(row)
    add_protect(row, kinds)
    return before != row


def take_axes(known: dict[str, Any], new: Mapping[str, Any]) -> None:
    """行 `known` の軸の値・対象・表の行・表で決めた重さを、報告 `new` のものに置き換える。"""
    keys = (*severity_decide.ROW_KEYS, "filled")
    for key in keys:
        known.pop(key, None)
    known |= {key: new[key] for key in keys if key in new}


def raise_severity(known: dict[str, Any], new: Mapping[str, Any]) -> None:
    """出し直された指摘 `new` で、既にある行 `known` の重さを重い方へ更新する。表で決めた重さ（`decided_severity`）が重くなれば、軸の値・
    対象・表の行も出し直しのものに置き換える（軸の値と重さが別の報告から来ないように）。下げた指摘の `severity` は変えない。"""
    before = criteria_decide.severity_of(known.get(criteria_decide.DECIDED) or known.get("severity"))
    if (
        new.get(criteria_decide.DECIDED) != before
        and criteria_decide.heavier(before, new[criteria_decide.DECIDED]) == new[criteria_decide.DECIDED]
    ):
        take_axes(known, new)
    if not criteria_decide.is_lowered(known):
        severity = criteria_decide.heavier(criteria_decide.severity_of(known.get("severity")), new["severity"])
        if severity is not None:
            known["severity"] = severity


def other_content(row: Mapping[str, Any], item: Mapping[str, Any], ctx: severity_decide.Context, *, line: bool = False) -> bool:
    """出し直し `item` が止める重さで、内容（本文・起きることの 1 文・パス・見出し。`line` が真なら行の番号も）か、経路の証拠
    （`other_path`）が行 `row` と違うか。行の番号は修正でずれるので、下げた指摘の出し直しでは比べない。#4363"""
    new = raised_of(item, ctx)
    if not criteria_decide.blocking(new["severity"]):
        return False
    told = {**new, "text": str(item["text"]).strip(), "section": criteria_decide.nonblank_text(item.get("section"))}
    keys = ("text", "impact", "path", "section", *(("line",) if line else ()))
    return any(told.get(k) != row.get(k) for k in keys) or other_path(row, told)


def other_path(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    """2 つの報告（か行）が別の経路を示すか。前の経路への否定を別の経路の報告に残さないために比べる（PR 5690 の r1-2）。
    両方が被害に至る道筋（`route`）を書いていれば道筋を比べ、そうでなく両方が再現の手順（`repro`）を書いていれば再現の手順を比べる
    （片方だけが道筋を補っても、再現の手順が示すエントリポイントと条件が経路を見分ける材料になる。r3-7・r5-7）。片方だけが書いた欄は比べない
    （片方が補っただけでは違うとせず、保護の種類と一緒に足した道筋でも下げた扱いを解かない。#5271 の決定 5・r2-5）。道筋の言い換えと
    別の条件は機械では見分けられないので、両方が書いて違えば別の経路とし、取りこぼさない側に倒す（r2-4 の言い換えも別の経路になる）。
    再現の手順も道筋と同じく、書かれた文字列のまま比べる。引数や環境変数の値の中の空白（r8-1）も、文で書いた条件も、違えば別の再現に
    なる（r4-6・r6-1・r7-1・r7-2）。説明を足しただけの言い換えも別になるが（r4-7・r6-2・r7-3・r7-4・r8-2・r8-3）、語の意味を字面から
    推測すると条件の違いを落とし、成り立つ指摘を下げたままにする。ここで差が効くのは本文・起きることの 1 文・位置がすべて同じ報告だけで、
    言い換えがここへ届くことはまず無い。"""
    route_a, route_b = a.get("route"), b.get("route")
    if route_a and route_b:
        return route_a != route_b
    repro_a, repro_b = a.get("repro"), b.get("repro")
    return bool(repro_a and repro_b and repro_a != repro_b)


def split_paths(reports: Sequence[Mapping[str, Any]], ctx: severity_decide.Context) -> bool:
    """同じ指摘にまとまる止める重さの報告 `reports` のうち、別の経路を示す 2 件があるか（`other_path`）。行と比べるだけでは、
    先に入った報告が道筋を持たないと後の報告どうしを比べず、報告の順で結果が変わるため（PR 5690 の r3-6）。"""
    heavy = [new for item in reports if criteria_decide.blocking((new := raised_of(item, ctx))["severity"])]
    return any(other_path(a, b) for i, a in enumerate(heavy) for b in heavy[i + 1 :])


def unresolved_light_ids(rows: Mapping[str, Mapping[str, Any]]) -> set[str]:
    """収束を止めない重さの未解決の指摘の id。判定役が確かめて下げた指摘は、まだ渡していない指摘でないので除く。"""
    return {
        fid
        for fid, row in rows.items()
        if row.get("outcome") == finish_decide.UNRESOLVED
        and not criteria_decide.blocking(criteria_decide.severity_of(row.get("severity")))
        and not criteria_decide.is_lowered(row)
    }


def askable(row: dict[str, Any], reports: Sequence[Mapping[str, Any]], back: bool, ctx: severity_decide.Context) -> bool:
    """新しく出たか戻った行 `row` を判定役へ渡す候補にするか。`reports` はこのラウンドのその指摘の出し直し、`back` は戻った行。

    戻った行は 1 文を今回のものに置き換える。今回の 1 文が無ければ前の 1 文と重さを持ち続けるが、渡さない（前の経路の
    1 文で下げないため）。行と内容の違う止める報告がある指摘と、別の経路を示す報告どうしを含む指摘（`split_paths`）も、1 つの
    否定でほかの報告まで下げないように渡さない（#5271 の決定 5 で、保護の種類を挙げた報告の除外はやめた）。#4363"""
    if back:
        told = next((t for i in reports if (t := criteria_decide.nonblank_text(i.get("impact")))), None)
        if told is None:
            return False
        row["impact"] = told.strip()
    return not any(other_content(row, i, ctx, line=True) for i in reports) and not split_paths(reports, ctx)


def unlower(by_key: Mapping[Any, dict[str, Any]], raised: Sequence[Mapping[str, Any]], ctx: severity_decide.Context) -> None:
    """判定役の確認で下げた指摘のうち、このラウンドの出し直し `raised` のどれかが内容の違う止める報告（`other_content`）か、
    出し直しどうしが別の経路を示す（`split_paths`）ものは、下げた扱いを解除して、重さを `decided_severity` へ戻す。本文と位置は
    行のまま変えない。保護の種類と MVV の項目だけの出し直しでは解かない（#5271 の決定 5）。分類は `journal._classify` が行う。#4363"""
    lowered = {key for key, row in by_key.items() if criteria_decide.is_lowered(row)}
    reports: dict[str, list[Mapping[str, Any]]] = {}
    for item in raised:
        key = body_key(item.get("text"))
        if key in lowered:
            reports.setdefault(key, []).append(item)
    for key, items in reports.items():
        row = by_key[key]
        if not any(other_content(row, item, ctx) for item in items) and not split_paths(items, ctx):
            continue
        row[CHECK] = row[CHECK] | {criteria_decide.LOWERED: False}
        row["severity"] = criteria_decide.at_least_blocking(criteria_decide.severity_of(row.get(criteria_decide.DECIDED)))
