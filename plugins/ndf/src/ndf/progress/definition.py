"""工程の定義（`contracts/workflow/`）の読み込みと検査。

モードの文書（`modes/<モード>.json`）は工程の文書（`stages/<工程>.json`）を順に呼ぶだけで、工程の文書が
ステップを持つ（決定 4）。ステップは作業を呼ぶ `call` か、承認ゲートの回答を待つ `listen` である。どちらも Serverless Workflow 1.0.3 の書式で書き、公式のスキーマ
（`dsl/workflow-1.0.3.json`）で検査する（決定 3）。NDF に固有の条件と属性は `metadata.ndf` に置き、
閉じた語彙（`ndf.schema.json`）で検査する（決定 5）。

入出力の規約の参照は `file:///<contracts からのパス>#<JSON Pointer>` の形で書く。規約のファイルどうしの
`$ref`（`context.schema.json`・`../schemas/result.schema.json`）は、規約のファイルを 1 つの束へ入れて解く。

承認ゲートの待ち方（#3092 の決定 7・決定 77）は `listen` の要素で書く:

    {"design-gate": {"listen": {"to": {"one": {"with": {"type": "answered"}}}}, "metadata": {"ndf": {"kind": "gate", ...}}}}

- recv: `ndf progress next`（`work`）は `listen` のステップで行を実行中のまま抜け、回答を待つ（`gate` の結果を返す）
- answer: 待つ事象は `to.one.with.type` に書いた進行の事象（`answered`。`ndf answer` が書く。表 `workflow/progress.json`）
- next: 回答が書かれた後の `ndf progress next` が回答を読み、次のステップへ進む
"""

from __future__ import annotations

import dataclasses
import functools
import graphlib
import hashlib
import json
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from jsonschema import Draft202012Validator

from ndf import contracts, identity
from ndf.contracts import internal, result
from ndf.contracts.worker_kinds import DELIVERY, PRODUCT_VERSION
from ndf.progress import model, stages

DSL = "workflow/dsl/workflow-1.0.3.json"
NDF_SCHEMA = model.NDF_SCHEMA
CONTEXT = model.CONTEXT
X_SOURCE = "x-source"
MODES_DIR = "workflow/modes"
STAGES_DIR = internal.STAGES_DIR
# 7 つのフェーズの表（#4050）
PHASES = "workflow/phases.json"
# 規約の束へ入れるスキーマの保存先（contracts からのパス）
SCHEMA_DIRS = ("workflow", contracts.SCHEMAS)
# 入出力の規約の参照の接頭辞（この後ろが contracts からのパス）
URI_ROOT = "file:///"
NAMESPACE = identity.FIXED_WORDS["workflow_namespace"]
# 文書の種類ごとに使える要素（モードは工程の文書を呼ぶだけ、工程はステップを呼ぶだけ）
TASKS = {"mode": frozenset({"run"}), "stage": frozenset({"call", "listen"})}
# `listen` の要素のステップの call（呼ぶものの表 `invoke.CALLS` の承認ゲートの行）
LISTEN_CALL = "ndf.listen"
# `listen` の要素が待つ進行の事象（`ndf answer` が書く回答。表 `workflow/progress.json` のスプリントの行。無ければ import の時点で `KeyError`）
LISTENED_EVENT = model.rules()[("sprint", "answered")].kind


class WorkflowDefError(contracts.ContractError):
    """工程の定義が読めない・検査を通らない。`errors` は理由の一覧。"""

    def __init__(self, errors: list[str]) -> None:
        super().__init__("工程の定義が検査を通らない: " + "; ".join(errors))
        self.errors = errors


# --- スキーマ ----------------------------------------------------------------------------


@contracts.cached_reader
def _dsl_validator() -> Draft202012Validator:
    return Draft202012Validator(contracts.load_json(DSL))


@contracts.cached_reader
def _task_kinds() -> frozenset[str]:
    """公式のスキーマの要素の名前（`call`・`do`・`run` など）。`$defs/task` の候補の参照から引く。"""
    refs = [branch["$ref"] for branch in contracts.load_json(DSL)["$defs"]["task"]["oneOf"]]
    return frozenset(r.rsplit("/", 1)[1].removesuffix("Task") for r in refs)


def _schema_files() -> list[str]:
    root = contracts.contracts_dir()
    found = []
    for d in SCHEMA_DIRS:
        found += sorted(str(p.relative_to(root)) for p in (root / d).glob("*.schema.json"))
    return found


@contracts.cached_reader
def _schema_defs() -> Mapping[str, Any]:
    """規約のファイルの束（絶対の `$id` を付けたもの）。1 プロセスに 1 回だけ読み、参照ごとの検証器が共有する（書き換えない）。"""
    return {rel: {**contracts.load_schema(rel), "$id": URI_ROOT + rel} for rel in _schema_files()}


@contracts.cached_reader
def _io_validator(ref: str) -> Draft202012Validator:
    """規約のファイルの束から、`ref` を引く検証器を作る。束は `_schema_defs` を共有し、参照ごとに読み直さない。"""
    bundle = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": URI_ROOT + "bundle.json",
        "$defs": _schema_defs(),
        "$ref": ref,
    }
    return Draft202012Validator(bundle)


def _errors(validator: Draft202012Validator, instance: Any) -> list[str]:
    found = sorted(("/".join(str(p) for p in e.absolute_path) or "(最上位)", e.message) for e in validator.iter_errors(instance))
    return [f"{where}: {message}" for where, message in found]


def ref_target(ref: str) -> Any:
    """規約の参照が指す値。指す先が無ければ None。ファイルは検証器の束（`_schema_defs`）と同じ `contracts.load_schema` の読み込みを使う。"""
    if not ref.startswith(URI_ROOT):
        return None
    rel, _, pointer = ref[len(URI_ROOT) :].partition("#")
    try:
        node: Any = contracts.load_schema(rel)
    except contracts.ContractError:  # noqa: NDF401 ファイル: 読めない規約のファイルは指す先が無いとして返す
        return None
    for part in (p.replace("~1", "/").replace("~0", "~") for p in pointer.split("/") if p):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def _enum_of_property(node: dict[str, Any], key: str) -> Optional[list[str]]:
    """スキーマのセクション `node` の性質 `key` の `enum`。無ければ None。"""
    props = node["properties"] if isinstance(node.get("properties"), dict) else {}
    prop = props[key] if key in props else None
    return list(prop["enum"]) if isinstance(prop, dict) and "enum" in prop else None


def _children(node: Any) -> Iterable[Any]:
    """スキーマの木の子（オブジェクトなら値、配列なら要素）。"""
    if isinstance(node, dict):
        return node.values()
    if isinstance(node, list):
        return node
    return ()


def find_enum(node: Any, key: str) -> Optional[list[str]]:
    """スキーマの木から、性質 `key` の `enum` を探す（自分の性質が先、次に子を順に。最初に見つかったもの）。無ければ None。"""
    own = _enum_of_property(node, key) if isinstance(node, dict) else None
    if own is not None:
        return own
    return next((found for child in _children(node) if (found := find_enum(child, key)) is not None), None)


def answer_choices(ref: Optional[str]) -> list[str]:
    """規約の参照 `ref` が指すスキーマの `answer` の enum（承認ゲートの回答の語）。参照が無いか enum が無ければ空。"""
    listed = find_enum(ref_target(ref), "answer") if ref else None
    return listed if listed is not None else []


def required_outputs(ref: str) -> tuple[str, ...]:
    """ステップの出力の規約 `ref` が `outputs` に必須とするキーの名前（見つけた順・重なりを除く。#4513）。

    `release-result` のように `allOf` の中に入れ子で持つ規約も、木をたどって集める（`find_enum` と同じたどり方）。
    規約が無ければ `contracts.ContractError`。
    """
    node = ref_target(ref)
    if node is None:
        raise contracts.ContractError(f"規約 {ref} が無い")
    return tuple(dict.fromkeys(_required_outputs(node)))


def _required_outputs(node: Any) -> Iterable[str]:
    found = dig(node, "properties", "outputs", "required")
    yield from (str(n) for n in found) if isinstance(found, list) else ()
    for child in _children(node):
        yield from _required_outputs(child)


def validate_io(ref: str, obj: Any) -> list[str]:
    """規約の参照で入力か出力を確かめ、誤りを返す。空なら合う（I3・I17）。"""
    if ref_target(ref) is None:
        return [f"規約 {ref} が無い"]
    return _errors(_io_validator(ref), obj)


def dig(node: Any, *keys: str) -> Any:
    """入れ子の dict をキーの順にたどる。途中で dict でないかキーが無ければ None。"""
    for key in keys:
        if not isinstance(node, dict):
            return None
        node = node.get(key)
    return node


def _absent(obj: Any, part: str, keys: tuple[str, ...]) -> list[str]:
    held = dig(obj, part)
    have = held if isinstance(held, dict) else {}
    return [k for k in keys if k not in have]


def _missing_sources(obj: Any, part: str, keys: tuple[str, ...]) -> list[tuple[str, Optional[str]]]:
    """欠けた文脈のキーと、その取り場所（`x-source`。無ければ None）の組（`keys` の順）。"""
    return [(k, context_source(k)) for k in _absent(obj, part, keys)]


def _missing_line(part: str, key: str, source: Optional[str]) -> str:
    line = f"{part}: 文脈のキー {key} が無い"
    return line if source is None else f"{line}（取り場所: {source}）"


def _validate_stage(
    stage: stages.StageDef, obj: Any, ref: str | None, keys: tuple[str, ...], part: str, what: str
) -> tuple[list[str], list[tuple[str, Optional[str]]]]:
    if ref is None:
        return [f"工程 {stage.name} に{what}の規約が無い"], []
    missing = _missing_sources(obj, part, keys)
    return validate_io(ref, obj) + [_missing_line(part, k, s) for k, s in missing], missing


def generated_outputs(stage_id: str) -> tuple[str, ...]:
    """今の工程の定義が、NDF が作ると指定した出力のキー（`metadata.ndf.generated_outputs`。ステートマシンの写しは持たない）。"""
    meta = _ndf_meta(contracts.load_json(f"{STAGES_DIR}/{stage_id}.json"))
    return tuple(meta["generated_outputs"]) if "generated_outputs" in meta else ()


def check_stage_output(
    stage: stages.StageDef, obj: Any, ref: Optional[str] = None, *, handwritten: bool = False, no_release: bool = False
) -> tuple[list[str], list[tuple[str, Optional[str]]]]:
    """工程の出力を確かめ、誤りと、欠けた文脈のキーと取り場所の組（工程の定義の `outputs` の順）を返す。

    `ref` を渡すと、工程の出力の規約の代わりにそれで照らす（共通の項目を先に照らした要求の工程が、`outputs` だけを照らす）。
    `optional_outputs` のキーは、無くても欠けにしない。手で書いた出力（`handwritten`）には、NDF が作るキー
    （`generated_outputs`）を求めない。リリースしないで終える出力（`no_release`）には、出したバージョンと届け先と MVV 判定を
    求めず、前の 2 つがあれば誤りにする。"""
    found = ref if ref is not None and stage.output_ref is not None else stage.output_ref
    skipped = (*stage.optional_outputs, *(generated_outputs(stage.id) if handwritten else ()))
    unreleased = (PRODUCT_VERSION, DELIVERY) if no_release else ()
    if no_release:
        skipped = (*skipped, *unreleased, model.MVV_KEY)
    keys = tuple(k for k in stage.outputs if k not in skipped)
    errs, missing = _validate_stage(stage, obj, found, keys, "outputs", "出力")
    written = obj.get("outputs") if isinstance(obj, dict) else None
    errs += [f"リリースしないで終える出力に {k} は書けない" for k in unreleased if isinstance(written, dict) and k in written]
    return errs, missing


def validate_stage_output(stage: stages.StageDef, obj: Any) -> list[str]:
    """工程の出力を、工程の出力の規約と、工程が必ず書く文脈のキー（`outputs` から `optional_outputs` を除いたもの）で確かめる。"""
    return check_stage_output(stage, obj)[0]


class StageInputErrors(NamedTuple):
    """工程の入力の誤り。`schema` は入力の規約（`stage-in`）と工程の定義に無いキーの誤り、`missing` は足りない `inputs` のキー。"""

    schema: list[str]
    missing: list[str]


def stage_input_errors(stage: stages.StageDef, obj: Any) -> StageInputErrors:
    """工程の入力（文脈のキーを平らに並べた object。`invoke.resolve_inputs` の形）の誤りを 2 種類に分けて返す（#3959 の決定 10）。

    `schema` は、規約の参照での誤りと、工程の `inputs`・`optional_inputs` に無いキー（文脈のスキーマにあっても拒む）。
    `missing` は、object のときだけ、工程の `inputs` のうち無いキー。
    """
    if stage.input_ref is None:
        schema = [f"工程 {stage.name} に入力の規約が無い"]
    else:
        schema = validate_io(stage.input_ref, obj)
    if not isinstance(obj, dict):
        return StageInputErrors(schema, [])
    known = {*stage.inputs, *stage.optional_inputs}
    schema += [f"工程 {stage.name} の入力の定義に無いキー {k}" for k in obj if k not in known]
    return StageInputErrors(schema, [f"文脈のキー {k} が無い" for k in stage.inputs if k not in obj])


def validate_stage_input(stage: stages.StageDef, obj: Any) -> list[str]:
    """工程の入力を、工程の入力の規約と、工程が読む文脈のキー（`inputs`）で確かめる（規則は `stage_input_errors` の 1 つ）。"""
    got = stage_input_errors(stage, obj)
    return got.schema + got.missing


# --- 文書の検査 --------------------------------------------------------------------------


def check_dsl(doc: Any) -> list[str]:
    """1 つの文書が Serverless Workflow 1.0.3 の公式スキーマに合うかを確かめる。"""
    return _errors(_dsl_validator(), doc)


def _tasks(doc: Mapping[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    for item in doc.get("do") if isinstance(doc.get("do"), list) else []:
        if isinstance(item, dict):
            yield from ((name, body) for name, body in item.items() if isinstance(body, dict))


def _ndf_meta(node: Mapping[str, Any]) -> Any:
    return dig(node, *internal.NDF_META)


def _context_properties() -> Mapping[str, Any]:
    return contracts.load_schema(CONTEXT)["properties"]


def _context_keys() -> set[str]:
    return set(_context_properties())


def context_source(key: str) -> Optional[str]:
    """文脈のスキーマのキーの `x-source`（値の取り場所の 1 行）。キーが無いか `x-source` を持たなければ None。"""
    source = dig(_context_properties(), key, X_SOURCE)
    return source if isinstance(source, str) else None


def _context_key_errors(where: str, meta: dict[str, Any]) -> list[str]:
    """工程の inputs・optional_inputs・outputs（配列のときだけ）のキーが、スプリントの文脈のキーにあるかを確かめる。"""
    known = _context_keys()
    errs = []
    for part in ("inputs", "optional_inputs", "outputs"):
        held = meta.get(part)
        if isinstance(held, list):
            errs += [f"{where}: {part} の {k} はスプリントの文脈のキーに無い" for k in held if k not in known]
    optional, outputs = meta.get("optional_outputs"), meta.get("outputs")
    if isinstance(optional, list):
        written = outputs if isinstance(outputs, list) else []
        errs += [f"{where}: optional_outputs の {k} は outputs に無い" for k in optional if k not in written]
    return errs


def _meta_errors(where: str, meta: Any, level: str) -> list[str]:
    errs = [f"{where}: metadata.ndf {e}" for e in contracts.schema_errors(meta, f"{NDF_SCHEMA}#/$defs/{level}")]
    if level == "stage" and isinstance(meta, dict):
        errs += _context_key_errors(where, meta)
    return errs


def _task_errors(where: str, name: str, body: dict[str, Any], level: str) -> list[str]:
    errs = []
    if "if" in body:
        errs.append(f"{where}/{name}: 要素の if は使わない（条件は metadata.ndf.when に書く）")
    kinds = set(body) & _task_kinds()
    errs += [f"{where}/{name}: 要素 {k} は使わない（使えるのは {', '.join(sorted(TASKS[level]))}）" for k in sorted(kinds - TASKS[level])]
    if level == "stage":
        errs += _meta_errors(f"{where}/{name}", _ndf_meta(body), "step")
    if "listen" in body:
        errs += _listen_errors(f"{where}/{name}", body["listen"])
    return errs


def _listen_errors(where: str, listen: Any) -> list[str]:
    """`listen` の要素は 1 つの事象（`to.one`）を待ち、その種類は回答の事象（`LISTENED_EVENT`）である。"""
    kind = dig(listen, "to", "one", "with", "type")
    if kind != LISTENED_EVENT:
        return [f"{where}: listen が待つのは事象 {LISTENED_EVENT} の 1 つ（to.one.with.type。渡された値 {kind}）"]
    return []


def _document(doc: Mapping[str, Any]) -> dict[str, Any]:
    held = dig(doc, "document")
    return held if isinstance(held, dict) else {}


def check_vocabulary(doc: Mapping[str, Any], level: str) -> list[str]:
    """使う要素と `metadata.ndf` の語を閉じた一覧に限る（決定 5）。`level` は mode か stage。"""
    where = f"{level} {_document(doc).get('name')}"
    errs = _meta_errors(where, _ndf_meta(doc), level)
    namespace = _document(doc).get("namespace")
    if namespace != NAMESPACE:
        errs.append(f"{where}: document.namespace は {NAMESPACE}（渡された値 {namespace}）")
    for name, body in _tasks(doc):
        errs += _task_errors(where, name, body, level)
    return errs


def _endpoint(node: Mapping[str, Any], part: str) -> Any:
    return dig(node, part, "schema", "resource", "endpoint")


def _ref_errors(where: str, ref: Any, what: str) -> list[str]:
    if not isinstance(ref, str):
        return [f"{where}: {what}の規約の参照が無い"]
    if ref_target(ref) is None:
        return [f"{where}: {what}の規約 {ref} の指す先が無い"]
    return []


def check_contracts(doc: Mapping[str, Any]) -> list[str]:
    """工程とステップのすべてが入出力の規約を参照し、参照の指す先があることを確かめる（I7）。"""
    where = f"stage {_document(doc).get('name')}"
    errs = _ref_errors(where, _endpoint(doc, "input"), "入力") + _ref_errors(where, _endpoint(doc, "output"), "出力")
    for name, body in _tasks(doc):
        errs += _ref_errors(f"{where}/{name}", _endpoint(body, "output"), "出力")
    return errs


# --- 組み立て ----------------------------------------------------------------------------


def _step_def(stage: str, name: str, body: dict[str, Any]) -> stages.StepDef:
    meta = _ndf_meta(body)
    return stages.StepDef(
        id=name,
        stage=stage,
        call=body["call"] if "call" in body else LISTEN_CALL,
        kind=meta["kind"],
        range=meta["range"],
        subject=meta.get("subject"),
        gate=meta.get("gate"),
        args=dict(body["with"]) if "with" in body else {},
        output_ref=_endpoint(body, "output"),
    )


def _in_mode(body: Mapping[str, Any], mode: str) -> bool:
    """ステップをモード `mode` で流すか（`metadata.ndf.modes` が無ければすべてのモード）。"""
    meta = _ndf_meta(body)
    return "modes" not in meta or mode in meta["modes"]


def _mode_errors(doc: Mapping[str, Any], known: Iterable[str]) -> list[str]:
    """ステップの `modes` が定義の無いモードを指さない。"""
    have = set(known)
    return [
        f"stage {doc['document']['name']} のステップ {n}: modes の {m} は定義の無いモード"
        for n, b in _tasks(doc)
        for m in (_ndf_meta(b)["modes"] if "modes" in _ndf_meta(b) else [])
        if m not in have
    ]


def _mode_keys(stage_id: str, meta: Mapping[str, Any], ran: set[str]) -> dict[str, tuple[str, ...]]:
    """工程の `inputs`・`optional_inputs`・`outputs` を、モードで流れるステップ `ran` に合わせる（#3702）。

    - 工程の終わりの確かめは `outputs` のキーがすべてあることを求めるので、書くステップの無いキーは外す
    - 設計の PR のレビューを流さないモードのドキュメントレビューは、`issues`・`mode` を必須にしない
    """
    held = {part: tuple(meta[part]) if part in meta else () for part in ("inputs", "optional_inputs", "outputs")}

    def without(part: str, *keys: str) -> None:
        held[part] = tuple(k for k in held[part] if k not in keys)

    if stage_id == stages.REVIEW_STAGE_ID and stages.CARRIED_STEPS[stages.REVIEWED_KEY] not in ran:
        without("inputs", "issues", "mode")
    if not any(step.endswith("-mvv") for step in ran):
        without("outputs", model.MVV_KEY)
    if stages.CARRIED_STEPS["design_units"] not in ran:
        without("outputs", *stages.CARRIED_STEPS)
        without("optional_inputs", *stages.CARRIED_STEPS)
    return held


def phases_from(doc: Mapping[str, Any]) -> dict[str, stages.PhaseDef]:
    """フェーズの表の文書を行にする。`requires` が表に無い `id` を指すか輪を作れば `WorkflowDefError`。"""
    rows = {
        p["id"]: stages.PhaseDef(p["id"], p["name"], p["exclusion"], tuple(p["requires"]), p["context"], p["carrier"])
        for p in doc["phases"]
    }
    errs = [f"フェーズ {k} の requires が表に無いフェーズ {r} を指す" for k, p in rows.items() for r in p.requires if r not in rows]
    if not errs:
        try:
            graphlib.TopologicalSorter({k: p.requires for k, p in rows.items()}).prepare()
        except graphlib.CycleError as exc:
            errs.append(f"フェーズの requires が輪を作る: {' → '.join(exc.args[1])}")
    if errs:
        raise WorkflowDefError(errs)
    return rows


def load_phases() -> dict[str, stages.PhaseDef]:
    """フェーズの表（`workflow/phases.json`）を読み、`requires` の先と輪を確かめて返す。"""
    return phases_from(contracts.load_json(PHASES))


def implementation_phase() -> str:
    """レーンの after を満たすまで入らないフェーズ（実装）の id。実装の待ちと I13 の辺の切り替えはこのフェーズで読む（#4050）。"""
    return next(p.id for p in load_phases().values() if p.exclusion == stages.AFTER_TOUCHES)


def _phase_errors(defs: Iterable[stages.StageDef], phases: Mapping[str, stages.PhaseDef]) -> list[str]:
    """フェーズの表に無い `phase` を持つ工程（I16。新しいスナップショットを作るときだけ確かめる）。"""
    return [f"工程 {s.name} の phase {s.phase} がフェーズの表に無い" for s in defs if s.phase is not None and s.phase not in phases]


def _stage_def(doc: Mapping[str, Any], mode: str) -> stages.StageDef:
    meta = _ndf_meta(doc)
    name = meta["stage"]
    steps = tuple(_step_def(name, n, b) for n, b in _tasks(doc) if _in_mode(b, mode))
    return stages.StageDef(
        id=doc["document"]["name"],
        name=name,
        phase=meta.get("phase"),
        steps=steps,
        when=tuple(meta["when"]) if "when" in meta else (),
        per_issue=bool(meta.get("per_issue")),
        per_unit=bool(meta.get("per_unit")),
        **_mode_keys(doc["document"]["name"], meta, {st.id for st in steps}),
        optional_outputs=tuple(meta["optional_outputs"]) if "optional_outputs" in meta else (),
        input_ref=_endpoint(doc, "input"),
        output_ref=_endpoint(doc, "output"),
    )


def _called(mode_doc: Mapping[str, Any]) -> list[tuple[str, str]]:
    """モードの文書が呼ぶ（工程表の行名, 工程の文書の名前）の並び。"""
    out = []
    for name, body in _tasks(mode_doc):
        out.append((name, dig(body, "run", "workflow", "name")))
    return out


def _stage_doc_errors(row: str, ref: Any, stage_docs: Mapping[str, Any]) -> list[str]:
    if ref not in stage_docs:
        return [f"mode の行 {row}: 呼ぶ工程の文書 {ref} が無い"]
    doc = stage_docs[ref]
    errs = [f"stage {ref}: {e}" for e in check_dsl(doc)]
    if errs:
        return errs
    errs = check_vocabulary(doc, "stage") + check_contracts(doc)
    stage_name = _ndf_meta(doc).get("stage") if isinstance(_ndf_meta(doc), dict) else None
    if not errs and stage_name != row:
        errs.append(f"mode の行 {row}: 工程の文書 {ref} の metadata.ndf.stage が {stage_name}（行名と同じにする）")
    return errs


def _digest(mode_doc: Mapping[str, Any], docs: list[Any]) -> str:
    text = json.dumps([mode_doc, *docs], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def build(mode_doc: Mapping[str, Any], stage_docs: Mapping[str, Any]) -> stages.Snapshot:
    """モードの文書と工程の文書から、検査を通したスナップショットを作る。通らなければ `WorkflowDefError`。"""
    errs = [f"mode: {e}" for e in check_dsl(mode_doc)]
    if errs:
        raise WorkflowDefError(errs)
    errs = check_vocabulary(mode_doc, "mode")
    called = _called(mode_doc)
    for row, ref in called:
        errs += _stage_doc_errors(row, ref, stage_docs)
    if errs:
        raise WorkflowDefError(errs)
    mode = mode_doc["document"]["name"]
    errs = [e for _, ref in called for e in _mode_errors(stage_docs[ref], [*modes(), mode])]
    if errs:
        raise WorkflowDefError(errs)
    defs = tuple(_stage_def(stage_docs[ref], mode) for _, ref in called)
    phases = load_phases()
    errs = (
        _phase_errors(defs, phases)
        + stages.check_unique_stage_names(defs)
        + stages.check_gate_conditions(defs)
        + stages.check_order([st for s in defs for st in s.steps])
    )
    if errs:
        raise WorkflowDefError(errs)
    doc = mode_doc["document"]
    digest = _digest(mode_doc, [stage_docs[ref] for _, ref in called])
    return stages.Snapshot(doc["name"], doc["version"], digest, _ndf_meta(mode_doc)["height"], defs, phases)


def modes() -> list[str]:
    """定義のあるモードの名前（辞書順）。"""
    return sorted(p.stem for p in (contracts.contracts_dir() / MODES_DIR).glob("*.json"))


def _stage_docs() -> dict[str, Any]:
    return {p.stem: contracts.load_json(f"{STAGES_DIR}/{p.name}") for p in sorted((contracts.contracts_dir() / STAGES_DIR).glob("*.json"))}


@contracts.cached_reader
def modes_with_stage(stage: str) -> frozenset[str]:
    """工程の文書 `stage`（`stages/<stage>.json`）を呼ぶモードの名前の集まり。"""
    name = stage_io(stage).name
    return frozenset(m for m in modes() if any(s.name == name for s in load_definition(m).stages))


def load_definition(mode: str) -> stages.Snapshot:
    """モードの文書と、それが呼ぶ工程の文書を読み、検査を通したスナップショットを返す。"""
    if mode not in modes():
        raise WorkflowDefError([f"モード {mode} の定義が無い（あるのは {', '.join(modes())}）"])
    return build(contracts.load_json(f"{MODES_DIR}/{mode}.json"), _stage_docs())


@functools.cache
def _current_optional_inputs(mode: str, load: Callable[[str], stages.Snapshot]) -> dict[str, tuple[str, ...]]:
    """モード `mode` の今の定義（`load` で読む）の、工程ごとの任意の入力（工程の名前 → キー）。モードの定義が無ければ空。

    `load` をキーに含めるので、定義の読み方を差し替えたときに、前の読み方で覚えた値を返さない。"""
    if mode not in modes():
        return {}
    return {s.name: s.optional_inputs for s in load(mode).stages}


def with_current_optional_inputs(snap: stages.Snapshot) -> stages.Snapshot:
    """保存した定義の工程に、同じモードの今の定義が後から足した任意の入力を補う（#4972）。

    工程の入力は保存した定義のキーだけを文脈から取るので、更新の後に足した任意の入力（工程「実装」の `run` など）は、
    更新より前に作ったステートマシンに届かない。任意の入力は文脈に無ければ読まないので、補っても振る舞いは変わらない。"""
    current = _current_optional_inputs(snap.mode, load_definition)
    rows = []
    for s in snap.stages:
        added = tuple(k for k in (current[s.name] if s.name in current else ()) if k not in s.optional_inputs)
        rows.append(dataclasses.replace(s, optional_inputs=(*s.optional_inputs, *added)) if added else s)
    return dataclasses.replace(snap, stages=tuple(rows))


def stage_io(name: str) -> stages.StageDef:
    """工程の文書 `name`（`stages/<name>.json`）の入力の規則だけを持つ定義（ステップを持たない）。

    入力の規則（`metadata.ndf.inputs` と入力の規約の参照）はモードに依らないので、モードを読まずに作る（#3959 の `_env_inputs`）。
    """
    doc = contracts.load_json(f"{STAGES_DIR}/{name}.json")
    meta = _ndf_meta(doc)
    return stages.StageDef(
        id=doc["document"]["name"],
        name=meta["stage"],
        phase=meta.get("phase"),
        steps=(),
        inputs=tuple(meta["inputs"]) if "inputs" in meta else (),
        optional_inputs=tuple(meta["optional_inputs"]) if "optional_inputs" in meta else (),
        input_ref=_endpoint(doc, "input"),
    )


def mode_heights() -> dict[str, int]:
    """モード → 高さ。範囲の変更でモードを下げる操作を断るのに使う。"""
    return {m: _ndf_meta(contracts.load_json(f"{MODES_DIR}/{m}.json"))["height"] for m in modes()}


# --- 出力の足りない承認の読み方と失敗の理由（#4513 の決定 4） ---------------------------------------------------------

# 承認の回答を経て終わったプランの結果の metrics で、判断を求めて止まったときの要約を載せるキー（#4513）
WAITED = "waited"


def answered_gap_detail(names: Sequence[str], waited: str) -> str:
    """出力の足りない承認の失敗の理由。足りない値の名前・判断を求めたステップの要約・次の操作を 1 つの文にする。"""
    return (
        f"足りない出力: {', '.join(names)}。判断を求めたステップの要約: {waited or '（要約なし）'}。"
        "次の操作: 足りない値を返せる状態にしてから、ndf progress retry <ID> <工程> --reason <理由> で工程を打ち直す"
    )


def gap_failure_detail(reports: Iterable[Mapping[str, Any]], missing: Callable[[], Sequence[str]], fallback: str) -> str:
    """出力が規約に合わない失敗の理由。結果の並び `reports` に承認の回答を経た結果（`metrics.waited`）があり、
    足りない値の名前（`missing` が返す。承認の回答を経たときだけ求める）があれば `answered_gap_detail`、ほかは `fallback`（#4513）。"""
    waited = next((w for rep in reports if (w := waited_of(rep)) is not None), None)
    if waited is None:
        return fallback
    names = missing()
    return answered_gap_detail(names, waited) if names else fallback


def waited_of(report: Mapping[str, Any]) -> Optional[str]:
    """承認の回答を経て終わった結果の `metrics.waited`（判断を求めて止まったときの要約）。無ければ None。"""
    metrics = report.get("metrics")
    got = metrics.get(WAITED) if isinstance(metrics, dict) else None
    return got if isinstance(got, str) else None


def gate_summary_of(done: Optional[Mapping[str, Any]]) -> str:
    """承認ゲートで止まった回の結果の要約（止まったステップの要約を含む）。無ければ空。"""
    got = done.get("summary") if done is not None else None
    return got if isinstance(got, str) else ""


def waited_missing(done: Optional[Mapping[str, Any]]) -> list[str]:
    """承認ゲートで止まった回の結果の `metrics.missing_outputs`（判断を求めたステップ自身の欠け）。無ければ空。"""
    metrics = done.get("metrics") if done is not None else None
    got = metrics.get(result.MISSING_OUTPUTS) if isinstance(metrics, dict) else None
    return [str(n) for n in got] if isinstance(got, list) else []
