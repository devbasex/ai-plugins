"""計画のファイル（並列開発計画とスプリント実行計画）の読み込み（#4550）。

ファイルを JSON として読み、種類・形のバージョン・形を確かめて `PlanFile` にする。作成に渡したファイルの並びは
`read_inputs` が `PlanInputs` にまとめる。計画のステートマシンは読まず書かない。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ndf import contracts
from ndf.contracts import internal
from ndf.progress import model

# 並列開発計画とレーンの設定の形（レーンは同じファイルの $defs）と、スプリント実行計画の形
PLAN_SCHEMA = "workflow/parallel-plan.schema.json"
LANE_SCHEMA = PLAN_SCHEMA + "#/$defs/lane"
# 複数のレーンの変更（`ndf lanes set --from` のファイル。#5299）
LANE_CHANGES_SCHEMA = PLAN_SCHEMA + "#/$defs/lane_changes"
SPRINT_PLAN_SCHEMA = "workflow/sprint-plan.schema.json"
# 計画のファイルの種類 → 種類を決める最上位の欄とスキーマ（種類の語は created の source.kind に書く値と同じ）
PARALLEL_PLAN, SPRINT_PLAN = "parallel_plan", "sprint_plan"
PLAN_KINDS = {PARALLEL_PLAN: ("lanes", PLAN_SCHEMA), SPRINT_PLAN: ("works", SPRINT_PLAN_SCHEMA)}
PLAN_LABELS = {PARALLEL_PLAN: "並列開発計画", SPRINT_PLAN: "スプリント実行計画"}


class PlanInputError(contracts.ContractError):
    """計画の設定（plan.json）かレーンの設定が読めない・形が違う。"""


def _refuse_if(errs: list[str]) -> None:
    if errs:
        raise model.Refused("; ".join(errs))


def _json_of(path: Path, label: str) -> Any:
    """ファイルを JSON として読む。読めなければ `PlanInputError`。"""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise PlanInputError(f"{label} {path} を JSON として読めない: {exc}") from exc


def _checked(doc: Any, path: Path, schema: str, label: str, quote: bool = True) -> dict[str, Any]:
    """形のバージョンを先に比べ（読めるバージョンより新しければ `InternalError` の precondition）、次にスキーマで形を確かめる。

    `quote` が偽なら、形の誤りに入力の値を引用しない（違反した場所と規則の名前だけ。`contracts.broken_places`）。"""
    found = doc.get("version") if isinstance(doc, dict) else None
    readable = contracts.load_schema(schema.partition("#")[0])["properties"]["version"]["const"]
    if type(found) is int and found > readable:
        raise internal.InternalError("precondition", f"新しいバージョンの{label} {path} を古い NDF が読んだ。プラグインを更新する")
    errs = contracts.schema_errors(doc, schema) if quote else contracts.broken_places(doc, schema)
    if errs:
        raise PlanInputError(f"{label} {path} の形が違う: {'; '.join(errs)}")
    return doc


def read_doc(path: Path, schema: str, label: str, quote: bool = True) -> dict[str, Any]:
    """設定の JSON を読み、形を確かめて返す。形のバージョンが読めるバージョンより新しければ `InternalError`（precondition）。

    取り違えたファイル（認証情報を含む JSON など）を渡しうる入力は `quote=False` で読み、誤りの文に値を載せない。"""
    return _checked(_json_of(path, label), path, schema, label, quote)


@dataclass(frozen=True)
class PlanFile:
    """読んだ計画のファイル 1 つ。`kind` は `PLAN_KINDS` の種類、`digest` は中身の要約（`plan_digest`）。"""

    kind: str
    doc: dict[str, Any]
    path: Path
    digest: str


@dataclass(frozen=True)
class PlanInputs:
    """作成に渡した計画のファイル。`head` は先頭のファイル、`sprint_plans` は続くスプリント実行計画の名前 → ファイル。"""

    head: PlanFile
    sprint_plans: dict[str, PlanFile]


def plan_kind(doc: Any, path: Path) -> str:
    """最上位の欄（`lanes` か `works`）で、計画のファイルの種類を決める。どちらも無いか両方あれば `PlanInputError`。"""
    found = [kind for kind, (key, _) in PLAN_KINDS.items() if isinstance(doc, dict) and key in doc]
    if len(found) != 1:
        raise PlanInputError(f"計画のファイル {path} は lanes か works のどちらか 1 つを持つ")
    return found[0]


def plan_digest(doc: Mapping[str, Any]) -> str:
    """計画の中身の要約（キーの順と空白によらない JSON の SHA-256 の 16 進）。"""
    text = json.dumps(doc, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_plan_file(path: Path) -> PlanFile:
    """計画のファイル 1 つを、JSON・種類・形のバージョン・形の順に確かめて読む。"""
    doc = _json_of(path, "計画のファイル")
    kind = plan_kind(doc, path)
    checked = _checked(doc, path, PLAN_KINDS[kind][1], PLAN_LABELS[kind])
    return PlanFile(kind, checked, path, plan_digest(checked))


def read_inputs(paths: Sequence[Path]) -> PlanInputs:
    """先頭の計画のファイルと、続くスプリント実行計画を読む。並びの形と、同じ名前のファイルが無いこと（I34 の (4)）を確かめる。"""
    head = read_plan_file(paths[0])
    if head.kind == SPRINT_PLAN and len(paths) > 1:
        raise PlanInputError(f"単独のスプリント実行計画 {head.path} は 1 つだけを受け付ける（続けてファイルを渡さない）")
    rest = [read_plan_file(p) for p in paths[1:]]
    wrong = [str(f.path) for f in rest if f.kind != SPRINT_PLAN]
    if wrong:
        raise PlanInputError(f"並列開発計画の後に続けるのはスプリント実行計画だけ: {', '.join(wrong)}")
    files = [head, *rest]
    named: dict[str, list[str]] = {}
    for f in files:
        named.setdefault(f.doc["name"], []).append(str(f.path))
    _refuse_if([f"同じ名前 {n} の計画のファイルが 2 つある（I34）: {', '.join(ps)}" for n, ps in named.items() if len(ps) > 1])
    return PlanInputs(head, {f.doc["name"]: f for f in rest})
