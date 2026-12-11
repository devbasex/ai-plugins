"""見守りプロセス（`ndf lanes keep`。#4304）の判断。ファイルも時計も読まない純粋な関数である。

見守りプロセス（`ndf.progress.plan.keep`）は、見回り 1 回の観測（`Seen`）をこの判断へ渡し、次の手を 1 つ受ける。

- `start`: 子（`ndf lanes run <計画>`）を起動する
- `watch`: 次の見回りまで待つ
- `wait`: 異常に終わった子を起動し直すまで `seconds` 秒待つ。間隔は倍々に広げ、`Policy.max_seconds` で止める
- `migrate`: 導入済みのバージョンの形の番号が自分と同じなので、そのバージョンへ移る
- `tell_format`: 形の番号が違うので移らず、1 回だけ知らせる（I8）
- `give_up`: 同じ失敗が `Policy.attempts` 回続いたので、起動し直しをやめる
- `finish`: 子が計画の終わりの語で終わった

失敗の回数は、子が `Policy.stable_seconds` 以上動き続けた場合だけ 0 に戻す。見回りの間隔より短い値で戻すと、
起動して数分で落ちる子の回数が毎回戻り、起動し直しをやめられない。子が記録された失敗（`workflow_failed`）で止まったときは、
起動し直しても同じ記録を返すだけなので、回数を数えずに 1 回目で起動し直しをやめる（#5550）。

起動し直しをやめた知らせの理由と項目（`notice_of`）は、子の `summary` を使わず、止まりの種類の表の固定の文と、既知の値
（`Known`）へ解決できた項目だけから組む。古い子や汎用の失敗の結果は、例外の本文（資格情報を含みうる）を `summary` に載せうる。
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, NamedTuple, Optional

from ndf.contracts import causes
from ndf.progress.plan import run_decide

# 耐久ワークフローを起動し直せないこと・形の番号の違いを知らせるリクエストの種類（`gave_up` が起動し直しをやめたかを持つ）
RUN_DOWN = "run_down"
# 起動し直しの間隔と上限を持つ上限の名前（承認の後のマージを実行し直す上限も `attempts` を読む。#5119）
LIMITS = "parallel-run.keep"
# 計画の終わりの語。子がこの語で終わったら起動し直さない
FINAL_OUTCOMES = (
    run_decide.OUTCOME_COMPLETED,
    run_decide.OUTCOME_STOPPED,
    run_decide.OUTCOME_PAUSED,
    run_decide.OUTCOME_CANCEL_FAILED,
)
# 知らせの原因（`cause`）。子の止まりの種類（結果 JSON の `cause.kind`）を 3 つに畳む
STORE_BUSY, WORKFLOW_FAILED, OTHER = "store_busy", "workflow_failed", "other"
# 原因が `other` のときの理由の固定の文
OTHER_MEANING = "見守りプロセスの子が異常に終わった"
# 例外が止まりの種類を持たないときの `error.summary`（`run_failed.failure_of` が載せ、知らせはこの文か止まりの種類の表の文だけを載せる）
NO_SUMMARY = "例外の本文は記録 `log` にある"
# `--rerun` を付けたコマンドの前に確かめること・返送の対象を特定できなかったときにすること
CHECK_OUTSIDE = "外の操作（レーンへの返送・リリースの GitHub の操作）が済んでいないことを確かめてから打つ"
CHECK_REQUESTS = (
    "どのリクエストが返送の対象かを記録から特定できなかった。--rerun を付けて打たず、レーンの会話の記録と画面で確かめられた範囲を"
    "添えて利用者へ戻す"
)
# 子が記録された失敗で止まったが、実行記録を読めず、記録された失敗かを確かめられなかったときに足す文
# 実行記録の読み直しを打ち切ったときに `run.log` へ残す語
REVERIFY_ENDED = "読み直しを打ち切った"
UNVERIFIED = (
    "実行記録を読めず、記録された失敗かを確かめられなかった。見守りプロセスが実行記録を読み直し、読めたらこの知らせを閉じて、"
    "確かめた原因を載せた知らせを開き直す。開き直されず、run.log に、この知らせのキーを付けた「"
    + REVERIFY_ENDED
    + "」の行が残ったときは、計画を始めたときと同じ"
    "認証先・アカウント・課金先の環境だと確かめてから ndf lanes start --resume {plan} で再開する（打った人の環境が以後の起動に使われる）"
)
# 見守りプロセスが居らず起動し直せない計画の警告（`ndf lanes wait` と、`status` などのサブコマンドが載せる）。
# 起動し直しをやめた知らせがあれば、その原因ごとの手順を通常の再開より先にする
KEEPER_DOWN = (
    "計画 {plan} の見守りプロセスが居ない。起動し直しをやめた知らせ（gave_up が真の run_down）が開いていれば、その原因ごとの手順で続ける。"
    "開いていなければ、計画を始めたときと同じ認証の環境で ndf lanes start --resume {plan} を打ち直す"
)


@dataclass(frozen=True)
class Seen:
    """見回り 1 回の観測。`child` は `none`・`running`・`exited`、`uptime` は子が起動してからの秒。

    `formats` は導入済みのバージョンの形の番号の比べの結果（`same`・`different`・`missing`）。打たなかった・
    読めなかった見回りでは None。
    """

    child: str
    outcome: Optional[str]
    error: Optional[str]
    installed: Optional[str]
    formats: Optional[str]
    uptime: float = 0.0
    kind: Optional[str] = None
    failure: Optional[dict[str, Any]] = None


@dataclass(frozen=True)
class State:
    """判断の状態。`own` は自分のバージョン、`checked` は形の番号を判定できた導入済みのバージョン。"""

    own: str
    failures: int = 0
    last_error: Optional[str] = None
    told_format: bool = False
    checked: Optional[str] = None


class Step(NamedTuple):
    """次の手。`kind` はモジュールの説明の手の名前。"""

    kind: str
    seconds: float = 0.0
    reason: Optional[str] = None


@dataclass(frozen=True)
class Policy:
    """起動し直しの間隔と上限と、失敗の回数を戻すまでに子が動き続ける秒（`contracts/limits/parallel-run.keep.json`）。"""

    seconds: float
    max_seconds: float
    attempts: int
    stable_seconds: float


def needs_probe(state: State, installed: Optional[str]) -> bool:
    """導入済みのバージョンの形の番号を読む必要があるか（自分とも判定済みとも違うときだけ）。"""
    return installed is not None and installed not in (state.own, state.checked)


def decide(policy: Policy, state: State, seen: Seen) -> tuple[Step, State]:
    """見回りの観測から次の手と次の状態を返す。上から順に、最初に当たった条件で決まる。"""
    if seen.child == "none":
        return Step("start"), state
    if seen.child == "exited":
        return _exited(policy, state, seen)
    if seen.installed != state.own and seen.formats is not None:
        return _probed(state, seen)
    return Step("watch"), replace(state, failures=0) if seen.uptime >= policy.stable_seconds else state


def _exited(policy: Policy, state: State, seen: Seen) -> tuple[Step, State]:
    if seen.outcome in FINAL_OUTCOMES:
        return Step("finish"), state
    if seen.kind == WORKFLOW_FAILED:
        return Step("give_up", reason=seen.error), replace(state, last_error=seen.error)
    failed = replace(state, failures=state.failures + 1, last_error=seen.error)
    if failed.failures >= policy.attempts:
        return Step("give_up", reason=seen.error), failed
    seconds = min(policy.seconds * 2**state.failures, policy.max_seconds)
    return Step("wait", seconds=seconds, reason=seen.error), failed


def _probed(state: State, seen: Seen) -> tuple[Step, State]:
    """形の番号を読めた見回り。違う番号の知らせは 1 回だけで、判定したバージョンは打ち直さない。"""
    if seen.formats == "same":
        return Step("migrate"), state
    judged = replace(state, checked=seen.installed)
    if seen.formats == "different" and not state.told_format:
        return Step("tell_format", reason=seen.installed), replace(judged, told_format=True)
    return Step("watch"), judged


def restartable(counted: Sequence[str], gave_up: bool) -> bool:
    """サブコマンドが見守りプロセスを起動し直してよい計画か。

    `counted` は計画を始めた環境にあった秘密の変数の名前（残せないので、違う認証と課金先で起動しうる）、
    `gave_up` は起動し直しをやめた知らせが開いているか。
    """
    return not counted and not gave_up


@dataclass(frozen=True)
class Known:
    """知らせの項目を解決する既知の値。`steps` は耐久ステップの名前、`errors` は読み込んだ例外のクラスの名前、
    `runs` は実行記録で状態が `ERROR` のこの計画の実行の ID（実行記録を読めなかったときは None）。"""

    steps: frozenset[str]
    errors: frozenset[str]
    runs: Optional[frozenset[str]] = frozenset()


def notice_cause(kind: Optional[str]) -> str:
    """子の止まりの種類を、知らせの原因（`store_busy`・`workflow_failed`・`other`）へ畳む。"""
    return kind if kind in (STORE_BUSY, WORKFLOW_FAILED) else OTHER


def _in(value: object, pool: Collection[str]) -> bool:
    """`value` が文字列で `pool` にあるか（辞書・配列など文字列でない値は無いとして扱う）。"""
    return isinstance(value, str) and value in pool


def _summary_of(value: object) -> str:
    """`error.summary` を止まりの種類の表の文に解決する。表に無い文（子の本文）は使わない。"""
    known = {r.meaning for r in causes.rows().values()}
    return value if isinstance(value, str) and _in(value, known) else NO_SUMMARY


def notice_of(
    plan: str,
    cause: str,
    code: Optional[int],
    failure: Optional[dict[str, Any]],
    known: Known,
) -> tuple[str, dict[str, Any]]:
    """知らせの理由の文と、知らせへ載せる項目を組む。子の `summary` は使わない。

    `workflow_failed` は、`failure.workflow` が実行記録にあるこの計画の失敗した実行の ID（`known.runs`）のときだけ項目を載せ、
    当たらなければ `other` として組む。実行記録を読めなかった（`known.runs` が None）ときは、`other` の理由に、確かめられなかったことと
    再開の仕方（`UNVERIFIED`）を足す。載せる ID は記録から得た値で、子の値ではない。`step`・`error.type` も `known` にある値だけを
    載せる。文字の形では判定しない（英数字と `_` だけの資格情報も通る）。
    """
    got = failure if isinstance(failure, dict) else {}
    workflow = got.get("workflow") if known.runs is not None and _in(got.get("workflow"), known.runs) else None
    if cause != WORKFLOW_FAILED or workflow is None:
        meaning = causes.row(cause).meaning if cause == STORE_BUSY else OTHER_MEANING
        unverified = cause == WORKFLOW_FAILED and known.runs is None
        return f"終了コード {code}（{meaning}）" + (f"。{UNVERIFIED.format(plan=plan)}" if unverified else ""), {}
    error = got.get("error") if isinstance(got.get("error"), dict) else {}
    step = got["step"] if _in(got.get("step"), known.steps) else None
    # 既知の値に解決できない例外のクラスは `unknown` にする
    kind = error["type"] if _in(error.get("type"), known.errors) else "unknown"
    rerun = got.get("rerun") is True
    items: dict[str, Any] = {"workflow": workflow}
    if step is not None:
        items["step"] = step
    items["error"] = {"type": kind, "summary": _summary_of(error.get("summary"))}
    items["command"] = f"ndf lanes start --resume {plan}" + (f" --rerun {workflow}" if rerun else "")
    where = f"ステップ {step}・{kind}" if step is not None else kind
    notes = [f"{causes.row(WORKFLOW_FAILED).meaning}（{where}）。{items['command']} で続ける"]
    if rerun:
        notes.append(CHECK_OUTSIDE)
    if step == "deliver":
        items["requests"] = got.get("requests") if isinstance(got.get("requests"), list) else None
        if items["requests"] is None:
            notes.append(CHECK_REQUESTS.format(plan=plan))
    return "。".join(notes), items


def requests_in(requests: object, owners: Mapping[str, Optional[str]]) -> Optional[list[dict[str, str]]]:
    """知らせの `requests` を、計画に保存したリクエストとそのレーン（`owners`: キー → レーン）と突き合わせる。

    すべての組が保存した組と一致したときだけ一覧を返す。1 つでも一致しない組があれば、子の一覧からはどのリクエストが
    レーンへ届いたかを判断できないので、読めないとき（None）と同じに扱う。
    """
    if not isinstance(requests, list):
        return None
    kept: list[dict[str, str]] = []
    for r in requests:
        key = r.get("request") if isinstance(r, dict) else None
        lane = owners.get(key) if isinstance(key, str) else None
        if lane is None or r.get("lane") != lane:
            return None
        kept.append({"request": key, "lane": lane})
    return kept


def checked_requests(plan: str, body: dict[str, Any], owners: Mapping[str, Optional[str]]) -> tuple[dict[str, Any], Optional[str]]:
    """知らせの本文の `requests` を突き合わせた本文と、突き合わせで一覧を読めなくなったときに理由へ足す文を返す。"""
    if "requests" not in body:
        return body, None
    kept = requests_in(body["requests"], owners)
    if kept is None and body["requests"] is not None:
        note = CHECK_REQUESTS.format(plan=plan)
        reason = f"{body['reason']}。{note}" if body.get("reason") else note
        return {**body, "requests": None, "reason": reason}, note
    return {**body, "requests": kept}, None
