"""オーガナイザーの受け付け（#6518。設計は docs/ndf/detail/roles.md の「オーガナイザーの受け付け」）。

`ndf supervisor` とその AI（ワーカー・レフェリー）が人へ出す質問は、窓口がフロント（`screen`）のとき、フロントへ直に出さずに
受け付けに置く。オーガナイザー（セッションの会話の AI）は受け付けを読み、次のどれかにする。

| 捌き方 | コマンド | フロント | Issue |
| --- | --- | --- | --- |
| 自分で回答する（見守る人宛ての質問を除く） | `ndf ask answer <ID>`（回答した人はオーガナイザー） | 出ない | 1 行残る |
| 形を直して人へ出す | `ndf ask forward <ID> --file <JSON> --language <言語>` | 出る | 人の回答を写す |
| 取り下げる | `ndf ask retract <ID> --reason <理由>` | 出ない | 1 行残る |

人だけが回答する承認（設計の承認・要求の承認・リリースの承認・取り返しのつかない操作）は、オーガナイザーが代わりに回答できない（人へ出すか
取り下げるだけ）。子どものセッションの見守る人宛ての質問（#7510）も同じである。受け付けに置いてから `ask.intake` の秒を過ぎても捌かれない質問は、止まらないよう、そのままフロントに出す。
窓口が `cli`（オーガナイザーがいない）なら受け付けを通さず、今の道で人へ出す。
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from ndf import contracts
from ndf.contracts import limits
from ndf.domains.ask import approval_proof, beginner_exit, files, issue_ask, kids, shape, store, window_kind
from ndf.domains.ask.beginner_stage import MOST_OPTIONS
from ndf.domains.ask.files import HELD, in_intake
from ndf.domains.ask.summary import ASKS_FOR, BACKGROUND, BLOCKED, MATERIALS, PREMISE, PROBLEM, REPLACED, SUBJECT, TARGET, is_headed

LIMIT = "ask.intake"
# オーガナイザーが回答したときの回答した人
ORGANIZER = "オーガナイザー"
# 人だけが回答する承認の資料を、1 回の AI の呼び出しに書かせて人へ出すコマンド（`queue.ask_draft`。#7658）
DRAFT_OPTION = "--draft-ask"
LANGUAGE_OPTION = "--language"
DRAFT = f"ndf supervisor {DRAFT_OPTION} {{id}} {LANGUAGE_OPTION} <言語>"


def reshaped_fields() -> list[str]:
    """人へ出すときに直せる項目: 質問の入力の項目のうち、区分（`source`。回答を写す先を決める）を除いたもの。"""
    return [k for k in contracts.load_schema(shape.SCHEMA)["$defs"]["input"]["properties"] if k != "source"]


def entry(env: Mapping[str, str], issue: Optional[int], gate: bool = False) -> Optional[dict[str, Any]]:
    """質問を置くときの受け付けの欄。窓口が `cli` なら None（受け付けを通さない）。
    `issue` は回答・取り下げを 1 行残す Issue、`gate` は人だけが回答する承認か。"""
    if window_kind.kind_of(env) != window_kind.SCREEN:
        return None
    return {"state": HELD, "issue": issue, "gate": gate}


def organizer_session(env: Mapping[str, str]) -> bool:
    """フロントの会話の AI（オーガナイザー）の中で打ったか。フロントは AI の外からコマンドを打つ。"""
    return window_kind.kind_of(env) == window_kind.SCREEN and window_kind.ai_session(env)


def past_due(question: Mapping[str, Any], now: Optional[datetime] = None) -> bool:
    """受け付けに置いてから `ask.intake` の秒を過ぎたか。"""
    at = now if now is not None else datetime.now(timezone.utc)
    return datetime.fromisoformat(question[files.ASKED_AT]) + timedelta(seconds=limits.seconds(LIMIT)) <= at


def shown(question: Mapping[str, Any], now: Optional[datetime] = None) -> bool:
    """フロントに出すか: 受け付けを通らない質問・人へ出した質問・捌かれずに時間を過ぎた質問。学ぶ問いは出さない。"""
    return not files.is_learn(question) and (not in_intake(question) or past_due(question, now))


def triage(question: Mapping[str, Any]) -> Optional[str]:
    """オーガナイザーがまだ捌いていない受け付けの質問なら、捌き方の 1 文。ほかは None。"""
    if not in_intake(question) or question["state"] != files.WAITING:
        return None
    ident = question["id"]
    person_only = question["intake"]["gate"] or kids.is_for_guardian(question)
    answer = "" if person_only else f"自分で回答する（`ndf ask answer {ident} --option <名前>`）／"
    if draftable(question):
        answer = f"資料を 1 回の AI の呼び出しに書かせて人へ出す（`{DRAFT.format(id=ident)}`。先にこれを打ち、断られたときだけ次を使う）／"
    return f"{answer}形を直して人へ出す（`ndf ask forward {ident} --file <JSON> --language <言語>`）／取り下げる（`ndf ask retract {ident} --reason <理由>`）"


def draftable(question: Mapping[str, Any]) -> bool:
    """人だけが回答する承認のうち、資料を 1 回の AI の呼び出しに書かせられるものか（設計の承認と要求の承認。#7658）。
    `ndf supervisor` が着手の条件の行から出した質問は、材料を Issue と PR の番号から集められる。"""
    return in_intake(question) and question["state"] == files.WAITING and question["intake"]["gate"] and question.get("decide") is not None


def triage_record(question: Mapping[str, Any]) -> dict[str, Any]:
    """捌きの記録の 1 行。出した行・時刻・推す案・決着を、質問の保存先から作る（#7658）。"""
    held, decided = question.get("intake"), question.get("decide")
    answer, gone = question.get("answer"), question.get(files.RETRACTED)
    pick = question.get(shape.RECOMMENDATION)
    return {
        "kind": "record",
        "id": question["id"],
        "short_id": files.short_id(question["id"]),
        "issue": decided["issue"] if decided is not None else held["issue"] if held is not None else None,
        "question": question["question"],
        "state": question["state"],
        "intake": None if held is None else held["state"],
        "recommended": None if pick is None else pick["option"],
        files.ASKED_AT: question[files.ASKED_AT],
        "forwarded_at": None if held is None else held.get("forwarded_at"),
        "result": files.said(answer) if answer is not None else gone["reason"] if gone is not None else None,
        "settled_at": answer["at"] if answer is not None else gone["at"] if gone is not None else None,
    }


def organizer_refusal(question: Mapping[str, Any], env: Mapping[str, str]) -> Optional[str]:
    """オーガナイザーが受け付けの質問に回答してよいか。断るなら理由。"""
    if not organizer_session(env) or question.get("intake") is None or not question["intake"]["gate"]:
        return None
    return "人だけが回答する承認（設計の承認・要求の承認・リリースの承認・取り返しのつかない操作）は、オーガナイザーが代わりに承認しない。形を確かめて `ndf ask forward` で人へ出す"


def with_kept(question: Mapping[str, Any], reshaped: Any) -> Any:
    """受け付けの質問 `question` に、直した項目 `reshaped` を重ねた、人へ出る中身。`reshaped` の形が違えばそのまま返す。
    `reshaped` が依頼の 6 見出しの形なら、置き換えた前の形の欄は人へ見せないので重ねない。"""
    if not isinstance(reshaped, Mapping):
        return reshaped
    hidden = REPLACED if is_headed(reshaped) else frozenset()
    return {k: question[k] for k in reshaped_fields() if k in question and k not in hidden} | dict(reshaped)


def completed(question: Mapping[str, Any], reshaped: Any) -> Any:
    """`reshaped` で省いた項目のうち、出す前に確かめるもの（頼んでいること・対象・資料）を、受け付けの質問から渡す形で補う。"""
    if not isinstance(reshaped, Mapping):
        return reshaped
    held = {k: question[k] for k in (ASKS_FOR, TARGET, MATERIALS) if k in question}
    if TARGET in held:
        held[TARGET] = as_given(held[TARGET])
    if MATERIALS in held:
        held[MATERIALS] = [as_given(m) for m in held[MATERIALS]]
    return {**held, **_in_form_of(question, reshaped)}


def _in_form_of(question: Mapping[str, Any], reshaped: Mapping[str, Any]) -> dict[str, Any]:
    """受け付けの質問が依頼の 6 見出しの形なら、前の形で書いた `reshaped` もその形にする。前の形の欄の文は置き換えた先の欄へ移し、
    書かれていない欄は受け付けの質問から補う。移さないと、書き直した文が見出しに出ずに消えるためである。"""
    if not is_headed(question):
        return dict(reshaped)
    moved = {new: reshaped[old] for old, new in ((BACKGROUND, PREMISE), (BLOCKED, PROBLEM)) if old in reshaped}
    rest = {k: v for k, v in reshaped.items() if k not in REPLACED}
    return {**{name: question[name] for name in SUBJECT}, **moved, **rest}


def as_given(material: Mapping[str, Any]) -> dict[str, Any]:
    """残した対象か資料を、渡す形に戻す（確かめた結果を除き、確かめ直せるようにする）。"""
    return {k: material[k] for k in ("kind", "place", "title", "version") if k in material}


def _changed_subject(question: Mapping[str, Any], reshaped: Mapping[str, Any]) -> Optional[str]:
    """受け付けの質問が決めた、頼んでいることか対象を変えているか。変えていれば断る理由。"""
    if ASKS_FOR in question and reshaped[ASKS_FOR] != question[ASKS_FOR]:
        return f"頼んでいること（{ASKS_FOR}）は変えない: {question[ASKS_FOR]}"
    if TARGET in question and any(reshaped[TARGET][k] != question[TARGET][k] for k in ("kind", "place")):
        return f"対象（{TARGET}）は変えない: {question[TARGET]['place']}"
    return None


def forward_problem(question: Mapping[str, Any], reshaped: Mapping[str, Any], only_choices: bool = False) -> Optional[str]:
    """形を直した質問 `reshaped`（`ask.schema.json` の input）を人へ出せるか。出せないなら理由。
    `only_choices` は、選択肢の数を減らして出す利用者か（#6701）。"""
    if not in_intake(question) or question["state"] != files.WAITING:
        return "受け付けでオーガナイザーが捌くのを待っている質問ではない"
    if reshaped["source"] != question["source"]:
        return f"区分（source）は変えない: {question['source']}"
    if (changed := _changed_subject(question, reshaped)) is not None:
        return changed
    if (changed := issue_ask.forward_refusal(question, reshaped)) is not None:
        return changed
    if approval_proof.needs_proof(question) and "reversible" in reshaped:
        return "戻し方（reversible）を足さない。足すと、本人の回答の証拠が要る質問でなくなる"
    labels = sorted(o["label"] for o in question["options"])
    given = sorted(o["label"] for o in reshaped["options"])
    fewer = only_choices and len(labels) > MOST_OPTIONS and set(given) < set(labels)
    if given != labels and not fewer:
        # 選択肢の名前で回答を Issue へ写すので、名前は変えず、変わること・比べる観点・見本を書き直す
        return f"選択肢の名前は変えない（{'・'.join(labels)}）。変わること（changes）と比べる観点・見本を直す"
    return None


def forward(folder: Path, question: Mapping[str, Any], reshaped: Mapping[str, Any], language: str) -> bool:
    """形を直した質問を人へ出す（フロントに出す）。先に出していれば何も変えずに偽。"""
    # 置いたときに直した項目（段階に合わせた文）は元の文のものなので、形を直した質問のものか、無ければ空で置き換える
    fields = {**{k: reshaped[k] for k in reshaped_fields() if k in reshaped}, beginner_exit.PLAIN: reshaped.get(beginner_exit.PLAIN)}
    record = {"question": fields, "language": language, "at": files.now()}
    return files.publish_record(files.question_file(folder, files.FORWARDED, question["id"]), record)


def reuse_forwarded(folder: Path, question: Mapping[str, Any], sent: Mapping[str, Any]) -> bool:
    """人へ出した質問 `sent` の資料を、受け付けの質問 `question` に付けて人へ出す（#7658）。"""
    return forward(folder, question, _in_form_of(question, sent), sent["intake"]["language"])


def settled_by_organizer(question: Mapping[str, Any]) -> bool:
    """人へ出さずにオーガナイザーが回答したか取り下げた質問か（人へ出さずに時間を過ぎた質問への人の回答は除く）。"""
    if not in_intake(question):
        return False
    if question["state"] == files.RETRACTED:
        return True
    return question["state"] == files.ANSWERED and question["answer"]["by"] == ORGANIZER


def unnoted(folder: Path, repo: str) -> list[dict[str, Any]]:
    """リポジトリ `repo` から出し、オーガナイザーが回答した・取り下げ、まだ Issue に残していない質問（出した順）。
    決めることへの回答は、回答を Issue へ写すとき（`decisions.apply_answer`）に回答の行が残るので除く。"""
    found = store.questions(folder, True) if folder.is_dir() else []
    return [
        q
        for q in found
        if q["repo"] == repo
        and settled_by_organizer(q)
        and q["intake"]["issue"] is not None
        and not (q["state"] == files.ANSWERED and q.get("decide") is not None)
        and not files.question_file(folder, files.NOTED, q["id"]).exists()
    ]


def keep_noted(folder: Path, ident: str) -> None:
    """Issue に 1 行残したマーカーを書く。以後のサイクルは残し直さない。"""
    files.publish_record(files.question_file(folder, files.NOTED, ident), {"at": files.now()})
