"""指摘のジャーナル（`drive.py` から分けた。#3941）。

相手役の指摘を番号を付けて重ねずに入れ、判定役の確認の結果・修正担当の結果・前の実行から引き継いだ指摘・再発を読み込み、
直さずに残す指摘（#3780 の線引き。`leftover_decide`）に `parked` を付け、終わり方の判定（`finish_decide`）へ渡す形にする。状態ファイルの `findings` の行の形を持つのは、ここと、
相手役の報告の読み取りと保護の種類・下げた扱いの規則を持つ `raised_decide` だけである。
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf.core.converge import oscillation
from ndf.domains.crossreview import criteria_decide, leftover_decide, prior_decide, store, verify_decide
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview.raised_decide import (
    add_protect as _protect,
    askable as _askable,
    body_key as _body_key,
    inherit_protect as _inherit_protect,
    located as _located,
    named_any as _named_any,
    place_of as _place,
    raised_of as _raised,
    restore_lowered as _restore_lowered,
    nonblank_text as _text,
    unlower as _unlower,
)
from ndf.domains.crossreview.report_decide import (
    BY_NDF,
    DESIGN_DECISION,
    DESIGN_MISSING,
    DESIGN_PUBLIC,
    JUDGED,
    MARKS,
    MVV,
    PINNED,
    UNCLASSIFIED,
    UNPINNED,
    cites_design,
    gap_notice,
)
from ndf.domains.records import jsonl
from ndf.domains.records.mvv_decide import (
    BY_HANDED,
    DEFER_DESIGN_GAP,
    DEFER_HUMAN,
    DEFERS,
    HOLD_UID,
    REVIEW_DEFER,
    REVIEW_DEFER_ORIGIN,
    REVIEW_FIXED_AT,
    State,
)


# --- ジャーナル -------------------------------------------------------------------------------


# 指摘の発生の値の欄。番号は別の状態ファイルでも再発でも使い回されるので、PR のスレッドは番号とこの値の両方で
# 指摘に結び付ける（#4016 の不変条件 I4）
OCCURRENCE = "occurrence"
# 行の `path`・`line` が `round` と違うラウンドの head の位置であるとき、そのラウンド
PLACED_ROUND = "placed_round"


# 指摘に一度でも示された保護の種類の欄（`criteria_decide.protect_kinds`。足した値は外さない。#4363）
PROTECT = criteria_decide.PROTECT
# 判定役の確認の結果の欄（有効な回答のあった指摘だけが持つ。直した指摘が戻れば外す。#4363）
CHECK = criteria_decide.CHECK
# 直さずに残す指摘の欄（#3780）
PARKED = leftover_decide.PARKED
# 指摘がプロジェクト MVV に反するときの欄のうち、手元の状態ファイルだけに持つもの（#4076。記録のコメントにも載せる欄は
# `report_decide.MARKS`）。識別子は、どの MVV かを表す文字列である
# MVV が変わって外した判定の並び（追記だけ）
HISTORY = "mvv_history"
# 見送ったときの MVV の識別子
SKIPPED_MVV = "skipped_mvv"
# 修正担当の結果で終わり方を変えない指摘へ修正担当が返した理由の欄
FIXER_REASON = "fixer_reason"
# 根拠の記述の誤りの指摘が、次の確かめで同じ誤りかを見分ける欄（`citation_key`）
CITATION_KEY = "citation_key"
# 指摘を挙げた相手役の席の並び（#2944 の効果指標。`by` は最初に挙げた席だけを持つ）
RAISERS = "raisers"
# 共通原則・プロジェクト MVV の「必ず人の承認が要る操作」の番号
_REDLINE = re.compile(r"[CP][1-9][0-9]*")
# 見送りの判断ごとに書き直す欄（前の見送りの値を残さない）
_DEFERRAL = (SKIPPED_MVV, REVIEW_DEFER, REVIEW_DEFER_ORIGIN, HOLD_UID, DESIGN_DECISION, DESIGN_MISSING, DESIGN_PUBLIC)
# 設計の不足の区分の指摘が出し直されて、人に問う区分へ移した注意
ESCALATED = "round {n} で出し直された設計の不足の指摘 {ids} は、保護の対象か必ず人の承認が要る操作に当たるので、人に問う見送りにした"
# 相手役の確かめ直しで直したにした指摘の理由（#4850 の決定 9）
RECHECKED = "相手役が今のコミットに残っていないと確かめた"


def new_occurrence() -> str:
    """指摘の新しい発生の値（`uuid4` の 16 進の先頭 12 字）。"""
    return uuid.uuid4().hex[:12]


def _journal_row(fid: str, round_no: int, text: str, by: Any, key: Optional[str] = None, section: Optional[str] = None) -> dict[str, Any]:
    """ジャーナルの 1 行（未解決で始まり、新しい発生の値を持つ）。新しい行を作る `enter`・`carry`・`apply_fix` がそろって使う。"""
    return {
        "id": fid,
        "key": key,
        "text": text,
        "section": section,
        "round": round_no,
        "outcome": fin.UNRESOLVED,
        "reason": None,
        "by": by,
        OCCURRENCE: new_occurrence(),
    }


def _handed_text(known: Sequence[str], told: Any) -> Optional[str]:
    """足すべき内容への決定 1 行が当たる本文（`known` はその id の本文の候補、`told` は結果の行の `text`）。`text` があれば候補の数に
    よらず同じ本文だけ、無ければ候補が 1 つのときだけその本文。決められなければ None（PR 5584 の r6-2・r7-2）。"""
    if isinstance(told, str):
        return told if told in known else None
    return known[0] if len(known) == 1 else None


def _unlisted_handed(row: Optional[Mapping[str, Any]], told: Any) -> bool:
    """渡した一覧に id の無い結果の行（行の `text` が `told`、その id のジャーナルの行が `row`）が、照らす本文の無い足すべき内容への
    決定か。`text` を書いた新しい id と、前に記録した足すべき内容の行と本文の合わない結果が当たる（PR 5584 の r8-3）。"""
    if row is None:
        return isinstance(told, str)
    return row.get("by") == BY_HANDED and told != row.get("text")


def _check_handed(decided: Sequence[Mapping[str, Any]], texts: Mapping[str, Sequence[str]], rows: Mapping[str, Mapping[str, Any]]) -> None:
    """決定行（`decided`。決定行の選別は呼び手の `FindingJournal.apply_fix` だけが持つ）のうち、どの本文への決定か決められない
    足すべき内容への決定があれば `store.FixResultMismatch`（何も書き換える前に呼ぶ）。渡した一覧（`texts`）に id が無くても、
    足すべき内容への決定と見分けられる行（`_unlisted_handed`）は止める。"""
    unsure = []
    for item in decided:
        fid = str(item.get("id"))
        told = item.get("text")
        if fid in texts:
            undecidable = _handed_text(texts[fid], told) is None
        else:
            undecidable = _unlisted_handed(rows.get(fid), told)
        if undecidable:
            unsure.append(fid)
    if unsure:
        raise store.FixResultMismatch(
            f"足すべき内容 {'・'.join(unsure)} への決定が、どの本文への決定か決められない。結果の行の text に、渡した足すべき内容の"
            "本文をそのまま書き、修正に使った一覧を --findings に渡してマージし直す"
        )


def with_occurrences(data: dict[str, Any]) -> bool:
    """状態ファイルの指摘のうち発生の値の無いもの（前のバージョンが書いた指摘）へ新しい値を書く。書いたら真。"""
    wrote = False
    for row in store.list_of(data, store.FINDINGS):
        if isinstance(row, dict) and not (isinstance(row.get(OCCURRENCE), str) and row[OCCURRENCE]):
            row[OCCURRENCE] = new_occurrence()
            wrote = True
    return wrote


def citation_key(error: Mapping[str, Any]) -> str:
    """根拠の記述の誤りを見分ける値。ファイルと引いた項目と誤りの種類で決め、行がずれても変えない。元の文字列のまま比べるので、
    手元の状態ファイルだけに持ち、公開のコメントへ載せない。"""
    raw = json.dumps([error["path"], error["cited"], error["kind"]], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _move(row: dict[str, Any], place: Mapping[str, Any], round_no: int) -> None:
    """指摘の行の位置（`path`・`line`）を、ラウンド `round_no` の出し直しの `place` に置き換える。`round`（指摘が出たラウンド）は
    変えず、違えば位置の基準のラウンドを `PLACED_ROUND` に残す（行番号は、そのラウンドの head のものである）。`place` に
    `path` が無ければ、位置と基準のラウンドを組のまま残す（投稿の位置を `section` と本文の行番号から読む指摘に、後の head を
    組み合わせない）。"""
    if "path" not in place:
        return
    for stale in ("path", "line", PLACED_ROUND, leftover_decide.OFF_DIFF):
        row.pop(stale, None)
    row |= place
    if round_no != row.get("round"):
        row[PLACED_ROUND] = round_no


def _post_place(places: Sequence[Mapping[str, Any]], touched: leftover_decide.Touched) -> dict[str, Any]:
    """出し直しの位置 `places` のうち、指摘の行に保存するもの。行コメントを付けられる行を指すものを先にし、その中では変えた行を
    指すものを先にする。そのような行が無くても `line` は除かない（投稿の位置から除くのは `_check_post_line` の `OFF_DIFF`）。"""
    return max(
        places,
        key=lambda p: (leftover_decide.on_commentable_line(p, touched), leftover_decide.on_touched_line(p, touched), "path" in p),
    )


def _blocking(row: dict[str, Any]) -> bool:
    """修正担当へ渡し、収束を止める指摘か。"""
    return criteria_decide.blocking(criteria_decide.severity_of(row.get("severity")))


def _made_by_ndf(row: Mapping[str, Any]) -> bool:
    """NDF が機械で確かめて作った指摘か。"""
    return row.get("by") == BY_NDF


def _same_mvv(held: Optional[str], now: Optional[str]) -> bool:
    """見送ったときの MVV（`held`）が今回（`now`）と同じか。識別子の無い見送り（識別子を書く前のバージョンの NDF が残した
    もの・どの MVV での見送りか分からないもの）は、今も MVV が無いときだけ同じとみなす。"""
    return held == now or (held is None and now is not None and now.startswith(f"{State.ABSENT}:"))


def _unpin(row: dict[str, Any]) -> None:
    """固定した重さを、固定する前へ戻す。"""
    if UNPINNED in row:
        row["severity"] = row.pop(UNPINNED)
    row.pop(PINNED, None)


def _unclassify(row: dict[str, Any]) -> None:
    """前の MVV で決めた判定を外して履歴に残す。終わり方は変えない。"""
    old = {k: row[k] for k in (JUDGED, MVV, "outcome", SKIPPED_MVV) if k in row}
    row[HISTORY] = [*store.list_of(row, HISTORY), old]
    _unpin(row)
    for key in (MVV, JUDGED):
        row.pop(key, None)


def _classify(row: dict[str, Any], item: dict[str, Any], named: str, items: Sequence[str], mvv: Optional[str]) -> None:
    """相手役が `item` で挙げた MVV の項目 `named` を指摘 `row` に残す。前に残した項目と今回の項目のうち、`items`（MVV の項目）の
    順で先のものを残す。"""
    held = {named, row.get(MVV)}
    found = [i for i in items if i in held]
    severity = criteria_decide.severity_of(row.get("severity"))
    pinned = [criteria_decide.at_least_blocking(s) for s in (severity, criteria_decide.severity_of(item.get("severity")))]
    row.setdefault(UNPINNED, severity)
    row |= {MVV: found[0], PINNED: True, JUDGED: mvv, "severity": criteria_decide.heavier(*pinned)}


def _keep_heavier(row: dict[str, Any], raised: Optional[str]) -> None:
    """同じ指摘の別の報告の重要度 `raised` を `row` に重ねる（重い方を残す。重さを固定した指摘は固定する前の重さも同じ）。"""
    severity = criteria_decide.heavier(criteria_decide.severity_of(row.get("severity")), raised)
    if severity is not None:
        row["severity"] = severity
    if UNPINNED in row:
        row[UNPINNED] = criteria_decide.heavier(criteria_decide.severity_of(row[UNPINNED]), raised)


def _skip_is_void(row: dict[str, Any], mvv: Optional[str]) -> bool:
    """出し直された見送り済みの指摘を、判定し直すか。別の MVV での見送りが当たる。"""
    return row.get("outcome") == fin.SKIPPED and not _same_mvv(row.get(SKIPPED_MVV), mvv)


def _judged_items(marks: Mapping[str, Any], items: Sequence[str]) -> list[str]:
    """前の実行が残した判定 `marks`（`report_decide.MARKS` の欄）の項目のうち、`items`（MVV の項目）にあるもの。"""
    return [i for i in (marks.get(MVV),) if criteria_decide.mvv_item(i, items)]


def _restore(row: dict[str, Any], c: prior_decide.Carried, items: Sequence[str], mvv: Optional[str]) -> bool:
    """引き継いだ指摘 `row` に、前の実行が残した MVV の判定を戻す。別の MVV での判定は外して履歴に残す。同じ MVV なのに項目が
    `items`（MVV の項目）に無ければ、判定を外して偽。"""
    if c.judged_mvv is None:
        return True
    row |= {k: v for k, v in c._asdict().items() if k in MARKS and v is not None}
    if c.judged_mvv != mvv:
        _unclassify(row)
        return True
    if row["by"] == BY_NDF:
        return True
    named = _judged_items(row, items)
    if not named:
        _unclassify(row)
        return False
    _classify(row, {}, named[0], items, mvv)
    return True


def _unknown_items(where: str, unknown: Sequence[str]) -> str:
    """挙げた項目が MVV に無い指摘の注意。"""
    return f"{where} {'・'.join(dict.fromkeys(unknown))} の mvv が承認済みの MVV の項目に無いので、普通の指摘として扱った"


def _mvv_warnings(round_no: int, unknown: Sequence[str], unexplained: Sequence[str]) -> list[str]:
    """MVV の項目の書き方に問題のある指摘の注意（無ければ空）。相手役が書いた文は載せず、指摘の id だけを並べる。"""
    out = []
    if unknown:
        out.append(_unknown_items(f"round {round_no} の指摘", unknown))
    if unexplained:
        names = "・".join(dict.fromkeys(unexplained))
        out.append(f"round {round_no} の MVV に反する指摘 {names} に起きること（impact）が無いが、重さを下げずに扱った")
    return out


class Checked(NamedTuple):
    """確認の結果を当てた後に、駆動が使う値。`lowered` は下げた指摘のキー、`unconfirmed` は有効な回答の無かった指摘の id。
    `record` は判定役の出力の名前で、駆動が足す（起動していなければ空）。"""

    lowered: frozenset[str] = frozenset()
    unconfirmed: frozenset[str] = frozenset()
    record: str = ""


def _raise_severity(known: dict[str, Any], new: Mapping[str, Any]) -> None:
    """出し直された指摘 `new` で、既にある行 `known` の重要度（元の重要度・今の重要度・固定する前の重要度）を重い方へ更新する。"""
    if "raised_severity" in known:
        raised = criteria_decide.severity_of(known["raised_severity"])
        known["raised_severity"] = criteria_decide.heavier_raised(raised, new["raised_severity"])
    if not criteria_decide.is_lowered(known):
        severity = criteria_decide.heavier(criteria_decide.severity_of(known.get("severity")), new["severity"])
        if severity is not None:
            known["severity"] = severity
    if UNPINNED in known:
        known[UNPINNED] = criteria_decide.heavier(criteria_decide.severity_of(known[UNPINNED]), new["severity"])


def _serious(row: Mapping[str, Any]) -> bool:
    """重大な指摘（critical か major）か。重要度の分からない指摘は数えない。"""
    severity = criteria_decide.severity_of(row.get("severity"))
    return severity is not None and criteria_decide.blocking(severity)


def undecided_serious(rows: Sequence[Mapping[str, Any]]) -> bool:
    """相手役が挙げた重大な指摘に、直すか見送るかを決めていないものがあるか。"""
    return any(_serious(r) and store.list_of(r, RAISERS) and r["outcome"] not in fin.DECIDED for r in rows)


def experiment_values(
    rows: Sequence[Mapping[str, Any]], first: Optional[Collection[str]], seats: Sequence[str]
) -> tuple[Optional[int], dict[str, Optional[float]]]:
    """効果指標の元の数（#2944）: 1 ラウンド目の採用された重大な指摘の数と、シートごとの挙げた割合。`first` は 1 ラウンド目の時点で
    重大だった指摘の id で、採否だけを `rows` の今の状態から引く（後のラウンドで重要度が上がった指摘は数に入れない）。

    採用は修正担当が直した指摘で、相手役が挙げたもの（`raisers`）だけを数える。数は、`first` が無いか、1 ラウンド目の重大な指摘に
    決めていないものがあれば None。割合は、シートが 2 つ以上で採用が 1 件以上のときだけ値を持つ。
    """
    major = [r for r in rows if _serious(r) and store.list_of(r, RAISERS)]
    mine = [r for r in rows if first is not None and r["id"] in first and store.list_of(r, RAISERS)]
    unknown = first is None or any(r["outcome"] not in fin.DECIDED for r in mine)
    count = None if unknown else sum(r["outcome"] == fin.FIXED for r in mine)
    adopted = [store.list_of(r, RAISERS) for r in major if r["outcome"] == fin.FIXED]
    valued = len(seats) > 1 and bool(adopted)
    return count, {s: sum(s in by for by in adopted) / len(adopted) if valued else None for s in seats}


def _design_exception(row: Mapping[str, Any]) -> Optional[str]:
    """設計の不足でも人に問う指摘なら、当たる理由（保護の種類の欄の名前か、必ず人の承認が要る操作の番号）。当たらなければ None。
    AI の判断だけで閉じると、権限や利用者のデータを危うくする経路が人に見えないまま配られうる（#5304 の決定 6）。"""
    if row.get(PROTECT):
        return PROTECT
    item = row.get(MVV)
    return item if isinstance(item, str) and _REDLINE.fullmatch(item) else None


def _ask_human(row: dict[str, Any]) -> None:
    """設計の不足の行を、出所を残して人に問う見送りの保留にする。"""
    row |= {REVIEW_DEFER: DEFER_HUMAN, REVIEW_DEFER_ORIGIN: DEFER_DESIGN_GAP, HOLD_UID: uuid.uuid4().hex}


def _escalate(row: dict[str, Any]) -> bool:
    """設計の不足として見送った後に、人に問う指摘だと分かった行を保留にする。移したら真。"""
    if row.get(REVIEW_DEFER) != DEFER_DESIGN_GAP or _design_exception(row) is None:
        return False
    _ask_human(row)
    return True


def _escalated(round_no: int, rows: Iterable[dict[str, Any]]) -> list[str]:
    """出し直された指摘 `rows` のうち、人に問う指摘だと分かった設計の不足を保留にし、その注意を返す（無ければ空）。"""
    moved = [str(row["id"]) for row in rows if _escalate(row)]
    return [ESCALATED.format(n=round_no, ids="・".join(moved))] if moved else []


def _merged_parking(row: Mapping[str, Any], found: Collection[str]) -> Optional[str]:
    """出し直しの位置の帰属 `found` から、指摘を直さずに残す理由を返す（残さなければ None。#4850 の決定 8）。"""
    if leftover_decide.FROM_PR in found:
        return None
    if leftover_decide.FROM_UNKNOWN not in found:
        return leftover_decide.PARKED_BASE
    protected = leftover_decide.finding_kinds(row) & set(criteria_decide.protect_kinds())
    return None if protected else leftover_decide.PARKED_UNKNOWN


class FindingJournal:
    """指摘のジャーナル（id から行の辞書。状態ファイルの findings に並べる形のまま持つ）と、その規則。

    指摘はキーで重ねず、見送り済みの指摘は出し直されても扱わず、直した指摘が戻れば未解決へ戻す。MVV が変わった後に出し直された
    指摘は、見送り済みでも今の MVV で判定し直す。
    """

    def __init__(self, rows: Sequence[Any] = ()):
        self.rows: dict[str, dict[str, Any]] = {str(f["id"]): f for f in rows if isinstance(f, dict) and "id" in f}
        # 直した・見送ったのに出し直されて未解決へ戻した指摘の id（呼び手が古いスレッドの記録を切り離す。PR 3944 の r6-6）
        self.revived: list[str] = []
        # 最後の `enter` で新しく出たか戻った指摘のうち、判定役へ渡す候補の id（`_askable`。#4363）
        self.fresh: list[str] = []
        # 最後の `enter` で出た指摘の id、そのうち直した後に戻った指摘の id（`sort` が使う。#3780）
        self.raised_ids: list[str] = []
        self.returned: list[str] = []
        # 前の実行が直さずに残して起票した指摘の、本文（`leftover_decide.normalized`）と Issue の URL の組（`carry` が読み、
        # `sort` が残すときに、確かめる前の URL として行に書く。伏せ字で同じ本文になった指摘の URL も落とさない。#3780）
        self.filed: list[tuple[str, str]] = []
        # 最後の `enter` が `parked` を外して位置を置き換えた指摘と、その位置の候補（`sort` が投稿できる位置かを確かめる）
        self._moved: dict[str, list[dict[str, Any]]] = {}
        # 最後の `enter` で新しく出たか戻った指摘の id（`fresh` と違い、判定役へ渡さないものも含む）と、指摘ごとの出し直し、
        # そのラウンド
        self._arrived: frozenset[str] = frozenset()
        self._reports: dict[str, list[Mapping[str, Any]]] = {}
        self._round = 0
        # 最後の `enter` で相手役が挙げ、その回に受け付けた重要度が重大だった指摘の id（#2944 の効果指標）
        self.entered_serious: list[str] = []
        # 最後の `enter` か `carry` で、指摘の MVV の項目について結果に残す注意
        self.warnings: list[str] = []
        # 最後の `carry` で、前の実行が残した MVV の判定を重ねて変わった、既にある指摘の id
        self.merged: list[str] = []
        # 最後の `apply_fix` で、修正担当の `design_gap` を認めずに別の扱いへ置き換えた指摘の id（呼び手が過程と注意に出す）
        self.replaced: list[str] = []

    def _next_id(self, round_no: int, by_ndf: bool = False) -> str:
        """ラウンド `round_no` で新しく出た指摘の id（`r<ラウンド>-<そのラウンドの通し番号>`。NDF が確かめて作った指摘は番号の前に
        `n` を付け、相手役の指摘と分けて数える）。"""
        mine = [f for f in self.rows.values() if f.get("round") == round_no and (f.get("by") == BY_NDF) == by_ndf]
        return f"r{round_no}-{'n' if by_ndf else ''}{len(mine) + 1}"

    def enter(
        self, round_no: int, raised: Sequence[dict[str, Any]], items: Sequence[str] = (), mvv: Optional[str] = None
    ) -> frozenset[str]:
        """指摘をジャーナルへ入れ、このラウンドで出た収束の妨げになるキーを返す（振動の判定に使う）。`items` は承認済みの
        MVV の項目、`mvv` はその識別子。見送り済みは扱わず（MVV が変わっていれば判定し直す）、
        直した指摘が戻れば未解決へ戻す。同じ指摘がより重い重要度で出し直されたら（同じラウンドの中でも）重い方を残す。
        収束の妨げになるかは、ラウンドのすべての指摘を重ねた後の重さで決める。判定役へ渡す候補 `fresh` は、新しく出たか
        戻った指摘のうち `_askable` が通すものである（#4363）。"""
        by_key = {f.get("key"): f for f in self.rows.values()}
        touched: dict[str, dict[str, Any]] = {}
        unknown: list[str] = []
        unexplained: list[str] = []
        fresh: list[str] = []
        same: dict[str, list[Mapping[str, Any]]] = {}
        # このラウンドで `parked` を外した指摘の id と、外した出し直し
        unparked: dict[str, Mapping[str, Any]] = {}
        before = len(self.revived)
        self.returned = []
        _unlower(by_key, raised, items)
        # このラウンドの報告だけを指摘ごとに重ねた重さ（前のラウンドの重さを持つ行とは別の値。#2944）
        this_round: dict[str, dict[str, Any]] = {}
        for item in raised:
            key = _body_key(item.get("text"))
            if key is None:
                continue
            text = item["text"].strip()
            named = criteria_decide.mvv_item(item.get("mvv"), items)
            known = by_key.get(key)
            parked = known is not None and PARKED in known
            if known is None:
                fid = self._next_id(round_no)
                row = _journal_row(fid, round_no, text, item.get("by"), key, _text(item.get("section")))
                known = self.rows[fid] = row | _raised(item) | {UNCLASSIFIED: True}
                by_key[key] = known
                fresh.append(fid)
            else:
                revived = len(self.revived)
                self._raised_again(known, item, round_no, mvv)
                fresh += self.revived[revived:]
            self._classify_by_mvv(known, item, named, items, mvv, (unknown, unexplained))
            if parked and PARKED not in known:
                unparked[str(known["id"])] = item
            if isinstance(item.get("by"), str):
                known[RAISERS] = list(dict.fromkeys([*store.list_of(known, RAISERS), item["by"]]))
            # このラウンドの報告だけを重ねた重さ（効果指標。#2944）
            reported = _raised(item)["severity"]
            seen = this_round.setdefault(str(known["id"]), {"severity": reported})
            _keep_heavier(seen, reported)
            if named is not None and known.get("by") != BY_NDF:
                _classify(seen, item, named, items, mvv)
            touched[key] = known
            same.setdefault(str(known["id"]), []).append(item)
        self._move_unparked(unparked, same, round_no)
        back = set(self.revived[before:])
        self.fresh = [fid for fid in dict.fromkeys(fresh) if _askable(self.rows[fid], same[fid], fid in back)]
        self.raised_ids, self._arrived, self._reports = list(same), frozenset(fresh), same
        self._round = round_no
        self.warnings = [*_mvv_warnings(round_no, unknown, unexplained), *_escalated(round_no, touched.values())]
        self.entered_serious = [fid for fid, seen in this_round.items() if _serious(seen)]
        return frozenset(key for key, row in touched.items() if _blocking(row))

    def _classify_by_mvv(
        self,
        known: dict[str, Any],
        item: Mapping[str, Any],
        named: Optional[str],
        items: Sequence[str],
        mvv: Optional[str],
        notes: tuple[list[str], list[str]],
    ) -> None:
        """出された指摘を MVV の項目で分類し、注意の対象の id を `notes` の 2 つの並び（前は承認済みでない項目を示した指摘、
        後ろは影響の説明が無い指摘）へ足す。"""
        unknown, unexplained = notes
        if named is not None and known.get("by") != BY_NDF:
            _classify(known, item, named, items, mvv)
            if _text(item.get("impact")) is None:
                unexplained.append(str(known["id"]))
        elif named is None and items and _named_any(item):
            unknown.append(str(known["id"]))

    def _move_unparked(
        self, unparked: Mapping[str, Mapping[str, Any]], same: Mapping[str, Sequence[Mapping[str, Any]]], round_no: int
    ) -> None:
        """`parked` を外した指摘の位置を出し直しのものに置き換え、置いた位置の候補を `_moved` に残す。"""
        self._moved = {}
        for fid, item in unparked.items():
            # 残していた行の位置は前の head の行番号なので、見送りを解いた出し直しのものにする。`path` か行番号が無ければ、同じ
            # ラウンドのほかの出し直しから補う（`path` があれば、同じ `path` の出し直しからだけ）
            own, *others = map(_place, (item, *same[fid]))
            places = [own, *(p for p in others if own.get("path") in (None, p.get("path")))]
            best = max(places, key=lambda p: ("line" in p, "path" in p))
            _move(self.rows[fid], best, round_no)
            if "path" in best:
                self._moved[fid] = places

    def _raised_again(self, known: dict[str, Any], item: dict[str, Any], round_no: int, mvv: Optional[str]) -> None:
        """既にある指摘が出し直されたとき。前の MVV での判定は外し、直した指摘と、判定し直す見送り（`_skip_is_void`）は
        未解決へ戻し、重要度は下げた後の値と既にある値の重い方を残す（重さを固定した指摘は、固定する前の重さも同じに残す）。
        1 文は既にある行に無いときだけ足し、元の重要度は行が既に持つときだけ重い方へ更新する（#4014 の決定 4）。保護の種類は
        行の値に今回の値を足す。判定役の確認で下げたままの指摘の重要度は変えず（下げた扱いの解除は先に `_unlower` が行う）、
        下げた扱いを抜けた指摘に保護の種類が付けば元へ戻す（`_restore_lowered`。#4363）。直さずに残していた指摘が、変えた行に
        よらず進むもの（critical・保護の対象）になれば、線引きをしないラウンドでもここで `parked` を外す（#3780）。"""
        new = _raised(item)
        if known.get(JUDGED) not in (None, mvv):
            _unclassify(known)
        if known.get("outcome") == fin.FIXED or _skip_is_void(known, mvv):
            self._revive(known, new, _text(item.get("section")), round_no)
        _protect(known, new.get(PROTECT))
        _raise_severity(known, new)
        _restore_lowered(known)
        if "impact" not in known and "impact" in new:
            known["impact"] = new["impact"]
        if known.get(PARKED) and leftover_decide.proceeds(known, leftover_decide.Touched()):
            del known[PARKED]

    def _revive(self, known: dict[str, Any], new: dict[str, Any], section: Optional[str], round_no: int) -> None:
        """直した・見送った指摘が出し直されたとき、未解決へ戻して再発したラウンドの位置とセクションへ置き換える。発生の値も新しくし、
        resolve 済みの古いスレッドへ結び付けない（#4016）。"""
        if known.get("outcome") == fin.FIXED:
            self.returned.append(str(known["id"]))
        known |= {"outcome": fin.UNRESOLVED, "reason": None, "round": round_no, OCCURRENCE: new_occurrence()}
        self.revived.append(str(known["id"]))
        # 位置は再発したラウンドの差分のものにする（行が動いた後の新しいスレッドを古い行に付けない。PR 3944 の r7-3）
        # セクションも今回の値で置き換え、省かれていれば消す（古いセクションから場所を復元しない。PR 3944 の r8-5）
        for stale in (
            "path",
            "line",
            PLACED_ROUND,
            leftover_decide.OFF_DIFF,
            *_DEFERRAL,
            CHECK,
            PARKED,
            leftover_decide.PARKED_MERGED,
            fin.ORIGIN,
        ):
            known.pop(stale, None)
        known |= {k: v for k, v in new.items() if k in ("path", "line")}
        known["section"] = section
        # 戻った指摘は修正担当が分類し直す（機械の確かめの指摘は分類されない）
        if not _made_by_ndf(known):
            known[UNCLASSIFIED] = True

    @property
    def arrived(self) -> frozenset[str]:
        """最後の `enter` で新しく出たか戻った指摘の id。"""
        return self._arrived

    def mark_origins(self, origins: Mapping[str, str]) -> None:
        """新しい指摘の行に出所（`finish_decide.ORIGIN_KINDS`）を書く（#4850 の決定 10）。"""
        for fid, kind in origins.items():
            self.rows[fid][fin.ORIGIN] = kind

    def apply_checks(self, asked: Sequence[str], verdicts: Mapping[str, verify_decide.Verdict]) -> Checked:
        """判定役へ渡した指摘 `asked` に回答 `verdicts` を当てる。有効な回答は行の `check` に残し、下げてよい指摘
        （`verify_decide.lowers`）は minor にする。判断できない回答と回答の無い指摘の重要度は変えない。回答の種類のうち
        保護の種類は、行に足す（#4363）。"""
        lowered: set[str] = set()
        unconfirmed: set[str] = set()
        for fid in asked:
            row, verdict = self.rows[fid], verdicts.get(fid)
            if verdict is not None:
                _protect(row, verdict.tracks)
            if verdict is None or verdict.holds is None:
                unconfirmed.add(fid)
                continue
            lower = verify_decide.lowers(row, verdict)
            answered = {k: v for k, v in verdict._asdict().items() if k not in ("id", "unknown", "invalid")}
            row[CHECK] = answered | {"tracks": list(verdict.tracks), criteria_decide.LOWERED: lower}
            if lower:
                # 引き継いだ指摘は元の重要度を持たないので、下げる前の重要度を残す
                row.setdefault("raised_severity", criteria_decide.severity_of(row.get("severity")))
                row["severity"] = criteria_decide.heaviest_light()
                lowered.add(row["key"])
        return Checked(frozenset(lowered), frozenset(unconfirmed))

    def sort(self, touched: leftover_decide.Touched, unconfirmed: Collection[str] = ()) -> frozenset[str]:
        """直前の `enter` で出た指摘のうち、新しく出たか戻った指摘と、直さずに残していた指摘に線引き
        （`leftover_decide.proceeds`）を当て、残した指摘のキーを返す。前から修正へ進むと決まっている指摘は分け直さない。
        `enter` が `parked` を外して置き換えた位置は、行コメントを付けられない行のときだけ選び直す。
        `unconfirmed` は判定役へ渡して有効な回答の無かった指摘の id。

        位置は今回の出し直しのものを 1 件ずつ当てる（残していた指摘の行の位置は、前の head の行番号である）。どれか 1 件が
        進めば進める。指摘の行の位置は、進んだ出し直しから保存する位置（`_post_place`）を選んで置き換える（どれにも
        `path` が無ければ元の位置を残す。`_move`。#3780）。最後に、投稿に使う位置を `_check_post_line` で確かめる。"""
        for fid, places in self._moved.items():
            row = self.rows[fid]
            if "line" in row and not leftover_decide.on_commentable_line(row, touched):
                _move(row, _post_place(places, touched), self._round)
        parked: set[str] = set()
        filed = dict(self.filed)
        for fid in self.raised_ids:
            row = self.rows[fid]
            if not self._sorts(fid):
                continue
            passed = self.passed(fid, touched, unconfirmed=fid in unconfirmed)
            if not passed:
                self._park(fid, row, filed)
                parked.add(row["key"])
            else:
                row.pop(PARKED, None)
                _move(row, _post_place(passed, touched), self._round)
        for fid in self.raised_ids:
            self._check_post_line(self.rows[fid], touched)
        return frozenset(parked)

    def _park(self, fid: str, row: dict[str, Any], filed: Mapping[str, str]) -> None:
        """指摘 `fid` の行を直さずに残す形にする。`filed` は正規化した本文から起票済みの Issue の URL を引く表。"""
        row[PARKED] = True
        row.pop(leftover_decide.PARKED_MERGED, None)
        row[leftover_decide.PARKED_ON_LINE] = any("line" in _place(r) for r in self._reports[fid])
        url = filed.get(leftover_decide.normalized(row["text"]))
        if url and not row.get(leftover_decide.Filed.URL):
            # Issue が消されていることがあるので、起票の公開で確かめてから `issue` にする
            row[leftover_decide.Filed.PRIOR] = url

    def passed(self, fid: str, touched: leftover_decide.Touched, *, unconfirmed: bool = False) -> list[dict[str, Any]]:
        """直前の `enter` で出た指摘 `fid` の出し直しの位置のうち、修正へ進むもの（空なら直さずに残す）。"""
        base = {k: v for k, v in self.rows[fid].items() if k not in ("path", "line")}
        returned = fid in self.returned
        return [
            p
            for p in map(_place, self._reports[fid])
            if leftover_decide.proceeds(base | p, touched, returned=returned, unconfirmed=unconfirmed)
        ]

    def park_merged(self, fids: Sequence[str], where: Callable[[Mapping[str, Any]], str]) -> list[str]:
        """直前の `enter` で出た指摘 `fids` のうち、出し直しのどの位置も PR の変更を指さない未解決の指摘に `parked` を付け、
        その id を返す（#4850 の決定 8）。`where` は指摘の位置の帰属（`leftover_decide` の FROM_*）。帰属を判定できない指摘のうち
        保護の種類を持つもの（`criteria_decide.protect_kinds`）は残さない（残すと次の工程への進行を止められない）。"""
        parked: list[str] = []
        for fid in fids:
            row = self.rows[fid]
            if row.get("outcome") != fin.UNRESOLVED:
                continue
            # 行がマージ先の変更を差し引いた差分に載らない記録（`OFF_DIFF`）があっても、帰属は指した行で確かめる
            base = {k: v for k, v in row.items() if k not in ("path", "line", leftover_decide.OFF_DIFF)}
            found = {where(base | _place(r)) for r in self._reports[fid]}
            reason = _merged_parking(row, found)
            if reason is None:
                if leftover_decide.FROM_PR in found:
                    row.pop(leftover_decide.PARKED_MERGED, None)
                continue
            row[PARKED] = True
            row[leftover_decide.PARKED_MERGED] = reason
            parked.append(fid)
        return parked

    def unpark(self, touched: leftover_decide.Touched) -> None:
        """線引きをしないラウンドで、直前の `enter` で出し直された指摘の `parked` を外し、位置を出し直しのものにする
        （前の線引きの結果で、重い指摘を修正から外したままにしない。#3780）。置き換えた位置（`enter` が置き換えたものを含む）は
        `touched.commentable` で確かめ、PR の差分に載ると分からない行には `OFF_DIFF` を付ける。"""
        moved = set(self._moved)
        back = {fid: self._reports[fid][0] for fid in self.raised_ids if self.rows[fid].pop(PARKED, None)}
        self._move_unparked(back, self._reports, self._round)
        for fid in moved | set(self._moved):
            self._check_post_line(self.rows[fid], touched)

    def sortable(self) -> bool:
        """直前の `enter` の指摘に、`sort` が変えた行を使うもの（線引きするか、投稿の位置を確かめる）があるか。minor・nit は
        線引きで扱いが変わらず、スレッドにもしないので数えない（差分を読む git を起動しない）。"""
        heavy = (fid for fid in self.raised_ids if criteria_decide.blocking(criteria_decide.severity_of(self.rows[fid].get("severity"))))
        return bool(self._moved) or any(self._sorts(fid) or self._placed_now(self.rows[fid]) for fid in heavy)

    def _sorts(self, fid: str) -> bool:
        """指摘 `fid` に線引きを当てるか（未解決で、新しく出たか戻ったか、直さずに残していた）。"""
        row = self.rows[fid]
        return row.get("outcome") == fin.UNRESOLVED and bool(fid in self._arrived or row.get(PARKED))

    def _placed_now(self, row: Mapping[str, Any]) -> bool:
        """指摘の位置の基準が、直前の `enter` のラウンドか。"""
        return (row.get(PLACED_ROUND) or row.get("round")) == self._round

    def _check_post_line(self, row: dict[str, Any], touched: leftover_decide.Touched) -> None:
        """投稿に使う行（`leftover_decide.location`。`path` が無ければ `section` と本文の先頭から読む）が、基準のコミットの PR の
        差分に載らなければ、`OFF_DIFF` を付ける。`touched` で確かめられるのは位置の基準がこのラウンドの行だけなので、ほかの行は
        前に付けた記録を保つ。記録は、線引きをしないラウンドで投稿するときにも効く。"""
        if not self._placed_now(row):
            return
        row.pop(leftover_decide.OFF_DIFF, None)
        path, line = leftover_decide.location(row)
        if line is not None and not leftover_decide.on_commentable_line({"path": path, "line": line}, touched):
            row[leftover_decide.OFF_DIFF] = True

    def ingest_citations(
        self, errors: Optional[Sequence[Mapping[str, Any]]], mvv: Optional[str], round_no: int, *, recorded: bool = True
    ) -> bool:
        """根拠の記述の確かめの結果 `errors`（`changes.citations`。None は確かめられなかった）を NDF の指摘にする。指摘が増えたか
        変わったら真。

        見つかった誤りは、修正担当の回答やスレッドの resolve によらず未解決にし、見つからなかった未解決の指摘は直したとする。
        確かめられなければ何も変えない。`recorded` は、確かめた head のラウンドの記録があるか（無ければ、未解決の指摘の位置を
        記録のあるラウンドのまま残す。PR のスレッドは、ラウンドの記録の head に付けるためである）。"""
        if errors is None:
            return False
        mine = [f for f in self.rows.values() if _made_by_ndf(f)]
        held = {f.get(CITATION_KEY): f for f in mine}
        found = {citation_key(e): e for e in reversed(errors)}
        before = {str(f["id"]): dict(f) for f in mine}
        for key, error in reversed(found.items()):
            self._cite(held.get(key), key, error, mvv, round_no, recorded)
        for row in mine:
            if row.get("outcome") == fin.UNRESOLVED and row.get(CITATION_KEY) not in found:
                row |= {"outcome": fin.FIXED, "reason": None, JUDGED: mvv}
        return before != {str(f["id"]): f for f in self.rows.values() if _made_by_ndf(f)}

    def _cite(
        self, row: Optional[dict[str, Any]], key: str, error: Mapping[str, Any], mvv: Optional[str], round_no: int, recorded: bool
    ) -> None:
        """根拠の記述の誤り 1 件を、同じ誤りの指摘 `row` に書く。無ければ新しい指摘にする。"""
        place = _located(error)
        if row is None:
            fid = self._next_id(round_no, by_ndf=True)
            row = self.rows[fid] = _journal_row(fid, round_no, error["text"], BY_NDF) | place
        elif row.get("outcome") != fin.UNRESOLVED:
            self._revive(row, place, None, round_no)
        elif recorded:
            row |= {"round": round_no, **place}
        row |= {"key": oscillation.finding_key(error["text"]), "text": error["text"], "severity": criteria_decide.at_least_blocking(None)}
        row |= {CITATION_KEY: key, "cited": error["cited"], "unknown": error["unknown"], JUDGED: mvv}

    def _free_id(self, wanted: str) -> str:
        """`wanted` が空いていればそのまま、使われていれば `-2` からの番号を添えた空いている id。"""
        fid, n = wanted, 1
        while fid in self.rows:
            n += 1
            fid = f"{wanted}-{n}"
        return fid

    def carry(self, carried: Sequence[prior_decide.Carried], items: Sequence[str] = (), mvv: Optional[str] = None) -> list[str]:
        """前の実行が PR に残した未解決の指摘をジャーナルへ入れ（ラウンド 0）、入れた id を返す。同じキーの行か、
        同じスレッドの行（id が `t<コメントの id>`）があれば入れず（スレッドと記録のコメントの両方から来た指摘・状態ファイルが既に持つ指摘を重ねない）、MVV の判定と保護の種類
        だけをその行へ重ねる（`merge_marks`）。`items` は承認済みの MVV の項目、`mvv` はその識別子で、同じ MVV での判定だけを戻す。

        スレッドの無い指摘の id が本文の違う行と重なれば、空いている id で別の指摘として入れる（指摘と保護の種類を失わない）。
        直さずに残した指摘（`parked`）は行にせず、起票の URL を `filed` に残す（#3780）。"""
        added = []
        unknown = []
        self.merged = []
        by_key = {f.get("key"): f for f in self.rows.values()}
        for c in carried:
            key = oscillation.finding_key(c.text)
            if c.parked and (url := c.issue or c.prior_issue):
                self.filed.append((leftover_decide.normalized(c.text), url))
            # スレッドの無い指摘の id（`p-<元の id>`）は別の保存先の違う指摘とも重なるので、同じ本文の行だけに判定を重ねる
            known = by_key.get(key) or (self.rows.get(c.id) if c.comment is not None else None)
            if known is not None:
                if self.merge_marks(str(known["id"]), c._asdict(), items, mvv):
                    self.merged.append(str(known["id"]))
                continue
            if c.parked:
                continue
            fid = self._free_id(c.id)
            row = _journal_row(fid, 0, c.text, _text(c.by), key, _text(c.section))
            located = _located({"severity": c.severity, "path": c.path, "line": c.line})
            row = self.rows[fid] = by_key[key] = row | located
            _protect(row, c.protect)
            if c.issue:
                row[leftover_decide.Filed.URL] = c.issue
            elif c.prior_issue:
                row[leftover_decide.Filed.PRIOR] = c.prior_issue
            if not _restore(row, c, items, mvv):
                unknown.append(fid)
            added.append(fid)
        self.warnings = [_unknown_items("引き継いだ指摘", unknown)] if unknown else []
        return added

    def merge_marks(self, fid: str, marks: Mapping[str, Any], items: Sequence[str], mvv: Optional[str]) -> bool:
        """前の実行が残した保護の種類（`marks` の `protect`）と、MVV の判定のうち今回と同じ MVV `mvv` でのものを、既にある指摘
        `fid` に重ねる。変わったら真。保護の種類は MVV によらず重ねる。閉じた指摘には MVV の判定を重ねない。"""
        row = self.rows[fid]
        protected = _inherit_protect(row, marks.get(PROTECT))
        _escalate(row)
        named = _judged_items(marks, items)
        closed = row.get("outcome") != fin.UNRESOLVED
        if closed or not named or mvv is None or marks.get(JUDGED) != mvv or row.get("by") == BY_NDF:
            return protected
        before = dict(row)
        if row.get(JUDGED) not in (None, mvv):
            _unclassify(row)
        for item in named:
            _classify(row, {}, item, items, mvv)
        return protected or before != row

    def restate(self, mvv: Optional[str]) -> list[str]:
        """`mvv` と違う MVV で決めた判定を外し、外した指摘の id を返す（出し直されない指摘に前の判定を残さない）。"""
        stale = [f for f in self.rows.values() if f.get(JUDGED) not in (None, mvv)]
        for row in stale:
            _unclassify(row)
        return [str(f["id"]) for f in stale]

    def skipped_texts(self, mvv: Optional[str] = None) -> list[str]:
        """今回と同じ MVV `mvv` で見送った指摘の本文。"""
        return [f["text"] for f in self.rows.values() if f.get("outcome") == fin.SKIPPED and _same_mvv(f.get(SKIPPED_MVV), mvv)]

    def handable(self) -> list[dict[str, Any]]:
        """修正担当へ渡す未解決の指摘（直さずに残す指摘は渡さない）。"""
        return [f for f in self.rows.values() if f.get("outcome") == fin.UNRESOLVED and _blocking(f) and not f.get(PARKED)]

    def recheck_rows(self) -> list[dict[str, Any]]:
        """相手役に確かめ直させる指摘。修正担当へ渡す指摘のうち、NDF が機械の確かめで作ったものを除く（直さずに残す指摘は
        `handable` が除く。#4850 の不変条件 I7）。"""
        return [f for f in self.handable() if not _made_by_ndf(f)]

    def apply_resolved(
        self, resolved: Mapping[str, frozenset[str]], seats: Sequence[str], head_ok: bool, raised_keys: frozenset[str]
    ) -> list[str]:
        """確かめ直しの対象のうち、必要な全席 `seats` が `resolved` に挙げた指摘を直したにし、その id を返す（#4850 の決定 9）。
        `head_ok` は回答が今の HEAD を対象にしたか。同じラウンドで出し直された指摘（キーが `raised_keys` にある）は残す。"""
        if not head_ok or not seats:
            return []
        # 回答の無い席があれば、どの指摘も全席が挙げたことにならない
        if any(s not in resolved for s in seats):
            return []
        listed = frozenset.intersection(*(resolved[s] for s in seats))
        closed = [f for f in self.recheck_rows() if f["id"] in listed and f.get("key") not in raised_keys]
        for row in closed:
            row |= {"outcome": fin.FIXED, "reason": RECHECKED, REVIEW_FIXED_AT: jsonl.now_exact()}
        return [str(f["id"]) for f in closed]

    def pending(self, handed: Sequence[fin.Handed]) -> tuple[list[dict[str, Any]], list[fin.Handed]]:
        """修正担当へ渡す未解決の指摘と、まだ決めていない足すべき内容。"""
        return self.handable(), fin.undecided(handed, self.rows)

    def apply_fix(
        self,
        items: Sequence[Any],
        handed: Sequence[fin.Handed],
        round_no: int,
        *,
        mvv: Optional[str] = None,
        design_pr: bool = False,
        design_docs: Sequence[str] = (),
    ) -> list[dict[str, Any]]:
        """修正の結果の指摘ごとの終わり方をマージし、決めた（直した・見送った）件を返す。足すべき内容は新しい行にする。
        `mvv` は修正担当を起動したときの MVV の識別子（分からなければ None）で、見送りに残す。見送りの区分（`defer`）は知っている
        値だけを残す（無い・知らない値の見送りは区分の無い見送りとして記録され、承認ゲートの保留になる。#3959）。
        設計の不足の見送りは `_take_deferral` が根拠と例外を確かめて読み込む（`design_pr` は設計の PR か、`design_docs` は
        承認済みの設計として修正担当へ渡した文書のパス。#5304 の決定 6）。

        NDF が機械で確かめて作った指摘（閉じるのは機械の確かめだけ）への結果は、終わり方を変えず、修正担当の理由だけを残す。返す件にも入れない。返した件のうち直した指摘は、修正のコミットを
        送り直した後に直したへ戻るためである（#4109）。

        足すべき内容への決定は、id と本文の組を確かめられたものだけを記録する（`_handed_text`）。確かめられない決定が 1 件でもあれば、
        どの行も書き換えずに `store.FixResultMismatch` で止める（結果ファイルを直してマージし直せる。PR 5584 の r6-1・r6-2・r7-1・r7-2）。
        `handed` に id の無い結果でも、足すべき内容への決定と見分けられれば止める（`_unlisted_handed`。r8-3）。"""
        texts: dict[str, list[str]] = {}
        for h in dict.fromkeys(handed):
            texts.setdefault(h.id, []).append(h.text)
        decided = [item for item in items if isinstance(item, dict) and item.get("outcome") in fin.DECIDED]
        _check_handed(decided, texts, self.rows)
        taken = []
        self.replaced = []
        for item in decided:
            fid = str(item.get("id"))
            reason = _text(item.get("reason"))
            row = self.rows.get(fid)
            if row is not None and row.get("by") == BY_NDF:
                row[FIXER_REASON] = reason
                continue
            row = self._handed_row(fid, item.get("text"), texts, round_no)
            taken.append(item)
            if row is None:
                continue
            row |= {"outcome": item["outcome"], "reason": reason}
            for key in _DEFERRAL:
                row.pop(key, None)
            if item["outcome"] == fin.SKIPPED:
                if mvv is not None:
                    row[SKIPPED_MVV] = mvv
                self._take_deferral(row, item, design_pr, design_docs)
            if item["outcome"] == fin.FIXED or item.get(REVIEW_DEFER) != DEFER_DESIGN_GAP or REVIEW_DEFER in row:
                # 認めなかった設計の不足の見送りは、本文を公開してよいと分かる分類がまだ無い
                row.pop(UNCLASSIFIED, None)
            # 直した時刻は、別の状態ディレクトリが記録した見送りとの前後を照らすために残す（#3959）
            row.pop(REVIEW_FIXED_AT, None)
            if item["outcome"] == fin.FIXED:
                row[REVIEW_FIXED_AT] = jsonl.now_exact()
        return taken

    def _take_deferral(self, row: dict[str, Any], item: Mapping[str, Any], design_pr: bool, design_docs: Sequence[str]) -> None:
        """見送りの区分を行へ読み込む。`design_gap` は、根拠の 2 つの欄がそろった実装の PR の指摘だけを認める（#5304 の決定 6）。

        設計の PR では修正担当が設計書を直せるので、未解決のまま残す。人に問う指摘（`_design_exception`）は保留へ置き換える。
        根拠が欠けるか、当たる設計の決定が渡した文書 `design_docs` のものでなければ（渡した設計が無いときを含む）、
        区分も理由も残さない（理由の無い見送りの欠けになる）。修正担当が初めから人に問う区分で返した設計の不足も、根拠の欄があれば
        同じ出所の保留にする。"""
        defer = item.get(REVIEW_DEFER)
        basis = {k: text for k in (DESIGN_DECISION, DESIGN_MISSING) if (text := _text(item.get(k))) is not None}
        if defer == DEFER_DESIGN_GAP:
            self._take_design_gap(row, basis, design_pr, design_docs)
        elif defer == DEFER_HUMAN and basis and _design_exception(row) is not None:
            row |= basis
            _ask_human(row)
        elif defer in DEFERS:
            row[REVIEW_DEFER] = defer

    def _take_design_gap(self, row: dict[str, Any], basis: Mapping[str, str], design_pr: bool, design_docs: Sequence[str]) -> None:
        """修正担当が設計の不足として返した見送りを行へ読み込む（扱いは `_take_deferral`）。認めない見送りは、足すべき内容の行も
        含めて分類を待つ行に戻し、本文を PR と承認資料へ書かない。"""
        if design_pr:
            row |= {"outcome": fin.UNRESOLVED, UNCLASSIFIED: True}
            row.pop(SKIPPED_MVV, None)
            self.replaced.append(str(row["id"]))
        elif _design_exception(row) is not None:
            row |= basis
            _ask_human(row)
            self.replaced.append(str(row["id"]))
        elif len(basis) < 2 or not cites_design(basis[DESIGN_DECISION], design_docs):
            row |= {"reason": None, UNCLASSIFIED: True}
        else:
            row |= {REVIEW_DEFER: DEFER_DESIGN_GAP, **basis}

    def _handed_row(self, fid: str, told: Any, texts: Mapping[str, list[str]], round_no: int) -> Optional[dict[str, Any]]:
        """修正の結果の 1 行（id `fid`・行の `text` が `told`）の決定を当てる行。足すべき内容は `_handed_text` で決めた本文の行に当て、
        本文の違う足すべき内容の行は作り直す。`_check_handed` を通った結果だけを渡す。"""
        row = self.rows.get(fid)
        text = _handed_text(texts[fid], told) if fid in texts else None
        if text is not None and (row is None or (row.get("by") == BY_HANDED and row.get("text") != text)):
            row = self.rows[fid] = _journal_row(fid, round_no, text, BY_HANDED)
        return row

    def reopen(self, fids: Sequence[str]) -> None:
        """直したとした指摘を未解決へ戻す（修正が PR に届かなかった）。足すべき内容は呼び手だけが本文を持ち、修正担当が分類し直すので、
        分類を待つ行にも戻して本文を公開しない。相手役の指摘は、別の保存先へ引き継ぐために本文を記録のコメントに残す（#4090）。"""
        for fid in fids:
            row = self.rows.get(fid)
            if row is None:
                continue
            row |= {"outcome": fin.UNRESOLVED, "reason": None}
            if row.get("by") == BY_HANDED:
                row[UNCLASSIFIED] = True

    def restore_fixed(self, fids: Sequence[str]) -> None:
        """送れずに未解決へ戻した指摘を、送り直せた後に直したへ戻す（未解決のままの行だけ）。"""
        for fid in fids:
            row = self.rows.get(fid)
            if row is not None and row.get("outcome") == fin.UNRESOLVED:
                row |= {"outcome": fin.FIXED, "reason": None}
                row.pop(UNCLASSIFIED, None)

    def findings(self) -> tuple[fin.Finding, ...]:
        """要約に載せる指摘（終わり方を知っている行）。"""
        return tuple(
            fin.Finding(
                f["id"],
                f["text"] if isinstance(f.get("text"), str) else "",
                f["outcome"],
                _text(f.get("reason")),
                criteria_decide.severity_of(f.get("severity")),
                _text(f.get(MVV)),
                f.get("by") == BY_NDF,
                _text(f.get(REVIEW_DEFER)),
                bool(f.get(PARKED)),
                gap_notice(f),
            )
            for f in self.rows.values()
            if f.get("outcome") in fin.OUTCOMES
        )
