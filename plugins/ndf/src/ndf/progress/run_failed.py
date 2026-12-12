"""失敗した行の結果が持つ手と欠け（`run` から分けた。`run.py` の安全網の行数を守るため、責務で分ける）。

- `failed_routes`・`stale_routes`: 失敗した行で conductor が選ぶ手。`approval_stale` で止まった行は流し直しと承認ゲートの質問し直しの経路を持つ
- `failed_gaps`: `incomplete` の失敗の事象へ載せ、結果へ返す欠けの一覧（#4857）
- `recovery_target`・`recovery_of`: 延長枠切れで止まった工程の続け方の選択肢（`metrics.recovery`。#5120）
- `held_questions`・`held_recovery`: スプリントブランチにだけあるコミットで止まった工程の質問の仕方（#4987）
"""

from __future__ import annotations

import shlex
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Optional

from ndf.adapters.git_parse import HEADS, repo_of_url
from ndf.contracts import causes, result, review_gaps
from ndf.contracts.causes import HELD_COMMITS as HELD_COMMITS
from ndf.core import route
from ndf.core.canonical_digest import single_choice
from ndf.core.ruleset_permission import CHAT
from ndf.core.plan import runner as plan_runner
from ndf.progress import carry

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
# 延長枠切れの選択肢（`ndf progress recover --choice`。held_commits の停止の選択肢は `HELD_CHOICES`）
EXTEND, REOPEN, CANCEL = "extend", "reopen", "cancel"
CHOICES = (EXTEND, REOPEN, CANCEL)
# 回答を受けた経路（会話・並列開発のレーンの質問のリクエスト）。会話の値は承認の経路の `CHAT` と同じ
VIAS = (CHAT, "lane")
# スプリントブランチにだけあるコミットで止まった停止（原因の名前と選択肢。#4987）
INCLUDE, KEEP_PRIVATE, EXCLUDE, HOLD = "include", "keep_private", "exclude", "hold"
HELD_CHOICES = (INCLUDE, KEEP_PRIVATE, EXCLUDE, HOLD)
# 操作を伴う選択肢と、`--reask` の値 → その回の最初の質問の番号
HELD_OPERATIONS = (INCLUDE, EXCLUDE)
REASK_QUESTION = {INCLUDE: 1, EXCLUDE: 2}
# 質問の番号 → （区分, 見出し, （選択肢, 名前, 説明）の並び）
_HELD_ASK = {
    1: (
        "ndf-ask:redline:P4",
        "公開の承認",
        (
            (INCLUDE, "載せてよい", "対象のコミットを含むマージのコミットを、スプリントブランチと設計 PR のブランチへ送ります"),
            (KEEP_PRIVATE, "載せない", "何も送りません。続けて、リモートのスプリントブランチから外してよいかを質問します"),
        ),
    ),
    2: (
        "ndf-ask:redline:C4",
        "履歴の書き換え",
        (
            (EXCLUDE, "書き換えてよい", "対象のコミットを退避先へ残し、リモートのスプリントブランチを戻し先へ強制の push で戻します"),
            (HOLD, "書き換えない", "何もせず、この工程は止まったままにします"),
        ),
    ),
}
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


def recovery_target(template: str, gaps: Sequence[Mapping[str, Any]], cause: Optional[str] = None) -> bool:
    """続け方を問う停止か。設計 PR のドキュメントレビュー（`design-pr-review`）の延長枠切れ（`no_extension_round`）だけが当たる。

    実装 PR（`impl`）の `resolved` の欠けは延長枠切れと未解決の指摘の残りを区別できず、ほかのテンプレートは打ち直しの経路を
    確かめていないので当たらない（設計書の「対象にする停止」）。`cause` が `held_commits` の停止も対象にする（#4987）。"""
    return template in RECOVERY_TEMPLATES and (cause == HELD_COMMITS or any(g.get("kind") == review_gaps.GAP_NO_EXTENSION for g in gaps))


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


# --- スプリントブランチにだけあるコミットで止まった工程の質問の仕方（#4987） --------------------------------------------


@dataclass(frozen=True)
class HeldState:
    """1 つの停止の、回（`round`。`--reask` のたびに 1 つ上がる）と記録。どれも事象の payload で、無ければ None。"""

    round: int
    first: int
    answer: Optional[str]
    operation: Optional[Mapping[str, Any]]
    applying: Optional[Mapping[str, Any]]
    pushed: Optional[Mapping[str, Any]]
    applied: Optional[Mapping[str, Any]]


def held_state(rows: Sequence[tuple[str, Mapping[str, Any]]], stop: int) -> HeldState:
    """事象の（種類, payload）の並びから、停止 `stop` の状態を組む。最新の回の回答だけを `answer` にする。"""
    mine: dict[str, list[Mapping[str, Any]]] = {}
    for kind, p in rows:
        if p.get("stop") == stop:
            mine.setdefault(kind.removeprefix("recovery_"), []).append(p)
    answered = mine["answered"] if "answered" in mine else []
    reasked = mine.get("reasked")
    rnd, first = (int(reasked[-1]["round"]), int(reasked[-1]["first"])) if reasked else (0, 1)
    latest = [a for a in answered if a.get("round") == rnd]
    operation = next((a for a in answered if a.get("choice") in HELD_OPERATIONS), None)
    firsts = {key: mine[key][0] if key in mine else None for key in ("applying", "pushed", "applied")}
    return HeldState(rnd, first, str(latest[-1]["choice"]) if latest else None, operation, **firsts)


def held_question_number(held: Mapping[str, Any], first: int, answered: Optional[str]) -> Optional[int]:
    """今回答を待つ質問の番号（回の最初の質問 `first` と、その回の最後の回答 `answered` から）。待つ質問が無ければ None。

    リモートのスプリントブランチにだけあるコミット（`commits`）が無い停止は、外すものが無いので質問 2 を持たない。"""
    if answered is None:
        return first
    return 2 if answered == KEEP_PRIVATE and held["commits"] else None


def _held_text(held: Mapping[str, Any], number: int) -> str:
    own, local = held["commits"], [c for c in held["published"] if c not in held["commits"]]
    if number == 1:
        return "\n".join(
            [
                "このコミットを公開の設計 PR に載せてよいですか。",
                f"公開先: {held['pr']}",
                f"push 先: {held['url']}",
                f"更新する git ref: {held['branch_ref']} {held['design_ref']}",
                f"公開されるコミット（スプリントブランチにだけあるもの）: {' '.join(own) if own else 'なし'}",
                f"公開されるコミット（手元だけのもの）: {' '.join(local) if local else 'なし'}",
                f"中身を確かめるコマンド: git show {' '.join(held['published'])}",
            ]
        )
    return "\n".join(
        [
            "リモートのスプリントブランチの履歴を書き換え、対象のコミットを退避先へ移してよいですか。",
            f"push 先: {held['url']}",
            f"対象の git ref: {held['branch_ref']}",
            f"退避先: {held['backup_ref']}",
            f"更新前の SHA: {held['before']}",
            f"戻し先（更新後の SHA）: {held['after']}",
            f"対象のコミット: {' '.join(own)}",
        ]
    )


def held_questions(held: Mapping[str, Any], stop: int, round: int, first: int, answered: Optional[str]) -> Optional[list[dict[str, Any]]]:
    """今回答を待つ質問の `questions`。待つ質問が無ければ None。

    `held` は停止の値に公開先（`pr`）と退避先（`backup_ref`）を足したもの。出し直した回の質問は回の番号を含むので、
    前の回の同じ質問と `question_key` が違う。回答の確かめ（`ndf progress recover`）も同じ関数で組み直すので、本文はここだけが持つ。"""
    number = held_question_number(held, first, answered)
    if number is None:
        return None
    _, header, options = _HELD_ASK[number]
    again = f"\n（停止 {stop} の出し直し 第 {round} 回）" if round else f"\n（停止 {stop}）"
    shown = [{"label": label, "description": text} for _, label, text in options]
    return [single_choice(_held_text(held, number) + again, header, shown)]


def held_accepts(held: Mapping[str, Any], first: int, answered: Optional[str]) -> dict[str, str]:
    """今回答を待つ質問で受け付ける選択肢 → その名前。"""
    number = held_question_number(held, first, answered)
    return {} if number is None else {choice: label for choice, label, _ in _HELD_ASK[number][2]}


def held_recovery(machine_id: str, stage: str, stop: int, held: Mapping[str, Any], state: HeldState) -> dict[str, Any]:
    """held_commits の停止の `metrics.recovery`。操作が承認済みなら質問は無く、続きを打つコマンドだけを載せる。"""
    out: dict[str, Any] = {
        "stop": stop,
        "pr": held["pr"],
        "backup_ref": held["backup_ref"],
        "held": {k: v for k, v in held.items() if k not in ("pr", "backup_ref")},
        "questions": [],
        "choices": [],
        "ask_source": "",
    }
    if state.operation is not None:
        return {**out, "pending": pending_command(machine_id, stage, state.operation)}
    questions = held_questions(held, stop, state.round, state.first, state.answer)
    if questions is None:
        return out
    number = held_question_number(held, state.first, state.answer)
    assert number is not None
    choices = [
        {"choice": choice, "label": label, "command": _recover_cmd(machine_id, stage, stop, choice, ask=_ANSWER_ASK)}
        for choice, label in held_accepts(held, state.first, state.answer).items()
    ]
    return {**out, "questions": questions, "choices": choices, "ask_source": _HELD_ASK[number][0]}


def published_of(events: Sequence[Any]) -> tuple[str, ...]:
    """工程の事象の並びから、利用者が公開を承認し、送り始めたコミットの SHA（すべての停止の和。#4987）。

    push のステップと fix-push は、この中で設計 PR に無いコミット（公開を取り消されたもの）を送らない。`recovery_applying`
    （push の直前の記録）の無い承認は数えない。マージが衝突して一度も送っていないコミットは取り消されえず、利用者が衝突を
    解いた後の最初の push が送るためである。記録の後に中断した push は、届いたか分からないので数える。"""
    found: dict[str, None] = {}
    rows = [(ev.draft.kind, ev.draft.payload) for ev in events if ev.draft.payload]
    started = {p["stop"] for kind, p in rows if kind == "recovery_applying" and "merge" in p}
    for kind, payload in rows:
        if kind == "recovery_answered" and payload.get("choice") == INCLUDE and payload["stop"] in started:
            found.update(dict.fromkeys(payload["published"] if "published" in payload else []))
    return tuple(found)


def held_differences(held: Mapping[str, Any], planned: Optional[Mapping[str, Any]], repo: Optional[str]) -> list[str]:
    """worker が報告した停止の値のうち、プランの差し込み `planned` とステートマシンのリポジトリ `repo`（リモートの URL）に合わない項目。

    質問が示す設計 PR と、`recover` の push 先・git ref を同じものにするためである。プランの値を読めなければ全項目を合わないとする。"""
    if planned is None:
        return ["プランの差し込みの値を読めない"]
    tree = held["worktree"]
    pairs = {
        "remote": (held["remote"], planned.get("remote")),
        "branch_ref": (held["branch_ref"], f"{HEADS}{planned.get('branch')}"),
        "design_ref": (held["design_ref"], f"{HEADS}{planned.get('design_branch')}"),
        "worktree.branch": (tree["branch"], planned.get("branch")),
        "worktree.path": (Path(tree["path"]).resolve(), Path(str(planned.get("worktree"))).resolve()),
    }
    wrong = [name for name, (got, want) in pairs.items() if got != want]
    # GitHub の URL でないリポジトリは名前を比べられない。push 先は `recover` が利用者のリモートの設定と突き合わせる
    want_repo = repo_of_url(repo) if repo else None
    if want_repo is not None and repo_of_url(held["url"]) != want_repo:
        wrong.append("url")
    return wrong


def with_held(draft: Any, report: Mapping[str, Any]) -> Any:
    """失敗の事象の下書き `draft` に、止まった結果の `outputs.held` を構造化したまま足す（`held_commits` の停止だけ）。"""
    outputs, payload = report.get("outputs"), draft.payload
    held = outputs.get("held") if isinstance(outputs, dict) else None
    if held is None or causes.kind_of(payload["cause"]) != HELD_COMMITS:
        return draft
    return replace(draft, payload={**payload, "outputs": {"held": held}})


def without_held(draft: Any, wrong: Sequence[str]) -> Any:
    """停止の値が工程に合わない失敗の下書きから値を外し、原因を `bad_report` にする（承認を求めない）。`wrong` は合わない項目。"""
    detail = f"worker が報告した停止の値が、この工程のリポジトリ・設計 PR・スプリントブランチに合わない: {'・'.join(wrong)}"
    kept = {k: v for k, v in draft.payload.items() if k != "outputs"}
    return replace(draft, payload={**kept, "cause": causes.cause("bad_report", detail)})


def held_of(payload: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
    """失敗の事象の payload が持つ、`held_commits` の停止の値。ほかの停止は None。"""
    outputs = payload.get("outputs")
    return outputs.get("held") if isinstance(outputs, dict) else None
