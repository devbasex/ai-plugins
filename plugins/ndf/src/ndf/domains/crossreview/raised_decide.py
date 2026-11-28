"""相手役の報告の読み取りと、指摘の保護の種類・判定役の確認で下げた扱いの規則（`journal.py` から分けた。純粋な関数で、
渡された指摘の行を書き換える）。
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Optional

from ndf.core.converge import oscillation
from ndf.domains.crossreview import criteria_decide, leftover_decide, store
from ndf.domains.crossreview.report_decide import UNPINNED

# 指摘に一度でも示された保護の種類の欄（`criteria_decide.protect_kinds`。足した値は外さない。#4363）
PROTECT = criteria_decide.PROTECT
# 判定役の確認の結果の欄（有効な回答のあった指摘だけが持つ。直した指摘が戻れば外す。#4363）
CHECK = criteria_decide.CHECK
# `CHECK` の中の欄。下げた指摘が出し直しで下げた扱いを抜けた（#4363）
UNLOWERED = "unlowered"


def nonblank_text(value: object) -> Optional[str]:
    """空でない文字列ならそのまま、ほかは None（理由・セクションの無い指摘）。"""
    return value if isinstance(value, str) and value.strip() else None


def located(item: Mapping[str, Any]) -> dict[str, Any]:
    """相手役が返した重要度と位置（`severity`・`path`・`line`。#3941）のうち、形の合うものだけ。"""
    out: dict[str, Any] = {}
    severity = criteria_decide.severity_of(item.get("severity"))
    if severity is not None:
        out["severity"] = severity
    path = nonblank_text(item.get("path"))
    if path is not None:
        out["path"] = leftover_decide.plain_path(path)
        line = item.get("line")
        if type(line) is int and line > 0:
            out["line"] = line
    return out


def raised_of(item: dict[str, Any], named: Optional[str] = None) -> dict[str, Any]:
    """相手役の 1 件（反する MVV の項目は `named`）から、行に足す位置・下げた後の重要度（`severity`）・元の重要度
    （`raised_severity`。尺度に無い・無いときは null）・起きることの 1 文（`impact`）・保護の種類（`protect`）。後の 2 つは
    あるときだけ持つ。#4014・#4363"""
    raised = criteria_decide.severity_of(item.get("severity"))
    out = {k: v for k, v in located(item).items() if k != "severity"}
    effective = criteria_decide.effective_severity(raised, item.get("impact"), redline=criteria_decide.redline(named))
    out |= {"severity": effective, criteria_decide.RAISED_SEVERITY: raised}
    impact = nonblank_text(item.get("impact"))
    if impact is not None:
        out["impact"] = impact.strip()
    kinds = criteria_decide.protect_of(item.get(PROTECT))
    if kinds:
        out[PROTECT] = list(kinds)
    return out


def place_of(item: Mapping[str, Any]) -> dict[str, Any]:
    """相手役の 1 件の位置（`path`・`line`）。"""
    return {k: v for k, v in located(item).items() if k != "severity"}


def named_any(item: dict[str, Any]) -> bool:
    """相手役が `mvv` に何か書いたか（キーが無い・null・空白だけなら偽）。"""
    value = item.get("mvv")
    return value is not None and bool(str(value).strip())


def is_lowered(row: Mapping[str, Any]) -> bool:
    """判定役の確認で下げた指摘か。"""
    check = row.get(CHECK)
    return isinstance(check, Mapping) and bool(check.get(criteria_decide.LOWERED))


def add_protect(row: dict[str, Any], kinds: object) -> None:
    """指摘に保護の種類を足す（足すものが無ければ何もしない。足した値は外さない）。"""
    added = criteria_decide.protect_of(kinds)
    if added:
        row[PROTECT] = list(criteria_decide.protect_of([*store.list_of(row, PROTECT), *added]))


def inherit_protect(row: dict[str, Any], kinds: object) -> bool:
    """前の実行が残した保護の種類を指摘に合わせ、変わったら真。この保存先で確認により下げていた指摘は、下げた扱いを解除して
    元の重要度へ戻す（保護の対象は確認を理由に下げない。#4363）。"""
    before = dict(row)
    add_protect(row, kinds)
    if PROTECT in row and is_lowered(row):
        row[CHECK] = row[CHECK] | {criteria_decide.LOWERED: False, UNLOWERED: True}
        restore_lowered(row)
    return before != row


def other_content(row: Mapping[str, Any], item: Mapping[str, Any], named: Optional[str], *, line: bool = False) -> bool:
    """出し直し `item`（反する MVV の項目は `named`）が重い報告で、内容（本文・起きることの 1 文・パス・見出し。`line` が真なら
    行の番号も）が行 `row` と違うか。行の番号は修正でずれるので、下げた指摘の出し直しでは比べない。#4363"""
    new = raised_of(dict(item), named)
    if not criteria_decide.blocking(new["severity"]):
        return False
    told = {**new, "text": str(item["text"]).strip(), "section": nonblank_text(item.get("section"))}
    return any(told.get(k) != row.get(k) for k in ("text", "impact", "path", "section", *(("line",) if line else ())))


def askable(row: dict[str, Any], reports: Sequence[Mapping[str, Any]], items: Sequence[str], back: bool) -> bool:
    """新しく出たか戻った行 `row` を判定役へ渡す候補にするか。`reports` はこのラウンドのその指摘の出し直し、`back` は戻った行。

    戻った行は 1 文を今回のものに置き換える。今回の 1 文が無ければ前の 1 文と重さを持ち続けるが、渡さない（前の経路の
    1 文で下げないため）。保護の種類を挙げた報告があるか、行と内容の違う重い報告がある指摘も、1 つの否定でほかの報告まで
    下げないように渡さない。必ず人の承認が要る操作の行は `verify_decide.select` が除く。#4363"""
    if back:
        told = next((t for i in reports if (t := nonblank_text(i.get("impact")))), None)
        if told is None:
            return False
        row["impact"] = told.strip()
    return not any(
        criteria_decide.protect_of(i.get(PROTECT)) or other_content(row, i, criteria_decide.mvv_item(i.get("mvv"), items), line=True)
        for i in reports
    )


def unlower(by_key: Mapping[Any, dict[str, Any]], raised: Sequence[Mapping[str, Any]], items: Sequence[str]) -> None:
    """判定役の確認で下げた指摘のうち、このラウンドの出し直し `raised` のどれかが保護の種類か、MVV の項目か必ず人の承認が
    要る操作を挙げたもの、または内容の違う重い報告（`other_content`）のものは、下げた扱いを解除する。内容の違う重い報告が
    あれば、重要度を元の重要度（最低 major）へ戻す。本文と位置は行のまま変えない。

    重要度を重ねる前に解除するので、同じラウンドのほかの出し直しの重要度は、処理の順によらず重ねられる。分類は
    `journal._classify`、保護の対象を元の重要度へ戻すのは `restore_lowered` が行う。#4363"""
    lowered = {key for key, row in by_key.items() if is_lowered(row)}
    for item in raised:
        text = item.get("text")
        key = oscillation.finding_key(text.strip()) if isinstance(text, str) and text.strip() else None
        if key not in lowered:
            continue
        row = by_key[key]
        named = criteria_decide.mvv_item(item.get("mvv"), items)
        differs = other_content(row, item, named)
        if differs or named is not None or criteria_decide.protect_of(item.get(PROTECT)):
            row[CHECK] |= {criteria_decide.LOWERED: False, UNLOWERED: True}
        if differs:
            row["severity"] = criteria_decide.at_least_blocking(criteria_decide.severity_of(row.get(criteria_decide.RAISED_SEVERITY)))


def restore_lowered(row: dict[str, Any]) -> None:
    """下げた扱いを抜けた指摘が保護の種類を持てば、元の重要度（最低 major）まで上げる（今の重さのほうが重ければそのまま）。

    出し直しのたびに当て直すので、戻した後に元の重要度が上がっても、MVV の項目だけの出し直しが先に下げた扱いを抜けても、
    出し直しの順で重さが変わらない。固定する前の重さも上げ、MVV が変わって固定を外しても下げた値にしない。#4363"""
    check = row.get(CHECK)
    if PROTECT not in row or not isinstance(check, Mapping) or not check.get(UNLOWERED):
        return
    restored = criteria_decide.at_least_blocking(criteria_decide.severity_of(row.get(criteria_decide.RAISED_SEVERITY)))
    for key in ("severity", UNPINNED):
        if key in row:
            row[key] = criteria_decide.heavier(criteria_decide.severity_of(row[key]), restored)
