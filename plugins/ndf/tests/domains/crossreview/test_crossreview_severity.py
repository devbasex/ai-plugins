"""重さの表と 1 件の重さの決め方（#5271）。"""

from __future__ import annotations

import json
from typing import Any

import pytest

from ndf import contracts
from ndf.domains.crossreview import severity_decide as sd

TABLE = sd.load_severity_table()
CTX = sd.Context(TABLE, design_pr=False)
ROUTE = {"attacker": "外部の人", "route": "入力から到達する"}


def _decide(item: dict[str, Any], ctx: sd.Context = CTX) -> sd.Decided:
    return sd.decide(ctx.table, sd.axes_of(ctx, item))


def _item(effect="wrong", where="main", defenses=0, path="src/a.py", **more) -> dict[str, Any]:
    return {"effect": effect, "where": where, "defenses": defenses, "path": path, **more}


@pytest.mark.parametrize(
    ("item", "rule", "severity"),
    [
        # 設計書の「条件が重なる例」の 8 行
        (_item("loss", "main", 1, protect=["secret"], **ROUTE), "protect_open", "critical"),
        (_item("wrong", "main", 1, "plugins/ndf/skills/x/SKILL.md", protect=["secret"], **ROUTE), "protect_defended", "minor"),
        (_item("wrong", "rare", 1, "plugins/ndf/skills/x/SKILL.md"), "procedure", "major"),
        (_item("wrong", "rare", 0, "issues/9/design.md"), "not_main", "minor"),
        (_item("wrong", "main", 0, "issues/9/design.md", design_fault="contradicts"), "open", "major"),
        (_item("wrong", "main", 0, "issues/9/design.md"), "no_evidence", "minor"),
        (_item("loss", "rare", 0, protect=["secret"], **ROUTE), "protect_open", "critical"),
        (_item("loss", "main", 0, protect=["user_data"], attacker="利用者の操作", route="消す操作の手順"), "protect_open", "critical"),
    ],
)
def test_overlapping_examples(item, rule, severity):
    got = _decide(item)
    assert (got.rule, got.severity) == (rule, severity)


def test_defense_count_boundary_for_protected_loss():
    assert _decide(_item("loss", "main", 1, protect=["secret"], **ROUTE)).severity == "critical"
    assert _decide(_item("loss", "main", 2, protect=["secret"], **ROUTE)).rule == "protect_defended"
    assert _decide(_item("wrong", "main", 1, protect=["secret"], **ROUTE)).rule == "protect_defended"


def test_protected_without_route_is_closed_nit():
    got = _decide(_item(protect=["secret"]))
    assert (got.severity, got.closed) == ("nit", True)


def test_protected_never_is_minor_and_wording_is_nit():
    assert _decide(_item("loss", "never", 0, protect=["secret"], **ROUTE)).rule == "protect_never"
    assert _decide(_item("wording")).severity == "nit"


def test_missing_axes_are_minor_with_warn():
    got = _decide({"where": "main", "defenses": 0, "path": "a.py"})
    assert (got.rule, got.severity, got.warn) == ("invalid_axes", "minor", True)
    assert _decide(_item(effect="odd")).rule == "invalid_axes"


@pytest.mark.parametrize("bad", [True, -1, 1.0, "1"])
def test_defenses_must_be_a_nonnegative_int(bad):
    assert sd.axes_of(CTX, _item(defenses=bad)).defenses is None


def test_routed_protect_fills_missing_axes_with_heaviest_values():
    axes = sd.axes_of(CTX, {"effect": "loss", "path": "a.py", "protect": ["secret"], **ROUTE})
    assert (axes.where, axes.defenses, axes.filled) == ("main", 0, ("where", "defenses"))
    got = sd.decide(TABLE, axes)
    assert (got.severity, got.warn) == ("critical", True)
    # 補い方の表: where 欠け・wrong・防御 1 は行 5 で minor、loss・防御 1 は行 6 で critical、
    # defenses 欠け・wrong・rare は防御 0 とみなして行 6 の major、effect 欠け・防御 2 は loss とみなして行 5
    base = {"path": "a.py", "protect": ["secret"], **ROUTE}
    assert _decide({**base, "effect": "wrong", "defenses": 1}).rule == "protect_defended"
    assert _decide({**base, "effect": "loss", "defenses": 1}).severity == "critical"
    assert _decide({**base, "effect": "wrong", "where": "rare"}).severity == "major"
    assert _decide({**base, "where": "main", "defenses": 2}).rule == "protect_defended"


def test_empty_route_is_not_filled():
    axes = sd.axes_of(CTX, {"effect": "loss", "path": "a.py", "protect": ["secret"], "attacker": "x", "route": " "})
    assert axes.filled == () and axes.where is None


@pytest.mark.parametrize(
    ("path", "kind"),
    [
        ("issues/9/design.md", "design"),
        ("plugins/ndf/skills/x/SKILL.md", "procedure"),
        ("AGENTS.md", "procedure"),
        ("./src/a.py", "code"),
        ("docs/x.md", "design"),
    ],
)
def test_target_of_paths(path, kind):
    assert sd.finding_target_of(CTX, path) == kind


def test_target_without_path_follows_design_pr_and_procedure_paths_win():
    assert sd.finding_target_of(CTX, None) == "code"
    assert sd.finding_target_of(sd.Context(TABLE, True), "") == "design"
    custom = sd.Context(TABLE, False, ("docs/runbook/**",))
    assert sd.finding_target_of(custom, "docs/runbook/a.md") == "procedure"


def test_topic_of():
    assert sd.topic_of(TABLE, "race") == "race"
    assert sd.topic_of(TABLE, "  ") == "other"
    assert sd.topic_of(TABLE, "zzz") == "other"
    assert sd.topic_of(TABLE, None) == "other"


def _table_json() -> dict[str, Any]:
    return json.loads(json.dumps(contracts.load_json(sd.TABLE)))


@pytest.mark.parametrize(
    "mutate",
    [
        lambda t: t["rules"].__setitem__(-1, {**t["rules"][-1], "when": {"effect": ["loss"]}}),
        lambda t: t["topics"].remove("other"),
        lambda t: t["rules"][0].__setitem__("when", {"bogus": 1}),
        lambda t: t["rules"][0].__setitem__("severity", "huge"),
        lambda t: t["rules"].append(dict(t["rules"][0])),
        lambda t: t["required"].pop("*"),
        lambda t: t["blocking"].__setitem__("loss", "minor"),
    ],
)
def test_build_rejects_bad_tables(mutate):
    table = _table_json()
    mutate(table)
    with pytest.raises(sd.TableInvalid):
        sd._build(table)


def test_load_table_failure_is_table_invalid(monkeypatch):
    sd.load_severity_table.cache_clear()
    monkeypatch.setattr(contracts, "load_json", lambda rel: (_ for _ in ()).throw(FileNotFoundError(rel)))
    try:
        with pytest.raises(sd.TableInvalid):
            sd.load_severity_table()
    finally:
        monkeypatch.undo()
        sd.load_severity_table.cache_clear()


def test_code_finding_blocks_only_with_repro():
    assert _decide(_item()).rule == "no_evidence"
    assert _decide(_item()).severity == "minor"
    assert _decide(_item(repro="tests/test_a.py::test_x が落ちる")).severity == "major"
