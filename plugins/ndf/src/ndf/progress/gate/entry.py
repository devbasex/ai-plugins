"""サブコマンド `ndf answer`（`main`）と `ndf progress`（`progress_main`）のエントリポイント（`ndf.progress.gate` の部品）。

ndf answer <ステートマシン> --gate <質問の id> --result <回答> --reason <理由> --by <回答した者> --key <冪等のキー>
           [--notes <指摘ファイル>] [--head <見た head の SHA>] [--material-sha256 <見た承認資料の sha256>]
           [--body-sha256 <見た PR の本文の sha256>] [--title-sha256 <見た PR の題の sha256>]
           [--presentation <見た資料の提示の識別子>]
           [--drop <課題の番号>...]
           [--require-presented]   # 提示した質問の routes が持つ値がそろっていなければ断る（ndf lanes answer が付ける）
ndf answer ask [--gate design|release]   # プランの中の承認ゲート（テンプレートの {{gate}}）。回答を待つ結果 JSON を返す
ndf answer list <ステートマシン>                 # 書いた回答（選択肢・指摘・理由・回答した者・時刻）を古い順に返す
ndf answer head <ステートマシン> [--gate release] # 承認で見た PR の head（マージの側が --expect-head へ渡して照らす。#2147）
ndf answer work --state-dir <保存先> [--cwd <作業場所>] <作業名>
                                         # 起動指示を <保存先>/<作業名>.prompt.md へ書いてから ndf worker run へ置き換わる。
                                         # 材料は工程か ndf plan next が書いた <保存先>/values.json から取り、--cwd を省くと作業の定義の cwd で動く
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import shlex
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from functools import partial
from pathlib import Path
from string import Template
from types import MappingProxyType
from typing import Any, NamedTuple, Optional

from ndf import contracts, identity
from ndf.adapters import claude_choice
from ndf.adapters.git import Git, GitError
from ndf.adapters.github import GitHub
from ndf.contracts import causes, internal, result, worker_paths
from ndf.contracts.worker_kinds import (
    DELIVERY,
    PRODUCT_VERSION,
    InputNote,
    Recorded,
    input_notes,
    kind_gaps,
    kind_values,
    released_of,
    values_in,
    work_dir_of,
    work_kinds,
)
from ndf.core import branch_strategy, merge_approval, places, route
from ndf.progress import carry, command, invoke, model, reopening, requirements_stage, run, stages, store, units_cli
from ndf.progress.gate import carrying
from ndf.progress.gate.answering import (
    Answer,
    Observe,
    Outward,
    Post,
    answer,
    github_observe,
    github_post,
    lane_env,
    no_post,
    shared_hub,
)
from ndf.progress.gate.asking import (
    DESIGN_GATE,
    RELEASE_GATE,
    TOOL,
    Question,
    Target,
    busy_result,
    gate_result,
    judged_elsewhere,
    material_path,
    present_material,
    question,
    gate_summary,
    read_presented,
    showing,
    waiting,
    with_presented_pr,
)
from ndf.progress.gate import delivery_check, design, finishing, mvv_trail
from ndf.progress.gate.rechecking import Recheck, git_docs_only, recheck, reread, standing, verifier
from ndf.progress.gate.records import answers, approved_head
from ndf.progress.gate.release import request_release, take_reply
from ndf.progress.gate.targets import TargetReader
from ndf.progress.plan import external
from ndf.progress.records import github_records, sync_records


class Carried(Exception):
    """流し直した設計承認ゲートが、会話で受けた回答を引き継いで回答を記録した（`present` が上げ、`_progress` が続きを流す）。"""

    def __init__(self, summary: str) -> None:
        super().__init__(summary)
        self.summary = summary


# 会話の回答を引き継ぐ口（質問を渡し、回答を記録したら回答の要約、しなければ None）
Take = Callable[[Question], Optional[str]]


class Presenting(NamedTuple):
    """`present` の振る舞いの指定。`again` は打った操作と引き継ぐ引数、`take` は会話の回答を引き継ぐ口（無ければ引き継がない）。"""

    again: Sequence[str] = ("next",)
    take: Optional[Take] = None


def stale_hint(st: store.Store, v: run.View, m: run.Move, out: dict[str, Any], cwd: Path, observe: Observe) -> dict[str, Any]:
    """`approval_stale` で止まった工程の結果に、会話で受けた回答を書くファイルの場所と、今の対象で組んだ質問の文・承認資料を足す。

    会話のセッションは、利用者へこの質問の文と資料を見せ、回答を受けたら `carry_path` へ会話の回答を書く（書き方は development-workflow の
    production-merge.md）。ファイルへ写す対象の値は `metrics.carry` にキー名のまま置く。読み込み済みの会話の回答のファイルが残っていれば
    消す（`retry --carry` が消せなかった分）。設計承認ゲートの工程だけが対象で、ほかは結果のままにする。MVV 判定がゲートを省いた工程も
    結果のままにする（流し直しで判定を打ち直すので、利用者に問わない）。残っている MVV 判定が今の対象と違う工程も質問と資料を足さない
    （判定の載らない資料で回答を受けない。流し直しで判定を打ち直し、省けなければ承認ゲートがその判定を載せて質問する）。"""
    assert m.stage is not None
    gate = next((s for s in m.stage.steps if s.kind == stages.GATE_KIND and s.gate == DESIGN_GATE), None)
    outputs: dict[str, Any] = {"carry_path": str(run.carry_path(st.root, v.machine_id))}
    file = Path(outputs["carry_path"])
    data, sha, _why = carry.read(file)
    held = carrying.live_carry(v, m.stage.name)
    if file.exists() and held is not None and held[1] == sha:
        file.unlink(missing_ok=True)
    if gate is None:
        return out
    prog = run.step_progress(v, m.stage.name)
    if gate.id not in prog.held and model.mvv_skip(prog.done, m.stage.mvv_before(gate.id), gate.gate) is not None:
        return out
    try:
        repo: Optional[str] = Git(cwd).remote_repo()
    except GitError:
        repo = None
    try:
        preview = question(v, replace(m, action=run.Action.GATE, step=gate, progress=run.step_progress(v, m.stage.name)), repo=repo)
        seen = observe(preview)
        asked = replace(preview, target=replace(seen, material=None))
        if judged_elsewhere(v, asked):
            why = "残っている MVV 判定が今の対象と違うので、会話では回答を受けず、routes の retry と next で判定を打ち直す（省けなければ承認ゲートが質問する）"
            return {**out, "summary": f"{out['summary']}。{why}"}
        path, material_sha, _held = present_material(st.root, v, asked, private=st.private)
    except (model.Refused, OSError) as exc:
        return command.with_warnings(out, after=[f"今の対象で質問と資料を組めなかった: {exc}"])
    outputs.update({"carry_question": gate_summary(asked), "carry_material_path": str(path), "carry_material_sha256": material_sha})
    t = asked.target
    copied = {"repo": t.repo, "pr": t.pr, "base": t.base, "head": t.head, "question": gate_summary(asked)}
    out = {
        **out,
        "outputs": {**(out["outputs"] if isinstance(out.get("outputs"), dict) else {}), **outputs},
        "metrics": {**out["metrics"], "carry": {**copied, model.MATERIAL_KEY: material_sha}},
    }
    if data is not None:
        out["summary"] = f"{out['summary']}。会話で受けた回答のファイルがあるので、質問し直さずに routes の retry を打つ"
    else:
        out["summary"] = (
            f"{out['summary']}。利用者が会話で回答するときは、outputs の carry_question と承認資料を見せ、回答を outputs.carry_path へ"
            "書いてから routes の retry を打つ（書き方は development-workflow の production-merge.md の「設計 PR の回答を会話で受けたとき」）"
        )
    return out


def present(
    st: store.Store,
    machine_id: str,
    cwd: Path,
    out: dict[str, Any],
    observe: Observe,
    how: Presenting = Presenting(),
) -> dict[str, Any]:
    """`ndf progress` の結果（next・wait・work）が承認ゲート（`ndf.listen`）の待ちなら、質問・承認資料・回答ごとのルートの結果に
    差し替える。リリース承認ゲートならレーンのリリースのリクエストも出す（`request_release`）。

    提示の書き換えとリクエストの発行は `showing` の中で行う。`showing` が書かなければ、質問を作らずに
    `ndf progress <again の先頭> <ID> <again の残り>` を案内する（`busy_result`）。`how.again` は打った操作と引き継ぐ引数で、
    `reread` だけは `wait`。

    `approval_stale` で止まった結果には、会話で受けた回答を書くファイルの場所と、今の対象の質問の文・承認資料を足す（`stale_hint`）。
    `how.take` があれば、質問と資料を組んだ後・回答を待つ前に、会話で受けた回答を引き継ぐ（記録したら `Carried` を上げる）。"""
    v = run.read(st, machine_id)
    m = run.decide(v)
    if m.action == run.Action.FAILED and m.stage is not None and out["status"] == result.STOPPED:
        kind = causes.kind_of(out.get("cause"))
        return stale_hint(st, v, m, out, cwd, observe) if kind == run.APPROVAL_STALE else out
    if out["status"] != result.GATE or m.action != run.Action.GATE or m.step is None or not invoke.is_listen(m.step):
        return out
    try:
        repo: Optional[str] = Git(cwd).remote_repo()
    except GitError:
        repo = None
    asked = with_presented_pr(st.root, question(v, m, repo=repo))
    metrics = dict(out["metrics"]) if isinstance(out.get("metrics"), dict) else {}
    warned = list(out["warnings"]) if "warnings" in out else []

    def current(q: Question) -> Target:
        # 承認の記録が読んだ対象の PR に当てられなければ、資料を書く前に工程の先頭へ戻す（#3702）
        seen = observe(q)
        why = design.outdated(v, q, seen)
        if why is not None:
            raise _Outdated(why)
        return seen

    try:
        with showing(st, v, asked, current) as shown:
            if shown is None:
                again = how.again
                return command.with_warnings(busy_result(machine_id, cwd, again[0], machine_id, *again[1:]), before=warned)
            q, path = shown
            taken = how.take(q) if how.take is not None else None
            if taken is not None:
                raise Carried(taken)
            try:
                sent = request_release(st, v, q, os.environ)
            except (model.Refused, external.ExchangeError, OSError) as exc:
                sent, warned = None, [*warned, f"リリースのリクエストを出せなかった（人が ndf answer で回答する）: {exc}"]
    except _Outdated as exc:
        return _restart(st, v, asked, out, exc.why)
    if sent is not None:
        metrics["release_request"] = sent
    return command.with_warnings(gate_result(q, metrics, path), before=warned)


class _Outdated(Exception):
    """承認ゲートの質問の記録が、読んだ対象の PR に当てられない（`why` は理由）。資料を書かずに工程の先頭へ戻す。"""

    def __init__(self, why: str) -> None:
        super().__init__(why)
        self.why = why


def _restart(st: store.Store, v: run.View, q: Question, out: Mapping[str, Any], why: str) -> dict[str, Any]:
    """承認の記録が今の PR に当てられないので、資料を出さずに工程の先頭へ戻し、`ndf progress next` を案内する（#3702）。

    読んだ後に待ちが変わっていれば何も書かない。"""

    def build(now: run.View) -> list[model.EventDraft]:
        held = waiting(now)
        return design.reset(now, held, why) if held is not None and held.id == q.id else []

    run.append(st, v.machine_id, build)
    summary = f"{why}。承認資料は出さず、{design.RESTARTED}"
    got = result.result(TOOL, result.OK, summary, metrics=out.get("metrics"), next=result.command("progress", "next", v.machine_id))
    return command.with_warnings(got, before=list(out["warnings"]) if "warnings" in out else [])


# --- サブコマンド ndf answer ----------------------------------------------------------------------------


def ask(gate: Optional[str]) -> dict[str, Any]:
    """プランの中の承認ゲート（テンプレートの `{{gate}}`）: 回答を待つ結果 JSON。回答はプランのルートが受ける。

    回答の語（routes のキー）だけを返し、値は null（このステップは何も打たない）にする。このステップはステートマシンと工程を
    知らず、回答を書くコマンドはプランの実行（`ndf plan next ... --answer`）と工程の流れ（`ndf progress answer
    <ステートマシン> <工程>`）がそれぞれ自分の routes で組むためである。"""
    if gate is not None and gate not in model.table()["gates"]:
        raise model.Refused(f"承認ゲートの区分 {gate} は無い（{', '.join(model.table()['gates'])}）")
    label = model.gate_label(gate) if gate else "プランの中の承認ゲート"
    out: dict[str, Any] = {a: None for a in (run.APPROVED, run.REJECTED)}
    return result.result(TOOL, result.GATE, f"{label}の回答を待つ", metrics={"gate": {"kind": gate, "label": label}}, routes=out)


log = logging.getLogger(__name__)

# 起動指示の共通のテンプレート（コントラクトの保存先からの相対パス）。読む Skill と手順の抜粋はプラグインの根から引く
PROMPT_FILE = "worker/prompt.md"


class WorkUnready(Exception):
    """worker を起動する前に足りないもの（差し込みの値を渡す `values.json` が無い・読めない）。"""


def _known(kind: str) -> dict[str, Any]:
    """作業の定義（`contracts/worker/kinds.json`）の 1 件。定義に無い名前は `model.Refused`（`invalid`）。"""
    # 受ける作業名は作業の定義のキーだけ（テンプレートの `["{{worker}}", "<作業名>"]` の末尾）
    if kind not in work_kinds():
        raise model.Refused(f"作業名 {kind} はテンプレートの作業名（{', '.join(work_kinds())}）のどれでもない")
    return work_kinds()[kind]


def _shown(value: Any) -> str:
    """起動指示の入力の欄に載せる字面。JSON の値にし、値の中の改行や見出しが作業の指示の行にならないようにする。"""
    return json.dumps(value, ensure_ascii=False)


def _inputs_of(kind: str, saved: Mapping[str, Any], notes: Sequence[InputNote] = ()) -> str:
    """作業が読む値（`kinds.json` の `inputs`）を 1 行 1 件で並べる。欠けは呼び手が `kind_gaps` で先に確かめる。

    入力に値があるときだけ効く指示（`notes`。作業の定義の `when_input`）は、その入力の行の直後に 1 行で足す。指示は作業の定義に
    書いた文なので、値と違って文字列リテラルにしない。
    """
    got = kind_values(kind, saved["values"], saved["inputs"])
    said = {n.name: n.note for n in notes}
    lines: list[str] = []
    for name, value in got.items():
        lines.append(f"- {name}: {_shown(value)}")
        if name in said:
            lines.append(said[name])
    return "\n".join(lines)


def _skills_of(kind: str) -> str:
    """読む Skill の名前と `SKILL.md` の絶対パス（無ければ「無し」）。"""
    names = work_kinds()[kind]["skills"]
    base = identity.ROOT / "skills"
    return "\n".join(f"- {n}: {base / n / 'SKILL.md'}" for n in names) if names else "無し"


def _text_of(path: Path, label: str) -> str:
    """プラグインの中のファイルを読む。読めなければ `contracts.ContractError`（worker を起動しない）。"""
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:  # ファイル: リリースの欠けは worker を起動せずに止める（`core/worker.py` と同じ方針）
        raise contracts.ContractError(f"{label} {path} を読めない: {exc.strerror or exc}") from None


def _steps_of(kind: str) -> str:
    """手順の抜粋（`kinds.json` の `excerpt` のファイルの中身）。抜粋を持たない作業は 1 行で返す。"""
    rel = work_kinds()[kind]["excerpt"]
    if not rel:
        return "手順の抜粋は無い。読む Skill と入力から判断して進める。"
    return _text_of(identity.ROOT / rel, f"作業 {kind} の手順の抜粋")


def _arg(value: Any) -> str:
    """コマンドの見本に差し込む値。シェルで 1 つの引数になるよう引用する（空白・`$`・引用符を含むパスでも割れない）。"""
    return shlex.quote(str(value))


# 入力に値があるときだけ足す出力が無いとき（出力の名前 → 値の見本）
NO_EXTRA: Mapping[str, Any] = MappingProxyType({})


# outputs の値をファイルから標準入力で渡す見本の後に書く 1 行（#4431）。ヒアドキュメントにしないのは、Tool がコマンドの全体を
# `bash -c` の引数で渡し、本文がプロセスの引数に残るためである
STDIN_LINE = (
    "見本を打つ前に、outputs の値（JSON）を {file} へ書く。NDF が用意した空のファイルなので、`Read` で開いてから `Write` の Tool で書く"
    "（保存先の下を `Write` で書かない規則は、このファイルには当てない）。指摘の引用と理由を、ヒアドキュメントを含むシェルのコマンドと"
    " `--summary` に書かない。認証情報・個人情報・非公開の名前は、どの Tool の入力にも書き写さず、何の値かだけを書く（会話の記録に残るため）"
)


def _outputs_of(kind: str, result_file: Path, version_number: bool = False, extra: Mapping[str, Any] = NO_EXTRA) -> str:
    """結果ファイルに必ず入れる `outputs` のキーと `ndf contracts emit --outputs` の見本（無ければ「無し」の 1 行）。

    作業の定義の `outputs` に `extra`（入力に値があるときだけ足す出力の名前 → 値の見本。`when_input`）を足して組む。
    見本の値は、`extra` の出力では定義の見本の形、ほかは `<値>` にする。`extra` の値は変更要求の引用など秘密を含みうるので、
    `extra` があるときの見本は、ほかの利用者から見えるコマンドの引数に書かず、`_write_prompt` が用意した私有のファイル
    （`worker_paths.outputs_file`）から標準入力（`--outputs -`）で渡す形にする。

    出力に `product_version` を持つ作業には、返す値の形を 1 行で書く。形は `version_number`（`_work_handoff` が決め、
    `work_argv` の `--require-version-number` と同じ値）に従う（#4513）。
    """
    names = [*work_kinds()[kind]["outputs"], *extra]
    if not names:
        return "結果ファイルに必ず入れる outputs: 無し"
    shown = json.dumps({**dict.fromkeys(names, "<値>"), **extra}, ensure_ascii=False)
    file = worker_paths.outputs_file(result_file)
    given, stdin = ("-", f" < {_arg(file)}") if extra else (_arg(shown), "")
    sample = f'ndf contracts emit --tool worker --status ok --summary "<1 行>" --outputs {given} --out {_arg(result_file)}{stdin}'
    lines = [f"結果ファイルに必ず入れる outputs: {'・'.join(names)}", f"見本: {sample}"]
    if extra:
        lines += [f"outputs の値の形: {shown}", STDIN_LINE.format(file=file)]
    if PRODUCT_VERSION in names:
        lines.append(VERSION_NUMBER_LINE if version_number else DISTRIBUTION_ID_LINE)
    return "\n".join(lines)


# 起動指示に書く product_version の形の 1 行（#4513）
VERSION_NUMBER_LINE = "product_version はバージョン番号（例 1.2.3）"
DISTRIBUTION_ID_LINE = "product_version は出したものを指す空白だけでない 1 行の文字列（例 main abc1234）。バージョン番号を作らない"


def _version_aware(kind: str) -> bool:
    """作業の出力に `product_version` があるか（作業の定義の `outputs` で決め、作業の名前を比べない）。"""
    return PRODUCT_VERSION in work_kinds()[kind]["outputs"]


def _strategy_at(workdir: Path) -> Optional[branch_strategy.Strategy]:
    """作業場所のリポジトリのブランチ戦略の設定。読めなければ None（バージョン番号を持つ扱い）。

    根は `command.settings_root`（`git rev-parse --show-toplevel` を 1 回）で決める。作業場所（`--cwd` は任意の場所を指せる）に
    `.ndf/project.json` があっても根とはみなさない（#4513）。
    """
    try:
        return branch_strategy.load(command.settings_root(workdir))
    except (branch_strategy.StrategyError, GitError, OSError) as exc:  # 設定: 読めなければバージョン番号を持つ扱いで形を確かめる
        log.info("ブランチ戦略の設定を読めないのでバージョン番号を持つ扱いにする", extra={"workdir": str(workdir), "error": str(exc)})
        return None


def _needs_version_number(strategy: Optional[branch_strategy.Strategy]) -> bool:
    """設定が無いか、バージョンの保存先の種類が `none` でなければ、`product_version` をバージョン番号の形で確かめる。"""
    return strategy is None or strategy.has_version_number


def work_prompt(
    kind: str,
    saved: Mapping[str, Any],
    workdir: Path,
    paths: worker_paths.ReportPaths,
    *,
    version_number: bool = False,
    notes: Sequence[InputNote] = (),
) -> str:
    """共通のテンプレート（`contracts/worker/prompt.md`）と作業の定義と `values.json` の中身から起動指示の本文を組む。

    `notes` は入力に値があるときだけ効く指示と足す出力（`input_notes`）で、入力の欄と結果のコントラクトへ同じ値を渡す。
    差し込みの欠けは `substitute` が `KeyError` で止める（決定 6）。作業が読む値の内訳の欠けは 1 つの字面に隠れるので、
    呼び手が `kind_gaps` で名前ごとに先に確かめる。表示に使うパス（`report`・`done`・`result`）と、コマンドの見本に
    差し込む引用済みの値（`report_arg`・`result_arg`）を分ける。
    """
    spec = work_kinds()[kind]
    filled = {
        "work": spec["work"],
        "summary": spec["summary"],
        "inputs": _inputs_of(kind, saved, notes),
        "outputs": _outputs_of(kind, paths.result, version_number, _extra_outputs(notes)),
        "workdir": str(workdir),
        "steps": _steps_of(kind),
        "skills": _skills_of(kind),
        "report": str(paths.report),
        "done": str(paths.done),
        "result": str(paths.result),
        "report_arg": _arg(paths.report),
        "result_arg": _arg(paths.result),
    }
    template = Template(_text_of(contracts.contracts_dir() / PROMPT_FILE, "起動指示のテンプレート"))
    try:
        return template.substitute(filled)
    except (KeyError, ValueError) as exc:
        raise contracts.ContractError(f"起動指示のテンプレート {PROMPT_FILE} の差し込みを埋められない: {exc}") from None


def _extra_outputs(notes: Sequence[InputNote]) -> dict[str, Any]:
    """入力に値があるときだけ結果のコントラクトに足す出力の名前 → 値の見本（`when_input`。定義の順）。"""
    return {name: shape for n in notes for name, shape in n.outputs.items()}


def _write_prompt(wd: worker_paths.WorkDir, paths: worker_paths.ReportPaths, body: str, private_outputs: bool = False) -> None:
    """開いた保存先で報告の一式を初期化し、起動指示を `<保存先>/<作業名>.prompt.md` へ書く。

    初期化は `ndf worker prepare` と同じ `worker_paths.reset_report`（空の報告を作り、前の完了マーカーと結果ファイルを
    消す）で、起動ごとに行う。起動指示が指す `ndf worker append --done` は報告が無いと書けず、前の完了マーカーが
    残ると今回の報告より先に見えるためである。どの名前もリンクをたどらず、リンクなら何も変えずに `EntryUnsafe`
    で止める（`ndf worker run` が結果ファイルのリンクの先を消さない。#3877）。起動指示は初期化と同じ置き換えの中で
    報告より先に書き（`write`）、書けない・公開できないときは前の報告・完了マーカー・結果ファイルを残して止まる
    （拡張 ACL・所有者を保てないなど、書き込み可否の確かめに無い理由でも）。
    `private_outputs` なら、worker が outputs の値を書く空のファイルを、所有者だけが読める権限で先に用意する（`Write` の Tool は
    既存のファイルの権限を保つ）。偽なら前の試行のファイルを消す（#4431）。
    """
    outputs = worker_paths.outputs_file(paths.result).name
    if private_outputs:
        worker_paths.write_file(wd, outputs, "", owner_only=True)
    else:
        worker_paths.remove_file(wd, outputs)
    worker_paths.reset_report(wd, paths, write=((paths.prompt.name, body),))


class Handed(NamedTuple):
    """`ndf worker run` へ渡す起動指示の場所と、結果ファイルの保存先の識別子。"""

    # 起動指示を読む場所（`ndf answer work` は継いだ記述子の `/dev/fd/<番号>` を渡す。省くと保存先の起動指示）
    prompt_file: Optional[str] = None
    # 開いた保存先の `(st_dev, st_ino)`。`ndf worker run` が結果ファイルの保存先を開き直したときに突き合わせる
    dir_id: Optional[tuple[int, int]] = None


def work_argv(
    kind: str,
    state_dir: Path,
    cwd: Path,
    *,
    handed: Handed = Handed(),
    version_number: bool = False,
    extra_outputs: Sequence[str] = (),
) -> list[str]:
    """作業名を `ndf worker run` の必須の引数へ合わせる。4 つのファイルの名前は `report_paths` が持つ（字面を持たない）。

    `handed` は起動指示の場所と結果ファイルの保存先の識別子（`Handed`）。
    `extra_outputs` は入力に値があるときだけ必須にする出力（`_work_handoff` が起動指示と同じ値で渡す）。
    """
    spec = _known(kind)
    try:
        paths = worker_paths.report_paths(state_dir, kind, resolve=False)
    except worker_paths.NameInvalid as exc:
        raise model.Refused(str(exc)) from None
    files = ("--prompt-file", handed.prompt_file or str(paths.prompt), "--result-file", str(paths.result))
    held = ("--result-dir-id", f"{handed.dir_id[0]}:{handed.dir_id[1]}") if handed.dir_id is not None else ()
    required = [arg for name in (*spec["outputs"], *extra_outputs) for arg in ("--require-output", name)]
    shape = ["--require-version-number"] if version_number else []
    return ["run", "--kind", kind, *files, *held, "--cwd", str(cwd), "--state-dir", str(state_dir), *required, *shape]


def work_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog=f"{result.ENTRY} {TOOL} work")
    ap.add_argument("--state-dir", required=True, help="プランの状態の保存先（テンプレートの {state_dir}）")
    ap.add_argument("--cwd", help="worker が動く作業場所（省くと作業の定義の cwd が指す差し込みの値で動く）")
    ap.add_argument("kind", help="作業名（" + "・".join(work_kinds()) + "）")
    return ap


# `ndf answer work` が worker を起動する前に止まる型 → 停止理由の語（`KindInputsMissing` は `ContractError` より先に見る）
WORK_STOPS: tuple[tuple[type[Exception], str], ...] = (
    (model.Refused, "invalid"),
    (invoke.KindInputsMissing, "precondition"),
    (WorkUnready, "precondition"),
    (contracts.ContractError, "precondition"),
    (worker_paths.EntryError, "precondition"),
    (OSError, "precondition"),
)
WORK_STOP_TYPES = tuple(t for t, _ in WORK_STOPS)


def _work_dir(kind: str, saved: Mapping[str, Any], cwd: Optional[str]) -> Path:
    """worker が動く作業場所の絶対パス。`--cwd` があればそれ、無ければ作業の定義の `cwd` が指す差し込みの値。

    `ndf worker run` と同じく呼び出し元の場所で解く（`.resolve()`）。起動指示と argv に同じ絶対パスを載せ、移動した
    worker が相対パスを自分の場所から読み違えないようにする。
    """
    if cwd is not None:
        return Path(cwd).resolve()
    found = work_dir_of(kind, saved["values"])
    if found is None:  # `kind_gaps` が空なら決まっているので、ここへは来ない
        raise WorkUnready(f"作業 {kind} の作業場所（差し込み {work_kinds()[kind]['cwd']}）が {invoke.VALUES_FILE} に無い")
    return Path(found).resolve()


class Released(NamedTuple):
    """worker を起動せずに終えるときの結果 JSON（`ok` か `stopped`。#4513）。`_cmd_work` がそのまま出す。"""

    outcome: dict[str, Any]


def released_outcome(work: str, saved: Mapping[str, Any], strategy: Optional[branch_strategy.Strategy]) -> Optional[dict[str, Any]]:
    """記録済みの値で、worker を起動せずに返す結果 JSON（`ok` か `stopped`）。起動するときは None（#4513）。

    作業の出力が `product_version` と `delivery` を持ち（今は `release`）、記録済みの値があるときだけ、承認の時点の保存先の種類で
    決める。`none` ならオーガナイザーが出し終えているので、記録した届け先があれば ok、無ければ止まる。`unknown` も止まる。
    `versioned` は起動する。種類が記録に無い（この変更の前に承認されたか、外のオーガナイザーが書かなかった）ときだけ、作業の時点の設定 `strategy` で決める。
    届け先は今の設定から選び直さない（設定は後から直せるので、過去の届け先の根拠にならない）。まとめの PR で入った記録（`bundle`）は、
    種類によらず起動しない（`_bundle_outcome`）。
    """
    outputs = work_kinds()[work]["outputs"]
    recorded = released_of(saved)
    if recorded is None or PRODUCT_VERSION not in outputs or DELIVERY not in outputs:
        return None
    if recorded.bundle is not None:
        return _bundle_outcome(work, recorded)
    if recorded.with_number:
        return None
    unknown = recorded.store_unknown
    if recorded.store is None and _needs_version_number(strategy):
        return None
    if not unknown and recorded.delivery is not None:
        out = {PRODUCT_VERSION: recorded.version, DELIVERY: dict(recorded.delivery)}
        summary = f"作業 {work} はオーガナイザーが出した値で終えた（worker を起動しない。バージョン番号を持たないリポジトリ）"
        return result.result(TOOL, result.OK, summary, outputs=out)
    if unknown:
        why = "承認を記録した時点で設定を読めず"
    elif recorded.store is None:
        why = "承認の記録に届け先が無く"
    else:
        why = "承認を記録した時点で本番の届け先が 1 つに決まらず"
    detail = (
        f"オーガナイザーが出した後だが、{why}、このリリースの届け先が記録から確かめられない（worker を起動しない）。"
        "設定を直して retry しても終わらない。次の操作: 実際の届け先を確かめ、次の JSON をファイルに書き、"
        "ndf progress finish <ID> デプロイ --output <JSONファイル> --reason <理由> で工程を終える: "
        f"{json.dumps(manual_finish_example(recorded.version), ensure_ascii=False)}。{MANUAL_FINISH_FILL}"
        "finish は書く前に同じ確かめをし、合わなければ何も書かずに断る。書かずに形だけ確かめたいときは、"
        "代わりに ndf progress check <ID> デプロイ --output <JSONファイル> を打てる"
    )
    return result.stopped(TOOL, "precondition", detail)


def _bundle_outcome(work: str, recorded: Recorded) -> dict[str, Any]:
    """まとめの PR で本番へ入った記録の結果 JSON（#5119）。まとめの PR はリリース記録を作らないので、記録を確かめる通常のリリースの
    worker を起動しない。承認と一緒に届け先（反映したコミットの設定の、マージで自動で届く行）を記録していれば、反映した時点の版数とその届け先で ok、無ければ手で終える案内で止まる。"""
    if recorded.delivery is not None and not recorded.store_unknown:
        out = {PRODUCT_VERSION: recorded.version, DELIVERY: dict(recorded.delivery)}
        summary = f"作業 {work} は、まとめの PR（#{recorded.bundle}）の反映でオーガナイザーが記録した値で終えた（worker を起動しない）"
        return result.result(TOOL, result.OK, summary, outputs=out)
    detail = (
        f"まとめの PR（#{recorded.bundle}）で本番へ入ったが、承認の記録にマージで自動で届く届け先が無く（手動の行か、1 つに決まらない）、このリリースの届け先を記録から確かめられない"
        "（まとめの PR はリリース記録を作らないので、worker を起動しない）。次の操作: 実際の届け先を確かめ、次の JSON をファイルに書き、"
        "ndf progress finish <ID> デプロイ --output <JSONファイル> --reason <理由> で工程を終える: "
        f"{json.dumps(manual_finish_example(recorded.version), ensure_ascii=False)}。{MANUAL_FINISH_FILL}"
        "finish は承認ゲートが記録したまとめの PR とバージョンで確かめ、合わなければ何も書かずに断る"
    )
    return result.stopped(TOOL, "precondition", detail)


# 手で終える出力の例（`manual_finish_example`）の置き換える所の説明。SSOT はここで、詳細設計書は写さずにここを指す
MANUAL_FINISH_FILL = (
    "outputs.delivery は、実際にリリースした先に対応する届け先のオブジェクト全体で置き換える"
    "（設定 project.json の branch_strategy.release.deliveries の 1 行と同じ形）。"
    "outputs.mvv_gate は、ndf progress show <ID> の metrics.history で payload.step が release-mvv の最後の記録から、"
    "payload.report.outputs.mvv_gate をそのままコピーする。"
)


def manual_finish_example(version: str) -> dict[str, Any]:
    """届け先が記録から決まらずに止まったデプロイの工程を、`ndf progress finish` で手で終える出力の例（#4513）。

    工程の出力の規約（`stage-io.schema.json` の `stage-out`）が必須とする `summary`・`steps` と、デプロイの工程の `outputs` の
    3 つ（`product_version`・`delivery`・`mvv_gate`）を持つ。`product_version` は記録済みのリリースの識別子を入れる。`delivery` と
    `mvv_gate` は値全体を置き換える目印の文字列にする（届け先の一部だけを固定値で示すと、利用者が実際と違う属性を残しうる）。
    `finish` は文脈にある値で出力の欠けを補わないので、記録済みの `mvv_gate` も入れる。
    """
    return {
        "summary": "届け先を確かめてデプロイの工程を手で終えた",
        "steps": [],
        "outputs": {
            PRODUCT_VERSION: version,
            DELIVERY: "<実際にリリースした先に対応する届け先のオブジェクト>",
            "mvv_gate": "<記録済みの mvv_gate のオブジェクト>",
        },
    }


class WorkHandoff(NamedTuple):
    """`ndf worker run` へ渡すもの。保存先は開いて解いた場所（`state_dir`）とその `(st_dev, st_ino)`（`dir_id`）。

    `fd` は起動指示の本文を持つ継ぐ記述子（`_held_prompt`）で、閉じるのは受け取った側である。
    """

    kind: str
    state_dir: Path
    dir_id: tuple[int, int]
    workdir: Path
    prompt: str
    fd: int
    mode: Optional[str] = None  # 工程の入力のモード（#2944）
    # 起動指示に書いた product_version の形。`work_argv` の `--require-version-number` へ同じ値で渡す（#4513）
    version_number: bool = False
    # 入力に値があるときだけ結果のコントラクトに足した出力（作業の定義の `when_input`）。`work_argv` の `--require-output` へ同じ値で渡す（#4431）
    extra_outputs: tuple[str, ...] = ()


def _work_handoff(kind: str, state_dir: Path, cwd: Optional[str]) -> WorkHandoff | Released:
    """作業の名前と差し込みの値を確かめ、作業場所を決め、起動指示を書いて、`ndf worker run` へ渡すものを返す。

    保存先は祖先のリンクを解きながら 1 回だけ開き（`open_resolved`。macOS の `/tmp`・`/var` を経る保存先も開く。`..` が打ち消す
    要素がリンクなら止める）、`values.json` の読み取り（`values_in`）と報告の初期化・起動指示の書き込みを同じ記述子で
    行う。読んだ場所と書く場所が食い違わない。記録済みの値で終える作業は、起動指示も報告の初期化もせずに `Released` を返す
    （#4513）。起動指示を継ぐ記述子（`_held_prompt`）は初期化より先に用意し、用意できなければ
    前の報告一式を残して止まる。モデルと effort の値の誤り（`claude_choice.precheck_values`。`precondition`）も初期化の前に
    確かめ、誤りなら前の報告一式を残して止まる（#2944）。起動指示とコマンドの見本のパスは解いた場所で組む（worker の
    `ndf worker append`・`ndf contracts emit --out` がリンクを経ずに開ける）。
    """
    _known(kind)
    worker_paths.report_paths(state_dir, kind, resolve=False)  # 名前の形を開く前に確かめる
    with worker_paths.open_resolved(state_dir) as wd:
        paths = worker_paths.report_paths(wd.path, kind, resolve=False)
        # 移し替えの前に書いた値の旧位置のパスは、確かめ・作業場所の決定・起動指示の前に読み替える
        saved = places.relocated(values_in(wd), places.read_pair(Path(cwd) if cwd else Path.cwd()))
        if saved is None:
            raise WorkUnready(
                f"保存先 {state_dir} に差し込みの値（{invoke.VALUES_FILE}）が無い（工程が組むか、ndf route render・run で組んだプランを"
                " ndf plan next で流すと書く）"
            )
        gaps = kind_gaps(kind, saved["values"], saved["inputs"], sources=invoke.FILL_SOURCES, covers=route.LAUNCH_SOURCES)
        if gaps:
            raise invoke.KindInputsMissing(saved["plan"], gaps)
        workdir = _work_dir(kind, saved, cwd)
        recorded = released_of(saved)
        aware = _version_aware(kind)
        # 承認の時点の種類が記録にあれば、作業の時点の設定で決め直さない（読まない）
        strategy = _strategy_at(workdir) if aware and (recorded is None or recorded.store is None) else None
        finished = released_outcome(kind, saved, strategy) if aware else None
        if finished is not None:
            return Released(finished)
        if recorded is not None and recorded.store is not None:
            version_number = aware and recorded.with_number
        else:
            version_number = aware and _needs_version_number(strategy)
        # モデルと effort の値の誤り（`ndf worker run` が起動の前に止まるもの）を、前の報告一式を初期化する前に確かめる（#2944）
        retry = os.environ.get(identity.env_name("retry-cause"))
        claude_choice.precheck_values(cwd=workdir, retry=None if retry == "" else retry)
        notes = input_notes(kind, saved["values"], saved["inputs"])
        body = work_prompt(kind, saved, workdir, paths, version_number=version_number, notes=notes)
        extra = tuple(_extra_outputs(notes))
        fd = _held_prompt(body)  # 前の報告一式を初期化する前に用意する（用意できなければ何も消さずに止まる）
        try:
            _write_prompt(wd, paths, body, private_outputs=bool(extra))
            given = saved["inputs"].get("mode")
            mode = given if isinstance(given, str) else None
            return WorkHandoff(
                kind, wd.path, worker_paths.dir_id(wd), workdir, body, fd, mode=mode, version_number=version_number, extra_outputs=extra
            )
        except BaseException:
            os.close(fd)
            raise


def _anonymous_fd() -> int:
    """名前の無い私有のファイルの記述子。`memfd_create` が無いか拒まれれば、名前をすぐ消す一時ファイルへ落とす。"""
    if hasattr(os, "memfd_create"):
        try:
            return os.memfd_create("ndf-prompt", 0)
        except OSError as exc:  # 環境: seccomp などで拒まれたら一時ファイルへ落とす（属性の有無では使えるか分からない）
            log.info("memfd_create を使えないので一時ファイルで起動指示を渡す", extra={"error": str(exc)})
    with tempfile.TemporaryFile() as f:
        return os.dup(f.fileno())


def _held_prompt(body: str) -> int:
    """起動指示の本文を、名前の無い私有のファイルへ書いて先頭へ戻し、置き換えた先へ継ぐ記述子を返す。

    `ndf worker run` は `--prompt-file /dev/fd/<番号>` でこれを読む。共有の保存先の起動指示を読み直さないので、書いた後に
    別の利用者が起動指示を差し替えても、worker へ渡る指示は確かめた `values.json` から組んだ本文のままである。
    Linux は `memfd_create`、ほかと、コンテナの seccomp などで `memfd_create` が拒まれる環境は作ってすぐ名前を消す
    一時ファイル（`tempfile.TemporaryFile`）を使う。呼び手は前の報告一式を初期化する前にこれを呼ぶ。
    """
    fd = _anonymous_fd()
    try:
        view = memoryview(body.encode("utf-8"))
        while view:
            view = view[os.write(fd, view) :]
        os.lseek(fd, 0, os.SEEK_SET)
        os.set_inheritable(fd, True)
    except BaseException:
        os.close(fd)
        raise
    return fd


def _cmd_work(argv: list[str], exec_: Callable[[str, list[str]], Any] = os.execv) -> int:
    """起動指示を書いてから `ndf worker run` を同じプロセスの置き換えで打つ（worker の層は読まない。IG1）。

    起動指示の本文は継いだ記述子で渡し（`_held_prompt`）、結果ファイルの保存先は開いた保存先の識別子（`--result-dir-id`）で
    `ndf worker run` に突き合わせさせる（共有の保存先を、確かめた後に差し替えられても別の指示・別の保存先で動かない）。
    """
    a = work_parser().parse_args(argv)
    try:
        handoff = _work_handoff(a.kind, Path(a.state_dir), a.cwd)
    except WORK_STOP_TYPES as exc:
        kind = next(c for t, c in WORK_STOPS if isinstance(exc, t))
        items = exc.items if isinstance(exc, invoke.KindInputsMissing) else []
        return result.emit(result.stopped(TOOL, kind, str(exc), items=items))
    except internal.InternalError as exc:  # モデルと effort の値の誤り（`claude_choice.precheck_values`）。前の報告一式は残っている
        return result.emit(result.stopped(TOOL, exc.kind, str(exc)))
    if isinstance(handoff, Released):
        log.info("worker を起動せずに作業を終えた", extra={"kind": a.kind, "status": handoff.outcome["status"]})
        return result.emit(handoff.outcome)
    fd = handoff.fd
    try:
        args = work_argv(
            handoff.kind,
            handoff.state_dir,
            handoff.workdir,
            handed=Handed(f"/dev/fd/{fd}", handoff.dir_id),
            version_number=handoff.version_number,
            extra_outputs=handoff.extra_outputs,
        )
        if handoff.mode:  # 工程の入力のモードは `--mode` で渡す（使用量ログと実験の記録に残す。#2944）
            args += ["--mode", handoff.mode]
        # -I: 作業場所と呼び出し元の PYTHONPATH の ndf.py・ndf/ を NDF の src より先に読まない。置き換えた先も、呼び出し元が読む
        # 今の標準出力・標準エラーの文字コードで書く（プランのステップはロケールで読む。#4029）
        argv = invoke.ndf_command("worker", *args, keep_streams=True)
        exec_(argv[0], argv)
    finally:
        os.close(fd)  # 置き換えに落ちたとき（と置き換えを差し替えたテスト）だけここへ来る
    return 0


def _missing_presented(a: argparse.Namespace, root: Path) -> list[str]:
    """提示した質問の routes が固定する値のうち、渡されていない引数。routes の値は提示の記録から決める。

    省いた値は照らさずに通るので、`--require-presented` ではそろっていなければ断る（#4304）。
    """
    asked = Question(a.gate, a.machine_id, "", "", None, ())
    shown = read_presented(root, asked)
    material = material_path(root, replace(asked, target=shown)).exists()
    # `merge_approval.SEEN_FLAGS` の順
    held = (shown.head, material, shown.body, shown.title, shown.presentation)
    return [flag for (flag, got), kept in zip(merge_approval.seen_pairs(a), held, strict=True) if kept and not got]


def _cmd_give(a: argparse.Namespace, cwd: Path, st: store.Store) -> dict[str, Any]:
    missing = _missing_presented(a, st.root) if a.require_presented else []
    if missing:
        detail = f"承認ゲートの引数が足りない: {' '.join(missing)}（提示した質問の routes の値をそのまま渡す。今の値では埋めない）"
        return result.stopped(TOOL, "invalid", detail)
    seen = Target(a.head, a.material_sha256, presentation=a.presentation, body=a.body_sha256, title=a.title_sha256)
    given = Answer(a.gate, a.result, a.reason, a.by, a.key, Path(a.notes) if a.notes else None, seen, tuple(a.drop))
    hub = shared_hub(cwd)
    revoke = finishing.revoker(hub, "回答を記録しない")
    try:
        observe, post = github_observe(cwd, st.root, hub), github_post(cwd, hub)
        out = answer(st, a.machine_id, given, observe, post, Outward(revoke, delivery_check.released(hub)))
    except store.Conflict as exc:  # 追記の直前に事象が増えた。打ち直すと投稿済みの証跡を使う
        return result.stopped(TOOL, "transient", f"{exc}。同じコマンドを打ち直す")
    # 開き直した工程の終了のマーカーを課題と PR の本文から外す（同じキーの送り直しは書き直さない）
    if out["items"] and not out["metrics"].get("replayed"):
        _, errors = sync_records(run.read(st, a.machine_id), cwd, github_records)
        return command.with_warnings(out, after=[f"{e}（ndf progress resync {a.machine_id} で揃える）" for e in errors])
    return out


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog=f"{result.ENTRY} {TOOL}", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("machine_id", help="回答するステートマシンの ID")
    ap.add_argument("--gate", required=True, help="質問の id（承認ゲートの結果の metrics.gate.id）")
    ap.add_argument("--result", required=True, help="回答の語（承認ゲートの結果の routes のキー）")
    ap.add_argument("--reason", required=True)
    ap.add_argument("--by", required=True, help="回答した者（human・conductor・organizer か service:<主体>）")
    ap.add_argument("--key", required=True, help="冪等のキー（同じキーの回答し直しは書かない）")
    ap.add_argument("--notes", help="変更要求（request_changes）の指摘ファイル")
    merge_approval.add_seen_arguments(ap)
    ap.add_argument("--drop", type=int, nargs="*", default=[], help="設計承認ゲートで外す課題の番号")
    ap.add_argument("--require-presented", action="store_true", help="提示した質問の routes が持つ値がそろっていなければ断る")
    command.add_cwd([ap])
    return ap


def _cmd_head(a: argparse.Namespace, _cwd: Path, st: store.Store) -> dict[str, Any]:
    head = approved_head(run.read(st, a.machine_id), a.gate, st.root)
    if head is None:
        raise model.Refused(f"ステートマシン {a.machine_id} に、{model.gate_label(a.gate)}で head を見て承認した回答が無い")
    summary = f"{model.gate_label(a.gate)}で承認済みのコミットは {head}"
    return result.result(TOOL, result.OK, summary, metrics={"machine_id": a.machine_id, "gate": a.gate, "head": head})


def head_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog=f"{result.ENTRY} {TOOL} head")
    ap.add_argument("machine_id")
    ap.add_argument("--gate", choices=sorted(model.table()["gates"]), default=RELEASE_GATE)
    return ap


def _cmd_list(a: argparse.Namespace, _cwd: Path, st: store.Store) -> dict[str, Any]:
    got = answers(run.read(st, a.machine_id))
    return result.result(
        TOOL, result.OK, f"ステートマシン {a.machine_id} の回答 {len(got)} 件", items=got, metrics={"machine_id": a.machine_id}
    )


def list_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog=f"{result.ENTRY} {TOOL} list")
    ap.add_argument("machine_id")
    return ap


def ask_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog=f"{result.ENTRY} {TOOL} ask")
    ap.add_argument("--gate", choices=sorted(model.table()["gates"]))
    return ap


def _drive_env(st: store.Store, cwd: Path, reader: TargetReader, revoke: reopening.Revoke, hub: Callable[[], GitHub]) -> run.Env:
    """レーンの行を終え、記録した承認を今の対象に照らし、境界の前になる承認を取り消せて、MVV の承認の証跡を書ける `Env`。"""
    env = lane_env(run.Env(facts=command.facts_of), cwd)
    trail = partial(mvv_trail.ensure, hub)
    confirm = delivery_check.held_check(hub, cwd, reader)
    env = replace(env, standing=standing(reader, st.root), confirm=confirm, forget=reader.forget, revoke=revoke, mvv_trail=trail)
    return replace(env, pull_of=finishing.pull_reader(hub), pulls_of_head=finishing.head_pulls_reader(hub))


def _progress(a: argparse.Namespace, cwd: Path, st: store.Store, observe: Optional[Observe] = None) -> dict[str, Any]:
    """`ndf progress` の工程を流すサブコマンド。レーンの行を終える `Env` で流し、回答を読む前に対象を見直し、承認ゲートの
    待ちは質問と回答ごとのルートの結果にする。"""
    hub = shared_hub(cwd)
    reader = TargetReader(hub)  # 1 回の呼び出しで、対象の PR とマージ先の設定を 1 回だけ読む
    seen = observe if observe is not None else github_observe(cwd, st.root, hub, reader)
    post = github_post(cwd, hub) if observe is None else no_post
    take = partial(_took, st, a.machine_id, seen, post)
    viewer = (lambda: hub().viewer()) if observe is None else (lambda: None)

    def carried(q: Question) -> Optional[str]:
        return carrying.take_carry(st, a.machine_id, q, carrying.Taking(seen, post, viewer))

    revoke = finishing.revoker(hub, "承認の待ちを書き直さない")
    # 承認の取り消しと待ちの書き直しは、工程を進める操作だけが作業の排他の中で行う（`verify`）。ほかは違いを知らせるだけ
    docs_only = git_docs_only(cwd)
    advancing = a.action in ("next", "work")
    # リリースのリクエストへの回答を書くのも、工程を進める操作では排他の中にし、照らすときと同じ読み取りを使う
    before: list[Optional[str]] = []
    if not advancing:
        before = [take(), recheck(st, a.machine_id, seen, docs_only, revoke, Recheck(advancing=False))]
    verify = verifier(st, seen, docs_only, revoke, reader.forget, take if advancing else lambda: None)
    env = replace(_drive_env(st, cwd, reader, revoke, hub), verify=verify)
    # 打ち直しでも、指定された待ちの上限を使う
    again = (a.action, "--timeout", str(a.timeout)) if a.action == "wait" else (a.action,)
    for _ in range(2):  # 会話の回答を引き継いだら、回答を読んで続きを流す（1 回の next でマージまで進む）
        out = run.COMMANDS[a.action](run.with_env(a, env), cwd, st)
        if a.action == "wait":
            reader.forget()  # 待ちの間に PR が変わりうるので、承認資料は読み直した対象で作る（`work` はステップを流すたびに捨てる）
        try:
            return command.with_warnings(
                present(st, a.machine_id, cwd, out, seen, Presenting(again, carried)), before=[w for w in before if w]
            )
        except Carried as done:
            before.append(done.summary)
            reader.forget()  # 記録した回答で続きを流すので、対象を読み直す
    raise model.Refused("会話で受けた回答を引き継いだが、続きを流せなかった。ndf progress next を打ち直す")


def _took(st: store.Store, machine_id: str, observe: Observe, post: Post = no_post) -> Optional[str]:
    """リリースのリクエストへの回答を承認ゲートの回答として書く。書けなければ理由を警告に返す（待ちは残る）。"""
    try:
        got = take_reply(st, machine_id, os.environ, observe, post)
    except (model.Refused, external.ExchangeError) as exc:
        return f"リリースのリクエストへの回答を承認ゲートの回答にできなかった: {exc}"
    return got["summary"] if got is not None else None


def _cmd_reread(a: argparse.Namespace, cwd: Path, st: store.Store, observe: Optional[Observe] = None) -> dict[str, Any]:
    """`ndf progress reread <ID>`: 承認の前の確認をやり直し、承認ゲートの待ちを今の対象（head・本文・題）で出し直す（#4446）。"""
    seen = observe if observe is not None else github_observe(cwd, st.root)
    hub = shared_hub(cwd)
    reader, revoke = TargetReader(hub), finishing.revoker(hub, "承認の待ちを書き直さない")
    verify = verifier(st, seen, git_docs_only(cwd), revoke, reader.forget)
    out = reread(st, a.machine_id, cwd, replace(_drive_env(st, cwd, reader, revoke, hub), verify=verify))
    # 待ちの書き直しと読み手役のステップは済んでいるので、提示の競合では打ち直さず、今の待ちを表示する `wait` を案内する
    return present(st, a.machine_id, cwd, out, seen, Presenting(("wait",)))


def reread_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog=f"{result.ENTRY} progress reread", description="承認の前の確認をやり直し、承認ゲートの待ちを出し直す")
    ap.add_argument("machine_id", help="承認ゲートで人の回答を待っているスプリントのステートマシンの ID")
    return ap


def move_parser() -> argparse.ArgumentParser:
    prog = f"{result.ENTRY} progress {requirements_stage.ACTION}"
    ap = requirements_stage.add_parser(argparse.ArgumentParser(prog=prog, description="要求仕様書を記録と照らして worktree へ移す"))
    command.add_cwd([ap])
    return ap


Dispatch = Callable[[argparse.Namespace, Path], dict[str, Any]]
# `ndf answer` のサブコマンドの名前 → （引数の解析器を作る関数, 受ける関数）。`work` は exec するので表の外で受ける
ANSWER_VERBS: dict[str, tuple[Callable[[], argparse.ArgumentParser], Dispatch]] = {
    "ask": (ask_parser, lambda a, _cwd: ask(a.gate)),
    "head": (head_parser, lambda a, cwd: command.with_store(cwd, _cmd_head, a)),
    "list": (list_parser, lambda a, cwd: command.with_store(cwd, _cmd_list, a)),
}


def main(argv: list[str]) -> int:
    """サブコマンド `ndf answer`（サブコマンドの表の `answer` の行がこのパッケージを指す）。

    `ask` はプランの中の承認ゲート、`list` は書いた回答、`head` は承認で見た head、`work` は作業名から `ndf worker run` を打つ、
    ステートマシンの ID で始まれば承認ゲートへの回答。`ndf progress` は `progress_main` が受ける（`work` の名前が両方にあるため、
    エントリポイントのサブコマンドで分ける）
    """
    if argv and argv[0] in ANSWER_VERBS:
        make, dispatch = ANSWER_VERBS[argv[0]]
        return command.run_main(make(), dispatch, argv[1:])
    if argv and argv[0] == "work":
        return _cmd_work(argv[1:])
    return command.run_main(parser(), lambda a, cwd: command.with_store(cwd, _cmd_give, a), argv)


def _progress_units(argv: list[str]) -> int:
    """`ndf progress units`。`ndf progress next` と同じ `Env` を `units_cli` へ渡す。"""
    env = lane_env(run.Env(facts=command.facts_of))
    return command.run_main(
        command.parser(extra=(units_cli.add_parsers,)),
        lambda a, cwd: units_cli.handle_units(run.with_env(a, env), cwd),
        argv,
    )


def progress_main(argv: list[str]) -> int:
    """サブコマンド `ndf progress`（サブコマンドの表の `progress` の行が `ndf.progress.gate.progress_cli` を指す）。

    `reread` は承認ゲートの待ちの出し直し（#4446）、`move-requirements` は要求仕様書の移送（#4735）。工程を流すサブコマンド（next・wait・answer・resync・work・show）は、スプリントの完了と同じトランザクションでレーンの行を
    終える `Env`（`lane_env`。決定 17）で流し、`units`（`units_cli`）にも同じ `Env` を渡す。ほか（new・disable・finish など）は `finishing.main` へ渡す。`retry` の `--carry` は会話で受けた回答のファイルを工程の状態へ読み込む（`carry.retry_failed`。#4795）。P1b（`run`）はレーンを読まない
    """
    if argv and argv[0] in run.COMMANDS:
        return command.run_main(run.parser(), lambda a, cwd: command.with_store(cwd, _progress, a), argv)
    if argv and argv[0] == "reread":
        return command.run_main(reread_parser(), lambda a, cwd: command.with_store(cwd, _cmd_reread, a), argv[1:])
    if argv and argv[0] == requirements_stage.ACTION:
        return command.run_main(move_parser(), lambda a, cwd: command.with_store(cwd, requirements_stage.move_requirements, a), argv[1:])
    if argv and argv[0] == "units":
        return _progress_units(argv)
    return finishing.main(argv, (units_cli.add_parsers,))
