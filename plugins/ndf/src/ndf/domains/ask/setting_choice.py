"""設定の選択の記録（#7649 の決定 7）: 守りに関わる設定の値を人が選んだことを残し、AI の中からの書き込みと照らす。

記録は区分 `ndf-ask:setting` の質問と、その回答である。質問は、選択肢ごとに書く値（`setting.writes`）を持つ。回答は人だけが記録し
（`ndf ask answer` が AI の中からの回答を断り、`AskUserQuestion` の回答は hook が読む）、書き込むコマンドは `--choice <質問の ID>` で受けて、選ばれた値を 1 回だけ書く。
書ける値を載せた設計の承認の質問も同じ `--choice` で受け、`design_choice` が照らす（#7711）。
人の端末からの書き込みは、`--choice` を付けたときだけ同じように照らす。

質問の形は 2 つある。1 つの設定を選ぶ形（`setting.key`）と、質問の名前と、選択肢ごとに書く複数のキー・値・スコープを持つ形（`setting.choices`。
#7910）である。後の形の選択は `claim_write`・`claim_setup` が照らし、質問とキーの組ごとに 1 回だけ使える。届け方の質問で選んだブランチ戦略だけは、
前の形と同じ `claim_choice` が照らす（#7949）。今の値を人が選んだ値として記録する
`ndf settings decide` は値を書かないので、使用済みの選択も受ける（`chosen_question`。#7937）。
"""

from __future__ import annotations

import hashlib
import json
import shlex
from collections.abc import Callable, Collection, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.core import places, setting_questions, settings
from ndf.core.approval_route import PHASE, STRATEGY
from ndf.core.approval_wait import APPROVAL_SKILL, MERGE_SKILL, RELEASE_SKILL, SETUP_SKILL
from ndf.core.setting_decisions import Value, value_errors
from ndf.domains.ask import design_choice, files, store, window_kind

SOURCE = files.SETTING
# 質問の、選ぶ設定のキーと、選択肢ごとに書く値の項目（`ask.schema.json` の `setting_choice`）
FIELD = "setting"
# 人が選んだ記録が必要な設定
GUARDED = (PHASE, STRATEGY)
# 書く値の形: 値・消す・ブランチ戦略の差分のハッシュ
VALUE, UNSET, DIGEST = "value", "unset", "digest"
CHOICE_OPTION = setting_questions.CHOICE_OPTION
# 使用済みのマーカーの、書いた値の全体の項目（差分のハッシュを選んだ値を、後から今の値と照らすため）
WROTE = "wrote"
# 複数の設定を選ぶ形の項目: 質問の名前・選択肢の一覧・書く設定の一覧・その設定のキーとスコープ
NAME, CHOICES, WRITES, KEY, SCOPE = "question", "choices", "writes", "key", "scope"
# 表（`ndf.core.setting_questions`）に無い質問の名前: 足りない点・「NDF の設定を行うか」・会話で指定した値
GAPS, SETUP, GIVEN = "gaps", "setup", "given"
YES, NO = "yes", "no"
SETUP_WORDS = {YES: "行う", NO: "行わない"}
_SCOPE_WORDS = {settings.REPO: "リポジトリ", settings.PC: "所有PC", settings.LOCAL: "個人設定"}
HUMAN_ONLY = "設定の選択は人だけが記録する。AI の中で動くコマンドからは受けない（人に回答の仕方を伝えて待つ）"
_GUIDE = "Skill development-workflow の references/project-analysis.md の「守りに関わる設定は人が選ぶ」"
_GIVEN_GUIDE = "Skill development-workflow の references/project-analysis.md の「会話で人が値を指定したとき」"
# 設定のキー → 使う設定の Skill
_SKILLS = {
    PHASE: f"Skill {SETUP_SKILL}（承認を減らすためなら {APPROVAL_SKILL}）",
    STRATEGY: f"Skill {RELEASE_SKILL}（承認の受け方なら {APPROVAL_SKILL}、マージする主体なら {MERGE_SKILL}）",
}
# 設定のキー → `writes` の行の書き方
_FORMS = {
    PHASE: '{"option": <選択肢の名前>, "value": <値>}（消すなら value の代わりに "unset": true）',
    STRATEGY: '{"option": <選択肢の名前>, "digest": <示した差分のハッシュ>}',
}


class Refused(Exception):
    """人が選んだ記録が無いか、書く値と合わない。"""


class Picked(NamedTuple):
    """人が選んだ記録。`spend` は書く直前に呼び、記録を使用済みにする。`approval` は、根拠が設計の承認のとき変更の記録に残す中身。"""

    question: Mapping[str, Any]
    spend: Callable[[], None]
    approval: Optional[dict[str, Any]] = None


def is_choice(question: Mapping[str, Any]) -> bool:
    """設定の値を人に選んでもらう質問か。"""
    return question.get("source") == SOURCE


def touches_guarded(pointer: str) -> bool:
    """`.ndf/project.json` の中の位置（JSON Pointer）が、人が選ぶ設定の中か。"""
    return pointer.split("/")[1] in {key.removeprefix("project.") for key in GUARDED}


def setting_problems(given: Mapping[str, Any]) -> list[dict[str, str]]:
    """形の合った質問 `given` の、区分と書く値の食い違い（種類・項目の場所・理由）。"""
    if is_choice(given) != (FIELD in given):
        return [_row(FIELD, f"区分 {SOURCE} の質問にだけ、必ず書く")]
    if not is_choice(given):
        return []
    if CHOICES in given[FIELD]:
        return _choices_problems(given)
    key, writes = given[FIELD]["key"], given[FIELD]["writes"]
    labels, named = {o["label"] for o in given["options"]}, [w["option"] for w in writes]
    allowed = (DIGEST,) if key == STRATEGY else (VALUE, UNSET)
    checks = (
        (given["asks_for"] != "choice", "asks_for", "設定の値を選んでもらう質問は choice にする"),
        (not set(named) <= labels or len(set(named)) < len(named), "setting/writes", "option は options の名前を 1 回ずつ書く"),
        (any(set(_wanted_of(w)) - set(allowed) for w in writes), "setting/writes", f"{key} の書く値は {_FORMS[key]} で書く"),
        (
            any(VALUE in w and w[VALUE] not in settings.choices_of(PHASE) for w in writes),
            "setting/writes",
            f"値は {'・'.join(settings.choices_of(PHASE))}",
        ),
    )
    return [_row(name, reason) for bad, name, reason in checks if bad]


def _choices_problems(given: Mapping[str, Any]) -> list[dict[str, str]]:
    """複数の設定を選ぶ質問の、`setting_problems`。"""
    name, choices = given[FIELD][NAME], given[FIELD][CHOICES]
    labels, named = {o["label"] for o in given["options"]}, [c["option"] for c in choices]
    known = [*setting_questions.question_table(), GAPS, SETUP, GIVEN]
    checks = (
        (given["asks_for"] != "choice", "asks_for", "設定の値を選んでもらう質問は choice にする"),
        (name not in known, "setting/question", f"質問の名前は {'・'.join(known)}"),
        (not set(named) <= labels or len(set(named)) < len(named), "setting/choices", "option は options の名前を 1 回ずつ書く"),
        (any((SETUP in c) != (name == SETUP) for c in choices), "setting/choices", f"{SETUP} は、質問 {SETUP} の選択肢にだけ、必ず書く"),
    )
    rows = [_row(where, reason) for bad, where, reason in checks if bad]
    for choice in choices:
        writes = choice[WRITES] if WRITES in choice else []
        if len({w[KEY] for w in writes}) < len(writes):
            rows.append(_row("setting/choices", f"「{choice['option']}」に、同じキーを 2 回書いている"))
        rows += [_row("setting/choices", why) for w in writes if (why := _write_problem(name, w)) is not None]
    return rows


def _write_problem(name: str, write: Mapping[str, Any]) -> Optional[str]:
    """質問 `name` の書く設定 1 つの誤り。スキーマに合わない値は、人に選んでもらう前に断る。"""
    key, found = write[KEY], settings.definitions().get(write[KEY])
    if found is None:
        return f"知らない設定のキー: {key}"
    if write[SCOPE] not in found.rules.scopes:
        return f"{key} は {write[SCOPE]} に置けない（置けるスコープ: {'・'.join(found.rules.scopes)}）"
    questions = setting_questions.question_table()
    if name in questions and setting_questions.owning_questions(key, questions.values()) != [name]:
        return f"{key} は質問 {name} に属さない"
    if name == GIVEN and key in GUARDED:
        return f"{key} は、1 つの設定を選ぶ形（{FIELD} の key と writes）で聞く"
    if DIGEST in write and key != STRATEGY:
        return f"{DIGEST} を書けるのは {STRATEGY} だけ"
    errors = value_errors(write[VALUE], found) if VALUE in write else []
    return f"{key} の値がスキーマに合わない: {'; '.join(errors)}" if errors else None


def _row(name: str, reason: str) -> dict[str, str]:
    return {"kind": "invalid", "name": name, "reason": reason}


def _wanted_of(write: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in write.items() if k != "option"}


def with_writes_shown(question: Mapping[str, Any]) -> dict[str, Any]:
    """選択肢ごとに実際に書く値を、分かったことの行に足した質問。選択肢の名前と書く値が食い違えば、人が読んで気づける。"""
    rows = [f"「{label}」を選ぶと、{text}" for label, text in _unsaid_writes(question).items()]
    return {**question, "findings": [*question["findings"], *rows]}


def with_writes_in_options(question: Mapping[str, Any]) -> dict[str, Any]:
    """実際に書く値を、選択肢の説明に足した質問。`AskUserQuestion` では、選ぶ欄だけを読んで選べるためである。"""
    written = _unsaid_writes(question)
    options = [{**o, "changes": f"{o['changes']}（{written[o['label']]}）"} if o["label"] in written else o for o in question["options"]]
    return {**question, "options": options}


def _unsaid_writes(question: Mapping[str, Any]) -> dict[str, str]:
    """選択肢の名前 → 実際に書く値の文。複数の設定を選ぶ形では、選択肢の説明にもう同じ文がある設定を除く。"""
    field = question[FIELD]
    if CHOICES not in field:
        return {w["option"]: _written_text(field["key"], _wanted_of(w)) for w in field["writes"]}
    said = {o["label"]: o["changes"] for o in question["options"]}
    texts = {c["option"]: [setup_text(c[SETUP])] if SETUP in c else [shown_write(w) for w in c[WRITES]] for c in field[CHOICES]}
    unsaid = {label: [one for one in rows if one not in said[label]] for label, rows in texts.items()}
    return {label: f"次のとおりに決まる: {'、'.join(rows)}" for label, rows in unsaid.items() if rows}


def shown_write(write: Mapping[str, Any]) -> str:
    """複数の設定を選ぶ形の、書く設定 1 つの文（値とキーとスコープ）。質問を組む所と、出す前に足す所が同じ文を使う。"""
    said = f"差分のハッシュ {write[DIGEST]} の中身" if DIGEST in write else value_text(write[KEY], UNSET not in write, write.get(VALUE))
    return f"{said}（{write[KEY]}・{_SCOPE_WORDS[write[SCOPE]]}）"


def value_text(key: str, is_set: bool, value: Any) -> str:
    """設定 `key` の値の文。書いていなければ既定の値。"""
    if is_set:
        return json.dumps(value, ensure_ascii=False)
    found = settings.definition(key)
    default = None if found.rules.default_from is not None else settings.default_of(found)
    return "既定" if default is None else f"既定の {json.dumps(default, ensure_ascii=False)}"


def setup_text(choice: str) -> str:
    return f"「NDF の設定を行うか」に「{SETUP_WORDS[choice]}」と記録する"


def _written_text(key: str, wanted: Mapping[str, Any]) -> str:
    if UNSET in wanted:
        return f"{key} を消す（書いていなければ、そのまま）"
    return f"{key} に {wanted[VALUE]} を書く" if VALUE in wanted else f"{key} を、差分のハッシュ {wanted[DIGEST]} の中身に書き換える"


def how_to_choose(question: Mapping[str, Any]) -> str:
    """人の回答の仕方の 1 文。"""
    labels = "・".join(o["label"] for o in question["options"])
    ident = question["id"]
    return (
        f"人が自分の端末（AI の会話の外）で、このリポジトリから `ndf ask show {ident}` で読み、"
        f"`ndf ask answer {ident} --option <選択肢の名前>`（{labels}）を打つ"
    )


def claim_choice(
    root: Path, key: str, wanted: Mapping[str, Any], ident: Optional[str], env: Mapping[str, str], whole: Optional[Mapping[str, Any]] = None
) -> Optional[Picked]:
    """設定 `key` へ `wanted` を書いてよいか。AI の中か、質問 `ident` を渡したときは、その質問で人が同じ値を選んでいなければ `Refused`。
    `whole` は書く値の全体（`value` か `unset`）で、`wanted` が差分のハッシュのときに渡す。設計の承認は値の全体と照らす。

    記録の必要が無い書き込み（質問を渡さない人の端末・ほかの設定）なら None。"""
    if key not in GUARDED or (ident is None and not window_kind.ai_session(env)):
        return None
    if ident is None:
        raise _unchosen(key, wanted, "人が選んだ記録（--choice <質問の ID>）が無い")
    written = dict(wanted if whole is None else whole)
    folder = places.prepare("ndf-ask", root)
    found = store.resolve(folder, ident)
    if len(found) == 1 and design_choice.holds_settings(found[0]):
        return _claim_design(folder, found[0], root, key, wanted, written)
    if len(found) != 1 or not _asks_setting(found[0], root, key):
        raise _unchosen(key, wanted, f"このリポジトリの {key} を選ぶ質問か、書ける値を載せた設計の承認の質問が 1 つに決まらない: {ident}")
    (question,) = found
    _require_picked(question, key, wanted)
    used = _unchosen(key, wanted, f"質問 {question['id']} の選択は、もう使った")
    spent = files.question_file(folder, files.SPENT, question["id"])
    if spent.exists():
        raise used

    def spend() -> None:
        if not files.publish_record(spent, {"at": files.now(), WROTE: written}):
            raise used

    return Picked(question, spend)


def _asks_setting(question: Mapping[str, Any], root: Path, key: str) -> bool:
    """`question` が、リポジトリ `root` の設定 `key` を選ぶ質問か。"""
    field = question[FIELD] if is_choice(question) else {}
    keys = {w[KEY] for c in field[CHOICES] if WRITES in c for w in c[WRITES]} if CHOICES in field else {field.get(KEY)}
    return key in keys and question["repo"] == str(places.main_dir(root))


def _require_picked(question: Mapping[str, Any], key: str, wanted: Mapping[str, Any]) -> None:
    """人が `question` で `wanted` を書く選択肢を選んでいなければ `Refused`。"""
    if question["state"] != files.ANSWERED:
        raise _unchosen(key, wanted, f"質問 {question['id']} に、人がまだ回答していないか、取り下げた")
    if not any(w[KEY] == key and _wanted_part(w) == dict(wanted) for w in _picked_writes(question)):
        raise _unchosen(key, wanted, f"質問 {question['id']} で人が選んだ値（{files.said(question['answer'])}）と違う")


def claim_write(root: Path, key: str, scope: str, wanted: Mapping[str, Any], ident: str) -> Picked:
    """複数の設定を選ぶ質問 `ident` で、人が `scope` の設定 `key` に `wanted`（値・消す・ハッシュのどれか 1 つ）を選んだ記録。
    選んでいないか、同じキーにもう使っていれば `Refused`。"""
    folder, question, choice = _picked_choice(root, ident)
    row = _picked_row(question, choice[WRITES] if WRITES in choice else [], key)
    if row[SCOPE] != scope:
        raise Refused(f"質問 {question['id']} で人が選んだ {key} のスコープは {row[SCOPE]} で、{scope} ではない")
    if _exact(_wanted_part(row)) != _exact(wanted):
        raise Refused(f"{key} に書く値が、質問 {question['id']} で人が選んだ値と違う: {shown_write(row)}")
    return _single_use(folder, question, key)


def chosen_question(root: Path, key: str, now: Value, scopes: Collection[str], ident: str) -> Mapping[str, Any]:
    """人が設定 `key` の今の値 `now` を選んだ質問 `ident`（設計の承認を含む）。使用済みでもよい。`scopes` は `now` を読んだスコープ。
    選んだ値が今の値と違えば `Refused`。"""
    folder = places.prepare("ndf-ask", root)
    found = store.resolve(folder, ident)
    if len(found) == 1 and design_choice.holds_settings(found[0]):
        if not now.set:
            raise Refused("設計の承認では、値を消したことを決められない")
        try:
            design_choice.usable_approval(folder, found[0], root, key, now.value, again=True)
        except design_choice.Unusable as exc:
            raise Refused(str(exc)) from exc
        return found[0]
    question = _answered_question(root, folder, ident)
    row = _picked_row(question, _picked_writes(question), key)
    if row[SCOPE] not in scopes:
        raise Refused(f"質問 {question['id']} で人が選んだ {key} のスコープ {row[SCOPE]} の値は、決定に残せない")
    if _exact(_chosen_value(folder, question, row)) != _exact({VALUE: now.value} if now.set else {UNSET: True}):
        raise Refused(f"{key} の今の値（{value_text(key, *now)}）が、質問 {question['id']} で人が選んだ値と違う: {shown_write(row)}")
    return question


def _picked_writes(question: Mapping[str, Any]) -> list[dict[str, Any]]:
    """人が選んだ選択肢が書く設定。1 つの設定を選ぶ形も、複数を選ぶ形の行にそろえる。"""
    field, picked = question[FIELD], question["answer"]["option"]
    if CHOICES in field:
        return [w for c in field[CHOICES] if c["option"] == picked and WRITES in c for w in c[WRITES]]
    return [{KEY: field["key"], SCOPE: settings.REPO, **_wanted_of(w)} for w in field["writes"] if w["option"] == picked]


def _picked_row(question: Mapping[str, Any], writes: Sequence[Mapping[str, Any]], key: str) -> Mapping[str, Any]:
    """人が選んだ設定 `writes` のうち、`key` の行。"""
    row = next((w for w in writes if w[KEY] == key), None)
    if row is None:
        raise Refused(f"質問 {question['id']} への人の回答（{files.said(question['answer'])}）では、{key} の値は決まらない")
    return row


def _wanted_part(row: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in row.items() if k not in (KEY, SCOPE)}


def _chosen_value(folder: Path, question: Mapping[str, Any], row: Mapping[str, Any]) -> Any:
    """選んだ値。差分のハッシュを選んだときは、その選択で書いた値（まだ書いていなければ `Refused`）。"""
    if DIGEST not in row:
        return _wanted_part(row)
    spent = files.question_file(folder, files.SPENT, question["id"])
    wrote = json.loads(spent.read_text(encoding="utf-8")).get(WROTE) if spent.exists() else None
    if wrote is None:
        raise Refused(f"質問 {question['id']} で人が選んだ {row[KEY]} の差分を書いた記録が無いので、今の値と照らせない")
    return wrote


def claim_setup(root: Path, answer: str, ident: str) -> Picked:
    """「NDF の設定を行うか」の質問 `ident` で、人が `answer`（`YES` か `NO`）を選んだ記録。違うか、もう使っていれば `Refused`。"""
    folder, question, choice = _picked_choice(root, ident)
    if choice.get(SETUP) != answer:
        raise Refused(f"質問 {question['id']} で人が選んだのは「{choice['option']}」で、{setup_text(answer)} 選択ではない")
    return _single_use(folder, question, SETUP)


def _exact(value: Any) -> str:
    """JSON として同じ値かを比べる文（Python では等しい `1` と `true` を分ける）。"""
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _picked_choice(root: Path, ident: str) -> tuple[Path, dict[str, Any], Mapping[str, Any]]:
    """このリポジトリの、複数の設定を選ぶ質問 `ident` と、その保存先と、人が選んだ選択肢。"""
    folder = places.prepare("ndf-ask", root)
    question = _answered_question(root, folder, ident)
    if CHOICES not in question[FIELD]:
        raise Refused(f"質問 {question['id']} は、{question[FIELD]['key']} だけを選ぶ質問である")
    choice = next((c for c in question[FIELD][CHOICES] if c["option"] == question["answer"]["option"]), None)
    if choice is None:
        raise Refused(f"質問 {question['id']} への人の回答（{files.said(question['answer'])}）では、設定は決まらない")
    return folder, question, choice


def _answered_question(root: Path, folder: Path, ident: str) -> dict[str, Any]:
    """人が回答した、このリポジトリの設定を選ぶ質問 `ident`。"""
    home = str(places.main_dir(root))
    found = [q for q in store.resolve(folder, ident) if is_choice(q) and q["repo"] == home]
    if len(found) != 1:
        raise Refused(f"このリポジトリの設定を選ぶ質問が 1 つに決まらない: {ident}")
    (question,) = found
    if question["state"] != files.ANSWERED:
        raise Refused(f"質問 {question['id']} に、人がまだ回答していないか、取り下げた")
    return question


def _single_use(folder: Path, question: dict[str, Any], key: str) -> Picked:
    """質問とキーの組で 1 回だけ使える記録。"""
    spent = files.numbered_file(folder, files.SPENT_SETTING, question["id"], hashlib.sha256(key.encode()).hexdigest()[:12])
    used = Refused(f"質問 {question['id']} の {key} の選択は、もう使った")
    if spent.exists():
        raise used

    def spend() -> None:
        if not files.publish_record(spent, {"at": files.now(), "key": key}):
            raise used

    return Picked(question, spend)


def _claim_design(
    folder: Path, question: Mapping[str, Any], root: Path, key: str, wanted: Mapping[str, Any], whole: Mapping[str, Any]
) -> Picked:
    """設計の承認の質問 `question` を根拠に書いてよいか（`design_choice`）。"""
    if VALUE not in whole:
        raise _unchosen(key, wanted, "設計の承認では、値を消せない")
    try:
        found = design_choice.usable_approval(folder, question, root, key, whole[VALUE])
    except design_choice.Unusable as exc:
        raise _unchosen(key, wanted, str(exc)) from exc

    def spend() -> None:
        if not found.spend():
            raise _unchosen(key, wanted, f"質問 {question['id']} の承認は、もう使った")

    return Picked(question, spend, found.record)


def _unchosen(key: str, wanted: Mapping[str, Any], why: str) -> Refused:
    """書かずに断る理由と、人へ出す質問の出し方。"""
    return Refused(
        f"{key} は守りに関わる設定なので、AI の中からと、{CHOICE_OPTION} を付けたときは、人が選んだ値だけを書く。{why}。設定は変えていない"
        f"（書こうとした値: {json.dumps(dict(wanted), ensure_ascii=False)}）。{_SKILLS[key]} の手順で進める。人へ質問を出す: {_GUIDE}のとおり、推す値・理由・"
        f"選択肢ごとに変わる動きと、`{FIELD}`（key は {key}、writes は選択肢ごとの {_FORMS[key]}）を持つ区分 {SOURCE} の質問を、"
        "`ndf ask open --language <言語>` で出し、結果の案内のとおりに聞く（端末の Claude Code の会話なら AskUserQuestion、ほかは人が"
        "自分の端末で `ndf ask answer <質問の ID> --option <選択肢の名前>` を打つ）。人が回答した後、"
        f"同じコマンドに `{CHOICE_OPTION} <質問の ID>` を付けて、もう一度打つ"
    )


def ask_first(key: str, why: str, writes: Sequence[Mapping[str, Any]], root: Optional[str] = None) -> str:
    """人の選択が無いので `key` を書かずに断る文: 理由 `why`・人へ質問を出す方法・回答の後に打つコマンド。`writes` は書こうとした設定で、
    `root` は、今の場所と違うリポジトリへ書くときのディレクトリ。"""
    asked = {NAME: GIVEN, CHOICES: [{"option": "この値にする", WRITES: list(writes)}]}
    return (
        f"{key} は、{why}。AI の会話の中からは、人が質問で選んだ値だけを書く。設定は変えていない。人へ質問を出す: "
        f"{_GIVEN_GUIDE}のとおり、`{FIELD}` に {json.dumps(asked, ensure_ascii=False)} を持つ区分 {SOURCE} の質問を "
        "`ndf ask open --language <言語> --file <JSON>` で出し、結果の案内のとおりに聞く（会話の文での返事は記録にならない）。"
        f"人が回答した後に打つ: `{_retry_command(writes, root)} {CHOICE_OPTION} <質問の ID>`"
    )


def _retry_command(writes: Sequence[Mapping[str, Any]], root: Optional[str]) -> str:
    """設定 `writes` を書くか消すコマンド。"""
    values = [w[VALUE] for w in writes if VALUE in w]
    raws = [v if isinstance(v, str) else json.dumps(v, ensure_ascii=False) for v in values]
    words = [one for w, raw in zip(writes, raws) for one in (w[KEY], raw)] if raws else [writes[0][KEY]]
    place = [] if root is None else ["--root", root]
    return f"ndf settings {shlex.join(['set' if raws else UNSET, *words, '--scope', writes[0][SCOPE], *place])}"
