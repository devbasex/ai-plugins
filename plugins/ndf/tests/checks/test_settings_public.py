"""規則 `settings-public`: 公開に置く理由の無いキーと、定数か内部の設定に当たると形で分かるキーを足すと落ちる（#7719・#7761）。"""

from __future__ import annotations

from dataclasses import replace

import pytest

from ndf.checks import run, settings_public
from ndf.checks.model import Scope
from ndf.core import settings
from ndf.identity import ROOT

BASE = settings.definition("queue.max_operations")
NEW = "queue.brand_new"
NUMBER = {"type": "integer"}
TEXT = {"type": "string"}


def _findings(monkeypatch, *added):
    """今のキーに `added` を足したときの指摘。"""
    now = settings.definitions()
    monkeypatch.setattr(settings, "definitions", lambda: {**now, **{d.key: d for d in added}})
    scope = Scope(ROOT.parents[1], ROOT, ROOT.name)
    scope.sources = [s for s in run.collect(ROOT, ROOT.parents[1]) if "/contracts/" in s.rel]
    return settings_public.check(scope, {})


def _key(schema, key=NEW, **notes):
    return replace(BASE, key=key, schema=schema, rules=settings.Rules(**notes))


def test_検査に入っていて_今あるキーを1つも落とさない(monkeypatch):
    assert run.SELECTED_RULES[settings_public.RULE] is settings_public.check
    assert _findings(monkeypatch) == []


@pytest.mark.parametrize(
    ("added", "words"),
    [
        (_key(TEXT), "公開に置く理由が無い"),
        (_key(TEXT, public="tuning"), "公開に置く理由が無い"),
        (_key(TEXT, public="choice", class_="guard"), "守りの区分と合わない"),
        (_key(TEXT, public="fact", class_="command"), "守りの区分と合わない"),
        (_key(TEXT, public="guard"), "守りの区分と合わない"),
        (_key({**TEXT, "enum": ["json"]}, public="choice"), "選べる値が 1 つだけ"),
        (_key({"const": "json"}, public="choice"), "選べる値が 1 つだけ"),
        (_key({"anyOf": [{**TEXT, "enum": ["json"]}, {"type": "null"}]}, public="choice"), "選べる値が 1 つだけ"),
        (_key({**NUMBER, "default": 3}, public="fact", trouble="困ること"), "固有の事実でない"),
        (_key(NUMBER, public="fact", trouble="困ること", default_from="limits/x#n"), "固有の事実でない"),
        (_key({**NUMBER, "default": 3}, public="choice"), "手がかりが無い"),
        (_key({"type": ["number", "null"]}, public="environment"), "手がかりが無い"),
        (_key(NUMBER, public="fact", trouble=" "), "手がかりが無い"),
        (_key(TEXT, key="queue.history_days", public="choice"), "一度外したキー"),
        (_key(TEXT, key="review.limits.usd", public="choice"), "一度外したキー"),  # 親の review.limits ごと外した
    ],
)
def test_落とす条件に当たるキーを足すと_理由を示して落ちる(monkeypatch, added, words):
    found = _findings(monkeypatch, added)
    assert len(found) == 1
    assert added.key in found[0].detail and words in found[0].detail
    assert found[0].path.endswith("contracts/schemas/ndf-settings/scoped-settings.schema.json")


@pytest.mark.parametrize(
    "added",
    [
        _key(TEXT, public="fact"),
        _key({**TEXT, "enum": ["a", "b"]}, public="choice"),
        _key({"type": "boolean"}, public="choice"),
        _key({**NUMBER, "default": 3}, public="choice", trouble="困ること"),
        _key(NUMBER, public="fact", trouble="困ること"),
        _key(NUMBER, public="guard", class_="guard"),
    ],
)
def test_理由と手がかりのあるキーを足しても落ちない(monkeypatch, added):
    assert _findings(monkeypatch, added) == []


def test_設定のスキーマを配らないプラグインには当てない(plugin, rules):
    plugin.write("skills/x/SKILL.md", "# x\n")
    assert settings_public.check(plugin.scope(), rules) == []
