"""規則 `settings-decisions`: 設定のキーが、設定の質問の表（`contracts/data/setting-questions.json`）のちょうど 1 つの質問に属し、
人が決めるキーには、どの選択肢にも値の決め方があることを確かめる（#7908）。決めなくてよいキー（注釈 `no_decision`）は見ない。

利用者へ届ける Skill と対応の項目に、人が決めるキーを `--choice` なしで書く案内があれば落とす（#7937）。AI の会話の中では断られる手順だからである。
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator, Mapping
from typing import Any

from ndf import contracts
from ndf.checks.model import Finding, Scope
from ndf.core import setting_decisions, setting_questions, settings, upgrades

RULE = "settings-decisions"
# 案内を見る場所（プラグインの根から）
GUIDES = ("skills/", f"{contracts.DEFAULT_DIR.name}/{upgrades.ITEMS}/")
# 引用符の中の値（1 行の終わりや句点を含んでよい）を挟む、`ndf settings set`・`unset` の 1 つのコマンド
_QUOTED = r"'[^']*'"
_COMMAND = re.compile(rf"ndf settings (?:set|unset)\b((?:{_QUOTED}|\\\n|[^'`\n。）])*)")


def key_errors(found: settings.Definition, questions: Mapping[str, setting_questions.Question]) -> list[str]:
    """キー 1 つの、質問との対応の誤り。"""
    if found.rules.no_decision is not None:
        return []
    key = found.key
    owners = setting_questions.owning_questions(key, questions.values())
    if len(owners) != 1:
        which = f"{len(owners)} つの質問（{'・'.join(owners)}）に属している" if owners else "どの質問にも属していない"
        return [f"設定のキー {key} が{which}。人が決めるキーなら values に、AI が決めるキーなら ai_keys に、1 つの質問だけで書く"]
    if setting_decisions.decider_of(found) == setting_decisions.AI:
        return []
    question = questions[owners[0]]
    rules = question["values"][key]["options"] if key in question["values"] else {}
    missing = [o["id"] for o in question["options"] if o["id"] not in rules]
    return [f"人が決めるキー {key} の値の決め方が、質問 {owners[0]} の選択肢 {'・'.join(missing)} に無い"] if missing else []


def question_errors(question: setting_questions.Question, keys: Collection[str]) -> list[str]:
    """質問 1 件の、キーか選択肢の無い行の誤り。"""
    gone = [n for n in setting_questions.names_of(question) if not any(setting_questions.name_covers(n, key) for key in keys)]
    known = {o["id"] for o in question["options"]}
    odd = [f"{key} の {option}" for key, row in question["values"].items() for option in row["options"] if option not in known]
    return [f"質問 {question['id']} の {n} に当たる設定のキーが無い" for n in gone] + [
        f"質問 {question['id']} に無い選択肢の値の決め方がある（{at}）" for at in odd
    ]


def guide_errors(text: str, human: Collection[str]) -> Iterator[tuple[int, str]]:
    """案内の文 `text` の中で、人が決めるキー `human` を `--choice` なしで書くコマンドの行と理由。"""
    for found in _COMMAND.finditer(text):
        words = re.sub(_QUOTED, " ", found[1]).split()
        keys = [word for word in words if word in human]
        if keys and setting_questions.CHOICE_OPTION not in words:
            why = f"人が決めるキー {'・'.join(keys)} を {setting_questions.CHOICE_OPTION} なしで書く案内がある。AI の会話の中では断られるので、質問で選んでもらって {setting_questions.CHOICE_OPTION} を付ける"
            yield text.count("\n", 0, found.start()) + 1, why


def _guide_findings(scope: Scope) -> list[Finding]:
    human = {key for key, found in settings.definitions().items() if setting_decisions.decider_of(found) == setting_decisions.HUMAN}
    guides = [s for s in scope.sources if (rel := scope.plugin_rel(s)) is not None and rel.startswith(GUIDES)]
    return [Finding(RULE, s.rel, line, why) for s in guides for line, why in guide_errors(s.text, human)]


def check(scope: Scope, rules: dict[str, Any]) -> list[Finding]:
    """表の形と、質問とキーの対応の誤りを指摘にする。表を配らないプラグインには当てない。"""
    rel = f"{contracts.DEFAULT_DIR.name}/{setting_questions.TABLE}"
    src = next((s for s in scope.sources if scope.plugin_rel(s) == rel), None)
    if src is None:
        return []
    raw = contracts.load_json(setting_questions.TABLE)
    errors = contracts.schema_errors(raw, setting_questions.SCHEMA)
    if not errors:
        definitions = settings.definitions()
        questions = {q["id"]: q for q in raw["questions"]}
        errors = [e for d in definitions.values() for e in key_errors(d, questions)]
        errors += [e for q in questions.values() for e in question_errors(q, definitions)]
    return [Finding(RULE, src.rel, 1, e) for e in errors] + _guide_findings(scope)
