"""指摘のジャーナル（`drive.py` から分けた。#3941）。

相手役の指摘を番号を付けて重ねずに入れ、判定役の確認の結果・修正担当の結果・前の実行から引き継いだ指摘・再発を読み込み、
直さずに残す指摘（#3780 の線引き。`leftover_decide`）に `parked` を付け、終わり方の判定（`finish_decide`）へ渡す形にする。状態ファイルの `findings` の行の形を持つのは、ここと、
相手役の報告の読み取りと保護の種類・下げた扱いの規則を持つ `raised_decide` だけである。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, NamedTuple, Optional

from ndf.core.converge import oscillation
from ndf.domains.crossreview import criteria_decide, leftover_decide, prior_decide, severity_decide, store, verify_decide
from ndf.domains.crossreview.criteria_decide import nonblank_text as _text
from ndf.domains.crossreview import finish_decide as fin
from ndf.domains.crossreview.raised_decide import (
    add_protect as _protect,
    askable as _askable,
    body_key as _body_key,
    inherit_protect as _inherit_protect,
    light_rows as _light_rows,
    located as _located,
    named_any as _named_any,
    place_of as _place,
    raised_of as _raised,
    unlower as _unlower,
)
from ndf.domains.crossreview.report_decide import BY_NDF, JUDGED, MARKS, MVV
from ndf.domains.records import jsonl
from ndf.domains.records.mvv_decide import BY_HANDED, DEFERS, REVIEW_DEFER, REVIEW_FIXED_AT, State


# --- ジャーナル -------------------------------------------------------------------------------


# 指摘の発生の値の欄。番号は別の状態ファイルでも再発でも使い回されるので、PR のスレッドは番号とこの値の両方で
# 指摘に結び付ける（#4016 の不変条件 I4）
OCCURRENCE = "occurrence"
# 行の `path`・`line` が `round` と違うラウンドの head の位置であるとき、そのラウンド
PLACED_ROUND = "placed_round"


# 指摘に一度でも示された保護の種類の欄（`criteria_decide.protect_kinds`。足した値は外さない。#4363）
PROTECT = criteria_decide.PROTECT
# 判定役の確認の結果の欄（回答のあった指摘だけが持つ。直した指摘が戻れば外す。#4363）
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
# 相手役の確かめ直しで直したにした指摘の理由（#4850 の決定 9）
RECHECKED = "相手役が今のコミットに残っていないと確かめた"
# 判定役が手順書の指摘と同じ箇所で見つけた別の被害の経路（回答の `found`）から作った行の担当と、元の id に足す語（#5271）
BY_JUDGE, FOUND = "verify", "found"
# `found` で新しく出たか、戻ったか、初めて止める重さになった行が、まだ判定役へ渡っていない目印（次の `enter` で候補 `fresh` に入れて外す。#5271）
FOUND_UNASKED = "found_unasked"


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


def _retell(row: dict[str, Any], item: Mapping[str, Any], round_no: int) -> None:
    """前からある行の、起きることの 1 文と位置を報告 `item` のものに置き換える（判定役が前の報告の 1 文と位置を確かめて下げないように）。"""
    row.pop("impact", None)
    if (impact := _text(item.get("impact"))) is not None:
        row["impact"] = impact.strip()
    _move(row, _place(item), round_no)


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


def _unclassify(row: dict[str, Any]) -> None:
    """前の MVV で決めた判定を外して履歴に残す。終わり方は変えない。"""
    old = {k: row[k] for k in (JUDGED, MVV, "outcome", SKIPPED_MVV) if k in row}
    row[HISTORY] = [*store.list_of(row, HISTORY), old]
    for key in (MVV, JUDGED):
        row.pop(key, None)


def _classify(row: dict[str, Any], item: dict[str, Any], named: str, items: Sequence[str], mvv: Optional[str]) -> None:
    """相手役が `item` で挙げた MVV の項目 `named` を指摘 `row` に残す。前に残した項目と今回の項目のうち、`items`（MVV の項目）の
    順で先のものを残す。重さは変えない（MVV の項目は記録だけで、重さは表が決める。I2。#5271）。"""
    held = {named, row.get(MVV)}
    found = [i for i in items if i in held]
    row |= {MVV: found[0], JUDGED: mvv}


def _keep_heavier(row: dict[str, Any], raised: Optional[str]) -> None:
    """同じ指摘の別の報告の重さ `raised` を `row` に重ねる（重い方を残す）。"""
    severity = criteria_decide.heavier(criteria_decide.severity_of(row.get("severity")), raised)
    if severity is not None:
        row["severity"] = severity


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


def _mvv_warnings(round_no: int, unknown: Sequence[str]) -> list[str]:
    """MVV の項目の書き方に問題のある指摘の注意（無ければ空）。相手役が書いた文は載せず、指摘の id だけを並べる。"""
    return [_unknown_items(f"round {round_no} の指摘", unknown)] if unknown else []


def _axis_warnings(round_no: int, ids: Sequence[str]) -> list[str]:
    """重さの軸が欠けたか知らない値で軽く扱った指摘と、欠けた軸を最も重い側の値で補った指摘の注意（無ければ空。#5271）。"""
    if not ids:
        return []
    names = "・".join(dict.fromkeys(ids))
    return [
        f"round {round_no} の指摘 {names} は、重さの軸（effect・where・defenses）が欠けるか知らない値だったので、軽く扱うか最も重い側の値で補った"
    ]


class Checked(NamedTuple):
    """確認の結果を当てた後に、駆動が使う値。`lowered` は下げた指摘のキー、`unconfirmed` は事実を確かめた回答の無かった指摘の
    id。`record` は判定役の出力の名前で、駆動が足す（起動していなければ空）。`fresh`・`returned` は、このラウンドで新しく出た
    指摘と戻った指摘のうち、確認の後も止める重さのまま残った行の id（#5271）。"""

    lowered: frozenset[str] = frozenset()
    unconfirmed: frozenset[str] = frozenset()
    record: str = ""
    fresh: frozenset[str] = frozenset()
    returned: frozenset[str] = frozenset()


@dataclass
class _Entry:
    """1 ラウンドの指摘を 1 件ずつ入れる間の値と集計（`FindingJournal._enter_one`）。判定役が見つけた指摘も同じ集計へ足す。"""

    round_no: int = 0
    items: Sequence[str] = ()
    mvv: Optional[str] = None
    # 本文のキーから行
    by_key: dict[Any, dict[str, Any]] = field(default_factory=dict)
    # 新しく出たか戻った指摘の id
    arrived: list[str] = field(default_factory=list)
    # 指摘の id から、そのラウンドの報告
    reports: dict[str, list[Mapping[str, Any]]] = field(default_factory=dict)
    # 報告だけを指摘ごとに重ねた重さ（前のラウンドの重さを持つ行とは別の値。#2944）
    reported: dict[str, dict[str, Any]] = field(default_factory=dict)
    # `parked` を外した指摘の id と、外した出し直し
    unparked: dict[str, Mapping[str, Any]] = field(default_factory=dict)
    # 承認済みでない MVV の項目を示した指摘の id
    unknown: list[str] = field(default_factory=list)


def _take_axes(known: dict[str, Any], new: Mapping[str, Any]) -> None:
    """行 `known` の軸の値・対象・表の行・表で決めた重さを、報告 `new` のものに置き換える。"""
    keys = (*severity_decide.ROW_KEYS, "filled")
    for key in keys:
        known.pop(key, None)
    known |= {key: new[key] for key in keys if key in new}


def _raise_severity(known: dict[str, Any], new: Mapping[str, Any]) -> None:
    """出し直された指摘 `new` で、既にある行 `known` の重さを重い方へ更新する。表で決めた重さ（`decided_severity`）が重くなれば、軸の値・
    対象・表の行も出し直しのものに置き換える（軸の値と重さが別の報告から来ないように）。下げた指摘の `severity` は変えない。"""
    before = criteria_decide.severity_of(known.get(criteria_decide.DECIDED) or known.get("severity"))
    if (
        new.get(criteria_decide.DECIDED) != before
        and criteria_decide.heavier(before, new[criteria_decide.DECIDED]) == new[criteria_decide.DECIDED]
    ):
        _take_axes(known, new)
    if not criteria_decide.is_lowered(known):
        severity = criteria_decide.heavier(criteria_decide.severity_of(known.get("severity")), new["severity"])
        if severity is not None:
            known["severity"] = severity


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
        # 最後の `enter` で新しく出たか戻った指摘と、前のラウンドの `found` から残る指摘のうち、判定役へ渡す候補の id
        # （`_askable`。#4363・#5271）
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
        # 最後の `enter` の集計（`apply_checks` が、判定役の見つけた指摘を同じラウンドの指摘として足す）
        self._entry = _Entry()
        # 最後の `enter` で相手役が挙げ、その回に受け付けた重要度が重大だった指摘の id（#2944 の効果指標）
        self.entered_serious: list[str] = []
        # 最後の `enter` か `carry` で、指摘の MVV の項目について結果に残す注意
        self.warnings: list[str] = []
        # 最後の `carry` で、前の実行が残した MVV の判定を重ねて変わった、既にある指摘の id
        self.merged: list[str] = []

    def _next_id(self, round_no: int, by_ndf: bool = False) -> str:
        """ラウンド `round_no` で新しく出た指摘の id（`r<ラウンド>-<そのラウンドの通し番号>`。NDF が確かめて作った指摘は番号の前に
        `n` を付け、相手役の指摘と分けて数える）。"""
        mine = [f for f in self.rows.values() if f.get("round") == round_no and (f.get("by") == BY_NDF) == by_ndf]
        return f"r{round_no}-{'n' if by_ndf else ''}{len(mine) + 1}"

    def enter(
        self,
        round_no: int,
        raised: Sequence[dict[str, Any]],
        items: Sequence[str] = (),
        mvv: Optional[str] = None,
        ctx: Optional[severity_decide.Context] = None,
    ) -> frozenset[str]:
        """指摘をジャーナルへ入れ、このラウンドで出た収束の妨げになるキーを返す（振動の判定に使う）。`items` は承認済みの
        MVV の項目、`mvv` はその識別子。見送り済みは扱わず（MVV が変わっていれば判定し直す）、
        直した指摘が戻れば未解決へ戻す。同じ指摘がより重い重要度で出し直されたら（同じラウンドの中でも）重い方を残す。
        収束の妨げになるかは、ラウンドのすべての指摘を重ねた後の重さで決める。判定役へ渡す候補 `fresh` は、新しく出たか
        戻った指摘と、前のラウンドの `found` から未解決のまま残る指摘のうち、`_askable` が通すものである（#4363・#5271）。重さは `ctx` の表（`severity_decide`）が決め、相手役が書いた重要度は
        読まない。`ctx` が無ければ `ValueError`（呼び忘れを黙って通さない。#5271）。"""
        if ctx is None:
            raise ValueError("enter には重さの表の文脈 ctx が要る")
        entry = self._entry = _Entry(round_no, items, mvv, {f.get("key"): f for f in self.rows.values()})
        before = len(self.revived)
        self.returned = []
        self._round, self._moved = round_no, {}
        _unlower(entry.by_key, raised, ctx)
        for item in raised:
            self._enter_one(item, entry, ctx)
        self._settle(entry)
        back, same = set(self.revived[before:]), entry.reports
        asking = dict.fromkeys([*entry.arrived, *self._found_unasked()])
        self.fresh = [fid for fid in asking if _askable(self.rows[fid], same[fid] if fid in same else (), fid in back, ctx)]
        weak = [fid for fid in same if self._weak(same[fid], ctx)]
        self.warnings = [*_mvv_warnings(round_no, entry.unknown), *_axis_warnings(round_no, weak)]
        self.entered_serious = [fid for fid, seen in entry.reported.items() if _serious(seen)]
        return self.heavy_keys()

    def _found_unasked(self) -> list[str]:
        """前のラウンドの `found` から未解決のまま残り、まだ判定役へ渡していない指摘の id。渡すのは 1 度だけなので目印を外す。直さずに
        残している指摘は修正担当へ渡らないので、残すのをやめるまで待つ。"""
        rows = {fid: row for fid, row in self.rows.items() if FOUND_UNASKED in row and not row.get(PARKED)}
        for row in rows.values():
            del row[FOUND_UNASKED]
        return [fid for fid, row in rows.items() if row.get("outcome") == fin.UNRESOLVED]

    def _enter_one(self, item: dict[str, Any], entry: _Entry, ctx: severity_decide.Context, fid: Optional[str] = None) -> Optional[str]:
        """指摘 1 件を、同じ本文のキーの行があればそれに重ねて入れ、入れた行の id を返す（本文が無ければ None）。`fid` は新しい行にするときの id。"""
        key = _body_key(item.get("text"))
        if key is None:
            return None
        named = criteria_decide.mvv_item(item.get("mvv"), entry.items)
        parked = key in entry.by_key and PARKED in entry.by_key[key]
        known, added = self._take(item, key, entry, ctx, fid)
        entry.arrived += added
        self._classify_by_mvv(known, item, named, entry.items, entry.mvv, entry.unknown)
        into = str(known["id"])
        if parked and PARKED not in known:
            entry.unparked[into] = item
        if isinstance(item.get("by"), str):
            known[RAISERS] = list(dict.fromkeys([*store.list_of(known, RAISERS), item["by"]]))
        # このラウンドの報告だけを重ねた重さ（効果指標。#2944）
        reported = _raised(item, ctx)["severity"]
        _keep_heavier(entry.reported.setdefault(into, {"severity": reported}), reported)
        entry.reports.setdefault(into, []).append(item)
        return into

    def _settle(self, entry: _Entry) -> None:
        """入れ終えた集計 `entry` を、線引きと出所の記録が読む値にする。`parked` を外した指摘の位置は 1 度だけ置き換える。"""
        self._move_unparked(entry.unparked, entry.reports, entry.round_no)
        entry.unparked = {}
        self.raised_ids, self._arrived, self._reports = list(entry.reports), frozenset(entry.arrived), entry.reports

    def heavy_keys(self) -> frozenset[str]:
        """このラウンドで出た指摘のうち、今の重さが収束の妨げになるもののキー。"""
        return frozenset(row["key"] for row in map(self.rows.__getitem__, self.raised_ids) if _blocking(row))

    def _take(
        self,
        item: dict[str, Any],
        key: str,
        entry: _Entry,
        ctx: severity_decide.Context,
        fid: Optional[str],
    ) -> tuple[dict[str, Any], list[str]]:
        """相手役の 1 件 `item`（本文のキーが `key`）を行にし、その行と、新しく出たか戻った行の id（判定役へ渡す候補の元）を返す。"""
        round_no, by_key = entry.round_no, entry.by_key
        known = by_key.get(key)
        if known is None:
            fid = self._next_id(round_no) if fid is None else fid
            row = _journal_row(fid, round_no, item["text"].strip(), item.get("by"), key, _text(item.get("section")))
            known = by_key[key] = self.rows[fid] = row | _raised(item, ctx)
            return known, [fid]
        revived = len(self.revived)
        self._raised_again(known, item, round_no, entry.mvv, ctx)
        return known, self.revived[revived:]

    @staticmethod
    def _weak(reports: Sequence[Mapping[str, Any]], ctx: severity_decide.Context) -> bool:
        """指摘の出し直しのどれかが、軸の欠けで行 1 に当たったか、欠けた軸を補って決めたか（`Decided.warn`）。"""
        return any(severity_decide.decide(ctx.table, severity_decide.axes_of(ctx, r)).warn for r in reports)

    def _classify_by_mvv(
        self,
        known: dict[str, Any],
        item: Mapping[str, Any],
        named: Optional[str],
        items: Sequence[str],
        mvv: Optional[str],
        unknown: list[str],
    ) -> None:
        """出された指摘を MVV の項目で分類し（記録だけ。重さは変えない）、承認済みでない項目を示した指摘の id を `unknown` へ足す。"""
        if named is not None and known.get("by") != BY_NDF:
            _classify(known, dict(item), named, items, mvv)
        elif named is None and items and _named_any(dict(item)):
            unknown.append(str(known["id"]))

    def _move_unparked(
        self, unparked: Mapping[str, Mapping[str, Any]], same: Mapping[str, Sequence[Mapping[str, Any]]], round_no: int
    ) -> None:
        """`parked` を外した指摘の位置を出し直しのものに置き換え、置いた位置の候補を `_moved` に残す。"""
        for fid, item in unparked.items():
            # 残していた行の位置は前の head の行番号なので、見送りを解いた出し直しのものにする。`path` か行番号が無ければ、同じ
            # ラウンドのほかの出し直しから補う（`path` があれば、同じ `path` の出し直しからだけ）
            own, *others = map(_place, (item, *same[fid]))
            places = [own, *(p for p in others if own.get("path") in (None, p.get("path")))]
            best = max(places, key=lambda p: ("line" in p, "path" in p))
            _move(self.rows[fid], best, round_no)
            if "path" in best:
                self._moved[fid] = places

    def _raised_again(
        self, known: dict[str, Any], item: dict[str, Any], round_no: int, mvv: Optional[str], ctx: severity_decide.Context
    ) -> None:
        """既にある指摘が出し直されたとき。前の MVV での判定は外し、直した指摘と、判定し直す見送り（`_skip_is_void`）は
        未解決へ戻し、重さは表で決めた値の重い方を残す（軸の値・対象・表の行も重い報告のものに置き換える。`_raise_severity`）。
        1 文は既にある行に無いときだけ足す。保護の種類と指摘の種類は行の値に今回の値を足す。判定役の確認で下げたままの指摘の重さは
        変えず（下げた扱いの解除は先に `_unlower` が行う）、保護の種類が付いても下げた扱いは解かない（#5271 の決定 5）。直さずに
        残していた指摘が、変えた行によらず進むもの（critical・保護の対象）になれば、線引きをしないラウンドでもここで `parked` を
        外す（#3780）。"""
        new = _raised(item, ctx)
        if known.get(JUDGED) not in (None, mvv):
            _unclassify(known)
        if known.get("outcome") == fin.FIXED or _skip_is_void(known, mvv):
            self._revive(known, new, _text(item.get("section")), round_no)
        _protect(known, new.get(PROTECT))
        _raise_severity(known, new)
        if tracks := criteria_decide.tracks_of([*store.list_of(known, "tracks"), *store.list_of(new, "tracks")]):
            known["tracks"] = list(tracks)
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
            SKIPPED_MVV,
            REVIEW_DEFER,
            CHECK,
            PARKED,
            leftover_decide.PARKED_MERGED,
            fin.ORIGIN,
        ):
            known.pop(stale, None)
        known |= {k: v for k, v in new.items() if k in ("path", "line")}
        known["section"] = section
        raised = new.get(criteria_decide.DECIDED)
        if criteria_decide.DECIDED not in known and raised is not None and criteria_decide.blocking(raised):
            # 前の実行から引き継いだ行は軸の値を持たない。戻った行は判定役へ渡るので、回答を当て直す値を報告から受け取る（#5271）
            before = criteria_decide.severity_of(known.get("severity"))
            _take_axes(known, new)
            known[criteria_decide.DECIDED] = criteria_decide.heavier(before, raised) or raised

    @property
    def arrived(self) -> frozenset[str]:
        """最後の `enter` で新しく出たか戻った指摘の id。"""
        return self._arrived

    def mark_origins(self, origins: Mapping[str, str]) -> None:
        """新しい指摘の行に出所（`finish_decide.ORIGIN_KINDS`）を書く（#4850 の決定 10）。"""
        for fid, kind in origins.items():
            self.rows[fid][fin.ORIGIN] = kind

    def apply_checks(self, asked: Sequence[str], verdicts: Mapping[str, verify_decide.Verdict], ctx: severity_decide.Context) -> Checked:
        """判定役へ渡した指摘 `asked` に回答 `verdicts` を当てる。確かめた事実は行の軸の値へ当て直し、`ctx` の表を引き直して重さを
        決める（`_redraw`）。回答は行の `check` に残す。回答の `found` は、すべての回答を当てた後に新しい指摘として入れる
        （`_enter_found`）。`warnings` は `found` の注意に置き換える。#4363・#5271"""
        answered = {fid: verdicts[fid] for fid in asked if fid in verdicts}
        for fid, verdict in answered.items():
            self._redraw(self.rows[fid], verdict, ctx)
        self._enter_found({fid: v.found for fid, v in answered.items() if v.found is not None}, ctx)
        heavy = frozenset(fid for fid in self._arrived if _blocking(self.rows[fid]))
        return Checked(
            lowered=frozenset(self.rows[fid]["key"] for fid in asked if criteria_decide.is_lowered(self.rows[fid])),
            unconfirmed=frozenset(fid for fid in asked if fid not in answered or not verify_decide.confirms(answered[fid])),
            fresh=heavy - set(self.returned),
            returned=heavy & set(self.returned),
        )

    @staticmethod
    def _redraw(row: dict[str, Any], verdict: verify_decide.Verdict, ctx: severity_decide.Context) -> None:
        """回答 `verdict` を行 `row` に当てる。事実のどれかが成り立たないか、回答が保護の種類を根拠と共に足したときだけ表を引き直す。
        引き直した行の名前は `check.rule` だけに置き、行の `rule` と `decided_severity` は変えない。"""
        check = {k: v for k, v in verdict._asdict().items() if k not in ("id", "found", "unknown", "invalid")}
        check |= {"tracks": list(verdict.tracks), "defense_at": list(verdict.defense_at), criteria_decide.LOWERED: False}
        row[CHECK] = check
        if verdict.causes is False:
            # 成り立たない手順書の指摘。同じ回答の保護の種類は使わない（別の経路は `found` に書かれる）
            check |= {"tracks": [], "rule": severity_decide.UNFOUNDED}
            severity = criteria_decide.heaviest_light()
        else:
            axes = verify_decide.reaxed(row, verdict, criteria_decide.protect_kinds())
            added = bool(axes.protect) and not row.get(PROTECT)
            if not added and not verify_decide.denies(verdict):
                return
            decided = severity_decide.decide(ctx.table, axes)
            if decided.closed:
                # 前の実行から保護の種類だけを引き継いだ行。道筋の欄が無いだけで閉じず、保護の種類を除いて決める
                decided = severity_decide.decide(ctx.table, axes._replace(protect=()))
            check["rule"], severity = decided.rule, decided.severity
            if added:
                row |= {PROTECT: list(axes.protect), **{key: getattr(axes, key) for key in severity_decide.GROUNDS}}
        check[criteria_decide.LOWERED] = not criteria_decide.blocking(severity)
        # 引き継いだ指摘は表で決めた重さ（`decided_severity`）を持たないので、引き直す前の重さを残す
        row.setdefault(criteria_decide.DECIDED, row.get("severity"))
        row["severity"] = severity

    def _enter_found(self, found: Mapping[str, Mapping[str, Any]], ctx: severity_decide.Context) -> None:
        """判定役が指摘（`found` のキーの id）を確かめる中で見つけた別の被害の経路を、相手役の指摘と同じ入れ方で入れる。新しい行の id は
        `<元の id>.found`。同じラウンドでは判定役へ渡さないので候補 `fresh` には足さず、新しく出たか戻った行と、まとめて初めて止める重さに
        なった行に、次のラウンドで渡す目印（`FOUND_UNASKED`）を付ける。前からある行は 1 文と位置も `found` のものにする（`_retell`）。"""
        entry = self._entry
        entry.unknown, entry.by_key = [], {f.get("key"): f for f in self.rows.values()}
        light = _light_rows(self.rows)
        # 担当は相手役の席でないので、席ごとの効果指標（`RAISERS`）に数えない
        told = {fid: {**item, "by": None} for fid, item in found.items()}
        _unlower(entry.by_key, list(told.values()), ctx)
        entered: list[str] = []
        for fid, item in told.items():
            wanted, before = self._free_id(f"{fid}.{FOUND}"), len(entry.arrived)
            into = self._enter_one(item, entry, ctx, wanted)
            if into == wanted:
                self.rows[into]["by"] = BY_JUDGE
            unasked = set(entry.arrived[before:])
            if into in light and _blocking(self.rows[into]):
                unasked.add(into)
            light -= unasked
            for row in map(self.rows.__getitem__, unasked):
                row[FOUND_UNASKED] = True
                if into != wanted:
                    _retell(row, item, entry.round_no)
            if into is not None and self._weak([item], ctx):
                entered.append(into)
        self._settle(entry)
        self.warnings = [*_mvv_warnings(entry.round_no, entry.unknown), *_axis_warnings(entry.round_no, entered)]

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
        # 同じ id でも本文が違えば、前の本文への決定は当てない（同じ位置の足すべき内容の差し替え。PR 5584 の r2-2）
        undecided = [
            h for h in handed if (row := self.rows.get(h.id)) is None or row.get("outcome") not in fin.DECIDED or row.get("text") != h.text
        ]
        return self.handable(), undecided

    def apply_fix(
        self, items: Sequence[Any], handed: Sequence[fin.Handed], round_no: int, *, mvv: Optional[str] = None
    ) -> list[dict[str, Any]]:
        """修正の結果の指摘ごとの終わり方をマージし、決めた（直した・見送った）件を返す。足すべき内容は新しい行にする。
        `mvv` は修正担当を起動したときの MVV の識別子（分からなければ None）で、見送りに残す。見送りの区分（`defer`）は知っている
        値だけを残す（無い・知らない値の見送りは区分の無い見送りとして記録され、承認ゲートの保留になる。#3959）。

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
            row.pop(SKIPPED_MVV, None)
            row.pop(REVIEW_DEFER, None)
            if item["outcome"] == fin.SKIPPED and mvv is not None:
                row[SKIPPED_MVV] = mvv
            if item["outcome"] == fin.SKIPPED and item.get(REVIEW_DEFER) in DEFERS:
                row[REVIEW_DEFER] = item[REVIEW_DEFER]
            # 直した時刻は、別の状態ディレクトリが記録した見送りとの前後を照らすために残す（#3959）
            row.pop(REVIEW_FIXED_AT, None)
            if item["outcome"] == fin.FIXED:
                row[REVIEW_FIXED_AT] = jsonl.now_exact()
        return taken

    def _handed_row(self, fid: str, told: Any, texts: Mapping[str, list[str]], round_no: int) -> Optional[dict[str, Any]]:
        """修正の結果の 1 行（id `fid`・行の `text` が `told`）の決定を当てる行。足すべき内容は `_handed_text` で決めた本文の行に当て、
        本文の違う足すべき内容の行は作り直す。`_check_handed` を通った結果だけを渡す。"""
        row = self.rows.get(fid)
        text = _handed_text(texts[fid], told) if fid in texts else None
        if text is not None and (row is None or (row.get("by") == BY_HANDED and row.get("text") != text)):
            row = self.rows[fid] = _journal_row(fid, round_no, text, BY_HANDED)
        return row

    def reopen(self, fids: Sequence[str]) -> None:
        """直したとした指摘を未解決へ戻す（修正が PR に届かなかった）。"""
        for fid in fids:
            if fid in self.rows:
                self.rows[fid] |= {"outcome": fin.UNRESOLVED, "reason": None}

    def restore_fixed(self, fids: Sequence[str]) -> None:
        """送れずに未解決へ戻した指摘を、送り直せた後に直したへ戻す（未解決のままの行だけ）。"""
        for fid in fids:
            row = self.rows.get(fid)
            if row is not None and row.get("outcome") == fin.UNRESOLVED:
                row |= {"outcome": fin.FIXED, "reason": None}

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
            )
            for f in self.rows.values()
            if f.get("outcome") in fin.OUTCOMES
        )
