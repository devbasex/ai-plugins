"""回答の返送の部品（#4304）: 返送の対象の選び方・会話へ入力する回答の 1 行・ラッパーへの受け渡し・渡した記録と閉じ方。

- 返送の対象は、回答（`request_answered`）かリリースの結果（`release_recorded`）があり、開いているレーンのリクエスト
- レーンが受け取ったかは、レーンの作業の行全体の再開（`act` を持たない `row_resumed`）の番号が回答の `row_answered` の番号以上か。
  予約を指定した再開は、予約に載せた回答だけの受領なので数えない（#5151）。待機を出る手の予約に覆われたリクエスト（`waits.covering`）は、
  予約の行で、予約の `act` を持ち `answered` にそのキーを含む `row_resumed`（`waits.acted`）だけで受け取ったとみなす
  （#5151 の決定 4。一部の承認だけを受け取った再開で、残りを閉じない）。予約から待ちに戻されたリクエスト（最後の記録が
  `standby_returned`）は、次の予約がそのキーの受領を記録するまで受け取っていないとする
- リクエストは受け取った記録の後に閉じる（I1）。予約に覆われず、レーンの作業も特定できなかった回答だけは、渡した記録で閉じる

耐久ワークフロー（`run.deliver`）が使い、ここでは手を選ばない。
"""

from __future__ import annotations

import subprocess
from collections.abc import Mapping, Sequence
from typing import Any, Literal, NamedTuple, Optional, get_args

from ndf.contracts import limits, result
from ndf.progress import lane, model
from ndf.progress import plan as table
from ndf.progress.lane import launch
from ndf.progress.lane.types import APPROVAL_WAIT, Wait
from ndf.progress.plan.run_decide import DELIVERY_FAILED, WATCHED_STATES

# 回答を渡した経路（`answer_delivered` の `via`）: 開いた質問の画面へ入力した・回答の後の起動し直しで渡した・
# 待機を出る手の予約で、受領の証拠（入力の結果 `entered`・予約の `act` を持つ `row_resumed`）から後で補った（#5151）
VIA_SCREEN, VIA_LAUNCH, VIA_RECONCILE = "screen", "launch", "reconcile"
# 返送できないことを知らせるリクエスト（種類は `run_decide.DELIVERY_FAILED`）の中身で、返送の対象のリクエストのキーを持つ項目
DELIVERY_FIELD = "deliver"
# `ndf relay answer` を待つ時間のうち、ラッパーの入力を待つ上限（`answer_seconds`）の外の、サブコマンドの起動と結果の出力の秒
STARTUP_SECONDS = 30.0


class Delivery(NamedTuple):
    """スナップショットの `deliveries` の 1 件。`row` はレーンの作業のキーで、特定できなければ空の文字列。"""

    request: str
    lane: str
    row: str
    delivered: bool
    resumed: bool
    failed_open: bool


def _row_of(request: lane.Request, rows: list[lane.LaneRow]) -> Optional[lane.LaneRow]:
    """回答を載せたレーンの作業。回答の記録の `row`、無ければリクエストの中身の `sprint_state`（`plan.SPRINT_STATE`）で引く。"""
    key = request.answer.get("row") if request.answer is not None else None
    if key:
        return next((r for r in rows if r.key == key), None)
    sprint_id = request.body.get(table.SPRINT_STATE)
    return next((r for r in rows if r.sprint_id == sprint_id), None) if sprint_id else None


def _received(view: lane.PlanView, request: lane.Request, rows: list[lane.LaneRow]) -> tuple[str, bool]:
    """回答を載せたレーンの作業のキー（特定できなければ空の文字列）と、レーンが回答を受け取ったか。

    予約に覆われたリクエストは、予約の行（`StandbyMark.row`）を作業とし、`waits.acted` が真のときだけ受け取ったとする。
    予約から待ちに戻されたリクエスト（そのキーの最後の記録が `standby_returned`）は、次の予約がそのキーの受領を記録するまで
    受け取っていないとする。戻した後に別の回答のために打たれた行全体の再開で、戻した回答まで受け取ったことにしないためである。
    どちらでもないリクエストは、行全体の再開の番号（`LaneRow.resumed_whole_seq`）が回答の番号以上かで比べる。"""
    wait = Wait(APPROVAL_WAIT, request.key)
    mark = lane.waits.covering(view, str(request.lane), wait)
    if mark is not None:
        row = next((r for r in rows if r.key == mark.row), None)
        return mark.row, row is not None and lane.waits.acted(row, mark, request.key)
    returned = view.standby_marks.get((str(request.lane), wait.reason, wait.key))
    if returned is not None:
        return returned.row, False
    row = _row_of(request, rows)
    if row is None:
        return "", False
    return row.key, 0 < row.answered_seq <= row.resumed_whole_seq


def acknowledged(found: Delivery) -> bool:
    """返送待ちのリクエストが、レーンの受け取りの記録を持つか（作業があれば `resumed`、無ければ渡した記録 `delivered`）。"""
    return found.resumed if found.row else found.delivered


def pending(view: lane.PlanView, rows: Mapping[str, list[lane.LaneRow]]) -> list[Delivery]:
    """返送の対象のリクエストを、計画のレーンの並びの順（同じレーンの中は開いた順）で返す純粋な関数。"""
    failing = {r.body.get(DELIVERY_FIELD) for r in view.open_requests() if r.body.get("kind") == DELIVERY_FAILED}
    order = {name: i for i, name in enumerate(view.lanes)}
    targets = [r for r in view.open_requests() if r.lane in order and (r.answer is not None or r.release is not None)]
    out = []
    for r in sorted(targets, key=lambda r: order[str(r.lane)]):
        key, received = _received(view, r, rows[str(r.lane)])
        out.append(Delivery(r.key, str(r.lane), key, r.delivered is not None, received, r.key in failing))
    return out


def _single_line(text: Any) -> str:
    return " ".join(str(text).split())


def _what(request: lane.Request) -> str:
    """回答の部分（リリースの結果ではバージョンとリリース記録の PR、`returned` では理由）。"""
    done = request.release
    if done is not None:
        got = [
            f"バージョン {done['version']}" if done.get("version") else "",
            f"リリース記録の PR {done['release']}" if done.get("release") else "",
        ]
        extra = "・".join(g for g in got if g)
        return f"リクエスト {request.key} のまとめたリリースの結果: {done['result']}" + (f"（{extra}）" if extra else "")
    answer = request.answer
    if answer is None:
        raise ValueError(f"リクエスト {request.key} には回答もリリースの結果も無い")
    reason = _single_line(answer["reason"])
    if answer["result"] == table.RETURNED:
        return f"リクエスト {request.key} の回答: {table.RETURNED}（理由: {reason}）"
    return f"リクエスト {request.key} の回答: {_single_line(answer['result'])}（{reason}）"


def _argv_text(command: Mapping[str, Any]) -> str:
    """打てるコマンドの文。`ask` のキーは `--<キー> <<キー>>` として後ろに足し、打つ側が埋める。"""
    asks = [f"--{k} <{k}>" for k in command["ask"]] if "ask" in command else []
    return " ".join([*(str(a) for a in command["argv"]), *asks])


def _resume_line(
    requests: Sequence[lane.Request], row: Optional[lane.LaneRow], loop: Optional[str], takeover: bool, act: Optional[str]
) -> str:
    """回答の部分を並べた後に、末尾で 1 回だけ再開（`row resumed`）と工程の続行を指示する 1 行。`act` があれば `row resumed` に
    `--act` と載せた回答ごとの `--answered` を付ける。レーンの作業が無ければ回答の部分だけ。"""
    what = "。".join(_what(r) for r in requests)
    if row is None or not row.sprint_id:
        return f"{what}。"
    answered = [r.key for r in requests] if act is not None else []
    *before, going_on = launch.resume_commands(row.sprint_id, loop, takeover, act, answered)
    steps = "、次に ".join(f"`{_argv_text(c)}`" for c in before)
    session = "（<session> は今の会話のセッションの ID）" if any(c.get("ask") for c in before) else ""
    return f"{what}。最初に {steps} を打ち{session}、続けて `{_argv_text(going_on)}` で工程を続ける。"


def answer_line(
    plan: str, request: lane.Request, row: Optional[lane.LaneRow], loop: Optional[str], takeover: bool = False, act: Optional[str] = None
) -> str:
    """会話へ入力する 1 行（改行を含まない）。回答・最初に打つ `ndf lanes row resumed`・続け方をこの順に持つ。

    `loop` は開発ループの行のループの名前（`launch.loop_of`）。レーンの作業が無い（`row` が None かスプリントの ID が無い）
    回答では、回答の部分だけを持つ。`plan` は呼び手の文脈で、1 行には入れない（ラッパーは計画のレーンのもの）。
    `takeover` なら、開発ループの行は消えた会話のキーの引き継ぎを `row resumed` より前に置く（#4575 の決定 8。
    回答の後の起動の `run.first_input` と同じ）。`act` があれば `row resumed` に予約の手のキーとこのリクエストのキーを載せる（#5151）。
    """
    del plan
    return _resume_line([request], row, loop, takeover, act)


def leave_line(plan: str, requests: Sequence[lane.Request], row: lane.LaneRow, loop: Optional[str], act: str, takeover: bool) -> str:
    """待機を出る手の入力の 1 行（#5151 の「回答が複数あるとき」）。覆った回答の部分を渡した順（計画の並びの順）に並べ、末尾で
    1 回だけ `row resumed --act <act> --answered <キー>...` と工程の続行を指示する。工程の続行の指示が 1 つなので、conductor は
    すべての回答を読んでから工程を進める。回答が 1 件なら `answer_line(..., act=act)` と同じ 1 行。"""
    del plan
    return _resume_line(requests, row, loop, takeover, act)


def answer_seconds() -> float:
    """`ndf relay answer` がラッパーの入力の結果を待つ上限の秒（`relay.lanes-ask` の `answer_seconds`）。"""
    return float(limits.value("relay.lanes-ask", "answer_seconds"))


# `ndf relay answer --withdraw` の結果。`busy` はラッパーの排他を取れないか結果を読めない（取り下げたか分からない）
Withdrawal = Literal["withdrawn", "taken", "settled", "busy"]
WITHDRAWN: Withdrawal = "withdrawn"


def _relay_answer(wrapper: str, tool_use_id: str, extra: Sequence[str], run: Optional[Any]) -> tuple[Optional[dict[str, Any]], str]:
    """`ndf relay answer <ラッパー> --tool-use-id <ID> <extra>` を打ち、最後の結果 JSON と、読めないときの理由の文を返す。

    コマンドを待つ時間は `answer_seconds` に起動の秒を足した長さにする。`run` は `subprocess.run` の代わり（テスト用）。"""
    argv = [str(launch.entry()), "relay", "answer", wrapper, "--tool-use-id", tool_use_id, *extra]
    runner = run if run is not None else subprocess.run
    wait_seconds = answer_seconds() + STARTUP_SECONDS
    try:
        done = runner(argv, capture_output=True, text=True, check=False, timeout=wait_seconds)
    except subprocess.TimeoutExpired:
        return None, f"ndf relay answer が {wait_seconds:g} 秒で終わらない"
    except OSError as exc:
        return None, f"ndf relay answer を打てない: {exc}"
    out = launch.last_json(done.stdout)
    if out is None or "status" not in out or "summary" not in out:
        tail = done.stderr.strip()[-300:]
        return None, f"ndf relay answer の結果を読めない: {tail if tail else f'終了コード {done.returncode}'}"
    return out, ""


def _pending_attempt(out: Mapping[str, Any]) -> Optional[str]:
    """未確定（`pending`）の結果が持つ試行の ID。`ndf relay answer` は `cause.instance` に載せる（#5151）。無ければ None。"""
    cause = out.get("cause")
    got = cause.get("instance") if isinstance(cause, dict) else None
    return got if isinstance(got, str) and got else None


def _withdraw_outcome(out: Mapping[str, Any]) -> Any:
    """`ndf relay answer --withdraw` の結果が `metrics.withdraw` に載せた取り下げの結果（#5151）。無ければ None。"""
    metrics = out.get("metrics")
    return metrics.get("withdraw") if isinstance(metrics, dict) else None


def to_wrapper(wrapper: str, tool_use_id: str, line: str, run: Optional[Any] = None, require_cache: bool = False) -> dict[str, Any]:
    """`ndf relay answer` を打ち、`{"ok": 真偽, "detail": 文}` を返す。`ok` はラッパーが回答の 1 行を会話へ入力したときだけ真。

    `require_cache` なら `--require-cache` を付ける（#5151 の決定 2）。入らなかった結果は 2 つに分ける。確定して入らない
    （原因が `cache_expired`・`unsupported`・`no_question`・`not_entered`）なら `settled` と `cause` を、結果の待ち時間を過ぎた未確定（原因 `pending`）なら `pending` と
    `attempt`（結果の `cause.instance`）を足す。呼び手は未確定の試行を `withdraw_attempt` で取り下げてから次の手を決める。
    """
    out, unreadable = _relay_answer(wrapper, tool_use_id, ["--line", line, *(["--require-cache"] if require_cache else [])], run)
    if out is None:
        return {"ok": False, "detail": unreadable}
    if out["status"] == result.OK:
        return {"ok": True, "detail": str(out["summary"])}
    cause = out.get("cause")
    kind = cause["kind"] if isinstance(cause, dict) and "kind" in cause else out["status"]
    got: dict[str, Any] = {"ok": False, "detail": f"{kind}: {out['summary']}"}
    if kind in ("cache_expired", result.UNSUPPORTED, "no_question", "not_entered"):
        got.update(settled=True, cause=kind)
    elif kind == "pending":
        got.update(pending=True, attempt=_pending_attempt(out))
    return got


def withdraw_attempt(wrapper: str, tool_use_id: str, attempt: str, run: Optional[Any] = None) -> Withdrawal:
    """未確定の試行 `attempt` の回答の要求を取り下げる（`ndf relay answer --withdraw <attempt>`。#5151 の決定 8）。

    `withdrawn` は要求を消せた（この試行は入らない）、`taken` はラッパーが既に要求を取った（結果を待つ）、`settled` は既に結果がある、
    `busy` はラッパーの排他を取れなかった。結果は `metrics.withdraw` で受け取る。結果を読めないときも、取り下げたと確かめられないので `busy` を返す（次の周で確かめ直す）。
    試行が入らないとみなしてよいのは `withdrawn` だけで、ほかの 3 つでは呼び手は予約を残し、次の周でこの試行の結果を確かめる。
    """
    out, _ = _relay_answer(wrapper, tool_use_id, ["--withdraw", attempt], run)
    got = _withdraw_outcome(out) if out is not None else None
    return got if isinstance(got, str) and got in get_args(Withdrawal) else "busy"  # type: ignore[return-value]


def watched_open(view: lane.PlanView, request: str) -> Optional[lane.Request]:
    """計画が動いていて（区切りで止めた計画を含む）リクエストが開いていれば、そのリクエスト。ほかは None の純粋な関数。"""
    found = view.requests.get(request)
    if view.state not in WATCHED_STATES or found is None or found.closed is not None:
        return None
    return found


def _watched_request(conn: Any, plan_id: str, request: str) -> Optional[tuple[lane.PlanView, dict[str, list[lane.LaneRow]]]]:
    """計画の錠を取り、計画が動いていて（区切りで止めた計画を含む）リクエストが開いていれば、読み直した計画と順番表。ほかは None。"""
    lane.lock_plan(conn, plan_id)
    view, rows = lane.read_view(conn, plan_id)
    if watched_open(view, request) is None:
        return None
    return view, rows


def _append_delivered(conn: Any, plan_id: str, request: str, via: str) -> None:
    """回答を渡した記録（`answer_delivered`。書き込み元は耐久ワークフロー）を経路 `via` で追記する。"""
    table._append(conn, plan_id, [model.EventDraft("answer_delivered", model.WORKFLOW_ACTOR, request, payload={"via": via})])


def record_delivered(conn: Any, plan_id: str, request: str, via: str) -> bool | None:
    """回答を渡した記録（`answer_delivered`）を書く。同じ経路の記録が既にあれば書かずに偽。

    計画が動いていない・リクエストが閉じていれば書かずに None（判断が読み直す）。
    """
    got = _watched_request(conn, plan_id, request)
    if got is None:
        return None
    if got[0].requests[request].delivered == via:
        return False
    _append_delivered(conn, plan_id, request, via)
    return True


def close_delivered(conn: Any, plan_id: str, request: str) -> bool | None:
    """レーンが受け取った記録（`_received`）を確かめ、リクエストを閉じる（`request_closed`。書き込み元は耐久ワークフロー）。

    予約に覆われたリクエストは、予約の行に、予約の `act` を持ち `answered` にそのキーを含む `row_resumed` があるときだけ閉じる
    （#5151 の決定 4）。作業のキーには予約の行が入るので、渡した記録だけでは閉じない。その `row_resumed` が受領の証拠なので、予約より後の
    渡した記録（`answer_delivered`）が無ければ経路 `reconcile` で補ってから閉じる（続きの起動で受領したとき、待機を出る手は起動の成功では書かない）。

    予約に覆われず、レーンの作業も特定できなかった回答だけは、渡した記録で閉じる。受け取った記録が無ければ書かずに偽。計画が動いていない・
    リクエストが閉じていれば書かずに None。
    """
    got = _watched_request(conn, plan_id, request)
    if got is None:
        return None
    view, rows = got
    found = next((d for d in pending(view, rows) if d.request == request), None)
    if found is None or not acknowledged(found):
        return False
    mark = lane.waits.covering(view, found.lane, Wait(APPROVAL_WAIT, request))
    if mark is not None and view.requests[request].delivered_seq < mark.seq:
        _append_delivered(conn, plan_id, request, VIA_RECONCILE)
    table.close_request(conn, plan_id, request, f"レーン {found.lane} が回答を受け取った", model.WORKFLOW_ACTOR)
    return True
