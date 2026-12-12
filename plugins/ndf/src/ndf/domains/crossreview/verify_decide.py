"""判定役の判断（#4363。純粋な関数）。

判定役は、相手役が書いた重い指摘（critical・major）が実際に起きるかを確かめる読むだけの AI である。ここは、渡す指摘を
選び（`select`）、指示を組み（`instruction`）、回答を読み（`read`）、確かめた事実を行の軸の値へ当て直す（`reaxed`）。重さは
当て直した値で表（`severity_decide`）を引き直して決める（#5271 の決定 5）。起動は持たず、指摘の行へ書くのは
`journal.FindingJournal.apply_checks` である。指示の文は `contracts/data/review-criteria.json` の `verify`。
"""

from __future__ import annotations

import json
import posixpath
import re
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.domains.crossreview import criteria_decide, severity_decide
from ndf.domains.records import mvv_decide

# ラウンドの記録で、そのラウンドが判定役の起動を試み、出力を保存できたときの名前（ファイル名の拡張子より前）を持つキー。回答の有無は表さない
ROUND_KEY = "judge_output"
# 指示に載せる指摘の欄（書いた相手役 `by` と重さは載せない）
_SHOWN = (
    "id",
    "text",
    "impact",
    "path",
    "line",
    "section",
    "effect",
    "where",
    "defenses",
    "target",
    "rule",
    criteria_decide.PROTECT,
    *severity_decide.GROUNDS,
    "diffs",
)
# 防御の位置 `<パス>:<行>`（行は 1 以上）
_POSITION = re.compile(r"(?P<path>.*\S.*):0*(?P<line>[1-9][0-9]{0,8})")


class Verdict(NamedTuple):
    """指摘 1 件への回答。真偽の欄（`facts_of`）は確かめた事実で、None は資料が足りず判断できない。`defense_at` は効く防御の位置、
    `attacker`・`route` は相手役が付け忘れた保護の種類の根拠、`found` は手順書の指摘と同じ箇所で見つけた別の被害の経路（相手役の
    指摘と同じ形）。`tracks` は指摘の種類の表にある値だけで、`unknown` は表に無い値が書かれていたか。`invalid` は不正な回答から
    保護の種類だけを残したもの。"""

    id: str
    main_flow: Optional[bool] = None
    no_defense: Optional[bool] = None
    defense_at: tuple[str, ...] = ()
    route_holds: Optional[bool] = None
    causes: Optional[bool] = None
    reason: str = ""
    tracks: tuple[str, ...] = ()
    attacker: str = ""
    route: str = ""
    found: Optional[Mapping[str, Any]] = None
    unknown: bool = False
    invalid: bool = False


def facts_of(verdict: Verdict) -> dict[str, Optional[bool]]:
    """回答の真偽の欄。どれも、偽なら根拠（`reason`）が必須で、根拠を確かめられない起動では偽を採らない（`unlowering`）。"""
    return {
        "main_flow": verdict.main_flow,
        "no_defense": verdict.no_defense,
        "route_holds": verdict.route_holds,
        "causes": verdict.causes,
    }


def confirms(verdict: Verdict) -> bool:
    """事実のどれかを確かめた回答か（すべて判断できない回答と不正な回答は偽）。"""
    return any(fact is not None for fact in facts_of(verdict).values())


def denies(verdict: Verdict) -> bool:
    """事実のどれかが成り立たないとした回答か。"""
    return any(fact is False for fact in facts_of(verdict).values())


class Answers(NamedTuple):
    """判定役の回答。`verdicts` は番号から、有効な回答、判断できない回答、保護の種類を示した不正な回答（`Verdict.invalid`）を持つ。"""

    verdicts: Mapping[str, Verdict]
    warnings: tuple[str, ...] = ()
    # 起動を試みて保存できた出力の名前（回答が無くても持つ）。起動を試みていないか、保存できた出力が無ければ空
    record: str = ""


def select(rows: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """呼び手が渡す止める指摘のうち、判定役へ渡すもの。NDF が機械で作った指摘だけを除く。保護の種類も渡すのは、防御が足りる
    指摘と道筋が成り立たない指摘を下げるためで、増える費用との比較は詳細設計の `verify_decide` の決定にある（#5271）。"""
    return [row for row in rows if row.get("by") != mvv_decide.BY_NDF]


def listing(rows: Sequence[Mapping[str, Any]]) -> str:
    """判定役が読む指摘の一覧のファイルの中身（指摘 1 件が JSON の 1 行）。誰が書いた指摘かは載せない。"""
    return "".join(json.dumps({k: row[k] for k in _SHOWN if row.get(k) is not None}, ensure_ascii=False) + "\n" for row in rows)


def instruction(listed: Path, diffs: Sequence[Path], worktree: Path, criteria: Sequence[str]) -> str:
    """判定役への指示。`listed` は指摘の一覧（`listing`）のファイル、`criteria` は指摘の基準の行。指示はプロセスの引数に
    載るので、指摘の文は書かずにファイルのパスだけを書く。`diffs` は確かめに使う差分のファイルで、2 つ以上なら、どの指摘が
    どれに基づくかは一覧の行の `diffs` が持つ。"""
    text = criteria_decide.verify_text()
    kinds = {"protect": "・".join(criteria_decide.protect_kinds()), "all": "・".join(criteria_decide.track_kinds())}
    return "\n".join(
        [
            *text["steps"],
            f"作業場所: {worktree}",
            f"このラウンドの差分: {diffs[0]}"
            if len(diffs) == 1
            else f"差分: {'・'.join(map(str, diffs))}（指摘が基づく差分は、一覧のその行の diffs にある）",
            "## 指摘の基準",
            *criteria,
            "## 指摘の一覧",
            text["data"],
            f"指摘の一覧のファイル: {listed}",
            "## 回答の形",
            text["tracks"].format(**kinds),
            text["answer"],
            text["shape"],
        ]
    )


def _filled(value: object) -> str:
    """文字列なら前後の空白を除いた値、ほかは空。"""
    return value.strip() if isinstance(value, str) else ""


def _tracks(value: object) -> tuple[tuple[str, ...], bool]:
    """回答の `tracks` を、表にある種類（表の順）と、回答の形から外れた値があったかに分ける。並びでない値は形から外れた値と
    するが、表の種類を 1 つの文字列で書いたものは、分類を失わないように種類として拾う。"""
    if value is None:
        return (), False
    kinds = criteria_decide.track_kinds()
    if not isinstance(value, list):
        return tuple(k for k in kinds if k == value), True
    return tuple(k for k in kinds if k in value), any(v not in kinds for v in value)


def _position(value: object, roots: Sequence[str] = ()) -> Optional[tuple[str, int]]:
    """防御の位置 `<パス>:<行>` を、正規化したパスと行の組にする。作業場所 `roots` の下の絶対パスは、作業場所からの相対パスに
    する。形が違えば None。"""
    matched = _POSITION.fullmatch(value.strip()) if isinstance(value, str) else None
    if matched is None or not criteria_decide.plain_path(matched["path"]):
        return None
    path = posixpath.normpath(criteria_decide.plain_path(matched["path"]))
    for root in roots:
        path = path.removeprefix(f"{posixpath.normpath(root)}/")
    return path, int(matched["line"])


def _defense_at(value: object, roots: Sequence[str]) -> tuple[str, ...]:
    """回答の `defense_at` を `_position` でそろえた位置。形の違う要素を含むか配列でなければ空。"""
    places = [_position(v, roots) for v in value] if isinstance(value, list) else [None]
    return () if None in places else tuple(f"{at[0]}:{at[1]}" for at in places if at is not None)


def _found_finding(value: object) -> Optional[Mapping[str, Any]]:
    """回答の `found`。本文のあるオブジェクトだけを採る（相手役の指摘の受け取りと同じ）。"""
    return value if isinstance(value, dict) and criteria_decide.nonblank_text(value.get("text")) is not None else None


def _verdict(fid: str, item: Mapping[str, Any], procedure: bool, protect: bool, roots: Sequence[str]) -> Optional[Verdict]:
    """回答の 1 件。手順書の行に当たった指摘（`procedure`）でなければ `causes`・`found` を、保護の種類の指摘（`protect`）でなければ
    `route_holds` を、確かめる前に捨てる。真偽の欄が真偽値でも null でもない、成り立たないとしたのに理由か `tracks` の配列が無い、
    防御があるとしたのに防御の位置が無いか形の違う回答は None（不正）。"""
    asked = {"main_flow": True, "no_defense": True, "route_holds": protect, "causes": procedure}
    facts = {key: item.get(key) if wanted else None for key, wanted in asked.items()}
    if any(fact is not None and not isinstance(fact, bool) for fact in facts.values()):
        return None
    reason, attacker, route = (_filled(item.get(k)) for k in ("reason", *severity_decide.GROUNDS))
    if any(fact is False for fact in facts.values()) and not (reason and isinstance(item.get("tracks"), list)):
        return None
    defense_at = _defense_at(item.get("defense_at"), roots)
    if facts["no_defense"] is False and not defense_at:
        return None
    tracks, unknown = _tracks(item.get("tracks"))
    found = _found_finding(item.get("found")) if procedure else None
    return Verdict(
        fid, **facts, defense_at=defense_at, reason=reason, tracks=tracks, attacker=attacker, route=route, found=found, unknown=unknown
    )


def _invalid(fid: str, item: Mapping[str, Any]) -> Optional[Verdict]:
    """不正な回答の 1 件。回答としては使わないが、示した保護の種類は `check.tracks` に残すので（#4363 の不変条件 I4）、その種類だけを持つ
    回答にする。保護の種類が無ければ None。"""
    protect = criteria_decide.protect_kinds()
    kinds = tuple(k for k in _tracks(item.get("tracks"))[0] if k in protect)
    return Verdict(fid, tracks=kinds, invalid=True) if kinds else None


def _repeated(fid: str, items: Sequence[Mapping[str, Any]]) -> Verdict:
    """同じ番号への複数の回答。どれが正しいか決められないので判断できないとし、どれかが示した指摘の種類はすべて残す。"""
    shown = {kind for item in items for kind in _tracks(item.get("tracks"))[0]}
    kinds = tuple(k for k in criteria_decide.track_kinds() if k in shown)
    return Verdict(fid, reason="同じ番号の回答が複数ある", tracks=kinds)


def _warnings(ids: Sequence[str], verdicts: Mapping[str, Verdict], repeated: Sequence[str], unknown: int) -> tuple[str, ...]:
    """読んだ回答の注意。公開の記録に載るので、判定役が書いた文（理由・渡していない番号）は写さず、渡した指摘の番号と
    件数だけを書く。`repeated` は複数の回答があった番号、`unknown` は渡していない番号への回答の件数。"""
    invalid = [fid for fid in ids if fid not in verdicts or verdicts[fid].invalid]
    listed = (
        ("判定役の有効な回答が無いので下げない", invalid),
        ("判定役が同じ番号に複数の回答を返したので下げない", repeated),
        ("判定役が判断できないので下げない", [v.id for v in verdicts.values() if not confirms(v) and v.id not in (*repeated, *invalid)]),
    )
    warnings = [f"{head}: {'・'.join(found)}" for head, found in listed if found]
    if unknown:
        warnings.append(f"判定役が渡していない番号に {unknown} 件の回答を返した")
    return tuple(warnings)


def read(
    found: Optional[Sequence[Mapping[str, Any]]],
    ids: Sequence[str],
    procedure: Collection[str] = frozenset(),
    protect: Collection[str] = frozenset(),
    roots: Sequence[str] = (),
) -> Answers:
    """回答の並び（出力から取り出せなければ None）を、渡した指摘 `ids` ごとの回答にする。読めない分は注意にする。`procedure` は
    手順書の行に当たった指摘、`protect` は保護の種類の指摘の番号（`_verdict` が、問わない欄を捨てるのに使う）。
    `roots` は判定役に読ませた作業場所の絶対パスで、防御の位置を相対パスにそろえるのに使う。"""
    if found is None:
        return Answers({}, (f"判定役の回答を読めないので下げない: {'・'.join(ids)}",))
    given: dict[str, list[Mapping[str, Any]]] = {}
    unknown = 0
    for item in found:
        fid = str(item.get("id"))
        if fid not in ids:
            unknown += 1
        else:
            given.setdefault(fid, []).append(item)
    verdicts: dict[str, Verdict] = {}
    for fid, items in given.items():
        if len(items) > 1:
            verdict: Optional[Verdict] = _repeated(fid, items)
        else:
            verdict = _verdict(fid, items[0], fid in procedure, fid in protect, roots) or _invalid(fid, items[0])
        if verdict is not None:
            verdicts[fid] = verdict
    repeated = [fid for fid, items in given.items() if len(items) > 1]
    return Answers(verdicts, _warnings(ids, verdicts, repeated, unknown))


def unlowering(answers: Answers, why: str = "判定役がファイルの読み取りを拒否された") -> Answers:
    """否定の回答を採れない起動（理由 `why`。資料のほかのファイルの読み取りの拒否か、確かめられない出力）の回答。どの指摘に
    響くかを決められないので、成り立たないとした事実はどれも判断できないにする（指摘の種類と `found` は残す）。成り立つとした
    事実は変えない。"""
    refused = [v.id for v in answers.verdicts.values() if denies(v)]
    if not refused:
        return answers
    verdicts = {
        fid: v._replace(**{key: None for key, fact in facts_of(v).items() if fact is False}) if fid in refused else v
        for fid, v in answers.verdicts.items()
    }
    warning = f"{why}ので、成り立たないとした回答を採らず下げない: {'・'.join(refused)}"
    return answers._replace(verdicts=verdicts, warnings=(*answers.warnings, warning))


def reaxed(row: Mapping[str, Any], verdict: Verdict, protect: Sequence[str]) -> severity_decide.Axes:
    """回答で確かめた事実を、行に保存した軸の値へ当て直す（対象の種類は行の値のまま）。`protect` は保護の種類の値の一覧で、回答の
    `tracks` のうちこれに当たる種類は、行が保護の種類を持たず、回答が `attacker` と `route` の両方を書いたときだけ足す。"""
    axes = severity_decide.Axes(
        target=_filled(row.get("target")),
        effect=row.get("effect"),
        where=row.get("where"),
        defenses=row.get("defenses"),
        protect=criteria_decide.protect_of(row.get(criteria_decide.PROTECT)),
        attacker=_filled(row.get("attacker")),
        route=_filled(row.get("route")),
        repro=_filled(row.get("repro")),
        design_fault=_filled(row.get("design_fault")),
    )
    if verdict.main_flow is False:
        axes = axes._replace(where="rare")
    if verdict.route_holds is False:
        axes = axes._replace(where="never")
    if verdict.no_defense is False:
        # 同じ位置を別の書き方で挙げた防御は 1 つと数える
        axes = axes._replace(defenses=len({_position(at) for at in verdict.defense_at}))
    kinds = tuple(kind for kind in protect if kind in verdict.tracks)
    if not axes.protect and kinds and verdict.attacker and verdict.route:
        axes = axes._replace(protect=kinds, attacker=verdict.attacker, route=verdict.route)
    return axes
