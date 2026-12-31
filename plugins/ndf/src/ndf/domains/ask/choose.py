"""質問の形が「選ぶだけ」の段階（段階の行の `question` が `choose_one`）の、質問の形を守る（#6701。設計は docs/ndf/detail/beginner-mode.md の「質問の形」）。

- 選択肢は 2〜3: `ndf ask open`・`forward` は超えた質問を断る。形を直さずに出る質問は、推奨を先頭に、残りを「そのほか」にまとめる
- 1 回に 1 つ: フロントの一覧に出すのは、回答を待つ一番古い質問だけにする
- 記述を求めない: 検証リクエストの「期待と違う」「できない」は、文の代わりに理由を選ぶ質問を続けて出す
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Optional

from ndf.core import settings as core_settings
from ndf.domains.ask import files, kids, shape, verify
from ndf.domains.ask.beginner_stage import MOST_OPTIONS, is_choose_one, stage_row

REST = "そのほか"
# 理由を選ぶ質問の区分と、どの検証リクエストのどの回答の理由かの項目
REASON_SOURCE, REASON_OF = "ndf-ask:reason", "reason_of"
# 検証リクエストの回答 → 理由を選ぶ質問の文・選択肢・選ぶと変わること
_REASONS = {
    verify.DIFFERENT: ("どこが違いましたか", ("見た目", "うごきや音", REST), "この所の不具合として記録する"),
    verify.CANNOT: ("できない理由はどれですか", ("やり方が分からない", "必要な物が無い", verify.LATER), "この理由を記録し、手順を見直す"),
}
_NEXT = "次の質問で理由を選ぶ。文は書かなくてよい"


def only_choices(cwd: Path, env: Mapping[str, str]) -> bool:
    """利用者の質問の形が「選ぶだけ」か。"""
    return is_choose_one(stage_row(core_settings.opened_from(cwd, env)))


def options_problem(given: Mapping[str, Any]) -> list[dict[str, str]]:
    """人へ出す質問の選択肢が多すぎる誤り（`shape.problems` の行の形）。"""
    if len(given["options"]) <= MOST_OPTIONS:
        return []
    reason = f"この利用者の段階では、選択肢を 2〜{MOST_OPTIONS} 個にする。減らして出し直す"
    return [{"kind": "invalid", "name": "options", "reason": reason}]


def shaped_options(question: Mapping[str, Any]) -> list[dict[str, Any]]:
    """人へ見せる選択肢。多ければ推奨を先頭にして残りを「そのほか」にまとめ、検証リクエストでは文を添える求めを外す。"""
    options = list(question["options"])
    if question.get("kind") == verify.KIND:
        return [{**o, "changes": _NEXT} if o["label"] in _REASONS else o for o in options]
    if len(options) <= MOST_OPTIONS:
        return options
    pick = shape.recommended_option(question)
    # 元の選択肢の「そのほか」は、まとめた選択肢と名前が重ならないよう、まとめる側に入れる
    ordered = sorted(options, key=lambda o: (o["label"] == REST, o["label"] != pick))
    kept, rest = ordered[: MOST_OPTIONS - 1], ordered[MOST_OPTIONS - 1 :]
    folded: dict[str, Any] = {"label": REST, "changes": "／".join(f"{o['label']}: {o['changes']}" for o in rest)}
    if "compare" in rest[0]:
        folded["compare"] = {k: "／".join(o["compare"][k] for o in rest) for k in rest[0]["compare"]}
    return [*kept, folded]


def folded_answer(question: Mapping[str, Any], option: Optional[str], note: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """まとめた「そのほか」への回答を、どの選択肢でもない回答と、まとめた選択肢の名前を書いた文に読み替える。ほかはそのまま返す。"""
    labels = [o["label"] for o in question["options"]]
    if option != REST or REST in labels or len(labels) <= MOST_OPTIONS:
        return option, note
    kept = {o["label"] for o in shaped_options(question)}
    said = f"{REST}（{'・'.join(label for label in labels if label not in kept)} のどれか）"
    return None, said if note is None else f"{said}: {note}"


def one_at_a_time(questions: Sequence[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """回答を待つ質問を一番古い 1 つだけにした並びと、残した数。理由を選ぶ質問は、元の検証リクエストより先に出す。"""
    waiting = [q for q in questions if q["state"] == files.WAITING]
    if not waiting:
        return list(questions), 0
    first = min(waiting, key=lambda q: REASON_OF not in q)
    return [q for q in questions if q["state"] != files.WAITING or q is first], len(waiting) - 1


def needs_reason(question: Mapping[str, Any], option: Optional[str], note: Optional[str], step: Optional[int]) -> bool:
    """検証リクエストへの回答が、理由の文だけを欠くか。違った手順の番号は無くてもよい。"""
    if option not in _REASONS or (note is not None and note.strip()):
        return False
    number = 1 if option == verify.DIFFERENT and step is None else step
    return verify.answer_problem(question, option, "理由", number) is None


def reason_question(request: Mapping[str, Any], option: str, step: Optional[int], revision: Optional[int] = None) -> dict[str, Any]:
    """検証リクエスト `request` への回答 `option` の理由を選ぶ質問。手順が 1 つなら、違った手順はそれに決まる。
    `revision` は、回答した人が読んだ版（渡されなければ None）。"""
    asking, labels, changes = _REASONS[option]
    title, only = request["request"]["title"], len(request["request"]["steps"]) == 1
    number = 1 if option == verify.DIFFERENT and only else step
    target = request["request"]["target"]
    audience = {kids.AUDIENCE: request[kids.AUDIENCE]} if kids.AUDIENCE in request else {}  # 元の検証リクエストの宛て先を継ぐ
    return dict(
        audience,
        source=REASON_SOURCE,
        question=f"{title}: {asking}",
        premise=f"検証リクエスト「{title}」に「{option}」と回答したので、その理由を聞いている",
        problem="理由を選ぶまで、確かめた結果が記録されない",
        to_decide=f"「{option}」と回答した理由に、どれが一番近いか。決まると、確かめた結果を記録できる",
        findings=[f"「{option}」と回答した"],
        evidence=[dict(kind="issue", ref=target["ref"], excerpt=target["title"], clipped=False, redacted=False)],
        options=[{"label": label, "changes": changes} for label in labels],
        recommendation=dict(option=labels[0], reason="迷ったら、一番近いものを選ぶ"),
        asks_for="choice",
        target=dict(kind="github", place=target["ref"], title=target["title"]),
        happens_next=changes,
        reason_of={"id": request["id"], "option": option, "step": number, **({} if revision is None else {files.REVISION: revision})},
    )
