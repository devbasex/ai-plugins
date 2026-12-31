"""設定の選択の記録（#7649 の決定 7）: 守りに関わる設定の値を人が選んだことを残し、AI の中からの書き込みと照らす。

記録は区分 `ndf-ask:setting` の質問と、その回答である。質問は、選択肢ごとに書く値（`setting.writes`）を持つ。回答は人だけが記録し
（`ndf ask answer` が AI の中からの回答を断り、`AskUserQuestion` の回答は hook が読む）、書き込むコマンドは `--choice <質問の ID>` で受けて、選ばれた値を 1 回だけ書く。
書ける値を載せた設計の承認の質問も同じ `--choice` で受け、`design_choice` が照らす（#7711）。
人の端末からの書き込みは照らさない。
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, NamedTuple, Optional

from ndf.core import places
from ndf.core.approval_route import PHASE, STRATEGY
from ndf.core.approval_wait import APPROVAL_SKILL, MERGE_SKILL, RELEASE_SKILL, SETUP_SKILL
from ndf.core.settings import choices_of
from ndf.domains.ask import design_choice, files, permit, store, window_kind

SOURCE = files.SETTING
# 質問の、選ぶ設定のキーと、選択肢ごとに書く値の項目（`ask.schema.json` の `setting_choice`）
FIELD = "setting"
# 人が選んだ記録が必要な設定
GUARDED = (PHASE, STRATEGY)
# 書く値の形: 値・消す・ブランチ戦略の差分のハッシュ
VALUE, UNSET, DIGEST = "value", "unset", "digest"
CHOICE_OPTION = "--choice"
HUMAN_ONLY = "設定の選択は人だけが記録する。AI の中で動くコマンドからは受けない（人に回答の仕方を伝えて待つ）"
_GUIDE = "Skill development-workflow の references/project-analysis.md の「守りに関わる設定は人が選ぶ」"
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


class Claim(NamedTuple):
    """人が選んだ記録。`spend` は書く直前に呼び、記録を使用済みにする。`approval` は、根拠が設計の承認のとき変更の記録に残す中身。"""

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
    key, writes = given[FIELD]["key"], given[FIELD]["writes"]
    labels, named = {o["label"] for o in given["options"]}, [w["option"] for w in writes]
    allowed = (DIGEST,) if key == STRATEGY else (VALUE, UNSET)
    checks = (
        (given["asks_for"] != "choice", "asks_for", "設定の値を選んでもらう質問は choice にする"),
        (not set(named) <= labels or len(set(named)) < len(named), "setting/writes", "option は options の名前を 1 回ずつ書く"),
        (any(set(_wanted_of(w)) - set(allowed) for w in writes), "setting/writes", f"{key} の書く値は {_FORMS[key]} で書く"),
        (any(VALUE in w and w[VALUE] not in choices_of(PHASE) for w in writes), "setting/writes", f"値は {'・'.join(choices_of(PHASE))}"),
    )
    return [_row(name, reason) for bad, name, reason in checks if bad]


def _row(name: str, reason: str) -> dict[str, str]:
    return {"kind": "invalid", "name": name, "reason": reason}


def _wanted_of(write: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in write.items() if k != "option"}


def with_writes_shown(question: Mapping[str, Any]) -> dict[str, Any]:
    """選択肢ごとに実際に書く値を、分かったことの行に足した質問。選択肢の名前と書く値が食い違えば、人が読んで気づける。"""
    key = question[FIELD]["key"]
    rows = [f"「{w['option']}」を選ぶと、{_written_text(key, _wanted_of(w))}" for w in question[FIELD]["writes"]]
    return {**question, "findings": [*question["findings"], *rows]}


def with_writes_in_options(question: Mapping[str, Any]) -> dict[str, Any]:
    """実際に書く値を、選択肢の説明に足した質問。`AskUserQuestion` では、選ぶ欄だけを読んで選べるためである。"""
    key = question[FIELD]["key"]
    written = {w["option"]: f"（{_written_text(key, _wanted_of(w))}）" for w in question[FIELD]["writes"]}
    options = [{**o, "changes": o["changes"] + written[o["label"]]} if o["label"] in written else o for o in question["options"]]
    return {**question, "options": options}


def _written_text(key: str, wanted: Mapping[str, Any]) -> str:
    if UNSET in wanted:
        return f"{key} を消す"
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
) -> Optional[Claim]:
    """設定 `key` へ `wanted` を書いてよいか。AI の中では、質問 `ident` で人が同じ値を選んでいなければ `Refused`。
    `whole` は書く値の全体（`value` か `unset`）で、`wanted` が差分のハッシュのときに渡す。設計の承認は値の全体と照らす。

    記録の必要が無い書き込み（人の端末・ほかの設定）なら None。"""
    if key not in GUARDED or not window_kind.ai_session(env):
        return None
    if ident is None:
        raise _unchosen(key, wanted, "人が選んだ記録（--choice <質問の ID>）が無い")
    folder = places.prepare("ndf-ask", root)
    found = store.resolve(folder, ident)
    if len(found) == 1 and design_choice.holds_settings(found[0]):
        return _claim_design(folder, found[0], root, key, wanted, wanted if whole is None else whole)
    if len(found) != 1 or not _asks_setting(found[0], root, key):
        raise _unchosen(key, wanted, f"このリポジトリの {key} を選ぶ質問か、書ける値を載せた設計の承認の質問が 1 つに決まらない: {ident}")
    (question,) = found
    _require_picked(question, key, wanted)
    used = _unchosen(key, wanted, f"質問 {question['id']} の選択は、もう使った")
    if files.question_file(folder, files.SPENT, question["id"]).exists():
        raise used

    def spend() -> None:
        if not permit.spend_permit(folder, question["id"]):
            raise used

    return Claim(spend)


def _asks_setting(question: Mapping[str, Any], root: Path, key: str) -> bool:
    """`question` が、リポジトリ `root` の設定 `key` を選ぶ質問か。"""
    return is_choice(question) and question["repo"] == str(places.main_dir(root)) and question[FIELD]["key"] == key


def _require_picked(question: Mapping[str, Any], key: str, wanted: Mapping[str, Any]) -> None:
    """人が `question` で `wanted` を書く選択肢を選んでいなければ `Refused`。"""
    if question["state"] != files.ANSWERED:
        raise _unchosen(key, wanted, f"質問 {question['id']} に、人がまだ回答していないか、取り下げた")
    picked = question["answer"]["option"]
    if not any(w["option"] == picked and _wanted_of(w) == dict(wanted) for w in question[FIELD]["writes"]):
        raise _unchosen(key, wanted, f"質問 {question['id']} で人が選んだ値（{files.said(question['answer'])}）と違う")


def _claim_design(
    folder: Path, question: Mapping[str, Any], root: Path, key: str, wanted: Mapping[str, Any], whole: Mapping[str, Any]
) -> Claim:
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

    return Claim(spend, found.record)


def _unchosen(key: str, wanted: Mapping[str, Any], why: str) -> Refused:
    """書かずに断る理由と、人へ出す質問の出し方。"""
    return Refused(
        f"{key} は守りに関わる設定なので、AI の中からは、人が選んだ値だけを書く。{why}。設定は変えていない"
        f"（書こうとした値: {json.dumps(dict(wanted), ensure_ascii=False)}）。{_SKILLS[key]} の手順で進める。人へ質問を出す: {_GUIDE}のとおり、推す値・理由・"
        f"選択肢ごとに変わる動きと、`{FIELD}`（key は {key}、writes は選択肢ごとの {_FORMS[key]}）を持つ区分 {SOURCE} の質問を、"
        "`ndf ask open --language <言語>` で出し、結果の案内のとおりに聞く（端末の Claude Code の会話なら AskUserQuestion、ほかは人が"
        "自分の端末で `ndf ask answer <質問の ID> --option <選択肢の名前>` を打つ）。人が回答した後、"
        f"同じコマンドに `{CHOICE_OPTION} <質問の ID>` を付けて、もう一度打つ"
    )
