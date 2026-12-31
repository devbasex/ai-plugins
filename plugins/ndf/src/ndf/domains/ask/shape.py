"""質問の形を確かめて組む。形の SSOT は `contracts/schemas/ask.schema.json`（#5995）。"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

from ndf import contracts
from ndf.domains.ask import verify
from ndf.domains.ask.evidence import EvidenceError, collect_evidence
from ndf.domains.ask.files import SHORT
from ndf.domains.ask.summary import REPLACED_BY, SUBJECT

SCHEMA = "schemas/ask.schema.json"
# 確かめる形: 質問・検証リクエスト（#6389）・学ぶ問い（#6736）
INPUT, REQUEST, LEARN = "#/$defs/input", "#/$defs/verification_input", "#/$defs/learn_input"
MISSING, INVALID = "missing", "invalid"
# 質問の推奨の項目
RECOMMENDATION = "recommendation"
_SAME_LABELS = "選択肢の名前が重なっている"
# AskUserQuestion の質問の見出し（12 字まで）と、推奨の選択肢の名前に足す語
_HEADER, _RECOMMENDED = "判断", "（推奨）"
_START = re.compile(rf"[0-9a-f]{{{SHORT},32}}")


def shape_version() -> int:
    """質問の形のバージョン。"""
    return int(contracts.load_schema(SCHEMA)["$defs"]["question"]["properties"]["version"]["const"])


def problems(given: Any, form: str = INPUT, old_form: bool = False) -> list[dict[str, str]]:
    """質問（`form` が `INPUT`）か検証リクエスト（`REQUEST`）か学ぶ問い（`LEARN`）の誤り（種類・項目の場所・理由）。空の文字列と空の配列も、
    欠けた項目に数える。空の並びなら正しい。`old_form` は、残っている前の形の質問を直した中身か（#7795）。"""
    schema = {k: v for k, v in contracts.load_schema(SCHEMA).items() if k != "anyOf"}
    checked = _old_form(schema["$defs"], form) if old_form else {"$ref": form}
    found = [row for error in Draft202012Validator(schema | checked).iter_errors(given) for row in _rows(error)]
    if not found and form == INPUT:
        found = _conflicts(given)
    if not found and form == REQUEST:
        found = _target_conflicts(given)
    if not found and form == LEARN and len({o["label"] for o in given["options"]}) < len(given["options"]):
        found = [_row(INVALID, "options", _SAME_LABELS)]
    return sorted({row["name"]: row for row in found}.values(), key=lambda row: row["name"])


def _old_form(defs: Mapping[str, Any], form: str) -> dict[str, Any]:
    """渡す形 `form` の、3 つの欄の代わりに前の形の欄を持つ形。前の形の欄の定義は、残す形が持つ。"""
    base = defs[form.rsplit("/", 1)[1]]
    kept = defs["request" if form == REQUEST else "question"]["properties"]
    return {
        **base,
        "required": [name for name in base["required"] if name not in SUBJECT],
        "properties": {**base["properties"], **{old: kept[old] for old in REPLACED_BY if old in kept}},
    }


def _row(kind: str, name: str, reason: str) -> dict[str, str]:
    return {"kind": kind, "name": name, "reason": reason}


def _rows(error: ValidationError) -> list[dict[str, str]]:
    place = [str(p) for p in error.absolute_path]
    if error.validator == "required":
        fields = error.schema["properties"]
        return [_row(MISSING, "/".join([*place, k]), _about(fields[k])) for k in error.validator_value if k not in error.instance]
    if error.validator == "additionalProperties" and (moved := _replaced_rows(error)):
        return moved
    empty = isinstance(error.instance, (str, list)) and not (error.instance.strip() if isinstance(error.instance, str) else error.instance)
    reason = _about(error.schema) if empty or error.validator == "pattern" else error.message
    return [_row(MISSING if empty else INVALID, "/".join(place) or "(最上位)", reason)]


def _replaced_rows(error: ValidationError) -> list[dict[str, str]]:
    """前の形の欄を書いた所。代わりに書く欄の名前と書き方を返す。ほかの知らない項目は、前の形の欄を直した後に見つかる。"""
    fields = error.schema["properties"]
    return [
        _row(INVALID, old, f"`{old}` は `{new}` に書く。{_about(fields[new])}")
        for old, new in REPLACED_BY.items()
        if old in error.instance and old not in fields and new in fields
    ]


def _about(field: Mapping[str, Any]) -> str:
    return str(field["description"]) if "description" in field else "形が合わない"


def _conflicts(given: Mapping[str, Any]) -> list[dict[str, str]]:
    """スキーマで見ない、項目どうしの食い違い。"""
    options, pick = given["options"], given[RECOMMENDATION]["option"]
    labels = [o["label"] for o in options]
    views = {tuple(sorted(o["compare"])) if "compare" in o else () for o in options}
    checks = (
        (len(set(labels)) < len(labels), "options", _SAME_LABELS),
        (pick not in labels, "recommendation/option", f"選択肢に無い名前: {pick}"),
        (len(views) > 1, "options/compare", "比べる観点が選択肢の間でそろっていない"),
    )
    return [_row(INVALID, name, reason) for bad, name, reason in checks if bad]


def _target_conflicts(given: Mapping[str, Any]) -> list[dict[str, str]]:
    """検証リクエストの対象の、スキーマで見ない食い違い: 依頼元の Issue は、別のリポジトリの対象に必ず書き、ほかには書かない。"""
    target, name = given["target"], f"target/{verify.FOR}"
    if target["ref"].startswith("#"):
        return [_row(INVALID, name, "別のリポジトリの Issue を対象にするときだけ書く")] if verify.FOR in target else []
    asked = "別のリポジトリの Issue を対象にするときは、この確認を必要としている、このリポジトリの Issue（依頼元の Issue）を #<番号> で書く"
    rows = [] if verify.FOR in target else [_row(MISSING, name, asked)]
    steps = "別のリポジトリの Issue を対象にするときは書けない。運用の Issue の作業は、その Issue のあるリポジトリから出す"
    return [*rows, _row(INVALID, verify.STEPS, steps)] if verify.STEPS in given else rows


def with_excerpts(given: Mapping[str, Any], cwd: Path, as_is: Collection[str] = ()) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """根拠に抜粋を付けた質問と、読めなかった根拠の誤り。`as_is` は、抜粋を持つので読み直さない根拠の場所（`evidence/0` など）。"""
    found, bad = [], []
    for i, ref in enumerate(given["evidence"]):
        try:
            found.append(ref if f"evidence/{i}" in as_is else collect_evidence(ref, cwd))
        except EvidenceError as exc:
            bad.append(_row(INVALID, f"evidence/{i}/ref", str(exc)))
    return {**given, "evidence": found}, bad


def recommended_option(question: Mapping[str, Any]) -> str:
    """推奨する選択肢の名前。"""
    return str(question[RECOMMENDATION]["option"])


def recommended_text(question: Mapping[str, Any]) -> str:
    """推奨する選択肢の名前と理由。"""
    return f"{recommended_option(question)}: {question[RECOMMENDATION]['reason']}"


def shown_label(option: Mapping[str, Any], pick: str) -> str:
    """AskUserQuestion で見せる選択肢の名前。`pick` は推奨する選択肢の名前。"""
    return str(option["shown"] if "shown" in option else option["label"]) + (_RECOMMENDED if option["label"] == pick else "")


def standard_question(question: Mapping[str, Any]) -> dict[str, Any]:
    """標準の AskUserQuestion へそのまま渡す入力。推奨する選択肢を 1 番目に置く。"""
    pick = recommended_option(question)
    ordered = sorted(question["options"], key=lambda o: o["label"] != pick)
    options = [{"label": shown_label(o, pick), "description": o["changes"]} for o in ordered]
    row = dict(question=question["question"], header=_HEADER, multiSelect=False, options=options)
    return dict(questions=[row], metadata=dict(source=question["source"]))


def is_id(text: str) -> bool:
    """質問の ID の形か。保存先のパスに使うので、読む前に確かめる。"""
    pattern = contracts.load_schema(SCHEMA)["$defs"]["question"]["properties"]["id"]["pattern"]
    return re.fullmatch(pattern, text) is not None


def is_start(text: str) -> bool:
    """質問の ID の始めの `files.SHORT` 文字以上か（全部の ID も含む）。"""
    return _START.fullmatch(text) is not None
