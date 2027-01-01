"""先に人へ出ている承認の質問（計画の `asks`）で、同じ Issue の `decide:` の行を決める（#7730）。

判断の AI は、着手の条件に行が無い間に承認を問うことがある。後から行が足されたとき、同じ承認をもう一度問わず、先の質問への人の回答を
行に写す。行に写す処理は、`ndf ask` の質問への回答と同じもの（`World.apply_decision`）を使う。

| 先の質問と回答 | すること |
| --- | --- |
| 行と同じ承認を問うている | 行を質問にせず、先の質問を残す |
| 人が決まった形（`how_to_answer`）で回答した | 次の周の始めに行へ写し、先の質問を消す |
| 人が承認待ちの画面で、理由を添えて却下した（`#番号 を却下する。理由: 直す所`） | 変更要求として、上と同じに行へ写す（#8043） |
| 人の回答の文が決まった形でないか、だれの回答か分からない（AI の会話からフラグ無しで届いた） | 承認かを推測せず、行を質問にする（`referee.hand_over_asks` が引き継ぐ） |
| 同じ承認か決まらない・本人の回答の証拠を求める所（`approval_proof.demanded`） | 行を質問にする。先の質問への文の回答には証拠が無い |
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from ndf.domains.ask import approval_proof, files
from ndf.domains.queue import ask_overlap, instructions
from ndf.domains.queue.decisions import APPROVE, CHANGE, CONDITION, DROP, Key
from ndf.domains.queue.referee import asks_approval, open_gates
from ndf.domains.queue.wish_runs import OWN_MARK, issue_numbers
from ndf.domains.run.start_conditions import DECIDE

# 先の質問の項目: 人の回答（`ndf ask` の質問の `answer` と同じ形。決まった形で読めなければ `option` が None）
REPLY = "person_reply"
# `#番号` の後の決まった形。条件や迷いを添えた文を承認と読まないよう、文の全体で比べる。直す所と理由は、承認しない回答にだけ添えられる。
# 画面から届く却下（`rejected`）は、理由を直す所とする変更要求。理由が無ければ直す所が分からないので、決まった形と読まない（#8043）
_SAID = re.compile(
    rf"\s*(?:の[^をは\s#、。:：]+)?\s*[をは:：]?\s*"
    rf"(?:(?P<approve>{APPROVE}|承認します)[。\s]*|(?P<other>{CHANGE}|{DROP})(?:[。:：\s]+(?P<note>.*))?"
    r"|却下する[。\s]*理由\s*[:：]\s*(?P<rejected>\S.*))",
    re.DOTALL,
)


def how_to_answer(ask: Mapping[str, Any], name: str) -> str:
    """人に問う質問 `ask` への回答の仕方。承認なら、着手の条件の行を決められる形を挙げる。`name` は Issue の番号（`shape.issue_name` の形）。"""
    if ask.get("why") != "approval":
        return "（ndf supervisor --ask で回答する）"
    return f"（ndf supervisor --source person --ask に「{name} を{APPROVE}」「{name} {CHANGE}: <直す所>」「{name} は{DROP}」のどれかで回答する）"


def _asks_same_row(ask: Mapping[str, Any], key: Key) -> bool:
    """質問 `ask` が、行 `key` と同じ承認（設計か要求）を問うものか。"""
    kind = ask_overlap.approval_kind(key[1])
    return kind is not None and asks_approval(ask, key[0]) and ask_overlap.NAMES[kind] in ask["question"]


def _rows_asked_first(entry: Mapping[str, Any]) -> list[tuple[Key, dict[str, Any]]]:
    """人だけが回答する行と、同じ承認を問う先の質問。その行が Issue に 2 つ以上あれば、どちらへの質問か決まらないので入れない。"""
    if not entry["asks"] or approval_proof.demanded():
        return []
    gates = open_gates(entry)
    numbers = [number for number, _ in gates]
    return [(key, ask) for key in sorted(gates) if numbers.count(key[0]) == 1 for ask in entry["asks"] if _asks_same_row(ask, key)]


def rows_left_to_asks(entry: Mapping[str, Any]) -> set[Key]:
    """先の質問への回答で決まるので、質問にしない行（Issue の番号・行の文）。"""
    return {key for key, ask in _rows_asked_first(entry) if REPLY not in ask or ask[REPLY]["option"] is not None}


def _option_in(text: str, number: int) -> dict[str, Any]:
    """人の文 `text` の、Issue `number` の承認への選択肢と添えた文。決まった形でなければ、どちらも None。"""
    head = re.match(rf"\s*{OWN_MARK}{number}(?!\d)", text)
    said = None if head is None else _SAID.fullmatch(text, head.end())
    if said is None:
        return {"option": None, "note": None}
    if said["rejected"]:
        return {"option": CHANGE, "note": said["rejected"].strip()}
    note = said["note"]
    return {"option": APPROVE if said["approve"] else said["other"], "note": note.strip() if note else None}


def take_person_reply(entry: dict[str, Any], message: Mapping[str, Any]) -> None:
    """人の要望が先の質問の Issue を挙げていれば、その質問への回答として残す。オーガナイザー自身の判断は回答と読まない。

    AI の会話からフラグ無しで届いた文は、人の回答かが分からない。承認にはせず、選択肢の無い回答として残し、行を質問にさせる。黙って捨てると、
    人が回答した後も行が決まらないままになる。"""
    said_by = message.get(instructions.SAID_BY)
    if said_by == instructions.ORGANIZER:
        return
    by_person = instructions.PERSON in (said_by, message.get(instructions.TYPED_BY))
    text = str(message["text"])
    named = issue_numbers(text)
    for (number, _), ask in _rows_asked_first(entry):
        if number not in named or (not by_person and REPLY in ask):  # 受けた人の回答を、だれの文か分からないもので消さない
            continue
        said = _option_in(text, number) if by_person else {"option": None, "note": None}
        ask[REPLY] = {**said, "by": message.get("by"), "at": message.get("at") or files.now()}


def unwritten_replies(entry: Mapping[str, Any]) -> list[dict[str, Any]]:
    """人が先の質問に回答し、まだ Issue へ写していない行。`ndf ask` の回答済みの質問と同じ項目（`answer`・`decide`）を持つ。"""
    replies = {key: ask[REPLY] for key, ask in _rows_asked_first(entry) if REPLY in ask and ask[REPLY]["option"] is not None}
    return [{"answer": reply, DECIDE: {"issue": key[0], CONDITION: key[1]}} for key, reply in replies.items()]


def is_answered(ask: Mapping[str, Any]) -> bool:
    """人に問う質問 `ask` に、Issue へ写す回答が届いているか。"""
    return REPLY in ask and ask[REPLY]["option"] is not None


def drop_answered(entry: dict[str, Any], number: int) -> None:
    """回答を Issue `number` へ写し終えた、承認の質問を消す。"""
    entry["asks"] = [a for a in entry["asks"] if not asks_approval(a, number)]
