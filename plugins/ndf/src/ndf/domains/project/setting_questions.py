"""設定の質問の下書き（#7910。設計は issues/7718/design.md の「質問」）: 守りの方針と運用・足りない点・「NDF の設定を行うか」・会話で指定した値。

`ndf ask open --file` へそのまま渡せる形で返す。今の値・事実・案は呼び手が渡し、回答ごとの値は `ndf.domains.settings.answers` が決める。
関わるキーは質問 1 件にまとめ、選択肢ごとに、消える守りと緩む守りを先頭に並べる。段階（`phase`）は `phase_question` が組む。
下書きの中身は `ndf.domains.queue.setting_patrol_asks` が AI に書かせ、設定の見回り（`setting_patrol_round`）が出す。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any, NamedTuple, Optional

from ndf import contracts
from ndf.core import setting_questions as table
from ndf.core import settings, upgrades
from ndf.core.approval_route import STRATEGY
from ndf.core.setting_decisions import Now, Value, record_home, value_errors
from ndf.domains.ask import setting_choice as chosen
from ndf.domains.ask import shape
from ndf.domains.ask.summary import ASKS_FOR, HAPPENS_NEXT, PREMISE, PROBLEM, TARGET, TO_DECIDE
from ndf.domains.settings import answers, decisions

KEPT = "今のままにする"
AS_DRAFTED, THIS_VALUE = "案のとおりにする", "この値にする"
# 質問の本文に書く、回答の残る所
IN_REPO = f"選んだ回答と理由は、リポジトリの `{settings.SETTINGS_DIR}/{upgrades.RECORD}` に残る。公開のリポジトリでは、だれでも読める"
ON_THIS_PC = "選んだ回答と理由は、この PC にだけ残り、リポジトリには入らない"
_NOTHING_WAITS = "止まる作業は無い。回答が来るまでは今の設定のまま進める"
_KIND_TITLES = {answers.REMOVED: "消える守り", answers.LOOSENED: "緩む守り", answers.CHANGED: "変わる設定"}
# 値の決まらない理由 → 人が読む文
_WHY = {
    answers.NO_RULE: "AI が後で根拠を残して決める",
    answers.NO_FACT: "リポジトリから読めない",
    answers.NO_DRAFT: "値の案が無い",
    answers.INCOMPARABLE: "今の値と、どちらが厳しいかを比べられない",
    answers.INVALID: "値が設定の形に合わない",
    answers.FREE_TEXT: "選択肢でない文で回答した",
    answers.UNRECORDED: "載せた Issue が、決定を記録せずに閉じた",
}


class Material(NamedTuple):
    """質問を組む材料。"""

    now: Mapping[str, Now]  # 聞くキーの今の値
    facts: Mapping[str, Any]  # 読めた事実（`answers.Given` と同じ）
    drafts: Mapping[str, Mapping[str, Any]]  # 選択肢の ID → キー → 値の案
    digests: Mapping[str, str]  # 選択肢の ID → ブランチ戦略の差分のハッシュ
    found: Sequence[str]  # 確かめた事実（聞き直すときは、その根拠）
    recommended: tuple[str, str]  # 推す選択肢の ID と理由


class Gap(NamedTuple):
    """回答から値の決まらなかったキー: 今の値・値の案（作れなければ None）・決まらなかった理由（`answers` の理由の名前）。"""

    now: Now
    draft: Any
    why: str


class _Choice(NamedTuple):
    """選択肢 1 つと、選ぶと決まる設定。"""

    option: dict[str, str]
    writes: list[dict[str, Any]]


def question_draft(question_id: str, material: Material) -> dict[str, Any]:
    """守りの方針・運用・PC と個人の質問 `question_id`。ブランチ戦略の案か差分のハッシュを作れない選択肢は出さない。"""
    question = table.question_table()[question_id]
    choices = _offered_choices(question_id, material)
    if len(choices) < 2:
        raise ValueError(f"質問 {question_id} に、「{KEPT}」のほかに選べる回答が無い")
    pick, why = material.recommended
    home = "この PC" if question["kind"] == "personal" else "このリポジトリ"
    return {
        TARGET: _target(table.TABLE, f'"id": "{question_id}"', f"設定の質問「{question['title']}」の、回答ごとの値の表"),
        PREMISE: f"NDF（この開発の自動化の道具）は、{home}での動き方を設定で決める。設定を 1 つずつ聞く代わりに、「{question['title']}」に"
        f"関わる {len(material.now)} 個を、この質問の回答からまとめて決める",
        "question": question["text"],
        PROBLEM: _NOTHING_WAITS,
        TO_DECIDE: f"{question['text']}。決まると、「{question['title']}」に関わる設定の値と理由を残せる",
        "findings": list(material.found),
        **_chosen_part(question_id, choices.values(), choices[pick].option["label"], why),
        HAPPENS_NEXT: _next_text(material.now),
    }


def option_labels(question_id: str) -> dict[str, str]:
    """質問 `question_id` の選択肢の ID → 名前。「今のままにする」を含む。"""
    return {o["id"]: o["label"] for o in table.question_table()[question_id]["options"]} | {answers.KEEP: KEPT}


def offered_labels(question_id: str, material: Material) -> dict[str, str]:
    """`option_labels` のうち、`question_draft` が出す選択肢。"""
    labels = option_labels(question_id)
    return {option: labels[option] for option in _offered_choices(question_id, material)}


def _offered_choices(question_id: str, material: Material) -> dict[str, _Choice]:
    """出す選択肢の ID → 中身。"""
    choices = {}
    for option, label in option_labels(question_id).items():
        got = values_after(question_id, option, material)
        digest = material.digests[option] if option in material.digests else None
        if STRATEGY in got.undecided or (digest is None and any(c.key == STRATEGY for c in got.changes)):
            continue
        choices[option] = _choice(label, got, digest)
    return choices


def gaps_draft(gaps: Mapping[str, Gap], reason: str) -> dict[str, Any]:
    """足りない点の質問: 回答から値の決まらなかったキーを 1 件にまとめ、案を選んでもらう。案の無いキーは、選んでも今の値のまま残る。"""
    drafted = gap_values(AS_DRAFTED, gaps)
    if not drafted.values:
        raise ValueError("選んでもらう値の案が無い")
    choices = [_choice(AS_DRAFTED, drafted), _choice(KEPT, gap_values(KEPT, gaps))]
    return {
        TARGET: _question_target(next(iter(drafted.values))),
        PREMISE: "NDF（この開発の自動化の道具）の設定についての前の回答だけでは、値の決まらない設定が残った。残ったものを、この 1 件にまとめて聞く",
        "question": "値の決まらなかった設定を、案のとおりに決めるか",
        PROBLEM: _NOTHING_WAITS,
        TO_DECIDE: "値の決まらなかった設定を、案のとおりに決めるか。決まると、残った設定の値と理由を残せる",
        "findings": [f"{key} の値が決まらなかった理由: {_WHY[gap.why]}" for key, gap in gaps.items()],
        **_chosen_part(chosen.GAPS, choices, AS_DRAFTED, reason),
        HAPPENS_NEXT: _next_text(gaps),
    }


def given_draft(key: str, scope: str, now: Now, wanted: Sequence[Value], reason: str) -> dict[str, Any]:
    """会話で人が指定した値の質問。`now` はスコープ `scope` の今の値、`wanted` は値の候補（1 つ目を推す）。"""
    labels = [THIS_VALUE] if len(wanted) == 1 else [f"値の案 {n} にする" for n in range(1, len(wanted) + 1)]
    choices = [
        _choice(label, answers.Answered({key: value}, {}, answers.value_changes(key, now.value, value)), scope=scope)
        for label, value in zip(labels, wanted)
    ]
    choices.append(_choice(KEPT, _as_now({key: now}), scope=scope))
    return {
        TARGET: _question_target(key),
        PREMISE: f"会話で頼まれた値を、NDF（この開発の自動化の道具）の設定 {key} に書く前に、書く値そのものを確かめる",
        "question": f"設定 {key} を、会話で頼まれた値に変えるか",
        PROBLEM: _NOTHING_WAITS,
        TO_DECIDE: f"設定 {key} に書く値。決まると、AI がその値を 1 回だけ書ける",
        "findings": [f"今の値: {chosen.value_text(key, *now.value)}", f"{key} の意味: {settings.definition(key).schema['description']}"],
        **_chosen_part(chosen.GIVEN, choices, labels[0], reason),
        HAPPENS_NEXT: _next_text([key]),
    }


def setup_draft(undecided: int, questions: int, issues: int, reason: str) -> dict[str, Any]:
    """「NDF の設定を行うか」の質問。`undecided` はまだ決めていない数、`questions` と `issues` は、行うと聞く質問と流れる Issue の見込みの件数。"""
    options = {
        chosen.YES: f"続けて質問を {questions} 件ほど出し、AI が決める設定は Issue（見込み {issues} 件）で 1 件ずつ進める",
        chosen.NO: "設定を決めるための質問も Issue も出さない。今の設定のまま動き、後からいつでも始められる",
    }
    labels = chosen.SETUP_WORDS
    return {
        **_kind_part(),
        TARGET: _target(decisions.SCHEMA, '"setup": {', "「NDF の設定を行うか」への回答の記録の形"),
        PREMISE: "NDF（この開発の自動化の道具）の設定には、だれがなぜその値にしたかが残っていないものがある。まとめて決めるかを、始める前に 1 回だけ聞く",
        "question": "NDF の設定を行うか",
        PROBLEM: _NOTHING_WAITS,
        TO_DECIDE: "NDF の設定をまとめて決める作業を始めるか。決まると、続けて質問を出すか、聞くのをやめるかが決まる",
        "findings": [f"まだ決めていない設定は {undecided} 個"],
        "options": [{"label": labels[one], "changes": f"{text}。{chosen.setup_text(one)}"} for one, text in options.items()],
        shape.RECOMMENDATION: {"option": labels[chosen.YES], "reason": reason},
        chosen.FIELD: {chosen.NAME: chosen.SETUP, chosen.CHOICES: [{"option": labels[one], chosen.SETUP: one} for one in options]},
        HAPPENS_NEXT: f"選んだ回答を記録する。設定の値は、この回答では変わらない。{IN_REPO}",
    }


# --- 選択肢ごとの値 ---


def gap_values(option: Optional[str], gaps: Mapping[str, Gap]) -> answers.Answered:
    """足りない点の質問で、選択肢 `option`（名前。選択肢でない文での回答は None）を選んだときの値。"""
    now = {key: gap.now for key, gap in gaps.items()}
    if option is None:
        return answers.Answered({}, dict.fromkeys(gaps, answers.FREE_TEXT), [])
    if option == KEPT:
        return _as_now(now)
    drafted = _drafted(now, {key: gap.draft for key, gap in gaps.items() if gap.draft is not None})
    undecided = {key: drafted.undecided[key] if key in drafted.undecided else answers.NO_DRAFT for key in gaps if key not in drafted.values}
    return drafted._replace(undecided=undecided)


def values_after(question_id: str, option: Optional[str], material: Material) -> answers.Answered:
    """選択肢 `option`（選択肢でない文での回答は None）を選んだときの値。AI が決めるキーは表に値が無いので、案があれば案にする。"""
    drafts = material.drafts[option] if option in material.drafts else {}
    got = answers.values_for(question_id, option, answers.Given(material.now, material.facts, drafts))
    ruleless = {key: material.now[key] for key, why in got.undecided.items() if why == answers.NO_RULE and key in drafts}
    more = _drafted(ruleless, drafts)
    undecided = {key: why for key, why in got.undecided.items() if key not in ruleless} | more.undecided
    return answers.Answered({**got.values, **more.values}, undecided, answers.in_shown_order([*got.changes, *more.changes]))


def _drafted(now: Mapping[str, Now], drafts: Mapping[str, Any]) -> answers.Answered:
    """`now` のキーを、案 `drafts` の値にしたもの。スキーマに合わない案は、決まらないキーにする。"""
    asked = [key for key in now if key in drafts]
    broken = {key: answers.INVALID for key in asked if value_errors(drafts[key], settings.definition(key))}
    values = {key: Value(True, drafts[key]) for key in asked if key not in broken}
    changes = [one for key, value in values.items() for one in answers.value_changes(key, now[key].value, value)]
    return answers.Answered(values, broken, answers.in_shown_order(changes))


def _as_now(now: Mapping[str, Now]) -> answers.Answered:
    """「今のままにする」。スキーマに合わない今の値は、決めたことにできない。"""
    broken = {key: answers.INVALID for key, one in now.items() if one.broken}
    return answers.Answered({key: one.value for key, one in now.items() if key not in broken}, broken, [])


def _choice(label: str, got: answers.Answered, digest: Optional[str] = None, scope: Optional[str] = None) -> _Choice:
    """選択肢の説明は、消える守り・緩む守り・変わる設定・変わらない設定・決まらない設定の順に並べる。"""
    changed = {one.key for one in got.changes}
    writes = {
        key: {
            chosen.KEY: key,
            chosen.SCOPE: scope or record_home(settings.definition(key)),
            **_value_part(key, value, digest, key in changed),
        }
        for key, value in got.values.items()
    }
    rows = [
        (title, [f"{chosen.value_text(c.key, *c.now)} → {chosen.shown_write(writes[c.key])}" for c in got.changes if c.kind == kind])
        for kind, title in _KIND_TITLES.items()
    ]
    rows.append(("今の値のまま決める設定", [chosen.shown_write(write) for key, write in writes.items() if key not in changed]))
    rows.append(("決まらずに今の値で残る設定", [f"{key}（{_WHY[why]}）" for key, why in got.undecided.items()]))
    text = "。".join(f"{title}: {'、'.join(lines)}" for title, lines in rows if lines)
    return _Choice({"label": label, "changes": text}, list(writes.values()))


def _value_part(key: str, value: Value, digest: Optional[str], is_changed: bool) -> dict[str, Any]:
    if key == STRATEGY and is_changed:
        return {chosen.DIGEST: digest}
    return {chosen.VALUE: value.value} if value.set else {chosen.UNSET: True}


# --- 質問の形 ---


def _kind_part() -> dict[str, Any]:
    return {"source": chosen.SOURCE, ASKS_FOR: "choice"}


def _chosen_part(name: str, choices: Iterable[_Choice], recommended: str, reason: str) -> dict[str, Any]:
    """区分・選択肢・推す回答・選択肢ごとに書く設定。"""
    rows = list(choices)
    return {
        **_kind_part(),
        "options": [one.option for one in rows],
        shape.RECOMMENDATION: {"option": recommended, "reason": reason},
        chosen.FIELD: {
            chosen.NAME: name,
            chosen.CHOICES: [{"option": one.option["label"], chosen.WRITES: one.writes} for one in rows if one.writes],
        },
    }


def _next_text(keys: Iterable[str]) -> str:
    """選んだ後に起きることと、回答の残る所。PC と個人の設定だけの質問の回答は、リポジトリに残らない。"""
    homes = {record_home(settings.definition(key)) for key in keys}
    return f"選んだ選択肢に書いてある値だけを、決めた理由とともに残す。{IN_REPO if settings.REPO in homes else ON_THIS_PC}"


def _question_target(key: str) -> dict[str, str]:
    """キー `key` が属する質問の表の行。"""
    (owner,) = table.owning_questions(key, table.question_table().values())
    return _target(table.TABLE, f'"id": "{owner}"', f"設定 {key} が属する質問の、回答ごとの値の表")


def _target(rel: str, first: str, title: str) -> dict[str, str]:
    """コントラクト `rel` の、`first` で始まる行から、同じ字下げの閉じ括弧までを対象にする。"""
    path = contracts.contracts_dir() / rel
    lines = path.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip().startswith(first))
    indent = len(lines[start]) - len(lines[start].lstrip())
    end = next(i for i in range(start + 1, len(lines)) if lines[i].startswith("}", indent) and not lines[i][:indent].strip())
    return {"kind": "inline", "place": f"{path}:{start + 1}-{end + 1}", "title": title}
