"""`ndf supervisor` の運用の Issue の受け渡し: 順番の来た運用の Issue（`run.operation`）を、`ndf run` で流さずにオーガナイザーへ渡す（#7175）。

運用の Issue はほかの Issue と同じキューに並び、着手の条件・blocked by・流してよい範囲も同じに効く。渡すものは `starts` が選ぶ。
スロットも開いている PR の数も使わず、同時に渡す数だけを設定（`operation.LIMIT_KEY`）で絞る。

- 手順の進み具合の SSOT は本文の `## 手順` で、計画は周ごとに読み直した次の手順だけを持つ（セッションが替わっても続きから進められる）
- 渡したこと・検証リクエストに回答が来たことは、`--wait` が戻る事象（`events`）になる
- 「後で」にした Issue はキューの最後へ戻し、決めた秒（`LATER_AFTER`）が過ぎるか、人が番号を挙げて流すと頼むまで渡し直さない
- 渡す直前にマシン間のロックを取り、取れなければ渡さない。同じ操作を 2 台のマシンのオーガナイザーが行わないためで、渡している間は周ごとに延ばす（`own_locks`）
- 人が回答するまで何もしない。渡したままの Issue は止まりにも失敗にも数えない

操作のコマンド（`--step-done`・`--later`・`--done`）は `operation_commands` にある。
"""

from __future__ import annotations

import sys
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional, Protocol

from ndf.contracts import limits
from ndf.core import actors, places, tracker
from ndf.domains.ask import files, verify
from ndf.domains.queue import events, replies, verifications
from ndf.domains.queue.scope import FILTERED
from ndf.domains.queue.shape import (
    FACTS,
    HANDED,
    OPERATION_ANSWERS,
    OPERATIONS,
    POSTPONED,
    drop_row,
    handed_issues,
    issue_name,
    named_in_plan,
    replace_row,
    taken_elsewhere,
    waiting_issues,
)
from ndf.domains.run import operation

# 運用の Issue をオーガナイザーへ渡す種類（`starts.plan_starts` の行）。プロセスは起動しない
HAND = "hand"
# 計画の、同時に渡す数の上限の項目
HAND_LIMIT = "hand_limit"
# 次の手順を持つ項目のキー（事象・結果の JSON）と、操作のコマンドが周へ送るメッセージの種類
KEY = MESSAGE = operation.KEY
# メッセージの中身（`what`）: 後で・済み・手順を済ませた（休んでいる周を進めるだけ）
LATER, DONE, STEP_DONE = "later", "done", "step_done"
# 「後で」の Issue を渡し直すまでの秒の方針
LATER_AFTER = "queue.operation-later"
# ロックを取れなかった Issue を渡し直すまでの秒の方針
RETRY_AFTER = "queue.operation-retry"
# 渡せた Issue の `take_operation` の形（今の手順の行は読んでいない）
TAKEN: Mapping[str, Any] = {"row": None, "retry_at": None}
# 手順を行う人 → 結果の JSON の語
WHO = {operation.AI: "ai", operation.HUMAN: actors.HUMAN}


class Reader(Protocol):
    """運用の Issue の題と次の手順を読み、マシン間のロックを取る外の口（`operation_world`・`own_locks`）。"""

    def operations(self, main: str) -> list[dict[str, Any]]: ...

    def operations_among(self, main: str, numbers: Sequence[int]) -> list[dict[str, Any]]: ...

    def operation(self, main: str, number: int) -> Optional[dict[str, Any]]: ...

    def lock_operation(self, main: str, number: int) -> bool: ...

    def issue_closed(self, main: str, number: int) -> bool: ...


def brief(number: int, title: Optional[str], body: Optional[str]) -> dict[str, Any]:
    """運用の Issue 1 件の題と次の手順。`step` は次の手順（無ければ None）、`together` は続けて同じ人が行う手順の番号、
    `written` は本文に手順があるか。"""
    steps = operation.steps_of(body)
    together = operation.steps_together(steps)
    step = None
    if together:
        found = steps[together[0] - 1]
        step = {"number": together[0], "who": WHO[found.who], "text": found.text, "why": found.why}
    return {"issue": number, "title": title, "step": step, "together": together, "written": bool(steps)}


def marked_row(entry: Mapping[str, Any], number: int) -> Optional[dict[str, Any]]:
    """開いている運用の Issue `number` の行（`brief`）。運用の Issue でなければ None。"""
    return next((r for r in entry[OPERATIONS] if r["issue"] == number), None) if OPERATIONS in entry else None


def marked_issues(entry: Mapping[str, Any]) -> set[int]:
    """開いている運用の Issue の番号。前の形の計画の途中の周には項目が無いので空。"""
    return {r["issue"] for r in entry[OPERATIONS]} if OPERATIONS in entry else set()


def postponed_issues(entry: Mapping[str, Any]) -> set[int]:
    """「後で」にして、まだ渡し直さない運用の Issue。"""
    return {r["issue"] for r in entry[POSTPONED]} if POSTPONED in entry else set()


def hand_room(state: Mapping[str, Any]) -> int:
    """あと何件渡せるか。上限はマシンの計画の全体で数える。"""
    limit = state[HAND_LIMIT] if HAND_LIMIT in state else 1  # 前の形の計画には項目が無い
    return int(limit) - sum(len(handed_issues(e)) for e in state["repos"].values())


def step_text(row: Mapping[str, Any]) -> str:
    """次にすることの 1 文。"""
    step, number = row["step"], row["issue"]
    if step is None:
        if row["written"]:
            return f"手順は全部済んだ。受け入れ条件を確かめて ndf supervisor --done {number} で閉じる"
        return f"本文に `{operation.HEADING}` が無いか読めない。手順を作って本文に書いてから始める"
    if step["who"] == WHO[operation.AI]:
        return f"次の手順 {step['number']}（{operation.AI}）: {step['text']}"
    numbers = "・".join(map(str, row["together"]))
    return f"次の手順 {numbers}（{operation.HUMAN}。1 件の検証リクエストにまとめる）: {step['text']}"


def handed_text(entry: Mapping[str, Any], number: int, asks: Sequence[str] = ()) -> str:
    """渡している運用の Issue の、`--status` の理由: 次の手順・回答を待つ検証リクエスト・最後に届いた回答。"""
    said = [step_text(marked_row(entry, number) or brief(number, None, None))]
    if asks:
        said.append(f"検証リクエスト {'・'.join(asks)} の回答を待つ")
    answer = next(r["answer"] for r in entry[HANDED] if r["issue"] == number)
    return "。".join([*said, *([f"最後の回答: {answer}"] if answer is not None else [])])


def step_fields(row: Mapping[str, Any]) -> dict[str, Any]:
    """結果の JSON の項目 `operation` の値（次の手順と、続けて行う手順の番号）。"""
    return {"step": row["step"], "together": row["together"]}


def _put_back(entry: dict[str, Any], number: int, at: int) -> None:
    """キューの `at` の位置へ戻す。もうあれば動かさない。"""
    if number not in entry["queue"]:
        entry["queue"].insert(at, number)


def refresh_marked(world: Reader, main: str, entry: dict[str, Any]) -> None:
    """開いている運用の Issue と次の手順を読み直す。読めなければ前の値のまま。
    対象のチケットの抽出条件で絞っていれば、人が名指しした条件の外の Issue も番号で読む（#7178）。"""
    try:
        found = world.operations(main)
        outside = named_in_plan(entry) - {r["issue"] for r in found} if entry.get(FILTERED) else set()
        entry[OPERATIONS] = [*found, *(world.operations_among(main, sorted(outside)) if outside else [])]
    except Exception as exc:  # noqa: BLE001 外部コマンド: 管理先のどの失敗でも、計画は止めずに次の周で読み直す
        print(f"運用の Issue を読めない: {exc}", file=sys.stderr, flush=True)


def observe_operations(world: Reader, state: dict[str, Any], main: str, entry: dict[str, Any]) -> None:
    """周ごとに運用の Issue を読み直し、渡している・後回しの Issue を今の状態に合わせ、届いた回答を事象にする。

    閉じた Issue と、着手の条件を待つようになった Issue は渡すのをやめる（条件が揃えばキューの先頭へ戻る）。ラベルの外れた Issue は、
    ふつうの Issue としてキューの先頭へ戻す。計画が止まっている間に別のマシンがロックを取り直した Issue は、検証リクエストを取り下げて
    キューへ戻し、そのマシンに任せる。前に `ndf run` で始めて止まった運用の Issue は、止まりから外してキューへ戻す。"""
    for key in (OPERATIONS, HANDED, POSTPONED, OPERATION_ANSWERS):
        entry.setdefault(key, [])  # 前の形の計画の途中の周には項目が無い
    refresh_marked(world, main, entry)
    marked, waiting, locked = marked_issues(entry), waiting_issues(entry), taken_elsewhere(entry)
    closed = {f["issue"] for f in entry[FACTS] if f.get("closed")}
    for number in handed_issues(entry):
        if number in marked - waiting - closed - locked:
            continue
        drop_row(entry, HANDED, number)
        if number in locked:
            verifications.retract_requests(main, number, "別のマシンの計画が引き取った")
        if number not in waiting | closed:
            _put_back(entry, number, 0)
    now = datetime.now(timezone.utc)
    entry[POSTPONED] = [r for r in entry[POSTPONED] if r["issue"] in marked - waiting - closed and datetime.fromisoformat(r["until"]) > now]
    for number in [s["issue"] for s in entry["stuck"] if s["issue"] in marked]:
        drop_row(entry, "stuck", number)
        _put_back(entry, number, len(entry["queue"]))
    answers, entry[OPERATION_ANSWERS] = entry[OPERATION_ANSWERS], []
    for answer in answers:
        _settle_reply(world, state, main, answer)


def note_reply(entry: dict[str, Any], question: Mapping[str, Any]) -> None:
    """運用の Issue の検証リクエストに届いた回答を残す（同じ周の `observe_operations` が事象にする）。ほかの Issue の回答は残さない。"""
    number, answer = verify.target_issue(question), question["answer"]
    if number in {*marked_issues(entry), *handed_issues(entry)}:
        text = f"{question['request']['title']} → {files.said(answer)}"
        entry.setdefault(OPERATION_ANSWERS, []).append(
            {"issue": number, "text": text, LATER: verify.is_later(answer), "id": question["id"]}
        )


def _settle_reply(world: Reader, state: dict[str, Any], main: str, answer: Mapping[str, Any]) -> None:
    """届いた回答 1 件を事象にする。「後で」ならキューへ戻し、ほかは本文を読み直した次の手順を添える。"""
    entry, number = state["repos"][main], answer["issue"]
    row = read_row(world, main, number) or marked_row(entry, number)
    if row is not None and row["issue"] in marked_issues(entry):
        replace_row(entry, OPERATIONS, row)
    if answer[LATER] and number in handed_issues(entry):
        postpone(entry, number, later_until())
        follows = "キューへ戻した"
    else:
        follows = step_text(row or brief(number, None, None))
    for handed in entry[HANDED]:
        if handed["issue"] == number:
            handed["answer"] = answer["text"]
    question = files.question_at(places.resolve("ndf-ask", Path(main)), answer["id"]) if "id" in answer else None  # 前の形の計画は持たない
    reply = None if question is None else replies.claimed(main, question)
    if question is not None and reply is None:  # 質問を出した会話が先に受け取っている（#7633）
        return
    _note_hand(state, main, events.OPERATION_ANSWERED, row or brief(number, None, None), f"{answer['text']}。{follows}")
    if reply is not None:
        replies.put_reply(state, reply, replies.Next(replies.ORGANIZER, follows))


def read_row(world: Reader, main: str, number: int) -> Optional[dict[str, Any]]:
    """運用の Issue `number` の今の題と次の手順（`brief`）。読めなければ None。"""
    try:
        return world.operation(main, number)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 管理先のどの失敗でも、周の一覧で読んだ手順のまま渡す
        print(f"{tracker.shown_ref(main, number)} の手順を読めない: {exc}", file=sys.stderr, flush=True)
        return None


def take_operation(world: Reader, main: str, number: int) -> dict[str, Any]:
    """渡す直前に Issue のロックを取り、今の手順を読む。`row` は読んだ行（読めなければ None）、`retry_at` は渡せないときに選び直してよい時刻
    （渡してよければ None）。ロックを取る前に別のマシンが済ませて閉じた Issue も渡さない（取ったロックは次の周が外す）。"""
    if world.lock_operation(main, number) and not _closed_now(world, main, number):
        return {**TAKEN, "row": read_row(world, main, number)}
    return {"row": None, "retry_at": _time_in(limits.seconds(RETRY_AFTER))}


def _closed_now(world: Reader, main: str, number: int) -> bool:
    """Issue が今閉じているか。読めなければ、済んだ操作を頼み直さないように閉じているとみなす（次の周で読み直す）。"""
    try:
        return world.issue_closed(main, number)
    except Exception as exc:  # noqa: BLE001 外部コマンド: 管理先のどの失敗でも、計画は止めずに次の周で読み直す
        print(f"{tracker.shown_ref(main, number)} が閉じているかを読めないので、まだ渡さない: {exc}", file=sys.stderr, flush=True)
        return True


def settle_hand(state: dict[str, Any], main: str, number: int, taken: Mapping[str, Any]) -> None:
    """運用の Issue を渡したことを計画へ写し、事象にする。`taken` は渡す直前に読んだもの
    （`take_operation`。行を読めなければ周の一覧の行を使う）。ロックを取れなかった Issue は、キューの位置を変えずに `retry_at` まで選ばない。"""
    entry = state["repos"][main]
    if taken["retry_at"] is not None:
        replace_row(entry, POSTPONED, {"issue": number, "until": taken["retry_at"]})
        return
    known = marked_row(entry, number)
    row = taken["row"] or known or brief(number, None, None)
    if row["title"] is None and known is not None:
        row = {**row, "title": known["title"]}  # 抽出条件の外の Issue の題は、本文の読み直しでは分からない（#7178）
    entry["queue"] = [n for n in entry["queue"] if n != number]
    replace_row(entry, OPERATIONS, row)
    replace_row(entry, HANDED, {"issue": number, "answer": None})
    _note_hand(state, main, events.HANDED, row, step_text(row))


def _note_hand(state: dict[str, Any], main: str, kind: str, row: Mapping[str, Any], reason: str) -> None:
    events.add_event(state, kind, main, f"#{row['issue']}", reason)
    state[events.EVENTS][-1].update(title=row["title"], **{KEY: step_fields(row)})


def later_until() -> str:
    """今「後で」にした Issue を渡し直してよい時刻。"""
    return _time_in(limits.seconds(LATER_AFTER))


def _time_in(seconds: float) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat(timespec="seconds")


def postpone(entry: dict[str, Any], number: int, until: str) -> None:
    """渡している Issue を「後で」にし、キューの最後へ戻す。"""
    drop_row(entry, HANDED, number)
    _put_back(entry, number, len(entry["queue"]))
    replace_row(entry, POSTPONED, {"issue": number, "until": until})


def recall(entry: dict[str, Any], numbers: Iterable[int]) -> None:
    """人が挙げた Issue の「後で」をやめ、順番が来ればすぐに渡す。"""
    for number in numbers:
        if number in postponed_issues(entry):
            drop_row(entry, POSTPONED, number)


def absorb(entry: dict[str, Any], message: Mapping[str, Any]) -> None:
    """操作のコマンドのメッセージを計画へ書く。渡していない Issue の「後で」は無視する（送った後に変わったときだけ）。"""
    number = int(message["issue"])
    if message["what"] == LATER and number in handed_issues(entry):
        postpone(entry, number, message["until"])
    elif message["what"] == DONE:
        for key in {HANDED, OPERATIONS, POSTPONED} & entry.keys():
            drop_row(entry, key, number)
        entry["queue"] = [n for n in entry["queue"] if n != number]


def handed_notes(state: Mapping[str, Any]) -> list[str]:
    """渡したままの運用の Issue と次の手順の文。計画の窓口になった会話へ、`ndf supervisor` の結果の `warnings` で伝える。"""
    return [
        f"運用の Issue {issue_name(entry, n)}（{main}）を渡している。{handed_text(entry, n)}"
        for main, entry in state["repos"].items()
        for n in handed_issues(entry)
    ]
