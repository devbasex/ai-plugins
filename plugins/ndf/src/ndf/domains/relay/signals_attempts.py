"""回答の要求（`answer.json`）の書き込みと、試行ごとの SSOT（`answer-attempts/<試行の ID>.json`）・取り下げの目印（`answer-withdrawals/<試行の ID>`）。signals から分けた（#5151）。

書き方と排他は signals と同じ（質問のファイルの排他 `STOP_LOCK` の中で書く）。ファイルの役割は signals のモジュールの説明の表にある。
"""

from __future__ import annotations

import os
import re
from contextlib import suppress
from pathlib import Path
from typing import Any, Optional

from ndf.domains.relay import signals

# 試行ごとの SSOT の保存先（`<試行の ID>.json`）と、試行の ID の形（ファイルの名前に使う）。状態は取り下げ・ラッパーが要求を取った・結果（#5151）
ANSWER_ATTEMPTS_DIR = "answer-attempts"
ATTEMPT_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
WITHDRAWN, TAKEN = "withdrawn", "taken"
ATTEMPT_STATES = (WITHDRAWN, TAKEN, *signals.ANSWER_RESULTS)
# 取り下げた試行の目印の保存先。SSOT をすべて読まずに見つけるために置く（#5151）
ANSWER_WITHDRAWALS_DIR = "answer-withdrawals"
# ラッパーが回答の要求について対応する項目（`wrapper.json` の `answer_features`。無い状態のファイルは対応しない旧いラッパー。#5151）
WITHDRAW = "withdraw"
ANSWER_FEATURES = ("attempt", "require_cache", WITHDRAW)


def write_answer(directory: Path, tool_use_id: str, line: str, wait: float, attempt: str, require_cache: bool = False) -> str:
    """同じ ID の質問が開いていれば `answer.json` を書き、`written` を返す。開いていなければ何も書かずに `no_question`。

    質問のファイルと同じ排他の中で、開いている質問の ID を確かめてから書く。要求には試行の ID（`attempt`）と、会話のキャッシュが
    生きているときだけ渡すか（`require_cache`）を載せる。排他を `wait` 秒までに取れなければ `busy`。`written` は渡せたことを表さない
    （渡せたかはラッパーが試行の SSOT と `answer-result.json` に書く。#4304・#5151）。

    ラッパーがまだ取っていない前の試行の要求は、1 回の rename で新しい要求に置き換わる。置き換えの前に前の試行へ何も記録しないので、
    新しい要求を保存できずに終わっても、前の要求はそのまま残ってラッパーが処理する。置き換わった前の試行は、SSOT が無く要求も
    残っていないので、取り下げが `withdrawn` と判定する（ラッパーは SSOT に `taken` を書いてから要求を消すので、SSOT の無い試行は入力されない）。

    前の試行の `entered` 以外の結果（`failed`・`cache-expired`）は、同じ排他の中で `answer-result.json` から消す。消す時点は、
    前の結果に試行の ID があるかで分ける。
    - 試行の ID が無い結果（試行の ID に対応しない旧いラッパーが書いた結果）: 旧いラッパーの今回の結果も試行の ID を持たず、
      `ndf relay answer` は両者を見分けられない。そこで要求を書く前に消し、消せなければ要求を書かずに `stale` を返す（もう一度実行できる）
    - 試行の ID がある結果: 今回の試行と ID が違うので取り違えない。要求を置き換えた後に消し、消せなくても `written` を返す
    """
    with signals.held(directory / signals.STOP_LOCK, wait) as got:
        if not got:
            return "busy"
        try:
            question = signals.read_question(directory)
        except signals.SignalError:  # 読めない質問は ID を確かめられないので、開いていないとして書かない
            question = None
        if question is None or signals.question_id(question) != tool_use_id:
            return "no_question"
        before = signals.read_answer_result(directory)
        if before is not None and before["result"] == "entered":
            before = None
        if before is not None and not isinstance(before.get("attempt"), str):
            try:
                signals.drop(directory, signals.ANSWER_RESULT_FILE)
            except OSError:  # noqa: NDF401 ファイル: 旧いラッパーの今回の結果と見分けられないので、要求を書かずにやり直しを求める
                return "stale"
            before = None
        request = {"tool_use_id": tool_use_id, "line": line, "attempt": attempt, "require_cache": require_cache, "at": signals.now_iso()}
        signals.replace_json(directory / signals.ANSWER_FILE, request)
        _clear_withdrawals(directory, attempt)
        if before is not None:
            with suppress(OSError):  # noqa: NDF402 ファイル: 要求は確定した。試行の ID が違う前の結果は今の試行の結果と読まない
                signals.drop(directory, signals.ANSWER_RESULT_FILE)
        return "written"


def _clear_withdrawals(directory: Path, attempt: str) -> None:
    """次の試行の要求を書いた後に、ほかの試行の取り下げの記録を消す（排他の中で呼ぶ。#5151 の r5-1・r14-1）。

    呼び出し元は次の試行へ移ったので、前の試行の取り下げはもう実行されない。消した試行は SSOT も要求も無いので、取り下げを
    もう一度実行しても `withdrawn` を返す。取り下げ以外の記録（`taken`・結果）は `settled`・`taken` の判定に使うので残す。
    取り下げの目印（`ANSWER_WITHDRAWALS_DIR`）だけを列挙するので、取り下げが無ければ確定した試行の件数によらず読むのは目印の
    保存先の 1 回だけである。消せない記録と目印は残す（同じ判定を返すので、次の要求で消し直す）。
    """
    marks = directory / ANSWER_WITHDRAWALS_DIR
    try:
        names = os.listdir(marks)
    except OSError:  # noqa: NDF401 ファイル: 目印が無い（取り下げが無い）か読めなければ残し、次の要求で片付ける
        return
    for name in names:
        if name == attempt or not valid_attempt(name):
            continue
        record = _attempt_path(directory, name)
        try:
            if signals.read_or_empty(record).get("state") == WITHDRAWN:
                record.unlink(missing_ok=True)
            (marks / name).unlink(missing_ok=True)
        except OSError:  # noqa: S112 ファイル: 残っても取り下げの判定は同じ。次の要求で消し直す
            continue


def _mark_withdrawn(directory: Path, attempt: str) -> None:
    """取り下げる試行の目印を置く（排他の中で、SSOT へ `withdrawn` を書く前に呼ぶ。#5151 の r15-1）。

    次の要求は目印だけを列挙して取り下げの記録を消すので、目印の無い `withdrawn` の記録は片付けの対象から漏れる。そこで目印を
    先に置き、置けなければ `OSError` を呼び出し元へ送出して取り下げを確定させない。目印だけが残っても、次の要求が記録を読んで
    `withdrawn` でなければ記録を残し、目印だけを消す。
    """
    marks = directory / ANSWER_WITHDRAWALS_DIR
    marks.mkdir(parents=True, exist_ok=True)
    (marks / attempt).touch()


def withdraw_answer(directory: Path, tool_use_id: str, attempt: str, wait: float) -> str:
    """同じ試行の要求を取り下げる。排他（ラッパーが子を止める排他と同じ）の中で、試行の SSOT を見て決める。

    排他を `wait` 秒までに取れなければ `busy` を返す。SSOT の状態ごとの返りは次のとおり。
    - `withdrawn` が記録済み: `withdrawn`（記録の後に要求を消せずに残っていれば、ここで消し直す）
    - ラッパーの結果（`entered`・`failed`・`cache-expired`）: `settled`
    - `taken`（ラッパーが要求を取って処理している）: `taken`（結果を待つ）
    - SSOT が無く、同じ質問と試行の要求が残っている: 取り下げの目印を置き、取り下げを SSOT に記録してから要求を消し、`withdrawn` を
      返す。目印か記録を書けなければ要求を残して `busy` を返す（もう一度実行すれば目印から置き直す）
    - SSOT が無く、要求も残っていない: 次の試行の要求に置き換わったか、書かれなかった試行である。ラッパーは SSOT に `taken` を
      書いてから要求を消すので、この試行は入力されない。`withdrawn` を返す
    - SSOT が読めない: 要求が残っていれば SSOT を書き直して取り下げる。残っていなければ確定したか分からないので `taken` を返す
    """
    with signals.held(directory / signals.STOP_LOCK, wait) as got:
        if not got:
            return "busy"
        asked = signals.read_answer_signal(directory)
        mine = signals.same_request(asked, tool_use_id, attempt)
        state = attempt_state(directory, tool_use_id, attempt)
        if state in signals.ANSWER_RESULTS:
            return "settled"
        if state == TAKEN or (state == UNREADABLE and not mine):
            return TAKEN
        if state is None and not mine:
            return WITHDRAWN
        if state != WITHDRAWN:
            try:
                _mark_withdrawn(directory, attempt)
                write_attempt(directory, tool_use_id, attempt, WITHDRAWN)
            except OSError:  # noqa: NDF401 ファイル: 目印か記録を書けなければ要求を残し、取り下げを確定しない
                return "busy"
        if mine:
            signals.drop(directory, signals.ANSWER_FILE)
        return WITHDRAWN


# 試行の SSOT が壊れて読めないことを表す `attempt_state` の返り
UNREADABLE = "attempt-unreadable"


def valid_attempt(attempt: str) -> bool:
    """試行の ID が SSOT のファイルの名前に使える形か（`ndf relay answer` は `uuid.uuid4().hex` を作る）。"""
    return ATTEMPT_RE.match(attempt) is not None


def _attempt_path(directory: Path, attempt: str) -> Path:
    if not valid_attempt(attempt):
        raise ValueError(f"試行の ID の形が違う: {attempt!r}")
    return directory / ANSWER_ATTEMPTS_DIR / f"{attempt}.json"


def write_attempt(directory: Path, tool_use_id: str, attempt: str, state: str, detail: str = "") -> None:
    """試行の SSOT に状態を上書きする（排他の中で呼ぶ）。書けない理由の `OSError` は呼び出し元へ送出する。"""
    signals.replace_json(
        _attempt_path(directory, attempt), {"tool_use_id": tool_use_id, "state": state, "detail": detail, "at": signals.now_iso()}
    )


def read_attempt(directory: Path, tool_use_id: str, attempt: str) -> Optional[dict[str, Any]]:
    """質問 `tool_use_id` の試行 `attempt` の SSOT。無いか別の質問の SSOT なら None、読めないか形が違えば `SignalError`。"""
    try:
        data = signals.read_signal(_attempt_path(directory, attempt))
    except (OSError, UnicodeDecodeError) as exc:
        raise signals.SignalError(f"試行の SSOT を読めない（{attempt}）: {exc}") from exc
    if data is None or data.get("tool_use_id") != tool_use_id:
        return None
    if data.get("state") not in ATTEMPT_STATES:
        raise signals.SignalError(f"試行の SSOT の形が違う（{attempt}）")
    return data


def attempt_state(directory: Path, tool_use_id: str, attempt: str) -> Optional[str]:
    """試行の状態（`ATTEMPT_STATES` のどれか）。SSOT が無ければ None、読めなければ `UNREADABLE`。"""
    try:
        data = read_attempt(directory, tool_use_id, attempt)
    except signals.SignalError:  # 読めない SSOT は、呼び出し元が確定したか分からないとして扱う
        return UNREADABLE
    return None if data is None else data["state"]


def attempt_result(directory: Path, tool_use_id: str, attempt: str) -> Optional[dict[str, Any]]:
    """試行の結果（`result`・`detail`・`attempt`）。結果がまだ無いか読めなければ None。"""
    try:
        data = read_attempt(directory, tool_use_id, attempt)
    except signals.SignalError:  # noqa: NDF401 ファイル: 読めない SSOT は結果が無いとして待ち、待ち時間を過ぎたら未確定（pending）で返す
        return None
    if data is None or data["state"] not in signals.ANSWER_RESULTS:
        return None
    detail = data.get("detail")
    return {"tool_use_id": tool_use_id, "result": data["state"], "detail": detail if isinstance(detail, str) else "", "attempt": attempt}


def answer_withdrawn(directory: Path, tool_use_id: str, attempt: Optional[str]) -> Optional[bool]:
    """質問 `tool_use_id` の試行 `attempt` を取り下げたか。

    SSOT を読めなければ None（取り下げ済みかもしれない）。試行の ID が無い要求（古い CLI が書いた要求）は取り下げられないので偽。
    """
    if attempt is None:
        return False
    state = attempt_state(directory, tool_use_id, attempt)
    if state == UNREADABLE:
        return None
    return state == WITHDRAWN


def forget_withdrawn(directory: Path) -> None:
    """ラッパーの起動の始めに、前の実行が残した取り下げ済みの要求を消す（子を止める排他の中で呼ぶ）。

    取り下げが SSOT を書いた後に要求を消せずに終わった場合に残る要求である。試行の SSOT は消さない（再起動の後も、同じ取り下げを
    もう一度実行して同じ結果を返すため）。SSOT を読めない要求は残す（取り下げていない回答を失わない。ラッパーはその要求を入力せず、
    その試行の取り下げか次の回答の要求が片付ける）。
    """
    asked = signals.read_answer_signal(directory)
    if asked is not None and answer_withdrawn(directory, asked["tool_use_id"], asked.get("attempt")) is True:
        signals.drop(directory, signals.ANSWER_FILE)


def write_answer_result(directory: Path, tool_use_id: str, result: str, detail: str = "", attempt: Optional[str] = None) -> bool:
    """回答の結果（`result` は `ANSWER_RESULTS` のどれか）を書く。書けなければ偽。

    `attempt` があれば、先に試行の SSOT へ書いて確定させる。`ndf relay answer` は自分の試行の結果を SSOT から読み、取り下げも
    SSOT で確定を確かめる。SSOT を書けなければ確定させず、`answer-result.json` も書かない。`answer-result.json` は質問ごとの
    最新の結果で、入力済みの質問へもう一度実行した回答を成功で返す確かめと、試行の ID に対応しない旧いラッパーとの受け渡しに使う。
    """
    try:
        if attempt is not None:
            write_attempt(directory, tool_use_id, attempt, result, detail)
        signals.replace_json(
            directory / signals.ANSWER_RESULT_FILE,
            {"tool_use_id": tool_use_id, "result": result, "detail": detail, "attempt": attempt, "at": signals.now_iso()},
        )
    except OSError:  # noqa: NDF401 ファイル: 書けなければ ndf relay answer が結果の無い時間切れ（pending）で返す
        return False
    return True
