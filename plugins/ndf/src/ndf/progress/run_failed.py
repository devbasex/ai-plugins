"""失敗した行の結果が持つ手と欠け（`run` から分けた。`run.py` の安全網の行数を守るため、責務で分ける）。

- `failed_routes`・`stale_routes`: 失敗した行で conductor が選ぶ手。`approval_stale` で止まった行は流し直しと承認ゲートの質問し直しの経路を持つ
- `failed_gaps`: `incomplete` の失敗の事象へ載せ、結果へ返す欠けの一覧（#4857）
- `failed_with`・`failed`: 行を失敗にする事象の下書き
- `contract_mismatch`・`step_gap_detail`: 出力が規約に合わない失敗の理由
- `recovery_target`・`recovery_of`: 延長枠切れで止まった工程の続け方の選択肢（`metrics.recovery`。#5120）
"""

from __future__ import annotations

import shlex
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from ndf.contracts import causes, result, review_gaps
from ndf.core import route
from ndf.core.ruleset_permission import CHAT
from ndf.core.plan import runner as plan_runner
from ndf.progress import carry, definition, model, stages
from ndf.progress.run_view import ACTOR, FAILED

TOOL = __package__.rpartition(".")[2]

# 承認の後に承認の対象が変わった・有効な承認が無いマージの停止理由（`ndf ci merge --production-gate stale`。#4409）
APPROVAL_STALE = plan_runner.APPROVAL_STALE


def cmd(*args: str, ask: tuple[str, ...] = ()) -> dict[str, Any]:
    return result.command(TOOL, *args, ask=ask)


def shell(command: Mapping[str, Any]) -> str:
    """`cmd` が組んだコマンドを、シェルに貼り付けて打てる文にする。引数は 1 つずつ引用する（ステートマシンの ID はスプリントの
    名前を含み、空白やシェルの特殊文字を含みうる）。"""
    return shlex.join(str(x) for x in command["argv"])


def failed_routes(machine_id: str, stage: str) -> dict[str, Any]:
    """失敗した行で conductor が選ぶ手（回答の語彙の retry・finish・cancel）。"""
    return {
        "retry": cmd("retry", machine_id, stage, ask=("reason",)),
        "finish": cmd("finish", machine_id, stage, ask=("output", "reason")),
        "cancel": cmd("cancel", machine_id, ask=("reason",)),
    }


def carry_path(root: Path, machine_id: str) -> Path:
    """会話で受けた設計 PR の回答の保存先（`approval_stale` で止まった工程ごと。場所はこの関数が決め、会話のセッションに選ばせない）。"""
    return carry.path(root, machine_id)


def stale_routes(machine_id: str, stage: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """`approval_stale` で止まった工程の経路。工程を最初から流し直す記録（routes の retry。理由は approval_stale）と、
    記録した工程を流して承認ゲートに今の承認の対象で質問し直させる `ndf progress next`（結果の next）をこの順で返す。

    `retry` はいつも `--carry` を持つ（会話の回答のファイルの有無を、結果を作る時点で決めない。会話のセッションは最初の結果を受けてから
    ファイルを書くので、有無で付けるとファイルを書いた後に打つ `retry` に付かず、会話の回答が読み込まれない）。`--carry` はファイルが
    無ければ読み込まずに流し直す。ファイルがあるときの案内は結果の summary に書く（`gate.entry.present`）。

    `ndf ci merge` は状態機械の ID と工程を知らないので、止まったプランの結果からは写さず、ここで組む（#4409 の決定 4・5）。
    """
    routes = {
        "retry": cmd("retry", machine_id, stage, "--reason", APPROVAL_STALE, "--carry"),
        "cancel": cmd("cancel", machine_id, ask=("reason",)),
    }
    return routes, cmd("next", machine_id)


def _well_formed_gaps(gaps: Any) -> list[dict[str, str]]:
    """`gaps` のうち `kind`・`name`・`reason` が空でない文字列で揃った欠けだけを写して返す。リストでなければ空。

    空でない文字列の `severity`（未解決の指摘の重要度。#5120）も写す。止まった工程の続け方が重要度別の件数を数えるためである。"""
    if not isinstance(gaps, list):
        return []
    keys = ("kind", "name", "reason")
    ok = [g for g in gaps if isinstance(g, dict) and all(isinstance(g.get(k), str) and g[k] for k in keys)]
    return [{k: g[k] for k in (*keys, "severity") if k in g and isinstance(g[k], str) and g[k]} for g in ok]


def failed_gaps(cause: Mapping[str, Any], step: Optional[str], gaps: Any) -> list[dict[str, str]]:
    """`incomplete` の失敗の欠けの一覧。形の整った欠けがあればそれを返し、無ければ止まったステップと理由の欠けを 1 件補う（#4857）。

    結果の形は `incomplete` に 1 件以上の欠けを求める。古い事象（`gaps` を持たない）も同じ規則で補う。`incomplete` 以外は空。
    """
    if causes.kind_of(cause) != "incomplete":
        return []
    ok = _well_formed_gaps(gaps)
    if ok:
        return ok
    detail = cause.get("detail")
    return [{"kind": "step", "name": step or "unknown", "reason": detail if isinstance(detail, str) and detail else "欠けの詳細が無い"}]


# --- 延長枠切れで止まった工程の続け方（#5120 の受け入れ条件 12） ---------------------------------------------------
# 欠けの語は cross-review の結果が返す語（`ndf.contracts.review_gaps`）である

# 続け方を問う停止のテンプレート（設計 PR をレビューするテンプレート）と、そのレビューのステップ・修正後にレビューし直すステップ
RECOVERY_TEMPLATES = frozenset(route.REVIEW_SOURCES)
REVIEW_STEP, REVIEW_FIXED_STEP = "review", "review-fixed"
# 重要度の無い指摘を数える欄
UNRATED = "unrated"
# 選択肢（`ndf progress recover --choice`）
EXTEND, REOPEN, CANCEL = "extend", "reopen", "cancel"
CHOICES = (EXTEND, REOPEN, CANCEL)
# 回答を受けた経路（会話・並列開発のレーンの質問のリクエスト）。会話の値は承認の経路の `CHAT` と同じ
VIAS = (CHAT, "lane")
# 回答で埋める値（選択肢のコマンドの `ask`）
_ANSWER_ASK = ("answer", "by", "via", "answer-id")
# 元の clone のレビューの設定（表 ndf-files の行 review）を指す語
SETTINGS = "元の clone のレビューの設定（review.json）"

NOT_LEFT = "追加のレビューに使える延長ラウンドが残っていません"
UNREVIEWED = "最後の修正を、レビューする AI がまだ読んでいません"
SIGN_OFF = (
    "PR に残る未解決の指摘も未完了の検査も無いので、CI が通っていれば、読まれていない差分を AI が読み、問題が無ければ設定を変えずに"
    "責了としてレビューを終えられます"
)
CRITICAL_LIKE = "critical の指摘・重要度が無いか尺度に無い指摘・まだ直すか見送るかが決まっていない変更要求"


@dataclass(frozen=True)
class Restart:
    """打ち直しの再開点。`known` が偽なら前の回の記録が無いか読めない。`step` が None なら初めから。"""

    known: bool
    step: Optional[str] = None


@dataclass(frozen=True)
class Stop:
    """続け方を組む停止の材料。`earlier` は戻せる工程 → 開き直す工程（戻す工程と、それより後ろで進みが記録された工程）。

    `settings_writable` は元の clone の設定に A の値を書けるか、`launch_by_default` は工程のレビューの起動が既定か。"""

    machine_id: str
    stage: str
    stop: int
    template: str
    gaps: Sequence[Mapping[str, Any]]
    restart: Restart
    settings_writable: bool
    launch_by_default: bool
    earlier: Mapping[str, Sequence[str]]


def recovery_target(template: str, gaps: Sequence[Mapping[str, Any]]) -> bool:
    """続け方を問う停止か。設計 PR のドキュメントレビュー（`design-pr-review`）の延長枠切れ（`no_extension_round`）だけが当たる。

    実装 PR（`impl`）の `resolved` の欠けは延長枠切れと未解決の指摘の残りを区別できず、ほかのテンプレートは打ち直しの経路を
    確かめていないので当たらない（設計書の「対象にする停止」）。"""
    return template in RECOVERY_TEMPLATES and any(g.get("kind") == review_gaps.GAP_NO_EXTENSION for g in gaps)


def passes_review(restart: Restart, steps: Sequence[str]) -> bool:
    """打ち直しがレビューのステップを通るか。初めから・`review` 以前のステップ・`review-fixed` から始まるときだけ真。"""
    if not restart.known:
        return False
    if restart.step is None or restart.step == REVIEW_FIXED_STEP:
        return True
    return restart.step in steps and REVIEW_STEP in steps and steps.index(restart.step) <= steps.index(REVIEW_STEP)


def count_findings(gaps: Sequence[Mapping[str, Any]]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """PR に残る指摘の件数（重要度別と、決まっていない変更要求）と、指摘に数えない検査の状況の欠け（`checks`）。"""
    rated: Counter[str] = Counter()
    checks: list[dict[str, str]] = []
    unhandled = 0
    for g in gaps:
        kind, name = g.get("kind"), str(g.get("name"))
        if kind == review_gaps.GAP_MVV and name in (review_gaps.CITATION_CHECK, review_gaps.UNSENT_CITATIONS):
            checks.append({"name": name, "reason": str(g.get("reason"))})
        elif kind in (review_gaps.GAP_UNRESOLVED, review_gaps.GAP_MVV):
            sev = g.get("severity")
            rated[sev if isinstance(sev, str) and sev else UNRATED] += 1
        elif kind == review_gaps.GAP_UNHANDLED:
            unhandled += 1
    return {"by_severity": dict(rated), "unhandled": unhandled}, checks


def recovery_reason(stop: int, choice: str, value: Optional[int], by: str, via: str) -> str:
    """`recover` が工程を動かす事象（`retry`・`reopened`・`cancelled`）の理由。形を組むのはこの関数だけである。"""
    shown = f" value={value}" if value is not None else ""
    return f"recovery: stop={stop} choice={choice}{shown} by={by} via={via}"


def _explanation(gaps: Sequence[Mapping[str, Any]], required: int) -> str:
    lead = [NOT_LEFT, *([UNREVIEWED] if any(g.get("kind") == review_gaps.GAP_UNREVIEWED_FIX for g in gaps) else [])]
    once = (
        f"limits.extension_rounds を {required} にして再開すると、延長ラウンドを 1 回だけ回せます。そのラウンドで {CRITICAL_LIKE}が"
        f" 1 件でも残ると、修正の前に止まります。それらを直してレビューする AI に読み直させるには {required + 1} が要ります"
    )
    return "。".join([*lead, once])


def _recover_cmd(machine_id: str, stage: str, stop: int, choice: str, *rest: str, ask: tuple[str, ...]) -> dict[str, Any]:
    return cmd("recover", machine_id, stage, "--stop", str(stop), "--choice", choice, *rest, ask=ask)


def _choices(s: Stop, required: int, recommended: int) -> list[dict[str, Any]]:
    """A（上限を上げて再開する）・C（前の工程に戻す。戻せる工程ごと）・D（このスプリント全体を中止する）。A が推奨。"""
    extend = {
        "choice": EXTEND,
        "label": "A. 上限を上げて再開する",
        "text": (
            f"{SETTINGS}の limits.extension_rounds を回答の値（推奨 {recommended}、最小 {required}）にして、止まった工程を打ち直します。"
            "書き換えた設定は元の clone の手元の変更として残るので、プロジェクトの設定として残すなら通常の変更（PR）で入れます"
        ),
        "recommended": True,
        "command": _recover_cmd(s.machine_id, s.stage, s.stop, EXTEND, ask=("value", *_ANSWER_ASK)),
    }
    out = [extend]
    for to, reopened in s.earlier.items():
        text = (
            f"工程 {to} に戻します。開き直す工程: {'・'.join(reopened)}。開き直すとレビューの区分が新しくなり、通常ラウンドから数え直します"
        )
        back = _recover_cmd(s.machine_id, s.stage, s.stop, REOPEN, "--to", to, ask=_ANSWER_ASK)
        out.append({"choice": REOPEN, "label": f"C. 前の工程（{to}）に戻す", "text": text, "recommended": False, "to": to, "command": back})
    cancel_text = (
        "このスプリント全体を中止します。止まった工程だけでなく、ステートマシンの未完了の工程すべてとステートマシン自体を中止します。"
        "中止した後は retry --later reopen でも開き直せません"
    )
    cancel = _recover_cmd(s.machine_id, s.stage, s.stop, CANCEL, ask=_ANSWER_ASK)
    out.append({"choice": CANCEL, "label": "D. このスプリント全体を中止する", "text": cancel_text, "recommended": False, "command": cancel})
    return out


def can_sign_off(findings: Mapping[str, Any], checks: Sequence[Mapping[str, str]]) -> bool:
    """設定を変えずに AI が責了にできる停止か。PR に残る未解決の指摘（重要度を問わない）も、決まっていない変更要求も、未完了の検査も
    無いときだけ真。CI と読まれていない差分は、結果を受けた AI が確かめる（cross-review の「延長ラウンド」の責了の手順）。"""
    return not findings["by_severity"] and not findings["unhandled"] and not checks


def recovery_of(s: Stop) -> dict[str, Any]:
    """`recovery_target` が真の停止の `metrics.recovery`。A を載せられないときは `choices` と `ask_source` を空にする（問わない）。

    質問を組む前に、AI が責了にできるか（`sign_off`）を判定して載せる。真なら、結果を受けた AI は質問より先に CI と読まれていない
    差分を確かめ、問題が無ければ問わずに工程を終える。`choices` は、確かめた結果で責了にできなかったときの質問に使う。
    テンプレートのステップの並びはテンプレートの展開から取る。"""
    required = review_gaps.required_of(s.gaps)
    findings, checks = count_findings(s.gaps)
    sign_off = can_sign_off(findings, checks)
    steps = [str(x.get("id")) for x in route.expanded(route.templates()[s.template])["steps"] if x.get("id")]
    review = passes_review(s.restart, steps)
    out: dict[str, Any] = {
        "stop": s.stop,
        "restart_known": s.restart.known,
        "restart": s.restart.step,
        "passes_review": review,
        "settings_writable": s.settings_writable,
        "findings": findings,
        "checks": checks,
        "choices": [],
        "ask_source": "",
        "sign_off": sign_off,
    }
    if required is None:
        return {**out, "explanation": "。".join([NOT_LEFT, *([SIGN_OFF] if sign_off else [])])}
    recommended = required + 1 if findings["unhandled"] else required
    explanation = "。".join([_explanation(s.gaps, required), *([SIGN_OFF] if sign_off else [])])
    out = {**out, "explanation": explanation, "required": required, "recommended": recommended}
    if review and s.settings_writable and s.launch_by_default:
        out["choices"] = _choices(s, required, recommended)
        out["ask_source"] = review_gaps.REDLINE_C7
    return out


def pending_command(machine_id: str, stage: str, answered: Mapping[str, Any]) -> dict[str, Any]:
    """記録した回答（事象 `recovery_answered` の payload）から組む、続きを打つ `recover` のコマンド（回答で埋める値は無い）。

    続きは記録した選択肢・値・戻し先から進むので、回答の文は要らない。回答の文を記録しない保存先（閲覧範囲を利用者に限れない
    進捗 DB）でも、そのまま打てる。"""
    # 値は `--<キー>=<値>` の 1 つの引数にする。先頭が `-` の値（`--` で始まる回答の文など）も、引数の解析器が値として受ける
    shown = {"value": answered.get("value"), "to": answered.get("to"), "answer": answered.get("answer"), "by": answered["by"]}
    shown = {**shown, "via": answered["via"], "answer-id": answered.get("answer_id")}
    rest = [f"--{key}={value}" for key, value in shown.items() if value is not None and value != ""]
    return _recover_cmd(machine_id, stage, int(answered["stop"]), str(answered["choice"]), *rest, ask=())


def failed_with(
    s: stages.StageDef, step: Optional[str], rev: int, cause: dict[str, Any], gaps: Sequence[Mapping[str, Any]] = ()
) -> model.EventDraft:
    """行を失敗にする事象の下書き（停止理由と、止まったステップ。欠けがあれば `gaps` へ載せる）。"""
    payload: dict[str, Any] = {"cause": cause, "step": step}
    if gaps:
        payload["gaps"] = [dict(g) for g in gaps]
    return model.EventDraft(FAILED, ACTOR, s.name, payload=payload, rev=rev)


def failed(s: stages.StageDef, step: Optional[str], rev: int, kind: str, detail: str) -> model.EventDraft:
    return failed_with(s, step, rev, causes.cause(kind, detail))


def contract_mismatch(subject: str, errs: list[str]) -> str:
    """工程かステップ `subject` の出力が規約に合わないことを言う文。"""
    return f"{subject} の出力が規約に合わない: {'; '.join(errs)}"


def step_gap_detail(step: stages.StepDef, report: Mapping[str, Any], errs: list[str]) -> str:
    """ステップの出力が規約に合わない失敗の理由。承認の回答を経た結果（`metrics.waited`）なら、規約が必須とするキーのうち
    結果に無い名前と、判断を求めたステップの要約と、次の操作を示す（#4513）。ほかは今の文。"""
    ref = step.output_ref

    def missing() -> list[str]:
        outputs = result.outputs_of(report)
        return [n for n in definition.required_outputs(ref) if n not in outputs] if ref else []

    return definition.gap_failure_detail([report], missing, contract_mismatch(f"ステップ {step.id}", errs))
