"""工程の呼び出しと結果の型、結果の組み立て、プランの実行の記録の読み取り（`ndf.progress.invoke` が使う）。"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Optional

from ndf import contracts
from ndf.contracts import internal, result, worker_paths
from ndf.contracts.worker_kinds import CHANGE_REQUEST_KEY, Recorded
from ndf.core import durable, route
from ndf.core.plan import files as plan_files
from ndf.core.plan import runner as plan_runner
from ndf.progress import definition, stages

# 作業を呼ばず承認ゲートの回答を待つ作業種別
LISTEN = "listen"


def _no_released() -> Optional[Recorded]:
    """記録済みの値を読まない呼び出しの既定（工程の外の呼び出しとテスト）。"""
    return None


@dataclass(frozen=True)
class SprintPlan:
    """単位ごとに流す工程が読む、スプリントの保存した状態（#3702 の決定 10・11）。ステートマシンを持たない呼び出しは既定のまま。"""

    # 分け方の承認が要るか（`design_record.required`）
    required: bool = False
    # 承認の記録（`design_record.approved_of`）。承認が要らないか、取れなければ None
    record: Optional[Mapping[str, Any]] = None
    # 承認の記録と、読み元（`units_files.Tree`）の中身の比較（`design_record.mismatches` の `Compared`）。記録が無ければ None
    differences: Optional[Callable[[Any], Any]] = None
    # 実装計画を省いた課題（文脈の `plan_omitted`）
    omitted: tuple[int, ...] = ()
    # 保存した定義がこの変更より後のものか（工程の `optional_inputs` に `plan_omitted` がある）
    new_definition: bool = False
    # ステートマシンの作業の保存先（承認した文書を送るコミットの記録 `design-sync.json` を持つ）
    work_root: Optional[Path] = None
    # 単位の起動の記録を書く関数（`units_guard.record_launch`。`(branch, base, *, issues, unit_file)`）。承認の記録が無ければ None
    launched: Optional[Callable[..., None]] = None


@dataclass(frozen=True)
class StageRun:
    """ステップ 1 つの呼び出し。`name` は呼ぶプラン・Skill の名前（script は argv の先頭）。"""

    kind: str
    name: str
    inputs: dict[str, Any]
    outputs: tuple[str, ...]
    range: str
    step: str
    args: dict[str, Any] = field(default_factory=dict)
    # 変更要求の指摘の本文（承認ゲートの request_changes の回答）。作業へは保存先の指摘ファイル（`write_change_request`）か質問の末尾で渡す
    notes: Optional[str] = None
    # 行の打ち直し（conductor の retry）の回数と、方針による自動の打ち直しか。プランはどちらでも新しい回を始める（`plan_attempt`）
    retries: int = 0
    again: bool = False
    # 工程の id（工程の定義の `id`）。レビューの起動へ渡す区分の名前の頭になる（`pool_values`）
    stage_id: str = ""
    # 工程の世代（承認ゲートの request_changes の回答と開き直しで 1 つ上がる）。区分の名前に入れる（`pool_values`）
    generation: int = 0
    # このステップを未了へ戻した回数（読み手役が文書を直してレビューへ戻した回数）。区分の名前に入れる（`pool_values`）
    resets: int = 0
    # 同じ工程の承認ゲートの最新の承認の回答が見た対象（事象の `seen`。`gate.Target.as_dict` の形）。無ければ None（#4409）
    approved: Optional[dict[str, Any]] = None
    # 工程が承認ゲートを持つか（light の設計のように持たない工程のマージは、承認をデプロイへ先送りする。#4409）
    gated: bool = False
    # 記録済みの値（まとめたリリースでオーガナイザーが記録した値）を読む関数。リリースの識別子を使うプランだけが呼ぶ（#4513）
    released: Callable[[], Optional[Recorded]] = field(default=_no_released, compare=False)
    # 利用者が公開を承認したコミット（`run_failed.published_of`）。push のステップと fix-push が、取り消されたものを送らない（#4987）
    published: tuple[str, ...] = ()
    # 以下は工程を単位ごとに流すための欄（#4369）。既定のままの呼び出しは、欄が無いときと同じに動く
    # 工程の定義の `per_unit`
    per_unit: bool = False
    # 出所の表（`invoke.FILL_SOURCES`）と工程の入力より先に置く差し込みの値
    overrides: Mapping[str, route.Value] = field(default_factory=dict)
    # `route.templates()` の `name` の代わりに描画するテンプレート
    template: Optional[route.Template] = None
    # プランの子の環境へ足す変数
    env_extra: Mapping[str, str] = field(default_factory=dict)
    # 前の回の開始点が無いときの `--from`
    start: Optional[str] = None
    # 単位ごとに流す工程だけが持つ、スプリントの保存した状態（#3702）
    sprint: Optional[SprintPlan] = None

    def plain(self) -> StageRun:
        """単位に分けない呼び出し。入力の `branch` は除く（残すと差し込みの `branch` になり、作業場所の今のブランチを使わない）。"""
        return replace(self, per_unit=False, inputs={k: v for k, v in self.inputs.items() if k != "branch"})

    @property
    def pool_args(self) -> tuple[str, ...]:
        """レビューの起動へ渡す区分の引数列 `("--round-pool", <区分の名前>)`。工程から組まない実行（区分の名前が空）は空。"""
        name = pool_name(self)
        return (POOL_FLAG, name) if name else ()

    def env(self, extra: Mapping[str, str]) -> dict[str, str]:
        return {**os.environ, **extra}


@dataclass(frozen=True)
class StageResult:
    """作業の結果。`report` は結果 JSON、`outputs` は工程の定義が書くと定義したキーだけの値。"""

    report: dict[str, Any]
    outputs: dict[str, Any]
    warnings: tuple[str, ...] = ()

    @property
    def status(self) -> str:
        return str(self.report["status"])

    @property
    def cause(self) -> Optional[dict[str, Any]]:
        held = self.report["cause"] if "cause" in self.report else None
        return held if isinstance(held, dict) else None


class UnitsStopped(Exception):
    """工程を単位ごとに流せずに止める。`kind` は停止理由の語、`detail` は理由の文、`items` は結果 JSON の項目、
    `retry_after` は打ち直してよくなるまでの秒（止まった作業が返したもの。無ければ None）。"""

    def __init__(self, kind: str, detail: str, items: Sequence[Mapping[str, Any]] = (), *, retry_after: Optional[float] = None) -> None:
        super().__init__(detail)
        self.kind = kind
        self.detail = detail
        self.items = [dict(i) for i in items]
        self.retry_after = retry_after


# --- 承認した対象 ---------------------------------------------------------------------------------


def recorded_review(run: StageRun) -> Optional[Mapping[str, Any]]:
    """承認の回答の記録が持つ、レビューした対象。無ければ None。"""
    record = None if run.approved is None else run.approved.get("design_target")
    review = record.get("review") if isinstance(record, dict) else None
    return review if isinstance(review, dict) else None


def approved_target(t: route.Template, run: StageRun) -> dict[str, route.Value]:
    """同じ工程の承認ゲートの最新の承認の回答から取る、承認した対象の差し込み。

    `approved_pr` を持つテンプレート（設計の PR のマージ。#3702）は承認の記録のレビューした対象を使う（記録の無い回答は、
    `template_values` が先に approval_stale で止める）。ほかは回答が見た HEAD とマージ先である。無い値は空文字で、
    `ndf ci merge` が断る（旧版の回答は approval_stale で止め、承認ゲートが質問し直す。#4409）。
    """
    seen: Mapping[str, Any] = run.approved if run.approved is not None else {}
    if "approved_pr" in t.params:
        review = recorded_review(run)
        seen = review if review is not None else {}
    held = {
        "approved_repo": seen.get("repo"),
        "approved_pr": seen.get("pr"),
        "approved_head": seen.get("head"),
        "approved_base": seen.get("base"),
    }
    return {name: str(v) if isinstance(v, (str, int)) else "" for name, v in held.items() if name in t.params}


# --- 工程「ドキュメントレビュー」の設計の PR のレビュー（#3702） ------------------------------------

# レビューの起動が読む足すべき内容のファイル（プランの実行の保存先の下）
FINDINGS_FILE = "findings.json"
# 変更要求の指摘に添える扱い。ほかの足すべき内容と違い、理由を添えた見送りだけで収束させない
CHANGE_REQUEST = "利用者の変更要求である。反映して直したと記録する。反映できないときは、区分 `needs_user` の見送りにして理由を書く"


def findings_values(t: route.Template) -> dict[str, route.Value]:
    """工程から組むプランの `{{findings}}`: `write_findings` が書くファイルを渡す引数。単発のプランは既定の空で、渡さない。"""
    return {"findings": ["--findings", f"{{state_dir}}/{FINDINGS_FILE}"]} if "findings" in t.params else {}


def write_findings(template: str, run: StageRun, wd: worker_paths.WorkDir) -> None:
    """設計の PR のレビューに渡す足すべき内容（変更要求の指摘。無ければ空）を、保存先 `wd` へ打ち直しのたびに書き直す。

    テンプレートの名前は、レビューした対象を出すステップの id と同じである。
    """
    if template != stages.CARRIED_STEPS[stages.REVIEWED_KEY]:
        return
    items = [] if run.notes is None else [{"id": "change-request", "text": f"{run.notes.rstrip()}\n\n{CHANGE_REQUEST}"}]
    worker_paths.write_file(wd, FINDINGS_FILE, json.dumps({"items": items}, ensure_ascii=False) + "\n", owner_only=True)


# 変更要求の指摘を書く、プランの実行の保存先（`values.json` と同じ場所）のファイルの名前（#4431）
CHANGE_REQUEST_FILE = "change-request.md"


def change_request_inputs(run: StageRun, work_dir: Path) -> dict[str, str]:
    """変更要求の指摘があれば、指摘ファイルのパスを工程の入力 `change_request` として返す。無ければ空。

    保存先は世代ごとに変わる（`<工程の id>/<ステップの id>-g<世代>`）ので、入力は世代ごとに組めば足りる。
    """
    return {} if run.notes is None else {CHANGE_REQUEST_KEY: str(work_dir / CHANGE_REQUEST_FILE)}


def write_change_request(run: StageRun, wd: worker_paths.WorkDir) -> None:
    """変更要求の指摘の本文を、保存先 `wd` の `change-request.md` へ実行のたびに書き直す。指摘が無ければ前の試行のファイルを消す。

    世代を変えない再実行（`ndf progress retry`）で、前の試行の指摘が残って指摘と見える文書にならないようにする。
    指摘は秘密を含みうるので、既存のファイルのアクセス権を引き継がず、所有者だけが読めるファイルにする（`write_findings` も同じ）。
    """
    if run.notes is None:
        worker_paths.remove_file(wd, CHANGE_REQUEST_FILE)
        return
    worker_paths.write_file(wd, CHANGE_REQUEST_FILE, run.notes, owner_only=True)


def require_reviewed(run: StageRun, got: StageResult, tool: str) -> StageResult:
    """設計の PR のレビューのステップが終わったのに出力 `reviewed` が無いか null なら、`approval_stale` の停止に変える。

    停止の理由に、最後に動いたレビューが返した理由を載せる。最初のレビューの値は直す前の head を指すので補わない（#4987）。"""
    outputs = got.report.get("outputs")
    held = outputs.get(stages.REVIEWED_KEY) if isinstance(outputs, dict) else None
    if run.step != stages.CARRIED_STEPS[stages.REVIEWED_KEY] or got.status != result.OK or held:
        return got
    reason = outputs.get(result.REVIEWED_REASON) if isinstance(outputs, dict) else None
    detail = "設計の PR のレビューの結果に、レビューした対象（outputs.reviewed）が無い: " + (
        reason if isinstance(reason, str) and reason else "再レビューが理由を返さなかった"
    )
    return StageResult(result.stopped(tool, plan_runner.APPROVAL_STALE, detail), {})


# レビューの起動へ区分の名前を渡す引数（`StageRun.pool_args`）
POOL_FLAG = "--round-pool"


def pool_name(run: StageRun) -> str:
    """ラウンドを数える区分の名前 `<工程の id>.g<世代>.r<戻し回数>`（#5042 の決定 4）。工程から組まない実行（工程の id が空）は空。"""
    return f"{run.stage_id}.g{run.generation}.r{run.resets}" if run.stage_id else ""


def pool_values(run: StageRun, values: Mapping[str, route.Value], *, by_default: bool) -> dict[str, route.Value]:
    """既定のレビューの起動 `{{review}}` の後ろに足す `--round-pool <区分の名前>`（`pool_name`）。

    工程が入り直す（変更要求・開き直し・読み手役の戻し）たびに名前が変わり、新しい区分は通常ラウンドから数える。`--gate-rejections` は
    渡さない（世代は区分の名前が持つ）。足すのは、既定の起動（`by_default`。`route.launch_values` が組んだもの）だけである。
    設定（`workflow.launch.review`）で差し替えた起動は、起動の並びの形から推測せず触らない（設定に `--round-pool` があれば
    それが使われる）。単位の経路の起動は `units_invoke` が既定のときに足す。
    """
    review = values.get("review")
    pool = run.pool_args
    if not by_default or not pool or not isinstance(review, list):
        return {}
    return {"review": [*review, *pool]}


def published_values(t: route.Template, run: StageRun) -> dict[str, route.Value]:
    """差し込み `published_commits`（承認して公開したコミットがある工程だけ。#4987）。"""
    return {"published_commits": list(run.published)} if "published_commits" in t.params and run.published else {}


# --- 作業の結果 ----------------------------------------------------------------------------


def value_errors(values: Mapping[str, Any]) -> list[str]:
    """文脈のキーと値の組を、スプリントの文脈のスキーマで確かめた誤り（3364-7）。"""
    return [f"文脈の値: {e}" for e in contracts.schema_errors(dict(values), definition.CONTEXT)]


def bad_report(run: StageRun, detail: str) -> StageResult:
    out = result.stopped(_tool(run), "bad_report", f"作業 {run.kind} {run.name} が結果 JSON を返さない: {detail}")
    return StageResult(out, {})


def _tool(run: StageRun) -> str:
    return __package__.rpartition(".")[2] if run.kind == LISTEN else run.kind


def finished(run: StageRun, report: dict[str, Any]) -> StageResult:
    """結果 JSON から、定義したキーだけの出力を取る。設定に無いキーは捨てて `warnings` に載せる。"""
    given = report["outputs"] if isinstance(report.get("outputs"), dict) else {}
    given = {k: v for k, v in given.items() if k != "checked"}  # 設計の検査の使い回しの値は工程へ渡さない（#4987）
    kept, dropped = stages.keep_declared(run.outputs, given)
    warnings = tuple(f"工程の定義の outputs に無いキーを捨てた: {k}" for k in dropped)
    # 要求仕様書はパスの並び（result.schema.json）で返り、工程の終わりに `requirements_stage.checked_output` が照らして組にする
    errs = value_errors({k: v for k, v in kept.items() if k != internal.REQUIREMENTS_DOCS})
    if errs:
        return bad_report(run, "; ".join(errs))
    return StageResult(report, kept, warnings)


# --- プランの実行の記録 ---------------------------------------------------------------------


def read_report(stdout: str) -> Optional[dict[str, Any]]:
    """標準出力の最後の空でない行の結果 JSON（新しいバージョンなら代わりの `stopped`。`result.received`）。読めないか形が違えば None。"""
    return result.last_line(stdout)


def previous(work_dir: Path, pair: Optional[Any] = None) -> tuple[Optional[dict[str, Any]], Optional[dict[str, Any]]]:
    """保存先の前の回の記録（`run.json`）と、その回の結果のバックアップ（終わっていなければ None。新しいバージョンなら `InternalError`）。"""
    record = plan_files.read_json(work_dir / plan_runner.RUN_FILE)
    if record is None:
        return None, None
    return record, plan_runner.stored_result(work_dir, durable.run_name(record["key"]), pair)


def from_of(command: Any) -> Optional[str]:
    """結果のコマンド（`next`・`routes` の値）の `--from` の値。無ければ None。"""
    argv = command["argv"] if isinstance(command, dict) and isinstance(command.get("argv"), list) else []
    return str(argv[argv.index("--from") + 1]) if "--from" in argv[:-1] else None
