"""Vision への提案を選ぶ質問（区分 `ndf-ask:proposal`。#7895）: 1 つの質問に提案を 3 つまで載せ、1 つずつ「作る・後で・作らない」を選んでもらう。

質問は NDF だけが `with_items` で組み、`ndf ask open` では受けない。回答は人だけが記録する。

- どの窓口でも、全体の選択肢（全部作る・全部後で・全部作らない）か、`1 作る、2 作らない: 使う人がいる` の形の文で回答できる。
  番号か選んだものを読み取れない回答と、1 件でも足りない回答は `Unread` にし、質問は待ちのまま残す
- 質問の形が「選ぶだけ」の利用者には、同じ質問の中で 1 件ずつ聞く（`step_view`）。途中の回答は提案ごとのファイルに残し、そろったら質問の回答にする
- 端末の会話では、`asking_input` を `AskUserQuestion` の入力にする。hook（guard `setting-answer`）が、同じ入力で聞いた回答だけを読む

hook から読むので、標準ライブラリと、hook が読める部品だけを使う。
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.core.json_files import read_json
from ndf.domains.ask import files
from ndf.domains.ask.summary import ASKS_FOR, RECOMMENDATION

SOURCE = "ndf-ask:proposal"
HUMAN_ONLY = "提案を作るかどうかは人だけが選ぶ。AI の中で動くコマンドからは受けない（人の回答を待つ）"
NDF_ONLY = f"区分 {SOURCE} の質問は NDF だけが出す"
# 質問が持つ提案の並び（番号は並びの順で、1 から）と、回答が持つ提案ごとの選択
ITEMS, CHOICES = "items", "choices"
MOST_ITEMS = 3
MAKE, LATER, REJECT = "作る", "後で", "作らない"
# 選ぶもの → 選ぶと変わること
_CHANGES = {
    MAKE: "Issue にして、設計と実装へ進める",
    LATER: "今は作らず、次の回に今の実績で見直して候補に戻す",
    REJECT: "作らない。断ったことと理由を残し、同じ提案を出し直さない",
}
# 全体の選択肢の名前 → どの提案にも当てる選択
WHOLE = {f"全部{choice}": choice for choice in _CHANGES}
NO_REASON = "理由の記入なし"
_GAPS = " \n\t、,;。"
# 文の中の、提案の番号と選んだもの（NFKC にそろえた文に当てる）
_PICK = re.compile(rf"(?:^|(?<=[{_GAPS}]))(?:提案\s*)?([0-9]+)\s*[.:は]?\s*({REJECT}|{MAKE}|{LATER})(?=$|[{_GAPS}:])")


class Unread(ValueError):
    """番号か選んだものを読み取れないか、足りない回答。文は書き方を含む。"""


class Conflict(ValueError):
    """1 件ずつ聞く途中で、もう選んだ提案に違うものを選んだ回答。"""


class Item(NamedTuple):
    """提案 1 件。`details` は、効く Vision・根拠・期待する変化などの行。"""

    title: str
    details: Sequence[str]


def is_proposal(question: Mapping[str, Any]) -> bool:
    return question.get("source") == SOURCE


def with_items(form: Mapping[str, Any], items: Sequence[Item]) -> dict[str, Any]:
    """質問 `form`（残す形の、推奨・分かったこと・根拠・頼んでいることの欄を持つ）に提案 `items` を載せた質問。推奨は `WHOLE` の名前で書く。
    提案の中身は分かったことの先頭にも並べ、`items` を知らない画面でも読めるようにする。"""
    total = len(items)
    if not 1 <= total <= MOST_ITEMS:
        raise ValueError(f"1 つの質問に載せる提案は 1〜{MOST_ITEMS} 件（{total} 件）")
    mixed = f"混ぜて選ぶときは、回答の文に `{_example_answer(total)}` のように全部の番号を書く。" if total > 1 else ""
    rows = [
        {
            "title": item.title,
            "details": list(item.details),
            "question": f"{number}. {item.title}（{total} 件のうち {number} 件目）。どれにしますか",
            "options": [{"label": f"{number} {choice}", "changes": changes} for choice, changes in _CHANGES.items()],
        }
        for number, item in enumerate(items, 1)
    ]
    shown = ["\n  - ".join([f"{number}. {item.title}", *item.details]) for number, item in enumerate(items, 1)]
    return {
        **form,
        "source": SOURCE,
        ASKS_FOR: "choice",
        "question": f"Vision に近づく提案が {total} 件あります。それぞれ「{'・'.join(_CHANGES)}」を選んでください。{mixed}",
        "findings": [*shown, *form["findings"]],
        "options": [{"label": label, "changes": f"どの提案も: {_CHANGES[choice]}"} for label, choice in WHOLE.items()],
        ITEMS: rows,
    }


def _example_answer(total: int) -> str:
    return "、".join([f"1 {MAKE}", f"2 {REJECT}: 使う人がいる", f"3 {LATER}"][:total])


def how_to_write(question: Mapping[str, Any]) -> str:
    """回答の書き方の 1 文。"""
    total = len(question[ITEMS])
    return f"選択肢（{'・'.join(WHOLE)}）を 1 つ選ぶか、文に {total} 件の番号と選ぶものをすべて書く（例: `{_example_answer(total)}`。理由は任意）"


def where_to_answer(question: Mapping[str, Any], step: Optional[int] = None) -> str:
    """人の回答の仕方。`step` は、1 件ずつ聞くときの次の番号。"""
    head = f"人が自分の端末（AI の会話の外）か画面で回答する。`ndf ask answer {question['id']}` に"
    if step is not None:
        return f'{head} `--option "<選択肢の名前>"`（{"・".join(o["label"] for o in question[ITEMS][step - 1]["options"])}）を付ける'
    return f'{head} `--option <選択肢の名前>`（{"・".join(WHOLE)}）か `--note "{_example_answer(len(question[ITEMS]))}"`（全部の番号と選ぶもの）を付ける'


# --- 回答を読む ---


def read_answer(question: Mapping[str, Any], option: Optional[str], note: Optional[str]) -> dict[int, dict[str, Any]]:
    """回答の選択肢と文から読んだ、番号 → 選んだもの（番号・選んだもの・理由）。足りない番号は入らない。読めなければ `Unread`。"""
    total, said = len(question[ITEMS]), "" if note is None else note.strip()
    if option in WHOLE:
        choice = WHOLE[option]
        # 「全部作る」に添えた「2 は作らない」を読み落とさない。理由だけを書けるのは、作らないときだけ
        if said and (choice != REJECT or _names_item(said, total)):
            raise _unread_because(question, f"「{option}」に添えた文を読み取れない")
        return {number: _pick_row(number, choice, said) for number in range(1, total + 1)}
    found = _picks_in(question, said if option is None else option)
    if option is None or not said:
        return found
    if len(found) != 1:
        raise _unread_because(question, "選択肢に無い名前")
    ((number, picked),) = found.items()
    return {number: _pick_row(number, picked["choice"], said)}


def _names_item(text: str, total: int) -> bool:
    """文が、どれかの提案の番号を挙げているか。"""
    return any(1 <= int(n) <= total for n in re.findall(r"[0-9]+", unicodedata.normalize("NFKC", text)))


def _picks_in(question: Mapping[str, Any], said: str) -> dict[int, dict[str, Any]]:
    text = unicodedata.normalize("NFKC", said)
    picks = list(_PICK.finditer(text))
    if not picks or text[: picks[0].start()].strip(_GAPS):
        raise _unread_because(question, "番号か選んだものを読み取れない")
    ends = [*(pick.start() for pick in picks[1:]), len(text)]
    found: dict[int, dict[str, Any]] = {}
    for pick, end in zip(picks, ends, strict=True):
        number, rest = int(pick[1]), text[pick.end() : end].strip(_GAPS)
        if rest and not rest.startswith(":"):
            raise _unread_because(question, f"「{rest}」を読み取れない")
        if number in found or not 1 <= number <= len(question[ITEMS]):
            raise _unread_because(question, f"番号 {number} が重なっているか、提案に無い")
        found[number] = _pick_row(number, pick[2], rest.removeprefix(":").strip(_GAPS))
    return found


def _pick_row(number: int, choice: str, reason: str) -> dict[str, Any]:
    return {"number": number, "choice": choice, "reason": reason or (NO_REASON if choice == REJECT else None)}


def _unread_because(question: Mapping[str, Any], why: str) -> Unread:
    return Unread(f"{why}ので、回答を受けていない。{how_to_write(question)}")


def whole_answer(question: Mapping[str, Any], found: Mapping[int, Mapping[str, Any]]) -> dict[str, Any]:
    """1 度の回答 `found` の、残す選択肢・文・提案ごとの選択。1 件でも足りなければ `Unread`。"""
    lacks = [str(number) for number in range(1, len(question[ITEMS]) + 1) if number not in found]
    if lacks:
        raise _unread_because(question, f"{'・'.join(lacks)} 番の提案に選んだものが無い")
    return _answer_with(found)


def _answer_with(found: Mapping[int, Mapping[str, Any]]) -> dict[str, Any]:
    return {"option": None, "note": _picks_text(found), CHOICES: _by_number(found)}


def _by_number(found: Mapping[int, Mapping[str, Any]]) -> list[dict[str, Any]]:
    return [dict(found[number]) for number in sorted(found)]


def _picks_text(found: Mapping[int, Mapping[str, Any]]) -> str:
    """選んだものを、回答の文の形に書く。"""
    said = (
        f"{c['number']} {c['choice']}" + (f": {c['reason']}" if c["reason"] not in (None, NO_REASON) else "") for c in _by_number(found)
    )
    return "、".join(said)


# --- 1 件ずつ聞く ---


def chosen_so_far(folder: Path, question: Mapping[str, Any]) -> dict[int, dict[str, Any]]:
    """1 件ずつ聞く途中で、もう選んだ提案（番号 → 選んだもの）。"""
    found = {}
    for number in range(1, len(question[ITEMS]) + 1):
        row = read_json(files.numbered_file(folder, files.CHOSEN, question["id"], str(number)))
        if row is not None:
            found[number] = {key: row[key] for key in ("number", "choice", "reason")}
    return found


def next_number(folder: Path, question: Mapping[str, Any]) -> Optional[int]:
    """次に聞く提案の番号。全部選んだか、質問が終わっていれば None。"""
    if question["state"] != files.WAITING:
        return None
    chosen = chosen_so_far(folder, question)
    return next((number for number in range(1, len(question[ITEMS]) + 1) if number not in chosen), None)


def keep_step(
    folder: Path, question: Mapping[str, Any], found: Mapping[int, Mapping[str, Any]], by: Optional[str]
) -> Optional[dict[str, Any]]:
    """1 件ずつの回答 `found` を残す。全部そろえば質問の回答（`whole_answer` の形）、まだなら None。違うものを選び直していれば `Conflict`。同じ回答を 2 回渡しても変わらない。"""
    chosen = chosen_so_far(folder, question)
    for number, picked in found.items():
        if number in chosen and chosen[number]["choice"] != picked["choice"]:
            raise Conflict(f"提案 {number} は、もう「{chosen[number]['choice']}」を選んでいるので受けない")
    if question["state"] == files.WAITING:
        for number in found.keys() - chosen.keys():
            path = files.numbered_file(folder, files.CHOSEN, question["id"], str(number))
            files.publish_record(path, {**found[number], "by": by, "at": files.now()})
        chosen = chosen_so_far(folder, question)
        if len(chosen) < len(question[ITEMS]):
            return None
    return _answer_with({**found, **chosen})


def step_view(question: Mapping[str, Any], number: int) -> dict[str, Any]:
    """提案 `number` だけを聞く形にした、人へ見せる質問。ID は同じで、選択肢の名前が番号を持つ。"""
    item, every = question[ITEMS][number - 1], question[RECOMMENDATION]
    return {
        **question,
        "question": item["question"],
        "options": item["options"],
        # 分かったことの先頭の、提案ごとの行（`with_items`）の代わりに、この提案の中身だけを見せる
        "findings": [*item["details"], *question["findings"][len(question[ITEMS]) :]],
        RECOMMENDATION: {**every, "option": f"{number} {WHOLE[every['option']]}"},
    }


# --- 端末の会話で聞く ---


def asking_input(shown: Mapping[str, Any], step: Optional[int]) -> dict[str, Any]:
    """人へ見せる形の質問 `shown` を `AskUserQuestion` で聞く入力: 提案ごとの質問を並べる。`step` があれば、その提案だけを聞く。"""
    numbers = range(1, len(shown[ITEMS]) + 1) if step is None else (step,)
    return {"questions": [_asking_row(shown, number) for number in numbers], "metadata": {"source": SOURCE}}


def _asking_row(shown: Mapping[str, Any], number: int) -> dict[str, Any]:
    item = shown[ITEMS][number - 1]
    return {
        "question": "\n".join([item["question"], *item["details"]]),
        "header": f"{number}/{len(shown[ITEMS])}",
        "multiSelect": False,
        "options": [{"label": _shown_label(option), "description": option["changes"]} for option in item["options"]],
    }


def _shown_label(option: Mapping[str, Any]) -> str:
    return str(option["shown"] if "shown" in option else option["label"])


def read_conversation(shown: Mapping[str, Any], step: Optional[int], tool_response: Any) -> dict[int, dict[str, Any]]:
    """`asking_input` で聞いた人の回答から読んだ、番号 → 選んだもの。選択肢に無い文は、その提案への回答の文（`作らない: 理由`）として読む。"""
    answers = tool_response.get("answers") if isinstance(tool_response, dict) else None
    found: dict[int, dict[str, Any]] = {}
    for number in range(1, len(shown[ITEMS]) + 1) if step is None else (step,):
        said = answers.get(_asking_row(shown, number)["question"]) if isinstance(answers, dict) else None
        if not isinstance(said, str) or not said.strip():
            raise _unread_because(shown, f"{number} 番の提案への回答が無い")
        labels = {_shown_label(option): option["label"] for option in shown[ITEMS][number - 1]["options"]}
        picked = _picks_in(shown, labels[said] if said in labels else f"{number} {said}")
        if picked.keys() != {number}:
            raise _unread_because(shown, f"{number} 番の提案への回答を読み取れない")
        found |= picked
    return found
