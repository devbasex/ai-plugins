"""AskUserQuestion の guard（docs/specifications/ndf-rebuild.md の決定 88・93・#3035）。

質問を中継のシグナルファイル（中継の下）とオーガナイザーの質問の保存先（オーガナイザーのレーン）へ書き、待ちの知らせを
送信待ちへ書く。転送を待つのは中継とオーガナイザーで、hook は待たない。

中継の下では、ロックの中で今の起動（`NDF_RELAY_LAUNCH` と `launch.json`）の質問として書けたときだけ通し、書けなければ
拒否する（#3814 の I7）。拒否にするのはこの記録の失敗だけで、オーガナイザーへの書き込みと待ちの知らせの失敗（例外を含む）は
通し、例外の種類を計測の `forward_errors` に残す（guard の表の `fail_closed` で例外が拒否にならないよう、ここで捕まえる）。
コントラクトの誤りで中継の変数の名前を引けなければ（`signals.keys_known`）、どこにも書かずに通す（#4126 の決定 3）。
中継へ記録できた後に締め切りの割り込みが来たとき（オーガナイザーのロックの待ちなど）も、記録済みの質問は消さずに通す。

計画のレーン（`NDF_RELAY_PLAN`）と外のオーガナイザーのレーン（`NDF_ORGANIZER_DIR`）では、区分の無い質問（I3）と、guard
`reading-check` が `no_record`・`head_moved` とした質問（I5）を、どこにも書かずに拒否する（#4304 の決定 6・8）。この guard は
`fail_closed` で `deny_key` が `none` なので、同じ拒否が続いても案内へ下がらない。拒否は中継の起動ごとに理由ごとに数え、上限
（`relay.lanes-ask` の `denials`・`denials_total`）を越えたら `denied.json` に書く。区分つきの質問を通せば回数を 0 に戻す。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Optional

from ndf.core import actors
from ndf.domains.hooks import outbox, tables
from ndf.domains.hooks.guards import reading_check
from ndf.domains.records import reading_decide as rd
from ndf.domains.relay import signals
from ndf.domains.hooks.verdict import Verdict, deny, passing

_recorded: Optional[dict] = None
"""中継へ記録できた事象の payload（同じ実行の `on_deadline` が受け取る payload と同じオブジェクト）。実行ごとに payload は
新しく解析されるので、前の実行の記録と取り違えない。"""

QUESTION_NOT_RECORDED = "中継が子を止めている途中で、質問を記録できなかった。止まらずに続いていれば、もう一度 AskUserQuestion を呼ぶ"

# レーンの区分の無い質問の拒否の理由。区分を付けて出し直す案内を先頭に、当たらないときの決め方と記録の手段を後に置く（I3）
_RESUBMIT = (
    f"承認ゲート・レッドライン・費用・取り消せない操作などの区分に当たるなら、区分（`metadata.source` の `{reading_check.GATE}` か "
    f"`{reading_check.ASK}`）を付けて出し直す。当たらないときだけ自分で決める（レーンでは区分の無い質問を人へ回さない）。"
)
_REPORT = '決めたことと理由を今の工程の報告に書き、その後で `ndf relay denials-reset "$NDF_RELAY_NAME"` を打つ。'
_NO_SOURCE = {
    "plan": _RESUBMIT
    + "推奨の選択肢で決め、`ndf lanes decided <スプリントのステートマシンの ID> --questions <JSON のファイル> --choice <選んだ選択肢> "
    "--reason <理由>` で記録する。レーンの作業が無くて記録できないときは、" + _REPORT,
    "organizer": _RESUBMIT + _REPORT,
}


def forward_wait() -> float:
    """質問のファイルのロックを待つ秒数（`hook.ask-forward` の `seconds`）。`ask-answered`・`ask-closed` と共通。"""
    return float(tables.policy_value("hook.ask-forward", "seconds"))


def _first_question(tool_input: dict) -> str:
    questions = tool_input.get("questions")
    first = questions[0] if isinstance(questions, list) and questions else None
    text = first.get("question") if isinstance(first, dict) else None
    return text if isinstance(text, str) else ""


def lane_kind(env: Mapping[str, str]) -> Optional[str]:
    """計画のレーンなら `plan`、外のオーガナイザーのレーンなら `organizer`、どちらでもなければ None。"""
    if actors.relay_plan(env):
        return "plan"
    organizer = next(r for r in tables.load("domains/locations.json")["rows"] if r["id"] == "organizer")["env"]
    return "organizer" if env.get(organizer) else None


def no_source_denial(kind: str) -> str:
    """レーン（`lane_kind` の値）の区分の無い質問を拒否する理由。"""
    return _NO_SOURCE[kind]


def check(ctx, svc) -> Verdict:
    global _recorded
    wait = forward_wait()
    lane = lane_kind(ctx.env)
    denied = _lane_denial(ctx, svc, lane, wait) if lane is not None else None
    if denied is not None:  # 前の guard が止めていれば、その理由だけを出す（同じ理由を重ねない）
        return passing(forwarded=[]) if svc.decided else denied
    if svc.decided or not signals.keys_known():  # 前の guard が止めた質問は人へ出ないので、どこへも書かない（#4285）
        return passing(forwarded=[])
    forwarded: list[str] = []
    relay = signals.relay_dir(ctx.env)
    if relay is not None:
        if not _write_relay(relay, ctx, wait, _question_extra(ctx)):
            return deny(QUESTION_NOT_RECORDED)
        _recorded = ctx.payload
        forwarded.append("relay")
        if lane is not None:
            _reset_denials(relay, wait)
    errors = {}
    for name, forward in (("organizer", _to_organizer), ("notify", _to_notify)):
        try:
            if forward(ctx, svc, wait):
                forwarded.append(name)
        except Exception as exc:  # noqa: BLE001 ファイル: 中継の記録の後の転送の失敗は質問を止めず、種類を計測に残す
            errors[name] = type(exc).__name__
    return passing(forwarded=forwarded, forward_errors=errors) if errors else passing(forwarded=forwarded)


def on_deadline(env, payload) -> Optional[str]:
    """エントリポイントの締め切りを過ぎたときの拒否の理由。中継の下なら拒否し、外なら None（通す）。

    この実行の `check` が中継へ記録し終えていれば、その後の転送・知らせの途中の割り込みなので None（記録を残して通す）。
    割り込みが質問を書いた後に来たときに備え、同じ `tool_use_id` の質問をロックを待たずに消す（取れなければ残し、
    `ask-closed` が閉じた質問として消す）。
    """
    if not signals.keys_known():
        return None
    relay = signals.relay_dir(env)
    if relay is None or (_recorded is not None and _recorded is payload):
        return None
    tool_use_id = payload.get("tool_use_id")
    if isinstance(tool_use_id, str) and tool_use_id:
        try:
            signals.drop_question(relay, {"tool_use_id": tool_use_id}, 0, launch=signals.relay_launch(env))
        except OSError:  # 消せなくても拒否は出す（残った質問は ask-closed が消す）
            return QUESTION_NOT_RECORDED
    return QUESTION_NOT_RECORDED


def _lane_denial(ctx, svc, kind: str, wait: float) -> Optional[Verdict]:
    """レーンの質問を拒否するなら拒否の判定（拒否を数える）。通すなら None。

    区分の無い質問は同じ文（質問の並びのハッシュ）ごとの回数と通算を、読み手役の記録で拒否した質問は文が違っても結果の語ごとの
    回数を数える。区分つきで `reading-check` の結果が無い質問（締め切りで呼ばれなかったなど）は、調べられなかった質問として通す。
    """
    category = _category(ctx)
    if category is None:
        key, reason = signals.NO_SOURCE + rd.question_key(ctx.tool_input.get("questions")), no_source_denial(kind)
    else:
        word = reading_check.outcome_of(ctx.payload)
        if word not in (rd.NO_RECORD, rd.HEAD_MOVED):
            return None
        key, reason = word, reading_check.denial(category, [word])
    _count_denial(ctx, key, reason, wait)
    return deny(reason)


def _count_denial(ctx, key: str, reason: str, wait: float) -> None:
    """中継の下なら拒否を数え、上限を越えたら `denied.json` を書く。数えられない・書けないときは数えずに続ける（拒否は変えない）。"""
    relay = signals.relay_dir(ctx.env) if signals.keys_known() else None
    if relay is None:
        return
    launch = signals.relay_launch(ctx.env)
    try:
        got = signals.bump_denial(relay, launch, ctx.session_id, key, wait)
        if got is not None and (got[0] > _denial_limit("denials") or got[1] > _denial_limit("denials_total")):
            signals.write_denied(relay, launch, ctx.session_id, ctx.payload, reason, wait)
    except OSError:  # noqa: NDF401 ファイル: 記録できなくても拒否は出す。上限では止まらず、静かな時間による止まりの判定に任せる
        return


def _reset_denials(relay, wait: float) -> None:
    """通した質問で拒否の回数を 0 に戻す。戻せなければそのまま（次に通した質問が戻す）。"""
    try:
        signals.reset_denials(relay, wait)
    except OSError:  # noqa: NDF401 ファイル: 戻せなくても質問は通す
        return


def _denial_limit(key: str) -> int:
    return int(tables.policy_value("relay.lanes-ask", key))


def _category(ctx) -> Optional[str]:
    """質問の区分（`reading_check.kind_of` の値）。区分の無い質問は None。"""
    return reading_check.kind_of(signals.question_source(ctx.tool_input))


def _question_extra(ctx) -> dict[str, str]:
    """質問のファイルへ足す項目。区分つきの質問は読み手役の記録の検査の結果（結果が無ければ `unreadable`）を持つ。"""
    if _category(ctx) is None:
        return {}
    return {"reading": reading_check.outcome_of(ctx.payload) or "unreadable"}


def _to_organizer(ctx, svc, wait: float) -> bool:
    """オーガナイザーのレーンなら質問の保存先へ書けたか。"""
    lane = signals.organizer_question_path(ctx.env)
    return lane is not None and signals.write_question(lane, ctx.session_id, ctx.payload, wait, extra=_question_extra(ctx))


def _to_notify(ctx, svc, wait: float) -> bool:
    """知らせの送り先があれば待ちの知らせを送信待ちへ書いたか。"""
    if not outbox.notify_configured(ctx.env):
        return False
    payload = {"text": _first_question(ctx.tool_input), "cwd": ctx.cwd, "session_id": ctx.session_id}
    outbox.enqueue(svc.state_dir, "question", payload, ctx.env)
    outbox.kick(svc.state_dir, ctx.env)
    return True


def _write_relay(relay, ctx, wait: float, extra: Mapping[str, str]) -> bool:
    """中継の質問のファイルへ今の起動の質問として書けたか。書けない `OSError` も偽（質問を拒否する側へ倒す）。"""
    try:
        return signals.write_question(
            relay / signals.QUESTION_FILE, ctx.session_id, ctx.payload, wait, launch=signals.relay_launch(ctx.env), extra=extra
        )
    except OSError:  # noqa: NDF401 ファイル: 書けなければ質問を拒否する（I7）
        return False
