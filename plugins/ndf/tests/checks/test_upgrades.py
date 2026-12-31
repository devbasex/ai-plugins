"""規則 `settings-upgrades`: 設定のキーを足すか変えたのに、対応の項目も「対応は不要」のマーカーも無ければ落ちる（#6855）。"""

from __future__ import annotations

from dataclasses import replace

import pytest
from ndf.checks import run, upgrades
from ndf.checks.model import Scope
from ndf.core import settings
from ndf.identity import ROOT

KEY = "queue.max_operations"


def _findings(monkeypatch, definitions):
    monkeypatch.setattr(settings, "definitions", lambda: definitions)
    scope = Scope(ROOT.parents[1], ROOT, ROOT.name)
    scope.sources = [s for s in run.collect(ROOT, ROOT.parents[1]) if "/contracts/" in s.rel]
    return [f.detail for f in upgrades.check(scope, {})]


def test_今の設定のキーはどれも項目かマーカーが受け持つ(monkeypatch):
    assert _findings(monkeypatch, settings.definitions()) == []


def test_足したキーと定義を変えたキーは_項目もマーカーも無ければ落ちる(monkeypatch):
    now = settings.definitions()
    added = {**now, "queue.brand_new": replace(now[KEY], key="queue.brand_new")}
    changed = {**now, KEY: replace(now[KEY], schema={**now[KEY].schema, "default": 7})}
    for definitions, key in ((added, "queue.brand_new"), (changed, KEY)):
        found = _findings(monkeypatch, definitions)
        assert len(found) == 1 and key in found[0]
        assert upgrades.definition_digest(definitions[key]) in found[0]  # 書く値を示す


def test_説明の文だけの変更は落ちない(monkeypatch):
    now = settings.definitions()
    assert _findings(monkeypatch, {**now, KEY: replace(now[KEY], schema={**now[KEY].schema, "description": "別の説明"})}) == []


def test_参照先の定義と置けるスコープの変更でもダイジェストが変わる():
    found = settings.definition("project.workflow.split_docs")
    schema = {**found.schema, "properties": {**found.schema["properties"], "more": {"type": "string"}}}
    scoped = {**found.schema, "x-ndf": {**found.schema["x-ndf"], "scopes": ["pc", "repo"]}}
    assert len({upgrades.definition_digest(replace(found, schema=s)) for s in (found.schema, schema, scoped)}) == 3


@pytest.mark.parametrize(
    ("item", "words"),
    [
        ({"set_any": ["no.such"], "approval": True}, "無いキー"),
        ({"set_any": ["queue.concurrency"], "approval": True}, "置けない"),
        ({"set_any": ["project.phase"], "approval": False}, "承認"),
    ],
)
def test_項目が見るキーの誤りを落とす(item, words):
    errors = upgrades.item_errors(item, settings.definitions())
    assert len(errors) == 1 and words in errors[0]


def test_正しい項目に誤りは無い():
    assert upgrades.item_errors({"set_any": ["project.phase"], "approval": True}, settings.definitions()) == []
    assert upgrades.item_errors({"approval": False}, settings.definitions()) == []


def test_公開に置く理由と困りごとの変更は落ちず_置けるスコープの変更は落ちる(monkeypatch):
    now = settings.definitions()
    notes = now[KEY].schema.get("x-ndf", {})
    explained = replace(now[KEY], schema={**now[KEY].schema, "x-ndf": {**notes, "public": "choice", "trouble": "困ること"}})
    assert _findings(monkeypatch, {**now, KEY: explained}) == []
    plain = {k: v for k, v in now[KEY].schema.items() if k != "x-ndf"}
    only = {**plain, "x-ndf": {"public": "choice"}}
    assert upgrades.definition_digest(replace(now[KEY], schema=only)) == upgrades.definition_digest(replace(now[KEY], schema=plain))
    scoped = replace(now[KEY], schema={**plain, "x-ndf": {**notes, "scopes": ["pc", "local", "repo"]}})
    assert len(_findings(monkeypatch, {**now, KEY: scoped})) == 1
