"""規則 `settings-decisions`: 設定のキーが、設定の質問の表（`contracts/data/setting-questions.json`）のちょうど 1 つの質問に属し、
人が決めるキーには、どの選択肢にも値の決め方があることを確かめる（#7908）。決めなくてよいキー（注釈 `no_decision`）は見ない。
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

from ndf import contracts
from ndf.checks.model import Finding, Scope
from ndf.core import setting_decisions, setting_questions, settings

RULE = "settings-decisions"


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
    return [Finding(RULE, src.rel, 1, e) for e in errors]
