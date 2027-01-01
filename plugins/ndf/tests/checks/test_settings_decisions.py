"""規則 `settings-decisions`: 設定のキーが、ちょうど 1 つの質問と、選択肢ごとの値の決め方を持たなければ落ちる（#7908）。"""

from __future__ import annotations

import copy
from dataclasses import replace

import pytest

from ndf import contracts
from ndf.checks import run, settings_decisions
from ndf.checks.model import Scope
from ndf.core import setting_questions, settings
from ndf.identity import ROOT

TABLE = contracts.load_json(setting_questions.TABLE)
BASE = settings.definition("queue.max_operations")


def _findings(monkeypatch, change=lambda questions: None, *added):
    """表を `change` で変え、キー `added` を足したときの指摘。"""
    raw = copy.deepcopy(TABLE)
    change({q["id"]: q for q in raw["questions"]})
    now = settings.definitions()
    monkeypatch.setattr(settings, "definitions", lambda: {**now, **{d.key: d for d in added}})
    scope = Scope(ROOT.parents[1], ROOT, ROOT.name)
    scope.sources = [s for s in run.collect(ROOT, ROOT.parents[1]) if s.rel.endswith(setting_questions.TABLE)]
    monkeypatch.setattr(contracts, "load_json", lambda rel: raw)
    return [f.detail for f in settings_decisions.check(scope, {})]


def _key(key, **notes):
    return replace(BASE, key=key, rules=settings.Rules(**notes))


def test_検査に入っていて_今のキーはどれもちょうど1つの質問に属する(monkeypatch):
    assert run.SELECTED_RULES[settings_decisions.RULE] is settings_decisions.check
    assert _findings(monkeypatch) == []


@pytest.mark.parametrize(
    ("change", "words"),
    [
        (lambda q: q["autonomy"]["values"].pop("ask.mode"), ("ask.mode", "どの質問にも")),
        (lambda q: q["speed"]["ai_keys"].append("release.*"), ("release.", "2 つの質問")),
        (lambda q: q["autonomy"]["values"]["ask.mode"]["options"].pop("delegate"), ("ask.mode", "delegate")),
        (lambda q: q["autonomy"]["values"].pop("backlog.auto_threshold"), ("backlog.auto_threshold", "human")),
        (lambda q: q["speed"]["ai_keys"].append("no.such.*"), ("no.such.*",)),
        (lambda q: q["autonomy"]["values"]["ask.mode"]["options"].update(typo={"use": "default"}), ("ask.mode", "typo")),
        (lambda q: q["autonomy"].pop("text"), ("text",)),
    ],
)
def test_対応を外すと落ちる(monkeypatch, change, words):
    found = _findings(monkeypatch, change)
    assert found and all(word in found[0] for word in words)


def test_足したキーは_名前の前の部分で質問に入るか_入らなければ落ちる(monkeypatch):
    assert _findings(monkeypatch, lambda q: None, _key("run.brand_new")) == []
    assert len(_findings(monkeypatch, lambda q: None, _key("brand.new"))) == 1
    assert _findings(monkeypatch, lambda q: None, _key("brand.new", no_decision="いつも同じ値")) == []


def test_人が決めるキーを足したら_値の決め方が無ければ落ちる(monkeypatch):
    found = _findings(monkeypatch, lambda q: None, _key("run.brand_new", decider="human"))
    assert len(found) == 1 and "run.brand_new" in found[0]


@pytest.mark.parametrize(
    ("text", "lines"),
    [
        ("```bash\nndf settings set ask.mode off --scope repo\n```\n", [2]),
        ("`ndf settings unset ask.mode --scope repo` の後に --choice を付ける", [1]),
        ('ndf settings set --scope repo verify.environments \'{"a": "見る。\n次"}\'\n', [1]),
        ("ndf settings set queue.debt_days 3 ask.mode off \\\n  --scope repo\n", [1]),
        ('ndf settings set --scope repo verify.environments \'{"a": "見る。\n次"}\' --choice <質問の ID>\n', []),
        ("ndf settings set queue.debt_days 3 --scope repo\n", []),
        ("`ndf settings get ask.mode` で読む", []),
    ],
)
def test_人が決めるキーを_choice_なしで書く案内の行を返す(text, lines):
    found = list(settings_decisions.guide_errors(text, {"ask.mode", "verify.environments"}))
    assert [line for line, _why in found] == lines


@pytest.mark.parametrize("rel", ["skills/some/SKILL.md", "contracts/upgrades/items/some.json"])
def test_Skill_と対応の項目に_choice_なしの案内があれば検査が落ちる(tmp_path, rel):
    texts = {rel: "`ndf settings set queue.assignee all --scope local` を打つ", f"contracts/{setting_questions.TABLE}": "{}"}
    for name, text in texts.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    scope = Scope(tmp_path, tmp_path, "ndf", run.collect(tmp_path, tmp_path))
    assert [f.path for f in settings_decisions.check(scope, {})] == [rel]


def test_表を配らないプラグインには当てない():
    assert settings_decisions.check(Scope(ROOT.parents[1], ROOT, ROOT.name), {}) == []
