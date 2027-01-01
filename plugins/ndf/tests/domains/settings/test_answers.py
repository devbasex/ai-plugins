"""設定の質問の回答から、キーごとの値と、決まらないキーを返す（#7908）。"""

from __future__ import annotations

from typing import Any, Optional

import pytest

from ndf.core import setting_questions, settings
from ndf.core.setting_decisions import Now, Value, value_errors
from ndf.domains.settings import answers

QUESTIONS = setting_questions.question_table()
POLICIES = [q for q in QUESTIONS.values() if q["kind"] == "policy"]
# 前からある守りの値。どの方針の質問でも、厳しい側と標準の回答で残る
GUARDS: dict[str, Any] = {
    "backlog.auto_threshold": 20,
    "ask.cost": {"threshold_usd": 0},
    "features.design_first": True,
    "ask.mode": "enforce",
    "ask.allow": ["cost"],
    "ask.extra": [{"name": "brand", "description": "見た目の変更"}],
    "pace.boundary_paths": ["billing/**"],
    "run.review_paths": ["billing/", "!billing/docs/"],
    "project.accountability": [{"paths": ["billing/**"], "control": "請求", "owner": "経理"}],
    "project.ci": {"required_checks": ["audit"], "no_checks_seconds": 90},
    "project.budget": {"tests": 100, "dep_exempt": {"uvicorn": "子プロセス"}},
    "features.safety_check": True,
    "verify.settled_at": "release",
    "project.toolchain": {"python_ci": ["3.12"], "launchers": ["bin/run"]},
    "project.workflow.commit_tools": ["gitleaks"],
    "review.profile.waive_kinds": {"later": "後で直す"},
    "verify.environments": {},
    "worktree.testenv.expose": {"enabled": False, "base_domain": "example.test"},
    "worktree.testenv": {"port_band": [20000, 21000]},
    "runtimes.allowed": ["claude"],
}
FACTS: dict[str, Any] = {
    "pr_checks": {"required_checks": ["test", "lint"]},
    "required_checks": {"required_checks": ["test"]},
    "current_counts": {"tests": 120, "ci_jobs": 4},
    "verify_branch": True,
    "ci_toolchain": {"python_ci": ["3.11", "3.12"], "workflows": ".github/workflows/*.yml"},
    "commit_hook_tools": ["ruff"],
}
DRAFTS: dict[str, Any] = {
    "pace.boundary_paths": ["auth/**"],
    "run.review_paths": ["billing/", "!billing/docs/", "auth/"],
    "project.accountability": [{"paths": ["auth/**"], "control": "権限", "owner": "情シス"}],
    "verify.environments": {"staging": {"about": "クラウド検証環境", "reach": "ssh", "parallel": 1}},
    "worktree.testenv.expose": {"enabled": True, "base_domain": "example.test"},
    "worktree.testenv": {"port_band": [30000, 31000]},
}


def _now(key: str, *value: Any) -> Now:
    """書いてある値 `value`。渡さなければ、書いていないキー。"""
    default = settings.default_of(settings.definition(key))
    return Now(Value(True, value[0]) if value else Value(False, default), "", False)


def _answer(question: str, option: Optional[str], now: dict[str, Now], facts: Any = None, drafts: Any = None) -> answers.Answered:
    return answers.values_for(question, option, answers.Given(now, FACTS if facts is None else facts, DRAFTS if drafts is None else drafts))


def _one(question: str, option: str, key: str, *value: Any, **material: Any) -> Any:
    """キー 1 つの、決まった値。書かずに既定のままなら `unset`。"""
    new = _answer(question, option, {key: _now(key, *value)}, **material).values[key]
    return new.value if new.set else "unset"


STAGING, BUDGET = DRAFTS["verify.environments"], FACTS["current_counts"]
PATHS, REVIEWED, DUTIES = DRAFTS["pace.boundary_paths"], DRAFTS["run.review_paths"], DRAFTS["project.accountability"]
HOOKS, TOOLS, REQUIRED = FACTS["commit_hook_tools"], FACTS["ci_toolchain"], FACTS["required_checks"]
TESTENV = DRAFTS["worktree.testenv"]
# 質問 → 書いていないキー → 選択肢の順の値
EXPECTED: dict[str, dict[str, tuple[Any, Any, Any]]] = {
    "autonomy": {
        "backlog.auto_threshold": (20, "unset", 5),
        "ask.cost": ("unset", "unset", {"threshold_usd": 10}),
        "features.design_first": ("unset", "unset", False),
        "ask.mode": ("unset", "unset", "unset"),
        "ask.allow": ("unset", "unset", "unset"),
        "ask.extra": ("unset", "unset", "unset"),
    },
    "protected": {
        "pace.boundary_paths": (PATHS, PATHS, "unset"),
        "run.review_paths": (REVIEWED, REVIEWED, "unset"),
        "project.accountability": (DUTIES, DUTIES, "unset"),
    },
    "checks": {
        "project.ci": (FACTS["pr_checks"], REQUIRED, REQUIRED),
        "project.budget": (BUDGET, "unset", "unset"),
        "features.safety_check": (True, "unset", "unset"),
        "verify.settled_at": ("unset", "unset", "staging"),
        "project.toolchain": (TOOLS, TOOLS, TOOLS),
        "project.workflow.commit_tools": (HOOKS, HOOKS, HOOKS),
        "review.profile.waive_kinds": ("unset", "unset", "unset"),
    },
    "exposure": {
        "verify.environments": ("unset", STAGING, STAGING),
        "worktree.testenv.expose": ("unset", "unset", DRAFTS["worktree.testenv.expose"]),
        "worktree.testenv": ("unset", TESTENV, TESTENV),
        "runtimes.allowed": ("unset", "unset", "unset"),
    },
}


@pytest.mark.parametrize(("question", "key"), [(q, key) for q, rows in EXPECTED.items() for key in rows])
def test_書いていないキーは_方針の回答から対応表のとおりに値が決まる(question, key):
    options = [o["id"] for o in QUESTIONS[question]["options"]]
    assert tuple(_one(question, option, key) for option in options) == EXPECTED[question][key]


def test_方針の質問のキーは_どれも上の表で確かめている():
    assert {q["id"]: set(q["values"]) for q in POLICIES} == {q: set(rows) for q, rows in EXPECTED.items()}
    assert set(GUARDS) == {key for rows in EXPECTED.values() for key in rows}


def test_表に書いた値は_どれも設定に書ける():
    for question in QUESTIONS.values():
        for key, row in question["values"].items():
            values = [source["value"] for source in row["options"].values() if source["use"] == "value"]
            assert [value_errors(v, settings.definition(key)) for v in values] == [[] for _ in values]


def _holds(value: Any, guard: Any) -> bool:
    """守りの値 `guard` が `value` に残っているか。並びは行が残り、件数の上限は増えていない。"""
    if isinstance(guard, dict):
        return all(k in value and _holds(value[k], v) for k, v in guard.items())
    if isinstance(guard, list):
        return all(row in value for row in guard)
    return value <= guard if type(guard) is int else value == guard


@pytest.mark.parametrize(("question", "option"), [(q["id"], o["id"]) for q in POLICIES for o in q["options"] if "loosens" not in o])
def test_厳しい側と標準の回答では_前からある守りの値が消えず緩まない(question, option):
    found = _answer(question, option, {key: _now(key, GUARDS[key]) for key in EXPECTED[question]})
    assert [c for c in found.changes if c.kind != answers.CHANGED] == []
    assert [key for key, new in found.values.items() if not (new.set and _holds(new.value, GUARDS[key]))] == []
    # 今の値と比べられない案（別のテスト環境）だけは、今の値のまま決まらないキーになる
    assert set(found.undecided) <= {"worktree.testenv"}


@pytest.mark.parametrize(
    ("question", "option", "key", "now", "expected"),
    [
        ("protected", "wide", "pace.boundary_paths", ["billing/**"], ["billing/**", "auth/**"]),
        ("protected", "core", "run.review_paths", GUARDS["run.review_paths"], REVIEWED),
        ("checks", "thorough", "project.budget", GUARDS["project.budget"], {**GUARDS["project.budget"], "ci_jobs": 4}),
        ("checks", "thorough", "project.budget", {"tests": 150}, BUDGET),
        ("checks", "standard", "project.budget", GUARDS["project.budget"], GUARDS["project.budget"]),
        ("checks", "standard", "features.safety_check", True, True),
        ("checks", "standard", "project.ci", GUARDS["project.ci"], {"required_checks": ["audit", "test"], "no_checks_seconds": 90}),
        ("checks", "standard", "project.ci", {"unknown": "読めない"}, REQUIRED),
        ("checks", "standard", "project.toolchain", {"python_ci": ["3.12"]}, {**TOOLS, "python_ci": ["3.12"]}),
        ("exposure", "staging", "verify.environments", {**STAGING, "prod": {"about": "本番", "reach": "ssh", "parallel": 1}}, STAGING),
        ("docs", "delegate", "project.workflow.split_docs", {"enabled": False, "exclude": ["a.md"]}, {"exclude": ["a.md"]}),
        ("purpose", "full", "mvv.body", "docs/mission.md", "docs/mission.md"),  # 比べられなくても、表の値が既定なら残す
    ],
)
def test_前からある値は残り_表の値より緩い所だけが厳しくなる(question, option, key, now, expected):
    assert _one(question, option, key, now) == expected


@pytest.mark.parametrize(
    ("question", "option", "key", "now", "new"),
    [
        ("autonomy", "careful", "features.design_first", False, Value(False, True)),
        ("autonomy", "careful", "backlog.auto_threshold", 13, Value(True, 20)),
        ("autonomy", "standard", "ask.cost", {"threshold_usd": 10}, Value(False, None)),
        ("autonomy", "standard", "ask.mode", "off", Value(False, "enforce")),
        (
            "exposure",
            "local",
            "worktree.testenv.expose",
            {"enabled": True, "base_domain": "a.test"},
            Value(True, {"base_domain": "a.test"}),
        ),
    ],
)
def test_表の値より緩い値は_表の値まで厳しくして一覧に載せる(question, option, key, now, new):
    found = _answer(question, option, {key: _now(key, now)})
    assert found == answers.Answered({key: new}, {}, [answers.Change(key, Value(True, now), new, answers.CHANGED)])


@pytest.mark.parametrize(
    ("question", "kinds"),
    [
        ("autonomy", {"backlog.auto_threshold": "loosened", "ask.cost": "loosened", "features.design_first": "loosened"}),
        ("protected", {"pace.boundary_paths": "removed", "run.review_paths": "removed", "project.accountability": "removed"}),
        (
            "checks",
            {
                "project.budget": "removed",
                "features.safety_check": "removed",
                "project.ci": "loosened",
                "verify.settled_at": "loosened",
                "project.toolchain": "loosened",
                "project.workflow.commit_tools": "loosened",
            },
        ),
        # テスト環境のコマンドはどちらが厳しいかを比べられないので、緩む側に入れる
        ("exposure", {"verify.environments": "loosened", "worktree.testenv.expose": "loosened", "worktree.testenv": "loosened"}),
    ],
)
def test_緩い側の選択肢は_消える守りと緩む守りを今の値と新しい値で並べる(question, kinds):
    option = next(o["id"] for o in QUESTIONS[question]["options"] if "loosens" in o)
    found = _answer(question, option, {key: _now(key, GUARDS[key]) for key in EXPECTED[question]})
    assert {c.key: c.kind for c in found.changes} == kinds
    assert all(c.now == Value(True, GUARDS[c.key]) and c.new == found.values[c.key] for c in found.changes)


def test_一覧は_消える守り_緩む守り_ほかの順に並ぶ():
    now = {
        "project.workflow.commit_tools": _now("project.workflow.commit_tools"),
        "verify.settled_at": _now("verify.settled_at"),
        "project.budget": _now("project.budget", {"tests": 1}),
    }
    assert [(c.key, c.kind) for c in _answer("checks", "fast", now).changes] == [
        ("project.budget", "removed"),
        ("verify.settled_at", "loosened"),
        ("project.workflow.commit_tools", "changed"),
    ]


def test_緩い側の選択肢でも_表に比べ方の無い項目は残す():
    health = {"max_open": 3, "items": {"git-cleanup": {}}}
    assert _one("docs", "minimal", "project.workflow.health", health) == {**health, "max_open": 1}


@pytest.mark.parametrize(
    ("question", "option", "key", "material", "reason"),
    [
        ("checks", "thorough", "project.ci", {"facts": {}}, answers.NO_FACT),
        ("checks", "fast", "verify.settled_at", {"facts": {}}, answers.NO_FACT),
        ("protected", "wide", "pace.boundary_paths", {"drafts": {}}, answers.NO_DRAFT),
        ("protected", "wide", "pace.boundary_paths", {"drafts": {"pace.boundary_paths": []}}, answers.NO_DRAFT),
        ("protected", "wide", "pace.boundary_paths", {"drafts": {"pace.boundary_paths": [1]}}, answers.INVALID),
        ("autonomy", None, "ask.mode", {}, answers.FREE_TEXT),
        ("speed", "cost", "run.talk", {}, answers.NO_RULE),
    ],
)
def test_決まらないキーは_推測で埋めずに理由とともに返す(question, option, key, material, reason):
    assert _answer(question, option, {key: _now(key)}, **material) == answers.Answered({}, {key: reason}, [])


@pytest.mark.parametrize(
    ("question", "option", "key", "now"),
    [
        ("exposure", "staging", "worktree.testenv", GUARDS["worktree.testenv"]),
        ("exposure", "staging", "verify.environments", {"dev": {"about": "開発", "reach": "ssh", "parallel": 1}}),
        ("exposure", "staging", "verify.environments", {"staging": {"about": "別の説明", "reach": "ssh", "parallel": 1}}),
        ("protected", "wide", "run.review_paths", ["auth/", "!auth/docs/"]),
        ("checks", "standard", "project.toolchain", {"python_ci": ["3.12"], "workflows": "ci/*.yml"}),
    ],
)
def test_今の値と比べられないキーは_今の値のまま決まらないキーになる(question, option, key, now):
    assert _answer(question, option, {key: _now(key, now)}) == answers.Answered({}, {key: answers.INCOMPARABLE}, [])


def test_無いと確かめた事実から作る値は_既定にする():
    absent = {"required_checks": None, "verify_branch": False}
    assert _one("checks", "standard", "project.ci", facts=absent) == "unset"
    assert _one("checks", "fast", "verify.settled_at", facts=absent) == "unset"


def test_スキーマに合わない今の値は_決まらないキーになる():
    broken = Now(Value(True, "たくさん"), "", True)
    assert _answer("autonomy", "careful", {"backlog.auto_threshold": broken}).undecided == {"backlog.auto_threshold": answers.INVALID}


@pytest.mark.parametrize("question", QUESTIONS)
def test_今のままにするは_どの質問でも今の値に決める(question):
    now = {key: _now(key, GUARDS[key]) if key in GUARDS else _now(key) for key in QUESTIONS[question]["values"]}
    assert _answer(question, answers.KEEP, now) == answers.Answered({key: one.value for key, one in now.items()}, {}, [])


def test_質問に無い選択肢と_属さないキーは断る():
    with pytest.raises(ValueError, match="typo"):
        _answer("autonomy", "typo", {})
    with pytest.raises(ValueError, match=r"pace\.boundary_paths"):
        _answer("autonomy", "careful", {"pace.boundary_paths": _now("pace.boundary_paths")})
