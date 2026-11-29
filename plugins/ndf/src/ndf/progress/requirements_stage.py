"""文脈の `run` と、要求と受け入れ条件の工程の出力の記録（#4735 の決定 2・3・4）。

`run` は 1 回の作業（ステートマシン）を指す 12 桁の値で、受け入れ条件の確認の表を実行ごとに分けるのに使う。
新しいステートマシンは ID の SHA-256 の先頭 12 桁を文脈に持ち、`--carry` は引き継ぎ元の値をコピーする。
値を持たない旧いステートマシンは、読むときに ID から同じ式で導く。

要求の工程の作業（worker）は要求仕様書のパスの一覧を返す。工程の出力を照らすところ（工程を流すプラン・
`ndf progress new --requirements`・`finish`・`check`）は、規約で照らす前に `checked_output` を通す。対象の Issue ごとにパスがあることを
確かめ、メインディレクトリ（設計の決定 3 の書き先）のファイルを読み、パスと内容の SHA-256 の組にする。担当はハッシュを書かない。
変換の前は `outputs` だけを入力の規約（`workflow/stage-io.schema.json` の `requirements-given-outputs`。要求仕様書のパスの文字列の並び）で、
変換した後の出力の全体は工程の出力の規約（`stage-out`。パスと SHA-256 の組）で照らす。共通の項目（`steps`・`summary`）は後者だけが照らす。
"""

from __future__ import annotations

import functools
import hashlib
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.adapters.git import Git, GitError
from ndf.contracts import internal
from ndf.adapters import git as git_mod
from ndf.core import issue_docs, requirements_docs
from ndf.core.requirements_decide import DIGEST_CHARS, RequirementsError
from ndf.progress import definition, model, stages
from ndf.progress.settings_roots import settings_root

STAGE = "要求と受け入れ条件"  # 出力に要求仕様書のパスを持つ工程（工程表の行名）
DOCS = internal.REQUIREMENTS_DOCS  # 要求仕様書のパスと SHA-256 の組を持つ文脈のキー
RUN = "run"  # 1 回の作業を指す 12 桁の値を持つ文脈のキー
# 変換の前の outputs の規約（要求仕様書のパスの文字列の並び。SHA-256 は持たない）。steps と summary は変換の後の stage-out だけが照らす
GIVEN = definition.URI_ROOT + "workflow/stage-io.schema.json#/$defs/requirements-given-outputs"


def run_mark(machine_id: str) -> str:
    """ステートマシンの ID から導く文脈の `run`（SHA-256 の先頭 12 桁）。"""
    return hashlib.sha256(machine_id.encode()).hexdigest()[:DIGEST_CHARS]


def context_run(context: Mapping[str, Any], machine_id: str) -> str:
    """文脈の `run`。値を持たない旧いステートマシンは ID から導く。"""
    found = context.get(RUN)
    return found if isinstance(found, str) else run_mark(machine_id)


@functools.cache
def requirements_root(cwd: Path) -> Path:
    """`cwd` のリポジトリのメインディレクトリ。求められなければ `GitError`。

    メインディレクトリから打てば `--show-toplevel` の位置（`settings_root`。`roots_once` の中なら設定を読む経路と 1 回の起動を共有する）を使う。
    linked worktree から打てば、`.git` が同じ共通管理ディレクトリを指すと確かめた候補を使う（`ndf.adapters.git.main_of` と同じ判定）。候補は共通管理ディレクトリの親で、
    サブモジュールのようにそれが当たらないときだけ `core.worktree` を読む。`git worktree list` の先頭は共通管理ディレクトリから `/.git` を
    除いた値なので、`--separate-git-dir` やサブモジュールではメインディレクトリを指さない（一覧は取らない）。同じ `cwd` には 1 プロセスで 1 回だけ求める。
    """
    top = settings_root(cwd)
    found = git_mod.layout_of(top)
    if found is None:
        raise GitError(f"{top} の Git 管理領域を読めない")
    if found.gitdir == found.common:
        return top
    if git_mod.owned(found.common.parent, found.common):
        return found.common.parent
    # サブモジュールなどの linked worktree だけ、メインディレクトリの位置を共通管理ディレクトリの設定から読む（起動 1 回）
    done = Git(cwd).attempt("config", "--file", str(found.common / "config"), "--get", "core.worktree")
    if done.returncode == 0 and done.stdout.strip():
        candidate = Path(os.path.realpath(found.common / done.stdout.strip()))
        if git_mod.owned(candidate, found.common):
            return candidate
    raise GitError(f"{cwd} のメインディレクトリを、同じ Git 管理領域 {found.common} に属すると確かめられない")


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


def converted(stage: stages.StageDef, output: Mapping[str, Any], cwd: Path, issues: Sequence[int]) -> tuple[dict[str, Any], list[str]]:
    """工程の出力の `outputs` のうち、要求の工程の `requirements_docs` をパスと SHA-256 の組にしたものと、誤りの一覧。

    `output` は工程の出力の全体（`outputs` が object のもの）。ほかの工程と、キーを持たない出力はそのまま返す（キーの欠けは規約で照らすところが
    取り場所とともに返す）。変換の前に `outputs` だけを入力の規約（`GIVEN`）で照らし、合わなければ変換しない（共通の項目の
    `steps`・`summary` は、変換した後に工程の出力の規約で 1 回だけ照らす）。形の誤り・パスの欠け・読めないファイルは
    誤りを返し、値を空の並びにする（規約で照らすところが同じ誤りを形の違いとして重ねないため）。
    要求仕様書は `cwd` のメインディレクトリ（`requirements_root`）から読み、この工程の出力のときだけ git を打つ。"""
    outputs = output["outputs"]
    if stage.name != STAGE or DOCS not in outputs:
        return dict(outputs), []
    given = definition.validate_io(GIVEN, outputs)
    if given:
        return {**outputs, DOCS: []}, [f"変換の前の outputs（requirements-given-outputs）: {e}" for e in given]
    try:
        root = requirements_root(cwd)
    except (GitError, OSError) as exc:
        return {**outputs, DOCS: []}, [f"{DOCS}: メインディレクトリを求められない: {exc}"]
    try:
        return {**outputs, DOCS: recorded_docs(root, issues, outputs[DOCS])}, []
    except definition.WorkflowDefError as exc:
        return {**outputs, DOCS: []}, exc.errors


def checked_output(
    stage: stages.StageDef, output: Any, cwd: Path, issues: Sequence[int]
) -> tuple[Any, list[str], list[tuple[str, Optional[str]]]]:
    """工程の出力を `converted` に通してから工程の出力の規約で照らし、（照らした出力, 誤り, 欠けたキーと取り場所の組）を返す。

    `cwd` はメインディレクトリを求める位置（リポジトリの中）、`issues` は対象の Issue（どちらも要求の工程のときだけ使う）。"""
    errs: list[str] = []
    if isinstance(output, Mapping) and isinstance(output.get("outputs"), Mapping):
        outputs, errs = converted(stage, output, cwd, issues)
        output = {**output, "outputs": outputs}
    found, missing = definition.check_stage_output(stage, output)
    return output, errs + found, missing


def creation_finish(
    snap: stages.Snapshot, path: str, output: Any, cwd: Path, issues: Sequence[int]
) -> tuple[list[tuple[str, str]], dict[str, Any]]:
    """`--requirements` の出力（`path` から読んだ `output`）を `checked_output` で確かめ、終了のマーカーを付ける工程の一覧と
    文脈へ足す `requirements_docs` を返す。

    その工程を持たないモードでは別の工程へマーカーを付けず、引数の誤りとして断る。"""
    found = [s for s in snap.stages if s.name == STAGE]
    if not found:
        raise definition.WorkflowDefError([f"--requirements: モード {snap.mode} に要求と受け入れ条件の工程が無い"])
    stage = found[0]
    checked, errs, _ = checked_output(stage, output, cwd, issues)
    if errs:
        raise definition.WorkflowDefError([f"{stage.name} の出力が規約に合わない: {e}" for e in errs])
    return [(stage.name, path)], {DOCS: checked["outputs"][DOCS]}


def finish_requirements(
    rev: int, events: list[model.Event], done: model.EventDraft, draft: Optional[model.EventDraft], created: Mapping[str, Any]
) -> list[model.EventDraft]:
    """要求の工程への `finish` が書く事象。未完了なら終了のマーカー（`done`）と出力の記録（`draft`）を書く。

    完了済みなら出力の記録だけを書き、文脈（作成の時点の値 `created` に記録を重ねたもの）が既に同じ値なら何も書かない
    （同じ `finish` の打ち直しで記録を増やさない）。"""
    row = model.fold(events, rev).get(STAGE)
    outputs = [draft] if draft is not None else []
    if row is None or row.state != model.rules()[("sprint", done.kind)].state:
        return [done, *outputs]
    context = stages.compose_context(created, stages.recorded_outputs(events, rev))
    if draft is not None and draft.payload is not None and all(context.get(k) == v for k, v in draft.payload["outputs"].items()):
        return []
    return outputs
