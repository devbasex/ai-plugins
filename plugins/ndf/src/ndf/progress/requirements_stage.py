"""文脈の `run` と、要求と受け入れ条件の工程の出力の記録（#4735 の決定 2・3・4）。

`run` は 1 回の作業（ステートマシン）を指す 12 桁の値で、受け入れ条件の確認の表を実行ごとに分けるのに使う。
新しいステートマシンは ID の SHA-256 の先頭 12 桁を文脈に持ち、`--carry` は引き継ぎ元の値をコピーする。
値を持たない旧いステートマシンは、読むときに ID から同じ式で導く。

要求の工程の出力は要求仕様書のパスの一覧である。出力を文脈へ書くコマンド（`ndf progress new --requirements`・
`ndf progress finish`）が、対象の Issue ごとにパスがあることを確かめ、ファイルを読み、パスと内容の SHA-256 の組にして持つ。
担当はハッシュを書かない。
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.contracts import internal
from ndf.core import issue_docs, requirements_docs
from ndf.core.requirements_decide import DIGEST_CHARS, RequirementsError
from ndf.progress import definition, model, stages

STAGE = "要求と受け入れ条件"  # 出力に要求仕様書のパスを持つ工程（工程表の行名）
DOCS = internal.REQUIREMENTS_DOCS  # 要求仕様書のパスと SHA-256 の組を持つ文脈のキー
RUN = "run"  # 1 回の作業を指す 12 桁の値を持つ文脈のキー


def run_mark(machine_id: str) -> str:
    """ステートマシンの ID から導く文脈の `run`（SHA-256 の先頭 12 桁）。"""
    return hashlib.sha256(machine_id.encode()).hexdigest()[:DIGEST_CHARS]


def context_run(context: Mapping[str, Any], machine_id: str) -> str:
    """文脈の `run`。値を持たない旧いステートマシンは ID から導く。"""
    found = context.get(RUN)
    return found if isinstance(found, str) else run_mark(machine_id)


def _given_paths(value: Any) -> list[str]:
    """出力の `requirements_docs` のパス。記録済みの組（`path` と `sha256`）を渡し直してもパスだけを読む。"""
    items = value if isinstance(value, list) else []
    return [item["path"] if isinstance(item, Mapping) else item for item in items]


def recorded_docs(root: Path, issues: Sequence[int], paths: Sequence[str]) -> list[dict[str, str]]:
    """要求の工程の出力のパスを読み、Issue の順のパスと SHA-256 の組にする。

    対象の Issue の要求仕様書でないパス・対象の Issue のうちパスが無いもの・読めないファイルがあれば
    `WorkflowDefError`（`invalid`。工程の出力の規約の誤りと同じ扱い）で止める。"""
    wanted = list(dict.fromkeys(issue_docs.requirements_path(n) for n in issues))
    errs = [f"{DOCS}: 対象の Issue の要求仕様書でないパス {p}" for p in paths if p not in wanted]
    errs += [f"{DOCS}: 要求仕様書のパスが無い: {p}" for p in wanted if p not in paths]
    if errs:
        raise definition.WorkflowDefError(errs)
    try:
        found = requirements_docs.worktree_candidates(root, frozenset(issues))
    except RequirementsError as exc:
        raise definition.WorkflowDefError([f"{DOCS}: 要求仕様書を読めない: {exc}"]) from None
    unread = [p for p in wanted if p not in found]
    if unread:
        raise definition.WorkflowDefError([f"{DOCS}: 要求仕様書を読めない: {p}" for p in unread])
    return [{"path": p, "sha256": hashlib.sha256(found[p]).hexdigest()} for p in wanted]


def with_docs(outputs: Mapping[str, Any], root: Path, issues: Sequence[int]) -> dict[str, Any]:
    """要求の工程の出力の `requirements_docs` を、パスと SHA-256 の組にした出力。"""
    return {**outputs, DOCS: recorded_docs(root, issues, _given_paths(outputs.get(DOCS)))}


def creation_finish(
    snap: stages.Snapshot, path: str, output: Any, root: Path, issues: Sequence[int]
) -> tuple[list[tuple[str, str]], dict[str, Any]]:
    """`--requirements` の出力（`path` から読んだ `output`）を要求の工程の出力の規約で確かめ、終了のマーカーを付ける工程の一覧と
    文脈へ足す `requirements_docs` を返す。

    その工程を持たないモードでは別の工程へマーカーを付けず、引数の誤りとして断る。"""
    found = [s for s in snap.stages if s.name == STAGE]
    if not found:
        raise definition.WorkflowDefError([f"--requirements: モード {snap.mode} に要求と受け入れ条件の工程が無い"])
    stage = found[0]
    errs = definition.validate_stage_output(stage, output)
    if errs:
        raise definition.WorkflowDefError([f"{stage.name} の出力が規約に合わない: {e}" for e in errs])
    docs = with_docs(output["outputs"], root, issues)[DOCS]
    return [(stage.name, path)], {DOCS: docs}


def finish_requirements(
    rev: int, events: list[model.Event], done: model.EventDraft, draft: Optional[model.EventDraft]
) -> list[model.EventDraft]:
    """要求の工程への `finish` が書く事象。完了済みなら出力の記録（`draft`）だけ、未完了なら終了のマーカー（`done`）も書く。"""
    row = model.fold(events, rev).get(STAGE)
    outputs = [draft] if draft is not None else []
    if row is not None and row.state == model.rules()[("sprint", done.kind)].state:
        return outputs
    return [done, *outputs]
